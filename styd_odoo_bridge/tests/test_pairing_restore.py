"""0.11.2: a STYD connection archived and brought back with a new code.

* A pairing approved for a STYD workspace removes every older pairing row of the
  SAME workspace (the old one STYD no longer knows); rows of other workspaces
  stay. The upgrade to 0.11.2 cleans existing duplicates the same way.
* A pairing STYD does not know is never shown as "Connected".
* "Workspace answering in Discuss" lists each workspace once, is set by itself
  when one workspace is paired, and "several workspaces" is said only when there
  truly are several.
* Every Discuss line that asks an administrator to change a setting carries the
  button to Settings > Speak To Your Database; anyone else is told to ask them.
* The approval box and the access log say why a pairing was not approved
  automatically (STYD sent no verified email, another email, ...).
* The pairing screen keeps asking while a code waits and reloads with the
  Approve / Refuse box once the code is typed.
"""

import glob
import importlib.util
import os

from markupsafe import escape

from odoo import Command
from odoo.tests import tagged

from odoo.addons.styd_odoo_bridge.models import bridge_channel_pair as pair
from odoo.addons.styd_odoo_bridge.models import bridge_discuss as discuss
from odoo.addons.styd_odoo_bridge.models import bridge_discuss_text as text_mod

from .channel_common import GROUPS
from .test_discuss import DiscussCase
from .test_hardening import HardeningCase
from . import test_pairing_ux as ux

ADMIN_EMAIL = ux.ADMIN_EMAIL

WS = "ws_42"
NAME = "Acme Production"


def load_upgrade_step():
    """The 0.11.2 end- migration script of this tree, loaded by path."""
    here = os.path.dirname(os.path.abspath(__file__))
    paths = glob.glob(os.path.join(here, os.pardir, "migrations", "*.0.11.2", "end-migrate.py"))
    assert len(paths) == 1, paths
    spec = importlib.util.spec_from_file_location("styd_bridge_upgrade_0112", paths[0])
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestPairingRestore(HardeningCase):
    """With the pairing screen tests' helpers (their tests run in their own class)."""

    def setUp(self):
        super().setUp()
        self.Pairing.search([]).unlink()
        self.admin.sudo().write({"email": ADMIN_EMAIL})
        self.bot = discuss.ensure_bot(self.env)

    pair_with = ux.TestPairingUx.pair_with
    audit_rows = ux.TestPairingUx.audit_rows
    bot_bodies = ux.TestPairingUx.bot_bodies
    text = ux.TestPairingUx.text
    decision_links = ux.TestPairingUx.decision_links
    plain_admin = ux.TestPairingUx.plain_admin

    def old_row(self, ref=WS, name=NAME, status="not_paired", state="active"):
        """The pairing of the connection archived in STYD: still active here,
        STYD answers "not_paired"."""
        return self.bound_pairing(state=state, workspace_ref=ref, workspace_label=name, status_code=status,
                                  requested_uid=self.admin.id)

    def icp_choice(self):
        return self.icp.get_param(discuss.ICP_DISCUSS_PAIRING) or ""

    def screen_values(self):
        names = ["has_approval", "approval_html", "is_connected", "connected_html", "has_stale", "stale_html",
                 "approval_row_id", "connected_row_id", "poll_key", "poll_watch"]
        return self.Wizard.default_get(names)

    # -- 1. one row per workspace ---------------------------------------------------------------
    def test_p01_restore_with_auto_approval_removes_the_old_row(self):
        old = self.old_row()
        old_id = old.pairing_id
        self.icp.set_param(discuss.ICP_DISCUSS_PAIRING, old_id)
        row, _code, _attempt = self.pair_with(claimant_email=ADMIN_EMAIL)
        self.assertEqual((row.state, row.approved_how), ("active", "auto"))
        self.assertFalse(old.exists(), "the row STYD no longer knows is gone")
        self.assertEqual(self.Pairing.search([]), row, "one row for the workspace")
        log = self.env["styd.odoo.bridge.access.log"].sudo().search(
            [("pairing_ref", "=", old_id), ("endpoint", "=", "pairing:retire")])
        self.assertEqual((len(log), log.reason_code), (1, "replaced"))
        self.assertIn(row.pairing_id, log.detail)
        self.assertEqual(self.icp_choice(), row.pairing_id, "Discuss follows the restored connection")

    def test_p02_restore_with_manual_approval(self):
        old = self.old_row()
        row, _code, _attempt = self.pair_with(claimant_email_domain="acme.example")
        self.assertEqual(row.state, "waiting_approval")
        self.assertTrue(old.exists(), "nothing is removed before the new pairing is approved")
        values = self.screen_values()
        # The old row is not "Connected": a warning, and the request at the top.
        self.assertFalse(values["is_connected"])
        self.assertFalse(values["connected_row_id"])
        self.assertTrue(values["has_stale"])
        self.assertIn(text_mod.say("page_stale", "en_US", name=NAME), self.text(str(values["stale_html"])))
        self.assertTrue(values["has_approval"])
        self.assertEqual(values["approval_row_id"], row.id)
        # Why it was not approved automatically, on the screen and in the access log.
        self.assertIn(text_mod.say("page_auto_no_email", "en_US"), self.text(str(values["approval_html"])))
        log = self.audit_rows(row, op="auto_approve")
        self.assertEqual((len(log), log.outcome, log.reason_code), (1, "denied", "auto_no_email"))
        self.assertFalse(self.audit_rows(row), "no approval row before an administrator approves")
        self.Wizard.create({"approval_row_id": row.id}).action_approve()
        self.assertFalse(old.exists())
        values = self.screen_values()
        self.assertTrue(values["is_connected"])
        self.assertEqual(values["connected_row_id"], row.id)
        self.assertFalse(values["has_stale"])

    def test_p03_refusing_the_new_pairing_keeps_the_old_row(self):
        old = self.old_row(status="ok")
        row = self.bound_pairing(state="waiting_approval", workspace_ref=WS, workspace_label=NAME,
                                 requested_uid=self.admin.id)
        self.Wizard.create({"approval_row_id": row.id}).action_refuse()
        self.assertEqual(row.state, "revoked")
        self.assertTrue(old.exists())
        self.assertEqual(old.state, "active")

    def test_p04_other_workspaces_are_untouched(self):
        mine = self.old_row(status="ok")
        other = self.old_row(ref="ws_7", name="Other", status="ok")
        other_off = self.old_row(ref="ws_8", name="Old", status="revoked", state="revoked")
        # An older STYD sent no workspace id: the name decides, and only for a row
        # that does not work anyway.
        same_name_working = self.old_row(ref=False, name=NAME, status="ok")
        same_name_unknown = self.old_row(ref=False, name=NAME, status="not_paired")
        same_name_unpaired = self.old_row(ref=False, name=NAME, status="revoked", state="revoked")
        new = self.bound_pairing(state="waiting_approval", workspace_ref=WS, workspace_label=NAME,
                                 requested_uid=self.admin.id)
        new._approve(self.admin.id, "page")
        self.assertFalse(mine.exists())
        self.assertFalse(same_name_unknown.exists())
        self.assertFalse(same_name_unpaired.exists())
        self.assertTrue(other.exists() and other_off.exists() and same_name_working.exists())
        self.assertEqual(other.state, "active")

    def test_p05_newer_rows_and_pending_codes_stay(self):
        new = self.old_row(status="ok")
        newer = self.bound_pairing(state="waiting_approval", workspace_ref=WS, workspace_label=NAME)
        code, pending = self.show_code()
        self.assertTrue(code)
        self.assertEqual(new._retire_replaced(), 0, "only OLDER rows of the workspace go")
        self.assertTrue(newer.exists() and pending.exists())

    # -- 1b. the upgrade cleans existing duplicates --------------------------------------------
    def test_p10_upgrade_removes_duplicates_only(self):
        old = self.old_row()
        older_off = self.old_row(status="revoked", state="revoked")
        new = self.old_row(status="ok")
        other = self.old_row(ref="ws_7", name="Other", status="ok")
        # A workspace with no newer approved row: nothing is removed.
        lone_unknown = self.old_row(ref="ws_9", name="Lone", status="not_paired")
        lone_waiting = self.bound_pairing(state="waiting_approval", workspace_ref="ws_9", workspace_label="Lone")
        load_upgrade_step().migrate(self.env.cr, "0.11.1")
        self.assertFalse(old.exists())
        self.assertFalse(older_off.exists())
        self.assertTrue(new.exists() and other.exists() and lone_unknown.exists() and lone_waiting.exists())
        self.assertEqual(self.Pairing.search_count([]), 4)
        # Twice is the same as once; a fresh install runs nothing.
        load_upgrade_step().migrate(self.env.cr, "0.11.2")
        load_upgrade_step().migrate(self.env.cr, None)
        self.assertEqual(self.Pairing.search_count([]), 4)

    def test_p11_upgrade_sets_the_discuss_workspace(self):
        old = self.old_row()
        new = self.old_row(status="ok")
        self.icp.set_param(discuss.ICP_DISCUSS_PAIRING, old.pairing_id)
        load_upgrade_step().migrate(self.env.cr, "0.11.1")
        self.assertEqual(self.icp_choice(), new.pairing_id)

    # -- 5. why no automatic approval ------------------------------------------------------------
    def test_p20_auto_approval_reasons(self):
        boss = self.plain_admin("boss3", "Boss3 <boss3@acme.example>")
        cases = [
            (dict(claimant_email=False), "no_email"),
            (dict(claimant_email="someone@acme.example"), "other_email"),
            # A display name around the admin's address does not stop the match.
            (dict(claimant_email="boss3@acme.example"), ""),
            (dict(claimant_email="boss3@acme.example", requested_uid=self.plain.id), "not_requester"),
            (dict(claimant_email="boss3@acme.example", ack_confirmed=False), "state"),
        ]
        for values, expected in cases:
            row = self.bound_pairing(state="waiting_approval", **dict({"requested_uid": boss.id}, **values))
            self.assertEqual(row._auto_approve_blocker(), expected, values)
            self.assertEqual(row._same_verified_email(), not expected, values)
        row = self.bound_pairing(state="waiting_approval", requested_uid=boss.id, claimant_email="x@acme.example")
        self.assertEqual(self.Wizard._after_paired(row), "waiting")
        self.assertEqual(self.audit_rows(row, op="auto_approve").reason_code, "auto_other_email")
        self.assertIn(text_mod.say("page_auto_other_email", "en_US"),
                      self.text(str(self.screen_values()["approval_html"])))

    # -- 4. the screen refreshes itself while a code waits -----------------------------------------
    def test_p30_the_screen_reloads_once_the_code_is_typed(self):
        self.old_row()  # the archived connection's row: the restore case
        code, row = self.show_code()
        ctx = {"styd_pair_code": code, "styd_pair_attempt": row.pair_attempt}
        values = self.Wizard.with_context(**ctx).default_get(["poll_key", "poll_watch", "has_pair_code"])
        self.assertTrue(values["has_pair_code"])
        self.assertTrue(values["poll_watch"], "the screen asks while the code waits")
        key = values["poll_key"]
        self.assertFalse(self.Wizard.poll_pairing(key)["reload"])
        # Typed in STYD: the row waits for an approval, the next ask reloads the screen.
        row.write({"state": "waiting_approval", "pairing_id": "pr_restore_1", "secret": "s" * 43,
                   "ack_confirmed": True, "workspace_ref": WS, "workspace_label": NAME})
        res = self.Wizard.poll_pairing(key)
        self.assertTrue(res["reload"])
        self.assertTrue(res["watch"], "still asking while the approval waits")
        self.assertTrue(self.screen_values()["has_approval"])
        # Approved: the screen reloads once more, then stops asking.
        values = self.screen_values()
        self.Wizard.create({"approval_row_id": row.id}).action_approve()
        res = self.Wizard.poll_pairing(values["poll_key"])
        self.assertTrue(res["reload"])
        self.assertFalse(res["watch"])

    def test_p31_refresh_button_names_its_job(self):
        arch = self.env.ref("styd_odoo_bridge.view_styd_bridge_channel_wizard_form").arch_db
        self.assertIn("I typed the code — show the approval", arch)
        self.assertNotIn('string="Refresh"', arch)
        from odoo.tools import file_open
        with file_open("styd_odoo_bridge/static/src/js/pairing_poll.js") as fh:
            js = fh.read()
        self.assertIn("poll_pairing", js)
        self.assertIn("has_pair_code", js, "a waiting code starts the polling by itself")

    def test_p32_new_texts_in_seven_languages(self):
        for key in ("page_stale", "page_stale_next", "page_auto_no_email", "page_auto_other_email",
                    "page_auto_not_requester", "open_settings", "disabled_admin", "not_allowed_admin"):
            self.assertEqual(set(text_mod.MESSAGES[key]), set(text_mod.LANGS), key)
            self.assertEqual(len(set(text_mod.MESSAGES[key].values())), len(text_mod.LANGS), key)


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestDiscussWorkspace(DiscussCase):
    """Discuss and Settings with one or several STYD workspaces."""

    def setUp(self):
        super().setUp()
        Users = self.env["res.users"].with_context(no_reset_password=True)
        groups = [self.env.ref("base.group_user").id, self.env.ref("base.group_system").id]
        self.boss = Users.create({"name": "STYD admin 0112", "login": "styd_admin_0112", "lang": "fr_FR",
                                  GROUPS: [Command.set(groups)]})
        self.Pairing = self.env["styd.odoo.bridge.pairing"].sudo()
        self.row.write({"workspace_ref": "ws_1", "workspace_label": "Odoo work"})

    def settings_link(self):
        return escape(discuss.screen_url(self.env, discuss.SETTINGS_ACTION_XMLID))

    def last_body(self, user):
        chat = self.dm(user)
        self.ask(user, chat, "Ventes ?")
        return self.bot_bodies(chat)[-1]

    def test_w01_one_workspace_twice_is_one_workspace(self):
        # Two approved rows of the same workspace (as 0.11.1 left a restore).
        older = self.row
        older.status_code = "not_paired"
        newer = self.make_pairing(label="Odoo work")
        newer.workspace_ref = "ws_1"
        Q = self.Question
        self.assertEqual(Q._resolve_pairing(Q._settings()), newer, "the working, newest row answers")
        self.assertEqual(self.Pairing._discuss_workspaces(), newer)
        line = Q._not_connected_line(self.boss, "fr_FR")
        self.assertNotIn(text_mod.say("choose_workspace", "fr_FR"), str(line))
        Settings = self.env["res.config.settings"].with_user(self.admin)
        self.assertEqual(Settings._styd_discuss_pairing_selection(), [(newer.pairing_id, "Odoo work")],
                         "listed once")
        # Nothing chosen (or the old row chosen): Settings shows the one workspace.
        for chosen in ("", older.pairing_id):
            self.icp.set_param(discuss.ICP_DISCUSS_PAIRING, chosen)
            self.assertEqual(Settings.default_get(["styd_discuss_pairing"])["styd_discuss_pairing"],
                             newer.pairing_id)
        # A question goes through the newest row.
        chat = self.dm(self.asker)
        self.ask(self.asker, chat, "Ventes ?")
        q = self.Question.search([("channel_id", "=", chat.id)], order="id desc", limit=1)
        self.assertEqual((q.state, q.pairing_ref), ("pending", newer.pairing_id))

    def test_w02_the_only_workspace_is_set_by_itself(self):
        self.icp.set_param(discuss.ICP_DISCUSS_PAIRING, "")
        self.assertEqual(self.Pairing._sync_discuss_pairing(), self.row.pairing_id)
        self.assertEqual(self.icp.get_param(discuss.ICP_DISCUSS_PAIRING), self.row.pairing_id)
        # A second workspace: the choice stays; unpairing the chosen one empties it.
        other = self.make_pairing(label="Other")
        other.workspace_ref = "ws_2"
        self.assertEqual(self.Pairing._sync_discuss_pairing(), self.row.pairing_id)
        self.row._revoke("admin")
        self.assertEqual(self.icp.get_param(discuss.ICP_DISCUSS_PAIRING), other.pairing_id,
                         "one workspace left: it answers")

    def test_w03_several_workspaces_ask_to_choose_with_the_settings_button(self):
        other = self.make_pairing(label="Other")
        other.workspace_ref = "ws_2"
        self.icp.set_param(discuss.ICP_DISCUSS_PAIRING, "")
        body = self.last_body(self.boss)
        self.assertIn(text_mod.say("choose_workspace", "fr_FR").split(".")[0], self.bot_texts(self.dm(self.boss))[-1])
        self.assertIn('href="%s"' % self.settings_link(), body)
        self.assertIn(text_mod.say("open_settings", "fr_FR"), self.bot_texts(self.dm(self.boss))[-1])
        # Not an administrator: no link to a screen they cannot open.
        body = self.last_body(self.asker)
        self.assertNotIn("<a ", body)
        self.assertIn(text_mod.say("not_connected", "fr_FR"), self.bot_texts(self.dm(self.asker))[-1])
        # Same workspace names: told apart in Settings.
        other.workspace_label = "Odoo work"
        labels = [v for _k, v in self.env["res.config.settings"].with_user(self.admin)
                  ._styd_discuss_pairing_selection()]
        self.assertEqual(len(set(labels)), 2)

    def test_w04_settings_lines_carry_the_settings_button_for_admins(self):
        action = self.env.ref(discuss.SETTINGS_ACTION_XMLID)
        self.assertEqual(action.res_model, "res.config.settings")
        self.assertIn("styd_odoo_bridge", action.context)
        self.icp.set_param(discuss.ICP_DISCUSS_ENABLED, "False")
        body = self.last_body(self.boss)
        self.assertIn('href="%s"' % self.settings_link(), body)
        self.assertIn(text_mod.say("disabled_admin", "fr_FR"), self.bot_texts(self.dm(self.boss))[-1])
        body = self.last_body(self.asker)
        self.assertNotIn("<a ", body)
        self.assertIn(text_mod.say("disabled", "fr_FR"), self.bot_texts(self.dm(self.asker))[-1])
        # Not among "Who may ask".
        self.icp.set_param(discuss.ICP_DISCUSS_ENABLED, "True")
        self.icp.set_param(discuss.ICP_DISCUSS_AUDIENCE, "users")
        self.icp.set_param(discuss.ICP_DISCUSS_USERS, "")
        body = self.last_body(self.boss)
        self.assertIn('href="%s"' % self.settings_link(), body)
        self.assertIn(text_mod.say("not_allowed_admin", "fr_FR"), self.bot_texts(self.dm(self.boss))[-1])
        body = self.last_body(self.asker)
        self.assertNotIn("<a ", body)
        self.assertIn(text_mod.say("not_allowed_audience", "fr_FR"), self.bot_texts(self.dm(self.asker))[-1])

    def test_w05_only_admins_get_the_poll_and_settings_values(self):
        Settings = self.env["res.config.settings"]
        self.assertFalse(Settings.with_user(self.asker)._styd_discuss_pairing_selection())
        self.assertIn(pair.POLL_INTERVAL_S, (2, 3, 4, 5))
