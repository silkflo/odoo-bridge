// Speak To Your Database > Connect without opening a port: the screen refreshes
// itself while a code or an approval waits. Every few seconds it asks the server
// whether what it shows changed (poll_pairing, admins only, reads states only)
// and reloads itself when it did: the code typed, approved, refused or expired.
// Odoo 15 (legacy form views).
odoo.define("styd_odoo_bridge.pairing_poll", function (require) {
    "use strict";

    const AbstractField = require("web.AbstractField");
    const fieldRegistry = require("web.field_registry");

    const MODEL = "styd.odoo.bridge.channel.wizard";
    const INTERVAL_MS = 3000;
    const MAX_MS = 30 * 60 * 1000;
    const MAX_FAILURES = 5;

    const StydPairingPoll = AbstractField.extend({
        supportedFieldTypes: ["char"],

        init: function () {
            this._super.apply(this, arguments);
            this._timer = null;
            this._busy = false;
            this._stopped = false;
            this._failures = 0;
        },

        start: function () {
            this.$el.addClass("o_styd_pairing_poll d-none");
            if (this.recordData.poll_watch) {
                const until = Date.now() + MAX_MS;
                this._timer = setInterval(() => (Date.now() > until ? this._stop() : this._tick()), INTERVAL_MS);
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
        },

        _tick: function () {
            if (this._busy || this._stopped) {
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
                    // The code stays on screen only while it still waits (the server checks).
                    const context = Object.assign({}, this.record.context || {}, res.reload.context || {});
                    this.do_action(Object.assign({}, res.reload, { context: context }), {
                        stackPosition: "replaceCurrentAction",
                    });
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
