# Bridge 0.12 on 20.0: port notes (S8)

What was ported: everything the 18.0 reference line (`claude/bridge-0-12-port-18-0-fb740f`, 62df22b) added
since 37f4cf1:

- S1, token path read modes `sudo` / `reporting_user` / `per_member` (43889e7),
- S3, channel leader handover and the token contract fixes (64aaad0),
- S6, `discuss.v2` answers (62df22b): renderer, record links checked as the asker, CSV attachments, "Open in
  STYD" only in the asker's own chat with the assistant (thread id `^[A-Za-z0-9_-]{8,64}$`, URL-encoded).

The behaviour is the 18.0 one: same contract (docs/TOKEN_READ_MODES_0_12.md, docs/DISCUSS_CONTRACT.md §12),
same refusal codes, same `/health` keys (`token_read_mode`, `styd_group_restricted`, the two `token_*_v1`
features on the HTTP route only), same hello features (`["discuss.v1", "discuss.v2"]`), same Discuss HTML for
the same description. The tests are 18.0's, with two test-only adaptations to Odoo 20's API (below).

## Code that differs from 18.0, and why

These files are byte for byte 18.0's: `bridge_discuss_v2.py`, `bridge_token_signature.py`,
`bridge_channel.py`, `bridge_channel_executor.py`, `bridge_channel_protocol.py`, `bridge_discuss_text.py`,
`res_config_settings.py`, `tests/fake_hub.py` and `tests/test_channel_handover.py`. The other touched files
differ from 18.0 only where 20.0 already differed before the port, and in the four places marked **changed**
below (two in the module, two in the tests).

| Area | Odoo 20 | What the port does |
|---|---|---|
| Access rows | `ir.model.access` is gone; `ir.access` rows always grant an operation, and Odoo 20 does not warn about a model without a row. | **changed:** no access row for `styd.odoo.bridge.member.key` (18.0 adds one that grants nothing to `ir.model.access.csv`, which 20.0 does not have). Same result: nobody reads the key through Odoo (`test_token_read_modes.test_30_settings` checks it as every user). `bridge_member_key.py`'s docstring says so. |
| Binary values | A Binary field takes raw bytes as `odoo.tools.BinaryBytes` (20.0 already sends the bot's image that way). | **changed:** the CSV attachments of a v2 answer are created with `"raw": BinaryBytes(data)` (`bridge_discuss._post_v2`). Same file, same bytes. |
| `read_group` | 20.0 always reads groups with the private `_read_group` (`ORM_USE_PRIVATE_READ_GROUP = True`), shaped as `formatted_read_group`. | Kept. 18.0's token modes only add arguments (`owner_rights`, `token_path`) to the entry points; `_orm_list_models` sits next to 20.0's `_orm_run_read_group` (a textual merge conflict, no logic change). A non-sudo read goes through `_orm_base` (`with_user(reporting user)`, or the member's env), and `_read_group` applies that user's record rules, so the answer has the same shape in every mode. |
| Record rules (tests) | `ir.rule` is gone: a record rule is an `ir.access` row with a `domain`; a row without a group is a restriction (AND-ed, as a global `ir.rule`). | **changed (test only):** `TokenModesCase.rule()` in `test_token_read_modes.py` creates an `ir.access` row (`group_id` False, `operation` `r`, the same domain) when `ir.access` exists, an `ir.rule` before. Found by the first 20.0 gate run (`test_11_a_custom_record_rule_applies`, `test_20_signed_member_reads_their_own_rows`: `KeyError: 'ir.rule'`). |
| Attachment content (tests) | `ir.attachment.raw` reads back as a binary value object (`LocalBinaryFile`), not `bytes`; it has `decode()` and `bytes()` but no `startswith`. | **changed (test only):** `test_discuss_v2.test_07` checks the byte order mark on `bytes(att.raw)`. Found by the first 20.0 gate run. |
| Access checks | `check_access_rights` is gone. | No change: 18.0's new code calls `model_check_access` (`check_access` when `has_access` exists) and `_filtered_access`. |
| User groups | `group_ids` / `all_group_ids`, as 19. | No change: groups are read only through `bridge_channel_executor.user_groups()`; the tests use `channel_common.GROUPS`. |
| Settings action | 20.0's `action_styd_bridge_settings` has no `target: inline` (20 base). | No change: the member key shown once still travels in that action's context. Checked in a browser on 20 (Owl 3): saving `per_member` without the group restriction is refused; with it, the key shows once in the `CopyClipboardChar` widget, and a reload shows "A key is set" and **Regenerate**. Cosmetic only: the page reopened after the save adds a "Settings" breadcrumb (no `target: inline`). |
| Icon fonts | 20.0 draws no Font Awesome glyph in Discuss (docs/DISCUSS_STYLE_PROBE.md). | No change: the v2 renderer uses no icon font (the button's arrow is the text `↗︎`). The Settings "Regenerate" button keeps `icon="fa-refresh"`, as 20.0's other buttons keep their `fa-` icons: Odoo 20 draws it with its own icon font (checked in a browser). |
| Discuss | `discuss.channel`, `channel_type == "chat"`; the sanitizer keeps the module's markup unchanged (it keeps `role`, which the module does not emit). | No change. The tests assert stored body == built HTML on 20 as on 18. |

## Not equal to 18.0

Nothing in behaviour. Documentation only: the status lines of docs/TOKEN_READ_MODES_0_12.md (and its
member-key storage line), docs/DISCUSS_CONTRACT.md §12 and docs/CAPABILITIES_0_12.md name 20.0;
docs/discuss_v2_sample has 18.0's and 16.0's screenshots, none of 20.0.

## Release gate on the newest image (S10, 2026-12-11)

`python tools/release_gate/release_gate.py 20 --image odoo:20.0@sha256:d6055b1c76fab523e9e441c8ce89d8392c634a18f28f604ad4b4d89c9dcff11b` (build 20.0.20261203, image of 2026-12-03, the newest
`odoo:20.0` on 2026-12-11): **GATE PASSED, 14 checks, 0 failed**. Every test run (a to d) 390 tests, 0 failed, 0
errors; (e) 76 default tests; (f) no ERROR / WARNING line from this module. Upgrades to `20.0.0.12.0`, each
followed by the default tests (76 run, 0 failed): store (origin/20.0, 20.0.0.11.2), 0.11.2, `origin/release/0.11.1-20.0` (20.0.0.11.1).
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

**Where 20.0 differs from 18.0:**

- **Changed (test only):** test_15 creates its plain shared files with `"raw": BinaryBytes(…)`, as the module creates
  the CSV on 20 (`bridge_discuss._post_v2`), and reads a download as `bytes(found.raw)` (a binary value object on 20).
- No module code difference: the 18.0 patch applied without a conflict. Parameters go through `_icp_get` /
  `_icp_set` (`get_str` / `set_str` on 20) and the tests' `Params` wrapper; `neutralize.sql` and the uninstall test use
  `ir_config_parameter.value` as 20.0's own code does; `rule()` creates `ir.access` rows as before.
- **Changed (test only):** after SQL on `ir_config_parameter`, the tests drop the parameters' cache with
  `env.transaction.invalidate_ormcache("stable")` (the model's `_clear_cache_name`): Odoo 20's registry has neither
  `clear_all_caches` nor `clear_caches` (16 to 19 use those). Found by the first S11 gate run on 20 (test_h04, test_h05,
  test_h06, test_26: `AttributeError: 'Registry' object has no attribute 'clear_caches'`).

**CSV files in a private group, a non-member, on 20.0** (logged by test_15 in every run): `{'read': False, 'search': False, 'check': False, 'download': False}`. A plain file
shared in the same conversation answers the same on every path (test_15 asserts it). On 20 every path is closed to a non-member. Download by id is Odoo's own
rule for attachments (looser on 16 to 18), so the docs say the CSV is protected like any other file shared in that conversation.

**Release gate (S11, 2026-12-11).** The second run (the first failed only on the cache helper above). The S10 command and image, upgrades from store (20.0.0.11.2), 0.11.2 and `origin/release/0.11.1-20.0` (20.0.0.11.1): **GATE PASSED, 14 checks,
0 failed**. Every test run (a to d) 401 tests, 0 failed, 0 errors; (e) 78 default tests; (f) no ERROR / WARNING line
from this module (the gate lists Odoo 20's own `markdown` warning apart); every upgrade followed by 78 default tests, 0 failed. Fresh databases store `reporting_user`; the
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
  computed fields without dependencies: the form's first onchange showed it off while a token was configured. On 20.0 the indicator was already right (its first onchange runs the compute); the value now comes from `get_values` here too, so every version shows it the same way.
- **L2, wording.** "Connector owner" is now "Reporting user" in every text the module shows: the pairing screen's
  box for an administrator (7 languages), the pairing `UserError`, the `access_denied` detail ("The reporting
  user's Odoo access rights do not allow this read."), the channel's owner-only refusal, the snapshot errors and
  the pairing field label, and on 20.0 the Bridge status screen (field label and two lines, as on 19.0). Codes are unchanged.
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

**Release gate (S12, 2026-12-11).** The S10 command and image (`odoo:20.0@sha256:d6055b1c…`, build 20.0.20261203, still the newest `odoo:20.0` on 2026-12-11), upgrades from store (20.0.0.11.2), 0.11.2 and `origin/release/0.11.1-20.0` (20.0.0.11.1): **GATE PASSED, 14 checks, 0 failed**, first run. Every test run (a to d) 410 tests, 0 failed, 0 errors; (e) 83 default tests; (f) no ERROR / WARNING line from this module (Odoo 20's own `markdown` warning listed apart); every upgrade followed by 83 default tests, 0 failed. The Bridge status screen (as on 19.0, not on 16 to 18) gets the same rename as on 19.0.

**B1 lab (2 cron workers, prefork).** Odoo 20 in prefork (2 HTTP, 2 cron workers), one active pairing, the leader recycled with SIGINT 4 s after it took over, so the other cron worker has run no keeper yet: a new leader 0.0 / 0.1 / 0.1 s after the handover line, three rounds out of three (twice in a cron worker the master had just started). The same lab on the unpatched 18.0 tip: 57.5 s and 60.1 s.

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
  `static/description/index.html` built with `tools/store_page_for_version.py 20` from
  claude/bridge-0-12-release-check-ebcd53 (`--check`: PASS).
- **Tests.** `tests/test_release_fixes_0_12.py` (new, deep): the ladder then 600 s, its reset by a good answer,
  600 s after a `426`, status writes one at a time. `test_channel_core.py` test_13 expects the first step (15 s),
  test_14 renamed (ten minutes). On the unpatched 18.0 tip the four new tests fail (2 failed, 2 errors).

**Release gate (release-check fixes, 2026-12-12).** Image `odoo:20.0@sha256:d6055b1c…` (the S10 image, still the newest), store (origin/20.0 e83e729) 20.0.0.11.2; upgrades from store, 0.11.2 and `origin/release/0.11.1-20.0`: **GATE PASSED: 14 check(s), 0 failed**. Every test run (a to d) 414 tests, 0 failed, 0 errors (4 more than S12: the new file); (e) 83 default tests; (f) no ERROR / WARNING line from this module; every upgrade exit 0, then 83 default tests, 0 failed.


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

**Lab (2026-12-12, image `odoo:20.0@sha256:d6055b1c…`, local STYD hub with the memory store, fictional data).** Paired with `--max-cron-threads=0`: approved, first hello 0.14 s after the claim, health call ok.
- (a) cron workers off, 2 HTTP workers: no hello in 60 s without traffic; first request (`/web/login`, 200, 0.155 s) brought the channel 0.17 s after it started; 10/10 calls ok over 5 minutes without traffic; leader an HTTP worker (pid 20).
- (b) no cron. `--limit-request=6`, 2 workers, traffic every 2 s for 240 s: 114 requests, 0 not 200, 19 worker exits, 15 handovers, 15 hellos, no offline window (polled every 0.5 s). 1 worker, leader `SIGKILL`ed, next request 40 s later, 3 rounds: no hello before the request, back 0.15 s / 0.17 s / 0.17 s after it. 2 workers, traffic every 5 s, leader `SIGKILL`ed, 3 rounds: back 0.29 s / 0.31 s / 0.28 s after the kill; health call ok after. (Run twice: 20 logs a recycled worker as `Exiting cleanly`, not `Worker (pid) exiting`, so the lab's first count read 0 exits with 17 handovers; these are the figures of the second run, counter fixed.)
- (c) copy of the paired database (`createdb -T`) next to the original (keeper cron on): `odoo-bin neutralize` exit 0; the copy's pairing `revoked:false:neutralized`, `database.is_neutralized=True`, `styd_odoo_bridge.enabled=False`. Then the Bridge switched on again, every cron active, 2 cron workers and 87 requests on the copy over 180 s: no hub event for the pairing, original session kept: yes, online yes, 0 channel log lines on the copy, health call on the original ok.
- (d) normal server (2 cron workers, no web request at all): channel up 2.97 s after start; leader stopped by `SIGINT` back 0.29 s, by `SIGKILL` back 0.53 s; 10 keeper runs logged; health call ok.

**Release gate (safety net part 1, 2026-12-12).** Image `odoo:20.0@sha256:d6055b1c…`, store (origin/20.0 e83e729) 20.0.0.11.2; upgrades from `0.11.2`, `origin/release/0.11.1-20.0`, `store (origin/20.0)`: **GATE PASSED: 14 check(s), 0 failed**. Every test run (a to d) 429 tests, 0 failed, 0 errors (15 more than the release-check fixes: the new file); (e) 87 default tests (4 more); (f) no ERROR / WARNING line from this module; Odoo core's own warning listed apart (`odoo.addons.mail.controllers.attachment`: markdown2 is not installed); every upgrade exit 0, then 87 default tests, 0 failed.

## Safety net, part 2: STYD wakes the channel (2026-12-12)

Why: with the keeper cron late (Odoo.sh) and no web traffic, a channel that is down stays down until someone opens
Odoo. STYD's hub now calls the module's own https address when it needs the channel (B2_PROTOCOL.md §19, the hub side
merged in STYD on 2026-12-12: `bridgeHub/wake.ts`). Same code on 16 to 20; no version bump, no data change, no
migration.

- **The route.** `controllers/bridge_wake.py`: `POST /styd_bridge/channel/wake`, `type="http"`, `auth="none"`,
  `csrf=False`, `save_session=False`. No Odoo user, no session; the database is the one Odoo picks for any request
  (`dbfilter`, `--database`, the host name), as for the module's other routes. Every answer's body is `{}`, with
  `Cache-Control: no-store`. The log, codes only (never the address or a header's value): one INFO line per verified
  wake; refused wakes as the module's other pre-auth refusals (L2): at most one WARNING per remote address and refusal
  code a minute, the next line after the minute saying how many were counted (`wake refused (401 bad_signature; 54 more
  since the last line, within a minute)`). In memory per process, no table write: anyone on the internet can send one.
- **The checks** (`models/bridge_channel_wake.py`, §19.3, the first failure answers): 1 more than 30 wake requests in
  the last minute in this process: `429`; 2 shape (the four `X-Styd-Bridge-*` headers, ts 1 to 15 digits, nonce
  `[A-Za-z0-9_-]{16,64}`, sig 64 lowercase hex, body at most 1 KiB, never read past that): `400`; 3 an active pairing
  of THIS database (`_approved_domain()`: state `active`, this database's uuid and creation date, the hub's ack or its
  grace): `401`; 4 the signature, constant time, every secret an envelope may use (`_accepted_secrets()`: current,
  pending, previous within its grace), no early exit: `401`; 5 ts within ±120 s of local now + the pairing's
  `clock_offset_ms`: `401`; 6 the nonce not seen for this pairing in 300 s (in memory, recorded only once 3 to 5 pass):
  `401`; 7 a JSON object with `"t": "wake"`: `400`. Checks 3 to 6 are the same `401`. A pairing id of the wrong shape
  is a `401` with no table read.
- **The signature** (`bridge_channel_protocol.py`): `wake_sig_base` / `sign_wake` / `verify_wake_sig`, §4.2's
  primitive with the purpose `styd-bridge-wake-v1` and the path `/styd_bridge/channel/wake` fixed (never the path the
  request came on). `tests/data/b2_protocol_vectors.json` gains STYD's `wake` (2) and `wake_invalid` (6) vectors,
  unchanged.
- **A verified wake** answers `202` at once. At most one start per 10 s per database (`START_EVERY_S`; a wake inside
  the window is `202` and does nothing). A runner alive in this process: nothing to do. Else the part 1 entry point,
  `bridge_channel.ensure_channel_in_background(dbname, "wake")`, the only channel call: the Bridge off or nothing to
  stream is `idle` (the answer is still `202`: no oracle), another process holding the advisory lock makes this one
  stand by, else it leads and says hello. Nothing else in the channel changed.
- **Capability.** `proto.FEATURES` gains `wake.v1`: every hello carries it, and the hub wakes only a pairing whose
  latest hello did, with an `https://` `public_url` (`web.base.url`).
- **Neutralized copies.** Neutralization revokes the pairing and clears its secret (part 1), so a wake there is `401`
  (`not_paired`) and starts nothing, even with the Bridge switched on again; the hub then answers `channel_offline`.
- **Tests.** `tests/test_wake_0_12.py` (new). Default (customers' builds: no thread, no network, no record): every
  `wake` / `wake_invalid` vector, the first one by value; the route's routing and its place in the routing map;
  `wake.v1` announced; every refusal in its order (flood first and nothing looked up, shape before the pairing, the
  same 401 for unknown / bad signature / body changed / upstream purpose / ±120 s / replayed nonce, the ±120 s edges
  accepted, the hub clock offset, the body checked last so a bad body's nonce is spent); the secrets of a rotation; a
  verified wake starts nothing under test; never raises; many refused wakes in a minute are one log line, then one
  with the count (another code or address has its own line, the address is never written). Deep (fake hub, fictional pairings): a signed wake starts the
  channel and the hello carries `wake.v1`, then the 10 s window, then the live runner; a replayed nonce, an old ts,
  another pairing's secret or id, an unknown id, a wrong body, a pairing waiting for approval or revoked are refused
  and start nothing; one start per 10 s per database; the Bridge off is `202` and idle; a copy (other uuid) is `401`;
  Odoo's own neutralization queries make the wake `401`; `HttpCase`: a signed wake is `202 {}` and calls the entry
  point with the database and `"wake"`, sets no session cookie; unknown, bad signature and stale are the same `401 {}`;
  no headers `400 {}`; GET `405`; an internal error a bare `500 {}`. `test_discuss` test_29 and `test_discuss_v2`
  test_21 expect `wake.v1` in the features.

**Lab (2026-12-12, image `odoo:20.0@sha256:d6055b1c…`).** The real STYD hub (universal-db-ai `main` = `origin/main` bad8b4268, its code read-only, in-memory store) in a node container, Odoo and PostgreSQL in Docker on one network in 198.51.100.0/24 (a documentation range the hub's net guard classes as public), Odoo behind a TLS front at `https://odoo20.wake-lab.example:8443` (a lab CA the hub trusts through `NODE_EXTRA_CA_CERTS`). Hub guard untouched: `STYD_NET_GUARD_MODE=enforce`, no `STYD_NET_OWN_HOSTS`. Cron workers off everywhere. Fictional data.
- Setup: paired with `--max-cron-threads=0`, first hello 0.15 s after the claim; the hub's status shows the features `discuss.v1, discuss.v2, wake.v1`; health call ok.
- Wake, 3 rounds: Odoo restarted (2 HTTP workers, no cron worker), the hub saw the pairing offline, 45 s without any request (no hello), then one STYD call (`health`). Each round: the hub sent the wake, the module answered 202, started the channel (`wake`), the call was answered ok. From the call to its answer: 0.2 s / 0.13 s / 0.12 s; wake to hello (the hub's `woken`): 104 / 75 / 83 ms. No web request reached Odoo but the wakes. Next call with the channel up: ok in 0.02 s, no wake.
- Neutralized copy: a dump of the paired database, `odoo-bin neutralize` exit 0 (pairing `revoked:false:neutralized`), the Bridge switched on again by hand, then the copy started at the original's address (same host name) with the original stopped. A STYD call: the hub's wake reached the copy, `401`; the hub answered `channel_offline` in 0.06 s; no hello, no channel started (copy log: STYD channel: wake refused (401 not_paired)). The same wake signed with production's secret, sent by the lab straight to the copy: `401 {}`. The original back at its address: the next call woke it, ok in 0.1 s.

**Release gate (safety net part 2, 2026-12-12, after the refusal-log change).** Image `odoo:20.0@sha256:d6055b1c…`, store (origin/20.0 e83e729) 20.0.0.11.2; upgrades from `0.11.2`, `store (origin/20.0)`, `origin/release/0.11.1-20.0`: **GATE PASSED: 13 + 1 check(s), 0 failed** (the extra upgrades in a second run of the gate). Every test run (a to d) 448 tests, 0 failed, 0 errors (19 more than part 1: the new file); (e) 98 default tests (11 more); (f) no ERROR / WARNING line from this module; Odoo core's own warning listed apart (`odoo.addons.mail.controllers.attachment`: markdown2 is not installed); every upgrade exit 0, then 98 default tests, 0 failed.
