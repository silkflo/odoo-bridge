"""Bridge 0.12 safety net (part 2): the wake-up call (B2 protocol, section 19).

STYD's hub calls ``POST /styd_bridge/channel/wake`` (signed) when it needs this
database and its channel is down; the module starts the channel through the one
entry point of part 1. Default tests (safe on a customer's database: no thread,
no network, no record): the protocol vectors, the route's shape, every refusal
in its order. Deep tests: a local fake hub, fictional pairings only."""

import json
import os
import threading

try:
    from odoo.modules import neutralize as odoo_neutralize
except ImportError:  # Odoo 15: no neutralization (odoo-bin neutralize exists since 16)
    odoo_neutralize = None
from odoo.tests import tagged
from odoo.tests.common import HttpCase, TransactionCase

from odoo.addons.styd_odoo_bridge.controllers import bridge_wake as wake_controller
from odoo.addons.styd_odoo_bridge.models import bridge_channel as channel
from odoo.addons.styd_odoo_bridge.models import bridge_channel_protocol as proto
from odoo.addons.styd_odoo_bridge.models import bridge_channel_wake as wake

from .channel_common import ChannelCase
from .test_hardening import _clear_param_cache

VECTORS_PATH = os.path.join(os.path.dirname(__file__), "data", "b2_protocol_vectors.json")

# Fictional pairing and secret (the vector file's secret A).
PID = "bp_AAAAAAAAAAAAAAAAAAAAAA"
SECRET = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
OTHER_SECRET = "__79_Pv6-fj39vX08_Lx8O_u7ezr6uno5-bl5OPi4eA"
NOW = 1795435200000


def load_vectors():
    with open(VECTORS_PATH, encoding="utf-8") as handle:
        return json.load(handle)


def signed(secret, pairing_id, ts, nonce=None, body=proto.WAKE_BODY, sign_body=None):
    """The headers (lowercase, as the controller hands them over) and the body of
    a wake signed as the hub signs it (``sign_body``: sign other bytes than sent)."""
    nonce = nonce or proto.new_nonce()
    sig = proto.sign_wake(secret, pairing_id, ts, nonce, body if sign_body is None else sign_body)
    return {wake.H_PAIRING: pairing_id, wake.H_TS: str(ts), wake.H_NONCE: nonce, wake.H_SIG: sig}, body


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _ensure_threads():
    return [t for t in threading.enumerate() if t.name == "styd-channel-ensure"]


@tagged("post_install", "-at_install")
class TestWakeDefault(TransactionCase):
    """What runs on every database, customers' builds included."""

    def setUp(self):
        super().setUp()
        self.clock = FakeClock()
        self.gate = wake.WakeGate(clock=self.clock)
        self.looked_up = []

    def lookup(self, pairing_id):
        self.looked_up.append(pairing_id)
        return ([SECRET], 0) if pairing_id == PID else None

    def check(self, headers, body, now=NOW, lookup=None):
        return wake.handle_wake(self.env.cr.dbname, headers, body, lookup or self.lookup, gate=self.gate, now=now)

    # -- the contract ----------------------------------------------------------------
    def test_d01_every_wake_vector(self):
        """B2_PROTOCOL_VECTORS.json (the hub's testBridgeHubWake [1] reads the same
        keys): each ``wake`` vector verifies, each ``wake_invalid`` one fails."""
        vectors = load_vectors()
        self.assertEqual(len(vectors["wake"]), 2)
        self.assertEqual(len(vectors["wake_invalid"]), 6)
        for v in vectors["wake"]:
            body = v["body"].encode("utf-8")
            self.assertEqual(v["path"], proto.WAKE_PATH)
            self.assertEqual(proto.wake_sig_base(v["pairing_id"], v["ts"], v["nonce"], body), v["sig_base"], v["name"])
            self.assertEqual(proto.sign_wake(v["secret"], v["pairing_id"], v["ts"], v["nonce"], body), v["sig"])
            self.assertTrue(proto.verify_wake_sig(v["secret"], v["pairing_id"], v["ts"], v["nonce"], body, v["sig"]))
        for v in vectors["wake_invalid"]:
            body = v["body"].encode("utf-8")
            self.assertFalse(proto.verify_wake_sig(v["secret"], v["pairing_id"], v["ts"], v["nonce"], body, v["sig"]),
                             v["name"])
        first = vectors["wake"][0]
        self.assertEqual((first["secret"], first["pairing_id"], first["ts"], first["nonce"]),
                         (SECRET, PID, 1795435200000, "n0nce-WWWWWWWWWWWWWWWW"))
        self.assertEqual(first["sig"], "dbab5e7864d81cdc79ed4da4cca270ba68b4922039a437aaf4160e03c5dc057c")
        self.assertEqual(proto.WAKE_BODY, b'{"t":"wake"}')
        self.assertEqual(len(proto.WAKE_BODY), 12)

    def test_d02_the_route_and_the_capability(self):
        routing = wake_controller.StydBridgeWake.channel_wake.routing  # Odoo 15: "routing" (16+: original_routing)
        self.assertEqual(routing["routes"], ["/styd_bridge/channel/wake"])
        self.assertEqual((routing["type"], routing["auth"], routing["methods"], routing["csrf"], routing["save_session"]),
                         ("http", "none", ["POST"], False, False))
        rules = [rule for rule in self.env["ir.http"].routing_map().iter_rules() if rule.rule == proto.WAKE_PATH]
        self.assertEqual(len(rules), 1, "the route is in this database's routing map")
        self.assertIn("wake.v1", proto.FEATURES, "announced in every hello")

    # -- the refusals, in their order -----------------------------------------------------
    def test_d03_flood_limit_first(self):
        for _i in range(wake.FLOOD_MAX):
            self.assertEqual(self.check({}, b"")[0], 400)
        headers, body = signed(SECRET, PID, NOW)
        self.assertEqual(self.check(headers, body), (429, "flood"), "the 31st in a minute: nothing checked")
        self.assertEqual(self.looked_up, [])
        self.clock.t += 60.0
        self.assertEqual(self.check(headers, body)[0], 202, "a minute later")

    def test_d04_shape(self):
        headers, body = signed(SECRET, PID, NOW)
        for name in (wake.H_PAIRING, wake.H_TS, wake.H_NONCE, wake.H_SIG):
            partial = dict(headers)
            partial.pop(name)
            self.assertEqual(self.check(partial, body), (400, "bad_shape"), name)
        for name, value in ((wake.H_TS, "1" * 16), (wake.H_TS, "-1795435200000"), (wake.H_TS, "1.7e12"),
                            (wake.H_NONCE, "short"), (wake.H_NONCE, "n0nce/WWWWWWWWWWWWWWWW"), (wake.H_NONCE, "x" * 65),
                            (wake.H_SIG, headers[wake.H_SIG].upper()), (wake.H_SIG, headers[wake.H_SIG][:63])):
            self.assertEqual(self.check(dict(headers, **{name: value}), body), (400, "bad_shape"), (name, value))
        self.assertEqual(self.check(headers, None), (400, "bad_shape"), "more than 1 KiB")
        self.assertEqual(self.check(headers, b" " * 1025), (400, "bad_shape"))
        self.assertEqual(self.looked_up, [], "no pairing looked up for a malformed request")

    def test_d05_authentication_failures_are_one_answer(self):
        """Checks 3 to 6: the same 401 whatever failed."""
        unknown, body = signed(SECRET, "bp_BBBBBBBBBBBBBBBBBBBBBB", NOW)
        self.assertEqual(self.check(unknown, body), (401, "not_paired"))
        bad_id, body = signed(SECRET, "not-a-pairing-id", NOW)
        self.assertEqual(self.check(bad_id, body), (401, "not_paired"))
        self.assertNotIn("not-a-pairing-id", self.looked_up, "no table read for an id of the wrong shape")
        other, body = signed(OTHER_SECRET, PID, NOW)
        self.assertEqual(self.check(other, body), (401, "bad_signature"))
        changed, body = signed(SECRET, PID, NOW, body=b'{"t":"wake","x":1}', sign_body=proto.WAKE_BODY)
        self.assertEqual(self.check(changed, body), (401, "bad_signature"), "body changed after signing")
        upstream = dict(signed(SECRET, PID, NOW)[0])
        upstream[wake.H_SIG] = proto.sign_upstream(SECRET, proto.WAKE_PATH, PID, NOW, upstream[wake.H_NONCE], proto.WAKE_BODY)
        self.assertEqual(self.check(upstream, proto.WAKE_BODY), (401, "bad_signature"), "the upstream purpose")
        for skew in (-120_001, 120_001):
            old, body = signed(SECRET, PID, NOW + skew)
            self.assertEqual(self.check(old, body), (401, "stale_request"), skew)
        for skew in (-120_000, 120_000):
            edge, body = signed(SECRET, PID, NOW + skew)
            self.assertEqual(self.check(edge, body)[0], 202, skew)
        fine, body = signed(SECRET, PID, NOW)
        self.assertEqual(self.check(fine, body)[0], 202)
        self.assertEqual(self.check(fine, body), (401, "replayed_request"), "the same nonce again")
        self.assertEqual(self.check(fine, body, now=NOW + 1000), (401, "replayed_request"))

    def test_d06_hub_clock_offset(self):
        """ts is checked against local now + the hub clock offset last measured."""
        headers, body = signed(SECRET, PID, NOW + 200_000)
        self.assertEqual(self.check(headers, body), (401, "stale_request"))
        headers, body = signed(SECRET, PID, NOW + 200_000)
        self.assertEqual(self.check(headers, body, lookup=lambda p: ([SECRET], 200_000))[0], 202)

    def test_d07_body_checked_last(self):
        """A signed request with another body: refused (400) only after the nonce is
        recorded, so the same request again is a replay."""
        headers, body = signed(SECRET, PID, NOW, body=b'{"t":"ping"}')
        self.assertEqual(self.check(headers, body), (400, "bad_body"))
        self.assertEqual(self.check(headers, body), (401, "replayed_request"))
        for raw in (b"[]", b"not json", b'"wake"', b"\xff\xfe"):
            headers, body = signed(SECRET, PID, NOW, body=raw)
            self.assertEqual(self.check(headers, body), (400, "bad_body"), raw)
        headers, body = signed(SECRET, PID, NOW, body=b'{"t": "wake"}')
        self.assertEqual(self.check(headers, body)[0], 202, "any JSON object with t=wake")

    def test_d08_secrets_during_a_rotation(self):
        lookup = lambda p: ([OTHER_SECRET, SECRET], 0)  # noqa: E731 (current and previous within its grace)
        headers, body = signed(SECRET, PID, NOW)
        self.assertEqual(self.check(headers, body, lookup=lookup)[0], 202)

    def test_d09_a_verified_wake_starts_nothing_under_test(self):
        before = len(_ensure_threads())
        headers, body = signed(SECRET, PID, NOW)
        self.assertEqual(self.check(headers, body), (202, "skipped"))
        self.assertEqual(len(_ensure_threads()), before, "no thread under test")

    def test_d11_refused_wakes_do_not_flood_the_log(self):
        """Like the module's other pre-auth refusals (L2): many refused wakes in a
        minute from one address and code are one WARNING; the next line, a minute
        later, says how many were counted. Another code or address has its own line."""
        self.patch(wake, "REFUSALS", wake.RefusalLog(clock=self.clock))
        with self.assertLogs(wake.__name__, level="INFO") as logs:
            for _i in range(50):
                wake.log_refusal("203.0.113.7", 401, "bad_signature")
            wake.log_refusal("203.0.113.7", 401, "not_paired")
            wake.log_refusal("203.0.113.8", 401, "bad_signature")
            for _i in range(5):
                wake.log_refusal("203.0.113.7", 401, "bad_signature")
            self.clock.t += 60.0
            wake.log_refusal("203.0.113.7", 401, "bad_signature")
        lines = [r.getMessage() for r in logs.records]
        self.assertEqual(lines, [
            "STYD channel: wake refused (401 bad_signature)",
            "STYD channel: wake refused (401 not_paired)",
            "STYD channel: wake refused (401 bad_signature)",
            "STYD channel: wake refused (401 bad_signature; 54 more since the last line, within a minute)",
        ])
        self.assertEqual({r.levelname for r in logs.records}, {"WARNING"})
        self.assertFalse([line for line in lines if "203.0.113" in line], "codes only, never the address")

    def test_d10_never_raises(self):
        def broken(pairing_id):
            raise RuntimeError("database gone")

        headers, body = signed(SECRET, PID, NOW)
        self.assertEqual(self.check(headers, body, lookup=broken), (500, "error_RuntimeError"))


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestWake(ChannelCase):
    def setUp(self):
        super().setUp()
        self.Pairing = self.env["styd.odoo.bridge.pairing"].sudo()
        self.Pairing.search([]).unlink()
        self.patch(channel, "_WEB_NEXT", {})
        self.patch(channel, "_RUNNERS", {})
        self.clock = FakeClock()
        self.gate = wake.WakeGate(clock=self.clock)
        self.calls = []

    def outside_test(self):
        self.patch(channel, "under_test", lambda: False)

    def record_starts(self):
        """The background check runs here, in the test's env, and is recorded."""
        def background(dbname, source="pairing", registry=None):
            self.calls.append((dbname, source, channel.ensure_channel(dbname, source, env=self.env)))
            return True

        self.patch(channel, "ensure_channel_in_background", background)

    def wake(self, row_or_pid, secret, ts=None, lookup=None, **kw):
        pid = getattr(row_or_pid, "pairing_id", row_or_pid)
        headers, body = signed(secret, pid, ts if ts is not None else self.hub.now_ms(), **kw)
        return wake.handle_wake(self.dbname, headers, body, lookup or wake.pairing_lookup(self.env), gate=self.gate)

    def test_01_a_signed_wake_starts_the_channel(self):
        """Cron workers off, no web traffic: the hub's wake is all it takes. The
        runner says hello with wake.v1, so the hub may wake it next time."""
        self.outside_test()
        self.record_starts()
        row = self.make_pairing()
        pid, secret = row.pairing_id, row.secret
        self.sync()
        found = wake.pairing_lookup(self.env)(pid)  # read before any channel thread runs (Odoo 20)
        self.assertEqual(found, ([secret], 0))
        started = []

        def start(dbname):
            runner = channel.ChannelRunner(dbname, registry=self.registry, refresh_s=0.2)
            self._runners.append(runner)
            channel._RUNNERS[dbname] = runner
            runner.start()
            started.append(dbname)
            return "started"

        self.patch(channel, "ensure_runner", start)
        lookup = lambda p: found if p == pid else None  # noqa: E731
        self.assertEqual(self.wake(pid, secret, lookup=lookup), (202, "checking"))
        self.assertEqual(self.calls, [(self.dbname, "wake", "started")])
        self.assertTrue(self.hub.wait_for(lambda: self.hub.hellos, timeout=15), "the channel said hello")
        pairing_id, hello = self.hub.hellos[-1]
        self.assertEqual(pairing_id, pid)
        self.assertIn("wake.v1", hello["features"])
        # inside the 10 s window: 202, nothing done; after it, the live runner answers
        self.assertEqual(self.wake(pid, secret, lookup=lookup), (202, "within_10_s"))
        self.clock.t += wake.START_EVERY_S
        status, what = self.wake(pid, secret, lookup=lookup)
        self.assertEqual(status, 202)
        self.assertTrue(what.startswith("running_"), what)
        self.assertEqual(started, [self.dbname], "one start")

    def test_02_refused_wakes_start_nothing(self):
        self.outside_test()
        self.record_starts()
        self.patch(channel, "ensure_runner", lambda dbname: "started")
        row = self.make_pairing()
        other = self.make_pairing(label="Demo")
        self.sync()
        now = self.hub.now_ms()
        nonce = proto.new_nonce()
        self.assertEqual(self.wake(row, row.secret, nonce=nonce), (202, "checking"))
        self.clock.t += wake.START_EVERY_S
        self.assertEqual(self.wake(row, row.secret, nonce=nonce), (401, "replayed_request"))
        self.assertEqual(self.wake(row, row.secret, ts=now - 121_000), (401, "stale_request"))
        self.assertEqual(self.wake(row, other.secret), (401, "bad_signature"), "another pairing's secret")
        self.assertEqual(self.wake(other, row.secret), (401, "bad_signature"), "another pairing's id")
        self.assertEqual(self.wake("bp_ZZZZZZZZZZZZZZZZZZZZZZ", row.secret), (401, "not_paired"))
        self.assertEqual(self.wake(row, row.secret, body=b'{"t":"sleep"}'), (400, "bad_body"))
        for state in ("waiting_approval", "revoked"):
            other.write({"state": state})
            self.sync()
            self.assertEqual(self.wake(other, other.secret), (401, "not_paired"), state)
        self.assertEqual(len(self.calls), 1, "only the first wake started anything")

    def test_03_one_start_per_10_s_per_database(self):
        self.outside_test()
        self.record_starts()
        self.patch(channel, "ensure_runner", lambda dbname: "started")
        row = self.make_pairing()
        self.sync()
        self.assertEqual(wake.START_EVERY_S, 10.0)
        self.assertEqual(self.wake(row, row.secret), (202, "checking"))
        for _i in range(5):
            self.assertEqual(self.wake(row, row.secret), (202, "within_10_s"))
        self.assertTrue(self.gate.may_start("another_db"), "per database")
        self.clock.t += 9.9
        self.assertEqual(self.wake(row, row.secret), (202, "within_10_s"))
        self.clock.t += 0.1
        self.assertEqual(self.wake(row, row.secret), (202, "checking"))
        self.assertEqual(len(self.calls), 2)

    def test_04_bridge_off_or_a_copy_answers_the_same(self):
        """The Bridge switched off: 202, nothing started (no oracle). A copy of the
        database (other uuid): its pairing is not of this database, 401."""
        self.outside_test()
        self.record_starts()
        started = []
        self.patch(channel, "ensure_runner", lambda dbname: started.append(dbname) or "started")
        row = self.make_pairing()
        self.icp.set_param("styd_odoo_bridge.enabled", "False")
        self.sync()
        self.assertEqual(self.wake(row, row.secret), (202, "checking"))
        self.assertEqual(self.calls, [(self.dbname, "wake", "idle")])
        self.assertEqual(started, [])
        self.icp.set_param("styd_odoo_bridge.enabled", "True")
        self.icp.set_param("database.uuid", "00000000-0000-4000-8000-000000000000")  # what a duplicate gets
        self.sync()
        self.assertEqual(self.wake(row, row.secret), (401, "not_paired"))

    def test_05_a_neutralized_copy_refuses_the_wake(self):
        """Odoo's own neutralization (odoo-bin neutralize, Odoo.sh staging and
        development builds) revokes the pairing and clears its secret: a wake signed
        with production's secret is refused and starts nothing, even with the Bridge
        switched on again by hand."""
        if odoo_neutralize is None:
            self.skipTest("neutralization exists since Odoo 16 (the database check covers 15)")
        self.outside_test()
        self.record_starts()
        started = []
        self.patch(channel, "ensure_runner", lambda dbname: started.append(dbname) or "started")
        row = self.make_pairing()
        pid, secret = row.pairing_id, row.secret
        self.sync()
        for query in odoo_neutralize.get_neutralization_queries(["styd_odoo_bridge"]):
            self.env.cr.execute(query)
        _clear_param_cache(self.env)
        self.icp.set_param("styd_odoo_bridge.enabled", "True")
        self.sync()
        self.reload()
        self.assertEqual(self.wake(pid, secret), (401, "not_paired"))
        self.assertEqual((self.calls, started), ([], []))
        self.assertFalse(self.hub.hellos)


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestWakeHttp(HttpCase):
    """The route in real requests: no session, no CSRF token, the database Odoo
    picks; every answer is {}."""

    def setUp(self):
        super().setUp()
        self.patch(wake, "GATE", wake.WakeGate())
        self.patch(wake, "REFUSALS", wake.RefusalLog())
        self.calls = []
        self.patch(channel, "ensure_channel_in_background",
                   lambda dbname, source="pairing", registry=None: self.calls.append((dbname, source)) or True)
        self.patch(channel, "live_runner_state", lambda dbname: None)
        Pairing = self.env["styd.odoo.bridge.pairing"].sudo()
        Pairing.search([]).unlink()
        db = Pairing._current_database()
        self.secret = SECRET  # fictional (the vector file's secret A)
        self.pid = "bp_" + "W" * 22
        Pairing.create({"pairing_id": self.pid, "secret": self.secret, "state": "active", "ack_confirmed": True,
                        "owner_uid": self.env.ref("base.user_admin").id, "workspace_label": "Acme",
                        "db_uuid": db["db_uuid"], "db_create_date": db["db_create_date"]})
        self.env["base"].flush()

    def post(self, headers=None, body=proto.WAKE_BODY):
        names = {wake.H_PAIRING: "X-Styd-Bridge-Pairing", wake.H_TS: "X-Styd-Bridge-Ts",
                 wake.H_NONCE: "X-Styd-Bridge-Nonce", wake.H_SIG: "X-Styd-Bridge-Sig"}
        sent = {"Content-Type": "application/json", "User-Agent": "styd-bridge-hub/1"}
        sent.update({names[k]: v for k, v in (headers or {}).items()})
        return self.url_open(proto.WAKE_PATH, data=body, headers=sent)

    def test_06_a_signed_wake_is_202_and_calls_the_entry_point(self):
        headers, body = signed(self.secret, self.pid, wake.now_ms())
        response = self.post(headers, body)
        self.assertEqual((response.status_code, response.content), (202, b"{}"))
        self.assertEqual(self.calls, [(self.env.cr.dbname, "wake")])
        self.assertNotIn("session_id", response.cookies, "no session")

    def test_07_refusals_reveal_nothing(self):
        now = wake.now_ms()
        answers = {}
        for name, (headers, body) in {
            "unknown": signed(self.secret, "bp_" + "Q" * 22, now),
            "signature": signed(OTHER_SECRET, self.pid, now),
            "stale": signed(self.secret, self.pid, now - 600_000),
        }.items():
            response = self.post(headers, body)
            answers[name] = (response.status_code, response.content)
        self.assertEqual(set(answers.values()), {(401, b"{}")}, answers)
        response = self.post({}, b"{}")  # (url_open sends a GET for an empty body)
        self.assertEqual((response.status_code, response.content), (400, b"{}"), "no headers")
        self.assertEqual(self.url_open(proto.WAKE_PATH).status_code, 405, "POST only")
        self.assertEqual(self.calls, [])

    def test_08_an_internal_error_is_a_bare_500(self):
        def broken(*args, **kwargs):
            raise RuntimeError("internal detail that must not leak")

        self.patch(wake, "check_wake", broken)
        headers, body = signed(self.secret, self.pid, wake.now_ms())
        response = self.post(headers, body)
        self.assertEqual((response.status_code, response.content), (500, b"{}"))
        self.assertEqual(self.calls, [])
