"""0.14, second part: what stays hidden and what Odoo alone decides (the same file on
Odoo 15 to 20).

- a customer's own text field that holds a key (bridge_orm_keys), by the same made-up names
  and values, and with the same result, as STYD's own server;
- a "contains" search on a bank account link; the secrets added to the list;
- the companies: never a record more than Odoo gives this user, never one less;
- employees and timesheets, with and without "rules";
- the ids' sum and ends of a group, an account's companies, child_of."""

import json
import os
import re

from odoo import Command, api
from odoo.exceptions import AccessError
from odoo.modules.module import get_module_path
from odoo.release import version_info
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.styd_odoo_bridge.models import bridge_channel_executor as ex
from odoo.addons.styd_odoo_bridge.models import bridge_orm_any as anym
from odoo.addons.styd_odoo_bridge.models import bridge_orm_keys as keys
from odoo.addons.styd_odoo_bridge.models.bridge_orm import ORM_HR_MODELS, ORM_READ_CAPABILITIES, StydOrmError

from .channel_common import GROUPS, flush_env
from .test_any_model_0_13 import OWNER_ICP, _as_json, bank_field
from .test_hr_read import HrCase

VERSION = int(version_info[0])
DEEP = ("post_install", "-at_install", "-standard", "styd_bridge_deep")
SECRET = {"hidden": "secret"}

# Everything 0.14 added to the list after the audit: {model: names}.
ADDED = {
    "base.automation": ("webhook_uuid", "url"),
    "ir.actions.server": ("webhook_url",),
    "discuss.channel": ("uuid", "invitation_url"),
    "mail.channel": ("uuid", "invitation_url"),
    "im_livechat.report.channel": ("uuid",),
    "spreadsheet.dashboard.share": ("full_url",),
    "slide.channel.partner": ("invitation_link",),
    "survey.survey": ("session_link",),
    "product.feed": ("url",),
    "l10n_pl_edi_batch.part": ("download_url",),
    "pos.config": ("self_ordering_url",),
    "restaurant.table": ("identifier",),
    "account_edi_proxy_client.user": ("peppol_verification_code", "nemhandel_verification_code"),
    "res.company": ("peppol_validation_token",),
    "peppol.registration": ("peppol_validation_token",),
    "mail.push.device": ("endpoint",),
    "mail.partner.device": ("endpoint",),
}


# ---------------------------------------------------------------------------
# a customer's own keys: the rule itself
# ---------------------------------------------------------------------------
ABC = "abcdefghijklmnopqrstuvwxyz"
SETS = {"b62": ABC + ABC.upper() + "0123456789", "b62u": ABC.upper() + "0123456789", "hex": "0123456789abcdef",
        "b64": ABC + ABC.upper() + "0123456789+/", "low": ABC, "dig": "0123456789"}
MASK = 0xFFFFFFFF


def value_of(pattern, seed):
    """One made-up value of a pattern, the very one STYD's own test makes from this seed."""
    state = [(seed * 2654435761 + 12345) & MASK]

    def below(n):
        state[0] = (state[0] + 0x6D2B79F5) & MASK
        s = state[0]
        t = ((s ^ (s >> 15)) * (1 | s)) & MASK
        t = ((t + (((t ^ (t >> 7)) * (61 | t)) & MASK)) & MASK) ^ t
        return ((t ^ (t >> 14)) & MASK) % n

    def pick(chars, n):
        return "".join(chars[below(len(chars))] for _i in range(n))

    text = re.sub(r"\|(?!\s)", "", pattern).replace("| ", " ")
    text = re.sub(r"\{uuid\}", lambda m: "-".join(pick(SETS["hex"], n) for n in (8, 4, 4, 4, 12)), text)
    return re.sub(r"\{(\w+):(\d+)\}", lambda m: pick(SETS[m.group(1)], int(m.group(2))), text)


@tagged("post_install", "-at_install")
class TestOwnKeyRule(TransactionCase):
    def test_01_same_keys_and_values_as_styd(self):
        path = os.path.join(get_module_path("styd_odoo_bridge"), "tests", "data", "custom_module_keys.json")
        with open(path, encoding="utf-8") as fh:
            rows = json.load(fh)["rows"]
        self.assertEqual((len([r for r in rows if r["secret"]]), len([r for r in rows if not r["secret"]])), (43, 41))
        for index, row in enumerate(rows):
            hidden = 0
            if row.get("t", "char") in keys.TEXT_TYPES and keys.is_key_name(row["m"], row["f"]):
                hidden = sum(keys.looks_like_key(value_of(row["v"], seed * 1000 + index)) for seed in range(1, 401))
            self.assertEqual(hidden, row["hidden"], "the same as STYD's server: %s" % row)
            if not row.get("mistake"):
                (self.assertGreaterEqual if row["secret"] else self.assertLessEqual)(
                    hidden, 380 if row["secret"] else 4, row)

    def test_02_names_and_filters(self):
        for name in ("x_token", "x_secret", "x_api_token", "x_webhook_secret", "authToken", "x_token_live",
                     "x_studio_token_1", "shopify_consumer_key", "x_key"):
            self.assertTrue(keys.is_key_name("x_any", name), name)
        for name in ("x_token_count", "x_secret_santa", "x_public_key", "sort_key", "x_tokenizer"):
            self.assertFalse(keys.is_key_name("x_any", name), name)
        self.assertFalse(keys.is_key_name("survey.user_input", "invite_token"), "Odoo's own field")
        key = value_of("{b62:32}", 1)
        for operator, value, allowed in (("=", "A-042", True), ("=", False, True), ("!=", False, True),
                                         ("in", ["A-042", False], True), ("=", key, False), ("in", ["A", key], False),
                                         ("ilike", "a", False), ("like", "a", False), (">", "a", False),
                                         ("<=", "a", False), ("=", ["A"], False)):
            self.assertEqual(keys.is_filter_allowed(operator, value), allowed, (operator, value))

    def test_03_the_secrets_added(self):
        """Each one hidden where this Odoo has it, whoever asks."""
        orm = self.env["styd.odoo.bridge.orm"]
        for model, names in ADDED.items():
            for name in names:
                self.assertTrue(anym.is_listed_secret(model, name), (model, name))
                if model in self.env and name in self.env[model]._fields:
                    self.assertEqual(orm._orm_hidden_kind(model, self.env[model]._fields[name]), anym.HIDDEN_SECRET)

    def test_04_capabilities(self):
        new = {"id_sum_v1", "id_ends_v1", "child_of_v1"} | ({"account_company_ids_v1"} if VERSION >= 18 else set())
        self.assertLessEqual(new, set(ORM_READ_CAPABILITIES))
        self.assertEqual("account_company_ids_v1" in ORM_READ_CAPABILITIES, VERSION >= 18)


READ_ALL = ("account.group_account_invoice", "account.group_account_manager", "stock.group_stock_user",
            "stock.group_stock_manager", "hr.group_hr_user", "sales_team.group_sale_salesman_all_leads")


class RoadsCase(TransactionCase):
    """The same question by the channel (own rights) and by the token routes (sudo), with and
    without "rules" (no test here)."""

    def new_user(self, name, groups=(), company=None, companies=None):
        found = [self.env.ref(g, raise_if_not_found=False) for g in ("base.group_user",) + tuple(groups)]
        company = company or self.env.company
        # (The expected values are read in English, also where the database is French only.)
        self.env["res.lang"]._activate_lang("en_US")
        return self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "STYD " + name, "login": "styd014b_" + name, "company_id": company.id,
            "lang": "en_US",
            "company_ids": [Command.set((companies or company).ids)],
            GROUPS: [Command.set([g.id for g in found if g])]})

    def set_owner(self, user):
        self.env["styd.odoo.bridge.service"]._icp_set(OWNER_ICP, str(user.id))

    def flush(self):
        flush_env(self.env)
        self.env.invalidate_all() if hasattr(self.env, "invalidate_all") else self.env["base"].invalidate_cache()

    def member_orm(self, user):
        return api.Environment(self.cr, user.id, ex.member_context(user))["styd.odoo.bridge.orm"]

    def ask(self, road, user, method, model, **args):
        """(200, answer) or (status, code)."""
        orm, mode = {
            "channel": lambda: (self.member_orm(user), {"member_rights": True}),
            "reporting_user": lambda: (self.env["styd.odoo.bridge.orm"].sudo(), {"owner_rights": True}),
            "sudo": lambda: (self.env["styd.odoo.bridge.orm"].sudo(), {}),
        }[road]()
        self.set_owner(user)
        try:
            return 200, _as_json(getattr(orm, method)(model, **dict(args, **mode)))
        except StydOrmError as exc:
            return exc.status, exc.code
        except AccessError:
            return 403, "access_denied"

    def roads(self, user, method, model, **args):
        for road in ("channel", "reporting_user", "sudo"):
            for rules in (None, "owner_v1"):
                yield (road, rules), self.ask(road, user, method, model, rules=rules, **args)


@tagged(*DEEP)
class TestOwnKeysInOdoo(RoadsCase):
    def setUp(self):
        super().setUp()
        self.key, self.other_key = value_of("{b62:40}", 7), value_of("{hex:48}", 8)
        Fields = self.env["ir.model.fields"].sudo()
        for model in ("res.partner", "res.country"):  # (an allow-listed model, and any other)
            info = self.env["ir.model"]._get(model)
            for name in ("x_token", "x_secret", "x_api_token", "x_webhook_secret"):
                Fields.create({"model_id": info.id, "name": name, "field_description": name, "ttype": "char",
                               "state": "manual"})
        Fields.create({"model_id": self.env["ir.model"]._get("res.partner").id, "name": "x_plain_copy",
                       "field_description": "copy", "ttype": "char", "state": "manual",
                       "related": "parent_id.x_secret", "store": False, "readonly": True})
        parent = self.env["res.partner"].create({"name": "STYD keys parent", "x_secret": self.key})
        values = [{"x_token": self.key, "x_secret": self.key, "x_api_token": self.key, "x_webhook_secret": self.key},
                  {"x_token": self.key}, {"x_token": self.other_key}, {"x_token": "A-042"}, {}]
        self.partners = self.env["res.partner"].create([
            dict(v, name="STYD key %d" % i, parent_id=parent.id) for i, v in enumerate(values)])
        self.countries = self.env["res.country"].search([], limit=5, order="id")
        for country, v in zip(self.countries, values):
            country.write(v)
        self.user = self.new_user("keys")
        self.flush()

    def everywhere(self, method, **args):
        for model, records in (("res.partner", self.partners), ("res.country", self.countries)):
            domain = [["id", "in", records.ids]] + args.get("domain", [])
            for road, (status, body) in self.roads(self.user, method, model, **dict(args, domain=domain)):
                self.assertNotIn(self.key, json.dumps(body), (model, road))
                self.assertNotIn(self.other_key, json.dumps(body), (model, road))
                yield (model, road), records, status, body

    def test_01_one_value_hidden_the_rest_read(self):
        for road, records, status, body in self.everywhere(
                "_orm_search_read", order="id",
                fields=["name", "x_token", "x_secret", "x_api_token", "x_webhook_secret"]):
            self.assertEqual(status, 200, (road, body))
            rows = body["records"]
            self.assertEqual([r["x_token"] for r in rows], [SECRET, SECRET, SECRET, "A-042", False], road)
            self.assertEqual(rows[0], {"id": records[0].id, "name": records[0].name, "x_token": SECRET,
                                       "x_secret": SECRET, "x_api_token": SECRET, "x_webhook_secret": SECRET}, road)
            self.assertTrue(all(r["name"] for r in rows), road)

    def test_02_a_copy_under_a_plain_name(self):
        for road, (status, body) in self.roads(self.user, "_orm_search_read", "res.partner",
                                               fields=["name", "x_plain_copy"], domain=[["id", "=", self.partners[0].id]]):
            self.assertEqual((status, body["records"][0]["x_plain_copy"]), (200, SECRET), road)

    def test_03_nothing_named(self):
        # (A user who may read every figure of a contact: Odoo counts some of them itself.)
        self.user = self.new_user("keys_all", READ_ALL)
        self.flush()
        for road, _records, status, body in self.everywhere("_orm_search_read", order="id"):
            self.assertEqual(status, 200, (road, body))
            self.assertEqual(body["records"][0]["x_token"], SECRET, road)

    def test_04_groups_keep_their_counts(self):
        marks = set()
        for road, _records, status, body in self.everywhere(
                "_orm_read_group", group_by=["x_token"], aggregates=["x_secret:count_distinct"]):
            self.assertEqual(status, 200, (road, body))
            groups = {g["x_token"]: g["count"] for g in body["groups"]}
            hidden = [g for g in groups if g and str(g).startswith("hidden: secret (key ")]
            self.assertEqual(sorted(groups[g] for g in hidden), [1, 2], road)
            self.assertEqual((groups["A-042"], groups[False]), (1, 1), road)
            marks.add(tuple(sorted(hidden)))
        self.assertEqual(len(marks), 1, "the same key has the same mark on every road")

    def test_05_filters_take_the_whole_value(self):
        for leaf, found in ((["x_token", "=", "A-042"], 1), (["x_token", "!=", False], 4), (["x_token", "=", False], 1),
                            (["x_token", "in", ["A-042", "A-043"]], 1)):
            for road, _records, status, body in self.everywhere("_orm_search_read", fields=["name"], domain=[leaf]):
                self.assertEqual((status, body["count"] if status == 200 else body), (200, found), (road, leaf))
        for leaf in (["x_token", "ilike", self.key[:3]], ["x_token", "like", "A"], ["x_token", ">", "a"],
                     ["x_token", "=", self.key], ["x_token", "in", ["A-042", self.key]]):
            for method in ("_orm_search_read", "_orm_read_group"):
                for road, _records, status, body in self.everywhere(method, domain=[leaf]):
                    self.assertEqual((status, body), (400, "field_not_allowed"), (road, leaf[1]))


@tagged(*DEEP)
class TestBankLink(RoadsCase):
    def test_01_contains_never_tells_a_number(self):
        if "account.journal" not in self.env:
            self.skipTest("account is not installed")
        bank = self.env["res.partner.bank"].sudo().create(
            {bank_field(self.env): "BE71987654321012", "partner_id": self.env.company.partner_id.id})
        journal = self.env["account.journal"].sudo().create(
            {"name": "STYD bank", "code": "SBK9", "type": "bank", "bank_account_id": bank.id})
        user = self.new_user("bank", ["account.group_account_manager", "account.group_account_invoice"])
        self.flush()

        def asked(operator, value):
            return self.roads(user, "_orm_search_read", "account.journal", fields=["name"],
                              domain=[["bank_account_id", operator, value], ["id", "=", journal.id]])

        for road, (status, body) in asked("=", bank.id):
            self.assertEqual((status, body["count"]), (200, 1), (road, "an exact id, as before"))
        for operator in ("like", "ilike"):
            for road, answer in asked(operator, "987654321"):
                self.assertEqual(answer, (400, "field_not_allowed"), road)
            for value in (987654321, 98765, 999999999, True):
                for road, (status, body) in asked(operator, value):
                    if VERSION >= 19:
                        self.assertEqual((status, body), (400, "field_not_allowed"), (road, value))
                    elif status == 200:  # 15 to 18: Odoo compares the link's id, never the number
                        self.assertEqual(body["count"], 0, (road, value))


# ---------------------------------------------------------------------------
# the companies: Odoo's own answer, for each kind of user
# ---------------------------------------------------------------------------
@tagged(*DEEP)
class TestOdooDecidesCompanies(RoadsCase):
    MODELS = ("res.users", "res.partner", "res.company", "hr.employee", "hr.employee.public", "hr.department",
              "product.template", "product.product", "account.journal", "account.account", "account.move",
              "stock.warehouse", "stock.location", "stock.quant")

    def setUp(self):
        super().setUp()
        Company = self.env["res.company"]
        self.one, self.two, self.away = Company.create([{"name": "STYD co %s" % n} for n in ("one", "two", "away")])
        self.branch = Company.create({"name": "STYD co branch", "parent_id": self.one.id})
        self.all = self.one | self.two | self.away | self.branch
        self.buyer = self.env["res.partner"].create({"name": "STYD buyer", "company_id": False})
        for company in self.all:
            self.fill(company)
        self.fill(Company)  # records of no company
        # A colleague whose main company is another one, and who also works for this one.
        self.colleague = self.new_user("colleague", company=self.away, companies=self.away | self.one)
        self.users = {
            "one company": (self.one, self.one),
            "two companies": (self.one, self.one | self.two),
            "parent and branch": (self.one, self.one | self.branch),
            "the branch alone": (self.branch, self.branch),
        }
        made = {}
        for name, (main, companies) in self.users.items():
            for kind, groups in (("staff", ()), ("manager", READ_ALL)):
                made["%s, %s" % (name, kind)] = self.new_user(
                    "%s_%s" % (name.replace(" ", "_"), kind), groups, main, companies)
        self.users = made
        self.flush()

    def fill(self, company):
        tag = company.name or "none"
        self.env["res.partner"].create({"name": "STYD partner " + tag, "company_id": company.id})
        if "product.template" in self.env:
            product = self.env["product.product"].create(dict(
                {"name": "STYD product " + tag, "company_id": company.id}, **self.storable()))
        if not company:
            return
        self.new_user("user_" + tag.replace(" ", "_"), company=company)
        if "hr.employee" in self.env:
            self.env["hr.department"].create({"name": "STYD department " + tag, "company_id": company.id})
            self.env["hr.employee"].create({"name": "STYD employee " + tag, "company_id": company.id})
        if "account.move" in self.env:
            env = self.env(context=dict(self.env.context, allowed_company_ids=company.ids))
            sale, general = env["account.journal"].create([
                {"name": "STYD %s %s" % (kind, tag), "code": "ST" + kind[:2].upper(), "type": kind,
                 "company_id": company.id} for kind in ("sale", "general")])
            env["account.move"].create([
                {"move_type": "out_invoice", "journal_id": sale.id, "partner_id": self.buyer.id},
                {"move_type": "entry", "journal_id": general.id}])
        if "stock.quant" in self.env:
            warehouse = self.env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1) \
                or self.env["stock.warehouse"].create({"name": "STYD " + tag, "code": "S%d" % company.id,
                                                       "company_id": company.id})
            self.env["stock.quant"]._update_available_quantity(product, warehouse.lot_stock_id, 5)

    def storable(self):
        fields_ = self.env["product.template"]._fields
        if "is_storable" in fields_:
            return {"is_storable": True}
        kind = "detailed_type" if "detailed_type" in fields_ else "type"
        return {kind: "product"} if "stock.quant" in self.env else {}

    def odoo(self, user, model, domain=(), companies=None):
        """What Odoo itself gives this user, with these companies ticked (theirs: all)."""
        Model = self.env[model].with_user(user).with_context(
            allowed_company_ids=(companies or user.company_ids).ids)
        try:
            return set(Model.search(list(domain)).ids)
        except AccessError:
            return None

    def module(self, road, user, model, rules=None, **args):
        ids, offset = [], 0
        while True:
            status, body = self.ask(road, user, "_orm_search_read", model, fields=["id"], order="id", limit=200,
                                    offset=offset, rules=rules, **args)
            if status == 403:
                return None
            self.assertEqual(status, 200, (road, model, body))
            ids += [r["id"] for r in body["records"]]
            offset += len(body["records"])
            if not body["truncated"]:
                self.assertEqual(len(ids), body["count"], (road, model))
                return set(ids)

    def test_01_never_more_never_less(self):
        checked = 0
        for name, user in self.users.items():
            for model in self.MODELS:
                if model not in self.env:
                    continue
                expected = self.odoo(user, model)
                for road, rules in (("channel", None), ("channel", "owner_v1"), ("reporting_user", None)):
                    got = self.module(road, user, model, rules)
                    self.assertEqual(got, expected, "%s, %s, %s, %s: more %s, less %s" % (
                        name, model, road, rules, sorted((got or set()) - (expected or set()))[:5],
                        sorted((expected or set()) - (got or set()))[:5]))
                if expected:
                    status, body = self.ask("channel", user, "_orm_read_group", model)
                    if status == 403 and model == "hr.employee" and VERSION < 20:
                        # Odoo's search gives everyone the public cards; its own total refuses.
                        with self.assertRaises(AccessError):
                            self.env[model].with_user(user).read_group([], ["id:count(id)"], [])
                        continue
                    self.assertEqual(status, 200, (name, model, body))
                    self.assertEqual(body["groups"][0]["count"], len(expected), (name, model))
                    checked += 1
        self.assertGreater(checked, 15)
        ours = self.module("channel", self.users["one company, staff"], "res.users")
        self.assertIn(self.colleague.id, ours, "works for this company, though their main one is another")

    def test_02_companies_named_only_those(self):
        user = self.users["two companies, manager"]
        for model in self.MODELS:
            if model not in self.env:
                continue
            for company in (self.one, self.two):
                field = self.env[model]._fields.get("company_id")
                only = ["|", ("company_id", "=", False), ("company_id", "=", company.id)] if field else []
                got = self.module("channel", user, model, company_ids=company.ids)
                self.assertEqual(got, self.odoo(user, model, only, company), (model, company.name))
            # All of the user's companies named, in another order: nothing is left out.
            both = (self.two | self.one)
            self.assertEqual(self.module("channel", user, model, company_ids=[self.two.id, self.one.id]),
                             self.odoo(user, model, (), both), model)
        self.assertEqual(self.ask("channel", user, "_orm_search_read", "res.partner",
                                  company_ids=[self.away.id]), (400, "company_invalid"))

    def test_03_with_more_rights_than_a_person_the_filter_stays(self):
        user = self.users["one company, staff"]
        for model in ("res.partner", "product.template", "account.move", "stock.quant"):
            if model not in self.env:
                continue
            everything = self.env[model].sudo().search([("company_id", "in", [False, self.one.id])])
            for rules in (None, "owner_v1"):
                self.assertEqual(self.module("sudo", user, model, rules), set(everything.ids), (model, rules))


# ---------------------------------------------------------------------------
# employees and timesheets: the asking user's rights, with and without "rules"
# ---------------------------------------------------------------------------
@tagged(*DEEP)
class TestHrWithoutRules(HrCase):
    def setUp(self):
        super().setUp()
        self.models = [m for m in sorted(ORM_HR_MODELS) + ["hr.employee"] if m in self.env]
        if "employee_id" in self.env["account.analytic.line"]._fields if "account.analytic.line" in self.env else False:
            self.models.append("account.analytic.line")
            account = {"name": "STYD 0.14 cost centre"}
            if "account.analytic.plan" in self.env:
                account["plan_id"] = self.env["account.analytic.plan"].create({"name": "STYD 0.14 plan"}).id
            account = self.env["account.analytic.account"].create(account)
            self.env["account.analytic.line"].create([
                {"name": "STYD 0.14 line", "unit_amount": 3, "amount": -90, "account_id": account.id,
                 "employee_id": e.id, "user_id": e.user_id.id} for e in (self.emp_plain, self.emp_officer)])

    def odoo_shown(self, user, model):
        Model = self.env[model].with_user(user).with_context(allowed_company_ids=user.company_ids.ids)
        try:
            return set(Model.search([]).ids)
        except AccessError:
            return None

    def said(self, out):
        """Status and body. (On Odoo 15 and 16, "__last_update" of a report is the time of the reading.)"""
        body = dict(out["body"])
        if body.get("records"):
            body["records"] = [{k: v for k, v in row.items() if k != "__last_update"} for row in body["records"]]
        return out["status"], body

    def test_01_the_same_answer_over_the_channel(self):
        for user in (self.plain, self.officer):
            for model in self.models:
                stored = [f for f, i in self.env[model].fields_get().items()
                          if i.get("store") and i["type"] in ("char", "many2one", "date", "float", "selection")][:25]
                for op, args in (("orm.search_read", {"fields": stored, "order": "id", "limit": 20}),
                                 ("orm.search_read", {"limit": 3, "order": "id"}),
                                 ("orm.read_group", {"aggregates": []}), ("orm.fields", {})):
                    if model == "account.analytic.line" and op == "orm.fields":
                        continue  # (a listed model: its fields as before)
                    old = self.run_op(op, dict(args, model=model), user)
                    new = self.run_op(op, dict(args, model=model, rules="owner_v1"), user)
                    self.assertEqual(self.said(old), self.said(new), (model, op, user.login))
                shown = self.odoo_shown(user, model)
                out = self.run_op("orm.search_read", {"model": model, "fields": ["id"], "limit": 200}, user)
                if shown is None:
                    # (A timesheet line is a model of the list: its refusal keeps its 0.12 name.)
                    self.assertEqual((out["status"], out["body"]["error"]), (
                        403, "access_denied" if model == "account.analytic.line" else "odoo_access_denied"), model)
                else:
                    self.assertEqual(out["body"]["count"], len(shown), (model, user.login))

    def test_02_by_the_token_as_the_reporting_user(self):
        orm = self.env["styd.odoo.bridge.orm"].sudo()
        for user in (self.plain, self.officer):
            self.env["styd.odoo.bridge.service"]._icp_set(OWNER_ICP, str(user.id))
            for model in self.models:
                shown = self.odoo_shown(user, model)
                for mode in ({}, {"owner_rights": True}):
                    try:
                        body = orm._orm_search_read(model, fields=["id"], limit=200, **mode)
                    except (AccessError, StydOrmError) as exc:
                        self.assertIsNone(shown, (model, mode, exc))
                        continue
                    self.assertEqual(body["count"], len(shown or ()), (model, mode, user.login))

    def test_03_a_timesheet_cost_as_odoo_gives_it(self):
        if "account.analytic.line" not in self.models:
            self.skipTest("hr_timesheet is not installed")
        Line = self.env["account.analytic.line"]
        for user in (self.plain, self.officer):
            for fields_ in (["name", "amount"], ["name", "account_id", "unit_amount"]):
                out = self.run_op("orm.search_read", {"model": Line._name, "fields": fields_, "order": "id",
                                                      "domain": [["name", "=", "STYD 0.14 line"]]}, user)
                self.assertNotEqual(out["status"], 400, out["body"])
                if out["status"] == 200 and "amount" in fields_:
                    for row in out["body"]["records"]:
                        self.assertEqual(row["amount"], Line.browse(row["id"]).with_user(user).amount)


# ---------------------------------------------------------------------------
# the four small readings
# ---------------------------------------------------------------------------
@tagged(*DEEP)
class TestIdsOfAGroup(RoadsCase):
    def setUp(self):
        super().setUp()
        self.partners = self.env["res.partner"].create([
            {"name": "STYD ids %d" % i, "city": city, "color": i} for i, city in enumerate("AABBBC")])
        self.user = self.new_user("ids")
        self.flush()

    def test_01_sum_and_ends(self):
        expected = {}
        for partner in self.partners:
            expected.setdefault(partner.city, []).append(partner.id)
        ask = {"domain": [["id", "in", self.partners.ids]], "group_by": ["city"]}
        for aggregates in (["id:sum"], ["id:sum", "color:sum"], ["id:sum", "id:min", "id:max"],
                           ["id:max", "color:sum", "id:sum", "id:min"]):
            for road, (status, body) in self.roads(self.user, "_orm_read_group", "res.partner",
                                                   aggregates=aggregates, **ask):
                self.assertEqual((status, body if status != 200 else body["aggregates"]), (200, aggregates), road)
                self.assertEqual(len(body["groups"]), 3, road)
                for group in body["groups"]:
                    ids = expected[group["city"]]
                    wanted = {"city": group["city"], "count": len(ids), "id": sum(ids)}
                    if "color:sum" in aggregates:
                        wanted["color"] = sum(self.partners.filtered(lambda p: p.id in ids).mapped("color"))
                    if "id:min" in aggregates:
                        wanted.update({"__id_low": min(ids), "__id_high": max(ids)})
                    self.assertEqual(group, wanted, (road, aggregates))

    def test_02_alone_ordered_and_refused(self):
        ask = {"domain": [["id", "in", self.partners.ids]]}
        for road, (status, body) in self.roads(self.user, "_orm_read_group", "res.partner", aggregates=["id:max"], **ask):
            self.assertEqual((status, body["groups"][0]["id"]), (200, max(self.partners.ids)), (road, "as before"))
        for road, (status, body) in self.roads(self.user, "_orm_read_group", "res.partner", group_by=["city"],
                                               aggregates=["id:sum"], order="id desc", limit=2, **ask):
            self.assertEqual(status, 200, (road, body))
            sums = [g["id"] for g in body["groups"]]
            self.assertEqual((len(sums), sums), (2, sorted(sums, reverse=True)), road)
            self.assertEqual(sums[0], sum(self.partners.filtered(lambda p: p.city == "B").ids), road)
        for bad in (["id:min", "id:max"], ["id:sum", "id:sum"], ["color:sum", "color:min"]):
            for road, answer in self.roads(self.user, "_orm_read_group", "res.partner", aggregates=bad, **ask):
                self.assertEqual(answer, (400, "field_not_allowed"), (road, bad))

    def test_03_any_model(self):
        countries = self.env["res.country"].search([("currency_id", "!=", False)], limit=12)
        status, body = self.ask("channel", self.user, "_orm_read_group", "res.country", group_by=["currency_id"],
                                domain=[["id", "in", countries.ids]], aggregates=["id:sum", "id:min", "id:max"])
        self.assertEqual(status, 200, body)
        for group in body["groups"]:
            ids = countries.filtered(lambda c: c.currency_id.id == group["currency_id"][0]).ids
            self.assertEqual((group["count"], group["id"], group["__id_low"], group["__id_high"]),
                             (len(ids), sum(ids), min(ids), max(ids)))


@tagged(*DEEP)
class TestAccountCompanies(RoadsCase):
    def test_01_ids_only_when_named(self):
        if "account.account" not in self.env or "company_ids" not in self.env["account.account"]._fields:
            self.skipTest("an account belongs to one company here (Odoo 15 to 17), or account is not installed")
        other = self.env["res.company"].create({"name": "STYD accounts other"})
        account = self.env["account.account"].create(
            {"name": "STYD account", "code": "987650", "account_type": "expense"})
        account.with_company(other).write({"code": "987650", "company_ids": [Command.link(other.id)]})
        user = self.new_user("accounts", ["account.group_account_invoice"])
        self.flush()
        ask = {"domain": [["id", "=", account.id]]}
        shown = account.with_user(user).with_context(allowed_company_ids=user.company_ids.ids).read(["company_ids"])[0]
        for road in ("channel", "reporting_user", "sudo"):
            status, body = self.ask(road, user, "_orm_search_read", "account.account", fields=["name", "company_ids"], **ask)
            self.assertEqual(status, 200, (road, body))
            wanted = self.env.company.ids if road == "sudo" else shown["company_ids"]
            self.assertEqual(sorted(body["records"][0]["company_ids"]), sorted(wanted), road)
            status, body = self.ask(road, user, "_orm_search_read", "account.account", **ask)
            self.assertNotIn("company_ids", body["records"][0], "only when named")


@tagged(*DEEP)
class TestChildOf(RoadsCase):
    def setUp(self):
        super().setUp()
        if "stock.quant" not in self.env:
            self.skipTest("stock is not installed")
        warehouse = self.env["stock.warehouse"].search([("company_id", "=", self.env.company.id)], limit=1)
        Location = self.env["stock.location"]

        def place(name, parent):
            return Location.create({"name": name, "location_id": parent.id, "usage": "internal",
                                    "company_id": self.env.company.id})
        self.top = place("STYD top", warehouse.lot_stock_id)
        self.shelf, self.closed = place("STYD shelf", self.top), place("STYD closed", self.top)
        self.box = place("STYD box in a closed place", self.closed)
        self.beside = place("STYD beside", warehouse.lot_stock_id)
        fields_ = self.env["product.template"]._fields
        kind = {"is_storable": True} if "is_storable" in fields_ else {
            "detailed_type" if "detailed_type" in fields_ else "type": "product"}
        self.product = self.env["product.product"].create(dict({"name": "STYD child_of"}, **kind))
        self.quants = {}
        for place_, quantity in ((self.top, 1), (self.shelf, 2), (self.closed, 4), (self.box, 8), (self.beside, 16)):
            self.env["stock.quant"]._update_available_quantity(self.product, place_, quantity)
        self.flush()
        # (Archived with goods in it, as a place closed long ago: Odoo's screen would refuse now.)
        self.cr.execute("UPDATE stock_location SET active = false WHERE id = %s", (self.closed.id,))
        self.flush()
        self.other = self.env["res.company"].create({"name": "STYD places other"})
        self.away = Location.create({"name": "STYD away", "usage": "internal", "company_id": self.other.id})
        self.user = self.new_user("places", ["stock.group_stock_user"])
        self.flush()

    def test_01_what_odoo_itself_answers(self):
        """Odoo's own child_of on a link: without the archived place on 15 and 16, with it since 17."""
        found = self.env["stock.quant"].with_user(self.user).search(
            [("product_id", "=", self.product.id), ("location_id", "child_of", self.top.id)])
        self.assertEqual(sum(found.mapped("quantity")), 15 if VERSION >= 17 else 11)

    def test_02_the_same_on_every_version(self):
        mine = ["product_id", "=", self.product.id]
        for value, total in ((self.top.id, 15), ([self.top.id], 15), ([self.shelf.id, self.beside.id], 18),
                             (self.closed.id, 12)):
            domain = [mine, ["location_id", "child_of", value]]
            for road, (status, body) in self.roads(self.user, "_orm_search_read", "stock.quant", domain=domain,
                                                   fields=["quantity"]):
                self.assertEqual((status, body if status != 200 else sum(r["quantity"] for r in body["records"])),
                                 (200, total), (road, value))
            for road, (status, body) in self.roads(self.user, "_orm_read_group", "stock.quant", domain=domain,
                                                   aggregates=["quantity:sum"]):
                self.assertEqual((status, body["groups"][0]["quantity"]), (200, total), (road, value))
        domain = ["!", ["location_id", "child_of", self.top.id], mine]
        for road, (status, body) in self.roads(self.user, "_orm_read_group", "stock.quant", domain=domain,
                                               aggregates=["quantity:sum"]):
            self.assertEqual((status, body["groups"][0]["quantity"]), (200, 16), road)

    def test_03_on_the_places_themselves(self):
        status, body = self.ask("channel", self.user, "_orm_search_read", "stock.location", fields=["name"],
                                domain=[["location_id", "child_of", self.top.id]])
        self.assertEqual((status, {r["id"] for r in body["records"]}), (200, {self.top.id, self.shelf.id, self.box.id}))

    def test_04_never_around_a_right_never_a_text(self):
        def answers(model, leaf, roads=("channel", "reporting_user")):
            for road in roads:
                for rules in (None, "owner_v1"):
                    yield self.ask(road, self.user, "_orm_search_read", model, domain=[leaf], fields=["id"], rules=rules)
        self.assertFalse(self.env["stock.location"].with_user(self.user).search([("id", "=", self.away.id)]))
        for value in (self.away.id, [self.top.id, self.away.id], 999999999):
            for answer in answers("stock.quant", ["location_id", "child_of", value]):
                self.assertEqual(answer, (400, "domain_invalid"), value)
        for value in ("STYD top", [], ["STYD top"], True, 0, -1, None, [self.top.id, "x"]):
            for answer in answers("stock.quant", ["location_id", "child_of", value], ("channel", "sudo")):
                self.assertEqual(answer, (400, "domain_invalid"), value)
        for model, field in (("stock.quant", "product_id"), ("stock.quant", "quantity"), ("res.partner", "parent_id"),
                             ("res.partner", "name")):
            for answer in answers(model, [field, "child_of", 1], ("channel", "sudo")):
                self.assertIn(answer, ((400, "operator_not_allowed"),), (model, field))
        for answer in answers("stock.quant", ["location_id", "parent_of", self.top.id], ("channel", "sudo")):
            self.assertEqual(answer, (400, "operator_not_allowed"))
