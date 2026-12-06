# Bridge 0.11.2: pairing after a restore

Fixes for what the owner saw in the Odoo 18 lab after archiving a connection in
Speak To Your Database (STYD) and restoring it with a new pairing code.

- Version: `<V>.0.11.2` for each V in 15.0 to 20.0.
- Built from: `release/0.11.1-<V>`.
- Branches: `claude/bridge-0112-<V>`, not committed or pushed. The store branches
  `15.0`-`20.0` stay untouched: pushing them publishes to the Odoo Apps store.

## What the owner saw, and why

| Seen | Cause |
|---|---|
| The old pairing row stayed next to the new one. | A restore in STYD creates a new pairing (new `pairing_id`, same workspace id). Nothing in the module removed the older row of the same workspace, and STYD never tells Odoo that a pairing was replaced. |
| Discuss replied "several workspaces". | Discuss counted rows, not workspaces. The old row (STYD answers 401 `not_paired`) and the new one both counted. |
| "Workspace answering in Discuss" was empty and listed "Odoo work" twice. | The selection listed every active row. It still pointed at the old row, which is not the one that answers. |
| A green "Connected… STYD does not know this pairing" banner. | The banner took the first active row, whatever its last status was. |
| No auto-approval although both emails matched. | Odoo only auto-approves when STYD sends `claimant_email`, the verified email of the person who typed the code. STYD did not send one (see "STYD side" below). The module said nothing about why. |
| The pairing page did not refresh itself. | The page polled every 3 s, but the code is typed in another tab, and browsers slow the timers of a background tab. The poll also stopped after a few failed calls. In the lab the reload did happen while the tab stayed in front. |

## What changed in the module

### 1. One row per STYD workspace

- When a pairing is approved (automatically, from the page or from Discuss), the
  older rows of the same workspace are removed. This covers rows waiting for
  approval, active rows and revoked rows. Each removal writes one access-log row:
  endpoint `pairing:retire`, reason `replaced`.
  - Code: `_retire_replaced` in `models/bridge_channel_pairing.py`.
- "Same workspace" means the same `workspace_ref`. A row without a ref matches only
  when it has the same name and is already revoked or broken.
- Rows of other workspaces stay. So do newer rows and codes still waiting.
- If "Workspace answering in Discuss" pointed at a removed row, it moves to the new
  pairing.
- Refusing the new pairing keeps the old row.
- The upgrade step `migrations/<V>.0.11.2/end-migrate.py` runs the same cleanup on
  existing databases (`_retire_duplicates`, newest approved first), then sets the
  Discuss workspace. It runs in a savepoint and never fails the upgrade.
- A row STYD no longer knows (`not_paired`, `pairing_moved`, `database_copied`, …)
  never shows green. The page shows an orange line instead:
  - "Odoo work: not connected. Speak To Your Database does not know this pairing any more."
  - "Show a new code and enter it in Speak To Your Database. Once you approve the
    new pairing, the old one is removed here."

### 2. "Workspace answering in Discuss"

- The list shows each workspace once: the newest approved row of each, working rows
  first. When two different workspaces share a name, the workspace id is added to
  tell them apart.
- With one workspace, it is selected by itself: on approval, on unpair, on upgrade,
  and when Settings opens.
- Discuss uses the chosen pairing. With no choice and one workspace, it uses that
  one. "Several workspaces" is only said when there really are several.

### 3. A Settings button in Discuss replies about a setting

- Administrators get the reply with an **Open Settings > Speak To Your Database**
  button. The button opens the new action `action_styd_bridge_settings`, a
  `res.config.settings` form on the Speak To Your Database tab (15 and 16 already
  had this action).
- The replies concerned:
  - "Switched off": switch on Discuss assistant.
  - "You are not among the users who may ask": change Who may ask.
  - "Paired with several workspaces": choose one in Workspace answering in Discuss.
- Everyone else keeps the reply "Please ask your Odoo administrator", with no button.
- All new texts are in the 7 languages.

### 4. The pairing page refreshes itself

- It keeps asking the server while a code or an approval is on screen, without
  waiting for a "watch" flag.
- When the tab comes back to the front (visibility change or focus), it asks at once.
  The code is typed in the STYD tab, and the browser slows this tab's timers in the
  meantime.
- Up to 20 failed calls are allowed (was 5).
- If the web client cannot swap the screen, the page reloads itself.
- Odoo 15 has its own legacy widget. 16 to 19 use Owl 2. 20 uses Owl 3 (`useProps`).
- The "Refresh" button is now **"I typed the code — show the approval"**. It only
  shows while a code is on screen.
- The setup guide, step 4, now says that the page shows the request by itself.

### 5. Auto-approve: the module now says why not

- The rule is unchanged. Auto-approve needs:
  - a request waiting, acknowledged, on this database;
  - a `claimant_email` from STYD;
  - that the administrator who showed the code is still an administrator;
  - that this email equals that administrator's email (normalized) or login.
- New: when one of these is missing, the approval box says which one. The access log
  gets a row `pairing:auto_approve`, outcome `denied`, with one of these reasons:
  - `auto_no_email`: STYD sent no verified email;
  - `auto_other_email`: the email is someone else's;
  - `auto_not_requester`: the person who showed the code is no longer an
    administrator.
- The email is now compared through `email_normalize`, so a "Name <x@y>" email on
  the Odoo user matches too.
- Also: Odoo 20 replaced `get_param`/`set_param` with `get_str`/`set_str`. The new
  helpers use whichever exists, so the same code runs on 15 to 20.

### Files (the same list on every version)

- `__manifest__.py`: the version.
- `models/bridge_channel_pairing.py`:
  - retiring older rows;
  - the list of workspaces;
  - the Discuss choice;
  - the reasons auto-approve did not fire.
- `models/bridge_channel_pair.py`:
  - the orange line for unknown rows;
  - the reason in the approval box;
  - the auto-approve audit;
  - "Reload the page" in the errors.
- `models/bridge_discuss.py`: the pairing that Discuss uses, and the Settings button
  in replies.
- `models/bridge_discuss_text.py`: the new texts, in 7 languages.
- `models/res_config_settings.py`: each workspace once, and the default.
- `static/src/js/pairing_poll.js`: the self-refreshing page.
- `views/bridge_channel_views.xml`: the renamed button and the orange line.
- `views/bridge_setup_views.xml`: step 4 of the setup guide.
- `views/res_config_settings_views.xml`:
  - the help text;
  - on 17 to 20, the new `action_styd_bridge_settings`, with
    `target=inline` on 17/18. 19/20 refuse `inline`, so there it has no target.
- `migrations/<V>.0.11.2/end-migrate.py`: the upgrade cleanup.
- `tests/test_pairing_restore.py` (new), `tests/__init__.py`,
  `tests/test_discuss_guide.py` (g05 and g07 now expect the button) and
  `tests/test_orm_bridge.py` (the version).

## Proof

### Tests

- Each version was installed bare (no other app) with
  `--test-tags /styd_odoo_bridge`.
- The new file `tests/test_pairing_restore.py` adds 16 tests.
  - `TestPairingRestore`:
    - p01: auto-approval of a restore removes the old row, logs `pairing:retire`,
      and moves the Discuss choice.
    - p02: manual approval.
    - p03: refusing keeps the old row.
    - p04: other workspaces stay.
    - p05: newer rows and waiting codes stay.
    - p10: the upgrade removes duplicates only.
    - p11: the upgrade sets the Discuss workspace.
    - p20: the auto-approve reasons, on screen and in the log.
    - p30: the page asks again, and reloads once the code is typed.
    - p31: the button's new name.
    - p32: the new texts, in 7 languages.
  - `TestDiscussWorkspace`:
    - w01: one workspace paired twice is one workspace.
    - w02: the only workspace is set by itself.
    - w03: several workspaces ask to choose, with the Settings button.
    - w04: the settings replies carry the button for admins and none for others.
    - w05: only admins get the poll and the settings values.

| Version | Image | Before (0.11.1) | After (0.11.2) | Failed |
|---|---|---|---|---|
| 15.0 | odoo:15.0 | 275 | 291 | 0 |
| 16.0 | odoo:16.0-20250909 | 275 | 291 | 0 |
| 17.0 | odoo:17.0-20260908 | 275 | 291 | 0 |
| 18.0 | odoo:18.0-20261015 | 275 | 291 | 0 |
| 19.0 | odoo:19.0-20260528 | 277 | 293 | 0 |
| 20.0 | odoo:20.0-20261015 | 279 | 295 | 0 |

### Upgrades (with Accounting installed)

- Two starting points per version:
  - the store release (`origin/<V>`, 0.10.x);
  - `release/0.11.1-<V>`, with four rows seeded:
    - `ws_42`: an old `not_paired` row and a newer working row;
    - `ws_7`: one working row;
    - `ws_9`: one `not_paired` row alone;
    - "Workspace answering in Discuss" pointing at the old `ws_42` row.
- Each was then upgraded to the worktree.
- Expected:
  - the module ends at `<V>.0.11.2` and Accounting stays installed;
  - the STYD bot partner exists, and there is no NOT NULL error (the 0.11.1 fix
    holds);
  - only the old `ws_42` row is removed, with one `pairing:retire` log row;
  - the Discuss choice moves to the new `ws_42` row.

| Version | From store (0.10.2) | From 0.11.1 (four rows seeded) |
|---|---|---|
| 15.0 | OK: 15.0.0.11.2, account installed, bot 1 | OK: `ws_42` old row removed, 3 rows left, Discuss on the new `ws_42`, 1 retire log |
| 16.0 | OK (same) | OK (same) |
| 17.0 | OK (same) | OK (same) |
| 18.0 | OK (same) | OK (same) |
| 19.0 | OK (same) | OK (same) |
| 20.0 | OK (same) | OK (same) |

- No NOT NULL or other error in any upgrade log.
- Installing the old versions of 17 to 19 prints a docutils line, "Unexpected
  indentation". It comes from the install, not from the 0.11.2 upgrade.

### Browser checks (fake STYD hub in the container)

Each lab starts with an old active row for "Odoo work" that STYD no longer knows
(`not_paired`). "Workspace answering in Discuss" points at that row.

| Version (widget) | Checked |
|---|---|
| 18 (Owl 2, same file as 17 and 19) | <ul><li>Orange line instead of green.</li><li>Code typed: the page switched to the approval box by itself.</li><li>Approve: the old row is removed and a `pairing:retire` log row is written; the Discuss choice moves.</li><li>Matching email: green by itself.</li><li>Settings lists "Odoo work" once, selected.</li></ul> |
| 20 (Owl 3) | <ul><li>Orange line.</li><li>Matching email: the page went green by itself ("Approved automatically: same verified email").</li><li>One row left; the Discuss choice is on the new pairing.</li><li>Settings lists "Odoo work" once, selected.</li></ul> |
| 16 (Owl, own file) | <ul><li>Orange line.</li><li>Matching email: green by itself, plus the bot's "Connected" message in Discuss.</li><li>Discuss switched off: the admin's reply carries "Open Settings > Speak To Your Database", which opens the Speak To Your Database settings tab.</li></ul> |
| 15 (legacy widget) | <ul><li>Orange line.</li><li>Another email: the page switched to the approval box by itself, with "Not approved automatically: that email is not the email or login of the administrator who showed the code".</li><li>Approve: green, one row.</li><li>Access log: `pairing:auto_approve`/`auto_other_email`, `pairing:approve`, `pairing:retire`.</li><li>Settings lists "Odoo work" once, selected.</li></ul> |

- On Odoo 15 only, the "Pairing" picker under the table keeps offering the removed
  row until a full browser reload.
  - Cause: the legacy web client caches the options of a selection list for the
    whole session.
  - The server data is right: the picker is correct after a reload.
  - The same cache applies in 0.11.1 after "Remove an unpaired row" (not
    re-checked). It was not changed here.

## Owner's re-test on the Odoo 18 lab

1. Upgrade the module to 18.0.0.11.2 (Apps > Speak To Your Database > Upgrade, or
   `-u styd_odoo_bridge`).
   - Speak To Your Database > Connect without opening a port shows one "Odoo work"
     row.
   - The duplicate is gone. Access Logs shows one `pairing:retire` row (reason
     `replaced`).
2. Settings > Speak To Your Database > Discuss assistant > Workspace answering in
   Discuss lists "Odoo work" once, and it is selected.
3. Ask the bot something in Discuss: it answers, with no "several workspaces" reply.
4. As an administrator, switch the Discuss assistant off and send the bot a message.
   - The reply has an "Open Settings > Speak To Your Database" button that opens
     that settings tab.
   - Do the same as a non-admin user: the reply says to ask the administrator, with
     no button.
   - Switch the Discuss assistant back on.
5. In STYD, archive the connection and restore it.
   - In Odoo, click Show pairing code and type the code in STYD.
   - Stay on the STYD tab for a while, then come back to the Odoo tab: the approval
     box (or the green "Connected" box) appears by itself, with no click.
6. If the request waits for approval, the box says why it was not approved
   automatically. "STYD did not send a verified email" points to the STYD side,
   below.
   - Click Approve: the old row disappears, and the green box names the new pairing.
   - Access Logs shows `pairing:approve` and `pairing:retire`.
7. On STYD, for the new pairing:

   ```sql
   SELECT claimant_email IS NOT NULL AS has_email
   FROM bridge_channel_pairings
   WHERE pairing_id = '<new pairing id>';
   ```

   `false` means STYD did not send the email. Check the account's
   `emailVerified`, and check that the hub runs the build from step 12c of
   `RELEASE_1208C.md`.

## STYD side: found, not changed

- Read-only, styd-app repo at `origin/main` 927999609.
- Nothing was changed there.

### Why `claimant_email` was missing

- The claim sends `claimant_email` only when `User.emailVerified` is set
  (`apps/api/src/routes/odooBridgeChannel.ts:269-274`, `:475-478`, `:870-875`).
- Google sign-in does not set `emailVerified` (`apps/web/src/lib/authOptions.ts:192`).
  A Google account therefore never sends a claimant email, and Odoo can never
  auto-approve it.
- The claim deliberately ignores the Google id_token fallback (header comment,
  `odooBridgeChannel.ts:66-67`). The Discuss join does use it
  (`discussJoinAccept.ts:257-266`).
- Older hub binaries dropped `claimant_email` before it reached Odoo
  (`RELEASE_1208C.md:57-61`, `:252-254`, step 12c). A hub not redeployed since then
  also explains it.

### Proposed changes, for the owner to decide

- **(a)** Let the claim use the same verified-email check as the Discuss join: the
  Google id_token `email_verified` claim in `claimantVerifiedEmail`. Or set
  `emailVerified` at Google sign-in.
  - This needs the owner's OK: it changes who counts as verified for auto-approval.
- **(b)** Optional: send `replaces_pairing_id` when a restore re-pairs a workspace.
  - Where: the restore uses the same `/pair` handler (`odooBridgeChannel.ts:929-951`,
    after the claim; `restoreConnection` at `:449-467`).
  - Why: Odoo would then retire the exact old row, not match it by workspace id. The
    module change works without it.

### Known limits that remain

- The hub answers 401 `not_paired` for a pairing it no longer knows
  (`hub.ts:481-486`).
  - The module still treats that as "retry later", not as "revoked".
  - The row now shows orange, and the next approval of the same workspace removes it.
- Unpair goes through `hub.unpair` (`hub.ts:1348-1367`), which sends
  `control.unpaired` only when the session is online. A row that the module retires
  sends nothing to STYD, because STYD has already detached it
  (`detachRevokedPairings`, `pgPairingStore.ts:220-223`).
