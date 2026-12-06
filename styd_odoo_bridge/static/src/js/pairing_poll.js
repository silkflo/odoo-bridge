/** @odoo-module **/
// Speak To Your Database > Connect without opening a port: the screen refreshes
// itself while a code or an approval waits. Every few seconds it asks the server
// whether what it shows changed (poll_pairing, admins only, reads states only)
// and reloads itself when it did: the code typed, approved, refused or expired.
// It asks at once when the tab comes back to the front (a browser slows down the
// timers of a tab in the background: the code is typed in another tab), and a
// few failed asks never stop it.
// Odoo 20 (Owl 3: props through useProps).
import { Component, onMounted, onWillUnmount, useProps, xml } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

const MODEL = "styd.odoo.bridge.channel.wizard";
const INTERVAL_MS = 3000;
const MAX_MS = 30 * 60 * 1000;
const MAX_FAILURES = 20;

export class StydPairingPoll extends Component {
    static template = xml`<span class="o_styd_pairing_poll d-none"/>`;
    props = useProps(standardFieldProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.timer = null;
        this.busy = false;
        this.stopped = false;
        this.failures = 0;
        this.onFront = () => {
            if (document.visibilityState === "visible") {
                this.tick();
            }
        };
        onMounted(() => this.start());
        onWillUnmount(() => this.stop());
    }

    get data() {
        return this.props.record.data;
    }

    start() {
        // A code on screen or a request to approve: keep asking (the server says
        // when nothing waits any more).
        if (!this.data.poll_watch && !this.data.has_pair_code && !this.data.has_approval) {
            return;
        }
        this.until = Date.now() + MAX_MS;
        this.timer = setInterval(() => this.tick(), INTERVAL_MS);
        document.addEventListener("visibilitychange", this.onFront);
        window.addEventListener("focus", this.onFront);
    }

    stop() {
        this.stopped = true;
        if (this.timer) {
            clearInterval(this.timer);
            this.timer = null;
        }
        document.removeEventListener("visibilitychange", this.onFront);
        window.removeEventListener("focus", this.onFront);
    }

    async reload(action) {
        // The code stays on screen only while it still waits (the server checks).
        const context = Object.assign({}, this.props.record.context || {}, action.context || {});
        try {
            await this.action.doAction(Object.assign({}, action, { context }), {
                stackPosition: "replaceCurrentAction",
            });
        } catch {
            // The web client could not swap the screen: reload the page itself.
            window.location.reload();
        }
    }

    async tick() {
        if (this.busy || this.stopped) {
            return;
        }
        if (Date.now() > this.until) {
            this.stop();
            return;
        }
        this.busy = true;
        try {
            const res = await this.orm.call(MODEL, "poll_pairing", [this.data[this.props.name] || ""]);
            this.failures = 0;
            if (this.stopped) {
                return;
            }
            if (res && res.reload) {
                this.stop();
                await this.reload(res.reload);
            } else if (res && !res.watch) {
                this.stop();
            }
        } catch {
            this.failures += 1;
            if (this.failures >= MAX_FAILURES) {
                this.stop();
            }
        } finally {
            this.busy = false;
        }
    }
}

registry.category("fields").add("styd_pairing_poll", {
    component: StydPairingPoll,
    supportedTypes: ["char"],
});
