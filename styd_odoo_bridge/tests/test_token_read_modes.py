"""0.12: the token path's read modes (docs/TOKEN_READ_MODES_0_12.md).

sudo (default, as before), reporting_user (every read as the reporting user, no
sudo) and per_member (signed requests read as the asking member, no sudo).

Default tests create no record; the classes that create users, orders and rules
are tagged ``styd_bridge_deep`` (tools/release_gate/README.md). All data is made up."""

import hashlib
import json
import os
import secrets
import time

from odoo import Command, api
from odoo.exceptions import AccessError, UserError
from odoo.modules.module import get_module_path
from odoo.tests import tagged
from odoo.tests.common import HttpCase, TransactionCase

from odoo.addons.styd_odoo_bridge.models import bridge_channel_executor as ex
from odoo.addons.styd_odoo_bridge.models import bridge_orm
from odoo.addons.styd_odoo_bridge.models import bridge_token_signature as tsig
from odoo.addons.styd_odoo_bridge.models.bridge_orm import ORM_HR_MODELS, StydOrmError
from odoo.addons.styd_odoo_bridge.models.bridge_service import ICP_TOKEN_READ_MODE

from .channel_common import GROUPS, Params
from .test_read_0_12 import OwnRightsCase, _as_json, refuse_read

TOKEN = "styd-test-token-modes-fictional-0123456789"
OWNER_ICP = "styd_odoo_bridge.connector_owner_user_id"
SEARCH_READ = "/styd_bridge/v1/search-read"
READ_GROUP = "/styd_bridge/v1/read-group"


def clear_param_cache(env):
    """After SQL on ir_config_parameter: Odoo's cached parameters are dropped."""
    registry = env.registry
    transaction = getattr(env, "transaction", None)
    if hasattr(transaction, "invalidate_ormcache"):
        # Odoo 20: the registry has no clear_caches; drop the parameters' own cache ("stable").
        transaction.invalidate_ormcache(env["ir.config_parameter"]._clear_cache_name or "default")
    else:
        (getattr(registry, "clear_all_caches", None) or registry.clear_caches)()
    env.invalidate_all()


# ---------------------------------------------------------------------------
# default tests: the signature, the mode parameter, /health (no record created)
# ---------------------------------------------------------------------------
@tagged("post_install", "-at_install")
class TestTokenSignature(TransactionCase):
    KEY = secrets.token_urlsafe(32)

    def args(self, **over):
        values = {
            "member_uid": "7", "timestamp": "1700000000", "nonce": "n0nce-fictional-0001",
            "method": "POST", "path": SEARCH_READ, "body": b'{"model":"res.partner"}',
        }
        values.update(over)
        return values

    def signed(self, key=None, **over):
        a = self.args(**over)
        sig = tsig.sign(key or self.KEY, a["timestamp"], a["nonce"], a["method"], a["path"], a["member_uid"],
                        a["body"])
        return a, sig

    def verify(self, a, sig, now_s=1700000000, key=None):
        return tsig.verify(key or self.KEY, a["member_uid"], a["timestamp"], a["nonce"], sig, a["method"],
                           a["path"], a["body"], now_s * 1000)

    def test_01_base_string(self):
        base = tsig.sig_base("1700000000", "abcdefghijklmnop", "post", SEARCH_READ, "7", b"{}")
        self.assertEqual(base, "v1|1700000000|abcdefghijklmnop|POST|%s|7|%s" % (
            SEARCH_READ, hashlib.sha256(b"{}").hexdigest()))
        self.assertTrue(tsig.sig_base("1", "abcdefghijklmnop", "GET", "/p", "7", b"").endswith(
            hashlib.sha256(b"").hexdigest()))

    def test_02_valid_signature(self):
        a, sig = self.signed()
        self.assertEqual(self.verify(a, sig), 7)
        self.assertEqual(self.verify(a, sig.upper()), 7, "hex in any case")
        # Only the canonical HMAC key (the 32 decoded bytes): the text's own bytes are refused.
        import hmac
        text_sig = hmac.new(self.KEY.encode(), tsig.sig_base(
            a["timestamp"], a["nonce"], a["method"], a["path"], a["member_uid"], a["body"]).encode(),
            hashlib.sha256).hexdigest()
        with self.assertRaises(tsig.SignatureError) as ctx:
            self.verify(a, text_sig)
        self.assertEqual(ctx.exception.reason, "bad_signature")
        # STYD's pinned vector (made-up key; docs/TOKEN_READ_MODES_0_12.md).
        self.assertEqual(tsig.sign("q9Xh3Lr0bTnW7cZ2vYk5mP8sD1fG4jA6eR0uI3oK7wE", "1765360800",
                                   "n0nce-ABCDEFGHIJ_1234", "GET", "/styd_bridge/v1/models", "7", b""),
                         "ccafdba0b7fd58ab9987a987487eb509e73ffb7727f6d5dd641426cbddf4649b")
        # STYD's POST vector (testBridgeTokenReadModes.ts [1]): the same key, a JSON body.
        body = b'{"model":"sale.order","domain":[],"fields":["name"],"limit":5}'
        self.assertEqual(tsig.sig_base("1765360800", "n0nce-ABCDEFGHIJ_1234", "post", SEARCH_READ, "7", body),
                         "v1|1765360800|n0nce-ABCDEFGHIJ_1234|POST|/styd_bridge/v1/search-read|7|"
                         "2b38f7f07871038411c5f23dbecab9f089d5f3e0ecfc8dd1cb270ae56a6337f0")
        self.assertEqual(tsig.sign("q9Xh3Lr0bTnW7cZ2vYk5mP8sD1fG4jA6eR0uI3oK7wE", "1765360800",
                                   "n0nce-ABCDEFGHIJ_1234", "POST", SEARCH_READ, "7", body),
                         "f9d422bac4b989de40f91e0de4d5f508296a1b1552e50f3e453e8093ecfb7909")

    def test_03_refusals(self):
        a, sig = self.signed()
        for over, reason in (({"member_uid": "8"}, "bad_signature"), ({"body": b"{}"}, "bad_signature"),
                             ({"path": READ_GROUP}, "bad_signature"), ({"method": "GET"}, "bad_signature"),
                             ({"member_uid": "07"}, "malformed"), ({"member_uid": "0"}, "malformed"),
                             ({"nonce": "short"}, "malformed"), ({"timestamp": "-1"}, "malformed"),
                             ({"nonce": ""}, "missing")):
            with self.assertRaises(tsig.SignatureError, msg=over) as ctx:
                self.verify(dict(a, **over), sig)
            self.assertEqual(ctx.exception.reason, reason, over)
        with self.assertRaises(tsig.SignatureError) as ctx:
            self.verify(a, sig, key=secrets.token_urlsafe(32))
        self.assertEqual(ctx.exception.reason, "bad_signature", "another key")
        with self.assertRaises(tsig.SignatureError) as ctx:
            self.verify(a, sig, now_s=1700000000 + 121)
        self.assertEqual(ctx.exception.reason, "expired")
        with self.assertRaises(tsig.SignatureError) as ctx:
            self.verify(a, sig, now_s=1700000000 - 121)
        self.assertEqual(ctx.exception.reason, "expired", "from the future too")
        self.assertEqual(self.verify(a, sig, now_s=1700000000 + 120), 7, "inside the window")
        with self.assertRaises(tsig.SignatureError) as ctx:
            tsig.verify(None, a["member_uid"], a["timestamp"], a["nonce"], sig, a["method"], a["path"], a["body"],
                        1700000000000)
        self.assertEqual(ctx.exception.reason, "no_key")


@tagged("post_install", "-at_install")
class TestTokenModeParameter(TransactionCase):
    def setUp(self):
        super().setUp()
        self.service = self.env["styd.odoo.bridge.service"].sudo()
        self.icp = Params(self.env["ir.config_parameter"].sudo())

    def test_01_absent_is_sudo(self):
        self.icp.set_param(ICP_TOKEN_READ_MODE, False)
        self.assertEqual(self.service._get_token_read_mode(), "sudo")
        for mode in ("sudo", "reporting_user", "per_member"):
            self.icp.set_param(ICP_TOKEN_READ_MODE, mode)
            self.assertEqual(self.service._get_token_read_mode(), mode)
        self.icp.set_param(ICP_TOKEN_READ_MODE, "everything")
        self.assertEqual(self.service._get_token_read_mode(), "reporting_user", "never wider than chosen")

    def test_03_install_and_upgrade_mode(self):
        """A new install stores reporting_user (post_init_hook); an upgrade from 0.11 runs no
        install hook and stores nothing, so it reads as sudo. This database is one or the
        other (the release gate runs both and logs which)."""
        stored = (self.icp.get_param(ICP_TOKEN_READ_MODE) or "").strip()
        import logging
        logging.getLogger(__name__).info("STYD token read mode stored on this database: %r", stored or None)
        self.assertIn(stored, ("", "sudo", "reporting_user", "per_member"))
        self.assertEqual(self.service._get_token_read_mode(), stored or "sudo")

    def test_02_health(self):
        self.icp.set_param(ICP_TOKEN_READ_MODE, "per_member")
        http = self.service._build_health_payload(token_path=True)
        self.assertEqual(http["token_read_mode"], "per_member")
        self.assertEqual(http["supported_features"][-2:], ["token_owner_rights_v1", "token_member_rights_v1"])
        for on in (True, False):
            self.icp.set_param("styd_odoo_bridge.channel_restrict_to_group", "True" if on else "False")
            self.assertIs(self.service._build_health_payload(token_path=True)["styd_group_restricted"], on)
        channel = self.service._build_health_payload()
        self.assertNotIn("token_read_mode", channel, "the channel's health op is unchanged")
        self.assertNotIn("styd_group_restricted", channel)
        self.assertNotIn("token_owner_rights_v1", channel["supported_features"])


# ---------------------------------------------------------------------------
# deep tests: users, orders, rules
# ---------------------------------------------------------------------------
class TokenModesCase(OwnRightsCase):
    """OwnRightsCase's made-up world (rep A with 2 orders, rep B with 1, a manager
    who sees every order, a plain user with no sales rights), plus the STYD group,
    an administrator and a member signing key."""

    def setUp(self):
        super().setUp()
        self.params = Params(self.env["ir.config_parameter"].sudo())
        self.group = self.env.ref("styd_odoo_bridge.group_styd_member")
        self.admin = self.env.ref("base.user_admin")
        self.sale_domain_json = [["partner_id", "=", self.customer.id]]
        self.set_mode("sudo")
        self.restrict(False)
        # The plain user has no sales rights on any database (refuse_read), and Odoo says so.
        refuse_read(self.env, self.plain, ("sale.order",))
        self.assertIsNone(self.odoo_ids(self.plain, "sale.order", []))

    def set_mode(self, mode):
        self.params.set_param(ICP_TOKEN_READ_MODE, mode or False)

    def restrict(self, on):
        self.params.set_param(ex.ICP_RESTRICT_GROUP, "True" if on else "False")

    def join(self, *users):
        for user in users:
            user.write({GROUPS: [Command.link(self.group.id)]})

    def orm(self):
        return self.env["styd.odoo.bridge.orm"].sudo()

    def rule(self, model, domain):
        if "ir.access" in self.env:
            # Odoo 20: record rules are ir.access rows with a domain; one without a group is a
            # restriction, as a global ir.rule (read only here).
            return self.env["ir.access"].create({
                "name": "STYD token modes fictional rule", "model_id": self.env["ir.model"]._get_id(model),
                "group_id": False, "operation": "r", "domain": domain})
        return self.env["ir.rule"].create({
            "name": "STYD token modes fictional rule", "model_id": self.env["ir.model"]._get_id(model),
            "domain_force": domain, "perm_read": True, "perm_write": False, "perm_create": False,
            "perm_unlink": False})

    def new_user(self, login, groups):
        return self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "STYD modes %s" % login, "login": "styd_modes_%s" % login,
            GROUPS: [Command.set([g.id for g in groups])]})


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestTokenModesOrm(TokenModesCase, TransactionCase):
    """The ORM entry points as the routes call them in each mode."""

    def test_01_owner_rights_reads_every_model_as_the_reporting_user(self):
        self.set_owner(self.rep_a)
        orm = self.orm()
        for model in ("res.partner", "sale.order", "sale.report", "product.product"):
            base = orm._orm_mode(owner_rights=True)._orm_base(model)
            self.assertFalse(base.env.su, model)
            self.assertEqual(base.env.uid, self.rep_a.id, model)
        self.assertTrue(orm._orm_base("res.partner").env.su, "without owner_rights: sudo, as before")
        rows = orm._orm_search_read("sale.order", domain=self.sale_domain_json, fields=["user_id"], owner_rights=True)
        self.assertEqual({r["id"] for r in rows["records"]}, self.odoo_ids(self.rep_a, "sale.order", self.sale_domain))
        self.assertEqual(rows["count"], 2, "rep A's own orders, the count too")
        sudo_rows = orm._orm_search_read("sale.order", domain=self.sale_domain_json, fields=["user_id"])
        self.assertEqual(sudo_rows["count"], 3, "sudo mode: unchanged")

    def test_02_hr_as_the_reporting_user_on_the_token_path(self):
        """0.14: with or without "rules", never as the superuser; the 0.12 models list
        (without "installed") still names no HR model on these routes."""
        self.set_owner(self.manager)
        orm = self.orm()
        for kwargs in ({}, {"owner_rights": True}):
            for model in sorted(ORM_HR_MODELS | {"account.analytic.line"}):
                if model not in self.env:
                    continue
                shown = self.odoo_ids(self.manager, model, [])
                try:
                    count = orm._orm_search_read(model, fields=["id"], **kwargs)["count"]
                except (AccessError, StydOrmError) as exc:
                    self.assertIsNone(shown, (model, kwargs, exc))
                    continue
                self.assertEqual(count, len(shown or ()), (model, kwargs))
            listed = {m["model"] for m in orm._orm_list_models(**kwargs)}
            self.assertFalse(listed & ORM_HR_MODELS, kwargs)

    def test_03_member_rights_on_the_token_path(self):
        env = api.Environment(self.cr, self.rep_a.id, ex.member_context(self.rep_a))
        rows = env["styd.odoo.bridge.orm"]._orm_search_read(
            "sale.order", domain=self.sale_domain_json, fields=["user_id"], member_rights=True, token_path=True)
        self.assertEqual(rows["count"], 2)
        self.assertIsNone(self.odoo_ids(self.plain, "sale.order", []))
        env = api.Environment(self.cr, self.plain.id, ex.member_context(self.plain))
        with self.assertRaises(AccessError):
            env["styd.odoo.bridge.orm"]._orm_search_read(
                "sale.order", fields=["id"], member_rights=True, token_path=True)

    def test_04_owner_rights_refusals(self):
        orm = self.orm()
        self.set_owner(self.plain)
        with self.assertRaises(AccessError):
            orm._orm_read_group("sale.order", group_by=[], owner_rights=True)
        self.set_owner(self.rep_a)
        with self.assertRaises(StydOrmError) as ctx:
            orm._orm_search_read("sale.order", fields=["name"], company_ids=[self.other_company.id], owner_rights=True)
        self.assertEqual(ctx.exception.code, "company_invalid")
        # The caller's context never switches a mode on (only the explicit arguments do).
        rows = orm.with_context(styd_bridge_owner_rights=True)._orm_search_read(
            "sale.order", domain=self.sale_domain_json, fields=["name"])
        self.assertEqual(rows["count"], 3)


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestWidenedAccessParity(TokenModesCase, TransactionCase):
    """A database where another module gives every internal user full access to sales
    orders (an access line for Internal User with every right, made up here). Odoo then
    lets the plain user read sales orders: STYD returns exactly what Odoo returns for
    each user, on the member paths and the reporting user's path, never more or less."""

    def setUp(self):
        super().setUp()
        model_id = self.env["ir.model"]._get_id("sale.order")
        everyone = self.env.ref("base.group_user")
        name = "STYD fictional module: sales orders for every internal user"
        if "ir.access" in self.env:  # Odoo 20
            self.env["ir.access"].create({"name": name, "model_id": model_id, "group_id": everyone.id,
                                          "operation": "crud"})
        else:
            self.env["ir.model.access"].create({"name": name, "model_id": model_id, "group_id": everyone.id,
                                                "perm_read": True, "perm_write": True, "perm_create": True,
                                                "perm_unlink": True})
        self.assertTrue(self.odoo_ids(self.plain, "sale.order", self.sale_domain), "Odoo grants the read")
        self.args = {"model": "sale.order", "domain": self.sale_domain_json, "fields": ["user_id", "name"]}
        self.group_args = {"model": "sale.order", "domain": self.sale_domain_json, "group_by": ["user_id"],
                           "order": "__count desc"}

    def odoo_reads(self, user):
        """What Odoo itself gives this user: the order ids, and the read_group."""
        return (self.odoo_ids(user, "sale.order", self.sale_domain),
                self.odoo_groups("sale.order", self.sale_domain, ["user_id"], order="__count desc", user=user))

    def test_01_member_paths_read_what_odoo_allows(self):
        for user in (self.plain, self.rep_a, self.rep_b):
            ids, groups = self.odoo_reads(user)
            # The channel, as this member.
            status, body = self.member(user, "orm.search_read", self.args)
            self.assertEqual((status, body["access_mode"]), (200, "member_rights"), (user.login, body))
            self.assertEqual({r["id"] for r in body["records"]}, ids, user.login)
            status, body = self.member(user, "orm.read_group", self.group_args)
            self.assertEqual(status, 200, (user.login, body))
            self.assertEqual(body["groups"], groups, user.login)
            # The token path, a signed request of this member.
            orm = api.Environment(self.cr, user.id, ex.member_context(user))["styd.odoo.bridge.orm"]
            rows = orm._orm_search_read(member_rights=True, token_path=True, **self.args)
            self.assertEqual(({r["id"] for r in rows["records"]}, rows["count"]), (ids, len(ids)), user.login)
            out = _as_json(orm._orm_read_group(member_rights=True, token_path=True, **self.group_args))
            self.assertEqual(out["groups"], groups, user.login)

    def test_02_reporting_user_reads_what_odoo_allows(self):
        for user in (self.plain, self.rep_a):
            ids, groups = self.odoo_reads(user)
            self.set_owner(user)
            orm = self.orm()
            rows = orm._orm_search_read(owner_rights=True, **self.args)
            self.assertEqual(({r["id"] for r in rows["records"]}, rows["count"]), (ids, len(ids)), user.login)
            out = _as_json(orm._orm_read_group(owner_rights=True, **self.group_args))
            self.assertEqual(out["groups"], groups, user.login)
            listed = {m["model"]: m["allowed"] for m in orm._orm_list_models(owner_rights=True)}
            self.assertTrue(listed["sale.order"], user.login)


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestTokenModesHttp(TokenModesCase, HttpCase):
    """End to end through the routes with a made-up bearer token."""

    def setUp(self):
        super().setUp()
        self.icp._icp_set("styd_odoo_bridge.enabled", "True")
        self.icp._icp_set("styd_odoo_bridge.token_hash", hashlib.sha256(TOKEN.encode("utf-8")).hexdigest())
        self.icp._icp_set("styd_odoo_bridge.token", False)
        self.key = self.env["styd.odoo.bridge.member.key"].sudo()._regenerate()

    # -- helpers ---------------------------------------------------------------------
    def call(self, path, body=None, member=None, key=None, ts=None, nonce=None, sig=None, headers=None):
        data = json.dumps(body) if body is not None else None
        h = {"Authorization": "Bearer %s" % TOKEN}
        if data is not None:
            h["Content-Type"] = "application/json"
        if member is not None:
            uid = str(member.id if hasattr(member, "id") else member)
            ts = str(int(time.time()) if ts is None else ts)
            nonce = nonce or secrets.token_urlsafe(16)
            method = "POST" if data is not None else "GET"
            sig = sig or tsig.sign(key or self.key, ts, nonce, method, path, uid, (data or "").encode("utf-8"))
            h.update({tsig.HEADER_MEMBER_UID: uid, tsig.HEADER_TIMESTAMP: ts, tsig.HEADER_NONCE: nonce,
                      tsig.HEADER_SIGNATURE: sig})
        h.update(headers or {})
        res = self.url_open(path, data=data, headers=h)
        return res.status_code, res.json()

    def read_orders(self, **kw):
        return self.call(SEARCH_READ, {"model": "sale.order", "domain": self.sale_domain_json,
                                       "fields": ["user_id", "name"]}, **kw)

    def assertRefused(self, answer, status, code):
        self.assertEqual((answer[0], answer[1].get("ok"), answer[1].get("error")), (status, False, code), answer)
        self.assertNotIn("records", answer[1])
        self.assertNotIn("groups", answer[1])

    def last_log(self, endpoint=SEARCH_READ):
        return self.env["styd.odoo.bridge.access.log"].sudo().search([("endpoint", "=", endpoint)], limit=1)

    def seen_ms(self, nonce):
        """The stored time of a member signature's nonce, None when not stored."""
        self.env.cr.execute("SELECT seen_ms FROM styd_odoo_bridge_channel_seen WHERE request_id = %s",
                            (tsig.SEEN_PREFIX + nonce,))
        row = self.env.cr.fetchone()
        return row[0] if row else None

    # -- sudo (default): unchanged ---------------------------------------------------
    def test_01_sudo_mode_is_unchanged(self):
        self.set_owner(self.rep_a)
        status, body = self.read_orders()
        self.assertEqual((status, body["access_mode"], body["count"]), (200, "sudo_company_scoped", 3))
        status, body = self.call(READ_GROUP, {"model": "sale.report", "domain": self.sale_domain_json,
                                              "group_by": ["user_id"]})
        self.assertEqual((status, body["access_mode"]), (200, "owner_rights"), "0.12's three models, as before")
        status, body = self.call("/styd_bridge/v1/models")
        self.assertEqual((status, body["access_mode"]), (200, "sudo_company_scoped"))
        self.assertFalse(self.last_log("/styd_bridge/v1/models").member_uid, "no user for a sudo read")
        # Member headers are ignored outside per_member.
        status, body = self.read_orders(member=self.rep_b)
        self.assertEqual((status, body["access_mode"], body["count"]), (200, "sudo_company_scoped", 3))
        status, body = self.call("/styd_bridge/v1/health")
        self.assertEqual((status, body["token_read_mode"]), (200, "sudo"))
        self.assertIn("token_owner_rights_v1", body["supported_features"])
        self.assertIn("token_member_rights_v1", body["supported_features"])

    # -- reporting_user ------------------------------------------------------------
    def test_10_reporting_user_reads_only_what_odoo_allows(self):
        self.set_mode("reporting_user")
        self.set_owner(self.rep_a)
        status, body = self.read_orders()
        self.assertEqual((status, body["access_mode"]), (200, "owner_rights"), body)
        self.assertEqual({r["id"] for r in body["records"]}, self.odoo_ids(self.rep_a, "sale.order", self.sale_domain))
        self.assertEqual((body["count"], {r["user_id"][0] for r in body["records"]}), (2, {self.rep_a.id}))
        status, body = self.call(READ_GROUP, {"model": "sale.report", "domain": self.sale_domain_json,
                                              "group_by": ["user_id"], "aggregates": ["product_uom_qty:sum"]})
        self.assertEqual(status, 200, body)
        self.assertEqual([(g["user_id"][0], g["product_uom_qty"]) for g in body["groups"]], [(self.rep_a.id, 3.0)])
        status, body = self.call("/styd_bridge/v1/models")
        self.assertEqual((status, body["access_mode"]), (200, "owner_rights"))
        listed = {m["model"]: m["allowed"] for m in body["models"]}
        self.assertTrue(listed["sale.order"])
        for model, allowed in listed.items():
            expected = bridge_orm.model_has_access(self.env[model].with_user(self.rep_a), "read")
            self.assertEqual(allowed, expected, "allowed: the reporting user's own rights (%s)" % model)
        status, body = self.call("/styd_bridge/v1/models/sale.order/fields")
        self.assertEqual((status, body["access_mode"]), (200, "owner_rights"))
        log = self.last_log()
        self.assertEqual((log.member_uid, log.reason_code), (self.rep_a.id, "ok"), "the access log has the uid")

    def test_11_a_custom_record_rule_applies(self):
        self.set_mode("reporting_user")
        self.set_owner(self.rep_a)
        hidden = self.orders[0]  # one of rep A's two orders (OwnRightsCase)
        self.assertEqual(hidden.user_id, self.rep_a)
        self.rule("sale.order", "[('id', '!=', %d)]" % hidden.id)
        status, body = self.read_orders()
        self.assertEqual(status, 200, body)
        self.assertEqual(body["count"], 1)
        self.assertNotIn(hidden.id, {r["id"] for r in body["records"]})
        self.set_mode("sudo")
        self.assertEqual(self.read_orders()[1]["count"], 3, "sudo mode skips the rules, as before")

    def test_12_refusals(self):
        self.set_mode("reporting_user")
        self.set_owner(self.plain)
        if self.odoo_ids(self.plain, "account.move", []) is None:
            self.assertRefused(self.call(SEARCH_READ, {"model": "account.move", "fields": ["name"]}),
                               403, "access_denied")
            self.assertRefused(self.call(READ_GROUP, {"model": "account.move", "group_by": []}),
                               403, "access_denied")
            log = self.last_log(READ_GROUP)
            self.assertEqual((log.reason_code, log.member_uid), ("access_denied", self.plain.id))
        self.set_owner(self.rep_a)
        # A field Odoo hides from this user (groups=) is unknown to the read.
        hidden = sorted(set(self.env["res.partner"].fields_get()) -
                        set(self.env["res.partner"].with_user(self.rep_a).fields_get()))
        hidden = [f for f in hidden if self.env["res.partner"]._fields[f].type in ("monetary", "float", "char",
                                                                                     "integer", "boolean")]
        if hidden:
            self.assertRefused(self.call(SEARCH_READ, {"model": "res.partner", "fields": ["name", hidden[0]]}),
                               400, "field_not_allowed")
            self.set_mode("sudo")
            self.assertEqual(self.call(SEARCH_READ, {"model": "res.partner", "fields": ["name", hidden[0]],
                                                     "limit": 1})[0], 200, "sudo mode: as before")
            self.set_mode("reporting_user")
        self.assertRefused(self.call(SEARCH_READ, {"model": "sale.order", "fields": ["name"],
                                                   "company_ids": [self.other_company.id]}),
                           400, "company_invalid")
        if "hr.employee.public" in self.env:  # 0.14: read as the reporting user, like every model
            status, body = self.call(SEARCH_READ, {"model": "hr.employee.public", "fields": ["id"]})
            self.assertEqual((status, body["access_mode"]), (200, "owner_rights"), body)
            self.assertEqual(self.call("/styd_bridge/v1/models/hr.employee.public/fields")[0], 200)

    def test_13_unusable_reporting_users(self):
        archived = self.new_user("archived", [self.env.ref("base.group_user")])
        archived.active = False
        portal = self.new_user("portal", [self.env.ref("base.group_portal")])
        self.join(self.admin)
        for mode in ("reporting_user", "per_member"):
            self.set_mode(mode)
            self.restrict(mode == "per_member")
            for owner in (self.env["res.users"].browse(1), archived, portal):
                self.set_owner(owner)
                self.assertRefused(self.read_orders(), 400, "reporting_user_invalid")
                self.assertEqual(self.last_log().reason_code, "reporting_user_invalid")
                self.assertRefused(self.call(READ_GROUP, {"model": "res.partner", "group_by": ["type"]}),
                                   400, "reporting_user_invalid")
                self.assertRefused(self.call("/styd_bridge/v1/models/res.partner/fields"), 400,
                                   "reporting_user_invalid")
                status, body = self.call("/styd_bridge/v1/models")
                self.assertEqual(status, 200)
                self.assertFalse(any(m["allowed"] for m in body["models"]), (mode, owner))
            if mode == "per_member":
                # An administrator member reads as the reporting user: refused the same way.
                self.assertRefused(self.read_orders(member=self.admin), 400, "reporting_user_invalid")
        # sudo mode: 0.12's own-rights models keep their 0.12 answer.
        self.set_mode("sudo")
        self.set_owner(None)
        self.assertRefused(self.call(READ_GROUP, {"model": "sale.report", "group_by": ["user_id"]}),
                           400, "model_not_allowed")
        self.assertEqual(self.read_orders()[0], 200, "sudo reads need no reporting user")

    def test_16_no_reporting_user_refuses_every_route(self):
        """reporting_user (where a new install starts) and per_member with no reporting user
        chosen: every route but /health is refused with reporting_user_missing, signed or not,
        never read in another mode."""
        detail = "Choose a reporting user in Settings > Speak To Your Database."
        self.join(self.rep_a, self.admin)
        routes = [
            lambda **kw: self.read_orders(**kw),
            lambda **kw: self.call(READ_GROUP, {"model": "res.partner", "group_by": ["type"]}, **kw),
            lambda **kw: self.call("/styd_bridge/v1/models", **kw),
            lambda **kw: self.call("/styd_bridge/v1/models/res.partner/fields", **kw),
            lambda **kw: self.call("/styd_bridge/v1/security/snapshot", **kw),
            lambda **kw: self.call("/styd_bridge/v1/users/directory", **kw),
            lambda **kw: self.call("/styd_bridge/v1/users/search?q=styd", **kw),
            lambda **kw: self.call("/styd_bridge/v1/capabilities", **kw),
        ]
        for mode in ("reporting_user", "per_member"):
            self.set_mode(mode)
            self.restrict(mode == "per_member")
            self.set_owner(None)
            members = (None, self.rep_a, self.admin) if mode == "per_member" else (None,)
            for member in members:
                for route in routes:
                    answer = route(member=member) if member else route()
                    self.assertRefused(answer, 400, "reporting_user_missing")
                    self.assertEqual(answer[1]["detail"], detail)
            log = self.last_log("/styd_bridge/v1/capabilities")
            self.assertEqual((log.outcome, log.reason_code, log.http_status), ("denied", "reporting_user_missing", 400))
            status, body = self.call("/styd_bridge/v1/health")
            self.assertEqual((status, body["token_read_mode"]), (200, mode), "/health answers, with the mode")
            self.set_owner(self.rep_a)
            self.assertEqual(self.read_orders()[0], 200, "a reporting user chosen: reads run")
        # sudo (what an upgrade keeps): no reporting user needed, as before.
        self.set_mode("sudo")
        self.set_owner(None)
        self.assertEqual(self.read_orders()[0], 200)
        self.assertEqual(self.call("/styd_bridge/v1/users/directory")[0], 200)

    def test_14_restriction_needs_the_reporting_user_in_the_group(self):
        self.set_mode("reporting_user")
        self.set_owner(self.rep_a)
        self.restrict(True)
        for answer in (self.read_orders(), self.call("/styd_bridge/v1/models"),
                       self.call(READ_GROUP, {"model": "res.partner", "group_by": ["type"]}),
                       self.call("/styd_bridge/v1/models/res.partner/fields")):
            self.assertRefused(answer, 403, "reporting_user_not_in_group")
        log = self.last_log()
        self.assertEqual((log.reason_code, log.member_uid), ("reporting_user_not_in_group", self.rep_a.id))
        self.join(self.rep_a)
        self.assertEqual(self.read_orders()[0], 200)
        # An administrator as reporting user: allowed (Settings warns).
        self.join(self.admin)
        self.set_owner(self.admin)
        status, body = self.read_orders()
        self.assertEqual((status, body["access_mode"]), (200, "owner_rights"))
        self.assertEqual(body["count"], len(self.odoo_ids(self.admin, "sale.order", self.sale_domain)))

    # -- per_member ------------------------------------------------------------------
    def per_member(self):
        self.set_mode("per_member")
        self.restrict(True)
        self.set_owner(self.manager)
        self.join(self.manager, self.rep_a, self.rep_b, self.admin)

    def test_20_signed_member_reads_their_own_rows(self):
        self.per_member()
        # A rule that depends on who reads: rep A does not see his own order of 31 March.
        self.rule("sale.order", "['|', ('user_id', '!=', user.id), ('date_order', '<', '2026-03-20 00:00:00')]")
        status, body = self.read_orders(member=self.rep_a)
        self.assertEqual((status, body["access_mode"]), (200, "member_rights"), body)
        self.assertEqual(body["count"], 1, "rep A's own orders, minus the rule")
        self.assertEqual({r["user_id"][0] for r in body["records"]}, {self.rep_a.id})
        self.assertEqual(self.last_log().member_uid, self.rep_a.id)
        status, body = self.read_orders(member=self.rep_b)
        self.assertEqual((status, body["count"]), (200, 1))
        # No member: the reporting user (the manager sees every order; the rule hides none of them).
        status, body = self.read_orders()
        self.assertEqual((status, body["access_mode"], body["count"]), (200, "owner_rights", 3))
        self.assertEqual(self.last_log().member_uid, self.manager.id)
        # The other routes, signed.
        status, body = self.call(READ_GROUP, {"model": "sale.report", "domain": self.sale_domain_json,
                                              "group_by": ["user_id"]}, member=self.rep_a)
        self.assertEqual((status, body["access_mode"]), (200, "member_rights"))
        self.assertEqual([g["user_id"][0] for g in body["groups"]], [self.rep_a.id])
        status, body = self.call("/styd_bridge/v1/models", member=self.rep_a)
        self.assertEqual((status, body["access_mode"]), (200, "member_rights"))
        self.assertFalse({m["model"] for m in body["models"]} & ORM_HR_MODELS, "HR is never listed here")
        if "hr.employee.public" in self.env:
            status, body = self.call(SEARCH_READ, {"model": "hr.employee.public", "fields": ["id"]}, member=self.rep_a)
            self.assertEqual((status, body["access_mode"]), (200, "member_rights"), body)
        self.assertRefused(self.call(SEARCH_READ, {"model": "sale.order", "fields": ["name"],
                                                   "company_ids": [self.other_company.id]}, member=self.rep_a),
                           400, "company_invalid")
        no_rights = [m for m in ("purchase.order", "account.payment", "mrp.production")
                     if m in self.env and self.odoo_ids(self.rep_a, m, []) is None]
        for model in no_rights[:1]:
            self.assertRefused(self.call(SEARCH_READ, {"model": model, "fields": ["id"]}, member=self.rep_a),
                               403, "access_denied")
            self.assertEqual(self.last_log().member_uid, self.rep_a.id)

    def test_21_bad_signatures(self):
        self.per_member()
        self.assertRefused(self.read_orders(member=self.rep_a, sig="0" * 64), 401, "signature_invalid")
        self.assertRefused(self.read_orders(member=self.rep_a, key=secrets.token_urlsafe(32)), 401, "signature_invalid")
        self.assertRefused(self.read_orders(member=self.rep_a, ts=int(time.time()) - 600), 401, "signature_invalid")
        self.assertRefused(self.read_orders(member=self.rep_a, ts=int(time.time()) + 600), 401, "signature_invalid")
        self.assertIn("signature=expired", self.last_log().detail)
        self.assertRefused(self.call(SEARCH_READ, {"model": "sale.order"}, headers={
            tsig.HEADER_MEMBER_UID: str(self.rep_a.id)}), 401, "signature_invalid")
        # Signed for rep B, sent as rep A.
        ts, nonce = str(int(time.time())), secrets.token_urlsafe(16)
        body = {"model": "sale.order", "fields": ["name"]}
        sig = tsig.sign(self.key, ts, nonce, "POST", SEARCH_READ, str(self.rep_b.id), json.dumps(body).encode())
        self.assertRefused(self.call(SEARCH_READ, body, member=self.rep_a, ts=ts, nonce=nonce, sig=sig),
                           401, "signature_invalid")
        # Replay: the same nonce twice.
        nonce = secrets.token_urlsafe(16)
        self.assertEqual(self.read_orders(member=self.rep_a, nonce=nonce)[0], 200)
        self.assertRefused(self.read_orders(member=self.rep_a, nonce=nonce), 401, "signature_invalid")
        self.assertIn("signature=replayed", self.last_log().detail)
        self.assertFalse(self.last_log().member_uid, "an unverified uid is not logged as the reader")

    def test_22_members_who_may_not_be_read_as(self):
        self.per_member()
        outsider = self.new_user("outsider", [self.env.ref("base.group_user")])
        portal = self.new_user("portal_member", [self.env.ref("base.group_portal")])
        inactive = self.new_user("inactive_member", [self.env.ref("base.group_user")])
        self.join(inactive)
        inactive.active = False
        for member in (outsider, portal, inactive, self.env["res.users"].browse(1), 987654321):
            self.assertRefused(self.read_orders(member=member), 403, "member_not_allowed")
        # The restriction turned off by hand (Settings refuses it): refused too.
        self.restrict(False)
        self.assertRefused(self.read_orders(member=self.rep_a), 403, "member_not_allowed")

    def test_23_an_administrator_reads_as_the_reporting_user(self):
        self.per_member()
        status, body = self.read_orders(member=self.admin)
        self.assertEqual((status, body["access_mode"]), (200, "owner_rights"))
        self.assertEqual(body["count"], 3, "the reporting user (the manager) sees every order")
        log = self.last_log()
        self.assertEqual(log.member_uid, self.manager.id)
        self.assertIn("member=%d read_as=reporting_user" % self.admin.id, log.detail)
        self.set_owner(self.rep_a)
        status, body = self.read_orders(member=self.admin)
        self.assertEqual((status, body["count"]), (200, 2), "never elevated: the reporting user's rows")
        # Every route answers owner_rights for an administrator member (STYD reads that as "not the
        # asker"): the report models too, with the reporting user's rows, never above them.
        status, body = self.call(READ_GROUP, {"model": "sale.report", "domain": self.sale_domain_json,
                                              "group_by": ["user_id"]}, member=self.admin)
        self.assertEqual((status, body["access_mode"]), (200, "owner_rights"), body)
        self.assertEqual([g["user_id"][0] for g in body["groups"]], [self.rep_a.id])
        for path in ("/styd_bridge/v1/models", "/styd_bridge/v1/models/sale.report/fields"):
            status, body = self.call(path, member=self.admin)
            self.assertEqual((status, body["access_mode"]), (200, "owner_rights"), path)

    def test_24_regenerated_key_refuses_the_old_one(self):
        self.per_member()
        old = self.key
        self.assertEqual(self.read_orders(member=self.rep_a)[0], 200)
        settings = self.env["res.config.settings"].create({})
        action = settings.action_styd_bridge_regenerate_member_key()
        new = action["context"]["styd_bridge_member_key_once"]
        self.assertNotEqual(new, old)
        self.assertRefused(self.read_orders(member=self.rep_a, key=old), 401, "signature_invalid")
        self.assertEqual(self.read_orders(member=self.rep_a, key=new)[0], 200)

    def test_25_a_member_reads_their_own_companies_only(self):
        """No company_ids in the request: the member's own companies decide (not the
        reporting user's), and their record rules."""
        self.per_member()
        home = self.manager.company_id
        self.assertNotIn(self.other_company, self.manager.company_ids)
        member_b = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "STYD modes member B", "login": "styd_modes_member_b",
            "company_id": self.other_company.id, "company_ids": [Command.set([self.other_company.id])],
            GROUPS: [Command.set([self.env.ref("base.group_user").id])]})
        self.join(member_b)
        Partner = self.env["res.partner"]
        in_a = Partner.create({"name": "STYD modes company A contact", "company_id": home.id})
        in_b = Partner.create({"name": "STYD modes company B contact", "company_id": self.other_company.id})
        domain = [["name", "ilike", "STYD modes company"]]
        status, body = self.call(SEARCH_READ, {"model": "res.partner", "domain": domain, "fields": ["name"]},
                                 member=member_b)
        self.assertEqual((status, body["access_mode"]), (200, "member_rights"), body)
        self.assertEqual(({r["id"] for r in body["records"]}, body["count"]), ({in_b.id}, 1))
        status, body = self.call(READ_GROUP, {"model": "res.partner", "domain": domain, "group_by": ["company_id"]},
                                 member=member_b)
        self.assertEqual(status, 200, body)
        self.assertEqual([g["company_id"][0] for g in body["groups"]], [self.other_company.id])
        self.assertRefused(self.call(SEARCH_READ, {"model": "res.partner", "domain": domain, "fields": ["name"],
                                                   "company_ids": [home.id]}, member=member_b),
                           400, "company_invalid")
        # Unsigned: the reporting user's companies, so the other way round.
        status, body = self.call(SEARCH_READ, {"model": "res.partner", "domain": domain, "fields": ["name"]})
        self.assertEqual((status, {r["id"] for r in body["records"]}), (200, {in_a.id}))

    def test_26_a_neutralized_copy_never_answers_the_token(self):
        self.per_member()
        self.assertEqual(self.read_orders(member=self.rep_a)[0], 200)
        with open(os.path.join(get_module_path("styd_odoo_bridge"), "data", "neutralize.sql"),
                  encoding="utf-8") as fh:
            self.env.cr.execute(fh.read())
        clear_param_cache(self.env)
        service = self.env["styd.odoo.bridge.service"].sudo()
        self.assertFalse(self.env["styd.odoo.bridge.member.key"].sudo().search([]), "the member key is deleted")
        self.assertFalse(service._get_bridge_enabled())
        self.assertFalse(service._get_bridge_token_hash() or service._get_bridge_token(), "no token left")
        for answer in (self.call("/styd_bridge/v1/health"), self.read_orders(), self.read_orders(member=self.rep_a)):
            self.assertRefused(answer, 403, "bridge_disabled")
        # Turned back on by hand, the copy still has no token: the production token is refused.
        self.icp._icp_set("styd_odoo_bridge.enabled", "True")
        self.assertRefused(self.call("/styd_bridge/v1/health"), 409, "bridge_token_missing")

    def test_27_nonces_expire_through_the_route(self):
        """A nonce is kept 300 s, longer than the 240 s its timestamp is accepted, then a
        later signed read sweeps it."""
        from odoo.addons.styd_odoo_bridge.controllers import bridge_api
        from odoo.addons.styd_odoo_bridge.models import bridge_channel_protocol as proto
        self.assertGreater(proto.REPLAY_TTL_MS, 2 * 120 * 1000)
        self.per_member()
        gc_at = [time.monotonic()]  # no sweep until the test says so
        self.patch(bridge_api, "_nonce_gc_at", gc_at)
        old, new = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
        self.assertEqual(self.read_orders(member=self.rep_a, nonce=old)[0], 200)
        self.assertIsNotNone(self.seen_ms(old))
        self.env.cr.execute("UPDATE styd_odoo_bridge_channel_seen SET seen_ms = seen_ms - %s WHERE request_id = %s",
                            (proto.REPLAY_TTL_MS + 1000, tsig.SEEN_PREFIX + old))
        gc_at[0] = -1e12  # sweep at the next fresh nonce
        self.assertEqual(self.read_orders(member=self.rep_a, nonce=new)[0], 200)
        self.assertIsNone(self.seen_ms(old), "older than 300 s: swept by the route")
        self.assertIsNotNone(self.seen_ms(new))
        gc_at[0] = -1e12  # sweep at the next fresh nonce
        self.assertEqual(self.read_orders(member=self.rep_a)[0], 200)
        self.assertIsNotNone(self.seen_ms(new), "a fresh nonce outlives a sweep")
        self.assertRefused(self.read_orders(member=self.rep_a, nonce=new), 401, "signature_invalid")
        self.assertIn("signature=replayed", self.last_log().detail)

    def test_28_access_log_throttle_and_retention(self):
        Log = self.env["styd.odoo.bridge.access.log"].sudo()
        start = Log.search([], limit=1).id or 0
        bad = {"Authorization": "Bearer styd-not-the-token-fictional"}

        def rows(reason):
            self.env.invalidate_all()
            return Log.search([("id", ">", start), ("reason_code", "=", reason)])

        for _i in range(3):
            self.assertRefused(self.call("/styd_bridge/v1/health", headers=bad), 401, "unauthorized")
        self.assertRefused(self.call(SEARCH_READ, {"model": "res.partner"}, headers=bad), 401, "unauthorized")
        self.assertRefused(self.call("/styd_bridge/v1/models", headers={"Authorization": ""}), 401, "unauthorized")
        logged = rows("unauthorized")
        self.assertEqual((len(logged), logged.repeat_count), (1, 4), "one row a minute per IP, the rest counted")
        self.icp._icp_set("styd_odoo_bridge.enabled", "False")
        for _i in range(2):
            self.assertRefused(self.call("/styd_bridge/v1/health"), 403, "bridge_disabled")
        self.assertEqual(rows("bridge_disabled").mapped("repeat_count"), [1])
        self.icp._icp_set("styd_odoo_bridge.enabled", "True")
        for _i in range(2):
            self.assertEqual(self.call("/styd_bridge/v1/health")[0], 200)
        self.assertEqual(len(rows("ok")), 2, "granted reads: one row each")
        # A minute later, a new row.
        self.env.cr.execute("UPDATE styd_odoo_bridge_access_log SET create_date = create_date - INTERVAL '61 seconds' "
                            "WHERE id = %s", (logged.id,))
        self.assertRefused(self.call("/styd_bridge/v1/health", headers=bad), 401, "unauthorized")
        self.assertEqual(rows("unauthorized").mapped("repeat_count"), [0, 4])
        # Kept 90 days: Odoo's daily autovacuum deletes older rows.
        self.assertTrue(getattr(type(Log)._gc_old_rows, "_autovacuum", False))
        old, recent = Log.create({"endpoint": "styd-test-old", "outcome": "granted", "reason_code": "ok"}), \
            Log.create({"endpoint": "styd-test-recent", "outcome": "granted", "reason_code": "ok"})
        self.env.flush_all()
        self.env.cr.execute("UPDATE styd_odoo_bridge_access_log SET create_date = create_date - INTERVAL '91 days' "
                            "WHERE id = %s", (old.id,))
        self.env.cr.execute("UPDATE styd_odoo_bridge_access_log SET create_date = create_date - INTERVAL '89 days' "
                            "WHERE id = %s", (recent.id,))
        Log._gc_old_rows()
        self.assertFalse(Log.browse(old.id).exists())
        self.assertTrue(Log.browse(recent.id).exists())

    # -- Settings --------------------------------------------------------------------
    def test_30_settings(self):
        self.env["styd.odoo.bridge.member.key"].sudo().search([]).unlink()
        settings = self.env["res.config.settings"].create({})
        self.assertEqual(settings.styd_bridge_token_read_mode, "sudo")
        settings.styd_bridge_token_read_mode = "per_member"
        settings.styd_bridge_channel_restrict_group = False
        with self.assertRaises(UserError):
            settings.execute()
        self.assertEqual(self.env["styd.odoo.bridge.service"]._get_token_read_mode(), "sudo", "not saved")
        settings = self.env["res.config.settings"].create({
            "styd_bridge_token_read_mode": "per_member", "styd_bridge_channel_restrict_group": True,
            "styd_bridge_connector_owner_user_id": self.manager.id})
        action = settings.execute()
        key = action["context"]["styd_bridge_member_key_once"]
        self.assertEqual(key, self.env["styd.odoo.bridge.member.key"].sudo()._get_key(), "generated, shown once")
        self.assertEqual(self.env["styd.odoo.bridge.service"]._get_token_read_mode(), "per_member")
        again = self.env["res.config.settings"].create({})
        self.assertFalse(again.styd_bridge_member_key_once, "never shown again")
        self.assertTrue(again.styd_bridge_member_key_set)
        self.assertNotIn("styd_bridge_member_key_once", (again.execute() or {}).get("context") or {})
        # Administrators only; the key's model is readable by nobody through Odoo.
        with self.assertRaises(AccessError):
            settings.with_user(self.rep_a).action_styd_bridge_regenerate_member_key()
        for user in (self.manager, self.admin):
            self.assertFalse(bridge_orm.model_has_access(
                self.env["styd.odoo.bridge.member.key"].with_user(user), "read"), user.login)
        # The reporting user's warnings.
        form = self.env["res.config.settings"].create({"styd_bridge_connector_owner_user_id": self.admin.id})
        self.assertTrue(form.styd_bridge_reporting_user_is_admin)
        form = self.env["res.config.settings"].create({"styd_bridge_connector_owner_user_id": self.rep_a.id,
                                                       "styd_bridge_channel_restrict_group": True})
        self.assertFalse(form.styd_bridge_reporting_user_is_admin)
        self.assertTrue(form.styd_bridge_reporting_user_outside_group)

    # -- the user directory --------------------------------------------------------
    def test_40_directory_lists_internal_users_only(self):
        portal = self.new_user("portal_dir", [self.env.ref("base.group_portal")])
        self.set_owner(self.manager)
        self.join(self.manager)

        def ids(path):
            status, body = self.call(path)
            self.assertEqual(status, 200, body)
            return {u["odoo_user_id"] for u in body["users"]}

        directory = "/styd_bridge/v1/users/directory?limit=100000"
        search = "/styd_bridge/v1/users/search?q=styd"
        for mode in ("sudo", "reporting_user", "per_member"):
            self.set_mode(mode)
            self.assertNotIn(portal.id, ids(directory), mode)
            self.assertNotIn(portal.id, ids(search), mode)
            self.assertIn(self.rep_a.id, ids(search), mode)
        self.restrict(True)
        self.join(self.rep_b)
        listed = ids(search)
        self.assertIn(self.rep_b.id, listed)
        self.assertNotIn(self.rep_a.id, listed, "only members of the group")
        self.assertTrue(ids(directory) <= set(self.env["res.users"].search([]).filtered(
            lambda u: self.group in ex.user_groups(u)).ids))
        # The channel's directory builds the same list (0.12: internal users, the group when restricted).
        service = self.env["styd.odoo.bridge.service"].sudo()
        self.assertEqual({u["odoo_user_id"] for u in service._build_user_search_payload("styd")["users"]}, listed)
        self.restrict(False)
        self.assertNotIn(portal.id, {u["odoo_user_id"] for u in service._build_user_search_payload("styd_modes")[
            "users"]})

    # -- the statement timeout ------------------------------------------------------
    def test_50_statement_timeout_answers_read_timeout(self):
        from odoo.addons.styd_odoo_bridge.models import bridge_channel_protocol as proto
        self.patch(proto, "statement_timeout_ms", lambda timeout_ms=None: 200)
        orm_class = type(self.env["styd.odoo.bridge.orm"])
        real = orm_class._orm_search_read

        def slow_read(orm, *args, **kwargs):
            if kwargs.get("model") == "res.partner":
                orm.env.cr.execute("SELECT pg_sleep(2)", log_exceptions=False)
            return real(orm, *args, **kwargs)

        self.patch(orm_class, "_orm_search_read", slow_read)
        for mode in ("sudo", "reporting_user", "per_member"):
            member = None
            if mode == "per_member":
                self.per_member()
                member = self.rep_a
            self.set_mode(mode)
            self.set_owner(self.rep_a)
            answer = self.call(SEARCH_READ, {"model": "res.partner", "fields": ["name"], "limit": 1}, member=member)
            self.assertRefused(answer, 504, "read_timeout")
            log = self.last_log()
            self.assertEqual((log.reason_code, log.http_status), ("read_timeout", 504))
            self.assertEqual(log.member_uid, 0 if mode == "sudo" else self.rep_a.id, mode)
            self.assertEqual(self.read_orders(member=member)[0], 200, "the next read runs as usual")
        # Any other failure stays orm_error.
        self.patch(orm_class, "_orm_search_read", lambda orm, *a, **k: 1 / 0)
        self.assertRefused(self.read_orders(), 500, "orm_error")

    def test_51_metadata_routes_read_like_business_reads(self):
        """/health, /security/snapshot, /users/directory, /users/search and /capabilities
        run in a read-only transaction with the 19 s statement timeout, as business reads."""
        from odoo.addons.styd_odoo_bridge.models import bridge_channel_protocol as proto
        self.set_owner(self.rep_a)
        Service = type(self.env["styd.odoo.bridge.service"])
        routes = {
            "/styd_bridge/v1/health": "_build_health_payload",
            "/styd_bridge/v1/security/snapshot": "_build_security_snapshot_payload",
            "/styd_bridge/v1/users/directory": "_build_user_directory_snapshot_payload",
            "/styd_bridge/v1/users/search?q=styd": "_build_user_search_payload",
            "/styd_bridge/v1/capabilities": "_build_capability_snapshot_payload",
        }
        seen = {}
        for path, method in routes.items():
            def probe(service, *args, _real=getattr(Service, method), _path=path, **kwargs):
                service.env.cr.execute("SHOW transaction_read_only")
                read_only = service.env.cr.fetchone()[0]
                service.env.cr.execute("SHOW statement_timeout")
                seen[_path] = (read_only, service.env.cr.fetchone()[0])
                return _real(service, *args, **kwargs)
            self.patch(Service, method, probe)
        for path in routes:
            status, body = self.call(path)
            self.assertEqual(status, 200, (path, body))
            self.assertEqual(seen[path], ("on", "19s"), path)
            self.assertEqual(self.last_log(path.split("?")[0]).reason_code, "ok")
        # The timeout answers read_timeout; a write is refused by PostgreSQL.
        self.patch(proto, "statement_timeout_ms", lambda timeout_ms=None: 200)

        def slow(service, *args, **kwargs):
            service.env.cr.execute("SELECT pg_sleep(2)", log_exceptions=False)

        def writes(service, *args, **kwargs):
            service.env.cr.execute("UPDATE ir_config_parameter SET value = value WHERE id = 0", log_exceptions=False)

        self.patch(Service, "_build_capability_snapshot_payload", slow)
        self.assertRefused(self.call("/styd_bridge/v1/capabilities"), 504, "read_timeout")
        log = self.last_log("/styd_bridge/v1/capabilities")
        self.assertEqual((log.reason_code, log.http_status), ("read_timeout", 504))
        self.patch(Service, "_build_security_snapshot_payload", writes)
        self.assertRefused(self.call("/styd_bridge/v1/security/snapshot"), 500, "snapshot_build_failed")
        self.assertEqual(self.call("/styd_bridge/v1/users/directory")[0], 200, "the next read runs as usual")
