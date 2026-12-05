# Bridge 0.11.1: the upgrade from 0.10 no longer fails

Date: 2026-12-04. Branches `claude/b2-upgrade-fix-<series>` (15.0 to 20.0), each made from
`claude/b2-release-<series>-text`. Module `styd_odoo_bridge` `<series>.0.11.1`. The first version of the fix
was committed by the owner on 4 Dec (one commit per branch). The change to the upgrade guard (a column
`DEFAULT` instead of dropping `NOT NULL`) is not committed. Nothing pushed. Tested only in local Docker, with no real user data.

## 1. Summary

| | |
|---|---|
| Bug | Upgrading an installed 0.10.x to 0.11.0 fails with `NotNullViolation` and is rolled back. |
| Where it fails | Odoo 18, 19 and 20 when Accounting is installed: `res_partner.autopost_bills`, while loading `data/discuss_data.xml`, record `partner_styd_bot`. Odoo 20 when Website is installed: `ir_ui_view.visibility`, on the first new view of 0.11. |
| Where it does not fail | Odoo 15, 16 and 17 with Accounting or Website: no required column there. The same weakness is closed there too. |
| Fix | 1) The bot partner is created from code once every module is loaded, never from a data file. 2) An upgrade guard covers the technical records that a data file must create (views, menus, crons...). While modules load, it gives the missing `NOT NULL` columns a column `DEFAULT` equal to the field's own default, and drops it at the end. It never drops `NOT NULL`. |
| Crash between the stages | Odoo commits after each module, so a crash between the pre- and end- stages would leave the `DEFAULT` in place. The guard records it and undoes it at the next registry load or the next upgrade. Tested by killing Odoo between the two stages (section 3.3). |
| Result | All six series: the upgrade from 0.10.0 and from 0.10.2 passes (with Accounting, and with Accounting + Website); the bot exists; Discuss answers; the module tests pass; a fresh install works; an uninstall removes the bot. |

## 2. Cause

The module depends only on `base` and `mail` (`base_setup` too on 15/16). During `-u styd_odoo_bridge`, Odoo
loads every installed module in dependency order. So the bridge is loaded, and its data files run, before
`account`, `website` and every other app it does not depend on. At that moment the registry does not know
their fields. A row the bridge inserts leaves their columns out of the `INSERT`. Where such a column is
`NOT NULL` with no database default, PostgreSQL refuses the row and the whole upgrade rolls back. The
module stays at 0.10.x.

* 0.11.0 created the Discuss bot as `<record id="partner_styd_bot" model="res.partner">` in
  `data/discuss_data.xml`. On Odoo 18+, `account` makes `res_partner.autopost_bills` required (Python
  default `ask`, no database default). The insert is the one seen in the VPS lab on 4 Dec:
  `INSERT INTO "res_partner" (... "name" ...) VALUES (... 'Speak To Your Database' ...)` then
  `null value in column "autopost_bills" of relation "res_partner" violates not-null constraint`.
* The same class of bug, found by the audit (section 4): on Odoo 20, `website` makes `ir_ui_view.visibility`
  required (`required=True, default='public'`; on 15 to 19 it is optional). 0.11 adds new views
  (`bridge_channel_views.xml`...). With Website installed, the first new view fails the same way. Once the
  bot was fixed, this was the next failure on 20.0 (shown in section 5).
* A fresh install works, because Odoo loads the installed modules (account, website) before the module
  being installed, so the registry is complete when its data files run.

## 3. Fix

The same fix on every series. Only version-specific details differ (section 6).

### 3.1 The bot partner is created from code (`models/bridge_discuss.py`)

* `ensure_bot(env)` is the one get-or-create helper for the bot. It finds `styd_odoo_bridge.partner_styd_bot`
  or creates the partner (same name, same image `static/description/icon.png`, active, no user), with its
  `ir.model.data` row set to `noupdate=True`:
  * The **xml id is kept**, so an uninstall still removes the bot with the module's other data.
  * **noupdate** stops an upgrade from deleting it. No data file declares the bot any more, and without
    noupdate Odoo's end-of-update cleanup would remove it.
  * If the xml id outlived its partner (the partner was deleted by hand), the row is pointed at the new
    partner.
  * It **refuses to create while the registry is incomplete**: if `res_partner` has a `NOT NULL` column with
    no default that the registry does not know, it creates nothing and logs it. So it cannot reproduce the
    bug from any code path.
* `_bot()` calls `ensure_bot` everywhere Discuss needs the bot: receiving a question, posting, the chat with
  the bot, opening chats, the pairing notice to administrators. `_bot(create=False)` is a plain lookup, used
  only by the checks that run on every message posted (`message_post`, `_get_allowed_message_partner_ids`,
  `_styd_discuss_take`). There a missing bot means nobody can be talking to it, and a message post should
  never create a partner.
* `post_init_hook` (`hooks.py`, declared in the manifest) creates the bot on a fresh install. The signature
  is `(env)` on 17+ and `(cr, registry)` on 15/16.
* `migrations/<series>.0.11.1/end-migrate.py` creates the bot on an upgrade. `end-` scripts run once every
  installed module is loaded, so the registry is complete. If it ever fails, it never blocks the database:
  it uses a savepoint and logs the error, and `_bot()` creates the bot at first use.
* `data/discuss_data.xml` keeps only the Discuss cron, plus a comment saying where the bot comes from.

### 3.2 The upgrade guard, for the records a data file must create (`upgrade_guard.py`, `migrations/0.0.0/`)

Views, menus, actions, crons, groups and access rows can only come from data files. For the tables those
records go into, the guard **never weakens a constraint**. It never runs `ALTER ... DROP NOT NULL`. Instead it
gives the missing columns, for the duration of the upgrade, the same value the ORM would have written:

* `migrations/0.0.0/pre-guard.py` runs before the bridge's data, on **every** version change (Odoo runs the
  special `0.0.0` folder on any upgrade). That includes future releases. It picks the columns of the
  guarded tables that are `NOT NULL`, have no database default and are unknown to the registry at that
  point: columns of modules that load after the bridge. On each one it runs
  `ALTER TABLE ... ALTER COLUMN ... SET DEFAULT <value>`. The value is the **field's own declared default**,
  read from the Python class of the module that defines the field. That module is found through
  `ir_model_data` and its code is imported early. If several modules define the field, the last one wins,
  as in Odoo. Only plain values (text, number, boolean) are used.
  * A column with no plain declared default gets nothing: it stays `NOT NULL` with no default, and the log
    warns about it. The audit found no such column on any table the bridge writes (section 4).
  * The script loads `upgrade_guard.py` by its path, because the module's new code is not imported yet at
    the pre stage.
* **Record.** Each `DEFAULT` the guard sets is written, in the same transaction, to
  `ir_config_parameter` under the key `styd_odoo_bridge.upgrade_guard_defaults`. The value is JSON
  `[[table, column, default text as PostgreSQL shows it]]`.
* `migrations/0.0.0/end-guard.py` runs once every module is loaded. It drops each recorded `DEFAULT`
  (`ALTER ... DROP DEFAULT`), then deletes the record. Log: `DEFAULT dropped at the end of the upgrade`.
* **Undo if the end step never ran.** The leftover record is undone at whichever comes first:
  * the **next registry load**: `_register_hook` of `styd.odoo.bridge.service`, in a savepoint, which runs on
    every server start and every registry reload;
  * the **next upgrade**: the pre-guard, before it sets anything new.

  Both log a warning: `DEFAULT left by an upgrade that stopped before its end step, now dropped: ...`.
  A `DEFAULT` is dropped only if it is still the exact text the guard recorded. A default that someone
  changed in the meantime is left alone. The record is cleared either way.
* Guarded tables are computed, not listed by hand: the models of every record in the manifest's data files
  (with `_inherits` parents, since an `ir.cron` row is also an `ir_act_server` row), plus the `ir.model*`
  rows Odoo writes for the bridge's own models. On 20.0 these are `ir_access, ir_act_server, ir_act_window,
  ir_cron, ir_model, ir_model_constraint, ir_model_data, ir_model_fields, ir_model_fields_selection,
  ir_model_relation, ir_ui_menu, ir_ui_view, res_groups`.

In the Odoo 20 + Website upgrade (section 5), the log shows the following, in order:

```
pre-guard   STYD upgrade guard: DEFAULT set while modules load: ir_ui_view.visibility = 'public'
end-migrate STYD discuss: bot partner created (id 6)
end-guard   STYD upgrade guard: DEFAULT dropped at the end of the upgrade: ir_ui_view.visibility
```

Afterwards, `ir_ui_view.visibility` is `NOT NULL` with no default, exactly as before the upgrade, and the
record is gone. The bridge's views have `visibility = 'public'`, the value website itself would have written.

### 3.3 Does Odoo commit between the pre- and end- stages? Yes.

During `-u`, `odoo/modules/loading.py` handles each module of the graph in `load_module_graph` in this
order:

1. Run its `pre-` scripts.
2. Load its Python and its data.
3. Run its `post-` scripts.
4. Set it `installed` with `latest_version` = the new version.
5. Call **`cr.commit()`**.

The commit is at line 249 on Odoo 15, 260 on 16, 256 on 17, 255 on 18, 273 on 19 and 254 on 20 (official
images listed in section 5). `end-` scripts run only later, in `load_modules`, once the whole graph is loaded.

So between the bridge's `pre-guard` and its `end-guard` there is at least one commit: the bridge's own. There
is one more for each module loaded after it (account, website...). **A crash in between (process killed,
out of memory, server stopped) leaves the `DEFAULT` and its record in place.** The bridge is also already
marked as upgraded (0.11.1). A later `-u` with no version change would not run the `0.0.0` scripts again,
so the end step would never come. That is why the record is undone at the next registry load.

Tested on Odoo 20 with Website and Accounting, upgrading 0.10.0 to the fix (`scratchpad\lab\crash20.sh`):

1. The upgrade runs until pre-guard has logged.
2. A lock is queued on `ir_ui_view`, so that end-guard's `DROP DEFAULT` waits.
3. The Odoo container is killed while it waits.

| | After the crash | After the next start (plain registry load) | After the next upgrade instead |
|---|---|---|---|
| `ir_ui_view.visibility` | `NOT NULL`, `DEFAULT 'public'` | `NOT NULL`, no default | `NOT NULL`, no default |
| Record | `[["ir_ui_view", "visibility", "'public'::character varying"]]` | gone | gone |
| Module | `20.0.0.11.1 installed` | same | same |
| Log | | `WARNING ... DEFAULT left by an upgrade that stopped before its end step, now dropped: ir_ui_view.visibility` | the same warning from pre-guard, then a normal set and drop |

The crash also stopped `end-migrate` from running, so the bot was not created. Discuss creates it at first
use (`_bot()` calls `ensure_bot`). In the lab, the first chat with the bot created it, with its xml id and
image, and the "not connected" answer was posted. The only effect of such a crash is therefore that the bot
appears at first use instead of at the upgrade.

### 3.4 Version, listing, tests

* Version `<series>.0.11.1` in the manifest, in `tests/test_orm_bridge.py` (`EXPECTED_MANIFEST_VERSION`) and
  in the listing footer. The listing changelog has a 0.11.1 entry, worded per series:
  * 20: Accounting or Website.
  * 18/19: Accounting.
  * 15 to 17: a general line, because the bug did not occur there.
* New `tests/test_upgrade_safe_data.py` (8 tests):
  * `u01`: data files create only technical records (an allowlist), never `res.partner`.
  * `u02`: with whatever is installed, every required field that a foreign module adds to a guarded table
    is covered: the table is guarded, and the guard reads a declared default equal to the ORM's own
    `default_get`.
  * `u02b`: an unknown `NOT NULL` column with no declared default gets nothing: it stays `NOT NULL` with no
    default, and nothing is recorded. A declared default is read from the model class
    (`ir.ui.view.mode` = `primary`, from `base`).
  * `u02c`: set, record, drop. `NOT NULL` is kept throughout.
  * `u02d`: a leftover record is undone by the service's `_register_hook`. A `DEFAULT` changed by someone
    else since is left alone.
  * `u03`: the bot exists, with its xml id (noupdate), its image and no user.
  * `u04`: a deleted bot is created again at first use, once, and a lookup never creates it.
  * `u05`: the registry is complete at runtime.

## 4. Audit of the data files

Every file in the manifest's `data` list, on every series. The data files are the same on all series, with
two exceptions: the access CSV is `ir.access.csv` on 20 and `ir.model.access.csv` before, and 15 has no
`neutralize.sql`.

| File | Records (model) | Foreign required fields (Odoo 20, 143 apps installed) | Verdict |
|---|---|---|---|
| `security/styd_bridge_channel_security.xml` | 1 `res.groups` | none | safe (guarded) |
| `security/ir.access.csv` / `ir.model.access.csv` | access rows | none | safe (guarded) |
| `data/ir_cron_channel.xml` | 1 `ir.cron` (+ `ir_act_server` row) | none | safe (guarded) |
| `data/discuss_data.xml` (0.11.0) | 1 **`res.partner`** + 1 `ir.cron` | **`autopost_bills` (account), `group_rfq`, `group_on` (purchase_stock)** | **the bug**: partner moved to code |
| `views/*.xml` (5 files) | 7 `ir.ui.view`, 4 `ir.actions.act_window`, 5 `ir.ui.menu` | **`ir.ui.view.visibility` (website, Odoo 20 only; declared default `public`)** | **same class**: covered by the guard |
| `data/neutralize.sql` | none (UPDATE run by `odoo-bin neutralize`) | n/a | not loaded at upgrade |
| Odoo's rows for the bridge's own models | `ir.model`, `ir.model.fields`, `.selection`, `.constraint`, `.relation`, `ir.model.data` | none | safe (guarded) |

Method: `upgrade_guard.data_record_models()` parses the manifest's data files (records, `menuitem`,
`template`, `act_window`, CSV names). Then, on an Odoo 20 database with 143 modules installed (Accounting,
Sales, Purchase, Inventory, CRM, Project, Employees, Time Off, Attendances, Point of Sale, Manufacturing,
Website), every required stored field of those models is listed together with the modules that define it,
and compared with the bridge's dependency closure (`base, base_setup, bus, html_editor, mail, web,
web_tour`).

## 5. Tests (Docker on this PC, local only)

For each series: a PostgreSQL container and the official `odoo` image, with Accounting installed in a
template database. Each scenario then runs on a copy of that template (database + filestore):

1. Install **0.10.0**, then upgrade to **0.11.0** (the release-text tip), to reproduce the bug.
2. Install **0.10.0**, then upgrade to the **fix**. Then check the bot (xml id, noupdate, image, no user,
   `autopost_bills = ask` where the field exists). Then check Discuss: with the assistant on, the admin
   writes in their chat with the bot; the bot takes the question and answers "not connected", since there
   is no pairing. Then run all module tests on a copy (`--test-tags /styd_odoo_bridge`).
3. Same as 1 and 2 from **0.10.2**, the released tip of each series branch.
4. **Website**: 0.10.0 with Website and Accounting, upgraded to 0.11.0 (repro), then to the fix.
5. Fresh install of **0.11.0**, then upgrade to the fix. The bot must be the same partner (same id).
6. **Fresh install** of the fix, plus the Discuss check, plus all module tests on a fresh install.
7. **Uninstall** of the fix (`button_immediate_uninstall`). The bot partner and every xml id of the module
   must be gone.
8. **Crash between the pre- and end- stages** (20.0, Website + Accounting), described in section 3.3.

The whole matrix (1 to 7) was run again on all six series with the final code (`DEFAULT` guard), on 4 Dec.
The test counts went up by 2 since the first version of this fix (`u02c`, `u02d`).

Builds used: 0.10.0 / 0.10.2 / 0.11.0 =
* 15.0 `7b3fb56` / `6b5b4c8` / `9e21f8c`
* 16.0 `4cf267f` / `8f60ca3` / `7f5b1ea`
* 17.0 `8f2b5fb` / `1f63c4b` / `9940dfc`
* 18.0 `99d8a85` / `6b7fe9e` / `5c3bc52`
* 19.0 `2e9effc` / `be8e103` / `2ed608b`
* 20.0 `203f34e` / `f07a617` / `0fdf1bc`

Images: `odoo:15.0`, `odoo:16.0-20250909`, `odoo:17.0-20260908`, `odoo:18.0-20261015`, `odoo:19.0-20260528`,
`odoo:20.0-20261112`. PostgreSQL 13 for 15, 15 for 16, 16 for the rest.

### Results (final code with the DEFAULT guard, every scenario on every series)

| Series | 0.10.0 → 0.11.0 (Accounting) | 0.10.x → fix (Accounting) | 0.10.0 + Website → 0.11.0 | 0.10.0 + Website → fix | 0.11.0 → fix | Fresh install | Module tests (upgraded 0.10.0 / 0.10.2 / fresh) | Uninstall |
|---|---|---|---|---|---|---|---|---|
| 20.0 | **fails** (`autopost_bills`), both 0.10.0 and 0.10.2 | passes, both | **fails** | passes; `DEFAULT 'public'` set on `ir_ui_view.visibility`, then dropped; column stays `NOT NULL`, no default, record cleared | passes, same bot id | passes | 242/242 · 242/242 · 242/242 | bot and xml ids gone |
| 19.0 | **fails** (`autopost_bills`), both | passes, both | **fails** (`autopost_bills`) | passes (nothing to guard) | passes, same bot id | passes | 242/242 · 242/242 · 242/242 | gone |
| 18.0 | **fails** (`autopost_bills`), both | passes, both | **fails** (`autopost_bills`) | passes | passes, same bot id | passes | 240/240 · 240/240 · 240/240 | gone |
| 17.0 | passes (no required column) | passes, both | passes | passes | passes, same bot id | passes | 240/240 · 240/240 · 240/240 | gone |
| 16.0 | passes | passes, both | passes | passes | passes, same bot id | passes | 240/240 · 240/240 · 240/240 | gone |
| 15.0 | passes | passes, both | passes | passes | passes, same bot id | passes | 240/240 · 240/240 · 240/240 | gone |

In every upgrade and fresh install, the Discuss check gave the same result: the bot exists (one partner of
that name), has its image and no user, and its xml id is noupdate. The admin's message became a question
(`blocked`, `not_connected`), and the bot posted 1 line in the chat (on 15/16 `mail.channel`, on 17+
`discuss.channel`).

Extra checks on 20.0:

* **Install in the same run as an upgrade of Accounting** (`-i styd_odoo_bridge -u account`): passes. The
  bot is created, and Discuss works.
* **143 apps installed**: the fix installs and Discuss works. In the module tests, all but one pass;
  `test_upgrade_safe_data` passes in full. The one failure is `test_orm_bridge.test_01_list_models_allowlist_only`.
  That test is written for a base-only database: it asserts `sale.order` and `mrp.production` are *not*
  listed because those apps are absent. This change does not touch the test or the code it checks.
* Before the guard existed, the bot fix alone, upgrading 0.10.0 with Website on 20.0, failed with
  `null value in column "visibility" of relation "ir_ui_view"`. That is why section 3.2 exists.
* The first version of the guard dropped `NOT NULL` during the upgrade, then set it again. The owner asked for
  a guard that never weakens a constraint, so it was replaced by the `DEFAULT` described in 3.2.
* The 143-apps check and the `-i styd_odoo_bridge -u account` check were run on the first version of the
  guard and were not repeated. Neither one runs the `0.0.0` scripts, so the change of guard does not affect
  them.

Lab logs (scratchpad, temporary): `...\scratchpad\lab\v<NN>\final.log` and one log per step.

## 6. Differences between the six branches

| | 15.0 | 16.0 | 17.0 | 18.0 | 19.0 | 20.0 |
|---|---|---|---|---|---|---|
| `post_init_hook` signature | `(cr, registry)` | `(cr, registry)` | `(env)` | `(env)` | `(env)` | `(env)` |
| Bot image value | base64 | base64 | base64 | base64 | base64 | `BinaryBytes` (Odoo 20 refuses raw bytes, as the XML's `type="bytes"` did) |
| Migration folder | `15.0.0.11.1` | `16.0.0.11.1` | `17.0.0.11.1` | `18.0.0.11.1` | `19.0.0.11.1` | `20.0.0.11.1` |

Everything else is identical on all six branches: `upgrade_guard.py`, `migrations/0.0.0/*`, the
`_register_hook` in `models/bridge_service.py`, `ensure_bot`, `_bot(create=...)`, the data-file change and
the new test file. `upgrade_guard.py` reads a field's declared default from `MetaModel.module_to_models`
(15 to 18) or `MetaModel._module_to_models__` (19, 20), and from `field.args` (15) or `field._args__` (16+).
The code handles all of these.

## 7. Limits and notes

* The guard runs on version changes, which is what an upgrade to a new release is. A `-u` with no version
  change runs no migration scripts. Such a run can only insert new technical records if the module's files
  were changed without a version bump, which a release never does.
* The guard never weakens a constraint: `NOT NULL` stays on every column throughout. The only change is a
  temporary column `DEFAULT` equal to the field's own declared default, on the columns the registry does not
  know yet. Rows written in that window get exactly the value the ORM would have written. If a field has no
  plain declared default (none today), the guard does nothing for it and logs a warning. An upgrade that
  inserts into that column would then fail as before, rather than store an invented value.
* While the `DEFAULT` is in place, it applies to every insert into that table, not only the bridge's. Modules
  that know the field always send the value, so in practice it only fills rows that would otherwise have
  failed.
* The record lives in `ir_config_parameter`, so it is committed and rolled back together with the
  `DEFAULT`s it describes.
* Installs of 0.11.0 that already exist need nothing: the upgrade keeps their bot (same id, already
  noupdate).
* Not done here: commit, push, Odoo Apps packaging, and the listing branches.
