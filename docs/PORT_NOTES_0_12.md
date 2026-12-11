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
