"""0.14, docs/LARGE_READS_0_14.md: large pages (large_pages_v1), the read mode said in each
answer (read_mode_said_v1), and an answer in Discuss that comes right after the approval.

All data here is made up."""

import hashlib
import json
import secrets
import time
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tests.common import HttpCase, TransactionCase

from odoo.addons.styd_odoo_bridge.controllers import bridge_api
from odoo.addons.styd_odoo_bridge.models import bridge_channel as channel
from odoo.addons.styd_odoo_bridge.models import bridge_orm
from odoo.addons.styd_odoo_bridge.models import bridge_token_signature as tsig
from odoo.addons.styd_odoo_bridge.models.bridge_orm import StydOrmError, _json_default
from odoo.addons.styd_odoo_bridge.models.bridge_service import ICP_TOKEN_READ_MODE

from . import test_token_read_modes as modes  # (the module: its tests are not run twice)
from .channel_common import flush_env
from .test_discuss import DiscussCase
from .test_token_read_modes import READ_GROUP, SEARCH_READ, TokenModesCase

MANY = 450


def wire(answer):
    """The bytes the token path sends."""
    return json.dumps(answer, default=_json_default)


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestLargePages(TokenModesCase, TransactionCase):
    def setUp(self):
        super().setUp()
        Partner = self.env["res.partner"]
        self.tops = Partner.create([{"name": "STYD 0.14 top %03d" % i, "ref": "STYD-LARGE-TOP"} for i in range(MANY)])
        Partner.create([{"name": "STYD 0.14 below %03d" % i, "ref": "STYD-LARGE", "parent_id": top.id,
                         "color": i % 7} for i, top in enumerate(self.tops)])
        flush_env(self.env)
        self.args = {"model": "res.partner", "domain": [["ref", "=", "STYD-LARGE"]], "order": "id asc",
                     "fields": ["name", "parent_id", "color", "create_date"]}
        self.group_args = {"model": "res.partner", "domain": self.args["domain"], "group_by": ["parent_id"],
                           "aggregates": ["color:sum"], "order": "parent_id asc"}

    def refused(self, call, *args, **kwargs):
        with self.assertRaises(StydOrmError) as ctx:
            call(*args, **kwargs)
        return ctx.exception

    def test_01_without_the_word_nothing_changes(self):
        orm = self.orm()
        for word in (None, False, 1, "true", "yes", [True]):
            for call, args in ((orm._orm_search_read, self.args), (orm._orm_read_group, self.group_args)):
                exc = self.refused(call, limit=201, large_page=word, **args)
                self.assertEqual((exc.code, exc.message, exc.extra),
                                 ("limit_exceeded", "limit must be between 1 and 200.", {}), word)
            exc = self.refused(orm._orm_read_group, offset=10001, large_page=word, **self.group_args)
            self.assertEqual((exc.code, exc.message),
                             ("limit_exceeded", "offset must be an integer from 0 to 10000."), word)

    def test_02_the_same_page_the_same_bytes(self):
        orm = self.orm()
        for rules in (None, "owner_v1"):
            for limit in (None, 7, 200):
                for call, args in ((orm._orm_search_read, self.args), (orm._orm_read_group, self.group_args)):
                    self.assertEqual(wire(call(limit=limit, rules=rules, large_page=True, **args)),
                                     wire(call(limit=limit, rules=rules, **args)), (rules, limit))

    def test_03_one_large_page_is_the_small_ones(self):
        self.set_owner(self.env.ref("base.user_admin"))
        orm = self.orm()
        reads = [(orm._orm_search_read, dict(self.args), "records"),
                 (orm._orm_read_group, dict(self.group_args), "groups")]
        # A model outside the 0.12 list (read as the reporting user).
        reads.append((orm._orm_search_read, {"model": "ir.model.fields", "fields": ["name", "model_id", "ttype"],
                                             "domain": [["model", "in", ["res.partner", "res.users", "res.company"]]],
                                             "order": "id asc"}, "records"))
        for call, args, key in reads:
            for rules in (None, "owner_v1") if args["model"] == "res.partner" else ("owner_v1",):
                pages = [call(limit=200, offset=at, rules=rules, **args) for at in range(0, 2000, 200)]
                small = [row for page in pages for row in page[key]]
                large = call(limit=2000, rules=rules, large_page=True, **args)
                self.assertGreater(len(small), 200, args["model"])
                self.assertEqual(wire(large[key]), wire(small), (args["model"], rules))
                self.assertEqual((large["returned_count"], large["limit"], large.get("truncated", False)),
                                 (len(small), 2000, False))
                if key == "groups":
                    self.assertEqual(large["groups_total"], MANY)
                else:
                    self.assertEqual(large["count"], len(small))

    def test_04_its_own_limits(self):
        orm = self.orm()
        for call, args in ((orm._orm_search_read, self.args), (orm._orm_read_group, self.group_args)):
            exc = self.refused(call, limit=2001, large_page=True, **args)
            self.assertEqual((exc.code, exc.message), ("limit_exceeded", "limit must be between 1 and 2000."))
        far = orm._orm_read_group(limit=2000, offset=1000000, large_page=True, **self.group_args)
        self.assertEqual(far["groups"], [])
        exc = self.refused(orm._orm_read_group, offset=1000001, large_page=True, **self.group_args)
        self.assertEqual(exc.code, "limit_exceeded")
        # groups_total: past 10,000 groups, only a large page counts on (3 and 1,000 stand for them here).
        self.patch(bridge_orm, "ORM_GROUPS_COUNTED_MAX", 3)
        self.patch(bridge_orm, "ORM_LARGE_GROUPS_COUNTED_MAX", 1000)
        for rules in (None, "owner_v1"):
            self.assertEqual(orm._orm_read_group(limit=5, rules=rules, **self.group_args)["groups_total"],
                             "more than 3")
            self.assertEqual(orm._orm_read_group(limit=5, rules=rules, large_page=True,
                                                 **self.group_args)["groups_total"], MANY)

    def test_05_too_heavy_is_refused_before_it_is_built_to_the_end(self):
        orm = self.orm()
        Orm = type(orm)
        for rules in (None, "owner_v1"):
            whole = len(wire(orm._orm_search_read(limit=2000, rules=rules, large_page=True, **self.args)["records"]))
            self.patch(bridge_orm, "ORM_LARGE_MAX_BYTES", whole // 4)
            built = []
            check = Orm._orm_check_weight
            with patch.object(Orm, "_orm_check_weight",
                              lambda s, rows, weight: (built.append(rows), check(s, rows, weight))[1]):
                exc = self.refused(orm._orm_search_read, limit=2000, rules=rules, large_page=True, **self.args)
            self.assertEqual(exc.code, "answer_too_large", rules)
            self.assertLess(built[-1], MANY, "stopped at the first part that is too much")
            again = exc.extra["try_limit"]
            self.assertTrue(1 <= again < MANY, again)
            page = orm._orm_search_read(limit=again, rules=rules, large_page=True, **self.args)
            self.assertEqual(page["returned_count"], again, "the limit it proposes fits")
            # Never cut silently, and never on an ordinary page.
            self.assertEqual(orm._orm_search_read(limit=200, rules=rules, **self.args)["returned_count"], 200)
            exc = self.refused(orm._orm_read_group, limit=2000, rules=rules, large_page=True, **self.group_args)
            self.assertEqual(exc.code, "answer_too_large")
            self.assertTrue(1 <= exc.extra["try_limit"] < MANY)
            self.patch(bridge_orm, "ORM_LARGE_MAX_BYTES", 2000000)

    def test_06_too_slow_is_refused(self):
        self.patch(bridge_orm, "ORM_LARGE_MAX_SECONDS", 0.000001)
        orm = self.orm()
        exc = self.refused(orm._orm_search_read, limit=2000, large_page=True, **self.args)
        self.assertEqual((exc.code, exc.extra), ("answer_too_large", {"try_limit": 1}))
        self.assertEqual(orm._orm_search_read(limit=200, large_page=True, **self.args)["returned_count"], 200,
                         "a page that is finished is sent")

    def test_07_rights_and_fields_as_in_a_small_page(self):
        orm = self.orm()
        self.set_owner(self.rep_a)
        args = {"model": "sale.order", "domain": self.sale_domain_json, "fields": ["user_id"]}
        shown = self.odoo_ids(self.rep_a, "sale.order", self.sale_domain)
        self.assertEqual(len(shown), 2)
        rows = orm._orm_search_read(owner_rights=True, limit=2000, large_page=True, **args)
        self.assertEqual({r["id"] for r in rows["records"]}, shown)
        status, body = self.member(self.rep_a, "orm.search_read", dict(args, limit=2000, large_page=True))
        self.assertEqual((status, {r["id"] for r in body["records"]}), (200, shown), "the channel")
        status, body = self.member(self.rep_a, "orm.read_group", {
            "model": "sale.order", "domain": self.sale_domain_json, "group_by": ["user_id"], "limit": 2000,
            "large_page": True})
        self.assertEqual((status, [g["user_id"][0] for g in body["groups"]]), (200, [self.rep_a.id]))
        self.set_owner(self.plain)
        with self.assertRaises(AccessError):
            orm._orm_search_read(owner_rights=True, limit=2000, large_page=True, **args)
        # A secret: refused or left out in the same words.
        for rules in (None, "owner_v1"):
            secret = {"model": "res.users", "fields": ["login", "password"], "rules": rules, "limit": 5}
            said = []
            for word in (None, True):
                try:
                    said.append(wire(orm._orm_search_read(large_page=word, **secret)))
                except StydOrmError as exc:
                    said.append((exc.code, exc.message))
            self.assertEqual(said[0], said[1], rules)

    def test_08_the_refusal_down_the_channel(self):
        self.patch(bridge_orm, "ORM_LARGE_MAX_BYTES", 2000)
        status, body = self.member(self.rep_a, "orm.search_read", dict(self.args, limit=2000, large_page=True))
        self.assertEqual((status, body["ok"], body["error"]), (400, False, "answer_too_large"))
        self.assertTrue(body["try_limit"] >= 1)
        self.assertNotIn("records", body)

    def test_09_announced(self):
        service = self.env["styd.odoo.bridge.service"].sudo()
        channel, http = service._build_health_payload(), service._build_health_payload(token_path=True)
        self.assertIn("large_pages_v1", channel["supported_features"])
        self.assertIn("large_pages_v1", http["supported_features"])
        self.assertIn("read_mode_said_v1", http["supported_features"])
        self.assertNotIn("read_mode_said_v1", channel["supported_features"], "the channel has one mode only")


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestReadModeSaid(TokenModesCase, HttpCase):
    call = modes.TestTokenModesHttp.call
    assertRefused = modes.TestTokenModesHttp.assertRefused
    last_log = modes.TestTokenModesHttp.last_log

    def setUp(self):
        super().setUp()
        self.icp._icp_set("styd_odoo_bridge.enabled", "True")
        self.icp._icp_set("styd_odoo_bridge.token_hash", hashlib.sha256(modes.TOKEN.encode("utf-8")).hexdigest())
        self.icp._icp_set("styd_odoo_bridge.token", False)
        self.key = self.env["styd.odoo.bridge.member.key"].sudo()._regenerate()

    def reads(self, asked):
        """The four business reads: with ``asked``, saying the mode is asked for."""
        word, query = ({"say_read_mode": True}, "?say_read_mode=1") if asked else ({}, "")
        orders = {"model": "sale.order", "domain": self.sale_domain_json}
        return [
            (SEARCH_READ, dict(orders, fields=["user_id"], **word), ""),
            (READ_GROUP, dict(orders, group_by=["user_id"], **word), ""),
            ("/styd_bridge/v1/models", None, query),
            ("/styd_bridge/v1/models/sale.order/fields", None, query),
        ]

    def read(self, path, body, query, member=None):
        if not query or member is None:
            return self.call(path + query, body, member=member)
        # (The member signature covers the path alone, as STYD signs it.)
        ts, nonce, uid = str(int(time.time())), secrets.token_urlsafe(16), str(member.id)
        return self.call(path + query, body, headers={
            tsig.HEADER_MEMBER_UID: uid, tsig.HEADER_TIMESTAMP: ts, tsig.HEADER_NONCE: nonce,
            tsig.HEADER_SIGNATURE: tsig.sign(self.key, ts, nonce, "GET", path, uid, b"")})

    def write_behind(self, mode):
        """Another worker saved another mode: in the table, not in this process's cache."""
        self.env.cr.execute("UPDATE ir_config_parameter SET value = %s WHERE key = %s", (mode, ICP_TOKEN_READ_MODE))
        self.assertEqual(self.env.cr.rowcount, 1)

    def test_01_said_when_asked_only(self):
        self.set_owner(self.rep_a)
        self.join(self.rep_a, self.rep_b, self.admin)
        for mode, member, access in (("sudo", None, "sudo_company_scoped"), ("reporting_user", None, "owner_rights"),
                                     ("per_member", self.rep_b, "member_rights"),
                                     ("per_member", self.admin, "owner_rights")):
            self.set_mode(mode)
            self.restrict(mode == "per_member")
            for plain, asked in zip(self.reads(False), self.reads(True)):
                status, before = self.read(*plain, member=member)
                self.assertEqual((status, before["access_mode"]), (200, access), (mode, plain[0], before))
                self.assertNotIn("token_read_mode", before, "a STYD that does not ask gets no new key")
                status, body = self.read(*asked, member=member)
                self.assertEqual((status, body.pop("token_read_mode", None)), (200, mode), (mode, plain[0]))
                self.assertEqual(body, before, (mode, plain[0]))
        for other in (1, "1", "true", False, None):
            body = dict(self.reads(False)[0][1], say_read_mode=other)
            self.assertNotIn("token_read_mode", self.call(SEARCH_READ, body, member=self.admin)[1])

    def test_02_changed_before_the_read(self):
        self.set_owner(self.rep_a)
        self.set_mode("sudo")
        self.set_mode("reporting_user")
        for path, body, query in self.reads(True):
            self.assertEqual(self.read(path, body, query)[1]["token_read_mode"], "reporting_user", path)

    def test_03_changed_between_the_plan_and_the_read(self):
        """The administrator saves another mode once the plan is made, before the data's own
        transaction: the read is refused, and nothing is given."""
        self.set_owner(self.rep_a)
        Controller = bridge_api.StydBridgeApi
        plan_of = Controller._read_plan
        for path, body, query in self.reads(True):
            self.set_mode("reporting_user")

            def changed(ctrl, op):
                plan = plan_of(ctrl, op)
                self.write_behind("sudo")
                return plan
            with patch.object(Controller, "_read_plan", changed):
                self.assertRefused(self.read(path, body, query), 409, "token_mode_changed")
            log = self.last_log(path.replace("sale.order", "<model>"))  # (as the route names it)
            self.assertEqual((log.reason_code, log.member_uid), ("token_mode_changed", self.rep_a.id), path)

    def test_04_a_worker_that_does_not_know_yet(self):
        """This worker's cache still says the old mode: never an answer that says it."""
        self.set_owner(self.rep_a)
        self.set_mode("sudo")
        service = self.env["styd.odoo.bridge.service"].sudo()
        for path, body, query in self.reads(True):
            self.assertEqual(service._get_token_read_mode(), "sudo")  # (in the cache)
            self.write_behind("reporting_user")
            status, answer = self.read(path, body, query)
            if status == 200:
                self.assertEqual((answer["token_read_mode"], answer["access_mode"]),
                                 ("reporting_user", "owner_rights"), path)
            else:
                self.assertRefused((status, answer), 409, "token_mode_changed")
            self.set_mode("sudo")

    def test_05_the_mode_words(self):
        service = self.env["styd.odoo.bridge.service"].sudo()
        for stored, mode in ((False, "sudo"), ("sudo", "sudo"), ("reporting_user", "reporting_user"),
                             ("per_member", "per_member"), (" per_member ", "per_member"), ("else", "reporting_user")):
            self.params.set_param(ICP_TOKEN_READ_MODE, stored)
            flush_env(self.env)
            self.assertEqual((service._token_read_mode_in(self.env.cr), service._get_token_read_mode()),
                             (mode, mode), stored)

    def test_06_large_pages_on_the_token_path(self):
        self.set_mode("reporting_user")
        self.set_owner(self.rep_a)
        body = {"model": "sale.order", "domain": self.sale_domain_json, "fields": ["user_id"], "limit": 2000}
        self.assertRefused(self.call(SEARCH_READ, body), 400, "limit_exceeded")
        status, answer = self.call(SEARCH_READ, dict(body, large_page=True))
        self.assertEqual((status, {r["id"] for r in answer["records"]}),
                         (200, self.odoo_ids(self.rep_a, "sale.order", self.sale_domain)))
        group = {"model": "sale.order", "domain": self.sale_domain_json, "group_by": ["user_id"], "limit": 2000}
        self.assertRefused(self.call(READ_GROUP, group), 400, "limit_exceeded")
        status, answer = self.call(READ_GROUP, dict(group, large_page=True))
        self.assertEqual((status, [g["user_id"][0] for g in answer["groups"]]), (200, [self.rep_a.id]))
        self.patch(bridge_orm, "ORM_LARGE_MAX_BYTES", 40)
        for path, asked in ((SEARCH_READ, body), (READ_GROUP, group)):
            status, answer = self.call(path, dict(asked, large_page=True))
            self.assertRefused((status, answer), 400, "answer_too_large")
            self.assertTrue(answer["try_limit"] >= 1)
            self.assertEqual(self.last_log(path).reason_code, "answer_too_large")


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestAnswerAfterApproval(DiscussCase):
    """A stream reads its pairing again every 10 seconds: an answer that comes sooner after the
    administrator's approval is kept, the database says so."""

    def answer(self, copy_says, database_says):
        chat = self.dm(self.asker)
        self.ask(self.asker, chat, "Ventes de mars ?")
        self.run_job()
        question = self.Question.search([("channel_id", "=", chat.id)], order="id desc", limit=1)
        stream = self.make_stream(self.row)
        stream.pairing["state"] = copy_says
        self.row.state = database_says
        self.sync()
        stream.handle_discuss_answer({"id": "3f1c9a52-0000-4000-8000-000000000001", "member_uid": self.asker.id,
                                      "op": "discuss.answer"}, self.answer_args(question))
        self.reload()
        return self.hub.discuss_delivered[-1]["code"], self.Inbox.search_count([])

    def test_01_just_approved(self):
        self.assertEqual(self.answer("waiting_approval", "active"), ("ok", 1))

    def test_02_not_approved(self):
        self.assertEqual(self.answer("waiting_approval", "waiting_approval"), ("pairing_not_approved", 0))

    def test_03_no_more_reads_in_ordinary_times(self):
        with patch.object(channel.PairingStream, "_approved_now", side_effect=AssertionError("one read more")):
            self.assertEqual(self.answer("active", "active"), ("ok", 1))

