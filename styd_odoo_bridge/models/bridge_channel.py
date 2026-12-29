"""Bridge outbound channel: Odoo opens a connection OUT to STYD.

Shape (Bridge channel protocol, version 1):
  * ONE entry point, ``ensure_channel(dbname)`` ("make sure the channel runs"):
    cheap, idempotent, never raises. Every path calls it: the one-minute
    ``ir.cron`` keeper (the trigger at boot runs the keeper), web traffic
    (``ir.http._post_dispatch``: ``ensure_channel_from_web``, at most once per
    ``WEB_ENSURE_EVERY_S`` per process, in a thread of its own), and the
    pairing screen once a pairing is made or approved
    (``ensure_channel_in_background``, after the commit). Odoo.sh runs
    scheduled actions best-effort and recycles workers often: the cron alone
    is not enough there;
  * ``ensure_channel`` calls ``ensure_runner(dbname)`` when the channel is
    wanted (Bridge on, and a pairing of THIS database that a runner streams);
  * ``ensure_runner`` starts at most one ``ChannelRunner`` daemon thread per
    process and database; that thread takes a PostgreSQL session advisory lock
    on its OWN connection (outside Odoo's pool, which cron workers close), so
    exactly one process per database talks to the hub;
  * a process that finds the lock taken stands by: it tries the lock again every
    few seconds (one ``pg_try_advisory_lock`` on one kept connection), so when
    the leader's cron worker is replaced (hosted Odoo does it every few
    minutes) it takes the channel over within seconds, not at the next keeper
    run;
  * a leader that stops (its process exits, or the channel stops) answers the
    requests it still holds with a retryable ``module_error`` (error_type
    ``leader_handover``) before it lets the lock go, then triggers the keeper
    cron, so a cron worker with no standby yet takes over within seconds too;
  * the leader runs one ``PairingStream`` per active pairing: a hello, then two
    long-polls outstanding over HTTPS with ``requests``, with backoff and jitter,
    and the hub's clock offset;
  * every message from the hub is verified (signature, pairing, timestamp,
    replay) before anything runs; requests go to the executor
    (``bridge_channel_executor``), whose results are posted at once.

TLS is always verified (or against the custom CA bundle setting). There is no
switch to skip verification. ``HTTPS_PROXY`` is honoured by ``requests``.
"""

import atexit
import base64
import datetime
import functools
import hashlib
import logging
import os
import platform
import random
import socket
import threading
import time
import urllib.parse

import psycopg2
import requests

import odoo
from odoo import SUPERUSER_ID, api, models
from odoo import fields as odoo_fields
from odoo.modules.registry import Registry

from . import bridge_channel_executor as executor_mod
from . import bridge_channel_protocol as proto
from . import bridge_scene as scene_mod

_logger = logging.getLogger(__name__)

MODULE_NAME = "styd_odoo_bridge"
KEEPER_CRON_XMLID = "styd_odoo_bridge.ir_cron_styd_bridge_channel_keeper"

ICP_HUB_URL = "styd_odoo_bridge.channel_hub_url"
ICP_CA_BUNDLE = "styd_odoo_bridge.channel_ca_bundle"
ICP_BASE_URL = "web.base.url"
DEFAULT_HUB_URL = "https://speaktoyourdatabase.com"
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")

PATH_PAIR = "/bridge/v1/pair"
PATH_POLL = "/bridge/v1/poll"
PATH_RESULT = "/bridge/v1/result"
PATH_EVENT = "/bridge/v1/event"

# pg_try_advisory_lock(bigint): one channel leader per database ("STYDB2").
LOCK_KEY = 0x535459444232

POLLERS = 2
POLL_TIMEOUT = (10, 40)    # hold 25 s + 15
POST_TIMEOUT = (10, 30)
REFRESH_S = 10             # leader: re-read pairings, settings (fresh), lock health
STANDBY_RETRY_S = 3.0      # standby: try the leader lock this often (one cheap query)...
STANDBY_JITTER_S = 1.0     # ...plus up to this much, so standbys do not try together
HANDOVER_GRACE_S = 2.0     # a stopping leader lets the requests in flight finish this long
HANDOVER_POST_TIMEOUT = 5  # then posts the rest's answers once, with this timeout (s)
SEEN_GC_S = 60
STATUS_WRITE_S = 60        # last_seen_at written at most once a minute
# 401 not_paired (a hub that has just started can say it before its store is ready):
# wait 15, 30, 60, 120, 240, 480 s on the first refusals, then NOT_PAIRED_RETRY_S on
# every next one. The first good answer starts the ladder again.
NOT_PAIRED_STEPS_S = (15, 30, 60, 120, 240, 480)
NOT_PAIRED_RETRY_S = 600
# A hello refused because the hub pinned another database (a copy or a move):
# wait at least this long, or the hub's retry_after_s when it says more.
PAIRING_MOVED_RETRY_S = 300
TOO_OLD_RETRY_S = 600      # 426: a one-off refusal costs 10 minutes, not an hour
DEFAULT_RETRY_AFTER_S = 60
# Web traffic checks the channel at most this often per process and database
# (an in-memory time: the fast path reads no table and writes nothing).
WEB_ENSURE_EVERY_S = 30.0

# ---------------------------------------------------------------------------
# 0.12.4: a steadier channel on multi-worker servers (Odoo.sh)
# ---------------------------------------------------------------------------
# Odoo's prefork server retires a worker whose VIRTUAL memory passes
# limit_memory_soft. Each thread the channel runs gets its own glibc malloc
# arena (64 MB of address space each on 64-bit Linux), so the worker holding
# the channel was always the largest one and was retired first; the next worker
# took the channel, and so on (lab: ~790 MB virtual for the leader against ~425
# MB for the others, the same resident memory). Fix 1 caps the arenas the way
# Odoo itself does for its threaded server (odoo/service/server.py, start()).
# Fix 2 makes the hello's ``instance`` one value per server run, so a worker
# that takes over the channel is not seen as another Odoo.
M_ARENA_MAX = -8          # glibc mallopt() parameter
CHANNEL_ARENA_MAX = 2     # the value Odoo uses for its threaded server


def _odoo_server():
    """Odoo's running server object (set in the master before the registries are
    preloaded, inherited by every forked worker), or None (shell, tests)."""
    try:
        from odoo.service import server as server_mod
        return getattr(server_mod, "server", None)
    except Exception:
        return None


def is_prefork_server(srv=None):
    """True in a multi-worker (``--workers`` > 0) Odoo: its master or a worker.
    False for the threaded server (``--workers=0``) and the gevent process."""
    if odoo.evented:
        return False
    srv = _odoo_server() if srv is None else srv
    if srv is not None:
        try:
            from odoo.service.server import PreforkServer
            return isinstance(srv, PreforkServer)
        except Exception:
            pass
    try:
        return int(odoo.tools.config.get("workers") or 0) > 0
    except Exception:
        return False


def cap_malloc_arenas(limit=CHANNEL_ARENA_MAX):
    """Fix 1: cap glibc's malloc arenas in a prefork Odoo process. Returns
    "applied", "skipped" (not prefork, not Linux glibc, or MALLOC_ARENA_MAX set by
    the admin: their choice wins) or "failed". Never raises."""
    try:
        if not is_prefork_server():
            return "skipped"
        if platform.system() != "Linux" or platform.libc_ver()[0] != "glibc":
            return "skipped"
        if "MALLOC_ARENA_MAX" in os.environ:
            return "skipped"
        import ctypes
        libc = ctypes.CDLL("libc.so.6")
        if libc.mallopt(ctypes.c_int(M_ARENA_MAX), ctypes.c_int(int(limit))) != 1:
            raise OSError("mallopt refused M_ARENA_MAX")
        return "applied"
    except Exception as exc:
        _logger.info("STYD channel: could not cap memory arenas (%s); the channel works as before", type(exc).__name__)
        return "failed"


def _process_start_ticks(pid):
    """When process ``pid`` started (clock ticks since boot, /proc/<pid>/stat
    field 22), or None where there is no /proc."""
    try:
        with open("/proc/%d/stat" % int(pid)) as fh:
            # the process name (field 2) may hold spaces and parentheses: split after its last ")"
            return int(fh.read().rsplit(")", 1)[1].split()[19])
    except Exception:
        return None


def server_run_instance():
    """Fix 2: the hello's ``instance``, one value for the whole Odoo server run
    (protocol section 16). Multi-worker: the host name, the prefork master's pid
    and the master's start time, the same in every worker of the run (and in the
    worker that replaces a retired one). ``--workers=0`` (threaded): this
    process's own pid and start time. Separate hosts or containers get different
    values (accepted). Where the start time cannot be read (no /proc), a random
    value per process, as before 0.12.4. Never raises."""
    try:
        srv = _odoo_server()
        if is_prefork_server(srv):
            server_pid = getattr(srv, "pid", None) or os.getppid()
        else:
            server_pid = os.getpid()
        started = _process_start_ticks(server_pid)
        if started is None:
            return proto.new_instance_id()
        seed = "styd-bridge-instance|%s|%s|%s" % (socket.gethostname(), server_pid, started)
        digest = hashlib.sha256(seed.encode("utf-8")).digest()[:12]
        return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    except Exception:
        return proto.new_instance_id()


# At import: in the master when Odoo preloads the database (-d), so every forked
# worker inherits the cap; else in each worker that loads the module.
ARENA_CAP = cap_malloc_arenas()
_ARENA_CAP_LOGGED = False

# The hello's ``instance``: one value per Odoo server run (protocol section 16).
PROCESS_INSTANCE = server_run_instance()

_RUNNERS = {}
_RUNNERS_LOCK = threading.Lock()
# dbname -> time.monotonic() before which web traffic does not check again
_WEB_NEXT = {}
_WEB_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# settings
# ---------------------------------------------------------------------------
def check_hub_url(url):
    """Normalised hub base URL, or ValueError. HTTPS only; plain http is accepted
    for a loopback host (development and the module's own tests)."""
    url = (url or "").strip()
    parts = urllib.parse.urlsplit(url)
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("The hub URL must be a plain https:// address.")
    if parts.path not in ("", "/"):
        raise ValueError("The hub URL must not contain a path.")
    host = (parts.hostname or "").lower()
    if not host:
        raise ValueError("The hub URL has no host.")
    if parts.scheme == "https":
        pass
    elif parts.scheme == "http" and host in LOOPBACK_HOSTS:
        pass
    else:
        raise ValueError("The hub URL must start with https://.")
    return "%s://%s" % (parts.scheme, parts.netloc)


def resolve_verify(ca_bundle):
    """``True`` (system CAs) or the path of the custom CA bundle. Never False."""
    ca_bundle = (ca_bundle or "").strip()
    if not ca_bundle:
        return True
    if not os.path.isfile(ca_bundle) or not os.access(ca_bundle, os.R_OK):
        raise ValueError("The CA bundle file does not exist or cannot be read.")
    return ca_bundle


# The parameters the running leader must see within its tick.
# ``get_param`` is cached per process and the leader's process clears that cache
# only when it runs a cron job, so a corrected hub URL or CA bundle took up to
# 75 s. ``PairingStore.load`` reads these straight from the table instead.
FRESH_PARAMS = (
    executor_mod.ICP_ENABLED,
    ICP_HUB_URL,
    ICP_CA_BUNDLE,
    executor_mod.ICP_RATE,
    executor_mod.ICP_BURST,
    ICP_BASE_URL,
)


def read_params_fresh(cr, keys=FRESH_PARAMS):
    """``{key: value}`` from ``ir_config_parameter`` itself, never the ORM cache."""
    cr.execute("SELECT key, value FROM ir_config_parameter WHERE key IN %s", (tuple(keys),))
    return dict(cr.fetchall())


def read_settings(env, fresh=False):
    """The channel settings. ``fresh``: the channel parameters come from the table
    (the leader's tick), not from the per-process ``get_param`` cache."""
    icp = env["ir.config_parameter"].sudo()
    if fresh:
        raw = read_params_fresh(env.cr)
        get = raw.get
    else:
        def get(key):
            return executor_mod.icp_get(icp, key)
    return {
        "enabled": executor_mod._truthy(get(executor_mod.ICP_ENABLED) or "False"),
        "hub_url": get(ICP_HUB_URL) or DEFAULT_HUB_URL,
        "ca_bundle": get(ICP_CA_BUNDLE) or "",
        "rate": executor_mod.parse_limit(get(executor_mod.ICP_RATE), executor_mod.DEFAULT_RATE),
        "burst": executor_mod.parse_limit(get(executor_mod.ICP_BURST), executor_mod.DEFAULT_BURST),
        "db_uuid": executor_mod.icp_get(icp, "database.uuid", "") or "",
        # The address Odoo users open, sent at pairing and in every hello.
        "public_url": proto.clean_public_url(get(ICP_BASE_URL)),
    }


def module_version():
    """The add-on's own ``x.y.z``, from its manifest (Odoo 15 has no ``get_manifest``)."""
    try:
        from odoo.modules import module as odoo_module
        reader = getattr(odoo_module, "get_manifest", None) or odoo_module.load_information_from_description_file
        manifest = reader(MODULE_NAME) or {}
    except Exception:  # pragma: no cover - a broken install
        manifest = {}
    return proto.module_version_from_manifest(manifest.get("version"))


def odoo_series():
    return "%s.0" % odoo.release.version_info[0]


# ---------------------------------------------------------------------------
# no network under test
# ---------------------------------------------------------------------------
# Odoo runs the tests of every installed module on the customer's own database
# (Odoo.sh builds). Under test the add-on never reaches out: no post to any hub but
# a fake one on this machine, no channel thread from the keeper.
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def under_test():
    """True while Odoo runs tests (``current_test`` on every version; the thread
    flag Odoo sets on its test thread before 19)."""
    if getattr(threading.current_thread(), "testing", False):
        return True
    return bool(getattr(odoo.modules.module, "current_test", None))


def is_loopback_url(url):
    try:
        return (urllib.parse.urlsplit(url).hostname or "") in LOOPBACK_HOSTS
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# HTTP to the hub
# ---------------------------------------------------------------------------
class HubClient:
    """POSTs to the hub; one ``requests.Session`` per thread (keep-alive)."""

    def __init__(self, base_url, verify=True):
        self.base_url = check_hub_url(base_url)
        if verify is False:  # defence in depth: there is no such setting
            raise ValueError("TLS verification cannot be switched off.")
        self.verify = verify
        self._local = threading.local()

    def _session(self):
        s = getattr(self._local, "session", None)
        if s is None:
            s = requests.Session()
            s.verify = self.verify
            self._local.session = s
        return s

    def post(self, path, body, headers=None, timeout=POST_TIMEOUT):
        """Send ``body`` (bytes, sent as is) and return ``(status, json or None)``.
        Network errors raise ``requests.RequestException``; so does any post under
        test to a hub that is not on this machine (see ``under_test``)."""
        if under_test() and not is_loopback_url(self.base_url):
            raise requests.ConnectionError("STYD bridge: no network under test")
        hdrs = {"Content-Type": "application/json"}
        hdrs.update(headers or {})
        r = self._session().post(
            self.base_url + path,
            data=body,
            headers=hdrs,
            timeout=timeout,
            verify=self.verify,
            allow_redirects=False,
        )
        try:
            data = r.json()
        except ValueError:
            data = None
        return r.status_code, data if isinstance(data, dict) else None


class SignedClient:
    """Upstream signing (section 4.2) for one pairing, with the hub's clock offset."""

    def __init__(self, hub, pairing_id, secret_getter, offset_ms=0):
        self.hub = hub
        self.pairing_id = pairing_id
        self.secret_getter = secret_getter
        self.offset_ms = int(offset_ms or 0)

    def now_ms(self):
        return int(time.time() * 1000) + self.offset_ms

    def learn(self, data):
        st = data.get("server_time") if isinstance(data, dict) else None
        if isinstance(st, int) and not isinstance(st, bool) and st > 0:
            self.offset_ms = st - int(time.time() * 1000)

    def post(self, path, payload, timeout=POST_TIMEOUT, retry_stale=True):
        # Build the bytes once, sign them, send the same bytes (data=, never json=).
        body = executor_mod.dumps(payload).encode("utf-8")
        secret = self.secret_getter()
        headers = proto.upstream_headers(secret, path, self.pairing_id, self.now_ms(), body)
        status, data = self.hub.post(path, body, headers, timeout)
        self.learn(data)
        if retry_stale and status == 401 and (data or {}).get("code") == "stale_request":
            return self.post(path, payload, timeout, retry_stale=False)
        return status, data


# ---------------------------------------------------------------------------
# DB access for the threads (each call opens and closes its own cursor)
# ---------------------------------------------------------------------------
class PairingStore:
    def __init__(self, dbname, registry=None):
        self.dbname = dbname
        self._registry = registry

    @property
    def registry(self):
        return self._registry or Registry(self.dbname)

    def _env(self, cr):
        return api.Environment(cr, SUPERUSER_ID, {})

    def load(self):
        """Settings and the streamable pairings; None when the module is gone."""
        registry = self.registry
        if "styd.odoo.bridge.pairing" not in registry:
            return None
        with registry.cursor() as cr:
            cr.execute("SELECT state FROM ir_module_module WHERE name = %s", (MODULE_NAME,))
            row = cr.fetchone()
            if not row or row[0] not in ("installed", "to upgrade"):
                return None
            env = self._env(cr)
            settings = read_settings(env, fresh=True)
            Pairing = env["styd.odoo.bridge.pairing"].sudo()
            Pairing._mark_copied()  # a copy of the database never streams
            pairings = [p._snapshot() for p in Pairing.search(Pairing._streamable_domain())]
            return {"settings": settings, "pairings": pairings}

    def get(self, row_id):
        with self.registry.cursor() as cr:
            rec = self._env(cr)["styd.odoo.bridge.pairing"].sudo().browse(row_id).exists()
            return rec._snapshot() if rec else None

    def write(self, row_id, values):
        with self.registry.cursor() as cr:
            rec = self._env(cr)["styd.odoo.bridge.pairing"].sudo().browse(row_id).exists()
            if rec:
                rec.write(values)
            return bool(rec)

    def accepted_secrets(self, row_id):
        with self.registry.cursor() as cr:
            rec = self._env(cr)["styd.odoo.bridge.pairing"].sudo().browse(row_id).exists()
            return rec._accepted_secrets() if rec else []

    def revoke(self, row_id, reason):
        with self.registry.cursor() as cr:
            rec = self._env(cr)["styd.odoo.bridge.pairing"].sudo().browse(row_id).exists()
            if rec:
                rec._revoke(reason)

    def delete(self, row_id):
        with self.registry.cursor() as cr:
            self._env(cr)["styd.odoo.bridge.pairing"].sudo().browse(row_id).exists().unlink()

    def after_paired(self, row_id):
        """The hub confirmed the pairing: approved at once when the typer's
        verified email is the email of the administrator who showed the code,
        else that administrator is asked (Discuss). Never raises."""
        try:
            with self.registry.cursor() as cr:
                env = self._env(cr)
                rec = env["styd.odoo.bridge.pairing"].sudo().browse(row_id).exists()
                if rec:
                    return env["styd.odoo.bridge.channel.wizard"]._after_paired(rec)
        except Exception:
            _logger.warning("STYD channel: could not approve or announce a new pairing")
        return None

    def persist_seen(self, request_id, now_ms):
        try:
            with self.registry.cursor() as cr:
                return self._env(cr)["styd.odoo.bridge.channel.seen"]._record_raw(cr, request_id, now_ms)
        except Exception:
            # The table is a second line of defence; the in-memory cache already passed.
            _logger.warning("STYD channel: could not store a seen request id")
            return True

    def gc_seen(self, now_ms):
        with self.registry.cursor() as cr:
            self._env(cr)["styd.odoo.bridge.channel.seen"]._gc_raw(cr, now_ms)


# ---------------------------------------------------------------------------
# one pairing's stream
# ---------------------------------------------------------------------------
class PairingStream:
    def __init__(self, runner, snapshot):
        self.runner = runner
        self.dbname = runner.dbname
        self.pairing = dict(snapshot)
        self.row_id = snapshot["id"]
        self.pairing_id = snapshot["pairing_id"]
        self._plock = threading.Lock()
        self.signer = SignedClient(runner.hub, self.pairing_id, self.current_secret, snapshot.get("clock_offset_ms"))
        self.replay = proto.ReplayCache(persist=runner.store.persist_seen)
        self.stop_event = threading.Event()
        self.ready = threading.Event()
        self._hello_lock = threading.Lock()
        self._gen = 0
        self._state_lock = threading.Lock()
        self.failures = 0
        self.not_paired_count = 0
        self.pause_until = 0.0
        self.version = None
        self.status = "starting"
        self._status_written = None
        self._last_seen_write = 0.0
        # The two poll threads can set the status at once: one write at a time, or
        # PostgreSQL refuses the second ("could not serialize access") with an ERROR line.
        self._status_lock = threading.Lock()
        # One value for the Odoo server run (0.12.4; before: per process): the hub
        # delivers a Discuss answer only to the instance that was live when the
        # question was asked.
        self.instance = PROCESS_INSTANCE
        self.threads = []
        self.stats = {"polls": 0, "requests": 0, "results": 0, "pongs": 0}
        # Requests taken and not answered yet (id -> True). Whoever claims an id
        # first answers it: the op when it ends, or the handover when this
        # process stops leading. Never two answers for one request.
        self._pending = {}
        self._pending_lock = threading.Lock()

    # -- secrets ---------------------------------------------------------------
    def current_secret(self):
        with self._plock:
            return self.pairing.get("secret")

    def accepted_secrets(self):
        now = odoo_fields.Datetime.now()
        with self._plock:
            out = [self.pairing.get("secret"), self.pairing.get("pending_secret")]
            until = self.pairing.get("previous_secret_until")
            if self.pairing.get("previous_secret") and until and until > now:
                out.append(self.pairing.get("previous_secret"))
        return [s for s in out if s]

    def refresh(self, snapshot):
        """The leader re-read the row. Secrets are left alone: only this stream
        changes them (rotation), and a snapshot read just before a rotation must
        not undo it. An unpair elsewhere makes the row unwanted: the leader stops us."""
        with self._plock:
            for key in ("owner_uid", "workspace_label", "state"):
                self.pairing[key] = snapshot.get(key)

    # -- lifecycle --------------------------------------------------------------
    def start(self):
        for idx in range(POLLERS):
            t = threading.Thread(
                target=self._poll_loop, args=(idx,), daemon=True,
                name="styd-channel-poll-%s-%d" % (self.pairing_id[-6:], idx),
            )
            t.start()
            self.threads.append(t)

    def stop(self):
        self.stop_event.set()
        self.ready.set()  # wake pollers waiting for a hello

    def alive(self):
        return any(t.is_alive() for t in self.threads)

    # -- the poll loop ------------------------------------------------------------
    def _wait(self, seconds):
        return self.stop_event.wait(max(0.0, seconds))

    def _poll_loop(self, idx):
        threading.current_thread().dbname = self.dbname
        while not self.stop_event.is_set():
            delay = self.pause_until - time.monotonic()
            if delay > 0:
                self._wait(min(delay, REFRESH_S))
                continue
            try:
                self.poll_once()
            except requests.RequestException as exc:
                _logger.info("STYD channel: poll failed (%s)", type(exc).__name__)
                self._fail("network")
            except Exception:
                _logger.exception("STYD channel: poll loop error")
                self._fail("module_error")
            scene_mod.publish_accepts(self.runner)

    def poll_once(self):
        if not self.ready.is_set():
            if not self._hello_lock.acquire(blocking=False):
                self.ready.wait(1.0)
                return
            try:
                if self.ready.is_set() or self.stop_event.is_set():
                    return
                gen = self._gen
                status, data = self.signer.post(PATH_POLL, {"t": "poll", "hello": self.hello()}, timeout=POLL_TIMEOUT)
                if self._handle_answer(status, data, gen, with_hello=True) and not self.stop_event.is_set():
                    with self._state_lock:
                        self._gen += 1
                    self.ready.set()
            finally:
                self._hello_lock.release()
            return
        gen = self._gen
        status, data = self.signer.post(PATH_POLL, {"t": "poll"}, timeout=POLL_TIMEOUT)
        self._handle_answer(status, data, gen)

    def hello(self):
        info = self.runner.info
        return {
            "t": "hello",
            "protocol": list(proto.PROTOCOL_VERSIONS),
            "module_version": info["module_version"],
            "odoo_series": info["odoo_series"],
            "db_uuid": info["db_uuid"],
            "public_url": info.get("public_url"),
            "ops": list(proto.OPS),
            "features": list(proto.FEATURES),
            "instance": self.instance,
        }

    def _session_lost(self, gen):
        """The hub has no session for us (409, 401, 426): the next poll says hello.
        Only for the session this poll belonged to, so a late 409 from an old
        session does not replace a fresh one."""
        with self._state_lock:
            if gen == self._gen:
                if self.ready.is_set():  # (not while the next hello is being answered)
                    self.version = None
                self.ready.clear()

    def accepts(self):
        """What STYD said it takes in its answer to the last hello, while the line is up."""
        if self.stop_event.is_set() or self.status != "ok":
            return []
        return scene_mod.accepted_words(self.version)

    def _fail(self, code):
        self.failures += 1
        self.pause_until = time.monotonic() + proto.backoff_delay(self.failures)
        self._set_status(code)

    def _handle_answer(self, status, data, gen, with_hello=False):
        """Handle a poll answer; True when it was a good batch."""
        data = data or {}
        code = data.get("code")
        self.stats["polls"] += 1
        if status == 200 and data.get("t") == "batch":
            self.failures = 0
            self.not_paired_count = 0
            self._set_status("ok", seen=True)
            for msg in data.get("messages") or []:
                if not self.stop_event.is_set():
                    self.dispatch(msg)
                elif isinstance(msg, dict) and msg.get("t") == "request":
                    # A poll that was out when this stream stopped: its requests are
                    # answered (retryable) instead of left to the hub's timeout.
                    self.dispatch(msg)
            return True
        if status == 409 and code == "pairing_moved":
            # The hub pinned another database to this pairing: this one is a copy or was
            # moved. Stop polling, say so in the wizard, never retry before retry_after_s.
            self._session_lost(gen)
            retry = data.get("retry_after_s")
            retry = retry if isinstance(retry, (int, float)) and not isinstance(retry, bool) else 0
            self.pause_until = time.monotonic() + min(max(float(retry), PAIRING_MOVED_RETRY_S), 3600.0)
            self._set_status("pairing_moved")
            return False
        if status == 409 and not with_hello:  # hello_required: resend at once with a hello
            self._session_lost(gen)
            return False
        if status == 401 and code == "not_paired":
            # Not an unpair (it can be a store hiccup): keep the pairing, retry soon at
            # first, then every 10 min.
            self._session_lost(gen)
            self.pause_until = time.monotonic() + self._not_paired_delay()
            self._set_status("not_paired")
            return False
        if status == 426:
            self._session_lost(gen)
            self.pause_until = time.monotonic() + TOO_OLD_RETRY_S
            self._set_status(code if code in ("module_too_old", "protocol_unsupported") else "module_too_old")
            return False
        if status == 429:
            retry = data.get("retry_after_s")
            retry = retry if isinstance(retry, (int, float)) and retry > 0 else DEFAULT_RETRY_AFTER_S
            self.pause_until = time.monotonic() + min(float(retry), 3600.0)
            self._set_status(code or "rate_limited")
            return False
        if status == 401:
            self._session_lost(gen)
        self._fail(code or ("http_%s" % status))
        return False

    def _not_paired_delay(self):
        """15, 30, 60, 120, 240, 480 s, then NOT_PAIRED_RETRY_S (reset by a good batch)."""
        with self._state_lock:
            steps = NOT_PAIRED_STEPS_S
            delay = steps[self.not_paired_count] if self.not_paired_count < len(steps) else NOT_PAIRED_RETRY_S
            self.not_paired_count += 1
            return delay

    def _set_status(self, code, seen=False):
        self.status = code
        with self._status_lock:
            self._write_status(code, seen)

    def _write_status(self, code, seen):
        now = time.monotonic()
        changed = code != self._status_written
        due = seen and now - self._last_seen_write >= STATUS_WRITE_S
        if not changed and not due:
            return
        values = {"status_code": code, "clock_offset_ms": int(self.signer.offset_ms)}
        if changed:
            values["status_since"] = odoo_fields.Datetime.now()
        if seen:
            values["last_seen_at"] = odoo_fields.Datetime.now()
            self._last_seen_write = now
        try:
            self.runner.store.write(self.row_id, values)
            self._status_written = code
        except Exception:
            _logger.warning("STYD channel: could not write the pairing status")

    # -- messages from the hub ----------------------------------------------------
    def dispatch(self, msg):
        t = msg.get("t") if isinstance(msg, dict) else None
        if t == "version":
            self.version = msg
            return
        if t not in ("request",) + tuple(proto.CONTROL_OP_FOR_T) + tuple(proto.DISCUSS_OP_FOR_T):
            return  # unknown t: ignored (forward compatibility)
        try:
            fields, args = proto.check_envelope(
                msg, self.pairing_id, self.accepted_secrets(), self.signer.now_ms(), self.replay)
        except proto.ChannelError as exc:
            msg_id = msg.get("id")
            _logger.warning("STYD channel: refused a %s message (code=%s)", t, exc.code)
            answerable = exc.code in ("wrong_pairing", "bad_signature", "stale_request")
            if t == "request" and answerable and isinstance(msg_id, str) and proto.REQUEST_ID_RE.match(msg_id):
                self._spawn(self.post_results, [executor_mod.refusal(msg_id, exc.code)])
            # A replayed id is only logged: its first copy already has (or will have) its result.
            return
        self._maybe_promote_pending(msg, fields)
        if t == "request":
            self.stats["requests"] += 1
            if fields["op"] not in proto.OPS:
                self._spawn(self.post_results, [executor_mod.refusal(fields["id"], "op_not_allowed")])
                return
            if self.runner.handing_over or self.stop_event.is_set():
                self._spawn(self.post_results, [executor_mod.handover_refusal(fields["id"])])
                return
            self._track(fields["id"])
            if not self.runner.executor.try_submit(self._run_request, fields, args, msg.get("timeout_ms")):
                if self._claim(fields["id"]):
                    answer = executor_mod.handover_refusal(fields["id"]) if self.runner.handing_over else \
                        executor_mod.refusal(fields["id"], "busy", "The Odoo module is busy.")
                    self._spawn(self.post_results, [answer])
            return
        if t == "discuss_answer":
            self._spawn(self.handle_discuss_answer, fields, args)
            return
        if t == "ping":
            self._spawn(self.post_event, {"t": "event", "kind": "pong", "id": fields["id"]})
            self.stats["pongs"] += 1
        elif t == "rotate":
            self._spawn(self.handle_rotate, fields, args)
        elif t == "unpaired":
            self.handle_unpaired()

    def _spawn(self, fn, *args):
        def target():
            threading.current_thread().dbname = self.dbname
            try:
                fn(*args)
            except Exception:
                _logger.exception("STYD channel: background step failed")
        threading.Thread(target=target, daemon=True, name="styd-channel-io").start()

    # -- requests in flight -----------------------------------------------------------
    def _track(self, request_id):
        with self._pending_lock:
            self._pending[request_id] = True

    def _claim(self, request_id):
        """True for the first caller only: that caller answers the request."""
        with self._pending_lock:
            return self._pending.pop(request_id, None) is not None

    def pending_ids(self):
        with self._pending_lock:
            return list(self._pending)

    def _run_request(self, fields, args, timeout_ms):
        request_id = fields["id"]
        if self.runner.handing_over:
            # Queued behind a handover: never started, answered at once (retryable).
            if self._claim(request_id):
                self.post_results([executor_mod.handover_refusal(request_id)], timeout=HANDOVER_POST_TIMEOUT,
                                  attempts=1)
            return
        try:
            result = executor_mod.execute_request(
                self.dbname, self.pairing, fields, args, timeout_ms=timeout_ms, registry=self.runner.registry,
                handover=lambda: self.runner.handing_over)
        except BaseException:  # execute_request answers every Exception itself
            if self._claim(request_id):
                error = executor_mod.module_error(
                    executor_mod.ERROR_TYPE_HANDOVER if self.runner.handing_over else executor_mod.ERROR_TYPE_INTERNAL)
                self.post_results([executor_mod.refusal(request_id, error["code"], error["message"])],
                                  timeout=HANDOVER_POST_TIMEOUT, attempts=1)
            raise
        if self._claim(request_id):
            self.post_results([result])
        # else: the handover answered it already (leader_handover); this late result is dropped.

    def answer_handover(self):
        """This process stops leading: answer every request still held with
        module_error (error_type leader_handover), in one post. Returns how many."""
        answers = [executor_mod.handover_refusal(rid) for rid in self.pending_ids() if self._claim(rid)]
        if answers:
            self.post_results(answers, timeout=HANDOVER_POST_TIMEOUT, attempts=1)
        return len(answers)

    def post_results(self, results, timeout=None, attempts=2):
        """Post as soon as each op ends; retry a failed post once."""
        payload = {"t": "results", "results": results}
        for attempt in range(1, attempts + 1):
            try:
                status, _data = self.signer.post(PATH_RESULT, payload, timeout=timeout or POST_TIMEOUT)
                if status == 200:
                    self.stats["results"] += len(results)
                    return True
                _logger.info("STYD channel: result post answered %s (attempt %d)", status, attempt)
            except requests.RequestException as exc:
                _logger.info("STYD channel: result post failed (%s, attempt %d)", type(exc).__name__, attempt)
        return False

    def post_event(self, payload):
        try:
            return self.signer.post(PATH_EVENT, payload, timeout=POST_TIMEOUT)
        except requests.RequestException as exc:
            _logger.info("STYD channel: event post failed (%s)", type(exc).__name__)
            return None, None

    # -- rotation (section 6.6) -----------------------------------------------------
    def handle_rotate(self, fields, args):
        rotation_id = args.get("rotation_id")
        new_secret = args.get("new_secret")
        if not isinstance(rotation_id, str) or not proto.ROTATION_ID_RE.match(rotation_id) \
                or proto.secret_key(new_secret) is None:
            _logger.warning("STYD channel: malformed rotate message ignored")
            return
        old_secret = self.current_secret()
        # Store the new secret as pending (accepted for incoming envelopes) before acking.
        self.runner.store.write(self.row_id, {"pending_secret": new_secret, "pending_rotation_id": rotation_id})
        with self._plock:
            self.pairing["pending_secret"] = new_secret
            self.pairing["pending_rotation_id"] = rotation_id
        proof = proto.rotate_proof(new_secret, self.pairing_id, rotation_id)
        status, data = self.post_event({"t": "event", "kind": "rotate_ack", "rotation_id": rotation_id, "proof": proof})
        if status == 200 and (data or {}).get("t") == "ack" and not (data or {}).get("ignored"):
            self._switch_secret(new_secret, old_secret)
            _logger.info("STYD channel: secret rotated (pairing %s)", self.pairing_id)
            return
        if status is None:
            # No answer: the hub may or may not have switched. Keep signing with the
            # old secret, keep accepting the new one; the first hub message signed
            # only with the new one promotes it (see dispatch).
            _logger.warning("STYD channel: rotation ack got no answer; new secret kept pending")
            return
        # The hub refused the ack: keep the old secret.
        self.runner.store.write(self.row_id, {"pending_secret": False, "pending_rotation_id": False})
        with self._plock:
            self.pairing["pending_secret"] = None
            self.pairing["pending_rotation_id"] = None
        _logger.warning("STYD channel: rotation not acknowledged (status=%s)", status)

    def _switch_secret(self, new_secret, old_secret):
        until = odoo_fields.Datetime.now() + _timedelta_ms(proto.ROTATION_GRACE_MS)
        values = {
            "secret": new_secret,
            "previous_secret": old_secret,
            "previous_secret_until": until,
            "pending_secret": False,
            "pending_rotation_id": False,
        }
        self.runner.store.write(self.row_id, values)
        with self._plock:
            self.pairing.update(values)
            self.pairing["pending_secret"] = None
            self.pairing["pending_rotation_id"] = None

    def _maybe_promote_pending(self, msg, fields):
        """The hub signed with the pending secret only: it switched, so do we."""
        with self._plock:
            pending, current = self.pairing.get("pending_secret"), self.pairing.get("secret")
        if not pending or proto.verify_request_sig(current, fields, msg.get("sig")):
            return
        if proto.verify_request_sig(pending, fields, msg.get("sig")):
            self._switch_secret(pending, current)
            _logger.info("STYD channel: the hub uses the new secret; switched (pairing %s)", self.pairing_id)

    def _approved_now(self):
        """0.14: the administrator's approval, from the database. This stream's own copy of the
        pairing is read again every REFRESH_S seconds only: an answer that came sooner after
        the approval was lost. Asked only while that copy does not say "active"."""
        try:
            with self.runner.registry.cursor() as cr:
                Pairing = api.Environment(cr, SUPERUSER_ID, {})["styd.odoo.bridge.pairing"].sudo()
                return bool(Pairing.search_count(
                    [("pairing_id", "=", self.pairing_id)] + Pairing._approved_domain()))
        except Exception:
            _logger.exception("STYD channel: could not read the pairing's approval")
            return False

    # -- Discuss assistant: an answer arrives (docs/DISCUSS_CONTRACT.md) -----------
    def handle_discuss_answer(self, fields, args):
        """Store a verified answer for the Discuss job and wake it; never posts
        in Discuss from this thread. Tells the hub what became of it. An answer that
        holds a scene is the job simulation's: it goes there and nowhere else."""
        if isinstance(args, dict) and "scene" in args:
            scene_mod.handle_answer(self, fields, args)
            return
        if self.pairing.get("state") != "active" and not self._approved_now():
            qid = args.get("question_id") if isinstance(args, dict) else None
            question_id = qid if isinstance(qid, str) and proto.QUESTION_ID_RE.match(qid) else None
            code = "pairing_not_approved"
        else:
            code, question_id = discuss_deliver(self.runner.registry, self.pairing_id, fields["member_uid"], args)
        if question_id is None:
            # The hub refuses a delivered event without a question id: nothing to tell it.
            _logger.info("STYD discuss: an answer without a valid question id was dropped (%s)", code)
            return
        self.post_event({
            "t": "event", "kind": "discuss.delivered", "id": fields["id"],
            "question_id": question_id, "ok": code == "ok", "code": code,
        })

    # -- unpaired from STYD (section 6.7) -----------------------------------------
    def handle_unpaired(self):
        _logger.info("STYD channel: STYD unpaired this database (pairing %s)", self.pairing_id)
        self.runner.store.revoke(self.row_id, "styd")
        self.status = "revoked"
        self.stop()


def _timedelta_ms(ms):
    return datetime.timedelta(milliseconds=ms)


def discuss_deliver(registry, pairing_id, member_uid, args):
    """Hand a verified ``discuss_answer`` to the Discuss inbox, on its own cursor.
    Returns ``(code, question_id)``; code "ok" when stored."""
    question_id = args.get("question_id") if isinstance(args, dict) else None
    question_id = question_id if isinstance(question_id, str) and proto.QUESTION_ID_RE.match(question_id) else None
    try:
        with registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            if "styd.discuss.inbox" not in env:
                return "discuss_unavailable", question_id
            return env["styd.discuss.inbox"].sudo()._deliver(pairing_id, member_uid, args), question_id
    except Exception:
        _logger.exception("STYD discuss: could not store an answer")
        return "module_error", question_id


# ---------------------------------------------------------------------------
# the leader thread
# ---------------------------------------------------------------------------
class ChannelRunner(threading.Thread):
    def __init__(self, dbname, registry=None, refresh_s=REFRESH_S):
        super().__init__(name="styd-channel-%s" % dbname, daemon=True)
        self.dbname = dbname
        self._registry = registry
        self.refresh_s = refresh_s
        self.store = PairingStore(dbname, registry)
        self.state = "starting"
        self.stop_event = threading.Event()
        self.lock_conn = None
        self.streams = {}
        self.all_streams = []  # every stream this runner started (joined by the tests)
        self.hub = None
        self.executor = None
        self.info = {"module_version": module_version(), "odoo_series": odoo_series(), "db_uuid": "",
                     "public_url": None}
        self._hub_key = None
        self._last_gc = 0.0
        # True once this process stops leading (it exits, or the channel stops):
        # no new request is taken, and the ones held are answered leader_handover.
        self.handing_over = False
        self._handover_lock = threading.Lock()
        self._handover_done = False
        # Why the last tick stopped the runner (module gone, Bridge off, nothing
        # to stream, bad settings): a state of the database, the same for every
        # process, so its stop wakes no other process. None: lock lost, crash or
        # process exit, where another process can take over.
        self.idle_reason = None
        # What the database holds of the streams' ``accepts`` (bridge_scene); None: not read yet.
        self.accepts_written = None
        self.accepts_lock = threading.Lock()

    @property
    def registry(self):
        return self._registry or Registry(self.dbname)

    # -- leader election ---------------------------------------------------------
    def _lock_connection(self):
        """A connection of its own (outside Odoo's pool), in autocommit."""
        _db, info = odoo.sql_db.connection_info_for(self.dbname)
        conn = psycopg2.connect(**info)
        conn.autocommit = True
        return conn

    @staticmethod
    def _try_lock(conn):
        with conn.cursor() as cr:
            cr.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,))
            return bool(cr.fetchone()[0])

    def take_lock(self):
        conn = self._lock_connection()
        try:
            got = self._try_lock(conn)
        except Exception:
            conn.close()
            raise
        if not got:
            conn.close()
            return False
        self.lock_conn = conn
        return True

    def standby(self):
        """Another process leads. Try the lock again every few seconds on ONE kept
        connection (a single ``pg_try_advisory_lock``, nothing else), so this
        process takes the channel over within seconds when the leader stops (its
        cron worker replaced). True once this runner holds the lock; False when
        it was stopped, or its connection failed (the keeper starts it again)."""
        conn = None
        try:
            while not self.stop_event.wait(STANDBY_RETRY_S + random.uniform(0.0, STANDBY_JITTER_S)):
                if conn is None or conn.closed:
                    conn = self._lock_connection()
                if self._try_lock(conn):
                    self.lock_conn, conn = conn, None
                    return True
            return False
        except Exception as exc:
            _logger.info("STYD channel: pid=%s standby ended (%s); the keeper starts it again",
                         os.getpid(), type(exc).__name__)
            return False
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def lock_alive(self):
        if self.lock_conn is None or self.lock_conn.closed:
            return False
        try:
            with self.lock_conn.cursor() as cr:
                cr.execute("SELECT 1")
            return True
        except Exception:
            return False

    def release_lock(self):
        conn, self.lock_conn = self.lock_conn, None
        if conn is not None:
            try:
                conn.close()  # ends the session: the advisory lock goes with it
            except Exception:
                pass

    # -- main loop -----------------------------------------------------------------
    def run(self):
        threading.current_thread().dbname = self.dbname
        try:
            if not self.take_lock():
                self.state = "standby"
                _logger.info("STYD channel: pid=%s standby (another process holds the channel)", os.getpid())
                if not self.standby():
                    self.state = "stopped"
                    return
                _logger.info("STYD channel: pid=%s took the channel over (the leader stopped)", os.getpid())
            self.state = "leader"
            _logger.info("STYD channel: pid=%s is the channel leader", os.getpid())
            self.executor = executor_mod.ChannelExecutor(self.dbname)  # limits set by each tick
            while not self.stop_event.is_set():
                if not self.lock_alive():
                    _logger.warning("STYD channel: lock connection lost, stopping")
                    break
                if not self.tick():
                    break
                self.stop_event.wait(self.refresh_s)
        except Exception:
            _logger.exception("STYD channel: runner crashed")
        finally:
            self.shutdown()

    def tick(self):
        """Reconcile streams with the database. False when the runner must stop."""
        loaded = self.store.load()
        if loaded is None:
            _logger.info("STYD channel: module not installed any more, stopping")
            self.idle_reason = "module_gone"
            return False
        settings = loaded["settings"]
        if not settings["enabled"]:
            _logger.info("STYD channel: the Bridge is switched off, stopping")
            self.idle_reason = "bridge_off"
            return False
        if not loaded["pairings"]:
            self.idle_reason = "no_pairing"
            return False
        self.info["db_uuid"] = settings["db_uuid"]
        self.info["public_url"] = settings["public_url"]
        if self.executor is not None:
            self.executor.set_limits(settings["rate"], settings["burst"])
        hub_key = (settings["hub_url"], settings["ca_bundle"])
        if hub_key != self._hub_key:
            try:
                self.hub = HubClient(settings["hub_url"], resolve_verify(settings["ca_bundle"]))
            except ValueError as exc:
                _logger.warning("STYD channel: bad channel settings: %s", exc)
                self.idle_reason = "bad_settings"
                return False
            self._hub_key = hub_key
            self.stop_streams()
        wanted = {p["pairing_id"]: p for p in loaded["pairings"]}
        for pairing_id, stream in list(self.streams.items()):
            if pairing_id not in wanted or stream.stop_event.is_set():
                stream.stop()
                del self.streams[pairing_id]
            else:
                stream.refresh(wanted[pairing_id])
        for pairing_id, snapshot in wanted.items():
            if pairing_id not in self.streams:
                stream = PairingStream(self, snapshot)
                self.streams[pairing_id] = stream
                self.all_streams.append(stream)
                stream.start()
        now = time.monotonic()
        if now - self._last_gc >= SEEN_GC_S:
            self._last_gc = now
            try:
                self.store.gc_seen(int(time.time() * 1000))
            except Exception:
                _logger.warning("STYD channel: could not clean the seen ids")
        scene_mod.publish_accepts(self)
        return True

    def stop_streams(self):
        for stream in self.streams.values():
            stream.stop()
        self.streams = {}

    def stop(self):
        self.stop_event.set()

    def handover(self, reason="stop"):
        """This process stops leading the channel. Take no new request, give the
        requests in flight HANDOVER_GRACE_S to finish, answer the rest with a
        retryable module_error (error_type leader_handover), THEN let the lock go:
        a standby takes over within seconds and STYD's retry is answered there.
        The answers go before the lock, so they reach the hub before the next
        leader's hello replaces this session. Idempotent: a second caller (the
        runner's own shutdown while the exit hook hands over) waits for the first
        to finish, so the lock never goes before the answers. Never raises."""
        with self._handover_lock:
            if self._handover_done:
                return 0
            self._handover_done = True
            self.handing_over = True
            self.stop_event.set()
            answered = 0
            try:
                streams = list(self.all_streams)
                for stream in streams:
                    stream.stop()  # the pollers take no new batch
                deadline = time.monotonic() + HANDOVER_GRACE_S
                while self.executor is not None and self.executor.inflight and time.monotonic() < deadline:
                    time.sleep(0.05)
                for stream in streams:
                    answered += stream.answer_handover()
                scene_mod.publish_accepts(self)  # the line is down until the next leader's hello
            except Exception:
                _logger.exception("STYD channel: handover could not answer every request")
            finally:
                self.release_lock()
            if answered or reason != "stop":
                _logger.info("STYD channel: pid=%s handed the channel over (%s); %d request(s) answered "
                             "leader_handover", os.getpid(), reason, answered)
            # After the lock: another process may be running no standby yet (a
            # cron worker just started sleeps up to a minute before its first
            # keeper run). The trigger wakes a cron worker now, its keeper starts
            # a runner there and that runner takes the free lock: a new leader in
            # seconds, not at the next keeper run. Not when the runner stopped
            # because the database has nothing to stream (idle_reason): the
            # keeper would find the same and the two would wake each other.
            if self.idle_reason is None:
                wake_keeper(self.dbname, self._registry)
            return answered

    def shutdown(self):
        if self.lock_conn is not None:
            self.handover("stop")
        self.stop_streams()
        if self.executor is not None:
            self.executor.shutdown(wait=False)
        self.release_lock()
        if self.state == "leader":
            self.state = "stopped"


def ensure_runner(dbname):
    """Start the channel thread for ``dbname`` in THIS process if none is alive."""
    with _RUNNERS_LOCK:
        runner = _RUNNERS.get(dbname)
        if runner and runner.is_alive():
            return runner.state
        global _ARENA_CAP_LOGGED
        if ARENA_CAP == "applied" and not _ARENA_CAP_LOGGED:
            _ARENA_CAP_LOGGED = True
            _logger.info("STYD channel: memory arenas capped at %s in this Odoo worker (multi-worker server)", CHANNEL_ARENA_MAX)
        runner = ChannelRunner(dbname)
        _RUNNERS[dbname] = runner
        runner.start()
        return "started"


# ---------------------------------------------------------------------------
# the entry point: "make sure the channel runs"
# ---------------------------------------------------------------------------
def live_runner_state(dbname):
    """The state of this process's runner for ``dbname`` ("leader", "standby",
    "starting") when one is alive, else None. Reads no table."""
    runner = _RUNNERS.get(dbname)
    if runner is not None and runner.is_alive():
        return runner.state
    return None


def _wanted(env):
    return "styd.odoo.bridge.channel" in env and env["styd.odoo.bridge.channel"]._channel_wanted()


def ensure_channel(dbname, source="keeper", env=None, registry=None):
    """THE entry point: make sure ONE channel runs for ``dbname``. Every path
    calls it: the keeper cron, web traffic, the pairing screen (and the wake-up
    route of part 2). Cheap, idempotent, never raises:

    * a runner of this process alive (leader or standby): its state, no table read;
    * else, in ``env`` (the keeper's) or a cursor of its own, whether the channel
      is wanted (Bridge on, a pairing of THIS database that a runner streams).
      Not wanted: "idle". Under test: "idle_under_test" (no thread, ever);
    * else ``ensure_runner``: a runner here, which leads or stands by. The
      advisory lock still decides: one leader per database, whoever calls.

    ``source`` names the caller in the log ("keeper", "web", "pairing"...)."""
    try:
        state = live_runner_state(dbname)
        if state is not None:
            return state
        if env is not None:
            wanted = _wanted(env)
        else:
            registry = registry or Registry(dbname)
            if not getattr(registry, "ready", True):
                return "idle"  # the registry is loading (an upgrade): the next call sees it
            with registry.cursor() as cr:
                wanted = _wanted(api.Environment(cr, SUPERUSER_ID, {}))
        if not wanted:
            return "idle"
        if under_test():
            # A test drives its own runner against a fake hub; no path starts a
            # thread (nor reaches the real hub) while Odoo runs tests.
            return "idle_under_test"
        state = ensure_runner(dbname)
        if state == "started":
            _logger.info("STYD channel: pid=%s started the channel (%s)", os.getpid(), source)
        return state
    except Exception as exc:
        _logger.info("STYD channel: pid=%s could not check the channel (%s, %s)", os.getpid(), source,
                     type(exc).__name__)
        return "error"


def ensure_channel_in_background(dbname, source="pairing", registry=None):
    """``ensure_channel`` in a short thread of its own, so the caller (a web
    request, a commit) never waits on it nor sees it fail. Never in the gevent
    process (it serves the bus, not the ORM's threads) nor under test. True when
    a thread was started. Never raises."""
    try:
        if odoo.evented or under_test():
            return False

        def target():
            threading.current_thread().dbname = dbname
            ensure_channel(dbname, source, registry=registry)

        threading.Thread(target=target, daemon=True, name="styd-channel-ensure").start()
        return True
    except Exception as exc:
        _logger.info("STYD channel: pid=%s could not start the channel check (%s)", os.getpid(), type(exc).__name__)
        return False


def ensure_channel_from_web(dbname):
    """Web traffic (``ir.http._post_dispatch``): at most once per
    ``WEB_ENSURE_EVERY_S`` per process and database, call the entry point in a
    background thread. The fast path is a dict read and a clock read: no table,
    no write, no thread. A runner already alive in this process starts nothing.
    Returns what it did; never raises."""
    try:
        now = time.monotonic()
        if _WEB_NEXT.get(dbname, 0.0) > now:
            return "throttled"
        with _WEB_LOCK:
            if _WEB_NEXT.get(dbname, 0.0) > now:
                return "throttled"
            _WEB_NEXT[dbname] = now + WEB_ENSURE_EVERY_S
        if odoo.evented or under_test():
            return "skipped"
        state = live_runner_state(dbname)
        if state is not None:
            return state
        return "checking" if ensure_channel_in_background(dbname, "web") else "skipped"
    except Exception:
        return "error"


def wake_keeper(dbname, registry=None):
    """Ask a cron worker to run the keeper now (an ``ir.cron`` trigger, which
    Odoo announces with ``NOTIFY cron_trigger`` on commit). Called by a leader
    that hands the channel over, in its own cursor. Does nothing when the
    channel is not wanted (Bridge off, no pairing, module gone). Never raises."""
    try:
        with (registry or Registry(dbname)).cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            if "styd.odoo.bridge.channel" not in env:
                return False
            return env["styd.odoo.bridge.channel"]._wake_after_handover()
    except Exception as exc:
        _logger.info("STYD channel: pid=%s could not wake the keeper after a handover (%s); it runs within a "
                     "minute", os.getpid(), type(exc).__name__)
        return False


def stop_runner(dbname):
    with _RUNNERS_LOCK:
        runner = _RUNNERS.pop(dbname, None)
    if runner:
        runner.stop()


def _on_process_exit():
    """This process exits (hosted Odoo replaces its cron worker after a few
    minutes: Odoo's ``limit_time_worker_cron``, a normal exit). Every leader in
    it hands the channel over: the requests it holds are answered
    leader_handover (retryable) and the lock is let go at once, so a standby
    process takes over within seconds. Standbys just stop."""
    with _RUNNERS_LOCK:
        runners = list(_RUNNERS.values())
    for runner in runners:
        try:
            if runner.lock_conn is not None:
                runner.handover("process_exit")
            else:
                runner.stop()
        except Exception:
            _logger.exception("STYD channel: handover at exit failed")


# threading's exit hooks run when the interpreter starts to exit, before Python
# waits for the executor's threads (concurrent.futures registers its own hook the
# same way, earlier, and these hooks run last-registered first): the requests in
# flight can still finish or be answered. ``atexit`` on a Python without it.
try:
    threading._register_atexit(_on_process_exit)
except (AttributeError, RuntimeError):
    atexit.register(_on_process_exit)


# ---------------------------------------------------------------------------
# the keeper
# ---------------------------------------------------------------------------
class StydOdooBridgeChannel(models.AbstractModel):
    _name = "styd.odoo.bridge.channel"
    _description = "Speak To Your Database outbound channel keeper"

    @api.model
    def _channel_wanted(self):
        """The Bridge is on and a runner would have a pairing to stream: the
        same pairings as ``PairingStore.load`` (state, secret, THIS database).
        A copy of the database (other uuid), or a neutralized one (every
        pairing revoked, secrets cleared), is never wanted: no runner starts
        there, and a runner that stops there wakes nobody."""
        if not executor_mod._truthy(
                executor_mod.icp_get(self.env["ir.config_parameter"].sudo(), executor_mod.ICP_ENABLED, "False")):
            return False
        Pairing = self.env["styd.odoo.bridge.pairing"].sudo()
        return bool(Pairing.search_count(Pairing._streamable_domain()))

    @api.model
    def _cron_keeper(self):
        """Every minute: make sure ONE channel thread runs for this database
        (the advisory lock decides which process). Returns at once."""
        state = ensure_channel(self.env.cr.dbname, "keeper", env=self.env)
        _logger.debug("STYD channel keeper: pid=%s state=%s", os.getpid(), state)
        return state

    @api.model
    def _trigger_keeper(self):
        cron = self.env.ref(KEEPER_CRON_XMLID, raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()
        return bool(cron)

    @api.model
    def _ensure_channel_soon(self):
        """A pairing was made or approved, or the Bridge switched on: the keeper
        cron is triggered (as before), and once this transaction commits the
        entry point runs in this process too, so the channel comes up even where
        scheduled actions are slow or off (Odoo.sh, max_cron_threads=0). Never
        from the boot hook: the prefork master must start no thread."""
        triggered = self._trigger_keeper()
        cr = self.env.cr
        postcommit = getattr(cr, "postcommit", None)
        if postcommit is not None and not under_test() and not postcommit.data.get("styd_channel_ensure"):
            postcommit.data["styd_channel_ensure"] = True
            postcommit.add(functools.partial(ensure_channel_in_background, cr.dbname, "pairing"))
        return triggered

    @api.model
    def _wake_after_handover(self):
        """The leader let the channel go: run the keeper now in some cron worker,
        when the channel is still wanted. True when a trigger was added."""
        if not self._channel_wanted():
            return False
        return self._trigger_keeper()

    def _register_hook(self):
        """At boot: ask a cron runner to run the keeper now instead of within a
        minute. Never starts a thread here (the prefork master closes its
        connections after preloading)."""
        res = super()._register_hook()
        try:
            with self.env.cr.savepoint():
                if self._channel_wanted():
                    self._trigger_keeper()
        except Exception:
            _logger.warning("STYD channel: could not trigger the keeper at boot")
        return res
