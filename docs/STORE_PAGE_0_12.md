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
