# Bridge 0.12 on 17.0: port notes

What the 0.12 work of the 18.0 reference line (`claude/bridge-0-12-port-18-0-fb740f`, 37f4cf1..62df22b)
needed on Odoo 17. The behaviour is the 18.0 behaviour: the same contract, refusal codes, `/health` keys,
hello features, access-log rows and Discuss HTML for the same description.

Ported, unchanged in behaviour:

- **S1, token path read modes** (43889e7): `sudo`, `reporting_user`, `per_member`, the member signing key,
  the signed headers, the user directory rule ([TOKEN_READ_MODES_0_12.md](TOKEN_READ_MODES_0_12.md)).
- **S3, channel leader handover and contract fixes** (64aaad0): standby, handover, `module_error` with
  `error_type` (TOKEN_READ_MODES_0_12.md §9).
- **S6, discuss.v2 answers** (62df22b): the renderer, record links checked as the asker, CSV files,
  "Open in STYD" only in the asker's own chat with the assistant, thread id `^[A-Za-z0-9_-]{8,64}$`
  URL-encoded ([DISCUSS_CONTRACT.md §12](DISCUSS_CONTRACT.md#12-richer-answers-feature-discussv2)).
- Their tests: `test_token_read_modes.py`, `test_channel_handover.py`, `test_discuss_v2.py`, and the
  changes to `test_directory_and_version.py`, `test_discuss.py`, `test_rpc_access.py`, `fake_hub.py`.

## Where Odoo 17 differs, and what the code does

The 18.0 patch applied to this branch without one changed line of code: the 17.0 branch already carries
the version helpers the 0.12 code calls. Each difference, checked:

| Odoo API | Odoo 17 | Odoo 18 | In the module |
|---|---|---|---|
| Access check on a model | `check_access_rights` + `check_access_rule` | `check_access` / `has_access` | `bridge_orm.model_check_access` / `model_has_access` pick the one that exists (already on 17.0). Used by the token modes and by the v2 record-link check. |
| Records a user may read | `_filter_access_rules("read")` | `_filtered_access("read")` | `_v2_readable` uses `_filtered_access` when it exists, else `_filter_access_rules` (in the 18.0 code). |
| Discuss model | `discuss.channel` | `discuss.channel` | Same name; members through `channel_member_ids` (`members_field`, `member_partners`). |
| Settings form | `<setting>`, `invisible="expr"` | the same | The 18.0 view is valid on 17 as it is. |
| read_group group keys | `_read_group_get_annoted_groupby` | `_read_group_get_annotated_groupby` | Unchanged 0.12.0 code (`groups_total`), not touched by S1/S3/S6. |
| Record links | `/web#model=…&id=…&view_type=form` opens the form from Discuss; there is no `/odoo/` route | `/odoo/…` too | The module builds `/web#…` links on every version (DISCUSS_STYLE_PROBE.md §4, E05). No record link this port writes uses an `/odoo/` URL. |
| Sanitizer | stores the v2 HTML as built | the same | DISCUSS_STYLE_PROBE.md §3: the stored body is the same on 16 to 20; `test_discuss_v2` asserts `stored == built` here too. |

**Read-only transactions.** The four business routes and, since S11, the five metadata routes read in the channel's own `readonly_cursor`: a
fresh cursor with `SET TRANSACTION READ ONLY` and a local `statement_timeout`, always rolled back. It is
plain PostgreSQL and the same code on 16 to 20. The module uses no Odoo 18 read-only route flag
(`@route(readonly=…)`) and no replica cursor, so there is nothing older to fall back to on 17.

**Access log.** 17.0's token routes already wrote one row per call, and the `member_uid` column was
already there. Rows now carry the reporting user or the signed member, as on 18.0.

**Channel member checks.** `bridge_channel_executor.check_member` (an existing, active, internal user,
not the superuser, in the STYD group when "Only members of the STYD group" is on) and `member_context`
were already on 17.0, identical to 18.0. The token path's `per_member` mode calls the same function. No
code was added.

## Not equal to 18.0

Nothing known. The capability differences of 0.12.0 itself are listed in
[CAPABILITIES_0_12.md, On 17.0](CAPABILITIES_0_12.md#on-170) and are unchanged by this port.

## Release gate on the newest image (S10, 2026-12-11)

`python tools/release_gate/release_gate.py 17 --image odoo:17.0@sha256:8779f8157ddcc37b84014c94646073f46fd4ad776b7a5d95fc3b0dc73a24a8fa` (build 17.0.20260908, image of 2026-09-09, the newest
`odoo:17.0` on 2026-12-11): **GATE PASSED, 14 checks, 0 failed**. Every test run (a to d) 388 tests, 0 failed, 0
errors; (e) 76 default tests; (f) no ERROR / WARNING line from this module. Upgrades to `17.0.0.12.0`, each
followed by the default tests (76 run, 0 failed): store (origin/17.0, 17.0.0.11.2), 0.11.2, `origin/release/0.11.1-17.0` (17.0.0.11.1).
Nothing broke on this image: no code change.

## S11 audit fixes (2026-12-11)

The fixes for `audits/S11_BRIDGE_0_12_AUDIT.md` were made on the 18.0 reference line first and ported here with
the same behaviour, refusal codes, details, settings and tests (18.0's `PORT_NOTES_0_12.md` has the full list):

- **New installs start in `reporting_user`.** `post_init_hook` stores `token_read_mode = reporting_user` when no mode
  is stored. An upgrade runs no install hook and no migration touches the mode, so a 0.11 database keeps reading as
  before (nothing stored = `sudo`). Until a reporting user is chosen, every token-path route but `/health` answers
  `400 reporting_user_missing`, "Choose a reporting user in Settings > Speak To Your Database.", in `reporting_user`
  and `per_member` alike. The outbound connection and Discuss are unchanged. Settings warns until one is chosen;
  Settings, the setup screen and the pairing screen recommend a dedicated read-only user (the pairing field is now
  named "Reporting user").
- **M1** an administrator member reads as the reporting user (`owner_rights`); **L1** the five metadata routes read
  in the read-only cursor with the 19 s timeout (`504 read_timeout`); **L2** 90-day autovacuum of the access log, and
  pre-auth refusals (`unauthorized`, `bridge_disabled`, `bridge_token_missing`) written once per address per minute
  with a Repeats count; **L3** `neutralize.sql` turns the bridge off and deletes the token hash; **L4**
  `uninstall_hook` deletes every `styd_odoo_bridge.*` parameter (now exported by `__init__.py`); **L5, N3** CSV
  formula escaping after leading Unicode spaces and for `|`, answer-in-channel off by default.
- The §7 tests: test_02 (POST vector), test_03 and test_h06 (install and upgrade mode), test_16 (no reporting user),
  test_23 (admin member), test_25 to test_28, test_50, test_51, test_h04, test_h05, test_15 and test_32 (CSV).

**Where 17.0 differs from 18.0:**

- No code difference: hooks take `env` as on 18, the views use `<setting>` and `invisible="…"` as on 18, test_15 creates
  `discuss.channel` rooms.
- **L8:** the record-link row above now says record links (the Settings and setup links are not record links).

**CSV files in a private group, a non-member, on 17.0** (logged by test_15 in every run): `{'read': True, 'search': False, 'check': False, 'download': True}`. A plain file
shared in the same conversation answers the same on every path (test_15 asserts it). Download by id is Odoo's own
rule for attachments, so the docs say the CSV is protected like any other file shared in that conversation.

**Release gate (S11, 2026-12-11).** The S10 command and image, upgrades from store (17.0.0.11.2), 0.11.2 and `origin/release/0.11.1-17.0` (17.0.0.11.1): **GATE PASSED, 14 checks,
0 failed**. Every test run (a to d) 399 tests, 0 failed, 0 errors; (e) 78 default tests; (f) no ERROR / WARNING line
from this module; every upgrade followed by 78 default tests, 0 failed. Fresh databases store `reporting_user`; the
upgraded databases store no mode (read as before).

## S12 real-install fixes (2026-12-11)

Fixes for `audits/S12_REAL_INSTALL_TEST.md` (B1, B4, L2, L3, L4, L5). Made on 18.0 first; the same patch applies here with no change (same code, same tests). No version bump (0.12.0 is not
released yet), no data change, no migration.

- **B1, handover with no standby.** After a leader hands the channel over (its process exits, or the channel stops)
  and lets the lock go, it triggers the keeper cron (`bridge_channel.wake_keeper`: an `ir.cron` trigger in a cursor
  of its own, which Odoo announces with `NOTIFY cron_trigger` on commit), when the channel is still wanted. A cron
  worker that runs no standby yet wakes at once, its keeper starts a runner and that runner takes the free lock.
  Before: the next keeper run, about 60 s. With a single cron worker nothing changes (no other worker to wake).
- **B4, Settings "Bridge Token" indicator.** `get_values` gives `styd_bridge_token_configured`, like the other
  computed fields without dependencies: the form's first onchange showed it off while a token was configured.
- **L2, wording.** "Connector owner" is now "Reporting user" in every text the module shows: the pairing screen's
  box for an administrator (7 languages), the pairing `UserError`, the `access_denied` detail ("The reporting
  user's Odoo access rights do not allow this read."), the channel's owner-only refusal, the snapshot errors and
  the pairing field label. Codes are unchanged.
- **L3, pairing banner time.** The banner and the request line give their zone: `2026-12-11 14:42 CET`, `... UTC`
  for a user without a time zone, `... UTC+03` for a zone with no abbreviation. The table below stays in UTC.
- **L5, status code.** The Bridge on with no token configured answers **409** `bridge_token_missing` (was 500),
  same `error` string and detail, on every token route, `/health` included; the access-log row says 409.
  The only status change of S12 (TOKEN_READ_MODES_0_12.md §5).
- **L4, uninstall.** Nothing deleted: TOKEN_READ_MODES_0_12.md §6 says the assistant's past chats stay in Discuss
  as history.
- **Tests.** `tests/test_s12_fixes.py` (new): the indicator through the form's first onchange and `get_values`
  (default) and through `Form(res.config.settings)` (deep); no "connector owner" left in a string the module shows
  (default); the banner time with its zone (default); 409 through the routes (deep). `test_channel_handover.py`
  test_05 (a handover wakes the keeper once, after the lock is gone) and test_06 (the wake is one keeper trigger,
  due now; none when the Bridge is off); `test_pairing_ux.py` test_u20 checks the banner's zone;
  `test_token_read_modes.py` test_26 expects 409. On the unpatched 18.0 tip these fail (10 failed or errored in
  run (a)); with the fix they pass.

**Release gate (S12, 2026-12-11).** The S10 command and image (`odoo:17.0@sha256:8779f815…`, build 17.0.20260908, still the newest `odoo:17.0` on 2026-12-11), upgrades from store (17.0.0.11.2), 0.11.2 and `origin/release/0.11.1-17.0` (17.0.0.11.1): **GATE PASSED, 14 checks, 0 failed**. Every test run (a to d) 408 tests, 0 failed, 0 errors; (e) 83 default tests; (f) no ERROR / WARNING line from this module; every upgrade followed by 83 default tests, 0 failed.

**B1 lab (2 cron workers, prefork).** Odoo 17 in prefork (2 HTTP, 2 cron workers), one active pairing, the leader recycled with SIGINT 4 s after it took over, so the other cron worker has run no keeper yet: a new leader 0.0 / 0.1 / 0.1 s after the handover line, three rounds out of three (twice in a cron worker the master had just started). The same lab on the unpatched 18.0 tip: 57.5 s and 60.1 s.

## Release-check fixes (2026-12-12)

Fixes for `docs/RELEASE_CHECK_0_12.md` (branch claude/bridge-0-12-release-check-ebcd53): F11, F5, F6, and the
store page of record. Made on 18.0 first; the channel code and tests are the same here, so the same change applies. No version bump, no data change, no migration.

- **F11, waits after a refusal.** `401 not_paired` waits 15, 30, 60, 120, 240, 480 s on the first refusals,
  then 600 s (`NOT_PAIRED_STEPS_S`, `NOT_PAIRED_RETRY_S`); the first good answer starts the ladder again
  (`PairingStream.not_paired_count`). `TOO_OLD_RETRY_S` 3600 to 600. A hub that answers `not_paired` for a few
  seconds after it starts now costs about 15 s, not 10 minutes. The pairing screen text is unchanged.
- **F5, status writes.** `PairingStream._set_status` writes under a lock of its own: the two poll threads no
  longer write the pairing row at once, so a hub outage leaves no `could not serialize access` ERROR line.
- **F6, uninstall sentence.** TOKEN_READ_MODES_0_12.md §6: "Uninstall removes no chat or message from Discuss.
  The assistant's contact goes with the module, so its old messages show no author." (as measured in the
  release check).
- **Store page.** The images of claude/bridge-0-12-store-rewrite-bf310c (46d26f0) copied in, and
  `static/description/index.html` built with `tools/store_page_for_version.py 17` from
  claude/bridge-0-12-release-check-ebcd53 (`--check`: PASS).
- **Tests.** `tests/test_release_fixes_0_12.py` (new, deep): the ladder then 600 s, its reset by a good answer,
  600 s after a `426`, status writes one at a time. `test_channel_core.py` test_13 expects the first step (15 s),
  test_14 renamed (ten minutes). On the unpatched 18.0 tip the four new tests fail (2 failed, 2 errors).

**Release gate (release-check fixes, 2026-12-12).** Image `odoo:17.0@sha256:8779f815…` (the S10 image, still the newest), store (origin/17.0 b30fd5a) 17.0.0.11.2; upgrades from store, 0.11.2 and `origin/release/0.11.1-17.0`: **GATE PASSED: 14 check(s), 0 failed**. Every test run (a to d) 412 tests, 0 failed, 0 errors (4 more than S12: the new file); (e) 83 default tests; (f) no ERROR / WARNING line from this module; every upgrade exit 0, then 83 default tests, 0 failed.


## Safety net, part 1: the channel runs without the keeper cron (2026-12-12)

Why: Odoo.sh runs scheduled actions best-effort (never more often than every 5 minutes on production, a couple of
times a day on staging and development builds) and recycles its workers every few minutes, so the one-minute keeper
cron cannot keep the channel up there. A killed leader waited for the next cron run. The same code on 16 to 20
(`bridge_channel.py` is identical on the five lines); no version bump, no data change, no migration.

- **One entry point, `bridge_channel.ensure_channel(dbname, source, env=None, registry=None)`**: "make sure the
  channel runs". Cheap, idempotent, never raises (answers `"error"`). A runner alive in this process answers its state
  (`leader`, `standby`, `starting`) without reading a table; else it reads, in the caller's `env` or a cursor of its
  own, whether the channel is wanted, and calls `ensure_runner` (the advisory lock still elects one leader per
  database). Not wanted: `"idle"`; under test: `"idle_under_test"`, never a thread. Every path calls it: the keeper
  cron (`_cron_keeper`), web traffic, the pairing screen. `ensure_channel_in_background(dbname, source)` runs it in a
  short thread (`styd-channel-ensure`); never in the gevent process (`odoo.evented`) nor under test.
- **Wanted = what a runner streams.** `_channel_wanted` is now the Bridge switch plus a pairing in
  `_streamable_domain()` (state, secret, THIS database's uuid and creation date, ack or grace), the same rows as
  `PairingStore.load`. Before, it counted any active or waiting pairing: on a copy of the database (other uuid) the
  keeper started a runner that found nothing and stopped, and since S12 (B1) that stop triggered the keeper again.
- **No wake loop.** A runner that stops because the database has nothing to stream (`idle_reason`: `module_gone`,
  `bridge_off`, `no_pairing`, `bad_settings`) no longer wakes the keeper after it lets the lock go; a process exit,
  a lost lock connection or a crash still does (S12 B1 unchanged).
- **Web traffic.** `models/ir_http.py` overrides `ir.http._post_dispatch(response)` (the same classmethod on 16 to
  20). It calls `ensure_channel_from_web(request.db)`: at most once per `WEB_ENSURE_EVERY_S` (30 s) per process and
  database, an in-memory monotonic time (no table read, no write on the fast path); a runner alive here starts
  nothing; else the entry point in a background thread. Any exception is swallowed: the request is served whatever
  happens. Where the versions differ: on 16 and 17 a page that `ir.http._serve_fallback` serves (no route matched:
  website pages by URL, attachment URLs) goes to the dispatcher's `post_dispatch` only, so it does not reach the hook
  (every route does); 18 and 19 call `_post_dispatch` from `_serve_ir_http` and `_serve_ir_http_fallback` inside
  `_transactioning`; 20 from `odoo/http/router.py` (`serve_ir_http`, `_serve_ir_http_fallback`).
- **Pairing screen.** A pairing confirmed by the hub, approved (page or Discuss) or the Bridge switched on from the
  pairing screen calls `_ensure_channel_soon()`: the keeper trigger as before, and the entry point after the commit
  (`cr.postcommit`, once per transaction). The boot hook (`_register_hook`) still only triggers the keeper: the
  prefork master must start no thread.
- **Neutralized copies.** `data/neutralize.sql` (since 0.12.0: every pairing revoked with reason `neutralized`, its
  secrets cleared, the member key deleted, the Bridge off, the token deleted) is what `odoo-bin neutralize` and Odoo.sh
  run on staging and development copies. With the pairing revoked nothing is wanted, so no path starts a channel
  there, even with the Bridge switched on again and every cron active. Pairing the copy again on purpose works as on
  any database (and the web path then runs its channel although neutralization deactivated the keeper cron).
- **Tests.** `tests/test_safety_net_0_12.py` (new). Default (customers' builds): the web path starts nothing under
  test, the hook is in the registry, Odoo's own `get_neutralization_queries` finds this module's SQL, the keeper and
  `_ensure_channel_soon` start nothing under test. Deep: the entry point starts a runner only when wanted, answers a
  live runner without a table, never raises; wanted is what a runner streams (copy, ack grace); the 30 s guard per
  process and database, with no table read in the request; no thread where a runner lives or in gevent; the
  background check; one post-commit check per transaction; no wake after an idle stop, a wake after a process exit;
  Odoo's neutralization queries leave nothing wanted; `HttpCase`: a request calls the hook with its database and is
  served (200) when the check raises.

**Lab (2026-12-12, image `odoo:17.0@sha256:8779f815…`, local STYD hub with the memory store, fictional data).** Paired with `--max-cron-threads=0`: approved, first hello 0.12 s after the claim, health call ok.
- (a) cron workers off, 2 HTTP workers: no hello in 60 s without traffic; first request (`/web/login`, 200, 0.269 s) brought the channel 0.34 s after it started; 10/10 calls ok over 5 minutes without traffic; leader an HTTP worker (pid 22).
- (b) no cron. `--limit-request=6`, 2 workers, traffic every 2 s for 240 s: 115 requests, 0 not 200, 18 worker exits, 14 handovers, 14 hellos, no offline window (polled every 0.5 s). 1 worker, leader `SIGKILL`ed, next request 40 s later, 3 rounds: no hello before the request, back 0.16 s / 0.15 s / 0.17 s after it. 2 workers, traffic every 5 s, leader `SIGKILL`ed, 3 rounds: back 0.35 s / 0.23 s / 0.28 s after the kill; health call ok after.
- (c) copy of the paired database (`createdb -T`) next to the original (keeper cron on): `odoo-bin neutralize` exit 0; the copy's pairing `revoked:false:neutralized`, `database.is_neutralized=true`, `styd_odoo_bridge.enabled=False`. Then the Bridge switched on again, every cron active, 2 cron workers and 87 requests on the copy over 180 s: no hub event for the pairing, original session kept: yes, online yes, 0 channel log lines on the copy, health call on the original ok.
- (d) normal server (2 cron workers, no web request at all): channel up 3.27 s after start; leader stopped by `SIGINT` back 0.3 s, by `SIGKILL` back 0.17 s; 10 keeper runs logged; health call ok.

**Release gate (safety net part 1, 2026-12-12).** Image `odoo:17.0@sha256:8779f815…`, store (origin/17.0 b30fd5a) 17.0.0.11.2; upgrades from `0.11.2`, `origin/release/0.11.1-17.0`, `store (origin/17.0)`: **GATE PASSED: 14 check(s), 0 failed**. Every test run (a to d) 427 tests, 0 failed, 0 errors (15 more than the release-check fixes: the new file); (e) 87 default tests (4 more); (f) no ERROR / WARNING line from this module; every upgrade exit 0, then 87 default tests, 0 failed.
