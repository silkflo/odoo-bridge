"""0.14, what the second audit found (the same file on Odoo 15 to 20).

- a field Odoo refuses on some records only: those get its refusal, the others their value;
- the legacy token mode: the accounts of the reporting user's companies, a parent's included;
- a filter on a hidden key's mark, or on a field Odoo cannot filter on, is refused;
- short key names, HTML fields, and records named by a key."""

from odoo import Command
from odoo.exceptions import AccessError
from odoo.release import version_info
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.styd_odoo_bridge.models import bridge_orm_keys as keys

from .test_hr_read import HrCase
from .test_odoo_decides_0_14 import DEEP, SECRET, RoadsCase, value_of

VERSION = int(version_info[0])
DENIED = {"hidden": "odoo_access_denied"}
REFUSED = (400, "field_not_allowed")
SHORT_NAMES = ("x_shopify_key", "x_key", "x_tokens", "x_secret_code", "x_license_key")


@tagged("post_install", "-at_install")
class TestKeyWords(TransactionCase):
    def test_01_names(self):
        for name in SHORT_NAMES + ("x_key_live", "x_license_key_2"):
            self.assertTrue(keys.is_key_name("x_any", name), name)
        for name in ("key", "tokens", "secret_code", "x_keys", "x_sort_key", "x_licence", "x_key_account", "x_code",
                     "x_barcode", "x_public_key"):
            self.assertFalse(keys.is_key_name("x_any", name), name)

    def test_02_html(self):
        key = value_of("{b62:32}", 3)
        for value in ("<p>%s</p>", '<p style="margin:0"><b>%s</b><br></p>', "<div><p>Bearer %s</p></div>", "%s"):
            self.assertTrue(keys.looks_like_key(value % key), value)
        for value in ("<p>Call before delivery</p>", "<p>A-042</p>", "<p><br></p>", "", False, "<p>2026-12-HARBOR-000042</p>",
                      '<p><a href="https://example.test/orders/2026">Orders 2026</a></p>'):
            self.assertFalse(keys.looks_like_key(value), value)


# ---------------------------------------------------------------------------
# a field Odoo refuses on some records only
# ---------------------------------------------------------------------------
@tagged(*DEEP)
class TestRefusedOnSomeRecords(RoadsCase):
    def setUp(self):
        super().setUp()
        self.countries = self.env["res.country"].search([("currency_id", "!=", False)], limit=200, order="id")
        self.user = self.new_user("some")
        self.flush()
        self.calls, self.refused, self.whole = [], set(), False
        case, original = self, type(self.env["res.country"]).read

        def read(records, fields=None, *args, **kwargs):
            if fields and {"phone_code", "currency_id"} & set(fields):
                case.calls.append(len(records))
                if case.whole or case.refused & set(records.ids):
                    raise AccessError("refused by the test")
            return original(records, fields, *args, **kwargs)
        self.patch(type(self.env["res.country"]), "read", read)

    def rows(self, road, rules):
        self.calls = []
        status, body = self.ask(road, self.user, "_orm_search_read", "res.country", rules=rules, order="id",
                                domain=[["id", "in", self.countries.ids]], limit=200,
                                fields=["name", "phone_code", "currency_id"])
        self.assertEqual(status, 200, (road, body))
        return body["records"]

    def test_01_only_the_refused_records(self):
        self.assertGreater(len(self.countries), 150)
        plain = {(road, rules): self.rows(road, rules) for road in ("channel", "reporting_user", "sudo")
                 for rules in (None, "owner_v1")}
        for how, rows in plain.items():
            self.assertEqual(len(self.calls), 1, "nothing refused: one read, as before")
            self.assertEqual([r["phone_code"] for r in rows], self.countries.mapped("phone_code"), how)
        for places in ([57], [0, 1, 99, len(self.countries) - 1]):
            self.refused = {self.countries[i].id for i in places}
            for how, before in plain.items():
                rows = self.rows(*how)
                self.assertLess(len(self.calls), 3 + 2 * 20 * len(places), "by halves, not one by one")
                for row, was in zip(rows, before):
                    expected = dict(was, phone_code=DENIED, currency_id=DENIED) if row["id"] in self.refused else was
                    self.assertEqual(row, expected, how)

    def test_02_all_refused(self):
        self.refused = set(self.countries.ids)
        for row in self.rows("channel", None):
            self.assertEqual((row["phone_code"], row["currency_id"]), (DENIED, DENIED))
        self.whole = True  # (a field refused whatever the record: said at once)
        for row in self.rows("channel", "owner_v1"):
            self.assertEqual((row["phone_code"], row["currency_id"]), (DENIED, DENIED))
        self.assertLess(len(self.calls), 6)


@tagged(*DEEP)
class TestLeaveHours(HrCase):
    def test_01_as_odoo_record_by_record(self):
        """A leave of another company's employee: on 15 and 16 Odoo refuses its hours to an
        officer of this one."""
        Leave = self.env["hr.leave"]
        field = "number_of_hours_display" if "number_of_hours_display" in Leave._fields else "number_of_hours"
        other = self.env["res.company"].create({"name": "STYD hours other"})
        away = Leave.search([("employee_id", "=", self.emp_other.id)], limit=1)
        self.assertTrue(away)
        self.env.flush_all() if hasattr(self.env, "flush_all") else self.env["base"].flush()
        # (The employee moved to another company: Odoo 15 still shows the leave to this officer. 16 shows
        #  only its own companies' leaves: there only the working time of the employee is elsewhere.)
        if VERSION == 15:
            self.cr.execute("UPDATE hr_employee SET company_id = %s WHERE id = %s", (other.id, self.emp_other.id))
        self.cr.execute("UPDATE hr_leave SET number_of_days = 1 WHERE id IN %s", ((self.leave_plain.id, away.id),))
        self.cr.execute("UPDATE resource_resource SET company_id = %s WHERE id = %s",
                        (other.id, self.emp_other.resource_id.id))
        leaves, expected = self.leave_plain | away, {}
        for leave in leaves:
            self.env.invalidate_all() if hasattr(self.env, "invalidate_all") else self.env["base"].invalidate_cache()
            alone = Leave.with_user(self.officer).with_context(
                allowed_company_ids=self.officer.company_ids.ids).browse(leave.id)
            try:
                expected[leave.id] = alone.read([field])[0][field]
            except AccessError:
                expected[leave.id] = DENIED
        if VERSION <= 16:
            self.assertEqual(expected[away.id], DENIED, "the case itself")
        self.assertGreater(expected[self.leave_plain.id], 0)
        for rules in (None, "owner_v1"):
            self.env.invalidate_all() if hasattr(self.env, "invalidate_all") else self.env["base"].invalidate_cache()
            out = self.run_op("orm.search_read", {"model": "hr.leave", "fields": [field, "number_of_days"],
                                                  "domain": [["id", "in", leaves.ids]], "rules": rules}, self.officer)
            self.assertEqual({r["id"]: r[field] for r in out["body"]["records"]}, expected, rules)


# ---------------------------------------------------------------------------
# the legacy token mode: the companies of an account
# ---------------------------------------------------------------------------
@tagged(*DEEP)
class TestAccountsOfTheCompanies(RoadsCase):
    def setUp(self):
        super().setUp()
        if "account.account" not in self.env or "company_ids" not in self.env["account.account"]._fields:
            self.skipTest("an account belongs to one company here (Odoo 15 to 17), or account is not installed")
        Company = self.env["res.company"]
        self.one, self.two, self.away = Company.create([{"name": "STYD acc %s" % n} for n in ("one", "two", "away")])
        self.branch = Company.create({"name": "STYD acc branch", "parent_id": self.one.id})
        self.accounts = {}
        for i, company in enumerate((self.one, self.two, self.away, self.branch)):
            self.accounts[company] = self.env["account.account"].with_company(company).create({
                "name": "STYD account " + company.name, "code": "98765%d" % i, "account_type": "expense",
                "company_ids": [Command.set(company.ids)]})
        self.both = self.env["account.account"].with_company(self.one).create({
            "name": "STYD account of two", "code": "987659", "account_type": "expense",
            "company_ids": [Command.set(self.one.ids)]})
        self.both.with_company(self.away).write({"code": "987659", "company_ids": [Command.link(self.away.id)]})
        self.mine = self.env["account.account"].browse(
            [a.id for a in self.accounts.values()] + self.both.ids)
        rights = ["account.group_account_manager", "account.group_account_invoice"]
        self.users = {name: (self.new_user("acc_" + name, rights, main, companies), expected)
                      for name, main, companies, expected in (
            ("one", self.one, self.one, [self.one]),
            ("two", self.one, self.one | self.two, [self.one, self.two]),
            ("branch", self.branch, self.branch, [self.branch, self.one]),  # its parent's accounts too
            ("parent_and_branch", self.one, self.one | self.branch, [self.one, self.branch]))}
        self.flush()

    def test_01_the_same_as_odoo(self):
        domain = [["id", "in", self.mine.ids]]
        for name, (user, companies) in self.users.items():
            odoo = self.env["account.account"].with_user(user).with_context(allowed_company_ids=user.company_ids.ids)
            shown = set(odoo.search([]).ids)
            wanted = {self.accounts[c].id for c in companies} | ({self.both.id} if self.one in companies else set())
            self.assertEqual(shown & set(self.mine.ids), wanted, (name, "Odoo itself"))
            for road, (status, body) in self.roads(user, "_orm_search_read", "account.account", domain=domain,
                                                   fields=["name", "company_ids"]):
                self.assertEqual(status, 200, (name, road, body))
                self.assertEqual({r["id"] for r in body["records"]}, wanted, (name, road))
                for row in body["records"]:
                    ids = row["company_ids"]
                    ids = [r[0] for r in ids["records"]] if isinstance(ids, dict) else ids
                    self.assertLessEqual(set(ids), set(user.company_ids.ids), (name, road, "no other company named"))
            for road, (status, body) in self.roads(user, "_orm_read_group", "account.account"):
                self.assertEqual((status, body["groups"][0]["count"]), (200, len(shown)), (name, road))

    def test_02_a_company_named(self):
        user = self.users["two"][0]
        for road, (status, body) in self.roads(user, "_orm_search_read", "account.account", fields=["name"],
                                               domain=[["id", "in", self.mine.ids]], company_ids=self.two.ids):
            self.assertEqual((status, [r["id"] for r in body["records"]]), (200, self.accounts[self.two].ids), road)


# ---------------------------------------------------------------------------
# filters that would answer something false
# ---------------------------------------------------------------------------
@tagged(*DEEP)
class TestFiltersThatLie(RoadsCase):
    def setUp(self):
        super().setUp()
        self.user = self.new_user("filters", ("stock.group_stock_user", "stock.group_stock_multi_locations"))
        self.flush()

    def refused(self, model, leaf):
        for method in ("_orm_search_read", "_orm_read_group"):
            for domain in ([leaf], ["!", leaf], ["|", ["id", ">", 0], leaf]):
                for road, answer in self.roads(self.user, method, model, domain=domain):
                    self.assertEqual(answer, REFUSED, (road, model, leaf))

    def test_01_a_hidden_keys_mark(self):
        for model in ("res.partner", "res.country"):
            for leaf in (["name", "=", "hidden: secret (key 0a1b2c3d)"], ["name", "=", "hidden: secret"],
                         ["name", "ilike", "Hidden: secret"], ["name", "in", ["Belgium", " hidden: secret (key 0a1b2c3d)"]]):
                self.refused(model, leaf)
            for road, (status, _body) in self.roads(self.user, "_orm_search_read", model,
                                                    domain=[["name", "ilike", "hidden treasure"]], fields=["name"]):
                self.assertEqual(status, 200, (road, "an ordinary text"))

    def test_02_a_field_odoo_cannot_filter_on(self):
        for model, name, value in (("res.partner", "active_lang_count", 98765), ("res.country", "image_url", "nothing")):
            field = self.env[model]._fields[name]
            self.assertFalse(field.store or field.search, (model, name, "the case itself"))
            for operator in ("=", "!=", "in"):
                self.refused(model, [name, operator, [value] if operator == "in" else value])

    def test_03_what_odoo_can_filter_on_is_untouched(self):
        """Every field Odoo says it can search still passes, but the copies whose way there
        cannot be searched (Odoo 15 to 18 say yes, and ignore the filter)."""
        orm, seen, lost = self.env["styd.odoo.bridge.orm"], 0, []
        for model in sorted(self.env.registry):
            if self.env[model]._abstract:
                continue
            for name, field in self.env[model]._fields.items():
                ours, odoos = orm._orm_is_searchable(model, name), bool(field.store or field.search)
                seen += 1
                if ours != odoos and not getattr(field, "compute_sql", None):
                    self.assertTrue(odoos and field.related, (model, name))
                    path = field.related.split(".") if isinstance(field.related, str) else list(field.related)
                    at, blocked = self.env[model], False
                    for step in path:
                        way = at._fields[step]
                        blocked = blocked or not (way.store or way.search) or not orm._orm_is_searchable(at._name, step)
                        at = self.env[way.comodel_name] if getattr(way, "comodel_name", None) else at
                    self.assertTrue(blocked, (model, name))
                    lost.append("%s.%s" % (model, name))
        self.assertGreater(seen, 1000)
        if VERSION >= 19:
            self.assertFalse(lost, "Odoo marks them itself since 19")

    def test_04_display_name_as_odoos_own_name_search(self):
        """STYD never sends it on 15 to 17, an AI may: asked as Odoo's name search."""
        models = [m for m in ("res.country", "res.currency", "product.category", "product.product", "account.journal",
                              "res.partner") if m in self.env]
        for model in models:
            Model = self.env[model].with_user(self.user).with_context(allowed_company_ids=self.user.company_ids.ids)
            try:
                everything = Model.search([])
            except AccessError:
                continue
            if not everything:
                continue
            name = everything[0].display_name
            for operator, value in (("ilike", name[:4]), ("=", everything[0].name if "name" in Model._fields else name),
                                    ("ilike", "no such name 98765")):
                found = {i for i, _n in Model.name_search(value, operator=operator, limit=None)}
                for road in ("channel", "reporting_user"):
                    for rules in (None, "owner_v1"):
                        status, body = self.ask(road, self.user, "_orm_read_group", model, rules=rules,
                                                domain=[["display_name", operator, value]])
                        self.assertEqual((status, body["groups"][0]["count"] if status == 200 else body),
                                         (200, len(found)), (road, model, operator, value))
            status, body = self.ask("channel", self.user, "_orm_read_group", model, domain=[["display_name", "!=", name]])
            shown = Model._fields["display_name"]  # (stored for a partner up to 16, searchable from 18 on)
            others = Model.search_count([("display_name", "!=", name)]) if shown.store or shown.search \
                else len(everything) - len(Model.name_search(name, operator="=", limit=None))
            self.assertEqual((status, body["groups"][0]["count"]), (200, others), model)
        if VERSION <= 17:
            self.refused("res.country", ["display_name", ">", "A"])

    def test_05_the_places_of_a_warehouse(self):
        """STYD asks for the locations that have a warehouse (engine by warehouse), 15 included."""
        if "stock.location" not in self.env:
            self.skipTest("stock is not installed")
        Location = self.env["stock.location"].with_user(self.user).with_context(
            allowed_company_ids=self.user.company_ids.ids)
        places = Location.search([])
        inside = places.filtered("warehouse_id")
        self.assertTrue(inside and places - inside, "the case itself")
        house = inside[0].warehouse_id
        for leaf, expected in ((["warehouse_id", "!=", False], inside), (["warehouse_id", "=", False], places - inside),
                               (["warehouse_id", "=", house.id], inside.filtered(lambda p: p.warehouse_id == house)),
                               (["warehouse_id", "in", [house.id]], inside.filtered(lambda p: p.warehouse_id == house))):
            for road in ("channel", "reporting_user"):
                status, body = self.ask(road, self.user, "_orm_search_read", "stock.location", domain=[leaf],
                                        fields=["warehouse_id"], limit=200, order="id")
                self.assertEqual((status, body["count"] if status == 200 else body), (200, len(expected)), (road, leaf))
                self.assertLessEqual({r["id"] for r in body["records"]}, set(expected.ids), (road, leaf))


# ---------------------------------------------------------------------------
# the names of the groups: texts before the read's cursor is closed
# ---------------------------------------------------------------------------
@tagged(*DEEP)
class TestGroupNames(RoadsCase):
    def test_01_a_text_when_the_read_ends(self):
        """Odoo 15 and 16 give a group's name as a value looked up at its first use, and the answer is
        written later, without a cursor (16 answered 500; 15's module had its own care)."""
        user = self.new_user("groups", ("sales_team.group_sale_manager", "stock.group_stock_manager"))
        partner = self.env["res.partner"].create({"name": "STYD grouped", "company_id": self.env.company.id,
                                                  "country_id": self.env.ref("base.fr").id})
        self.set_owner(user)
        self.flush()
        asked = [("res.partner", "company_id", [["id", "=", partner.id]]),
                 ("res.partner", "country_id", [["id", "=", partner.id]])]
        asked += [(m, gb, []) for m, gb in (("product.template", "categ_id"), ("crm.lead", "stage_id"),
                                            ("stock.location", "company_id")) if m in self.env]
        roads = ((self.member_orm(user), {"member_rights": True}),
                 (self.env["styd.odoo.bridge.orm"].sudo(), {"owner_rights": True}),
                 (self.env["styd.odoo.bridge.orm"].sudo(), {}))
        named = 0
        for model, gb, domain in asked:
            for orm, mode in roads:
                for rules in (None, "owner_v1"):
                    body = orm._orm_read_group(model, domain=domain, group_by=[gb], rules=rules, **mode)
                    for group in body["groups"]:
                        if group[gb]:
                            self.assertIs(type(group[gb][1]), str, (model, gb, mode, rules))
                            named += 1
        self.assertGreaterEqual(named, 12)


# ---------------------------------------------------------------------------
# short names, HTML fields, records named by a key
# ---------------------------------------------------------------------------
@tagged(*DEEP)
class TestRecordsNamedByAKey(RoadsCase):
    def setUp(self):
        super().setUp()
        self.key, self.other_key = value_of("{b62:40}", 17), value_of("{hex:48}", 18)
        Fields = self.env["ir.model.fields"].sudo()
        self.names = SHORT_NAMES + ("x_note_secret",)

        def new(model, name, ttype, **values):
            Fields.create(dict({"model_id": self.env["ir.model"]._get(model).id, "name": name, "field_description": name,
                                "ttype": ttype, "state": "manual"}, **values))
        for name in SHORT_NAMES:
            new("res.partner", name, "char")
        new("res.partner", "x_note_secret", "html")
        new("res.partner.industry", "x_key", "char")
        new("res.partner", "x_where", "char", related="industry_id.display_name", store=False, readonly=True)
        # (A module whose records are named by their key: _rec_name.)
        self.patch(type(self.env["res.partner.industry"]), "_rec_name", "x_key")
        if getattr(self.env["res.partner.industry"], "_rec_names_search", None):
            self.patch(type(self.env["res.partner.industry"]), "_rec_names_search", None)
        self.shops = self.env["res.partner.industry"].create([
            {"name": "STYD shop %d" % i, "x_key": key} for i, key in enumerate((self.key, self.other_key, "A-042"))])
        self.partners = self.env["res.partner"].create(
            [dict({name: self.key for name in SHORT_NAMES}, name="STYD named 0", industry_id=self.shops[0].id,
                  x_note_secret="<p>%s</p>" % self.key),
             {"name": "STYD named 1", "industry_id": self.shops[1].id, "x_note_secret": "<p>Ring the bell</p>"},
             dict({name: "A-042" for name in SHORT_NAMES}, name="STYD named 2", industry_id=self.shops[2].id)])
        self.user = self.new_user("named")
        self.flush()

    def everywhere(self, method, model, **args):
        for road, (status, body) in self.roads(self.user, method, model, **args):
            self.assertNotIn(self.key, str(body), road)
            self.assertNotIn(self.other_key, str(body), road)
            yield road, status, body

    def test_01_short_names_and_html(self):
        for road, status, body in self.everywhere("_orm_search_read", "res.partner", order="id",
                                                  domain=[["id", "in", self.partners.ids]],
                                                  fields=["name"] + list(self.names)):
            self.assertEqual(status, 200, (road, body))
            first, second, third = body["records"]
            self.assertEqual([first[n] for n in self.names], [SECRET] * 6, road)
            self.assertEqual((first["name"], second["name"]), ("STYD named 0", "STYD named 1"), road)
            self.assertIn("Ring the bell", second["x_note_secret"], road)
            self.assertEqual([third[n] for n in SHORT_NAMES], ["A-042"] * 5, road)
        for leaf in (["x_key", "ilike", self.key[:4]], ["x_key", "=", self.key], ["x_note_secret", "ilike", self.key[:4]]):
            for road, status, body in self.everywhere("_orm_search_read", "res.partner", domain=[leaf]):
                self.assertEqual((status, body), REFUSED, (road, leaf[:2]))

    def test_02_the_name_and_the_links(self):
        for road, status, body in self.everywhere("_orm_search_read", "res.partner.industry", order="id",
                                                  domain=[["id", "in", self.shops.ids]], fields=["display_name", "x_key"]):
            self.assertEqual(status, 200, (road, body))
            self.assertEqual([r["display_name"] for r in body["records"]], [SECRET, SECRET, "A-042"], road)
            self.assertEqual([r["x_key"] for r in body["records"]], [SECRET, SECRET, "A-042"], road)
        ask = {"domain": [["id", "in", self.partners.ids]]}
        links = [[self.shops[0].id, "hidden: secret"], [self.shops[1].id, "hidden: secret"], [self.shops[2].id, "A-042"]]
        for road, status, body in self.everywhere("_orm_search_read", "res.partner", order="id",
                                                  fields=["name", "industry_id", "x_where"], **ask):
            self.assertEqual(status, 200, (road, body))
            self.assertEqual([r["industry_id"] for r in body["records"]], links, road)
            self.assertEqual([r["x_where"] for r in body["records"]], [SECRET, SECRET, "A-042"], road)
        for road, status, body in self.everywhere("_orm_read_group", "res.partner", group_by=["industry_id"], **ask):
            self.assertEqual(status, 200, (road, body))
            self.assertEqual(sorted(g["industry_id"] for g in body["groups"]), sorted(links), road)

    def test_03_never_searched_by_text(self):
        for model, leaf in (("res.partner", ["industry_id", "ilike", self.key[:3]]), ("res.partner", ["industry_id", "=", self.key]),
                            ("res.partner", ["industry_id", "in", [self.key]]),
                            ("res.partner.industry", ["display_name", "ilike", self.key[:3]]),
                            ("res.partner.industry", ["display_name", "=", self.key]),
                            ("res.partner", ["x_where", "ilike", self.key[:3]])):
            for method in ("_orm_search_read", "_orm_read_group"):
                for road, status, body in self.everywhere(method, model, domain=[leaf]):
                    self.assertEqual((status, body), REFUSED, (road, model, leaf[:2]))
        for road, status, body in self.everywhere("_orm_search_read", "res.partner", fields=["name"],
                                                  domain=[["industry_id", "=", self.shops[0].id]]):
            self.assertEqual((status, body["count"]), (200, 1), (road, "by its id, as before"))


@tagged(*DEEP)
class TestOrdinaryNamesStay(RoadsCase):
    MODELS = ("res.partner", "res.company", "res.users", "res.country", "res.currency", "product.template",
              "product.product", "product.category", "uom.uom", "sale.order", "sale.order.line", "purchase.order",
              "account.move", "account.move.line", "account.journal", "account.account", "account.tax",
              "account.payment.term", "stock.warehouse", "stock.location", "stock.picking", "stock.picking.type",
              "stock.move", "stock.quant", "stock.lot", "stock.production.lot", "crm.lead", "crm.stage", "crm.team",
              "mrp.production", "mrp.bom", "project.project", "project.task", "hr.employee", "hr.department",
              "hr.leave", "pos.order", "pos.config", "maintenance.equipment")

    def test_01_no_field_of_odoo_is_caught(self):
        """No model of Odoo is named by a key, no field of Odoo is a customer's key by its name."""
        orm, named, caught = self.env["styd.odoo.bridge.orm"], [], []
        for model in sorted(self.env.registry):
            if model.startswith(("ir.config", "styd.")) or self.env[model]._abstract \
                    or self.env[model]._transient:
                continue
            if orm._orm_named_by_key(model):
                named.append(model)
            manual = {n for n, f in self.env[model]._fields.items() if getattr(f, "manual", False)}
            caught += ["%s.%s" % (model, n) for n in orm._orm_own_keys(model, self.env[model]._fields) if n not in manual]
        self.assertEqual(named, [])
        self.assertEqual(caught, [])

    def test_02_the_usual_models_as_odoo_names_them(self):
        user = self.new_user("ordinary", ("account.group_account_manager", "stock.group_stock_manager",
                                          "sales_team.group_sale_manager", "hr.group_hr_manager",
                                          "purchase.group_purchase_manager", "mrp.group_mrp_manager",
                                          "project.group_project_manager", "point_of_sale.group_pos_manager"))
        self.flush()
        checked = 0
        for model in self.MODELS:
            if model not in self.env:
                continue
            Model = self.env[model].with_user(user).with_context(allowed_company_ids=user.company_ids.ids)
            named = [n for n in ("name", "display_name", "code", "default_code", "barcode", "ref", "partner_id",
                                 "product_id", "company_id", "location_id", "journal_id", "user_id", "categ_id")
                     if n in Model._fields]
            try:
                rows = Model.search_read([], named, limit=80, order="id")
            except AccessError:
                continue
            for rules in (None, "owner_v1"):
                status, body = self.ask("channel", user, "_orm_search_read", model, fields=named, limit=80, order="id",
                                        rules=rules)
                self.assertEqual(status, 200, (model, body))
                self.assertNotIn("hidden", str(body["records"]).lower().replace("name not", ""), model)
                for row, odoo in zip(body["records"], rows):
                    for name in named:
                        if isinstance(odoo[name], tuple):
                            self.assertEqual(row[name][0], odoo[name][0], (model, name))
                        else:
                            self.assertEqual(row[name], odoo[name], (model, name))
                checked += len(body["records"])
        self.assertGreater(checked, 40)
