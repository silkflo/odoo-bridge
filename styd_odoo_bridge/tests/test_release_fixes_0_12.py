"""Fixes after the 0.12 release check (docs/RELEASE_CHECK_0_12.md, F5 and F11).

* F11: a hub that has just started can answer 401 not_paired before its store
  is ready. The module waited 10 minutes at once; it now waits 15, 30, 60, 120,
  240, 480 s and then 600 s on every next refusal, and the first good answer
  starts the ladder again. A 426 (module too old, no common protocol) waits
  600 s instead of an hour.
* F5: the two poll threads of a pairing could write its status at the same
  time; PostgreSQL refused the second write ("could not serialize access") and
  Odoo logged an ERROR line. The writes now go one at a time.

Deep tests (a local fake hub, fictional pairings only)."""

import threading
import time

from odoo.tests import tagged

from odoo.addons.styd_odoo_bridge.models import bridge_channel as channel

from .channel_common import ChannelCase

NOT_PAIRED = {"t": "error", "code": "not_paired"}


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestReleaseFixes012(ChannelCase):
    def _wait_left(self, stream):
        return stream.pause_until - time.monotonic()

    def test_01_not_paired_ladder_then_ten_minutes(self):
        self.assertEqual(channel.NOT_PAIRED_STEPS_S, (15, 30, 60, 120, 240, 480))
        self.assertEqual(channel.NOT_PAIRED_RETRY_S, 600)
        row = self.make_pairing()
        stream = self.make_stream(row)
        self.hub.force("/bridge/v1/poll", 401, NOT_PAIRED, times=9)
        waits = []
        for _i in range(9):
            stream.pause_until = 0.0  # the test does not wait: the next poll goes now
            stream.poll_once()
            self.assertFalse(stream.ready.is_set())
            waits.append(round(self._wait_left(stream)))
        self.assertEqual(waits, [15, 30, 60, 120, 240, 480, 600, 600, 600])
        self.reload()
        self.assertEqual(row.state, "active", "not_paired is never an unpair")
        self.assertEqual(row.status_code, "not_paired")

    def test_02_a_good_answer_starts_the_ladder_again(self):
        row = self.make_pairing()
        stream = self.make_stream(row)
        self.hub.force("/bridge/v1/poll", 401, NOT_PAIRED, times=3)
        for _i in range(3):
            stream.pause_until = 0.0
            stream.poll_once()
        self.assertEqual(stream.not_paired_count, 3)
        stream.pause_until = 0.0
        stream.poll_once()  # the hub knows the pairing again: hello, then a batch
        self.assertTrue(stream.ready.is_set())
        self.assertEqual(stream.not_paired_count, 0)
        self.hub.force("/bridge/v1/poll", 401, NOT_PAIRED)
        stream.poll_once()
        self.assertAlmostEqual(self._wait_left(stream), 15, delta=2)

    def test_03_module_too_old_waits_ten_minutes(self):
        self.assertEqual(channel.TOO_OLD_RETRY_S, 600)
        row = self.make_pairing()
        stream = self.make_stream(row)
        self.hub.min_module_version = "99.0.0"
        stream.poll_once()
        self.assertAlmostEqual(self._wait_left(stream), 600, delta=5)
        self.reload()
        self.assertEqual(row.status_code, "module_too_old")

    def test_04_status_writes_go_one_at_a_time(self):
        row = self.make_pairing()
        stream = self.make_stream(row)
        state = {"now": 0, "most": 0}
        guard = threading.Lock()
        writes = []

        def slow_write(row_id, values):
            with guard:
                state["now"] += 1
                state["most"] = max(state["most"], state["now"])
            time.sleep(0.2)  # long enough for the other poll thread to arrive
            writes.append(values["status_code"])
            with guard:
                state["now"] -= 1
            return True

        self.patch(stream.runner.store, "write", slow_write)
        start = threading.Barrier(2)

        def poller(code):
            start.wait()
            stream._set_status(code)

        threads = [threading.Thread(target=poller, args=("network",)) for _i in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        self.assertEqual(state["most"], 1, "two status writes ran at once")
        self.assertEqual(writes, ["network"], "the second thread saw the status already written")
