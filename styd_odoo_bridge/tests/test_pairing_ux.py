"""Pairing screen and approval, 0.11.1 (lane BRIDGE-PAIRING-UX).

* Approved automatically only when STYD sends the typer's verified email
  (``claimant_email``) and it is exactly (case-insensitive) the email or the
  login of the Odoo administrator who showed the code. No email (an older STYD),
  another email, or a code shown by someone who is no longer an administrator:
  manual approval, as before. Logged in the access log; the administrator gets
  a line in their chat with the assistant.
* Manual approval in one click: the request at the top of the screen, and in
  Discuss with Approve / Refuse buttons (a one-time token, for that
  administrator only).
* The screen refreshes itself while a code or an approval waits; the code shows
  only while it waits (never once paired, refused or expired).
* Nothing is read before an approval.
"""

import datetime
import re
from urllib.parse import parse_qs, urlencode, urlparse

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests.common import HttpCase

from odoo.addons.styd_odoo_bridge.models import bridge_channel_pair as pair
from odoo.addons.styd_odoo_bridge.models import bridge_discuss as discuss
from odoo.addons.styd_odoo_bridge.models import bridge_discuss_text as text_mod

from .channel_common import GROUPS
from .test_discuss import CHANNEL
from .test_hardening import HardeningCase

ADMIN_EMAIL = "Owner.Admin@Acme.example"
AUTO_DETAIL = "approved automatically: same verified email"


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestPairingUx(HardeningCase):
    def setUp(self):
        super().setUp()
        self.Pairing.search([]).unlink()
        self.admin.sudo().write({"email": ADMIN_EMAIL})
        self.bot = discuss.ensure_bot(self.env)

    # -- helpers ------------------------------------------------------------------------
    def pair_with(self, **paired_extra):
        """Show a code as the admin, type it on STYD with ``paired_extra`` in the
        ``paired`` message; the pairing row once the session ended."""
        code, row = self.show_code()
        self.assertEqual(row.requested_uid, self.admin.id, "who showed the code is recorded")
        attempt = row.pair_attempt
        t, box = self.run_session(row, code)
        self.assertTrue(self.hub.wait_for(lambda: self.hub.pair_opens))
        self.assertTrue(self.claim(code, workspace_name="Acme Production", workspace_id="ws_42", **paired_extra))
        t.join(15)
        self.assertEqual(box.get("outcome"), "paired")
        self.reload()
        return row, code, attempt

    def audit_rows(self, row, op="approve"):
        return self.env["styd.odoo.bridge.access.log"].sudo().search(
            [("pairing_ref", "=", row.pairing_id), ("endpoint", "=", "pairing:%s" % op)])

    def bot_bodies(self, user):
        chat = self.env["styd.discuss.question"].sudo()._bot_chat(user)
        msgs = self.env["mail.message"].sudo().search(
            [("model", "=", CHANNEL), ("res_id", "=", chat.id), ("author_id", "=", self.bot.id)], order="id")
        return [str(m.body) for m in msgs]

    def text(self, body):
        from lxml import html as lhtml
        return " ".join(lhtml.fragment_fromstring(body, create_parent="div").text_content().split())

    def decision_links(self, body):
        """{decision: (row id, token)} from the Approve / Refuse buttons of a request."""
        out = {}
        for href in re.findall(r'href="([^"]+)"', body):
            href = href.replace("&amp;", "&")
            url = urlparse(href)
            if url.path != "/styd_bridge/pairing/decide":
                continue
            q = parse_qs(url.query)
            out[q["d"][0]] = (q["p"][0], q["t"][0])
        return out

    def screen(self, context=None):
        names = ["pair_code", "has_pair_code", "approval_html", "has_approval", "connected_html", "is_connected",
                 "steps_html", "poll_key", "poll_watch", "approval_row_id", "connected_row_id"]
        return self.Wizard.with_context(**(context or {})).default_get(names)

    def plain_admin(self, login, email, lang="en_US"):
        groups = [self.env.ref("base.group_user").id, self.env.ref("base.group_system").id]
        return self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "STYD admin %s" % login, "login": login, "email": email, "lang": lang,
            GROUPS: [Command.set(groups)]})

    # -- 1. automatic approval -------------------------------------------------------------
    def test_u01_same_verified_email_is_approved_automatically(self):
        row, _code, _attempt = self.pair_with(claimant_email=ADMIN_EMAIL.upper())
        self.assertEqual(row.state, "active")
        self.assertEqual(row.approved_how, "auto")
        self.assertEqual(row.approved_uid, self.admin.id)
        self.assertEqual(row.claimant_email, ADMIN_EMAIL.lower())
        self.assertEqual(row.claimant_email_domain, "acme.example", "the domain comes from the email")
        self.assertFalse(row.decision_token_hash)
        self.assertIn(row, self.Pairing.search(self.Pairing._approved_domain()))
        log = self.audit_rows(row)
        self.assertEqual(len(log), 1)
        self.assertEqual((log.outcome, log.reason_code, log.detail, log.member_uid),
                         ("granted", "approved_auto", AUTO_DETAIL, self.admin.id))
        # A short line in the admin's chat with the assistant; no buttons to decide.
        last = self.bot_bodies(self.admin)[-1]
        self.assertIn(text_mod.say("pairing_auto_approved", self.admin.lang, name="Acme Production",
                                   who=ADMIN_EMAIL.lower()), self.text(last))
        self.assertFalse(self.decision_links(last))
        self.assertTrue(self.run_request(row)["ok"], "reads work at once")

    def test_u02_login_matches_too(self):
        boss = self.plain_admin("boss@acme.example", "someone.else@acme.example")
        row = self.bound_pairing(state="waiting_approval", requested_uid=boss.id, claimant_email="BOSS@acme.example")
        self.assertTrue(row._same_verified_email())
        self.assertEqual(self.Wizard._after_paired(row), "approved")
        self.assertEqual((row.state, row.approved_how, row.approved_uid), ("active", "auto", boss.id))

    # -- 2. never automatic otherwise --------------------------------------------------------
    def test_u03_a_different_email_never_auto_approves(self):
        row, _code, _attempt = self.pair_with(claimant_email="attacker@evil.example")
        self.assertEqual(row.state, "waiting_approval")
        self.assertFalse(row.approved_how)
        self.assertNotIn(row, self.Pairing.search(self.Pairing._approved_domain()))
        self.assertFalse(self.audit_rows(row))
        out = self.run_request(row)
        self.assertEqual((out["ok"], out["error"]["code"]), (False, "pairing_not_approved"), "nothing is read")
        # The admin who showed the code is asked, with Approve / Refuse buttons.
        last = self.bot_bodies(self.admin)[-1]
        self.assertIn("attacker@evil.example", last)
        self.assertEqual(set(self.decision_links(last)), {"approve", "refuse"})
        self.assertTrue(row.decision_token_hash)

    def test_u04_an_old_styd_without_email_needs_manual_approval(self):
        row, _code, _attempt = self.pair_with(claimant_email_domain="acme.example")
        self.assertFalse(row.claimant_email)
        self.assertEqual(row.state, "waiting_approval")
        self.assertFalse(self.audit_rows(row))
        self.assertEqual(self.run_request(row)["error"]["code"], "pairing_not_approved")
        self.assertIn("acme.example", self.bot_bodies(self.admin)[-1], "the domain shows instead")
        values = self.screen()
        self.assertTrue(values["has_approval"])
        self.assertEqual(values["approval_row_id"], row.id)
        self.Wizard.create({"approval_row_id": row.id}).action_approve()
        self.assertEqual((row.state, row.approved_how), ("active", "page"))
        self.assertEqual(self.audit_rows(row).reason_code, "approved")

    def test_u05_exact_match_only(self):
        other_admin = self.plain_admin("other_admin", "other@acme.example")
        plain = self.plain
        plain.sudo().write({"email": "plain@acme.example"})
        cases = {
            # (claimant_email, requested_uid) -> approved automatically?
            (ADMIN_EMAIL, self.admin.id): True,
            ("  %s " % ADMIN_EMAIL.upper(), self.admin.id): True,
            ("x" + ADMIN_EMAIL, self.admin.id): False,
            (ADMIN_EMAIL + ".evil.example", self.admin.id): False,
            (ADMIN_EMAIL.split("@")[0] + "@evil.example", self.admin.id): False,
            (ADMIN_EMAIL, other_admin.id): False,       # someone else showed the code
            (ADMIN_EMAIL, 0): False,                    # shown before 0.11.1: nobody known
            ("plain@acme.example", plain.id): False,    # not an administrator
            ("", self.admin.id): False,
        }
        for (email, uid), expected in cases.items():
            row = self.bound_pairing(state="waiting_approval", requested_uid=uid, claimant_email=email)
            self.assertEqual(row._same_verified_email(), expected, (email, uid))
        # What the hub may send is cleaned first: anything but one plain address is dropped.
        for raw in ("Owner <%s>" % ADMIN_EMAIL, ADMIN_EMAIL + ",x@y.example", "a@@b.example", "no-at-sign",
                    "a@b.example\nBcc: c@d.example", 42, None, "x" * 250 + "@acme.example"):
            self.assertEqual(pair._clean_email(raw), "", raw)
        self.assertEqual(pair._clean_email(" %s " % ADMIN_EMAIL), ADMIN_EMAIL.lower())
        # Not waiting, not acknowledged by the hub, or another database: never.
        row = self.bound_pairing(state="waiting_approval", requested_uid=self.admin.id, claimant_email=ADMIN_EMAIL)
        row.ack_confirmed = False
        self.assertFalse(row._same_verified_email())
        row.write({"ack_confirmed": True, "db_create_date": "2001-01-01 00:00:00"})
        self.assertFalse(row._same_verified_email())
        row = self.bound_pairing(state="revoked", requested_uid=self.admin.id, claimant_email=ADMIN_EMAIL)
        self.assertFalse(row._same_verified_email())

    def test_u06_an_admin_who_lost_the_rights_is_not_approved_for(self):
        boss = self.plain_admin("boss2", "boss2@acme.example")
        row = self.bound_pairing(state="waiting_approval", requested_uid=boss.id, claimant_email="boss2@acme.example")
        boss.sudo().write({GROUPS: [Command.set([self.env.ref("base.group_user").id])]})
        self.assertEqual(self.Wizard._after_paired(row), "waiting")
        self.assertEqual(row.state, "waiting_approval")
        # Nobody known to ask: every administrator gets the screen's button instead.
        last = self.bot_bodies(self.admin)[-1]
        self.assertFalse(self.decision_links(last))
        self.assertIn(text_mod.say("pairing_waiting", self.admin.lang, name="Acme"), self.text(last))

    # -- 3. one-click manual approval --------------------------------------------------------
    def test_u10_discuss_buttons_approve_once(self):
        row, _code, _attempt = self.pair_with(claimant_email="colleague@acme.example")
        links = self.decision_links(self.bot_bodies(self.admin)[-1])
        row_id, token = links["approve"]
        self.assertEqual(int(row_id), row.id)
        self.assertNotIn(token, str(row.decision_token_hash), "only a hash is stored")
        Wizard = self.env["styd.odoo.bridge.channel.wizard"]
        # Only the admin it was posted to, with its token.
        other = self.plain_admin("other_admin2", "x@acme.example")
        self.assertEqual(Wizard.with_user(other)._decide_from_discuss(row_id, token, "approve"), "stale")
        self.assertEqual(Wizard.with_user(self.plain)._decide_from_discuss(row_id, token, "approve"), "not_admin")
        self.assertEqual(Wizard.with_user(self.admin)._decide_from_discuss(row_id, token + "x", "approve"), "stale")
        self.assertEqual(Wizard.with_user(self.admin)._decide_from_discuss(row_id, token, "delete"), "bad_request")
        self.assertEqual(Wizard.with_user(self.admin)._decide_from_discuss("1 or 1=1", token, "approve"),
                         "bad_request")
        self.assertEqual(row.state, "waiting_approval")
        self.assertEqual(Wizard.with_user(self.admin)._decide_from_discuss(row_id, token, "approve"), "approved")
        self.assertEqual((row.state, row.approved_how, row.approved_uid), ("active", "discuss", self.admin.id))
        self.assertFalse(row.decision_token_hash, "used once")
        self.assertEqual(Wizard.with_user(self.admin)._decide_from_discuss(row_id, token, "refuse"), "stale")
        self.assertEqual(row.state, "active")
        self.assertEqual(self.audit_rows(row).detail, "approved by an administrator from Discuss")

    def test_u11_discuss_refuse(self):
        row, _code, _attempt = self.pair_with()
        pid = row.pairing_id
        row_id, token = self.decision_links(self.bot_bodies(self.admin)[-1])["refuse"]
        result = self.env["styd.odoo.bridge.channel.wizard"].with_user(self.admin)._decide_from_discuss(
            row_id, token, "refuse")
        self.assertEqual(result, "refused")
        self.reload()
        self.assertEqual((row.state, row.revoked_reason), ("revoked", "refused"))
        self.assertFalse(row.secret or row.decision_token_hash)
        self.assertIn({"t": "event", "kind": "unpair", "reason": "admin"},
                      [b for p, b in self.hub.events if p == pid])
        self.assertEqual(self.audit_rows(row, "refuse").outcome, "denied")

    def test_u12_refuse_on_the_screen(self):
        row = self.bound_pairing(state="waiting_approval", requested_uid=self.admin.id,
                                 claimant_email="someone@acme.example", workspace_label="Acme <b>Prod</b>",
                                 workspace_ref="ws_7")
        values = self.screen()
        html = str(values["approval_html"])
        self.assertIn("Acme &lt;b&gt;Prod&lt;/b&gt;", html)
        self.assertIn("someone@acme.example", html)
        self.assertIn("ws_7", html)
        self.Wizard.create({"approval_row_id": row.id}).action_refuse()
        self.assertEqual(row.state, "revoked")
        self.assertNotIn(row, self.Pairing.search(self.Pairing._streamable_domain()))

    # -- 4. the screen -----------------------------------------------------------------------
    def test_u20_the_code_is_gone_once_paired(self):
        code, row = self.show_code()
        ctx = {"styd_pair_code": code, "styd_pair_attempt": row.pair_attempt}
        values = self.screen(ctx)
        self.assertEqual((values["pair_code"], values["has_pair_code"]), (code, True))
        self.assertTrue(values["poll_watch"], "the screen watches while the code waits")
        # A code with the wrong attempt, or none, never shows.
        self.assertFalse(self.screen({"styd_pair_code": code})["has_pair_code"])
        self.assertFalse(self.screen({"styd_pair_code": code, "styd_pair_attempt": "nope"})["has_pair_code"])
        t, box = self.run_session(row, code)
        self.assertTrue(self.hub.wait_for(lambda: self.hub.pair_opens))
        self.claim(code, claimant_email=ADMIN_EMAIL)
        t.join(15)
        self.reload()
        values = self.screen(ctx)  # the same action context: a stale code
        self.assertFalse(values["has_pair_code"])
        self.assertFalse(values["pair_code"])
        self.assertTrue(values["is_connected"])
        self.assertEqual(values["connected_row_id"], row.id)
        html = str(values["connected_html"])
        self.assertIn(text_mod.say("page_connected", "en_US", name="Acme", time="")[:30], html)
        self.assertRegex(html, r"since \d{4}-\d\d-\d\d \d\d:\d\d (UTC[+-]\d\d(:?\d\d)?|UTC|[A-Z]{2,5})\.",
                         "S12 L3: the banner's time names its zone (the table below is in UTC)")
        self.assertIn(text_mod.say("page_connected_auto", "en_US"), html)
        self.assertFalse(values["poll_watch"], "nothing left to wait for")
        self.assertIsNone(self.hub.claim(code), "the code works once")

    def test_u21_an_expired_code_is_gone(self):
        code, row = self.show_code()
        ctx = {"styd_pair_code": code, "styd_pair_attempt": row.pair_attempt}
        key_before = self.screen(ctx)["poll_key"]
        row.pair_expires_at = fields.Datetime.now() - datetime.timedelta(seconds=1)
        values = self.screen(ctx)
        self.assertFalse(values["has_pair_code"])
        self.assertFalse(values["poll_watch"])
        self.assertNotEqual(values["poll_key"], key_before, "the screen reloads at expiry")
        self.assertTrue(self.Wizard.poll_pairing(key_before)["reload"])

    def test_u22_poll(self):
        Wizard = self.env["styd.odoo.bridge.channel.wizard"]
        with self.assertRaises(AccessError):
            Wizard.with_user(self.plain).poll_pairing("")
        key = self.screen()["poll_key"]
        self.assertEqual(Wizard.with_user(self.admin).poll_pairing(key), {"reload": False, "watch": False,
                                                                          "interval_s": pair.POLL_INTERVAL_S})
        row = self.bound_pairing(state="waiting_approval", requested_uid=self.admin.id)
        res = Wizard.with_user(self.admin).poll_pairing(key)
        self.assertEqual(res["reload"]["res_model"], "styd.odoo.bridge.channel.wizard")
        self.assertNotIn("context", res["reload"], "a reload never carries a code")
        self.assertTrue(res["watch"])
        values = self.screen()
        self.assertTrue(values["has_approval"])
        self.assertIn("<strong>%s</strong>" % text_mod.say("page_step_approve", "en_US").replace("'", "&#39;"),
                      str(values["steps_html"]), "step 3 is the current one")
        row.state = "active"
        self.assertTrue(Wizard.with_user(self.admin).poll_pairing(values["poll_key"])["reload"])

    def test_u23_disconnect(self):
        row = self.bound_pairing(state="active", workspace_label="Acme", approved_at=fields.Datetime.now())
        pid = row.pairing_id
        values = self.screen()
        self.assertTrue(values["is_connected"])
        self.assertFalse(values["has_pair_code"])
        self.Wizard.create({"connected_row_id": row.id}).action_disconnect()
        self.reload()
        self.assertEqual(row.state, "revoked")
        self.assertIn({"t": "event", "kind": "unpair", "reason": "admin"}, [b for p, b in self.hub.events if p == pid])
        with self.assertRaises(UserError):
            self.Wizard.create({"connected_row_id": row.id}).action_disconnect()
        with self.assertRaises(AccessError):
            self.Wizard.with_user(self.plain).create({"connected_row_id": row.id}).action_disconnect()

    def test_u25_step_zero_turns_the_bridge_on(self):
        """A fresh install never stops at "Enable the Bridge first": step 0 and its button."""
        self.icp.set_param("styd_odoo_bridge.enabled", "False")
        values = self.Wizard.default_get(["steps_html", "bridge_enabled"])
        self.assertFalse(values["bridge_enabled"])
        steps = str(values["steps_html"])
        self.assertIn('start="0"', steps)
        self.assertIn("<strong>%s</strong>" % text_mod.say("page_step_bridge", "en_US"), steps, "step 0 is current")
        arch = self.env.ref("styd_odoo_bridge.view_styd_bridge_channel_wizard_form").arch
        self.assertIn("action_enable_bridge", arch)
        with self.assertRaises(AccessError):
            self.env["styd.odoo.bridge.channel.wizard"].with_user(self.plain).action_enable_bridge()
        self.assertEqual(self.icp.get_param("styd_odoo_bridge.enabled"), "False")
        self.Wizard.create({}).action_enable_bridge()
        self.assertEqual(self.icp.get_param("styd_odoo_bridge.enabled"), "True")
        values = self.Wizard.default_get(["steps_html", "bridge_enabled"])
        self.assertTrue(values["bridge_enabled"])
        self.assertIn('start="1"', str(values["steps_html"]))
        self.assertNotIn(text_mod.say("page_step_bridge", "en_US"), str(values["steps_html"]))
        code, _row = self.show_code()
        self.assertTrue(code)

    def test_u26_title_in_the_users_language(self):
        """Breadcrumb, browser tab and heading: the screen's title, never the model's technical name."""
        wizard = self.Wizard.create({})
        self.assertEqual(wizard.display_name, "Connect without opening a port")
        self.assertEqual(self.Wizard._reopen()["name"], "Connect without opening a port")
        self.assertEqual(self.Wizard.default_get(["page_title"])["page_title"], "Connect without opening a port")
        self.env["res.lang"]._activate_lang("fr_FR")
        fr = text_mod.MESSAGES["page_title"]["fr"]
        self.assertEqual(wizard.with_context(lang="fr_FR").display_name, fr)
        self.assertEqual(self.Wizard.with_context(lang="fr_FR")._reopen()["name"], fr)
        self.assertEqual(self.Wizard.with_context(lang="fr_FR").default_get(["page_title"])["page_title"], fr)
        # The new form's breadcrumb (filled by default_get on Odoo 15 to 18): the title, not "New".
        self.assertEqual(self.Wizard.default_get(["display_name"])["display_name"], "Connect without opening a port")
        self.assertEqual(self.Wizard.with_context(lang="fr_FR").default_get(["display_name"])["display_name"], fr)
        for lang in text_mod.LANGS:
            self.assertNotIn(self.Wizard._name, text_mod.MESSAGES["page_title"][lang])
        self.assertNotIn(self.Wizard._name, wizard.display_name)
        # The address names the menu's action, not the model.
        self.assertEqual(self.Wizard._reopen()["id"], self.env.ref(discuss.PAIRING_ACTION_XMLID).id)
        arch = self.env.ref("styd_odoo_bridge.view_styd_bridge_channel_wizard_form").arch
        self.assertIn('<h1><field name="page_title"', arch)
        self.assertIn('name="display_name"', arch, "Odoo 15/16 fill only the view's fields on a new form")
        # The Discuss step 0 points at the same screen's one-click button.
        self.assertIn("Turn on the Bridge", text_mod.say("setup_step_bridge", "en"))
        self.assertIn('string="Turn on the Bridge"', arch)

    def test_u27_poll_widget_matches_this_owl(self):
        """Odoo 20 runs Owl 3, which refuses a static props declaration: the screen
        would not open at all."""
        from odoo import release
        from odoo.tools import file_open
        with file_open("styd_odoo_bridge/static/src/js/pairing_poll.js") as fh:
            js = fh.read()
        self.assertIn("styd_pairing_poll", js)
        if release.version_info[0] >= 20:
            self.assertNotIn("static props", js)
            self.assertIn("useProps(", js)

    def test_u24_screen_texts_in_seven_languages(self):
        keys = ("page_title", "page_intro", "page_step_code", "page_step_styd", "page_step_approve", "page_step_bridge",
                "page_code_title", "page_code_wait", "page_code_never_share", "page_request", "page_request_note",
                "page_request_ref", "page_connected", "page_connected_auto", "page_owner_admin",
                "pairing_request", "pairing_request_note", "pairing_auto_approved", "setup_step_approve")
        for key in keys:
            self.assertEqual(set(text_mod.MESSAGES[key]), set(text_mod.LANGS), key)
            self.assertEqual(len(set(text_mod.MESSAGES[key].values())), len(text_mod.LANGS), key)
        self.env["res.lang"]._activate_lang("fr_FR")
        values = self.Wizard.with_context(lang="fr_FR").default_get(["steps_html", "intro_html"])
        self.assertIn(text_mod.MESSAGES["page_step_code"]["fr"], str(values["steps_html"]))
        self.assertIn("Lecture seule", str(values["intro_html"]))
        # The request names who typed the code: the verified email, else the domain.
        self.assertEqual(text_mod.claimant("a@b.example", "b.example"), "a@b.example")
        self.assertEqual(text_mod.claimant("", "b.example"), "b.example")
        self.assertEqual(text_mod.claimant(False, False), "-")
        with self.assertRaises(ValueError):
            text_mod.pairing_request_line("en", "Acme", "x", "https://evil.example/a", "/b")


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestDecideRoute(HttpCase):
    """The Approve button of a Discuss request, over HTTP."""

    def _reload(self):
        if hasattr(self.env, "invalidate_all"):
            self.env.invalidate_all()
        else:  # Odoo 15
            self.env["base"].invalidate_cache()

    def test_r01_decide_route(self):
        Pairing = self.env["styd.odoo.bridge.pairing"].sudo()
        db = Pairing._current_database()
        admin = self.env.ref("base.user_admin")
        row = Pairing.create({
            "pairing_id": "bp_route_test_0001", "secret": "s" * 43, "state": "waiting_approval",
            "ack_confirmed": True, "owner_uid": admin.id, "requested_uid": admin.id, "workspace_label": "Acme",
            "db_uuid": db["db_uuid"], "db_create_date": db["db_create_date"],
        })
        token = "t" * 43
        row.decision_token_hash = row._token_hash(token)
        url = "/styd_bridge/pairing/decide?" + urlencode({"p": row.id, "d": "approve", "t": token})
        # Not logged in: the login page first, nothing changes.
        res = self.url_open(url, allow_redirects=False)
        self.assertIn(res.status_code, (302, 303))
        self.assertIn("/web/login", res.headers.get("Location", ""))
        self._reload()
        self.assertEqual(row.state, "waiting_approval")
        self.authenticate("admin", "admin")
        res = self.url_open(url.replace(token, "u" * 43), allow_redirects=False)
        self.assertIn(res.status_code, (302, 303))
        self._reload()
        self.assertEqual(row.state, "waiting_approval", "a wrong token changes nothing")
        res = self.url_open(url, allow_redirects=False)
        self.assertIn(res.status_code, (302, 303))
        action = self.env.ref(discuss.PAIRING_ACTION_XMLID)
        self.assertIn(str(action.id), res.headers.get("Location", ""), "back to the pairing screen")
        self._reload()
        self.assertEqual((row.state, row.approved_how), ("active", "discuss"))
        self.assertFalse(row.decision_token_hash)
