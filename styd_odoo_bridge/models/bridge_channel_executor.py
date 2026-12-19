"""Bridge channel executor: runs one verified request inside Odoo.

Each request:
  * runs in its own cursor, ``SET TRANSACTION READ ONLY`` and a local
    ``statement_timeout`` just under STYD's call timeout (section 11);
  * as the asking member's own Odoo user (``api.Environment(cr, uid, ctx)``, no
    sudo), with that user's companies, lang and tz, through the add-on's
    existing validators (``bridge_orm.py``);
  * answers what the matching ``/styd_bridge/v1/*`` route answers for the same
    input (status and JSON body), with ``access_mode`` "member_rights";
  * leaves one row in ``styd.odoo.bridge.access.log`` (never data).

Owner-only ops (directory, snapshot, search, capabilities) keep today's service
code (sudo inside, as the routes) and run only for the pairing's owner uid.
"""

import contextlib
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import psycopg2

from odoo import SUPERUSER_ID, api, sql_db
from odoo.exceptions import AccessError
from odoo.modules.registry import Registry

from . import bridge_channel_protocol as proto
from .bridge_service import DirectoryPageError
from . import bridge_orm_any as anym
from .bridge_orm import ORM_HR_MODELS, ORM_MEMBER_ACCESS_MODE, ORM_TIMESHEET_MODEL, StydOrmError, _json_default

_logger = logging.getLogger(__name__)

MEMBER_GROUP_XMLID = "styd_odoo_bridge.group_styd_member"
ICP_ENABLED = "styd_odoo_bridge.enabled"
ICP_RESTRICT_GROUP = "styd_odoo_bridge.channel_restrict_to_group"
AUDIT_DETAIL_MAX_LEN = 500
USERS_SEARCH_MAX_LEN = 128

ACCESS_DENIED_DETAIL = "The member's Odoo access rights do not allow this read."

# ---------------------------------------------------------------------------
# module_error: the module took a request but could not run it. STYD retries
# the code (it is temporary). The message names one fixed error_type (never
# data, never an exception's text), in words STYD logs as they are: letters,
# spaces and ( ) _ : . only.
#   leader_handover       this process stopped leading the channel while the
#                         request was in flight (its cron worker was replaced,
#                         or the channel stopped): another process takes over
#                         within seconds, so the retry is answered there
#   database_unavailable  the database connection failed before the op ran
#   internal_error        anything else before the op ran
# ---------------------------------------------------------------------------
MODULE_ERROR = "module_error"
ERROR_TYPE_HANDOVER = "leader_handover"
ERROR_TYPE_DATABASE = "database_unavailable"
ERROR_TYPE_INTERNAL = "internal_error"
MODULE_ERROR_TYPES = (ERROR_TYPE_HANDOVER, ERROR_TYPE_DATABASE, ERROR_TYPE_INTERNAL)
MODULE_ERROR_MESSAGE = "The module could not run this request (error_type: %s)."
_DATABASE_ERRORS = (psycopg2.OperationalError, psycopg2.InterfaceError) + tuple(
    e for e in (getattr(sql_db, "PoolError", None),) if isinstance(e, type))


def module_error(error_type):
    """The ``error`` object of a module_error result, with its fixed error_type."""
    if error_type not in MODULE_ERROR_TYPES:
        error_type = ERROR_TYPE_INTERNAL
    return {"code": MODULE_ERROR, "message": MODULE_ERROR_MESSAGE % error_type}


def module_error_type(exc):
    """The fixed error_type of an exception raised before the op ran."""
    return ERROR_TYPE_DATABASE if isinstance(exc, _DATABASE_ERRORS) else ERROR_TYPE_INTERNAL


def icp_get(icp, key, default=False):
    """A system parameter as text: ``get_str`` since Odoo 20 (``get_param`` before)."""
    if hasattr(icp, "get_str"):
        return icp.get_str(key, default)
    return icp.get_param(key, default)


def icp_set(icp, key, value):
    """Set (``False``: clear) a system parameter: ``set_str`` since Odoo 20."""
    if hasattr(icp, "set_str"):
        return icp.set_str(key, value)
    return icp.set_param(key, value)


def user_groups(user):
    """The user's groups, implied ones included: ``all_group_ids`` since Odoo 19
    (``group_ids`` there holds only the explicit ones), ``groups_id`` before."""
    return user.all_group_ids if "all_group_ids" in user._fields else user.groups_id


def _truthy(raw):
    return str(raw or "").strip().lower() in ("1", "true", "yes", "on")


def dumps(payload):
    """The routes' serialisation (same default for dates, bytes, Decimal)."""
    return json.dumps(payload, default=_json_default)


# ---------------------------------------------------------------------------
# limits (section 10): 4 threads, a queue of 16, a token bucket of 40 calls/s
# with bursts of 60 (one STYD question is 22 to 25 reads, so
# the former 10/s burst 20 answered `busy` on every question after the first).
# The bucket is two system parameters, read by the leader every tick.
# ---------------------------------------------------------------------------
ICP_RATE = "styd_odoo_bridge.channel_rate_per_s"
ICP_BURST = "styd_odoo_bridge.channel_burst"
DEFAULT_WORKERS = 4
DEFAULT_QUEUE = 16
DEFAULT_RATE = 40.0
DEFAULT_BURST = 60
LIMIT_MIN = 1
LIMIT_MAX = 1000


def parse_limit(raw, default):
    """A system parameter as a bucket limit: a number from 1 to 1000, else the default."""
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return default
    if value != value or value < LIMIT_MIN:  # NaN, zero, negative
        return default
    return min(value, LIMIT_MAX)


class TokenBucket:
    def __init__(self, rate=DEFAULT_RATE, burst=DEFAULT_BURST, clock=time.monotonic):
        self.rate = float(rate)
        self.burst = float(burst)
        self.tokens = float(burst)
        self.clock = clock
        self.last = clock()
        self._lock = threading.Lock()

    def configure(self, rate, burst):
        """New limits for a running bucket; the tokens left stay (capped at the new burst)."""
        with self._lock:
            now = self.clock()
            self.tokens = min(self.burst, self.tokens + (now - self.last) * self.rate)
            self.last = now
            self.rate = float(rate)
            self.burst = float(burst)
            self.tokens = min(self.tokens, self.burst)

    def take(self):
        with self._lock:
            now = self.clock()
            self.tokens = min(self.burst, self.tokens + (now - self.last) * self.rate)
            self.last = now
            if self.tokens >= 1.0:
                self.tokens -= 1.0
                return True
            return False


class ChannelExecutor:
    """A bounded pool. ``try_submit`` returns False (the caller answers ``busy``)
    when the queue is full or the token bucket is empty."""

    def __init__(self, dbname, workers=DEFAULT_WORKERS, queue_size=DEFAULT_QUEUE, rate=DEFAULT_RATE,
                 burst=DEFAULT_BURST):
        self.dbname = dbname
        self.capacity = workers + queue_size
        self.bucket = TokenBucket(rate, burst)
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="styd-channel-exec")
        self._lock = threading.Lock()
        self._inflight = 0

    @property
    def inflight(self):
        return self._inflight

    def set_limits(self, rate, burst):
        if (self.bucket.rate, self.bucket.burst) != (float(rate), float(burst)):
            self.bucket.configure(rate, burst)

    def try_submit(self, fn, *args):
        with self._lock:
            if self._inflight >= self.capacity:
                return False
            if not self.bucket.take():
                return False
            self._inflight += 1
        try:
            self._pool.submit(self._run, fn, args)
        except RuntimeError:  # pool shut down
            with self._lock:
                self._inflight -= 1
            return False
        return True

    def _run(self, fn, args):
        threading.current_thread().dbname = self.dbname
        try:
            fn(*args)
        except Exception:
            _logger.exception("STYD channel: executor job failed")
        finally:
            with self._lock:
                self._inflight -= 1

    def shutdown(self, wait=False):
        self._pool.shutdown(wait=wait)


# ---------------------------------------------------------------------------
# the read-only cursor
# ---------------------------------------------------------------------------
@contextlib.contextmanager
def readonly_cursor(registry, statement_ms):
    """A fresh cursor whose transaction PostgreSQL keeps read-only, with a local
    statement timeout. Always rolled back, never committed."""
    cr = registry.cursor()
    try:
        cr.execute("SET TRANSACTION READ ONLY")
        cr.execute("SELECT set_config('statement_timeout', %s, true)", (str(int(statement_ms)),))
        yield cr
    finally:
        try:
            cr.rollback()
        finally:
            cr.close()


# ---------------------------------------------------------------------------
# the pairing must be approved by an Odoo admin, and be this database's
# ---------------------------------------------------------------------------
def check_pairing_approved(su_env, pairing_id):
    """Read the pairing row itself (not the stream's copy): a pairing an admin has
    not approved yet answers every request with ``pairing_not_approved``."""
    Pairing = su_env["styd.odoo.bridge.pairing"].sudo()
    row = Pairing.search([("pairing_id", "=", pairing_id or "-")], limit=1)
    if not row or row.state == "waiting_approval":
        raise proto.ChannelError("pairing_not_approved",
                                 "An Odoo administrator has not approved this pairing yet.")
    if row.state != "active":
        raise proto.ChannelError("not_paired", "This pairing is not active.")
    if not row._database_matches():
        # A copy of the paired database (the leader does not stream it either).
        raise proto.ChannelError("not_paired", "This pairing belongs to another database.")


# ---------------------------------------------------------------------------
# who may be asked as (section 7)
# ---------------------------------------------------------------------------
def check_member(su_env, member_uid, op, owner_uid):
    """Return the res.users record the op may run as, or raise ChannelError."""
    if not isinstance(member_uid, int) or isinstance(member_uid, bool) or member_uid < 1:
        raise proto.ChannelError("member_missing", "No usable member_uid.")
    if member_uid == SUPERUSER_ID:
        raise proto.ChannelError("member_not_allowed", "This Odoo user may not be asked as.")
    user = su_env["res.users"].with_context(active_test=False).browse(member_uid).exists()
    if not user or not user.active or user.share:
        raise proto.ChannelError("member_not_allowed", "This Odoo user may not be asked as.")
    icp = su_env["ir.config_parameter"]
    if _truthy(icp_get(icp, ICP_RESTRICT_GROUP, "False")):
        group = su_env.ref(MEMBER_GROUP_XMLID, raise_if_not_found=False)
        if not group or group not in user_groups(user):
            raise proto.ChannelError("member_not_allowed", "This Odoo user is not in the Speak To Your Database group.")
    if op in proto.OWNER_ONLY_OPS and member_uid != owner_uid:
        raise proto.ChannelError("member_not_allowed", "Only the reporting user may run this read.")
    return user


def member_context(user):
    """The member's own companies, lang and tz. Member rights and the owner are
    explicit arguments of the ORM entry points, never context keys from here."""
    companies = [user.company_id.id] + [c for c in user.company_ids.ids if c != user.company_id.id]
    return {
        "allowed_company_ids": companies,
        "lang": user.lang or "en_US",
        "tz": user.tz or "UTC",
    }


# ---------------------------------------------------------------------------
# the ops: (status, body, row_count, detail) as the routes answer
# ---------------------------------------------------------------------------
def _err(status, code, detail=None):
    body = {"ok": False, "error": code}
    if detail:
        body["detail"] = detail
    return status, body


# Owner-only ops answer a fixed message when they fail: an exception's text can
# carry internal details, so it is logged by type only.
OWNER_OP_FAILURES = {
    "health": ("health_build_failed", "The health payload could not be built."),
    "security.snapshot": ("snapshot_build_failed", "The security snapshot could not be built."),
    "users.directory": ("user_directory_build_failed", "The user directory could not be built."),
    "users.search": ("user_search_failed", "The user search failed."),
    "capabilities": ("capability_snapshot_build_failed", "The capability snapshot could not be built."),
}


def _run_owner_op(su_env, op, args, owner_uid):
    if op not in OWNER_OP_FAILURES:
        raise proto.ChannelError("op_not_allowed")
    service = su_env["styd.odoo.bridge.service"].sudo()
    try:
        if op == "health":
            return 200, service._build_health_payload(owner_uid=owner_uid), None, None
        if op == "security.snapshot":
            return 200, service._build_security_snapshot_payload(owner_uid=owner_uid), None, None
        if op == "users.directory":
            try:
                payload = service._build_user_directory_snapshot_payload(
                    cursor=args.get("cursor"), limit=args.get("limit"))
            except DirectoryPageError as exc:
                return _err(400, exc.code, exc.message) + (None, None)
            return 200, payload, len(payload.get("users") or []), None
        if op == "users.search":
            q = args.get("q")
            q = q[:USERS_SEARCH_MAX_LEN] if isinstance(q, str) else None
            payload = service._build_user_search_payload(q)
            return 200, payload, payload.get("count"), None
        return 200, service._build_capability_snapshot_payload(owner_uid=owner_uid), None, None
    except Exception as exc:
        code, message = OWNER_OP_FAILURES[op]
        _logger.warning("STYD channel: %s failed (error_type=%s)", op, type(exc).__name__)
        return _err(500, code, message) + (None, None)


def _run_member_op(env, op, args, owner_uid=None):
    orm = env["styd.odoo.bridge.orm"]
    mode = {"member_rights": True, "owner_uid": owner_uid}
    model = args.get("model")
    detail = "model=%s" % str(model)[:64]
    try:
        if op == "orm.models":
            # 0.13: "installed": true adds every other installed model the bridge serves.
            models_list = orm._orm_list_models(installed=args.get("installed") is True, **mode)
            return 200, {"ok": True, "access_mode": ORM_MEMBER_ACCESS_MODE, "models": models_list}, len(models_list), None
        if op == "orm.fields":
            fields_list = orm._orm_model_fields(model, rules=args.get("rules"), **mode)
            body = {"ok": True, "access_mode": ORM_MEMBER_ACCESS_MODE, "model": model, "fields": fields_list}
            return 200, body, len(fields_list), detail
        if op == "orm.search_read":
            result = orm._orm_search_read(
                model=model,
                domain=args.get("domain"),
                fields=args.get("fields"),
                limit=args.get("limit"),
                offset=args.get("offset"),
                order=args.get("order"),
                tz=args.get("tz"),
                tz_mode=args.get("tz_mode"),
                lang=args.get("lang"),
                company_ids=args.get("company_ids"),
                rules=args.get("rules"),  # 0.13: "owner_v1", or absent (0.12's rules)
                **mode
            )
        else:
            result = orm._orm_read_group(
                model=model,
                domain=args.get("domain"),
                group_by=args.get("group_by"),
                aggregates=args.get("aggregates"),
                limit=args.get("limit"),
                order=args.get("order"),
                tz=args.get("tz"),
                tz_mode=args.get("tz_mode"),
                lang=args.get("lang"),
                company_ids=args.get("company_ids"),
                offset=args.get("offset"),
                context_tz=args.get("context_tz"),
                rules=args.get("rules"),
                **mode
            )
        body = {"ok": True, "access_mode": ORM_MEMBER_ACCESS_MODE, "model": model}
        body.update(result)
        return 200, body, result.get("returned_count"), detail
    except StydOrmError as exc:
        # (0.13: odoo_access_denied answers 403; every other refusal 400, as before.)
        return _err(getattr(exc, "status", 400), exc.code, exc.message) + (None, detail)
    except AccessError:
        return _err(403, "access_denied", ACCESS_DENIED_DETAIL) + (None, detail)
    except Exception as exc:
        _logger.warning("STYD channel: %s failed (model=%s, error_type=%s)", op, str(model)[:64], type(exc).__name__)
        message = {
            "orm.models": "Failed to list models.",
            "orm.fields": "Failed to read fields.",
        }.get(op, "Query failed.")
        return _err(500, "orm_error", message) + (None, detail)


DISCUSS_HR_SHARED_DETAIL = "HR is answered only in a direct message with the assistant."
DISCUSS_ACTIVE_STATES = ("pending", "sent")


def discuss_read_guard(su_env, pairing_id, user, args):
    """Reads STYD makes for a Discuss question carry ``discuss_question_id``
    (docs/DISCUSS_CONTRACT.md). They must be for an open question of this
    member on this pairing; in a conversation others can read, HR is refused.
    Returns a route-like refusal tuple, None to go on, or raises ChannelError."""
    qid = args.get("discuss_question_id")
    if qid is None:
        return None
    question = None
    if isinstance(qid, str) and proto.QUESTION_ID_RE.match(qid):
        question = su_env["styd.discuss.question"].sudo().search([("question_id", "=", qid)], limit=1)
    if not question or question.pairing_ref != pairing_id or question.user_id.id != user.id \
            or question.state not in DISCUSS_ACTIVE_STATES:
        raise proto.ChannelError("discuss_question_unknown",
                                 "This read is not for an open Discuss question of this member.")
    model = args.get("model")
    hr = model in ORM_HR_MODELS or (
        model == ORM_TIMESHEET_MODEL
        and not su_env["styd.odoo.bridge.orm"]._orm_journal_items_only(args.get("domain"), model))
    # (0.13.1: with "rules": "owner_v1" HR is read like every model, in any conversation:
    #  what the asker may see in Odoo, the asker may ask.)
    if question.shared and hr and args.get("rules") != anym.OWNER_RULES:
        return _err(400, "model_not_allowed", DISCUSS_HR_SHARED_DETAIL) + (None, "model=%s" % str(model)[:64])
    return None


# ---------------------------------------------------------------------------
# one request, end to end
# ---------------------------------------------------------------------------
def execute_request(dbname, pairing, fields, args, timeout_ms=None, registry=None, handover=None):
    """Run a verified request envelope and return its result message (section 6.3).

    ``pairing``: the pairing snapshot (``pairing_id``, ``owner_uid``).
    ``fields``: the envelope's signed fields. ``args``: the parsed args_json.
    ``handover``: a callable, true once this process stops leading the channel.
    A request that fails while it is true (before the op ran, or with a 500 from
    the op, which a stopping process can cause) answers module_error with the
    error_type leader_handover: STYD retries it, and the next leader answers.
    """
    t0 = time.perf_counter()
    op = fields.get("op")
    member_uid = fields.get("member_uid")
    out = {"t": "result", "id": fields.get("id")}
    audit = {"outcome": "denied", "reason_code": None, "http_status": 0, "row_count": None, "detail": None}
    try:
        if op not in proto.OPS:
            raise proto.ChannelError("op_not_allowed", "This op is not served by the channel.")
        registry = registry or Registry(dbname)
        stmt_ms = proto.statement_timeout_ms(timeout_ms)
        with readonly_cursor(registry, stmt_ms) as cr:
            su_env = api.Environment(cr, SUPERUSER_ID, {})
            if not _truthy(icp_get(su_env["ir.config_parameter"], ICP_ENABLED, "False")):
                raise proto.ChannelError("bridge_disabled", "The Bridge is switched off in Odoo.")
            check_pairing_approved(su_env, pairing.get("pairing_id"))
            user = check_member(su_env, member_uid, op, pairing.get("owner_uid"))
            if op == "health" or op in proto.OWNER_ONLY_OPS:
                status, body, rows, detail = _run_owner_op(su_env, op, args, pairing.get("owner_uid"))
            else:
                guarded = discuss_read_guard(su_env, pairing.get("pairing_id"), user, args)
                if guarded:
                    status, body, rows, detail = guarded
                else:
                    env = api.Environment(cr, user.id, member_context(user))
                    status, body, rows, detail = _run_member_op(env, op, args, pairing.get("owner_uid"))
        if status >= 500 and _handing_over(handover):
            # The op failed while this process was stopping: retryable, not the op's 500.
            _logger.warning("STYD channel: %s answered %s during a leader handover (module_error, error_type=%s)",
                            op, status, ERROR_TYPE_HANDOVER)
            out.update(ok=False, error=module_error(ERROR_TYPE_HANDOVER))
            audit.update(outcome="error", reason_code=MODULE_ERROR, detail=ERROR_TYPE_HANDOVER)
        else:
            out.update(ok=True, status=status, body=body)
            audit.update(
                outcome="granted" if status == 200 else ("error" if status >= 500 else "denied"),
                reason_code="ok" if status == 200 else (body.get("error") if isinstance(body, dict) else "error"),
                http_status=status,
                row_count=rows,
                detail=detail,
            )
    except proto.ChannelError as exc:
        out.update(ok=False, error={"code": exc.code, "message": exc.message})
        audit.update(reason_code=exc.code)
    except Exception as exc:
        error_type = ERROR_TYPE_HANDOVER if _handing_over(handover) else module_error_type(exc)
        _logger.warning("STYD channel: request failed before the op ran (op=%s, error_type=%s, exception=%s)",
                        op, error_type, type(exc).__name__)
        out.update(ok=False, error=module_error(error_type))
        audit.update(outcome="error", reason_code=MODULE_ERROR, detail=error_type)
    out["exec_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
    write_audit(
        registry or Registry(dbname),
        op=op if isinstance(op, str) else "?",
        member_uid=member_uid if isinstance(member_uid, int) else 0,
        pairing_id=pairing.get("pairing_id"),
        duration_ms=out["exec_ms"],
        **audit,
    )
    return out


def _handing_over(handover):
    try:
        return bool(handover and handover())
    except Exception:
        return False


def refusal(request_id, code, message=None):
    """An ok:false result for a request the module did not run."""
    return {"t": "result", "id": request_id, "ok": False, "error": {"code": code, "message": message or code}, "exec_ms": 0.0}


def handover_refusal(request_id):
    """The answer to a request this process took but will not run or finish: it
    stops leading the channel (module_error, error_type leader_handover)."""
    error = module_error(ERROR_TYPE_HANDOVER)
    return refusal(request_id, error["code"], error["message"])


def write_audit(registry, op, member_uid, pairing_id, duration_ms, outcome, reason_code, http_status,
                row_count=None, detail=None):
    """One audit row per op, on its own cursor (committed). Never raises."""
    try:
        with registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            env["styd.odoo.bridge.access.log"].sudo().create({
                "endpoint": "channel:%s" % str(op)[:64],
                "method": "CHANNEL",
                "outcome": outcome,
                "reason_code": reason_code,
                "http_status": http_status or 0,
                "member_uid": member_uid or 0,
                "pairing_ref": pairing_id,
                "duration_ms": duration_ms,
                "row_count": row_count or 0,
                "detail": str(detail)[:AUDIT_DETAIL_MAX_LEN] if detail else None,
            })
    except Exception:
        _logger.exception("STYD channel: audit log write FAILED (op=%s, outcome=%s, reason=%s)", op, outcome, reason_code)
