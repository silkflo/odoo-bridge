"""0.14: a question that names no company is read as on Odoo's own screen: the default company
of the Odoo user comes first, whatever Odoo's own order of the companies. The first company gives
the reports their currency, and the values kept by company (a cost, an account's code).

All data here is made up."""

import hashlib
import json
from types import SimpleNamespace

from odoo import Command, fields
from odoo.tests import tagged
from odoo.tests.common import HttpCase

from odoo.addons.styd_odoo_bridge.models import bridge_channel_executor as ex
from odoo.addons.styd_odoo_bridge.models import bridge_orm

from . import test_token_read_modes as modes  # (the module: its tests are not run twice)
from .channel_common import GROUPS, flush_env
from .test_token_read_modes import READ_GROUP, SEARCH_READ, TokenModesCase


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestDefaultCompanyFirst(TokenModesCase, HttpCase):
    """Three companies, two currencies; the reporting user's default company is Odoo's last one."""

    call = modes.TestTokenModesHttp.call

    def setUp(self):
        super().setUp()
        self.icp._icp_set("styd_odoo_bridge.enabled", "True")
        self.icp._icp_set("styd_odoo_bridge.token_hash", hashlib.sha256(modes.TOKEN.encode("utf-8")).hexdigest())
        self.icp._icp_set("styd_odoo_bridge.token", False)
        self.key = self.env["styd.odoo.bridge.member.key"].sudo()._regenerate()
        self.main, self.default = self.env.company, self.other_company
        self.third = self.env["res.company"].create({"name": "STYD 0.14 Third Co",
                                                     "currency_id": self.main.currency_id.id})
        self.currency = self.env["res.currency"].with_context(active_test=False).search(
            [("name", "=", "GBP" if self.main.currency_id.name != "GBP" else "EUR")])
        self.currency.active = True
        self.default.currency_id = self.currency
        for sequence, company in enumerate((self.main, self.third, self.default), 1):
            company.sequence = sequence
            self.env["res.currency.rate"].create({
                "currency_id": self.currency.id, "rate": 0.8, "company_id": company.id, "name": fields.Date.today()})
        self.companies = self.main | self.third | self.default
        self.manager.write({"company_ids": [Command.set(self.companies.ids)], "company_id": self.default.id, GROUPS: [
            Command.link(self.env.ref("account.group_account_invoice").id), Command.link(self.group.id)]})
        taxes = "tax_ids" if "tax_ids" in self.env["purchase.order.line"]._fields else "taxes_id"
        for company, currency, price in ((self.default, self.currency, 8.0), (self.third, self.main.currency_id, 3.0)):
            self.env["purchase.order"].with_company(company).create({
                "partner_id": self.vendor.id, "company_id": company.id, "currency_id": currency.id,
                "order_line": [Command.create({"product_id": self.product.id, "product_qty": 5, "price_unit": price,
                                               taxes: [Command.clear()]})]})
        for company, cost in ((self.main, 11.0), (self.third, 22.0), (self.default, 33.0)):
            self.product.with_company(company).standard_price = cost
        flush_env(self.env)
        self.set_owner(self.manager)
        self.forget()
        self.in_odoo_s_order = self.manager.company_ids.ids
        self.on_screen = [self.default.id] + [c for c in self.in_odoo_s_order if c != self.default.id]
        self.assertNotEqual(self.in_odoo_s_order[0], self.default.id, "Odoo's own order starts with another one")

    def forget(self):
        """Nothing kept in memory: a report's amounts do not say that they depend on the companies."""
        if hasattr(self.env, "invalidate_all"):
            self.env.invalidate_all()
        else:  # Odoo 15
            self.env["base"].invalidate_cache()

    def ways(self):
        """The token's three modes, with and without "rules"."""
        for mode, member in (("sudo", None), ("reporting_user", None), ("per_member", self.manager)):
            self.set_mode(mode)
            self.restrict(mode == "per_member")
            for rules in (None, "owner_v1"):
                yield mode, member, {"rules": rules} if rules else {}

    def answers(self, path, **body):
        """The same question by each way, then by the outbound channel."""
        for mode, member, rules in self.ways():
            status, answer = self.call(path, dict(body, **rules), member=member)
            self.assertEqual(status, 200, (mode, rules, answer))
            yield (mode, rules), answer
        if "company_ids" not in body:
            env = self.env(user=self.manager.id, context=ex.member_context(self.manager))
            op = "orm.read_group" if path == READ_GROUP else "orm.search_read"
            status, answer, _rows, _detail = ex._run_member_op(env, op, dict(body), self.env.ref("base.user_admin").id)
            self.assertEqual(status, 200, answer)
            yield "channel", json.loads(json.dumps(answer, default=str))

    def report(self, companies):
        """Odoo's own figures by company, for this user, with these companies ticked in this order."""
        self.forget()
        Report = self.env["purchase.report"].with_user(self.manager).with_context(allowed_company_ids=companies)
        records = Report.search([("partner_id", "=", self.vendor.id)])
        return {c.id: sum(records.filtered(lambda r: r.company_id == c).mapped("price_total"))
                for c in records.mapped("company_id")}

    def test_01_a_report_in_the_default_company_s_currency(self):
        ask = {"model": "purchase.report", "domain": [["partner_id", "=", self.vendor.id]],
               "group_by": ["company_id"], "aggregates": ["price_total:sum"]}
        want = self.report(self.on_screen)
        self.assertAlmostEqual(want[self.default.id], 40.0, 2, "its own amount, in its own currency")
        self.assertNotAlmostEqual(want[self.default.id], self.report(self.in_odoo_s_order)[self.default.id], 2)
        for way, answer in self.answers(READ_GROUP, **ask):
            got = {g["company_id"][0]: g["price_total"] for g in answer["groups"]}
            self.assertEqual(sorted(got), sorted(want), (way, "the same companies"))
            for company, value in want.items():
                self.assertAlmostEqual(got[company], value, 2, (way, company))

    def test_02_the_order_styd_names_stays(self):
        named = [self.third.id, self.default.id, self.main.id]
        want = self.report(named)
        for way, answer in self.answers(READ_GROUP, model="purchase.report", company_ids=named,
                                        domain=[["partner_id", "=", self.vendor.id]],
                                        group_by=["company_id"], aggregates=["price_total:sum"]):
            got = {g["company_id"][0]: g["price_total"] for g in answer["groups"]}
            self.assertEqual(sorted(got), sorted(want), way)
            for company, value in want.items():
                self.assertAlmostEqual(got[company], value, 2, (way, company))
        for way, answer in self.answers(SEARCH_READ, model="product.product", fields=["standard_price"],
                                        domain=[["id", "=", self.product.id]], company_ids=named):
            self.assertEqual(answer["records"][0]["standard_price"], 22.0, way)

    def test_03_a_cost_of_the_default_company(self):
        for way, answer in self.answers(SEARCH_READ, model="product.product", fields=["standard_price"],
                                        domain=[["id", "=", self.product.id]]):
            self.assertEqual(answer["records"][0]["standard_price"], 33.0, way)

    def test_04_an_account_s_code_of_the_default_company(self):
        if "code_store" not in self.env["account.account"]._fields:
            self.skipTest("an account has one code before Odoo 18")
        codes = {self.main: "STYDM14", self.third: "STYDT14", self.default: "STYDD14"}
        account = self.env["account.account"].with_context(allowed_company_ids=self.companies.ids).create({
            "name": "STYD 0.14 shared account", "account_type": "asset_current",
            "company_ids": [Command.set(self.companies.ids)],
            "code_mapping_ids": [Command.create({"company_id": c.id, "code": code}) for c, code in codes.items()]})
        flush_env(self.env)
        self.env.cr.execute("SELECT code_store ->> %s FROM account_account WHERE id = %s",
                            (str(self.default.id), account.id))
        self.assertEqual(self.env.cr.fetchone()[0], "STYDD14", "the database's own value")
        for way, answer in self.answers(SEARCH_READ, model="account.account", fields=["code"],
                                        domain=[["id", "=", account.id]]):
            self.assertEqual(answer["records"][0]["code"], "STYDD14", way)

    def test_05_the_same_companies(self):
        """Only the order: never one company more, never one less."""
        orm = self.env["styd.odoo.bridge.orm"].sudo()
        self.assertEqual(orm._orm_scope_companies().ids, self.on_screen)
        self.assertEqual(bridge_orm.default_company_first(self.manager).ids, self.on_screen)
        for mode in ({}, {"owner_rights": True}):
            for model in ("sale.order", "purchase.order", "res.partner"):
                count = orm._orm_search_read(model, fields=["id"], limit=1, **mode)["count"]
                named = orm._orm_search_read(model, fields=["id"], limit=1, company_ids=self.in_odoo_s_order, **mode)
                self.assertEqual(count, named["count"], (model, mode))
        # A default company that is not one of the user's (Odoo refuses to save it): the list as it is.
        two = self.main | self.third
        self.assertEqual(bridge_orm.default_company_first(SimpleNamespace(company_ids=two, company_id=self.default)), two)
