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
- Same structure, Bootstrap classes and image paths as 0.11 (`images/video-thumbnail.png`, `answer-in-chatgpt.png`,
  `connection-setup.png`, `styd-connect.png`, `answer-evidence.png`). No image added or renamed.
- LF line endings.

## Where the claims come from

The four leading points and the security modes table: `docs/TOKEN_READ_MODES_0_12.md` (§1 to §9),
`docs/DISCUSS_CONTRACT.md` §12, the Settings view (`views/res_config_settings_views.xml`: "Token path reads",
"Only members of the STYD group", "Member signing key", "Reporting user"), `PORT_NOTES_0_12.md` on the 19.0 and 20.0
branches (same behaviour as 18.0).

## Screenshots the page should get (taken in the real install test)

Wanted, not yet on the page. Take them on a test database with fictional data, at 1600 px wide, and add them under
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
