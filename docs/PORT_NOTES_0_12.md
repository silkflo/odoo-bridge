# Bridge 0.12 on 18.0: notes

18.0 is the reference line of 0.12 (`claude/bridge-0-12-port-18-0-fb740f`): the contract
([TOKEN_READ_MODES_0_12.md](TOKEN_READ_MODES_0_12.md), [DISCUSS_CONTRACT.md §12](DISCUSS_CONTRACT.md),
[CAPABILITIES_0_12.md](CAPABILITIES_0_12.md)) was built here first, so nothing was ported to this branch.
16.0, 17.0, 19.0 and 20.0 keep their own `docs/PORT_NOTES_0_12.md` with what their port changed.

## Release gate on the newest image (S10, 2026-12-11)

`python tools/release_gate/release_gate.py 18 --image odoo:18.0@sha256:580af0e1c1d7bd791bb085400faaf1d56be091ea91a8d0706fb73b5fa876c174` (build 18.0.20261203, image of 2026-12-03, the newest
`odoo:18.0` on 2026-12-11): **GATE PASSED, 15 checks, 0 failed**. Every test run (a to d) 388 tests, 0 failed, 0
errors; (e) 76 default tests; (f) no ERROR / WARNING line from this module. Upgrades to `18.0.0.12.0`, each
followed by the default tests (76 run, 0 failed): store (origin/18.0, 18.0.0.11.10), 0.11.2, `origin/release/0.11.1-18.0` (18.0.0.11.1), 18.0.0.11.10 (what clients run today; the same commit as the store, e844858).
Nothing broke on this image: no code change.

## S11 audit fixes (2026-12-11)

The fixes for `audits/S11_BRIDGE_0_12_AUDIT.md` were made here first, then ported to 16.0, 17.0, 19.0 and 20.0
with the same behaviour. What changed:

- **New installs start in `reporting_user`.** `post_init_hook` stores `token_read_mode = reporting_user` when no mode is
  stored. An upgrade runs no install hook and no migration touches the mode, so a 0.11 database keeps reading as before
  (nothing stored = `sudo`). Until a reporting user is chosen, every token-path route but `/health` answers
  `400 reporting_user_missing`, "Choose a reporting user in Settings > Speak To Your Database.", in `reporting_user` and
  `per_member` alike, and is never served in another mode. The outbound connection and Discuss are unchanged. Settings
  shows a warning until one is chosen; Settings, the setup screen and the pairing screen show the Reporting user field
  with a help line recommending a dedicated read-only user (the pairing field, "Connector owner", is now named
  "Reporting user").
- **M1.** An administrator member reads as the reporting user, never above it: every route answers `owner_rights`
  (test_23 covers read_group, `/models` and fields).
- **L1.** The five metadata routes run in the read-only cursor with the 19 s statement timeout; a timeout answers
  `504 read_timeout`.
- **L2.** Access-log rows older than 90 days are deleted by an autovacuum job. The pre-auth refusals (`unauthorized`,
  `bridge_disabled`, `bridge_token_missing`) from one address are written once per minute and counted on that row
  (Repeats).
- **L3.** `neutralize.sql` also turns the bridge off and deletes the token hash, so a neutralized copy answers
  `bridge_disabled`, then `bridge_token_missing`.
- **L4.** `uninstall_hook` deletes every `styd_odoo_bridge.*` parameter. `__init__.py` now exports it next to
  `post_init_hook` (Odoo looks the manifest name up on the package), and test_h05 checks that both manifest names
  resolve there.
- **L5, N3.** CSV formula escaping skips leading Unicode spaces (no-break, zero-width, BOM) and also covers `|`. The
  answer-in-channel setting stays off by default and its help names who sees the answer.
- **§7 tests:** per-member read across companies without company_ids (test_25), neutralize through HTTP (test_26 and
  test_h04), nonce expiry through the route (test_27), read_timeout in per_member and on metadata (test_50, test_51),
  the POST signature vector (test_02), uninstall leaves no parameter (test_h05), install mode and upgrade mode
  (test_03, test_h06), no reporting user refused (test_16).

### CSV files in Discuss: what Odoo 18 protects

The CSV of an answer is an `ir.attachment` on the channel, created as the asker. test_15 compares it on every path with
a plain file someone shares in the same conversation, and they are equal. Search and `check('read')` follow who can open
the conversation: in a private group a bystander cannot find it. Download by id (`/web/content/<id>`) is looser on
Odoo 18: `ir.binary._find_record` lets any internal user fetch any attachment whose id they know, ours or Odoo's own,
and `ir.attachment.read()` is not checked against the linked record. This is Odoo's own behaviour for every file shared
in Discuss, not this module's, so the docs say "Odoo protects it like any other file shared in that conversation" rather
than "only people who can open the conversation". Portal users get nothing on any path.

A non-member of a private group, on 18.0 (logged by test_15 in every run):
`{'read': True, 'search': False, 'check': False, 'download': True}`. The same per version, from the S11 gates: 16.0
`read False, download True`; 17.0 `read True, download True`; 19.0 and 20.0 every path closed, download included.
Search and the check are closed on every version.

### Release gate (S11, 2026-12-11)

Same command and image as S10, upgrades from store, 0.11.2, `origin/release/0.11.1-18.0` and e844858:
**GATE PASSED, 15 checks, 0 failed**. Every test run (a to d) 399 tests, 0 failed, 0 errors; (e) 78 default tests;
(f) no ERROR / WARNING line from this module; every upgrade followed by 78 default tests, 0 failed. Fresh databases log
`token read mode stored: 'reporting_user'`; the four upgraded databases log `None` (read as before).

## S12 real-install fixes (2026-12-11)

Fixes for `audits/S12_REAL_INSTALL_TEST.md` (B1, B4, L2, L3, L4, L5). Made here first (18.0 is the reference line), then applied with no change to 16.0, 17.0, 19.0 and 20.0. No version bump (0.12.0 is not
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

**Release gate (S12, 2026-12-11).** The S10 command and image (`odoo:18.0@sha256:580af0e1…`, build 18.0.20261203, still the newest `odoo:18.0` on 2026-12-11), upgrades from store (origin/18.0, 18.0.0.11.10), 0.11.2, `origin/release/0.11.1-18.0` (18.0.0.11.1) and e844858 (18.0.0.11.10): **GATE PASSED, 15 checks, 0 failed**. Every test run (a to d) 408 tests, 0 failed, 0 errors; (e) 83 default tests; (f) no ERROR / WARNING line from this module; every upgrade followed by 83 default tests, 0 failed. The new tests alone on the unpatched tip (run (a), no demo): 7 failed and 3 errors, every one a new or changed test.

**B1 lab (2 cron workers, prefork).** Odoo 18 in prefork (2 HTTP, 2 cron workers), one active pairing, the leader recycled with SIGINT 4 s after it took over, so the other cron worker has run no keeper yet. Unpatched tip: a new leader 57.5 s and 60.1 s after the handover line (S12 measured about 65 s). Patched: 0.1 / 0.1 / 0.1 s, three rounds out of three (twice in a cron worker the master had just started).

## Release-check fixes (2026-12-12)

Fixes for `docs/RELEASE_CHECK_0_12.md` (branch claude/bridge-0-12-release-check-ebcd53): F11, F5, F6, and the
store page of record. Made here first (18.0 is the reference line), then applied with no change to 16.0, 17.0, 19.0 and 20.0. No version bump, no data change, no migration.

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
  `static/description/index.html` built with `tools/store_page_for_version.py 18` from
  claude/bridge-0-12-release-check-ebcd53 (`--check`: PASS).
- **Tests.** `tests/test_release_fixes_0_12.py` (new, deep): the ladder then 600 s, its reset by a good answer,
  600 s after a `426`, status writes one at a time. `test_channel_core.py` test_13 expects the first step (15 s),
  test_14 renamed (ten minutes). On the unpatched 18.0 tip the four new tests fail (2 failed, 2 errors).

**Release gate (release-check fixes, 2026-12-12).** Image `odoo:18.0@sha256:580af0e1…` (the S10 image, still the newest), store (origin/18.0 e844858) 18.0.0.11.10; upgrades from store, 0.11.2, `origin/release/0.11.1-18.0` and e844858 (18.0.0.11.10): **GATE PASSED: 15 check(s), 0 failed**. Every test run (a to d) 412 tests, 0 failed, 0 errors (4 more than S12: the new file); (e) 83 default tests; (f) no ERROR / WARNING line from this module; every upgrade exit 0, then 83 default tests, 0 failed.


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

**Lab (2026-12-12, image `odoo:18.0@sha256:580af0e1…`, local STYD hub with the memory store, fictional data).** Paired with `--max-cron-threads=0`: approved, first hello 0.1 s after the claim, health call ok.
- (a) cron workers off, 2 HTTP workers: no hello in 60 s without traffic; first request (`/web/login`, 200, 0.18 s) brought the channel 0.2 s after it started; 10/10 calls ok over 5 minutes without traffic; leader an HTTP worker (pid 23).
- (b) no cron. `--limit-request=6`, 2 workers, traffic every 2 s for 240 s: 115 requests, 0 not 200, 18 worker exits, 15 handovers, 15 hellos, no offline window (polled every 0.5 s). 1 worker, leader `SIGKILL`ed, next request 40 s later, 3 rounds: no hello before the request, back 0.16 s / 0.16 s / 0.17 s after it. 2 workers, traffic every 5 s, leader `SIGKILL`ed, 3 rounds: back 2.1 s / 0.26 s / 0.29 s after the kill; health call ok after.
- (c) copy of the paired database (`createdb -T`) next to the original (keeper cron on): `odoo-bin neutralize` exit 0; the copy's pairing `revoked:false:neutralized`, `database.is_neutralized=true`, `styd_odoo_bridge.enabled=False`. Then the Bridge switched on again, every cron active, 2 cron workers and 87 requests on the copy over 180 s: no hub event for the pairing, original session kept: yes, online yes, 0 channel log lines on the copy, health call on the original ok. Control (same copy NOT neutralized): hub events `session_replaced` then `hello`, original session replaced: yes (the case neutralization prevents; the hub's uuid check, H1, answers it).
- (d) normal server (2 cron workers, no web request at all): channel up 3.47 s after start; leader stopped by `SIGINT` back 0.34 s, by `SIGKILL` back 1.18 s; 16 keeper runs logged; health call ok.

**Release gate (safety net part 1, 2026-12-12).** Image `odoo:18.0@sha256:580af0e1…`, store (origin/18.0 e844858) 18.0.0.11.10; upgrades from `0.11.2`, `e844858`, `origin/release/0.11.1-18.0`, `store (origin/18.0)`: **GATE PASSED: 15 check(s), 0 failed**. Every test run (a to d) 427 tests, 0 failed, 0 errors (15 more than the release-check fixes: the new file); (e) 87 default tests (4 more); (f) no ERROR / WARNING line from this module; every upgrade exit 0, then 87 default tests, 0 failed.
