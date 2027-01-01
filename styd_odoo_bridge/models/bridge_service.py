import hashlib
import logging
import re
from datetime import datetime, timezone

from odoo import models, release

from .. import upgrade_guard
from . import bridge_currency_table, bridge_tz
from .bridge_orm import ORM_READ_CAPABILITIES, odoo_lists_as_readable

_logger = logging.getLogger(__name__)


class DirectoryPageError(ValueError):
    """A ``cursor`` or ``limit`` the user directory cannot use (answered 400)."""

    def __init__(self, code, message):
        super().__init__(code)
        self.code = code
        self.message = message


# 0.12: how the HTTP token path reads business data (docs/TOKEN_READ_MODES_0_12.md).
# Absent: "sudo", as before. Any other unknown value reads as the reporting user
# (never wider than what an administrator chose).
ICP_TOKEN_READ_MODE = "styd_odoo_bridge.token_read_mode"
TOKEN_READ_MODES = ("sudo", "reporting_user", "per_member")
TOKEN_READ_MODE_DEFAULT = "sudo"
READ_MODE_SAID_FEATURE = "read_mode_said_v1"
# A new install starts here (post_init_hook); an upgrade keeps what it had (absent: sudo).
TOKEN_READ_MODE_NEW_INSTALL = "reporting_user"
ICP_REPORTING_USER = "styd_odoo_bridge.connector_owner_user_id"
# Advertised in /health (HTTP route only): the token path can read as the reporting
# user (reporting_user) and as a signed member (per_member).
TOKEN_READ_FEATURES = ("token_owner_rights_v1", "token_member_rights_v1")
ICP_RESTRICT_GROUP = "styd_odoo_bridge.channel_restrict_to_group"
MEMBER_GROUP_XMLID = "styd_odoo_bridge.group_styd_member"

DIRECTORY_CURSOR_RE = re.compile(r"^[0-9]{1,18}$")
DIRECTORY_LIMIT_RE = re.compile(r"^[0-9]{1,6}$")
LIKE_SPECIAL_RE = re.compile(r"([\\%_])")


class StydOdooBridgeService(models.AbstractModel):
    _name = "styd.odoo.bridge.service"
    _description = "Speak To Your Database Bridge Service"

    def _register_hook(self):
        """Every registry load: drop the column DEFAULTs an upgrade left behind
        when it stopped between its pre- and end- steps (upgrade_guard). A
        single read when there is nothing to do; never blocks the load."""
        res = super()._register_hook()
        bridge_currency_table.install(self.env.registry)
        try:
            with self.env.cr.savepoint():
                if upgrade_guard.load_record(self.env.cr) is not None:
                    upgrade_guard.drop_defaults(self.env.cr, leftover=True)
        except Exception:
            _logger.exception("STYD upgrade guard: could not drop the DEFAULTs left by an upgrade")
        return res

    BRIDGE_VERSION = "0.3.0"

    SNAPSHOT_MODELS = [
        "account.move",
        "account.payment",
        "sale.order",
        "purchase.order",
        "stock.picking",
        "stock.move",
        "res.partner",
        "product.product",
        "product.template",
    ]

    CAPABILITY_MODELS = [
        "res.partner",
        "product.product",
        "product.template",
        "sale.order",
        "purchase.order",
        "stock.picking",
        "stock.move",
        "account.move",
        "account.payment",
    ]

    NOISY_FIELD_NAMES = {
        "id",
        "display_name",
        "__last_update",
        "create_uid",
        "create_date",
        "write_uid",
        "write_date",
        "message_ids",
        "message_follower_ids",
        "message_partner_ids",
        "activity_ids",
        "activity_state",
        "activity_user_id",
        "activity_type_id",
        "activity_type_icon",
        "activity_date_deadline",
        "activity_summary",
        "message_needaction",
        "message_needaction_counter",
        "message_has_error",
        "message_has_error_counter",
        "message_attachment_count",
        "website_message_ids",
        "message_has_sms_error",
        "avatar_1920",
        "avatar_1024",
        "avatar_512",
        "avatar_256",
        "avatar_128",
        "image_1920",
        "image_1024",
        "image_512",
        "image_256",
        "image_128",
    }

    NOISY_FIELD_PREFIXES = (
        "message_",
        "activity_",
        "avatar_",
        "image_",
    )

    NOISY_FIELD_SUFFIXES = (
        "_count",
        "_ids",
    )

    ALLOWED_FIELD_TYPES = {
        "char",
        "text",
        "html",
        "integer",
        "float",
        "monetary",
        "boolean",
        "date",
        "datetime",
        "selection",
        "many2one",
    }

    MAX_SELECTION_VALUES = 50

    USER_DIRECTORY_LIMIT = 100
    INSTALLED_MODULE_LIMIT = 200
    AVAILABLE_MODEL_LIMIT = 300

    IMPORTANT_BUSINESS_MODULES = {
        "account",
        "account_payment",
        "contacts",
        "crm",
        "maintenance",
        "product",
        "project",
        "purchase",
        "purchase_stock",
        "sale",
        "sale_management",
        "sale_stock",
        "stock",
    }

    NOISY_FIELD_STARTSWITH = (
        "property_",
        "same_",
        "quick_",
        "can_",
        "has_",
    )

    NOISY_FIELD_CONTAINS = (
        "token",
        "hash",
        "sequence",
    )

    BUSINESS_COMPUTED_FIELD_ALLOWLIST = {
        ("res.partner", "company_type"),

        ("product.product", "type"),
        ("product.product", "tracking"),
        ("product.product", "purchase_method"),
        ("product.product", "cost_method"),
        ("product.product", "valuation"),
        ("product.product", "service_type"),
        ("product.product", "expense_policy"),
        ("product.product", "invoice_policy"),

        ("product.template", "service_tracking"),
        ("product.template", "tracking"),
        ("product.template", "purchase_method"),
        ("product.template", "cost_method"),
        ("product.template", "valuation"),
        ("product.template", "service_type"),
        ("product.template", "expense_policy"),
        ("product.template", "invoice_policy"),

        ("sale.order", "amount_untaxed"),
        ("sale.order", "amount_tax"),
        ("sale.order", "amount_total"),
        ("sale.order", "invoice_status"),
        ("sale.order", "delivery_status"),

        ("purchase.order", "amount_untaxed"),
        ("purchase.order", "amount_tax"),
        ("purchase.order", "amount_total"),
        ("purchase.order", "invoice_status"),
        ("purchase.order", "receipt_status"),

        ("stock.picking", "move_type"),
        ("stock.picking", "state"),
        ("stock.picking", "scheduled_date"),
        ("stock.picking", "date_done"),

        ("stock.move", "state"),
        ("stock.move", "quantity"),

        ("account.move", "amount_untaxed"),
        ("account.move", "amount_tax"),
        ("account.move", "amount_total"),
        ("account.move", "amount_residual"),
        ("account.move", "payment_state"),

        ("account.payment", "state"),
    }

    EXCLUDED_FIELD_NAMES = {
        "properties_base_definition_id",
        "main_user_id",
        "signup_type",
        "calendar_last_notif_ack",
        "pending_email_template_id",
        "invoice_pdf_report_id",
        "ubl_cii_xml_id",
        "status_in_payment",
        "move_sent_values",
        "invoice_edi_format_store",
        "invoice_source_email",
        "bank_partner_id",
        "journal_group_id",
        "purchase_vendor_bill_id",
        "invoice_vendor_bill_id",
        "statement_id",
        "statement_line_id",
        "tax_cash_basis_rec_id",
        "tax_cash_basis_origin_move_id",
        "payment_transaction_id",
        "source_payment_id",
        "paired_internal_transfer_payment_id",
        "warehouse_address_id",
        "products_availability_state",
        "search_date_category",
        "partner_country_id",
        "purchase_id",
        "sale_id",
        "product_category_id",
        "account_move_id",
        "purchase_line_id",
        "sale_line_id",
        "project_account_id",
        "lang",
        "tz",
    }

    CORE_CAPABILITY_MODULES = {
        "account",
        "account_payment",
        "contacts",
        "crm",
        "maintenance",
        "product",
        "project",
        "purchase",
        "purchase_stock",
        "sale",
        "sale_management",
        "sale_stock",
        "stock",
    }

    ALLOWED_MANY2ONE_RELATIONS = {
        "res.partner",
        "res.users",
        "res.company",
        "res.currency",
        "res.country",
        "res.country.state",
        "product.product",
        "product.template",
        "product.category",
        "product.pricelist",
        "sale.order",
        "purchase.order",
        "stock.picking",
        "stock.move",
        "stock.location",
        "stock.warehouse",
        "stock.picking.type",
        "account.move",
        "account.payment",
        "account.journal",
        "account.payment.term",
        "account.fiscal.position",
        "account.incoterms",
        "account.account",
        "account.payment.method.line",
        "res.partner.bank",
        "crm.team",
        "crm.lead",
        "project.project",
        "project.task",
        "uom.uom",
    }

    def _utc_now_iso(self):
        return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    def _get_icp(self):
        return self.env["ir.config_parameter"].sudo()

    def _icp_get(self, key, default=""):
        """Read a config parameter as a string (Odoo 20 replaced get_param with get_str)."""
        icp = self._get_icp()
        if hasattr(icp, "get_str"):
            return icp.get_str(key, default)
        return icp.get_param(key, default=default)

    def _icp_set(self, key, value):
        """Write a config parameter; False clears it."""
        icp = self._get_icp()
        if hasattr(icp, "set_str"):
            return icp.set_str(key, value)
        return icp.set_param(key, value)

    def _get_bridge_enabled(self):
        raw = self._icp_get("styd_odoo_bridge.enabled", "False")
        return str(raw).lower() in ("1", "true", "yes", "on")

    def _get_bridge_token(self):
        return self._icp_get("styd_odoo_bridge.token", "") or ""

    def _get_bridge_token_hash(self):
        return self._icp_get("styd_odoo_bridge.token_hash", "") or ""

    def _hash_token(self, token):
        """Return the hex SHA-256 of a bearer token (hash-at-rest).

        The token is high-entropy random, so a single SHA-256 is sufficient and
        is what the controller compares (constant-time) against the stored hash.
        Never logs or returns the raw token.
        """
        if not token:
            return ""
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def _token_is_configured(self):
        """True if a hashed token OR a legacy plaintext token is configured."""
        return bool(self._get_bridge_token_hash()) or bool(self._get_bridge_token())

    def _has_legacy_plaintext_token(self):
        """True if a legacy plaintext token is still stored (rotation advised)."""
        return bool(self._get_bridge_token())

    def _migrate_legacy_token_to_hash(self):
        """Move a legacy plaintext bridge token to hash-at-rest storage, in place.

        Called by the module's post-migrate script. Idempotent. Speak To Your
        Database keeps sending the same raw token and the controller compares
        its SHA-256 with the stored hash, so live connections keep working. If
        a hash is already stored it is the live credential (the controller
        prefers it), so the stale plaintext is only cleared. Returns True when
        something changed. Never logs or returns the token.
        """
        legacy = self._get_bridge_token()
        if not legacy:
            return False
        if not self._get_bridge_token_hash():
            self._icp_set("styd_odoo_bridge.token_hash", self._hash_token(legacy))
        self._icp_set("styd_odoo_bridge.token", False)
        return True

    def _get_token_read_mode(self):
        """The token path's read mode: "sudo", "reporting_user" or "per_member"."""
        return self._token_read_mode_of(self._icp_get(ICP_TOKEN_READ_MODE, ""))

    def _token_read_mode_of(self, raw):
        raw = (raw or "").strip()
        if not raw:
            return TOKEN_READ_MODE_DEFAULT
        return raw if raw in TOKEN_READ_MODES else "reporting_user"

    def _token_read_mode_in(self, cr):
        """0.14: the mode as ``cr``'s own transaction sees it, read from the table (never this
        process's parameter cache). Odoo's transactions keep one view of the database from
        their first query on: this is the mode in force for everything ``cr`` reads."""
        cr.execute("SELECT value FROM ir_config_parameter WHERE key = %s", (ICP_TOKEN_READ_MODE,))
        row = cr.fetchone()
        return self._token_read_mode_of(row[0] if row else "")

    def _reporting_user_missing(self):
        """True when the token path reads with Odoo's rights (reporting_user or
        per_member) and no reporting user is chosen yet: every token route but
        /health is then refused (reporting_user_missing)."""
        if self._get_token_read_mode() == "sudo":
            return False
        return not str(self._icp_get(ICP_REPORTING_USER, "") or "").strip()

    def _get_restrict_to_group(self):
        """Settings > "Only members of the STYD group" (channel, and token path since 0.12)."""
        return str(self._icp_get(ICP_RESTRICT_GROUP, "False") or "").strip().lower() in ("1", "true", "yes", "on")

    def _is_styd_member(self, user):
        from .bridge_channel_executor import user_groups
        group = self.env.ref(MEMBER_GROUP_XMLID, raise_if_not_found=False)
        return bool(group) and group in user_groups(user.sudo())

    def _is_odoo_admin(self, user):
        """In Settings' administrators group (base.group_system)."""
        from .bridge_channel_executor import user_groups
        group = self.env.ref("base.group_system", raise_if_not_found=False)
        return bool(group) and group in user_groups(user.sudo())

    def _get_connector_owner_user_id(self, owner_uid=None):
        # The outbound channel runs owner-only reads for the pairing's own owner
        # (the connector owner chosen at pairing), passed as an explicit argument.
        if owner_uid:
            try:
                return int(owner_uid)
            except Exception:
                return None
        raw = self._icp_get("styd_odoo_bridge.connector_owner_user_id", "")
        if not raw:
            return None
        try:
            return int(raw)
        except Exception:
            return None

    def _get_connector_owner(self, owner_uid=None):
        user_id = self._get_connector_owner_user_id(owner_uid)
        if not user_id:
            raise ValueError(
                "No reporting user is configured. "
                "Choose one in Settings > Speak To Your Database."
            )

        user = self.env["res.users"].sudo().browse(user_id)
        if not user.exists():
            raise ValueError(
                "The configured reporting user does not exist."
            )

        return user

    def _get_base_url(self):
        return self._icp_get("web.base.url", "") or None

    def _get_database_uuid(self):
        return self._icp_get("database.uuid", "") or None

    def _get_bridge_tz(self, owner_uid=None):
        """IANA time zone the bridge reports and applies with tz_mode="company".

        Odoo has no company time zone field, so this uses, in order: the
        connector owner's time zone, the time zone of the owner's company
        partner, the main company partner's time zone, then UTC.
        """
        candidates = []
        user_id = self._get_connector_owner_user_id(owner_uid)
        if user_id:
            user = self.env["res.users"].sudo().browse(user_id)
            if user.exists():
                candidates.append(user.tz)
                candidates.append(user.company_id.partner_id.tz)
        main_company = self.env["res.company"].sudo().search([], order="id", limit=1)
        candidates.append(main_company.partner_id.tz)
        for name in candidates:
            if name and bridge_tz.is_valid_tz(name):
                return name
        return "UTC"

    def _get_odoo_version(self):
        return getattr(release, "version", None)

    def _get_odoo_series(self):
        version = self._get_odoo_version()
        if not version:
            return None

        parts = str(version).split(".")
        if not parts:
            return None

        try:
            major = int(parts[0])
            return f"{major}.0"
        except Exception:
            return str(version)

    def _get_edition(self):
        module_count = self.env["ir.module.module"].sudo().search_count([
            ("name", "=", "web_enterprise"),
            ("state", "=", "installed"),
        ])
        return "enterprise" if module_count else "community"

    def _get_supported_features(self):
        # 0.12: then the read capabilities (ORM_READ_CAPABILITIES, a closed list; STYD
        # treats a name it does not know as absent, docs/CAPABILITIES_0_12.md).
        return [
            "security_snapshot_v1",
            "odoo_user_directory_v1",
            "odoo_capability_snapshot_v1",
            "tz_aware_v1",
            "odoo_user_directory_paging_v1",
        ] + list(ORM_READ_CAPABILITIES)

    def _get_module_version(self):
        """This add-on's own version, ``x.y.z`` from its manifest (the same value as
        the channel hello's ``module_version``). ``bridge_version`` is the version of
        the HTTP payloads and does not change with the add-on."""
        from .bridge_channel import module_version
        return module_version()

    def _get_group_xmlid_map(self, groups):
        xmlid_map = {}
        if not groups:
            return xmlid_map

        rows = self.env["ir.model.data"].sudo().search_read(
            [
                ("model", "=", "res.groups"),
                ("res_id", "in", groups.ids),
            ],
            ["module", "name", "res_id"],
        )

        for row in rows:
            module = row.get("module")
            name = row.get("name")
            res_id = row.get("res_id")
            if module and name and res_id:
                xmlid_map[res_id] = f"{module}.{name}"

        return xmlid_map

    def _get_user_groups(self, user):
        """All groups of a user, implied ones included.

        Odoo 15-18 keep them in res.users.groups_id. Odoo 19 renamed it to
        group_ids (explicit groups only) and added all_group_ids, which holds
        what groups_id used to hold.
        """
        for fname in ("all_group_ids", "groups_id"):
            if fname in user._fields:
                return user[fname]
        return None

    def _get_group_section_name(self, group):
        """Odoo 19 replaced res.groups.category_id with privilege_id."""
        for fname in ("privilege_id", "category_id"):
            if fname in group._fields:
                section = group[fname]
                return (section.name if section else "") or ""
        return ""

    def _build_group_payload(self, user):
        sudo_user = user.sudo()

        try:
            groups = self._get_user_groups(sudo_user)
            if groups is None:
                return []

            groups = groups.sorted(
                key=lambda g: (
                    self._get_group_section_name(g),
                    g.name or "",
                )
            )
        except Exception:
            return []

        xmlid_map = self._get_group_xmlid_map(groups)

        payload = []
        for group in groups:
            payload.append({
                "id": group.id,
                "xml_id": xmlid_map.get(group.id),
                "name": group.name,
            })
        return payload

    def _user_has_any_group(self, user, xml_ids):
        for xml_id in xml_ids:
            try:
                if user.with_user(user).has_group(xml_id):
                    return True
            except Exception:
                try:
                    group = self.env.ref(xml_id, raise_if_not_found=False)
                    groups = self._get_user_groups(user.sudo())
                    if group and groups is not None and group in groups:
                        return True
                except Exception:
                    continue
        return False

    def _build_company_scope_payload(self, user):
        companies = user.sudo().company_ids.sorted(key=lambda c: c.id)

        default_company = user.sudo().company_id
        active_company = default_company

        return {
            "allowed_company_ids": companies.ids,
            "default_company_id": default_company.id if default_company else None,
            "active_company_id": active_company.id if active_company else None,
            "companies": [
                {
                    "id": company.id,
                    "name": company.name,
                }
                for company in companies
            ],
        }

    def _model_has_access(self, model, operation):
        # Odoo 20 removed check_access_rights(); has_access() exists since 18.0
        # and is equivalent on an empty recordset (model-level ACL only).
        if hasattr(model, "has_access"):
            return bool(model.has_access(operation))
        return bool(model.check_access_rights(operation, raise_exception=False))

    def _check_model_access(self, user, model_name):
        model = self.env[model_name].with_user(user)

        return {
            "model": model_name,
            "read": odoo_lists_as_readable(model),  # 0.13.1: as Odoo's own search answers
            "write": self._model_has_access(model, "write"),
            "create": self._model_has_access(model, "create"),
            "unlink": self._model_has_access(model, "unlink"),
        }

    def _build_model_access_payload(self, user):
        payload = []
        for model_name in self.SNAPSHOT_MODELS:
            try:
                payload.append(self._check_model_access(user, model_name))
            except Exception:
                payload.append({
                    "model": model_name,
                    "read": False,
                    "write": False,
                    "create": False,
                    "unlink": False,
                })
        return payload

    def _has_any_read_access(self, model_access, model_names):
        wanted = set(model_names)
        for row in model_access:
            if row.get("model") in wanted and row.get("read"):
                return True
        return False

    def _build_security_flags(self, company_scope, model_access):
        return {
            "has_multi_company": len(company_scope.get("allowed_company_ids", [])) > 1,
            "has_accounting_access": self._has_any_read_access(
                model_access,
                ["account.move", "account.payment"],
            ),
            "has_sales_access": self._has_any_read_access(
                model_access,
                ["sale.order"],
            ),
            "has_inventory_access": self._has_any_read_access(
                model_access,
                ["stock.picking", "stock.move"],
            ),
        }

    def _build_connector_owner_payload(self, user):
        partner = user.sudo().partner_id
        email = user.sudo().email or (partner.email if partner else None)

        return {
            "odoo_user_id": user.id,
            "login": user.sudo().login or None,
            "name": user.sudo().name or None,
            "email": email or None,
            "is_active": bool(user.sudo().active),
        }

    def _model_exists(self, model_name):
        try:
            return model_name in self.env
        except Exception:
            return False

    def _safe_fields_get(self, model_name):
        if not self._model_exists(model_name):
            return {}

        try:
            return self.env[model_name].sudo().fields_get()
        except Exception:
            return {}

    def _build_installed_modules_payload(self):
        modules = self.env["ir.module.module"].sudo().search(
            [
                ("state", "=", "installed"),
                ("name", "in", list(self.CORE_CAPABILITY_MODULES)),
            ],
            order="name asc",
        )

        payload = []
        for module in modules:
            payload.append({
                "name": module.name,
                "display_name": module.shortdesc or module.name,
                "latest_version": module.latest_version or None,
                "application": bool(module.application),
            })

        return payload

    def _is_allowed_capability_model(self, model_name):
        return model_name in self.CAPABILITY_MODELS and self._model_exists(model_name)

    def _is_useful_field(self, model_name, field_name, info, field_obj):
        if not field_name:
            return False

        if field_name in self.NOISY_FIELD_NAMES:
            return False

        if field_name in self.EXCLUDED_FIELD_NAMES:
            return False

        for prefix in self.NOISY_FIELD_PREFIXES:
            if field_name.startswith(prefix):
                return False

        for prefix in self.NOISY_FIELD_STARTSWITH:
            if field_name.startswith(prefix):
                return False

        for token in self.NOISY_FIELD_CONTAINS:
            if token in field_name:
                return False

        for suffix in self.NOISY_FIELD_SUFFIXES:
            if field_name.endswith(suffix) and info.get("type") in ("one2many", "many2many"):
                return False

        field_type = info.get("type")
        if field_type not in self.ALLOWED_FIELD_TYPES:
            return False

        relation = info.get("relation") or None
        is_stored = bool(getattr(field_obj, "store", False))
        is_computed = bool(getattr(field_obj, "compute", False))
        is_company_dependent = bool(getattr(field_obj, "company_dependent", False))
        is_readonly = bool(info.get("readonly"))

        if is_company_dependent:
            return True

        if field_type == "many2one":
            if relation and relation not in self.ALLOWED_MANY2ONE_RELATIONS:
                return False

            if not is_stored and not is_company_dependent and not is_computed:
                return False

            if is_computed and (model_name, field_name) not in self.BUSINESS_COMPUTED_FIELD_ALLOWLIST:
                return False

            if field_name.endswith("_id") or field_name in (
                "partner_id",
                "company_id",
                "user_id",
                "team_id",
                "journal_id",
                "currency_id",
                "product_id",
                "product_tmpl_id",
                "categ_id",
                "location_id",
                "location_dest_id",
                "warehouse_id",
                "project_id",
            ):
                return True

            return False

        if field_type == "selection":
            if is_computed and (model_name, field_name) not in self.BUSINESS_COMPUTED_FIELD_ALLOWLIST:
                return False
            return True

        if is_computed:
            return (model_name, field_name) in self.BUSINESS_COMPUTED_FIELD_ALLOWLIST

        if is_readonly and not is_stored:
            return False

        return is_stored

    def _is_useful_selection_field(self, field_name, values):
        if not values:
            return False

        if len(values) > self.MAX_SELECTION_VALUES:
            return False

        lowered = str(field_name or "").lower()
        if lowered in (
            "tz",
            "lang",
            "peppol_eas",
            "service_policy",
            "status_in_payment",
            "default_location_dest_id_usage",
            "search_date_category",
        ):
            return False

        return True



    def _build_available_models_payload(self):
        payload = []

        records = self.env["ir.model"].sudo().search(
            [("model", "in", self.CAPABILITY_MODELS)],
            order="model asc",
        )

        by_model = {rec.model: rec for rec in records}

        for model_name in self.CAPABILITY_MODELS:
            if not self._is_allowed_capability_model(model_name):
                continue

            rec = by_model.get(model_name)
            payload.append({
                "model": model_name,
                "display_name": (rec.name if rec else model_name) or model_name,
                "table_name": model_name.replace(".", "_"),
                "state": getattr(rec, "state", None) if rec else None,
                "is_transient": False,
            })

        return payload

    def _normalize_selection_values(self, selection):
        values = []
        if not selection:
            return values

        if callable(selection):
            return values

        try:
            for item in selection:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    values.append({
                        "value": item[0],
                        "label": item[1],
                    })
        except Exception:
            return []

        return values

    def _build_fields_payload(self):
        payload = []

        for model_name in self.CAPABILITY_MODELS:
            if not self._model_exists(model_name):
                continue

            model = self.env[model_name].sudo()
            fields_meta = self._safe_fields_get(model_name)

            for field_name, info in fields_meta.items():
                field_obj = model._fields.get(field_name)
                if not field_obj:
                    continue

                if not self._is_useful_field(model_name, field_name, info, field_obj):
                    continue

                selection_values = self._normalize_selection_values(
                    getattr(field_obj, "selection", None)
                )

                if not self._is_useful_selection_field(field_name, selection_values):
                    selection_values = []

                payload.append({
                    "model": model_name,
                    "field": field_name,
                    "label": info.get("string") or field_name,
                    "type": info.get("type"),
                    "relation": info.get("relation") or None,
                    "required": bool(info.get("required")),
                    "readonly": bool(info.get("readonly")),
                    "stored": bool(getattr(field_obj, "store", False)),
                    "computed": bool(getattr(field_obj, "compute", False)),
                    "company_dependent": bool(getattr(field_obj, "company_dependent", False)),
                    "selection_values": selection_values,
                    "help": info.get("help") or None,
                })

        return payload

    def _build_relations_payload(self, fields_payload):
        payload = []
        seen = set()

        for row in fields_payload:
            relation = row.get("relation")
            if not relation:
                continue

            if relation not in self.ALLOWED_MANY2ONE_RELATIONS:
                continue

            key = (
                row.get("model"),
                row.get("field"),
                relation,
                row.get("type"),
            )
            if key in seen:
                continue
            seen.add(key)

            payload.append({
                "from_model": row.get("model"),
                "field": row.get("field"),
                "to_model": relation,
                "type": row.get("type"),
            })

        return payload

    def _build_selection_values_payload(self, fields_payload):
        payload = []
        for row in fields_payload:
            values = row.get("selection_values") or []
            if values:
                payload.append({
                    "model": row.get("model"),
                    "field": row.get("field"),
                    "values": values,
                })
        return payload    

    def _build_configuration_hints_payload(self, owner_uid=None):
        return {
            "base_url": self._get_base_url(),
            "database_uuid": self._get_database_uuid(),
            "odoo_version": self._get_odoo_version(),
            "odoo_series": self._get_odoo_series(),
            "edition": self._get_edition(),
            "multi_company_enabled": self.env["res.company"].sudo().search_count([]) > 1,
            "timezone": self._get_bridge_tz(owner_uid),
        }

    def _build_business_capability_snapshot(self, installed_modules):
        installed = {m.get("name") for m in installed_modules}

        return {
            "accounting": "account" in installed or "account_accountant" in installed,
            "sales": "sale" in installed or "sale_management" in installed,
            "purchase": "purchase" in installed,
            "inventory": "stock" in installed,
            "contacts": "contacts" in installed,
        }

    def _build_user_rights_summary(self, user):
        company_scope = self._build_company_scope_payload(user)

        accounting = self._user_has_any_group(user, [
            "account.group_account_invoice",
            "account.group_account_readonly",
            "account.group_account_user",
            "account.group_account_manager",
        ])

        sales = self._user_has_any_group(user, [
            "sales_team.group_sale_salesman",
            "sales_team.group_sale_salesman_all_leads",
            "sales_team.group_sale_manager",
        ])

        inventory = self._user_has_any_group(user, [
            "stock.group_stock_user",
            "stock.group_stock_manager",
        ])

        purchase = self._user_has_any_group(user, [
            "purchase.group_purchase_user",
            "purchase.group_purchase_manager",
        ])

        return {
            "accounting": bool(accounting),
            "sales": bool(sales),
            "purchase": bool(purchase),
            "inventory": bool(inventory),
            "multi_company": len(company_scope.get("allowed_company_ids", [])) > 1,
        }

    def _directory_after_id(self, cursor):
        """The user id a directory page starts after (0: the first page)."""
        if cursor is None or cursor == "":
            return 0
        if not isinstance(cursor, str) or not DIRECTORY_CURSOR_RE.match(cursor):
            raise DirectoryPageError("invalid_cursor", "cursor must be the next_cursor of the previous page.")
        return int(cursor)

    def _directory_page_size(self, limit):
        """Users per page: USER_DIRECTORY_LIMIT by default, and at most."""
        if limit is None or limit == "":
            return self.USER_DIRECTORY_LIMIT
        if isinstance(limit, str) and DIRECTORY_LIMIT_RE.match(limit):
            limit = int(limit)
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise DirectoryPageError("invalid_limit", "limit must be a whole number, 1 or more.")
        return min(limit, self.USER_DIRECTORY_LIMIT)

    def _directory_domain(self):
        """The users the directory and the user search list, on the HTTP token path
        and on the outbound channel alike (0.12): the active internal users
        (``share`` false), and only members of the STYD group when "Only members
        of the STYD group" is on."""
        domain = [("active", "=", True), ("share", "=", False)]
        if self._get_restrict_to_group():
            group = self.env.ref(MEMBER_GROUP_XMLID, raise_if_not_found=False)
            members = self._group_member_ids(group) if group else []
            domain.append(("id", "in", members))
        return domain

    def _group_member_ids(self, group):
        """Ids of the users in ``group``, implied memberships included."""
        from .bridge_channel_executor import user_groups
        Users = self.env["res.users"].sudo().with_context(active_test=False)
        users = Users.search([("share", "=", False)])
        return [u.id for u in users if group in user_groups(u)]

    def _build_user_directory_page(self, cursor=None, limit=None):
        """One page of the active internal users, in id order: ``(users, next_cursor)``.
        ``next_cursor`` is None on the last page; any other value is passed back
        as ``cursor`` to read the next page."""
        after_id = self._directory_after_id(cursor)
        size = self._directory_page_size(limit)
        users = self.env["res.users"].sudo().search(
            self._directory_domain() + [("id", ">", after_id)], limit=size + 1, order="id asc")
        next_cursor = str(users[size - 1].id) if len(users) > size else None
        return self._build_directory_users(users[:size]), next_cursor

    def _build_user_directory_payload(self, cursor=None, limit=None):
        return self._build_user_directory_page(cursor=cursor, limit=limit)[0]

    def _build_directory_users(self, users):
        payload = []
        for user in users:
            partner = user.partner_id.sudo() if user.partner_id else None
            email = user.sudo().email or (partner.email if partner else None)
            company_scope = self._build_company_scope_payload(user)
            rights_summary = self._build_user_rights_summary(user)
            groups_payload = self._build_group_payload(user)

            payload.append({
                "odoo_user_id": user.id,
                "login": user.sudo().login or None,
                "name": user.sudo().name or None,
                "email": email or None,
                "is_active": bool(user.sudo().active),
                "allowed_company_ids": company_scope.get("allowed_company_ids", []),
                "default_company_id": company_scope.get("default_company_id"),
                "rights_summary": rights_summary,
                "groups": groups_payload,
            })

        return payload

    def _build_health_payload(self, owner_uid=None, token_path=False):
        payload = self._build_health_base(owner_uid)
        if token_path:
            # 0.12: the HTTP route says how its business reads run (the channel's
            # health op is unchanged).
            # (0.14: read_mode_said_v1, each answer says the mode it was read in, docs/LARGE_READS_0_14.md.)
            payload["supported_features"] = payload["supported_features"] + [READ_MODE_SAID_FEATURE] \
                + list(TOKEN_READ_FEATURES)
            payload["token_read_mode"] = self._get_token_read_mode()
            # Settings > "Only members of the STYD group".
            payload["styd_group_restricted"] = self._get_restrict_to_group()
        return payload

    def _build_health_base(self, owner_uid=None):
        return {
            "ok": True,
            "bridge_version": self.BRIDGE_VERSION,
            "module_version": self._get_module_version(),
            "odoo_version": self._get_odoo_version(),
            "odoo_series": self._get_odoo_series(),
            "edition": self._get_edition(),
            "database_uuid": self._get_database_uuid(),
            "server_time_utc": self._utc_now_iso(),
            "timezone": self._get_bridge_tz(owner_uid),
            "supported_features": self._get_supported_features(),
        }

    def _build_security_snapshot_payload(self, owner_uid=None):
        user = self._get_connector_owner(owner_uid)

        company_scope = self._build_company_scope_payload(user)
        model_access = self._build_model_access_payload(user)

        payload = {
            "bridge_version": self.BRIDGE_VERSION,
            "module_version": self._get_module_version(),
            "snapshot_version": 1,
            "generated_at_utc": self._utc_now_iso(),
            "instance": {
                "base_url": self._get_base_url(),
                "database_uuid": self._get_database_uuid(),
                "odoo_version": self._get_odoo_version(),
                "odoo_series": self._get_odoo_series(),
                "edition": self._get_edition(),
            },
            "connector_owner": self._build_connector_owner_payload(user),
            "company_scope": company_scope,
            "groups": self._build_group_payload(user) or [],
            "model_access": model_access,
            "security_flags": self._build_security_flags(company_scope, model_access),
        }

        return payload

    def _build_user_directory_snapshot_payload(self, cursor=None, limit=None):
        """/users/directory body: one page of active internal users (``next_cursor`` null on
        the last page). Without ``cursor``, the first page."""
        users, next_cursor = self._build_user_directory_page(cursor=cursor, limit=limit)
        return {
            "bridge_version": self.BRIDGE_VERSION,
            "snapshot_version": 1,
            "generated_at_utc": self._utc_now_iso(),
            "users": users,
            "next_cursor": next_cursor,
        }

    def _build_user_search_payload(self, query):
        """/users/search body: active internal users whose login, name or email contains
        the query (any case), searched among all users, at most
        USER_DIRECTORY_LIMIT of them in id order (``truncated`` when more match)."""
        q = str(query or "").strip()
        domain = self._directory_domain()
        if q:
            pattern = "%" + LIKE_SPECIAL_RE.sub(r"\\\1", q) + "%"
            domain += ["|", "|", ("login", "=ilike", pattern), ("name", "=ilike", pattern),
                       ("email", "=ilike", pattern)]
        found = self.env["res.users"].sudo().search(
            domain, limit=self.USER_DIRECTORY_LIMIT + 1, order="id asc")
        users = self._build_directory_users(found[:self.USER_DIRECTORY_LIMIT])

        return {
            "bridge_version": self.BRIDGE_VERSION,
            "snapshot_version": 1,
            "generated_at_utc": self._utc_now_iso(),
            "query": query or "",
            "count": len(users),
            "truncated": len(found) > self.USER_DIRECTORY_LIMIT,
            "users": users,
        }

    def _build_capability_snapshot_payload(self, owner_uid=None):
        installed_modules = self._build_installed_modules_payload()
        available_models = self._build_available_models_payload()
        fields_payload = self._build_fields_payload()
        relations_payload = self._build_relations_payload(fields_payload)
        selection_values_payload = self._build_selection_values_payload(fields_payload)

        return {
            "bridge_version": self.BRIDGE_VERSION,
            "snapshot_version": 1,
            "generated_at_utc": self._utc_now_iso(),
            "instance": {
                "base_url": self._get_base_url(),
                "database_uuid": self._get_database_uuid(),
                "odoo_version": self._get_odoo_version(),
                "odoo_series": self._get_odoo_series(),
                "edition": self._get_edition(),
                "timezone": self._get_bridge_tz(owner_uid),
            },
            "installed_modules": installed_modules,
            "available_models": available_models,
            "fields": fields_payload,
            "relations": relations_payload,
            "selection_values": selection_values_payload,
            "configuration_hints": self._build_configuration_hints_payload(owner_uid),
            "business_capability_snapshot": self._build_business_capability_snapshot(installed_modules),
        }