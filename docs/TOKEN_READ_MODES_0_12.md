# Bridge 0.12: token path read modes (contract)

Status: contract for 0.12.0, built first on 18.0 (`18.0.0.12.0`). This branch (`17.0.0.12.0`) serves it
with the same behaviour: same routes, codes, `/health` keys and access-log rows. What the port changed in
the code is in [PORT_NOTES_0_12.md](PORT_NOTES_0_12.md).
STYD builds against the names below: none of them may be renamed.

The **token path** is the HTTP API under `/styd_bridge/v1/`, let in by the bearer token. Until 0.12 it read
every business model with sudo, scoped to the connector owner's companies. 0.12 adds two read modes that run
every business read with Odoo's own access rights and record rules. Nothing on the outbound channel changes
(its reads already run as the asking member). The module stays read-only: there is no write path anywhere.

## 1. The setting

| | |
|---|---|
| System parameter | `styd_odoo_bridge.token_read_mode` |
| Settings | Speak To Your Database > **Token path reads** |
| Values | `sudo` (default), `reporting_user`, `per_member` |
| Absent | `sudo`: an upgrade changes nothing, and a new install starts with `sudo` too |
| Any other value (set by hand) | read as `reporting_user` (never wider than what was chosen) |

The connector owner (`styd_odoo_bridge.connector_owner_user_id`) is labelled **Reporting user** in Settings
and in the Connection Setup wizard. It is the same field and the same key.

| Mode | Settings label | Business reads run as |
|---|---|---|
| `sudo` | As before: the reporting user's companies, without Odoo's rights | sudo, company-scoped (unchanged; 0.12's `sale.report`, `purchase.report`, `product.supplierinfo` as the reporting user, as before) |
| `reporting_user` | With the reporting user's own Odoo rights | the reporting user, no sudo, every allowlisted model |
| `per_member` | With each person's own Odoo rights (signed requests) | the signed member, no sudo; the reporting user when the request names no member |

Business reads are the four ORM routes: `POST /search-read` (the read and its `count`), `POST /read-group`
(groups and `groups_total`), `GET /models` (`allowed`), `GET /models/<model>/fields`.

## 2. reporting_user

Every business read runs `with_user(reporting user)`, never sudo, for every allowlisted model (0.12's
`ORM_OWN_RIGHTS_MODELS` mechanism extended to all models, `bridge_orm._orm_base` with `owner_rights`).

- Odoo's access rights apply: a model the user may not read answers **403 `access_denied`**.
- Odoo's record rules apply, the database's own rules included: smaller results and totals are intended.
- `fields_get` runs as the user: a field restricted by `groups=` that the user lacks is unknown, so naming
  it answers **400 `field_not_allowed`** (left out of a read that names no field).
- The company scope is the reporting user's companies; `company_ids` outside them answers
  **400 `company_invalid`**.
- `/models` answers `allowed` from the reporting user's own access rights.
- Response `access_mode`: **`owner_rights`** on every route.

## 3. per_member

A request may carry four headers:

| Header | Value |
|---|---|
| `X-STYD-Member-Uid` | the asking person's Odoo user id: decimal, no sign, no leading zero (`^[1-9][0-9]{0,9}$`) |
| `X-STYD-Timestamp` | unix seconds, decimal |
| `X-STYD-Nonce` | random, 16 to 64 characters of `A-Z a-z 0-9 _ -` (the channel's nonce shape) |
| `X-STYD-Signature` | hex HMAC-SHA256 (64 characters, any case) |

Signed string (UTF-8):

```
v1|<timestamp>|<nonce>|<METHOD>|<path>|<member_uid>|<sha256 hex of the raw body>
```

- `<timestamp>`, `<nonce>`, `<member_uid>`: exactly the header values.
- `<METHOD>`: upper case (`GET`, `POST`).
- `<path>`: the request path without host or query string, e.g. `/styd_bridge/v1/search-read`,
  `/styd_bridge/v1/models/sale.order/fields`.
- the body hash: lowercase hex SHA-256 of the raw body bytes as sent (`e3b0c442...b855` for a GET with no body).
- **The HMAC key** is the member signing key decoded from base64url: the 32 bytes that the 43-character text
  `secrets.token_urlsafe(32)` stands for (the channel's rule for its pairing secret,
  `bridge_channel_protocol.secret_key`), and only that. A signature keyed with the UTF-8 bytes of the text
  itself is refused (401 `signature_invalid`, `signature=bad_signature` in the access log).
- Fixed vector (a made-up key, the one STYD pins): key `q9Xh3Lr0bTnW7cZ2vYk5mP8sD1fG4jA6eR0uI3oK7wE`, timestamp
  `1765360800`, nonce `n0nce-ABCDEFGHIJ_1234`, uid `7`, `GET /styd_bridge/v1/models` (no body) →
  `ccafdba0b7fd58ab9987a987487eb509e73ffb7727f6d5dd641426cbddf4649b`.

Checks, in order (module code: `models/bridge_token_signature.py`, `controllers/bridge_api.py`):

1. **No `X-STYD-Member-Uid` (absent or empty):** the read runs as the reporting user (section 2).
2. The four headers are present and well formed, a member signing key exists, the signature matches, and the
   timestamp is within **120 s** of the server's clock, either way (the channel's window). Then the nonce is
   stored (the channel's seen-id table, `styd.odoo.bridge.channel.seen`, key `tok:<nonce>`, kept 300 s);
   a nonce already stored is a replay. The nonce is stored only once the signature has passed, so forged
   requests cannot fill the table. Any failure: **401 `signature_invalid`**.
3. "Only members of the STYD group" must be on (Settings refuses to save `per_member` without it; if the
   parameter was changed by hand, member reads are refused): else **403 `member_not_allowed`**.
4. The channel's `check_member`: an existing, active, internal (`share` false) user, not the superuser, in
   `Speak To Your Database: member`. Else **403 `member_not_allowed`**.
5. A member in `base.group_system` (an Odoo administrator) is never refused and never elevated: the read runs
   as the **reporting user** instead, with `access_mode` `owner_rights`.
6. Otherwise the read runs exactly like the channel's member op: `api.Environment(cr, uid,
   member_context(user))` (the member's companies, default company first, lang and tz), `member_rights=True`,
   no sudo. Response `access_mode`: **`member_rights`**. `company_ids` outside the member's companies answers
   400 `company_invalid`: STYD should not send the reporting user's `company_ids` on a member read.

Member headers sent in `sudo` or `reporting_user` mode are ignored.

### The member signing key

- Generated (`secrets.token_urlsafe(32)`) when an administrator saves `per_member` and no key exists yet.
- Stored in `styd.odoo.bridge.member.key`, a model no group reads through Odoo (as the pairing secrets: on
  15.0 to 19.0 its only `ir.model.access` row grants nothing; Odoo 20's `ir.access` has no row that grants
  nothing, so on 20.0 it has no access row); it is never in `ir.config_parameter`. Only module code
  reads it, with sudo. HMAC needs the key itself on this side, so unlike the bearer token it cannot be kept as a
  hash.
- Shown **once** in Settings, right after it is generated (with a copy button), through the action's context
  only; never again. **Regenerate** makes a new key: the old one is refused at once.
- Only Odoo administrators see Settings or regenerate the key (`_styd_bridge_check_admin`).
- A neutralized copy of the database (`neutralize.sql`) loses the key: signed member reads are refused there
  until an administrator regenerates one.

## 4. The reporting user (both non-sudo modes)

| Reporting user | Answer |
|---|---|
| not set, the superuser, archived, or a portal user | **400 `reporting_user_invalid`** on search-read, read-group and fields (an administrator member in `per_member` too, since they read as the reporting user); `/models` lists every model with `allowed: false` |
| "Only members of the STYD group" on and the user is outside `Speak To Your Database: member` | **403 `reporting_user_not_in_group`** on the four routes |
| in `base.group_system` | allowed; Settings shows a warning |

## 5. Final error codes of the four business routes

| Status | `error` | When |
|---|---|---|
| 401 | `unauthorized` | missing or wrong bearer token (unchanged) |
| 401 | `signature_invalid` | per_member: member uid present, signature missing, malformed, wrong, expired (outside 120 s) or replayed, or no key set |
| 403 | `bridge_disabled` | the Bridge is off (unchanged) |
| 403 | `member_not_allowed` | per_member: the signed member may not be read as (section 3) |
| 403 | `reporting_user_not_in_group` | non-sudo modes: restriction on, reporting user outside the group |
| 403 | `access_denied` | Odoo refused the read (`AccessError`), as the reporting user or the member |
| 400 | `reporting_user_invalid` | non-sudo modes: no usable reporting user (section 4); not on `/models` |
| 400 | `model_not_allowed` | not allowlisted, HR, timesheet lines; in `sudo` mode, `sale.report`, `purchase.report` or `product.supplierinfo` with no usable reporting user (0.12, unchanged) |
| 400 | `model_not_installed`, `field_not_allowed`, `domain_invalid`, `operator_not_allowed`, `order_invalid`, `limit_exceeded`, `company_invalid`, `tz_invalid`, `lang_invalid` | unchanged validators |
| 504 | `read_timeout` | every mode: the read was stopped by the 19 s statement timeout (PostgreSQL `query_canceled`) |
| 500 | `orm_error` | anything else |

Every refusal body is `{"ok": false, "error": "<code>", "detail": "<fixed sentence>"}`.

## 6. Every mode

- **Read-only transaction and statement timeout.** The four business routes read in a fresh cursor whose
  transaction PostgreSQL keeps read-only (`SET TRANSACTION READ ONLY`), with a local statement timeout of
  19 s, always rolled back: the channel's `readonly_cursor` and `statement_timeout_ms`. This applies in
  `sudo` mode too.
- **Access log.** Token rows carry the Odoo user the read ran as in `member_uid` (the reporting user or the
  member), or the user refused (`member_not_allowed`, `reporting_user_not_in_group`); `0` for a sudo read and
  for a refused signature (an unverified uid is never logged as a reader). An administrator member read as the reporting user
  adds `member=<uid> read_as=reporting_user` to `detail`; a refused signature adds `signature=<reason>`.
- **User directory.** `GET /users/directory` and `GET /users/search` list internal users only (`share`
  false), and only members of `Speak To Your Database: member` when "Only members of the STYD group" is on.
  The outbound channel's `users.directory` and `users.search` ops list exactly the same users
  (`bridge_service._directory_domain`, one rule for both): portal users are never listed, on either path.
- **HR stays refused** on the token path in every mode, also when the read runs as a member: HR models and
  timesheet lines answer 400 `model_not_allowed`, and `/models` never lists them (`bridge_orm.ORM_TOKEN_PATH_CTX`).
- **`/health`** (HTTP route) adds `token_owner_rights_v1` and `token_member_rights_v1` to `supported_features`,
  a key `"token_read_mode": "sudo" | "reporting_user" | "per_member"` and a key
  `"styd_group_restricted": true | false` ("Only members of the STYD group", in every mode). The channel's
  `health` op is unchanged (neither key).

## 7. What stays sudo

- The metadata routes: `/health`, `/security/snapshot`, `/users/directory`, `/users/search`, `/capabilities`
  (no business records; the directory needs other users' groups, which only Access Rights can read).
- The token check, the reading of the module's own settings, the access-log write and the nonce store.
- Odoo's own many2one labels: `[id, display_name]` in a record or a group is computed by Odoo with sudo
  (`Many2one.convert_to_read`), as in Odoo's own list views. It is not record data the module adds.
- In `sudo` mode, everything as before.

## 8. Security notes

- **Stolen token, `sudo` mode:** every allowlisted model in the reporting user's companies (as before).
- **Stolen token, `reporting_user`:** what the reporting user may read, inside the allowlist and the field
  filter. A dedicated read-only reporting user makes the token worth no more than that user's read rights.
- **Stolen token, `per_member`, without the key:** member reads are refused (401); unsigned reads run as the
  reporting user. So a stolen token alone is worth the reporting user's rights, as in `reporting_user`.
- **Stolen token and member signing key:** reads as any member of the STYD group who is not an administrator
  (each under their own rights; administrators fall back to the reporting user). This is the union of the
  group's rights: keep the group to the people who ask. Both secrets live in STYD's database; the key protects
  against a token leaked alone (a log, a proxy), not against a breach of STYD itself. Regenerate the key and
  rotate the token after any doubt.
- A replayed request is refused for 300 s after its first use, and its timestamp is refused after 120 s.
- The uid is never taken on trust in `reporting_user` mode (a setting only an administrator changes) and only
  with a valid signature in `per_member` mode.

## 9. Outbound channel: leader handover and `module_error`

Not a token-path change; the channel protocol is unchanged (same ops, same codes). Built for the incident of
9 December (Odoo.sh, module 0.11.10): the channel leader runs in a cron worker, Odoo.sh replaces that worker
every 6 to 15 minutes (`limit_time_worker_cron`), and a read in flight failed with a bare `module_error`.

- **Standby.** A process that finds the leader lock taken keeps one connection of its own and tries the lock
  again every 3 s plus up to 1 s of jitter (`STANDBY_RETRY_S`, `STANDBY_JITTER_S`): one
  `pg_try_advisory_lock` per try, nothing else. When the leader stops, a standby leads within about 4 s
  (before 0.12: at the next keeper run, up to about 60 s). A standby whose connection fails ends; the keeper
  starts it again within a minute.
- **Handover.** When the leader stops (its process exits normally, which is how Odoo replaces a cron worker,
  or the channel stops: Bridge off, no pairing, lock lost), it takes no new request, gives the requests in
  flight 2 s to finish, answers the rest, then lets the lock go. The answers go before the lock, so they reach
  the hub before the next leader's hello replaces the session. A late result of a request already answered
  is dropped: one answer per request. A process killed outright (SIGKILL) answers nothing; the hub's own
  timeout or `channel_lost` applies, and a standby still takes over within seconds.
- **The answer** is `ok: false` with code **`module_error`** (unchanged: STYD retries it) and a fixed message
  naming one `error_type`:

  ```
  The module could not run this request (error_type: leader_handover).
  ```

  | `error_type` | When |
  |---|---|
  | `leader_handover` | the leader stopped while the request was queued or running (also a request that reaches a stopping leader, and an op that answered 500 during the handover) |
  | `database_unavailable` | the database connection failed before the op ran |
  | `internal_error` | anything else before the op ran |

  The message is always plain words (letters, spaces, `( ) _ : .`), never data or an exception's text, so
  STYD logs it as it is. The access log row has `reason_code` `module_error` and the `error_type` in `detail`.
- **Single cron worker.** With one cron worker there is no standby: the replacement worker takes over at its
  first cron pass (Odoo sleeps up to about 70 s before it). Two cron workers or more give the takeover in
  seconds.

## 10. Tests

`styd_odoo_bridge/tests/test_token_read_modes.py`: the signature and the mode parameter (default tests), and
the three modes end to end through the routes (deep tests, `styd_bridge_deep`): sudo unchanged, a salesperson
with "own documents" as reporting user, a custom record rule, `access_denied`, `field_not_allowed` for a
`groups=` field, `company_invalid`, HR refused, unusable reporting users, the group restriction, the access-log
uid, signed members and their own rules, bad / expired / replayed signatures (a signature keyed with the key's
text refused, STYD's fixed vector), members who may not be read as, an administrator member, key regeneration,
Settings, the user directory (the channel's too), `reporting_user_invalid` in both non-sudo modes,
`read_timeout`, and `styd_group_restricted` in `/health`.

`styd_odoo_bridge/tests/test_channel_handover.py` (deep): a standby taking over within seconds; a leader switch
during a request (the request answered `leader_handover`, once, before the lock goes; the next one answered by the
new leader); requests reaching a stopping leader; the exit hook's order; every `module_error` type; a restricted
connector owner (an internal user with only the STYD group) with "Only members of the STYD group" on: the
directory, the search, the snapshot, the capabilities and member reads, over the channel and over the token in the
three modes. Both files run in the release gate (default + deep).
