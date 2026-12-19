#!/usr/bin/env python3
"""STYD Odoo Bridge release gate.

Runs the module's tests on throwaway Odoo databases (official ``odoo:<version>``
Docker image), checks the install and upgrade logs, and upgrades in place from
earlier releases. Prints one summary table and exits non-zero on any failure.
Every container and volume it creates is removed at the end.

    python tools/release_gate/release_gate.py 18.0
    python tools/release_gate/release_gate.py 18 --only a_demo,b_demo --jobs 2
    python tools/release_gate/release_gate.py 18 --widened --upgrade-from store --upgrade-from 0.12.4

See README.md next to this file. The script lives outside ``styd_odoo_bridge/`` so
it is never packaged; the fake modules of runs (e) and (w) are written to a temporary
folder at run time and never exist in the repository. The module trees are copied into
Docker volumes and mounted from there, never shared from the host's folders.
"""

import argparse
import ast
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MODULE = "styd_odoo_bridge"
DEEP_TAG = "styd_bridge_deep"
VERSIONS = ("15.0", "16.0", "17.0", "18.0", "19.0", "20.0")

APPS_B = ["sale_management", "account", "stock", "purchase", "mrp", "crm", "project"]
APPS_C_EXTRA = ["hr", "hr_holidays", "hr_attendance", "hr_timesheet", "point_of_sale", "maintenance"]
# Contracts: hr_contract on Odoo 15 to 18 (from 19, hr.version is part of hr).
APPS_C_EXTRA_UNTIL_18 = ["hr_contract"]

# Default tests only: what a customer's build (Odoo.sh) runs. Default + deep: our gate.
TAGS_DEFAULT = "/%s" % MODULE
TAGS_ALL = "/%s,%s/%s" % (MODULE, DEEP_TAG, MODULE)

FAKE_CUSTOMER_MODULE = "gate_customer_rules"
FAKE_CUSTOMER_FILES = {
    "__init__.py": "from . import models\nfrom .hooks import pre_init\n",
    "__manifest__.py": (
        "{\n"
        "    'name': 'Release gate: customer rules (test only, never packaged)',\n"
        "    'version': '1.0',\n"
        "    'depends': ['product'],\n"
        "    'license': 'LGPL-3',\n"
        "    'pre_init_hook': 'pre_init',\n"
        "    'installable': True,\n"
        "}\n"
    ),
    "hooks.py": (
        "def pre_init(env_or_cr):\n"
        "    # Fill the existing rows first, as a customer would, so that Odoo can put\n"
        "    # NOT NULL on both columns and the database itself enforces the rule.\n"
        "    cr = getattr(env_or_cr, 'cr', env_or_cr)\n"
        "    cr.execute(\"UPDATE res_partner SET vat = 'GATE' || id WHERE vat IS NULL OR vat = ''\")\n"
        "    cr.execute(\"UPDATE product_template SET default_code = 'GATE-' || id\"\n"
        "               \" WHERE default_code IS NULL OR default_code = ''\")\n"
        "    cr.execute(\"UPDATE product_product SET default_code = 'GATE-P' || id\"\n"
        "               \" WHERE default_code IS NULL OR default_code = ''\")\n"
    ),
    "models.py": (
        "from odoo import fields, models\n\n\n"
        "class ResPartner(models.Model):\n"
        "    _inherit = 'res.partner'\n\n"
        "    vat = fields.Char(required=True)\n\n\n"
        "class ProductTemplate(models.Model):\n"
        "    _inherit = 'product.template'\n\n"
        "    default_code = fields.Char(required=True)\n"
    ),
}

# (w), with --widened: a database where another module gives every internal user full
# access to sales orders (an access line for Internal User with every right). The bridge
# must still return exactly what Odoo gives each user.
FAKE_WIDE_MODULE = "gate_widened_sale_access"


def fake_wide_files(major):
    if major >= 20:  # Odoo 20: ir.access (one row per operation set), no ir.model.access
        record = ("  <record id='wide_sale_order' model='ir.access'>\n"
                  "    <field name='name'>gate: sale.order for every internal user</field>\n"
                  "    <field name='model_id' ref='sale.model_sale_order'/>\n"
                  "    <field name='group_id' ref='base.group_user'/>\n"
                  "    <field name='operation'>crud</field>\n"
                  "  </record>\n")
    else:
        record = ("  <record id='wide_sale_order' model='ir.model.access'>\n"
                  "    <field name='name'>gate: sale.order for every internal user</field>\n"
                  "    <field name='model_id' ref='sale.model_sale_order'/>\n"
                  "    <field name='group_id' ref='base.group_user'/>\n"
                  "    <field name='perm_read' eval='True'/>\n"
                  "    <field name='perm_write' eval='True'/>\n"
                  "    <field name='perm_create' eval='True'/>\n"
                  "    <field name='perm_unlink' eval='True'/>\n"
                  "  </record>\n")
    return {
        "__init__.py": "",
        "__manifest__.py": (
            "{\n"
            "    'name': 'Release gate: sales orders for every internal user (test only, never packaged)',\n"
            "    'version': '1.0',\n"
            "    'depends': ['sale'],\n"
            "    'license': 'LGPL-3',\n"
            "    'data': ['access.xml'],\n"
            "    'installable': True,\n"
            "}\n"
        ),
        "access.xml": "<odoo>\n" + record + "</odoo>\n",
    }


# (d): main company in France, French as the language of every user and partner,
# and a second French company with its own chart of accounts.
SHELL_D_BEFORE_APPS = r"""
fr = env.ref('base.fr')
eur = env.ref('base.EUR')
eur.active = True
env['res.lang']._activate_lang('fr_FR')
company = env.ref('base.main_company')
company.write({'country_id': fr.id, 'currency_id': eur.id, 'name': 'Gate Atelier SAS'})
company.partner_id.write({'lang': 'fr_FR', 'country_id': fr.id})
env['res.users'].with_context(active_test=False).search([]).write({'lang': 'fr_FR'})
env['res.partner'].with_context(active_test=False).search([]).write({'lang': 'fr_FR'})
env['ir.default'].set('res.partner', 'lang', 'fr_FR')
env.cr.commit()
print('GATE_SHELL_OK')
"""

SHELL_D_AFTER_APPS = r"""
fr = env.ref('base.fr')
eur = env.ref('base.EUR')
second = env['res.company'].create({
    'name': 'Gate Second SARL', 'country_id': fr.id, 'currency_id': eur.id,
})
second.partner_id.lang = 'fr_FR'
loaded = False
# France's chart for companies: 'fr' up to 19, 'fr_comp' on 20 (where 'fr' is a hidden parent).
code = 'fr'
Chart = env['account.chart.template'] if 'account.chart.template' in env else None
if Chart is not None and hasattr(type(Chart), '_get_chart_template_mapping'):
    code = next((c for c in ('fr_comp', 'fr') if c in Chart._get_chart_template_mapping()), 'fr')
if 'account.chart.template' in env and hasattr(type(env['account.chart.template']), 'try_loading'):
    try:
        env['account.chart.template'].try_loading(code, company=second, install_demo=False)
        loaded = True
    except TypeError:
        pass
if not loaded:
    template = env.ref('l10n_fr.l10n_fr_pcg_chart_template', raise_if_not_found=False)
    if template:
        template.try_loading(company=second)
        loaded = True
for login in ('admin', '__system__'):
    user = env['res.users'].with_context(active_test=False).search([('login', '=', login)], limit=1)
    if user:
        user.write({'company_ids': [(4, second.id)]})
env['res.users'].with_context(active_test=False).search([]).write({'lang': 'fr_FR'})
env.cr.commit()
print('GATE_SHELL_OK chart_loaded=%s chart=%s companies=%s' % (loaded, code, env['res.company'].search_count([])))
"""

LOG_LINE = re.compile(
    r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ \d+ (?P<level>[A-Z]+) (?P<db>\S+) (?P<logger>[\w.]+): (?P<msg>.*)$"
)
RESULT_LINE = re.compile(r"(\d+) failed, (\d+) error\(s\) of (\d+) tests")
STATS_LINE = re.compile(r"odoo\.tests\.stats: %s: (\d+) tests" % MODULE)
FAIL_LINE = re.compile(r"(?:FAIL|ERROR): (\S+)")


def die(msg):
    print("release_gate: " + msg, file=sys.stderr)
    sys.exit(2)


def git(*args, binary=False):
    out = subprocess.run(["git", "-C", str(REPO)] + list(args), capture_output=True, check=True)
    return out.stdout if binary else out.stdout.decode("utf-8", "replace").strip()


def manifest_version_at(ref):
    try:
        text = git("show", "%s:%s/__manifest__.py" % (ref, MODULE))
    except subprocess.CalledProcessError:
        return None
    return ast.literal_eval(text).get("version")


def version_tuple(v):
    return tuple(int(p) for p in re.findall(r"\d+", v or ""))


def resolve_upgrade_source(spec, version):
    """``store`` -> origin/<version>; ``0.11.2`` -> the newest commit of origin/<version>
    whose manifest says <version>.0.11.2; anything else -> a git ref as given."""
    base = "origin/%s" % version
    if spec == "store":
        sha = git("rev-parse", "--short", base)
        return sha, manifest_version_at(sha), "store (%s)" % base
    if re.fullmatch(r"\d+\.\d+\.\d+", spec):
        wanted = "%s.%s" % (version, spec)
        commits = git("log", "--format=%H", base, "--", "%s/__manifest__.py" % MODULE).split()
        newer = None
        for sha in commits:
            if manifest_version_at(sha) == wanted:
                tip = git("rev-parse", "--short", (newer + "^") if newer else base)
                return tip, wanted, spec
            newer = sha
        die("no commit of %s has version %s" % (base, wanted))
    sha = git("rev-parse", "--short", spec)
    return sha, manifest_version_at(sha), spec


def export_tree(ref, dest):
    data = git("archive", "--format=tar", ref, MODULE, binary=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        if hasattr(tarfile, "data_filter"):  # Python 3.12+: refuse links and paths outside dest
            tar.extractall(dest, filter="data")
        else:
            tar.extractall(dest)
    return dest


class Gate:
    def __init__(self, args):
        self.args = args
        self.version = args.version
        self.major = int(self.version.split(".")[0])
        self.image = args.image or "odoo:%s" % self.version
        self.prefix = "styd-gate-%s-%s" % (self.major, uuid.uuid4().hex[:6])
        self.pg = self.prefix + "-pg"
        self.vol = self.prefix + "-data"
        self.out = Path(args.out or tempfile.mkdtemp(prefix="styd-gate-%s-" % self.major)).resolve()
        self.out.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="styd-gate-trees-"))
        self.clone_lock = threading.Lock()
        self.tree_lock = threading.Lock()
        self.tree_vols = {}  # tree path -> Docker volume with its copy
        self.containers = set()
        self.lock = threading.Lock()
        self.rows = []  # (check, result, detail)
        self.core_warnings = {}
        self.our_warnings = []

    # -- docker -------------------------------------------------------------------
    def sh(self, cmd, log=None, stdin=None, check=False):
        with open(log, "ab") if log else open(os.devnull, "wb") as fh:
            fh.write(("$ " + " ".join(cmd) + "\n").encode())
            fh.flush()
            proc = subprocess.run(
                cmd, stdout=fh, stderr=subprocess.STDOUT,
                input=stdin.encode() if stdin is not None else None,
            )
        if check and proc.returncode:
            raise RuntimeError("command failed (%s): %s" % (proc.returncode, " ".join(cmd[:6])))
        return proc.returncode

    def psql(self, db, sql):
        out = subprocess.run(
            ["docker", "exec", self.pg, "psql", "-U", "odoo", "-d", db, "-tAc", sql],
            capture_output=True,
        )
        if out.returncode:
            raise RuntimeError(out.stderr.decode("utf-8", "replace").strip())
        return out.stdout.decode("utf-8", "replace").strip()

    def odoo(self, db, odoo_args, tree, log, extra_addons=None, stdin=None, shell=False):
        name = "%s-%s" % (self.prefix, uuid.uuid4().hex[:6])
        addons = "/mnt/extra-addons" + (",/mnt/gate-addons" if extra_addons else "")
        cmd = ["docker", "run", "--rm", "--name", name]
        if stdin is not None:
            cmd.append("-i")
        cmd += [
            "--mount", "type=volume,source=%s,target=/mnt/extra-addons,readonly" % self.tree_volume(tree),
            "--mount", "type=volume,source=%s,target=/var/lib/odoo" % self.vol,
            "-e", "HOST=%s" % self.pg_host, "-e", "USER=odoo", "-e", "PASSWORD=odoo",
        ]
        if extra_addons:
            cmd += ["--mount", "type=volume,source=%s,target=/mnt/gate-addons,readonly"
                    % self.tree_volume(extra_addons)]
        cmd += [self.image, "odoo"]
        if shell:
            cmd += ["shell"]
        cmd += ["-d", db, "--addons-path=%s" % addons, "--max-cron-threads=0"]
        cmd += ["--no-http"] if shell else ["--stop-after-init"]
        cmd += odoo_args
        with self.lock:
            self.containers.add(name)
        try:
            return self.sh(cmd, log, stdin=stdin)
        finally:
            with self.lock:
                self.containers.discard(name)

    def tree_volume(self, tree):
        """A Docker volume holding a copy of ``tree`` (made once per tree). Odoo reads the
        module from Docker's own disk: a folder shared from the host (Docker Desktop on
        Windows) fails under load ("Cannot allocate memory" when Odoo lists it)."""
        with self.tree_lock:
            key = str(tree)
            if key not in self.tree_vols:
                vol = "%s-tree%d" % (self.prefix, len(self.tree_vols))
                helper = vol + "-cp"
                self.sh(["docker", "volume", "create", vol], check=True)
                self.tree_vols[key] = vol
                with self.lock:
                    self.containers.add(helper)
                self.sh(["docker", "create", "--name", helper,
                         "--mount", "type=volume,source=%s,target=/t" % vol, self.image], check=True)
                self.sh(["docker", "cp", str(tree) + "/.", helper + ":/t/"], check=True)
                self.sh(["docker", "rm", "-f", helper], check=True)
                with self.lock:
                    self.containers.discard(helper)
            return self.tree_vols[key]

    def demo_args(self, demo):
        if self.major >= 19:
            return ["--with-demo"] if demo else []
        return [] if demo else ["--without-demo=all"]

    def clone(self, src, dst, log):
        with self.clone_lock:
            self.sh(["docker", "exec", self.pg, "psql", "-U", "odoo", "-d", "postgres", "-c",
                     'CREATE DATABASE "%s" TEMPLATE "%s"' % (dst, src)], log, check=True)
            self.sh(["docker", "run", "--rm", "--entrypoint", "bash",
                     "--mount", "type=volume,source=%s,target=/var/lib/odoo" % self.vol, self.image,
                     "-c", "if [ -d /var/lib/odoo/filestore/%s ]; then cp -a /var/lib/odoo/filestore/%s "
                           "/var/lib/odoo/filestore/%s; fi" % (src, src, dst)], log, check=True)

    def setup(self):
        # Docker's default bridge network: hosts with many networks have no address
        # pool left for a new one. Odoo reaches PostgreSQL by its address.
        self.sh(["docker", "volume", "create", self.vol], check=True)
        self.containers.add(self.pg)
        self.sh(["docker", "run", "-d", "--name", self.pg,
                 "-e", "POSTGRES_USER=odoo", "-e", "POSTGRES_PASSWORD=odoo", "-e", "POSTGRES_DB=postgres",
                 self.args.pg_image, "-c", "fsync=off", "-c", "synchronous_commit=off",
                 "-c", "full_page_writes=off", "-c", "max_connections=300"], check=True)
        for _ in range(60):
            if subprocess.run(["docker", "exec", self.pg, "pg_isready", "-U", "odoo"],
                              capture_output=True).returncode == 0:
                break
            time.sleep(1)
        self.pg_host = subprocess.run(
            ["docker", "inspect", "-f", "{{.NetworkSettings.IPAddress}}", self.pg],
            capture_output=True, check=True).stdout.decode().strip()
        # The volume is created empty: let the image's odoo user own it.
        self.sh(["docker", "run", "--rm", "--user", "root", "--entrypoint", "bash",
                 "--mount", "type=volume,source=%s,target=/var/lib/odoo" % self.vol, self.image,
                 "-c", "chown -R odoo /var/lib/odoo"], check=True)

    def cleanup(self):
        if self.args.keep:
            print("kept: containers and volume prefix %s" % self.prefix)
            return
        for name in list(self.containers):
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        subprocess.run(["docker", "volume", "rm", "-f", self.vol], capture_output=True)
        for vol in self.tree_vols.values():
            subprocess.run(["docker", "volume", "rm", "-f", vol], capture_output=True)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- logs ---------------------------------------------------------------------
    @staticmethod
    def parse_tests(log):
        text = Path(log).read_text("utf-8", "replace")
        res = {"run": None, "failed": None, "errors": None, "fails": [], "skipped": 0}
        for m in RESULT_LINE.finditer(text):
            res["failed"], res["errors"], res["run"] = int(m.group(1)), int(m.group(2)), int(m.group(3))
        stats = STATS_LINE.findall(text)
        if stats and res["run"] is None:  # older versions print no result line
            res["run"] = sum(int(n) for n in stats)
        for line in text.splitlines():
            m = LOG_LINE.match(line)
            if not m:
                continue
            if m.group("level") in ("ERROR", "CRITICAL") and m.group("logger").startswith("odoo.addons.%s" % MODULE):
                f = FAIL_LINE.search(m.group("msg"))
                if f:
                    res["fails"].append(f.group(1))
            if m.group("msg").startswith("skipped ") and MODULE in m.group("logger"):
                res["skipped"] += 1
        return res, text

    def scan_log(self, label, log):
        """(f): our module's ERROR / WARNING lines fail the gate; Odoo-core ones are listed apart."""
        ours = 0
        for line in Path(log).read_text("utf-8", "replace").splitlines():
            m = LOG_LINE.match(line)
            if not m or m.group("level") not in ("WARNING", "ERROR", "CRITICAL"):
                continue
            mine = ("styd" in m.group("logger")) or ("styd" in m.group("msg").lower())
            if mine:
                ours += 1
                with self.lock:
                    self.our_warnings.append("%s: %s" % (label, line[:300]))
            else:
                key = "%s %s: %s" % (m.group("level"), m.group("logger"), re.sub(r"\d+", "N", m.group("msg"))[:160])
                with self.lock:
                    self.core_warnings.setdefault(key, set()).add(label)
        return ours

    def add(self, check, ok, detail):
        with self.lock:
            self.rows.append((check, "PASS" if ok else "FAIL", detail))

    # -- templates ----------------------------------------------------------------
    def build_template(self, key):
        """Databases with the apps installed (and nothing of ours), cloned by each run."""
        log = self.out / ("template-%s.log" % key)
        tree = self.tree_new
        set_name, demo = key.rsplit("_", 1)
        demo = demo == "demo"
        db = "t_" + key
        if set_name == "a":
            rc = self.odoo(db, ["-i", "base"] + self.demo_args(demo), tree, log)
        elif set_name == "b":
            rc = self.odoo(db, ["-i", ",".join(APPS_B)] + self.demo_args(demo), tree, log)
        elif set_name == "c":
            self.clone("t_b_" + ("demo" if demo else "nodemo"), db, log)
            apps = APPS_C_EXTRA + (APPS_C_EXTRA_UNTIL_18 if self.major <= 18 else [])
            rc = self.odoo(db, ["-i", ",".join(apps)], tree, log)
        elif set_name == "d":
            rc = self.odoo(db, ["-i", "base", "--load-language=fr_FR"] + self.demo_args(demo), tree, log)
            rc = rc or self.shell(db, SHELL_D_BEFORE_APPS, log)
            rc = rc or self.odoo(db, ["-i", ",".join(APPS_B + ["l10n_fr"])], tree, log)
            rc = rc or self.shell(db, SHELL_D_AFTER_APPS, log)
        else:
            raise ValueError(key)
        if rc:
            raise RuntimeError("template %s failed (exit %s), see %s" % (key, rc, log))
        return db

    def shell(self, db, script, log):
        rc = self.odoo(db, [], self.tree_new, log, stdin=script, shell=True)
        if "GATE_SHELL_OK" not in Path(log).read_text("utf-8", "replace").split("$ docker")[-1]:
            return rc or 1
        return rc

    # -- runs ---------------------------------------------------------------------
    def test_run(self, name, template, tags, label, pre_modules=None):
        log_dir = self.out / name
        log_dir.mkdir(exist_ok=True)
        db = "r_" + name
        self.clone(template, db, log_dir / "clone.log")
        extra = None
        if pre_modules:
            extra = self.fake_addons
            rc = self.odoo(db, ["-i", ",".join(pre_modules)], self.tree_new, log_dir / "customer-module.log", extra_addons=extra)
            if rc:
                self.add(name, False, "%s: customer module install failed (exit %s)" % (label, rc))
                return
        log = log_dir / "install-tests.log"
        rc = self.odoo(db, ["-i", MODULE, "--test-enable", "--test-tags", tags], self.tree_new, log, extra_addons=extra)
        res, text = self.parse_tests(log)
        installed = self.psql(db, "SELECT state FROM ir_module_module WHERE name='%s'" % MODULE)
        ok = rc == 0 and res["run"] and not res["failed"] and not res["errors"] and installed == "installed"
        detail = "%s: %s tests, %s failed, %s errors%s; exit %s; module %s" % (
            label, res["run"], res["failed"], res["errors"],
            (", %d skipped" % res["skipped"]) if res["skipped"] else "", rc, installed or "absent")
        if res["fails"]:
            detail += "; " + ", ".join(sorted(set(res["fails"]))[:8])
        self.add(name, ok, detail)

    def install_log_run(self, name, template, label):
        log_dir = self.out / name
        log_dir.mkdir(exist_ok=True)
        db = "r_" + name
        self.clone(template, db, log_dir / "clone.log")
        log = log_dir / "install.log"
        rc = self.odoo(db, ["-i", MODULE], self.tree_new, log)
        ours = self.scan_log(name, log)
        self.add(name, rc == 0 and ours == 0, "%s: exit %s, %d ERROR/WARNING line(s) from our module" % (label, rc, ours))

    def upgrade_run(self, name, template, source):
        sha, old_version, label = source
        log_dir = self.out / name
        log_dir.mkdir(exist_ok=True)
        db = "r_" + name
        self.clone(template, db, log_dir / "clone.log")
        old_tree = export_tree(sha, self.tmp / ("old-" + sha))
        rc = self.odoo(db, ["-i", MODULE], old_tree, log_dir / "install-old.log")
        before = self.psql(db, "SELECT latest_version FROM ir_module_module WHERE name='%s'" % MODULE)
        if rc or not before:
            self.add(name, False, "%s %s: old install failed (exit %s)" % (label, old_version, rc))
            return
        log = log_dir / "upgrade.log"
        rc = self.odoo(db, ["-u", MODULE], self.tree_new, log)
        after = self.psql(db, "SELECT latest_version FROM ir_module_module WHERE name='%s'" % MODULE)
        ours = self.scan_log(name, log)
        log_t = log_dir / "upgrade-tests.log"
        rc_t = self.odoo(db, ["-u", MODULE, "--test-enable", "--test-tags", TAGS_DEFAULT], self.tree_new, log_t)
        res, _ = self.parse_tests(log_t)
        ok = (rc == 0 and rc_t == 0 and after == self.new_version and ours == 0
              and res["run"] and not res["failed"] and not res["errors"])
        self.add(name, ok, "%s: %s -> %s, exit %s, %d line(s) from our module; default tests after upgrade: "
                 "%s run, %s failed, %s errors" % (label, before, after, rc, ours, res["run"], res["failed"], res["errors"]))

    # -- main ---------------------------------------------------------------------
    def plan(self):
        tags = TAGS_ALL
        runs = {
            "a_demo": (("a_demo",), lambda: self.test_run("a_demo", "t_a_demo", tags, "(a) base, demo")),
            "a_nodemo": (("a_nodemo",), lambda: self.test_run("a_nodemo", "t_a_nodemo", tags, "(a) base, no demo")),
            "b_demo": (("b_demo",), lambda: self.test_run("b_demo", "t_b_demo", tags, "(b) apps, demo")),
            "b_nodemo": (("b_nodemo",), lambda: self.test_run("b_nodemo", "t_b_nodemo", tags, "(b) apps, no demo")),
            "c_demo": (("c_demo",), lambda: self.test_run("c_demo", "t_c_demo", tags, "(c) apps+HR/POS, demo")),
            "c_nodemo": (("c_nodemo",), lambda: self.test_run("c_nodemo", "t_c_nodemo", tags, "(c) apps+HR/POS, no demo")),
            "d_l10n_fr": (("d_demo",), lambda: self.test_run("d_l10n_fr", "t_d_demo", tags,
                                                              "(d) l10n_fr, fr_FR, 2 companies")),
            "e_customer": (("b_demo",), lambda: self.test_run(
                "e_customer", "t_b_demo", TAGS_DEFAULT, "(e) customer module (vat, default_code required), default tests",
                pre_modules=[FAKE_CUSTOMER_MODULE])),
            "f_install_c": (("c_demo",), lambda: self.install_log_run("f_install_c", "t_c_demo", "(f) install log, (c) demo")),
            **({"w_widened": (("b_demo",), lambda: self.test_run(
                "w_widened", "t_b_demo", tags,
                "(w) widened access: Internal User has full access to sales orders, default + deep tests",
                pre_modules=[FAKE_WIDE_MODULE]))}
               if self.args.widened or "w_widened" in (self.args.only or "") else {}),
            "f_install_d": (("d_demo",), lambda: self.install_log_run("f_install_d", "t_d_demo", "(f) install log, (d)")),
        }
        for spec in self.args.upgrade_from:
            source = resolve_upgrade_source(spec, self.version)
            name = "upgrade_%s" % re.sub(r"[^0-9a-z]+", "_", spec.lower()).strip("_")
            runs[name] = (("b_demo",), (lambda n=name, s=source: self.upgrade_run(n, "t_b_demo", s)))
        if self.args.only:
            wanted = [x.strip() for x in self.args.only.split(",") if x.strip()]
            unknown = [w for w in wanted if w not in runs]
            if unknown:
                die("unknown run(s): %s (known: %s)" % (", ".join(unknown), ", ".join(runs)))
            runs = {k: v for k, v in runs.items() if k in wanted}
        return runs

    def run(self):
        new_version = ast.literal_eval((REPO / MODULE / "__manifest__.py").read_text("utf-8")).get("version")
        self.new_version = new_version
        # A snapshot of the working tree: editing the module while the gate runs
        # cannot change what is being tested.
        self.tree_new = self.tmp / "new"
        shutil.copytree(REPO / MODULE, self.tree_new / MODULE,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        self.fake_addons = self.tmp / "fake_addons"
        mod_dir = self.fake_addons / FAKE_CUSTOMER_MODULE
        mod_dir.mkdir(parents=True)
        for fname, body in FAKE_CUSTOMER_FILES.items():
            (mod_dir / fname).write_text(body, "utf-8")
        wide_dir = self.fake_addons / FAKE_WIDE_MODULE
        wide_dir.mkdir(parents=True)
        for fname, body in fake_wide_files(self.major).items():
            (wide_dir / fname).write_text(body, "utf-8")

        print("release gate: Odoo %s, image %s, module %s, logs in %s" % (self.version, self.image, new_version, self.out))
        # Version: the branch's own series, and above what the store serves.
        try:
            store_sha, store_version, _ = resolve_upgrade_source("store", self.version)
            ok = bool(new_version and new_version.startswith(self.version + ".")
                      and version_tuple(new_version) > version_tuple(store_version or ""))
            self.add("version", ok, "branch %s, store (origin/%s %s) %s" % (new_version, self.version, store_sha, store_version))
        except subprocess.CalledProcessError:
            self.add("version", False, "origin/%s not found (git fetch origin %s)" % (self.version, self.version))

        runs = self.plan()
        templates = sorted({t for deps, _ in runs.values() for t in deps})
        if "c_demo" in templates and "b_demo" not in templates:
            templates.append("b_demo")
        if "c_nodemo" in templates and "b_nodemo" not in templates:
            templates.append("b_nodemo")
        tdeps = {t: (("b_" + t.split("_", 1)[1],) if t.startswith("c_") else ()) for t in templates}

        self.setup()
        tasks = {"T:" + t: ([("T:" + d) for d in tdeps[t]], (lambda t=t: self.build_template(t))) for t in templates}
        for name, (deps, fn) in runs.items():
            tasks["R:" + name] = (["T:" + d for d in deps], fn)
        done, failed = set(), set()
        pending = dict(tasks)
        running = {}
        started = time.time()
        with ThreadPoolExecutor(max_workers=self.args.jobs) as pool:
            while pending or running:
                for key in list(pending):
                    deps, fn = pending[key]
                    if any(d in failed for d in deps):
                        failed.add(key)
                        del pending[key]
                        if key.startswith("R:"):
                            self.add(key[2:], False, "not run: a template it needs failed")
                        continue
                    if all(d in done for d in deps):
                        print("  start %-14s (+%ds)" % (key, time.time() - started), flush=True)
                        running[pool.submit(fn)] = key
                        del pending[key]
                if not running:
                    break
                finished, _ = wait(list(running), return_when=FIRST_COMPLETED)
                for fut in finished:
                    key = running.pop(fut)
                    try:
                        fut.result()
                        done.add(key)
                        print("  done  %-14s (+%ds)" % (key, time.time() - started), flush=True)
                    except Exception as exc:  # noqa: BLE001 - reported in the table
                        failed.add(key)
                        print("  FAIL  %-14s %s" % (key, exc), flush=True)
                        if key.startswith("R:"):
                            self.add(key[2:], False, "crashed: %s" % exc)
        return self.report(time.time() - started)

    def report(self, elapsed):
        order = {name: i for i, name in enumerate(
            ["version", "a_demo", "a_nodemo", "b_demo", "b_nodemo", "c_demo", "c_nodemo", "d_l10n_fr",
             "e_customer", "w_widened", "f_install_c", "f_install_d"])}
        rows = sorted(self.rows, key=lambda r: (order.get(r[0], 50), r[0]))
        width = max(len(r[0]) for r in rows) if rows else 10
        print()
        print("STYD Bridge release gate - Odoo %s - %s - %dm%02ds" % (
            self.version, self.new_version, elapsed // 60, elapsed % 60))
        print("%-*s  %-6s %s" % (width, "check", "result", "detail"))
        print("-" * (width + 2) + "  ------ " + "-" * 60)
        for check, result, detail in rows:
            print("%-*s  %-6s %s" % (width, check, result, detail))
        if self.our_warnings:
            print("\n(f) ERROR / WARNING lines from our module:")
            for line in self.our_warnings:
                print("  " + line)
        if self.core_warnings:
            print("\n(f) Odoo-core ERROR / WARNING lines in the same logs (listed apart, not ours):")
            for key, labels in sorted(self.core_warnings.items()):
                print("  [%s] %s" % (",".join(sorted(labels)), key))
        failures = [r for r in rows if r[1] != "PASS"]
        print("\n%s: %d check(s), %d failed. Logs: %s" % (
            "GATE FAILED" if failures else "GATE PASSED", len(rows), len(failures), self.out))
        return 1 if failures else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("version", help="Odoo version of this branch: 15 to 20 (or 15.0 to 20.0)")
    parser.add_argument("--image", help="Odoo image (default odoo:<version>)")
    parser.add_argument("--pg-image", default="postgres:16")
    parser.add_argument("--jobs", type=int, default=3, help="runs in parallel (default 3)")
    parser.add_argument("--only", help="comma-separated runs (a_demo, ..., e_customer, f_install_c, upgrade_store, ...)")
    parser.add_argument("--upgrade-from", action="append",
                        help="upgrade source: 'store' (origin/<version>), a module version such as 0.11.2, "
                             "or a git ref. Repeatable. Default: store and 0.11.2")
    parser.add_argument("--widened", action="store_true",
                        help="also run (w): (b) with demo where Internal User has full access to sales orders "
                             "(a fake module installed before this one), default + deep tests")
    parser.add_argument("--out", help="log folder (default: a new temporary folder)")
    parser.add_argument("--keep", action="store_true", help="keep the containers and volume (debugging)")
    args = parser.parse_args()
    v = args.version if "." in args.version else args.version + ".0"
    if v not in VERSIONS:
        die("version must be one of %s" % ", ".join(VERSIONS))
    args.version = v
    args.upgrade_from = args.upgrade_from or ["store", "0.11.2"]
    if shutil.which("docker") is None or shutil.which("git") is None:
        die("docker and git must be on PATH")
    gate = Gate(args)
    try:
        code = gate.run()
    except KeyboardInterrupt:
        code = 130
    finally:
        gate.cleanup()
    sys.exit(code)


if __name__ == "__main__":
    main()
