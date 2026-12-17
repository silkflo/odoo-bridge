"""0.12.4: a steadier channel on multi-worker servers (Odoo.sh).

Fix 1: the malloc arena cap, in a prefork Odoo process on Linux glibc only; never
raises, one info line when it cannot be applied, the admin's MALLOC_ARENA_MAX wins.
Fix 2: the hello's ``instance`` is one value per Odoo server run: the prefork
master's (host, pid, start time) in every worker, the process's own with no
prefork master, a random value where the start time cannot be read."""

import logging
import os
from unittest import mock

from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.styd_odoo_bridge.models import bridge_channel as channel


class _FakeServer:
    def __init__(self, pid):
        self.pid = pid


@tagged("post_install", "-at_install")
class TestServerRunInstance(TransactionCase):
    def test_i01_stable_within_the_process(self):
        self.assertEqual(channel.server_run_instance(), channel.server_run_instance())
        # the hello says the module-level value
        self.assertTrue(channel.PROCESS_INSTANCE)
        self.assertLessEqual(len(channel.PROCESS_INSTANCE), 64)

    def test_i02_prefork_workers_share_the_masters_instance(self):
        """Two workers (two pids) of the same master: one instance. The master's pid
        comes from Odoo's server object (inherited by every worker)."""
        # (the master: this test process, which surely has a /proc entry; in Docker Odoo
        #  is pid 1 and its parent, pid 0, has none)
        master = os.getpid()
        if channel._process_start_ticks(master) is None:
            self.skipTest("no /proc on this system")
        with mock.patch.object(channel, "_odoo_server", return_value=_FakeServer(master)), \
                mock.patch.object(channel, "is_prefork_server", return_value=True):
            with mock.patch.object(channel.os, "getpid", return_value=40001):
                worker_a = channel.server_run_instance()
            with mock.patch.object(channel.os, "getpid", return_value=40002):
                worker_b = channel.server_run_instance()
        self.assertEqual(worker_a, worker_b)
        # no server object (a launcher that sets none): the parent process is the master
        with mock.patch.object(channel, "_odoo_server", return_value=None), \
                mock.patch.object(channel, "is_prefork_server", return_value=True), \
                mock.patch.object(channel.os, "getppid", return_value=master), \
                mock.patch.object(channel.os, "getpid", return_value=40003):
            self.assertEqual(channel.server_run_instance(), worker_a)

    def test_i03_another_server_run_or_host_is_another_instance(self):
        master = os.getpid()
        if channel._process_start_ticks(master) is None:
            self.skipTest("no /proc on this system")
        with mock.patch.object(channel, "_odoo_server", return_value=_FakeServer(master)), \
                mock.patch.object(channel, "is_prefork_server", return_value=True):
            first = channel.server_run_instance()
            with mock.patch.object(channel, "_process_start_ticks", return_value=123456789):
                restarted = channel.server_run_instance()
            with mock.patch.object(channel.socket, "gethostname", return_value="other-host"):
                other_host = channel.server_run_instance()
        self.assertNotEqual(first, restarted)
        self.assertNotEqual(first, other_host)

    def test_i04_threaded_server_uses_its_own_process(self):
        """--workers=0: no prefork master; the process's own pid (never its parent,
        a shell or a supervisor)."""
        own = os.getpid()
        if channel._process_start_ticks(own) is None:
            self.skipTest("no /proc on this system")
        with mock.patch.object(channel, "is_prefork_server", return_value=False):
            threaded = channel.server_run_instance()
        with mock.patch.object(channel, "_odoo_server", return_value=_FakeServer(own)), \
                mock.patch.object(channel, "is_prefork_server", return_value=True):
            as_master = channel.server_run_instance()
        # the same seed: this process as the server
        self.assertEqual(threaded, as_master)

    def test_i05_falls_back_to_a_random_instance_never_raises(self):
        with mock.patch.object(channel, "_process_start_ticks", return_value=None):
            a = channel.server_run_instance()
            b = channel.server_run_instance()
        self.assertNotEqual(a, b)
        with mock.patch.object(channel.socket, "gethostname", side_effect=OSError("boom")):
            self.assertTrue(channel.server_run_instance())

    def test_i06_format_is_an_opaque_short_string(self):
        value = channel.server_run_instance()
        self.assertRegex(value, r"^[A-Za-z0-9_-]{16}$")


@tagged("post_install", "-at_install")
class TestArenaCap(TransactionCase):
    def test_a01_skipped_off_prefork(self):
        with mock.patch.object(channel, "is_prefork_server", return_value=False):
            self.assertEqual(channel.cap_malloc_arenas(), "skipped")

    def test_a02_admins_setting_wins(self):
        with mock.patch.object(channel, "is_prefork_server", return_value=True), \
                mock.patch.dict(channel.os.environ, {"MALLOC_ARENA_MAX": "4"}):
            self.assertEqual(channel.cap_malloc_arenas(), "skipped")

    def test_a03_skipped_off_linux_glibc(self):
        with mock.patch.object(channel, "is_prefork_server", return_value=True), \
                mock.patch.object(channel.platform, "system", return_value="Darwin"):
            self.assertEqual(channel.cap_malloc_arenas(), "skipped")
        with mock.patch.object(channel, "is_prefork_server", return_value=True), \
                mock.patch.object(channel.platform, "system", return_value="Linux"), \
                mock.patch.object(channel.platform, "libc_ver", return_value=("", "")):
            self.assertEqual(channel.cap_malloc_arenas(), "skipped")

    def test_a04_a_failure_is_one_info_line_never_raised(self):
        env = {k: v for k, v in os.environ.items() if k != "MALLOC_ARENA_MAX"}
        with mock.patch.object(channel, "is_prefork_server", return_value=True), \
                mock.patch.object(channel.platform, "system", return_value="Linux"), \
                mock.patch.object(channel.platform, "libc_ver", return_value=("glibc", "2.36")), \
                mock.patch.dict(channel.os.environ, env, clear=True), \
                mock.patch("ctypes.CDLL", side_effect=OSError("no libc")):
            # (numeric level: Odoo 15 and 16 give the name "INFO" to level 25 as well)
            with self.assertLogs(channel._logger.name, level=logging.INFO) as logs:
                self.assertEqual(channel.cap_malloc_arenas(), "failed")
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(logs.records[0].levelno, logging.INFO)
        self.assertIn("could not cap memory arenas", logs.output[0])

    def test_a05_applied_on_linux_glibc_prefork(self):
        """The call made: mallopt(M_ARENA_MAX, 2). A fake libc: a default test runs
        on the customer's own build and never changes its process's allocator."""
        calls = []

        class _FakeLibc:
            def mallopt(self, param, value):
                calls.append((param.value, value.value))
                return 1

        env = {k: v for k, v in os.environ.items() if k != "MALLOC_ARENA_MAX"}
        with mock.patch.object(channel, "is_prefork_server", return_value=True), \
                mock.patch.object(channel.platform, "system", return_value="Linux"), \
                mock.patch.object(channel.platform, "libc_ver", return_value=("glibc", "2.36")), \
                mock.patch.dict(channel.os.environ, env, clear=True), \
                mock.patch("ctypes.CDLL", return_value=_FakeLibc()):
            self.assertEqual(channel.cap_malloc_arenas(), "applied")
        self.assertEqual(calls, [(-8, 2)])

    def test_a06_prefork_detection(self):
        with mock.patch.object(channel.odoo, "evented", True):
            self.assertFalse(channel.is_prefork_server())
        try:
            from odoo.service.server import PreforkServer, ThreadedServer
        except Exception:
            self.skipTest("no server classes")
        prefork = PreforkServer.__new__(PreforkServer)
        threaded = ThreadedServer.__new__(ThreadedServer)
        self.assertTrue(channel.is_prefork_server(prefork))
        self.assertFalse(channel.is_prefork_server(threaded))
