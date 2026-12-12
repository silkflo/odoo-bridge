# Bridge 0.12 release check

Date: 2026-12-12. Session worktree: `.claude/worktrees/bridge-0-12-release-check-ebcd53`, branch `claude/bridge-0-12-release-check-ebcd53`, from `main` (c0783fd).
Nothing was committed, pushed or merged. The module work lines were only read (`git status` clean on all five afterwards).

## Verdict

| Area | Result |
|---|---|
| Module on 16, 17, 18, 19, 20: manifest, files, scans, fresh install, upgrade from 0.11.x | **Pass**, 5 of 5 |
| Store page (46d26f0) | **Fail on one point**: 2 links on the page return 404 on the live site (F1). Two notes (F3, F4) |
| Acceptance, jj's case on Odoo 18 | **Pass** on handover (0.34 s), Odoo restart (2.8 s), 409, reporting-user refusal, time zone. **Miss** on "channel back after a hub restart in under 5 s": median 5.3 s in the first run, 4.7 s in prefork with one cron worker (F2, kept as is by decision). **jj's hourly wait is not reproduced**, in prefork either (section 3a, F11) |
| Install guide | Rewritten for 0.12 (`docs/INSTALL_SELF_HOSTED.md`) |

Open items for the owner, most important first:

1. **F1** Two store-page links (`/docs/odoo/bridge-security-modes`, `/docs/odoo/upgrade-bridge-0-12`) answer 404. Publish those pages or change the links before the store release.
2. **F2** The backoff stays as it is (your decision). **F11** is the one long wait a plain hub restart can cause: `not_paired` for 10 minutes. Section 3a lists every wait and how to read jj's hub log.
3. **F3** Changelog per version: `tools/store_page_for_version.py` builds each version's page. The two store branches still hold the old text (section 3b, F12).
4. **F4** The new store page is not on the work lines yet. It is copied at release.

## What was checked

| Item | Ref |
|---|---|
| 16.0 work line | `claude/bridge-0-12-store-rewrite-16-0` @ 4f24182 |
| 17.0 work line | `claude/bridge-0-12-store-rewrite-17-0` @ 3e1fb06 |
| 18.0 work line | `claude/bridge-0-12-store-rewrite-18-0` @ cd772a8 |
| 19.0 work line | `claude/bridge-0-12-store-rewrite-19-0` @ 8714f24 |
| 20.0 work line | `claude/bridge-0-12-store-rewrite-20-0` @ e20f771 |
| Store page | `claude/bridge-0-12-store-rewrite-bf310c` @ 46d26f0 |
| Hub for the acceptance test | the real STYD hub code of the local `universal-db-ai` checkout (`main` @ 18a7c1d12), run on 127.0.0.1 with an in-memory session store. No production host was contacted for the lab. The store page links were fetched with a plain GET. |
| Docker | only containers named `styd-gate-*` (the gate) and `rc12-*` (the lab), all removed. `E:\Freelance\Flo\docker-gate.lock` held for the run and released. |

The module is at the root of each work line (`styd_odoo_bridge/`). The shared docs (`docs/INSTALL_*.md`) are on `main`, so this branch is cut from `main`.

## 1. Release check per version

Static checks read the work-line worktrees. Lab checks ran `tools/release_gate/release_gate.py <v> --only f_install_c,upgrade_store,upgrade_0_11_2` (the `version` check always runs) on the local `odoo:<v>.0` image.

| Check | 16.0 | 17.0 | 18.0 | 19.0 | 20.0 |
|---|---|---|---|---|---|
| Manifest version | 16.0.0.12.0 | 17.0.0.12.0 | 18.0.0.12.0 | 19.0.0.12.0 | 20.0.0.12.0 |
| Same 0.12.x everywhere | pass | pass | pass | pass | pass |
| Above the store version (gate `version`) | pass (0.11.2) | pass (0.11.2) | pass (0.11.10) | pass (0.11.2) | pass (0.11.2) |
| `depends` (Odoo modules) | base, base_setup, mail | base, mail | base, mail | base, mail | base, mail |
| `data` files: every one exists | pass (8) | pass (8) | pass (8) | pass (8) | pass (8) |
| XML or CSV in `data/`, `security/`, `views/` missing from `data` | none | none | none | none | none |
| `assets` file exists (`pairing_poll.js`) | pass | pass | pass | pass | pass |
| License | LGPL-3 | LGPL-3 | LGPL-3 | LGPL-3 | LGPL-3 |
| Manifest image `banner.png` | 1200x600, 610 KB | same file | same file | same file | same file |
| `icon.png` | 256x256, 18 KB | same | same | same | same |
| Page on the work line: no `<script>`, no `<style>`, LF, every `img src` exists | pass | pass | pass | pass | pass |
| Python files parse, XML well formed | pass (59 py) | pass (59) | pass (59) | pass (61) | pass (61) |
| Debug code (`print(`, `pdb`, `breakpoint`, `console.log`) | none | none | none | none | none |
| `TODO`, `FIXME`, `XXX`, `HACK` | none | none | none | none | none |
| Test credentials | pass: only 5 made-up test tokens in `tests/` (`styd-test-token-...-fictional-...`) | same | same | same | same |
| Customer names | pass: only `Acme`, `Demo`, `Northstar`-style made-up names and `.example` addresses; the one real address is the support email `contact@speaktoyourdatabase.com` | same | same | same | same |
| S12 fixes present (B1 `wake_keeper`, 409, banner zone, B4 indicator, `test_s12_fixes.py`, `uninstall_hook` exported) | pass | pass | pass | pass | pass |
| "connector owner" in a string the module shows | none (code comments only) | none | none | none | none |
| Gate: fresh install with demo data, log has no ERROR or WARNING from the module (`f_install_c`) | pass | pass | pass | pass | pass |
| Gate: upgrade from the store version, default tests after it (`upgrade_store`) | pass, 0.11.2 to 0.12.0, 83 tests, 0 failed | pass, 83, 0 | pass, 0.11.10 to 0.12.0, 83, 0 | pass, 83, 0 | pass, 83, 0 |
| Gate: upgrade from 0.11.2 (`upgrade_0_11_2`) | pass, 83, 0 | pass, 83, 0 | pass, 83, 0 | pass, 83, 0 | pass, 83, 0 |
| Fast-forward of `origin/<v>` (publishable by a plain push) | yes, 6 ahead, 0 behind | yes, 7 / 0 | yes, 12 / 0 | yes, 9 / 0 | yes, 9 / 0 |
| **Version result** | **pass** | **pass** | **pass** | **pass** | **pass** |

Notes:

- On 16, 17, 19 and 20 the store version is 0.11.2, so `upgrade_store` and `upgrade_0_11_2` start from the same code.
- This was the reduced gate (4 checks per version). The full gate (15 checks, 388 tests) was last run for S12 and is in each `docs/PORT_NOTES_0_12.md`. No module code changed since.
- The work lines carry 8 files outside `styd_odoo_bridge/` that `origin/<v>` does not have: `docs/CAPABILITIES_0_12.md`, `docs/PORT_NOTES_0_12.md`, `docs/TOKEN_READ_MODES_0_12.md`, `docs/discuss_v2_sample/*` and `tools/release_gate/*`. `origin/<v>` holds only `docs/DISCUSS_CONTRACT.md` besides the module. The gate README asks for `tools/release_gate/` on every branch, so this may be intended. Decide before the push (F8).
- The installed 0.11.10 store module logs five "have no access rules" warnings at install (seen in the lab). 0.12 has the access rows and its install log is clean.

### Store page, 46d26f0 (checked as it will be copied to each version)

The copy changes three places per version (`This module: Odoo 18.0`, `(this page is the Odoo 18.0 module)`, the footer `Version: 18.0.0.12.0 · Odoo: 18.0`). I generated the five pages and checked each.

| Check | Result |
|---|---|
| No `<script>`, `<style>`, `<link>`, `<iframe>`, `<form>`, inline event handler, `data:` URI | pass |
| No remote image or asset: every `<img src>` is a relative `images/...` file | pass |
| Every live `<img>` has `alt` text; the planned `styd-member-key.png` is inside an HTML comment | pass |
| Image files exist (9 live) | pass |
| Image sizes | banner 1200x600 (610 KB); the 9 page images are 1280 to 3839 px wide, 28 to 516 KB each, 1.7 MB in all. Three are 3.8k px wide (`answer-evidence`, `answer-in-chatgpt`, `styd-connect`) at under 360 KB each: fine, but wider than a page needs |
| Links | 9 distinct external URLs. 6 answer 200 (site home with `utm_*`, YouTube). **3 answer 404**, two pages: `https://speaktoyourdatabase.com/docs/odoo/bridge-security-modes` (1 use) and `https://speaktoyourdatabase.com/docs/odoo/upgrade-bridge-0-12` (2 uses, two `utm_content` values). The slugs are not in STYD `main` (18a7c1d12), but both pages exist on the STYD branch `claude/bridge-0-12-release-messaging-e833eb` (cae7c6bdd, not merged into main): they 404 on the live site because that branch is not deployed |
| LF endings, no BOM | pass |
| Text equal across versions except the three version spots and the changelog history | pass for the generated pages. The history differs per version and is now generated, see section 3b |
| No competitor named; "connector owner" appears only as the rename note and the 0.10.2 changelog line | pass |
| The page on the work lines today | an older 0.12 page, different per line (changelog differs). It is replaced by the new page at release (F4) |

## 2. Lab: install and upgrade

Per version, from the table above. All 5 lines: fresh install exit 0 with no ERROR or WARNING from the module; upgrade from the store version and from 0.11.2 exit 0, 0 lines from the module, 83 default tests, 0 failed, 0 errors.
Gate logs: scratchpad `gate_<v>.txt` (not kept in the repo).

Extra, on the Odoo 18 acceptance lab (section 3): an upgrade 0.11.10 to 0.12.0 from the command line exits 0 with 0 ERROR or WARNING lines, keeps the pairing approved and online, stores no `token_read_mode` (the mode reads as "As before", `/health` says `"token_read_mode": "sudo"`). A fresh install after uninstall stores only `token_read_mode = reporting_user`.

## 3. Acceptance test: jj's case on Odoo 18

### Lab

- Odoo 18.0 (image built 2026-12-04, id `0f51f84b0419`), PostgreSQL 16, database with `base` and `mail` and demo data.
- 2 HTTP workers and 2 cron workers (`--workers=2 --max-cron-threads=2`).
- Fictional users only: an administrator (`owner@lab.example`), a reporting user, a salesperson. Lab passwords exist only in the removed lab database.
- Module 18.0.0.11.10 from `origin/18.0` (e844858), then 18.0.0.12.0 from cd772a8.
- Local hub, real STYD hub code, `http://127.0.0.1:27140`. The container reaches it through a small TCP forwarder because the module accepts plain http for loopback only.
- Pairing: code shown on the Odoo page, typed on the hub with the administrator's email, so approval was automatic. The pairing was online less than 1 s after the code was claimed.
- Times come from the hub's own event log (millisecond stamps on one clock): the kill, the moment the new hub listens, the module's `hello`.

### Time until the channel is back

"Hub listening" means the new hub process accepts requests. The hub process takes about 3.2 s to restart in this lab, which counts in "after kill" and not in "after listening".

| Case | Module | Rounds | Back after the hub listens (s) | Back after the kill (s) |
|---|---|---|---|---|
| Hub restart | 0.11.10 | 4 | 6.45, 3.52, 5.53, 5.04 (median 5.3) | 9.67, 6.61, 8.74, 8.21 |
| Hub restart | **0.12.0** | 6 | 3.30, 4.43, 5.80, 5.01, 5.69, 5.50 (**median 5.3, max 5.8, 2 of 6 under 5 s**) | 6.56, 7.50, 8.93, 8.22, 8.88, 8.56 |
| Hub restart, experiment only: `BACKOFF_MAX_S` = 2 in a lab copy | 0.12.0 | 5 | 1.35, 0.73, 0.63, 1.12, 0.50 (max 1.35) | 3.67 to 4.57 |
| Odoo started again after the upgrade (hub up) | 0.12.0 | 2 | 2.77 and 2.2, counted from the start command | |
| Leader (cron worker) stopped with SIGINT, 4 s after it took over, no standby yet | 0.12.0 | 3 | 0.36, 0.36, 0.34 after the stop | |

Reading:

- **The handover fix works.** A new leader says hello 0.34 to 0.36 s after the old one stops. S12 measured about 63 to 66 s for the same case on 0.11.10 (`audits/S12_REAL_INSTALL_TEST.md` 1a and 1c; not measured again here).
- **Upgrade and restart:** the pairing needs no new code, no new approval and no new token. The channel was back 2.8 s after Odoo started.
- **Hub restart: the 5 s target is not met.** Both versions wait on the module's retry backoff (1, 2, 4 ... 60 s with jitter, `bridge_channel_protocol.backoff_base`). The hub is down 3.2 s, the failures count up, and the next try can be several seconds after the hub is back. 0.12 did not change this code path, so it is no faster than 0.11.10.
- **No hourly wait was seen**, on 0.11.10 or on 0.12, and this lab was already prefork. There is no hourly hello in the module or the hub code; the long waits are listed in section 3a.

### Other acceptance checks

| Check | Result |
|---|---|
| **409**: Bridge on, no token generated, `GET /styd_bridge/v1/health` with any bearer | `409`, `{"ok": false, "error": "bridge_token_missing", "detail": "Bridge token is not configured in Odoo settings."}` |
| After Generate Token, `/health` | `200`. Keys: `ok`, `module_version` 0.12.0, `token_read_mode` `sudo`, `styd_group_restricted`, `timezone` and more. A wrong token: `401 unauthorized`. The `X-Odoo-Database` header is accepted |
| **Reporting user missing** (mode `reporting_user`, no user): `search-read` and `/security/snapshot` | `400 reporting_user_missing`, "Choose a reporting user in Settings > Speak To Your Database." `/health` still answers 200 |
| Reporting user is a portal user: `search-read` | `400 reporting_user_invalid`, "No usable reporting user: choose an active internal user, not the superuser, in Settings > Speak To Your Database." |
| Reporting user fine: `search-read` | `200`, `access_mode` `owner_rights` |
| **Pairing screen** with a portal user or the superuser (uid 1) as Reporting user, Show pairing code | refused: "The reporting user must be an active internal Odoo user." (the word "connector owner" is gone) |
| **Channel**: a directory read (owner-only) asked as a member who is not the reporting user | `member_not_allowed`, "Only the reporting user may run this read." The same read as the reporting user: 200 |
| **Time zone**, pairing screen "Connected ... since": administrator in Asia/Bangkok | `2026-12-12 01:24 UTC+07` |
| Administrator in Europe/Paris | `2026-12-11 19:24 CET` |
| Administrator with no time zone | `2026-12-11 18:24 UTC` |
| Same pairing in the table below the line, any user | `Paired 2026-12-11 18:29:45 UTC` (always UTC) |
| `/health` `timezone` | `Europe/Paris`, the reporting user's zone |
| **Uninstall** (module state `uninstalled`) | `styd_odoo_bridge.*` parameters 7 to 0, the 10 module tables dropped, menus, scheduled job and group removed. The Discuss chat and its message stay. **The assistant's contact is deleted**, so the old message has no author |
| Reinstall | only `token_read_mode = reporting_user`; Bridge off, no token; a new assistant contact |

## 3a. Hub restart in prefork mode, like Odoo.sh (follow-up)

**The first lab was already prefork.** It ran `--workers=2 --max-cron-threads=2`: two HTTP workers and two cron workers, the channel in a cron worker. It was never threaded mode, so that is not what separated the lab from jj's server. This follow-up went closer to Odoo.sh anyway: a new database, `--workers=2 --max-cron-threads=1` (two HTTP workers, **one** cron worker, so no standby anywhere), module 0.11.10 installed from the store copy and paired, measured, then the **same database** upgraded to 0.12.0 (`-u`, exit 0, no warning) and measured again. Same local hub and method as section 3. Lab removed afterwards, gate lock released.

### Which process holds the channel, and what brings it back

- **The cron worker.** After pairing: `STYD channel: pid=27 is the channel leader`, and pid 27 is `WorkerCron` (HTTP workers are 24 and 25; after the 0.12 start the cron worker is pid 28). All 67 `STYD channel` log lines of the 0.12 run (counted after the first rounds) carry the cron worker's pid. The HTTP workers wrote none.
- **A thread, not a job.** The cron worker had 5 threads: its main thread and the channel's threads (the code starts a runner thread and two poll threads). The keeper cron (every minute, about every 68 s in the log) ran 8 times when I counted; each run lasted 1 to 4 ms, the time to see a runner already alive, and started nothing.
- **What brings it back is the poll thread's own retry timer.** Control run: the keeper cron switched off, then 4 hub restarts on 0.12: back after the hub listens in **2.42, 4.46, 6.83, 3.52 s (median 4.0)**. The same as with the cron on. No request to Odoo, no cron and no user action is needed or involved.

### Times (hub listening to the module's `hello`)

| Case | Module | Rounds | Back after the hub listens (s) | Median / max |
|---|---|---|---|---|
| Hub killed and started again, prefork, 1 cron worker | 0.11.10 | 5 | 3.77, 3.45, 5.07, 4.15, 4.77 | 4.15 / 5.07 (4 of 5 under 5 s) |
| same, after the upgrade of the same database | **0.12.0** | 6 | 5.93, 4.83, 4.65, 4.84, 4.65, 3.13 | 4.74 / 5.93 (5 of 6 under 5 s) |
| same, keeper cron switched off | 0.12.0 | 4 | 2.42, 4.46, 6.83, 3.52 | 3.99 / 6.83 |
| A forwarder in front of the hub answers `502` with an HTML body while the hub is down (like nginx; I did not log the status on the Odoo side) | 0.12.0 | 4 | 4.09, 4.52, 6.26, 2.69 | 4.3 / 6.26 |
| Hub answers `401 not_paired` for the first 12 s after it starts (its store is not ready) | 0.12.0 | 1 | **604.4** | |

- **No hourly wait, on either version, in prefork.** After a plain hub restart the channel is back in 2.4 to 6.8 s. 0.12 is not slower than 0.11.10 (the small difference between the medians is the jitter of a 1 to 60 s backoff).
- **The 5 s target is still a median, not a guarantee** (F2). You decided to keep the backoff: it protects the hub when every server reconnects after a restart. Nothing was changed.
- **One case does wait long:** a hub that answers `not_paired` while its store is not ready. The module pauses 10 minutes (`NOT_PAIRED_RETRY_S = 600`, `bridge_channel.py`, same constant in 0.11.10). Measured 604.4 s. In the hub, `record()` answers `not_paired` when its store errors on a pairing it has not cached, which is exactly the state of a hub that has just started (F11).

### Every long wait in the module, and what it takes to get there

| The hub (or proxy) answers | The module waits | When it can happen after a hub restart |
|---|---|---|
| refused, timeout, `5xx`, HTML `502`, any other status | 1, 2, 4 ... 60 s, jitter (`BACKOFF_MAX_S`) | always; this is the 3 to 6 s above |
| `401 not_paired` | **600 s** | the store is not ready, or a pairing really is revoked on the hub |
| `409 pairing_moved` | at least 300 s, up to 3600 s (hub's `retry_after_s`) | the hub holds another database uuid for this pairing (a copy or a rebuild) |
| `426 module_too_old` or `protocol_unsupported` | **3600 s** | the hub's minimum module version is above the module's (hub default `0.11.0`, set by `STYD_BRIDGE_MIN_MODULE_VERSION`) |
| `429 rate_limited` | the hub's `retry_after_s`, up to 3600 s; 60 s without a JSON body | the hub sends up to 60 s for the per-address limit (1200 a minute) and 60 s for too many sessions, up to 900 s for a block after 30 bad signatures in 15 minutes |

The only wait of about an hour is the `426` one: the wait starts at the refused hello and lasts 3600 s, then one hello. That is the one that looks like jj's "back at the hourly hello, up to 50 minutes after the restart". It needs the production hub to have answered `426` (or a `429` with a large `retry_after_s`) at that restart. **I could not reproduce it, and I have no evidence that is what happened to jj.** It is a lead, not a finding.

### How to find out what happened to jj (no change to Odoo needed)

1. In the hub log, search `refused` events for jj's pairing id around the restart. The `code` says which row of the table above: `module_too_old`, `not_paired`, `pairing_moved`, `rate_limited`. If there are none, the refusal was a proxy or network error and the wait was the 1 to 60 s backoff, so something else held the channel.
2. In the hub log, the `hello` events of that pairing: one 3 to 6 s after the restart means the module reconnected at once.
3. In jj's Odoo.sh log, the lines `STYD channel: poll failed (...)` (network errors) and `could not write the pairing status` show when the module was trying. A `4xx` answer writes no log line; it only changes `status_code` on the pairing, and the next good poll overwrites it, so the pairing page cannot be read back afterwards.
4. Ask jj's admin for the time of the restart and the time the channel came back.

### Smallest fix to propose (not applied)

For `not_paired`: wait 15, 30, 60, 120, 240, 480 s and then 600 s on the next refusals, instead of 600 s at once; reset on the first good answer. In the lab case the channel would be back about 20 s after the hub listens instead of 604 s. A pairing that is really revoked gets 7 refused hellos in the first 16 minutes, then one every 10 minutes, as today. About 6 lines in `PairingStream._handle_answer` (`not_paired` branch) and one counter reset in the good-batch branch, on each of the five lines, plus one test. A second optional line: `TOO_OLD_RETRY_S` from 3600 to 600, so a one-off `426` costs 10 minutes and not an hour. This would not have changed the 2.4 to 6.8 s of a normal restart, and it does not explain jj's 50 minutes unless the hub did answer `not_paired` or `426` then. Say if you want it.

## 3b. Store pages: changelog per version, and the two missing pages (follow-up)

### The two branches are not the same

You wrote that both store-page branches are at `46d26f0`. Only `claude/bridge-0-12-store-rewrite-bf310c` is. `claude/bridge-0-12-store-page-e833eb` is at `ab12a1c`, an older page ("18 reference, copied per version at release"), and its worktree holds **uncommitted edits that are not mine** (the Odoo 15 sentence in the FAQ `Which Odoo versions and editions are supported?` and three lines in `docs/STORE_PAGE_0_12.md`). I did not touch either worktree: this session is not allowed to write into another worktree (the editing tool refused). So the page files on the two branches are unchanged.

### What was wrong

The changelog history (everything older than 0.12.0) was one text for all five versions. The stores show this today:

| Version | Entries on the live store page (`origin/<v>.0`) |
|---|---|
| 16.0 | 0.11.2, 0.11.1, 0.11.0, 0.10.2 |
| 17.0 | 0.11.2, 0.11.1, 0.11.0, 0.10.2 |
| **18.0** | **0.11.10**, 0.11.2, 0.11.1, 0.11.0, 0.10.2 |
| 19.0 | 0.11.2, 0.11.1, 0.11.0, 0.10.2 |
| 20.0 | 0.11.2, 0.11.1, 0.11.0, 0.10.2 |

So 0.11.10 belongs on 18.0 only. The wording of older entries also differs per version, and the new page had the 18.0 wording everywhere:

| Entry | 16.0 | 17.0 | 18.0 and 19.0 | 20.0 |
|---|---|---|---|---|
| 0.11.1, upgrade fix | "an upgrade can no longer fail because of fields that other installed apps make required" | same as 16 | "upgrading from 0.10 failed when Accounting is installed ..." | "... when Accounting or Website is installed ..." |
| 0.11.0, access log line | has "Access log: new on Odoo 16 ..." | not there | not there | not there |

### The fix: one script, so the copy is mechanical

`tools/store_page_for_version.py` (in this branch, uncommitted) builds the page of one version from the 18.0 reference page. It does three things: replaces every `18.0` by `<v>.0`; keeps the new 0.12.0 entry; replaces all older entries with the entries of the page live on `origin/<v>.0`, word for word. It only reads git. It then checks: the first entry is 0.12.0, 0.11.10 is listed on 18.0 only, the history equals the live page's, no `18.0` is left on 16/17/19/20, the footer says `<v>.0.0.12.0`, no script/style/link/iframe/form.

```powershell
python tools/store_page_for_version.py 16 --out index_16.html
python tools/store_page_for_version.py 16 --check
```

By default it reads the reference from `claude/bridge-0-12-store-rewrite-bf310c`. For the other branch add `--reference-ref claude/bridge-0-12-store-page-e833eb`.

Result, run against both branches (committed state), all ten runs PASS:

| Version | Changelog entries in the generated page |
|---|---|
| 16.0, 17.0, 19.0, 20.0 | 0.12.0, 0.11.2, 0.11.1, 0.11.0, 0.10.2 |
| 18.0 | 0.12.0, 0.11.10, 0.11.2, 0.11.1, 0.11.0, 0.10.2 (the 18.0 page equals the reference byte for byte) |

For 16.0 the generated page differs from the reference in 13 diff lines (old and new counted): the three version spots, the 0.11.1 and 0.11.0 wording, and the removed 0.11.10 block.

**What is left for you:** the two branches still hold the old text. Either run the script when you copy the page into each work line (step B2 below), or tell me to commit its output onto the store branches from a session that is allowed to write there.

### The two missing pages (404 today)

Both are on `https://speaktoyourdatabase.com`. None of the three links answers 200 on the live site. I found both pages afterwards in the STYD worktree of `claude/bridge-0-12-release-messaging-e833eb` (commit cae7c6bdd, not merged into main): `apps/web/src/app/docs/odoo/bridge-security-modes` and `.../upgrade-bridge-0-12`, listed in `docsConfig.ts`, with a French version under `app/fr/docs/odoo/`. I did not read their text. The "must say" column below is what the store page promises; compare it with those pages.

| Page | Linked from the store page | Link text | What it must say (taken from the 0.12 module and the store page promises) |
|---|---|---|---|
| `/docs/odoo/bridge-security-modes` | "Upgrade notes" paragraph in the IT administrator section (1 use, `utm_content=security-modes`) | "security modes" | The three **Token path reads** modes: *As before* (kept on upgrade; reads with full rights), *Reporting user* (new installs; reads with that user's own Odoo rights; refused until a user is chosen), *Per member* (signed requests, a member key shown once). How to choose a Reporting user and what it must be (active, internal user). How to switch mode and switch back. Error codes: `409 bridge_token_missing`, `400 reporting_user_missing`, `400 reporting_user_invalid`, `403 reporting_user_not_in_group`, `403 access_denied`, `504 read_timeout` (19 s). Source: `docs/TOKEN_READ_MODES_0_12.md` on the work lines |
| `/docs/odoo/upgrade-bridge-0-12` | the "Odoo AI reporting" paragraph (`utm_content=upgrade`) and the IT section (`utm_content=upgrade-it`), 2 uses | "upgrade guide for 0.12", "upgrade to 0.12" | Upgrade from 0.11.x: copy the module over the old one, `-u styd_odoo_bridge`, restart. What is kept (pairing, token, "As before" mode). What changes (the "Reporting user" name, the 19 s read limit, internal users only in the directory, the pairing time zone, a leader handover in seconds). The pairing needs no new code. The same text as section 9 of `docs/INSTALL_SELF_HOSTED.md` |

If that branch cannot be deployed before the store release, point the three links to `https://speaktoyourdatabase.com/` with the same `utm_*`, or remove the sentence "Step-by-step guides: ..."; the page text around them stands without the links.

## 4. Findings

| Id | Severity | Finding |
|---|---|---|
| F1 | Medium, blocks the store page | The store page links to `/docs/odoo/bridge-security-modes` (once) and `/docs/odoo/upgrade-bridge-0-12` (twice). Both pages return 404 on the live site. They are written on the STYD branch `claude/bridge-0-12-release-messaging-e833eb` (cae7c6bdd, not in main). Deploy that branch before the store release. Section 3b |
| F2 | Medium, **kept by decision** | After a hub restart the channel is back after a median 5.3 s (3.3 to 5.8 s) from the moment the hub listens, the same as 0.11.10. Prefork with one cron worker: median 4.2 s on 0.11.10, 4.7 s on 0.12 (2.4 to 6.8 s over all runs). Setting `BACKOFF_MAX_S` from 60 to 2 gave 0.5 to 1.4 s in the lab, at the cost of every module retrying a down hub every 1 to 2 s. You chose to keep the backoff: it protects the hub when every server reconnects. Not applied. The document (section 11) and `test_channel_protocol` keep 60 |
| F3 | Low, tool ready | The changelog history was one text for all versions, with a 0.11.10 entry that only 18.0 has. `tools/store_page_for_version.py` (this branch) builds each version's page from the 18.0 page and takes the history from the page live on `origin/<v>.0`. The two store branches are not changed yet (F12). Section 3b |
| F4 | Info | The work lines still carry an older store page, with different changelogs per line. The new page and its 4 new images (`discuss-v2-answer.png`, `discuss-v2-csv.png`, `member-key-once.png`, `token-read-modes.png`; `connection-setup.png` is replaced) are only on `bf310c`. Copy them at release, then run the full gate again |
| F5 | Low | On a hub outage the log gets an `ERROR odoo.sql_db: bad query ... could not serialize access due to concurrent update` plus the module's own "could not write the pairing status" warning, about once per outage (6 times in 6 restarts). Two poll threads write the pairing status at once. Harmless (the status write is best effort), but it is an ERROR line in a customer's log. The code (`ChannelRunner._set_status`) is the same as in 0.11.10. A lock around the write would remove it. Not applied |
| F6 | Low, docs | `docs/TOKEN_READ_MODES_0_12.md` section 6 (on all five work lines) says uninstall "deletes nothing in Discuss". Measured: chats and messages stay, but the assistant's contact is deleted, so its old messages have no author. Suggested sentence: "Uninstall removes no chat or message from Discuss. The assistant's contact goes with the module, so its old messages show no author." The new install guide already says so. The store page sentence "The assistant's past chats stay in Discuss as history" is correct |
| F7 | Low, docs | `docs/INSTALL_ODOO_SH.md` and `docs/POST_INSTALL_CHECKLIST.md` on `main` still describe 0.10 ("Connector Owner", `<series>.0.10.0`). Not part of this task |
| F8 | Info | 8 files outside the module are added to every release branch (see section 1). Confirm that is wanted |
| F9 | Info | `main` still holds the old per-version mirror folders (`15.0/` to `20.0/`) at 0.10.x. Update the mirror after the publish |
| F10 | Info | CSV files of Discuss answers were not exercised in this lab (no model, no Discuss question). The uninstall hook deletes only system parameters, so attachments stay by construction, and the guide says so |
| F11 | Medium | A hub that has just started can answer `401 not_paired` for a pairing it has not loaded (its store errors; `record()` in the hub returns null). The module then stops for 600 s, on 0.11.10 and on 0.12. Measured 604.4 s with a hub whose store was not ready for 12 s. The proposal in section 3a (15 s ladder up to 600 s) is not applied |
| F12 | Medium | The two store branches differ. `bridge-0-12-store-rewrite-bf310c` is at `46d26f0` (the new page). `bridge-0-12-store-page-e833eb` is at `ab12a1c`, an older page, and its worktree has uncommitted edits that are not mine (Odoo 15 sentence in the FAQ, three lines in `STORE_PAGE_0_12.md`). I did not write into either worktree (not allowed from this session). Decide which branch is the page of record before the copy |

## 5. Fixes made

| Where | Change |
|---|---|
| `docs/INSTALL_SELF_HOSTED.md` (this branch, uncommitted) | Rewritten for 0.12: requirements, install, Reporting user, pairing with the approval step, the time zone on the pairing page, the bridge token and its read modes, `409`, upgrade from 0.11.x, unpair before copying a database, uninstall (L4 note). Every step was run on the Odoo 18 lab or read from the code |
| `docs/RELEASE_CHECK_0_12.md` (this branch, uncommitted) | This file |
| Work lines 16 to 20 | **No change.** Nothing failed that a safe small change fixes: F1 needs pages that do not exist, F2 is a contract change, F5 needs a gate run on five versions |

## 6. Owner's remaining steps

### A. Live VPS test (not done here)

Use a copy of a VPS database first, or a throwaway one. Take a database backup before anything else.

1. Put the STYD hub that you want in production live first. The module and the hub are tested together only on the local hub (S12 listed two STYD-side fixes, B2 `reporting_user_missing` and B3 a mode switch from per member to reporting user; I did not check whether they are in production).
2. On the VPS, with 0.11.10 installed and paired, copy in the 18.0 work line (`cd772a8`, folder `styd_odoo_bridge`), set permissions, then run the `-u styd_odoo_bridge` command from the guide (step 9) and restart Odoo.
3. Measure with a stopwatch in STYD (connection shows online): channel back after the Odoo restart. Lab: 2.8 s.
4. Recycle the cron worker that leads. Find it in the Odoo log (`STYD channel: pid=... is the channel leader`), send it `kill -INT <pid>`. A new leader should show within about 1 s (lab: 0.35 s). Needs two cron workers.
5. Restart or redeploy the hub. Expect 2 to 7 s after it is back (F2, backoff kept). Note the time of the restart and read the hub log for `refused` and `hello` events of the pairing (section 3a, "How to find out what happened to jj"). A refusal with `not_paired` or `module_too_old` means a wait of 10 minutes or an hour.
6. Check the pairing page: the zone after the time (set your user time zone first), and **Reporting user** everywhere.
7. Check Settings: the Bridge Token toggle shows on when a token exists (B4), choose a Reporting user, switch the read mode and switch back.
8. Check the `409`: on a copy with the Bridge on and no token, `curl` the health route (the guide gives the command).
9. Run the uninstall test on a copy only: unpair first, uninstall, look at Discuss, reinstall.

### B. Merge into 16.0 to 20.0 (not done here, nothing pushed)

The store reads `origin/16.0` to `origin/20.0`; a push publishes. Order as in `docs/B2_RELEASE_0_11_0.md` section 7 on `claude/bridge-0-11-0-release-28786b`: hub live in production first, then one version at a time.

1. Settle F1, F3, F8, F11 and F12 (F2 is decided: backoff kept).
2. Copy the 9 images of `46d26f0` (`styd_odoo_bridge/static/description/images/`) into each work line. Build each page with `python tools/store_page_for_version.py <v> --out styd_odoo_bridge/static/description/index.html` from this branch (it changes the version spots and takes the older changelog entries from the live page, so 0.11.10 stays on 18.0 only), and run it with `--check`. Commit on each work line.
3. Run the full gate from each work line: `python tools/release_gate/release_gate.py <v>`. All 15 checks must pass.
4. Check the fast-forward again (today: all five are fast-forwards of `origin/<v>`):

```powershell
git fetch origin
```

```powershell
foreach ($v in 16,17,18,19,20) { git merge-base --is-ancestor "origin/$v.0" "claude/bridge-0-12-store-rewrite-$v-0"; if ($LASTEXITCODE) { "NOT a fast-forward: $v.0" } else { "$v.0 ok" } }
```

5. Push one version at a time, after the owner's yes (example for 18.0, from the line that carries the page commit):

```powershell
git push origin refs/heads/claude/bridge-0-12-store-rewrite-18-0:refs/heads/18.0
```

6. Check that `origin/<v>` equals the line, and that the store shows 0.12.0 for each version.
7. On `main`: merge this branch (the install guide and this report), refresh the `15.0/` to `20.0/` mirror, and update `docs/INSTALL_ODOO_SH.md` and `docs/POST_INSTALL_CHECKLIST.md` (F7).
8. Odoo 15.0 stays on 0.11.x: do not touch `15.0`.
