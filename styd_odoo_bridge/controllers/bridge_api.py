import hashlib
import hmac
import json
import logging
import random
import time

import psycopg2.errors
from psycopg2.pool import PoolError
from werkzeug.wrappers import Response

from odoo import SUPERUSER_ID, api, http
from odoo.exceptions import AccessError
from odoo.http import request

from odoo.addons.styd_odoo_bridge.models import bridge_channel_protocol as proto
from odoo.addons.styd_odoo_bridge.models import bridge_token_signature as tsig
from odoo.addons.styd_odoo_bridge.models.bridge_channel_executor import (
    check_member,
    member_context,
    readonly_cursor,
)
from odoo.addons.styd_odoo_bridge.models.bridge_service import DirectoryPageError
from odoo.addons.styd_odoo_bridge.models.bridge_orm import (
    ORM_ACCESS_MODE,
    ORM_HR_MODELS,
    ORM_INTERNAL_CTX_KEYS,
    ORM_MEMBER_ACCESS_MODE,
    ORM_OWNER_ACCESS_MODE,
    StydOrmError,
    _json_default,
    orm_reads_as_user,
)

_logger = logging.getLogger(__name__)

# 0.12 token read modes: the seen-nonce table is swept at most this often per process.
_NONCE_GC_EVERY_S = 60.0
_nonce_gc_at = [0.0]
# 0.14: a stamp the database could not store is tried again after these waits (seconds, at most).
_NONCE_WAITS_S = (0.05, 0.1, 0.2, 0.4, 0.8)
# The errors of PostgreSQL that pass: two transactions at once, a lost or refused connection, no
# free connection in Odoo's own pool.
_PASSING_ERRORS = (psycopg2.OperationalError, psycopg2.InterfaceError, PoolError)


class TokenReadRefused(Exception):
    """A token-path read refused before it ran (signature, member, reporting user)."""

    def __init__(self, code, message, status, log_detail=None, member_uid=None, retry_after=None):
        super().__init__(code)
        self.code = code
        self.message = message
        self.status = status
        self.log_detail = log_detail
        self.member_uid = member_uid
        self.retry_after = retry_after


class StampNotStored(Exception):
    """The database could not store a signature stamp: neither accepted nor a replay."""


class TokenReadPlan:
    """How one token-path business read runs (docs/TOKEN_READ_MODES_0_12.md).

    ``kind``: "sudo" (today's reads), "reporting_user" (every model as the
    reporting user, no sudo) or "member" (as the signed member, no sudo).
    ``uid``: the Odoo user the read runs as, for the access log (None: sudo).
    ``mode`` (0.14): the token read mode the plan was made in."""

    mode = None

    def __init__(self, kind, uid=None, user=None, log_detail=None):
        self.kind = kind
        self.uid = uid
        self.user = user
        self.log_detail = log_detail

    def access_mode(self, model=None, rules=None):
        if self.kind == "member":
            return ORM_MEMBER_ACCESS_MODE
        if self.kind == "reporting_user":
            return ORM_OWNER_ACCESS_MODE
        # (0.13: every model outside the allow-list is read as the reporting user too;
        #  0.13.1: HR as well; 0.14: with or without "rules": "owner_v1".)
        if orm_reads_as_user(model) or model in ORM_HR_MODELS:
            return ORM_OWNER_ACCESS_MODE
        return ORM_ACCESS_MODE


class StydBridgeApi(http.Controller):
    # Maximum length of the free-text "detail" we persist on an audit row.
    AUDIT_DETAIL_MAX_LEN = 500

    def _json_response(self, payload, status=200):
        # Build a werkzeug Response DIRECTLY rather than via request.make_response,
        # so the response does not depend on the request type, and attach the JSON
        # content-type plus no-store / nosniff headers. All bridge routes (GET and the
        # POST ORM routes) are type="http"; the POST routes work on Odoo 15 because
        # STYD sends their body with a text/plain Content-Type so Odoo's legacy
        # framework dispatches them as plain HTTP (see the note on bridge_search_read).
        body = json.dumps(payload, default=_json_default)
        return Response(
            body,
            status=status,
            headers=[
                ("Content-Type", "application/json"),
                ("Cache-Control", "no-store"),
                ("X-Content-Type-Options", "nosniff"),
            ],
        )

    def _error_response(self, error, detail=None, status=400, extra=None):
        payload = {
            "ok": False,
            "error": error,
        }
        if detail:
            payload["detail"] = detail
        payload.update(extra or {})
        return self._json_response(payload, status=status)

    def _extract_bearer_token(self):
        auth_header = request.httprequest.headers.get("Authorization")
        if not auth_header:
            return None

        if not auth_header.startswith("Bearer "):
            return None

        token = auth_header[7:].strip()
        return token or None

    # ------------------------------------------------------------------
    # Audit logging
    # ------------------------------------------------------------------
    def _token_fingerprint(self):
        """Return a NON-reversible fingerprint of the *presented* bearer token,
        for audit correlation only. Never returns (or logs) the raw token.

        Format: "<short sha256>...<last 4 chars>" e.g. "9f1c2a4b7d3e...8a2f".
        """
        try:
            token = self._extract_bearer_token()
        except Exception:
            token = None

        if not token:
            return None

        try:
            digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
            last4 = token[-4:] if len(token) >= 4 else ""
            return "{}...{}".format(digest[:12], last4)
        except Exception:
            return None

    def _audit_log(self, endpoint, outcome, reason_code, http_status, detail=None, member_uid=None):
        """Best-effort audit write on a SEPARATE cursor + commit.

        A dedicated cursor is used so the audit row survives even when the main
        request transaction is rolled back (which is what happens on denied or
        error responses). This method must NEVER raise: audit logging is not
        allowed to break the bridge response -- but failures are LOGGED (never
        silently swallowed) so they are visible in the server / docker logs.

        We deliberately never store (or log): the raw token, the Authorization
        header, business row data, or prompts.
        """
        try:
            method = None
            source_ip = None
            try:
                method = request.httprequest.method
                source_ip = request.httprequest.remote_addr
            except Exception:
                pass

            safe_detail = None
            if detail:
                safe_detail = str(detail)[: self.AUDIT_DETAIL_MAX_LEN]

            values = {
                "endpoint": endpoint,
                "method": method,
                "outcome": outcome,
                "reason_code": reason_code,
                "http_status": http_status,
                "source_ip": source_ip,
                "token_fingerprint": self._token_fingerprint(),
                "detail": safe_detail,
            }
            if member_uid:
                # 0.12: the Odoo user a token-path read ran as (the reporting user
                # or the signed member); none for a sudo read.
                values["member_uid"] = int(member_uid)

            # Separate cursor taken from the CURRENT REQUEST's registry, plus
            # explicit superuser (su) mode, so the create bypasses the read-only
            # ACL (the model grants no create rights to any group) and survives a
            # rollback of the request transaction. Odoo 19 does not expose a
            # top-level odoo.registry(), so we use request.env.registry.
            with request.env.registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                Log = env["styd.odoo.bridge.access.log"].sudo()
                # A refusal before the token is known (anyone on the internet can
                # cause one) is logged at most once a minute per source IP and
                # reason; the repeats are counted on that row.
                if reason_code not in Log.THROTTLED_REASONS or not Log._count_repeat(reason_code, source_ip):
                    Log.create(values)
                cr.commit()
        except Exception:
            # Best-effort: never break the bridge response, but surface the
            # failure (with traceback) instead of swallowing it. Only
            # non-sensitive fields are logged -- never the raw token, the
            # Authorization header, or business data.
            _logger.exception(
                "STYD bridge: audit log write FAILED; bridge response is "
                "unaffected (endpoint=%s, outcome=%s, reason=%s, status=%s).",
                endpoint, outcome, reason_code, http_status,
            )

    # ------------------------------------------------------------------
    # Access control
    # ------------------------------------------------------------------
    def _check_bridge_access(self, endpoint):
        icp = request.env["ir.config_parameter"].sudo()

        service = request.env["styd.odoo.bridge.service"]

        enabled = icp.get_param("styd_odoo_bridge.enabled", default="False")
        expected_hash = icp.get_param("styd_odoo_bridge.token_hash", default="") or ""
        legacy_token = icp.get_param("styd_odoo_bridge.token", default="") or ""

        if str(enabled).lower() not in ("1", "true", "yes", "on"):
            self._audit_log(
                endpoint,
                "denied",
                "bridge_disabled",
                403,
                "Speak To Your Database bridge is disabled in Odoo settings.",
            )
            return {
                "ok": False,
                "response": self._error_response(
                    "bridge_disabled",
                    "Speak To Your Database bridge is disabled in Odoo settings.",
                    status=403,
                ),
            }

        provided_token = self._extract_bearer_token()

        if not expected_hash and not legacy_token:
            self._audit_log(
                endpoint,
                "denied",
                "bridge_token_missing",
                409,
                "Bridge token is not configured in Odoo settings.",
            )
            return {
                "ok": False,
                "response": self._error_response(
                    "bridge_token_missing",
                    "Bridge token is not configured in Odoo settings.",
                    # A setup state, not a server error (0.12: 500 before).
                    status=409,
                ),
            }

        # Constant-time comparison to avoid leaking the token via timing.
        # Prefer the hashed token (hash-at-rest); fall back to a legacy
        # plaintext token for backward compatibility until it is rotated.
        token_ok = False
        if provided_token:
            if expected_hash:
                token_ok = hmac.compare_digest(
                    service._hash_token(provided_token).encode("utf-8"),
                    expected_hash.encode("utf-8"),
                )
            elif legacy_token:
                token_ok = hmac.compare_digest(
                    provided_token.encode("utf-8"),
                    legacy_token.encode("utf-8"),
                )

        if not token_ok:
            self._audit_log(
                endpoint,
                "denied",
                "unauthorized",
                401,
                "Missing or invalid bearer token.",
            )
            return {
                "ok": False,
                "response": self._error_response(
                    "unauthorized",
                    "Missing or invalid bearer token.",
                    status=401,
                ),
            }

        return {"ok": True}

    def _clean_model(self, name):
        """``name`` with sudo, and without the module's internal context keys
        (member rights, the connector owner): a request never sets them."""
        model = request.env[name].sudo()
        return model.with_context({k: v for k, v in model.env.context.items() if k not in ORM_INTERNAL_CTX_KEYS})

    def _get_service(self):
        return self._clean_model("styd.odoo.bridge.service")

    def _build_user_search_payload(self, service, query):
        return service._build_user_search_payload(query)

    def _run_meta(self, endpoint, failure_code, build, reraise=False, needs_reporting_user=True):
        """One metadata route (/health, /security/snapshot, /users/directory,
        /users/search, /capabilities), once the token is checked: ``build(service)``
        runs like a business read, in a fresh cursor whose transaction PostgreSQL
        keeps read-only, with the same statement timeout (19 s), always rolled
        back. The service is sudo, as before, without the internal context keys.
        In reporting_user and per_member modes with no reporting user chosen, every
        route but /health is refused (reporting_user_missing)."""
        if needs_reporting_user and self._get_service()._reporting_user_missing():
            return self._refuse(endpoint, self._missing_refusal())
        try:
            with readonly_cursor(request.env.registry, proto.statement_timeout_ms(None)) as cr:
                ctx = {k: v for k, v in request.env.context.items() if k not in ORM_INTERNAL_CTX_KEYS}
                service = api.Environment(cr, request.env.uid, ctx)["styd.odoo.bridge.service"].sudo()
                payload = build(service)
                # Serialised before the cursor closes: nothing is read after it.
                response = self._json_response(payload, status=200)
        except DirectoryPageError as exc:
            self._audit_log(endpoint, "denied", exc.code, 400)
            return self._error_response(exc.code, exc.message, status=400)
        except psycopg2.errors.QueryCanceled:
            _logger.warning("STYD bridge: %s stopped by the statement timeout", endpoint)
            self._audit_log(endpoint, "error", "read_timeout", 504)
            return self._error_response("read_timeout", self.READ_TIMEOUT_DETAIL, status=504)
        except Exception as exc:
            self._audit_log(endpoint, "error", failure_code, 500, str(exc))
            if reraise:
                raise
            return self._error_response(failure_code, str(exc), status=500)
        self._audit_log(endpoint, "granted", "ok", 200)
        return response

    @http.route(
        "/styd_bridge/v1/health",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
    )
    def bridge_health(self, **kwargs):
        endpoint = "/styd_bridge/v1/health"
        access = self._check_bridge_access(endpoint)
        if not access["ok"]:
            return access["response"]

        # No JSON error shape existed here: a failure is logged, then re-raised. /health
        # answers even with no reporting user, so STYD can read the mode.
        return self._run_meta(endpoint, "health_build_failed",
                              lambda service: service._build_health_payload(token_path=True), reraise=True,
                              needs_reporting_user=False)

    @http.route(
        "/styd_bridge/v1/security/snapshot",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
    )
    def bridge_security_snapshot(self, **kwargs):
        endpoint = "/styd_bridge/v1/security/snapshot"
        access = self._check_bridge_access(endpoint)
        if not access["ok"]:
            return access["response"]

        return self._run_meta(endpoint, "snapshot_build_failed",
                              lambda service: service._build_security_snapshot_payload())

    @http.route(
        "/styd_bridge/v1/users/directory",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
    )
    def bridge_users_directory(self, **kwargs):
        endpoint = "/styd_bridge/v1/users/directory"
        access = self._check_bridge_access(endpoint)
        if not access["ok"]:
            return access["response"]

        return self._run_meta(endpoint, "user_directory_build_failed",
                              lambda service: service._build_user_directory_snapshot_payload(
                                  cursor=kwargs.get("cursor"), limit=kwargs.get("limit")))

    @http.route(
        "/styd_bridge/v1/users/search",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
    )
    def bridge_users_search(self, **kwargs):
        endpoint = "/styd_bridge/v1/users/search"
        access = self._check_bridge_access(endpoint)
        if not access["ok"]:
            return access["response"]

        query = kwargs.get("q")
        return self._run_meta(endpoint, "user_search_failed",
                              lambda service: self._build_user_search_payload(service, query))

    @http.route(
        "/styd_bridge/v1/capabilities",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
    )
    def bridge_capabilities(self, **kwargs):
        endpoint = "/styd_bridge/v1/capabilities"
        access = self._check_bridge_access(endpoint)
        if not access["ok"]:
            return access["response"]

        return self._run_meta(endpoint, "capability_snapshot_build_failed",
                              lambda service: service._build_capability_snapshot_payload())

    # ------------------------------------------------------------------
    # Read-only ORM endpoints (Phase 5B MVP)
    # ------------------------------------------------------------------
    def _get_orm(self):
        return self._clean_model("styd.odoo.bridge.orm")

    # 0.12: sale.report, purchase.report and product.supplierinfo are read as the
    # connector owner's own Odoo user (no sudo): Odoo may refuse that user. Since
    # the token read modes, every model may be (the reporting user, or the member).
    OWNER_ACCESS_DENIED_DETAIL = "The reporting user's Odoo access rights do not allow this read."
    MEMBER_ACCESS_DENIED_DETAIL = "The member's Odoo access rights do not allow this read."

    def _access_mode(self, model):
        """How the route read ``model`` in sudo mode: sudo and company-scoped, or
        (0.12) as the connector owner's own Odoo user (0.13: also any model outside the allow-list)."""
        return ORM_OWNER_ACCESS_MODE if orm_reads_as_user(model) else ORM_ACCESS_MODE

    def _access_denied(self, endpoint, model, plan=None):
        member = plan is not None and plan.kind == "member"
        self._audit_log(endpoint, "denied", "access_denied", 403, self._plan_detail(plan, "model=%s" % str(model)[:64]),
                        member_uid=plan.uid if plan else None)
        return self._error_response(
            "access_denied", self.MEMBER_ACCESS_DENIED_DETAIL if member else self.OWNER_ACCESS_DENIED_DETAIL,
            status=403)

    # ------------------------------------------------------------------
    # 0.12: token read modes (docs/TOKEN_READ_MODES_0_12.md)
    # ------------------------------------------------------------------
    SIGNATURE_INVALID_DETAIL = "The member signature is missing, invalid, expired or already used."
    STAMP_NOT_STORED_DETAIL = "Odoo's database did not answer in time to check this request. Send it again."
    MEMBER_NOT_ALLOWED_DETAIL = "This Odoo user may not be read as on the token path."
    REPORTING_USER_NOT_IN_GROUP_DETAIL = (
        "The reporting user is not in the group 'Speak To Your Database: member', and only members may be read as.")
    REPORTING_USER_INVALID_DETAIL = (
        "No usable reporting user: choose an active internal user, not the superuser, in "
        "Settings > Speak To Your Database.")
    READ_TIMEOUT_DETAIL = "The read took longer than the statement timeout and was stopped."
    MODE_CHANGED_DETAIL = "The token read mode was changed in Odoo while this read started: nothing was read."
    REPORTING_USER_MISSING_DETAIL = "Choose a reporting user in Settings > Speak To Your Database."

    def _missing_refusal(self):
        return TokenReadRefused("reporting_user_missing", self.REPORTING_USER_MISSING_DETAIL, 400)

    def _refuse(self, endpoint, refused, detail=None):
        detail = " ".join(d for d in (detail, refused.log_detail) if d) or None
        self._audit_log(endpoint, "error" if refused.status >= 500 else "denied", refused.code, refused.status,
                        detail, member_uid=refused.member_uid)
        response = self._error_response(refused.code, refused.message, status=refused.status)
        if refused.retry_after:
            response.headers["Retry-After"] = str(refused.retry_after)
        return response

    def _su_env(self):
        return api.Environment(request.env.cr, SUPERUSER_ID, {})

    def _plan_detail(self, plan, detail):
        if plan is not None and plan.log_detail:
            return "%s %s" % (detail, plan.log_detail) if detail else plan.log_detail
        return detail

    def _read_plan(self, op):
        mode = self._get_service()._get_token_read_mode()
        plan = self._read_plan_in(mode, op)
        plan.mode = mode
        return plan

    def _read_plan_in(self, mode, op):
        """How this token-path read runs, from Settings' token read mode and, in
        per_member mode, the request's signed member headers. Raises TokenReadRefused."""
        service = self._get_service()
        if mode == "sudo":
            return TokenReadPlan("sudo")
        if service._reporting_user_missing():
            # No reporting user chosen yet (a new install starts in reporting_user):
            # refused, signed or not, never read in another mode.
            raise self._missing_refusal()
        log_detail = None
        if mode == "per_member":
            raw_uid = request.httprequest.headers.get(tsig.HEADER_MEMBER_UID)
            if raw_uid is not None and raw_uid.strip() != "":
                user = self._signed_member(service, raw_uid.strip(), op)
                if not service._is_odoo_admin(user):
                    return TokenReadPlan("member", uid=user.id, user=user)
                # An administrator is not refused, and reads as the reporting user,
                # never above it: every route then answers access_mode owner_rights.
                log_detail = "member=%d read_as=reporting_user" % user.id
        owner = self._reporting_user()
        if owner is None:
            # No usable reporting user (unset, the superuser, archived, portal): every
            # read but /models is refused (reporting_user_invalid); /models lists
            # every model with allowed false.
            if op != "orm.models":
                raise TokenReadRefused("reporting_user_invalid", self.REPORTING_USER_INVALID_DETAIL, 400,
                                       log_detail=log_detail)
            return TokenReadPlan("reporting_user", log_detail=log_detail)
        if service._get_restrict_to_group() and not service._is_styd_member(owner):
            raise TokenReadRefused("reporting_user_not_in_group", self.REPORTING_USER_NOT_IN_GROUP_DETAIL, 403,
                                   member_uid=owner.id)
        return TokenReadPlan("reporting_user", uid=owner.id, user=owner, log_detail=log_detail)

    def _reporting_user(self):
        """The reporting user (Settings' connector owner) when usable, else None."""
        try:
            return self._get_orm()._orm_connector_owner()
        except StydOrmError:
            return None

    def _signed_member(self, service, raw_uid, op):
        """The res.users record of a signed X-STYD-Member-Uid, or TokenReadRefused:
        401 signature_invalid (missing, bad, expired, replayed), 403
        member_not_allowed (the channel's check_member, or the restriction off), 503
        stamp_not_stored with Retry-After (0.14: the signature is good, the database could not
        store its stamp; never said to be a bad signature, which sends the owner to their key)."""
        headers = request.httprequest.headers
        now_ms = int(time.time() * 1000)
        try:
            body = request.httprequest.get_data(cache=True) or b""
            member_uid = tsig.verify(
                service.env["styd.odoo.bridge.member.key"]._get_key(),
                raw_uid,
                headers.get(tsig.HEADER_TIMESTAMP),
                headers.get(tsig.HEADER_NONCE),
                headers.get(tsig.HEADER_SIGNATURE),
                request.httprequest.method,
                request.httprequest.path,
                body,
                now_ms,
            )
            if not self._record_nonce(headers.get(tsig.HEADER_NONCE), now_ms):
                raise tsig.SignatureError("replayed")
        except tsig.SignatureError as exc:
            raise TokenReadRefused("signature_invalid", self.SIGNATURE_INVALID_DETAIL, 401,
                                   log_detail="signature=%s" % exc.reason)
        except StampNotStored:
            raise TokenReadRefused("stamp_not_stored", self.STAMP_NOT_STORED_DETAIL, 503, retry_after=1)
        if not service._get_restrict_to_group():
            # per_member needs "Only members of the STYD group" (Settings refuses
            # to save it without); if the parameter was changed by hand, refuse.
            raise TokenReadRefused("member_not_allowed", self.MEMBER_NOT_ALLOWED_DETAIL, 403,
                                   log_detail="restriction_off", member_uid=member_uid)
        try:
            return check_member(self._su_env(), member_uid, op, None)
        except proto.ChannelError:
            raise TokenReadRefused("member_not_allowed", self.MEMBER_NOT_ALLOWED_DETAIL, 403, member_uid=member_uid)

    def _record_nonce(self, nonce, now_ms):
        """Store the nonce in the channel's seen-id table, on its own committed
        cursor: True when it is new, False on a replay.
        0.14: an error of PostgreSQL that passes is tried again, each time in a new
        transaction, so a replay still meets the stored stamp. When it does not pass:
        StampNotStored, and nothing is read."""
        own = []
        for wait in _NONCE_WAITS_S + (None,):
            try:
                with request.env.registry.cursor() as cr:
                    Seen = api.Environment(cr, SUPERUSER_ID, {})["styd.odoo.bridge.channel.seen"]
                    fresh = Seen._record_raw(cr, tsig.SEEN_PREFIX + nonce, now_ms, own)
                    cr.commit()
                break
            except Exception as exc:
                if wait is None or not isinstance(exc, _PASSING_ERRORS):
                    _logger.warning("STYD bridge: could not store a member signature nonce (error_type=%s)",
                                    type(exc).__name__)
                    raise StampNotStored() from exc
                time.sleep(wait * random.uniform(0.5, 1))
        if fresh:
            self._sweep_nonces(now_ms)
        return fresh

    def _sweep_nonces(self, now_ms):
        """0.14: the old stamps, removed once this request's own is stored and on another
        cursor: when several workers sweep at once PostgreSQL refuses all but one, and that
        must refuse the sweep only, never the request."""
        if time.monotonic() - _nonce_gc_at[0] <= _NONCE_GC_EVERY_S:
            return
        _nonce_gc_at[0] = time.monotonic()
        try:
            with request.env.registry.cursor() as cr:
                api.Environment(cr, SUPERUSER_ID, {})["styd.odoo.bridge.channel.seen"]._gc_raw(cr, now_ms)
        except Exception:  # another worker did it: the next sweep, a minute later, finishes
            _logger.debug("STYD bridge: old signature nonces are left to the next sweep")

    def _plan_orm(self, cr, plan):
        """The ORM model and the entry point's mode arguments, on ``cr``."""
        if plan.kind == "member":
            env = api.Environment(cr, plan.user.id, member_context(plan.user))
            return env["styd.odoo.bridge.orm"], {"member_rights": True, "token_path": True}
        ctx = {k: v for k, v in request.env.context.items() if k not in ORM_INTERNAL_CTX_KEYS}
        orm = api.Environment(cr, request.env.uid, ctx)["styd.odoo.bridge.orm"].sudo()
        if plan.kind == "reporting_user":
            return orm, {"owner_rights": True}
        return orm, {}

    def _run_read(self, endpoint, op, model, call, describe, say_mode=False):
        """One token-path business read: the plan, then the read in a fresh cursor
        whose transaction PostgreSQL keeps read-only, with the channel's statement
        timeout. ``call(orm, mode_kwargs)`` returns the result; ``describe(result)``
        the access-log detail and the body.
        ``say_mode`` (0.14, read_mode_said_v1): the answer says the token read mode in
        force for this very read: the one the plan was made in, checked in the read's own
        transaction, so on the same view of the database as the data; another one there
        (an administrator changed it in between): refused, nothing read."""
        model_detail = "model=%s" % str(model)[:64] if model is not None else None
        try:
            plan = self._read_plan(op)
        except TokenReadRefused as refused:
            return self._refuse(endpoint, refused, model_detail)
        try:
            with readonly_cursor(request.env.registry, proto.statement_timeout_ms(None)) as cr:
                if say_mode and self._get_service()._token_read_mode_in(cr) != plan.mode:
                    raise TokenReadRefused("token_mode_changed", self.MODE_CHANGED_DETAIL, 409, member_uid=plan.uid)
                orm, mode_kwargs = self._plan_orm(cr, plan)
                result = call(orm, mode_kwargs)
        except TokenReadRefused as refused:
            return self._refuse(endpoint, refused, model_detail)
        except StydOrmError as exc:
            # (0.13: odoo_access_denied answers 403; every other refusal 400, as before.)
            status = getattr(exc, "status", 400)
            self._audit_log(endpoint, "denied", exc.code, status, self._plan_detail(plan, model_detail),
                            member_uid=plan.uid)
            return self._error_response(exc.code, exc.message, status=status, extra=exc.extra)
        except AccessError:
            return self._access_denied(endpoint, model, plan)
        except psycopg2.errors.QueryCanceled:
            # The read-only cursor's statement timeout (19 s) stopped the read.
            _logger.warning("STYD bridge: %s stopped by the statement timeout (model=%s)", op, str(model)[:64])
            self._audit_log(endpoint, "error", "read_timeout", 504, self._plan_detail(plan, model_detail),
                            member_uid=plan.uid)
            return self._error_response("read_timeout", self.READ_TIMEOUT_DETAIL, status=504)
        except Exception as exc:
            _logger.warning("STYD bridge: %s failed (model=%s, error_type=%s)", op, str(model)[:64], type(exc).__name__)
            self._audit_log(endpoint, "error", "orm_error", 500, self._plan_detail(plan, model_detail),
                            member_uid=plan.uid)
            message = {"orm.models": "Failed to list models.", "orm.fields": "Failed to read fields."}.get(
                op, "Query failed.")
            return self._error_response("orm_error", message, status=500)
        detail, payload = describe(result, plan)
        if say_mode:
            payload["token_read_mode"] = plan.mode
        self._audit_log(endpoint, "granted", "ok", 200, self._plan_detail(plan, detail), member_uid=plan.uid)
        return self._json_response(payload, status=200)

    def _parse_json_body(self):
        """Parse the request body as a JSON object. Returns {} for an empty
        body and None for invalid JSON (the caller maps None -> invalid_json).

        The POST ORM routes are type="http", so the body is read from the raw request
        stream. The request.jsonrequest check is a harmless fallback: it is populated
        only if a request is ever dispatched via Odoo's JSON layer, and is None on the
        normal type="http" path."""
        jsonrequest = getattr(request, "jsonrequest", None)
        if isinstance(jsonrequest, dict):
            return jsonrequest
        try:
            raw = request.httprequest.get_data(as_text=True)
        except Exception:
            return None
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except Exception:
            return None
        if not isinstance(data, dict):
            return None
        return data

    @http.route(
        "/styd_bridge/v1/models",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
    )
    def bridge_models(self, **kwargs):
        endpoint = "/styd_bridge/v1/models"
        access = self._check_bridge_access(endpoint)
        if not access["ok"]:
            return access["response"]

        def describe(models, plan):
            access_mode = ORM_ACCESS_MODE if plan.kind == "sudo" else plan.access_mode()
            return "models=%d" % len(models), {"ok": True, "access_mode": access_mode, "models": models}

        # 0.13: ?installed=1 adds every other installed model the bridge serves.
        installed = str(kwargs.get("installed") or "").strip().lower() in ("1", "true", "yes")
        return self._run_read(endpoint, "orm.models", None,
                              lambda orm, mode: orm._orm_list_models(installed=installed, **mode), describe,
                              say_mode=kwargs.get("say_read_mode") == "1")

    @http.route(
        "/styd_bridge/v1/models/<model>/fields",
        type="http",
        auth="public",
        methods=["GET"],
        csrf=False,
    )
    def bridge_model_fields(self, model, **kwargs):
        endpoint = "/styd_bridge/v1/models/<model>/fields"
        access = self._check_bridge_access(endpoint)
        if not access["ok"]:
            return access["response"]

        def describe(fields, plan):
            return "model=%s fields=%d" % (str(model)[:64], len(fields)), {
                "ok": True, "access_mode": plan.access_mode(model, rules), "model": model, "fields": fields}

        rules = kwargs.get("rules") or None  # 0.13: ?rules=owner_v1
        return self._run_read(endpoint, "orm.fields", model,
                              lambda orm, mode: orm._orm_model_fields(model, rules=rules, **mode), describe,
                              say_mode=kwargs.get("say_read_mode") == "1")

    # Odoo 15 compatibility: the POST ORM routes are type="http" (same as 16.0+).
    # Odoo 15's legacy HTTP framework routes any request whose Content-Type is
    # application/json through its JSON-RPC dispatcher, which cannot return the plain
    # {"ok": true, ...} contract — a type="http" route is rejected ("request of type
    # 'json'") and a type="json" route wraps (and even str()s) the response into a
    # JSON-RPC envelope. So STYD sends the bridge POST body with Content-Type
    # text/plain, which keeps Odoo 15 on the plain-HTTP dispatcher; the handler reads
    # the raw body via _parse_json_body. This is transparent to Odoo 16-19, whose
    # type="http" handlers also read the raw body and ignore the request Content-Type.
    @http.route(
        "/styd_bridge/v1/search-read",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
    )
    def bridge_search_read(self, **kwargs):
        endpoint = "/styd_bridge/v1/search-read"
        access = self._check_bridge_access(endpoint)
        if not access["ok"]:
            return access["response"]

        body = self._parse_json_body()
        if body is None:
            self._audit_log(endpoint, "denied", "invalid_json", 400, None)
            return self._error_response("invalid_json", "Request body must be a valid JSON object.", status=400)

        model = body.get("model")

        def call(orm, mode):
            return orm._orm_search_read(
                model=model,
                domain=body.get("domain"),
                fields=body.get("fields"),
                limit=body.get("limit"),
                offset=body.get("offset"),
                order=body.get("order"),
                tz=body.get("tz"),
                tz_mode=body.get("tz_mode"),
                lang=body.get("lang"),
                company_ids=body.get("company_ids"),
                rules=body.get("rules"),  # 0.13: "owner_v1", or absent (0.12's rules)
                large_page=body.get("large_page"),  # 0.14: docs/LARGE_READS_0_14.md
                **mode
            )

        def describe(result, plan):
            payload = {"ok": True, "access_mode": plan.access_mode(model, body.get("rules")), "model": model}
            payload.update(result)
            return "model=%s rows=%s" % (str(model)[:64], result.get("returned_count")), payload

        return self._run_read(endpoint, "orm.search_read", model, call, describe,
                              say_mode=body.get("say_read_mode") is True)

    # type="http" — see the Odoo 15 compatibility note on bridge_search_read.
    @http.route(
        "/styd_bridge/v1/read-group",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=False,
    )
    def bridge_read_group(self, **kwargs):
        endpoint = "/styd_bridge/v1/read-group"
        access = self._check_bridge_access(endpoint)
        if not access["ok"]:
            return access["response"]

        body = self._parse_json_body()
        if body is None:
            self._audit_log(endpoint, "denied", "invalid_json", 400, None)
            return self._error_response("invalid_json", "Request body must be a valid JSON object.", status=400)

        model = body.get("model")

        def call(orm, mode):
            return orm._orm_read_group(
                model=model,
                domain=body.get("domain"),
                group_by=body.get("group_by"),
                aggregates=body.get("aggregates"),
                limit=body.get("limit"),
                order=body.get("order"),
                tz=body.get("tz"),
                tz_mode=body.get("tz_mode"),
                lang=body.get("lang"),
                company_ids=body.get("company_ids"),
                offset=body.get("offset"),
                context_tz=body.get("context_tz"),
                rules=body.get("rules"),
                large_page=body.get("large_page"),
                **mode
            )

        def describe(result, plan):
            payload = {"ok": True, "access_mode": plan.access_mode(model, body.get("rules")), "model": model}
            payload.update(result)
            return "model=%s groups=%s" % (str(model)[:64], result.get("returned_count")), payload

        return self._run_read(endpoint, "orm.read_group", model, call, describe,
                              say_mode=body.get("say_read_mode") is True)
