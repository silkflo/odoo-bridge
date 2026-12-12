"""Bridge channel pairing: code, pair session, proof of possession,
unpair and rotate from Odoo, and the admin wizard.

The pairing code is made with ``secrets.choice``, shown once to an Odoo admin
(``base.group_system``), valid 15 minutes, kept in memory only. Only
``sha256("styd-bridge-pair-v1\\n" + code)`` travels to the hub. The hub hands the
secret down the held pair session; the module stores it, then proves it holds
it (``paired_ack``). On anything but ``pair_done`` the stored pairing is deleted.
"""

import datetime
import logging
import re
import secrets
import threading
import time
from urllib.parse import urlencode

import requests
from markupsafe import Markup

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError

from . import bridge_channel as channel
from . import bridge_channel_executor as executor_mod
from . import bridge_channel_protocol as proto
from . import bridge_discuss as discuss_mod
from . import bridge_discuss_text as text_mod

_logger = logging.getLogger(__name__)

PAIR_LABEL_MAX = 128
WORKSPACE_NAME_MAX = 80
_REF_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_DOMAIN_RE = re.compile(r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?)*$")


def _clean_text(value, limit):
    """One line of plain text from the hub, at most ``limit`` characters."""
    if not isinstance(value, str):
        return ""
    value = re.sub(r"[\x00-\x1f\x7f]+", " ", value)
    return " ".join(value.split())[:limit]


def _clean_ref(value):
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    return value if isinstance(value, str) and _REF_RE.match(value) else ""


def _clean_domain(value):
    value = value.strip().lower() if isinstance(value, str) else ""
    return value if _DOMAIN_RE.match(value) else ""


_EMAIL_LOCAL_RE = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}$")


def _clean_email(value):
    """The typer's verified email from the hub, in lower case, or "" when it is
    not one plain address (STYD sends it only once verified)."""
    value = value.strip().lower() if isinstance(value, str) else ""
    if not value or len(value) > 254 or value.count("@") != 1:
        return ""
    local, domain = value.split("@")
    return value if _EMAIL_LOCAL_RE.match(local) and _DOMAIN_RE.match(domain) else ""


NOT_PAIRED_ALERT = datetime.timedelta(hours=24)


# ---------------------------------------------------------------------------
# the pair session (runs in a background thread)
# ---------------------------------------------------------------------------
def run_pair_session(store, hub, row_id, code_hash, owner_uid, info, life_s=proto.PAIR_CODE_LIFE_S,
                     stop_event=None):
    """Hold ``/bridge/v1/pair`` until the code is typed on STYD, the 15 minutes
    pass, or the admin cancels (the pending row is deleted). Returns one of
    "paired", "expired", "cancelled", "failed"."""
    stop_event = stop_event or threading.Event()
    deadline = time.monotonic() + life_s
    first = {
        "t": "pair",
        "protocol": list(proto.PROTOCOL_VERSIONS),
        "module_version": info["module_version"],
        "odoo_series": info["odoo_series"],
        "db_uuid": info["db_uuid"],
        "owner_uid": owner_uid,
        "code_hash": code_hash,
        # Shown by STYD in its confirm card before the user clicks Connect.
        "db_name": info.get("db_name") or "",
        "company_name": info.get("company_name") or "",
        # The address Odoo users open (web.base.url), or null: for links to records.
        "public_url": info.get("public_url"),
    }
    session = None
    failures = 0
    while time.monotonic() < deadline and not stop_event.is_set():
        row = store.get(row_id)
        if not row or row["state"] != "pending":
            return "cancelled"
        try:
            if session is None:
                status, data = hub.post(channel.PATH_PAIR, executor_mod.dumps(first).encode("utf-8"),
                                        timeout=channel.POST_TIMEOUT)
            else:
                status, data = hub.post(channel.PATH_PAIR,
                                        executor_mod.dumps({"t": "pair", "pair_session": session}).encode("utf-8"),
                                        timeout=channel.POLL_TIMEOUT)
        except requests.RequestException as exc:
            failures += 1
            _logger.info("STYD channel: pair poll failed (%s)", type(exc).__name__)
            stop_event.wait(proto.backoff_delay(failures))
            continue
        failures = 0
        data = data or {}
        kind = data.get("t")
        if status == 200 and kind == "pair_wait":
            ps = data.get("pair_session")
            if isinstance(ps, str) and proto.PAIR_SESSION_RE.match(ps):
                session = ps
                continue  # re-poll at once
        elif status == 200 and kind == "paired" and session and data.get("pair_session") == session:
            return _finish_pairing(store, hub, row_id, session, data)
        elif status == 410:
            store.delete(row_id)
            return "expired"
        elif status == 429:
            retry = data.get("retry_after_s")
            retry = retry if isinstance(retry, (int, float)) and retry > 0 else channel.DEFAULT_RETRY_AFTER_S
            store.write(row_id, {"status_code": data.get("code") or "pair_limit"})
            stop_event.wait(min(float(retry), max(0.0, deadline - time.monotonic())))
            continue
        code = data.get("code") or ("http_%s" % status)
        _logger.warning("STYD channel: pairing refused by the hub (status=%s, code=%s)", status, code)
        store.write(row_id, {"status_code": code, "pair_expires_at": fields.Datetime.now()})
        return "failed"
    store.delete(row_id)
    return "expired"


def _finish_pairing(store, hub, row_id, session, data):
    pairing_id = data.get("pairing_id")
    secret = data.get("secret")
    label = data.get("workspace_label")
    if not isinstance(pairing_id, str) or not proto.PAIRING_ID_RE.match(pairing_id) \
            or proto.secret_key(secret) is None:
        _logger.warning("STYD channel: malformed paired message; pairing dropped")
        store.delete(row_id)
        return "failed"
    # The workspace's name: ``workspace_name`` (contract of 0.11.0), else the
    # older ``workspace_label``; at most 80 characters.
    name = data.get("workspace_name")
    if not isinstance(name, str) or not name.strip():
        name = label
    label = _clean_text(name, WORKSPACE_NAME_MAX)
    # The typer's verified email (contract of 0.11.1, optional: older STYD
    # versions send only the domain).
    email = _clean_email(data.get("claimant_email"))
    domain = _clean_domain(data.get("claimant_email_domain")) or (email.split("@")[1] if email else "")
    # Store the pairing BEFORE sending the ack (section 5.3). It stays waiting for
    # an approval: until then every request is refused.
    stored = store.write(row_id, {
        "pairing_id": pairing_id,
        "secret": secret,
        "workspace_label": label,
        "workspace_ref": _clean_ref(data.get("workspace_id")),
        "claimant_email_domain": domain,
        "claimant_email": email or False,
        "state": "waiting_approval",
        "paired_at": fields.Datetime.now(),
        "ack_confirmed": False,
        "pair_attempt": False,
        "pair_expires_at": False,
        "status_code": "pairing",
        "status_since": fields.Datetime.now(),
    })
    if not stored:
        return "cancelled"  # the admin cancelled: no ack, the hub stores nothing
    ack = {"t": "paired_ack", "pair_session": session, "pairing_id": pairing_id,
           "ack": proto.paired_ack(secret, pairing_id)}
    try:
        status, answer = hub.post(channel.PATH_PAIR, executor_mod.dumps(ack).encode("utf-8"),
                                  timeout=channel.POST_TIMEOUT)
    except requests.RequestException as exc:
        _logger.warning("STYD channel: paired_ack failed (%s)", type(exc).__name__)
        status, answer = None, None
    answer = answer or {}
    if status == 200 and answer.get("t") == "pair_done" and answer.get("pairing_id") == pairing_id:
        store.write(row_id, {"ack_confirmed": True, "status_code": "waiting_approval",
                             "status_since": fields.Datetime.now()})
        _logger.info("STYD channel: paired (pairing %s)", pairing_id)
        # Only now (the hub holds the pairing too): approved at once on the same
        # verified email, else the administrator who showed the code is asked.
        store.after_paired(row_id)
        return "paired"
    # On anything but pair_done, delete the stored pairing.
    store.delete(row_id)
    _logger.warning("STYD channel: pairing not confirmed by the hub (status=%s)", status)
    return "failed"


def _pair_thread(dbname, row_id, code_hash, owner_uid, hub, info):
    threading.current_thread().dbname = dbname
    store = channel.PairingStore(dbname)
    try:
        outcome = run_pair_session(store, hub, row_id, code_hash, owner_uid, info)
        if outcome == "paired":
            from odoo.modules.registry import Registry
            with Registry(dbname).cursor() as cr:
                api.Environment(cr, SUPERUSER_ID, {})["styd.odoo.bridge.channel"]._ensure_channel_soon()
    except Exception:
        _logger.exception("STYD channel: pair session crashed")


def start_pair_thread(dbname, row_id, code_hash, owner_uid, hub, info):
    t = threading.Thread(target=_pair_thread, args=(dbname, row_id, code_hash, owner_uid, hub, info),
                         daemon=True, name="styd-channel-pair")
    t.start()
    return t


# ---------------------------------------------------------------------------
# signed events from Odoo (unpair, rotate_request)
# ---------------------------------------------------------------------------
def send_event(hub, snapshot, payload):
    signer = channel.SignedClient(hub, snapshot["pairing_id"], lambda: snapshot["secret"],
                                  snapshot.get("clock_offset_ms"))
    try:
        return signer.post(channel.PATH_EVENT, payload, timeout=channel.POST_TIMEOUT)
    except requests.RequestException as exc:
        _logger.info("STYD channel: event post failed (%s)", type(exc).__name__)
        return None, None


def _tr(env, source, *args):
    """Translate in a module-level function (no ``self`` for ``_`` to find the
    language): ``env._`` since Odoo 18, ``_`` before."""
    if hasattr(env, "_"):
        return env._(source, *args)
    return _(source, *args)


def check_owner(user):
    """The owner must pass the member rule (section 7): active, internal, not uid 1."""
    if not user or user.id == SUPERUSER_ID or not user.active or user.share:
        raise UserError(_tr(user.env, "The reporting user must be an active internal Odoo user."))


def hub_from_settings(env):
    settings = channel.read_settings(env)
    try:
        return channel.HubClient(settings["hub_url"], channel.resolve_verify(settings["ca_bundle"])), settings
    except ValueError as exc:
        raise UserError(_tr(env, "Channel settings: %s", exc))


# ---------------------------------------------------------------------------
# unpair (the screen's Refuse, Disconnect and Unpair; Refuse in Discuss)
# ---------------------------------------------------------------------------
def unpair(env, rec, reason, uid=0):
    """Send the signed unpair event, then delete the secret and stop the stream.
    One row in the access log."""
    try:
        hub, _settings = hub_from_settings(env)
        # STYD sees an unpair by the admin; the local row keeps why (admin, refused).
        status, _data = send_event(hub, rec._snapshot(), {"t": "event", "kind": "unpair", "reason": "admin"})
        if status != 200:
            _logger.warning("STYD channel: unpair event answered %s; revoked locally anyway", status)
    except UserError:
        _logger.warning("STYD channel: unpair event not sent (bad settings); revoked locally anyway")
    rec._revoke(reason)
    if reason == "refused":
        rec._audit("refuse", "denied", "refused", "refused by an administrator", uid)
    else:
        rec._audit("unpair", "denied", "unpaired", "unpaired by an administrator", uid)


def decide_url(rec, token, decision):
    """The Approve / Refuse button of a pairing request in Discuss: a path on
    this Odoo with the request's one-time token."""
    return "/styd_bridge/pairing/decide?%s" % urlencode({"p": rec.id, "d": decision, "t": token})


# Fields of the screen that only show things (filled by default_get on Odoo 15
# to 18, recomputed by the form on 19 and 20).
PAGE_FIELDS = ("page_title", "pair_code", "has_pair_code", "intro_html", "steps_html", "code_title_html", "code_note_html",
               "owner_admin_html", "poll_key", "poll_watch", "pairings_html", "bridge_enabled", "stale_html", "has_stale")
# How often the screen asks whether something changed, and for how long at most.
POLL_INTERVAL_S = 3
# Why a pairing waiting for approval was not approved automatically (the
# approval box and the access log say it).
AUTO_BLOCKER_TEXT = {
    "no_email": "page_auto_no_email",
    "other_email": "page_auto_other_email",
    "not_requester": "page_auto_not_requester",
}
AUTO_BLOCKER_DETAIL = {
    "no_email": "not approved automatically: STYD sent no verified email for the person who typed the code",
    "other_email": "not approved automatically: the verified email is not the one of the administrator "
                   "who showed the code",
    "not_requester": "not approved automatically: whoever showed the code is no longer an administrator",
}


# ---------------------------------------------------------------------------
# the admin wizard ("Connect without opening a port")
# ---------------------------------------------------------------------------
class StydOdooBridgeChannelWizard(models.TransientModel):
    _name = "styd.odoo.bridge.channel.wizard"
    _description = "Speak To Your Database: connect without opening a port"

    owner_user_id = fields.Many2one(
        comodel_name="res.users",
        string="Reporting user",  # the connector owner, as in Settings and Connection Setup since 0.12
        domain="[('share', '=', False)]",
        help="STYD reads as this Odoo user for its members who are not linked to an Odoo "
             "user, and only this user may read the user directory and the schema. A dedicated "
             "read-only user is best.",
    )
    pairing_choice = fields.Selection(selection="_selection_pairings", string="Pairing")
    pairings_html = fields.Html(compute="_compute_page", sanitize=False)
    bridge_enabled = fields.Boolean(compute="_compute_page")
    # The code shows only while its own pair session waits (never once paired,
    # refused, cancelled or expired).
    pair_code = fields.Char(compute="_compute_page", string="Pairing code")
    has_pair_code = fields.Boolean(compute="_compute_page")
    page_title = fields.Char(compute="_compute_page")
    intro_html = fields.Html(compute="_compute_page", sanitize=False)
    steps_html = fields.Html(compute="_compute_page", sanitize=False)
    code_title_html = fields.Html(compute="_compute_page", sanitize=False)
    code_note_html = fields.Html(compute="_compute_page", sanitize=False)
    owner_admin_html = fields.Html(compute="_compute_page", sanitize=False)
    # Approved pairings STYD does not know (or that cannot work here): a warning,
    # never the green "Connected" box.
    stale_html = fields.Html(compute="_compute_page", sanitize=False)
    has_stale = fields.Boolean(compute="_compute_page")
    # What the screen shows, as one string, and whether it waits for something:
    # the screen reloads itself when the string changes (poll_pairing).
    poll_key = fields.Char(compute="_compute_page")
    poll_watch = fields.Boolean(compute="_compute_page")
    # The pairing waiting for approval that this form shows (kept with the form,
    # so Approve acts on the pairing the admin saw, never on a newer one).
    approval_row_id = fields.Integer()
    approval_html = fields.Html(compute="_compute_approval", sanitize=False)
    has_approval = fields.Boolean(compute="_compute_approval")
    # The connected pairing this form shows (Disconnect acts on it).
    connected_row_id = fields.Integer()
    connected_html = fields.Html(compute="_compute_connected", sanitize=False)
    is_connected = fields.Boolean(compute="_compute_connected")
    owner_is_admin = fields.Boolean(compute="_compute_owner_is_admin")

    # -- helpers ----------------------------------------------------------------
    def _check_admin(self):
        if not (self.env.su or self.env.user._is_system()):
            raise AccessError(_("Only an Odoo administrator can pair this database with STYD."))

    def _pairings(self):
        return self.env["styd.odoo.bridge.pairing"].sudo()

    def _lang(self):
        return self.env.context.get("lang") or self.env.user.lang or "en_US"

    def _local_time(self, value):
        """A UTC datetime in the user's time zone, to the minute, with the zone
        (the table below gives UTC): "2026-12-11 14:42 CET", "... UTC" for a user
        without a time zone, "... UTC+03" where the zone has no abbreviation."""
        if not value:
            return "-"
        local = fields.Datetime.context_timestamp(self, value)
        zone = local.strftime("%Z") or "UTC"
        if zone[:1] in "+-":
            zone = "UTC" + zone
        return "%s %s" % (local.strftime("%Y-%m-%d %H:%M"), zone)

    @api.model
    def _selection_pairings(self):
        if not self.env.user._is_system():
            return []
        out = []
        for p in self._pairings().search([("state", "in", ("waiting_approval", "active", "revoked"))]):
            label = p.workspace_label or p.pairing_id or "?"
            out.append((str(p.id), "%s (%s)" % (label, dict(p._fields["state"].selection).get(p.state))))
        return out

    @api.model
    def default_get(self, fields_list):
        self._check_admin()
        res = super().default_get(fields_list)
        owner_id = self.env["styd.odoo.bridge.service"]._get_connector_owner_user_id()
        owner = self.env["res.users"].browse(owner_id).exists() if owner_id else self.env["res.users"]
        res["owner_user_id"] = (owner or self.env.user).id
        waiting = self._waiting_pairing()
        connected = self._connected_pairing()
        # Odoo 15-18 fill a new form from default_get() only (computed fields
        # without dependencies are not recomputed), so give the display values here.
        display = dict(
            self._page_values(),
            # The breadcrumb and tab of the new form: the title, not "New".
            display_name=text_mod.say("page_title", self._lang()),
            approval_row_id=waiting.id or 0,
            approval_html=self._render_approval(waiting) if waiting else False,
            has_approval=bool(waiting),
            connected_row_id=connected.id or 0,
            connected_html=self._render_connected(connected) if connected else False,
            is_connected=bool(connected),
            owner_is_admin=self._is_admin_user(self.env["res.users"].browse(res["owner_user_id"])),
        )
        for fname, value in display.items():
            if fname in fields_list:
                res[fname] = value
        return res

    @api.depends_context("uid", "lang", "styd_pair_code", "styd_pair_attempt")
    def _compute_page(self):
        values = self._page_values()
        for record in self:
            for fname in PAGE_FIELDS:
                record[fname] = values[fname]

    @api.depends_context("lang")
    def _compute_display_name(self):
        # The breadcrumb and the browser tab: the screen's title in the user's
        # language, never the technical "model,id" of this transient record.
        title = text_mod.say("page_title", self._lang())
        for record in self:
            record.display_name = title

    @api.depends("approval_row_id")
    def _compute_approval(self):
        for record in self:
            rec = record._approval_row() if self.env.user._is_system() else self._pairings()
            record.has_approval = bool(rec)
            record.approval_html = record._render_approval(rec) if rec else False

    @api.depends("connected_row_id")
    def _compute_connected(self):
        for record in self:
            rec = record._connected_row() if self.env.user._is_system() else self._pairings()
            record.is_connected = bool(rec)
            record.connected_html = record._render_connected(rec) if rec else False

    @api.depends("owner_user_id")
    def _compute_owner_is_admin(self):
        for record in self:
            record.owner_is_admin = record._is_admin_user(record.owner_user_id)

    @api.model
    def _is_admin_user(self, user):
        """The connector owner is an Odoo Settings administrator: the wizard
        suggests a dedicated Odoo user for STYD instead."""
        user = user.sudo().exists() if user else user
        return bool(user) and bool(user.has_group("base.group_system"))

    # -- what the screen shows ----------------------------------------------------
    def _page_values(self):
        """The screen's texts (in the user's language) and states."""
        is_admin = self.env.user._is_system()
        lang = self._lang()
        say = text_mod.say
        enabled = executor_mod._truthy(
            executor_mod.icp_get(self.env["ir.config_parameter"].sudo(), executor_mod.ICP_ENABLED, "False"))
        code = self._visible_code()
        key, watch = self._poll_state() if is_admin else ("", False)
        waiting = bool(self._waiting_pairing())
        stale = self._stale_pairings()
        # Step 0 only while the Bridge is off: a fresh install starts there.
        current = 0 if not enabled else (3 if waiting else (2 if code else 1))
        keys = (("page_step_bridge",) if not enabled else ()) + (
            "page_step_code", "page_step_styd", "page_step_approve")
        first = 0 if not enabled else 1
        steps = Markup("").join(
            (Markup('<li class="mb-1"><strong>%s</strong></li>') if n == current else Markup('<li class="mb-1">%s</li>'))
            % say(step, lang)
            for n, step in enumerate(keys, first))
        return {
            "page_title": say("page_title", lang),
            "pair_code": code or False,
            "has_pair_code": bool(code),
            "intro_html": Markup('<p class="text-muted mb-2">%s</p>') % say("page_intro", lang),
            "steps_html": Markup('<ol start="%s" class="mb-2" style="font-size: 1.15rem;">%s</ol>') % (first, steps),
            "code_title_html": Markup('<h3 class="mb-1">%s</h3>') % say("page_code_title", lang),
            "code_note_html": Markup('<p class="mb-1">%s</p><p class="mb-0"><strong>%s</strong></p>') % (
                say("page_code_wait", lang), say("page_code_never_share", lang)),
            "owner_admin_html": Markup("<p class='mb-0'>%s</p>") % say("page_owner_admin", lang),
            "poll_key": key,
            "poll_watch": watch,
            "pairings_html": self._render_pairings() if is_admin else Markup(""),
            "bridge_enabled": enabled,
            "stale_html": self._render_stale(stale) if stale else False,
            "has_stale": bool(stale),
        }

    def _visible_code(self):
        """The code from the action that showed it, while its own pair session still
        waits for it: gone once it is typed (paired), cancelled, replaced or expired."""
        code = self.env.context.get("styd_pair_code") or ""
        attempt = self.env.context.get("styd_pair_attempt") or ""
        if not code or not isinstance(attempt, str) or not attempt or not self.env.user._is_system():
            return ""
        row = self._pairings().search([("state", "=", "pending"), ("pair_attempt", "=", attempt)], limit=1)
        if not row or not row.pair_expires_at or row.pair_expires_at <= fields.Datetime.now():
            return ""
        return code

    @api.model
    def _poll_state(self):
        """(key, watch). ``key`` names what the screen shows (codes waiting or
        expired, pairings waiting for approval, connected pairings); ``watch`` is
        true while a code or an approval waits."""
        Pairing = self._pairings()
        db = Pairing._current_database()
        now = fields.Datetime.now()
        parts, watch = [], False
        for p in Pairing.search([("state", "in", ("pending", "waiting_approval", "active"))], order="id"):
            if p.state == "pending":
                live = bool(p.pair_expires_at and p.pair_expires_at > now)
                watch = watch or live
                parts.append("p%d%s" % (p.id, "" if live else "x"))
            elif p._database_matches(db):
                watch = watch or p.state == "waiting_approval"
                parts.append("%s%d" % ("w" if p.state == "waiting_approval" else "a", p.id))
        return ",".join(parts), watch

    def _waiting_pairing(self):
        """The newest pairing waiting for an admin's approval (this database's)."""
        if not self.env.user._is_system():
            return self._pairings()
        db = self._pairings()._current_database()
        for rec in self._pairings().search([("state", "=", "waiting_approval")], order="id desc"):
            if rec._database_matches(db):
                return rec
        return self._pairings()

    def _connected_pairing(self):
        """The newest approved pairing of this database that STYD knows (one STYD
        does not know is never shown as connected: see ``_stale_pairings``)."""
        if not self.env.user._is_system():
            return self._pairings()
        db = self._pairings()._current_database()
        for rec in self._pairings().search([("state", "=", "active")], order="id desc"):
            if rec._database_matches(db) and not rec._is_broken():
                return rec
        return self._pairings()

    def _stale_pairings(self):
        """Approved pairings of this database that do not work (STYD does not know
        them, or the module is too old): shown as a warning."""
        if not self.env.user._is_system():
            return self._pairings()
        db = self._pairings()._current_database()
        return self._pairings().search([("state", "=", "active")], order="id desc").filtered(
            lambda p: p._database_matches(db) and p._is_broken())

    def _approval_row(self):
        self.ensure_one()
        rec = self._pairings().browse(self.approval_row_id).exists() if self.approval_row_id else self._pairings()
        return rec if rec and rec.state == "waiting_approval" else self._pairings()

    def _connected_row(self):
        self.ensure_one()
        rec = self._pairings().browse(self.connected_row_id).exists() if self.connected_row_id else self._pairings()
        return rec if rec and rec.state == "active" and not rec._is_broken() else self._pairings()

    def _render_approval(self, rec):
        """The request, at the top of the screen: who wants to connect."""
        lang = self._lang()
        who = text_mod.claimant(rec.claimant_email, rec.claimant_email_domain)
        html = Markup('<h3 class="mb-1">%s</h3>') % text_mod.say(
            "page_request", lang, name=text_mod.delink(rec.workspace_label or "-"), who=who)
        html += Markup('<p class="mb-1">%s</p>') % text_mod.say("page_request_note", lang)
        html += Markup('<p class="text-muted small mb-0">%s</p>') % text_mod.say(
            "page_request_ref", lang, ref=rec.workspace_ref or "-", time=self._local_time(rec.paired_at))
        # Why it was not approved automatically (the same verified email).
        why = AUTO_BLOCKER_TEXT.get(rec._auto_approve_blocker())
        if why:
            html += Markup('<p class="text-muted small mb-0">%s</p>') % text_mod.say(why, lang)
        return html

    def _render_stale(self, recs):
        lang = self._lang()
        html = Markup("")
        for rec in recs:
            name = text_mod.delink(rec.workspace_label or rec.pairing_id or "-")
            if rec.status_code == "not_paired":
                html += Markup('<p class="mb-1"><strong>%s</strong></p>') % text_mod.say("page_stale", lang, name=name)
            else:  # another database holds it, the module is too old, a copy
                html += Markup('<p class="mb-1"><strong>%s</strong>: %s</p>') % (name, self._status_text(rec))
        html += Markup('<p class="mb-0">%s</p>') % text_mod.say("page_stale_next", lang)
        return html

    def _render_connected(self, rec):
        lang = self._lang()
        html = Markup('<h3 class="mb-1">%s</h3>') % text_mod.say(
            "page_connected", lang, name=text_mod.delink(rec.workspace_label or rec.pairing_id or "-"),
            time=self._local_time(rec.approved_at or rec.paired_at))
        if rec.approved_how == "auto":
            html += Markup('<p class="mb-0">%s</p>') % text_mod.say("page_connected_auto", lang)
        status = self._status_text(rec)
        if status != _("Connected."):
            html += Markup('<p class="text-muted mb-0">%s</p>') % status
        return html

    def _status_text(self, p):
        now = fields.Datetime.now()
        if p.state == "pending":
            if p.status_code and p.status_code not in ("pairing",):
                return _("Pairing failed (%s). Show a new code.", p.status_code)
            if p.pair_expires_at and p.pair_expires_at < now:
                return _("The code expired. Show a new code.")
            return _("Waiting for the code to be typed in STYD (until %s UTC).",
                     fields.Datetime.to_string(p.pair_expires_at) if p.pair_expires_at else "?")
        if p.state == "revoked":
            return _("Unpaired. Pair again to reconnect.")
        if p.state in ("active", "waiting_approval") and not p._database_matches():
            return _("This database is a copy of the paired one, so it does not connect. "
                     "In a test copy, unpair it. If this is the paired database itself (moved to "
                     "another server), unpair it and pair again.")
        if p.state == "waiting_approval":
            return _("Waiting for your approval (Approve or Refuse at the top).")
        code = p.status_code or ""
        if code == "not_paired":
            if p.status_since and now - p.status_since > NOT_PAIRED_ALERT:
                return _("STYD does not know this pairing. Unpair it and pair again.")
            return _("STYD did not recognise this pairing; retrying every 10 minutes.")
        if code in ("module_too_old", "protocol_unsupported"):
            return _("Update the Bridge from the Odoo Apps store.")
        if code == "pairing_moved":
            return _("STYD has this pairing for another database: this one was copied or moved, so it "
                     "does not connect. Unpair it here, then pair again if this database should answer STYD.")
        if code in ("ok", "paired"):
            return _("Connected.")
        return _("Connecting (%s).", code or "starting")

    def _render_pairings(self):
        rows = []
        for p in self._pairings().search([], order="id desc"):
            rows.append(Markup("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>") % (
                p.workspace_label or (p.pairing_id or "-"),
                dict(p._fields["state"].selection).get(p.state),
                fields.Datetime.to_string(p.last_seen_at) + " UTC" if p.last_seen_at else "-",
                self._status_text(p),
            ))
        if not rows:
            return Markup("<p class='text-muted'>%s</p>") % _("No pairing yet.")
        head = Markup("<thead><tr><th>%s</th><th>%s</th><th>%s</th><th>%s</th></tr></thead>") % (
            _("STYD workspace"), _("State"), _("Last contact"), _("Status"))
        return Markup("<table class='table table-sm'>") + head + Markup("<tbody>") + Markup("").join(rows) \
            + Markup("</tbody></table>")

    def _reopen(self, code=None, attempt=None):
        view_id = self.env.ref("styd_odoo_bridge.view_styd_bridge_channel_wizard_form").id
        action = {
            "type": "ir.actions.act_window",
            # The menu's own action: the address shows it, not the model's technical name.
            "id": self.env.ref(discuss_mod.PAIRING_ACTION_XMLID).id,
            "name": text_mod.say("page_title", self._lang()),
            "res_model": self._name,
            "view_mode": "form",
            "view_id": view_id,
            # Complete for the web client also when it comes from poll_pairing
            # (a button's answer is completed by Odoo, a plain call's is not).
            "views": [[view_id, "form"]],
            # One screen, not a breadcrumb per click.
            "target": "main",
        }
        if code:
            action["context"] = {"styd_pair_code": code, "styd_pair_attempt": attempt or ""}
        return action

    def _selected(self, states):
        self.ensure_one()
        if not self.pairing_choice:
            raise UserError(_("Choose a pairing first."))
        rec = self._pairings().browse(int(self.pairing_choice)).exists()
        if not rec or rec.state not in states:
            raise UserError(_("This pairing cannot do that in its current state."))
        return rec

    # -- the screen refreshes itself ------------------------------------------------
    @api.model
    def poll_pairing(self, key=None):
        """Asked every few seconds by the screen while a code or an approval waits.
        Reads pairing states only. When what the screen shows changed: the action
        to reload it (the screen keeps its code only while that code still waits)."""
        self._check_admin()
        current, watch = self._poll_state()
        if isinstance(key, str) and key != current:
            return {"reload": self._reopen(), "watch": watch}
        return {"reload": False, "watch": watch, "interval_s": POLL_INTERVAL_S}

    # -- buttons ----------------------------------------------------------------
    def action_refresh(self):
        self._check_admin()
        return self._reopen()

    def action_enable_bridge(self):
        """Step 0: switch the Bridge on (what Connection Setup and Settings do)."""
        self._check_admin()
        self.env["styd.odoo.bridge.service"]._icp_set(executor_mod.ICP_ENABLED, "True")
        _logger.info("STYD channel: Bridge switched on from the pairing screen by uid %s", self.env.uid)
        self.env["styd.odoo.bridge.channel"]._ensure_channel_soon()
        return self._reopen()

    def action_show_code(self):
        """Make a code, open a pair session in the background, show the code once."""
        self.ensure_one()
        self._check_admin()
        if not executor_mod._truthy(
                executor_mod.icp_get(self.env["ir.config_parameter"].sudo(), executor_mod.ICP_ENABLED, "False")):
            raise UserError(_("Enable the Bridge first (Connection Setup or Settings)."))
        owner = self.owner_user_id or self.env.user
        check_owner(owner)
        hub, settings = hub_from_settings(self.env)
        Pairing = self._pairings()
        # One pending code at a time: an older pair session sees its row gone and stops.
        Pairing.search([("state", "=", "pending")]).unlink()
        code = proto.new_pair_code()
        db = Pairing._current_database()
        row = Pairing.create({
            "state": "pending",
            "owner_uid": owner.id,
            # Who showed the code: approved automatically only for them.
            "requested_uid": self.env.uid,
            # The pairing belongs to this database: a copy never streams.
            "db_uuid": db["db_uuid"],
            "db_create_date": db["db_create_date"],
            "pair_attempt": secrets.token_hex(8),
            "pair_expires_at": fields.Datetime.now() + datetime.timedelta(seconds=proto.PAIR_CODE_LIFE_S),
            "status_code": "pairing",
            "status_since": fields.Datetime.now(),
        })
        info = {
            "module_version": channel.module_version(),
            "odoo_series": channel.odoo_series(),
            "db_uuid": settings["db_uuid"],
            # STYD refuses a pair message whose names are over 128 characters.
            "db_name": (self.env.cr.dbname or "")[:PAIR_LABEL_MAX],
            "company_name": (owner.company_id.name or "")[:PAIR_LABEL_MAX],
            "public_url": settings.get("public_url"),
        }
        dbname, row_id, code_hash = self.env.cr.dbname, row.id, proto.pair_code_hash(code)
        # Start only once the row is committed (the thread reads it).
        self.env.cr.postcommit.add(lambda: start_pair_thread(dbname, row_id, code_hash, owner.id, hub, info))
        return self._reopen(code=proto.format_pair_code(code), attempt=row.pair_attempt)

    def action_approve(self):
        """Approve the pairing shown in the form: STYD may read from now on."""
        self.ensure_one()
        self._check_admin()
        rec = self._approval_row()
        if not rec or not rec._database_matches():
            raise UserError(_("This pairing is no longer waiting for approval. Reload the page."))
        rec._approve(self.env.uid, "page")
        self.env["styd.odoo.bridge.channel"]._ensure_channel_soon()
        return self._reopen()

    def action_refuse(self):
        """Refuse the pairing shown in the form: unpaired on both sides."""
        self.ensure_one()
        self._check_admin()
        rec = self._approval_row()
        if not rec:
            raise UserError(_("This pairing is no longer waiting for approval. Reload the page."))
        unpair(self.env, rec, "refused", self.env.uid)
        return self._reopen()

    def action_disconnect(self):
        """Disconnect the connected pairing shown in the form (unpaired on both sides)."""
        self.ensure_one()
        self._check_admin()
        rec = self._connected_row()
        if not rec:
            raise UserError(_("This pairing is no longer connected. Reload the page."))
        unpair(self.env, rec, "admin", self.env.uid)
        return self._reopen()

    def _unpair(self, rec, reason):
        unpair(self.env, rec, reason, self.env.uid)

    # -- after the code was typed ---------------------------------------------------
    @api.model
    def _after_paired(self, rec):
        """The hub confirmed the pairing (``rec`` waits for approval). Approved at
        once when STYD sent the typer's verified email and it is the email (or
        login) of the administrator who showed the code; in every other case (no
        email, another email, an older STYD) that administrator approves it."""
        blocker = rec._auto_approve_blocker()
        if not blocker:
            rec._approve(rec.requested_uid, "auto")
            self._notify_auto_approved(rec)
            return "approved"
        if blocker in AUTO_BLOCKER_DETAIL:
            # The access log says why an administrator has to approve it.
            rec._audit("auto_approve", "denied", "auto_" + blocker, AUTO_BLOCKER_DETAIL[blocker], rec.requested_uid)
        self._notify_waiting(rec)
        return "waiting"

    def _bot_post(self, user, body):
        """One message from the assistant in ``user``'s chat with it. Never raises."""
        Question = self.env["styd.discuss.question"].sudo()
        try:
            with self.env.cr.savepoint():
                if not Question._bot():
                    return False
                Question._post_bot(Question._bot_chat(user), body)
                return True
        except Exception:
            _logger.warning("STYD channel: could not post a pairing message in Discuss")
            return False

    @api.model
    def _notify_auto_approved(self, rec):
        user = rec._requester()
        if not user:
            return 0
        who = text_mod.claimant(rec.claimant_email, rec.claimant_email_domain)
        url = discuss_mod.screen_url(self.env, discuss_mod.PAIRING_ACTION_XMLID)
        return int(self._bot_post(user, text_mod.pairing_auto_approved_line(user.lang, rec.workspace_label, who, url)))

    @api.model
    def _notify_waiting(self, rec):
        """A pairing waits for approval. The administrator who showed the code gets
        the request in their chat with the assistant, with Approve and Refuse
        buttons (a one-time token, for them only). When that administrator is
        unknown (a code shown before 0.11.1) or no longer one, every Odoo Settings
        administrator gets the line with the pairing screen's button. Never raises.
        Returns how many were told."""
        user = rec._requester()
        if user:
            token = secrets.token_urlsafe(32)
            rec.decision_token_hash = rec._token_hash(token)
            who = text_mod.claimant(rec.claimant_email, rec.claimant_email_domain)
            body = text_mod.pairing_request_line(user.lang, rec.workspace_label, who,
                                                 decide_url(rec, token, "approve"), decide_url(rec, token, "refuse"))
            return int(self._bot_post(user, body))
        group = self.env.ref("base.group_system", raise_if_not_found=False)
        if not group:
            return 0
        admins = self.env["res.users"].sudo().search(
            [("share", "=", False), ("id", "!=", SUPERUSER_ID)]).filtered(lambda u: u.has_group("base.group_system"))
        url = discuss_mod.screen_url(self.env, discuss_mod.PAIRING_ACTION_XMLID)
        sent = 0
        for admin in admins:
            sent += self._bot_post(admin, text_mod.pairing_waiting_line(
                admin.lang, rec.workspace_label, rec.workspace_ref, rec.claimant_email_domain, url))
        return sent

    @api.model
    def _decide_from_discuss(self, row_id, token, decision):
        """Approve or Refuse from the buttons of a request in Discuss, by the
        logged-in user. Acts only for the administrator the request was posted
        to, with its one-time token, while the pairing still waits; anything else
        changes nothing. Returns what happened."""
        if not self.env.user._is_system():
            return "not_admin"
        if decision not in ("approve", "refuse"):
            return "bad_request"
        try:
            row_id = int(row_id)
        except (TypeError, ValueError):
            return "bad_request"
        rec = self._pairings().browse(row_id).exists()
        if not rec or rec.state != "waiting_approval" or rec.requested_uid != self.env.uid \
                or not rec._token_matches(token) or not rec._database_matches():
            return "stale"
        if decision == "approve":
            rec._approve(self.env.uid, "discuss")
            self.env["styd.odoo.bridge.channel"]._ensure_channel_soon()
            return "approved"
        unpair(self.env, rec, "refused", self.env.uid)
        return "refused"

    def action_cancel_code(self):
        self._check_admin()
        self._pairings().search([("state", "=", "pending")]).unlink()
        return self._reopen()

    def action_unpair(self):
        """Send the signed unpair event, then delete the secret and stop the stream."""
        self._check_admin()
        rec = self._selected(("active", "waiting_approval"))
        unpair(self.env, rec, "admin", self.env.uid)
        return self._reopen()

    def action_rotate(self):
        """Ask STYD for a new secret; it arrives signed down the stream."""
        self._check_admin()
        rec = self._selected(("active",))
        hub, _settings = hub_from_settings(self.env)
        status, data = send_event(hub, rec._snapshot(), {"t": "event", "kind": "rotate_request"})
        if status != 200:
            raise UserError(_("STYD did not accept the request (%s). Try again later.",
                              (data or {}).get("code") or status or _("no answer")))
        return self._reopen()

    def action_forget(self):
        self._check_admin()
        self._selected(("revoked",)).unlink()
        return self._reopen()
