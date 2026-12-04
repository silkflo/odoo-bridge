"""Every upgrade, before this module's data loads: give the NOT NULL columns
that modules loaded after this one add to the tables its data writes a column
DEFAULT equal to the field's own default (see upgrade_guard.py). NOT NULL is
never dropped. Loaded by path: the module's new code is not imported yet."""
import importlib.util
import os

from odoo import SUPERUSER_ID, api


def load_guard():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, "upgrade_guard.py")
    spec = importlib.util.spec_from_file_location("styd_odoo_bridge_upgrade_guard", path)
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    return guard


def migrate(cr, version):
    if not version:
        return
    load_guard().set_defaults(api.Environment(cr, SUPERUSER_ID, {}))
