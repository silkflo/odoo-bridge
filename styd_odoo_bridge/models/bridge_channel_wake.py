"""Bridge 0.12 safety net, part 2: the wake-up call (B2 protocol, section 19).

When STYD needs this database and its channel is down (Odoo.sh runs the keeper
cron late, and replaces its workers often), the hub calls the module's own web
address once, signed:

    POST <public_url>/styd_bridge/channel/wake      body exactly {"t":"wake"}
    X-Styd-Bridge-Pairing / -Ts / -Nonce / -Sig     the section 4.2 headers

and the module starts its channel at once, through the one entry point of part 1
(``bridge_channel.ensure_channel_in_background(dbname, "wake")``). Nothing else
in the channel changes: the advisory lock still elects one leader per database.

The checks, in this order, answer the FIRST failure (section 19.3):

    1 flood limit   more than 30 wake requests in the last minute in this process   429
    2 shape         the four headers, ts 1-15 digits, nonce, sig 64 lowercase hex,
                    body at most 1 KiB                                              400
    3 pairing       an active pairing of THIS database                              401
    4 signature     constant time, the secrets an envelope may use                  401
    5 timestamp     +-120 s of local now + the hub clock offset                     401
    6 nonce         not seen for this pairing in 300 s (this process)               401
    7 body          a JSON object with "t": "wake"                                  400

Checks 3 to 6 give the same 401 and every answer's body is ``{}``: the answer
never tells whether a pairing exists. A verified wake answers 202 at once, and
starts the channel at most once per 10 s per database (a wake inside that window
is 202 and does nothing). With the Bridge off the entry point does nothing
either (202, no oracle). A neutralized copy has its pairing revoked: 401.

Pure Python but for the pairing lookup (``pairing_lookup``, given an env by the
controller): the tests drive ``handle_wake`` with their own lookup and clock."""

import collections
import json
import logging
import threading
import time

from . import bridge_channel as channel
from . import bridge_channel_protocol as proto

_logger = logging.getLogger(__name__)

FLOOD_MAX = 30
FLOOD_WINDOW_S = 60.0
START_EVERY_S = 10.0
TS_WINDOW_MS = proto.TS_WINDOW_MS      # 120 s
NONCE_TTL_MS = proto.REPLAY_TTL_MS     # 300 s
NONCE_MAX = proto.REPLAY_MAX

H_PAIRING = proto.UP_HEADERS["pairing"].lower()
H_TS = proto.UP_HEADERS["ts"].lower()
H_NONCE = proto.UP_HEADERS["nonce"].lower()
H_SIG = proto.UP_HEADERS["sig"].lower()


class WakeGate:
    """What one process remembers: the requests of the last minute (flood limit),
    the nonces of the last 300 s per pairing, the next start allowed per database.
    In memory only (section 19.3: "memory of this process is enough")."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._lock = threading.Lock()
        self._arrivals = collections.deque()
        self._next_start = {}
        self.nonces = proto.ReplayCache(ttl_ms=NONCE_TTL_MS, max_entries=NONCE_MAX)

    def admit(self):
        """Check 1: True when this request may be checked (at most FLOOD_MAX in the
        last FLOOD_WINDOW_S). A request refused here is not counted."""
        now = self.clock()
        with self._lock:
            while self._arrivals and self._arrivals[0] <= now - FLOOD_WINDOW_S:
                self._arrivals.popleft()
            if len(self._arrivals) >= FLOOD_MAX:
                return False
            self._arrivals.append(now)
            return True

    def may_start(self, dbname):
        """At most one start per START_EVERY_S per database."""
        now = self.clock()
        with self._lock:
            if self._next_start.get(dbname, 0.0) > now:
                return False
            self._next_start[dbname] = now + START_EVERY_S
            return True


GATE = WakeGate()


class RefusalLog:
    """Refused wakes in the log as the module's other pre-auth refusals (the
    access log's L2 rule): at most one WARNING per remote address and refusal
    code per minute; the refusals inside that minute are counted and the next
    line for that address and code says how many. In memory, per process (no
    table write: anyone on the internet can send a wake). Codes only, never the
    address or a header's value."""

    EVERY_S = 60.0
    MAX_KEYS = 4096

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._lock = threading.Lock()
        self._seen = {}  # (address, status, code) -> [time of the last line, refusals since]

    def note(self, address, status, code):
        """None when this refusal is only counted; else the number of refusals
        counted since the previous line (0 the first time): log a line now."""
        now = self.clock()
        key = (address or "", status, code)
        with self._lock:
            entry = self._seen.get(key)
            if entry is not None and now - entry[0] < self.EVERY_S:
                entry[1] += 1
                return None
            if len(self._seen) >= self.MAX_KEYS:
                for k in [k for k, e in self._seen.items() if now - e[0] >= self.EVERY_S]:
                    del self._seen[k]
            self._seen[key] = [now, 0]
            return entry[1] if entry is not None else 0


REFUSALS = RefusalLog()


def log_refusal(address, status, code):
    """One WARNING per remote address and refusal code a minute (see RefusalLog)."""
    since = REFUSALS.note(address, status, code)
    if since is None:
        return False
    if since:
        _logger.warning("STYD channel: wake refused (%s %s; %s more since the last line, within a minute)",
                        status, code, since)
    else:
        _logger.warning("STYD channel: wake refused (%s %s)", status, code)
    return True


def now_ms():
    return int(time.time() * 1000)


def pairing_lookup(env):
    """The lookup of check 3 for ``env`` (any user: read with sudo by module code
    only, as for the stream): ``pairing_id`` -> (accepted secrets, hub clock offset
    in ms), or None when it is not an active pairing of THIS database (revoked, a
    copy's, unknown, waiting for the code or the admin's approval)."""

    def lookup(pairing_id):
        if "styd.odoo.bridge.pairing" not in env:
            return None
        Pairing = env["styd.odoo.bridge.pairing"].sudo()
        row = Pairing.search(Pairing._approved_domain() + [("pairing_id", "=", pairing_id)], limit=1)
        if not row:
            return None
        return row._accepted_secrets(), int(row.clock_offset_ms or 0)

    return lookup


def check_wake(headers, body, lookup, gate, now):
    """Checks 2 to 7 (check 1 is ``gate.admit``). ``headers``: lowercase names ->
    values; ``body``: the bytes received, or None when there were more than
    WAKE_BODY_MAX. Returns (status, code); the code goes to the log only."""
    pairing_id = headers.get(H_PAIRING)
    ts = headers.get(H_TS)
    nonce = headers.get(H_NONCE)
    sig = headers.get(H_SIG)
    # 2. shape
    if not (pairing_id and ts and nonce and sig):
        return 400, "bad_shape"
    if (not proto.WAKE_TS_RE.match(ts) or not proto.NONCE_RE.match(nonce) or not proto.HEX64_RE.match(sig)
            or body is None or len(body) > proto.WAKE_BODY_MAX):
        return 400, "bad_shape"
    # 3. an active pairing of this database (an id of the wrong shape is none: no table read)
    found = lookup(pairing_id) if proto.PAIRING_ID_RE.match(pairing_id) else None
    if not found:
        return 401, "not_paired"
    secrets_list, offset_ms = found
    ts_ms = int(ts)
    # 4. signature, constant time, every accepted secret tried (no early exit)
    good = False
    for secret in secrets_list:
        good = proto.verify_wake_sig(secret, pairing_id, ts_ms, nonce, body, sig) or good
    if not good:
        return 401, "bad_signature"
    # 5. timestamp, against the hub's clock as last measured
    if abs(ts_ms - (now + offset_ms)) > TS_WINDOW_MS:
        return 401, "stale_request"
    # 6. nonce, recorded only now (a forged request cannot fill the cache)
    if not gate.nonces.check_and_add(pairing_id + "|" + nonce, now):
        return 401, "replayed_request"
    # 7. body
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return 400, "bad_body"
    if not isinstance(data, dict) or data.get("t") != "wake":
        return 400, "bad_body"
    return 202, "ok"


def handle_wake(dbname, headers, body, lookup, gate=None, now=None):
    """One wake request, from check 1 to the start. Returns (status, what): the
    status to answer and, for the log, the refusal code or what was done. Never
    raises (an internal error is 500, nothing started)."""
    gate = gate or GATE
    try:
        if not gate.admit():
            return 429, "flood"
        status, code = check_wake(headers, body, lookup, gate, now_ms() if now is None else now)
        if status != 202:
            return status, code
        if not gate.may_start(dbname):
            return 202, "within_10_s"
        state = channel.live_runner_state(dbname)
        if state is not None:
            return 202, "running_" + state
        # The entry point decides (Bridge off, nothing to stream: idle; another
        # process holds the lock: this one stands by); the answer does not wait.
        return 202, ("checking" if channel.ensure_channel_in_background(dbname, "wake") else "skipped")
    except Exception as exc:
        return 500, "error_" + type(exc).__name__
