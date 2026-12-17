"""Channel leader handover and a restricted connector owner.

Hosted Odoo (Odoo.sh) replaces its cron worker every few minutes, and the channel
leader runs there. The standby process tries the lock every few seconds and takes
over within seconds; a request in flight when the leader stops is answered with a
retryable module_error (error_type leader_handover), and the next one is answered
by the new leader.

A restricted connector owner (an internal user with no other rights than the STYD
group) with "Only members of the STYD group" on: the user directory, the security
snapshot and member reads all work, over the channel and over the bridge token.

Deep tests (tools/release_gate/README.md): they create users and start threads
against a fake hub on 127.0.0.1. All data is made up."""

import contextlib
import datetime
import hashlib
import json
import re
import secrets
import threading
import time
import uuid

import psycopg2

from odoo import Command
from odoo import fields as odoo_fields
from odoo.tests import tagged
from odoo.tests.common import HttpCase

from odoo.addons.styd_odoo_bridge.models import bridge_channel as channel
from odoo.addons.styd_odoo_bridge.models import bridge_channel_executor as ex
from odoo.addons.styd_odoo_bridge.models import bridge_token_signature as tsig
from odoo.addons.styd_odoo_bridge.models.bridge_service import ICP_TOKEN_READ_MODE

from .channel_common import GROUPS, ChannelCase, Params

# STYD logs a module_error's message only when it is plain words of this shape
# (apps/api/src/services/bridgeChannel/bridgeChannelRequest.ts, moduleErrorTextForLog).
STYD_PLAIN_WORDS = re.compile(r"^[A-Za-z][A-Za-z ,.()_:-]{0,119}$")
TOKEN = "styd-test-token-handover-fictional-0123456789"


def wait_until(predicate, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestChannelHandover(ChannelCase):
    def start_runner(self):
        runner = channel.ChannelRunner(self.dbname, registry=self.registry, refresh_s=0.2)
        self._runners.append(runner)
        runner.start()
        return runner

    def assertHandoverAnswer(self, result):
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"]["code"], "module_error", "STYD retries module_error")
        self.assertEqual(result["error"]["message"], "The module could not run this request (error_type: "
                                                     "leader_handover).")
        self.assertRegex(result["error"]["message"], STYD_PLAIN_WORDS)

    def test_01_standby_takes_over_within_seconds(self):
        row = self.make_pairing()
        pid = row.pairing_id
        self.sync()
        leader = self.start_runner()
        self.assertTrue(self.hub.wait_for(lambda: self.hub.hellos, timeout=15), "the leader said hello")
        self.assertEqual(leader.state, "leader")
        standby = self.start_runner()
        self.assertTrue(wait_until(lambda: standby.state == "standby", 10))
        time.sleep(channel.STANDBY_RETRY_S + channel.STANDBY_JITTER_S + 0.5)
        self.assertTrue(standby.is_alive(), "a standby keeps trying the lock (it used to end at once)")
        self.assertEqual(standby.state, "standby", "never two leaders")
        hellos = len(self.hub.hellos)
        leader.stop()
        leader.join(15)
        self.assertFalse(leader.is_alive())
        stopped_at = time.monotonic()
        self.assertTrue(wait_until(lambda: standby.state == "leader",
                                   channel.STANDBY_RETRY_S + channel.STANDBY_JITTER_S + 5))
        self.assertLess(time.monotonic() - stopped_at, channel.STANDBY_RETRY_S + channel.STANDBY_JITTER_S + 5,
                        "taken over within seconds, not at the next keeper run (a minute)")
        self.assertTrue(self.hub.wait_for(lambda: len(self.hub.hellos) > hellos, timeout=15), "the new leader's hello")
        msg_id = self.hub.send(pid, op="health", member_uid=self.admin.id)
        self.assertTrue(self.hub.wait_for(lambda: msg_id in self.hub.results, timeout=15))
        self.assertTrue(self.hub.results[msg_id]["ok"], self.hub.results[msg_id])

    def test_02_leader_switch_during_a_request(self):
        """The leader's process exits while a request runs: that request is answered
        leader_handover (retryable) before the lock goes, the standby takes over in
        seconds, and the next request is answered by the new leader."""
        row = self.make_pairing()
        pid = row.pairing_id
        self.sync()
        self.patch(channel, "HANDOVER_GRACE_S", 0.3)
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        real_owner_op = ex._run_owner_op
        slow = []

        def owner_op(su_env, op, args, owner_uid):
            if not slow:  # only the first request is slow
                slow.append(op)
                entered.set()
                release.wait(20)
            return real_owner_op(su_env, op, args, owner_uid)

        self.patch(ex, "_run_owner_op", owner_op)
        leader = self.start_runner()
        self.assertTrue(self.hub.wait_for(lambda: self.hub.hellos, timeout=15))
        standby = self.start_runner()
        self.assertTrue(wait_until(lambda: standby.state == "standby", 10))
        # This test process stands for the leader's cron worker; the standby is "another process".
        self.patch(channel, "_RUNNERS", {self.dbname: leader})
        hellos = len(self.hub.hellos)

        first = self.hub.send(pid, op="health", member_uid=self.admin.id)
        self.assertTrue(entered.wait(15), "the request is in flight")
        channel._on_process_exit()  # what the interpreter runs when the cron worker exits
        self.assertIn(first, self.hub.results, "answered before the lock went")
        self.assertHandoverAnswer(self.hub.results[first])
        self.assertIsNone(leader.lock_conn, "the lock is let go at once")
        self.assertTrue(leader.handing_over)
        release.set()  # the op ends late: its result is dropped (one answer per request)

        self.assertTrue(wait_until(lambda: standby.state == "leader",
                                   channel.STANDBY_RETRY_S + channel.STANDBY_JITTER_S + 10), "the standby took over")
        self.assertTrue(self.hub.wait_for(lambda: len(self.hub.hellos) > hellos, timeout=15))
        leader.join(15)
        for stream in leader.all_streams:
            self.join_stream(stream)
        second = self.hub.send(pid, op="health", member_uid=self.admin.id)
        self.assertTrue(self.hub.wait_for(lambda: second in self.hub.results, timeout=15))
        result = self.hub.results[second]
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["status"], 200)
        self.assertEqual([r["id"] for r in self.hub.result_log].count(first), 1, "never two answers")
        self.assertEqual(slow, ["health"])

    def test_03_requests_reaching_a_stopping_leader(self):
        row = self.make_pairing()
        pid = row.pairing_id
        stream = self.make_stream(row)
        stream.poll_once()  # hello
        stream.runner.handing_over = True
        msg_id = self.hub.send(pid, op="health", member_uid=self.admin.id)
        stream.poll_once()
        self.assertTrue(self.hub.wait_for(lambda: msg_id in self.hub.results))
        self.assertHandoverAnswer(self.hub.results[msg_id])
        # A poll that was out when the stream stopped: its request is answered, not dropped.
        stream.runner.handing_over = False
        msg_id = self.hub.send(pid, op="health", member_uid=self.admin.id)
        stream.stop_event.set()
        stream.poll_once()
        self.assertTrue(self.hub.wait_for(lambda: msg_id in self.hub.results))
        self.assertHandoverAnswer(self.hub.results[msg_id])

    def test_04_exit_hook_runs_before_the_executor_threads_are_joined(self):
        hooks = getattr(threading, "_threading_atexits", None)
        if hooks is None:
            self.skipTest("no threading exit hooks on this Python")
        from concurrent.futures import thread as futures_thread
        hooks = [getattr(h, "func", h) for h in hooks]  # Python 3.12 keeps functools.partial objects
        self.assertIn(channel._on_process_exit, hooks)
        # Hooks run last-registered first: ours runs while the executor still works.
        self.assertGreater(hooks.index(channel._on_process_exit), hooks.index(futures_thread._python_exit))

    def test_05_a_handover_wakes_the_keeper_once_the_lock_is_gone(self):
        """S12 B1: with no standby running yet in another process (a cron worker that has
        not run the keeper since it started sleeps up to a minute), the takeover took
        about 65 s. The leader now triggers the keeper right after it lets the lock go."""
        self.make_pairing()
        self.sync()
        calls = []
        runners = []

        def wake(dbname, registry=None):
            calls.append((dbname, runners[0].lock_conn is None))
            return True

        self.patch(channel, "wake_keeper", wake)
        leader = self.start_runner()
        runners.append(leader)
        self.assertTrue(self.hub.wait_for(lambda: self.hub.hellos, timeout=15))
        self.assertEqual(leader.state, "leader")
        self.patch(channel, "_RUNNERS", {self.dbname: leader})
        channel._on_process_exit()  # the cron worker exits (limit_time_worker_cron, a deploy)
        self.assertEqual(calls, [(self.dbname, True)], "woken once, after the lock went")
        leader.join(15)
        self.assertFalse(leader.is_alive())
        self.assertEqual(len(calls), 1, "the runner's own shutdown does not hand over twice")

    def test_06_the_wake_is_a_keeper_trigger_now(self):
        """What a waking leader leaves: one trigger of the keeper cron, due now (Odoo
        announces it with NOTIFY cron_trigger on commit, which wakes a sleeping cron
        worker). Nothing when the channel is not wanted."""
        cron = self.env.ref(channel.KEEPER_CRON_XMLID)
        Trigger = self.env["ir.cron.trigger"].sudo()
        before = Trigger.search([("cron_id", "=", cron.id)])
        self.make_pairing()
        self.sync()
        self.assertTrue(channel.wake_keeper(self.dbname, self.registry))
        self.reload()
        added = Trigger.search([("cron_id", "=", cron.id)]) - before
        self.assertEqual(len(added), 1, "one trigger")
        self.assertLessEqual(added.call_at, odoo_fields.Datetime.now() + datetime.timedelta(seconds=60), "due now")
        self.icp.set_param("styd_odoo_bridge.enabled", "False")
        self.sync()
        self.assertFalse(channel.wake_keeper(self.dbname, self.registry), "Bridge off: nothing to wake")
        self.reload()
        self.assertEqual(Trigger.search([("cron_id", "=", cron.id)]) - before, added)


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestModuleErrorTypes(ChannelCase):
    """Every module_error carries one fixed error_type in its message."""

    def setUp(self):
        super().setUp()
        self.pairing = {"pairing_id": self.make_pairing().pairing_id, "owner_uid": self.admin.id}

    def run_op(self, op="health", handover=None):
        self.sync()
        fields = {"v": 1, "id": str(uuid.uuid4()), "ts": 0, "op": op, "member_uid": self.admin.id,
                  "pairing_id": self.pairing["pairing_id"], "args_json": "{}"}
        out = ex.execute_request(self.dbname, self.pairing, fields, {}, registry=self.registry, handover=handover)
        self.reload()
        return out

    def broken_cursor(self, exc):
        @contextlib.contextmanager
        def cursor(registry, statement_ms):
            raise exc
            yield  # pragma: no cover

        self.patch(ex, "readonly_cursor", cursor)

    def assertModuleError(self, out, error_type):
        self.assertFalse(out["ok"], out)
        self.assertEqual(out["error"]["code"], "module_error")
        self.assertEqual(out["error"]["message"],
                         "The module could not run this request (error_type: %s)." % error_type)
        self.assertRegex(out["error"]["message"], STYD_PLAIN_WORDS)
        log = self.env["styd.odoo.bridge.access.log"].sudo().search([], order="id desc", limit=1)
        self.assertEqual((log.reason_code, log.detail), ("module_error", error_type))

    def test_01_before_the_op_ran(self):
        self.broken_cursor(psycopg2.OperationalError("connection lost (fictional)"))
        self.assertModuleError(self.run_op(), "database_unavailable")
        self.broken_cursor(RuntimeError("anything else (fictional)"))
        out = self.run_op()
        self.assertModuleError(out, "internal_error")
        self.assertNotIn("fictional", json.dumps(out), "never the exception's text")
        self.assertModuleError(self.run_op(handover=lambda: True), "leader_handover")

    def test_02_an_op_failing_while_the_leader_stops(self):
        self.patch(ex, "_run_owner_op", lambda su_env, op, args, owner_uid: ex._err(
            500, "health_build_failed", "The health payload could not be built.") + (None, None))
        out = self.run_op()
        self.assertEqual((out["ok"], out["status"]), (True, 500), "not stopping: the op's own answer")
        self.assertModuleError(self.run_op(handover=lambda: True), "leader_handover")
        self.assertTrue(self.run_op(handover=lambda: False)["ok"])

    def test_03_fixed_texts(self):
        self.assertEqual(ex.module_error("something else")["message"],
                         "The module could not run this request (error_type: internal_error).")
        for error_type in ex.MODULE_ERROR_TYPES:
            self.assertRegex(ex.module_error(error_type)["message"], STYD_PLAIN_WORDS)
        refusal = ex.handover_refusal("an-id")
        self.assertEqual((refusal["ok"], refusal["error"]["code"]), (False, "module_error"))


class RestrictedOwnerWorld:
    """A restricted connector owner: an internal user whose only other group is
    'Speak To Your Database: member'; a member; an internal user outside the group;
    a portal user. "Only members of the STYD group" is on."""

    def make_world(self):
        Users = self.env["res.users"].with_context(no_reset_password=True)
        group_user = self.env.ref("base.group_user")
        self.styd_group = self.env.ref("styd_odoo_bridge.group_styd_member")
        self.owner = Users.create({
            "name": "STYD restricted owner", "login": "styd_ro_owner", "email": "ro.owner@example.com",
            GROUPS: [Command.set([group_user.id, self.styd_group.id])]})
        self.member = Users.create({
            "name": "STYD restricted member", "login": "styd_ro_member", "email": "ro.member@example.com",
            GROUPS: [Command.set([group_user.id, self.styd_group.id])]})
        self.outsider = Users.create({
            "name": "STYD restricted outsider", "login": "styd_ro_outsider",
            GROUPS: [Command.set([group_user.id])]})
        self.portal = Users.create({
            "name": "STYD restricted portal", "login": "styd_ro_portal",
            GROUPS: [Command.set([self.env.ref("base.group_portal").id])]})
        self.params = Params(self.env["ir.config_parameter"].sudo())
        self.params.set_param(ex.ICP_RESTRICT_GROUP, "True")
        self.params.set_param("styd_odoo_bridge.connector_owner_user_id", str(self.owner.id))

    def assertDirectory(self, user_ids):
        user_ids = set(user_ids)
        self.assertIn(self.owner.id, user_ids)
        self.assertIn(self.member.id, user_ids)
        self.assertNotIn(self.outsider.id, user_ids, "only members of the group")
        self.assertNotIn(self.portal.id, user_ids, "internal users only")
        members = self.env["res.users"].sudo().search([("share", "=", False)]).filtered(
            lambda u: self.styd_group in ex.user_groups(u))
        self.assertTrue(user_ids <= set(members.ids))


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestRestrictedOwnerChannel(RestrictedOwnerWorld, ChannelCase):
    def setUp(self):
        super().setUp()
        self.make_world()
        self.pairing = {"pairing_id": self.make_pairing(owner=self.owner).pairing_id, "owner_uid": self.owner.id}

    def run_op(self, op, args=None, member=None):
        self.sync()
        fields = {"v": 1, "id": str(uuid.uuid4()), "ts": 0, "op": op, "member_uid": (member or self.owner).id,
                  "pairing_id": self.pairing["pairing_id"], "args_json": "{}"}
        out = ex.execute_request(self.dbname, self.pairing, fields, args or {}, registry=self.registry)
        self.reload()
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["status"], 200, out)
        return out["body"]

    def test_01_owner_ops(self):
        self.assertDirectory(u["odoo_user_id"] for u in self.run_op("users.directory")["users"])
        found = self.run_op("users.search", args={"q": "styd_ro"})
        self.assertDirectory(u["odoo_user_id"] for u in found["users"])
        snapshot = self.run_op("security.snapshot")
        self.assertEqual(snapshot["connector_owner"]["odoo_user_id"], self.owner.id)
        self.assertTrue(snapshot["company_scope"]["allowed_company_ids"])
        self.assertTrue(self.run_op("capabilities"))
        self.assertTrue(self.run_op("health")["ok"])

    def test_02_member_reads(self):
        for member in (self.owner, self.member):
            listed = {m["model"]: m["allowed"] for m in self.run_op("orm.models", member=member)["models"]}
            self.assertTrue(listed["res.partner"], member.login)
            fields = self.run_op("orm.fields", args={"model": "res.partner"}, member=member)["fields"]
            self.assertTrue(fields)
            body = self.run_op("orm.search_read", args={"model": "res.partner", "fields": ["name"], "limit": 5},
                               member=member)
            self.assertEqual(body["access_mode"], "member_rights")
            body = self.run_op("orm.read_group", args={"model": "res.partner", "group_by": ["type"]}, member=member)
            self.assertEqual(body["access_mode"], "member_rights")
        self.sync()
        fields = {"v": 1, "id": str(uuid.uuid4()), "ts": 0, "op": "orm.models", "member_uid": self.outsider.id,
                  "pairing_id": self.pairing["pairing_id"], "args_json": "{}"}
        out = ex.execute_request(self.dbname, self.pairing, fields, {}, registry=self.registry)
        self.assertEqual(out["error"]["code"], "member_not_allowed", "outside the group")

    def test_03_directory_without_the_restriction(self):
        """0.12: the channel's directory lists internal users only, as the HTTP routes."""
        self.params.set_param(ex.ICP_RESTRICT_GROUP, "False")
        ids = {u["odoo_user_id"] for u in self.run_op("users.directory", args={"limit": 100000})["users"]}
        self.assertIn(self.outsider.id, ids, "the restriction is off: every internal user")
        self.assertNotIn(self.portal.id, ids, "never a portal user")
        found = {u["odoo_user_id"] for u in self.run_op("users.search", args={"q": "styd_ro"})["users"]}
        self.assertEqual(found, {self.owner.id, self.member.id, self.outsider.id})


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestRestrictedOwnerHttp(RestrictedOwnerWorld, HttpCase):
    """The same owner as the reporting user, over the bridge token."""

    def setUp(self):
        super().setUp()
        self.make_world()
        self.params.set_param("styd_odoo_bridge.enabled", "True")
        self.params.set_param("styd_odoo_bridge.token_hash", hashlib.sha256(TOKEN.encode("utf-8")).hexdigest())
        self.params.set_param("styd_odoo_bridge.token", False)
        self.key = self.env["styd.odoo.bridge.member.key"].sudo()._regenerate()

    def call(self, path, body=None, member=None):
        data = json.dumps(body) if body is not None else None
        headers = {"Authorization": "Bearer %s" % TOKEN}
        if data is not None:
            headers["Content-Type"] = "text/plain; charset=utf-8"  # as STYD sends it: Odoo 15 hands application/json to JSON-RPC
        if member is not None:
            ts, nonce, uid = str(int(time.time())), secrets.token_urlsafe(16), str(member.id)
            sign_path = path.split("?")[0]
            sig = tsig.sign(self.key, ts, nonce, "POST" if data is not None else "GET", sign_path, uid,
                            (data or "").encode("utf-8"))
            headers.update({tsig.HEADER_MEMBER_UID: uid, tsig.HEADER_TIMESTAMP: ts, tsig.HEADER_NONCE: nonce,
                            tsig.HEADER_SIGNATURE: sig})
        res = self.url_open(path, data=data, headers=headers)
        self.assertEqual(res.status_code, 200, (path, res.text))
        return res.json()

    def test_01_every_route_works(self):
        for mode in ("sudo", "reporting_user", "per_member"):
            self.params.set_param(ICP_TOKEN_READ_MODE, mode)
            health = self.call("/styd_bridge/v1/health")
            self.assertEqual((health["token_read_mode"], health["styd_group_restricted"]), (mode, True))
            self.assertDirectory(u["odoo_user_id"] for u in self.call(
                "/styd_bridge/v1/users/directory?limit=100000")["users"])
            self.assertDirectory(u["odoo_user_id"] for u in self.call(
                "/styd_bridge/v1/users/search?q=styd_ro")["users"])
            snapshot = self.call("/styd_bridge/v1/security/snapshot")
            self.assertEqual(snapshot["connector_owner"]["odoo_user_id"], self.owner.id, mode)
            self.assertTrue(self.call("/styd_bridge/v1/capabilities"))
            listed = {m["model"]: m["allowed"] for m in self.call("/styd_bridge/v1/models")["models"]}
            self.assertTrue(listed["res.partner"], mode)
            self.assertTrue(self.call("/styd_bridge/v1/models/res.partner/fields")["fields"])
            body = self.call("/styd_bridge/v1/search-read", {"model": "res.partner", "fields": ["name"], "limit": 5})
            self.assertEqual(body["access_mode"], "sudo_company_scoped" if mode == "sudo" else "owner_rights")
            self.assertTrue(self.call("/styd_bridge/v1/read-group", {"model": "res.partner", "group_by": ["type"]})["ok"])
        body = self.call("/styd_bridge/v1/search-read", {"model": "res.partner", "fields": ["name"], "limit": 5},
                         member=self.member)
        self.assertEqual(body["access_mode"], "member_rights", "a signed member's read")
        self.params.set_param(ex.ICP_RESTRICT_GROUP, "False")
        self.assertFalse(self.call("/styd_bridge/v1/health")["styd_group_restricted"])
