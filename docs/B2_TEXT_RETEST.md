# Bridge 0.11.0: re-test of the `-text` branches

Date: 2026-12-02. **All six versions pass.** Nothing committed, nothing pushed, nothing published; the store branches
`15.0` to `20.0` were not touched.

## How

Local Docker only, one version after the other, as in `B2_RELEASE_0_11_0.md` §5: a `postgres:16-alpine` container
(`txr-pg`) and one throwaway Odoo per step (`txr-odoo`, in its network namespace). The tree is `git archive <commit>`,
mounted read-only. After each version both containers, the databases (with their volume) and the extracted tree were
removed. The Docker images were already local and were kept.

- Bare install: `odoo -d bare -i styd_odoo_bridge --stop-after-init`, then `-u styd_odoo_bridge` once.
- Views: in `odoo shell` on that database, every `ir.ui.view` of the module loaded through Odoo (`get_view`,
  `fields_view_get` on 15), and the one of `views/bridge_setup_views.xml` resolved by its id; `description_html` (built
  from `static/description/index.html`) rendered with the `<v>.0.0.11.0` footer; neither file mentions Cloudflare.
- Tests: `--test-tags /styd_odoo_bridge`, on a new database with the module only, and on another with the apps
  (styd_odoo_bridge, project, account, hr_holidays, hr_attendance, hr_timesheet).

## Results

Times are wall clock per step, container start included.

| Version | Commit | Image | Bare install | Upgrade | Views | Tests, module only | Tests, with apps |
|---|---|---|---|---|---|---|---|
| 15.0 | `9e21f8c` | `odoo:15.0` | OK, 30 s | OK, 5 s | 6/6 | 232/232 passed, 0 failed, 16 skips, 115 s | 232/232 passed, 0 failed, 2 skips, 174 s |
| 16.0 | `7f5b1ea` | `odoo:16.0-20250909` | OK, 29 s | OK, 5 s | 6/6 | 232/232 passed, 0 failed, 15 skips, 126 s | 232/232 passed, 0 failed, 1 skip, 163 s |
| 17.0 | `9940dfc` | `odoo:17.0-20260908` | OK, 29 s | OK, 5 s | 6/6 | 232/232 passed, 0 failed, 15 skips, 128 s | 232/232 passed, 0 failed, 1 skip, 199 s |
| 18.0 | `5c3bc52` | `odoo:18.0-20261015` | OK, 30 s | OK, 5 s | 6/6 | 232/232 passed, 0 failed, 15 skips, 128 s | 232/232 passed, 0 failed, 1 skip, 195 s |
| 19.0 | `2ed608b` | `odoo:19.0-20260528` | OK, 28 s | OK, 5 s | 7/7 | 234/234 passed, 0 failed, 14 skips, 135 s | 234/234 passed, 0 failed, 0 skips, 184 s |
| 20.0 | `0fdf1bc` | `odoo:20.0-20261015` | OK, 25 s | OK, 4 s | 7/7 | 236/236 passed, 0 failed, 15 skips, 130 s | 236/236 passed, 0 failed, 1 skip, 208 s |

"Passed" is Odoo's `0 failed, 0 error(s) of N tests`; N includes the skipped ones. Counts and skip counts equal the
"after" rows of `B2_RELEASE_0_11_0.md` §5.

## Failures

None. No `ERROR` or `CRITICAL` line and no line starting with `Traceback` in any install, upgrade, view or test log.

## Warnings seen (not failures)

- 15 to 19: `The models ['styd.odoo.bridge.pairing', 'styd.odoo.bridge.channel.seen', 'styd.discuss.question',
  'styd.discuss.welcome', 'styd.discuss.inbox'] have no access rules in module styd_odoo_bridge, consider adding some`,
  at install, upgrade and in the test runs (on 16 to 19 it is repeated under `sms`, and some runs with apps repeat it
  under `hr`). Not seen on 20.
- 19: `missing --http-interface/http_interface` (this test command), and in the test runs
  `models/bridge_orm.py:1011: DeprecationWarning: Since 19.0, read_group is deprecated` (also from
  `tests/test_read_group_shape.py:95`).
- 20: `odoo.addons.mail.controllers.attachment: markdown2 is not installed, markdown will not be rendered` (install,
  upgrade, view check).
- Test runs: the module's own `STYD channel: ...` lines (refused messages and the like), from tests that provoke them.

## Fast-forward checks

`git merge-base --is-ancestor origin/<v> claude/b2-release-<v>-text`, with `origin/<v>` equal to `git ls-remote origin`.

| Version | `origin/<v>` | `-text` commit | Ancestor | Ahead / behind |
|---|---|---|---|---|
| 15.0 | `6b5b4c8` | `9e21f8c` | yes | 6 / 0 |
| 16.0 | `8f60ca3` | `7f5b1ea` | yes | 6 / 0 |
| 17.0 | `1f63c4b` | `9940dfc` | yes | 11 / 0 |
| 18.0 | `6b7fe9e` | `5c3bc52` | yes | 6 / 0 |
| 19.0 | `be8e103` | `2ed608b` | yes | 6 / 0 |
| 20.0 | `f07a617` | `0fdf1bc` | yes | 6 / 0 |

The local branches `15.0` to `20.0` (listing and release checkouts) are also ancestors of their `-text` branch.

## Release note §7: updated

§7 of `B2_RELEASE_0_11_0.md` now names the `-text` branches in its publish commands, replaces the obsolete "commit each
staged tree" step and holds the fast-forward table: commit `c4345a8` on `claude/bridge-0-11-0-release-28786b`. The user
applied it from `docs/B2_RELEASE_0_11_0_section7.patch`, because a worktree guard refused writes from this session into
that worktree; for the same reason this report is here.
