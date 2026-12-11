# Bridge 0.12 on 16.0: port notes

What the 0.12 work of the 18.0 reference line (`claude/bridge-0-12-port-18-0-fb740f`, 37f4cf1..62df22b)
needed on Odoo 16. The behaviour is the 18.0 behaviour: the same contract, refusal codes, `/health` keys,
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

## Where Odoo 16 differs, and what the code does

| Odoo API / branch code | Odoo 16 | Odoo 18 | In the module |
|---|---|---|---|
| HTTP routes and the access log | 16.0's `controllers/bridge_api.py` wrote **no** access-log row (the model existed; only the channel and pairing wrote rows) | one row per call | **New code on 16:** `bridge_api.py` is now the 18.0 file: `_audit_log` (its own committed cursor, as superuser, never the raw token) on every route (health, snapshot, directory, search, capabilities, the four business routes), with `member_uid` for token reads. Rows, codes and details are the 18.0 ones. |
| Discuss model | `mail.channel` | `discuss.channel` | The v2 code uses `channel._name` (the CSV attachment's `res_model` is `mail.channel` here); `test_discuss_v2.py` names `mail.channel`, as 16.0's `test_discuss.py` already did. The hello's `features` and the HTML are the same. |
| Settings form | `div.o_setting_box` with `attrs="{'invisible': [...]}"`; no `<setting>`, no `invisible="expr"` | `<setting>`, `invisible="expr"` | The three new settings (Reporting user's warnings, Token path reads, Member signing key) are written in 16's layout with `attrs`; same fields, labels, help texts, element ids and conditions. |
| Access check on a model | `check_access_rights` + `check_access_rule` | `check_access` / `has_access` | `bridge_orm.model_check_access` / `model_has_access` (already on 16.0). |
| Records a user may read | `_filter_access_rules("read")` | `_filtered_access("read")` | `_v2_readable` falls back to `_filter_access_rules` (in the 18.0 code). |
| read_group order and grouped min / max | refuses `__count` in the order; leaves out an aggregate of a grouped field | both work | Unchanged 0.12.0 rules of this branch (`order_invalid` for `__count`, `field_not_allowed` for min / max of a grouped date). They apply in every token read mode, as they do in `sudo` mode. |
| Record links | `/web#model=…&id=…&view_type=form` opens the form from Discuss; there is no `/odoo/` route | `/odoo/…` too | The module builds `/web#…` links on every version (DISCUSS_STYLE_PROBE.md §4, E05). Nothing in this port writes an `/odoo/` URL. |
| Buttons | Odoo 16's theme draws `.btn` in capitals | mixed case | Same HTML; "Open in STYD" shows as "OPEN IN STYD" (rendering only, DISCUSS_STYLE_PROBE.md E11). |
| Sanitizer | stores the v2 HTML as built | the same | DISCUSS_STYLE_PROBE.md §3 and `docs/discuss_v2_sample/16.png`; `test_discuss_v2` asserts `stored == built` here too. |
| Process exit hook | `threading._register_atexit` exists from Python 3.9 | the same | The handover's exit hook falls back to `atexit` on an older Python (18.0 code, unchanged). |

**Read-only transactions.** The four business routes read in the channel's own `readonly_cursor`: a
fresh cursor with `SET TRANSACTION READ ONLY` and a local `statement_timeout`, always rolled back. It is
plain PostgreSQL and the same code on 16 to 20 (the channel already used it on 16.0). The module uses no
Odoo 18 read-only route flag (`@route(readonly=…)`) and no replica cursor, so nothing needed an older
mechanism on 16.

**Channel member checks.** `bridge_channel_executor.check_member` (an existing, active, internal user,
not the superuser, in the STYD group when "Only members of the STYD group" is on) and `member_context`
were already on 16.0, identical to 18.0. The token path's `per_member` mode calls the same function. No
code was added.

## Not equal to 18.0

- The 0.12.0 capability differences of this branch stay as they were: `read_group_order_v1` is not served
  (no `__count` order) and min / max of a grouped date is refused
  ([CAPABILITIES_0_12.md, On 16.0](CAPABILITIES_0_12.md#on-160)). They hold in every token read mode.
- Every HTTP route now writes an access-log row (it wrote none on 16.0 before). This makes 16 equal to 17
  to 20, but it is new on this branch: a busy token path fills the log as it does on the other versions.

## Release gate on the newest image (S10, 2026-12-11)

`python tools/release_gate/release_gate.py 16 --image odoo:16.0@sha256:0f36a5002a200bb1649771c2cb9403ca5392d7ac4bb23f9ad500b339df3f5a3a` (build 16.0.20250909, image of 2025-09-09, the newest
`odoo:16.0` on 2026-12-11): **GATE PASSED, 14 checks, 0 failed**. Every test run (a to d) 388 tests, 0 failed, 0
errors; (e) 76 default tests; (f) no ERROR / WARNING line from this module. Upgrades to `16.0.0.12.0`, each
followed by the default tests (76 run, 0 failed): store (origin/16.0, 16.0.0.11.2), 0.11.2, `origin/release/0.11.1-16.0` (16.0.0.11.1).
Nothing broke on this image: no code change.
