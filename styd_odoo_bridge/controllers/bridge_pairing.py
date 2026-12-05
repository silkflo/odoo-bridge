"""The Approve / Refuse buttons of a pairing request in Discuss.

A GET by the logged-in Odoo user (``auth="user"``: anyone else is sent to the
login page first). It acts only for the administrator the request was posted
to, with the request's one-time token, while the pairing still waits for
approval; then it opens the pairing screen, which shows the result. Anything
else changes nothing and opens the same screen.
"""

import logging

from odoo import http
from odoo.http import request

from odoo.addons.styd_odoo_bridge.models import bridge_discuss as discuss_mod

_logger = logging.getLogger(__name__)


class StydBridgePairingDecide(http.Controller):
    @http.route("/styd_bridge/pairing/decide", type="http", auth="user", methods=["GET"])
    def decide(self, p=None, t=None, d=None, **_kw):
        outcome = request.env["styd.odoo.bridge.channel.wizard"]._decide_from_discuss(p, t, d)
        _logger.info("STYD channel: pairing decision from Discuss by uid %s: %s", request.env.uid, outcome)
        screen = discuss_mod.screen_url(request.env, discuss_mod.PAIRING_ACTION_XMLID) or "/web"
        return request.redirect(screen)
