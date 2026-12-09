"""Default tests: what this module's tests may do on a customer's own database.

Odoo runs the tests of every installed module on the customer's database (Odoo.sh
builds). There the module's tests reach no network, start no channel thread, and
the module itself depends on no optional app. Nothing is created here."""

import ast
import os

import requests

from odoo.modules.module import get_module_path
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.styd_odoo_bridge.models import bridge_channel as channel
from odoo.addons.styd_odoo_bridge.models import bridge_discuss as discuss


@tagged("post_install", "-at_install")
class TestCustomerSafety(TransactionCase):
    def test_01_under_test_is_seen(self):
        self.assertTrue(channel.under_test())

    def test_02_no_post_to_a_real_hub_under_test(self):
        sent = []
        self.patch(requests.Session, "send", lambda *args, **kw: sent.append(args) or None)
        client = channel.HubClient("https://hub.example.com", verify=True)
        with self.assertRaises(requests.ConnectionError):
            client.post(channel.PATH_PAIR, b"{}")
        self.assertEqual(sent, [], "nothing left this machine")
        default = channel.HubClient(channel.DEFAULT_HUB_URL, verify=True)
        with self.assertRaises(requests.ConnectionError):
            default.post(channel.PATH_EVENT, b"{}")
        self.assertEqual(sent, [])
        self.assertTrue(channel.is_loopback_url("http://127.0.0.1:8080"))
        self.assertFalse(channel.is_loopback_url(channel.DEFAULT_HUB_URL))

    def test_03_watchdog_starts_no_thread_under_test(self):
        Keeper = self.env["styd.odoo.bridge.channel"]
        started = []
        self.patch(channel, "ensure_runner", lambda dbname: started.append(dbname) or "started")
        self.patch(type(Keeper), "_channel_wanted", lambda self: True)
        self.assertEqual(Keeper._cron_keeper(), "idle_under_test")
        self.assertEqual(started, [])

    def test_04_no_hard_dependency_on_optional_apps(self):
        path = os.path.join(get_module_path("styd_odoo_bridge"), "__manifest__.py")
        with open(path, encoding="utf-8") as handle:
            manifest = ast.literal_eval(handle.read())
        # (Odoo 16: base_setup too. Its settings form is the one this module's settings
        #  view inherits, and mail itself depends on it: never an optional app.)
        self.assertEqual(manifest["depends"], ["base", "base_setup", "mail"])
        self.assertFalse(manifest.get("demo"), "no demo data of ours")

    def test_05_settings_say_when_the_assistant_contact_is_missing(self):
        """A database that refused the assistant's contact (see ensure_bot) says so in the
        Bridge settings. Nothing is created: the contact is looked up, then a missing one
        is simulated with an xml id that does not exist."""
        Settings = self.env["res.config.settings"]
        exists = bool(self.env.ref(discuss.BOT_XMLID, raise_if_not_found=False))
        self.assertEqual(Settings.new({}).styd_discuss_contact_missing, not exists)
        self.patch(discuss, "BOT_XMLID", "styd_odoo_bridge.styd_gate_no_such_contact")
        self.assertTrue(Settings.new({}).styd_discuss_contact_missing)
        arch = self.env.ref("styd_odoo_bridge.res_config_settings_view_form_styd_bridge").arch
        self.assertIn('id="styd_discuss_contact_missing"', arch)
