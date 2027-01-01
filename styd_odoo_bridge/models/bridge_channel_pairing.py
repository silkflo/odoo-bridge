"""Storage of the outbound channel: pairings (with their secret) and seen request ids.

Neither model has an access row, on purpose (Odoo 20's ``ir.access`` has no
row that grants nothing, and Odoo 20 no longer warns about a model without
one): no group can read them through the ORM, the web client or XML-RPC. Only module code reads them, with
``sudo()``. Admins see a pairing's label, state and last contact through the
channel wizard, which copies those fields (never the secret) into its own form.
"""

import datetime
import hashlib
import hmac
import logging
import time

from odoo import SUPERUSER_ID, api, fields, models
from odoo.tools import email_normalize

from . import bridge_channel_protocol as proto

_logger = logging.getLogger(__name__)

# States the leader streams (a pairing waiting for approval refuses every request).
STREAM_STATES = ("active", "waiting_approval")
# Channel conditions under which an approved pairing does not work (STYD does not
# know it, another database holds it, the module is too old, a copy).
BROKEN_STATUS = ("not_paired", "pairing_moved", "module_too_old", "protocol_unsupported", "database_copied")
# The Bridge's own scheduled jobs (data/ir_cron_channel.xml, data/discuss_data.xml).
OWN_JOBS = ("styd_odoo_bridge.ir_cron_styd_bridge_channel_keeper", "styd_odoo_bridge.ir_cron_styd_discuss")
# Settings > Speak To Your Database > Workspace answering in Discuss (a pairing id).
ICP_DISCUSS_PAIRING = "styd_odoo_bridge.discuss_pairing_id"


def _param(env):
    """The chosen "Workspace answering in Discuss" (a pairing id, or "")."""
    icp = env["ir.config_parameter"].sudo()
    value = icp.get_str(ICP_DISCUSS_PAIRING) if hasattr(icp, "get_str") else icp.get_param(ICP_DISCUSS_PAIRING)
    return (value or "").strip()


def _set_param(env, value):
    icp = env["ir.config_parameter"].sudo()
    # ``set_str`` since Odoo 20 (``set_param`` before).
    return icp.set_str(ICP_DISCUSS_PAIRING, value) if hasattr(icp, "set_str") \
        else icp.set_param(ICP_DISCUSS_PAIRING, value)


class StydOdooBridgePairing(models.Model):
    _name = "styd.odoo.bridge.pairing"
    _description = "Speak To Your Database outbound channel pairing"
    _order = "id desc"
    _rec_name = "workspace_label"

    pairing_id = fields.Char(index=True, copy=False, readonly=True)
    state = fields.Selection(
        selection=[
            ("pending", "Waiting for the code"),
            ("waiting_approval", "Waiting for your approval"),
            ("active", "Paired"),
            ("revoked", "Unpaired"),
        ],
        default="pending",
        required=True,
        index=True,
    )
    workspace_label = fields.Char(readonly=True)
    # Shown to the admin before they approve the pairing (sent by STYD in ``paired``).
    workspace_ref = fields.Char(string="STYD workspace id", readonly=True, copy=False)
    claimant_email_domain = fields.Char(readonly=True, copy=False,
                                        help="Email domain of the STYD user who typed the code.")
    # Sent by STYD only once it verified it; missing from older STYD versions.
    claimant_email = fields.Char(readonly=True, copy=False,
                                 help="Verified email of the STYD user who typed the code.")
    # The Odoo administrator who showed the code: the only user a pairing may be
    # approved automatically for, and the one asked in Discuss.
    requested_uid = fields.Integer(string="Code shown by (uid)", readonly=True, copy=False)
    approved_at = fields.Datetime(copy=False)
    approved_uid = fields.Integer(copy=False)
    approved_how = fields.Selection(
        selection=[("auto", "Automatically (same verified email)"), ("page", "On the pairing screen"),
                   ("discuss", "From Discuss")],
        copy=False, readonly=True)
    # Hash of the one-time token behind the Approve / Refuse buttons posted in
    # Discuss (the token itself is only in that message). Cleared once used.
    decision_token_hash = fields.Char(copy=False, prefetch=False)
    # The database this pairing belongs to (recorded when the code is shown). A
    # copy of the database (another uuid or creation date) never streams.
    db_uuid = fields.Char(copy=False, readonly=True)
    db_create_date = fields.Char(copy=False, readonly=True)
    owner_uid = fields.Integer(
        string="Reporting user uid",
        help="Odoo user id STYD sends for members not linked to an Odoo user, and the "
             "only uid the owner-only reads (directory, snapshot, capabilities) run for.",
    )

    # Secrets: never shown, never logged, never in ir.config_parameter.
    secret = fields.Char(copy=False, prefetch=False)
    pending_secret = fields.Char(copy=False, prefetch=False)
    pending_rotation_id = fields.Char(copy=False)
    previous_secret = fields.Char(copy=False, prefetch=False)
    previous_secret_until = fields.Datetime(copy=False)

    # Pair session (state "pending"): the code itself lives only in memory.
    pair_attempt = fields.Char(index=True, copy=False)
    pair_expires_at = fields.Datetime(copy=False)
    ack_confirmed = fields.Boolean(
        copy=False,
        help="The hub confirmed the proof of possession (pair_done).",
    )

    paired_at = fields.Datetime(copy=False)
    revoked_at = fields.Datetime(copy=False)
    revoked_reason = fields.Char(copy=False)
    last_seen_at = fields.Datetime(string="Last contact with STYD", copy=False)
    status_code = fields.Char(copy=False, help="Last channel condition, e.g. ok, not_paired, module_too_old.")
    status_since = fields.Datetime(copy=False)
    clock_offset_ms = fields.Integer(copy=False, help="STYD's clock minus this server's clock, last measured.")

    _pairing_id_unique = models.Constraint("unique(pairing_id)", "A pairing id is stored once.")

    # ------------------------------------------------------------------
    # Helpers used by the channel (always on a sudo recordset)
    # ------------------------------------------------------------------
    def _accepted_secrets(self, now=None):
        """Secrets an envelope from the hub may be signed with right now."""
        self.ensure_one()
        now = now or fields.Datetime.now()
        out = [self.secret, self.pending_secret]
        if self.previous_secret and self.previous_secret_until and self.previous_secret_until > now:
            out.append(self.previous_secret)
        return [s for s in out if s]

    def _snapshot(self):
        """Plain values the channel threads keep (no ORM record crosses threads)."""
        self.ensure_one()
        return {
            "id": self.id,
            "state": self.state,
            "pair_attempt": self.pair_attempt,
            "pairing_id": self.pairing_id,
            "owner_uid": self.owner_uid,
            "workspace_label": self.workspace_label,
            "secret": self.secret,
            "pending_secret": self.pending_secret,
            "pending_rotation_id": self.pending_rotation_id,
            "previous_secret": self.previous_secret,
            "previous_secret_until": self.previous_secret_until,
            "clock_offset_ms": self.clock_offset_ms or 0,
        }

    @api.model
    def _streamable_domain(self, states=STREAM_STATES):
        """Pairings the leader streams: the hub confirmed the ack, or the ack
        went out long enough ago that a crash between storing and pair_done must
        not leave the pairing unused (section 5.3). A pairing waiting for the
        admin's approval streams too: it answers every request with
        ``pairing_not_approved``. Only pairings of THIS database (see
        ``_current_database``)."""
        grace = fields.Datetime.now() - datetime.timedelta(seconds=60)
        db = self._current_database()
        return [
            ("state", "in", list(states)),
            ("pairing_id", "!=", False),
            ("secret", "!=", False),
            ("db_uuid", "=", db["db_uuid"] or "-"),
            ("db_create_date", "=", db["db_create_date"] or "-"),
            "|", ("ack_confirmed", "=", True), ("paired_at", "<", grace),
        ]

    @api.model
    def _approved_domain(self):
        """Streamable pairings an admin approved: the only ones Discuss uses."""
        return self._streamable_domain(states=("active",))

    @api.model
    def _current_database(self):
        """This database's uuid and creation date, read from the table (not the
        per-process parameter cache). Odoo gives a duplicated database new ones."""
        self.env.cr.execute(
            "SELECT key, value FROM ir_config_parameter WHERE key IN ('database.uuid', 'database.create_date')")
        raw = dict(self.env.cr.fetchall())
        return {"db_uuid": raw.get("database.uuid") or "", "db_create_date": raw.get("database.create_date") or ""}

    def _database_matches(self, db=None):
        self.ensure_one()
        db = db or self._current_database()
        return bool(self.db_uuid) and bool(self.db_create_date)             and self.db_uuid == db["db_uuid"] and self.db_create_date == db["db_create_date"]

    @api.model
    def _mark_copied(self):
        """Pairings recorded for another database: never streamed; the wizard says
        what to do. Returns them."""
        db = self._current_database()
        rows = self.search([("state", "in", list(STREAM_STATES))]).filtered(lambda p: not p._database_matches(db))
        todo = rows.filtered(lambda p: p.status_code != "database_copied")
        if todo:
            todo.write({"status_code": "database_copied", "status_since": fields.Datetime.now()})
            _logger.warning("STYD channel: %s pairing(s) belong to another database (copy); not connected", len(todo))
        return rows

    # ------------------------------------------------------------------
    # one pairing per STYD workspace (0.11.2)
    # ------------------------------------------------------------------
    def _is_broken(self):
        """STYD does not know this pairing, or it cannot work here: never shown as
        connected."""
        self.ensure_one()
        return (self.status_code or "") in BROKEN_STATUS

    def _same_workspace(self, other):
        """``other`` is a pairing of the same STYD workspace as this one. The
        workspace id STYD sends decides. A row without one (an older STYD) matches
        on the workspace name only when it does not work anyway (unpaired, or STYD
        does not know it): a working pairing is never taken for another one."""
        self.ensure_one()
        if self.workspace_ref and other.workspace_ref:
            return self.workspace_ref == other.workspace_ref
        name = (self.workspace_label or "").strip()
        if not name or name != (other.workspace_label or "").strip():
            return False
        return other.state == "revoked" or other._is_broken()

    def _retire_replaced(self):
        """This pairing was just approved: every OLDER row of the same STYD workspace
        (a restore or a new pairing of that workspace) is removed, with one access
        log row each. Nothing is sent to STYD (it already dropped the old pairing
        when the connection was archived or restored). Returns how many."""
        self.ensure_one()
        if self.state != "active":
            return 0
        older = self.search([("id", "<", self.id), ("state", "in", ("waiting_approval", "active", "revoked"))])
        retired = older.filtered(lambda p: self._same_workspace(p))
        chosen = _param(self.env)
        for old in retired:
            old._audit("retire", "denied", "replaced",
                       "replaced by a newer pairing of the same STYD workspace (%s)" % self.pairing_id)
            _logger.info("STYD channel: pairing %s retired, replaced by %s", old.pairing_id, self.pairing_id)
            if chosen and chosen == old.pairing_id:
                _set_param(self.env, self.pairing_id)
        retired.unlink()
        self._sync_discuss_pairing()
        return len(retired)

    @api.model
    def _retire_duplicates(self):
        """Upgrade to 0.11.2: for each approved pairing of this database, newest
        first, the older rows of the same workspace are removed (see
        ``_retire_replaced``). Rows of other workspaces stay. Returns how many."""
        count = 0
        db = self._current_database()
        for rec in self.search([("state", "=", "active")], order="id desc"):
            if rec.exists() and rec._database_matches(db):
                count += rec._retire_replaced()
        self._sync_discuss_pairing()
        return count

    def _workspace_key(self):
        self.ensure_one()
        name = (self.workspace_label or "").strip()
        return self.workspace_ref or ("name:%s" % name if name else "id:%s" % self.pairing_id)

    @api.model
    def _discuss_workspaces(self):
        """The approved pairings Discuss may ask through: one per STYD workspace
        (its newest approved pairing that works, else its newest)."""
        rows = self.search(self._approved_domain(), order="id desc")
        healthy = rows.filtered(lambda p: not p._is_broken())
        out, seen = self.browse(), set()
        for p in healthy + (rows - healthy):
            key = p._workspace_key()
            if key not in seen:
                seen.add(key)
                out |= p
        return out

    @api.model
    def _discuss_pairing(self, ref=None):
        """The pairing Discuss asks through: the workspace chosen in Settings while
        it is approved, else the only workspace's; None when several workspaces are
        approved and none of them is chosen."""
        if ref is None:
            ref = _param(self.env)
        workspaces = self._discuss_workspaces()
        if ref:
            chosen = self.search([("pairing_id", "=", ref)] + self._approved_domain(), limit=1)
            if chosen:
                key = chosen._workspace_key()
                return workspaces.filtered(lambda p: p._workspace_key() == key)[:1] or chosen
        return workspaces if len(workspaces) == 1 else None

    @api.model
    def _sync_discuss_pairing(self):
        """Keep "Workspace answering in Discuss" right: the only approved workspace
        when there is one; emptied when the chosen one is gone and several remain."""
        ref = _param(self.env)
        pairing = self._discuss_pairing(ref)
        value = pairing.pairing_id if pairing else ""
        if value != ref:
            _set_param(self.env, value)
        return value

    # ------------------------------------------------------------------
    # approval (automatic on the same verified email, or by an administrator)
    # ------------------------------------------------------------------
    def _requester(self):
        """The Odoo administrator who showed the code, while they still are one
        (active, internal, Settings administrator); else an empty recordset."""
        self.ensure_one()
        Users = self.env["res.users"].sudo()
        user = Users.browse(self.requested_uid).exists() if self.requested_uid else Users
        if not user or user.id == SUPERUSER_ID or not user.active or user.share \
                or not user.has_group("base.group_system"):
            return Users
        return user

    def _same_verified_email(self):
        """The automatic approval rule. STYD sent the verified email of the person
        who typed the code, and it is exactly (case-insensitive) the email or the
        login of the administrator who showed the code. Only for a pairing waiting
        for approval, acknowledged by the hub, of this database."""
        self.ensure_one()
        return not self._auto_approve_blocker()

    def _auto_approve_blocker(self):
        """Why this pairing is not approved automatically, or "" when it is:
        ``no_email`` (STYD sent no verified email for the person who typed the
        code), ``not_requester`` (whoever showed the code is no longer an Odoo
        administrator), ``other_email`` (another email than theirs), ``state``."""
        self.ensure_one()
        if self.state != "waiting_approval" or not self.ack_confirmed or not self._database_matches():
            return "state"
        email = (self.claimant_email or "").strip().lower()
        if not email:
            return "no_email"
        user = self._requester()
        if not user:
            return "not_requester"
        theirs = {(email_normalize(user.email or "") or (user.email or "").strip()).lower(),
                  (user.login or "").strip().lower()} - {""}
        return "" if email in theirs else "other_email"

    def _approve(self, uid, how):
        """Approved (``how``: auto, page or discuss): STYD may read from now on.
        One row in the access log."""
        self.ensure_one()
        now = fields.Datetime.now()
        self.write({
            "state": "active",
            "approved_at": now,
            "approved_uid": uid,
            "approved_how": how,
            "decision_token_hash": False,
            "status_code": "paired",
            "status_since": now,
        })
        detail = {
            "auto": "approved automatically: same verified email",
            "page": "approved by an administrator on the pairing screen",
            "discuss": "approved by an administrator from Discuss",
        }[how]
        self._audit("approve", "granted", "approved_auto" if how == "auto" else "approved", detail, uid)
        _logger.info("STYD channel: pairing %s approved (%s) for uid %s", self.pairing_id, how, uid)
        # A restore or a new pairing of the same workspace: the older rows go.
        self._retire_replaced()
        self._wake_neutralized_jobs()

    def _wake_neutralized_jobs(self):
        """0.14: Odoo switches every scheduled job off in a neutralized copy, and they stay off,
        as on Odoo 16 to 19. One reason to do otherwise, on Odoo 20 only: the job simulation, whose
        class works on such a copy and needs the line to stay up. Where it is installed and
        somebody has just paired the copy, the Bridge's own two jobs (the channel's keeper, the
        Discuss assistant) are switched on again, and only those two. Never without a person's
        action. On an ordinary database a job an administrator switched off stays off. Never
        raises. Returns the jobs switched on."""
        from . import bridge_scene as scene_mod
        woken = self.env["ir.cron"].sudo()
        if scene_mod.CARRIER not in self.env:
            return woken
        icp = self.env["ir.config_parameter"].sudo()
        # (``get_bool`` since Odoo 20.)
        neutralized = icp.get_bool("database.is_neutralized") if hasattr(icp, "get_bool") \
            else str(icp.get_param("database.is_neutralized") or "").lower() in ("true", "1")
        if not neutralized:
            return woken
        try:
            with self.env.cr.savepoint():
                for xmlid in OWN_JOBS:
                    job = self.env.ref(xmlid, raise_if_not_found=False)
                    if job and not job.sudo().active:
                        job.sudo().active = True
                        job.sudo()._trigger()
                        woken |= job.sudo()
            if woken:
                _logger.info("STYD channel: neutralized copy paired by a person: %d job(s) of the Bridge switched "
                             "on", len(woken))
        except Exception:
            _logger.warning("STYD channel: could not switch the Bridge's jobs on in this copy", exc_info=True)
        return woken

    def _audit(self, op, outcome, reason_code, detail, uid=0):
        """One access log row for a pairing decision (never a secret)."""
        self.ensure_one()
        self.env["styd.odoo.bridge.access.log"].sudo().create({
            "endpoint": "pairing:%s" % op,
            "method": "PAIRING",
            "outcome": outcome,
            "reason_code": reason_code,
            "http_status": 0,
            "member_uid": uid or 0,
            "pairing_ref": self.pairing_id,
            "detail": detail,
        })

    @api.model
    def _token_hash(self, token):
        return hashlib.sha256(("styd-bridge-decide-v1\n%s" % token).encode("utf-8")).hexdigest()

    def _token_matches(self, token):
        self.ensure_one()
        if not self.decision_token_hash or not isinstance(token, str) or not token:
            return False
        return hmac.compare_digest(self.decision_token_hash, self._token_hash(token))

    def _revoke(self, reason):
        """Unpaired (either side): drop every secret, keep the row to show "pair again"."""
        self.write({
            "state": "revoked",
            "approved_at": False,
            "decision_token_hash": False,
            "secret": False,
            "pending_secret": False,
            "pending_rotation_id": False,
            "previous_secret": False,
            "previous_secret_until": False,
            "revoked_at": fields.Datetime.now(),
            "revoked_reason": reason,
            "status_code": "revoked",
            "status_since": fields.Datetime.now(),
        })
        self._sync_discuss_pairing()

    @api.autovacuum
    def _gc_expired_pair_sessions(self):
        """Pending rows whose 15 minutes passed (the thread normally removes them)."""
        stale = self.sudo().search([
            ("state", "=", "pending"),
            ("pair_expires_at", "<", fields.Datetime.now() - datetime.timedelta(minutes=5)),
        ])
        stale.unlink()


class StydOdooBridgeChannelSeen(models.Model):
    """Request ids the module already accepted, for 300 s (section 4.3).

    Closes the replay gap after a leader change: a new leader checks this table
    as well as its in-memory cache. Rows are removed by the leader every minute
    and by the daily autovacuum as a backstop.
    """

    _name = "styd.odoo.bridge.channel.seen"
    _description = "Speak To Your Database channel: seen request ids"
    _log_access = False

    request_id = fields.Char(required=True, index=True)
    seen_ms = fields.Float(required=True, digits=(16, 0))

    _request_id_unique = models.Constraint("unique(request_id)", "A request id is stored once.")

    @api.model
    def _record_raw(self, cr, request_id, now_ms, own=None):
        """Insert on ``cr`` (a fresh cursor of the caller). True when the id is new.
        ``own``: the caller's list of the rows its earlier tries inserted (a connection lost
        during the commit does not say whether the row is stored): one of those is its own
        stamp, never a replay, since a row's number is given to one insert only."""
        cr.execute(
            "INSERT INTO styd_odoo_bridge_channel_seen (request_id, seen_ms) VALUES (%s, %s) "
            "ON CONFLICT (request_id) DO NOTHING RETURNING id",
            (request_id, now_ms),
            log_exceptions=False,  # (the callers say it, without the statement)
        )
        row = cr.fetchone()
        if row:
            if own is not None:
                own.append(row[0])
            return True
        if not own:
            return False
        cr.execute("SELECT id FROM styd_odoo_bridge_channel_seen WHERE request_id = %s", (request_id,))
        row = cr.fetchone()
        return bool(row) and row[0] in own

    @api.model
    def _gc_raw(self, cr, now_ms):
        """Remove the old rows on ``cr``. The ones another worker is removing are left to it
        (never waited for)."""
        cr.execute(
            "DELETE FROM styd_odoo_bridge_channel_seen WHERE id IN ("
            "SELECT id FROM styd_odoo_bridge_channel_seen WHERE seen_ms < %s FOR UPDATE SKIP LOCKED)",
            (now_ms - proto.REPLAY_TTL_MS,),
            log_exceptions=False,
        )

    @api.autovacuum
    def _gc_seen(self):
        self._gc_raw(self.env.cr, int(time.time() * 1000))
