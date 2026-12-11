from datetime import timedelta

from odoo import api, fields, models


class StydOdooBridgeAccessLog(models.Model):
    _name = "styd.odoo.bridge.access.log"
    _description = "Speak To Your Database Bridge Access Log"
    _order = "id desc"
    _rec_name = "endpoint"

    # NOTE: This model is written only by the bridge controller, on a separate
    # cursor, as the superuser. The UI / ACL keep it strictly read-only so admins
    # cannot create, edit, or delete audit rows by hand. Every field is also
    # marked readonly as defence in depth.
    #
    # SAFETY CONTRACT (do not break in later phases):
    #   - Never store the raw bridge token.
    #   - Never store the Authorization header.
    #   - Never store business row data or prompts.
    #   - Keep "detail" short and safe.

    endpoint = fields.Char(
        string="Endpoint",
        readonly=True,
        index=True,
        help="Bridge route that was called, e.g. /styd_bridge/v1/health.",
    )
    method = fields.Char(
        string="HTTP Method",
        readonly=True,
    )
    outcome = fields.Selection(
        selection=[
            ("granted", "Granted"),
            ("denied", "Denied"),
            ("error", "Error"),
        ],
        string="Outcome",
        readonly=True,
        index=True,
        help="granted = served, denied = auth/config rejection, error = internal failure.",
    )
    reason_code = fields.Char(
        string="Reason Code",
        readonly=True,
        index=True,
        help="Short machine code, e.g. ok, bridge_disabled, bridge_token_missing, "
             "unauthorized, snapshot_build_failed.",
    )
    http_status = fields.Integer(
        string="HTTP Status",
        readonly=True,
    )
    source_ip = fields.Char(
        string="Source IP",
        readonly=True,
        index=True,
    )
    token_fingerprint = fields.Char(
        string="Token Fingerprint",
        readonly=True,
        help="Non-reversible fingerprint of the presented token "
             "(short hash + last 4 chars). Never the raw token.",
    )
    detail = fields.Char(
        string="Detail",
        readonly=True,
        help="Short, safe detail. Never contains tokens, headers, or business data.",
    )

    # Outbound channel rows (endpoint "channel:<op>"). Never data or domain values.
    member_uid = fields.Integer(
        string="Odoo User Id",
        readonly=True,
        help="Odoo user the channel read ran as (0 for control messages).",
    )
    pairing_ref = fields.Char(
        string="Pairing",
        readonly=True,
        help="Channel pairing id (not a secret).",
    )
    duration_ms = fields.Float(
        string="Duration (ms)",
        readonly=True,
        digits=(16, 1),
    )
    row_count = fields.Integer(
        string="Rows",
        readonly=True,
    )
    repeat_count = fields.Integer(
        string="Repeats",
        readonly=True,
        help="The same refusal from the same source IP again within a minute of this row "
             "(a missing or wrong token, the bridge off, no token set): counted here, not logged "
             "one by one.",
    )

    # Kept this many days, then deleted by Odoo's daily autovacuum.
    RETENTION_DAYS = 90
    # Refusals before the bearer token is known (anyone who reaches the URL can
    # cause one): one row per source IP and reason a minute, the rest counted.
    THROTTLED_REASONS = ("unauthorized", "bridge_disabled", "bridge_token_missing")
    THROTTLE_SECONDS = 60

    @api.model
    def _count_repeat(self, reason_code, source_ip):
        """Count one more ``reason_code`` refusal from ``source_ip`` on the row
        logged for them within the last minute: True when counted (no new row is
        needed), False when the caller logs a new row. Serialised per IP and
        reason (a transaction lock), so two workers never log the same minute twice."""
        ip = source_ip or ""
        cr = self.env.cr
        cr.execute("SELECT pg_advisory_xact_lock(hashtext('styd_odoo_bridge.access_log'), hashtext(%s))",
                   ("%s|%s" % (reason_code, ip),))
        cr.execute(
            """UPDATE styd_odoo_bridge_access_log SET repeat_count = COALESCE(repeat_count, 0) + 1
                WHERE id = (SELECT id FROM styd_odoo_bridge_access_log
                             WHERE reason_code = %s AND COALESCE(source_ip, '') = %s
                               AND create_date >= %s
                             ORDER BY id DESC LIMIT 1)
            RETURNING id""",
            (reason_code, ip, self._now() - timedelta(seconds=self.THROTTLE_SECONDS)))
        counted = bool(cr.fetchone())
        if counted:
            self.invalidate_model(["repeat_count"])
        return counted

    @api.autovacuum
    def _gc_old_rows(self):
        """Delete the rows older than RETENTION_DAYS days."""
        self.flush_model()
        self.env.cr.execute("DELETE FROM styd_odoo_bridge_access_log WHERE create_date < %s",
                            (self._now() - timedelta(days=self.RETENTION_DAYS),))
        self.invalidate_model()

    def _now(self):
        """The clock Odoo stamps ``create_date`` with: the transaction's timestamp (UTC)."""
        return self.env.cr.now()
