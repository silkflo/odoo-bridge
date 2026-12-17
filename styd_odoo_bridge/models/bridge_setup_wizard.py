import secrets

from odoo import _, api, fields, models
from odoo.exceptions import AccessError


def _served_over_https():
    """Whether the page asking was opened over https, as the browser and the proxy
    say it (the scheme Odoo sees is http behind a proxy without proxy_mode)."""
    try:
        from odoo.http import request
        httprequest = request.httprequest if request else None
    except Exception:
        httprequest = None
    if httprequest is None:
        return False
    if (httprequest.scheme or "").lower() == "https":
        return True
    headers = httprequest.headers
    if (headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower() == "https":
        return True
    for name in ("Origin", "Referer"):
        if (headers.get(name) or "").lower().startswith("https://"):
            return True
    return False


def _http_behind_https(base_url):
    """web.base.url starts with http:// while this Odoo is used over https."""
    return bool(base_url) and base_url.lower().startswith("http://") and _served_over_https()


class StydOdooBridgeSetupWizard(models.TransientModel):
    """Admin-friendly Connection Setup + token lifecycle.

    Lets a system admin enable/disable the bridge, pick the reporting user (the
    connector owner), and generate / rotate / revoke the bridge token -- without
    using SQL.

    Token handling (hash-at-rest):
      - A new token is strong random (secrets.token_urlsafe, 32 bytes entropy).
      - Only its SHA-256 hash is stored (styd_odoo_bridge.token_hash); any legacy
        plaintext token (styd_odoo_bridge.token) is cleared on generate/rotate.
      - The raw token is shown EXACTLY ONCE, right after generation, via a
        non-stored field computed from the action context -- it is never written
        to a database column, a config parameter, the status page, or the logs.
    """

    _name = "styd.odoo.bridge.setup.wizard"
    _description = "Speak To Your Database Bridge Connection Setup"

    # Editable configuration (reflects current values via default_get)
    bridge_enabled = fields.Boolean(string="Bridge Enabled")
    connector_owner_user_id = fields.Many2one(
        comodel_name="res.users",
        string="Reporting user",  # the connector owner (same field, same key), as in Settings since 0.12
        domain="[('share', '=', False)]",
        help="Speak To Your Database reads as this Odoo user on the bridge token. A dedicated read-only "
             "user is best: give it only the read rights answers may use.",
    )

    # Read-only state
    token_configured = fields.Boolean(
        string="Token Configured",
        compute="_compute_token_state",
    )
    legacy_plaintext_token_present = fields.Boolean(
        string="Legacy Plaintext Token Present",
        compute="_compute_token_state",
    )
    base_url = fields.Char(string="Bridge Base URL", compute="_compute_token_state")
    # 0.12.1: web.base.url says http:// while this page is open over https (Odoo
    # behind a proxy without proxy_mode): the form shows how to fix it.
    base_url_http_behind_https = fields.Boolean(compute="_compute_token_state")

    # One-time generated token: non-stored, derived from the action context so it
    # is NEVER persisted to the database.
    generated_token = fields.Char(
        string="Generated Token",
        compute="_compute_generated_token",
    )
    has_generated_token = fields.Boolean(compute="_compute_generated_token")

    def _check_admin(self):
        """Every button and the form's values are for Odoo administrators only:
        they run through sudo helpers, so an RPC call by anyone else is refused."""
        if not (self.env.su or self.env.user._is_system()):
            raise AccessError(_("Only an Odoo administrator can manage the Speak To Your Database Bridge."))

    @api.model
    def default_get(self, fields_list):
        self._check_admin()
        res = super().default_get(fields_list)
        service = self.env["styd.odoo.bridge.service"]
        try:
            res["bridge_enabled"] = service._get_bridge_enabled()
        except Exception:
            res["bridge_enabled"] = False
        try:
            res["connector_owner_user_id"] = service._get_connector_owner_user_id() or False
        except Exception:
            res["connector_owner_user_id"] = False
        # Odoo 15-18 fill every field of a new form from default_get() on the
        # first onchange (falling back to False), and never recompute computed
        # fields that have no field dependencies. Provide the read-only display
        # values here too, so the form shows the real state and the one-time
        # token. These fields stay non-stored: nothing is persisted.
        token = self.env.context.get("generated_token") or ""
        display = {
            "generated_token": token or False,
            "has_generated_token": bool(token),
        }
        try:
            display["token_configured"] = service._token_is_configured()
            display["legacy_plaintext_token_present"] = service._has_legacy_plaintext_token()
            display["base_url"] = service._get_base_url() or False
            display["base_url_http_behind_https"] = _http_behind_https(display["base_url"])
        except Exception:
            pass
        for fname, value in display.items():
            if fname in fields_list:
                res[fname] = value
        return res

    @api.depends_context("uid")
    def _compute_token_state(self):
        service = self.env["styd.odoo.bridge.service"]
        for record in self:
            try:
                record.token_configured = service._token_is_configured()
            except Exception:
                record.token_configured = False
            try:
                record.legacy_plaintext_token_present = service._has_legacy_plaintext_token()
            except Exception:
                record.legacy_plaintext_token_present = False
            try:
                record.base_url = service._get_base_url() or False
            except Exception:
                record.base_url = False
            record.base_url_http_behind_https = _http_behind_https(record.base_url)

    @api.depends_context("generated_token")
    def _compute_generated_token(self):
        token = self.env.context.get("generated_token") or ""
        for record in self:
            record.generated_token = token or False
            record.has_generated_token = bool(token)

    def _compute_display_name(self):
        for record in self:
            record.display_name = "Speak To Your Database — Connection Setup"

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _set_param(self, key, value):
        self.env["styd.odoo.bridge.service"]._icp_set(key, value)

    def _persist_settings(self):
        """Persist enable/disable + connector owner from the wizard fields."""
        self.ensure_one()
        self._set_param(
            "styd_odoo_bridge.enabled",
            "True" if self.bridge_enabled else "False",
        )
        self._set_param(
            "styd_odoo_bridge.connector_owner_user_id",
            str(self.connector_owner_user_id.id or ""),
        )

    def _reopen(self, generated_token=None):
        """Reopen the wizard. If generated_token is given it is passed via the
        context only (never stored) so the form can show it exactly once."""
        action = {
            "type": "ir.actions.act_window",
            "name": "Connection Setup",
            "res_model": self._name,
            "view_mode": "form",
            "view_id": self.env.ref(
                "styd_odoo_bridge.view_styd_bridge_setup_wizard_form"
            ).id,
            "target": "current",
        }
        if generated_token:
            action["context"] = {"generated_token": generated_token}
        return action

    def _issue_new_token(self):
        """Create a strong random token, store ONLY its hash, clear any legacy
        plaintext token, and return the reopen action carrying the raw token in
        the context for one-time display."""
        service = self.env["styd.odoo.bridge.service"]
        token = secrets.token_urlsafe(32)
        self._set_param("styd_odoo_bridge.token_hash", service._hash_token(token))
        # Hash-at-rest: remove any legacy plaintext token now that a hash exists.
        self._set_param("styd_odoo_bridge.token", "")
        return self._reopen(generated_token=token)

    # ------------------------------------------------------------------
    # Buttons
    # ------------------------------------------------------------------
    def action_save_settings(self):
        self._check_admin()
        self.ensure_one()
        self._persist_settings()
        return self._reopen()

    def action_generate_token(self):
        self._check_admin()
        self.ensure_one()
        self._persist_settings()
        return self._issue_new_token()

    def action_rotate_token(self):
        self._check_admin()
        self.ensure_one()
        self._persist_settings()
        return self._issue_new_token()

    def action_revoke_token(self):
        self._check_admin()
        self.ensure_one()
        self._set_param("styd_odoo_bridge.token_hash", "")
        self._set_param("styd_odoo_bridge.token", "")
        # Revoking the token disables the bridge as a safe default.
        self._set_param("styd_odoo_bridge.enabled", "False")
        return self._reopen()

    def action_open_outbound(self):
        """Connect without opening a port (the recommended connection)."""
        self._check_admin()
        return self.env["ir.actions.actions"]._for_xml_id(
            "styd_odoo_bridge.action_styd_bridge_channel"
        )

    def action_open_settings(self):
        """Settings on Speak To Your Database: Token path reads and its group."""
        self._check_admin()
        return self.env["ir.actions.actions"]._for_xml_id(
            "styd_odoo_bridge.action_styd_bridge_settings"
        )

    def action_open_access_logs(self):
        self._check_admin()
        return self.env["ir.actions.actions"]._for_xml_id(
            "styd_odoo_bridge.action_styd_bridge_access_log"
        )
