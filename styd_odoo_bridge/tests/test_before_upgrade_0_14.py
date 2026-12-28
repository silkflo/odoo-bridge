"""New files, "Upgrade" not clicked yet: Odoo opens the views of 0.13.2, kept in the database,
on the code of 0.14. Every field and every button they name must still be there."""

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged

STATUS = "styd.odoo.bridge.status"
# Model: (fields, buttons) of the views of 0.13.2, the same on Odoo 19 and 20.
VIEWS_0_13_2 = {
    "res.config.settings": ([
        "styd_bridge_channel_ca_bundle", "styd_bridge_channel_restrict_group",
        "styd_bridge_connector_owner_user_id", "styd_bridge_enabled", "styd_bridge_member_key_once",
        "styd_bridge_member_key_set", "styd_bridge_reporting_user_is_admin",
        "styd_bridge_reporting_user_outside_group", "styd_bridge_token_configured", "styd_bridge_token_read_mode",
        "styd_discuss_answer_in_channel", "styd_discuss_audience", "styd_discuss_contact_missing",
        "styd_discuss_enabled", "styd_discuss_group_id", "styd_discuss_pairing", "styd_discuss_pairing_missing",
        "styd_discuss_rate_db_hour", "styd_discuss_rate_user_hour", "styd_discuss_user_ids",
    ], [
        "action_styd_bridge_regenerate_member_key",
    ]),
    "styd.odoo.bridge.access.log": ([
        "create_date", "detail", "duration_ms", "endpoint", "http_status", "member_uid", "method", "outcome",
        "pairing_ref", "reason_code", "repeat_count", "row_count", "source_ip", "token_fingerprint",
    ], []),
    "styd.odoo.bridge.channel.wizard": ([
        "approval_html", "approval_row_id", "bridge_enabled", "code_note_html", "code_title_html",
        "connected_html", "connected_row_id", "display_name", "has_approval", "has_pair_code", "has_stale",
        "intro_html", "is_connected", "owner_admin_html", "owner_is_admin", "owner_user_id", "page_title",
        "pair_code", "pairing_choice", "pairings_html", "poll_key", "poll_watch", "stale_html", "steps_html",
    ], [
        "action_approve", "action_cancel_code", "action_disconnect", "action_enable_bridge", "action_forget",
        "action_refresh", "action_refuse", "action_rotate", "action_show_code", "action_unpair",
    ]),
    "styd.odoo.bridge.setup.wizard": ([
        "base_url", "base_url_http_behind_https", "bridge_enabled", "connector_owner_user_id", "generated_token",
        "has_generated_token", "legacy_plaintext_token_present", "token_configured",
    ], [
        "action_generate_token", "action_open_access_logs", "action_open_bridge_status", "action_open_settings",
        "action_revoke_token", "action_rotate_token", "action_save_settings",
    ]),
    "styd.odoo.bridge.status": ([
        "audit_denied_count", "audit_error_count", "audit_granted_count", "audit_last_access", "audit_total_count",
        "bridge_enabled", "bridge_version", "connector_owner_display", "database_uuid", "legacy_token_present",
        "odoo_edition", "odoo_series", "odoo_version", "supported_features", "token_configured",
    ], [
        "action_open_access_logs", "action_open_connection_setup", "action_refresh_status",
    ]),
}


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestBeforeUpgrade(TransactionCase):
    def test_01_the_views_of_0_13_2_find_their_fields_and_buttons(self):
        missing = []
        for model, (names, buttons) in VIEWS_0_13_2.items():
            Model = self.env[model]
            missing += ["%s.%s" % (model, name) for name in names if name not in Model._fields]
            missing += ["%s.%s()" % (model, name) for name in buttons if not callable(getattr(Model, name, None))]
        self.assertFalse(missing, "asked by the views of 0.13.2, gone from the code")

    def test_02_the_page_of_0_13_2_opens(self):
        names, _buttons = VIEWS_0_13_2[STATUS]
        self.env["ir.ui.view"].create({
            "name": "the page of 0.13.2", "model": STATUS, "type": "form", "priority": 1,
            "arch": "<form><sheet>%s</sheet></form>" % "".join('<field name="%s"/>' % name for name in names)})
        admin = self.env.ref("base.user_admin")
        page = self.env[STATUS].with_user(admin).create({})
        values = page.read(names)[0]
        service = self.env["styd.odoo.bridge.service"]
        self.assertEqual(values["odoo_series"], service._get_odoo_series())
        self.assertEqual(values["supported_features"], ", ".join(service._get_supported_features()))
        self.assertTrue(values["odoo_series"] and values["supported_features"])
        with self.assertRaises(AccessError):
            self.env[STATUS].with_user(self.env.ref("base.public_user")).new({}).supported_features

    def test_03_the_new_page_does_not_show_them(self):
        arch = self.env.ref("styd_odoo_bridge.view_styd_bridge_status_form").arch_db
        self.assertNotIn("supported_features", arch)
        self.assertNotIn("odoo_series", arch)
