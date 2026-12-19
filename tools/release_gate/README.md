# Release gate

One command, run before every push of a version branch (15.0 to 20.0). It installs and tests
`styd_odoo_bridge` on throwaway Odoo databases in Docker, checks the install and upgrade logs,
upgrades in place from earlier releases, prints one table and exits non-zero on any failure.

```
python tools/release_gate/release_gate.py 18          # the version of the branch you are on
python tools/release_gate/release_gate.py 18 --only a_demo,e_customer --jobs 2
python tools/release_gate/release_gate.py 18 --widened --upgrade-from store --upgrade-from 0.12.4 --upgrade-from 0.11.2
```

Needs Docker, git and Python 3.8+. Uses the official `odoo:<version>` image (`--image` to pin a
build) and `postgres:16`. Everything it starts is removed at the end, even when it fails
(`--keep` keeps it for debugging). Logs go to a temporary folder printed at the start (`--out` to
choose). It tests a copy of the working tree taken at start, so you can keep editing. Each module
tree (that copy, each older release, the fake modules) is copied into a Docker volume and mounted
from there: Docker Desktop's sharing of Windows folders fails under load ("Cannot allocate memory"
when Odoo lists the addons folder, seen as random "post-migrate.py not found" or template failures).

## What it runs

| Run | Database | Tests |
|---|---|---|
| `a_demo` / `a_nodemo` | base only, with / without demo data | default + deep |
| `b_demo` / `b_nodemo` | sale_management, account, stock, purchase, mrp, crm, project | default + deep |
| `c_demo` / `c_nodemo` | (b) + hr, hr_holidays, hr_attendance, hr_timesheet, point_of_sale, maintenance (+ hr_contract on 15 to 18) | default + deep |
| `d_l10n_fr` | (b) + l10n_fr, French company and chart, fr_FR for every user and contact, a 2nd French company | default + deep |
| `e_customer` | (b) with demo + a fake customer module that makes `res.partner.vat` and `product.template.default_code` required (NOT NULL), installed **before** this module | default only |
| `w_widened` (with `--widened`) | (b) with demo + a fake module that gives Internal User full access to sales orders (every right), installed **before** this module | default + deep: the bridge must still return exactly what Odoo gives each user |
| `f_install_c`, `f_install_d` | (c) and (d): install without tests | none: the log must hold no ERROR / WARNING line from this module |
| `upgrade_store` | (b) with demo: install the version on the store (`origin/<version>`), then `-u` to this tree | default, after the upgrade; the upgrade log as in (f) |
| `upgrade_0_11_2` | same, from the last commit of `origin/<version>` whose manifest says `<version>.0.11.2` | same |
| `version` | — | the manifest version is `<version>.x.y.z` and above the store's |

The apps of each database are installed once into a template and cloned for each run. Odoo-core
ERROR / WARNING lines found in the (f) logs are listed apart, under the table: they are not ours
and do not fail the gate. `--upgrade-from` takes `store`, a module version (`0.11.2`) or any git
ref, and can be repeated.

The fake customer module and the fake widened-access module are written to a temporary folder at
run time. They are never in the repository, so neither the Odoo Apps store nor Odoo.sh can ever
see them.

## Default tests and deep tests

Odoo runs the tests of every installed module on the customer's own database (Odoo.sh builds, at
each push). So the module's tests are split:

- **Default tests** (Odoo's `standard` tag) run everywhere, customers' builds included. They are
  small and robust: they create no business record (a customer module may add required fields to
  contacts, products, users or companies), read only what every database has (the companies and
  their contacts), assume no chart of accounts, country, currency, language, company count or
  demo data, never compare translated text, reach no network and start no thread.
- **Deep tests** are tagged `-standard` and `styd_bridge_deep`. Odoo never runs them unless asked:
  `--test-tags styd_bridge_deep/styd_odoo_bridge`. They create data, start the channel against a
  fake hub on 127.0.0.1, exercise HR, Sales and Purchase rights, and compare every 0.12 read with
  Odoo's own `read_group`. They run in this gate on the databases above, where we know what is
  installed.

Tag a new test class deep when it creates records or needs a given app or data:

```python
@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
```

To run the tests by hand on a database of your own: `--test-tags /styd_odoo_bridge` (default),
`--test-tags styd_bridge_deep/styd_odoo_bridge` (deep).

## On every version branch

Keep **an identical copy** of `tools/release_gate/` on each of the six branches (15.0 to 20.0):
the gate then sits next to the code it gates, is versioned with it, and runs from the same
checkout before the push (`python tools/release_gate/release_gate.py <version>`). The script
reads everything version-specific from its argument and from the branch (the manifest,
`origin/<version>`), so the copies never differ: `git diff origin/18.0 origin/17.0 --
tools/release_gate` must stay empty. A separate tooling branch would need a second checkout to
test a branch and would drift from what each branch needs. The folder holds no `__manifest__.py`,
so the Odoo Apps store and Odoo.sh never load it.

The repository keeps the module in its own folder (`styd_odoo_bridge/`) with `docs/` and `tools/`
beside it, so the gate is never inside the module the store packages or customers download.

What the gate asks of the module, the same on every branch:

- **Access rows that grant nothing.** `styd.odoo.bridge.pairing`, `styd.odoo.bridge.channel.seen`,
  `styd.discuss.question`, `styd.discuss.welcome` and `styd.discuss.inbox` each have one
  `ir.model.access` row with every right off (`base.group_system`, `0,0,0,0`). Nobody can read them
  through Odoo (only module code, as superuser), and Odoo no longer logs "have no access rules"
  at install, which check (f) refuses. Every branch from 15.0 to 19.0 gets the same five rows.
  Odoo 20 replaced `ir.model.access` with `ir.access`, whose rows always grant an operation, and
  no longer logs that warning: on 20.0 these models keep no access row at all (the same result:
  nobody reads them through Odoo).
- **No network under test** and the watchdog idle under test (`tests/test_customer_safety.py`).
- **Deep tests that compare English texts** set their own users to English
  (`tests/channel_common.english_fixture`); (d) turns English off.

Status: written and run on 16.0, 17.0, 18.0, 19.0 and 20.0 (19.0 with `--image odoo:19.0-20260528`). The (d)
set-up, the demo switches (`--with-demo` on 19 and 20) and the chart loading are written for 15 to 20 but
have only been exercised on 16.0, 17.0, 18.0, 19.0 and 20.0 so far. (d) loads France's chart for companies on the
second company: `fr`, or `fr_comp` on 20 (where `fr` is a hidden parent). Odoo 19 logs a core
warning about `--http-interface` at every start, and Odoo 20 one about `markdown2`; the gate lists
them apart, as every Odoo-core line.
