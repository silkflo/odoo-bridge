"""Every upgrade, once every module is loaded: fill the nulls the upgrade left in
the columns pre-guard lifted, with each field's own default, and set NOT NULL
again (see upgrade_guard.py)."""
from odoo import SUPERUSER_ID, api

from odoo.addons.styd_odoo_bridge import upgrade_guard


def migrate(cr, version):
    if not version:
        return
    upgrade_guard.restore(api.Environment(cr, SUPERUSER_ID, {}))
