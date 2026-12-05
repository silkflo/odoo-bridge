"""Every upgrade, once every module is loaded: drop the column DEFAULTs that
pre-guard set (see upgrade_guard.py). If the upgrade stopped before this step,
they are dropped at the next registry load or the next upgrade."""
from odoo.addons.styd_odoo_bridge import upgrade_guard


def migrate(cr, version):
    if not version:
        return
    upgrade_guard.drop_defaults(cr)
