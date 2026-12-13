"""Install hook: the Discuss assistant's bot partner is created from code, once
the module's data is loaded, never from a data file (see ensure_bot); a
database whose own code refuses that contact still installs the module, and
the contact is created at its first use, as on upgrade. A new
install reads the bridge token with the reporting user's own Odoo rights
(``reporting_user``); an upgrade never runs this hook, so it keeps the mode it
had (absent: ``sudo``, as before).

Uninstall hook: the module's system parameters (``styd_odoo_bridge.*``: the
Bridge switch, the token hash, the read mode, the reporting user, the channel
and Discuss settings) are not data records of the module, so Odoo would keep
them; they are deleted, and a reinstall starts clean (Bridge off, no token)."""

import logging

from odoo import SUPERUSER_ID, api

from .models.bridge_discuss import ensure_bot
from .models.bridge_service import ICP_TOKEN_READ_MODE, TOKEN_READ_MODE_NEW_INSTALL

PARAM_PREFIX = "styd_odoo_bridge."

_logger = logging.getLogger(__name__)


def post_init_hook(cr, registry):
    env = api.Environment(cr, SUPERUSER_ID, {})
    try:
        with env.cr.savepoint():
            ensure_bot(env)
    except Exception:
        _logger.warning("STYD discuss: the assistant's contact was not created at install; it is "
                        "created at its first use", exc_info=True)
    set_new_install_mode(env)


def set_new_install_mode(env):
    """Store the new-install read mode unless a mode is already stored."""
    service = env["styd.odoo.bridge.service"].sudo()
    if not str(service._icp_get(ICP_TOKEN_READ_MODE, "") or "").strip():
        service._icp_set(ICP_TOKEN_READ_MODE, TOKEN_READ_MODE_NEW_INSTALL)


def delete_module_params(env):
    """Delete every ``styd_odoo_bridge.*`` system parameter; returns their keys."""
    Params = env["ir.config_parameter"].sudo()
    params = Params.search([("key", "=like", PARAM_PREFIX + "%")]).filtered(
        lambda p: p.key.startswith(PARAM_PREFIX))
    keys = params.mapped("key")
    params.unlink()
    return keys


def uninstall_hook(cr, registry):
    delete_module_params(api.Environment(cr, SUPERUSER_ID, {}))
