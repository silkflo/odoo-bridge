"""Install hook: the Discuss assistant's bot partner is created from code, once
the module's data is loaded, never from a data file (see ensure_bot)."""

from odoo import SUPERUSER_ID, api

from .models.bridge_discuss import ensure_bot


def post_init_hook(cr, registry):
    env = api.Environment(cr, SUPERUSER_ID, {})
    ensure_bot(env)
