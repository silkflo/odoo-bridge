"""Web traffic keeps the outbound channel running (Odoo.sh safety net).

Odoo.sh runs scheduled actions best-effort (never more often than every 5
minutes on production, a few times a day on staging and development builds)
and recycles its workers every few minutes, so the one-minute keeper cron can
leave the channel down for a long time there. Every web request of a database
calls the channel's entry point, at most once per 30 s per process, in a
thread of its own (``bridge_channel.ensure_channel_from_web``).

The hook is ``ir.http._post_dispatch(response)``, a classmethod with the same
signature on Odoo 16, 17, 18, 19 and 20. Odoo calls it once a controller has
built its response, for every route of the database (the web client, JSON-RPC,
XML-RPC, /web/login, website pages, portal), never for /web/static files (no
database) nor for a request whose controller failed. It costs the request
nothing it waits on: the work runs after it, in another thread, and the fast
path reads no table. Where the versions differ:

* 16 and 17: ``Request._serve_ir_http`` calls it after the route, inside
  ``service.model.retrying`` (a retried request calls it again: harmless, the
  30 s guard holds). A page served by ``ir.http._serve_fallback`` (no route
  matched: website pages by URL, attachment URLs) goes to the dispatcher's
  ``post_dispatch`` only, so those pages do not reach this hook there.
* 18 and 19: ``Request._serve_ir_http`` and ``_serve_ir_http_fallback`` both
  call it, inside ``_transactioning`` (the route's cursor may be read-only:
  nothing here uses it).
* 20: the same two calls, moved to ``odoo/http/router.py``
  (``serve_ir_http``, ``_serve_ir_http_fallback``).

``_pre_dispatch`` would run before the controller; ``_dispatch`` and
``_authenticate`` changed arguments over these versions (20:
``_authenticate_explicit(routing)``). ``_post_dispatch`` is the one hook that
is the same, after the work, on all five.
"""

from odoo import models
from odoo.http import request

from . import bridge_channel as channel


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    @classmethod
    def _post_dispatch(cls, response):
        res = super()._post_dispatch(response)
        try:
            dbname = request.db
            if dbname:
                channel.ensure_channel_from_web(dbname)
        except Exception:  # the request is served whatever happens here
            pass
        return res
