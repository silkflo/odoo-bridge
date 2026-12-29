"""0.14, Odoo 20: the voice of the job simulation (models/bridge_scene.py).

The simulation (module ``styd_training``) is not installed here: two models of this module
stand where its carrier and its scenes stand, with the four methods the contract names."""

import datetime
import json
import logging
import threading
import time
from unittest.mock import patch

import psycopg2
import requests

from odoo import Command, fields
from odoo.tests import tagged

from odoo.addons.styd_odoo_bridge.models import bridge_channel as channel
from odoo.addons.styd_odoo_bridge.models import bridge_channel_protocol as proto
from odoo.addons.styd_odoo_bridge.models import bridge_scene as scene_mod

from .channel_common import GROUPS, ChannelCase

_logger = logging.getLogger(__name__)

SCENE_ID = "11111111222233334444555555555555"
ASK = {"v": 1, "id": SCENE_ID, "kind": "answer", "lang": "en", "within": 25, "day": "o2c-day-1", "day_version": 1,
       "minute": 600, "colleague": "nora", "state": "none", "hint": 0, "facts": [],
       "last": [{"who": "student", "t": "hello, who are you? é « »"}]}
WORDS = {"v": 1, "id": SCENE_ID, "ok": True, "text": "Nora, accounting.", "lang": "en", "used": 1}
ACK = {"v": 1, "id": SCENE_ID, "taken": True}


class SerializationFailure(psycopg2.OperationalError):
    pgcode = "40001"


class SceneCase(ChannelCase):
    def setUp(self):
        super().setUp()
        self.student = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "STYD 0.14 student", "login": "styd014_student", "tz": "Europe/Paris",
            GROUPS: [Command.set([self.env.ref("base.group_user").id])]})
        self.chat = self.env["discuss.channel"].sudo().create({"name": "STYD 0.14 chat", "channel_type": "chat"})
        self.Scene = self.env["styd.odoo.bridge.scene"].sudo()

    def simulation(self):
        """A simulation is installed: its doors are two models that exist, and write down each call."""
        self.calls, self.raises, self.ack = [], [], ACK
        door = type(self.env["styd.odoo.bridge.channel"])

        def enter(name):
            def method(model, *args):
                if self.raises:
                    raise self.raises.pop(0)
                saved = []
                model.env.cr.postcommit.add(lambda: saved.append(True))
                self.calls.append((name, args, saved))
                return self.ack if name == "_deliver" else None
            return method
        for name in ("_deliver", "_refused"):
            patcher = patch.object(door, name, enter(name), create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.patch(scene_mod, "SCENE", "styd.odoo.bridge.channel")
        self.patch(scene_mod, "CARRIER", "styd.odoo.bridge.scene")

    def called(self):
        return [(name, args) for name, args, _saved in self.calls]

    def param(self):
        return self.icp.get_param(scene_mod.ICP_ACCEPTS)

    def line_up(self, accepts=("scene.v1",)):
        """A stream that said hello to a STYD answering ``accepts``."""
        self.hub.accepts = list(accepts) if accepts is not None else None
        self.row = self.make_pairing()
        self.runner = self.make_runner()
        self.stream = self.make_stream(self.row, self.runner)
        self.stream.poll_once()
        scene_mod.publish_accepts(self.runner)
        self.reload()
        return self.stream

    def join(self):
        for t in threading.enumerate():
            if t.name in ("styd-scene", "styd-channel-io"):
                t.join(20.0)
        self.reload()

    def commit(self):
        """What a commit does after it saved."""
        self.env.cr.postcommit.run()
        self.join()

    def send(self, scene=None):
        return self.Scene._send(self.student, self.chat, dict(ASK, **(scene or {})))

    def answer(self, args, msg_id="3f1c9a52-0000-4000-8000-000000000001"):
        fields_ = {"id": msg_id, "member_uid": self.student.id, "op": "discuss.answer"}
        self.stream.handle_discuss_answer(fields_, args)
        self.reload()
        return self.hub.discuss_delivered[-1]


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestSceneQuiet(SceneCase):
    """Without the simulation, or with a STYD that does not take scenes: 0.13.2, on the wire and in the database."""

    def test_01_hello_is_the_one_of_0_13_2(self):
        self.assertEqual(list(proto.FEATURES), ["discuss.v1", "discuss.v2", "wake.v1"])
        stream = self.line_up()
        self.assertEqual(sorted(stream.hello()), ["db_uuid", "features", "instance", "module_version", "odoo_series",
                                                  "ops", "protocol", "public_url", "t"])

    def test_02_no_simulation_nothing_written(self):
        if scene_mod.CARRIER in self.env:
            self.skipTest("The simulation is installed here")
        with patch.object(scene_mod, "stored_accepts", side_effect=AssertionError("no read")):
            self.line_up()
        self.assertFalse(self.param())
        self.assertEqual(self.hub.events, [])

    def test_03_old_styd_nothing_written(self):
        self.simulation()
        for accepts in (None, []):
            self.line_up(accepts)
            self.assertFalse(self.param())
            self.assertEqual(self.Scene._accepts(self.student), [])
            self.assertFalse(self.send())
        self.commit()
        self.assertEqual((self.hub.events, self.calls), ([], []))

    def test_04_another_word(self):
        self.simulation()
        for accepts in (["scene.v2"], "scene.v1", {"scene.v1": 1}, [1, None]):
            self.line_up([]) if isinstance(accepts, str) else None
            self.hub.accepts = accepts
            self.stream = None
            self.row = self.make_pairing(label=str(accepts))
            self.stream = self.make_stream(self.row)
            self.stream.poll_once()
            self.assertNotIn("scene.v1", self.stream.accepts(), accepts)

    def test_05_scene_answer_without_the_simulation(self):
        """The module was taken away meanwhile: never the assistant's chat, and STYD is told."""
        if scene_mod.SCENE in self.env:
            self.skipTest("The simulation is installed here")
        self.line_up()
        before = self.env["styd.discuss.inbox"].sudo().search_count([])
        event = self.answer({"question_id": scene_mod.new_question_id(), "status": "answered", "text": "x", "lang": "en",
                             "scene": WORDS})
        self.assertEqual((event["ok"], event["code"]), (False, "discuss_unavailable"))
        self.assertNotIn("scene", event)
        self.assertEqual(self.env["styd.discuss.inbox"].sudo().search_count([]), before)


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestSceneAccepts(SceneCase):
    def setUp(self):
        super().setUp()
        self.simulation()

    def test_01_kept_with_the_line(self):
        self.line_up()
        self.assertEqual(self.Scene._accepts(self.student), ["scene.v1"])
        self.assertEqual(json.loads(self.param()), {self.row.pairing_id: ["scene.v1"]})

    def forgotten(self, why):
        scene_mod.publish_accepts(self.runner)
        self.reload()
        self.assertEqual(self.Scene._accepts(self.student), [], why)
        self.assertFalse(self.send(), why)

    def test_02_the_last_hello_counts(self):
        stream = self.line_up()
        self.hub.drop_sessions()
        self.hub.accepts = None  # an older STYD came back
        stream.poll_once()
        self.forgotten("409: until the next hello")
        stream.poll_once()
        self.assertTrue(stream.ready.is_set())
        self.forgotten("the new hello says nothing")
        self.hub.drop_sessions()
        self.hub.accepts = ["scene.v1"]
        stream.poll_once()
        stream.poll_once()
        scene_mod.publish_accepts(self.runner)
        self.reload()
        self.assertEqual(self.Scene._accepts(self.student), ["scene.v1"])

    def test_03_forgotten_when_the_line_falls(self):
        stream = self.line_up()
        stream._fail("network")
        self.forgotten("no network")
        stream.pause_until = 0
        stream.poll_once()  # the same session goes on: STYD's word still holds
        scene_mod.publish_accepts(self.runner)
        self.reload()
        self.assertEqual(self.Scene._accepts(self.student), ["scene.v1"])
        stream.stop()
        self.forgotten("stopped")

    def test_04_forgotten_at_handover(self):
        self.line_up()
        self.runner.all_streams.append(self.stream)
        self.runner.idle_reason = "no_pairing"  # (wake nobody in a test)
        self.runner.handover()
        self.reload()
        self.assertEqual(json.loads(self.param()), {})

    def test_05_conditions(self):
        self.line_up()
        yes = lambda: self.Scene._accepts(self.student) == ["scene.v1"]
        self.assertTrue(yes())

        def with_values(record, **values):
            old = {name: record[name] for name in values}
            record.sudo().write(values)
            result = yes()
            record.sudo().write(old)
            return result
        row = self.row.sudo()
        self.assertFalse(with_values(row, status_code="network"))
        self.assertTrue(with_values(row, status_code="paired"), "just approved: no minute without a voice")
        self.assertFalse(with_values(row, state="waiting_approval"))
        self.assertFalse(with_values(row, db_uuid="another-database"), "a copy")
        old = fields.Datetime.now() - datetime.timedelta(seconds=scene_mod.LINE_FRESH_S + 5)
        self.assertFalse(with_values(row, last_seen_at=old), "a leader that was killed")
        self.assertFalse(with_values(self.student, active=False))
        self.assertTrue(yes())
        self.icp.set_param("styd_odoo_bridge.enabled", "False")
        self.assertFalse(yes(), "the Bridge switched off")
        self.icp.set_param("styd_odoo_bridge.enabled", "True")
        self.icp.set_param("styd_odoo_bridge.discuss_enabled", "False")
        self.assertTrue(yes(), "the assistant's own switch does not count")
        self.assertEqual(self.Scene._accepts(self.env["res.users"]), [])
        self.assertEqual(self.Scene._accepts(self.env.ref("base.public_user")), [])

    def test_06_unreadable_store(self):
        self.line_up()
        for value in ("{", "[]", '"x"', json.dumps({self.row.pairing_id: "scene.v1"})):
            self.icp.set_param(scene_mod.ICP_ACCEPTS, value)
            self.reload()
            self.assertEqual(self.Scene._accepts(self.student), [], value)


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestSceneSend(SceneCase):
    def setUp(self):
        super().setUp()
        self.simulation()
        self.line_up()

    def test_01_after_the_save_and_as_it_is(self):
        questions = self.env["styd.discuss.question"].sudo()
        before = questions.search_count([])
        triggers = self.env["ir.cron.trigger"].sudo().search_count([])
        started = time.monotonic()
        self.assertTrue(self.send())
        self.assertLess(time.monotonic() - started, 2.0, "never waits")
        self.join()
        self.assertEqual(self.hub.discuss_asks, [], "nothing leaves before the save")
        self.commit()
        pairing_id, body = self.hub.discuss_asks[0]
        self.assertEqual(pairing_id, self.row.pairing_id)
        self.assertRegex(body["question_id"], r"^dq_[A-Za-z0-9_-]{22}$")
        self.assertAlmostEqual(body["asked_at"], self.hub.now_ms(), delta=60000)
        self.assertEqual({k: v for k, v in body.items() if k not in ("question_id", "asked_at")}, {
            "t": "event", "kind": "discuss.ask", "member_uid": self.student.id,
            "conversation": {"key": "discuss.channel:%d" % self.chat.id, "kind": "chat", "shared": False,
                             "asked_in": "chat"},
            "lang": self.student.lang or "en_US", "tz": "Europe/Paris", "text": "", "truncated": False, "attempt": 1,
            "scene": ASK})
        self.assertEqual(json.dumps(body["scene"]), json.dumps(ASK), "nothing changed in it, nor its order")
        _logger.info("SCENE-event %s", json.dumps(body))
        self.assertEqual(questions.search_count([]), before, "no row among the assistant's questions")
        self.assertEqual(self.env["ir.cron.trigger"].sudo().search_count([]), triggers, "never the scheduled job")
        self.assertEqual(self.calls, [])

    def test_02_not_saved_nothing_leaves(self):
        self.assertTrue(self.send())
        self.env.cr.postcommit.clear()  # as a rollback does
        self.commit()
        self.assertEqual(self.hub.discuss_asks, [])

    def test_03_refused_at_once(self):
        """TRAINING_VOICE_BRIDGE_SIDE.md, "When the question is refused at once"."""
        table = [
            (200, {"t": "ack", "accepted": False, "code": "busy", "retry_after_s": 20}, ("busy", 20)),
            (200, {"t": "ack", "accepted": False, "code": "rate_limited", "retry_after_s": 3.7}, ("rate_limited", 3)),
            (200, {"t": "ack", "accepted": False, "code": "discuss_off"}, ("discuss_off", None)),
            (200, {"t": "ack", "ignored": True}, ("discuss_unsupported", None)),
            (200, {"t": "ack", "accepted": False}, (None, None)),
            (400, {"t": "error", "code": "bad_message"}, ("bad_message", None)),
            (413, {"t": "error", "code": "too_big"}, ("bad_message", None)),
            (401, {"t": "error", "code": "not_paired"}, (None, None)),
            (409, {"t": "error", "code": "hello_required"}, (None, None)),
            (429, {"t": "error", "code": "rate_limited", "retry_after_s": 60}, (None, None)),
            (500, {"t": "error"}, (None, None)),
        ]
        for status, body, (code, again) in table:
            self.calls.clear()
            events = len(self.hub.events)
            self.hub.force(channel.PATH_EVENT, status, body)
            self.assertTrue(self.send())
            self.commit()
            self.assertEqual(self.called(), [("_refused", (self.student.id, SCENE_ID, code, again))], (status, body))
            self.assertEqual(self.calls[0][2], [True], "saved")
            self.assertEqual(len(self.hub.events), events + 1, "one try: an answer is an answer")

    def test_04_no_answer_the_same_event_once_more(self):
        seen = []
        post = channel.HubClient.post

        def lost(client, path, body, headers=None, timeout=None):
            seen.append(json.loads(body))
            if len(seen) == 1:
                post(client, path, body, headers, 20)  # STYD took it, its answer was lost
                raise requests.ReadTimeout()
            return post(client, path, body, headers, 20)
        with patch.object(channel.HubClient, "post", lost):
            self.assertTrue(self.send())
            self.commit()
        self.assertEqual((len(seen), seen[0]), (2, seen[1]))
        self.assertEqual((len(self.hub.discuss_asks), self.calls), (1, []), "one question for STYD")
        with patch.object(channel.HubClient, "post", side_effect=requests.ConnectionError()) as post_:
            self.assertTrue(self.send())
            self.commit()
        self.assertEqual(post_.call_count, 2)
        self.assertEqual(self.called(), [("_refused", (self.student.id, SCENE_ID, None, None))])

    def test_05_none_of_the_assistants_limits(self):
        Question = self.env["styd.discuss.question"].sudo()
        settings = Question._settings()
        for number in range(8):
            self.assertTrue(self.send({"id": "%032x" % number}))
        self.commit()
        self.assertEqual(len(self.hub.discuss_asks), 8)
        self.assertEqual(len({body["question_id"] for _pairing, body in self.hub.discuss_asks}), 8)
        self.assertIsNone(Question._rate_limit_key(self.student, settings), "the student's own questions are all left")

    def test_06_refused_while_another_one_writes(self):
        self.hub.force(channel.PATH_EVENT, 500, {"t": "error"})
        self.raises = [SerializationFailure(), SerializationFailure()]
        self.assertTrue(self.send())
        self.commit()
        self.assertEqual(len(self.calls), 1)


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestSceneAnswer(SceneCase):
    def setUp(self):
        super().setUp()
        self.simulation()
        self.line_up()
        self.qid = scene_mod.new_question_id()

    def test_01_words(self):
        order = []
        post = self.stream.post_event
        self.patch(self.stream, "post_event", lambda payload: (order.append(list(self.calls[-1][2])), post(payload)))
        inbox = self.env["styd.discuss.inbox"].sudo().search_count([])
        event = self.answer({"question_id": self.qid, "status": "answered", "lang": "en", "text": "x", "scene": WORDS})
        self.assertEqual(self.called(), [("_deliver", (self.student.id, WORDS))])
        self.assertEqual(order, [[True]], "the ack leaves after the words are saved")
        self.assertEqual(event, {"t": "event", "kind": "discuss.delivered", "id": "3f1c9a52-0000-4000-8000-000000000001",
                                 "question_id": self.qid, "ok": True, "code": "ok", "scene": ACK})
        self.assertEqual(self.env["styd.discuss.inbox"].sudo().search_count([]), inbox, "never the assistant's chat")
        _logger.info("SCENE-event %s", json.dumps(event))
        # The same answer again (a new hello): the same ack again.
        again = self.answer({"question_id": self.qid, "status": "answered", "text": "x", "scene": WORDS},
                            "3f1c9a52-0000-4000-8000-000000000002")
        self.assertEqual(again["scene"], ACK)

    def test_02_an_error_takes_the_same_road(self):
        self.ack = None
        scene = {"v": 1, "id": SCENE_ID, "ok": False, "error": "too_many", "used": 0, "again": 20}
        event = self.answer({"question_id": self.qid, "status": "error", "error": {"code": "too_many"}, "scene": scene})
        self.assertEqual(self.called(), [("_deliver", (self.student.id, scene))])
        self.assertEqual((event["ok"], "scene" in event), (True, False))

    def test_03_could_not_serialize(self):
        self.raises = [SerializationFailure(), SerializationFailure()]
        event = self.answer({"question_id": self.qid, "status": "answered", "scene": WORDS})
        self.assertEqual((len(self.calls), event["scene"]), (1, ACK))
        self.raises = [ValueError("a bug")]
        with self.assertLogs(scene_mod.__name__, "ERROR"):
            event = self.answer({"question_id": self.qid, "status": "answered", "scene": WORDS})
        self.assertEqual((event["ok"], event["code"], "scene" in event), (False, "module_error", False))

    def test_04_odd_scenes_never_reach_the_chat(self):
        inbox = self.env["styd.discuss.inbox"].sudo().search_count([])
        for scene in (None, [], "x", {}, {"id": 3}):
            self.answer({"question_id": self.qid, "status": "answered", "text": "x", "lang": "en", "scene": scene})
        self.assertEqual(len(self.calls), 5)
        self.assertEqual(self.env["styd.discuss.inbox"].sudo().search_count([]), inbox)

    def test_05_a_pairing_that_is_not_approved(self):
        self.stream.pairing["state"] = "waiting_approval"
        self.row.state = "waiting_approval"  # (0.14: the database decides, not the stream's copy)
        self.sync()
        event = self.answer({"question_id": self.qid, "status": "answered", "scene": WORDS})
        self.assertEqual((self.calls, event["code"]), ([], "pairing_not_approved"))

    def test_06_an_ordinary_answer_is_as_before(self):
        event = self.answer({"question_id": self.qid, "status": "answered", "lang": "en", "text": "42"})
        self.assertEqual(self.calls, [])
        self.assertNotIn("scene", event)

    def test_07_down_the_signed_line(self):
        self.hub.send_answer(self.row.pairing_id, self.student.id,
                             {"question_id": self.qid, "status": "answered", "text": "x", "lang": "en", "scene": WORDS})
        self.stream.poll_once()
        self.join()
        self.assertEqual((self.called(), self.hub.discuss_delivered[-1]["scene"]),
                         ([("_deliver", (self.student.id, WORDS))], ACK))


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestNeutralizedJobs(SceneCase):
    """B7: with the simulation installed, a neutralized copy that somebody pairs wakes the
    Bridge's own two jobs, and only those two. Without it, as on Odoo 16 to 19: nothing wakes."""

    def setUp(self):
        super().setUp()
        self.simulation()
        self.jobs = self.env["ir.cron"].sudo()
        for xmlid in ("ir_cron_styd_bridge_channel_keeper", "ir_cron_styd_discuss"):
            self.jobs |= self.env.ref("styd_odoo_bridge." + xmlid)
        self.others = self.env["ir.cron"].sudo().with_context(active_test=False).search([("id", "not in", self.jobs.ids)])
        self.env.cr.execute("UPDATE ir_cron SET active = false")
        self.reload()

    def neutral(self, value):
        self.icp.set_param("database.is_neutralized", value)

    def awake(self):
        self.reload()
        return self.jobs.filtered("active"), self.others.filtered("active")

    def test_01_paired_by_a_person(self):
        self.neutral("True")
        for how in ("page", "discuss", "auto"):
            self.env.cr.execute("UPDATE ir_cron SET active = false")
            self.reload()
            row = self.make_pairing(state="waiting_approval", label=how).sudo()
            self.assertEqual(self.awake(), (self.jobs.browse(), self.others.browse()), "a code alone wakes nothing")
            row._approve(self.admin.id, how)
            self.assertEqual(self.awake(), (self.jobs, self.others.browse()), how)

    def test_02_nobody_paired_nothing_wakes(self):
        self.neutral("True")
        self.make_pairing(state="revoked")
        self.env["styd.odoo.bridge.channel"]._cron_keeper()
        self.env["styd.odoo.bridge.channel"]._register_hook()
        self.env["styd.odoo.bridge.channel"]._ensure_channel_soon()
        self.env["styd.odoo.bridge.pairing"].sudo()._mark_copied()
        self.assertEqual(self.awake(), (self.jobs.browse(), self.others.browse()))

    def test_03_an_ordinary_database_keeps_the_admins_choice(self):
        for value in ("False", False):
            self.neutral(value)
            self.make_pairing(state="waiting_approval", label=str(value)).sudo()._approve(self.admin.id, "page")
            self.assertEqual(self.awake(), (self.jobs.browse(), self.others.browse()))

    def test_04_without_the_simulation_as_on_16_to_19(self):
        self.neutral("True")
        self.patch(scene_mod, "CARRIER", "styd_training.not_installed")
        for how in ("page", "discuss", "auto"):
            self.make_pairing(state="waiting_approval", label=how).sudo()._approve(self.admin.id, how)
            self.assertEqual(self.awake(), (self.jobs.browse(), self.others.browse()), how)
