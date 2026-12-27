"""0.14, what the last check before the store found (the same file on Odoo 15 to 20).

- a key among other words, inside an HTML tag or cut by one, or written in a record's name;
- a filter Odoo's own search answers with "every record" (a customer's balance);
- a field Odoo works out for one record at a time; an employee's public card, whole;
- the legacy token mode: project updates and milestones of another company's project."""

import json

from odoo import api
from odoo.exceptions import AccessError
from odoo.release import version_info
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.styd_odoo_bridge.models import bridge_channel_executor as ex
from odoo.addons.styd_odoo_bridge.models import bridge_orm_keys as keys

from .test_hr_read import HrCase
from .test_odoo_decides_0_14 import DEEP, SECRET, RoadsCase, value_of

VERSION = int(version_info[0])
AROUND = (
    '<p><a href="https://shop.test/hook?token=%s">Open</a></p>', '<p><a href="https://shop.test/T0/B0/%s/">x</a></p>',
    '<p title="%s">x</p>', "<p>Live key: %s</p>", "<p>%s</p><p>for the shop</p>", "Live key: %s", "%s\nfor the shop",
    "Shop (%s)")
ORDINARY = (
    "Dr Lee / 12", "Ticket A12, room 4", "See https://example.test/shop/product/office-chair-2026 for 2026",
    '<p style="margin-bottom:0px" class="o_text o_default_font_size" data-oe-version="1.2">Queue 12</p>',
    "PKG-20261224-0042 and PKG-20261225-0043", "Appointment 2026-12-24T10:22:31+07:00 with Dr Lee",
    "<p>Ask the front desk for number <b>42</b></p>")


@tagged("post_install", "-at_install")
class TestKeyAmongWords(TransactionCase):
    def test_01_the_shapes(self):
        for seed in range(1, 40):
            key = value_of("{b62:32}", seed)
            for value in AROUND + ("<p>" + key[:9] + "<b>" + key[9:] + "</b></p>",):
                self.assertTrue(keys.looks_like_key(value.replace("%s", key)), value)
        self.assertTrue(keys.looks_like_key("Our key\n-----BEGIN PRIVATE KEY-----"))
        for value in ORDINARY:
            self.assertFalse(keys.looks_like_key(value), value)


@tagged(*DEEP)
class TestKeysWrittenSomewhere(RoadsCase):
    def setUp(self):
        super().setUp()
        self.key = value_of("{b62:32}", 17)
        for model, name, ttype in (("res.partner", "x_note_secret", "html"), ("res.partner", "x_multi_token", "text"),
                                   ("res.partner.industry", "x_shop_token", "char")):
            self.env["ir.model.fields"].sudo().create({
                "model_id": self.env["ir.model"]._get(model).id, "name": name, "field_description": name,
                "ttype": ttype, "state": "manual"})
        self.user = self.new_user("last")

    def answers(self, method, model, **args):
        for road, (status, body) in self.roads(self.user, method, model, **args):
            self.assertEqual(status, 200, (road, body))
            self.assertNotIn(self.key, json.dumps(body), road)
            yield road, body

    def test_01_a_value(self):
        for value in AROUND:
            name = "x_note_secret" if value.startswith("<") else "x_multi_token"
            partner = self.env["res.partner"].create({"name": "STYD last", name: value.replace("%s", self.key)})
            self.flush()
            row = {"id": partner.id, "name": "STYD last", name: SECRET}
            for road, body in self.answers("_orm_search_read", "res.partner", domain=[["id", "=", partner.id]],
                                           fields=["name", name]):
                self.assertEqual(body["records"], [row], (road, value))
        partner = self.env["res.partner"].create({"name": "STYD last", "x_multi_token": ORDINARY[0]})
        self.flush()
        for road, body in self.answers("_orm_search_read", "res.partner", domain=[["id", "=", partner.id]],
                                       fields=["x_multi_token"]):
            self.assertEqual(body["records"][0]["x_multi_token"], ORDINARY[0], road)

    def test_02_a_name_made_with_the_key(self):
        """A custom module names its shops "Shop (key)": that name is hidden, the others are read."""
        Industry = type(self.env["res.partner.industry"])

        def name_of(record):
            return "Shop (%s)" % record.x_shop_token if record.x_shop_token else record.name

        def compute(records):
            for record in records:
                record.display_name = name_of(record)

        if VERSION >= 17:
            self.patch(Industry, "_compute_display_name", compute)
        else:
            self.patch(Industry, "name_get", lambda records: [(r.id, name_of(r)) for r in records])
        shop, plain = self.env["res.partner.industry"].create(
            [{"name": "STYD shop", "x_shop_token": self.key}, {"name": "STYD plain"}])
        partners = self.env["res.partner"].create(
            [{"name": "STYD last %d" % i, "industry_id": record.id} for i, record in enumerate((shop, plain))])
        self.flush()
        hidden, mine = "hidden: secret", [["id", "in", partners.ids]]
        for road, body in self.answers("_orm_search_read", "res.partner.industry", order="id",
                                       domain=[["id", "in", [shop.id, plain.id]]], fields=["display_name"]):
            self.assertEqual([r["display_name"] for r in body["records"]], [SECRET, "STYD plain"], road)
        for road, body in self.answers("_orm_search_read", "res.partner", domain=mine, order="id",
                                       fields=["industry_id"]):
            self.assertEqual([r["industry_id"] for r in body["records"]],
                             [[shop.id, hidden], [plain.id, "STYD plain"]], road)
        for road, body in self.answers("_orm_read_group", "res.partner", domain=mine, group_by=["industry_id"]):
            self.assertEqual(sorted(g["industry_id"] for g in body["groups"]),
                             [[shop.id, hidden], [plain.id, "STYD plain"]], road)
        # The other records are still found by their name.
        for road, body in self.answers("_orm_search_read", "res.partner", fields=["name"],
                                       domain=mine + [["industry_id", "ilike", "STYD plain"]]):
            self.assertEqual([r["id"] for r in body["records"]], partners[1].ids, road)


@tagged(*DEEP)
class TestAFilterIsNeverEveryRecord(RoadsCase):
    def test_01_the_balance_of_a_customer(self):
        if "credit" not in self.env["res.partner"]._fields:
            self.skipTest("Accounting is not installed")
        user = self.new_user("balance", ["account.group_account_manager", "account.group_account_user"])
        self.flush()
        tried = (("in", [987654321.5]), ("=", 987654321.5), (">", 987654321.5), ("not in", [0]), ("!=", 0))
        refused = set()
        for name in ("credit", "debit"):
            for operator, value in tried:
                for road, (status, body) in self.roads(user, "_orm_read_group", "res.partner",
                                                       domain=[[name, operator, value]]):
                    if status == 200:  # (nobody owes anything here: no record, whatever the operator)
                        self.assertEqual(sum(g["count"] for g in body["groups"]), 0, (road, name, operator))
                    else:
                        self.assertEqual((status, body), (400, "operator_not_allowed"), (road, name, operator))
                        refused.add(operator)
                status, _body = self.ask("channel", user, "_orm_search_read", "res.partner",
                                         domain=[[name, operator, value]])
                self.assertEqual(status, 400 if operator in refused else 200, (name, operator))
        self.assertNotIn(">", refused)

    def test_04_every_record_when_it_is_true(self):
        """Every product costs 0 or more, a new lot holds nothing: that is the answer."""
        if "product.product" not in self.env:
            self.skipTest("Products are not installed")
        product = self.env["product.product"].create({"name": "STYD costs nothing"})
        asked = [("product.product", product.id, "standard_price", ">=", 0)]
        for model in ("stock.lot", "stock.production.lot"):
            if model in self.env:
                lot = self.env[model].create({"name": "STYD lot", "product_id": product.id,
                                              "company_id": self.env.company.id})
                asked.append((model, lot.id, "product_qty", "=", 0))
        user = self.env.ref("base.user_admin")
        self.flush()
        for model, record_id, name, operator, value in asked:
            for road, (status, body) in self.roads(user, "_orm_read_group", model,
                                                   domain=[["id", "=", record_id], [name, operator, value]]):
                if status == 400 and body == "field_not_allowed":  # (a cost Odoo keeps from this user)
                    continue
                self.assertEqual(status, 200, (road, model, body))
                self.assertEqual(sum(g["count"] for g in body["groups"]), 1, (road, model))

    def test_02_the_name_of_records_without_one(self):
        """Refused by the module, or answered with what Odoo really finds: never every record."""
        self.env["res.users.log"].create([{}, {}])
        user = self.env.ref("base.user_admin")
        self.flush()
        for model in ("purchase.report", "account.partial.reconcile", "res.users.log"):
            if model not in self.env or self.env[model]._rec_name:
                continue
            for operator in ("=", "ilike"):
                for road, (status, code) in self.roads(user, "_orm_read_group", model,
                                                       domain=[["display_name", operator, "STYD no such name"]]):
                    if status != 200 or self.env[model].search_count([]):  # (an empty table: 0 is right)
                        self.assertEqual(status, 400, (road, model, operator, code))
        if VERSION < 19:  # (no filter at all on the name of such records there)
            return
        for road, (status, body) in self.roads(user, "_orm_read_group", "res.users.log",
                                               domain=[["display_name", "!=", "STYD no such name"]]):
            self.assertTrue(status == 200 and body["groups"][0]["count"] >= 2, (road, body, "all of them: it is true"))

    def test_03_a_field_that_is_only_a_filter(self):
        """A ledger that does not exist (18), the "as of" date of journal items alone (20)."""
        if "account.move.line" not in self.env:
            self.skipTest("Accounting is not installed")
        user = self.new_user("ledger", ["account.group_account_manager", "account.group_account_user"])
        ledger = self.env["account.journal.group"].with_company(user.company_id).create({"name": "STYD ledger"})
        self.flush()

        def status(model, *domain):
            return {status for _road, (status, _body) in self.roads(user, "_orm_read_group", model,
                                                                    domain=[list(leaf) for leaf in domain])}

        for model in ("account.move", "account.move.line"):
            if VERSION == 18:
                self.assertEqual(status(model, ("journal_group_id", "=", 987654321)), {400}, model)
                self.assertEqual(status(model, ("journal_group_id", "ilike", "no such ledger")), {400}, model)
            if VERSION >= 18:  # (a ledger that leaves no journal out: every entry is right)
                self.assertEqual(status(model, ("journal_group_id", "=", ledger.id)), {200}, model)
                self.assertEqual(status(model, ("journal_group_id", "ilike", "STYD ledger")), {200}, model)
        if VERSION >= 20:
            for operator, value in (("=", "2026-01-31"), ("<=", "2026-01-31"), ("in", ["2026-01-31"])):
                leaf = ("open_on", operator, value)
                self.assertEqual(status("account.move.line", leaf), {400}, operator)
                self.assertEqual(status("account.move.line", leaf, ("residual_at_date", "!=", 0)), {200}, operator)


@tagged(*DEEP)
class TestReadOneByOne(RoadsCase):
    def test_01_expected_singleton(self):
        """Odoo's own error for several records at once (a leave's has_stress_day on 16)."""
        countries = self.env["res.country"].search([], limit=9, order="id")
        original = type(self.env["res.country"]).read

        def read(records, fields=None, *args, **kwargs):
            if fields and "phone_code" in fields and len(records) > 1:
                raise ValueError("Expected singleton: made by the test")
            return original(records, fields, *args, **kwargs)

        user = self.new_user("single")
        self.flush()
        self.patch(type(self.env["res.country"]), "read", read)
        for road, (status, body) in self.roads(user, "_orm_search_read", "res.country", order="id",
                                               domain=[["id", "in", countries.ids]], fields=["code", "phone_code"]):
            self.assertEqual((status, [(r["id"], r["code"], r["phone_code"]) for r in body["records"]]),
                             (200, [(c.id, c.code, c.phone_code) for c in countries]), road)

    def test_02_a_value_set_before_the_refusal(self):
        """Odoo's code often writes 0 first, then refuses: that 0 is not the answer, of the
        refused record nor of the others."""
        countries = self.env["res.country"].search([], limit=5, order="id")
        refused = countries[0]

        def compute(records):
            records.image_url = "0"
            if refused in records:
                raise AccessError("Not allowed, made by the test")
            records.image_url = "flag"

        user = self.new_user("zero")
        self.flush()
        self.patch(type(countries), "_compute_image_url", compute)
        for ids in (countries.ids, refused.ids):
            for road, (status, body) in self.roads(user, "_orm_search_read", "res.country", order="id",
                                                   domain=[["id", "in", ids]], fields=["code", "image_url"]):
                self.assertEqual(status, 200, (road, body))
                for row in body["records"]:
                    self.assertEqual(row["image_url"], {"hidden": "odoo_access_denied"} if row["id"] == refused.id
                                     else "flag", road)


@tagged(*DEEP)
class TestPublicCardOfAnEmployee(HrCase):
    def test_01_as_odoo_reads_it(self):
        """Every field Odoo itself reads on hr.employee for an ordinary employee is read, and said readable."""
        orm = api.Environment(self.cr, self.plain.id, ex.member_context(self.plain))["styd.odoo.bridge.orm"]
        self.reload()
        employee = self.env["hr.employee"].with_user(self.plain).browse(self.emp_other.id)
        described = {f["name"]: f.get("hidden") for f in orm._orm_model_fields("hr.employee", member_rights=True)}
        tried = 0
        for name in self.env["hr.employee.public"].with_user(self.plain).fields_get():
            field = employee._fields.get(name)
            if field is None or field.type not in ("char", "date", "integer", "many2one"):
                continue
            self.reload()
            try:
                employee.read([name], load=None)
            except AccessError:
                continue
            row = orm._orm_search_read("hr.employee", fields=[name], domain=[["id", "=", employee.id]],
                                       member_rights=True)["records"][0]
            self.assertNotEqual(row[name], {"hidden": "odoo_access_denied"}, name)
            self.assertNotEqual(described.get(name), "odoo_access_denied", name)
            tried += 1
        self.assertGreater(tried, 10)


@tagged(*DEEP)
class TestProjectsOfAnotherCompany(RoadsCase):
    def test_01_updates_and_milestones(self):
        orm = self.env["styd.odoo.bridge.orm"]
        models = [m for m in ("project.update", "project.milestone") if m in self.env and m in orm.MODEL_ALLOWLIST]
        if not models:
            self.skipTest("Project is not installed")
        here, away = self.env["res.company"].create([{"name": "STYD here"}, {"name": "STYD away"}])
        self.env.user.write({"company_ids": [(4, here.id), (4, away.id)]})
        env = self.env(context=dict(self.env.context, allowed_company_ids=[here.id, away.id]))
        projects = env["project.project"].create([{"name": "STYD " + c.name, "company_id": c.id} for c in (here, away)])
        user = self.new_user("projects", ["project.group_project_manager"], here, here)
        for model in models:
            values = {"status": "on_track"} if model == "project.update" else {}
            records = env[model].create([dict(values, name="STYD part", project_id=p.id) for p in projects])
            self.flush()
            for road, (status, body) in self.roads(user, "_orm_search_read", model, domain=[["id", "in", records.ids]],
                                                   fields=["name"]):
                self.assertEqual((status, [r["id"] for r in body["records"]]), (200, records[0].ids), (model, road))
