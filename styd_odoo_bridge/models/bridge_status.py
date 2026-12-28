from markupsafe import Markup

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError

GROUP_NAME = "Speak To Your Database: member"


def _lines(items):
    """``[(text, values)]`` as a bullet list. The values (names) are escaped."""
    return Markup("<ul>%s</ul>") % Markup("").join(
        Markup("<li>%s</li>") % (Markup(text) % values if values else Markup(text)) for text, values in items)


class StydOdooBridgeStatus(models.TransientModel):
    """Read-only "Bridge Status / Trust" dashboard.

    Every field is computed (non-stored) from the live configuration, the
    bridge service, and the access-log aggregates, so each time an admin opens
    the page they see the current state. The model writes nothing and exposes
    no secrets: the bridge token is reported only as a boolean (configured or
    not) -- the raw token value is never read into a field. There is
    deliberately NO search view for this model, so the Odoo 19 search-view
    constraints cannot apply here.

    The page says what is true of THIS database: the texts that depend on a
    setting (the roads, whose rights, what leaves Odoo) are built here from the
    settings; the view holds only what is true in every mode.
    """

    _name = "styd.odoo.bridge.status"
    _description = "Speak To Your Database Bridge Status / Trust Page"

    # --- 1. Bridge health ---------------------------------------------
    bridge_enabled = fields.Boolean(
        string="Bridge Enabled",
        compute="_compute_status",
    )
    token_configured = fields.Boolean(
        string="Token Configured",
        compute="_compute_status",
    )
    legacy_token_present = fields.Boolean(
        string="Legacy Token Present",
        compute="_compute_status",
    )
    connector_owner_display = fields.Char(
        string="Reporting user (Settings)",  # the connector owner; a pairing has its own
        compute="_compute_status",
    )
    restrict_group = fields.Boolean(string="Only members of the STYD group", compute="_compute_status")
    discuss_enabled = fields.Boolean(string="Discuss assistant", compute="_compute_status")
    module_version = fields.Char(string="Module version", compute="_compute_status")
    # The version of the answers' format, which STYD reads (not the add-on's version).
    bridge_version = fields.Char(string="Protocol", compute="_compute_status")
    odoo_version = fields.Char(string="Odoo Version", compute="_compute_status")
    odoo_edition = fields.Char(string="Odoo Edition", compute="_compute_status")
    database_uuid = fields.Char(string="Database UUID", compute="_compute_status")
    # Kept so that the page of the version before (0.13.2) opens until the module is upgraded:
    # the new page does not show these two.
    odoo_series = fields.Char(string="Odoo Series", compute="_compute_status")
    supported_features = fields.Char(string="Supported Features", compute="_compute_status")

    # --- 2 to 5. What depends on this database's settings ----------------
    connection_html = fields.Html(compute="_compute_trust", sanitize=False)
    rights_html = fields.Html(compute="_compute_trust", sanitize=False)
    leaves_html = fields.Html(compute="_compute_trust", sanitize=False)
    advice_html = fields.Html(compute="_compute_trust", sanitize=False)

    # --- 7. Access log ---------------------------------------------
    audit_last_access = fields.Datetime(
        string="Latest Access",
        compute="_compute_status",
    )
    audit_total_count = fields.Integer(string="Total Requests", compute="_compute_status")
    audit_granted_count = fields.Integer(string="Granted", compute="_compute_status")
    audit_denied_count = fields.Integer(string="Denied", compute="_compute_status")
    audit_error_count = fields.Integer(string="Errors", compute="_compute_status")

    def _compute_display_name(self):
        # Show a clean, user-facing title in the breadcrumb / header instead of
        # the technical "styd.odoo.bridge.status,NewId_..." that Odoo derives for
        # an unnamed transient record.
        for record in self:
            record.display_name = "Speak To Your Database — Bridge Status & Trust"

    @api.depends_context("uid")
    def _compute_status(self):
        """Populate every field from live data.

        Each section is guarded independently so a failure in one source can
        never blank the rest of the page or raise to the UI.
        """
        self._check_admin()  # also reached through onchange() on a new record
        service = self.env["styd.odoo.bridge.service"]
        access_log = self.env["styd.odoo.bridge.access.log"].sudo()

        for record in self:
            # 1. Bridge enabled / token-configured (boolean only; never the token)
            try:
                record.bridge_enabled = service._get_bridge_enabled()
            except Exception:
                record.bridge_enabled = False
            try:
                record.token_configured = service._token_is_configured()
            except Exception:
                record.token_configured = False
            try:
                record.legacy_token_present = service._has_legacy_plaintext_token()
            except Exception:
                record.legacy_token_present = False

            record.restrict_group = service._get_restrict_to_group()
            record.discuss_enabled = self.env["styd.discuss.question"].sudo()._settings()["enabled"]

            # Connector owner display name (or "Not configured")
            try:
                owner_id = service._get_connector_owner_user_id()
                owner = self.env["res.users"].sudo().browse(owner_id) if owner_id else None
                if owner and owner.exists():
                    record.connector_owner_display = owner.display_name
                else:
                    record.connector_owner_display = "Not configured"
            except Exception:
                record.connector_owner_display = "Not configured"

            # Versions / edition / database identity
            try:
                record.module_version = service._get_module_version() or False
            except Exception:
                record.module_version = False
            try:
                record.bridge_version = service.BRIDGE_VERSION or False
            except Exception:
                record.bridge_version = False
            try:
                record.odoo_version = service._get_odoo_version() or False
            except Exception:
                record.odoo_version = False
            try:
                record.odoo_series = service._get_odoo_series() or False
            except Exception:
                record.odoo_series = False
            try:
                record.odoo_edition = service._get_edition() or False
            except Exception:
                record.odoo_edition = False
            try:
                record.database_uuid = service._get_database_uuid() or False
            except Exception:
                record.database_uuid = False
            try:
                record.supported_features = ", ".join(service._get_supported_features() or []) or False
            except Exception:
                record.supported_features = False

            # 7. Access log aggregates (read-only counts + latest access)
            try:
                record.audit_total_count = access_log.search_count([])
                record.audit_granted_count = access_log.search_count([("outcome", "=", "granted")])
                record.audit_denied_count = access_log.search_count([("outcome", "=", "denied")])
                record.audit_error_count = access_log.search_count([("outcome", "=", "error")])
                latest = access_log.search([], order="create_date desc", limit=1)
                record.audit_last_access = latest.create_date if latest else False
            except Exception:
                record.audit_total_count = 0
                record.audit_granted_count = 0
                record.audit_denied_count = 0
                record.audit_error_count = 0
                record.audit_last_access = False

    # ------------------------------------------------------------------
    # the texts that follow the settings
    # ------------------------------------------------------------------
    @api.depends_context("uid")
    def _compute_trust(self):
        self._check_admin()
        facts = self._facts()
        for record in self:
            record.connection_html = self._connection_text(facts)
            record.rights_html = self._rights_text(facts)
            record.leaves_html = self._leaves_text(facts)
            record.advice_html = self._advice_text(facts)

    @api.model
    def _facts(self):
        """The settings the texts depend on, read as the reads themselves read them."""
        service = self.env["styd.odoo.bridge.service"]
        Pairing = self.env["styd.odoo.bridge.pairing"].sudo()
        Question = self.env["styd.discuss.question"].sudo()
        approved = Pairing._discuss_workspaces()
        owner = self.env["res.users"].sudo().browse(service._get_connector_owner_user_id() or []).exists()
        settings = Question._settings()
        return {
            "enabled": service._get_bridge_enabled(),
            "token": service._token_is_configured(),
            "working": approved.filtered(lambda p: not p._is_broken()),
            "broken": approved.filtered(lambda p: p._is_broken()),
            "waiting": Pairing.search(Pairing._streamable_domain(states=("waiting_approval",))),
            "code_shown": bool(Pairing.search_count([("state", "=", "pending"),
                                                     ("pair_expires_at", ">", fields.Datetime.now())])),
            "mode": service._get_token_read_mode(),
            "owner": owner,
            "owner_usable": bool(owner) and owner.active and not owner.share and owner.id != SUPERUSER_ID,
            "owner_member": bool(owner) and service._is_styd_member(owner),
            "restrict": service._get_restrict_to_group(),
            "discuss": settings["enabled"],
            "discuss_line": bool(Question._resolve_pairing(settings)),
            # The simulation, and this module's part that carries its scenes (Odoo 20).
            "training": "styd.odoo.bridge.scene" in self.env and "styd_training.carrier" in self.env,
        }

    @api.model
    def _workspace(self, pairing):
        return pairing.workspace_label or pairing.pairing_id or "-"

    @api.model
    def _connection_text(self, f):
        items = []
        if not f["enabled"]:
            items.append(("<strong>The Bridge is off: STYD can read nothing.</strong> "
                          "The lines below apply once it is on.", None))
        if f["token"]:
            items.append(("<strong>Bridge token:</strong> STYD calls this Odoo's address with the token. "
                          "A request without the right token is refused.", None))
        for pairing in f["working"]:
            items.append(("<strong>Outbound connection</strong> with the STYD workspace %s: Odoo opens the connection "
                          "to STYD, so there is no port to open. STYD's requests come back through it, signed.",
                          self._workspace(pairing)))
        for pairing in f["broken"]:
            items.append(("<strong>Outbound connection</strong> with the STYD workspace %s: approved here, but it does "
                          "not work. The page Connect without opening a port says why.", self._workspace(pairing)))
        for pairing in f["waiting"]:
            items.append(("The STYD workspace %s asks to connect. It reads nothing before an administrator approves it.",
                          self._workspace(pairing)))
        if not (f["token"] or f["working"] or f["broken"]):
            items.append(("There is no bridge token and no approved outbound connection: STYD can read nothing.", None))
        return _lines(items)

    @api.model
    def _rights_text(self, f):
        items = []
        outbound = f["working"] | f["broken"]
        if outbound:
            owners = self.env["res.users"].sudo().with_context(active_test=False).browse(
                set(outbound.mapped("owner_uid"))).exists()
            items.append(("<strong>Outbound connection:</strong> each read runs as the Odoo user of the person who asks, "
                          "once their STYD account is linked to that user. For a person who is not linked, it runs as the "
                          "reporting user chosen at the pairing (%s). Odoo's own access rights and record rules decide what "
                          "comes out.",
                          ", ".join(owners.mapped("name")) or "-"))
        if f["token"]:
            items += self._token_rights(f)
        if outbound and not f["restrict"]:
            items.append(("<strong>Only members of the STYD group</strong> is off: over the outbound connection, any "
                          "active internal user can be read as, administrators included.", None))
        if f["restrict"]:
            items.append(("<strong>Only members of the STYD group</strong> is on: nobody outside the group "
                          "<strong>%s</strong> can be read as, and the user list holds only its members." +
                          (" The Legacy reads of the bridge token do not check the group."
                           if f["token"] and f["mode"] == "sudo" else ""), GROUP_NAME))
        if not items:
            items.append(("Nobody's: STYD is not connected.", None))
        return _lines(items)

    @api.model
    def _token_rights(self, f):
        name = f["owner"].name or "-"
        title = "<strong>Bridge token:</strong> "
        if f["mode"] == "sudo":
            where = "in the companies of the reporting user (%s)" if f["owner"] else \
                "in every company, because no reporting user is chosen"
            items = [(title + "Legacy mode, not recommended. The usual business apps are read " + where + ". STYD applies "
                      "its own copy of your team's rights to them; Odoo's access rights and record rules are not applied.",
                      name if f["owner"] else None)]
            if f["owner_usable"]:
                items.append(("Sales Analysis, Purchase Analysis, vendor prices, HR and every other installed model are read "
                              "as the reporting user, with that user's own Odoo rights.", None))
            else:
                items.append(("Sales Analysis, Purchase Analysis, vendor prices, HR and every other installed model are "
                              "refused until you choose a reporting user who is active and internal.", None))
            return items
        if not f["owner"]:
            return [(title + "every read is refused until you choose a reporting user.", None)]
        usable = f["owner_usable"] and (f["owner_member"] or not f["restrict"])
        why = "" if usable else (
            " <strong>These reads are refused now:</strong> " +
            ("the reporting user is not in the STYD group." if f["owner_usable"]
             else "the reporting user must be an active internal user."))
        if f["mode"] == "per_member":
            # (Settings refuses this pair; only a parameter changed by hand gives it.)
            off = "" if f["restrict"] else (" <strong>These reads are refused now:</strong> Only members of the STYD group "
                                            "is off, and this mode needs it.")
            return [(title + "each read is signed for the person who asks and runs as that person's Odoo user. Odoo's own "
                     "access rights and record rules decide what comes out." + off, None),
                    ("An administrator's reads, and reads that name nobody, run as the reporting user (%s)." + why, name)]
        return [(title + "every read runs as the reporting user (%s), whoever asks. Odoo's own access rights and record "
                 "rules decide what comes out." + why, name)]

    @api.model
    def _leaves_text(self, f):
        if not f["enabled"]:
            return _lines([("The Bridge is off: nothing is sent to STYD.", None)])
        items = []
        if f["token"] or f["working"] or f["broken"]:
            items.append(("The answers to STYD's reads: records and totals, and the descriptions listed in 4.", None))
        if f["working"] or f["broken"] or f["waiting"] or f["code_shown"]:
            items.append(("To pair and to keep the outbound connection open: this Odoo's address, its database name and "
                          "UUID, the reporting user's company name and Odoo user number, and the versions of Odoo and of "
                          "this module.", None))
        if not f["discuss"]:
            items.append(("The Discuss assistant is off: no question is sent from Discuss.", None))
        elif not f["discuss_line"]:
            items.append(("The Discuss assistant is on, but no outbound connection answers it: no question is sent.", None))
        else:
            items.append(("<strong>The Discuss assistant is on: a question written to it is sent to STYD</strong>, with the "
                          "person's Odoo user number, language and time zone, and the number of the conversation. Other "
                          "messages in Discuss are not sent.", None))
        if f["training"] and f["working"]:
            items.append(("The STYD job simulation is installed: its scenes are sent to STYD over the outbound connection, "
                          "also when the assistant is off.", None))
        return _lines(items)

    @api.model
    def _advice_text(self, f):
        items = []
        if f["token"]:
            items += [("Keep the bridge token secret, like a password. If someone may have seen it, click Rotate Token in "
                       "Connection Setup.", None),
                      ("STYD must reach this Odoo from the internet: use https, and let a reverse proxy or a firewall close "
                       "what does not have to be open.", None)]
        if f["working"] or f["broken"]:
            items.append(("To end an outbound connection, open Connect without opening a port and click Disconnect or "
                          "Unpair.", None))
        items += [("To stop everything at once, switch off Bridge Enabled in Connection Setup and save.", None),
                  ("After a change of settings, look at the access log.", None)]
        return _lines(items)

    def _check_admin(self):
        """Buttons and form values are for Odoo administrators only: they run
        through sudo helpers, so an RPC call by anyone else is refused."""
        if not (self.env.su or self.env.user._is_system()):
            raise AccessError("Only an Odoo administrator can manage the Speak To Your Database Bridge.")

    def action_refresh_status(self):
        """Reload the status page only -- no side effects."""
        self._check_admin()
        return {
            "type": "ir.actions.act_window",
            "name": "Bridge Status",
            "res_model": self._name,
            "view_mode": "form",
            "target": "current",
        }

    def action_open_access_logs(self):
        """Open the existing read-only access-log list view."""
        self._check_admin()
        return self.env["ir.actions.actions"]._for_xml_id(
            "styd_odoo_bridge.action_styd_bridge_access_log"
        )

    def action_open_connection_setup(self):
        """Open the Connection Setup page (token generate / rotate / revoke)."""
        self._check_admin()
        return self.env["ir.actions.actions"]._for_xml_id(
            "styd_odoo_bridge.action_styd_bridge_setup"
        )
