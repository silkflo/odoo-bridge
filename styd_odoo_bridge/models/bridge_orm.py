import datetime
import decimal
import itertools
import json
import re
import time

import babel.dates
from dateutil.relativedelta import relativedelta

from odoo import SUPERUSER_ID, fields, models
from odoo.exceptions import AccessError, MissingError
from odoo.tools import date_utils, get_lang
from odoo.tools.misc import hmac, human_size

from . import bridge_orm_any as anym
from . import bridge_orm_keys as keys
from . import bridge_tz

# Access mode reported on every ORM response (MVP policy: sudo + company scope).
ORM_ACCESS_MODE = "sudo_company_scoped"

# Odoo 20 replaced the public read_group(fields=..., lazy=...) API. When True the
# bridge builds its groups from the private _read_group() through
# _orm_read_group_rows(), which reproduces Odoo 19's read_group() output. On
# 19.0 it stays False (the real read_group() is used) and the adapter is only
# exercised by the shape-parity test.
ORM_USE_PRIVATE_READ_GROUP = True

# Access mode of the outbound channel's answers: the read ran as the asking
# member's own Odoo user, under that user's access rights and record rules.
ORM_MEMBER_ACCESS_MODE = "member_rights"

# Internal context keys, set ONLY by the ORM entry points from their explicit
# ``member_rights`` and ``owner_uid`` arguments (a caller's context never sets
# them: the entry points overwrite both, and the HTTP routes strip both). With
# member rights the primitives read as env.user (no sudo) and scope companies
# to env.companies (the member's own).
ORM_MEMBER_RIGHTS_CTX = "styd_bridge_member_rights"
ORM_OWNER_CTX = "styd_bridge_connector_owner_uid"
# 0.12 token read modes (docs/TOKEN_READ_MODES_0_12.md), set ONLY from the entry
# points' explicit ``owner_rights`` and ``token_path`` arguments, as the two above.
# owner_rights: every model is read as the reporting user (the connector owner),
# never sudo. token_path: the read came over the HTTP token path (its models list without
# "installed" stays 0.12's: no HR model in it; 0.14: they are read there like every model).
ORM_OWNER_RIGHTS_CTX = "styd_bridge_owner_rights"
ORM_TOKEN_PATH_CTX = "styd_bridge_token_path"
# 0.13: the read asked for the owner's rule ("rules": "owner_v1").
ORM_OWNER_RULES_CTX = "styd_bridge_owner_rules"
ORM_INTERNAL_CTX_KEYS = (ORM_MEMBER_RIGHTS_CTX, ORM_OWNER_CTX, ORM_OWNER_RIGHTS_CTX, ORM_TOKEN_PATH_CTX,
                         ORM_OWNER_RULES_CTX)

# Datetime values in search-read records, when a tz is applied (tz_aware_v1).
ORM_TZ_DATETIME_FORMAT = "iso8601_offset"

# Read-only model allowlist for the bridge transport layer.
#
# This is a STABLE, BROAD allowlist of common Odoo business models so future
# Speak To Your Database features can cover more business areas WITHOUT
# requiring marketplace users to upgrade this module again. STYD remains the
# product-control layer and decides which of these models/features are actually
# enabled for a given customer; the bridge only guarantees that access is
# read-only, allowlisted, field-filtered and company-scoped.
#
# Membership here does NOT add an install dependency: `depends` stays ["base"].
# A model listed below that is not installed on a given database is simply not
# in `self.env`, so it is skipped by /models and rejected per-request with the
# `model_not_installed` code -- never a global crash.
#
# Deliberately EXCLUDED:
#   res.users, ir.config_parameter, ir.attachment, mail.message, mail.thread,
#   res.groups, ir.model.access, ir.rule, ir.module.module, auth.* and
#   HR/private employee models such as hr.employee.
ORM_MODEL_ALLOWLIST = frozenset({
    # Contacts / companies
    "res.partner",
    "res.company",

    # Sales
    "sale.order",
    "sale.order.line",
    "sale.report",

    # Invoicing / accounting
    "account.move",
    "account.move.line",
    "account.payment",
    "account.journal",
    "account.account",
    "account.tax",
    "account.payment.term",

    # Products
    "product.template",
    "product.product",
    "product.category",
    "uom.uom",

    # Inventory
    "stock.quant",
    "stock.location",
    "stock.move",
    "stock.move.line",
    "stock.picking",
    "stock.picking.type",
    "stock.warehouse",
    "stock.warehouse.orderpoint",
    "stock.lot",

    # Purchase
    "purchase.order",
    "purchase.order.line",

    # CRM
    "crm.lead",
    "crm.stage",
    "crm.team",
    "crm.tag",

    # Projects / tasks
    "project.project",
    "project.task",
    "project.tags",

    # Manufacturing
    "mrp.production",
    "mrp.workorder",
    "mrp.bom",
    "mrp.bom.line",
    "mrp.routing",

    # Maintenance
    "maintenance.equipment",
    "maintenance.request",
    "maintenance.team",

    # Every model STYD reads on an API key (its read policy and its
    # area lists), so one add-on upgrade covers them. STYD's switches keep
    # deciding what is used. HR is not here: it has its own list
    # (ORM_HR_MODELS), read as the asking Odoo user, like every installed model.
    # Point of Sale
    "pos.order",
    "pos.order.line",
    "pos.session",
    "pos.config",
    "pos.payment",
    "pos.payment.method",
    "report.pos.order",
    "restaurant.table",  # restaurant floors (pos_restaurant)
    # Bank statements and reconciliation (ledger reader)
    "account.bank.statement",
    "account.bank.statement.line",
    "account.partial.reconcile",
    # Analytic accounting (cost centres)
    "account.analytic.line",
    "account.analytic.account",
    "account.analytic.plan",
    # Stock valuation, manufacturing extras
    "stock.valuation.layer",
    "mrp.workcenter",
    "mrp.workcenter.productivity",
    "mrp.workcenter.productivity.loss",
    "mrp.routing.workcenter",
    "mrp.unbuild",
    # Project stages, milestones and updates
    "project.task.type",
    "project.project.stage",
    "project.milestone",
    "project.update",
    # Currency rates (thresholds named in another currency)
    "res.currency.rate",
    # 0.12: read as the reader's own Odoo user only (ORM_OWN_RIGHTS_MODELS).
    "purchase.report",
    "product.supplierinfo",
})

# 0.12: these models are never read with sudo. Over the outbound channel they are
# read as the asking member (the pairing's owner when STYD sends no member), as
# every channel read; on the HTTP routes as the connector owner's own Odoo user.
# Odoo's access rights and record rules apply either way (a salesperson limited
# to their own orders reads only their own sale.report lines).
ORM_OWN_RIGHTS_MODELS = frozenset({"sale.report", "purchase.report", "product.supplierinfo"})
# The HTTP routes' access mode for them (the channel's stays ORM_MEMBER_ACCESS_MODE).
ORM_OWNER_ACCESS_MODE = "owner_rights"

# 0.12: the read capabilities this add-on serves, advertised in /health's
# supported_features (the HTTP routes and the channel's health op). A CLOSED list:
# a name never changes meaning; STYD treats any name it does not know as absent
# (docs/CAPABILITIES_0_12.md).
ORM_READ_CAPABILITIES = (
    "read_group_order_v1",      # read_group order by __count or an aggregate, done by Odoo
    "read_group_paging_v1",     # read_group offset, done by Odoo
    "groups_total_v1",          # read_group answers groups_total
    "date_buckets_v1",          # group_by "field:day|week|month|quarter|year", context_tz
    "date_minmax_v1",           # aggregates "field:min|max" on a stored date / datetime
    "model_sale_report_v1",     # sale.report read without sudo (ORM_OWN_RIGHTS_MODELS)
    "model_purchase_report_v1",
    "model_supplierinfo_v1",
    "model_pos_config_v1",      # pos.config readable, as before: id, name, active, company_id,
                                # currency_id, picking_type_id at least (no access widened)
    "agg_count_distinct_v1",    # 0.12.5: aggregates "field:count_distinct", Odoo's own distinct count
    anym.ANY_MODEL_CAPABILITY,  # 0.13: any installed model the reading Odoo user can read, never sudo
                                # (docs/ANY_INSTALLED_MODEL_0_13.md)
    anym.OWNER_RULE_CAPABILITY,  # 0.13: "rules": "owner_v1" applies the 0.13 field and value rules
                                 # to the allow-listed models too (access mode unchanged)
    "id_sum_v1",                # 0.14: "id:sum" answered on every version (Odoo 15 and 16 lost it)
    "id_ends_v1",               # 0.14: beside "id:sum", "id:min" and "id:max" as __id_low, __id_high
    "account_company_ids_v1",   # 0.14: account.account's company_ids, ids only, when named (18+)
    "child_of_v1",              # 0.14: [link, "child_of", id or ids], archived records below included
    "large_pages_v1",           # 0.14: "large_page": true, pages up to 2000 (docs/LARGE_READS_0_14.md)
)

# 0.12: read_group's date buckets, exactly these (Odoo's other granularities stay refused).
ORM_DATE_GRANULARITIES = ("day", "week", "month", "quarter", "year")
# The length of each bucket (Odoo's READ_GROUP_TIME_GRANULARITY), for its bounds.
ORM_BUCKET_INTERVALS = {
    "day": relativedelta(days=1),
    "week": relativedelta(days=7),
    "month": relativedelta(months=1),
    "quarter": relativedelta(months=3),
    "year": relativedelta(years=1),
}
# 0.12: Odoo's count of each group, the one order term that is not a field.
ORM_COUNT_ORDER = "__count"
# 0.12: a read_group offset is a whole number from 0 to this.
ORM_MAX_GROUP_OFFSET = 10000
# 0.12: groups_total counts at most this many groups; beyond: "more than 10000".
ORM_GROUPS_COUNTED_MAX = 10000
# 0.14: a read that sends "large_page": true (large_pages_v1, docs/LARGE_READS_0_14.md). Its rows are
# built ORM_MAX_LIMIT at a time, weighed as they come, and the page is refused (answer_too_large)
# before it is sent when it is too heavy (STYD takes 2 MiB) or takes too long (STYD waits 20 s).
ORM_LARGE_MAX_LIMIT = 2000
ORM_LARGE_MAX_GROUP_OFFSET = 1000000
ORM_LARGE_GROUPS_COUNTED_MAX = 100000
ORM_LARGE_MAX_BYTES = 2000000
ORM_LARGE_MAX_SECONDS = 15
# 0.12: an IANA zone name as STYD sends it in context_tz (STYD's isOdooContextTimeZone).
ORM_CONTEXT_TZ_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){0,2}$")

# 0.12's HR models. 0.13.1 reads them as the asking Odoo user when STYD sends "rules":
# "owner_v1"; 0.14 always (the field list, the company scope and the refusal on the HTTP
# routes are gone): like every installed model, Odoo's own rights decide.
ORM_HR_MODELS = frozenset({
    "hr.employee.public", "hr.department", "hr.leave.report.calendar", "hr.leave", "hr.leave.type",
    "hr.work.entry.type", "hr.leave.allocation", "hr.attendance", "resource.calendar.leaves",
})
# A read of analytic lines that is not journal-items-only is a timesheet read: 0.14, always
# as the asking Odoo user (never sudo) with the 0.13 rules, whether or not STYD sends them.
ORM_TIMESHEET_MODEL = "account.analytic.line"

# Domain leaf operators allowed for the MVP. Anything else is rejected.
ORM_ALLOWED_DOMAIN_OPERATORS = frozenset({
    "=", "!=", "in", "not in", ">", "<", ">=", "<=", "ilike", "like",
})

# Field types that may be returned / filtered. Excludes binary, one2many,
# many2many to bound payloads and avoid heavy/relational data.
ORM_RETURNABLE_FIELD_TYPES = frozenset({
    "char", "text", "html", "integer", "float", "monetary", "boolean",
    "date", "datetime", "selection", "many2one",
})

ORM_GROUPABLE_FIELD_TYPES = frozenset({
    "many2one", "selection", "boolean", "date", "datetime", "char", "integer",
})

ORM_NUMERIC_FIELD_TYPES = frozenset({"integer", "float", "monetary"})

# A hidden key where only a text fits: a group, the name of a linked record.
HIDDEN_TEXT = "hidden: secret"

# The named many2many exceptions of STYD's read policy, exactly.
# Each is one field on one model, to one relation; the same name on any other
# model stays refused, and so does any other many2many.
# Group-by only (Odoo names each group, so the related model is never read);
# never returned, filtered or ordered: {model: (field, relation)}.
ORM_GROUP_ONLY_M2M = {
    "account.move.line": ("tax_ids", "account.tax"),
    "stock.move": ("scrap_reason_tag_ids", "stock.scrap.reason.tag"),
    "project.task": ("user_ids", "res.users"),
}
# Filter "in" / "=" with positive user ids ("my tasks"): {model: (field, relation)}.
ORM_FILTER_M2M = {
    "project.task": ("user_ids", "res.users"),
}
# Returned when named (never in a read that names no fields, a domain, an
# order or a group-by): {model: field}.
ORM_RETURNED_M2M = {
    "mrp.bom.line": "bom_product_template_attribute_value_ids",
    "product.product": "product_template_attribute_value_ids",
    # 0.14 (Odoo 18+: an account belongs to several companies): the ids.
    "account.account": "company_ids",
}
# 0.14: beside "id:sum", the answer's keys of a group's lowest and highest id.
ORM_ID_ENDS = {"id:min": "__id_low", "id:max": "__id_high"}

# At most this many companies in an ordered company_ids.
ORM_MAX_COMPANY_IDS = 50

ORM_ALLOWED_AGG_FUNCS = frozenset({"sum", "avg", "max", "min", "count_distinct"})
# 0.12.5: "field:count_distinct" (Odoo's COUNT(DISTINCT field)) only on a stored field of
# these types: never an x2many, a binary, an html / text, a json / properties field.
ORM_COUNT_DISTINCT_FIELD_TYPES = frozenset({
    "many2one", "char", "selection", "integer", "date", "datetime", "boolean",
})

ORM_DEFAULT_LIMIT = 80
ORM_MAX_LIMIT = 200
ORM_MAX_DOMAIN_CLAUSES = 25
ORM_MAX_DOMAIN_IN_VALUES = 200
ORM_MAX_GROUP_BY = 2
ORM_MAX_AGGREGATES = 5


def model_has_access(model, operation):
    """The model's access rights for ``operation``, as a bool. ``has_access`` since
    Odoo 18 (``check_access_rights`` is deprecated there and gone in 20)."""
    if hasattr(model, "has_access"):
        return bool(model.has_access(operation))
    return bool(model.check_access_rights(operation, raise_exception=False))


def model_check_access(model, operation):
    """Raise ``AccessError`` when the user may not ``operation`` this model (rights;
    on records, rules too). ``check_access`` since Odoo 18."""
    if hasattr(model, "has_access"):
        model.check_access(operation)
    else:
        model.check_access_rights(operation)


def _json_default(value):
    """Best-effort JSON serializer for ORM values (dates, bytes, Decimal).

    Existing Phase 1-3 payloads contain only plain JSON types, so this is never
    invoked for them and their serialized output is byte-for-byte unchanged.
    """
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return None
    if isinstance(value, decimal.Decimal):
        return float(value)
    return str(value)


def default_company_first(user):
    """0.14: the user's companies, their default company first, as on Odoo's own screen: the first
    one gives the reports their currency, and the values kept by company (costs, account codes from
    Odoo 18). The same companies, never one more: the default one is moved, not added."""
    companies = user.company_ids
    return user.company_id | companies if user.company_id in companies else companies


class StydOrmError(Exception):
    """A refused read. ``status``: the HTTP status the routes and the channel answer
    (400; 403 for 0.13's odoo_access_denied). ``extra``: more keys of the refusal's body."""

    def __init__(self, code, message, status=400, extra=None):
        self.code = code
        self.message = message
        self.status = status
        self.extra = extra or {}
        super().__init__("%s: %s" % (code, message))


def orm_is_any_model(model):
    """0.13: a model outside the 0.12 allow-list and the HR wall: read only with the
    reading user's own Odoo rights (the member, or the reporting user), never sudo."""
    return isinstance(model, str) and model not in ORM_MODEL_ALLOWLIST and model not in ORM_HR_MODELS


def orm_reads_as_user(model):
    """True when the HTTP token path's sudo mode reads ``model`` as the reporting user:
    0.12's own-rights models and, since 0.13, every model outside the allow-list."""
    return isinstance(model, str) and (model in ORM_OWN_RIGHTS_MODELS or orm_is_any_model(model))


def odoo_can_search(model):
    """0.13.1: Odoo's own answer to "may this user read this model": its own search as
    that user (limit 1) does not raise AccessError. Not the access rights alone: Odoo
    itself lets every internal user search hr.employee (each employee's public card)."""
    try:
        with model.env.cr.savepoint():
            model.search([], limit=1)
    except AccessError:
        return False
    return True


def odoo_lists_as_readable(model):
    """odoo_can_search for a models list: a model whose access rights already allow the
    read is readable (no search needed); only the others ask Odoo's own search."""
    if model.env.su or model_has_access(model, "read"):
        return True
    try:
        return odoo_can_search(model)
    except Exception:  # a model Odoo cannot even search: not readable
        return False


def odoo_searched(Model, ids):
    """The ``ids`` Odoo's own search gives the env's user (record rules, and Odoo's own
    fallbacks such as hr.employee's public card), archived records included."""
    return Model.with_context(active_test=False).search([("id", "in", sorted(set(ids)))])


COMPARE = {
    "=": lambda a, b: a == b, "!=": lambda a, b: a != b, "in": lambda a, b: a in b, "not in": lambda a, b: a not in b,
    "<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b}


def forget_half_read(records):
    """0.14: to call after Odoo refused a read and before asking again: its code may have
    written a 0 or a False first and refused next, and that one would be read as the value."""
    if hasattr(records.env, "invalidate_all"):  # (Odoo 16 on)
        records.env.invalidate_all()
    else:
        records.invalidate_cache()


def filtered_readable(records):
    """The records the env's user may read (record rules), Odoo 15 to 20."""
    if hasattr(records, "_filtered_access"):  # Odoo 18+
        return records._filtered_access("read")
    return records._filter_access_rules("read")


class _ServableModels:
    """0.13: ``model in servable`` for Discuss record links: the 0.12 allow-list, or any
    installed model the bridge serves with the reader's own rights (HR included since 0.13.1; never a
    model that holds secrets). The asker's own rights are checked afterwards."""

    def __init__(self, env):
        self.env = env

    def __contains__(self, model):
        if not isinstance(model, str):
            return False
        if model in ORM_MODEL_ALLOWLIST:
            return True
        # (0.13.1: HR models too; the asker's own rights decide, as for every model.)
        return self.env["styd.odoo.bridge.orm"]._orm_any_refusal(model) is None


def orm_servable_models(env):
    return _ServableModels(env)


def _short(value):
    return str(value)[:64]


class StydOdooBridgeOrm(models.AbstractModel):
    """Read-only ORM primitives for the Speak To Your Database bridge."""

    _name = "styd.odoo.bridge.orm"
    _description = "Speak To Your Database Bridge ORM (read-only MVP)"

    ACCESS_MODE = ORM_ACCESS_MODE
    MODEL_ALLOWLIST = ORM_MODEL_ALLOWLIST
    ALLOWED_DOMAIN_OPERATORS = ORM_ALLOWED_DOMAIN_OPERATORS
    RETURNABLE_FIELD_TYPES = ORM_RETURNABLE_FIELD_TYPES
    GROUPABLE_FIELD_TYPES = ORM_GROUPABLE_FIELD_TYPES
    NUMERIC_FIELD_TYPES = ORM_NUMERIC_FIELD_TYPES
    ALLOWED_AGG_FUNCS = ORM_ALLOWED_AGG_FUNCS
    COUNT_DISTINCT_FIELD_TYPES = ORM_COUNT_DISTINCT_FIELD_TYPES
    DEFAULT_LIMIT = ORM_DEFAULT_LIMIT
    MAX_LIMIT = ORM_MAX_LIMIT
    MAX_DOMAIN_CLAUSES = ORM_MAX_DOMAIN_CLAUSES
    MAX_DOMAIN_IN_VALUES = ORM_MAX_DOMAIN_IN_VALUES
    MAX_GROUP_BY = ORM_MAX_GROUP_BY
    MAX_AGGREGATES = ORM_MAX_AGGREGATES

    def _orm_member_rights(self):
        """True when the outbound channel runs this read as the member (no sudo)."""
        return bool(self.env.context.get(ORM_MEMBER_RIGHTS_CTX))

    def _orm_owner_rights(self):
        """True when the token path reads every model as the reporting user (no sudo)."""
        return bool(self.env.context.get(ORM_OWNER_RIGHTS_CTX))

    def _orm_token_path(self):
        """True for a read of the HTTP token path."""
        return bool(self.env.context.get(ORM_TOKEN_PATH_CTX))

    def _orm_hr_open(self):
        """True where the models list without "installed" names 0.12's HR models: the channel."""
        return self._orm_member_rights() and not self._orm_token_path()

    def _orm_mode(self, member_rights=False, owner_uid=None, owner_rights=False, token_path=False, rules=None):
        """This model for one read, from the entry point's explicit arguments:
        whatever the caller's context said about member rights, the owner, owner
        rights, the token path or the rules is replaced. ``rules``: None (0.12's rules
        on the allow-listed models) or "owner_v1" (0.13's, see _orm_new_rules)."""
        if rules not in (None, anym.OWNER_RULES):
            raise StydOrmError("rules_invalid", "rules must be \"%s\" or absent." % anym.OWNER_RULES)
        ctx = {k: v for k, v in self.env.context.items() if k not in ORM_INTERNAL_CTX_KEYS}
        if rules == anym.OWNER_RULES:
            ctx[ORM_OWNER_RULES_CTX] = True
        if member_rights:
            ctx[ORM_MEMBER_RIGHTS_CTX] = True
        if owner_uid:
            ctx[ORM_OWNER_CTX] = int(owner_uid)
        if owner_rights and not member_rights:
            ctx[ORM_OWNER_RIGHTS_CTX] = True
        if token_path or owner_rights:
            ctx[ORM_TOKEN_PATH_CTX] = True
        return self.with_context(ctx)

    def _orm_owner_uid(self):
        return self.env.context.get(ORM_OWNER_CTX) or None

    def _orm_rules_owner_v1(self):
        return bool(self.env.context.get(ORM_OWNER_RULES_CTX))

    def _orm_owner_rules(self, model):
        """0.13: an allow-listed model read with "rules": "owner_v1": the 0.13 field and
        value rules apply to it (secrets by whole word and by Odoo's Settings group, hidden
        markers, bank numbers as their last 4, files as their size, one2many / many2many
        as {"count", "records"}), and no wall (0.13.1: timesheet lines and their amounts
        included). Its access mode is unchanged, but a timesheet read is never sudo."""
        return self._orm_rules_owner_v1() and isinstance(model, str) and model in self.MODEL_ALLOWLIST

    def _orm_as_any(self, model):
        """Read like any installed model (as the asking Odoo user, never sudo, no field
        list): a model outside the allow-list, and 0.13.1, the 0.12 HR models read with
        "rules": "owner_v1" (0.14: with or without it)."""
        return orm_is_any_model(model) or model in ORM_HR_MODELS

    def _orm_timesheet_rules(self, model, domain):
        """0.14: a timesheet read follows owner_v1's rules whether or not the caller sent
        them: as the asking Odoo user, whose rights decide."""
        if self._orm_is_timesheet_read(model, domain):
            return self.with_context(**{ORM_OWNER_RULES_CTX: True})
        return self

    def _orm_new_rules(self, model):
        """The 0.13 field and value rules apply: a model read like any installed model, or
        an allow-listed one read with "rules": "owner_v1"."""
        return self._orm_as_any(model) or self._orm_owner_rules(model)

    def _orm_settings_groups(self):
        """The xmlids of base.group_system and of every group that implies it. Odoo's own
        metadata, read with one SQL query (no model is read, with or without sudo)."""
        if "res.groups" in self.env:
            groups = self.env["res.groups"]
            if hasattr(groups, "flush_model"):
                groups.flush_model(["implied_ids"])
                self.env["ir.model.data"].flush_model()
            else:  # Odoo 15
                groups.flush(["implied_ids"])
                self.env["ir.model.data"].flush()
        module, name = anym.SYSTEM_GROUP.split(".")
        self.env.cr.execute("""
            WITH RECURSIVE up(id) AS (
                SELECT res_id FROM ir_model_data WHERE model = 'res.groups' AND module = %s AND name = %s
                UNION
                SELECT r.gid FROM res_groups_implied_rel r JOIN up ON r.hid = up.id
            )
            SELECT d.module || '.' || d.name FROM ir_model_data d JOIN up ON d.res_id = up.id
             WHERE d.model = 'res.groups'
        """, (module, name))
        return frozenset(row[0] for row in self.env.cr.fetchall())

    def _orm_is_settings_group(self, xmlid):
        """True for base.group_system and every group that implies it."""
        return xmlid in self._orm_settings_groups()

    def _orm_hidden_kind(self, model, field, settings_groups=None):
        if settings_groups is None:
            settings_groups = self._orm_settings_groups()
        return anym.hidden_kind(model, field, settings_groups.__contains__)

    def _orm_base(self, model_name):
        """The model to read: sudo for the HTTP routes, the member's own env for the channel.
        0.12: a model of ORM_OWN_RIGHTS_MODELS is never sudo: on the HTTP routes it is
        read as the connector owner's own Odoo user. With owner rights (the token
        path's reporting_user mode) every model is read that way."""
        model = self.env[model_name]
        if self._orm_member_rights():
            return model
        # (0.13: a model outside the allow-list is never sudo either.)
        if orm_reads_as_user(model_name) or self._orm_owner_rights() or self._orm_as_any(model_name):
            return model.with_user(self._orm_connector_owner())
        return model.sudo()

    def _orm_connector_owner(self):
        """The connector owner (Settings: "Reporting user") the HTTP routes read as
        without sudo: an active internal user, never the superuser (whose reads skip
        every rule)."""
        owner_id = self.env["styd.odoo.bridge.service"].sudo()._get_connector_owner_user_id()
        owner = self.env["res.users"].sudo().with_context(active_test=False).browse(owner_id or [])
        owner = owner.exists()
        if not owner or owner.id == SUPERUSER_ID or not owner.active or owner.share:
            raise StydOrmError(
                "model_not_allowed",
                "This model is read as the reporting user's own Odoo user: choose a reporting user "
                "(an active internal user, not the superuser) in Settings > Speak To Your Database.")
        return owner

    def _orm_check_read_access(self, base):
        """Odoo's access rights on a model read without sudo (the member's or the owner's)."""
        if not base.env.su:
            model_check_access(base, "read")

    def _orm_check_model(self, model_name):
        if not isinstance(model_name, str):
            raise StydOrmError("model_not_allowed", "Model is not allowed by this bridge.")
        if not model_name:
            raise StydOrmError("model_not_allowed", "Model is not allowed by this bridge.")
        if model_name not in self.MODEL_ALLOWLIST:
            # 0.13: any other installed model, read with the reader's own Odoo rights.
            # (Models that only hold secrets first: refused, installed or not.)
            refusal = self._orm_any_closed(model_name)
            if refusal:
                raise StydOrmError("model_not_allowed", refusal)
            if model_name not in self.env:
                raise StydOrmError("model_not_installed", "Model is not installed on this Odoo instance.")
            refusal = self._orm_any_refusal(model_name)
            if refusal:
                raise StydOrmError("model_not_allowed", refusal)
            return
        # Graceful degradation: the model is allowlisted but its Odoo app is not
        # installed on THIS database (e.g. a customer without Manufacturing). We
        # return a distinct, machine-readable code so STYD can show "app not
        # installed" rather than "forbidden", and so a single missing optional
        # app can never crash the bridge globally -- only this one request fails.
        if model_name not in self.env:
            raise StydOrmError("model_not_installed", "Model is not installed on this Odoo instance.")


    def _orm_any_refusal(self, model_name):
        """0.13: why a model outside the allow-list is not served (None: served). Only
        secrets and what holds no data are refused (0.13.1: HR is served like every model)."""
        closed = self._orm_any_closed(model_name)
        if closed:
            return closed
        if model_name not in self.env:
            return "Model is not installed on this Odoo instance."
        model = self.env[model_name]
        if model._abstract or model._transient:
            return "This model holds no stored records (abstract model or wizard)."
        return None

    def _orm_any_closed(self, model_name):
        """0.13: the models closed whatever is installed: those that only hold secrets, and
        this module's own."""
        if not isinstance(model_name, str) or not model_name:
            return "Model is not allowed by this bridge."
        if anym.never_read_model(model_name):
            return "This model holds secrets: it is never read through the bridge."
        return None

    def _orm_is_forbidden_field(self, name):
        """0.13: a secret by name, the short whole-word list (bridge_orm_any.SECRET_WORDS):
        password, passwd, client_secret, api_key, private_key, access_token,
        refresh_token, signup_token, totp_secret. Used for the models outside the
        allow-list (with the per-model secrets of bridge_orm_any.hidden_kind)."""
        return anym.is_secret_name(name)

    def _orm_refused_name(self, model, name):
        """A field a read may not filter, order, group or sum by: any hidden field (secret,
        code, bank number, file), whoever asks, with or without "rules" (0.14: one list,
        bridge_orm_any.hidden_kind; before, a word such as "reset" or "token" in the name
        refused the whole read)."""
        field = self.env[model]._fields.get(name) if model and model in self.env else None
        if field is None:  # (a name of no field here: only the lists can speak)
            return anym.is_listed_secret(model, name)
        return bool(self._orm_hidden_kind(model, field))

    def _orm_is_bank_text_filter(self, info, value, operator=None):
        """A bank account link filtered by text: Odoo would look the text up in the account
        numbers, so it would tell a number that is shown by its last 4 only. 0.14: since
        Odoo 19 "contains" does so with a number too."""
        if info.get("relation") != anym.BANK_MODEL:
            return False
        if operator in ("like", "ilike"):
            return True
        return any(isinstance(v, str) for v in (value if isinstance(value, (list, tuple)) else [value]))

    def _orm_is_searchable(self, model, name, _seen=()):
        """Can Odoo really filter on this field? Stored, or with a search of its own. A copy
        (related) can when every field on its way can. Odoo 15 to 18 drop a filter on any
        other field and give back every record."""
        field = self.env[model]._fields.get(name) if model in self.env else None
        if field is None or (model, name) in _seen:
            return False
        if field.store or getattr(field, "compute_sql", None):
            return True
        if not field.search:
            return False
        if not field.related or getattr(field.search, "__name__", "") != "_search_related":
            return True
        path = field.related.split(".") if isinstance(field.related, str) else field.related
        for step in path:
            if not self._orm_is_searchable(model, step, _seen + ((field.model_name, name),)):
                return False
            model = getattr(self.env[model]._fields[step], "comodel_name", None)  # (a text field has none on 20)
        return True

    def _orm_is_name_search(self, model, field, operator, value):
        """A filter on display_name where Odoo has no search for it (15 to 17, most models):
        asked as Odoo's own name search instead (_orm_with_children)."""
        Model = self.env[model]
        return field == "display_name" and operator in ("=", "!=", "like", "ilike") \
            and isinstance(value, str) and hasattr(Model, "_name_search") \
            and bool(Model._rec_name or getattr(Model, "_rec_names_search", None))

    def _orm_check_searchable(self, model, field, operator, value):
        if model in self.env and not self._orm_is_searchable(model, field) \
                and not self._orm_is_name_search(model, field, operator, value):
            raise StydOrmError("field_not_allowed", "Domain field not allowed: %s. (Odoo cannot filter on it: it is "
                               "worked out when it is shown.)" % _short(field))

    def _orm_check_filter_applied(self, scoped, name, operator, value, domain=()):
        """0.14: a field Odoo works out is filtered by a search of its own, which may answer "every
        record" for a filter it cannot apply: a customer's balance (``credit``) with "in" or "!="
        ("=" too since Odoo 19), the display name of a model whose records have no name, a field
        that is only a filter: a ledger (``journal_group_id``) that does not exist on 18, the
        "as of" date of journal items on 20 (``open_on``: it sets the date of residual_at_date,
        so it needs a filter on it). It is refused: a filter never answers every record."""
        field = scoped._fields.get(name)
        while field is not None and field.related and getattr(field, "related_field", None):
            field = field.related_field  # (a copy is searched through the field it copies)
        if field is None or field.store or not field.search \
                or field.type not in ("integer", "float", "monetary") and field.name != "display_name" \
                and (field.compute or field.type not in ("date", "many2one")) \
                or field.type == "date" and any(leaf[0] == "residual_at_date" for leaf in domain) \
                or operator in ("like", "ilike") and not value:  # (a text that holds "": every record is right)
            return
        model = scoped.env[field.model_name]
        try:
            if hasattr(fields, "Domain"):  # (Odoo 19 on)
                every = fields.Domain(field.name, operator, value).optimize_full(model).is_true()
            else:
                asked = list(field.determine_domain(model, operator, value))
                every = asked in ([], [(1, "=", 1)]) or len(asked) == 1 and list(asked[0][1:]) == ["not in", []]
            if every and field.type == "many2one":  # (a ledger that is there may leave no journal out)
                every = not model.env[field.comodel_name].search(
                    [("name" if "like" in operator else "id", operator, value)], limit=1)
        except Exception:  # (Odoo refuses it in the read itself, in its own way)
            return
        if every and not self._orm_is_true_of_every_record(model, field, operator, value):
            hint = {"many2one": "Nothing has this name or id.", "date": "Filter on residual_at_date too.",
                    "char": "These records have no name: filter on another field."}.get(
                field.type, "A number: use <, >, <= or >= with a number.")
            raise StydOrmError("operator_not_allowed", "Odoo cannot apply this filter on %s (it would answer every "
                               "record). %s" % (_short(name), hint))

    def _orm_is_true_of_every_record(self, model, field, operator, value):
        """0.14: "every record" is the right answer when each value fits the filter (every cost
        is 0 or more). Looked up on 1000 records at most: beyond, it is not known."""
        if field.type in ("date", "many2one") or operator not in COMPARE:
            return False
        if field.company_dependent:  # (a value stored for each company: Odoo's own search is right)
            return True
        try:
            records = model.search([], limit=1001)
            return len(records) <= 1000 and all(COMPARE[operator](record[field.name], value) for record in records)
        except Exception:  # (not known)
            return False

    def _orm_check_no_marker(self, value):
        """The mark of a hidden key is not a value: a filter on it would find nothing, which
        reads as "there is none"."""
        for item in value if isinstance(value, (list, tuple)) else [value]:
            if isinstance(item, str) and item.strip().lower().startswith(HIDDEN_TEXT):
                raise StydOrmError("field_not_allowed", "A hidden value (\"hidden: secret\") cannot be used in a filter.")

    def _orm_scope_companies(self):
        """The companies a read may use, in order: the user's default company, then the others."""
        if self._orm_member_rights():
            # The channel sets allowed_company_ids to the member's companies.
            return self.env.companies
        service = self.env["styd.odoo.bridge.service"]
        owner_id = None
        try:
            owner_id = service._get_connector_owner_user_id()
        except Exception:
            owner_id = None
        if owner_id:
            owner = self.env["res.users"].sudo().browse(owner_id)
            if owner.exists() and owner.company_ids:
                return default_company_first(owner)
        return self.env["res.company"].sudo().search([])

    def _orm_odoo_decides_companies(self, base, companies):
        """0.14: True when this module adds no company filter of its own: the read is made as
        an Odoo user, with all their companies in the context, so Odoo's own rules decide
        (a user whose main company is another one, the journals of a parent company...). The
        filter stays where the read has more rights than a person (sudo), and when the
        question names some of that user's companies: only those."""
        return not base.env.su and set(companies.ids) == set(self._orm_scope_companies().ids)

    def _orm_company_domain(self, base, companies):
        if self._orm_odoo_decides_companies(base, companies):
            return []
        if "company_id" in base._fields:
            return ["|", ("company_id", "=", False), ("company_id", "in", companies.ids)]
        if base._name == "account.account":
            # An account may belong to several companies: Odoo's own rule for it, word for
            # word (account_comp_rule): a branch also has the accounts of its parents.
            return [("company_ids", "parent_of", companies.ids)]
        if base._name in ("project.update", "project.milestone"):
            # No company of their own: their project's, as in Odoo's own rule for them.
            return ["|", ("project_id.company_id", "=", False), ("project_id.company_id", "in", companies.ids)]
        return []

    # ------------------------------------------------------------------
    # Timesheet lines
    # ------------------------------------------------------------------
    def _orm_is_timesheet_read(self, model, domain):
        return model == ORM_TIMESHEET_MODEL and not self._orm_journal_items_only(domain, model)

    def _orm_owner_timesheet_base(self, model, base, meta, domain):
        """0.13.1, "rules": "owner_v1": a timesheet read (analytic lines that are not only
        journal items) is read as the asking Odoo user, like HR: never sudo. Journal-item
        reads keep the model's access mode."""
        if not base.env.su or not self._orm_is_timesheet_read(model, domain):
            return base, meta
        base = self.env[model].with_user(self._orm_connector_owner())
        return base, base.fields_get()  # (no access check of ours: Odoo's own search decides)

    def _orm_journal_item_field(self, model):
        """The analytic line's journal item: ``move_line_id`` since Odoo 16, ``move_id`` on 15."""
        return "move_line_id" if model in self.env and "move_line_id" in self.env[model]._fields else "move_id"

    def _orm_journal_items_only(self, domain, model):
        """A plain AND domain (no "|" or "!") with [<journal item>, "!=", False].
        Also used on a raw domain: anything malformed is not journal-items-only."""
        return self._orm_plain_and_with(domain, (self._orm_journal_item_field(model), "!=", False))

    def _orm_plain_and_with(self, domain, leaf):
        """A plain AND domain (no "|" or "!") holding ``leaf`` (its value compared with ``is``)."""
        leaves = domain if isinstance(domain, (list, tuple)) else []
        plain = not any(isinstance(t, str) and t in ("|", "!") for t in leaves)
        field, op, value = leaf
        return plain and any(
            isinstance(t, (list, tuple)) and len(t) == 3 and t[0] == field and t[1] == op and t[2] is value
            for t in leaves)

    def _orm_m2m_pair(self, table, model, field, info):
        """True when (model, field) is the named pair of ``table``, as a stored
        many2many to the named relation (as in STYD's read policy)."""
        pair = table.get(model) if model else None
        return bool(pair) and pair[0] == field and info.get("type") == "many2many" \
            and info.get("relation") == pair[1] and bool(info.get("store"))

    def _orm_is_assignee_filter(self, model, field, info, operator, value):
        if not self._orm_m2m_pair(ORM_FILTER_M2M, model, field, info) or operator not in ("in", "="):
            return False

        def positive_id(v):
            return isinstance(v, int) and not isinstance(v, bool) and v > 0

        if isinstance(value, list):
            return bool(value) and all(positive_id(v) for v in value)
        return positive_id(value)

    def _orm_is_any_x2many_filter(self, model, info, operator, value):
        """0.13: on a model outside the allow-list, a one2many / many2many may be filtered
        by record ids ("in", "not in", "=", "!=" with ids, or false for "none")."""
        if not self._orm_new_rules(model) or info.get("type") not in ("one2many", "many2many"):
            return False
        if operator not in ("in", "not in", "=", "!="):
            return False

        def id_or_false(v):
            return v is False or (isinstance(v, int) and not isinstance(v, bool) and v > 0)

        return all(id_or_false(v) for v in value) if isinstance(value, list) else id_or_false(value)

    def _orm_is_returned_m2m(self, model, field, info):
        return bool(model) and ORM_RETURNED_M2M.get(model) == field and info.get("type") == "many2many"

    def _orm_validate_fields(self, meta, fields, model=None, hidden=None):
        """The fields of a read without "rules": "owner_v1". ``hidden`` ({field: why}, see
        _orm_any_hidden): a hidden field that is named comes back as its marker and never
        refuses the read; none named, only the ones shown by their last 4 are given."""
        if hidden is None:
            hidden = {f: anym.HIDDEN_SECRET for f in (fields if isinstance(fields, list) and fields else meta)
                      if isinstance(f, str) and f in meta and self._orm_refused_name(model, f)}
        if not fields:
            return [
                fname for fname, info in meta.items()
                if hidden.get(fname) in (None, anym.HIDDEN_LAST4)
                and info.get("type") in self.RETURNABLE_FIELD_TYPES
            ]
        if not isinstance(fields, list):
            raise StydOrmError("field_not_allowed", "fields must be a list of field names.")
        safe = []
        for fname in fields:
            if not isinstance(fname, str) or "." in fname:
                raise StydOrmError("field_not_allowed", "Invalid field name.")
            if fname not in meta:
                raise StydOrmError("field_not_allowed", "Field not allowed: %s." % _short(fname))
            if not hidden.get(fname) and meta[fname].get("type") not in self.RETURNABLE_FIELD_TYPES \
                    and not self._orm_is_returned_m2m(model, fname, meta[fname]):
                raise StydOrmError("field_not_allowed", "Field type not returnable: %s." % _short(fname))
            safe.append(fname)
        return safe

    def _orm_is_scalar(self, value):
        return value is None or isinstance(value, (str, int, float, bool))

    def _orm_validate_domain_value(self, operator, value):
        if operator in ("in", "not in"):
            if not isinstance(value, list):
                raise StydOrmError("domain_invalid", "Value for in/not in must be a list.")
            if len(value) > self.MAX_DOMAIN_IN_VALUES:
                raise StydOrmError("domain_invalid", "Too many values in an in/not in clause.")
            for item in value:
                if not self._orm_is_scalar(item):
                    raise StydOrmError("domain_invalid", "Invalid value inside a domain list.")
        elif not self._orm_is_scalar(value):
            raise StydOrmError("domain_invalid", "Invalid domain value.")

    def _orm_validate_domain(self, meta, domain, model=None):
        if not domain:
            return []
        if not isinstance(domain, list):
            raise StydOrmError("domain_invalid", "domain must be a list.")
        normalized = []
        leaves = 0
        for element in domain:
            if isinstance(element, str):
                if element not in ("&", "|", "!"):
                    raise StydOrmError("domain_invalid", "Invalid domain logical operator.")
                normalized.append(element)
                continue
            if not isinstance(element, (list, tuple)) or len(element) != 3:
                raise StydOrmError("domain_invalid", "Each domain clause must be [field, operator, value].")
            field, operator, value = element[0], element[1], element[2]
            leaves += 1
            if leaves > self.MAX_DOMAIN_CLAUSES:
                raise StydOrmError("domain_invalid", "Too many domain clauses.")
            if not isinstance(field, str) or "." in field:
                raise StydOrmError("field_not_allowed", "Invalid or relational domain field.")
            if field not in meta or self._orm_refused_name(model, field) \
                    or self._orm_is_bank_text_filter(meta[field], value, operator):
                raise StydOrmError("field_not_allowed", "Domain field not allowed: %s." % _short(field))
            if meta[field].get("type") not in self.RETURNABLE_FIELD_TYPES \
                    and not self._orm_is_assignee_filter(model, field, meta[field], operator, value) \
                    and not self._orm_is_any_x2many_filter(model, meta[field], operator, value):
                raise StydOrmError("field_not_allowed", "Domain field type not allowed: %s." % _short(field))
            if operator == "child_of":
                self._orm_check_child_of(model, field, meta[field], value)
                self._orm_check_searchable(model, field, operator, value)
                normalized.append((field, operator, value))
                continue
            if operator not in self.ALLOWED_DOMAIN_OPERATORS:
                raise StydOrmError("operator_not_allowed", "Operator not allowed: %s." % _short(operator))
            self._orm_validate_domain_value(operator, value)
            self._orm_check_no_marker(value)
            self._orm_check_searchable(model, field, operator, value)
            if self._orm_is_key_name_text_filter(meta[field], operator, value):
                raise StydOrmError("field_not_allowed", "Domain field not allowed: %s. (The records it links to are "
                                   "named by a key: filter it by id.)" % _short(field))
            if self._orm_own_keys(model, [field]) and not keys.is_filter_allowed(operator, value):
                raise StydOrmError("field_not_allowed", "Domain field not allowed: %s. (It is named like a key: it "
                                   "is filtered by its whole value only, never by a value that looks like a key.)"
                                   % _short(field))
            normalized.append((field, operator, value))
        self._orm_check_domain_balanced(normalized)
        return normalized

    def _orm_check_child_of(self, model, field, info, value):
        """0.14: [link, "child_of", id or ids]: only a link to a model whose hierarchy Odoo
        keeps ready (parent_path: locations, product categories...), so it is one quick
        lookup, inside the read's time limit. Never a text: Odoo would search the names."""
        relation = info.get("relation")
        target = self.env[relation] if info.get("type") == "many2one" and relation in self.env \
            and not anym.never_read_model(relation) else None
        # (A link to the record's own model: Odoo reads child_of along that very link.)
        if target is None or not target._parent_store or (relation == model and field != target._parent_name):
            raise StydOrmError("operator_not_allowed",
                               "child_of needs a link to a model with a hierarchy: %s." % _short(field))
        ids = value if isinstance(value, list) else [value]
        if not ids or len(ids) > self.MAX_DOMAIN_IN_VALUES \
                or any(not isinstance(i, int) or isinstance(i, bool) or i < 1 for i in ids):
            raise StydOrmError("domain_invalid", "child_of takes a record id or a list of ids.")

    def _orm_with_children(self, scoped, domain):
        """The domain as Odoo is asked: a display_name Odoo cannot filter on as Odoo's own name
        search (_orm_is_name_search), and each child_of as the records it means: the ones
        named and every one below, archived ones included. Odoo's own child_of on a link leaves archived ones out
        on 15 and 16 and takes them in since 17: here the same on every version. Looked up
        with the read's own rights: a record this Odoo user may not read is refused."""
        out = []
        for leaf in domain:
            if not isinstance(leaf, str) and leaf[1] != "child_of":
                self._orm_check_filter_applied(scoped, *leaf, domain=domain)
            if not isinstance(leaf, str) and leaf[0] == "display_name" \
                    and not self._orm_is_searchable(scoped._name, "display_name"):
                _field, operator, value = leaf
                found = scoped._name_search(value, operator="=" if operator == "!=" else operator, limit=None)
                out.append(("id", "not in" if operator == "!=" else "in", found))
                continue
            if isinstance(leaf, str) or leaf[1] != "child_of":
                out.append(leaf)
                continue
            field, _operator, value = leaf
            target = scoped.env[scoped._fields[field].comodel_name].with_context(active_test=False)
            ids = set(value if isinstance(value, list) else [value])
            if set(target.search([("id", "in", sorted(ids))]).ids) != ids:
                raise StydOrmError("domain_invalid", "child_of: no such record for this Odoo user: %s." % _short(field))
            below = target._search([("id", "child_of", sorted(ids))])
            out.append(("id" if target._name == scoped._name else field, "in", below))
        return out

    def _orm_own_keys(self, model, names, shown=False):
        """0.14: the fields of ``names`` that hold a customer's own keys (bridge_orm_keys): text
        fields named like one and not on the secret list, and the display name of a record
        that such a field names (``shown``: or may be part of). Read, unless the value is a key."""
        fields = self.env[model]._fields if model and model in self.env else {}
        named = self._orm_may_show_key if shown else self._orm_named_by_key
        return [f for f in names
                if f in fields and (keys.is_key_field(fields[f]) or self._orm_is_key_name(fields[f], named))
                and not self._orm_refused_name(model, f)]

    def _orm_named_by_key(self, model, _seen=()):
        """True when the field that gives this model's records their name is itself a key: a
        customer's own (its value then says whether it is one) or one of the secret list."""
        if not model or model not in self.env or model in _seen:
            return False
        Model = self.env[model]
        field = Model._fields.get(Model._rec_name or "")
        if field is None:
            return False
        if field.type == "many2one":  # (named by another record's name)
            return self._orm_named_by_key(field.comodel_name, _seen + (model,))
        return keys.is_key_field(field) or anym.is_listed_secret(model, field.name)

    def _orm_may_show_key(self, model):
        """True when the name of this model's records may hold a customer's key: named by one, or
        the model has such a field, which a custom module may write in the name ("Shop (key)")."""
        if self._orm_named_by_key(model):
            return True
        fields = self.env[model]._fields if model and model in self.env else {}
        return any(keys.is_key_field(f) and not anym.is_listed_secret(model, name) for name, f in fields.items())

    def _orm_is_key_name(self, field, named):
        """The display name of records ``named`` by a key, or a copy of it under any name."""
        seen = set()
        while field is not None and (field.model_name, field.name) not in seen:
            if field.name == "display_name" and named(field.model_name):
                return True
            seen.add((field.model_name, field.name))
            field = getattr(field, "related_field", None) if getattr(field, "related", None) else None
        return False

    def _orm_hides_name(self, model, name):
        """Is this name of a ``model`` record a key? (On the secret list: whatever its value.)"""
        if not name or not self._orm_may_show_key(model):
            return False
        # (str: a group's name comes from Odoo 16 as a lazy value, not a text yet.)
        return anym.is_listed_secret(model, self.env[model]._rec_name) or keys.looks_like_key(str(name))

    def _orm_is_key_name_text_filter(self, info, operator, value):
        """A link filtered by text: Odoo would look the text up in the linked records' names,
        so in the key itself when a key names them."""
        if not info.get("relation") or not self._orm_named_by_key(info["relation"]):
            return False
        return operator in ("like", "ilike") \
            or any(isinstance(v, str) for v in (value if isinstance(value, (list, tuple)) else [value]))

    def _orm_hide_own_keys(self, model, rows, names):
        """In the rows of a read: each value that is a key becomes the secret's marker, and a
        link to a record named by a key keeps its id only."""
        for fname in self._orm_own_keys(model, names, shown=True):
            for row in rows:
                if keys.looks_like_key(row.get(fname)) \
                        or fname == "display_name" and self._orm_hides_name(model, row.get(fname)):
                    row[fname] = anym.marker(anym.HIDDEN_SECRET)
        self._orm_hide_link_names(model, rows, names)

    def _orm_hide_link_names(self, model, rows, names):
        """[id, name] of a record whose name holds a key: [id, "hidden: secret"]."""
        for fname in names:
            field = self.env[model]._fields.get(fname)
            if field is None or field.type != "many2one" or not self._orm_may_show_key(field.comodel_name):
                continue
            for row in rows:
                value = row.get(fname)
                if isinstance(value, (list, tuple)) and self._orm_hides_name(field.comodel_name, value[1]):
                    row[fname] = [value[0], HIDDEN_TEXT]

    def _orm_hide_key_groups(self, model, groups, group_by):
        """In the groups of a read: a key becomes a mark, always the same for the same key in
        this database, so that its groups stay apart; its count and its sums stay."""
        self._orm_hide_link_names(model, groups, group_by)
        for gb in self._orm_own_keys(model, group_by):
            for group in groups:
                if keys.looks_like_key(group.get(gb)):
                    mark = hmac(self.env(su=True), "styd_odoo_bridge.own_key", group[gb])[:8]
                    group[gb] = "hidden: secret (key %s)" % mark

    def _orm_check_domain_balanced(self, normalized):
        if not normalized:
            return
        arity = {"&": 2, "|": 2, "!": 1}
        expected = 1
        for token in normalized:
            if expected == 0:
                expected = 1
            if isinstance(token, str):
                expected += arity.get(token, 0) - 1
            else:
                expected -= 1
        if expected != 0:
            raise StydOrmError("domain_invalid", "Domain is structurally invalid (unbalanced operators).")

    def _orm_validate_order(self, meta, order, model=None):
        if not order:
            return None
        if not isinstance(order, str):
            raise StydOrmError("order_invalid", "order must be a string.")
        terms = []
        for part in order.split(","):
            part = part.strip()
            if not part:
                continue
            tokens = part.split()
            if len(tokens) > 2:
                raise StydOrmError("order_invalid", "Invalid order term.")
            fname = tokens[0]
            direction = tokens[1].lower() if len(tokens) == 2 else "asc"
            if direction not in ("asc", "desc"):
                raise StydOrmError("order_invalid", "Invalid sort direction.")
            if "." in fname or fname not in meta or self._orm_refused_name(model, fname):
                raise StydOrmError("order_invalid", "Order field not allowed: %s." % _short(fname))
            if not meta[fname].get("store"):
                raise StydOrmError("order_invalid", "Order field is not stored: %s." % _short(fname))
            if meta[fname].get("type") not in self.RETURNABLE_FIELD_TYPES:
                raise StydOrmError("order_invalid", "Order field type not allowed: %s." % _short(fname))
            terms.append("%s %s" % (fname, direction))
        return ", ".join(terms) or None

    def _orm_resolve_limit(self, limit, large=False):
        if limit in (None, ""):
            return self.DEFAULT_LIMIT
        if not isinstance(limit, int) or isinstance(limit, bool):
            raise StydOrmError("limit_exceeded", "limit must be an integer.")
        most = ORM_LARGE_MAX_LIMIT if large else self.MAX_LIMIT
        if limit < 1 or limit > most:
            raise StydOrmError("limit_exceeded", "limit must be between 1 and %d." % most)
        return limit

    def _orm_too_large(self, rows, share, why):
        """0.14: a large page that is not sent. ``share``: how many times over its limit the
        page was at ``rows`` rows. ``try_limit``: about 80 % of what fits, for the next request."""
        return StydOrmError("answer_too_large", "This page is not sent: %s. Ask again with a smaller limit." % why,
                            extra={"try_limit": max(1, min(rows, int(rows * 0.8 / share)))})

    def _orm_check_weight(self, rows, weight):
        if weight > ORM_LARGE_MAX_BYTES:
            raise self._orm_too_large(rows, weight / ORM_LARGE_MAX_BYTES,
                                      "it is heavier than %d bytes" % ORM_LARGE_MAX_BYTES)

    def _orm_large_rows(self, found, build):
        """0.14: ``build(records)`` on ORM_MAX_LIMIT records at a time, as so many small pages of
        one search: what the server holds at once stays near a small page's, and a page too heavy
        or too slow is refused as soon as it is known."""
        rows, weight, start = [], 0, time.monotonic()
        ids = found.ids
        for at in range(0, len(ids), self.MAX_LIMIT):
            part = build(found.browse(ids[at:at + self.MAX_LIMIT]))
            rows += part
            weight += len(json.dumps(part, default=_json_default))
            self._orm_check_weight(len(rows), weight)
            spent = time.monotonic() - start
            if spent > ORM_LARGE_MAX_SECONDS and len(rows) < len(ids):
                raise self._orm_too_large(len(rows), spent / ORM_LARGE_MAX_SECONDS,
                                          "it takes more than %d seconds" % ORM_LARGE_MAX_SECONDS)
            forget_half_read(found)
        return rows

    def _orm_resolve_offset(self, offset):
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return 0
        return offset

    def _orm_validate_group_by(self, meta, group_by, model=None):
        if not group_by:
            return []
        if not isinstance(group_by, list):
            raise StydOrmError("field_not_allowed", "group_by must be a list.")
        if len(group_by) > self.MAX_GROUP_BY:
            raise StydOrmError("field_not_allowed", "Too many group_by fields (max %d)." % self.MAX_GROUP_BY)
        out = []
        for gb in group_by:
            if isinstance(gb, str) and "." not in gb and ":" in gb:
                out.append(self._orm_validate_date_bucket(meta, gb, model=model))
                continue
            if not isinstance(gb, str) or "." in gb or ":" in gb:
                raise StydOrmError("field_not_allowed", "Invalid group_by field.")
            if gb not in meta or self._orm_refused_name(model, gb):
                raise StydOrmError("field_not_allowed", "group_by field not allowed: %s." % _short(gb))
            groupable = meta[gb].get("store") and meta[gb].get("type") in self.GROUPABLE_FIELD_TYPES
            if not groupable and not self._orm_m2m_pair(ORM_GROUP_ONLY_M2M, model, gb, meta[gb]):
                raise StydOrmError("field_not_allowed", "Field is not groupable: %s." % _short(gb))
            out.append(gb)
        return out

    def _orm_validate_date_bucket(self, meta, spec, model=None):
        """0.12: "field:granularity" on a stored date / datetime field, the granularity
        one of ORM_DATE_GRANULARITIES exactly (no case folding, no spaces)."""
        fname, _sep, granularity = spec.partition(":")
        if fname not in meta or self._orm_refused_name(model, fname):
            raise StydOrmError("field_not_allowed", "group_by field not allowed: %s." % _short(fname))
        if granularity not in ORM_DATE_GRANULARITIES:
            raise StydOrmError("field_not_allowed", "Date granularity not allowed: %s (%s)." % (
                _short(granularity), ", ".join(ORM_DATE_GRANULARITIES)))
        if not (meta[fname].get("store") and meta[fname].get("type") in ("date", "datetime")):
            raise StydOrmError("field_not_allowed",
                               "A granularity needs a stored date or datetime field: %s." % _short(fname))
        return "%s:%s" % (fname, granularity)

    def _orm_validate_aggregates(self, meta, aggregates, model=None):
        if not aggregates:
            return [], []
        if not isinstance(aggregates, list):
            raise StydOrmError("field_not_allowed", "aggregates must be a list.")
        if len(aggregates) > self.MAX_AGGREGATES:
            raise StydOrmError("field_not_allowed", "Too many aggregates (max %d)." % self.MAX_AGGREGATES)
        specs = []
        for spec in aggregates:
            if not isinstance(spec, str) or ":" not in spec:
                raise StydOrmError("field_not_allowed", "Invalid aggregate; use 'field:func'.")
            fname, func = spec.split(":", 1)
            fname, func = fname.strip(), func.strip().lower()
            if func not in self.ALLOWED_AGG_FUNCS:
                raise StydOrmError("field_not_allowed", "Aggregate function not allowed: %s." % _short(func))
            if "." in fname or fname not in meta or self._orm_refused_name(model, fname):
                raise StydOrmError("field_not_allowed", "Aggregate field not allowed: %s." % _short(fname))
            if func == "count_distinct":
                # (0.12.5: how many different values, e.g. how many customers bought:
                #  counted by Odoo, on a stored field of an allowed type only.)
                if not (meta[fname].get("store") and meta[fname].get("type") in self.COUNT_DISTINCT_FIELD_TYPES):
                    raise StydOrmError("field_not_allowed",
                                       "count_distinct needs a stored many2one, char, selection, integer, date, "
                                       "datetime or boolean field: %s." % _short(fname))
            else:
                # (0.12: min / max of a stored date or datetime, e.g. the oldest due date.)
                date_minmax = func in ("min", "max") and meta[fname].get("store") \
                    and meta[fname].get("type") in ("date", "datetime")
                if not date_minmax and not (meta[fname].get("store")
                                            and meta[fname].get("type") in self.NUMERIC_FIELD_TYPES):
                    raise StydOrmError("field_not_allowed",
                                       "Aggregate field is not numeric/stored: %s." % _short(fname))
            specs.append("%s:%s" % (fname, func))
        names = self._orm_agg_names(specs)
        for name in names:
            if names.count(name) > 1:
                raise StydOrmError("field_not_allowed", "Duplicate aggregate field: %s." % _short(name))
        return specs, names

    def _orm_agg_names(self, agg_specs):
        """The answer's key of each aggregate: its field. 0.14: beside "id:sum", the lowest
        and the highest id have keys of their own (ORM_ID_ENDS)."""
        ends = ORM_ID_ENDS if "id:sum" in agg_specs else {}
        return [ends.get(spec) or spec.split(":")[0] for spec in agg_specs]

    def _orm_check_count_distinct_grouped(self, group_by, agg_specs):
        """0.12.5: a count_distinct of a field that is also in group_by is refused, on
        every series alike: within a group the field has one value (the count is 1),
        the answer keys both by the field's name, and Odoo 15 / 16 leave the aggregate
        of a grouped field out."""
        grouped = {gb.split(":")[0] for gb in group_by}
        for spec in agg_specs:
            fname, _sep, func = spec.partition(":")
            if fname == "id" and "id" in grouped and len(set(self._orm_agg_names(agg_specs)) & set(ORM_ID_ENDS.values())):
                raise StydOrmError("field_not_allowed", "id:min and id:max of groups by id.")
            if func == "count_distinct" and fname in grouped:
                raise StydOrmError("field_not_allowed", "count_distinct of a grouped field: %s." % _short(fname))

    def _orm_validate_group_order(self, order, group_by, agg_names):
        if not order:
            return None
        if not isinstance(order, str):
            raise StydOrmError("order_invalid", "order must be a string.")
        # (0.12: also Odoo's count of each group, __count.)
        allowed = (set(group_by) | set(agg_names) | {ORM_COUNT_ORDER}) - set(ORM_ID_ENDS.values())
        terms = []
        for part in order.split(","):
            part = part.strip()
            if not part:
                continue
            tokens = part.split()
            if len(tokens) > 2:
                raise StydOrmError("order_invalid", "Invalid order term.")
            fname = tokens[0]
            direction = tokens[1].lower() if len(tokens) == 2 else "asc"
            if direction not in ("asc", "desc"):
                raise StydOrmError("order_invalid", "Invalid sort direction.")
            if fname not in allowed:
                raise StydOrmError("order_invalid", "Order must reference a group_by or aggregate field: %s." % _short(fname))
            terms.append("%s %s" % (fname, direction))
        return ", ".join(terms) or None

    def _orm_resolve_group_offset(self, offset, large=False):
        """0.12: read_group's offset, done by Odoo: a whole number from 0 to
        ORM_MAX_GROUP_OFFSET (absent: 0); anything else is refused."""
        if offset in (None, ""):
            return 0
        most = ORM_LARGE_MAX_GROUP_OFFSET if large else ORM_MAX_GROUP_OFFSET
        if not isinstance(offset, int) or isinstance(offset, bool) or not 0 <= offset <= most:
            raise StydOrmError("limit_exceeded", "offset must be an integer from 0 to %d." % most)
        return offset

    def _orm_resolve_context_tz(self, context_tz=None, tz=None, tz_mode=None):
        """0.12: the zone put in Odoo's context for a read_group, as STYD's API-key
        path does (its company zone): it cuts datetime buckets and names them. It
        never rewrites the domain or converts a value (``tz`` does). None: absent."""
        if context_tz in (None, ""):
            return None
        if tz not in (None, "") or tz_mode not in (None, ""):
            raise StydOrmError("tz_invalid", "Send either context_tz or tz / tz_mode, not both.")
        if not isinstance(context_tz, str) or len(context_tz) > 64 or not ORM_CONTEXT_TZ_RE.match(context_tz) \
                or context_tz not in date_utils.all_timezones:
            raise StydOrmError("tz_invalid", "context_tz must be a valid IANA time zone name.")
        return context_tz

    # ------------------------------------------------------------------
    # Opt-in time zone (tz_aware_v1). Without "tz" / "tz_mode" in the request
    # nothing below runs and the bridge behaves exactly as before.
    # ------------------------------------------------------------------
    def _orm_resolve_tz(self, tz=None, tz_mode=None):
        """Return the IANA time zone to apply, or None for legacy behaviour.

        An explicit "tz" wins over "tz_mode"; "tz_mode": "company" uses the
        bridge time zone reported by /health (connector owner, then company).
        """
        if tz in (None, "") and tz_mode in (None, ""):
            return None
        if tz not in (None, ""):
            if not bridge_tz.is_valid_tz(tz):
                raise StydOrmError("tz_invalid", "tz must be a valid IANA time zone name.")
            return tz
        if tz_mode != "company":
            raise StydOrmError("tz_invalid", 'tz_mode must be "company".')
        return self.env["styd.odoo.bridge.service"]._get_bridge_tz(owner_uid=self._orm_owner_uid())

    def _orm_resolve_lang(self, lang=None):
        """A language for the read's names, or None (the default). Only an
        active res.lang code is accepted."""
        if lang in (None, ""):
            return None
        if not isinstance(lang, str) or lang not in dict(self.env["res.lang"].get_installed()):
            raise StydOrmError("lang_invalid", "lang must be the code of a language active in this Odoo.")
        return lang

    def _orm_resolve_companies(self, company_ids=None):
        """The companies a read runs for, in order (the first is the read's
        company: on 18+ company-dependent values such as account codes are that
        company's). Without company_ids: the scope as before. With them: an
        ordered list of distinct ids, all inside the scope (the connector
        owner's companies; the member's own over the channel)."""
        scope = self._orm_scope_companies()
        if company_ids is None:
            return scope
        if not isinstance(company_ids, list) or not company_ids or len(company_ids) > ORM_MAX_COMPANY_IDS:
            raise StydOrmError("company_invalid", "company_ids must be a non-empty list of company ids.")
        for cid in company_ids:
            if not isinstance(cid, int) or isinstance(cid, bool) or cid < 1:
                raise StydOrmError("company_invalid", "company_ids must be a non-empty list of company ids.")
        if len(set(company_ids)) != len(company_ids):
            raise StydOrmError("company_invalid", "company_ids must not repeat a company.")
        if not set(company_ids) <= set(scope.ids):
            raise StydOrmError("company_invalid", "company_ids must be companies this read may use.")
        return scope.browse(company_ids)

    def _orm_scoped(self, base, companies, tz=None, lang=None):
        """The model to read with: the companies in order as allowed_company_ids,
        then the optional tz and lang."""
        scoped = base.with_context(allowed_company_ids=companies.ids)
        if tz:
            scoped = scoped.with_context(tz=tz)
        if lang:
            scoped = scoped.with_context(lang=lang)
        return scoped

    def _orm_localize_leaf(self, field, operator, value, tz):
        """Rewrite one datetime leaf whose value is local time into UTC leaves.

        Returns a list of domain elements (one leaf, or a small prefix-notation
        expression). A date-only value means the whole local day, with the same
        operator semantics Odoo uses for dates on datetime fields.
        """
        try:
            parsed = bridge_tz.parse_datetime_value(value)
        except ValueError:
            raise StydOrmError("domain_invalid", "Invalid date value for %s." % _short(field))
        if parsed is None or operator not in ("=", "!=", ">", "<", ">=", "<="):
            return [(field, operator, value)]
        moment, is_date = parsed

        if not is_date:
            if moment.tzinfo is not None:
                utc = moment.astimezone(datetime.timezone.utc).replace(tzinfo=None)
            else:
                utc = bridge_tz.local_to_utc(moment, tz)
            return [(field, operator, bridge_tz.format_utc(utc))]

        start = bridge_tz.format_utc(bridge_tz.local_to_utc(moment, tz))
        end = bridge_tz.format_utc(bridge_tz.local_to_utc(moment + datetime.timedelta(days=1), tz))
        if operator == ">=":
            return [(field, ">=", start)]
        if operator == "<":
            return [(field, "<", start)]
        if operator == ">":
            return [(field, ">=", end)]
        if operator == "<=":
            return [(field, "<", end)]
        if operator == "=":
            return ["&", (field, ">=", start), (field, "<", end)]
        # "!=": outside the day, or unset (Odoo's != also matches empty values).
        return ["|", "|", (field, "=", False), (field, "<", start), (field, ">=", end)]

    def _orm_localize_domain(self, meta, domain, tz):
        if not tz or not domain:
            return domain
        out = []
        for element in domain:
            if isinstance(element, str):
                out.append(element)
                continue
            field, operator, value = element
            if meta[field].get("type") != "datetime":
                out.append(element)
                continue
            out.extend(self._orm_localize_leaf(field, operator, value, tz))
        return out

    def _orm_localize_records(self, meta, records, fields, tz):
        datetime_fields = [f for f in fields if meta.get(f, {}).get("type") == "datetime"]
        if not tz or not datetime_fields:
            return records
        for record in records:
            for fname in datetime_fields:
                moment = bridge_tz.parse_server_datetime(record.get(fname))
                if moment is not None:
                    record[fname] = bridge_tz.utc_to_local(moment, tz).isoformat()
        return records

    def _orm_group_ranges(self, meta, raw, group_by, tz):
        """Bucket bounds of date/datetime groups, as local ISO strings."""
        ranges = {}
        raw_ranges = raw.get("__range") or {}
        for gb in group_by:
            ftype = meta[gb.split(":")[0]].get("type")
            if ftype not in ("date", "datetime"):
                continue
            bounds = None
            for key, value in raw_ranges.items():
                # (0.12: a bucket "field:granularity" is keyed by itself.)
                if key == gb or (":" not in gb and key.split(":")[0] == gb):
                    bounds = value
                    break
            if not bounds:
                ranges[gb] = False
                continue
            if ftype == "date":
                ranges[gb] = {"from": bounds.get("from"), "to": bounds.get("to")}
                continue
            converted = {}
            for side in ("from", "to"):
                moment = bridge_tz.parse_server_datetime(bounds.get(side))
                converted[side] = bridge_tz.utc_to_local(moment, tz).isoformat() if moment else None
            ranges[gb] = converted
        return ranges

    # ------------------------------------------------------------------
    # Odoo 20 read_group adapter
    # ------------------------------------------------------------------
    def _orm_group_specs(self, model, group_by):
        """{group_by entry: Odoo's groupby spec}: a plain date / datetime is grouped by
        month (Odoo 19's read_group default); a 0.12 bucket "field:granularity" as is."""
        annotated = {}
        for gb in group_by:
            if ":" in gb:
                annotated[gb] = gb
                continue
            ftype = model._fields[gb].type
            annotated[gb] = "%s:month" % gb if ftype in ("date", "datetime") else gb
        return annotated

    def _orm_read_group_rows(self, model, domain, group_by, agg_specs, limit=None, order=None, offset=0):
        """Rows shaped like Odoo 19 read_group(..., lazy=False), from _read_group().

        Mirrors BaseModel.read_group and _read_group_format_result of Odoo 19
        for what the bridge allows: plain group_by fields (dates are grouped by
        month), "field:func" aggregates and an order on those names.

        0.12, as STYD's API-key path reads Odoo 20 (formatted_read_group): Odoo
        skips ``offset`` groups, orders by ``__count``, cuts the date buckets
        "field:granularity" (datetimes in the context's tz) and names them with
        its own formatter; min / max of a date come back as Odoo's server strings.
        """
        annotated = self._orm_group_specs(model, group_by)
        aggregates = {"__count": "__count"}
        for name, spec in zip(self._orm_agg_names(agg_specs), agg_specs):
            aggregates[name] = self._orm_report_total(model, spec)

        if order:
            terms = []
            for term in order.split(","):
                term = term.strip()
                if not term:
                    continue
                fname, _sep, direction = term.partition(" ")
                key = annotated.get(fname) or aggregates.get(fname) or fname
                terms.append(("%s %s" % (key, direction.strip())).strip())
            order_spec = ", ".join(terms)
        else:
            order_spec = ", ".join(annotated.values())

        rows = model._read_group(
            domain,
            list(annotated.values()),
            list(aggregates.values()),
            offset=offset or 0,
            limit=limit,
            order=order_spec or None,
        )

        locale = get_lang(model.env).code
        tz_name = model.env.context.get("tz")
        tzinfo = bridge_tz.get_tzinfo(tz_name) if tz_name else None
        # 0.12: Odoo's own label of each date bucket (formatted_read_group's formatter).
        bucket_labels = {}
        for index, gb in enumerate(annotated):
            if ":" in gb:
                formatter = model._web_read_group_groupby_formatter(gb, [row[index] for row in rows])
                bucket_labels[gb] = formatter
        out = []
        for row in rows:
            values = dict(zip(itertools.chain(annotated, aggregates), row))
            for name, spec in aggregates.items():
                values[name] = self._orm_group_aggregate_value(values[name])
            for gb in group_by:
                if gb in bucket_labels:
                    self._orm_set_bucket(model, values, gb, bucket_labels[gb], tzinfo)
                    continue
                field = model._fields[gb]
                value = values[gb]
                if isinstance(value, models.BaseModel):
                    values[gb] = (value.id, value.sudo().display_name) if value else False
                elif field.type in ("date", "datetime"):
                    if value and isinstance(value, (datetime.date, datetime.datetime)):
                        range_start = value
                        range_end = value + relativedelta(months=1)
                        if field.type == "datetime":
                            fmt = bridge_tz.SERVER_DATETIME_FORMAT
                            if tzinfo is not None:
                                range_start = bridge_tz.localize(range_start, tzinfo).astimezone(datetime.timezone.utc)
                                range_end = bridge_tz.localize(range_end, tzinfo).astimezone(datetime.timezone.utc)
                            label = babel.dates.format_datetime(
                                range_start, format="MMMM yyyy", tzinfo=tzinfo, locale=locale,
                            )
                        else:
                            fmt = "%Y-%m-%d"
                            label = babel.dates.format_date(value, format="MMMM yyyy", locale=locale)
                        values[gb] = label
                        values.setdefault("__range", {})[gb] = {
                            "from": range_start.strftime(fmt),
                            "to": range_end.strftime(fmt),
                        }
                    elif not value:
                        values.setdefault("__range", {})[gb] = False
            out.append(values)
        return out

    def _orm_report_total(self, model, spec):
        """0.14: the invoice analysis of Odoo 20 keeps each company's amounts in that
        company's own currency, and converts them in its own totals (sum_currency: the
        first company's currency). Until Odoo 19 its lines were converted already. A plain
        sum would add two currencies together: the report's own total is asked instead.
        Its average price is the report's own too, weighted by the quantities. One
        currency: the same sum as before."""
        fname, _sep, func = spec.partition(":")
        field = model._fields.get(fname)
        if model._name != "account.invoice.report" or not field \
                or getattr(field, "aggregator", None) != "%s_currency" % func:
            return spec
        if func == "sum" and len(model.env.companies.sudo().currency_id) < 2:
            return spec
        return "%s_currency" % spec

    def _orm_group_aggregate_value(self, value):
        """0.12: min / max of a date or datetime as Odoo's JSON gives them on an API key
        (server strings, UTC); any other aggregate value unchanged."""
        if isinstance(value, datetime.datetime):
            return value.strftime(bridge_tz.SERVER_DATETIME_FORMAT)
        if isinstance(value, datetime.date):
            return value.strftime("%Y-%m-%d")
        return value

    def _orm_set_bucket(self, model, values, spec, formatter, tzinfo):
        """0.12: one date bucket "field:granularity": the group's value is Odoo's label
        (formatted_read_group's [start, label] -> label, as STYD's API-key path keeps
        it); ``__range`` keeps the bucket's bounds for the opt-in ``tz`` ranges."""
        raw = values[spec]
        label, _domain = formatter(raw)
        if not raw or not isinstance(raw, (datetime.date, datetime.datetime)):
            values[spec] = label if label else False
            values.setdefault("__range", {})[spec] = False
            return
        start_text, label = label
        fname, _sep, granularity = spec.partition(":")
        end = raw + ORM_BUCKET_INTERVALS[granularity]
        if model._fields[fname].type == "datetime":
            if tzinfo is not None:
                end = bridge_tz.localize(end, tzinfo).astimezone(datetime.timezone.utc)
            end_text = end.strftime(bridge_tz.SERVER_DATETIME_FORMAT)
        else:
            end_text = end.strftime("%Y-%m-%d")
        values[spec] = label
        values.setdefault("__range", {})[spec] = {"from": start_text, "to": end_text}

    def _orm_groups_total(self, model, domain, group_by, page, limit, offset, cap=ORM_GROUPS_COUNTED_MAX):
        """0.12: how many groups exist (STYD's groups_total): a short page proves it,
        else Odoo's groups are counted, the keys only, up to ORM_GROUPS_COUNTED_MAX
        (beyond: "more than 10000")."""
        if len(page) < limit and (page or not offset):
            return offset + len(page)
        keys = model._read_group(domain, list(self._orm_group_specs(model, group_by).values()), [], limit=cap + 1)
        return len(keys) if len(keys) <= cap else "more than %d" % cap

    def _orm_run_read_group(self, model, domain, group_by, agg_specs, limit=None, order=None, offset=0):
        if ORM_USE_PRIVATE_READ_GROUP:
            return self._orm_read_group_rows(model, domain, group_by, agg_specs, limit=limit, order=order,
                                             offset=offset)
        return model.read_group(
            domain=domain,
            fields=agg_specs,
            groupby=group_by,
            lazy=False,
            offset=offset,
            limit=limit,
            orderby=order,
        )

    def _orm_list_models(self, member_rights=False, owner_uid=None, owner_rights=False, token_path=False,
                         installed=False):
        """The allow-listed models, as in 0.12. 0.13: with ``installed`` (true only), then
        every other installed model the bridge serves, each "allowed" when the reading
        user's own Odoo rights let them read it (never sudo)."""
        self = self._orm_mode(member_rights, owner_uid, owner_rights, token_path)  # this read's mode
        # 0.13.1: with ``installed``, HR models are listed like every installed model
        # ("allowed" as Odoo's own search answers), not in the 0.12 part.
        out = self._orm_list_listed_models(hr=installed is not True)
        if installed is True:
            out += self._orm_list_any_models()
        return out

    def _orm_list_listed_models(self, hr=True):
        out = []
        # HR models are listed only over the channel (as the member); the
        # token path never lists or reads them (0.12, without 'installed').
        names = self.MODEL_ALLOWLIST | ORM_HR_MODELS if hr and self._orm_hr_open() else self.MODEL_ALLOWLIST
        for model_name in sorted(names):
            if model_name not in self.env:
                continue
            try:
                model = self._orm_base(model_name)
            except StydOrmError:  # 0.12: no connector owner to read it as (only its label is used)
                model = self.env[model_name]
                allowed = False
            else:
                allowed = model_has_access(model, "read") if not model.env.su else True
            out.append({
                "model": model_name,
                "name": model_name,
                "label": model._description or model_name,
                "transient": bool(model._transient),
                "allowed": allowed,
            })
        return out

    def _orm_model_fields(self, model_name, member_rights=False, owner_uid=None, owner_rights=False,
                          token_path=False, rules=None):
        self = self._orm_mode(member_rights, owner_uid, owner_rights, token_path, rules)  # this read's mode
        self._orm_check_model(model_name)
        if self._orm_as_any(model_name):
            return self._orm_any_model_fields(model_name)
        model = self._orm_base(model_name)
        if self._orm_owner_rules(model_name):
            return self._orm_describe_as_odoo(model_name, model)
        self._orm_check_read_access(model)  # (0.12, without "rules": "owner_v1")
        meta = model.fields_get()
        hidden = self._orm_any_hidden(model_name, meta)
        out = []
        for fname in sorted(meta):
            info = meta[fname]
            ftype = info.get("type")
            entry = {
                "name": fname,
                "string": info.get("string"),
                "help": info.get("help") or None,
                "type": ftype,
                "relation": info.get("relation") or None,
                "relation_field": info.get("relation_field") or None,
                "required": bool(info.get("required")),
                "readonly": bool(info.get("readonly")),
                "store": bool(info.get("store")),
                "searchable": bool(info.get("searchable")),
                "groupable": bool(info.get("store")) and ftype in self.GROUPABLE_FIELD_TYPES and fname not in hidden,
                "selection": info.get("selection") if ftype == "selection" else None,
            }
            if fname in hidden:  # 0.14: listed and said, never silently missing
                entry["hidden"] = hidden[fname]
            out.append(entry)
        return out

    def _orm_search_read(self, model, domain=None, fields=None, limit=None, offset=None, order=None,
                         tz=None, tz_mode=None, lang=None, company_ids=None, member_rights=False, owner_uid=None,
                         owner_rights=False, token_path=False, rules=None, large_page=None):
        self = self._orm_mode(member_rights, owner_uid, owner_rights, token_path, rules)  # this read's mode
        self._orm_check_model(model)
        large = large_page is True  # 0.14: only when the request says so
        if self._orm_as_any(model):
            return self._orm_any_search_read(model, domain, fields, limit, offset, order, tz, tz_mode, lang,
                                             company_ids, large)
        self = self._orm_timesheet_rules(model, domain)
        base = self._orm_base(model)
        if not self._orm_owner_rules(model):  # owner_v1: Odoo's own search decides
            self._orm_check_read_access(base)
        meta = base.fields_get()

        owner_rules = self._orm_owner_rules(model)
        hidden = self._orm_any_hidden(model, meta)
        if owner_rules:  # 0.13 rules, this model's access mode (sudo or own rights) unchanged
            safe_fields = self._orm_any_fields(meta, fields, hidden, base._fields)
        else:
            safe_fields = self._orm_validate_fields(meta, fields, model=model, hidden=hidden)
        valid_domain = self._orm_validate_domain(meta, domain, model=model)
        if owner_rules:  # 0.13.1: a timesheet read as the asking Odoo user
            base, meta = self._orm_owner_timesheet_base(model, base, meta, valid_domain)
        valid_order = self._orm_validate_order(meta, order, model=model)
        resolved_limit = self._orm_resolve_limit(limit, large)
        resolved_offset = self._orm_resolve_offset(offset)
        resolved_tz = self._orm_resolve_tz(tz, tz_mode)
        resolved_lang = self._orm_resolve_lang(lang)
        valid_domain = self._orm_localize_domain(meta, valid_domain, resolved_tz)

        companies = self._orm_resolve_companies(company_ids)
        scoped = self._orm_scoped(base, companies, resolved_tz, resolved_lang)
        final_domain = self._orm_company_domain(base, companies) + self._orm_with_children(scoped, valid_domain)

        if owner_rules:
            def build(found):
                denied = dict(hidden)  # (what Odoo refuses on these records says nothing of the others)
                rows = self._orm_any_rows(found, meta, safe_fields, denied)
                return self._orm_localize_records(
                    meta, rows, [f for f in safe_fields if f not in denied], resolved_tz)

            found = scoped.search(final_domain, offset=resolved_offset, limit=resolved_limit, order=valid_order)
            records = self._orm_large_rows(found, build) if large else build(found)
        else:
            plain_fields = [f for f in safe_fields if f not in hidden]

            def finish(rows):
                rows = self._orm_localize_records(meta, rows, plain_fields, resolved_tz)
                self._orm_mark_hidden(scoped, meta, rows, safe_fields, dict(hidden))
                self._orm_hide_own_keys(model, rows, plain_fields)
                return rows

            if large:
                found = scoped.search(final_domain, offset=resolved_offset, limit=resolved_limit, order=valid_order)
                records = self._orm_large_rows(found, lambda part: finish(part.read(plain_fields or ["id"])))
            else:
                records = finish(scoped.search_read(
                    domain=final_domain,
                    fields=plain_fields or ["id"],  # (none left: never "every field")
                    offset=resolved_offset,
                    limit=resolved_limit,
                    order=valid_order,
                ))
        if scoped.env.su and model == "account.account" and "company_ids" in safe_fields:
            for record in records:  # (sudo: the read's companies only, by id or as {"count", "records"})
                value = record["company_ids"]
                if isinstance(value, dict):
                    kept = [pair for pair in value.get("records", []) if pair[0] in companies.ids]
                    record["company_ids"] = {"count": len(kept), "records": kept}
                else:
                    record["company_ids"] = [c for c in value if c in companies.ids]
        total = scoped.search_count(final_domain)
        result = {
            "records": records,
            "returned_count": len(records),
            "count": total,
            "limit": resolved_limit,
            "offset": resolved_offset,
            "truncated": (resolved_offset + len(records)) < total,
        }
        if resolved_tz:
            result["tz"] = resolved_tz
            result["datetime_format"] = ORM_TZ_DATETIME_FORMAT
        return result

    def _orm_read_group(self, model, domain=None, group_by=None, aggregates=None, limit=None, order=None,
                        tz=None, tz_mode=None, lang=None, company_ids=None, member_rights=False, owner_uid=None,
                        offset=None, context_tz=None, owner_rights=False, token_path=False, rules=None,
                        large_page=None):
        self = self._orm_mode(member_rights, owner_uid, owner_rights, token_path, rules)  # this read's mode
        self._orm_check_model(model)
        large = large_page is True  # 0.14: only when the request says so
        counted = ORM_LARGE_GROUPS_COUNTED_MAX if large else ORM_GROUPS_COUNTED_MAX
        if self._orm_as_any(model):
            return self._orm_any_read_group(model, domain, group_by, aggregates, limit, order, tz, tz_mode, lang,
                                            company_ids, offset, context_tz, large, counted)
        self = self._orm_timesheet_rules(model, domain)
        base = self._orm_base(model)
        if not self._orm_owner_rules(model):  # owner_v1: Odoo's own read_group decides
            self._orm_check_read_access(base)
        meta = base.fields_get()

        valid_group_by = self._orm_validate_group_by(meta, group_by, model=model)
        agg_specs, agg_names = self._orm_validate_aggregates(meta, aggregates, model=model)
        self._orm_check_count_distinct_grouped(valid_group_by, agg_specs)
        valid_domain = self._orm_validate_domain(meta, domain, model=model)
        if self._orm_owner_rules(model):  # 0.13.1: a timesheet read as the asking Odoo user
            base, meta = self._orm_owner_timesheet_base(model, base, meta, valid_domain)
        resolved_limit = self._orm_resolve_limit(limit, large)
        valid_order = self._orm_validate_group_order(order, valid_group_by, agg_names)
        resolved_offset = self._orm_resolve_group_offset(offset, large)
        resolved_context_tz = self._orm_resolve_context_tz(context_tz, tz, tz_mode)
        resolved_tz = self._orm_resolve_tz(tz, tz_mode)
        resolved_lang = self._orm_resolve_lang(lang)
        valid_domain = self._orm_localize_domain(meta, valid_domain, resolved_tz)

        companies = self._orm_resolve_companies(company_ids)
        # (context_tz: Odoo's context tz only; the domain is left as sent.)
        scoped = self._orm_scoped(base, companies, resolved_tz or resolved_context_tz, resolved_lang)
        final_domain = self._orm_company_domain(base, companies) + self._orm_with_children(scoped, valid_domain)

        raw_groups = self._orm_run_read_group(
            scoped,
            final_domain,
            valid_group_by,
            agg_specs,
            limit=resolved_limit,
            order=valid_order,
            offset=resolved_offset,
        )

        groups = []
        for raw in raw_groups:
            clean = {gb: raw.get(gb) for gb in valid_group_by}
            for name in agg_names:
                clean[name] = raw.get(name)
            clean["count"] = raw.get("__count")
            if resolved_tz:
                clean["ranges"] = self._orm_group_ranges(meta, raw, valid_group_by, resolved_tz)
            groups.append(clean)
        self._orm_hide_key_groups(model, groups, valid_group_by)
        if not self._orm_owner_rules(model):
            # (0.14: a bank account is named by its last 4 here too.)
            self._orm_any_group_names(
                scoped, meta, [gb for gb in valid_group_by
                               if (meta.get(gb) or {}).get("relation") == anym.BANK_MODEL], groups)
        else:
            # 0.13 rules: groups named as the read's own env names them, bank accounts by their last 4.
            self._orm_any_group_names(scoped, meta, valid_group_by, groups)
        if large:
            self._orm_check_weight(len(groups), len(json.dumps(groups, default=_json_default)))

        result = {
            "groups": groups,
            "group_by": valid_group_by,
            "aggregates": agg_specs,
            "returned_count": len(groups),
            "limit": resolved_limit,
            "offset": resolved_offset,
        }
        if valid_group_by:
            result["groups_total"] = self._orm_groups_total(
                scoped, final_domain, valid_group_by, raw_groups, resolved_limit, resolved_offset, counted)
        if resolved_tz:
            result["tz"] = resolved_tz
        if resolved_context_tz:
            result["context_tz"] = resolved_context_tz
        return result
    # ------------------------------------------------------------------
    # 0.13: any installed model, read with the reader's own Odoo rights
    # (docs/ANY_INSTALLED_MODEL_0_13.md). The allow-listed models above never
    # come here: their answers are 0.12's, unchanged.
    # ------------------------------------------------------------------
    def _orm_any_base(self, model_name):
        """The model as the reading user (the member, or the reporting user): never sudo."""
        base = self._orm_base(model_name)
        if base.env.su:
            raise StydOrmError("model_not_allowed",
                               "This model is read with an Odoo user's own rights, never as the superuser.")
        return base

    def _orm_any_denied(self):
        return StydOrmError(anym.ODOO_ACCESS_DENIED, anym.ODOO_ACCESS_DENIED_DETAIL,
                            status=anym.ODOO_ACCESS_DENIED_STATUS)

    def _orm_any_hidden(self, model_name, meta):
        """{field: why it is hidden} for the fields of ``meta`` that are not read as is."""
        fields = self.env[model_name]._fields
        settings_groups = self._orm_settings_groups()  # once per read
        hidden = {}
        for fname in meta:
            field = fields.get(fname)
            kind = self._orm_hidden_kind(model_name, field, settings_groups) if field is not None \
                else anym.HIDDEN_SECRET
            if kind:
                hidden[fname] = kind
        return hidden

    def _orm_any_fields(self, meta, fields, hidden=None, model_fields=None):
        """The fields a read returns: the named ones, of any type; none named: every
        field of the 0.12 returnable types (one2many, many2many and files only when named).
        0.13.1: a named field of the model that the reading user may not see (its field
        groups) is returned as Odoo's refusal for that field (``hidden``), never an error."""
        if not fields:
            return [f for f, info in meta.items() if info.get("type") in self.RETURNABLE_FIELD_TYPES]
        if not isinstance(fields, list):
            raise StydOrmError("field_not_allowed", "fields must be a list of field names.")
        out = []
        for fname in fields:
            if not isinstance(fname, str) or "." in fname:
                raise StydOrmError("field_not_allowed", "Invalid field name.")
            if fname not in meta:
                if hidden is None or not model_fields or fname not in model_fields:
                    raise StydOrmError("field_not_allowed", "Field not allowed: %s." % _short(fname))
                hidden[fname] = anym.HIDDEN_DENIED
            if fname not in out:
                out.append(fname)
        return out

    def _orm_any_company_domain(self, base, companies):
        if self._orm_odoo_decides_companies(base, companies):
            return []
        # (A leave has only its employee's company on Odoo 15 and 16.)
        for name in ("company_id", "employee_company_id"):
            field = base._fields.get(name)
            if field is not None and field.type == "many2one" and field.comodel_name == "res.company" and field.store:
                return ["|", (name, "=", False), (name, "in", companies.ids)]
        return []

    def _orm_any_names(self, env, relation, ids):
        """{id: name} of the ``relation`` records the env's user may read, read with that
        user's rights (Odoo itself names relations as the superuser). A record the user
        may not read is left out (its id comes back with no name). A bank account is
        named by its last 4 characters."""
        out = {}
        if not ids or relation not in env or anym.never_read_model(relation):
            return out
        Model = env[relation]
        may_show_key = self._orm_may_show_key(relation)
        try:
            # (0.13.1: Odoo's own search, not the access rights alone: an employee's
            #  public card names the employee for every user, as in Odoo.)
            with env.cr.savepoint():
                records = odoo_searched(Model, ids)
        except (AccessError, MissingError):
            return out

        def name_of(rec):
            if relation == anym.BANK_MODEL:
                return anym.last4(anym.bank_number(rec))
            name = rec.display_name
            return HIDDEN_TEXT if may_show_key and self._orm_hides_name(relation, name) else name

        try:
            for rec in records:
                out[rec.id] = name_of(rec)
        except (AccessError, MissingError):
            out = {}
            forget_half_read(records)
            for rec in records:
                try:
                    out[rec.id] = name_of(rec.with_prefetch([rec.id]))
                except (AccessError, MissingError):
                    forget_half_read(records)
        return out

    def _orm_any_rows(self, records, meta, out_fields, hidden):
        """The records as search_read gives them (id first), with: relations named with the
        reader's rights, one2many / many2many as {"count", "records": [[id, name]...]},
        files as a marker with their size, bank numbers as their last 4, and every other
        hidden field as a marker (never read)."""
        read_fields = [f for f in out_fields if f not in hidden or hidden[f] in anym.HIDDEN_READ]
        # Odoo 20 reads a file as its whole content (no bin_size): files are left out of
        # the read and only their size is asked, record by record.
        file_fields = [f for f in read_fields if hidden.get(f) == anym.HIDDEN_FILE]
        plain_fields = [f for f in read_fields if f not in file_fields]
        rows = self._orm_any_read(records, plain_fields, hidden)
        sizes = {}
        refused = set()
        for fname in file_fields if records else ():
            for rec in records:
                try:  # (alone when Odoo refuses it: only the refused records are marked)
                    try:
                        value = rec[fname]
                    except AccessError:
                        forget_half_read(records)
                        value = rec.with_prefetch([rec.id])[fname]
                    sizes[(rec.id, fname)] = human_size(value.size) if value else False
                except AccessError:  # 0.13.1: Odoo's refusal for that field only
                    forget_half_read(records)
                    refused.add((rec.id, fname))
            if all((rec.id, fname) in refused for rec in records):
                hidden[fname] = anym.HIDDEN_DENIED
        wanted = {}
        for fname in read_fields:
            info = meta[fname]
            ftype, relation = info.get("type"), info.get("relation")
            if fname in hidden or ftype not in ("many2one", "one2many", "many2many") or not relation:
                continue
            ids = wanted.setdefault(relation, set())
            for row in rows:
                value = row.get(fname)
                if isinstance(value, dict):  # (Odoo's refusal, on this record)
                    continue
                if ftype == "many2one":
                    if value:
                        ids.add(value)
                else:
                    ids.update((value or [])[:anym.X2MANY_MAX])
        names = {rel: self._orm_any_names(records.env, rel, ids) for rel, ids in wanted.items()}
        bank_names = self._orm_any_names(records.env, anym.BANK_MODEL, records.ids) \
            if hidden.get("display_name") == anym.HIDDEN_LAST4 and "display_name" in read_fields else {}
        out = []
        for row in rows:
            record = {"id": row["id"]}
            for fname in out_fields:
                info = meta.get(fname) or {}
                kind = hidden.get(fname)
                value = row.get(fname)
                if kind == anym.HIDDEN_LAST4:
                    record[fname] = bank_names.get(row["id"]) if fname == "display_name" else anym.last4(value)
                elif (row["id"], fname) in refused:
                    record[fname] = anym.marker(anym.HIDDEN_DENIED)
                elif kind == anym.HIDDEN_FILE:
                    size = sizes.get((row["id"], fname))
                    record[fname] = anym.marker(anym.HIDDEN_FILE, size=anym.file_size(size)) if size else False
                elif kind:
                    record[fname] = anym.marker(kind)
                elif info.get("relation") and isinstance(value, dict):  # (Odoo's refusal, on this record)
                    record[fname] = value
                elif info.get("type") == "many2one" and info.get("relation"):
                    record[fname] = [value, names[info["relation"]].get(value)] if value else False
                elif info.get("type") in ("one2many", "many2many") and info.get("relation"):
                    ids = value or []
                    rel_names = names[info["relation"]]
                    record[fname] = {"count": len(ids),
                                     "records": [[i, rel_names.get(i)] for i in ids[:anym.X2MANY_MAX]]}
                else:
                    record[fname] = value
            out.append(record)
        self._orm_hide_own_keys(records._name, out, [f for f in out_fields if f not in hidden])
        return out

    def _orm_mark_hidden(self, scoped, meta, rows, out_fields, hidden):
        """0.14, a read without "rules": the hidden fields it named, put in its rows as in any
        other read (a marker, the last 4 of a bank number, a file's size), and the bank
        accounts it links to named by their last 4. Never the value."""
        ids = [row["id"] for row in rows]
        masked = [f for f in out_fields if f in hidden]
        if ids and masked:
            marked = {r["id"]: r for r in self._orm_any_rows(scoped.browse(ids), meta, masked, hidden)}
            for row in rows:
                for fname in masked:
                    row[fname] = marked.get(row["id"], {}).get(fname, anym.marker(hidden[fname]))
        for fname in out_fields:
            if fname in hidden or meta[fname].get("type") != "many2one" \
                    or meta[fname].get("relation") != anym.BANK_MODEL:
                continue
            names = self._orm_any_names(scoped.env, anym.BANK_MODEL, {r[fname][0] for r in rows if r.get(fname)})
            for row in rows:
                if row.get(fname):
                    row[fname] = (row[fname][0], names.get(row[fname][0]))

    def _orm_any_read(self, reader, read_fields, hidden):
        """``reader.read(read_fields)``. 0.13.1: when Odoo refuses a field (AccessError), the
        other fields are still read and the refused one comes back as Odoo's refusal, on the
        records Odoo refuses only (0.14). A refusal of the records themselves still fails the read.
        (ValueError: a field Odoo can only work out for one record at a time, "Expected
        singleton", as a leave's has_stress_day on 16: read apart too.)"""
        if not reader:
            return []
        try:
            return reader.read(read_fields or ["id"], load=None)
        except (AccessError, ValueError):
            if not read_fields:
                raise
        forget_half_read(reader)
        rows = reader.read(["id"], load=None)
        by_id = {row["id"]: row for row in rows}
        for fname in read_fields:
            try:
                values = reader.read([fname], load=None)
            except (AccessError, ValueError):
                forget_half_read(reader)
                values = self._orm_any_read_apart(reader, fname, hidden)
            for value in values:
                by_id[value["id"]][fname] = value.get(fname)
        return rows

    def _orm_any_read_apart(self, reader, fname, hidden):
        """0.14: a field Odoo refuses for these records together, read apart: the refused records
        get Odoo's refusal, the others their value (the hours of a leave on 15, whose
        working hours may be another company's). By halves: one refused record in 200 costs
        some 16 small reads. All refused, or a field refused whatever the record: ``hidden``."""
        try:
            reader.browse().read([fname], load=None)
        except AccessError:
            hidden[fname] = anym.HIDDEN_DENIED
            return []
        values, refused, parts = [], 0, [reader.ids]
        while parts:
            ids = parts.pop()
            try:
                values += reader.browse(ids).read([fname], load=None)
            except (AccessError, ValueError) as exc:
                forget_half_read(reader)
                if len(ids) > 1:
                    half = len(ids) // 2
                    parts += [ids[half:], ids[:half]]
                elif isinstance(exc, ValueError):
                    raise
                else:
                    refused += 1
                    values.append({"id": ids[0], fname: anym.marker(anym.HIDDEN_DENIED)})
        if refused == len(reader):
            hidden[fname] = anym.HIDDEN_DENIED
        return values

    def _orm_any_search_read(self, model, domain, fields, limit, offset, order, tz, tz_mode, lang, company_ids,
                             large=False):
        base = self._orm_any_base(model)
        try:
            # (0.13.1: no access check of ours first: Odoo's own search and read decide, with
            #  its own fallbacks, e.g. an employee's public card on hr.employee for every user.)
            meta = self._orm_with_public_card(base, base.fields_get())
            hidden = self._orm_any_hidden(model, meta)
            out_fields = self._orm_any_fields(meta, fields, hidden, base._fields)
            valid_domain = self._orm_validate_domain(meta, domain, model=model)
            valid_order = self._orm_validate_order(meta, order, model=model)
            resolved_limit = self._orm_resolve_limit(limit, large)
            resolved_offset = self._orm_resolve_offset(offset)
            resolved_tz = self._orm_resolve_tz(tz, tz_mode)
            resolved_lang = self._orm_resolve_lang(lang)
            valid_domain = self._orm_localize_domain(meta, valid_domain, resolved_tz)
            companies = self._orm_resolve_companies(company_ids)
            scoped = self._orm_scoped(base, companies, resolved_tz, resolved_lang)
            final_domain = self._orm_any_company_domain(base, companies) \
                + self._orm_with_children(scoped, valid_domain)

            def build(found):
                denied = dict(hidden)  # (what Odoo refuses on these records says nothing of the others)
                part = self._orm_any_rows(found, meta, out_fields, denied)
                return self._orm_localize_records(
                    meta, part, [f for f in out_fields if f not in denied], resolved_tz)

            records = scoped.search(final_domain, offset=resolved_offset, limit=resolved_limit, order=valid_order)
            rows = self._orm_large_rows(records, build) if large else build(records)
            total = scoped.search_count(final_domain)
        except AccessError:
            raise self._orm_any_denied()
        result = {
            "records": rows,
            "returned_count": len(rows),
            "count": total,
            "limit": resolved_limit,
            "offset": resolved_offset,
            "truncated": (resolved_offset + len(rows)) < total,
        }
        if resolved_tz:
            result["tz"] = resolved_tz
            result["datetime_format"] = ORM_TZ_DATETIME_FORMAT
        return result

    def _orm_any_group_names(self, scoped, meta, group_by, groups):
        """Each many2one group named with the reader's rights (Odoo names groups as the superuser)."""
        for gb in group_by:
            info = meta.get(gb) or {}
            if ":" in gb or info.get("type") != "many2one" or not info.get("relation"):
                continue
            ids = {g[gb][0] for g in groups if isinstance(g.get(gb), (list, tuple)) and g[gb]}
            names = self._orm_any_names(scoped.env, info["relation"], ids)
            for g in groups:
                value = g.get(gb)
                if isinstance(value, (list, tuple)) and value:
                    g[gb] = [value[0], names.get(value[0])]

    def _orm_any_read_group(self, model, domain, group_by, aggregates, limit, order, tz, tz_mode, lang,
                            company_ids, offset, context_tz, large=False, counted=ORM_GROUPS_COUNTED_MAX):
        base = self._orm_any_base(model)
        try:
            # (0.13.1: no access check of ours first: Odoo's own read_group decides.)
            meta = base.fields_get()
            valid_group_by = self._orm_validate_group_by(meta, group_by, model=model)
            agg_specs, agg_names = self._orm_validate_aggregates(meta, aggregates, model=model)
            self._orm_check_count_distinct_grouped(valid_group_by, agg_specs)
            valid_domain = self._orm_validate_domain(meta, domain, model=model)
            resolved_limit = self._orm_resolve_limit(limit, large)
            valid_order = self._orm_validate_group_order(order, valid_group_by, agg_names)
            resolved_offset = self._orm_resolve_group_offset(offset, large)
            resolved_context_tz = self._orm_resolve_context_tz(context_tz, tz, tz_mode)
            resolved_tz = self._orm_resolve_tz(tz, tz_mode)
            resolved_lang = self._orm_resolve_lang(lang)
            valid_domain = self._orm_localize_domain(meta, valid_domain, resolved_tz)
            companies = self._orm_resolve_companies(company_ids)
            scoped = self._orm_scoped(base, companies, resolved_tz or resolved_context_tz, resolved_lang)
            final_domain = self._orm_any_company_domain(base, companies) \
                + self._orm_with_children(scoped, valid_domain)
            raw_groups = self._orm_run_read_group(scoped, final_domain, valid_group_by, agg_specs,
                                                  limit=resolved_limit, order=valid_order, offset=resolved_offset)
            groups = []
            for raw in raw_groups:
                clean = {gb: raw.get(gb) for gb in valid_group_by}
                for name in agg_names:
                    clean[name] = raw.get(name)
                clean["count"] = raw.get("__count")
                if resolved_tz:
                    clean["ranges"] = self._orm_group_ranges(meta, raw, valid_group_by, resolved_tz)
                groups.append(clean)
            self._orm_hide_key_groups(model, groups, valid_group_by)
            self._orm_any_group_names(scoped, meta, valid_group_by, groups)
            if large:
                self._orm_check_weight(len(groups), len(json.dumps(groups, default=_json_default)))
            result = {
                "groups": groups,
                "group_by": valid_group_by,
                "aggregates": agg_specs,
                "returned_count": len(groups),
                "limit": resolved_limit,
                "offset": resolved_offset,
            }
            if valid_group_by:
                result["groups_total"] = self._orm_groups_total(
                    scoped, final_domain, valid_group_by, raw_groups, resolved_limit, resolved_offset, counted)
        except AccessError:
            raise self._orm_any_denied()
        if resolved_tz:
            result["tz"] = resolved_tz
        if resolved_context_tz:
            result["context_tz"] = resolved_context_tz
        return result

    def _orm_any_model_fields(self, model_name):
        return self._orm_describe_as_odoo(model_name, self._orm_any_base(model_name))

    def _orm_describe_as_odoo(self, model_name, base):
        """/fields, 0.13.1: as Odoo decides for the reading user. The model is readable when
        Odoo's own search as that user does not refuse it (else odoo_access_denied, 403).
        Every field is listed: the ones Odoo's fields_get gives that user, and the others
        (field groups) plus any Odoo refuses at read, with {"hidden": "odoo_access_denied"}."""
        try:
            if not odoo_can_search(base):
                raise self._orm_any_denied()
            meta = self._orm_with_public_card(base, base.fields_get())
        except AccessError:
            raise self._orm_any_denied()
        denied = {fname for fname in base._fields if fname not in meta}
        meta = dict(meta)
        for fname in denied:
            meta[fname] = self._orm_field_description(base._fields[fname])
        denied |= self._orm_fields_refused_at_read(model_name, base, meta, denied)
        return self._orm_describe_fields(model_name, meta, denied)

    def _orm_with_public_card(self, base, meta):
        """0.14: without HR rights Odoo reads an employee from the public card, so also the fields
        it shows there and keeps for HR on hr.employee itself (first_contract_date on 15 and 16)."""
        if base._name != "hr.employee" or "hr.employee.public" not in base.env or model_has_access(base, "read"):
            return meta
        public = base.env["hr.employee.public"].fields_get()
        return dict({f: info for f, info in public.items() if f in base._fields}, **meta)

    @staticmethod
    def _orm_field_description(field):
        """A field the user's fields_get leaves out (its groups): its name, label and type
        only, from the field's definition (never its values, never as the superuser)."""
        return {
            "string": field.string,
            "help": None,
            "type": field.type,
            "relation": getattr(field, "comodel_name", None) or None,
            "relation_field": getattr(field, "inverse_name", None) or None,
            "required": bool(field.required),
            "readonly": bool(field.readonly),
            "store": bool(field.store),
            "searchable": bool(field.store or field.search),
        }

    def _orm_fields_refused_at_read(self, model_name, base, meta, denied):
        """The fields Odoo refuses when one record the user can see is read (e.g.
        hr.employee's private fields, for a user who sees only the public card). Only
        Odoo's refusal (AccessError) counts; nothing read here is returned."""
        hidden = self._orm_any_hidden(model_name, meta)
        names = [f for f in meta if f not in denied and f != "id"
                 and (f not in hidden or hidden[f] in anym.HIDDEN_READ)]
        refused = set()
        try:
            with base.env.cr.savepoint():
                record = base.with_context(active_test=False).search([], limit=1)
                if not record or not names:
                    return refused
                try:
                    record.with_context(bin_size=True).read(names, load=None)
                    return refused
                except AccessError:
                    pass
        except Exception:  # Odoo could not even give one record: nothing more to learn
            return refused
        for fname in names:
            try:
                with base.env.cr.savepoint():
                    record.with_context(bin_size=True).read([fname], load=None)
            except AccessError:
                refused.add(fname)
            except Exception:  # not a refusal (e.g. a compute that fails): listed as is
                continue
        return refused

    def _orm_describe_fields(self, model_name, meta, denied=()):
        """/fields with the 0.13 rules: every field, a hidden one with its "hidden" kind
        (a secret kind first; else Odoo's refusal for the fields in ``denied``)."""
        hidden = self._orm_any_hidden(model_name, meta)
        for fname in denied:
            hidden.setdefault(fname, anym.HIDDEN_DENIED)
        out = []
        for fname in sorted(meta):
            info = meta[fname]
            ftype = info.get("type")
            entry = {
                "name": fname,
                "string": info.get("string"),
                "help": info.get("help") or None,
                "type": ftype,
                "relation": info.get("relation") or None,
                "relation_field": info.get("relation_field") or None,
                "required": bool(info.get("required")),
                "readonly": bool(info.get("readonly")),
                "store": bool(info.get("store")),
                "searchable": bool(info.get("searchable")),
                "groupable": bool(info.get("store")) and ftype in self.GROUPABLE_FIELD_TYPES and fname not in hidden,
                "selection": info.get("selection") if ftype == "selection" else None,
            }
            if fname in hidden:
                entry["hidden"] = hidden[fname]
            out.append(entry)
        return out

    def _orm_list_any_models(self):
        out = []
        for model_name in sorted(self.env.registry):
            if not (orm_is_any_model(model_name) or model_name in ORM_HR_MODELS) \
                    or self._orm_any_refusal(model_name):
                continue
            try:
                model = self._orm_any_base(model_name)
            except StydOrmError:  # no reporting user to read it as
                model, allowed = self.env[model_name], False
            else:
                allowed = odoo_lists_as_readable(model)  # 0.13.1: as Odoo's own search answers
            out.append({
                "model": model_name,
                "name": model_name,
                "label": model._description or model_name,
                "transient": False,
                "allowed": allowed,
            })
        return out
