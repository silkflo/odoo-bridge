"""0.14: one exact list of secrets, for every read (docs/ANY_INSTALLED_MODEL_0_13.md).

Before, one field name holding a word such as "reset" or "token" refused a whole read.
Now Odoo's own rights decide: a business field is read whatever its name, a real secret
is left out and said ({"hidden": "secret"}) and never refuses the read of the others.
A secret stays refused on every other road: a filter, a sort, a grouping, a sum, a
dotted path, a linked record, a copy of it under another name.

``data/odoo_field_names.json``: every field of Odoo's standard modules (15 to 20) the old
rule refused, with the verdict looked at one by one."""

import json
import os

from odoo import Command, api
from odoo.modules.module import get_module_path
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.styd_odoo_bridge.models import bridge_channel_executor as ex
from odoo.addons.styd_odoo_bridge.models import bridge_orm_any as anym
from odoo.addons.styd_odoo_bridge.models.bridge_orm import ORM_MODEL_ALLOWLIST, StydOrmError

from .channel_common import GROUPS
from .test_any_model_0_13 import _as_json, bank_field, grant_read

SECRET = "styd-0-14-fictional-secret-never-shown"
IBAN = "BE71 0961 2345 6769"
OLD_WORDS = ("password", "passwd", "token", "api_key", "secret", "oauth", "reset", "signup", "auth")
# In the file under "secret" with their whole model; no credential: links and a count.
NO_CREDENTIAL = {"payment.provider.payment_token_ids", "payment.provider.token_count",
                 "payment.provider.token_inline_form_view_id"}


def field_names():
    path = os.path.join(get_module_path("styd_odoo_bridge"), "tests", "data", "odoo_field_names.json")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def split(full):
    model, _dot, name = full.rpartition(".")
    return model, name


@tagged("post_install", "-at_install")
class TestFieldNames(TransactionCase):
    """The names themselves: nothing is created."""

    def setUp(self):
        super().setUp()
        self.orm = self.env["styd.odoo.bridge.orm"]
        self.names = field_names()

    def kind(self, model, name):
        return self.orm._orm_hidden_kind(model, self.env[model]._fields[name])

    def test_01_business_fields_are_read(self):
        self.assertGreater(len(self.names["read"]), 80)
        for entry in self.names["read"]:
            model, name = split(entry["f"])
            self.assertFalse(anym.is_listed_secret(model, name), entry["f"])
            if model in self.env and name in self.env[model]._fields and not anym.never_read_model(model):
                self.assertNotEqual(self.kind(model, name), anym.HIDDEN_SECRET, entry["f"])

    def test_02_secrets_are_hidden(self):
        """By the list alone, or by the group Odoo gives them (Settings only)."""
        self.assertGreater(len(self.names["secret"]), 200)
        for entry in self.names["secret"]:
            model, name = split(entry["f"])
            if entry["f"] in NO_CREDENTIAL or anym.never_read_model(model):
                continue
            if entry["g"] != ["base.group_system"]:
                self.assertTrue(anym.is_listed_secret(model, name), entry["f"])
            if model in self.env and name in self.env[model]._fields:
                self.assertEqual(self.kind(model, name), anym.HIDDEN_SECRET, entry["f"])
                self.assertTrue(self.orm._orm_refused_name(model, name), entry["f"])

    def test_03_no_name_refuses_a_read(self):
        """Every field of this database whose name holds one of the old words: named with
        another one, the read is never refused for it."""
        seen = 0
        for model in sorted(ORM_MODEL_ALLOWLIST):
            if model not in self.env:
                continue
            meta = self.env[model].fields_get()
            hidden = self.orm._orm_any_hidden(model, meta)
            for name in meta:
                if not any(word in name for word in OLD_WORDS):
                    continue
                seen += 1
                if meta[name]["type"] in self.orm.RETURNABLE_FIELD_TYPES or name in hidden:
                    self.assertEqual(self.orm._orm_validate_fields(meta, ["id", name], model=model), ["id", name])
        self.assertTrue(seen)

    def test_04_a_secret_by_its_name_alone(self):
        """What the list says of a name, without the field: other names stay business."""
        for model, name in (("res.users", "google_calendar_rtoken"), ("pos.payment.method", "passkey"),
                            ("payment.provider", "worldline_api_secret"), ("website", "twitter_api_secret"),
                            ("res.config.settings", "pad_key"), ("x_any_model", "access_token"),
                            ("x_any_model", "x_api_key"), (None, "password")):
            self.assertTrue(anym.is_listed_secret(model, name), (model, name))
        for model, name in (("res.partner", "x_reset_date"), ("account.payment", "payment_token_id"),
                            ("res.partner", "signup_type"), ("res.users", "oauth_uid"),
                            ("x_any_model", "author_id"), ("x_any_model", "passkey"), ("x_any_model", "secret_santa")):
            self.assertFalse(anym.is_listed_secret(model, name), (model, name))
        self.assertTrue(anym.never_read_model("res.users.identitycheck"))


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestSecretRoads(TransactionCase):
    """A contact with one business field named like a secret and one real secret, read on every
    road: over the channel (own rights) and by the token routes (sudo), with and without
    "rules": "owner_v1"."""

    def setUp(self):
        super().setUp()
        model = self.env["ir.model"].search([("model", "=", "res.partner")])
        Fields = self.env["ir.model.fields"].sudo()

        def field(name, ttype="char", **extra):
            Fields.create(dict({"model_id": model.id, "name": name, "field_description": name,
                                "ttype": ttype, "state": "manual"}, **extra))

        field("x_reset_count", "integer")
        field("x_token_note")
        field("x_api_key")
        field("x_file", "binary")
        field("x_bank_id", "many2one", relation="res.partner.bank")
        # A copy of the secret under a name that says nothing, on the same model.
        field("x_code_of_parent", related="parent_id.x_api_key", store=False, readonly=True)
        field("x_iban_of_bank", related="x_bank_id.%s" % bank_field(self.env), store=False, readonly=True)
        company = self.env.company.partner_id
        self.bank = self.env["res.partner.bank"].sudo().create({bank_field(self.env): IBAN, "partner_id": company.id})
        Partner = self.env["res.partner"].sudo()
        self.parent = Partner.create({"name": "STYD 0.14 parent", "is_company": True, "x_api_key": SECRET})
        self.partner = Partner.create({
            "name": "STYD 0.14 contact", "parent_id": self.parent.id, "x_reset_count": 7, "x_token_note": "blue",
            "x_api_key": SECRET, "x_bank_id": self.bank.id, "x_file": "ZmljdGlvbmFs"})
        self.env.flush_all() if hasattr(self.env, "flush_all") else self.env["base"].flush()
        readers = self.env["res.groups"].create({"name": "STYD 0.14 readers"})
        grant_read(self.env, "res.partner.bank", readers)
        self.reader = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "STYD 0.14 reader", "login": "styd014_reader",
            GROUPS: [Command.set([self.env.ref("base.group_user").id, readers.id])]})
        self.domain = [["id", "=", self.partner.id]]

    def roads(self, op, args):
        """[(road, status, body)] of the same question on the four roads."""
        out = []
        env = api.Environment(self.cr, self.reader.id, ex.member_context(self.reader))
        orm = self.env["styd.odoo.bridge.orm"].sudo()
        for rules in (None, "owner_v1"):
            asked = dict(args, model="res.partner")
            if rules:
                asked["rules"] = rules
            status, body, _rows, _detail = ex._run_member_op(env, op, asked, self.env.ref("base.user_admin").id)
            out.append((("channel", rules), status, _as_json(body)))
            method = orm._orm_search_read if op == "orm.search_read" else orm._orm_read_group
            try:
                body = _as_json(method("res.partner", **dict(args, rules=rules)))
                out.append((("token", rules), 200, body))
            except StydOrmError as exc:
                out.append((("token", rules), exc.status, {"error": exc.code}))
        for road, _status, body in out:
            text = json.dumps(body)
            for leak in (SECRET, "0961", "ZmljdGlvbmFs"):
                self.assertNotIn(leak, text, (road, args))
        return out

    def answered(self, op, args):
        out = self.roads(op, args)
        for road, status, body in out:
            self.assertEqual(status, 200, (road, args, body))
        return out

    def refused(self, op, args):
        """A 400 that says why (a field that is not stored can be refused for that first)."""
        for road, status, body in self.roads(op, args):
            self.assertEqual(status, 400, (road, args, body))
            self.assertIn(body.get("error"), ("field_not_allowed", "order_invalid"), (road, args, body))
            self.assertFalse(set(body) & {"records", "groups", "count"}, (road, args, body))

    def test_01_named_with_others(self):
        """One secret among the fields asked: the others are given, the secret is said."""
        for road, _status, body in self.answered("orm.search_read", {
                "domain": self.domain,
                "fields": ["name", "x_reset_count", "x_token_note", "x_api_key", "x_code_of_parent", "x_file",
                           "x_bank_id", "x_iban_of_bank"]}):
            row = body["records"][0]
            self.assertEqual((row["name"], row["x_reset_count"], row["x_token_note"]),
                             ("STYD 0.14 contact", 7, "blue"), road)
            self.assertEqual(row["x_api_key"], {"hidden": "secret"}, road)
            self.assertEqual(row["x_code_of_parent"], {"hidden": "secret"}, road)
            self.assertEqual(row["x_file"]["hidden"], "file", road)
            self.assertEqual(row["x_bank_id"], [self.bank.id, "****6769"], road)
            self.assertEqual(row["x_iban_of_bank"], "****6769", road)

    def test_02_only_a_secret(self):
        """Nothing but a secret asked: the record's id and the marker, never "every field"."""
        for road, _status, body in self.answered("orm.search_read", {"domain": self.domain, "fields": ["x_api_key"]}):
            self.assertEqual(body["records"], [{"id": self.partner.id, "x_api_key": {"hidden": "secret"}}], road)

    def test_03_nothing_named(self):
        orm = self.env["styd.odoo.bridge.orm"].sudo()
        for rules in (None, "owner_v1"):
            row = _as_json(orm._orm_search_read("res.partner", domain=self.domain, rules=rules))["records"][0]
            self.assertEqual((row["x_reset_count"], row["x_token_note"]), (7, "blue"), rules)
            text = json.dumps(row)
            for leak in (SECRET, "0961", "ZmljdGlvbmFs"):
                self.assertNotIn(leak, text, rules)

    def test_04_business_names_on_every_road(self):
        for road, _status, body in self.answered("orm.search_read", {
                "fields": ["name"], "domain": self.domain + [["x_reset_count", ">", 6], ["x_token_note", "=", "blue"]],
                "order": "x_reset_count desc"}):
            self.assertEqual(body["count"], 1, road)
        for road, _status, body in self.answered("orm.read_group", {
                "domain": self.domain, "group_by": ["x_token_note"], "aggregates": ["x_reset_count:sum"]}):
            self.assertEqual((body["groups"][0]["x_token_note"], body["groups"][0]["x_reset_count"]), ("blue", 7), road)

    def test_05_secret_in_a_filter(self):
        for name in ("x_api_key", "x_code_of_parent", "x_iban_of_bank", "x_file"):
            for operator, value in (("=", SECRET), ("ilike", "styd"), ("!=", False), ("in", [SECRET])):
                self.refused("orm.search_read", {"fields": ["name"], "domain": self.domain + [[name, operator, value]]})
        self.refused("orm.read_group", {"domain": [["x_api_key", "!=", False]], "group_by": ["x_token_note"]})

    def test_06_secret_in_a_sort_a_group_a_sum(self):
        for name in ("x_api_key", "x_code_of_parent", "x_iban_of_bank"):
            self.refused("orm.search_read", {"fields": ["name"], "domain": self.domain, "order": "%s asc" % name})
            self.refused("orm.read_group", {"domain": self.domain, "group_by": [name]})
            for func in ("max", "min", "sum", "count_distinct"):
                self.refused("orm.read_group", {"domain": self.domain, "group_by": ["x_token_note"],
                                                "aggregates": ["%s:%s" % (name, func)]})

    def test_07_secret_through_a_linked_record(self):
        for path in ("parent_id.x_api_key", "x_bank_id.%s" % bank_field(self.env), "user_ids.password"):
            self.refused("orm.search_read", {"fields": ["name", path], "domain": self.domain})
            self.refused("orm.search_read", {"fields": ["name"], "domain": [[path, "ilike", "a"]]})
            self.refused("orm.read_group", {"domain": self.domain, "group_by": [path]})
        # A bank account looked up by text: Odoo would answer from its number.
        for operator, value in (("ilike", "0961"), ("=", IBAN), ("in", [IBAN]), ("not ilike", "0961")):
            for name in ("x_bank_id", "bank_ids"):
                for road, status, body in self.roads("orm.search_read", {
                        "fields": ["name"], "domain": self.domain + [[name, operator, value]]}):
                    self.assertEqual((status, body["error"]), (400, "field_not_allowed"), (road, name, operator))
        for road, _status, body in self.answered("orm.search_read", {
                "fields": ["name"], "domain": self.domain + [["x_bank_id", "=", self.bank.id]]}):
            self.assertEqual(body["count"], 1, road)

    def test_08_groups_name_a_bank_account_by_its_last_4(self):
        for road, _status, body in self.answered("orm.read_group", {"domain": self.domain, "group_by": ["x_bank_id"]}):
            self.assertEqual(body["groups"][0]["x_bank_id"], [self.bank.id, "****6769"], road)

    def test_09_fields_route_says_it(self):
        env = api.Environment(self.cr, self.reader.id, ex.member_context(self.reader))
        for rules in ({}, {"rules": "owner_v1"}):
            status, body, _rows, _detail = ex._run_member_op(
                env, "orm.fields", dict({"model": "res.partner"}, **rules), self.env.ref("base.user_admin").id)
            self.assertEqual(status, 200)
            described = {f["name"]: f for f in _as_json(body)["fields"]}
            self.assertNotIn("hidden", described["x_reset_count"], rules)
            for name in ("x_api_key", "x_code_of_parent"):
                self.assertEqual((described[name]["hidden"], described[name]["groupable"]), ("secret", False), rules)
            self.assertEqual(described["x_iban_of_bank"]["hidden"], "last4", rules)

    def test_10_a_user_secrets(self):
        """res.users, outside the listed models: the calendar tokens and the password."""
        for fields in (["login", "password"], ["login", "google_calendar_rtoken"], ["login", "signup_token"]):
            if fields[1] not in self.env["res.users"]._fields:
                continue
            env = api.Environment(self.cr, self.reader.id, ex.member_context(self.reader))
            args = {"model": "res.users", "fields": fields, "domain": [["id", "=", self.reader.id]]}
            status, body, _rows, _detail = ex._run_member_op(env, "orm.search_read", args,
                                                             self.env.ref("base.user_admin").id)
            row = _as_json(body)["records"][0]
            self.assertEqual((status, row["login"]), (200, "styd014_reader"))
            # (Odoo 15 gives this user no such field at all: Odoo's own refusal is said.)
            self.assertIn(row[fields[1]], ({"hidden": "secret"}, {"hidden": "odoo_access_denied"}), fields)
