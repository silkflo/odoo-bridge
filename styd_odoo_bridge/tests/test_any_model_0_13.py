"""0.13: every installed model the reading Odoo user can read (docs/ANY_INSTALLED_MODEL_0_13.md).

A model outside the 0.12 allow-list is read with the reader's own Odoo rights (the
member over the channel, the reporting user on the token path), never with sudo;
Odoo's access rights and record rules decide; only secrets are hidden, as markers.
The allow-listed models answer exactly as in 0.12.

Default tests create no record. The deep classes create two custom models (as Odoo
Studio or Settings > Technical would: manual ``x_`` models) and made-up records."""

import base64
import hashlib
import json

from odoo import Command, api
from odoo.tests import tagged
from odoo.tests.common import HttpCase, TransactionCase

from odoo.addons.styd_odoo_bridge.models import bridge_channel_executor as ex
from odoo.addons.styd_odoo_bridge.models import bridge_discuss_v2 as v2
from odoo.addons.styd_odoo_bridge.models import bridge_orm_any as anym
from odoo.addons.styd_odoo_bridge.models.bridge_orm import (
    ORM_HR_MODELS, ORM_MODEL_ALLOWLIST, ORM_READ_CAPABILITIES, ORM_RETURNABLE_FIELD_TYPES, StydOrmError,
    _json_default, orm_servable_models,
)

from .channel_common import GROUPS

OWNER_ICP = "styd_odoo_bridge.connector_owner_user_id"
SECRET_VALUE = "styd-0-13-fictional-secret-never-shown"


def bank_field(env):
    """The bank account number field: acc_number up to 19, account_number from 20."""
    return "account_number" if "account_number" in env["res.partner.bank"]._fields else "acc_number"


def file_field(env):
    """An attachment's content: datas up to 19, raw from 20."""
    return "datas" if "datas" in env["ir.attachment"]._fields else "raw"


def _as_json(value):
    return json.loads(json.dumps(value, default=_json_default))


# ---------------------------------------------------------------------------
# default: the rules themselves (nothing is created)
# ---------------------------------------------------------------------------
@tagged("post_install", "-at_install")
class TestAnyModelRules(TransactionCase):
    def setUp(self):
        super().setUp()
        self.orm = self.env["styd.odoo.bridge.orm"]

    def test_01_capability_flag(self):
        self.assertIn("any_installed_model_v1", ORM_READ_CAPABILITIES)
        service = self.env["styd.odoo.bridge.service"]
        self.assertIn("any_installed_model_v1", service._build_health_payload()["supported_features"])
        self.assertIn("any_installed_model_v1", service._build_health_payload(token_path=True)["supported_features"])

    def test_02_short_whole_word_list(self):
        secret = ("password", "new_password", "new_passwd", "client_secret", "cal_client_secret", "api_key",
                  "x_api_key", "private_key", "smtp_ssl_private_key", "access_token", "google_gmail_access_token",
                  "refresh_token", "signup_token", "totp_secret", "oauth_access_token", "reset_password",
                  "api_key_duration")
        for name in secret:
            self.assertTrue(self.orm._orm_is_forbidden_field(name), name)
        business = ("require_signature", "signature", "share", "partner_share", "payment_token_id",
                    "payment_token_count", "token_id", "tokenize", "support_tokenization", "has_iban_warning",
                    "cost_share", "delay_pass", "key", "keys", "grouping_key", "author_id", "authorized_transaction_ids",
                    "signup_type", "portal_allow_api_keys", "secret",
                    "access_url", "access_warning", "name", "amount_total", "x_passport_number")
        for name in business:
            self.assertFalse(self.orm._orm_is_forbidden_field(name), name)

    def test_03_business_fields_of_this_database_are_not_matched(self):
        """On every allow-listed model installed here, the whole-word list matches only
        portal links and signup tokens: no business field."""
        for model in sorted(ORM_MODEL_ALLOWLIST):
            if model not in self.env:
                continue
            matched = {f for f in self.env[model]._fields if self.orm._orm_is_forbidden_field(f)}
            self.assertLessEqual(matched, {"access_token", "signup_token"}, model)
        if "sale.order" in self.env:
            self.assertIsNone(anym.hidden_kind("sale.order", self.env["sale.order"]._fields["require_signature"]))

    def test_04_closed_models(self):
        for model in ("ir.config_parameter", "res.users.apikeys", "styd.odoo.bridge.pairing",
                      "styd.odoo.bridge.member.key", "hr.employee", "hr.contract", "resource.calendar"):
            with self.assertRaises(StydOrmError) as ctx:
                self.orm._orm_check_model(model)
            self.assertEqual(ctx.exception.code, "model_not_allowed", model)
        for model in ("res.users.identitycheck", "base.module.update"):  # wizards
            if model in self.env:
                with self.assertRaises(StydOrmError) as ctx:
                    self.orm._orm_check_model(model)
                self.assertEqual(ctx.exception.code, "model_not_allowed", model)
        with self.assertRaises(StydOrmError) as ctx:
            self.orm._orm_check_model("x_styd_no_such_model")
        self.assertEqual(ctx.exception.code, "model_not_installed")
        for model in ("res.users", "res.groups", "ir.module.module", "ir.cron", "res.partner.bank"):
            self.orm._orm_check_model(model)

    def test_05_secret_fields_by_model(self):
        users = self.env["res.users"]._fields
        for name in ("password", "new_password", "api_key_ids", "signup_token", "signup_url"):
            if name in users:
                self.assertEqual(anym.hidden_kind("res.users", users[name]), anym.HIDDEN_SECRET, name)
        for name in ("login", "name", "signature", "share"):
            self.assertIsNone(anym.hidden_kind("res.users", users[name]), name)
        self.assertEqual(anym.hidden_kind("ir.mail_server", self.env["ir.mail_server"]._fields["smtp_pass"]),
                         anym.HIDDEN_SECRET)
        self.assertEqual(anym.hidden_kind("ir.cron", self.env["ir.cron"]._fields["code"]), anym.HIDDEN_CODE)
        self.assertEqual(anym.hidden_kind("ir.actions.server", self.env["ir.actions.server"]._fields["code"]),
                         anym.HIDDEN_CODE)
        bank = self.env["res.partner.bank"]._fields
        self.assertEqual(anym.hidden_kind("res.partner.bank", bank[bank_field(self.env)]), anym.HIDDEN_LAST4)
        self.assertEqual(anym.hidden_kind("ir.attachment", self.env["ir.attachment"]._fields["access_token"]),
                         anym.HIDDEN_SECRET)
        self.assertEqual(anym.hidden_kind("ir.attachment", self.env["ir.attachment"]._fields[file_field(self.env)]),
                         anym.HIDDEN_FILE)
        self.assertEqual(anym.last4("BE71 0961 2345 6769"), "****6769")
        self.assertEqual(anym.last4("123"), "****")
        for model in ("payment.provider", "payment.acquirer"):
            if model in self.env:
                for fname, field in self.env[model]._fields.items():
                    if anym.SYSTEM_GROUP in anym.field_groups(field):
                        self.assertEqual(anym.hidden_kind(model, field), anym.HIDDEN_SECRET, fname)

    def test_06_listed_models_keep_the_0_12_rule(self):
        """The allow-listed models keep their 0.12 field rule: a read naming no field
        returns exactly the 0.12 set, and no hidden marker ever appears there."""
        orm = self.orm
        meta = self.env["res.partner"].fields_get()
        expected = [f for f, info in meta.items()
                    if not orm._orm_is_listed_forbidden_field(f) and info.get("type") in ORM_RETURNABLE_FIELD_TYPES]
        self.assertEqual(orm._orm_validate_fields(meta, None, model="res.partner"), expected)
        for name in ("signup_token", "access_token", "oauth_uid"):
            if name in meta:
                with self.assertRaises(StydOrmError):
                    orm._orm_validate_fields(meta, [name], model="res.partner")

    def test_07_discuss_links_follow_the_rule(self):
        servable = orm_servable_models(self.env)
        for model in ("res.partner", "res.users", "ir.module.module"):
            self.assertTrue(v2.link_model_allowed(model, servable, ORM_HR_MODELS), model)
        for model in ("ir.config_parameter", "res.users.apikeys", "hr.employee", "hr.employee.public",
                      "styd.discuss.question", "account.analytic.line", 42, None):
            self.assertFalse(v2.link_model_allowed(model, servable, ORM_HR_MODELS), model)

    def test_08_file_size_is_only_a_size(self):
        """A file comes back as its size only ("22.00 bytes"), never its content, even if
        Odoo hands back the content instead of the size."""
        for value, size in (("22.00 bytes", "22.00 bytes"), (b"1.50 Kb", "1.50 Kb"), (b"3.00 Mb", "3.00 Mb"),
                            ("ZmljdGlvbmFsIGZpbGUgY29udGVudA==", None), (b"ZmljdGlvbmFs", None),
                            (b"\x89PNG\r\n", None), (12, None), (None, None), ("x" * 40, None)):
            self.assertEqual(anym.file_size(value), size, value)

# ---------------------------------------------------------------------------
# deep: two custom models, readers with and without Odoo rights
# ---------------------------------------------------------------------------
def grant_read(env, model, group, domain=None, name="STYD 0.13 read"):
    """Read access on ``model`` for ``group`` (and, with ``domain``, only on those records):
    ir.model.access + ir.rule on 15 to 19, one ir.access with a domain on 20."""
    model_id = env["ir.model"]._get_id(model)
    if "ir.access" in env:
        vals = {"name": name, "model_id": model_id, "group_id": group.id, "operation": "r"}
        if domain:
            vals["domain"] = repr(domain)
        return env["ir.access"].sudo().create(vals)
    env["ir.model.access"].sudo().create({
        "name": name, "model_id": model_id, "group_id": group.id,
        "perm_read": True, "perm_write": False, "perm_create": False, "perm_unlink": False})
    if domain:
        env["ir.rule"].sudo().create({
            "name": name, "model_id": model_id, "groups": [Command.set([group.id])],
            "domain_force": repr(domain), "perm_read": True, "perm_write": True, "perm_create": True,
            "perm_unlink": True})


class AnyModelCase:
    def setUp(self):
        super().setUp()
        Model = self.env["ir.model"].sudo()
        Model.create({"name": "STYD 0.13 Other", "model": "x_styd_other", "state": "manual",
                      "field_id": [Command.create({"name": "x_name", "field_description": "Name",
                                                   "ttype": "char", "state": "manual"})]})
        Model.create({"name": "STYD 0.13 Widget", "model": "x_styd_widget", "state": "manual", "field_id": [
            Command.create({"name": "x_name", "field_description": "Name", "ttype": "char", "state": "manual"}),
            Command.create({"name": "x_amount", "field_description": "Amount", "ttype": "float", "state": "manual"}),
            Command.create({"name": "x_day", "field_description": "Day", "ttype": "date", "state": "manual"}),
            Command.create({"name": "x_done", "field_description": "Done", "ttype": "boolean", "state": "manual"}),
            Command.create({"name": "x_notes", "field_description": "Notes", "ttype": "text", "state": "manual"}),
            Command.create({"name": "x_partner_id", "field_description": "Partner", "ttype": "many2one",
                            "relation": "res.partner", "state": "manual"}),
            Command.create({"name": "x_other_id", "field_description": "Other", "ttype": "many2one",
                            "relation": "x_styd_other", "state": "manual"}),
            Command.create({"name": "x_other_ids", "field_description": "Others", "ttype": "many2many",
                            "relation": "x_styd_other", "relation_table": "x_styd_widget_other_rel",
                            "column1": "widget_id", "column2": "other_id", "state": "manual"}),
            Command.create({"name": "x_bank_id", "field_description": "Bank account", "ttype": "many2one",
                            "relation": "res.partner.bank", "state": "manual"}),
            Command.create({"name": "x_file", "field_description": "File", "ttype": "binary", "state": "manual"}),
            Command.create({"name": "x_api_key", "field_description": "API key", "ttype": "char",
                            "state": "manual"}),
            Command.create({"name": "x_iban", "field_description": "IBAN", "ttype": "char", "state": "manual"}),
        ]})
        Users = self.env["res.users"].with_context(no_reset_password=True)
        internal = self.env.ref("base.group_user")
        self.readers = self.env["res.groups"].create({"name": "STYD 0.13 custom readers"})

        def new_user(login, groups):
            return Users.create({"name": "STYD 0.13 %s" % login, "login": "styd013_%s" % login,
                                 GROUPS: [Command.set([g.id for g in groups])]})

        self.reader = new_user("reader", [internal, self.readers])
        self.outsider = new_user("outsider", [internal])
        grant_read(self.env, "x_styd_widget", self.readers, [("x_name", "!=", "STYD hidden")])
        grant_read(self.env, "x_styd_other", self.readers, [("x_name", "!=", "STYD other hidden")])
        grant_read(self.env, "res.partner.bank", self.readers)
        Other = self.env["x_styd_other"].sudo()
        self.other_a = Other.create({"x_name": "STYD other A"})
        self.other_hidden = Other.create({"x_name": "STYD other hidden"})
        self.bank = self.env["res.partner.bank"].sudo().create({
            bank_field(self.env): "BE71 0961 2345 6769", "partner_id": self.env.company.partner_id.id})
        Widget = self.env["x_styd_widget"].sudo()
        self.w1 = Widget.create({
            "x_name": "STYD visible", "x_amount": 10.0, "x_day": "2026-03-10", "x_done": True, "x_notes": "note",
            "x_partner_id": self.env.company.partner_id.id, "x_other_id": self.other_a.id,
            "x_other_ids": [Command.set([self.other_a.id, self.other_hidden.id])], "x_bank_id": self.bank.id,
            "x_file": base64.b64encode(b"fictional file content").decode(), "x_api_key": SECRET_VALUE,
            "x_iban": "FR76 3000 6000 0112 3456 7890 189"})
        self.w2 = Widget.create({"x_name": "STYD hidden", "x_amount": 5.0, "x_api_key": SECRET_VALUE})
        self.w3 = Widget.create({"x_name": "STYD visible 2", "x_amount": 7.0, "x_other_id": self.other_hidden.id})
        self.env.flush_all() if hasattr(self.env, "flush_all") else self.env["base"].flush()
        self.icp = self.env["styd.odoo.bridge.service"]
        # Odoo itself: the reader sees w1 and w3 (the rule hides w2); sudo sees all three.
        visible = self.env["x_styd_widget"].with_user(self.reader).search([("x_name", "like", "STYD")])
        self.assertEqual(set(visible.ids), {self.w1.id, self.w3.id})
        self.assertEqual(Widget.search_count([("x_name", "like", "STYD")]), 3)

    def member(self, user, op, args):
        env = api.Environment(self.cr, user.id, ex.member_context(user))
        status, body, _rows, _detail = ex._run_member_op(env, op, args, self.env.ref("base.user_admin").id)
        return status, _as_json(body)

    def set_owner(self, user):
        self.icp._icp_set(OWNER_ICP, str(user.id) if user else "")

    def http_orm(self):
        return self.env["styd.odoo.bridge.orm"].sudo()


WIDGET_FIELDS = ["x_name", "x_amount", "x_day", "x_done", "x_partner_id", "x_other_id", "x_other_ids", "x_bank_id",
                 "x_file", "x_api_key", "x_iban"]


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestAnyModel(AnyModelCase, TransactionCase):
    def check_widgets(self, body):
        self.assertEqual({r["id"] for r in body["records"]}, {self.w1.id, self.w3.id}, "the record rule applies")
        self.assertEqual(body["count"], 2)
        rows = {r["id"]: r for r in body["records"]}
        w1, w3 = rows[self.w1.id], rows[self.w3.id]
        self.assertEqual(w1["x_name"], "STYD visible")
        self.assertEqual(w1["x_amount"], 10.0)
        self.assertEqual(w1["x_done"], True)
        self.assertEqual(w1["x_other_id"], [self.other_a.id, "STYD other A"])
        self.assertEqual(w3["x_other_id"], [self.other_hidden.id, None], "id only: the reader may not read it")
        # The links Odoo itself gives this reader (up to 19: every id; from 20 Odoo leaves out
        # the ones the reader may not read); a linked record the reader may not read has no name.
        linked = self.env["x_styd_widget"].with_user(self.reader).browse(self.w1.id).read(
            ["x_other_ids"], load=None)[0]["x_other_ids"]
        self.assertIn(self.other_a.id, linked)
        self.assertEqual(w1["x_other_ids"], {"count": len(linked), "records": [
            [i, "STYD other A" if i == self.other_a.id else None] for i in linked]})
        self.assertEqual(w1["x_bank_id"], [self.bank.id, "****6769"])
        self.assertEqual(w1["x_api_key"], {"hidden": "secret"})
        self.assertEqual(w1["x_iban"], "****0189")
        self.assertEqual(w1["x_file"]["hidden"], "file")
        self.assertTrue(w1["x_file"]["size"])
        self.assertEqual(w3["x_file"], False)
        text = json.dumps(body)
        for leak in (SECRET_VALUE, "fictional file content", "ZmljdGlvbmFs", "6000 0112", "0961 2345",
                     "STYD hidden"):
            self.assertNotIn(leak, text)

    def test_01_member_reads_with_own_rights_never_sudo(self):
        status, body = self.member(self.reader, "orm.search_read", {
            "model": "x_styd_widget", "fields": WIDGET_FIELDS, "domain": [["x_name", "like", "STYD"]]})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["access_mode"], "member_rights")
        self.check_widgets(body)
        status, body = self.member(self.reader, "orm.read_group", {
            "model": "x_styd_widget", "domain": [["x_name", "like", "STYD"]], "group_by": ["x_other_id"],
            "aggregates": ["x_amount:sum"]})
        self.assertEqual(status, 200, body)
        self.assertEqual(sum(g["x_amount"] for g in body["groups"]), 17.0, "w2 (5.0) is hidden by the rule")
        names = {tuple(g["x_other_id"]) if g["x_other_id"] else False: g["x_amount"] for g in body["groups"]}
        self.assertEqual(names, {(self.other_a.id, "STYD other A"): 10.0, (self.other_hidden.id, None): 7.0})

    def test_02_reporting_user_on_the_token_path(self):
        self.set_owner(self.reader)
        orm = self.http_orm()
        for mode in ({}, {"owner_rights": True}):
            body = _as_json(orm._orm_search_read("x_styd_widget", fields=WIDGET_FIELDS,
                                                 domain=[["x_name", "like", "STYD"]], **mode))
            self.check_widgets(body)
        from odoo.addons.styd_odoo_bridge.controllers.bridge_api import TokenReadPlan
        self.assertEqual(TokenReadPlan("sudo").access_mode("x_styd_widget"), "owner_rights")
        self.assertEqual(TokenReadPlan("sudo").access_mode("res.partner"), "sudo_company_scoped")

    def test_03_refused_by_odoo(self):
        status, body = self.member(self.outsider, "orm.search_read", {"model": "x_styd_widget", "fields": ["x_name"]})
        self.assertEqual((status, body["error"]), (403, "odoo_access_denied"))
        self.assertNotIn("records", body)
        for op, args in (("orm.read_group", {"model": "x_styd_widget", "group_by": []}),
                         ("orm.fields", {"model": "x_styd_widget"})):
            status, body = self.member(self.outsider, op, args)
            self.assertEqual((status, body["error"]), (403, "odoo_access_denied"), op)
        self.set_owner(self.outsider)
        with self.assertRaises(StydOrmError) as ctx:
            self.http_orm()._orm_search_read("x_styd_widget", fields=["x_name"])
        self.assertEqual((ctx.exception.code, ctx.exception.status), ("odoo_access_denied", 403))

    def test_04_never_sudo(self):
        """A read outside the allow-list never runs as the superuser: an env with sudo is refused."""
        sudo_orm = self.env["styd.odoo.bridge.orm"].sudo()
        with self.assertRaises(StydOrmError) as ctx:
            sudo_orm._orm_search_read("x_styd_widget", fields=["x_name"], member_rights=True)
        self.assertEqual(ctx.exception.code, "model_not_allowed")
        self.set_owner(self.env["res.users"].browse(1))
        with self.assertRaises(StydOrmError) as ctx:
            self.http_orm()._orm_search_read("x_styd_widget", fields=["x_name"])
        self.assertEqual(ctx.exception.code, "model_not_allowed")

    def test_05_fields_and_hidden_kinds(self):
        status, body = self.member(self.reader, "orm.fields", {"model": "x_styd_widget"})
        self.assertEqual(status, 200, body)
        by_name = {f["name"]: f for f in body["fields"]}
        self.assertEqual(by_name["x_api_key"]["hidden"], "secret")
        self.assertEqual(by_name["x_file"]["hidden"], "file")
        self.assertEqual(by_name["x_iban"]["hidden"], "last4")
        self.assertNotIn("hidden", by_name["x_name"])
        self.assertEqual(by_name["x_other_ids"]["relation"], "x_styd_other")
        # A hidden field is never filtered, ordered, grouped or summed.
        for args in ({"domain": [["x_api_key", "=", SECRET_VALUE]]}, {"domain": [["x_iban", "ilike", "0189"]]},
                     {"order": "x_api_key asc"}):
            status, body = self.member(self.reader, "orm.search_read", dict(args, model="x_styd_widget",
                                                                            fields=["x_name"]))
            self.assertEqual(status, 400, args)
            self.assertIn(body["error"], ("field_not_allowed", "order_invalid"), args)
        status, body = self.member(self.reader, "orm.read_group", {"model": "x_styd_widget",
                                                                    "group_by": ["x_api_key"]})
        self.assertEqual((status, body["error"]), (400, "field_not_allowed"))
        # A many2many filtered by ids.
        status, body = self.member(self.reader, "orm.search_read", {
            "model": "x_styd_widget", "fields": ["x_name"], "domain": [["x_other_ids", "in", [self.other_a.id]]]})
        self.assertEqual((status, [r["id"] for r in body["records"]]), (200, [self.w1.id]))
        # A read naming no field: the 0.12 returnable types (no file, no many2many), secrets as markers.
        status, body = self.member(self.reader, "orm.search_read", {
            "model": "x_styd_widget", "domain": [["id", "=", self.w1.id]]})
        record = body["records"][0]
        self.assertNotIn("x_file", record)
        self.assertNotIn("x_other_ids", record)
        self.assertEqual(record["x_api_key"], {"hidden": "secret"})

    def test_06_models_list(self):
        status, body = self.member(self.reader, "orm.models", {})
        old = {m["model"] for m in body["models"]}
        self.assertLessEqual(old, ORM_MODEL_ALLOWLIST | ORM_HR_MODELS, "0.12's list without 'installed'")
        status, body = self.member(self.reader, "orm.models", {"installed": True})
        listed = {m["model"]: m["allowed"] for m in body["models"]}
        self.assertTrue(listed["x_styd_widget"])
        self.assertLessEqual(old, set(listed))
        for closed in ("ir.config_parameter", "res.users.apikeys", "styd.odoo.bridge.pairing", "hr.employee"):
            self.assertNotIn(closed, listed)
        status, body = self.member(self.outsider, "orm.models", {"installed": True})
        self.assertFalse({m["model"]: m["allowed"] for m in body["models"]}["x_styd_widget"])

    def test_07_discuss_links(self):
        Question = self.env["styd.discuss.question"]
        refs = [("x_styd_widget", self.w1.id), ("x_styd_widget", self.w2.id), ("ir.config_parameter", 1)]
        self.assertEqual(Question._v2_readable(self.reader, refs), {("x_styd_widget", self.w1.id)})
        self.assertEqual(Question._v2_readable(self.outsider, refs), set())

    def test_08_hr_unchanged(self):
        for model in ("hr.employee", "hr.contract"):
            status, body = self.member(self.env.ref("base.user_admin"), "orm.search_read",
                                       {"model": model, "fields": ["id"]})
            self.assertEqual((status, body["error"]), (400, "model_not_allowed"), model)


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestAnyModelSecrets(TransactionCase):
    """Odoo's own models that hold secrets: every secret hidden, the rest of the read returned."""

    def setUp(self):
        super().setUp()
        self.admin = self.env.ref("base.user_admin")
        self.env["styd.odoo.bridge.service"]._icp_set(OWNER_ICP, str(self.admin.id))
        self.orm = self.env["styd.odoo.bridge.orm"].sudo()

    def read(self, model, fields, domain=None):
        meta = self.env[model].with_user(self.admin).fields_get()
        body = _as_json(self.orm._orm_search_read(model, fields=[f for f in fields if f in meta], domain=domain))
        self.assertNotIn(SECRET_VALUE, json.dumps(body))
        return body["records"]

    def test_01_users(self):
        self.admin.sudo().signature = "<p>STYD 0.13 signature</p>"
        rows = self.read("res.users", ["login", "name", "signature", "password", "new_password", "api_key_ids",
                                       "signup_token", "signup_url", "totp_secret", "oauth_access_token"],
                         [["id", "=", self.admin.id]])
        row = rows[0]
        self.assertEqual(row["login"], self.admin.login)
        self.assertIn("STYD 0.13 signature", row["signature"])
        for name in ("password", "new_password", "api_key_ids", "signup_token", "signup_url", "totp_secret",
                     "oauth_access_token"):
            if name in row:
                self.assertEqual(row[name], {"hidden": "secret"}, name)

    def test_02_mail_server_cron_attachment_bank(self):
        server = self.env["ir.mail_server"].create({"name": "STYD 0.13 server", "smtp_host": "smtp.example.invalid",
                                                     "smtp_user": "styd", "smtp_pass": SECRET_VALUE})
        row = self.read("ir.mail_server", ["name", "smtp_host", "smtp_pass"], [["id", "=", server.id]])[0]
        self.assertEqual((row["name"], row["smtp_pass"]), ("STYD 0.13 server", {"hidden": "secret"}))
        cron = self.env["ir.cron"].search([], limit=1)
        if cron:
            row = self.read("ir.cron", ["name", "code"], [["id", "=", cron.id]])[0]
            self.assertEqual(row["code"], {"hidden": "code"})
        attachment = self.env["ir.attachment"].create({"name": "styd013.txt", "raw": b"fictional",
                                                       "access_token": SECRET_VALUE})
        data = file_field(self.env)
        row = self.read("ir.attachment", ["name", data, "access_token"], [["id", "=", attachment.id]])[0]
        self.assertEqual(row["name"], "styd013.txt")
        self.assertEqual(row["access_token"], {"hidden": "secret"})
        self.assertEqual(row[data]["hidden"], "file")
        number = bank_field(self.env)
        bank = self.env["res.partner.bank"].create({number: "NL91ABNA0417164300",
                                                    "partner_id": self.env.company.partner_id.id})
        row = self.read("res.partner.bank", [number, "sanitized_" + number, "partner_id"],
                        [["id", "=", bank.id]])[0]
        self.assertEqual((row[number], row["sanitized_" + number]), ("****4300", "****4300"))
        self.assertEqual(row["partner_id"][0], self.env.company.partner_id.id)

    def test_03_modules_and_payment(self):
        rows = self.read("ir.module.module", ["name", "state", "shortdesc"], [["name", "=", "base"]])
        self.assertEqual((rows[0]["name"], rows[0]["state"]), ("base", "installed"))
        for model in ("payment.provider", "payment.acquirer"):
            if model not in self.env:
                continue
            meta = self.env[model].with_user(self.admin).fields_get()
            rows = self.read(model, sorted(meta))
            for row in rows:
                for fname in meta:
                    kind = anym.hidden_kind(model, self.env[model]._fields[fname])
                    if kind == anym.HIDDEN_SECRET:
                        self.assertEqual(row[fname], {"hidden": "secret"}, fname)
                self.assertTrue(row["name"])
        if "payment.token" in self.env:
            name = "provider_ref" if "provider_ref" in self.env["payment.token"]._fields else "acquirer_ref"
            self.read("payment.token", ["id", name])

    def test_04_listed_models_byte_for_byte(self):
        """An allow-listed model answers as Odoo's own sudo search_read in the scope's
        companies (the 0.12 answer), with no marker."""
        companies = self.orm._orm_resolve_companies(None)
        fields = ["name", "email", "is_company", "parent_id", "company_id"]
        domain = [["id", "=", self.env.company.partner_id.id]]
        body = _as_json(self.orm._orm_search_read("res.partner", fields=fields, domain=domain))
        expected = self.env["res.partner"].sudo().with_context(allowed_company_ids=companies.ids).search_read(
            ["|", ("company_id", "=", False), ("company_id", "in", companies.ids)] + [tuple(d) for d in domain],
            fields=fields, limit=80)
        self.assertEqual(json.dumps(body["records"], sort_keys=True),
                         json.dumps(_as_json(expected), sort_keys=True))
        self.assertEqual(body.get("access_mode"), None, "the route adds it, unchanged")
        if "sale.order" in self.env:
            meta = self.env["sale.order"].fields_get()
            self.assertIn("require_signature", self.orm._orm_validate_fields(meta, None, model="sale.order"))
            self.orm._orm_search_read("sale.order", fields=["name", "require_signature"], limit=1)


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestAnyModelHttp(HttpCase):
    """End to end through the token routes (made-up token), the legacy sudo mode."""

    TOKEN = "styd-test-token-0-13-fictional-0123456789"

    def setUp(self):
        super().setUp()
        self.icp = self.env["styd.odoo.bridge.service"]
        self.icp._icp_set("styd_odoo_bridge.enabled", "True")
        self.icp._icp_set("styd_odoo_bridge.token_hash", hashlib.sha256(self.TOKEN.encode("utf-8")).hexdigest())
        self.icp._icp_set("styd_odoo_bridge.token", False)
        self.icp._icp_set("styd_odoo_bridge.token_read_mode", "sudo")
        Users = self.env["res.users"].with_context(no_reset_password=True)
        self.plain = Users.create({"name": "STYD 0.13 plain", "login": "styd013_plain",
                                   GROUPS: [Command.set([self.env.ref("base.group_user").id])]})
        self.admin = self.env.ref("base.user_admin")

    def call(self, path, body=None):
        # As STYD sends it: Odoo 15 and 16 hand application/json to JSON-RPC.
        headers = {"Authorization": "Bearer %s" % self.TOKEN, "Content-Type": "text/plain; charset=utf-8"}
        if body is None:
            res = self.url_open(path, headers=headers)
        else:
            res = self.url_open(path, data=json.dumps(body), headers=headers)
        return res.status_code, res.json()

    def test_01_reporting_user_reads_installed_models(self):
        self.icp._icp_set(OWNER_ICP, str(self.admin.id))
        status, body = self.call("/styd_bridge/v1/search-read", {
            "model": "ir.module.module", "fields": ["name", "state"], "domain": [["name", "=", "base"]]})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["access_mode"], "owner_rights")
        self.assertEqual(body["records"][0]["state"], "installed")
        status, body = self.call("/styd_bridge/v1/search-read", {
            "model": "res.users", "fields": ["login", "password"], "domain": [["id", "=", self.admin.id]]})
        self.assertEqual((status, body["records"][0]["password"]), (200, {"hidden": "secret"}))
        status, body = self.call("/styd_bridge/v1/search-read", {"model": "ir.config_parameter", "fields": ["key"]})
        self.assertEqual((status, body["error"]), (400, "model_not_allowed"))
        # Old protocol: an allow-listed model answers as in 0.12.
        status, body = self.call("/styd_bridge/v1/read-group", {"model": "res.partner", "group_by": ["type"]})
        self.assertEqual((status, body["access_mode"]), (200, "sudo_company_scoped"))
        status, body = self.call("/styd_bridge/v1/models")
        self.assertLessEqual({m["model"] for m in body["models"]}, ORM_MODEL_ALLOWLIST)
        status, body = self.call("/styd_bridge/v1/models?installed=1")
        self.assertIn("ir.module.module", {m["model"] for m in body["models"]})

    def test_02_odoo_refusal_is_403(self):
        self.icp._icp_set(OWNER_ICP, str(self.plain.id))
        # Settings' scheduled actions: Odoo gives them to administrators only.
        self.assertFalse(self.env["ir.cron"].with_user(self.plain).has_access("read")
                         if hasattr(self.env["ir.cron"], "has_access")
                         else self.env["ir.cron"].with_user(self.plain).check_access_rights("read", False))
        status, body = self.call("/styd_bridge/v1/search-read", {"model": "ir.cron", "fields": ["name"]})
        self.assertEqual((status, body["ok"], body["error"]), (403, False, "odoo_access_denied"))
        self.assertNotIn("records", body)
