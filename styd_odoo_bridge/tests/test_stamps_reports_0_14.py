"""0.14: the cleaning of old signature stamps never refuses a valid request, and the reports
of a company group with several currencies are read in a read-only transaction.

All data here is made up."""

import hashlib
import secrets
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import babel.dates
from psycopg2 import InterfaceError, OperationalError, errors
from psycopg2.pool import PoolError

from odoo import Command, fields, sql_db
from odoo.release import version_info
from odoo.tests import tagged
from odoo.tests.common import HttpCase, TransactionCase
from odoo.tools.misc import get_lang

from odoo.addons.styd_odoo_bridge.controllers import bridge_api
from odoo.addons.styd_odoo_bridge.models import bridge_channel_protocol as proto
from odoo.addons.styd_odoo_bridge.models import bridge_token_signature as tsig

from . import test_token_read_modes as modes  # (the module: its tests are not run twice)
from .channel_common import GROUPS, flush_env
from .test_token_read_modes import READ_GROUP, SEARCH_READ, TokenModesCase

SEEN = "styd.odoo.bridge.channel.seen"
OLD = 300


class AlwaysDue(list):
    """The time of the last cleaning, as each new worker sees it: a cleaning is due."""

    def __getitem__(self, index):
        return -1e12


@tagged("post_install", "-at_install")
class TestStampSweep(TransactionCase):
    """Several Odoo workers: real connections to the database, each with its own transaction."""

    def setUp(self):
        super().setUp()
        self.db = sql_db.db_connect(self.env.cr.dbname)
        self.mark = "sweep-%s-" % secrets.token_hex(6)
        self.now = int(time.time() * 1000)
        self.addCleanup(self.real, "DELETE FROM styd_odoo_bridge_channel_seen WHERE request_id LIKE %s",
                        "%" + self.mark + "%")
        self.old_stamps()
        # (A real worker makes its own environment; here Odoo holds the registry's lock while tests run.)
        environment = SimpleNamespace(Environment=lambda cr, uid, context: self.env)
        worker = SimpleNamespace(env=SimpleNamespace(registry=SimpleNamespace(cursor=self.db.cursor)))
        for name, value in (("api", environment), ("request", worker), ("_nonce_gc_at", AlwaysDue([0.0]))):
            patcher = patch.object(bridge_api, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def real(self, query, *params):
        with self.db.cursor() as cr:
            cr.execute(query, params)
            return cr.fetchall() if cr.description else cr.rowcount

    def old_stamps(self):
        self.real("INSERT INTO styd_odoo_bridge_channel_seen (request_id, seen_ms) "
                  "SELECT 'old-' || %s || i, %s FROM generate_series(1, %s) i",
                  self.mark, self.now - proto.REPLAY_TTL_MS - 5000, OLD)

    def stamps(self, like):
        return self.real("SELECT count(*) FROM styd_odoo_bridge_channel_seen WHERE request_id LIKE %s", like)[0][0]

    def record(self, name):
        return bridge_api.StydBridgeApi()._record_nonce(self.mark + name, self.now)

    def at_once(self, names):
        """One worker for each name, all at the same moment; their answers."""
        start, answers = threading.Barrier(len(names)), [None] * len(names)

        def worker(index, name):
            start.wait(10)
            answers[index] = self.record(name)

        threads = [threading.Thread(target=worker, args=item) for item in enumerate(names)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        return answers

    def test_01_another_worker_is_cleaning(self):
        """It holds the old rows; the request neither waits for it nor is refused."""
        other = self.db.cursor()
        self.addCleanup(other.close)
        other.execute("DELETE FROM styd_odoo_bridge_channel_seen WHERE request_id LIKE %s", ("old-" + self.mark + "%",))
        timer = threading.Timer(2.0, other.commit)
        timer.start()
        started = time.monotonic()
        answer = self.record("valid")
        took = time.monotonic() - started
        timer.join()
        self.assertTrue(answer, "a valid request is accepted")
        self.assertLess(took, 1.5, "without waiting for the other worker")
        self.assertFalse(self.record("valid"), "its stamp is kept: the same request again is refused")

    def test_02_postgresql_refuses_the_cleaning(self):
        def refused(seen, cr, now_ms):
            raise errors.SerializationFailure("could not serialize access due to concurrent delete")

        with patch.object(type(self.env[SEEN]), "_gc_raw", refused):
            self.assertTrue(self.record("kept"))
            self.assertFalse(self.record("kept"), "a stamp already used is still refused")

    def test_03_valid_requests_at_the_same_moment(self):
        for turn in range(5):
            self.old_stamps_again(turn)
            self.assertEqual(self.at_once(["many-%d-%d" % (turn, i) for i in range(8)]), [True] * 8)
        self.assertTrue(self.record("last"))
        self.assertEqual(self.stamps("old-" + self.mark + "%"), 0, "the old stamps are cleaned")
        self.assertEqual(self.stamps("%" + self.mark + "many-%"), 40, "the new ones are kept")

    def old_stamps_again(self, turn):
        if turn:
            self.record("between-%d" % turn)
            self.old_stamps()

    def test_04_one_stamp_at_the_same_moment(self):
        for turn in range(5):
            answers = self.at_once(["once-%d" % turn] * 8)
            self.assertEqual(sorted(answers), [False] * 7 + [True], "one worker accepts it, no other")
            self.assertFalse(self.record("once-%d" % turn))

    def broken(self, times, error=None):
        """The stamp's insert fails that many times, then works."""
        real, left = type(self.env[SEEN])._record_raw, [times]

        def insert(seen, cr, *args):
            if left[0]:
                left[0] -= 1
                raise error or errors.SerializationFailure("could not serialize access due to concurrent update")
            return real(seen, cr, *args)

        return patch.object(type(self.env[SEEN]), "_record_raw", insert)

    def test_05_the_database_never_stores_the_stamp(self):
        """No stamp stored, nothing accepted, and it is not called a replay."""
        with patch.object(bridge_api, "_NONCE_WAITS_S", (0,) * 5), self.broken(99), \
                self.assertLogs("odoo.addons.styd_odoo_bridge.controllers.bridge_api", "WARNING"):
            with self.assertRaises(bridge_api.StampNotStored):
                self.record("unstored")
        self.assertEqual(self.stamps("%" + self.mark + "unstored"), 0)
        self.assertTrue(self.record("unstored"), "the same request, sent again: accepted")
        self.assertFalse(self.record("unstored"))

    def test_06_an_error_that_passes(self):
        """Tried again: the good request is accepted once, a used stamp stays refused."""
        for turn, error in enumerate((None, OperationalError("server closed the connection"),
                                      InterfaceError("connection already closed"), PoolError("The pool is full"))):
            with patch.object(bridge_api, "_NONCE_WAITS_S", (0,) * 5):
                with self.broken(5, error):
                    self.assertTrue(self.record("passing-%d" % turn), error)
                with self.broken(2, error):
                    self.assertFalse(self.record("passing-%d" % turn), error)
        with self.broken(1, ValueError("not one that passes")), self.assertLogs(level="WARNING"):
            with self.assertRaises(bridge_api.StampNotStored):
                self.record("other")

    def test_07_a_connection_lost_during_the_commit(self):
        """PostgreSQL stored the stamp, Odoo never heard it: this request's own stamp is not a
        replay. The stamp of another request is, also after the same error."""
        lost = [True]

        class Cursor:
            def __init__(self, cr):
                self.cr = cr

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.cr.close()

            def commit(self):
                self.cr.commit()
                if lost[0]:
                    lost[0] = False
                    raise OperationalError("server closed the connection unexpectedly")

            def __getattr__(self, name):
                return getattr(self.cr, name)

        registry = SimpleNamespace(cursor=lambda: Cursor(self.db.cursor()))
        worker = SimpleNamespace(env=SimpleNamespace(registry=registry))
        with patch.object(bridge_api, "request", worker), patch.object(bridge_api, "_NONCE_WAITS_S", (0,) * 5):
            self.assertTrue(self.record("lost"))
            self.assertFalse(lost[0])
            self.assertFalse(self.record("lost"), "sent a second time: refused")
            lost[0] = True
            self.assertFalse(self.record("lost"), "a copy that meets the same error: refused")


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestReportsInSeveralCurrencies(TokenModesCase, HttpCase):
    """Two companies, two currencies: Odoo 18 and 19 build a temporary table for these reports."""

    call = modes.TestTokenModesHttp.call

    def setUp(self):
        super().setUp()
        self.icp._icp_set("styd_odoo_bridge.enabled", "True")
        self.icp._icp_set("styd_odoo_bridge.token_hash", hashlib.sha256(modes.TOKEN.encode("utf-8")).hexdigest())
        self.icp._icp_set("styd_odoo_bridge.token", False)
        self.key = self.env["styd.odoo.bridge.member.key"].sudo()._regenerate()
        self.main = self.env.company
        other = "GBP" if self.main.currency_id.name != "GBP" else "EUR"
        self.currency = self.env["res.currency"].with_context(active_test=False).search([("name", "=", other)])
        self.currency.active = True
        self.other_company.currency_id = self.currency
        self.env["res.currency.rate"].create({"currency_id": self.currency.id, "rate": 0.8, "company_id": self.main.id,
                                              "name": fields.Date.today()})
        both = (self.main | self.other_company).ids
        self.manager.write({"company_ids": [Command.set(both)], GROUPS: [
            Command.link(self.env.ref("account.group_account_invoice").id), Command.link(self.group.id)]})
        taxes = "tax_ids" if "tax_ids" in self.env["sale.order.line"]._fields else "tax_id"  # (15 to 18)
        purchase_taxes = "tax_ids" if "tax_ids" in self.env["purchase.order.line"]._fields else "taxes_id"
        prices = self.env["product.pricelist"].create({"name": "STYD 0.14 other currency", "currency_id": self.currency.id,
                                                       "company_id": self.other_company.id})
        order = self.env["sale.order"].with_company(self.other_company).create({
            "partner_id": self.customer.id, "company_id": self.other_company.id, "user_id": self.manager.id,
            "pricelist_id": prices.id,
            "order_line": [Command.create({"product_id": self.product.id, "product_uom_qty": 3, "price_unit": 8.0,
                                           taxes: [Command.clear()]})]})
        purchase = self.env["purchase.order"].with_company(self.other_company).create({
            "partner_id": self.vendor.id, "company_id": self.other_company.id, "currency_id": self.currency.id,
            "order_line": [Command.create({"product_id": self.product.id, "product_qty": 5, "price_unit": 8.0,
                                           purchase_taxes: [Command.clear()]})]})
        self.assertEqual((order.currency_id, purchase.currency_id), (self.currency, self.currency))
        flush_env(self.env)
        self.set_owner(self.manager)
        self.reports = [("sale.report", "price_total", 24.0), ("purchase.report", "price_total", 40.0),
                        ("account.invoice.report", "price_subtotal", None)]

    def in_main(self, amount):
        """The amount in the first company's currency, at the rates of this Odoo (the demo data has its own).

        (Odoo 20 converts with the rates dated before the day it is given: tomorrow, for today's rate.)"""
        tomorrow = fields.Date.add(fields.Date.today(), days=1)
        return self.currency._convert(amount, self.main.currency_id, self.main, tomorrow, round=False)

    def ways(self):
        """The three ways a report is read: the token's two modes, and the member's own rights."""
        for mode, member in (("sudo", None), ("reporting_user", None), ("per_member", self.manager)):
            self.set_mode(mode)
            self.restrict(mode == "per_member")
            for rules in (None, "owner_v1"):
                yield mode, member, rules

    def test_01_the_fields_and_the_figures(self):
        partners = [["partner_id", "in", [self.customer.id, self.vendor.id]]]
        for mode, member, rules in self.ways():
            for model, amount, expected in self.reports:
                said = (mode, rules, model)
                path = "/styd_bridge/v1/models/%s/fields" % model
                if rules and member is None:
                    status, body = self.call(path + "?rules=owner_v1")
                else:  # (the signature covers the path alone)
                    status, body = self.call(path, member=member)
                if model == "account.invoice.report" and not rules and status != 200:
                    self.assertEqual(body["error"], "model_not_allowed", said)  # as before: only with "rules"
                    continue
                self.assertEqual(status, 200, (said, body))
                listed = {f["name"]: f for f in body["fields"]}
                self.assertIn(amount, listed, said)
                self.assertFalse([n for n, f in listed.items() if f.get("hidden") == "odoo_access_denied"
                                  and n in self.env[model].with_user(self.manager).fields_get()], said)
                # (The amounts are in the currency of the first company: the first one named, or
                # without names the default company of the user the read runs as.)
                named = (self.main | self.other_company).ids
                for companies in (None, named, named[::-1]):
                    word = dict({"rules": rules} if rules else {}, **({"company_ids": companies} if companies else {}))
                    said = (mode, rules, model, companies)
                    status, body = self.call(READ_GROUP, dict(word, model=model, domain=partners, group_by=["company_id"],
                                                              aggregates=[amount + ":sum"]), member=member)
                    self.assertEqual(status, 200, (said, body))
                    got = {g["company_id"][0]: g[amount] for g in body["groups"]}
                    Report = self.env[model].with_user(self.manager).with_context(
                        allowed_company_ids=companies or named)
                    records = Report.search(partners)
                    want = {company.id: sum(records.filtered(lambda r: r.company_id == company).mapped(amount))
                            for company in records.mapped("company_id")}
                    self.assertEqual(sorted(got), sorted(want), said)
                    for company_id, value in want.items():
                        self.assertAlmostEqual(got[company_id], value, 2, said)
                    if expected and companies:
                        # (Odoo 15 keeps each company's sales in that company's own currency, whoever comes first.)
                        own = companies != named or (version_info[0] == 15 and model == "sale.report")
                        value = expected if own else self.in_main(expected)
                        self.assertAlmostEqual(got[self.other_company.id], value, 2, said)
                    status, body = self.call(SEARCH_READ, dict(word, model=model, domain=partners,
                                                               fields=["company_id", amount]), member=member)
                    self.assertEqual((status, body["count"]), (200, len(records)), said)

    def test_04_a_stamp_the_database_could_not_store(self):
        """The signature is good: never "signature_invalid". Sent again as it is, it is read."""
        self.set_mode("per_member")
        self.restrict(True)
        ask = (SEARCH_READ, {"model": "res.partner", "fields": ["name"], "limit": 1})
        stamp = {"member": self.manager, "nonce": secrets.token_urlsafe(16), "ts": int(time.time())}
        answers, real = [], self.url_open

        def opened(*args, **kwargs):
            answers.append(real(*args, **kwargs))
            return answers[-1]

        def refused(*args, **kwargs):
            raise OperationalError("server closed the connection unexpectedly")

        with patch.object(bridge_api, "_NONCE_WAITS_S", (0,) * 5), patch.object(self, "url_open", opened), \
                patch.object(type(self.env[SEEN]), "_record_raw", refused):
            status, body = self.call(*ask, **stamp)
        self.assertEqual((status, body["error"], "records" in body), (503, "stamp_not_stored", False), body)
        self.assertEqual(answers[0].headers.get("Retry-After"), "1")
        log = self.env["styd.odoo.bridge.access.log"].sudo().search([("endpoint", "=", SEARCH_READ)], limit=1)
        self.assertEqual((log.outcome, log.reason_code), ("error", "stamp_not_stored"))
        self.assertEqual(self.call(*ask, **stamp)[0], 200)
        status, body = self.call(*ask, **stamp)
        self.assertEqual((status, body["error"]), (401, "signature_invalid"), "a true replay")
        for wrong in ({"sig": "0" * 64}, {"ts": int(time.time()) - 130}):
            status, body = self.call(*ask, member=self.manager, **wrong)
            self.assertEqual((status, body["error"]), (401, "signature_invalid"), wrong)

    def test_02_nothing_can_be_written(self):
        """The transaction of a read stays read-only."""
        from odoo.addons.styd_odoo_bridge.models.bridge_channel_executor import readonly_cursor
        with readonly_cursor(self.registry, 19000) as cr:
            cr.execute("SHOW transaction_read_only")
            self.assertEqual(cr.fetchone()[0], "on")

    def test_03_odoo_s_own_rights_on_the_fields(self):
        """A person without the right on the report still reads nothing of it."""
        self.plain.write({"company_ids": [Command.set((self.main | self.other_company).ids)],
                          GROUPS: [Command.link(self.group.id)]})
        self.set_mode("per_member")
        self.restrict(True)
        for model, amount, _expected in self.reports:
            status, body = self.call(SEARCH_READ, {"model": model, "domain": [], "fields": [amount],
                                                   "rules": "owner_v1"}, member=self.plain)
            self.assertNotEqual(status, 200, (model, body))
            self.assertNotIn("records", body)

    def invoice(self, company, lines):
        """A draft invoice in the company's own currency, with accounts of its own."""
        Account = self.env["account.account"].with_company(company)
        owner = {"company_ids": [Command.set(company.ids)]} if "company_ids" in Account._fields \
            else {"company_id": company.id}
        accounts = {}
        for kind, code in (("income", "STYD14I"), ("asset_receivable", "STYD14R")):
            if "account_type" in Account._fields:
                typed = {"account_type": kind}
            else:  # (Odoo 15)
                typed = {"user_type_id": self.env.ref("account.data_account_type_%s" % (
                    "revenue" if kind == "income" else "receivable")).id}
            accounts[kind] = Account.create(dict(owner, name="STYD 0.14 " + kind, code=code, reconcile=kind != "income",
                                                 **typed))
        self.customer.with_company(company).property_account_receivable_id = accounts["asset_receivable"]
        journal = self.env["account.journal"].with_company(company).create({
            "name": "STYD 0.14", "code": "ST14", "type": "sale", "company_id": company.id,
            "default_account_id": accounts["income"].id})
        return self.env["account.move"].with_company(company).create({
            "move_type": "out_invoice", "partner_id": self.customer.id, "journal_id": journal.id,
            "currency_id": company.currency_id.id, "invoice_date": fields.Date.today(),
            "invoice_line_ids": [Command.create({
                "product_id": self.product.id, "quantity": quantity, "price_unit": price, "tax_ids": [Command.clear()],
                "account_id": accounts["income"].id}) for quantity, price in lines]})

    def test_06_two_currencies_are_never_added_as_one(self):
        """The invoice analysis over two companies: one total, in the first company's currency.
        (Odoo 20 keeps each line in its own company's currency: a plain sum would mix them.)"""
        main, other = self.main, self.other_company
        self.env["res.currency.rate"].create({"currency_id": main.currency_id.id, "rate": 1.25, "company_id": other.id,
                                              "name": fields.Date.today()})
        moves = self.invoice(main, ((1, 10.0), (3, 30.0))) | self.invoice(other, ((3, 8.0),))
        self.assertEqual(moves.mapped("currency_id"), main.currency_id | other.currency_id)
        flush_env(self.env)
        # (At today's rate as _convert gives it: in Odoo 20, the last one before today.)
        there = other.currency_id._convert(24.0, main.currency_id, main, fields.Date.today(), round=False)
        back = main.currency_id._convert(100.0, other.currency_id, other, fields.Date.today(), round=False)
        self.assertNotAlmostEqual(there, 24.0, 0)
        for mode, member, rules in self.ways():
            if not rules:
                continue
            for companies, total in (((main,), 100.0), ((other,), 24.0), ((main, other), 100.0 + there),
                                     ((other, main), 24.0 + back)):
                said = (mode, [c.id for c in companies])
                status, body = self.call(READ_GROUP, {
                    "model": "account.invoice.report", "domain": [["move_id", "in", moves.ids]],
                    "group_by": ["partner_id"], "aggregates": ["price_subtotal:sum"], "order": "price_subtotal desc", "rules": rules,
                    "company_ids": [c.id for c in companies]}, member=member)
                self.assertEqual(status, 200, (said, body))
                self.assertEqual((len(body["groups"]), body["aggregates"]), (1, ["price_subtotal:sum"]), said)
                self.assertAlmostEqual(body["groups"][0]["price_subtotal"], total, 1, said)
            status, body = self.call(READ_GROUP, {
                "model": "account.invoice.report", "domain": [["move_id", "in", moves.ids]], "group_by": ["partner_id"],
                "aggregates": ["price_average:avg", "price_subtotal:sum", "quantity:sum"], "rules": rules,
                "company_ids": [main.id]}, member=member)
            self.assertEqual(status, 200, (mode, body))
            # (100 for 4 pieces. Odoo 15's own report does not weigh its average by the quantities.)
            self.assertAlmostEqual(body["groups"][0]["price_average"], 20.0 if version_info[0] == 15 else 25.0, 1, mode)

    def test_05_by_month_and_by_category(self):
        """Each month and each category, for one company and for both: the amounts written here by hand.

        A manager, a salesperson (own sales only) and an accountant of one company only."""
        both, other, own_money = (self.main | self.other_company).ids, self.other_company.id, version_info[0] == 15
        client = self.env["res.partner"].create({"name": "STYD 0.14 months"})
        categories = [self.env["product.category"].create({"name": "STYD 0.14 %s" % n}) for n in ("one", "two")]
        products = [self.env["product.product"].create({"name": "STYD 0.14 %s" % c.name, "type": "service",
                                                        "categ_id": c.id}) for c in categories]
        taxes = "tax_ids" if "tax_ids" in self.env["sale.order.line"]._fields else "tax_id"
        self.rep_a.write({"company_ids": [Command.set(both)], GROUPS: [Command.link(self.group.id)]})
        accountant = self.new_user("accountant", [self.env.ref("base.group_user"), self.group,
                                                  self.env.ref("account.group_account_invoice")])
        accountant.write({"company_id": other, "company_ids": [Command.set([other])]})
        # (What the other company uses for the first one's currency; "tomorrow": see in_main.)
        self.env["res.currency.rate"].create({"currency_id": self.main.currency_id.id, "rate": 1.25, "company_id": other,
                                              "name": fields.Date.today()})
        tomorrow = fields.Date.add(fields.Date.today(), days=1)
        this_month = fields.Date.today().replace(day=1)
        months = [fields.Date.subtract(this_month, months=n) for n in (1, 2)]
        sold = []  # (company, month, category, seller, amount in the company's currency)
        for n, (company, day, k, seller) in enumerate(
                (company, day, k, seller) for company in (self.main, self.other_company) for day in months
                for k in (0, 1) for seller in (self.manager, self.rep_a)):
            prices = self.env["product.pricelist"].create({"name": "STYD 0.14 %d" % n, "company_id": company.id,
                                                           "currency_id": company.currency_id.id})
            self.env["sale.order"].with_company(company).create({
                "partner_id": client.id, "company_id": company.id, "user_id": seller.id, "pricelist_id": prices.id,
                "date_order": "%s 12:00:00" % day,
                "order_line": [Command.create({"product_id": products[k].id, "product_uom_qty": 1,
                                               "price_unit": 16.0 * 2 ** k + n, taxes: [Command.clear()]})]})
            sold.append((company.id, day, categories[k].id, seller, 16.0 * 2 ** k + n))
        flush_env(self.env)

        def by_hand(companies, key, seller=None, lang=None):
            amounts = {}
            for company, month, category, who, amount in sold:
                if company in companies and seller in (None, who):
                    if not own_money and companies[0] != company:  # (Odoo 15: each company's sales in its own currency)
                        ours, first = (self.env["res.company"].browse(c) for c in (company, companies[0]))
                        amount = ours.currency_id._convert(amount, first.currency_id, first, tomorrow, round=False)
                    group = category
                    if key == "date:month":  # (the month as Odoo writes it in the reader's language)
                        group = babel.dates.format_date(month, "MMMM yyyy", locale=get_lang(self.env, lang).code)
                    amounts[group] = amounts.get(group, 0.0) + amount
            return amounts

        reads = [("sudo", self.manager, None), ("reporting_user", self.manager, None),
                 ("reporting_user", self.rep_a, self.rep_a), ("per_member", self.manager, None),
                 ("per_member", self.rep_a, self.rep_a)]
        for mode, person, seller in reads:
            self.set_mode(mode)
            self.restrict(mode == "per_member")
            self.set_owner(self.manager if mode == "per_member" else person)
            member = person if mode == "per_member" else None
            for companies in (None, [self.main.id], [other], both, both[::-1]):
                for key in ("date:month", "categ_id"):
                    said = (mode, person.login, companies, key)
                    word = {"company_ids": companies} if companies else {}
                    status, body = self.call(READ_GROUP, dict(
                        word, model="sale.report", domain=[["partner_id", "=", client.id]], group_by=[key],
                        aggregates=["price_total:sum"], rules="owner_v1"), member=member)
                    self.assertEqual(status, 200, (said, body))
                    got = {g[key] if ":" in key else g[key][0]: g["price_total"] for g in body["groups"]}
                    want = by_hand(companies or [person.company_id.id] + [c for c in both if c != person.company_id.id],
                                   key, seller, person.lang)
                    self.assertEqual(sorted(got), sorted(want), said)
                    for group, amount in want.items():
                        self.assertAlmostEqual(got[group], amount, 1, (said, group))
        for mode, member in (("reporting_user", None), ("per_member", accountant)):
            self.set_mode(mode)
            self.restrict(mode == "per_member")
            self.set_owner(accountant)
            ask = {"model": "account.invoice.report", "domain": [], "group_by": ["invoice_date:month"],
                   "aggregates": ["price_subtotal:sum"], "rules": "owner_v1"}
            for word in ({}, {"company_ids": [other]}):
                status, body = self.call(READ_GROUP, dict(ask, **word), member=member)
                self.assertEqual(status, 200, (mode, word, body))
            status, body = self.call(READ_GROUP, dict(ask, company_ids=both), member=member)
            self.assertEqual((status, body["error"]), (400, "company_invalid"), "not one of this person's companies")
