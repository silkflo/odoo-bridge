"""Fixes after the real-install test S12 (audits/S12_REAL_INSTALL_TEST.md).

* B4: Settings showed the "Bridge Token" indicator off while a token was
  configured (the form's first onchange never ran its compute before Odoo 20).
* L2: no user-facing text says "connector owner" any more: it is the
  "Reporting user", as in Settings.
* L3: the pairing banner's time carries its zone (the table below is in UTC).
* L5: a Bridge that is on with no token configured answers 409
  bridge_token_missing (a setup state), not 500.

B1 (the keeper woken by a handover) is in test_channel_handover.py.

The default tests read only what every database has (the administrator) and
create no business record. The HTTP test is deep. All data is made up."""

import ast
import datetime
import glob
import hashlib
import os
import re

from odoo import SUPERUSER_ID, release
from odoo.exceptions import UserError
from odoo.modules.module import get_module_path
from odoo.tests import Form, tagged
from odoo.tests.common import HttpCase, TransactionCase

from odoo.addons.styd_odoo_bridge.controllers import bridge_api
from odoo.addons.styd_odoo_bridge.models import bridge_channel_pair as pair
from odoo.addons.styd_odoo_bridge.models import bridge_discuss_text as text_mod

TOKEN = "styd-test-token-s12-fictional-0123456789"
FIELD = "styd_bridge_token_configured"
# "Connector owner" in every language of the module's texts.
OLD_WORDING = re.compile(
    r"connector[ -]owner|connector-eigent|propri[eé]taire du connecteur|propietario del conector|"
    r"proprietario del connettore|eigenaar van de connector|propriet[aá]rio do conector", re.I)


def onchange_spec(fnames):
    if int(release.version_info[0]) >= 17:
        return {fname: {} for fname in fnames}
    return {fname: "1" for fname in fnames}


class S12Case(TransactionCase):
    def setUp(self):
        super().setUp()
        self.service = self.env["styd.odoo.bridge.service"].sudo()
        self.admin = self.env.ref("base.user_admin")

    def set_token(self, configured):
        self.service._icp_set("styd_odoo_bridge.token", False)
        self.service._icp_set("styd_odoo_bridge.token_hash",
                              hashlib.sha256(TOKEN.encode("utf-8")).hexdigest() if configured else False)

    def settings_onchange(self):
        """What the web client asks when it opens Settings: the first onchange of a new record."""
        Settings = self.env["res.config.settings"].with_user(self.admin)
        return Settings.onchange({}, [], onchange_spec([FIELD]))["value"]


@tagged("post_install", "-at_install")
class TestS12Settings(S12Case):
    def test_01_token_indicator_in_the_first_onchange(self):
        """B4: the value the form opens with, not only a saved record's."""
        self.set_token(False)
        self.assertFalse(self.settings_onchange()[FIELD])
        self.set_token(True)
        self.assertTrue(self.settings_onchange()[FIELD], "a token is configured: the indicator is on")
        # The legacy plaintext token counts too (as on Connection Setup).
        self.service._icp_set("styd_odoo_bridge.token_hash", False)
        self.service._icp_set("styd_odoo_bridge.token", "legacy-fictional-value")
        self.assertTrue(self.settings_onchange()[FIELD])

    def test_02_token_indicator_from_get_values(self):
        self.set_token(True)
        self.assertTrue(self.env["res.config.settings"].with_user(self.admin).get_values()[FIELD])
        self.set_token(False)
        self.assertFalse(self.env["res.config.settings"].with_user(self.admin).get_values()[FIELD])


@tagged("post_install", "-at_install")
class TestS12Wording(S12Case):
    def test_01_no_connector_owner_in_user_facing_texts(self):
        """L2: every string the module can show (not its docstrings or comments)."""
        root = get_module_path("styd_odoo_bridge")
        found = []
        for path in sorted(glob.glob(os.path.join(root, "*.py")) + glob.glob(os.path.join(root, "models", "*.py"))
                           + glob.glob(os.path.join(root, "controllers", "*.py"))):
            with open(path, encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            docstrings = set()
            for node in ast.walk(tree):
                body = getattr(node, "body", None)
                if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and body \
                        and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                    docstrings.add(id(body[0].value))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings \
                        and OLD_WORDING.search(node.value):
                    found.append("%s:%s" % (os.path.relpath(path, root), node.lineno))
        for path in sorted(glob.glob(os.path.join(root, "views", "*.xml")) + glob.glob(os.path.join(root, "data", "*.xml"))
                           + glob.glob(os.path.join(root, "static", "src", "**", "*.*"), recursive=True)):
            with open(path, encoding="utf-8") as fh:
                if OLD_WORDING.search(fh.read()):
                    found.append(os.path.relpath(path, root))
        self.assertEqual(found, [], "user-facing texts say 'Reporting user', as Settings does")

    def test_02_the_three_texts_of_the_audit(self):
        # The pairing screen's box under the "Reporting user" field, in every language.
        en = text_mod.say("page_owner_admin", "en_US")
        self.assertTrue(en.startswith("The reporting user is an Odoo administrator."), en)
        for lang, value in text_mod.MESSAGES["page_owner_admin"].items():
            self.assertNotRegex(value, OLD_WORDING, lang)
        # The pairing's UserError.
        with self.assertRaises(UserError) as ctx:
            pair.check_owner(self.env["res.users"].browse(SUPERUSER_ID))
        self.assertIn("reporting user", str(ctx.exception.args[0]))
        # The API detail of access_denied as the reporting user.
        self.assertEqual(bridge_api.StydBridgeApi.OWNER_ACCESS_DENIED_DETAIL,
                         "The reporting user's Odoo access rights do not allow this read.")


@tagged("post_install", "-at_install")
class TestS12PairingTime(S12Case):
    ZONE = re.compile(r"^2026-12-11 \d\d:\d\d (UTC[+-]\d\d(:?\d\d)?|UTC|[A-Z]{2,5})$")

    def local(self, tz):
        return self.env["styd.odoo.bridge.channel.wizard"].with_context(tz=tz)._local_time(
            datetime.datetime(2026, 12, 11, 13, 42))

    def test_01_banner_time_names_its_zone(self):
        """L3: "since 2026-12-11 14:42" had no zone; the table below is in UTC."""
        self.assertEqual(self.local("Europe/Brussels"), "2026-12-11 14:42 CET")
        self.assertEqual(self.local("UTC"), "2026-12-11 13:42 UTC")
        riyadh = self.local("Asia/Riyadh")  # a zone named "+03" by the tz database
        self.assertTrue(riyadh.startswith("2026-12-11 16:42 "), riyadh)
        self.assertRegex(riyadh, self.ZONE)
        self.assertNotRegex(riyadh, r" [+-]\d", "an offset alone is written UTC+03")
        self.assertEqual(self.env["styd.odoo.bridge.channel.wizard"]._local_time(False), "-")


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestS12SettingsForm(S12Case):
    def test_01_settings_form_shows_the_token(self):
        """B4 through Form(res.config.settings), as the web client opens Settings."""
        self.set_token(True)
        form = Form(self.env["res.config.settings"].with_user(self.admin))
        self.assertTrue(getattr(form, FIELD))
        self.set_token(False)
        form = Form(self.env["res.config.settings"].with_user(self.admin))
        self.assertFalse(getattr(form, FIELD))


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestS12TokenMissing(HttpCase):
    def test_01_bridge_on_without_token_answers_409(self):
        """L5: a setup state, not a server error; the same error code as before."""
        service = self.env["styd.odoo.bridge.service"].sudo()
        service._icp_set("styd_odoo_bridge.enabled", "True")
        service._icp_set("styd_odoo_bridge.token_hash", False)
        service._icp_set("styd_odoo_bridge.token", False)
        for path in ("/styd_bridge/v1/health", "/styd_bridge/v1/models"):
            res = self.url_open(path, headers={"Authorization": "Bearer %s" % TOKEN})
            self.assertEqual(res.status_code, 409, path)
            body = res.json()
            self.assertEqual((body.get("ok"), body.get("error")), (False, "bridge_token_missing"), body)
        log = self.env["styd.odoo.bridge.access.log"].sudo().search(
            [("reason_code", "=", "bridge_token_missing")], order="id desc", limit=1)
        self.assertEqual(log.http_status, 409)
