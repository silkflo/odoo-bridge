"""0.11.1: an upgrade from 0.10 failed when Accounting is installed. The module's
data files created the Discuss bot as a res.partner record; an upgrade loads
this module before account (not a dependency), so the partner was inserted
without account's required autopost_bills and the upgrade rolled back.

The rules kept here (upgrade_guard.py): a data file never creates a business
record (the bot is created from code by ensure_bot and keeps its xml id); the
technical records it must create (views, menus, crons...) are covered by the
upgrade guard, which lifts the NOT NULL of columns added by modules loaded
later (website's ir_ui_view.visibility on Odoo 20) and sets it again at the end."""

from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.styd_odoo_bridge import upgrade_guard as guard
from odoo.addons.styd_odoo_bridge.models import bridge_discuss as discuss

# Technical models a data file of this module may create. A business model
# (res.partner, res.company, product.*, ...) is never one of them.
DATA_MODELS = {
    "ir.access", "ir.model.access", "ir.rule", "res.groups", "res.groups.privilege", "ir.module.category",
    "ir.cron", "ir.ui.view", "ir.ui.menu", "ir.actions.act_window", "ir.actions.server",
    "ir.actions.client", "ir.config_parameter",
}


@tagged("post_install", "-at_install")
class TestUpgradeSafeData(TransactionCase):

    def test_u01_data_files_create_technical_records_only(self):
        models = guard.data_record_models()
        self.assertNotIn("res.partner", models, "the bot partner is created from code, never from a data file")
        self.assertEqual({m: f for m, f in models.items() if m not in DATA_MODELS}, {})

    def test_u02_foreign_required_fields_are_guarded(self):
        """With whatever is installed (account, website in the Docker tests), a
        required field that a module outside this one's dependencies adds to a
        table this module's data writes is covered by the upgrade guard: the
        table is guarded and the field has a plain default to fill nulls with."""
        closure = guard.dependency_closure(self.env.cr)
        tables = set(guard.guarded_tables(self.env))
        bad = []
        for model in list(guard.data_record_models()) + list(guard.META_MODELS):
            if model not in self.env:
                continue
            Model = self.env[model]
            for name, field in Model._fields.items():
                if not (field.required and field.store and field.column_type):
                    continue
                if not set(getattr(field, "_modules", None) or ()) - closure:
                    continue
                default = Model.default_get([name]).get(name)
                guarded = self.env[field.model_name]._table in tables
                plain = default is not None and isinstance(default, (str, int, float, bool))
                if not (guarded and plain):
                    bad.append("%s.%s" % (model, name))
        self.assertEqual(bad, [])

    def test_u02b_guard_lifts_unknown_not_null_columns(self):
        """A NOT NULL column the registry does not know (as during an upgrade,
        before website loads) is lifted by the pre- guard; known ones are not."""
        cr = self.env.cr
        cr.execute("ALTER TABLE ir_ui_view ADD COLUMN x_styd_probe varchar NOT NULL DEFAULT 'x'")
        cr.execute("ALTER TABLE ir_ui_view ALTER COLUMN x_styd_probe DROP DEFAULT")
        relaxed = guard.relax(self.env)
        self.assertEqual(relaxed, [("ir_ui_view", "x_styd_probe")])
        self.assertIn("x_styd_probe", guard._columns(cr, "ir_ui_view", nullable=True))
        self.assertNotIn("name", guard._columns(cr, "ir_ui_view", nullable=True))
        self.assertEqual(guard.restore(self.env), [], "nothing of a foreign module to set again here")
        self.assertIn("ir_ui_view", guard.guarded_tables(self.env))
        self.assertIn("ir_act_server", guard.guarded_tables(self.env), "ir.cron rows are ir_act_server rows")

    def test_u03_bot_exists_with_its_xml_id(self):
        bot = self.env.ref(discuss.BOT_XMLID)
        self.assertEqual(bot._name, "res.partner")
        self.assertEqual(bot.name, discuss.BOT_NAME)
        self.assertTrue(bot.image_1920)
        self.assertFalse(bot.user_ids, "no user: no login, no seat")
        module, name = discuss.BOT_XMLID.split(".")
        row = self.env["ir.model.data"].sudo().search([("module", "=", module), ("name", "=", name)])
        self.assertEqual((len(row), row.res_id, row.noupdate), (1, bot.id, True),
                         "noupdate: an upgrade never deletes it; an uninstall removes it")
        self.assertEqual(self.env["styd.discuss.question"].sudo()._bot(), bot)

    def test_u04_bot_recreated_at_first_use_when_missing(self):
        Question = self.env["styd.discuss.question"].sudo()
        old = self.env.ref(discuss.BOT_XMLID)
        old.unlink()
        self.assertFalse(Question._bot(create=False), "a lookup never creates it")
        bot = Question._bot()
        self.assertTrue(bot)
        self.assertNotEqual(bot.id, old.id)
        self.assertEqual(self.env.ref(discuss.BOT_XMLID), bot)
        self.assertEqual(Question._bot(), bot, "created once")
        self.assertEqual(self.env["res.partner"].sudo().search_count([("name", "=", discuss.BOT_NAME)]), 1)

    def test_u05_registry_complete_at_runtime(self):
        self.assertEqual(discuss._registry_lacks_required_columns(self.env, "res.partner"), [])
