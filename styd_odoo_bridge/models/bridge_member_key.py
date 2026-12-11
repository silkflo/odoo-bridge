"""The member signing key of the token path's per_member read mode.

Like the pairing secrets, the key is kept in a model with no access row (Odoo
20's ``ir.access`` has no row that grants nothing): no group reads it through the
ORM, the web client or XML-RPC, and it is never in ``ir.config_parameter`` (which an
administrator can browse). Only module code reads it, with ``sudo()``. HMAC needs
the key itself on this side, so it cannot be stored as a hash like the bearer
token; it is shown once in Settings when generated, then never again.
"""

import secrets

from odoo import fields, models


class StydOdooBridgeMemberKey(models.Model):
    _name = "styd.odoo.bridge.member.key"
    _description = "Speak To Your Database: member signing key (token path)"
    _order = "id desc"

    # Never shown after its first display, never logged.
    key = fields.Char(copy=False, prefetch=False)

    def _current(self):
        return self.sudo().search([], order="id desc", limit=1)

    def _get_key(self):
        """The key, or None (module code only)."""
        return self._current().key or None

    def _regenerate(self):
        """A new key; every older one stops working at once. Returns the new key."""
        key = secrets.token_urlsafe(32)
        rows = self.sudo().search([])
        rows.unlink()
        self.sudo().create({"key": key})
        return key
