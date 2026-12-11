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
| Record links | `/web#model=…&id=…&view_type=form` opens the form from Discuss; there is no `/odoo/` route | `/odoo/…` too | The module builds `/web#…` links on every version (DISCUSS_STYLE_PROBE.md §4, E05). Nothing in this port writes an `/odoo/` URL. |
| Sanitizer | stores the v2 HTML as built | the same | DISCUSS_STYLE_PROBE.md §3: the stored body is the same on 16 to 20; `test_discuss_v2` asserts `stored == built` here too. |

**Read-only transactions.** The four business routes read in the channel's own `readonly_cursor`: a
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
