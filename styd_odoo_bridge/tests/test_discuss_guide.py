"""Discuss without the outbound connection: the bot says what is missing and the
next step (administrator or not), Settings warns next to the Discuss switch, and
Connection Setup shows the outbound connection first."""

from markupsafe import escape

from odoo import Command
from odoo.tests import tagged

from odoo.addons.styd_odoo_bridge.models import bridge_discuss as discuss
from odoo.addons.styd_odoo_bridge.models import bridge_discuss_text as text_mod

from .channel_common import GROUPS
from .test_discuss import DiscussCase


@tagged("post_install", "-at_install")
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

    def assert_pairing_link(self, body):
        self.assertIn(self.link(discuss.PAIRING_ACTION_XMLID), body)
        self.assertIn(text_mod.say("open_pairing_screen", "fr_FR"), body)

    # -- the three reply cases -------------------------------------------------------------
    def test_g01_admin_without_pairing_gets_the_steps_and_the_link(self):
        body, text = self.last_bot_line(self.boss)
        self.assertIn(text_mod.say("setup_outbound", "fr_FR"), text)
        self.assertNotIn(text_mod.say("token_connected", "fr_FR"), text, "no token configured")
        self.assertNotIn(text_mod.say("not_connected", "fr_FR"), text, "no more 'ask your administrator'")
        self.assert_pairing_link(body)
        self.assertEqual(text_mod.say("setup_outbound", "en"),
                         "Discuss needs the outbound connection (no port to open). Open Speak To Your Database > "
                         "Connection Setup > Connect without opening a port, click Show pairing code, enter the code "
                         "in Speak To Your Database (Settings > Connections > Connect without opening a port), then "
                         "approve it here.")

    def test_g02_admin_with_a_token_is_told_the_token_works_first(self):
        self.icp.set_param("styd_odoo_bridge.token_hash", "0" * 64)
        self.assertTrue(self.env["styd.odoo.bridge.service"]._token_is_configured())
        body, text = self.last_bot_line(self.boss)
        token, steps = text_mod.say("token_connected", "fr_FR"), text_mod.say("setup_outbound", "fr_FR")
        self.assertIn(token, text)
        self.assertIn(steps, text)
        self.assertLess(text.index(token), text.index(steps), "the token state comes first")
        self.assert_pairing_link(body)

    def test_g03_admin_with_a_pairing_waiting_is_told_to_approve_it(self):
        self.make_pairing(state="waiting_approval")
        body, text = self.last_bot_line(self.boss)
        self.assertIn(text_mod.say("approve_pairing", "fr_FR"), text)
        self.assertNotIn(text_mod.say("setup_outbound", "fr_FR"), text)
        self.assert_pairing_link(body)

    def test_g04_not_an_admin_is_told_whom_to_ask(self):
        self.icp.set_param("styd_odoo_bridge.token_hash", "0" * 64)
        self.make_pairing(state="waiting_approval")
        body, text = self.last_bot_line(self.asker)
        self.assertIn(text_mod.say("ask_admin_setup", "fr_FR"), text)
        self.assertIn("Speak To Your Database > Connection Setup", text)
        for other in ("setup_outbound", "token_connected", "approve_pairing"):
            self.assertNotIn(text_mod.say(other, "fr_FR"), text, other)
        self.assertNotIn("<a ", body, "no link to a screen they cannot open")

    # -- other states ----------------------------------------------------------------------
    def plain(self, markup):
        from lxml import html as lhtml
        return lhtml.fragment_fromstring(str(markup), create_parent="div").text_content()

    def test_g05_paired_but_bridge_off_or_several_workspaces(self):
        self.make_pairing()
        self.icp.set_param("styd_odoo_bridge.enabled", "False")
        line = self.Question._not_connected_line(self.boss, "fr_FR")
        self.assertIn(text_mod.say("bridge_off", "fr_FR"), self.plain(line))
        self.assertIn(self.link(discuss.SETUP_ACTION_XMLID), str(line))
        self.icp.set_param("styd_odoo_bridge.enabled", "True")
        other = self.make_pairing(label="Other")
        line = self.Question._not_connected_line(self.boss, "fr_FR")
        self.assertIn(text_mod.say("choose_workspace", "fr_FR"), self.plain(line))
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
        self.assertIn(text_mod.say("setup_outbound", "fr_FR"), self.bot_texts(chat)[-1])
        self.assertFalse(self.hub.discuss_asks)

    def test_g07_texts_and_link_rules(self):
        for key in ("setup_outbound", "token_connected", "approve_pairing", "ask_admin_setup", "bridge_off",
                    "choose_workspace", "open_pairing_screen", "open_setup_screen"):
            self.assertEqual(set(text_mod.MESSAGES[key]), set(text_mod.LANGS), key)
        for bad in ("https://evil.example/x", "//evil.example", "javascript:alert(1)"):
            with self.assertRaises(ValueError):
                text_mod.guide_line(["setup_outbound"], "en", bad, "open_pairing_screen")
        html = str(text_mod.guide_line(["setup_outbound"], "en", '/web#action=1&x="><b>', "open_pairing_screen"))
        self.assertNotIn("<b>", html, "the link is escaped")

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
