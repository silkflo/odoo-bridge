"""0.14, the last words before the store: who is refused in Discuss and what the
administrator does, one named time zone on the pairing screen, and the Bridge Status
page (Odoo 19 and 20), which says what is true in each mode of this database."""

import datetime
import os
import re

from lxml import html as lhtml

from odoo import SUPERUSER_ID, Command, fields, release
from odoo.exceptions import AccessError
from odoo.tests import tagged

from odoo.addons.styd_odoo_bridge.models import bridge_channel_executor as executor_mod
from odoo.addons.styd_odoo_bridge.models import bridge_discuss as discuss
from odoo.addons.styd_odoo_bridge.models import bridge_discuss_text as text_mod

from .channel_common import GROUPS, ChannelCase
from .test_discuss import DiscussCase

MAJOR = int(release.version_info[0])
GROUP = '"Speak To Your Database: member"'
RESTRICT = executor_mod.ICP_RESTRICT_GROUP
STATUS = "styd.odoo.bridge.status"


def plain(value):
    """The text of a piece of HTML, on one line."""
    text = lhtml.fragment_fromstring(str(value or "<p></p>"), create_parent="div").text_content()
    return re.sub(r"\s+", " ", text).strip()


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestRefusalSaysWhatToDo(DiscussCase):
    def answer(self, user):
        chat = self.dm(user)
        self.ask(user, chat, "Sales in March?")
        row = self.Question.search([("channel_id", "=", chat.id)], order="id desc", limit=1)
        return self.bot_texts(chat)[-1], self.bot_bodies(chat)[-1], row

    def test_01_outside_the_group(self):
        self.icp.set_param(RESTRICT, "True")
        for user, lang in ((self.outsider, "en_US"), (self.asker, "fr_FR")):
            text, body, row = self.answer(user)
            self.assertIn(text_mod.say("not_allowed_group", lang), text)
            self.assertIn(GROUP, text)
            self.assertNotIn("<a ", body, "no link to a screen they cannot open")
            self.assertEqual((row.state, row.outcome_code), ("blocked", "not_allowed"))
            self.assertFalse(row.text)
            for other in (self.asker | self.outsider | self.admin) - user:
                self.assertNotIn(other.name, text)
        self.run_job()
        self.assertFalse(self.hub.discuss_asks, "refused in Odoo: nothing is sent to STYD")
        # The administrator does what the line says: the question goes.
        self.outsider.write({GROUPS: [Command.link(self.env.ref(executor_mod.MEMBER_GROUP_XMLID).id)]})
        self.assertEqual(self.answer(self.outsider)[2].state, "pending")

    def test_02_not_among_who_may_ask(self):
        self.icp.set_param(discuss.ICP_DISCUSS_AUDIENCE, "users")
        self.icp.set_param(discuss.ICP_DISCUSS_USERS, str(self.asker.id))
        text, _body, row = self.answer(self.outsider)
        self.assertIn(text_mod.say("not_allowed_audience", "en_US"), text)
        self.assertIn("Who may ask", text)
        self.assertNotIn("group", text.lower())
        self.assertNotIn(self.asker.name, text)
        self.assertEqual((row.state, row.outcome_code), ("blocked", "not_allowed"))

    def test_03_an_administrator_gets_the_step_and_the_button(self):
        boss = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "STYD boss", "login": "styd_boss_words", "lang": "en_US",
            GROUPS: [Command.set([self.env.ref("base.group_user").id, self.env.ref("base.group_system").id])]})
        self.icp.set_param(RESTRICT, "True")
        text, body, _row = self.answer(boss)
        self.assertIn(text_mod.say("not_allowed_group_admin", "en_US"), text)
        self.assertIn("<a ", body)
        self.icp.set_param(RESTRICT, "False")
        self.icp.set_param(discuss.ICP_DISCUSS_AUDIENCE, "users")
        self.icp.set_param(discuss.ICP_DISCUSS_USERS, "")
        self.assertIn(text_mod.say("not_allowed_admin", "en_US"), self.answer(boss)[0])

    def test_04_the_same_people_are_refused(self):
        Q = self.Question
        root = self.env["res.users"].browse(SUPERUSER_ID)
        base = Q._settings()
        for user in (self.asker, self.outsider, root):
            for restrict in (False, True):
                for audience, ids in (("all", []), ("users", []), ("users", [user.id]), ("group", [])):
                    settings = dict(base, restrict_group=restrict, audience=audience, user_ids=ids, group_id=0)
                    expected = user != root and not restrict and (audience == "all" or user.id in ids)
                    self.assertEqual(Q._may_ask(user, settings), expected, (user.login, restrict, audience))
        self.assertEqual(Q._ask_refusal(root, base), "not_allowed")

    def test_05_every_language(self):
        for key, words in (("not_allowed", []), ("not_allowed_group", [GROUP]), ("not_allowed_group_admin", [GROUP]),
                           ("not_allowed_audience", ["Who may ask", "Discuss assistant"]),
                           ("not_allowed_admin", ["Who may ask", "Discuss assistant"])):
            texts = text_mod.MESSAGES[key]
            self.assertEqual(set(texts), set(text_mod.LANGS), key)
            self.assertEqual(len(set(texts.values())), len(text_mod.LANGS), key)
            for lang, text in texts.items():
                for word in words:
                    self.assertIn(word, text, (key, lang))
                self.assertNotRegex(text, r"(?i)\b(yet|soon|encore|bientôt|todavía|noch|ancora|nog|ainda)\b", (key, lang))


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestOneTimeZone(ChannelCase):
    def test_01_the_pairing_screen_has_one_named_zone(self):
        row = self.make_pairing(label="Harbor")
        when = datetime.datetime(2026, 12, 11, 13, 42)
        row.write({"approved_at": when, "last_seen_at": when, "status_code": "ok"})
        waiting = self.env["styd.odoo.bridge.pairing"].sudo().create({
            "state": "pending", "status_code": "pairing", "owner_uid": self.admin.id,
            "pair_expires_at": fields.Datetime.now() + datetime.timedelta(minutes=9)})
        for tz, zone in (("Europe/Brussels", "2026-12-11 14:42 CET"), ("UTC", "2026-12-11 13:42 UTC")):
            wizard = self.env["styd.odoo.bridge.channel.wizard"].with_user(self.admin).with_context(tz=tz)
            table = plain(wizard._render_pairings())
            self.assertIn(zone, table)
            self.assertIn(zone, plain(wizard._render_connected(row)))
            self.assertIn("until %s" % wizard._local_time(waiting.pair_expires_at), table)
            if tz != "UTC":
                self.assertNotIn("UTC", table)


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestStatusPage(ChannelCase):
    """The page in each mode. Odoo 15 to 18 have no such page."""

    def setUp(self):
        super().setUp()
        if STATUS not in self.env:
            self.skipTest("no Bridge Status page on this version")
        Users = self.env["res.users"].with_context(no_reset_password=True)
        self.owner = Users.create({"name": "Reporting <b>Harbor</b>", "login": "styd_words_owner",
                                   GROUPS: [Command.set([self.env.ref("base.group_user").id])]})
        self.group = self.env.ref(executor_mod.MEMBER_GROUP_XMLID)
        self.env["styd.odoo.bridge.pairing"].sudo().search([]).unlink()
        self.set(enabled="True", token_hash="", token="", token_read_mode="reporting_user",
                 connector_owner_user_id=str(self.owner.id), channel_restrict_to_group="False",
                 discuss_enabled="False", discuss_pairing_id="")

    def set(self, **params):
        for key, value in params.items():
            self.icp.set_param("styd_odoo_bridge." + key, value)

    def page(self):
        rec = self.env[STATUS].with_user(self.admin).create({})
        out = {k: plain(rec[k + "_html"]) for k in ("connection", "rights", "leaves", "advice")}
        self.whole = " ".join(str(rec[k + "_html"]) for k in out)
        self.assertNotIn("%s", self.whole)
        return rec, out

    def test_01_module_version_and_protocol(self):
        rec, _p = self.page()
        self.assertEqual(rec.module_version, "0.14.0")
        self.assertEqual(rec.bridge_version, "0.3.0", "the constant STYD reads is unchanged")
        self.assertEqual(rec._fields["module_version"].string, "Module version")
        self.assertEqual(rec._fields["bridge_version"].string, "Protocol")

    def test_02_nothing_connected(self):
        _r, p = self.page()
        self.assertIn("no bridge token and no approved outbound connection: STYD can read nothing", p["connection"])
        self.assertIn("STYD is not connected", p["rights"])
        self.assertIn("The Discuss assistant is off", p["leaves"])
        self.assertNotIn("answers to STYD", p["leaves"])

    def test_03_bridge_off(self):
        self.set(enabled="False", token_hash="a" * 64, discuss_enabled="True")
        self.make_pairing()
        _r, p = self.page()
        self.assertIn("The Bridge is off: STYD can read nothing.", p["connection"])
        self.assertEqual(p["leaves"], "The Bridge is off: nothing is sent to STYD.")

    def test_04_token_reporting_user(self):
        self.set(token_hash="a" * 64)
        _r, p = self.page()
        self.assertIn("STYD calls this Odoo's address with the token", p["connection"])
        self.assertNotIn("Outbound connection", " ".join(p.values()))
        self.assertIn("every read runs as the reporting user (Reporting <b>Harbor</b>), whoever asks", p["rights"])
        self.assertNotIn("<b>Harbor", self.whole, "a name is escaped")
        self.assertNotIn("refused", p["rights"])
        self.assertNotIn("a" * 64, self.whole)
        # Outside the group while the restriction is on: the reads are refused, and the page says so.
        self.set(channel_restrict_to_group="True")
        self.assertIn("refused now: the reporting user is not in the STYD group", self.page()[1]["rights"])
        self.owner.write({GROUPS: [Command.link(self.group.id)]})
        p = self.page()[1]
        self.assertNotIn("refused", p["rights"])
        self.assertIn("nobody outside the group Speak To Your Database: member can be read as", p["rights"])
        self.owner.write({"active": False})
        self.assertIn("refused now: the reporting user must be an active internal user", self.page()[1]["rights"])
        self.set(connector_owner_user_id="")
        self.assertIn("every read is refused until you choose a reporting user", self.page()[1]["rights"])

    def test_05_token_per_person(self):
        self.owner.write({GROUPS: [Command.link(self.group.id)]})
        self.set(token_hash="a" * 64, token_read_mode="per_member", channel_restrict_to_group="True")
        _r, p = self.page()
        self.assertIn("runs as that person's Odoo user", p["rights"])
        self.assertIn("An administrator's reads, and reads that name nobody, run as the reporting user", p["rights"])
        self.assertNotIn("Legacy", p["rights"])
        self.assertNotIn("refused", p["rights"])
        self.set(channel_restrict_to_group="False")
        self.assertIn("refused now: Only members of the STYD group is off", self.page()[1]["rights"])

    def test_06_token_legacy(self):
        self.set(token_hash="a" * 64, token_read_mode="sudo", channel_restrict_to_group="True")
        _r, p = self.page()
        self.assertIn("Legacy mode, not recommended", p["rights"])
        self.assertIn("in the companies of the reporting user (", p["rights"])
        self.assertIn("access rights and record rules are not applied", p["rights"])
        self.assertIn("The Legacy reads of the bridge token do not check the group.", p["rights"])
        self.set(connector_owner_user_id="")
        p = self.page()[1]
        self.assertIn("in every company, because no reporting user is chosen", p["rights"])
        self.assertIn("are refused until you choose a reporting user", p["rights"])

    def test_07_outbound_without_and_with_discuss(self):
        row = self.make_pairing(owner=self.owner, label="Harbor & <i>Co</i>")
        row.status_code = "ok"
        _r, p = self.page()
        self.assertIn("Outbound connection with the STYD workspace Harbor & <i>Co</i>", p["connection"])
        self.assertNotIn("<i>Co", self.whole)
        self.assertNotIn("Bridge token", " ".join(p.values()))
        self.assertIn("runs as the Odoo user of the person who asks", p["rights"])
        self.assertIn("the reporting user chosen at the pairing (Reporting <b>Harbor</b>)", p["rights"])
        self.assertIn("any active internal user can be read as, administrators included", p["rights"])
        self.assertIn("The Discuss assistant is off: no question is sent", p["leaves"])
        self.assertNotIn(row.secret, self.whole)
        self.set(discuss_enabled="True")
        p = self.page()[1]
        self.assertIn("The Discuss assistant is on: a question written to it is sent to STYD", p["leaves"])

    def test_08_discuss_on_with_the_token_only(self):
        self.set(token_hash="a" * 64, discuss_enabled="True")
        self.assertIn("no outbound connection answers it: no question is sent", self.page()[1]["leaves"])

    def test_09_waiting_and_broken_pairings(self):
        row = self.make_pairing(label="Harbor", state="waiting_approval")
        _r, p = self.page()
        self.assertIn("asks to connect. It reads nothing before an administrator approves it", p["connection"])
        self.assertIn("STYD can read nothing", p["connection"])
        row.write({"state": "active", "status_code": "not_paired"})
        self.assertIn("approved here, but it does not work", self.page()[1]["connection"])

    def test_10_the_addresses_are_the_ones_the_code_opens(self):
        import odoo.addons.styd_odoo_bridge as addon
        folder = os.path.join(os.path.dirname(addon.__file__), "controllers")
        code = "\n".join(open(os.path.join(folder, f), encoding="utf-8").read()
                         for f in sorted(os.listdir(folder)) if f.endswith(".py"))
        from odoo.addons.styd_odoo_bridge.models import bridge_channel_protocol as proto
        code = code.replace("proto.WAKE_PATH", '"%s"' % proto.WAKE_PATH)
        routes = {(re.sub(r"<\w+>", "...", path), method) for path, method in re.findall(
            r'@http\.route\(\s*"([^"]+)".*?methods=\["(\w+)"\]', code, re.S)}
        self.assertEqual(len(routes), code.count("@http.route("))
        tree = lhtml.fromstring(self.env.ref("styd_odoo_bridge.view_styd_bridge_status_form").arch_db)
        shown = {(c.text_content(), tr.xpath("./td")[1].text_content())
                 for tr in tree.xpath("//tbody/tr") for c in tr.xpath(".//code")}
        self.assertEqual(shown, routes)

    def test_11_the_old_sentences_are_gone_and_only_admins_read_it(self):
        arch = self.env.ref("styd_odoo_bridge.view_styd_bridge_status_form").arch_db
        for old in ("read-only HTTP GET", "exactly what it can access", "does not send prompts", "can read today"):
            self.assertNotIn(old, arch)
        with self.assertRaises(AccessError):
            self.env[STATUS].with_user(self.owner).create({}).connection_html
