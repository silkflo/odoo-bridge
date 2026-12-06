// Speak To Your Database > Connect without opening a port: the screen refreshes
// itself while a code or an approval waits. Every few seconds it asks the server
// whether what it shows changed (poll_pairing, admins only, reads states only)
// and reloads itself when it did: the code typed, approved, refused or expired.
// It asks at once when the tab comes back to the front (a browser slows down the
// timers of a tab in the background: the code is typed in another tab), and a
// few failed asks never stop it.
// Odoo 15 (legacy form views).
odoo.define("styd_odoo_bridge.pairing_poll", function (require) {
    "use strict";

    const AbstractField = require("web.AbstractField");
    const fieldRegistry = require("web.field_registry");

    const MODEL = "styd.odoo.bridge.channel.wizard";
    const INTERVAL_MS = 3000;
    const MAX_MS = 30 * 60 * 1000;
    const MAX_FAILURES = 20;

    const StydPairingPoll = AbstractField.extend({
        supportedFieldTypes: ["char"],

        init: function () {
            this._super.apply(this, arguments);
            this._timer = null;
            this._busy = false;
            this._stopped = false;
            this._failures = 0;
            this._onFront = () => {
                if (document.visibilityState === "visible") {
                    this._tick();
                }
            };
        },

        start: function () {
            this.$el.addClass("o_styd_pairing_poll d-none");
            // A code on screen or a request to approve: keep asking (the server says
            // when nothing waits any more).
            const data = this.recordData;
            if (data.poll_watch || data.has_pair_code || data.has_approval) {
                this._until = Date.now() + MAX_MS;
                this._timer = setInterval(() => this._tick(), INTERVAL_MS);
                document.addEventListener("visibilitychange", this._onFront);
                window.addEventListener("focus", this._onFront);
            }
            return this._super.apply(this, arguments);
        },

        destroy: function () {
            this._stop();
            this._super.apply(this, arguments);
        },

        _render: function () {},

        _stop: function () {
            this._stopped = true;
            if (this._timer) {
                clearInterval(this._timer);
                this._timer = null;
            }
            document.removeEventListener("visibilitychange", this._onFront);
            window.removeEventListener("focus", this._onFront);
        },

        _reload: function (action) {
            // The code stays on screen only while it still waits (the server checks).
            const context = Object.assign({}, this.record.context || {}, action.context || {});
            const done = this.do_action(Object.assign({}, action, { context: context }), {
                stackPosition: "replaceCurrentAction",
            });
            if (done && (done.guardedCatch || done.catch)) {
                // The web client could not swap the screen: reload the page itself.
                (done.guardedCatch || done.catch).call(done, () => window.location.reload());
            }
        },

        _tick: function () {
            if (this._busy || this._stopped) {
                return;
            }
            if (Date.now() > this._until) {
                this._stop();
                return;
            }
            this._busy = true;
            const call = this._rpc({ model: MODEL, method: "poll_pairing", args: [this.value || ""] });
            call.then((res) => {
                this._busy = false;
                this._failures = 0;
                if (this._stopped) {
                    return;
                }
                if (res && res.reload) {
                    this._stop();
                    this._reload(res.reload);
                } else if (res && !res.watch) {
                    this._stop();
                }
            });
            (call.guardedCatch || call.catch).call(call, () => {
                this._busy = false;
                this._failures += 1;
                if (this._failures >= MAX_FAILURES) {
                    this._stop();
                }
            });
        },
    });

    fieldRegistry.add("styd_pairing_poll", StydPairingPoll);
    return StydPairingPoll;
});
