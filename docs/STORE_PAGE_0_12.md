# Store page for 0.12 (`static/description/index.html`)

Written once, on 18.0 (this branch, from `claude/bridge-0-12-port-18-0-fb740f`). The release copies the file to each
version branch (16.0, 17.0, 19.0, 20.0) and changes only the version numbers below. No other text differs per version.

## What changes per version (version numbers only)

| Where in `index.html` | 18.0 text | On 16.0 / 17.0 / 19.0 / 20.0 |
|---|---|---|
| Hero badge | `This module: Odoo 18.0` | `This module: Odoo 16.0` (17.0, 19.0, 20.0) |
| "Odoo AI reporting" paragraph | `(this page is the Odoo 18.0 module)` | `(this page is the Odoo 16.0 module)` (…) |
| Footer line | `Version: 18.0.0.12.0 · Odoo: 18.0` | `Version: 16.0.0.12.0 · Odoo: 16.0` (…) |

Check after the copy: `grep -n "18\.0" static/description/index.html` on a non-18 branch prints nothing.

## Rules kept

- The Odoo Apps store strips scripts: the page has no `<script>`, no `<style>` block, inline styles only.
- Same Bootstrap structure (`row g-3`, `col-*`) and the same image paths as 0.11 (`images/video-thumbnail.png`,
  `answer-in-chatgpt.png`, `connection-setup.png`, `styd-connect.png`, `answer-evidence.png`). No image renamed. The planned
  screenshots below have `<img>` slots with alt text inside HTML comments, so the page renders today without the files.
- LF line endings.
- No competitor is named or compared. No real customer name. No per-person rights are claimed for the As before mode.

## Where the claims come from

The four leading points and the security modes table: `docs/TOKEN_READ_MODES_0_12.md` (§1 to §9),
`docs/DISCUSS_CONTRACT.md` §12, the Settings view (`views/res_config_settings_views.xml`: "Token path reads",
"Only members of the STYD group", "Member signing key", "Reporting user"), `PORT_NOTES_0_12.md` on the 19.0 and 20.0
branches (same behaviour as 18.0).

## Screenshots the page should get (taken in the real install test)

Wanted, not yet on the page. Items 1 to 5 have a commented-out `<img>` slot at their place in `index.html` (search for
"Planned screenshot"): add the file, then remove the comment markers around its block. Take them on a test database with fictional data, at 1600 px wide, and add them under
`static/description/images/`:

1. `token-read-modes.png`: Settings > Speak To Your Database, the **Token path reads** radio with its three choices and
   their help text, "Only members of the STYD group" on, the **Reporting user** field.
2. `member-key-once.png`: the **Member signing key** box right after saving per member ("Copy this key now. It will not
   be shown again.", copy button). Blur or replace the key itself.
3. `styd-member-key.png`: STYD, Settings > Connections, the Bridge card in per member mode: the read-mode line and the
   member key field (Add key).
4. `discuss-v2-answer.png`: a Discuss answer in the asker's own chat with the assistant: headline figure, filter line,
   a table with record links, ranking bars and a total row, the CSV attachment, the **Open in STYD** button
   (the shape of `docs/discuss_v2_sample/18.png`, on real-looking fictional data).
5. `discuss-v2-csv.png`: a cut table ("Showing 20 of 37 rows. The full table is attached: …") and the CSV opened.
6. `connection-setup.png` (replace): the current image shows the old **Connector Owner** label; retake it with
   **Reporting user**, and update its `alt` text.
7. Optional, per version: the same Discuss answer on Odoo 16 (buttons in capitals) and 20, for the version branches.

## S11 audit fixes (2026-12-11)

The page was corrected for `audits/S11_BRIDGE_0_12_AUDIT.md` (H2, M3, every F and P line of its claims table, L1 to
L5) and for the new-install read mode. Each claim now holds for the module after the S11 module fixes, the same on
16.0 to 20.0:

| Where | Was | Now |
|---|---|---|
| Hero title and subtitle (H2) | "each person within their own Odoo rights", "Odoo's own access rights and record rules deciding what each person sees" | "read-only" in the title; the subtitle scopes per-person rights to the outbound connection and Discuss, and says the bridge token starts with the reporting user's rights on a new install, per member on request |
| "Who sees what" heading and lead (H2) | "Each person sees what Odoo lets them see, nothing more", "whichever way you connect" | "Who sees what: Odoo's own rights, path by path"; always on the outbound connection and in Discuss, on the token with the two 0.12 modes; new installs start with one, upgrades keep reading as before |
| Card "Each person" (M1, N4) | reporting user: "nobody ever sees more" | an administrator member reads as the reporting user, never above it; no record is read that the reporting user cannot read |
| Card "Read-only" (H2, L1) | "your rights and rules decide"; token reads read-only after 19 s | rights and rules decide on the outbound connection, Discuss and the two rights-based modes; every token read, data and settings, read-only and stopped after 19 s |
| Modes table, first row (M3, new installs) | "Default / As before", "an upgrade keeps this mode, and a new install starts with it"; "STYD applies each member's rights" | "As before / Kept on upgrade"; a new install starts with Reporting user; the three report models are read as the reporting user; STYD narrows to model rights and the standard sales rules, not custom record rules |
| Modes table, Reporting user row (N4, new installs) | "Nobody sees more than that user can" | "No record is read that this user cannot read" (linked-record names as in Odoo's lists); new installs start here; every token read refused until a reporting user is chosen |
| Modes table, Per member row (M1) | "an Odoo administrator's reads run as the reporting user" | "reads as the reporting user, never above it" |
| Note under the table (M3) | "upgrading changes nothing until you choose another mode" | upgrades keep As before, with the three upgrade notes: report models as the reporting user (refused without one), 19 s stop, internal users only in the directory |
| Discuss, CSV (L5) | "only its members can open them" | "Odoo protects them like any other file shared in that conversation" (see below) |
| Security, ORM card and FAQ (P) | "sends no SQL" | "reads your data through the Odoo ORM, never with its own SQL" |
| Security, company card (P, M1) | token limited to the reporting user's or the asker's companies | business data so limited (an administrator: the reporting user's); the user directory lists internal users of every company |
| Security, log card (L2) | every request recorded | plus: one line per address and minute for repeated refusals, kept 90 days |
| FAQ, who sees what (P, M1) | "STYD applies each member's rights on its side" | model rights and standard sales rules, not other record rules; an administrator reads as the reporting user |
| Setup note (new installs) | "then choose its security mode" | a new install needs a Reporting user first; until then token reads are refused |
| Changelog 0.12.0 | | as-before mode kept on upgrade, new installs in Reporting user; settings reads read-only too; access-log retention and counting; neutralized copy turns the token off (so 0.11's "a copy never takes over the connection" now holds for the token as well, L3); uninstall removes the settings; CSV escaping; the renamed field also on the pairing screen |

**CSV files.** "Only people who can open the conversation" is what Odoo's search and attachment check do, and the
module's tests assert it. The page does not say it, because a download by attachment id follows Odoo's own rule for
every file shared in Discuss, which on Odoo 18 lets any internal user fetch a file whose id they know (PORT_NOTES_0_12.md
on each branch has the result per version). The page says what the tests prove: the CSV is protected exactly like any
other file shared in the same conversation, and never public.

Unchanged and still true: "Read-only", HR never read over the token, the Discuss links and button, the standby
takeover, the token stored hashed. The `connection-setup.png` alt text keeps "Connector Owner" until the screenshot is
retaken (item 6 above).

## Rewrite for real users and AI search (2026-12-11)

Branch `claude/bridge-0-12-store-rewrite-bf310c`, from a4a0be3. Owner decisions: lead with the combination, in words a
business owner reads in 10 seconds; easy first, technical last; no competitor named; Odoo.sh supported, with the
standard (token) connection recommended there.

### What changed

| Where | Before (a4a0be3) | Now |
|---|---|---|
| Order | hero, rights cards, modes table, who can install, AI apps, figures, reporting, outbound, Discuss, HR, ways to connect, module cards, setup, evidence, areas, FAQ, changelog | hero with four promises, "See it answer" (screenshots + evidence), example questions, where to ask, Discuss, AI reporting, where it works, setup, areas, FAQ, **For your IT administrator** (ways to connect, modes table, upgrade notes, what the module enforces, network and workers, token setup and its screenshots, not supported), changelog, get started |
| H1 | "Ask your Odoo from ChatGPT, Claude or Odoo Discuss, read-only" | "Ask your Odoo in ChatGPT, Claude or Odoo Discuss" (Read-only stays the first badge and the line under the promises) |
| Hero | rights per path in the subtitle | four promise cards: works off the internet; no AI key to buy; ChatGPT, Claude, Discuss (and the STYD website); numbers from your Odoo, never guessed. Then: "It only reads. There is no write path to switch on: reading only is how the module is built, not a setting." |
| FAQ | 10 questions, technical first | 8 questions written as people ask an AI: firewall, OpenAI key, can it change my data, who sees what, Odoo Online / Odoo.sh / Community, staging copy, MCP server, versions. The worker-restart answer moved to IT (Network and workers) |
| Odoo.sh | "not yet tested" (3 places) | supported; the standard connection (bridge token) recommended there, because the outbound connection runs in an Odoo cron worker, which Odoo.sh may recycle |
| Modes table | As before first | Reporting user first (the new-install default), Per member, then As before (kept on upgrade); same cell text |
| "Can it change my data" / not supported | "cannot create, change or delete anything in Odoo" | "cannot create, change or delete your business records"; it writes only its own records (settings, pairings, access log) and, in Discuss, its answers and CSV files. The old sentence was not exact: Discuss posts messages and attaches CSV files |
| Signatures | only in the table | an IT card "Signed member reads" (HMAC-SHA256, timestamp, one-time nonce, key shown once; refused without a valid signature or outside the STYD group) |
| Copies and uninstall | changelog only | IT card and FAQ "Can a staging copy answer?" |
| Planned screenshots | listed in this file only | commented `<img>` slots for items 1 to 5 |
| Manifest `name` (16 to 20) | "Odoo MCP Connector for ChatGPT and Claude &#124; Speak To Your Database" | "Odoo AI Assistant and MCP for ChatGPT, Claude and Discuss &#124; Speak To Your Database" |
| Manifest `summary` (16 to 20) | 320 characters, "AI assistant and MCP server for Odoo: …" | 294 characters, "No port to open, no AI key: …" (shorter than the summary the store already accepts) |

Kept word for word from a4a0be3 (each was corrected for the S11 audit): the three modes table rows, the three upgrade
notes, "Every read over the bridge token, of your data and of its settings alike, runs in a read-only database
transaction, stopped after 19 seconds", the company-scope card, the access-log card, the CSV sentence ("never public:
Odoo protects it like any other file shared in that conversation"), the changelog, the `connection-setup.png` alt text.

### Claim → proof

B/ = `styd_odoo_bridge/` on `origin/claude/bridge-0-12-port-18-0-fb740f` (b020119; S11 fixes; the same on 16 to 20 per
the S11 version-drift check). U/ = `apps/api/src/` on universal-db-ai `origin/main` (1dc0d89e8). S11 = `audits/S11_BRIDGE_0_12_AUDIT.md`.

| Claim on the page | Proof |
|---|---|
| Works off the internet: no port to open, private network, localhost, plain http, no firewall change | Outbound channel only (B/models/bridge_channel.py, HubClient); S11 §8 "Nothing inbound needed (module connects out)" T and Store 14/157/162/312 T |
| Only outbound HTTPS to speaktoyourdatabase.com; trusted certificate path setting; certificates always checked | B/models/res_config_settings.py:91 (CA file setting); unchanged from 0.11 |
| No AI key to buy or set up | The module has no AI key setting (no `openai`/AI key in B/ outside tests); STYD runs the model with its own server key (U/libs/executeChat.ts:24021, `process.env.OPENAI_API_KEY`); in ChatGPT and Claude the user's own app runs the conversation and calls STYD's MCP tools |
| Ask in ChatGPT, Claude, Odoo Discuss, the STYD website, any MCP app | STYD in the ChatGPT and Claude directories (0.11 page, STYD public FAQ universal-db-ai apps/web/src/i18n/aiOdooQuestions.ts:35); Discuss: B/models/bridge_discuss.py; MCP tool surface U/scripts/fixtures/mcpToolSurface.json |
| Every figure computed by code from your Odoo, not written by the AI; says so when it cannot compute | MCP instructions "Totals come from read_group, never from adding rows yourself … If the data cannot answer the question, say so" (U/services/odoo/bplus/bplusTexts.ts:27, mcpToolSurface.json:310); STYD-computed figures (U/services/odoo/computed/stockValue.ts:5); golden answers "left out, never estimated" (U/scripts/golden/bridgePipeline/demo.golden.json); module grouped reads counted by Odoo (docs/CAPABILITIES_0_12.md). In ChatGPT and Claude the app writes the sentence around the figure; the figure itself comes from Odoo's read_group or STYD's code |
| Reads only; no write path; not a setting | S11 §8 "Read-only on every path" T (readonly_cursor B/controllers/bridge_api.py; no write op in bridge_orm.py); no mode, field or parameter enables writing (TOKEN_READ_MODES_0_12.md) |
| Writes only its own records and, in Discuss, its answers and CSV files | B/models/bridge_discuss.py:696-700 (attachment on the conversation); access log B/models/bridge_access_log.py; pairings B/models/bridge_channel_pairing.py |
| Through the ORM, never with its own SQL (for your data) | S11 §8 line 217 P, fixed wording accepted in the S11 section above |
| Outbound and Discuss: Odoo's own rights of the asker, once linked | S11 §8 line 187 T; B/models/bridge_channel_executor.py `check_member` |
| Reporting user: the default for every new install from 0.12 | B/hooks.py `set_new_install_mode` (TOKEN_READ_MODE_NEW_INSTALL = "reporting_user", B/models/bridge_service.py:31); test_hardening.py `test_h06_new_install_reads_as_the_reporting_user_upgrades_keep_their_mode` |
| Upgrades keep the mode they had (As before) until the admin chooses | B/hooks.py docstring (an upgrade never runs the post-init hook); absent parameter = sudo (bridge_service.py:392-396); test_h06 |
| As before: STYD narrows to model rights and standard sales rules, not other record rules | S11 §8 line 55/308 P, fixed wording (U/security/odoo/buildOdooPermissionEnvelope.ts:629-689) |
| Reporting user: no record read that this user cannot read (linked names as in Odoo's lists) | S11 N4, H1 (STYD side fixed in 1dc0d89e8 "Bridge 0.12 audit fixes, STYD side"); B/models/bridge_orm.py:457-458 |
| Per member: signed, runs as the member; an administrator reads as the reporting user, never above it | S11 §1 and §8 line 65 T; M1 |
| HMAC-SHA256, timestamp, one-time nonce; refused without a valid signature or outside the group | S11 §1 (bridge_token_signature.py:49-54, 77-90; ±120 s; nonce store 300 s; 401/403 `member_not_allowed`); test_token_read_modes.py tests 21, 22, 27 |
| Every bridge token read, data and settings, read-only and stopped after 19 s | B/controllers/bridge_api.py `_run_meta` (metadata routes) and `_run_read` (business routes), both `readonly_cursor(… statement_timeout_ms(None))` = 19 000 ms; tests 50 and 51 (`test_51_metadata_routes_read_like_business_reads`); S11 L1 fixed |
| Three upgrade notes (report models as the reporting user, refused without one; 19 s; internal users only in the directory) | S11 M3; test_40_directory_lists_internal_users_only |
| HR never read over the bridge token, any mode | S11 §8 T (bridge_orm.py:483-492; test_02_hr_stays_refused_on_the_token_path) |
| Company scope; directory lists internal users of every company | S11 §8 line 220, fixed wording |
| Access log: every request; one line per address and minute for repeated refusals; kept 90 days | B/models/bridge_access_log.py:95-130 (`RETENTION_DAYS = 90`, `@api.autovacuum`); test_28_access_log_throttle_and_retention; S11 L2 fixed |
| Token stored hashed; generate, rotate, revoke | S11 §8 line 221 T |
| CSV: up to 4 columns and 20 rows in the chat, rest as CSV; never public, protected like any other file in that conversation | S11 §8 line 180 T; bridge_discuss.py:696-700; test_discuss_v2.py test_15_csv_files_follow_the_conversation; see "CSV files" above |
| Record links only for records the asker may read, never HR; Open in STYD only in the asker's own chat | S11 §8 lines 34/181/183 T |
| A neutralized copy is unpaired, loses the member key, has the token turned off and deleted; never answers the production token | B/data/neutralize.sql; test_hardening.py `test_h04_neutralize_revokes_every_pairing`; test_token_read_modes.py `test_26_a_neutralized_copy_never_answers_the_token`; S11 L3 fixed |
| Uninstall removes the settings; a reinstall starts clean | B/hooks.py `uninstall_hook`; manifest `uninstall_hook`; test_hardening.py `test_h05_uninstall_deletes_the_module_settings`; S11 L4 fixed |
| Standby takeover within seconds; caught question retried; one cron worker about 70 s | S11 §8 line 35/310 T |
| Odoo.sh supported; token recommended there (cron worker may be recycled) | Owner decision (2026-12-11); Odoo.sh install by Git (docs/INSTALL_ODOO_SH.md on main); the outbound channel runs in a cron worker (B/models/bridge_channel.py); the token path needs a public https address, which an Odoo.sh database has |
| Odoo Online: module not installable; API key on a plan with API access | unchanged from 0.11 (STYD API-key path) |
| Odoo 16 to 20, Community and Enterprise | S11 §8 lines 8/151/314 T |

Not on the page, on purpose: per-person rights in As before; "only members can open the CSV" (S11 L5); any comparison
with other modules.

## Screenshots from the real install test (S12, 2026-12-11)

Taken on Odoo 18 with fictional Northstar / demo data at 1600 px (`audits/S12_REAL_INSTALL_TEST.md` §7), added under
`static/description/images/` and their slots opened:

| Item | File | Note |
|---|---|---|
| 1 | `token-read-modes.png` | as taken |
| 2 | `member-key-once.png` | the key was replaced with dots in the page before the capture; alt text says "hidden" |
| 3 | `styd-member-key.png` | **not taken** (needs the STYD web app); its slot stays commented |
| 4 | `discuss-v2-answer.png` | as taken. No ranking bars (the lab's answer had no ranking), so the alt text no longer names them, nor a CSV file |
| 5 | `discuss-v2-csv.png` | as taken: "Showing 20 of 42 rows", the `table.csv` card. The "opened" picture of the audit is not added (Odoo 18 has no CSV preview; that image is a rendering of the file, not an Odoo screen); the alt text says what the image shows |
| 6 | `connection-setup.png` (replaced) | "Reporting user" field, Bridge Enabled, Token Configured. The lab address on the Bridge Base URL line (`http://127.0.0.1:…`) is blurred, and the image ends under the Rotate Token / Revoke Token buttons. Alt text: "Reporting user" field, the outbound steps, Rotate / Revoke Token |

Also (S12 L4): the IT card "Copies and uninstall" adds "The assistant's past chats stay in Discuss as history."
The page still has no script and no style block, every `<img>` file exists, and the tags balance.
