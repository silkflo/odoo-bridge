"""Discuss assistant (M-D), module side. Contract: docs/DISCUSS_CONTRACT.md.

  * A direct message to the bot partner "Speak To Your Database", or a mention
    of it in a channel, saves a pending question (``styd.discuss.question``) and
    triggers the Discuss job at once (``ir.cron`` trigger). The user's request
    never waits on STYD: nothing leaves Odoo in it.
  * The job sends the question OUT, as a signed ``discuss.ask`` event on the
    existing outbound channel (``/bridge/v1/event``), never through an inbound
    call. STYD then reads, as the asking member, over the channel (read-only
    cursor, no sudo), and sends its answer down a poll as a signed
    ``discuss_answer``. The poll thread only stores it (``styd.discuss.inbox``)
    and triggers the job; the job posts it as the bot.
  * A mention in a channel or a group is answered in the asker's direct chat
    with the bot (the reads ran with the asker's own rights), and one line in
    the channel says so, as a reply to the question. The admin setting "Answer
    mentions in the channel" (off by default) answers in the channel instead.
  * Off by default. An admin chooses who may ask; anyone else gets a free
    "ask your admin" line, with no call to STYD. Per-user and per-database rate
    limits apply before anything is sent.
  * Question and answer texts are data: the question travels as a JSON string,
    the answer is escaped and rendered here, secrets are hidden, and the only
    write the assistant ever makes is its own message in the conversation the
    question came from.

Neither model has an access row (``ir.access`` on Odoo 20): only module code
reads them (sudo).
"""

import datetime
import inspect
import json
import logging
import threading
import time

import psycopg2
import requests

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.modules import module as odoo_module
from odoo.tools import BinaryBytes, file_open, mute_logger

from . import bridge_channel as channel_mod
from . import bridge_channel_executor as executor_mod
from . import bridge_channel_protocol as proto
from . import bridge_discuss_text as text_mod
from . import bridge_discuss_v2 as v2_mod
from .bridge_orm import odoo_searched, orm_servable_models

_logger = logging.getLogger(__name__)

BOT_XMLID = "styd_odoo_bridge.partner_styd_bot"
BOT_NAME = "Speak To Your Database"
BOT_IMAGE = "styd_odoo_bridge/static/description/icon.png"
CRON_XMLID = "styd_odoo_bridge.ir_cron_styd_discuss"
PAIRING_ACTION_XMLID = "styd_odoo_bridge.action_styd_bridge_channel"
SETUP_ACTION_XMLID = "styd_odoo_bridge.action_styd_bridge_setup"
# Settings, opened on Speak To Your Database (the Discuss assistant settings).
SETTINGS_ACTION_XMLID = "styd_odoo_bridge.action_styd_bridge_settings"

ICP_DISCUSS_ENABLED = "styd_odoo_bridge.discuss_enabled"
ICP_DISCUSS_AUDIENCE = "styd_odoo_bridge.discuss_audience"
ICP_DISCUSS_GROUP = "styd_odoo_bridge.discuss_group_id"
ICP_DISCUSS_USERS = "styd_odoo_bridge.discuss_user_ids"
ICP_DISCUSS_PAIRING = "styd_odoo_bridge.discuss_pairing_id"
ICP_RATE_USER_HOUR = "styd_odoo_bridge.discuss_rate_user_hour"
ICP_RATE_DB_HOUR = "styd_odoo_bridge.discuss_rate_db_hour"
ICP_ANSWER_IN_CHANNEL = "styd_odoo_bridge.discuss_answer_in_channel"

AUDIENCES = ("all", "group", "users")
# Lines that ask to change a setting of this module: an Odoo administrator gets
# this version instead, with the button to Settings > Speak To Your Database.
SETTINGS_LINES = {"disabled": "disabled_admin", "not_allowed_group": "not_allowed_group_admin",
                  "not_allowed_audience": "not_allowed_admin"}
DEFAULT_RATE_USER_HOUR = 30
DEFAULT_RATE_DB_HOUR = 300
BURST_USER_PER_MINUTE = 3
# Every message for the bot gets a reply. The setup steps (several lines) are
# posted in full at most once per this period in a conversation; in between, one
# short line with the same button.
GUIDE_PERIOD_S = 600
# Marks, on a question row, setup steps that began with switching the Bridge on.
BRIDGE_OFF_GUIDE = "+bridge_off"
# Set by the module itself (with sudo) when it posts as the bot: any other post
# with the bot as author is refused.
BOT_POST_CTX = "styd_discuss_bot_post"

ANSWER_TIMEOUT_S = 180
SEND_ATTEMPTS = 3
RETRY_DELAYS_S = (5, 20, 60)
BATCH = 20
OPEN_CHATS_MAX = 500
KEEP_DAYS = 30

# States whose questions count against the rate limits (they went, or will go, to STYD).
COUNTED_STATES = ("pending", "sent", "done", "refused", "failed", "timeout")
OPEN_STATES = ("pending", "sent")


# The conversation kinds of the discuss.ask contract. Any other channel type (a
# live chat with a website visitor, a WhatsApp conversation...) is sent as a
# "channel": a conversation others read.
WIRE_KINDS = ("chat", "channel", "group")


def wire_kind(channel_type):
    return channel_type if channel_type in WIRE_KINDS else "channel"


def _int(raw, default=0):
    try:
        value = int(str(raw or "").strip())
    except ValueError:
        return default
    return value if value > 0 else default


def _ids(raw):
    out = []
    for part in str(raw or "").split(","):
        part = part.strip()
        if part.isdigit() and int(part) > 0:
            out.append(int(part))
    return out


def _auto_commit():
    """Commit each question, except under tests (the thread flag before Odoo 19,
    ``current_test`` on every version)."""
    if getattr(threading.current_thread(), "testing", False):
        return False
    return not getattr(odoo_module, "current_test", None)



def open_chat(Channel, partner_ids):
    """The direct chat of ``Channel.env.user`` with ``partner_ids``, opened if needed:
    ``_get_or_create_chat`` since Odoo 19, ``channel_get`` before."""
    if hasattr(Channel, "_get_or_create_chat"):
        if "pin" in inspect.signature(Channel._get_or_create_chat).parameters:  # 19 (20: no pin)
            return Channel._get_or_create_chat(partner_ids, pin=True)
        return Channel._get_or_create_chat(partner_ids)
    return channel_record(Channel, Channel.channel_get(partner_ids, pin=True))


def members_field(Channel):
    """The channel's member lines: ``channel_member_ids`` since Odoo 16,
    ``channel_last_seen_partner_ids`` on 15."""
    return "channel_member_ids" if "channel_member_ids" in Channel._fields else "channel_last_seen_partner_ids"


def member_partners(channel):
    return channel.sudo()[members_field(channel)].partner_id


def screen_url(env, action_xmlid):
    """Path of one of the module's own screens (an action of this module), for
    the bot's "not connected" line; None if the action is missing."""
    action = env.ref(action_xmlid, raise_if_not_found=False)
    if not action:
        return None
    return "/odoo/action-%d" % action.id


def channel_record(Channel, result):
    """``channel_get`` returns the channel's info (a dict) before Odoo 17, the record after."""
    if isinstance(result, dict):
        return Channel.browse(result["id"])
    return result


def _registry_lacks_required_columns(env, model):
    """The NOT NULL columns of ``model``'s table, without a database default,
    that the registry does not know yet. Not empty while modules are still
    loading (an upgrade loads this module before the modules it does not depend
    on, such as account): a row inserted then would leave them null."""
    env.cr.execute("""
        SELECT column_name FROM information_schema.columns
         WHERE table_schema = current_schema() AND table_name = %s
           AND is_nullable = 'NO' AND column_default IS NULL
    """, [env[model]._table])
    known = env[model]._fields
    return sorted(name for (name,) in env.cr.fetchall() if name not in known)


def ensure_bot(env):
    """The Discuss assistant's bot partner, created if missing: the one place
    that creates it. A contact with no user (no login, no seat).

    It is never a record of a data file: res.partner is extended by other
    modules with required fields (account's autopost_bills, for one), and an
    upgrade loads this module before them, so a partner created from XML then
    breaks the upgrade (NotNullViolation). It is created from code once the
    registry is complete: by the post_init_hook on install, by the end-migrate
    script on upgrade, and here at first use if it is ever missing. It keeps the
    xml id styd_odoo_bridge.partner_styd_bot (noupdate, so an upgrade never
    deletes it; an uninstall removes it with the module's other data).

    A database whose own modules require more on every contact (a VAT number, a
    reference...) refuses it: the add-on never invents those values, so the bot
    is not created, the install or upgrade goes on, and the next use tries again.

    Returns the partner, or an empty recordset while the registry is still
    incomplete or the database refuses it (nothing is created then)."""
    bot = env.ref(BOT_XMLID, raise_if_not_found=False)
    if bot:
        return bot
    Partner = env["res.partner"].sudo()
    missing = _registry_lacks_required_columns(env, "res.partner")
    if missing:
        _logger.info("STYD discuss: bot partner not created yet (modules still loading: %s)", ", ".join(missing))
        return Partner.browse()
    with file_open(BOT_IMAGE, "rb") as image:
        image_1920 = BinaryBytes(image.read())
    try:
        with mute_logger("odoo.sql_db"), env.cr.savepoint():
            bot = Partner.create({"name": BOT_NAME, "image_1920": image_1920, "active": True})
            if hasattr(env, "flush_all"):
                env.flush_all()
            else:  # Odoo 15
                Partner.flush()
    except (psycopg2.IntegrityError, ValidationError, UserError) as exc:
        _logger.warning(
            "STYD discuss: the assistant's contact could not be created: this database requires more "
            "on every contact (%s). Discuss answers wait until it can be created.", type(exc).__name__)
        return Partner.browse()
    module, name = BOT_XMLID.split(".")
    Data = env["ir.model.data"].sudo()
    values = {"model": "res.partner", "res_id": bot.id, "noupdate": True}
    row = Data.search([("module", "=", module), ("name", "=", name)], limit=1)
    if row:
        # The xml id outlived its partner (deleted by hand): point it at the new one.
        row.write(values)
    else:
        Data.create(dict(values, module=module, name=name))
    _logger.info("STYD discuss: bot partner created (id %s)", bot.id)
    return env["res.partner"].browse(bot.id)


class StydDiscussQuestion(models.Model):
    _name = "styd.discuss.question"
    _description = "Speak To Your Database: a question asked in Discuss"
    _order = "id"

    question_id = fields.Char(required=True, index=True, copy=False, readonly=True)
    state = fields.Selection(
        selection=[
            ("pending", "Waiting to be sent"),
            ("sent", "Sent, waiting for the answer"),
            ("done", "Answered"),
            ("refused", "Refused by STYD"),
            ("failed", "Could not be sent"),
            ("timeout", "No answer in time"),
            ("blocked", "Not sent (not allowed or rate limited)"),
        ],
        default="pending", required=True, index=True,
    )
    user_id = fields.Many2one("res.users", required=True, index=True, ondelete="cascade")
    channel_id = fields.Many2one("discuss.channel", required=True, ondelete="cascade",
                                 help="Where the bot answers: the conversation, or the asker's chat with the bot.")
    message_id = fields.Many2one("mail.message", ondelete="set null")
    origin_channel_id = fields.Many2one(
        "discuss.channel", ondelete="set null",
        help="A mention in a channel or group answered in the asker's chat: where it was asked.")
    origin_notified = fields.Boolean(help="The line 'answered you in a direct message' was posted.")
    pairing_ref = fields.Char(help="pairing_id of the outbound channel used.")
    text = fields.Text(help="The question, kept only until it is sent.")
    truncated = fields.Boolean()
    lang = fields.Char()
    tz = fields.Char()
    shared = fields.Boolean(help="Others than the asker can read the conversation.")
    conversation_kind = fields.Char()
    attempts = fields.Integer()
    next_try_at = fields.Datetime()
    sent_at = fields.Datetime()
    finished_at = fields.Datetime()
    outcome_code = fields.Char()
    guide_shown = fields.Char(help="The setup steps posted in full for this message, if any.")

    _question_id_unique = models.Constraint("unique(question_id)", "A question id is stored once.")

    # ------------------------------------------------------------------
    # settings and rules
    # ------------------------------------------------------------------
    @api.model
    def _settings(self):
        icp = self.env["ir.config_parameter"].sudo()
        audience = executor_mod.icp_get(icp, ICP_DISCUSS_AUDIENCE, "all") or "all"
        return {
            "enabled": executor_mod._truthy(executor_mod.icp_get(icp, ICP_DISCUSS_ENABLED, "False")),
            "bridge_enabled": executor_mod._truthy(executor_mod.icp_get(icp, executor_mod.ICP_ENABLED, "False")),
            "restrict_group": executor_mod._truthy(executor_mod.icp_get(icp, executor_mod.ICP_RESTRICT_GROUP, "False")),
            "audience": audience if audience in AUDIENCES else "all",
            "group_id": _int(executor_mod.icp_get(icp, ICP_DISCUSS_GROUP)),
            "user_ids": _ids(executor_mod.icp_get(icp, ICP_DISCUSS_USERS)),
            "pairing_ref": (executor_mod.icp_get(icp, ICP_DISCUSS_PAIRING) or "").strip(),
            "rate_user_hour": _int(executor_mod.icp_get(icp, ICP_RATE_USER_HOUR), DEFAULT_RATE_USER_HOUR),
            "rate_db_hour": _int(executor_mod.icp_get(icp, ICP_RATE_DB_HOUR), DEFAULT_RATE_DB_HOUR),
            "answer_in_channel": executor_mod._truthy(executor_mod.icp_get(icp, ICP_ANSWER_IN_CHANNEL, "False")),
        }

    @api.model
    def _bot(self, create=True):
        """The bot partner, created if missing (ensure_bot). ``create=False`` only
        looks it up: for the checks on every message posted, where a missing bot
        means nobody can be talking to it."""
        if create:
            return ensure_bot(self.env)
        return self.env.ref(BOT_XMLID, raise_if_not_found=False) or self.env["res.partner"].browse()

    @api.model
    def _may_ask(self, user, settings):
        """The admin's audience, on top of the channel's own rule (section 7 of
        the protocol): active, internal, not __system__, and in the STYD group
        when that restriction is on."""
        return self._ask_refusal(user, settings) is None

    @api.model
    def _ask_refusal(self, user, settings):
        """None when ``user`` may ask, else the bot's line: it names the setting that
        refuses, so the administrator knows what to change."""
        user = user.sudo()
        if not user.exists() or not user.active or user.share or user.id == SUPERUSER_ID:
            return "not_allowed"
        if settings["restrict_group"]:
            group = self.env.ref(executor_mod.MEMBER_GROUP_XMLID, raise_if_not_found=False)
            if not group or group not in executor_mod.user_groups(user):
                return "not_allowed_group"
        allowed = True
        if settings["audience"] == "group":
            allowed = bool(settings["group_id"]) and settings["group_id"] in executor_mod.user_groups(user).ids
        if settings["audience"] == "users":
            allowed = user.id in settings["user_ids"]
        return None if allowed else "not_allowed_audience"

    @api.model
    def _resolve_pairing(self, settings):
        """The pairing the assistant asks through: the workspace chosen in
        Settings, or the only one (one row per STYD workspace: an older pairing
        of the same workspace never makes it "several")."""
        if not settings["bridge_enabled"]:
            return None
        return self.env["styd.odoo.bridge.pairing"].sudo()._discuss_pairing(settings["pairing_ref"]) or None

    @api.model
    def _rate_limit_key(self, user, settings):
        """None, or the bot line to say: per user (burst and hourly) and per database."""
        now = fields.Datetime.now()
        hour = now - datetime.timedelta(hours=1)
        minute = now - datetime.timedelta(minutes=1)
        mine = [("user_id", "=", user.id), ("state", "in", COUNTED_STATES)]
        if self.search_count(mine + [("create_date", ">=", minute)]) >= BURST_USER_PER_MINUTE:
            return "rate_user"
        if self.search_count(mine + [("create_date", ">=", hour)]) >= settings["rate_user_hour"]:
            return "rate_user"
        if self.search_count([("state", "in", COUNTED_STATES), ("create_date", ">=", hour)]) >= settings["rate_db_hour"]:
            return "rate_db"
        return None

    # ------------------------------------------------------------------
    # a message for the bot (in the user's own request: nothing leaves Odoo)
    # ------------------------------------------------------------------
    @api.model
    def _receive(self, channel, message, user):
        bot = self._bot()
        lang = user.lang or "en_US"
        settings = self._settings()
        # The asker's own chat with the bot; anything else (a channel, a group, a
        # chat with a colleague) is read by others too.
        own_chat = channel.channel_type == "chat" and bot in member_partners(channel)

        base = {
            "question_id": proto.new_question_id(),
            "user_id": user.id,
            "channel_id": channel.id,
            "message_id": message.id,
            "lang": lang,
            "tz": user.tz or "UTC",
        }

        def reply(key, line=None):
            # Free lines say nothing private: posted where the user asked (as a reply
            # to the question when others read that conversation). One line for each
            # message, never silence; the bot never answers its own posts.
            row = self.create(dict(base, state="blocked", outcome_code=key, finished_at=fields.Datetime.now()))
            key = line or key
            if key == "not_connected":
                body = self._not_connected_line(user, lang, settings, row=row)
            elif key in SETTINGS_LINES and user.sudo().has_group("base.group_system"):
                # An Odoo administrator gets the setting to change and the button
                # to Settings; anyone else is told to ask them.
                body = text_mod.guide_line([SETTINGS_LINES[key]], lang, screen_url(self.env, SETTINGS_ACTION_XMLID),
                                           "open_settings")
            else:
                body = text_mod.bot_line(key, lang)
            self._post_bot(channel, body, parent=None if own_chat else message)

        if not settings["enabled"]:
            reply("disabled")
            return None
        refusal = self._ask_refusal(user, settings)
        if refusal:
            reply("not_allowed", line=refusal)
            return None
        text, truncated = text_mod.extract_question(message.body, bot.id, bot.name)
        if not text:
            reply("empty")
            return None
        pairing = self._resolve_pairing(settings)
        if not pairing:
            reply("not_connected")
            return None
        limited = self._rate_limit_key(user, settings)
        if limited:
            reply(limited)
            return None
        answer_channel, origin = channel, False
        if not own_chat and not settings["answer_in_channel"]:
            # Owner decision: a mention is answered in the asker's own chat with the bot.
            answer_channel, origin = self._user_chat(user), channel
        others = member_partners(answer_channel) - bot - user.partner_id
        question = self.create(dict(
            base,
            state="pending",
            channel_id=answer_channel.id,
            origin_channel_id=origin and origin.id,
            pairing_ref=pairing.pairing_id,
            text=text,
            truncated=truncated,
            shared=answer_channel.channel_type != "chat" or bool(others),
            conversation_kind=answer_channel.channel_type,
        ))
        self._trigger()
        return question

    @api.model
    def _not_connected_line(self, user, lang, settings=None, row=None):
        """The bot's line when Discuss cannot reach STYD, saying what is missing
        and the next step. An Odoo administrator gets the steps and a link to the
        screen; anyone else is told what to ask their administrator. Reads only
        this module's own settings and pairing states (no secret).

        ``row`` is the question this line replies to: setup steps already posted
        in full in its conversation less than GUIDE_PERIOD_S ago are replaced by
        one short line with the same button."""
        settings = settings or self._settings()
        Pairing = self.env["styd.odoo.bridge.pairing"].sudo()
        approved = Pairing.search(Pairing._approved_domain())
        is_admin = user.sudo().has_group("base.group_system")
        if approved:
            # Paired: what is left is local (the bridge switch, the workspace
            # choice) or on STYD's side.
            if is_admin and not settings["bridge_enabled"]:
                return text_mod.guide_line(["bridge_off"], lang, screen_url(self.env, SETUP_ACTION_XMLID),
                                           "open_setup_screen")
            # Several workspaces and none chosen: an administrator gets the
            # setting and the button to Settings.
            if is_admin and not Pairing._discuss_pairing(settings["pairing_ref"]):
                return text_mod.guide_line(["choose_workspace"], lang, screen_url(self.env, SETTINGS_ACTION_XMLID),
                                           "open_settings")
            return text_mod.bot_line("not_connected", lang)
        if not is_admin:
            return text_mod.guide_line(["ask_admin_setup"], lang)
        pairing_url = screen_url(self.env, PAIRING_ACTION_XMLID)
        if Pairing.search_count(Pairing._streamable_domain(states=("waiting_approval",))):
            guide, steps, tail = "approve_pairing", ("approve_step",), ()
        else:
            guide, steps = "setup_needed", ("setup_step_code", "setup_step_styd", "setup_step_approve")
            # The token sentence only when AI apps do work (token set, Bridge on): Discuss does not yet.
            token = settings["bridge_enabled"] and self.env["styd.odoo.bridge.service"].sudo()._token_is_configured()
            tail = ("token_connected",) if token else ()
        shown, covering = guide, [guide, guide + BRIDGE_OFF_GUIDE]
        if not settings["bridge_enabled"]:
            # No pairing code and no read while the Bridge is off: that comes first.
            steps = ("setup_step_bridge",) + steps
            shown, covering = guide + BRIDGE_OFF_GUIDE, [guide + BRIDGE_OFF_GUIDE]
        if row:
            # Steps posted while the Bridge was off still hold once it is on, not the reverse.
            if row._guide_recent(covering):
                return text_mod.guide_line(["setup_repeat"], lang, pairing_url, "open_pairing_screen")
            row.guide_shown = shown
        return text_mod.guide_line([guide], lang, pairing_url, "open_pairing_screen", steps=steps, tail=tail)

    def _guide_recent(self, guides):
        """Whether one of ``guides`` was posted in full to this user, in this
        conversation, less than GUIDE_PERIOD_S ago."""
        self.ensure_one()
        since = fields.Datetime.now() - datetime.timedelta(seconds=GUIDE_PERIOD_S)
        return bool(self.search_count([
            ("user_id", "=", self.user_id.id), ("channel_id", "=", self.channel_id.id),
            ("guide_shown", "in", guides), ("finished_at", ">=", since)]))

    @api.model
    def _trigger(self, at=None):
        cron = self.env.ref(CRON_XMLID, raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger(at=at)

    @api.model
    def _post_bot(self, channel, body, parent=None, attachment_ids=None):
        """Post ``body`` (Markup built by bridge_discuss_text or
        bridge_discuss_v2) as the bot, in ``channel`` only (as a reply to
        ``parent`` when given), with ``attachment_ids`` (attachments the module
        made on that channel). No partner is notified beyond the conversation."""
        bot = self._bot()
        values = {"parent_id": parent.id} if parent else {}
        if attachment_ids:
            values["attachment_ids"] = list(attachment_ids)
        return channel.sudo().with_context(**{BOT_POST_CTX: True}).message_post(
            body=body, author_id=bot.id, message_type="comment", subtype_xmlid="mail.mt_comment", **values)

    def _say(self, key):
        self.ensure_one()
        if key == "not_connected":
            body = self._not_connected_line(self.user_id, self.lang, row=self)
        else:
            body = text_mod.bot_line(key, self.lang)
        self._post_bot(self.channel_id, body)

    def _finish(self, state, code, say_key=None):
        self.ensure_one()
        self.write({"state": state, "outcome_code": code, "finished_at": fields.Datetime.now(),
                    "text": False, "next_try_at": False})
        if say_key:
            self._say(say_key)
        self._notify_origin()

    def _notify_origin(self):
        """Once the asker has their reply in the direct chat, one line where they asked."""
        self.ensure_one()
        if not self.origin_channel_id or self.origin_notified:
            return
        self.origin_notified = True
        message = self.message_id
        parent = message if message and message.model == "discuss.channel" \
            and message.res_id == self.origin_channel_id.id else None
        self._post_bot(self.origin_channel_id, text_mod.bot_line("answered_in_dm", self.lang), parent=parent)

    # ------------------------------------------------------------------
    # the job
    # ------------------------------------------------------------------
    @api.model
    def _cron_process(self):
        """Send what is pending, post what arrived, close what timed out. Each
        question is committed on its own (except under tests)."""
        commit = _auto_commit()
        self._process_sends(commit)
        self._process_answers(commit)
        self._process_timeouts(commit)

    @api.model
    def _process_sends(self, commit=False):
        now = fields.Datetime.now()
        rows = self.search([("state", "=", "pending"), "|", ("next_try_at", "=", False), ("next_try_at", "<=", now)],
                           limit=BATCH)
        settings = channel_mod.read_settings(self.env)
        for row in rows:
            try:
                row._send(settings)
            except Exception:
                _logger.exception("STYD discuss: sending a question failed")
                row._retry(None)
            if commit:
                self.env.cr.commit()

    def _ask_payload(self):
        self.ensure_one()
        return {
            "t": "event",
            "kind": "discuss.ask",
            "question_id": self.question_id,
            "member_uid": self.user_id.id,
            "conversation": {
                "key": "discuss.channel:%d" % self.channel_id.id,
                "kind": wire_kind(self.conversation_kind or "chat"),
                "shared": bool(self.shared),
                "asked_in": wire_kind((self.origin_channel_id or self.channel_id).channel_type),
            },
            "lang": self.lang or "en_US",
            "tz": self.tz or "UTC",
            "text": self.text or "",
            "truncated": bool(self.truncated),
            "asked_at": int(self.create_date.replace(tzinfo=datetime.timezone.utc).timestamp() * 1000),
            "attempt": self.attempts + 1,
        }

    def _send(self, settings):
        self.ensure_one()
        Pairing = self.env["styd.odoo.bridge.pairing"].sudo()
        pairing = Pairing.search([("pairing_id", "=", self.pairing_ref)] + Pairing._approved_domain(), limit=1)
        if not settings["enabled"] or not pairing:
            self._finish("failed", "not_connected", "not_connected")
            return
        try:
            hub = channel_mod.HubClient(settings["hub_url"], channel_mod.resolve_verify(settings["ca_bundle"]))
        except ValueError:
            self._finish("failed", "bad_settings", "not_connected")
            return
        secret = pairing.secret
        signer = channel_mod.SignedClient(hub, pairing.pairing_id, lambda: secret, pairing.clock_offset_ms)
        try:
            status, data = signer.post(channel_mod.PATH_EVENT, self._ask_payload(), timeout=channel_mod.POST_TIMEOUT)
        except requests.RequestException as exc:
            _logger.info("STYD discuss: the hub could not be reached (%s)", type(exc).__name__)
            status, data = None, None
        self._handle_ack(status, data or {})

    def _handle_ack(self, status, data):
        self.ensure_one()
        code = data.get("code") if isinstance(data.get("code"), str) else None
        if status == 200 and data.get("t") == "ack":
            if data.get("ignored"):
                # The hub does not know discuss.ask yet (older STYD).
                self._finish("failed", "hub_unsupported", "discuss_off")
            elif data.get("accepted") is True:
                self.write({"state": "sent", "sent_at": fields.Datetime.now(), "attempts": self.attempts + 1,
                            "next_try_at": False, "text": False})
                self._say("looking")
                self._trigger(fields.Datetime.now() + datetime.timedelta(seconds=ANSWER_TIMEOUT_S + 5))
            elif code == "busy":
                self._retry(data.get("retry_after_s"))
            else:
                self._finish("refused", code or "refused",
                             text_mod.REFUSAL_MESSAGE_KEYS.get(code or "", "unreachable"))
            return
        if status == 401 and code == "not_paired":
            self._finish("failed", "not_paired", "not_connected")
            return
        if status in (400, 413):
            self._finish("failed", code or "bad_message", "error")
            return
        self._retry(data.get("retry_after_s"))

    def _retry(self, retry_after_s=None):
        self.ensure_one()
        attempts = self.attempts + 1
        if attempts >= SEND_ATTEMPTS:
            self.write({"attempts": attempts})
            self._finish("failed", "unreachable", "unreachable")
            return
        delay = RETRY_DELAYS_S[min(attempts - 1, len(RETRY_DELAYS_S) - 1)]
        if isinstance(retry_after_s, (int, float)) and not isinstance(retry_after_s, bool) and retry_after_s > 0:
            delay = max(delay, min(float(retry_after_s), 600.0))
        at = fields.Datetime.now() + datetime.timedelta(seconds=delay)
        self.write({"attempts": attempts, "next_try_at": at})
        self._trigger(at)

    @api.model
    def _known_secrets(self):
        out = []
        for p in self.env["styd.odoo.bridge.pairing"].sudo().search([]):
            out += [s for s in (p.secret, p.pending_secret, p.previous_secret) if s]
        return out

    @api.model
    def _process_answers(self, commit=False):
        Inbox = self.env["styd.discuss.inbox"].sudo()
        secrets = None
        for item in Inbox.search([], order="id", limit=BATCH):
            question = self.search([("question_id", "=", item.question_ref)], limit=1)
            if question and question.state == "pending":
                continue  # its ack is not processed yet: next run
            if question and question.state == "sent" and question.user_id.id == item.member_uid:
                try:
                    answer = json.loads(item.payload or "{}")
                    if secrets is None:
                        secrets = self._known_secrets()
                    if answer.get("format") == v2_mod.FORMAT:
                        question._post_v2(answer, secrets)
                    else:
                        channel = question._answer_channel()
                        body = text_mod.render_answer(answer, question.lang, secrets,
                                                      join_origin=question._join_origin(answer, channel))
                        question._post_bot(channel, body)
                    question._finish("done", answer.get("status") or "answered")
                except Exception:
                    _logger.exception("STYD discuss: could not post an answer")
                    question._finish("failed", "post_failed", "error")
            item.unlink()
            if commit:
                self.env.cr.commit()

    # ------------------------------------------------------------------
    # discuss.v2: richer answers (docs/DISCUSS_CONTRACT.md section 12)
    # ------------------------------------------------------------------
    def _post_v2(self, answer, secrets):
        """Render a validated v2 answer and post it, with its CSV files, in the
        answer's conversation. Record links are checked against the asker's own
        rights; "Open in STYD" points at the module's own hub origin, and is shown
        only in the asker's own chat with the assistant. If the HTML cannot be
        built, the answer is posted as plain text."""
        self.ensure_one()
        channel = self._answer_channel()
        if answer.get("open_in_styd") and not self._v2_own_chat(channel):
            # The thread is the asker's: no button where others read the answer.
            answer = dict(answer, open_in_styd=None)
        # (0.13: a link may point to any model the bridge serves; the asker's own rights decide.)
        links = self._v2_readable(self.user_id, v2_mod.record_refs(answer, orm_servable_models(self.env)))
        origin, workspace = self._v2_styd_target()
        try:
            body, files = v2_mod.render(answer, self.lang, secrets, links, origin, workspace)
        except Exception:
            _logger.exception("STYD discuss: a v2 answer could not be rendered, posted as text")
            body, files = v2_mod._paragraphs(v2_mod.render_text(answer, answer.get("lang") or self.lang), secrets), []
        Attachment = self.env["ir.attachment"].sudo()
        attachment_ids = [Attachment.create({
            # Odoo 20: raw bytes for a Binary field are given as BinaryBytes (as the bot's image).
            "name": name, "raw": BinaryBytes(data), "mimetype": "text/csv",
            "res_model": channel._name, "res_id": channel.id,
        }).id for name, data in files[:v2_mod.ATTACHMENTS_MAX]]
        return self._post_bot(channel, body, attachment_ids=attachment_ids)

    def _v2_own_chat(self, channel):
        """Whether ``channel`` is the asker's own chat with the assistant: a
        direct chat whose members are the asker and the bot, nobody else."""
        self.ensure_one()
        bot = self._bot(create=False)
        if not bot or channel.channel_type != "chat":
            return False
        return set(member_partners(channel).ids) == {self.user_id.partner_id.id, bot.id}

    @api.model
    def _v2_readable(self, user, refs):
        """The (model, id) of ``refs`` that exist and that ``user`` may read
        (access rights and record rules, with the user's own companies, as the
        reads made for the answer). Anything that fails is not linked."""
        out = set()
        by_model = {}
        for model, rid in refs or ():
            by_model.setdefault(model, []).append(rid)
        user = user.sudo()
        if not user.exists() or not user.active or user.share:
            return out
        context = executor_mod.member_context(user)
        for model, ids in by_model.items():
            if model not in self.env or not v2_mod.link_model_allowed(model, orm_servable_models(self.env)):
                continue
            try:
                Model = self.env[model].with_user(user).with_context(**context)
                # (0.13.1: the records Odoo's own search gives the asker, not the access
                #  rights alone: an employee's public card is linked for every user.)
                with self.env.cr.savepoint():
                    records = odoo_searched(Model, ids)
                out.update((model, rid) for rid in records.ids)
            except (AccessError, UserError, ValueError):
                continue
        return out

    def _join_origin(self, answer, channel):
        """0.12.2: the hub's origin for the join button (module's own setting,
        as "Open in STYD"), only when the answer carries a join action and is
        posted in the asker's own chat with the assistant; else None."""
        self.ensure_one()
        if not answer.get("action") or not self._v2_own_chat(channel):
            return None
        return self._v2_styd_target()[0]

    def _v2_styd_target(self):
        """``(origin, workspace)`` for "Open in STYD": the hub's ``scheme://host``
        from this module's own setting (checked as the channel checks it), and the
        STYD workspace id the hub gave this question's pairing. None when unusable."""
        self.ensure_one()
        try:
            origin = channel_mod.check_hub_url(channel_mod.read_settings(self.env)["hub_url"])
        except ValueError:
            origin = None
        pairing = self.env["styd.odoo.bridge.pairing"].sudo().search([("pairing_id", "=", self.pairing_ref)], limit=1)
        return origin, (pairing.workspace_ref or None)

    def _answer_channel(self):
        """Where the answer is posted, decided now (members can change while STYD
        answers): the conversation, unless anyone in it is not an internal user
        (a portal user, a guest, a contact): then the asker's own chat with the
        bot, and one line where they asked."""
        self.ensure_one()
        channel = self.channel_id
        if not self._has_external_members(channel):
            return channel
        chat = self._user_chat(self.user_id)
        values = {"channel_id": chat.id}
        if not self.origin_channel_id:
            values["origin_channel_id"] = channel.id
        self.write(values)
        return chat

    @api.model
    def _has_external_members(self, channel):
        bot = self._bot()
        # (0.14: a colleague of the job simulation is a character of this database, not a reader.)
        colleagues = self.env["styd_training.colleague"].sudo().search([]).partner_id \
            if "styd_training.colleague" in self.env else bot
        for line in channel.sudo()[members_field(channel)]:
            if "guest_id" in line._fields and line.guest_id:
                return True
            partner = line.partner_id
            if not partner or partner == bot or partner in colleagues:
                continue
            users = partner.with_context(active_test=False).user_ids
            # OdooBot (__system__) joins channels created by the system: not a reader.
            if not users.filtered(lambda u: (u.active or u.id == SUPERUSER_ID) and not u.share):
                return True
        return False

    @api.model
    def _process_timeouts(self, commit=False):
        limit = fields.Datetime.now() - datetime.timedelta(seconds=ANSWER_TIMEOUT_S)
        for row in self.search([("state", "=", "sent"), ("sent_at", "<", limit)], limit=BATCH):
            row._finish("timeout", "timeout", "timeout")
            if commit:
                self.env.cr.commit()

    # ------------------------------------------------------------------
    # chats with the bot (no change to Discuss screens: the server opens them)
    # ------------------------------------------------------------------
    @api.model
    def _user_chat(self, user):
        """The user's direct chat with the bot, opened if needed. The welcome line
        is posted once per user ever, and only while the assistant is on."""
        chat = self._bot_chat(user)
        Welcome = self.env["styd.discuss.welcome"].sudo()
        if self._settings()["enabled"] and not Welcome.search_count([("user_id", "=", user.id)]):
            Welcome.create({"user_id": user.id})
            self._post_bot(chat, text_mod.bot_line("welcome", user.lang))
        return chat

    @api.model
    def _bot_chat(self, user):
        """The user's direct chat with the bot, opened if needed (no welcome line)."""
        bot = self._bot()
        Channel = self.env["discuss.channel"].sudo()
        chat = Channel.search([
            ("channel_type", "=", "chat"),
            (members_field(Channel) + ".partner_id", "=", user.partner_id.id),
            (members_field(Channel) + ".partner_id", "=", bot.id),
        ], limit=1)
        if not chat:
            chat = open_chat(Channel.with_user(user).sudo(), [bot.id])
        return chat

    @api.model
    def _open_chats(self, limit=OPEN_CHATS_MAX):
        """Open the chat with the bot, with its welcome line, for each user who
        may ask and was never welcomed (a user welcomed once is never welcomed
        again, even after leaving that chat). Returns how many were opened."""
        settings = self._settings()
        if not settings["enabled"] or not self._bot():
            return 0
        welcomed = self.env["styd.discuss.welcome"].sudo().search([]).user_id
        users = self.env["res.users"].sudo().search([("share", "=", False), ("id", "!=", SUPERUSER_ID)]) - welcomed
        opened = 0
        for user in users:
            if opened >= limit:
                _logger.info("STYD discuss: %s chats opened, the others open on the next save", opened)
                break
            if self._may_ask(user, settings):
                self._user_chat(user)
                opened += 1
        return opened

    @api.autovacuum
    def _gc_old_questions(self):
        limit = fields.Datetime.now() - datetime.timedelta(days=KEEP_DAYS)
        self.sudo().search([("create_date", "<", limit), ("state", "not in", OPEN_STATES)]).unlink()


class StydDiscussWelcome(models.Model):
    """Users the bot already welcomed: the welcome line is posted once per user ever."""

    _name = "styd.discuss.welcome"
    _description = "Speak To Your Database: users welcomed by the Discuss assistant"

    user_id = fields.Many2one("res.users", required=True, index=True, ondelete="cascade")

    _user_unique = models.Constraint("unique(user_id)", "A user is welcomed once.")


class StydDiscussInbox(models.Model):
    """Answers that arrived down the channel, waiting for the Discuss job.
    Written by the poll thread on its own cursor (insert only), so it never
    competes with the job for a question row."""

    _name = "styd.discuss.inbox"
    _description = "Speak To Your Database: Discuss answers waiting to be posted"
    _order = "id"

    question_ref = fields.Char(required=True, index=True)
    member_uid = fields.Integer(required=True)
    payload = fields.Text(help="The validated answer (JSON); removed once posted.")

    @api.model
    def _deliver(self, pairing_id, member_uid, args):
        """Check a verified ``discuss_answer`` against its question and store it.
        Returns "ok", or why it was not stored (contract section 4)."""
        code = "ok"
        try:
            fmt = args.get("format") if isinstance(args, dict) else None
            if fmt == v2_mod.FORMAT:
                answer = v2_mod.validate(args)
            elif fmt not in (None, "discuss.v1"):
                raise text_mod.AnswerError("bad_answer")  # a format this module does not know
            else:
                answer = text_mod.validate_answer(args)
        except (text_mod.AnswerError, v2_mod.V2Error):
            qid = args.get("question_id") if isinstance(args, dict) else None
            if not isinstance(qid, str) or not proto.QUESTION_ID_RE.match(qid):
                return "bad_answer"
            # Tell the asker something went wrong instead of leaving them waiting.
            answer = {"question_id": qid, "status": "error", "lang": None,
                      "error": {"code": "bad_answer", "message": None}}
            code = "bad_answer"
        Question = self.env["styd.discuss.question"].sudo()
        question = Question.search([("question_id", "=", answer["question_id"])], limit=1)
        if not question or question.pairing_ref != pairing_id:
            return "unknown_question"
        if question.user_id.id != member_uid:
            return "wrong_member"
        if question.state not in OPEN_STATES:
            return "late"
        if self.search_count([("question_ref", "=", question.question_id)]):
            return "duplicate"
        Pairing = self.env["styd.odoo.bridge.pairing"].sudo()
        if not Pairing.search_count([("pairing_id", "=", pairing_id)] + Pairing._approved_domain()):
            return "pairing_not_approved"
        self.create({"question_ref": question.question_id, "member_uid": member_uid,
                     "payload": json.dumps(answer)})
        Question._trigger()
        return code

    @api.autovacuum
    def _gc_old_inbox(self):
        limit = fields.Datetime.now() - datetime.timedelta(days=1)
        self.sudo().search([("create_date", "<", limit)]).unlink()


class DiscussChannel(models.Model):
    _inherit = "discuss.channel"

    def _get_allowed_message_partner_ids(self, partner_ids):
        """Odoo 19+ (only called there): mentioned partners who cannot read the
        channel are dropped. The bot has no user, so its mention, which is how a
        question is asked in a channel, would be dropped too: keep the bot only."""
        allowed = super()._get_allowed_message_partner_ids(partner_ids)
        bot = self.env["styd.discuss.question"].sudo()._bot(create=False)
        if bot and bot.id in (partner_ids or []) and bot.id not in allowed:
            allowed = list(allowed) + [bot.id]
        return allowed

    def message_post(self, **kwargs):
        """Only the module posts as the bot: a post naming the bot as its author is
        refused unless the module made it (its flag, with sudo)."""
        author_id = kwargs.get("author_id")
        author_id = getattr(author_id, "id", author_id)
        if author_id:
            bot = self.env["styd.discuss.question"].sudo()._bot(create=False)
            if bot and author_id == bot.id and not (self.env.su and self.env.context.get(BOT_POST_CTX)):
                raise AccessError("Only Speak To Your Database posts as its assistant.")
        return super().message_post(**kwargs)

    def _message_post_after_hook(self, message, *args, **kwargs):
        # Odoo 15 to 19 pass the message's values; 20 passes the message only.
        res = super()._message_post_after_hook(message, *args, **kwargs)
        msg_vals = args[0] if args else kwargs.get("msg_vals")
        if msg_vals is None:
            msg_vals = {"message_type": message.message_type, "author_id": message.author_id.id,
                        "partner_ids": message.partner_ids.ids}
        try:
            with self.env.cr.savepoint():
                self._styd_discuss_take(message, msg_vals)
        except Exception:
            # The user's own message is never lost because of the assistant.
            _logger.exception("STYD discuss: could not take a question")
            self._styd_discuss_failed(message, msg_vals)
        return res

    def _styd_discuss_asker(self, msg_vals):
        """The user whose message is for the assistant: a comment by an internal
        user, in a direct chat with the bot or mentioning it. None for anything
        else: the bot's own posts, other bots, notifications, emails, chatter on
        records."""
        if len(self) != 1 or msg_vals.get("message_type") != "comment":
            return None
        bot = self.env["styd.discuss.question"].sudo()._bot(create=False)
        author_id = msg_vals.get("author_id")
        if not bot or not author_id or author_id == bot.id:
            return None
        user = self.env.user
        if not user or user._is_public() or user.id == SUPERUSER_ID or user.partner_id.id != author_id:
            return None
        direct = self.channel_type == "chat" and bot in member_partners(self)
        mentioned = bot.id in set(msg_vals.get("partner_ids") or ())
        return user if direct or mentioned else None

    def _styd_discuss_take(self, message, msg_vals):
        """A message for the assistant becomes a question, or gets a free line."""
        user = self._styd_discuss_asker(msg_vals)
        if user:
            self.env["styd.discuss.question"].sudo()._receive(self, message, user)

    def _styd_discuss_failed(self, message, msg_vals):
        """Taking the message failed: not silence either, one line saying so."""
        try:
            with self.env.cr.savepoint():
                user = self._styd_discuss_asker(msg_vals)
                if user:
                    Question = self.env["styd.discuss.question"].sudo()
                    own_chat = self.channel_type == "chat" and Question._bot() in member_partners(self)
                    Question._post_bot(self, text_mod.bot_line("error", user.lang),
                                       parent=None if own_chat else message)
        except Exception:
            _logger.exception("STYD discuss: could not say that taking a question failed")
