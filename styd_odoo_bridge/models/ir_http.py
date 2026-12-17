"""Web traffic keeps the outbound channel running (Odoo.sh safety net).

Odoo.sh runs scheduled actions best-effort (never more often than every 5
minutes on production, a few times a day on staging and development builds)
and recycles its workers every few minutes, so the one-minute keeper cron can
leave the channel down for a long time there. Every web request of a database
calls the channel's entry point, at most once per 30 s per process, in a
thread of its own (``bridge_channel.ensure_channel_from_web``).

Odoo 15: the hook is ``ir.http._dispatch()``, a classmethod without
arguments. Odoo 15 has no ``_post_dispatch`` (the hook on 16 to 20): its
legacy HTTP layer (``odoo.http.Root.dispatch``) calls ``ir.http._dispatch``
for every route of a database (the web client, JSON-RPC, XML-RPC,
/web/login, website pages, portal), never for /web/static files (no
database). ``_dispatch`` matches the route, authenticates, runs the
controller and returns its response (or the response of
``_handle_exception``); the call here comes after ``super()`` has returned,
so the request's work is done. It costs the request nothing it waits on: the
work runs after it, in another thread, and the fast path reads no table.

The same hook serves the wake-up route (``/styd_bridge/channel/wake``) when
the hub's request comes as ``application/json``, as it always does: Odoo 15's
legacy HTTP layer hands such a request to its JSON-RPC dispatcher, which
refuses the route's ``type="http"`` (and would wrap any answer in a JSON-RPC
envelope). Only a POST to that exact path is served here; it runs the very
checks of the route (``controllers/bridge_wake.serve_wake``) and answers the
same ``{}`` with the same status. Any other request goes to Odoo unchanged.
"""

from odoo import models
from odoo.http import request

from . import bridge_channel as channel
from . import bridge_channel_protocol as proto


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    @classmethod
    def _dispatch(cls):
        wake_response = cls._styd_json_wake()
        if wake_response is not None:
            return wake_response
        res = super()._dispatch()
        try:
            dbname = request.db
            if dbname:
                channel.ensure_channel_from_web(dbname)
        except Exception:  # the request is served whatever happens here
            pass
        return res

    @classmethod
    def _styd_json_wake(cls):
        """Odoo 15: the hub's wake (a POST of ``application/json`` to the wake path)
        answered by the route's own code; None for every other request."""
        httprequest = request.httprequest
        if (httprequest.path != proto.WAKE_PATH or httprequest.method != "POST"
                or getattr(request, "_request_type", None) != "json"):
            return None
        from odoo.addons.styd_odoo_bridge.controllers import bridge_wake

        rule, arguments = cls._match(httprequest.path)
        # The route's own endpoint and auth="none": the session is not saved (save_session=False).
        request.set_handler(rule.endpoint, arguments, "none")
        return bridge_wake.serve_wake()
