"""0.12.5: native distinct counts, aggregates ``"field:count_distinct"``
(agg_count_distinct_v1, docs/CAPABILITIES_0_12.md).

Odoo counts (its own ``COUNT(DISTINCT ...)``) and Odoo decides each read: every answer
here is compared with Odoo's own answer for the same read and the same user
(``ApiKeyReference``: the call STYD's API-key path makes on this version). All data here
is made up.

The default class creates nothing and reads nothing (every refusal comes before Odoo is
asked); the classes that create records are deep (tools/release_gate/README.md)."""

from unittest.mock import patch

from odoo import Command, api, release
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.styd_odoo_bridge.models import bridge_channel_executor as ex
from odoo.addons.styd_odoo_bridge.models.bridge_orm import (
    ORM_COUNT_DISTINCT_FIELD_TYPES, ORM_READ_CAPABILITIES, StydOrmError,
)

from .channel_common import GROUPS
from .test_read_0_12 import ApiKeyReference, _as_json, refuse_read

MAJOR = int(release.version_info[0])
OWNER_ICP = "styd_odoo_bridge.connector_owner_user_id"
ALLOWED_TYPES = {"many2one", "char", "selection", "integer", "date", "datetime", "boolean"}
# A stored field of each allowed type that every database has: (model, field, type).
ALLOWED_FIELDS = [
    ("res.partner", "parent_id", "many2one"), ("res.partner", "city", "char"),
    ("res.partner", "type", "selection"), ("res.partner", "color", "integer"),
    ("res.currency.rate", "name", "date"), ("res.partner", "create_date", "datetime"),
    ("res.partner", "active", "boolean"),
]
NOT_STORED_OR_TYPE = ("count_distinct needs a stored many2one, char, selection, integer, date, datetime "
                      "or boolean field: %s.")


def odoo_order(order, aggregates):
    """The order as Odoo's own call takes it on this version: from 19 (formatted_read_group)
    an aggregate is named by its spec (``city:count_distinct desc``), before by its field
    name (``city desc``, as the Bridge takes it on every version)."""
    if MAJOR < 19 or not order:
        return order
    specs = {spec.split(":")[0]: spec for spec in aggregates}
    terms = []
    for term in order.split(","):
        name, _sep, direction = term.strip().partition(" ")
        terms.append(("%s %s" % (specs.get(name, name), direction)).strip())
    return ", ".join(terms)


def own_documents_only(env, users, model):
    """Make "Odoo shows these salespeople their own orders only" true on this database, as
    the test expects, inside the test's transaction (rolled back).

    On Odoo 20 an access row (``ir.access``) grants records as well as the operation: a row
    of another module that grants read on ``model`` to a group these users are in, with no
    domain, opens every record to them (for example a module giving every internal user
    full access to sales orders). Only those rows are switched off (active=False). Odoo's
    own setup has none for a salesperson; before 20 access lines grant no records (the
    record rules stay apart), so nothing changes there. The caller still asserts what
    Odoo shows them. Returns the rows switched off."""
    if "ir.access" not in env:
        return None
    groups = set()
    for user in users:
        groups |= set(ex.user_groups(user).ids)
    rows = env["ir.access"].sudo().search([
        ("model_id", "=", env["ir.model"]._get_id(model)), ("group_id", "in", sorted(groups)),
        ("for_read", "=", True)])
    off = rows.filtered(lambda row: (row.domain or "").strip() in ("", "[]"))
    off.write({"active": False})
    return off


def flush(env):
    if hasattr(env, "flush_all"):
        env.flush_all()
    else:  # Odoo 15
        env["base"].flush()


def invalidate(env):
    if hasattr(env, "invalidate_all"):
        env.invalidate_all()
    else:  # Odoo 15
        env["base"].invalidate_cache()


# ---------------------------------------------------------------------------
# the capability and the refusals (default: nothing is created, nothing is read)
# ---------------------------------------------------------------------------
@tagged("post_install", "-at_install")
class TestCountDistinctRequests(TransactionCase):
    def setUp(self):
        super().setUp()
        self.orm = self.env["styd.odoo.bridge.orm"].sudo()

    def refused(self, message, model="res.partner", **kw):
        with self.assertRaises(StydOrmError) as ctx:
            self.orm._orm_read_group(model, **kw)
        self.assertEqual((ctx.exception.code, ctx.exception.message), ("field_not_allowed", message), kw)

    def test_01_capability_is_advertised(self):
        self.assertIn("agg_count_distinct_v1", ORM_READ_CAPABILITIES)
        payload = self.env["styd.odoo.bridge.service"]._build_health_payload()
        self.assertIn("agg_count_distinct_v1", payload["supported_features"])
        self.assertEqual(payload["module_version"], "0.14.0")
        self.assertEqual(ORM_COUNT_DISTINCT_FIELD_TYPES, ALLOWED_TYPES)

    def test_02_allowed_on_a_stored_field_of_each_type(self):
        for model, fname, ftype in ALLOWED_FIELDS:
            meta = self.env[model].fields_get()
            self.assertEqual((meta[fname]["type"], bool(meta[fname].get("store"))), (ftype, True), fname)
            specs, names = self.orm._orm_validate_aggregates(meta, ["%s:count_distinct" % fname])
            self.assertEqual((specs, names), (["%s:count_distinct" % fname], [fname]))
        # Five at once (the limit), other functions alongside, the function's case as before.
        meta = self.env["res.partner"].fields_get()
        specs, _names = self.orm._orm_validate_aggregates(meta, [
            "parent_id:count_distinct", "city:COUNT_DISTINCT", "type:count_distinct", "color:sum",
            "create_date:max"])
        self.assertEqual(specs, ["parent_id:count_distinct", "city:count_distinct", "type:count_distinct",
                                 "color:sum", "create_date:max"])

    def test_03_every_other_type_is_refused(self):
        types = ("one2many", "many2many", "binary", "html", "text", "json", "properties", "float", "monetary",
                 "reference", "many2one_reference", "properties_definition")
        meta = {"f_%s" % t: {"type": t, "store": True} for t in types}
        meta.update({"f_%s" % t: {"type": t, "store": True} for t in ALLOWED_TYPES})
        meta["f_computed"] = {"type": "char", "store": False}
        for t in types + ("computed",):
            with self.assertRaises(StydOrmError) as ctx:
                self.orm._orm_validate_aggregates(meta, ["f_%s:count_distinct" % t])
            self.assertEqual(ctx.exception.message, NOT_STORED_OR_TYPE % ("f_%s" % t))
        for t in ALLOWED_TYPES:
            self.orm._orm_validate_aggregates(meta, ["f_%s:count_distinct" % t])

    def test_04_refused_on_real_fields(self):
        meta = self.env["res.partner"].fields_get()
        for fname, ftypes in (("child_ids", ("one2many",)), ("category_id", ("many2many",)),
                              ("image_1920", ("binary",)), ("comment", ("html", "text")), ("tz_offset", ("char",))):
            self.assertIn(meta[fname]["type"], ftypes, fname)
            # (0.14: a file is answered as an Odoo link, so it is refused before its type is looked at)
            message = "Aggregate field not allowed: %s." if fname == "image_1920" else NOT_STORED_OR_TYPE
            self.refused(message % fname, group_by=[], aggregates=["%s:count_distinct" % fname])
        self.assertFalse(meta["tz_offset"].get("store"), "a computed field that is not stored")
        # Related paths, unknown fields: refused as every other aggregate.
        for fname in ("parent_id.name", "parent_id.city", "no_such_field"):
            self.refused("Aggregate field not allowed: %s." % fname, group_by=[],
                         aggregates=["%s:count_distinct" % fname])

    def test_05_forbidden_fields_are_refused(self):
        """A secret (bridge_orm_any's list, 0.14) is refused, whatever its type, exactly as for
        sum / avg / min / max."""
        names = ("access_token", "signup_token", "password", "api_key_id", "oauth_access_token",
                 "totp_secret", "reset_password_url", "x_private_key")
        meta = {name: {"type": "char", "store": True} for name in names}
        for name in names:
            self.assertTrue(self.orm._orm_refused_name(None, name), name)
            with self.assertRaises(StydOrmError) as ctx:
                self.orm._orm_validate_aggregates(meta, ["%s:count_distinct" % name])
            self.assertEqual(ctx.exception.message, "Aggregate field not allowed: %s." % name)

    def test_06_limits_and_duplicates_unchanged(self):
        six = ["parent_id:count_distinct", "city:count_distinct", "type:count_distinct", "color:count_distinct",
               "create_date:count_distinct", "active:count_distinct"]
        with self.assertRaises(StydOrmError) as ctx:
            self.orm._orm_read_group("res.partner", group_by=[], aggregates=six)
        self.assertEqual(ctx.exception.message, "Too many aggregates (max 5).")
        self.refused("Duplicate aggregate field: parent_id.", group_by=[],
                     aggregates=["parent_id:count_distinct", "parent_id:count_distinct"])
        self.refused("Duplicate aggregate field: color.", group_by=[],
                     aggregates=["color:sum", "color:count_distinct"])
        # The other functions keep their rules.
        self.refused("Aggregate function not allowed: count.", group_by=[], aggregates=["parent_id:count"])
        self.refused("Aggregate function not allowed: count_distinct(id).", group_by=[],
                     aggregates=["parent_id:count_distinct(id)"])
        for spec in ("city:sum", "parent_id:max", "active:avg"):
            self.refused("Aggregate field is not numeric/stored: %s." % spec.split(":")[0], group_by=[],
                         aggregates=[spec])

    def test_07_a_grouped_field_is_refused(self):
        """Within a group a grouped field has one value; the answer would key both by its
        name (and Odoo 15 / 16 leave the aggregate of a grouped field out)."""
        self.refused("count_distinct of a grouped field: parent_id.", group_by=["parent_id"],
                     aggregates=["parent_id:count_distinct"])
        self.refused("count_distinct of a grouped field: create_date.", group_by=["create_date:month"],
                     aggregates=["create_date:count_distinct"])
        self.refused("count_distinct of a grouped field: city.", group_by=["type", "city"],
                     aggregates=["parent_id:count_distinct", "city:count_distinct"])


# ---------------------------------------------------------------------------
# every allowed type, counted by Odoo (deep: creates contacts)
# ---------------------------------------------------------------------------
@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestCountDistinctTypes(ApiKeyReference, TransactionCase):
    def setUp(self):
        super().setUp()
        self.orm = self.env["styd.odoo.bridge.orm"].sudo()
        Partner = self.env["res.partner"]
        self.parents = Partner.create([{"name": "STYD 0.12.5 Parent %d" % i, "is_company": True} for i in range(2)])
        # (city, type, color, parent): 3 cities, 2 types, 4 colors, 2 parents and none.
        # The first 3 are made in March, the last 3 in April (create_date below).
        rows = [
            ("Ambergate", "contact", 1, 0), ("Ambergate", "invoice", 2, 0), ("Brookfell", "contact", 2, 1),
            ("Brookfell", "contact", 3, None), ("Cindervale", "invoice", 4, None), (False, "contact", 1, 1),
        ]
        self.partners = Partner.create([
            {"name": "STYD 0.12.5 contact %d" % i, "city": city, "type": ptype, "color": color,
             "parent_id": self.parents[parent].id if parent is not None else False}
            for i, (city, ptype, color, parent) in enumerate(rows)
        ])
        self.partners[-1].active = False
        self.domain = [["id", "in", self.partners.ids], ["active", "in", [True, False]]]
        flush(self.env)
        self.env.cr.execute("UPDATE res_partner SET create_date = %s WHERE id IN %s",
                            ("2026-03-10 12:00:00", tuple(self.partners[:3].ids)))
        self.env.cr.execute("UPDATE res_partner SET create_date = %s WHERE id IN %s",
                            ("2026-04-10 12:00:00", tuple(self.partners[3:].ids)))
        invalidate(self.env)
        self.lang = self.english()

    def read(self, **kw):
        kw.setdefault("domain", self.domain)
        kw.setdefault("lang", self.lang)
        return _as_json(self.orm._orm_read_group("res.partner", **kw))

    def test_01_each_type_counted_by_odoo(self):
        first = ["parent_id:count_distinct", "city:count_distinct", "type:count_distinct", "color:count_distinct",
                 "create_date:count_distinct"]
        out = self.read(group_by=[], aggregates=first)
        self.assertEqual(out["groups"], self.odoo_groups("res.partner", self.domain, [], first, lang=self.lang))
        # NULL is not a value (Odoo's COUNT(DISTINCT)): 2 parents, 3 cities, 2 types, 4 colors, 2 moments.
        self.assertEqual([out["groups"][0][spec.split(":")[0]] for spec in first], [2, 3, 2, 4, 2])
        self.assertEqual(out["groups"][0]["count"], 6)
        self.assertEqual(out["aggregates"], first)
        second = ["active:count_distinct"]
        out = self.read(group_by=[], aggregates=second)
        self.assertEqual(out["groups"], self.odoo_groups("res.partner", self.domain, [], second, lang=self.lang))
        self.assertEqual(out["groups"][0]["active"], 2)

    def test_02_grouped_ordered_and_paged_by_odoo(self):
        args = dict(group_by=["type"], aggregates=["city:count_distinct", "color:sum"])
        out = self.read(order="city desc, type asc", **args)
        self.assertEqual(out["groups"], self.odoo_groups("res.partner", self.domain, ["type"], args["aggregates"],
                                                         order=odoo_order("city desc, type asc", args["aggregates"]),
                                                         lang=self.lang))
        self.assertEqual([(g["type"], g["city"], g["count"]) for g in out["groups"]],
                         [("contact", 2, 4), ("invoice", 2, 2)])
        page = self.read(order="city desc, type asc", offset=1, limit=1, **args)
        self.assertEqual(page["groups"], out["groups"][1:])
        self.assertEqual(page["groups_total"], 2)
        monthly = self.read(group_by=["create_date:month"], aggregates=["parent_id:count_distinct"],
                            context_tz="UTC")
        self.assertEqual(monthly["groups"], self.odoo_groups(
            "res.partner", self.domain, ["create_date:month"], ["parent_id:count_distinct"], tz="UTC",
            lang=self.lang))
        # March: parents 1, 1, 2 (2 different); April: none, none, 2 (1).
        self.assertEqual([(g["parent_id"], g["count"]) for g in monthly["groups"]], [(2, 3), (1, 3)])


# ---------------------------------------------------------------------------
# sales orders: how many different customers, as each user may see them (deep)
# ---------------------------------------------------------------------------
@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestCountDistinctSales(ApiKeyReference, TransactionCase):
    """Five made-up orders: rep A sells to customers 1, 1 (March) and 2 (April); rep B to
    customer 3 (March) and 2 (April). 3 different customers in all; 2 in March and 1 in
    April; rep A's own orders: 2 customers."""

    def setUp(self):
        super().setUp()
        if "sale.order" not in self.env:
            self.skipTest("sale is not installed")
        self.orm = self.env["styd.odoo.bridge.orm"].sudo()
        self.lang = self.english()
        Users = self.env["res.users"].with_context(no_reset_password=True)
        user = self.env.ref("base.group_user")
        salesman = self.env.ref("sales_team.group_sale_salesman")

        def new_user(login, groups):
            return Users.create({"name": "STYD 0.12.5 %s" % login, "login": "styd0125_%s" % login,
                                 GROUPS: [Command.set([g.id for g in [user] + groups])]})

        self.rep_a = new_user("rep_a", [salesman])
        self.rep_b = new_user("rep_b", [salesman])
        self.plain = new_user("plain", [])
        for reader in (self.rep_a, self.rep_b, self.plain):
            self.assertFalse(reader.has_group("sales_team.group_sale_salesman_all_leads"), reader.login)
        # The own-documents condition the tests expect holds on any database (own_documents_only).
        own_documents_only(self.env, (self.rep_a, self.rep_b), "sale.order")
        self.customers = self.env["res.partner"].create([
            {"name": "STYD 0.12.5 Fictional Customer %d" % i} for i in (1, 2, 3)])
        c1, c2, c3 = self.customers
        product = self.env["product.product"].create({"name": "STYD 0.12.5 Widget", "list_price": 10.0})
        tax_field = "tax_ids" if MAJOR >= 19 else "tax_id"
        Order = self.env["sale.order"]
        self.orders = Order.browse()
        self.by_rep = {self.rep_a: Order.browse(), self.rep_b: Order.browse()}
        for rep, customer, moment, ref in (
                (self.rep_a, c1, "2026-03-05 12:00:00", "PO-A1"), (self.rep_a, c1, "2026-03-20 12:00:00", "PO-A1"),
                (self.rep_a, c2, "2026-04-02 12:00:00", "PO-A3"), (self.rep_b, c3, "2026-03-12 12:00:00", False),
                (self.rep_b, c2, "2026-04-15 12:00:00", "PO-B2")):
            order = Order.create({
                "partner_id": customer.id, "user_id": rep.id, "client_order_ref": ref,
                "order_line": [Command.create({"product_id": product.id, "product_uom_qty": 1, "price_unit": 10.0,
                                               tax_field: [Command.clear()]})],
            })
            order.action_confirm()
            order.date_order = moment
            self.orders |= order
            self.by_rep[rep] |= order
        flush(self.env)
        self.domain = [["partner_id", "in", self.customers.ids]]
        self.service = self.env["styd.odoo.bridge.service"]

    # -- helpers -------------------------------------------------------------------------
    def odoo_ids(self, user, domain):
        """The orders Odoo itself lets this user read (access rights and record rules)."""
        Model = self.env["sale.order"].with_user(user).with_context(allowed_company_ids=user.company_ids.ids)
        return set(Model.search(domain).ids)

    def member(self, user, args):
        """The read as the channel runs it for this member (no sudo)."""
        env = api.Environment(self.cr, user.id, ex.member_context(user))
        status, body, _rows, _detail = ex._run_member_op(env, "orm.read_group", dict(args, model="sale.order"),
                                                         self.env.ref("base.user_admin").id)
        return status, _as_json(body)

    def token_read(self, user, args):
        """The read as the token path runs a signed request of this member."""
        orm = api.Environment(self.cr, user.id, ex.member_context(user))["styd.odoo.bridge.orm"]
        return _as_json(orm._orm_read_group("sale.order", member_rights=True, token_path=True, **args))

    def owner_read(self, user, args):
        """The read as the HTTP routes run it with this user as the reporting user."""
        self.service._icp_set(OWNER_ICP, str(user.id))
        return _as_json(self.orm._orm_read_group("sale.order", owner_rights=True, **args))

    def no_read_right(self, user):
        Model = self.env["sale.order"].with_user(user)
        if hasattr(Model, "has_access"):  # 18+
            return not Model.has_access("read")
        return not Model.check_access_rights("read", raise_exception=False)

    # -- tests ---------------------------------------------------------------------------
    def test_01_customers_counted_by_odoo(self):
        out = _as_json(self.orm._orm_read_group("sale.order", domain=self.domain, group_by=[],
                                                aggregates=["partner_id:count_distinct"]))
        self.assertEqual(out["groups"], self.odoo_groups("sale.order", self.domain, [],
                                                         ["partner_id:count_distinct"]))
        self.assertEqual(out["groups"], [{"partner_id": 3, "count": 5}])
        self.assertEqual(len(self.orders.partner_id), 3)
        other = ["user_id:count_distinct", "state:count_distinct", "client_order_ref:count_distinct",
                 "date_order:count_distinct"]
        out = _as_json(self.orm._orm_read_group("sale.order", domain=self.domain, group_by=[], aggregates=other))
        self.assertEqual(out["groups"], self.odoo_groups("sale.order", self.domain, [], other))
        self.assertEqual([out["groups"][0][s.split(":")[0]] for s in other], [2, 1, 3, 5])

    def test_02_by_month_in_the_zone_asked(self):
        args = {"domain": self.domain, "group_by": ["date_order:month"], "aggregates": ["partner_id:count_distinct"],
                "context_tz": "UTC", "lang": self.lang}
        out = _as_json(self.orm._orm_read_group("sale.order", **args))
        self.assertEqual(out["groups"], self.odoo_groups("sale.order", self.domain, ["date_order:month"],
                                                         ["partner_id:count_distinct"], tz="UTC", lang=self.lang))
        self.assertEqual([(g["partner_id"], g["count"]) for g in out["groups"]], [(2, 3), (1, 2)])
        if self.lang:
            self.assertEqual([g["date_order:month"] for g in out["groups"]], ["March 2026", "April 2026"])
        # Ordered by the distinct count, Odoo sorting.
        ordered = _as_json(self.orm._orm_read_group("sale.order", order="partner_id asc", **args))
        self.assertEqual(ordered["groups"], self.odoo_groups(
            "sale.order", self.domain, ["date_order:month"], ["partner_id:count_distinct"], tz="UTC",
            lang=self.lang, order=odoo_order("partner_id asc", ["partner_id:count_distinct"])))
        self.assertEqual([g["partner_id"] for g in ordered["groups"]], [1, 2])
        per_rep = _as_json(self.orm._orm_read_group("sale.order", domain=self.domain, group_by=["user_id"],
                                                    aggregates=["partner_id:count_distinct"]))
        self.assertEqual(per_rep["groups"], self.odoo_groups("sale.order", self.domain, ["user_id"],
                                                             ["partner_id:count_distinct"]))
        self.assertEqual(sorted((g["user_id"][0], g["partner_id"]) for g in per_rep["groups"]),
                         sorted([(self.rep_a.id, 2), (self.rep_b.id, 2)]))

    def test_03_own_documents_only(self):
        """A salesperson with "own documents" rights gets the distinct count of their own
        orders only, on every path that reads as them; Odoo's own rule decides."""
        for rep, customers, months in ((self.rep_a, 2, [(1, 2), (1, 1)]), (self.rep_b, 2, [(1, 1), (1, 1)])):
            self.assertEqual(self.odoo_ids(rep, self.domain), set(self.by_rep[rep].ids), rep.login)
            total = {"domain": self.domain, "group_by": [], "aggregates": ["partner_id:count_distinct"]}
            expected = self.odoo_groups("sale.order", self.domain, [], ["partner_id:count_distinct"], user=rep)
            self.assertEqual(expected, [{"partner_id": customers, "count": len(self.by_rep[rep])}], rep.login)
            status, body = self.member(rep, total)
            self.assertEqual((status, body["access_mode"]), (200, "member_rights"), body)
            self.assertEqual(body["groups"], expected, rep.login)
            self.assertEqual(self.token_read(rep, total)["groups"], expected, rep.login)
            self.assertEqual(self.owner_read(rep, total)["groups"], expected, rep.login)
            monthly = {"domain": self.domain, "group_by": ["date_order:month"],
                       "aggregates": ["partner_id:count_distinct"], "context_tz": "UTC", "lang": self.lang}
            status, body = self.member(rep, monthly)
            self.assertEqual(status, 200, body)
            self.assertEqual(body["groups"], self.odoo_groups(
                "sale.order", self.domain, ["date_order:month"], ["partner_id:count_distinct"], tz="UTC",
                user=rep, lang=self.lang), rep.login)
            self.assertEqual([(g["partner_id"], g["count"]) for g in body["groups"]], months, rep.login)

    def test_04_no_sales_rights_reads_nothing(self):
        refuse_read(self.env, self.plain, ("sale.order",))
        self.assertTrue(self.no_read_right(self.plain), "Odoo refuses the read")
        status, body = self.member(self.plain, {"domain": self.domain, "group_by": [],
                                                "aggregates": ["partner_id:count_distinct"]})
        self.assertEqual((status, body["error"]), (403, "access_denied"))
        self.assertNotIn("groups", body)

    def test_05_refusals_on_sales_orders(self):
        meta = self.env["sale.order"].fields_get()
        for fname, ftype, message in (
                ("order_line", "one2many", NOT_STORED_OR_TYPE % "order_line"),
                ("signature", "binary", "Aggregate field not allowed: signature."),
                ("access_token", "char", "Aggregate field not allowed: access_token.")):
            self.assertEqual(meta[fname]["type"], ftype, fname)
            args = {"domain": self.domain, "group_by": [], "aggregates": ["%s:count_distinct" % fname]}
            with self.assertRaises(StydOrmError) as ctx:
                self.orm._orm_read_group("sale.order", **args)
            self.assertEqual((ctx.exception.code, ctx.exception.message), ("field_not_allowed", message))
            status, body = self.member(self.rep_a, args)
            self.assertEqual((status, body["error"], body["detail"]), (400, "field_not_allowed", message))
            self.assertNotIn("groups", body)

    def test_06_a_field_the_user_cannot_read(self):
        """A field Odoo keeps from this user (a field ``groups``, made up here: the
        customer reference for administrators only) is refused to them, as Odoo itself
        refuses it; once they may read it they get Odoo's count."""
        field = self.env["sale.order"]._fields["client_order_ref"]
        args = {"domain": self.domain, "group_by": [], "aggregates": ["client_order_ref:count_distinct"]}
        with patch.object(field, "groups", "base.group_system"):
            self.assertNotIn("client_order_ref", self.env["sale.order"].with_user(self.rep_a).fields_get())
            if MAJOR >= 17:
                with self.assertRaises(AccessError):
                    self.odoo_groups("sale.order", self.domain, [], ["client_order_ref:count_distinct"],
                                     user=self.rep_a)
            else:
                # Odoo 15 / 16's read_group checks the model's access only, not an aggregated
                # field's groups: it would answer. The Bridge refuses it all the same (below).
                self.odoo_groups("sale.order", self.domain, [], ["client_order_ref:count_distinct"],
                                 user=self.rep_a)
            status, body = self.member(self.rep_a, args)
            self.assertEqual((status, body["error"], body["detail"]),
                             (400, "field_not_allowed", "Aggregate field not allowed: client_order_ref."))
            self.assertNotIn("groups", body)
            for read in (self.token_read, self.owner_read):
                with self.assertRaises(StydOrmError):
                    read(self.rep_a, args)
        # Without the made-up restriction rep A reads it: 2 references on their own orders.
        status, body = self.member(self.rep_a, args)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["groups"], self.odoo_groups("sale.order", self.domain, [],
                                                          ["client_order_ref:count_distinct"], user=self.rep_a))
        self.assertEqual(body["groups"][0]["client_order_ref"], 2)
