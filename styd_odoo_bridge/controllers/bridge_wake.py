"""The wake-up route (B2 protocol, section 19; Bridge 0.12 safety net, part 2).

``POST /styd_bridge/channel/wake``: no Odoo user, no session, no CSRF token; the
database is the one Odoo picks for any request (``dbfilter``, ``--database``,
the host name), as for the module's other routes. The checks and the start are
``models/bridge_channel_wake.py``; this route only reads the request, answers
``{}`` with the status, and logs: one line per verified wake, at most one per
remote address and refusal code a minute for refused ones, with a repeat count
(codes only, never the address or a header's value)."""

import logging

from werkzeug.wrappers import Response

from odoo import SUPERUSER_ID, api, http
from odoo.http import request

from odoo.addons.styd_odoo_bridge.models import bridge_channel_protocol as proto
from odoo.addons.styd_odoo_bridge.models import bridge_channel_wake as wake

_logger = logging.getLogger(__name__)


def _body():
    """The raw body bytes, or None when there are more than WAKE_BODY_MAX (never
    read past that)."""
    hr = request.httprequest
    length = hr.content_length
    if length is not None:
        return hr.get_data(cache=True) if length <= proto.WAKE_BODY_MAX else None
    data = hr.stream.read(proto.WAKE_BODY_MAX + 1)
    return data if len(data) <= proto.WAKE_BODY_MAX else None


def serve_wake():
    """Run the wake checks on the current request and build the answer: ``{}``
    with the status. Called by the route, and on Odoo 15 by ``ir.http._dispatch``
    for the hub's request itself: the hub sends the body as ``application/json``,
    which Odoo 15's legacy HTTP layer hands to its JSON-RPC dispatcher, and that
    dispatcher refuses a ``type="http"`` route (and would wrap the answer in a
    JSON-RPC envelope). Same checks, same answers, either way."""
    try:
        headers = {name.lower(): value for name, value in request.httprequest.headers.items()}
        env = api.Environment(request.env.cr, SUPERUSER_ID, {})
        status, what = wake.handle_wake(env.cr.dbname, headers, _body(), wake.pairing_lookup(env))
    except Exception as exc:
        status, what = 500, "error_" + type(exc).__name__
    if status == 202:
        _logger.info("STYD channel: wake accepted (%s)", what)
    else:
        # at most one line per remote address and refusal code a minute, with a count
        try:
            wake.log_refusal(request.httprequest.remote_addr, status, what)
        except Exception:
            pass
    # A werkzeug Response built directly: Odoo 15's JSON-RPC request has no make_response.
    return Response("{}", status=status, headers=[("Content-Type", "application/json"),
                                                  ("Cache-Control", "no-store")])


class StydBridgeWake(http.Controller):

    @http.route(proto.WAKE_PATH, type="http", auth="none", methods=["POST"], csrf=False, save_session=False)
    def channel_wake(self, **_kw):
        return serve_wake()
