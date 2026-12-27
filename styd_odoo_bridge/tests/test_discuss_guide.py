"""Discuss without the outbound connection: the bot says what is missing and the
next step (administrator or not), Settings warns next to the Discuss switch, and
Connection Setup shows the outbound connection first."""

import datetime
from unittest.mock import patch

from markupsafe import escape

from odoo import Command
from odoo.tests import tagged

from odoo.addons.styd_odoo_bridge.models import bridge_discuss as discuss
from odoo.addons.styd_odoo_bridge.models import bridge_discuss_text as text_mod

from .channel_common import GROUPS
from .test_discuss import DiscussCase


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestDiscussGuide(DiscussCase):
    def setUp(self):
        super().setUp()
        Users = self.env["res.users"].with_context(no_reset_password=True)
        groups = [self.env.ref("base.group_user").id, self.env.ref("base.group_system").id]
        self.boss = Users.create({"name": "STYD admin asker", "login": "styd_admin_asker", "lang": "fr_FR",
                                  GROUPS: [Command.set(groups)]})
        self.assertTrue(self.boss.has_group("base.group_system"))
        self.row.sudo()._revoke("admin")  # no approved pairing: Discuss is not connected
        self.icp.set_param("styd_odoo_bridge.token_hash", False)
        self.icp.set_param("styd_odoo_bridge.token", False)
        self.pairing_action = self.env.ref(discuss.PAIRING_ACTION_XMLID)

    def last_bot_line(self, user):
        chat = self.dm(user)
        self.ask(user, chat, "Ventes du mois ?")
        q = self.Question.search([("channel_id", "=", chat.id)], order="id desc", limit=1)
        self.assertEqual((q.state, q.outcome_code), ("blocked", "not_connected"))
        self.assertFalse(self.Question.search([("channel_id", "=", chat.id), ("state", "!=", "blocked")]),
                         "nothing is sent to STYD")
        return self.bot_bodies(chat)[-1], self.bot_texts(chat)[-1]

    def link(self, xmlid):
        url = discuss.screen_url(self.env, xmlid)
        self.assertIn(str(self.env.ref(xmlid).id), url)
        return 'href="%s"' % escape(url)

    def lines(self, body):
        """The message as the user reads it: one entry per paragraph or list item."""
        from lxml import html as lhtml
        root = lhtml.fragment_fromstring(str(body), create_parent="div")
        return [" ".join(el.text_content().split()) for el in root.iter("p", "li")]

    def assert_action_link(self, body, xmlid, label_key, lang="fr_FR"):
        """The link is the only one, styled as an Odoo button, alone on its line,
        right after the headline and before the steps."""
        from lxml import html as lhtml
        self.assertIn(self.link(xmlid), str(body))
        root = lhtml.fragment_fromstring(str(body), create_parent="div")
        links = root.findall(".//a")
        self.assertEqual(len(links), 1)
        a = links[0]
        self.assertEqual(a.get("class"), "btn btn-primary", "a button, not a text link")
        label = "%s %s" % (text_mod.ARROW, text_mod.say(label_key, lang))
        self.assertEqual(" ".join(a.text_content().split()), label)
        self.assertEqual(a.getparent().tag, "p")
        self.assertEqual(" ".join(a.getparent().text_content().split()), label, "the link has its own line")
        self.assertEqual(self.lines(body).index(label), 1, "the link comes right after the headline")
        if "<ol>" in str(body):
            self.assertLess(str(body).index("<a "), str(body).index("<ol>"), "link first, then the steps")

    def assert_pairing_link(self, body, lang="fr_FR"):
        self.assert_action_link(body, discuss.PAIRING_ACTION_XMLID, "open_pairing_screen", lang)

    def says(self, *keys, lang="fr_FR", **values):
        return [text_mod.say(key, lang, **values) for key in keys]

    def link_line(self, key, lang="fr_FR"):
        return "%s %s" % (text_mod.ARROW, text_mod.say(key, lang))

    SETUP_STEPS = ("setup_step_code", "setup_step_styd", "setup_step_approve")

    # -- the three reply cases -------------------------------------------------------------
    def test_g01_admin_without_pairing_gets_the_link_then_numbered_steps(self):
        body, text = self.last_bot_line(self.boss)
        self.assertEqual(self.lines(body), self.says("setup_needed") + [self.link_line("open_pairing_screen")]
                         + self.says(*self.SETUP_STEPS))
        self.assertIn("<ol>", body, "numbered steps")
        self.assertNotIn(text_mod.say("token_connected", "fr_FR"), text, "no token configured")
        self.assertNotIn(text_mod.say("not_connected", "fr_FR"), text, "no more 'ask your administrator'")
        self.assert_pairing_link(body)
        en = self.Question._not_connected_line(self.boss, "en_US")
        self.assertEqual(self.lines(en), [
            "Discuss isn't set up yet (it takes 2 minutes):",
            "→ Open the pairing screen",
            "Click Show pairing code.",
            "In Speak To Your Database: Settings > Connections > Switch to the outbound connection "
            "(or Connect with a code), and type the code.",
            "Approved: automatically if it's you (same email), otherwise click Approve.",
        ])
        self.assert_pairing_link(en, "en_US")

    def test_g02_admin_with_a_token_is_told_ai_apps_already_work_last(self):
        self.icp.set_param("styd_odoo_bridge.token_hash", "0" * 64)
        self.assertTrue(self.env["styd.odoo.bridge.service"]._token_is_configured())
        body, text = self.last_bot_line(self.boss)
        self.assertEqual(self.lines(body), self.says("setup_needed") + [self.link_line("open_pairing_screen")]
                         + self.says(*self.SETUP_STEPS) + self.says("token_connected"))
        self.assert_pairing_link(body)
        self.assertEqual(self.lines(self.Question._not_connected_line(self.boss, "en_US"))[-1],
                         "AI apps already work (this Odoo is connected by token).")

    def test_g03_admin_with_a_pairing_waiting_is_told_to_approve_it(self):
        self.make_pairing(state="waiting_approval")
        body, text = self.last_bot_line(self.boss)
        self.assertEqual(self.lines(body), self.says("approve_pairing") + [self.link_line("open_pairing_screen")]
                         + self.says("approve_step"))
        self.assertNotIn(text_mod.say("setup_needed", "fr_FR"), text)
        self.assert_pairing_link(body)

    def test_g04_not_an_admin_is_told_whom_to_ask_in_one_line(self):
        self.icp.set_param("styd_odoo_bridge.token_hash", "0" * 64)
        self.make_pairing(state="waiting_approval")
        body, text = self.last_bot_line(self.asker)
        self.assertEqual(self.lines(body), self.says("ask_admin_setup"))
        self.assertIn("Speak To Your Database > Connection Setup", text)
        self.assertEqual(text_mod.say("ask_admin_setup", "en"),
                         "Discuss isn't set up yet. Ask your Odoo administrator to connect it in "
                         "Speak To Your Database > Connection Setup.")
        self.assertNotIn("<a ", body, "no link to a screen they cannot open")

    # -- other states ----------------------------------------------------------------------
    def plain(self, markup):
        from lxml import html as lhtml
        return lhtml.fragment_fromstring(str(markup), create_parent="div").text_content()

    def test_g05_paired_but_bridge_off_or_several_workspaces(self):
        self.make_pairing()
        self.icp.set_param("styd_odoo_bridge.enabled", "False")
        line = self.Question._not_connected_line(self.boss, "fr_FR")
        self.assertEqual(self.lines(line), self.says("bridge_off") + [self.link_line("open_setup_screen")])
        self.assert_action_link(line, discuss.SETUP_ACTION_XMLID, "open_setup_screen")
        self.icp.set_param("styd_odoo_bridge.enabled", "True")
        other = self.make_pairing(label="Other")
        line = self.Question._not_connected_line(self.boss, "fr_FR")
        # 0.11.2: the setting to change comes with the button to Settings.
        self.assertEqual(self.lines(line), self.says("choose_workspace") + [self.link_line("open_settings")])
        self.assert_action_link(line, discuss.SETTINGS_ACTION_XMLID, "open_settings")
        # Paired, a workspace chosen, nothing missing in Odoo (STYD said "not paired"): the plain line.
        self.icp.set_param(discuss.ICP_DISCUSS_PAIRING, other.pairing_id)
        for user in (self.boss, self.asker):
            line = self.Question._not_connected_line(user, "fr_FR")
            self.assertEqual(self.plain(line), text_mod.say("not_connected", "fr_FR"))

    def test_g06_the_job_says_the_same_when_the_pairing_goes_away(self):
        row = self.make_pairing()
        chat = self.dm(self.boss)
        self.ask(self.boss, chat, "Ventes ?")
        q = self.Question.search([("channel_id", "=", chat.id), ("state", "=", "pending")])
        self.assertEqual(len(q), 1)
        row._revoke("admin")
        self.run_job()
        self.assertEqual((q.state, q.outcome_code), ("failed", "not_connected"))
        body = self.bot_bodies(chat)[-1]
        self.assertEqual(self.lines(body)[0], text_mod.say("setup_needed", "fr_FR"))
        self.assert_pairing_link(body)
        self.assertFalse(self.hub.discuss_asks)

    def test_g07_texts_and_link_rules(self):
        import string
        keys = ("setup_needed", "setup_repeat", "setup_step_bridge", "setup_step_code", "setup_step_styd",
                "setup_step_approve", "token_connected",
                "approve_pairing", "approve_step", "ask_admin_setup", "bridge_off", "choose_workspace",
                "open_pairing_screen", "open_setup_screen", "pairing_waiting", "pairing_check", "pairing_decide",
                "open_settings", "disabled_admin", "not_allowed_admin")
        fields_of = lambda t: {f for _, f, _, _ in string.Formatter().parse(t) if f}
        for key in keys:
            texts = text_mod.MESSAGES[key]
            self.assertEqual(set(texts), set(text_mod.LANGS), key)
            for lang, t in texts.items():
                self.assertEqual(fields_of(t), fields_of(texts["en"]), (key, lang))
        # The screen and button names the steps point to stay in English in every language.
        for key, names in (("setup_step_code", ["Show pairing code"]), ("setup_step_approve", ["Approve"]),
                           ("setup_step_bridge", ["Turn on the Bridge"]),
                           ("setup_step_styd", ["Settings > Connections > Switch to the outbound connection",
                                                "Connect with a code"]),
                           ("page_step_styd", ["Settings > Connections > Add a connection > Connect Odoo > "
                                               "Connect with a code"]),
                           ("approve_step", ["Approve", "Refuse"]), ("pairing_decide", ["Approve", "Refuse"])):
            for lang, t in text_mod.MESSAGES[key].items():
                for name in names:
                    self.assertIn(name, t, (key, lang))
        self.assertNotIn("setup_outbound", text_mod.MESSAGES)
        for bad in ("https://evil.example/x", "//evil.example", "javascript:alert(1)"):
            with self.assertRaises(ValueError):
                text_mod.guide_line(["setup_needed"], "en", bad, "open_pairing_screen")
        html = str(text_mod.guide_line(["setup_needed"], "en", '/web#action=1&x="><b>', "open_pairing_screen"))
        self.assertNotIn("<b>", html, "the link is escaped")

    def test_g10_a_waiting_pairing_tells_every_admin_with_the_link_first(self):
        row = self.make_pairing(state="waiting_approval", label="Acme <b>https://evil.example</b>")
        row.sudo().write({"workspace_ref": "ws_123", "claimant_email_domain": "acme.example"})
        sent = self.env["styd.odoo.bridge.channel.wizard"]._notify_waiting(row)
        self.assertGreaterEqual(sent, 1)
        body = self.bot_bodies(self.Question._bot_chat(self.boss))[-1]
        lines = self.lines(body)
        self.assertEqual(len(lines), 4, lines)
        self.assertIn("Acme", lines[0])
        self.assertNotIn("<b>", body, "the workspace name is data")
        self.assertNotIn("https://evil.example", body, "an address in a value is never a link")
        self.assertEqual(lines[1:], [self.link_line("open_pairing_screen")] + self.says(
            "pairing_check", "pairing_decide", ref="ws_123", domain="acme.example"))
        self.assert_pairing_link(body)
        en = text_mod.pairing_waiting_line("en", "Acme", "ws_123", "acme.example",
                                           discuss.screen_url(self.env, discuss.PAIRING_ACTION_XMLID))
        self.assertEqual(self.lines(en), [
            "A Speak To Your Database workspace asks to connect to this Odoo: Acme.",
            "→ Open the pairing screen",
            "Check it: workspace id ws_123, code typed by someone at acme.example.",
            "Click Approve, or Refuse if you did not start this pairing. Nothing is read before you approve.",
        ])

    # -- every message gets a reply --------------------------------------------------------
    def say_to_bot(self, chat, user, text, mention=False):
        """One message from ``user``; the bot's reply to it (exactly one)."""
        before = len(self.bot_bodies(chat))
        self.ask(user, chat, text, mention=mention)
        bodies = self.bot_bodies(chat)
        self.assertEqual(len(bodies), before + 1, "one reply to %r" % text)
        return bodies[-1]

    def later(self, seconds):
        """As if the bot's earlier replies were ``seconds`` older."""
        for row in self.Question.search([("finished_at", "!=", False)]):
            row.finished_at = row.finished_at - datetime.timedelta(seconds=seconds)

    def assert_steps(self, body, guide="setup_needed"):
        self.assertEqual(self.lines(body)[0], text_mod.say(guide, "fr_FR"))
        self.assertIn("<ol>", body)
        self.assert_pairing_link(body)

    def assert_short(self, body):
        self.assertEqual(self.lines(body), self.says("setup_repeat") + [self.link_line("open_pairing_screen")])
        self.assert_pairing_link(body)

    def test_g11_several_messages_each_get_a_reply_and_the_steps_come_once_per_period(self):
        self.assertEqual(text_mod.say("setup_repeat", "en"),
                         "Not connected yet: follow the steps above, or open the pairing screen.")
        chat = self.dm(self.boss)
        self.assert_steps(self.say_to_bot(chat, self.boss, "Ventes du mois ?"))
        for text in ("hi", "hi", "Ventes ?", "?"):
            self.assert_short(self.say_to_bot(chat, self.boss, text))
        self.later(discuss.GUIDE_PERIOD_S - 60)
        self.assert_short(self.say_to_bot(chat, self.boss, "hi"))
        # The period counts from the last full steps, not from the last short line.
        self.later(61)
        self.assert_steps(self.say_to_bot(chat, self.boss, "hi"))
        self.assert_short(self.say_to_bot(chat, self.boss, "hi"))
        # Other steps (a pairing now waits for approval) are not "the steps above".
        self.make_pairing(state="waiting_approval")
        self.assert_steps(self.say_to_bot(chat, self.boss, "hi"), "approve_pairing")
        self.assert_short(self.say_to_bot(chat, self.boss, "hi"))
        rows = self.Question.search([("channel_id", "=", chat.id)])
        self.assertEqual(len(rows), len(self.bot_bodies(chat)))
        self.assertEqual(rows.filtered("guide_shown").mapped("guide_shown").count("setup_needed"), 2)
        self.assertFalse(rows.filtered(lambda r: r.state != "blocked"), "nothing is sent to STYD")

    def test_g12_steps_above_means_in_the_same_conversation(self):
        chat = self.dm(self.boss)
        self.assert_steps(self.say_to_bot(chat, self.boss, "hi"))
        room = self.env["mail.channel"].sudo().create({"name": "STYD guide room", "channel_type": "channel"})
        self.join(room, self.boss.partner_id)
        self.assert_steps(self.say_to_bot(room, self.boss, "hi", mention=True))
        self.assert_short(self.say_to_bot(room, self.boss, "hi", mention=True))
        self.assert_short(self.say_to_bot(chat, self.boss, "hi"))

    def test_g13_not_an_admin_gets_the_one_line_every_time(self):
        chat = self.dm(self.asker)
        for text in ("Ventes ?", "hi", "hi"):
            self.assertEqual(self.lines(self.say_to_bot(chat, self.asker, text)), self.says("ask_admin_setup"))

    def test_g14_the_job_does_not_repeat_the_steps_either(self):
        chat = self.dm(self.boss)
        self.assert_steps(self.say_to_bot(chat, self.boss, "hi"))
        row = self.make_pairing()
        self.ask(self.boss, chat, "Ventes ?")
        row._revoke("admin")
        before = len(self.bot_bodies(chat))
        self.run_job()
        self.assertEqual(len(self.bot_bodies(chat)), before + 1)
        self.assert_short(self.bot_bodies(chat)[-1])

    def test_g15_a_message_the_assistant_fails_on_still_gets_a_line(self):
        chat = self.dm(self.boss)
        Question = type(self.env["styd.discuss.question"])
        with patch.object(Question, "_receive", side_effect=ValueError("boom")), \
                self.assertLogs(discuss._logger, "ERROR"):
            message = self.ask(self.boss, chat, "Ventes ?")
        self.assertTrue(message.exists(), "the user's message is kept")
        self.assertEqual(self.bot_texts(chat), [text_mod.say("error", "fr_FR")])

    # -- the Bridge switched off (as after installing) --------------------------------------
    def full_steps(self, headline, *steps, **kwargs):
        return self.says(headline) + [self.link_line("open_pairing_screen")] + self.says(*steps) \
            + self.says(*kwargs.get("tail", ()))

    def test_g16_with_the_bridge_off_the_steps_start_by_switching_it_on(self):
        self.assertEqual(text_mod.say("setup_step_bridge", "en"),
                         "The Bridge is off: on the pairing screen, click Turn on the Bridge.")
        self.icp.set_param("styd_odoo_bridge.token_hash", "0" * 64)
        self.icp.set_param("styd_odoo_bridge.enabled", False)  # as on a fresh install
        chat = self.dm(self.boss)
        body = self.say_to_bot(chat, self.boss, "hi")
        # No "AI apps already work": token requests are refused while the Bridge is off.
        self.assertEqual(self.lines(body),
                         self.full_steps("setup_needed", "setup_step_bridge", *self.SETUP_STEPS))
        self.assert_pairing_link(body)
        self.assert_short(self.say_to_bot(chat, self.boss, "hi"))
        # Switched on: the steps above still hold what is left to do.
        self.icp.set_param("styd_odoo_bridge.enabled", "True")
        self.assert_short(self.say_to_bot(chat, self.boss, "hi"))
        self.later(discuss.GUIDE_PERIOD_S + 1)
        body = self.say_to_bot(chat, self.boss, "hi")
        self.assertEqual(self.lines(body),
                         self.full_steps("setup_needed", *self.SETUP_STEPS, tail=("token_connected",)))
        # Switched off again: that step is not among the ones above, so in full at once.
        self.icp.set_param("styd_odoo_bridge.enabled", "False")
        body = self.say_to_bot(chat, self.boss, "hi")
        self.assertEqual(self.lines(body),
                         self.full_steps("setup_needed", "setup_step_bridge", *self.SETUP_STEPS))
        self.assert_short(self.say_to_bot(chat, self.boss, "hi"))

    def test_g17_a_pairing_waiting_with_the_bridge_off(self):
        self.make_pairing(state="waiting_approval")
        self.icp.set_param("styd_odoo_bridge.enabled", "False")
        chat = self.dm(self.boss)
        body = self.say_to_bot(chat, self.boss, "hi")
        self.assertEqual(self.lines(body),
                         self.full_steps("approve_pairing", "setup_step_bridge", "approve_step"))
        self.assert_pairing_link(body)
        self.assert_short(self.say_to_bot(chat, self.boss, "hi"))
        # Not an administrator: still the one line, no screen of their own to open.
        other = self.dm(self.asker)
        self.assertEqual(self.lines(self.say_to_bot(other, self.asker, "hi")), self.says("ask_admin_setup"))

    # -- the settings warning --------------------------------------------------------------
    def test_g08_settings_warn_next_to_the_discuss_switch(self):
        Settings = self.env["res.config.settings"].with_user(self.boss)
        self.assertTrue(Settings.default_get(["styd_discuss_pairing_missing"])["styd_discuss_pairing_missing"])
        self.assertTrue(Settings.create({}).styd_discuss_pairing_missing)
        self.make_pairing(state="waiting_approval")
        self.assertTrue(Settings.create({}).styd_discuss_pairing_missing, "waiting for approval is not paired yet")
        self.make_pairing()
        self.assertFalse(Settings.default_get(["styd_discuss_pairing_missing"])["styd_discuss_pairing_missing"])
        self.assertFalse(Settings.create({}).styd_discuss_pairing_missing)
        arch = self.env.ref("styd_odoo_bridge.res_config_settings_view_form_styd_bridge").arch_db
        warning = arch[arch.index('id="styd_discuss_needs_outbound"') - 300:]
        self.assertIn("Discuss needs the outbound connection", warning[:1200])
        self.assertIn("styd_discuss_pairing_missing", warning[:600])
        self.assertIn("%d" % self.pairing_action.id, warning[:1200], "the button opens the pairing screen")
        self.assertLess(arch.index('name="styd_discuss_enabled"'), arch.index('id="styd_discuss_needs_outbound"'))

    def test_g09_connection_setup_shows_the_outbound_connection_first(self):
        arch = self.env.ref("styd_odoo_bridge.view_styd_bridge_setup_wizard_form").arch_db
        outbound, token = arch.index('id="styd_setup_outbound"'), arch.index('id="styd_setup_token"')
        self.assertLess(outbound, token)
        self.assertIn("Advanced (token)", arch)
        for button in ("action_generate_token", "action_rotate_token", "action_revoke_token"):
            self.assertGreater(arch.index('name="%s"' % button), token, button)
        # 15/16: an object button (the root menu loads with this view, before the pairing screen's action).
        self.assertIn('name="action_open_outbound"', arch[outbound:token])
        action = self.env["styd.odoo.bridge.setup.wizard"].with_user(self.boss).create({}).action_open_outbound()
        self.assertEqual(action["id"], self.pairing_action.id)
