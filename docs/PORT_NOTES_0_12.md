# Bridge 0.12 on 19.0: port notes (S8)

What was ported: everything the 18.0 reference line (`claude/bridge-0-12-port-18-0-fb740f`, 62df22b) added
since 37f4cf1:

- S1, token path read modes `sudo` / `reporting_user` / `per_member` (43889e7),
- S3, channel leader handover and the token contract fixes (64aaad0),
- S6, `discuss.v2` answers (62df22b): renderer, record links checked as the asker, CSV attachments, "Open in
  STYD" only in the asker's own chat with the assistant (thread id `^[A-Za-z0-9_-]{8,64}$`, URL-encoded).

The behaviour is the 18.0 one: same contract (docs/TOKEN_READ_MODES_0_12.md, docs/DISCUSS_CONTRACT.md §12),
same refusal codes, same `/health` keys (`token_read_mode`, `styd_group_restricted`, the two `token_*_v1`
features on the HTTP route only), same hello features (`["discuss.v1", "discuss.v2"]`), same Discuss HTML for
the same description. The tests are 18.0's, unchanged.

## Code that differs from 18.0, and why

These files are byte for byte 18.0's: `bridge_discuss_v2.py`, `bridge_token_signature.py`,
`bridge_member_key.py`, `bridge_channel.py`, `bridge_channel_executor.py`, `bridge_channel_protocol.py`,
`bridge_discuss_text.py`, `res_config_settings.py`, `tests/fake_hub.py` and the three new test files
(`test_token_read_modes.py`, `test_channel_handover.py`, `test_discuss_v2.py`). The other touched files
differ from 18.0 only where 19.0 already differed before the port.

| Area | Odoo 19 | What the port does |
|---|---|---|
| `read_group` | 19.0 answers a read that uses 0.12's additions (a date bucket, `__count` in the order, an offset, min / max of a date) the way `formatted_read_group` does (`_orm_uses_0_12`), else with the public `read_group`. | Kept. 18.0's token modes only add arguments (`owner_rights`, `token_path`) to the entry points; `_orm_list_models` sits next to 19.0's `_orm_run_read_group` (a textual merge conflict, no logic change). A non-sudo read goes through `_orm_base` (`with_user(reporting user)`, or the member's env) and then the same 19.0 routing as a sudo read, so the answer has the same shape in every mode. |
| User groups | `res.users.groups_id` became `group_ids` (explicit) and `all_group_ids` (implied too). | No change: 18.0's new code reads groups only through `bridge_channel_executor.user_groups()`, which picks `all_group_ids` on 19; the tests use `channel_common.GROUPS`. |
| Access checks | `check_access` / `has_access` / `_filtered_access`, as 18. | No change: the record-link check uses `model_check_access` and `_filtered_access`. |
| Access rows | `ir.model.access`, as 18. | The same row as 18.0 for `styd.odoo.bridge.member.key` (grants nothing). |
| Settings action | 19.0's `action_styd_bridge_settings` has no `target: inline` (19 base). | No change: the member key shown once still travels in that action's context. Checked in a browser on 19: saving `per_member` without the group restriction is refused; with it, the key shows once with its copy button, and a reload shows "A key is set" and **Regenerate**. Cosmetic only: the page reopened after the save adds a "Settings" breadcrumb (no `target: inline`). |
| Setup wizard | 19.0's wizard never filled its display fields in `default_get` (15 to 18 did). | No change: the 18.0 diff only renames the label to "Reporting user". |
| Discuss | `discuss.channel`, `channel_type == "chat"`; the sanitizer keeps the module's markup unchanged (docs/DISCUSS_STYLE_PROBE.md, probe branch). | No change. The tests assert stored body == built HTML on 19 as on 18. |

## Not equal to 18.0

Nothing in behaviour. Documentation only: the status lines of docs/TOKEN_READ_MODES_0_12.md,
docs/DISCUSS_CONTRACT.md §12 and docs/CAPABILITIES_0_12.md name 19.0; docs/discuss_v2_sample has 18.0's
and 16.0's screenshots, none of 19.0.

## Release gate on the newest image (S10, 2026-12-11)

`python tools/release_gate/release_gate.py 19 --image odoo:19.0@sha256:bbd1adfd309c51fe0f37bb5393cd7af7daf4b0618abffefea7809659a33d73a0` (build 19.0.20261203, image of 2026-12-03, the newest
`odoo:19.0` on 2026-12-11): **GATE PASSED, 14 checks, 0 failed**. Every test run (a to d) 390 tests, 0 failed, 0
errors; (e) 76 default tests; (f) no ERROR / WARNING line from this module. Upgrades to `19.0.0.12.0`, each
followed by the default tests (76 run, 0 failed): store (origin/19.0, 19.0.0.11.2), 0.11.2, `origin/release/0.11.1-19.0` (19.0.0.11.1).
Nothing broke on this image: no code change.
