"""0.12: what STYD's API-key path reads, served natively, read-only
(docs/CAPABILITIES_0_12.md).

On Odoo 16 STYD's API-key path calls Odoo's public ``read_group(..., lazy=False)``
over JSON-RPC, so every answer here is compared with Odoo 16's own ``read_group``
output for the same read: the same groups, in the same order, with the same labels
and counts. Odoo 16 cannot order groups by their count (``__count``): this branch
does not serve read_group_order_v1 and refuses that order. All data here is made up.

Default tests (no record created) run in every build; the classes that create
records are tagged ``styd_bridge_deep`` (tests/README in tools/release_gate)."""

import datetime
import hashlib
import json
import re

from odoo import Command, api
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tests.common import HttpCase, TransactionCase

from odoo.addons.styd_odoo_bridge.models import bridge_channel_executor as ex
from odoo.addons.styd_odoo_bridge.models import bridge_orm
from odoo.addons.styd_odoo_bridge.models.bridge_orm import (
    ORM_OWN_RIGHTS_MODELS, ORM_READ_CAPABILITIES, StydOrmError, _json_default,
)

from .channel_common import GROUPS

OLD_FEATURES = [
    "security_snapshot_v1", "odoo_user_directory_v1", "odoo_capability_snapshot_v1", "tz_aware_v1",
    "odoo_user_directory_paging_v1",
]
# (Not read_group_order_v1 on Odoo 16: its read_group refuses __count in the order.)
NEW_CAPABILITIES = [
    "read_group_paging_v1", "groups_total_v1", "date_buckets_v1", "date_minmax_v1",
    "model_sale_report_v1", "model_purchase_report_v1", "model_supplierinfo_v1", "model_pos_config_v1",
    "agg_count_distinct_v1", "any_installed_model_v1", "owner_rule_v1",
]
# model_pos_config_v1's contract: the fields STYD reads on pos.config (docs/CAPABILITIES_0_12.md).
POS_CONFIG_FIELDS = ["id", "name", "active", "company_id", "currency_id", "picking_type_id"]
OWNER_ICP = "styd_odoo_bridge.connector_owner_user_id"


def _as_json(value):
    return json.loads(json.dumps(value, default=_json_default))


def refuse_read(env, user, models):
    """Make "Odoo refuses this made-up user any read of these models" true on this
    database, as the test expects, inside the test's transaction (rolled back).

    A customer's database may hold access lines from other modules that open a model
    to every internal user (or to everyone). The tests that check a refusal would then
    see Odoo grant the read, and STYD rightly return it. Only those lines are switched
    off (active=False): the ones that grant read on ``models`` to a group the user is
    in, or to no group. Odoo's own setup has none for the models the tests refuse, so
    on a database without such modules nothing changes. The caller still asserts
    that Odoo refuses the user. Returns the lines switched off."""
    groups = ex.user_groups(user).ids
    if "ir.access" in env:
        # Odoo 20: ir.access rows with a group grant; rows without one only restrict.
        Lines, grants = env["ir.access"].sudo(), [("group_id", "in", groups), ("for_read", "=", True)]
    else:
        Lines = env["ir.model.access"].sudo()
        grants = [("perm_read", "=", True), "|", ("group_id", "=", False), ("group_id", "in", groups)]
    off = Lines.browse()
    for model in models:
        if model in env:
            off |= Lines.search([("model_id", "=", env["ir.model"]._get_id(model))] + grants)
    off.write({"active": False})
    return off


def _odoo_value(value):
    """A value as Odoo's JSON-RPC gives it on an API key (dates as server strings)."""
    if isinstance(value, datetime.datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, datetime.date):
        return value.strftime("%Y-%m-%d")
    return value


class ApiKeyReference:
    """What STYD's API-key path gets from Odoo 16 for the same read: the public
    read_group(domain, aggregates, group_by, offset, limit, orderby, lazy=False),
    flattened as STYD's jsonrpcTransport does ({gb: row[gb]}, aggregate field
    names, __count -> count)."""

    def odoo_groups(self, model, domain, group_by, aggregates=(), order=None, offset=0, limit=None, tz=None,
                    user=None, lang=None):
        Model = self.env[model]
        if user is not None:
            Model = Model.with_user(user).with_context(allowed_company_ids=user.company_ids.ids)
        if tz:
            Model = Model.with_context(tz=tz)
        if lang:
            Model = Model.with_context(lang=lang)
        rows = Model.read_group(domain, list(aggregates), list(group_by), offset=offset, limit=limit,
                                orderby=order or False, lazy=False)
        out = []
        for row in rows:
            group = {gb: row[gb] for gb in group_by}
            for agg in aggregates:
                name = agg.split(":")[0]
                group[name] = _odoo_value(row[name])
            group["count"] = row["__count"]
            out.append(group)
        return _as_json(out)

    def english(self):
        """en_US when it is active here: only then are Odoo's labels compared with
        literal English text (never a translated one)."""
        active = dict(self.env["res.lang"].get_installed())
        return "en_US" if "en_US" in active else None


# ---------------------------------------------------------------------------
# capabilities and version (default: nothing is created)
# ---------------------------------------------------------------------------
@tagged("post_install", "-at_install")
class TestCapabilities(TransactionCase):
    def test_01_closed_list_in_health(self):
        payload = self.env["styd.odoo.bridge.service"]._build_health_payload()
        self.assertEqual(payload["supported_features"], OLD_FEATURES + NEW_CAPABILITIES)
        self.assertEqual(list(ORM_READ_CAPABILITIES), NEW_CAPABILITIES)
        self.assertEqual(payload["module_version"], "0.13.1")
        for name in payload["supported_features"]:
            self.assertRegex(name, r"^[a-z0-9_]+_v\d+$")
        self.assertEqual(len(set(payload["supported_features"])), len(payload["supported_features"]))

    def test_02_own_rights_models_are_allowlisted(self):
        orm = self.env["styd.odoo.bridge.orm"]
        self.assertEqual(ORM_OWN_RIGHTS_MODELS, {"sale.report", "purchase.report", "product.supplierinfo"})
        self.assertTrue(ORM_OWN_RIGHTS_MODELS <= orm.MODEL_ALLOWLIST)

    def test_03_pos_config_is_read_as_before(self):
        """model_pos_config_v1 names what was already served: pos.config stays on the
        allowlist and keeps its access mode (it is not read with the owner's rights)."""
        self.assertIn("pos.config", self.env["styd.odoo.bridge.orm"].MODEL_ALLOWLIST)
        self.assertNotIn("pos.config", ORM_OWN_RIGHTS_MODELS)


@tagged("post_install", "-at_install")
class TestRequestRefusals(TransactionCase):
    """0.12's refusals, on res.partner and res.company as they are (no record created,
    none read: every refusal comes before Odoo is asked)."""

    def setUp(self):
        super().setUp()
        self.orm = self.env["styd.odoo.bridge.orm"].sudo()

    def refused(self, code, model="res.partner", **kw):
        with self.assertRaises(StydOrmError) as ctx:
            self.orm._orm_read_group(model, **kw)
        self.assertEqual(ctx.exception.code, code, kw)
        return ctx.exception

    def test_01_offset_and_limit(self):
        for limit in (201, 0, -1, "5", True, 2.5):
            self.refused("limit_exceeded", group_by=["city"], limit=limit)
        for offset in (10001, -1, "1", True, 1.5, [1]):
            exc = self.refused("limit_exceeded", group_by=["city"], offset=offset)
            self.assertEqual(exc.message, "offset must be an integer from 0 to 10000.")

    def test_02_order(self):
        for order in ("count desc", "__COUNT desc", "__count up", "__count desc nulls last", "color desc",
                      "name asc", "city:month desc", "__count desc, id",
                      # Odoo 16: no order by Odoo's count of each group (read_group_order_v1 is not served).
                      "__count desc", "__count asc", "__count", "city asc, __count desc"):
            exc = self.refused("order_invalid", group_by=["city"], order=order)
        self.assertEqual(exc.message, "Order must reference a group_by or aggregate field: __count.")

    def test_03_buckets(self):
        for spec in ("create_date:hour", "create_date:Month", "create_date:month ", "create_date:months",
                     "create_date:", "create_date:month:day", "create_date:year_number", "color:month",
                     "parent_id:month", "no_such_field:month", "create_date.x:month"):
            self.refused("field_not_allowed", group_by=[spec])
        self.refused("field_not_allowed", group_by=["create_date:month", "create_date:year", "city"])

    def test_04_context_tz(self):
        for zone in ("Mars/Olympus", "Asia/Bangkok ", "asia/bangkok", "+07:00", "UTC+7", 7, ["UTC"], "A" * 65):
            self.refused("tz_invalid", group_by=["create_date:month"], context_tz=zone)
        for legacy in ({"tz": "UTC"}, {"tz_mode": "company"}):
            self.refused("tz_invalid", group_by=["create_date:month"], context_tz="UTC", **legacy)

    def test_05_min_max(self):
        for spec in ("create_date:sum", "create_date:avg", "create_date:count", "create_date:median",
                     "parent_id:min", "write_uid:max", "create_date"):
            self.refused("field_not_allowed", group_by=[], aggregates=[spec])
        self.refused("field_not_allowed", group_by=["create_date:month"],
                     aggregates=["create_date:min", "create_date:max"])
        # Odoo 16 leaves out any aggregate of a grouped field: min / max of a grouped date is refused.
        for group_by in (["create_date:month"], ["create_date"], ["city", "create_date:year"]):
            for spec in ("create_date:min", "create_date:max", "create_date:MAX"):
                exc = self.refused("field_not_allowed", group_by=group_by, aggregates=[spec])
                self.assertEqual(exc.message, "min / max of a date that is also grouped needs Odoo 17: create_date.")

    def test_06_walls_see_the_field_of_a_bucket(self):
        touched = self.orm._orm_touched((), [["state", "=", "x"]], "__count desc, date_from:month asc",
                                        ["date_from:month"], ["number_of_days"])
        self.assertEqual(touched, ["date_from", "number_of_days", "state", "date_from"])


# ---------------------------------------------------------------------------
# read_group: order by count / aggregate, offset, groups_total, the limit cap
# ---------------------------------------------------------------------------
@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestGroupOrderAndPaging(ApiKeyReference, TransactionCase):
    def setUp(self):
        super().setUp()
        self.orm = self.env["styd.odoo.bridge.orm"].sudo()
        # 7 made-up contacts in 4 towns: 3, 2, 1 and 1 of them.
        towns = ["Ambergate", "Ambergate", "Ambergate", "Brookfell", "Brookfell", "Cindervale", "Dunmere"]
        self.partners = self.env["res.partner"].create([
            {"name": "STYD 0.12 contact %d" % i, "city": town, "color": i}
            for i, town in enumerate(towns, start=1)
        ])
        self.domain = [["id", "in", self.partners.ids]]

    def read(self, **kw):
        kw.setdefault("domain", self.domain)
        return _as_json(self.orm._orm_read_group("res.partner", **kw))

    def test_01_order_by_count_refused_as_odoo_16_does(self):
        """Odoo 16's read_group refuses __count in its order: so does the bridge, before
        Odoo is asked (STYD's API-key path refuses it on 16 too)."""
        with self.assertRaises(ValueError):
            self.env["res.partner"].read_group(self.domain, [], ["city"], orderby="__count desc", lazy=False)
        with self.assertRaises(StydOrmError) as ctx:
            self.read(group_by=["city"], order="__count desc, city asc")
        self.assertEqual(ctx.exception.code, "order_invalid")
        out = self.read(group_by=["city"], order="city desc")
        self.assertEqual(out["groups"], self.odoo_groups("res.partner", self.domain, ["city"], order="city desc"))
        self.assertEqual([(g["city"], g["count"]) for g in out["groups"]],
                         [("Dunmere", 1), ("Cindervale", 1), ("Brookfell", 2), ("Ambergate", 3)])

    def test_02_order_by_aggregate(self):
        # Two cities tie on the total (6): the city breaks the tie, else either order is Odoo's.
        out = self.read(group_by=["city"], aggregates=["color:sum"], order="color desc, city asc")
        self.assertEqual(out["groups"], self.odoo_groups("res.partner", self.domain, ["city"], ["color:sum"],
                                                         order="color desc, city asc"))
        self.assertEqual([(g["city"], g["color"]) for g in out["groups"]],
                         [("Brookfell", 9), ("Dunmere", 7), ("Ambergate", 6), ("Cindervale", 6)])

    def test_03_offset_and_limit_done_by_odoo(self):
        order = "city asc"
        page = self.read(group_by=["city"], order=order, offset=1, limit=2)
        self.assertEqual(page["groups"], self.odoo_groups("res.partner", self.domain, ["city"], order=order,
                                                          offset=1, limit=2))
        self.assertEqual([g["city"] for g in page["groups"]], ["Brookfell", "Cindervale"])
        self.assertEqual((page["offset"], page["limit"], page["returned_count"]), (1, 2, 2))
        self.assertEqual(page["groups_total"], 4)
        past = self.read(group_by=["city"], order=order, offset=10, limit=2)
        self.assertEqual((past["groups"], past["groups_total"]), ([], 4))

    def test_04_groups_total(self):
        # A short page proves it; a full one is counted by Odoo.
        self.assertEqual(self.read(group_by=["city"])["groups_total"], 4)
        self.assertEqual(self.read(group_by=["city"], limit=4)["groups_total"], 4)
        self.assertEqual(self.read(group_by=["city"], limit=1)["groups_total"], 4)
        self.assertEqual(self.read(group_by=["city", "color"], limit=2)["groups_total"], 7)
        # No group_by: Odoo's one total, no groups_total (as on an API key).
        self.assertNotIn("groups_total", self.read(group_by=[], aggregates=["color:sum"]))
        # Past the counting cap: "more than N".
        self.patch(bridge_orm, "ORM_GROUPS_COUNTED_MAX", 2)
        self.assertEqual(self.read(group_by=["city"], limit=1)["groups_total"], "more than 2")
        self.assertEqual(self.read(group_by=["city"], limit=10)["groups_total"], 4)  # a short page: exact

    def test_05_limit_and_offset_caps(self):
        self.assertEqual(self.read(group_by=["city"], limit=200)["limit"], 200)
        self.assertEqual(self.read(group_by=["city"], offset=10000)["offset"], 10000)

    def test_07_old_requests_unchanged(self):
        """A 0.11 request (no new key) reads the same groups; only offset and groups_total are added."""
        out = self.read(group_by=["city"], aggregates=["color:sum"], order="city asc")
        self.assertEqual(set(out), {"groups", "group_by", "aggregates", "returned_count", "limit", "offset",
                                    "groups_total"})
        self.assertEqual(out["groups"][0], {"city": "Ambergate", "color": 6, "count": 3})

    def test_08_channel_passes_offset(self):
        admin = self.env.ref("base.user_admin")
        env = api.Environment(self.cr, admin.id, ex.member_context(admin))
        status, body, rows, _detail = ex._run_member_op(env, "orm.read_group", {
            "model": "res.partner", "domain": self.domain, "group_by": ["city"],
            "order": "city asc", "offset": 2, "limit": 1}, admin.id)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["access_mode"], "member_rights")
        self.assertEqual(_as_json(body["groups"]), [{"city": "Cindervale", "count": 1}])
        self.assertEqual((body["offset"], body["groups_total"], rows), (2, 4, 1))
        status, body, _rows, _detail = ex._run_member_op(env, "orm.read_group", {
            "model": "res.partner", "group_by": ["city"], "offset": -3}, admin.id)
        self.assertEqual((status, body["error"]), (400, "limit_exceeded"))


# ---------------------------------------------------------------------------
# date buckets and min / max of dates
# ---------------------------------------------------------------------------
@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestDateBuckets(ApiKeyReference, TransactionCase):
    def setUp(self):
        super().setUp()
        self.orm = self.env["styd.odoo.bridge.orm"].sudo()
        self.lang = self.english()
        # Dates: res.currency.rate.name (a stored date) of a made-up currency.
        self.currency = self.env["res.currency"].create({"name": "ZZQ", "symbol": "Zq", "active": False})
        days = ["2025-12-29", "2026-01-05", "2026-01-30", "2026-02-02", "2026-04-10", "2026-04-11"]
        self.rate_records = self.env["res.currency.rate"].create([
            {"name": day, "rate": 1.0 + i, "currency_id": self.currency.id, "company_id": self.env.company.id}
            for i, day in enumerate(days)
        ])
        self.rate_domain = [["id", "in", self.rate_records.ids]]
        # Datetimes: res.partner.create_date of made-up contacts, set in UTC.
        self.partners = self.env["res.partner"].create([{"name": "STYD 0.12 dated %d" % i} for i in range(3)])
        moments = ["2026-01-31 20:00:00", "2026-01-15 09:00:00", "2026-03-31 22:30:00"]
        for partner, moment in zip(self.partners, moments):
            self.env.cr.execute("UPDATE res_partner SET create_date = %s WHERE id = %s", (moment, partner.id))
        self.env["base"].invalidate_cache()
        self.partner_domain = [["id", "in", self.partners.ids]]

    def rates(self, **kw):
        kw.setdefault("domain", self.rate_domain)
        kw.setdefault("lang", self.lang)
        return _as_json(self.orm._orm_read_group("res.currency.rate", **kw))

    def contacts(self, **kw):
        kw.setdefault("domain", self.partner_domain)
        kw.setdefault("lang", self.lang)
        return _as_json(self.orm._orm_read_group("res.partner", **kw))

    def labelled(self, groups, spec):
        return [(g[spec], g["count"]) for g in groups]

    def test_01_each_granularity_on_a_date(self):
        for granularity in ("day", "week", "month", "quarter", "year"):
            spec = "name:%s" % granularity
            out = self.rates(group_by=[spec], aggregates=["rate:sum"])
            self.assertEqual(out["group_by"], [spec])
            self.assertEqual(out["groups"], self.odoo_groups("res.currency.rate", self.rate_domain, [spec],
                                                             ["rate:sum"], lang=self.lang), granularity)
        months = self.rates(group_by=["name:month"])["groups"]
        self.assertEqual([g["count"] for g in months], [1, 2, 1, 2])
        quarters = self.rates(group_by=["name:quarter"])["groups"]
        self.assertEqual([g["count"] for g in quarters], [1, 3, 2])
        if self.lang:  # Odoo 16's own English labels (read_group's display formats)
            self.assertEqual(self.labelled(months, "name:month"),
                             [("December 2025", 1), ("January 2026", 2), ("February 2026", 1), ("April 2026", 2)])
            self.assertEqual(self.labelled(quarters, "name:quarter"), [("Q4 2025", 1), ("Q1 2026", 3), ("Q2 2026", 2)])
            weeks = self.rates(group_by=["name:week"])["groups"]
            self.assertTrue(all(re.match(r"^W\d{1,2} \d{4}$", g["name:week"]) for g in weeks), weeks)

    def test_02_datetime_buckets_in_the_company_zone(self):
        """context_tz cuts and names datetime buckets in that zone, as Odoo's context
        tz does on an API key; without it, as before (here UTC)."""
        plain = self.contacts(group_by=["create_date:month"])
        self.assertNotIn("context_tz", plain)
        self.assertEqual(plain["groups"], self.odoo_groups("res.partner", self.partner_domain,
                                                           ["create_date:month"], lang=self.lang))
        for zone, expected in (
            ("Asia/Bangkok", [("January 2026", 1), ("February 2026", 1), ("April 2026", 1)]),
            ("Europe/Brussels", [("January 2026", 2), ("April 2026", 1)]),  # 31 Jan 21:00; 1 Apr 00:30
            ("America/New_York", [("January 2026", 2), ("March 2026", 1)]),
            ("UTC", [("January 2026", 2), ("March 2026", 1)]),
        ):
            out = self.contacts(group_by=["create_date:month"], context_tz=zone)
            self.assertEqual(out["context_tz"], zone)
            self.assertEqual([g["count"] for g in out["groups"]], [count for _label, count in expected], zone)
            if self.lang:
                self.assertEqual(self.labelled(out["groups"], "create_date:month"), expected, zone)
            self.assertEqual(out["groups"], self.odoo_groups("res.partner", self.partner_domain,
                                                             ["create_date:month"], tz=zone, lang=self.lang), zone)
        for granularity in ("day", "week", "quarter", "year"):
            spec = "create_date:%s" % granularity
            out = self.contacts(group_by=[spec], context_tz="Asia/Bangkok")
            self.assertEqual(out["groups"], self.odoo_groups("res.partner", self.partner_domain, [spec],
                                                             tz="Asia/Bangkok", lang=self.lang), granularity)

    def test_03_context_tz_never_rewrites_the_domain(self):
        """As on an API key, domain datetimes stay UTC: 2026-01-31 20:00 UTC is before
        2026-02-01 00:00 UTC, though it is February in Bangkok."""
        domain = self.partner_domain + [["create_date", ">=", "2026-02-01 00:00:00"]]
        out = self.contacts(domain=domain, group_by=["create_date:month"], context_tz="Asia/Bangkok")
        self.assertEqual([g["count"] for g in out["groups"]], [1])
        self.assertEqual(out["groups"], self.odoo_groups("res.partner", domain, ["create_date:month"],
                                                         tz="Asia/Bangkok", lang=self.lang))

    def test_04_order_and_paging_on_buckets(self):
        out = self.rates(group_by=["name:month"], order="name:month desc", limit=2)
        self.assertEqual(out["groups"], self.odoo_groups("res.currency.rate", self.rate_domain, ["name:month"],
                                                         order="name:month desc", limit=2, lang=self.lang))
        self.assertEqual([g["count"] for g in out["groups"]], [2, 1])  # April, February
        self.assertEqual(out["groups_total"], 4)
        second = self.rates(group_by=["name:month"], order="name:month asc", offset=1, limit=1)
        self.assertEqual(second["groups"], self.odoo_groups(
            "res.currency.rate", self.rate_domain, ["name:month"], order="name:month asc",
            offset=1, limit=1, lang=self.lang))
        self.assertEqual(second["groups"][0]["count"], 2)  # January (December comes first)
        if self.lang:
            self.assertEqual(second["groups"][0]["name:month"], "January 2026")

    def test_05_legacy_tz_ranges_keep_working_with_buckets(self):
        out = self.contacts(group_by=["create_date:day"], tz="Asia/Bangkok")
        self.assertEqual(out["tz"], "Asia/Bangkok")
        first = out["groups"][0]
        self.assertIn("create_date:day", first["ranges"])
        self.assertTrue(first["ranges"]["create_date:day"]["from"].endswith("+07:00"))

    def test_06_bucket_refusals(self):
        for spec in ("name:hour", "name:Month", "name:month ", "name:months", "name:", "name:month:day",
                     "name:year_number", "rate:month", "currency_id:month", "no_such_field:month", "name.x:month"):
            with self.assertRaises(StydOrmError) as ctx:
                self.rates(group_by=[spec])
            self.assertEqual(ctx.exception.code, "field_not_allowed", spec)

    def test_08_min_max_of_dates(self):
        high = self.rates(group_by=[], aggregates=["name:max"])
        self.assertEqual(high["groups"], [{"name": "2026-04-11", "count": 6}])
        low = self.rates(group_by=[], aggregates=["name:min"])
        self.assertEqual(low["groups"][0]["name"], "2025-12-29")
        self.assertEqual(low["groups"], self.odoo_groups("res.currency.rate", self.rate_domain, [], ["name:min"]))
        # Odoo 16's read_group leaves out an aggregate of a grouped field (17 returns it):
        # min / max of a grouped date is refused rather than answered empty.
        rows = self.env["res.currency.rate"].read_group(self.rate_domain, ["name:max"], ["name:month"], lazy=False)
        self.assertTrue(rows)
        self.assertTrue(all("name" not in row for row in rows), rows)
        with self.assertRaises(StydOrmError) as ctx:
            self.rates(group_by=["name:month"], aggregates=["name:max"], order="name desc", limit=1)
        self.assertEqual(ctx.exception.code, "field_not_allowed")
        # Another field's max per month is Odoo's own.
        per_month = self.contacts(group_by=["create_date:month"], aggregates=["write_date:max"])
        self.assertEqual(per_month["groups"], self.odoo_groups(
            "res.partner", self.partner_domain, ["create_date:month"], ["write_date:max"], lang=self.lang))
        latest = self.contacts(group_by=[], aggregates=["create_date:max"])
        self.assertEqual(latest["groups"][0]["create_date"], "2026-03-31 22:30:00")  # UTC, as Odoo stores it
        earliest = self.contacts(group_by=[], aggregates=["create_date:min"], context_tz="Asia/Bangkok")
        self.assertEqual(earliest["groups"][0]["create_date"], "2026-01-15 09:00:00")  # never converted


# ---------------------------------------------------------------------------
# sale.report, purchase.report, product.supplierinfo: never sudo
# ---------------------------------------------------------------------------
class OwnRightsCase(ApiKeyReference):
    def setUp(self):
        super().setUp()
        for needed in ("sale.report", "purchase.report", "product.supplierinfo"):
            if needed not in self.env:
                self.skipTest("sale_management and purchase are not installed")
        self.lang = self.english()
        Users = self.env["res.users"].with_context(no_reset_password=True)
        user = self.env.ref("base.group_user")
        salesman = self.env.ref("sales_team.group_sale_salesman")

        def new_user(login, groups):
            return Users.create({"name": "STYD 0.12 %s" % login, "login": "styd012_%s" % login,
                                 GROUPS: [Command.set([g.id for g in [user] + groups])]})

        self.rep_a = new_user("rep_a", [salesman])
        self.rep_b = new_user("rep_b", [salesman])
        self.manager = new_user("manager", [self.env.ref("sales_team.group_sale_salesman_all_leads"),
                                            self.env.ref("purchase.group_purchase_user")])
        self.plain = new_user("plain", [])
        for reader in (self.rep_a, self.rep_b, self.manager, self.plain):
            # Read only as these made-up users: no role a demo database might give them.
            self.assertFalse(reader.has_group("sales_team.group_sale_manager"), reader.login)
        # The refusals the tests check hold on any database (refuse_read), and Odoo says so.
        refuse_read(self.env, self.plain, ("sale.report", "purchase.report"))
        refuse_read(self.env, self.rep_a, ("purchase.report",))
        for reader, model in ((self.plain, "sale.report"), (self.plain, "purchase.report"),
                              (self.rep_a, "purchase.report")):
            self.assertIsNone(self.odoo_ids(reader, model, []), (reader.login, model))
        Partner = self.env["res.partner"]
        self.customer = Partner.create({"name": "STYD 0.12 Fictional Customer"})
        self.vendor = Partner.create({"name": "STYD 0.12 Fictional Vendor"})
        self.product = self.env["product.product"].create({"name": "STYD 0.12 Widget", "list_price": 10.0})
        Order = self.env["sale.order"]
        self.orders = Order.browse()
        for rep, qty, moment in ((self.rep_a, 2, "2026-03-31 22:30:00"), (self.rep_a, 1, "2026-03-10 10:00:00"),
                                 (self.rep_b, 5, "2026-03-12 10:00:00")):
            order = Order.create({
                "partner_id": self.customer.id, "user_id": rep.id, "date_order": moment,
                "order_line": [Command.create({"product_id": self.product.id, "product_uom_qty": qty,
                                               "price_unit": 10.0, "tax_id": [Command.clear()]})],
            })
            order.action_confirm()
            order.date_order = moment
            self.orders |= order
        purchase = self.env["purchase.order"].create({
            "partner_id": self.vendor.id,
            "order_line": [Command.create({"product_id": self.product.id, "product_qty": 4, "price_unit": 6.0,
                                           "taxes_id": [Command.clear()]})],
        })
        purchase.button_confirm()
        self.purchase = purchase
        self.other_company = self.env["res.company"].create({"name": "STYD 0.12 Other Co"})
        Info = self.env["product.supplierinfo"]
        self.info_shared = Info.create({"name": self.vendor.id, "product_tmpl_id": self.product.product_tmpl_id.id,
                                        "price": 6.0, "company_id": False})
        self.info_other = Info.create({"name": self.vendor.id, "product_tmpl_id": self.product.product_tmpl_id.id,
                                       "price": 5.0, "company_id": self.other_company.id})
        self.env["base"].flush()
        self.sale_domain = [["partner_id", "=", self.customer.id]]
        self.icp = self.env["styd.odoo.bridge.service"]

    def odoo_ids(self, user, model, domain):
        """What Odoo itself lets this user read (access rights and record rules)."""
        Model = self.env[model].with_user(user).with_context(allowed_company_ids=user.company_ids.ids)
        if not bridge_orm.model_has_access(Model, "read"):
            return None
        return set(Model.search(domain).ids)

    def member(self, user, op, args):
        """The read as the channel runs it for this member (no sudo)."""
        env = api.Environment(self.cr, user.id, ex.member_context(user))
        status, body, _rows, _detail = ex._run_member_op(env, op, args, self.env.ref("base.user_admin").id)
        return status, _as_json(body)

    def set_owner(self, user):
        self.icp._icp_set(OWNER_ICP, str(user.id) if user else "")

    def http_orm(self):
        """The ORM as the HTTP routes call it (sudo outside, internal keys stripped)."""
        return self.env["styd.odoo.bridge.orm"].sudo()


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestOwnRightsModels(OwnRightsCase, TransactionCase):
    # -- over the channel: the member's own rights and rules ------------------------------
    def test_01_salesperson_reads_only_their_own_lines(self):
        expected = self.odoo_ids(self.rep_a, "sale.report", self.sale_domain)
        self.assertTrue(expected)
        status, body = self.member(self.rep_a, "orm.search_read", {
            "model": "sale.report", "domain": self.sale_domain, "fields": ["user_id", "product_uom_qty"]})
        self.assertEqual(status, 200, body)
        self.assertEqual({r["id"] for r in body["records"]}, expected)
        self.assertEqual({r["user_id"][0] for r in body["records"]}, {self.rep_a.id})
        status, body = self.member(self.rep_a, "orm.read_group", {
            "model": "sale.report", "domain": self.sale_domain, "group_by": ["user_id"],
            "aggregates": ["product_uom_qty:sum"], "order": "product_uom_qty desc"})
        self.assertEqual(status, 200, body)
        self.assertEqual([(g["user_id"][0], g["product_uom_qty"], g["count"]) for g in body["groups"]],
                         [(self.rep_a.id, 3.0, 2)])
        self.assertEqual(body["groups_total"], 1)
        self.assertEqual(body["groups"], self.odoo_groups("sale.report", self.sale_domain, ["user_id"],
                                                          ["product_uom_qty:sum"], order="product_uom_qty desc",
                                                          user=self.rep_a))

    def test_02_manager_reads_every_line(self):
        status, body = self.member(self.manager, "orm.read_group", {
            "model": "sale.report", "domain": self.sale_domain, "group_by": ["user_id"],
            "aggregates": ["product_uom_qty:sum"], "order": "product_uom_qty desc"})
        self.assertEqual(status, 200, body)
        self.assertEqual([(g["user_id"][0], g["product_uom_qty"]) for g in body["groups"]],
                         [(self.rep_b.id, 5.0), (self.rep_a.id, 3.0)])

    def test_03_no_rights_reads_nothing(self):
        for model in ("sale.report", "purchase.report"):
            self.assertIsNone(self.odoo_ids(self.plain, model, []), model)
            for op, args in (("orm.search_read", {"model": model, "fields": ["id"]}),
                             ("orm.read_group", {"model": model, "group_by": [], "aggregates": []}),
                             ("orm.fields", {"model": model})):
                status, body = self.member(self.plain, op, args)
                self.assertEqual((status, body["error"]), (403, "access_denied"), (model, op))
                self.assertNotIn("groups", body)
                self.assertNotIn("records", body)

    def test_04_date_buckets_on_sale_report_in_the_company_zone(self):
        args = {"model": "sale.report", "domain": self.sale_domain, "group_by": ["date:month"],
                "aggregates": ["price_total:sum"], "context_tz": "Europe/Brussels", "lang": self.lang}
        status, body = self.member(self.manager, "orm.read_group", args)
        self.assertEqual(status, 200, body)
        # 2026-03-31 22:30 UTC is 1 April 00:30 in Brussels (summer time).
        self.assertEqual([g["count"] for g in body["groups"]], [2, 1])
        if self.lang:
            self.assertEqual([(g["date:month"], g["count"]) for g in body["groups"]],
                             [("March 2026", 2), ("April 2026", 1)])
        self.assertEqual(body["groups"], self.odoo_groups("sale.report", self.sale_domain, ["date:month"],
                                                          ["price_total:sum"], tz="Europe/Brussels",
                                                          user=self.manager, lang=self.lang))
        status, body = self.member(self.manager, "orm.read_group", {
            "model": "sale.report", "domain": self.sale_domain, "group_by": [], "aggregates": ["date:max"]})
        self.assertEqual(body["groups"][0]["date"], "2026-03-31 22:30:00")

    def test_05_purchase_report(self):
        domain = [["partner_id", "=", self.vendor.id]]
        status, body = self.member(self.manager, "orm.read_group", {
            "model": "purchase.report", "domain": domain, "group_by": ["partner_id"],
            "aggregates": ["qty_ordered:sum"]})
        self.assertEqual(status, 200, body)
        self.assertEqual([(g["partner_id"][0], g["qty_ordered"]) for g in body["groups"]], [(self.vendor.id, 4.0)])
        self.assertEqual(body["groups"], self.odoo_groups("purchase.report", domain, ["partner_id"],
                                                          ["qty_ordered:sum"], user=self.manager))
        status, body = self.member(self.rep_a, "orm.read_group", {
            "model": "purchase.report", "domain": domain, "group_by": ["partner_id"]})
        self.assertEqual((status, body["error"]), (403, "access_denied"))

    def test_06_supplierinfo_follows_the_company_rule(self):
        domain = [["product_tmpl_id", "=", self.product.product_tmpl_id.id]]
        expected = self.odoo_ids(self.plain, "product.supplierinfo", domain)
        # (Confirming the purchase also adds the vendor's line for the order's company.)
        self.assertIn(self.info_shared.id, expected)
        self.assertNotIn(self.info_other.id, expected, "Odoo's company rule hides the other company's line")
        status, body = self.member(self.plain, "orm.search_read", {
            "model": "product.supplierinfo", "domain": domain, "fields": ["name", "price", "company_id"]})
        self.assertEqual(status, 200, body)
        self.assertEqual({r["id"] for r in body["records"]}, expected)

    # -- the HTTP routes: the connector owner's own rights, never sudo -------------------
    def test_10_http_reads_as_the_connector_owner(self):
        self.set_owner(self.rep_a)
        orm = self.http_orm()
        for model in ORM_OWN_RIGHTS_MODELS:
            base = orm._orm_base(model)
            self.assertFalse(base.env.su, model)
            self.assertEqual(base.env.uid, self.rep_a.id, model)
        self.assertTrue(orm._orm_base("res.partner").env.su, "other models: unchanged")
        out = _as_json(orm._orm_read_group("sale.report", domain=self.sale_domain, group_by=["user_id"],
                                           aggregates=["product_uom_qty:sum"]))
        self.assertEqual([(g["user_id"][0], g["count"]) for g in out["groups"]], [(self.rep_a.id, 2)])
        rows = orm._orm_search_read("sale.report", domain=self.sale_domain, fields=["user_id"])
        self.assertEqual({r["id"] for r in rows["records"]}, self.odoo_ids(self.rep_a, "sale.report", self.sale_domain))
        self.set_owner(self.manager)
        out = _as_json(self.http_orm()._orm_read_group("sale.report", domain=self.sale_domain, group_by=["user_id"]))
        self.assertEqual(out["groups_total"], 2)

    def test_11_http_owner_without_rights_reads_nothing(self):
        self.set_owner(self.plain)
        orm = self.http_orm()
        for model in ("sale.report", "purchase.report"):
            with self.assertRaises(AccessError):
                orm._orm_read_group(model, group_by=[], aggregates=[])
            with self.assertRaises(AccessError):
                orm._orm_search_read(model, fields=["id"])
            with self.assertRaises(AccessError):
                orm._orm_model_fields(model)
        listed = {m["model"]: m["allowed"] for m in orm._orm_list_models()}
        self.assertEqual((listed["sale.report"], listed["purchase.report"], listed["product.supplierinfo"]),
                         (False, False, True))

    def test_12_http_without_a_usable_owner_is_refused(self):
        root = self.env["res.users"].browse(1)
        archived = self.env["res.users"].with_context(no_reset_password=True).create(
            {"name": "STYD 0.12 archived", "login": "styd012_archived"})
        archived.active = False
        for owner in (None, root, archived):
            self.set_owner(owner)
            orm = self.http_orm()
            for model in ORM_OWN_RIGHTS_MODELS:
                with self.assertRaises(StydOrmError) as ctx:
                    orm._orm_read_group(model, group_by=[])
                self.assertEqual(ctx.exception.code, "model_not_allowed", (owner, model))
            listed = {m["model"]: m["allowed"] for m in orm._orm_list_models()}
            self.assertFalse(any(listed[m] for m in ORM_OWN_RIGHTS_MODELS if m in listed))
            self.assertTrue(listed["res.partner"])


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestOwnRightsHttp(OwnRightsCase, HttpCase):
    """End to end through /styd_bridge/v1/read-group with a made-up bearer token."""

    TOKEN = "styd-test-token-0-12-fictional-0123456789"

    def setUp(self):
        super().setUp()
        self.icp._icp_set("styd_odoo_bridge.enabled", "True")
        self.icp._icp_set("styd_odoo_bridge.token_hash", hashlib.sha256(self.TOKEN.encode("utf-8")).hexdigest())
        self.icp._icp_set("styd_odoo_bridge.token", False)
        # The mode of an upgraded database (absent: sudo); a new install starts in reporting_user.
        self.icp._icp_set("styd_odoo_bridge.token_read_mode", "sudo")

    def post(self, path, body):
        res = self.url_open(path, data=json.dumps(body),
                            # text/plain, as STYD sends it: Odoo 15 hands application/json to JSON-RPC
                            headers={"Authorization": "Bearer %s" % self.TOKEN, "Content-Type": "text/plain; charset=utf-8"})
        return res.status_code, res.json()

    def test_01_owner_rights_end_to_end(self):
        self.set_owner(self.rep_a)
        status, body = self.post("/styd_bridge/v1/read-group", {
            "model": "sale.report", "domain": self.sale_domain, "group_by": ["date:month"],
            "aggregates": ["product_uom_qty:sum"], "order": "date:month asc", "offset": 0, "limit": 5,
            "context_tz": "Europe/Brussels"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["access_mode"], "owner_rights")
        self.assertEqual(body["context_tz"], "Europe/Brussels")
        self.assertEqual(sum(g["count"] for g in body["groups"]), 2, "rep A's own lines only")
        self.assertEqual(body["groups_total"], len(body["groups"]))
        status, body = self.post("/styd_bridge/v1/read-group", {"model": "res.partner", "group_by": ["type"]})
        self.assertEqual((status, body["access_mode"]), (200, "sudo_company_scoped"))

    def test_02_owner_without_rights_gets_403(self):
        self.set_owner(self.plain)
        status, body = self.post("/styd_bridge/v1/read-group", {"model": "sale.report", "group_by": []})
        self.assertEqual((status, body["ok"], body["error"]), (403, False, "access_denied"))
        self.assertNotIn("groups", body)
        status, body = self.post("/styd_bridge/v1/search-read", {"model": "purchase.report", "fields": ["id"]})
        self.assertEqual((status, body["error"]), (403, "access_denied"))

    def test_03_refusals_answer_400(self):
        self.set_owner(self.manager)
        for extra, code in (({"offset": 10001}, "limit_exceeded"), ({"limit": 201}, "limit_exceeded"),
                            ({"group_by": ["date:hour"]}, "field_not_allowed"),
                            ({"context_tz": "Mars/Olympus"}, "tz_invalid"),
                            ({"order": "count desc"}, "order_invalid"),
                            ({"order": "__count desc"}, "order_invalid")):
            body = {"model": "sale.report", "group_by": ["user_id"]}
            body.update(extra)
            status, answer = self.post("/styd_bridge/v1/read-group", body)
            self.assertEqual((status, answer["error"]), (400, code), extra)

    def test_04_no_owner_is_model_not_allowed(self):
        self.set_owner(None)
        status, body = self.post("/styd_bridge/v1/read-group", {"model": "sale.report", "group_by": []})
        self.assertEqual((status, body["error"]), (400, "model_not_allowed"))


# ---------------------------------------------------------------------------
# pos.config (model_pos_config_v1): the fields STYD reads, access unchanged
# ---------------------------------------------------------------------------
@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestPosConfigRead(TransactionCase):
    def setUp(self):
        super().setUp()
        if "pos.config" not in self.env:
            self.skipTest("point_of_sale is not installed")
        Users = self.env["res.users"].with_context(no_reset_password=True)
        self.plain = Users.create({
            "name": "STYD pos plain", "login": "styd_pos_plain",
            GROUPS: [Command.set([self.env.ref("base.group_user").id])],
        })
        # An internal user with Point of Sale rights, as Odoo 16 makes a cashier. (Odoo 16's
        # group_pos_user implies no user type, as on 17: a user holding only it cannot read
        # res.lang, and Odoo 17 then recurses in env.lang while it reports that refusal.)
        self.cashier = Users.create({
            "name": "STYD pos cashier", "login": "styd_pos_cashier",
            GROUPS: [Command.set([self.env.ref("base.group_user").id,
                                  self.env.ref("point_of_sale.group_pos_user").id])],
        })
        # test_03's refusal holds on any database (refuse_read), and Odoo says so.
        refuse_read(self.env, self.plain, ("pos.config",))
        self.assertFalse(bridge_orm.model_has_access(self.env["pos.config"].with_user(self.plain), "read"))
        self.args = {"model": "pos.config", "fields": POS_CONFIG_FIELDS,
                     "domain": [["active", "in", [True, False]]]}

    def member(self, user, op, args):
        env = api.Environment(self.cr, user.id, ex.member_context(user))
        status, body, _rows, _detail = ex._run_member_op(env, op, args, self.env.ref("base.user_admin").id)
        return status, body

    def assertSixFields(self, records):
        every = set(self.env["pos.config"].sudo().with_context(active_test=False).search([]).ids)
        for record in records:
            self.assertTrue(set(POS_CONFIG_FIELDS) <= set(record), record)
            self.assertIn(record["id"], every)

    def test_01_http_reads_the_six_fields(self):
        orm = self.env["styd.odoo.bridge.orm"].sudo()
        names = {f["name"] for f in orm._orm_model_fields("pos.config")}
        self.assertTrue(set(POS_CONFIG_FIELDS) - {"id"} <= names, names)
        self.assertSixFields(orm._orm_search_read(**self.args)["records"])

    def test_02_channel_member_with_pos_rights(self):
        status, body = self.member(self.cashier, "orm.search_read", self.args)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["access_mode"], "member_rights")
        self.assertSixFields(body["records"])

    def test_03_channel_member_without_pos_rights_reads_nothing(self):
        """No access widened: a member without Point of Sale rights still reads nothing."""
        status, body = self.member(self.plain, "orm.search_read", self.args)
        self.assertEqual((status, body["error"]), (403, "access_denied"))
        self.assertNotIn("records", body)
