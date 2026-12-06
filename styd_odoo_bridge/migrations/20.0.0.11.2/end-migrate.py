"""Upgrade to 0.11.2: one pairing row per STYD workspace.

A connection archived in STYD and brought back with a new code left its old
pairing row next to the new one (STYD no longer knows the old one). Discuss
then saw "several workspaces" and the pairing screen showed the old row as
connected. For each approved pairing of this database, newest first, the older
rows of the SAME workspace are removed (one access log row each); rows of other
workspaces stay, nothing else is deleted. "Workspace answering in Discuss" is
then set to the only workspace when there is one. Never fails the upgrade.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    try:
        with cr.savepoint():
            env = api.Environment(cr, SUPERUSER_ID, {})
            removed = env["styd.odoo.bridge.pairing"].sudo()._retire_duplicates()
            if removed:
                _logger.info("STYD channel: %s older pairing row(s) of a re-paired workspace removed", removed)
    except Exception:
        _logger.exception("STYD channel: duplicate pairing rows not cleaned by the upgrade")
