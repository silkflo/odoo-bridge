"""0.12.1: what the Connection Setup page and Settings tell an administrator about
the token path (Token path reads, the STYD group, the member signing key, the
step in Speak To Your Database) and the http:// Bridge Base URL behind https.

Default tests: nothing is created but transient records; the same file on 16.0 to 20.0."""

from unittest.mock import patch

from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.styd_odoo_bridge.models import bridge_setup_wizard as wizard_mod

SETUP_VIEW = "styd_odoo_bridge.view_styd_bridge_setup_wizard_form"
SETTINGS_VIEW = "styd_odoo_bridge.res_config_settings_view_form_styd_bridge"


def _arch(env, xmlid):
    return etree.fromstring(env.ref(xmlid).arch.encode("utf-8"))


def _text(node):
    return " ".join(" ".join(node.itertext()).split())


@tagged("post_install", "-at_install")
class TestSetupPage0121(TransactionCase):

    def setUp(self):
        super().setUp()
        self.env = self.env(user=self.env.ref("base.user_admin"))

    def test_01_token_steps_name_everything_per_member_needs(self):
        token = _arch(self.env, SETUP_VIEW).xpath("//div[@id='styd_setup_token']")[0]
        steps = [_text(li) for li in token.xpath(".//ol/li")]
        text = " ".join(steps)
        for words in ("Token path reads", "Only members of the STYD group", "Speak To Your Database: member",
                      "the reporting user", "Member signing key", "Refresh from Odoo", "Add member key", "Replace member key", "Save key"):
            self.assertIn(words, text)
        saved = next(i for i, s in enumerate(steps) if "Save connection" in s)
        key = next(i for i, s in enumerate(steps) if "Refresh from Odoo" in s)
        self.assertGreater(key, saved, "the STYD key step comes after saving the connection")
        self.assertIn("come back to step 4", _text(token))
        self.assertTrue(token.xpath(".//button[@name='action_open_settings']"))

    def test_02_open_settings_button(self):
        wizard = self.env["styd.odoo.bridge.setup.wizard"].create({})
        action = wizard.action_open_settings()
        self.assertEqual(action["res_model"], "res.config.settings")

    def test_03_http_base_url_warning_in_the_view(self):
        box = _arch(self.env, SETUP_VIEW).xpath("//div[@id='styd_setup_base_url_http']")
        self.assertTrue(box)
        text = _text(box[0])
        for words in ("http://", "proxy_mode = True", "X-Forwarded-Proto", "web.base.url.freeze", "https address"):
            self.assertIn(words, text)
        self.assertIn("base_url_http_behind_https", etree.tostring(box[0]).decode())

    def test_04_http_behind_https(self):
        with patch.object(wizard_mod, "_served_over_https", return_value=True):
            self.assertTrue(wizard_mod._http_behind_https("http://odoo.example.test"))
            self.assertTrue(wizard_mod._http_behind_https("HTTP://odoo.example.test"))
            self.assertFalse(wizard_mod._http_behind_https("https://odoo.example.test"))
            self.assertFalse(wizard_mod._http_behind_https(False))
            self.assertFalse(wizard_mod._http_behind_https(""))
        with patch.object(wizard_mod, "_served_over_https", return_value=False):
            self.assertFalse(wizard_mod._http_behind_https("http://odoo.example.test"))
        # No http request here (a test): never a warning.
        self.assertFalse(wizard_mod._served_over_https())

    def test_05_form_carries_the_flag(self):
        Wizard = self.env["styd.odoo.bridge.setup.wizard"]
        self.assertIn("base_url_http_behind_https", Wizard._fields)
        values = Wizard.default_get(list(Wizard._fields))
        self.assertFalse(values.get("base_url_http_behind_https", False))
        self.assertFalse(Wizard.create({}).base_url_http_behind_https)


@tagged("post_install", "-at_install")
class TestSettings0121(TransactionCase):

    def setUp(self):
        super().setUp()
        self.env = self.env(user=self.env.ref("base.user_admin"))

    def test_01_group_switch_right_after_token_path_reads(self):
        ids = [n.get("id") for n in _arch(self.env, SETTINGS_VIEW).iter()
               if (n.get("id") or "").startswith("styd_bridge_") and n.get("id").endswith("_setting")]
        i = ids.index("styd_bridge_token_read_mode_setting")
        self.assertEqual(ids[i + 1], "styd_bridge_channel_restrict_group_setting")
        self.assertEqual(ids.count("styd_bridge_channel_restrict_group_setting"), 1)

    def test_02_warning_before_save_names_people_and_reporting_user(self):
        box = _arch(self.env, SETTINGS_VIEW).xpath("//div[@id='styd_bridge_per_member_needs_group']")[0]
        text = _text(box)
        for words in ("Only members of the STYD group", "before you save", "and the reporting user",
                      "Speak To Your Database: member"):
            self.assertIn(words, text)

    def test_03_key_box_says_the_next_step_in_styd(self):
        box = _arch(self.env, SETTINGS_VIEW).xpath("//div[@id='styd_bridge_member_key_once_box']")[0]
        text = _text(box)
        for words in ("Next, in Speak To Your Database", "Refresh from Odoo", "Add member key", "Replace member key", "Save key"):
            self.assertIn(words, text)

    def test_04_save_without_the_group_still_refused_and_says_reporting_user(self):
        settings = self.env["res.config.settings"].create({
            "styd_bridge_token_read_mode": "per_member",
            "styd_bridge_channel_restrict_group": False,
        })
        with self.assertRaises(UserError) as caught:
            settings._styd_check_token_read_mode()
        self.assertIn("the reporting user", str(caught.exception))
