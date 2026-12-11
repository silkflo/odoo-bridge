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
