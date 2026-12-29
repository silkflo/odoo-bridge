"""The voice of the job simulation (module ``styd_training``, Odoo 20): the Bridge carries a
scene to STYD and the answer back, and changes nothing in them (0.14).

The simulation has two empty methods and two entries (its ``models/voice.py``, contract
``docs/contracts/SCENE.md`` of that module):

* ``styd_training.carrier._accepts(user)``: what STYD said it takes in its answer to the last
  hello of the line this student uses (``accepts``). The channel's leader is another process
  than the student's request, so it is kept in the database (``ICP_ACCEPTS``) while the line
  is up, and forgotten when it falls;
* ``styd_training.carrier._send(user, chat, scene)``: a ``discuss.ask`` event, posted by a
  thread of its own once the simulation's transaction is saved. Never by a scheduled job, no
  row among the assistant's questions, none of the assistant's limits;
* ``styd_training.scene._deliver(user_id, scene)``: a ``discuss_answer`` holding ``scene`` goes
  there and nowhere else; the ``ack`` it returns leaves once its transaction is saved;
* ``styd_training.scene._refused(user_id, id, code, again)``: refused at once, or no line.

Without the simulation, or with a STYD that does not say ``scene.v1``, nothing here writes,
sends or logs anything. The simulation is optional: this module never depends on it, so its
methods are filled when the registry is loaded (``_register_hook``), and are its own empty
ones again when this module is uninstalled.
"""

import base64
import datetime
import functools
import json
import logging
import random
import secrets
import threading
import time

import psycopg2
import requests

from odoo import SUPERUSER_ID, api, fields, models

from . import bridge_channel_executor as executor_mod
from . import bridge_channel_protocol as proto

_logger = logging.getLogger(__name__)

CARRIER = "styd_training.carrier"
SCENE = "styd_training.scene"
COLLEAGUE = "styd_training.colleague"
SCENES = "scene.v1"
# {pairing_id: ["scene.v1"]}: written by the channel's leader, only with the simulation installed.
ICP_ACCEPTS = "styd_odoo_bridge.channel_accepts"
# A leader that was killed forgets nothing: its line is taken for down when it wrote no contact
# for this long (it writes one every STATUS_WRITE_S = 60 s, at the end of a 25 s poll).
LINE_FRESH_S = 120
# The student waits 25 seconds in all: short tries, two at most.
SEND_TIMEOUT = 5
SEND_TRIES = 2
CALL_TRIES = 6
# serialization_failure, deadlock_detected, lock_not_available: the same call again.
RETRY_PGCODES = ("40001", "40P01", "55P03")
GONE = object()  # the simulation is not installed any more


# ---------------------------------------------------------------------------
# what STYD accepts: from the leader's memory to the database
# ---------------------------------------------------------------------------
def accepted_words(version):
    """``accepts`` of the hub's ``version`` message, as a list of words."""
    words = version.get("accepts") if isinstance(version, dict) else None
    return [w for w in words if isinstance(w, str)] if isinstance(words, list) else []


def publish_accepts(runner):
    """Leader: store what STYD accepts now on each line, when it changed. Called after every
    poll, at each tick and when the channel stops; without the simulation it reads and writes
    nothing. Never raises."""
    try:
        registry = runner.registry
        if CARRIER not in registry:
            runner.accepts_written = None
            return
        with runner.accepts_lock:
            value = {s.pairing_id: s.accepts() for s in list(runner.streams.values())}
            value = {pairing_id: words for pairing_id, words in value.items() if words}
            if value == runner.accepts_written:
                return
            with registry.cursor() as cr:
                if value != stored_accepts(cr):
                    icp = api.Environment(cr, SUPERUSER_ID, {})["ir.config_parameter"].sudo()
                    executor_mod.icp_set(icp, ICP_ACCEPTS, json.dumps(value, sort_keys=True))
            runner.accepts_written = value
    except Exception as exc:
        _logger.info("STYD scene: could not store what STYD accepts (%s); tried again", type(exc).__name__)


def stored_accepts(cr):
    """The stored map, read from the table (``get_param`` is cached per process)."""
    cr.execute("SELECT value FROM ir_config_parameter WHERE key = %s", (ICP_ACCEPTS,))
    row = cr.fetchone()
    try:
        value = json.loads(row[0]) if row and row[0] else {}
    except ValueError:
        value = {}
    return value if isinstance(value, dict) else {}


# ---------------------------------------------------------------------------
# calling the simulation, in a transaction of its own
# ---------------------------------------------------------------------------
def call_simulation(registry, method, *args):
    """``styd_training.scene.<method>(*args)``, saved when this returns. "Could not serialize":
    the same call again (contract). GONE when the simulation is not installed."""
    for attempt in range(1, CALL_TRIES + 1):
        try:
            with registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                if SCENE not in env:
                    return GONE
                return getattr(env[SCENE], method)(*args)
        except psycopg2.OperationalError as exc:
            if exc.pgcode not in RETRY_PGCODES or attempt == CALL_TRIES:
                raise
        time.sleep(random.uniform(0.02, 0.1) * attempt)


# ---------------------------------------------------------------------------
# the question leaves
# ---------------------------------------------------------------------------
def new_question_id():
    return "dq_" + base64.urlsafe_b64encode(secrets.token_bytes(16)).decode("ascii").rstrip("=")


def refusal_of(status, data):
    """What the hub said at once: None when it took the question, else ``(code, again)`` for
    ``_refused`` (code None: no line)."""
    data = data if isinstance(data, dict) else {}
    if status == 200 and data.get("t") == "ack":
        if data.get("ignored"):  # a STYD that does not know the event
            return "discuss_unsupported", None
        if data.get("accepted") is True:
            return None
        if isinstance(data.get("code"), str):
            again = data.get("retry_after_s")
            return data["code"], int(again) if isinstance(again, (int, float)) and not isinstance(again, bool) else None
    if status in (400, 413):
        _logger.warning("STYD scene: STYD could not read a scene (%s)", data.get("code") or status)
        return "bad_message", None
    return None, None


def post_question(registry, signer, payload, user_id):
    """Post one ``discuss.ask`` holding a scene. No answer at all: the SAME event once more
    (one question for the hub). Refused, or no line: the simulation is told at once, so the
    colleague says the written line."""
    from . import bridge_channel as channel_mod
    status, data = None, None
    for attempt in range(1, SEND_TRIES + 1):
        try:
            status, data = signer.post(channel_mod.PATH_EVENT, payload, timeout=SEND_TIMEOUT)
            break
        except requests.RequestException as exc:
            _logger.info("STYD scene: the hub could not be reached (%s, try %d)", type(exc).__name__, attempt)
    refused = refusal_of(status, data)
    if refused is None:
        return True
    code, again = refused
    _logger.info("STYD scene: not taken (%s)", code or ("http_%s" % status if status else "no line"))
    call_simulation(registry, "_refused", user_id, payload["scene"].get("id"), code, again)
    return False


def start_question(dbname, *args):
    """After the commit: post in a thread, so the student's request never waits."""
    def target():
        threading.current_thread().dbname = dbname
        try:
            post_question(*args)
        except Exception:
            _logger.exception("STYD scene: a question could not be sent")

    threading.Thread(target=target, daemon=True, name="styd-scene").start()


# ---------------------------------------------------------------------------
# the answer arrives
# ---------------------------------------------------------------------------
def handle_answer(stream, envelope, args):
    """A verified ``discuss_answer`` holding ``scene`` (words or an error): to the simulation
    and nowhere else, never the assistant's chat, whatever its status. The hub is told what
    became of it once the simulation's transaction is saved, with its ``ack``."""
    question_id = args.get("question_id")
    if not isinstance(question_id, str) or not proto.QUESTION_ID_RE.match(question_id):
        _logger.info("STYD scene: an answer without a valid question id was dropped")
        return
    ack, code = None, "ok"
    if stream.pairing.get("state") != "active" and not stream._approved_now():
        code = "pairing_not_approved"
    else:
        try:
            ack = call_simulation(stream.runner.registry, "_deliver", envelope["member_uid"], args["scene"])
            if ack is GONE:
                ack, code = None, "discuss_unavailable"
        except Exception:
            _logger.exception("STYD scene: could not hand an answer over")
            code = "module_error"
    event = {"t": "event", "kind": "discuss.delivered", "id": envelope["id"],
             "question_id": question_id, "ok": code == "ok", "code": code}
    if ack:
        event["scene"] = ack
    stream.post_event(event)


# ---------------------------------------------------------------------------
# the two methods of the simulation's carrier
# ---------------------------------------------------------------------------
def _carrier_accepts(self, user):
    return self.env["styd.odoo.bridge.scene"].sudo()._accepts(user)


def _carrier_send(self, user, chat, scene):
    return self.env["styd.odoo.bridge.scene"].sudo()._send(user, chat, scene)


_FILLED = {"_accepts": _carrier_accepts, "_send": _carrier_send}


class StydOdooBridgeScene(models.AbstractModel):
    _name = "styd.odoo.bridge.scene"
    _description = "Speak To Your Database: the voice of the job simulation"

    def _register_hook(self):
        res = super()._register_hook()
        if CARRIER in self.env:
            carrier = type(self.env[CARRIER])
            for name, method in _FILLED.items():
                setattr(carrier, name, method)
        return res

    def _unregister_hook(self):
        super()._unregister_hook()
        if CARRIER in self.env:
            carrier = type(self.env[CARRIER])
            for name, method in _FILLED.items():
                if carrier.__dict__.get(name) is method:
                    delattr(carrier, name)

    @api.model
    def _line(self, user):
        """``(pairing, settings)`` of the line this student's scenes use, or None: the Bridge on,
        an approved pairing of this database (the workspace answering in Discuss), a leader that
        talks to STYD now, and a student the channel serves (active, internal, in the STYD group
        when the administrator asks for it). The assistant's own switch and audience do not
        count: the class's box is the consent."""
        from . import bridge_channel as channel_mod
        Question = self.env["styd.discuss.question"].sudo()
        settings = Question._settings()
        settings.update(channel_mod.read_settings(self.env, fresh=True))
        settings.update({"audience": "all", "bridge_enabled": settings["enabled"]})
        if not settings["enabled"] or not user or not Question._may_ask(user, settings):
            return None
        pairing = Question._resolve_pairing(settings)
        # ("paired": approved less than a minute ago, "ok" is written with the next contact.)
        if not pairing or pairing.status_code not in ("ok", "paired") or not pairing.last_seen_at:
            return None
        if fields.Datetime.now() - pairing.last_seen_at > datetime.timedelta(seconds=LINE_FRESH_S):
            return None
        return pairing, settings

    @api.model
    def _accepts(self, user):
        accepted = stored_accepts(self.env.cr)
        if not accepted:
            return []
        line = self._line(user)
        words = accepted.get(line[0].pairing_id) if line else None
        return list(words) if isinstance(words, list) else []

    @api.model
    def _send(self, user, chat, scene):
        """Hand the scene over, as it is: it leaves when this transaction is saved (a transaction
        that is not saved sends nothing). False: no line."""
        from . import bridge_channel as channel_mod
        if SCENES not in self._accepts(user):
            return False
        pairing, settings = self._line(user)
        try:
            hub = channel_mod.HubClient(settings["hub_url"], channel_mod.resolve_verify(settings["ca_bundle"]))
        except ValueError:
            return False
        secret = pairing.secret
        signer = channel_mod.SignedClient(hub, pairing.pairing_id, lambda: secret, pairing.clock_offset_ms)
        user = user.sudo()
        payload = {
            "t": "event", "kind": "discuss.ask", "question_id": new_question_id(), "member_uid": user.id,
            "conversation": {"key": "discuss.channel:%d" % chat.id, "kind": "chat", "shared": False,
                             "asked_in": "chat"},
            "lang": user.lang or "en_US", "tz": user.tz or "UTC", "text": "", "truncated": False,
            "asked_at": signer.now_ms(), "attempt": 1, "scene": scene,
        }
        cr = self.env.cr
        cr.postcommit.add(functools.partial(start_question, cr.dbname, self.env.registry, signer, payload, user.id))
        return True
