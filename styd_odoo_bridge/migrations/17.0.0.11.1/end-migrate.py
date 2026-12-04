"""Upgrade to 0.11.1: create the Discuss assistant's bot partner from code.

0.11.0 created it from data/discuss_data.xml. An upgrade from 0.10 loads this
module before account (not a dependency), so that partner was inserted while
the registry did not know account's required res.partner fields, and the
upgrade failed (NotNullViolation on res_partner.autopost_bills). The partner is
no longer a data record; this end- script runs once every installed module is
loaded and creates it if missing (an install of 0.11.0 already has it: kept).
It never fails the upgrade: on an error the bot is created at its first use.
"""
import logging

from odoo import SUPERUSER_ID, api

from odoo.addons.styd_odoo_bridge.models.bridge_discuss import ensure_bot

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    try:
        with cr.savepoint():
            ensure_bot(api.Environment(cr, SUPERUSER_ID, {}))
    except Exception:
        _logger.exception("STYD discuss: bot partner not created by the upgrade; it is created at first use")
