"""Bridge 0.12 safety net (part 1): the channel runs without the keeper cron.

Odoo.sh runs scheduled actions best-effort and recycles its workers every few
minutes, so the one-minute keeper cron is not enough there. Every path now calls
one entry point, ``bridge_channel.ensure_channel`` (the keeper, web traffic, the
pairing screen), and a neutralized copy of the database never starts a channel.

Default tests (safe on a customer's database: no thread, no network, nothing
created) and deep tests (a local fake hub, fictional pairings only)."""

import threading
import uuid

import odoo
try:
    from odoo.modules import neutralize as odoo_neutralize
except ImportError:  # Odoo 15: no neutralization (odoo-bin neutralize exists since 16)
    odoo_neutralize = None
from odoo.tests import tagged
from odoo.tests.common import HttpCase, TransactionCase

from odoo.addons.styd_odoo_bridge.models import bridge_channel as channel
from odoo.addons.styd_odoo_bridge.models import ir_http as ir_http_mod

from .channel_common import ChannelCase
from .test_hardening import _clear_param_cache


def _ensure_threads():
    return [t for t in threading.enumerate() if t.name == "styd-channel-ensure"]


@tagged("post_install", "-at_install")
class TestSafetyNetDefault(TransactionCase):
    """What runs on every database, customers' builds included."""

    def test_d01_web_traffic_starts_nothing_under_test(self):
        self.patch(channel, "_WEB_NEXT", {})
        before = len(_ensure_threads())
        self.assertEqual(channel.ensure_channel_from_web(self.env.cr.dbname), "skipped")
        self.assertEqual(channel.ensure_channel_from_web(self.env.cr.dbname), "throttled")
        self.assertFalse(channel.ensure_channel_in_background(self.env.cr.dbname, "web"))
        self.assertEqual(len(_ensure_threads()), before, "no thread under test")

    def test_d02_the_web_hook_is_installed(self):
        """ir.http._dispatch is this module's (Odoo 15; _post_dispatch on 16 to 20)."""
        owners = [klass for klass in type(self.env["ir.http"]).__mro__
                  if "_dispatch" in vars(klass) and klass.__module__ == ir_http_mod.__name__]
        self.assertTrue(owners, "styd_odoo_bridge's ir.http._dispatch is in the registry")

    def test_d03_odoo_loads_the_module_neutralization(self):
        """``odoo-bin neutralize`` (and Odoo.sh on staging and development copies)
        runs every installed module's data/neutralize.sql: ours is found there."""
        if odoo_neutralize is None:
            self.skipTest("neutralization exists since Odoo 16 (the database check covers 15)")
        queries = list(odoo_neutralize.get_neutralization_queries(["styd_odoo_bridge"]))
        self.assertEqual(len(queries), 1)
        for needle in ("UPDATE styd_odoo_bridge_pairing", "secret = NULL", "DELETE FROM styd_odoo_bridge_member_key",
                       "'styd_odoo_bridge.enabled'"):
            self.assertIn(needle, queries[0])

    def test_d04_the_keeper_never_starts_a_thread_under_test(self):
        Keeper = self.env["styd.odoo.bridge.channel"]
        started = []
        self.patch(channel, "ensure_runner", lambda dbname: started.append(dbname) or "started")
        self.patch(type(Keeper), "_channel_wanted", lambda self: True)
        self.assertEqual(channel.ensure_channel(self.env.cr.dbname, "test", env=self.env), "idle_under_test")
        postcommit = self.env.cr.postcommit
        self.addCleanup(postcommit.data.pop, "styd_channel_ensure", None)
        Keeper._ensure_channel_soon()
        self.assertFalse(postcommit.data.get("styd_channel_ensure"), "no channel check after commit under test")
        self.assertEqual(started, [])


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestSafetyNet(ChannelCase):
    def setUp(self):
        super().setUp()
        self.Keeper = self.env["styd.odoo.bridge.channel"]
        self.Pairing = self.env["styd.odoo.bridge.pairing"].sudo()
        self.Pairing.search([]).unlink()
        self.patch(channel, "_WEB_NEXT", {})
        self.patch(channel, "_RUNNERS", {})

    def outside_test(self):
        """The paths below behave as on a server: Odoo is not running tests."""
        self.patch(channel, "under_test", lambda: False)

    # -- the entry point ----------------------------------------------------------
    def test_01_entry_point_starts_a_runner_only_when_wanted(self):
        self.outside_test()
        started = []
        self.patch(channel, "ensure_runner", lambda dbname: started.append(dbname) or "started")
        self.sync()
        self.assertEqual(channel.ensure_channel(self.dbname, "test", registry=self.registry), "idle", "no pairing")
        self.make_pairing()
        self.icp.set_param("styd_odoo_bridge.enabled", "False")
        self.sync()
        self.assertEqual(channel.ensure_channel(self.dbname, "test", registry=self.registry), "idle", "Bridge off")
        self.icp.set_param("styd_odoo_bridge.enabled", "True")
        self.sync()
        self.assertEqual(channel.ensure_channel(self.dbname, "test", registry=self.registry), "started")
        self.assertEqual(channel.ensure_channel(self.dbname, "keeper", env=self.env), "started")
        self.assertEqual(started, [self.dbname, self.dbname])

    def test_02_a_live_runner_answers_without_reading_a_table(self):
        self.outside_test()

        class Alive:
            state = "standby"

            def is_alive(self):
                return True

        self.patch(channel, "_RUNNERS", {self.dbname: Alive()})

        def no_registry(*args, **kwargs):
            raise AssertionError("no table read when a runner is alive")

        self.patch(channel, "Registry", no_registry)
        self.assertEqual(channel.ensure_channel(self.dbname, "test"), "standby")

    def test_03_the_entry_point_never_raises(self):
        self.outside_test()

        def broken(*args, **kwargs):
            raise RuntimeError("database gone")

        self.patch(channel, "Registry", broken)
        self.assertEqual(channel.ensure_channel(self.dbname, "test"), "error")
        self.patch(channel, "time", None)  # even the web path's clock read failing
        self.assertEqual(channel.ensure_channel_from_web(self.dbname), "error")

    def test_04_wanted_is_what_a_runner_streams(self):
        """A pairing of another database (a copy: other uuid), one not confirmed
        by the hub yet, or one without a secret is not streamed: no runner for it."""
        row = self.make_pairing()
        self.sync()
        self.assertTrue(self.Keeper._channel_wanted())
        row.write({"ack_confirmed": False, "paired_at": self.env.cr.now()})
        self.assertFalse(self.Keeper._channel_wanted(), "the ack grace, as PairingStore.load")
        row.write({"ack_confirmed": True})
        self.icp.set_param("database.uuid", str(uuid.uuid4()))  # what a duplicate gets
        self.sync()
        self.assertFalse(self.Keeper._channel_wanted(), "a copy")
        self.assertFalse(channel.wake_keeper(self.dbname, self.registry), "a copy wakes no keeper")
        self.assertEqual(self.Keeper._cron_keeper(), "idle")

    # -- web traffic ----------------------------------------------------------------
    def test_05_web_traffic_checks_once_per_30_s_per_process(self):
        self.outside_test()
        calls = []
        self.patch(channel, "ensure_channel_in_background",
                   lambda dbname, source="pairing", registry=None: calls.append((dbname, source)) or True)

        def no_registry(*args, **kwargs):
            raise AssertionError("the web path reads no table in the request")

        self.patch(channel, "Registry", no_registry)
        self.assertEqual(channel.WEB_ENSURE_EVERY_S, 30.0)
        self.assertEqual(channel.ensure_channel_from_web(self.dbname), "checking")
        for _i in range(20):
            self.assertEqual(channel.ensure_channel_from_web(self.dbname), "throttled")
        self.assertEqual(calls, [(self.dbname, "web")])
        self.assertEqual(channel.ensure_channel_from_web("another_db"), "checking", "per database")
        channel._WEB_NEXT[self.dbname] = 0.0  # 30 s later
        self.assertEqual(channel.ensure_channel_from_web(self.dbname), "checking")
        self.assertEqual(len(calls), 3)

    def test_06_web_traffic_starts_no_thread_where_a_runner_lives_or_in_gevent(self):
        self.outside_test()
        calls = []
        self.patch(channel, "ensure_channel_in_background",
                   lambda dbname, source="pairing", registry=None: calls.append(dbname) or True)
        self.patch(channel, "live_runner_state", lambda dbname: "leader")
        self.assertEqual(channel.ensure_channel_from_web(self.dbname), "leader")
        channel._WEB_NEXT.clear()
        self.patch(odoo, "evented", True)
        self.assertEqual(channel.ensure_channel_from_web(self.dbname), "skipped", "the gevent (bus) process")
        self.assertEqual(calls, [])

    def test_07_the_background_check_runs_the_entry_point(self):
        self.outside_test()
        done = []
        self.patch(channel, "ensure_channel",
                   lambda dbname, source="keeper", env=None, registry=None: done.append((dbname, source)) or "idle")
        self.assertTrue(channel.ensure_channel_in_background(self.dbname, "web"))
        for thread in _ensure_threads():
            thread.join(10)
        self.assertEqual(done, [(self.dbname, "web")])

    def test_08_a_pairing_made_or_approved_checks_after_commit(self):
        self.outside_test()
        checks = []

        def background(dbname, source="pairing", registry=None):
            checks.append((dbname, source))
            return True

        self.patch(channel, "ensure_channel_in_background", background)
        postcommit = self.env.cr.postcommit
        self.addCleanup(postcommit.data.pop, "styd_channel_ensure", None)
        before = list(postcommit._funcs)
        self.addCleanup(lambda: (postcommit._funcs.clear(), postcommit._funcs.extend(before)))
        self.assertTrue(self.Keeper._ensure_channel_soon(), "the keeper cron is triggered, as before")
        self.Keeper._ensure_channel_soon()
        # (Odoo's own trigger adds a NOTIFY callback too: only ours are counted.)
        added = [f for f in postcommit._funcs if f not in before and getattr(f, "func", None) is background]
        self.assertEqual(len(added), 1, "one check per transaction")
        self.assertEqual(checks, [], "nothing before the commit")
        added[0]()  # what the commit runs
        self.assertEqual(checks, [(self.dbname, "pairing")])

    # -- no wake loop -------------------------------------------------------------------
    def test_09_a_runner_with_nothing_to_stream_wakes_nobody(self):
        """0.12 woke the keeper whenever a leader let the lock go. A runner that stops
        because the database has nothing to stream (a copy, the Bridge off, bad hub
        settings) must not: the keeper would start a runner that stops again."""
        woken = []
        self.patch(channel, "wake_keeper", lambda dbname, registry=None: woken.append(dbname) or True)
        runner = self.make_runner()
        self.sync()
        self.assertTrue(runner.take_lock())
        self.assertFalse(runner.tick())
        self.assertEqual(runner.idle_reason, "no_pairing")
        runner.shutdown()
        self.assertEqual(woken, [], "nothing to stream: nobody woken")
        self.make_pairing()
        self.icp.set_param(channel.ICP_HUB_URL, "ftp://hub.example.com")
        self.sync()
        runner = self.make_runner()
        runner._hub_key = None
        self.assertTrue(runner.take_lock())
        self.assertFalse(runner.tick())
        self.assertEqual(runner.idle_reason, "bad_settings")
        runner.shutdown()
        self.assertEqual(woken, [])
        runner = self.make_runner()
        self.assertTrue(runner.take_lock())
        runner.handover("process_exit")
        self.assertEqual(woken, [self.dbname], "a process exit still wakes the keeper")

    # -- neutralized copies --------------------------------------------------------------
    def test_10_a_neutralized_copy_never_starts_a_channel(self):
        """Odoo's own neutralization (the queries odoo-bin neutralize runs): every
        pairing revoked and its secrets cleared, the Bridge off. No path starts a
        channel there, even with the Bridge switched on again by hand."""
        if odoo_neutralize is None:
            self.skipTest("neutralization exists since Odoo 16 (the database check covers 15)")
        self.outside_test()
        started = []
        self.patch(channel, "ensure_runner", lambda dbname: started.append(dbname) or "started")
        self.make_pairing()
        self.make_pairing(state="waiting_approval", label="Demo")
        self.sync()
        self.assertTrue(self.Keeper._channel_wanted())
        for query in odoo_neutralize.get_neutralization_queries(["styd_odoo_bridge"]):
            self.env.cr.execute(query)
        _clear_param_cache(self.env)
        self.assertFalse(self.Pairing.search([("state", "!=", "revoked")]))
        self.assertFalse(self.Pairing.search([("secret", "!=", False)]))
        self.icp.set_param("styd_odoo_bridge.enabled", "True")  # switched on again by hand
        self.sync()
        self.assertFalse(self.Keeper._channel_wanted())
        self.assertEqual(channel.ensure_channel(self.dbname, "web", registry=self.registry), "idle")
        self.assertEqual(self.Keeper._cron_keeper(), "idle")
        self.assertFalse(channel.wake_keeper(self.dbname, self.registry))
        runner = self.make_runner()
        self.assertFalse(runner.tick(), "a runner started by hand streams nothing")
        self.assertEqual(started, [])
        self.assertFalse(self.hub.hellos, "the hub never hears from the copy")


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestSafetyNetHttp(HttpCase):
    """The hook in a real request: called with the database, and the request is
    served even when the channel check fails."""

    def test_11_a_request_calls_the_entry_point_and_never_breaks(self):
        seen = []
        self.patch(channel, "ensure_channel_from_web", lambda dbname: seen.append(dbname) or "checking")
        response = self.url_open("/web/login")
        self.assertEqual(response.status_code, 200)
        self.assertIn(self.env.cr.dbname, seen)

        def broken(dbname):
            raise RuntimeError("channel check failed")

        self.patch(channel, "ensure_channel_from_web", broken)
        self.assertEqual(self.url_open("/web/login").status_code, 200)
