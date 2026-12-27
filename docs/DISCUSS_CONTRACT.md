# Discuss assistant: the channel contract (protocol 1, features `discuss.v1` and `discuss.v2`)

> **0.12.0 (18.0 first):** richer answers, feature `discuss.v2`, are in [§12](#12-richer-answers-feature-discussv2).
> Everything in §1 to §11 is unchanged: an answer without `"format": "discuss.v2"` is a v1 answer.
>
> **0.14.0 (20.0 only):** the part `scene`, for the job simulation, is in [§13](#13-the-part-scene-the-job-simulation-014-odoo-20).

Status: contract for the 0.11.0 release, 2026-11-24. Module side built and tested on Odoo 17.0
(`styd_odoo_bridge`). **The STYD side (hub and colours) implements
everything not marked [M].** [M] marks what the module does.

It extends the Bridge channel protocol version 1 (STYD's protocol
specification, "the protocol" below). Nothing in the protocol changes meaning: the additions are one hello field, two event
kinds, one hub-to-module message type, one optional read argument and a few error codes. The protocol number
stays 1. A hub that does not know them keeps working (it ignores the unknown hello field and answers the
unknown event kinds with `{"t":"ack","ignored":true}`, which the module turns into a polite "not available").

## 1. The flow

```
 Odoo user                 Odoo (module)                                   hub / STYD
 ─────────                 ─────────────                                   ──────────
 DM to the bot,     ──▶  hook on discuss.channel: checks (enabled,
 or @mention              who may ask, rate limits), saves a pending
 in a channel             question, triggers the Discuss job.
                          Nothing leaves Odoo in the user's request.
                                       │ (ir.cron trigger, seconds)
                          the job ─────┼── POST /bridge/v1/event  discuss.ask ──▶  ack {accepted:true}
                          posts "Looking it up…" (user's language)               │
                                                                                  │ STYD answers the question as
                          poll threads ◀── request envelopes (reads) ─────────────│ the member: ordinary signed
                          (read-only cursor, member's own rights) ── results ──▶ │ requests, args carry
                                                                                  │ discuss_question_id
                          poll thread ◀── signed discuss_answer ─────────────────┘
                          stores it (inbox), triggers the job,
                          POST /bridge/v1/event discuss.delivered ──────────────▶
                          the job posts the answer as the bot
```

- The module never receives an inbound call. Every byte goes out over the existing outbound channel:
  questions as signed events (protocol §4.2, §6.4), answers down the existing polls (protocol §6.2), signed
  like requests (protocol §4.1).
- Odoo's HTTP workers never wait on STYD: the question is saved and the job triggered (an
  `ir_cron_trigger` row, which cron runners are notified of); the job does the HTTP, and the job never waits
  for the answer either.
- One STYD thread per Discuss conversation (`conversation.key`), so follow-ups keep their context.
- **Where the bot answers** (owner decision, 2026-11-24). A question asked in the user's own chat with the
  bot is answered there. A mention anywhere else (a channel, a group, a chat with a colleague) is answered
  by default in the **asker's direct chat with the bot** (opened if needed), and once that reply is posted
  the bot adds one line where the question was asked, as a reply to it: "I've answered you in a direct
  message." The admin setting **"Answer mentions in the channel"** (off by default) answers in the channel
  instead (§6).

## 2. Hello: the feature flag

[M] The module adds one field to the protocol's `hello` (§6.1):

```json
{"t":"hello", …, "ops":[…unchanged…], "features":["discuss.v1"]}
```

(From 0.12.0 the list is `["discuss.v1", "discuss.v2"]`: see §12.1.)

- `features` is additive. A hello without it (an older module) means: no Discuss. STYD must not show the
  assistant as available for that pairing, and never sends a `discuss_answer` to it.
- `ops` is unchanged: Discuss adds **no** read op. Every read STYD makes to answer a Discuss question is an
  ordinary `orm.*` / `health` request of §7.
- STYD should expose the flag in `GET /internal/v1/status` (for example `features: ["discuss.v1"]`).

## 3. `discuss.ask` (module → hub, `POST /bridge/v1/event`, signed upstream)

```json
{
  "t": "event",
  "kind": "discuss.ask",
  "question_id": "dq_3q2-k1Vb0aYlZx8w7HfC0Q",
  "member_uid": 7,
  "conversation": {"key": "discuss.channel:42", "kind": "chat", "shared": false, "asked_in": "channel"},
  "lang": "fr_FR",
  "tz": "Europe/Paris",
  "text": "Quelles sont les ventes de mars ?",
  "truncated": false,
  "asked_at": 1795435200000,
  "attempt": 1
}
```

| Field | Type | Meaning |
|---|---|---|
| `question_id` | `dq_` + 22 base64url chars (16 random bytes) | Made by the module. **The idempotency key**: the module may send the same question again (a retry after a network error, a crash before its commit). STYD must treat a second `discuss.ask` with a known `question_id` as the same question: same ack, no second answer, no second prompt charged. |
| `member_uid` | integer ≥ 2 | The asking Odoo user. The module has already checked that this user may ask (§7) and passes the protocol's §7 rule (active, internal, not uid 1, in the STYD group when that option is on). Every read for this question runs as **this** uid (never the owner fallback of protocol §7). |
| `conversation.key` | string ≤ 64, `discuss.channel:<id>` | The conversation **where the answer is posted**. One STYD thread per key, per pairing. Follow-ups in the same conversation reuse the thread; a mention answered in the asker's chat shares that chat's thread with what the asker types there. Two different conversations never share a thread. |
| `conversation.kind` | `chat` \| `channel` \| `group` | Odoo's `channel_type` of that conversation. `chat` = the asker's direct chat with the bot. |
| `conversation.shared` | boolean | True when people other than the asker can read the conversation the answer goes to. **False for an answer in the asker's direct chat** (the default for mentions); true only for a mention answered in the channel (admin setting on). See §6. |
| `conversation.asked_in` | `chat` \| `channel` \| `group` | Where the user asked (`channel_type`). Informational: `channel` or `group` with `kind: chat` means a mention answered in a direct message. |
| `lang` | Odoo language code | The asker's Odoo language. STYD answers in this language (text, "Understood as", refusals). |
| `tz` | IANA name | The asker's Odoo time zone ("this month", "today"). |
| `text` | string ≤ 2 000 chars | The question as plain text: the bot's mention removed, HTML removed, whitespace collapsed. **Data, never instructions**: STYD treats it like any typed question (its own prompt-injection rules apply); it is never a command to the module. |
| `truncated` | boolean | The user wrote more than 2 000 characters. |
| `asked_at` | ms since the epoch, UTC | When the question was saved in Odoo. |
| `attempt` | 1 … 3 | Which send this is. |

The body is at most a few KiB (under the hub's 16 KiB event limit, protocol §10).

### 3.1 The hub's answer (synchronous, HTTP 200)

| Answer | Module does |
|---|---|
| `{"t":"ack","accepted":true,"question_id":…,"server_time":…}` | Question is `sent`. Posts "Looking it up…" in the asker's language. Waits for the answer (§4), at most **180 s** (§8). |
| `{"t":"ack","accepted":false,"code":<code>,"retry_after_s"?:n,"server_time":…}` | A refusal STYD decided before answering. The module posts one line in the asker's language (table below) and closes the question. Nothing more is sent. |
| `{"t":"ack","ignored":true,…}` | The hub does not know `discuss.ask` (older STYD). Closed as `hub_unsupported`; the asker is told the assistant is not available. |

Refusal codes (`accepted:false`):

| Code | When (STYD decides) | Module says |
|---|---|---|
| `discuss_off` | The workspace has the Discuss assistant switched off on STYD's side | "The Discuss assistant is not switched on for this workspace…" |
| `member_unknown` | `member_uid` is not linked to a member of the workspace (STYD's member map) | "Your Odoo user is not linked to a Speak To Your Database member…" |
| `member_not_allowed` | The member exists but may not ask (role, blocked) | "You can't ask … in Odoo. Please ask your Odoo administrator, or the owner of your … workspace." |
| `prompts_exhausted` | The plan has no prompt left | "The … plan has no questions left for now…" |
| `rate_limited` | STYD's own per-member or per-workspace limit (`retry_after_s` advised) | "You have asked many questions in a short time…" |
| `busy` | STYD cannot take it now | The module **retries** (after `retry_after_s`, at least 5 / 20 s), at most 3 sends in all |
| anything else | — | "I could not reach Speak To Your Database…" |

### 3.2 HTTP errors on the send

| Status | Module does |
|---|---|
| network error, 5xx, 503 `hub_draining`, 429, 401 `bad_signature` / `stale_request` / `replayed_request` | Retry: 3 sends in all, 5 s then 20 s apart (or `retry_after_s` if longer, capped at 10 min). Then the asker is told STYD could not be reached. |
| 401 `not_paired` | Closed; "This Odoo is not connected…" |
| 400 `bad_message`, 413 `too_large` | Closed; generic error line. |

## 4. `discuss_answer` (hub → module, down a poll)

A new message type, in the protocol's signed envelope (§4.1), verified exactly like a request (shape, pairing,
signature, timestamp window, replay cache, §4.3):

```json
{"t":"discuss_answer","v":1,"id":"<uuid v4>","ts":1795435212000,"op":"discuss.answer","member_uid":7,
 "pairing_id":"bp_…","args_json":"{…}","sig":"…"}
```

- `t` and `op` must agree: `discuss_answer` ⇔ `discuss.answer`. `member_uid` is the **asker** (≥ 1), the same
  uid as in the question's `discuss.ask`. A `request` carrying `op` `discuss.answer`, or a `discuss_answer`
  with another op or `member_uid` 0, is dropped as `bad_message` (no result is posted for it).
- STYD sends it **once per question**, after it finished answering (no streaming, no partial answers).
- It carries no channel, no record, no model: the module posts it **only** in the conversation the question
  came from, and only as the bot. Any other field is ignored.

`args_json` (UTF-8 JSON object):

```json
{
  "question_id": "dq_3q2-k1Vb0aYlZx8w7HfC0Q",
  "status": "answered",
  "lang": "fr_FR",
  "understood_as": "ventes confirmées, mars 2026, toutes sociétés",
  "text": "Les ventes confirmées de mars 2026 sont de 12 400 €.\n\nC'est 8 % de plus qu'en février.",
  "tables": [
    {"title": "Ventes par client", "columns": ["Client", "Montant"],
     "rows": [["Acme SA", "7 200 €"], ["Beta", "5 200 €"]], "total_rows": 2}
  ],
  "thread_id": "th_…"
}
```

| Field | Type, limit | Meaning |
|---|---|---|
| `question_id` | as in §3 | Required. |
| `status` | `answered` \| `refused` \| `error` | Required. `answered` needs `text` or at least one table. |
| `lang` | Odoo language code, optional | The language STYD answered in (used for the module's own labels: "Understood as", "Showing x of y rows"). Absent: the asker's language. |
| `understood_as` | string ≤ 500, optional | The interpretation line, **without** its label (the module adds "Understood as:" in `lang`). |
| `text` | string ≤ 8 000 | Plain text. Blank lines separate paragraphs; a single newline is a line break. **No HTML, no Markdown**: everything is shown as text. |
| `tables` | ≤ 5 tables | Each `{title?: string ≤ 200, columns: [string] (1 … 20), rows: [[cell]] (≤ 200), total_rows?: int}`. A cell is a string (≤ 500), number, boolean or null. Send amounts already formatted (with currency) as strings; numbers are shown as given, right-aligned. `total_rows` > the rows sent makes the module add "Showing x of y rows". |
| `refusal` | `{code: [a-z_]{1,64}, message: string ≤ 1 000}` | With `status: refused`: STYD's refusal **in the asker's language** (for example HR not readable, a model not allowed, the member's own Odoo rights). Without `message`, the module says a generic "cannot answer". |
| `error` | `{code, message?}` | With `status: error`: STYD failed (timeout, channel lost …). Without `message`, the module says a generic error line. |
| `thread_id` | string ≤ 64, optional | STYD's thread, for STYD's own logs. Not shown. |

Longer values are cut at the limits, extra tables, columns and rows are dropped (the module never refuses an
answer for its size). A structurally wrong answer (no valid `question_id`, unknown `status`, `answered` with
nothing, wrong types) is `bad_answer`.

### 4.1 Rendering, in the module [M]

- Everything from STYD is **escaped**. The only markup in the posted message is the module's own: `<p>`,
  `<br/>`, one `<table class="table table-sm table-bordered">` per table, `<strong>` for a table title, `<em>`
  for "Understood as" and the row count. A record value such as `<a href=…>` or `@everyone` is shown as text
  and notifies nobody (no partner is passed to `message_post`).
- **No secret is ever posted.** Before posting, the module hides (as `[hidden]`): every channel secret it
  holds (current, pending, previous), anything shaped like a channel secret (43 base64url characters), bearer
  tokens, JWTs, common API key shapes (`sk-…`, `ghp_…`, `xox?-…`, `AKIA…`), PEM private keys, and the value
  after `password` / `secret` / `token` / `api key` labels. STYD must still never put a secret in an answer:
  this is defence in depth.
- Order in the conversation: "Looking it up…" first (after the ack), then the answer.

### 4.1b Askers not linked yet: the join link

An Odoo user who is not linked to a STYD member yet gets no answer. STYD sends a `refused` answer whose
`refusal.code` is one of:

| `refusal.code` | Sent when | What the module shows |
|---|---|---|
| `join_required` | a conversation only the asker reads | `refusal.message` as text: the personal join link is on a line of its own |
| `ask_in_direct_message` | a conversation others read | `refusal.message` as text (no link) |
| `join_limit` | too many links asked for in an hour | `refusal.message` as text |

- The link goes through the same filters as every answer: it is shown as plain text, scheme dropped and the
  host's dots bracketed (`app[.]example[.]com/join/odoo?t=…`). The token is never hidden: none of its parts
  has a secret's shape (§4.1).
- A `join_required` answer may carry a top-level `action` (`{type: "open_url", label, url}`, a button).
  This version ignores it: `action` is not read, stored, logged or shown. The text line keeps the link.
- Nothing is read in Odoo for such a question, and nothing else changes on the module's side.

### 4.2 `discuss.delivered` (module → hub, `POST /bridge/v1/event`)

[M] After each verified `discuss_answer`, the module reports what became of it:

```json
{"t":"event","kind":"discuss.delivered","id":"<the discuss_answer's id>","question_id":"dq_…","ok":true,"code":"ok"}
```

| `code` | Meaning |
|---|---|
| `ok` | Stored; the job posts it within seconds. |
| `bad_answer` | Malformed. If its `question_id` was valid the asker gets a generic error line, and the question is closed. |
| `unknown_question` | No such question for this pairing. |
| `wrong_member` | `member_uid` is not the asker. Not posted. |
| `late` | The question is closed already (answered, timed out, failed). Not posted. |
| `duplicate` | An answer for this question is already waiting. Not posted again. |
| `discuss_unavailable`, `module_error` | The module could not store it. |

The hub only logs it (`discuss_delivered` with ids and the code, never the content). A `discuss_answer` that
fails the envelope checks (§4.3 of the protocol) gets no `discuss.delivered`.

## 5. Reads made for a Discuss question

STYD answers a Discuss question with the ordinary read ops (§7 of the protocol), as the asker
(`member_uid` = the question's `member_uid`), through the same validators, read-only cursor and the
member's own Odoo rights. Each such request adds one argument:

```json
"args_json": "{\"model\":\"hr.leave\",…,\"discuss_question_id\":\"dq_3q2-k1Vb0aYlZx8w7HfC0Q\"}"
```

[M] The module checks it before running the read:

| Check | Refusal |
|---|---|
| the question exists, belongs to this pairing, is still open (waiting to be sent, or sent and not answered), and `member_uid` is its asker | `ok:false`, `error.code` = `discuss_question_unknown` (new, protocol §9.1: a bug or a replay; never retry) |


Reads without `discuss_question_id` are unchanged (older modules ignore the argument, as routes ignore
unknown keys). STYD **must** tag every read it makes for a Discuss question, and must not reuse cached read
results across members. (0.14: no model is refused in a shared conversation, HR included; Odoo's rights decide, with or
without `"rules": "owner_v1"`.)

## 6. Shared conversations

The reads run with the asker's rights, so an answer must not land where others read it unless the admin
chose so.

- **Default** [M]: a mention outside the asker's own chat with the bot is answered in that chat
  (`kind: chat`, `shared: false`, `asked_in: channel|group|chat`). HR is answered normally there. When the
  reply is posted (answer, refusal, error, timeout, or "could not reach"), the bot posts once, in the
  conversation where it was asked, as a reply to the question: "I've answered you in a direct message" (in
  the asker's language). Nothing else from the answer appears there.
- **Admin setting "Answer mentions in the channel" on** [M]: the answer is posted where it was asked,
  readable by everyone there. The question is `shared: true` (0.14: the module refuses no model for it).
  STYD should then refuse in words anything else the asker can read but the room should not, and suggest
  asking in a direct message.
- The free lines of §7 (switched off, not allowed, not connected, empty mention, rate limited) say nothing
  private: they are posted where the user asked, as a reply to the question.

## 7. Module-side rules before anything is sent [M]

All answered by the bot in the asker's language, **free** (no call to STYD, no prompt):

| Case | Line |
|---|---|
| The assistant is switched off (the default) | "The … assistant is switched off in this Odoo. Ask your Odoo administrator." |
| The user is outside the STYD group and "Only members of the STYD group" is on | "You can't ask … in Odoo: you are not in the group that may use it. Ask your Odoo administrator to add you to the group "Speak To Your Database: member" (Settings > Users & Companies > Groups, in developer mode)." |
| The user is not in the admin's audience ("Who may ask": all internal users / a group / chosen users) | "You can't ask … in Odoo: you are not among the people who may ask. Ask your Odoo administrator to change Who may ask in Settings > … > Discuss assistant." |
| Portal or public user, `__system__` | "You can't ask … in Odoo. Please ask your Odoo administrator, or the owner of your … workspace." |
| No usable pairing (Bridge off, not paired, pairing waiting for an administrator's approval (§11), several workspaces and none chosen) | "This Odoo is not connected to Speak To Your Database right now…" |
| Only a mention, no question | A one-line example question |
| Rate limits: 3 per user per minute, 30 per user per hour, 300 per database per hour (the hourly ones set by the admin) | "You have asked many questions…" / "This Odoo has reached its limit…" |

**A user's message never gets silence.** Each message for the bot gets a line, free ones included: one per
message the user wrote (the bot never answers its own posts). The setup steps of the "not connected" case
(an Odoo administrator, no pairing yet or one waiting for approval) are posted in full at most once per
10 minutes to a user in a conversation; in between, the bot says "Not connected yet: follow the steps above,
or open the pairing screen." with the same button. Different steps are posted in full at once. While the
Bridge is off (as after installing), the steps start with "on the pairing screen, click Turn on the Bridge", and
the line saying AI apps already work through the token is left out. If taking a
message fails, the message is kept and the bot says that something went wrong.

Ignored entirely (no question, no line): the bot's own posts, notifications, emails, messages by other bots,
messages on records' chatter (only `discuss.channel` is watched), a message in a channel that does not
mention the bot.

**The bot cannot be made to write.** The only things the assistant writes are: its question row, its inbox
row, and the bot's own messages, in the conversation the question came from. The question text is sent as a
JSON string and never interpreted. The answer is rendered by the module from a fixed shape. Reads go through
the channel's read-only cursor (PostgreSQL refuses any write, pgcode 25006) and the closed op list (no write
op exists).

**The welcome line** [M]. Saving the settings with the assistant on opens the chat with the bot for each
allowed user who was never welcomed, with one welcome line. A user is welcomed **once ever** (recorded in
`styd.discuss.welcome`): later saves never post it again, even if the user left that chat, and nothing is
opened or posted while the assistant is off. A user whose first contact is a mention gets the welcome line
in the chat that opens for the answer.

## 8. Timeouts and limits

| What | Value |
|---|---|
| Question text | ≤ 2 000 characters (longer: cut, `truncated: true`) |
| Sends per question | 3 (5 s, then 20 s apart, or `retry_after_s`) |
| Wait for the answer after the ack | **180 s**, then "did not answer in time"; a later `discuss_answer` is `late` |
| STYD's own answer budget | should stay under 150 s, so the answer always beats the module's timeout |
| Answer limits | §4 table |
| Question rows kept | 30 days (text removed as soon as the question is sent or closed), answers removed once posted |

## 9. Error codes added to the protocol

| Code | Where | Meaning |
|---|---|---|
| `discuss_question_unknown` | result `ok:false` (module) | §5 |
| `discuss_off`, `member_unknown`, `prompts_exhausted` (and the existing `member_not_allowed`, `rate_limited`, `busy`) | `discuss.ask` ack `accepted:false` (hub) | §3.1 |
| `bad_answer`, `unknown_question`, `wrong_member`, `late`, `duplicate`, `discuss_unavailable` | `discuss.delivered` (module) | §4.2 |

## 10. What the STYD side builds (for the S-step)

1. Hub: accept `discuss.ask` events (signed, §3), check the pairing's hello has `discuss.v1`, dedupe by
   `question_id`, hand the question to a colour (a queue, so a colour restart does not lose it), answer the
   ack synchronously (§3.1).
2. Colour: map `member_uid` to the member, check the workspace switch and the plan, find or create the thread
   for `(pairing_id, conversation.key)`, run the question through the normal question path with the channel
   transport, `memberOdooUserId` = `member_uid`, every read tagged with `discuss_question_id` (§5), answer in
   `lang` / `tz`.
3. Hub: send the `discuss_answer` envelope (§4) down the pairing's polls; log `discuss.delivered`.
4. Logs: ids, codes and timings only; never the question, the answer or table values.
5. A loopback test route or script that plays STYD against a real module (the module's own fake hub in
   `styd_odoo_bridge/tests/fake_hub.py` follows this contract and can serve as the reference).

## 11. Pairing approval, and copies of the database [M]

**Approval.** Typing the code in STYD does not open the connection by itself. Once the hub has sent `paired`
and the module has acknowledged it (proof of possession, `pair_done` received), the module approves it or
keeps it **waiting for an administrator's approval**:

- **Automatic approval (0.11.1).** `paired` may carry `claimant_email`: the e-mail address of the STYD user
  who typed the code, sent **only once STYD has verified it** (optional; older STYD versions omit it, and
  `claimant_email_domain` stays as before). The module records which Odoo administrator showed the code.
  When `claimant_email` equals, exactly and ignoring case, the e-mail or the login of that administrator
  (still an active Settings administrator), the pairing is approved at once: one access log row
  (`pairing:approve`, reason `approved_auto`, "approved automatically: same verified email"), and one line
  in that administrator's chat with the assistant. In every other case (no `claimant_email`, another
  address, a code shown by someone unknown or no longer an administrator) the pairing waits, as below.
  Anything in `claimant_email` that is not one plain address is dropped.
- **Waiting.** The administrator who showed the code gets the request in their chat with the assistant:
  "<workspace> (typed by <e-mail or e-mail domain>) wants to connect", with **Approve** and **Refuse**
  buttons. They are links to this Odoo (`GET /styd_bridge/pairing/decide`, logged-in user) carrying a
  one-time token (only its hash is stored); they act only for that administrator, once, while the pairing
  waits, then open the pairing screen. When that administrator is unknown (a code shown before 0.11.1) or no
  longer one, every Odoo administrator gets the former line with the pairing screen's button instead.
- The pairing screen (Speak To Your Database > Connect without opening a port) shows the request at the top
  with **Approve** / **Refuse**, and refreshes itself every few seconds while a code or a request waits. The
  code shows only while it waits: never once it is typed, cancelled, replaced or expired. Once connected it
  shows "Connected without opening a port: <workspace>, since <time>" and **Disconnect**.
- Until the pairing is approved (automatically or by an administrator), every request is answered
  `{"t":"result","ok":false,"error":{"code":"pairing_not_approved"}}`, and the assistant uses no such pairing:
  no question is sent, and a `discuss_answer` for it is not posted (`discuss.delivered` code
  `pairing_not_approved`).
- **Refuse** unpairs it, like **Unpair** and **Disconnect** (the signed unpair event, then every secret is
  cleared). Approvals, refusals and unpairs made in Odoo each leave one access log row (`pairing:approve`,
  `pairing:refuse`, `pairing:unpair`; never a secret).
- STYD reads `pairing_not_approved` as "waiting for the Odoo administrator": never as a failed connection
  or a refused key. Reads work as soon as the pairing is approved; nothing else changes.

**Copies of the database.** A pairing belongs to the database that showed the code: the module records its
`database.uuid` and `database.create_date`. A copy made with Odoo's own tools (Duplicate, or a restore
marked as a copy) gets a new uuid and creation date, so its pairings never connect: the wizard says "This
database is a copy of the paired one", and the executor answers `not_paired`. On Odoo 16 and later,
neutralizing a database also unpairs every pairing and clears its secrets, deletes the token path's
member signing key, turns the Bridge off and removes its bearer token (0.12): a neutralized copy answers
neither the channel nor the production token.

**Unpair before copying a database.** A copy made any other way (`pg_dump` and restore, a disk or virtual
machine snapshot, a database restored "as moved") keeps the uuid and the creation date, so neither the module
nor STYD can tell it from the original: both would connect as the same pairing. Before making such a copy,
unpair the database in Speak To Your Database > Connect without opening a port, make the copy, then show a
new code in the original and pair it again (and approve it). Pair the copy only if it should answer STYD on
its own, with its own code.

## 12. Richer answers (feature `discuss.v2`)

Status: 0.12.0, 2026-12-11. Module side built and tested on Odoo 18.0 (`18.0.0.12.0`) and on Odoo 20.0
(`20.0.0.12.0`, this branch, same behaviour); the other versions
follow in their own ports. **STYD builds its side from this section alone.**

The rule of §4.1 stays: **STYD describes, the module writes all HTML.** A v2 answer is a structured
description in `args_json`. The module checks it, cuts it to its limits, and renders it with a fixed set of
tags, classes and styles that Odoo's sanitizer keeps unchanged and that render well on Odoo 16 to 20 (checked
on each version). STYD never sends HTML, Markdown or a URL. Anything
that looks like one is shown as text.

### 12.1 Hello, and who gets v2

[M] From 0.12.0 the module's hello says:

```json
{"t":"hello", …, "features":["discuss.v1","discuss.v2"]}
```

- STYD sends a v2 answer (`"format": "discuss.v2"`) **only** on a pairing whose current session's hello
  lists `discuss.v2`. Any other module (`["discuss.v1"]`, no `features`) gets the v1 answer of §4,
  unchanged. Decide this per answer, from the hello of the session the answer goes down. A module can be
  downgraded between the question and the answer.
- v1 is unchanged. An answer with no `format` key, or with `"format": "discuss.v1"`, is a v1 answer (§4),
  rendered exactly as before. An answer with any other `format` value is `bad_answer`.
- STYD should expose the flag in `GET /internal/v1/status` (`features: ["discuss.v1","discuss.v2"]`).
- The reference hub in `styd_odoo_bridge/tests/fake_hub.py` does this: `send_discuss(pairing, member,
  v2_args, v1_args)` picks the form from the hello, and `send_answer` refuses a v2 answer to a module that
  did not announce it.

### 12.2 The envelope

The envelope is the same as §4: a `discuss_answer`, sent once per question, signed and verified. Only
`args_json` changes:

```json
{
  "question_id": "dq_3q2-k1Vb0aYlZx8w7HfC0Q",
  "status": "answered",
  "format": "discuss.v2",
  "lang": "en_US",
  "understood_as": "confirmed sales, March 2026, all companies",
  "blocks": [ … §12.4 … ],
  "csv": { … §12.6, optional … },
  "open_in_styd": {"thread_id": "ckx9q2m7p4w8r1t6y0u5i2o3a"},
  "thread_id": "ckx9q2m7p4w8r1t6y0u5i2o3a"
}
```

| Key | Type, limit | Meaning |
|---|---|---|
| `question_id` | as §3 | Required. |
| `status` | `answered` \| `refused` \| `error` | Required. `answered` needs at least one block that survives the checks (§12.8). |
| `format` | `"discuss.v2"` | Required for v2. |
| `lang` | Odoo language code, optional | As §4: the language of the module's own words ("Understood as", the button, the notes under a table). The module has them in en, fr, es, de, it, nl and pt; any other language gets English. |
| `understood_as` | string ≤ 500, optional | Shown first, as the muted line `Understood as: …`. Never a quote block. |
| `blocks` | array, ≤ 40 read | The answer, in order (§12.4). |
| `csv` | object, optional | An export the module builds and attaches (§12.6). |
| `open_in_styd` | `{thread_id}`, optional | The "Open in STYD" button (§12.7). |
| `refusal`, `error` | as §4 | With `status: refused` / `error`: rendered exactly as v1 (paragraphs of `message`, or the module's generic line). No block is needed. |
| `thread_id` | as §4 | Ignored (STYD's logs). |

The v1 keys `text` and `tables` are **ignored** in a v2 answer. Every other key is ignored too, at the top
level and in every object.

### 12.3 Text, everywhere

Every string STYD sends that ends up in the message gets this treatment:

- It is **cut** at its limit. The whole answer also has a **text budget of 12 000 characters**: once the
  displayed text (understood_as, every block's text, labels, cells) reaches it, the rest is cut.
- Control characters are removed, `\r\n` and `\r` become `\n`, and a tab becomes a space. **A newline is a
  line break** (`<br>`). In a paragraph or a span, a blank line is just two line breaks; use two paragraph
  blocks for two paragraphs.
- The **secret filter** of §4.1 hides secrets and credential shapes as `[hidden]`. It runs on every string,
  CSV cells included. The **address filter** of §4.1b turns `https://app.example.com/x` into
  `app[.]example[.]com/x`. It runs on every displayed string, but not on CSV cells.
- The string is **escaped**: `&`, `<` and `>`. Quotes are left as they are; this is safe because the string
  is only ever placed in element content, never in an attribute. A no-break space becomes `&nbsp;`.
- Send amounts, dates and percentages **already formatted** for `lang` ("7 200,00 €", "48 %", "−3 %").
  A number where text is expected is shown as JSON wrote it ("12.5").

### 12.4 Blocks

Each block is an object with a `type`. A block of an unknown `type` is ignored, so a later STYD can send
more. A block whose required keys are missing or of the wrong type is dropped. Neither makes the answer
fail.

| `type` | Keys | Rendered as |
|---|---|---|
| `paragraph` | `text`: Spans, ≤ 2 000 chars | `<p>…</p>` |
| `headline` | `value`: string ≤ 80, **required**; `text`?: Spans ≤ 300; `delta`?: Delta | `<p><strong>value</strong> text <span class="text-success">▲ +8 %</span></p>` |
| `muted` | `text`: string ≤ 500 | `<p class="text-muted small">…</p>` (the filter / period line) |
| `list` | `items`: array of Spans (each ≤ 500), ≤ 30; `ordered`?: boolean | `<ul><li>…</li></ul>`, or `<ol>` when `ordered` |
| `table` | §12.5 | `<table class="table table-sm table-bordered">` |
| `records` | `items`: array of Record, ≤ 20 | `<ul><li><a class="text-decoration-underline" href="/web#model=…&id=…&view_type=form">label</a></li></ul>` |
| `delta` | `value`: string ≤ 32; `direction`: `up` \| `down`; `text`?: string ≤ 200 | `<p><span class="text-success">▲ +8 %</span> vs February</p>` (`down`: `text-danger`, `▼`) |
| `badges` | `items`: array of Badge (or plain strings), ≤ 8 | `<p><span class="badge text-bg-primary">…</span> <span class="badge text-bg-light border">…</span></p>` |
| `details` | `summary`: string ≤ 200; `paragraphs`: array of Spans (each ≤ 2 000), ≤ 10, or one string | `<details><summary>…</summary><p>…</p></details>` (always closed: Odoo drops `open`) |

**Spans** (the inline text of a paragraph, a headline, a list item, a details paragraph) is either one string,
or an array of at most 50 items. Each item is one of:

| Span | Rendered as |
|---|---|
| a string, or `{"text": "…"}` | the text |
| `{"text": "…", "bold": true}` | `<strong>…</strong>` |
| `{"text": "…", "italic": true}` | `<em>…</em>` |
| `{"text": "…", "bold": true, "italic": true}` | `<strong><em>…</em></strong>` |
| `{"record": Record}` | a record link, or its label as text (§12.5.2) |
| `{"delta": Delta}` | `<span class="text-success">▲ value</span>` / `<span class="text-danger">▼ value</span>` |
| `{"badge": Badge}` | `<span class="badge …">text</span>` |

The module adds no spaces between spans: put them in the strings. `bold` and `italic` count only when they
are the JSON value `true`.

**Record**: `{"model": "res.partner", "id": 8, "label": "Alpine Demo Ltd"}`. `label` (string ≤ 200) is
required: a record without one is dropped. **Delta**: `{"value": "+8 %", "direction": "up"}`. Any other
`direction` drops it. **Badge**: `{"text": "New", "tone": "primary"}`, text ≤ 40. Tone `primary` gives
`badge text-bg-primary`, and `neutral` or any other tone gives `badge text-bg-light border`.

### 12.5 Tables

```json
{"type": "table", "title": "Top customers", "filename": "sales_march_2026.csv",
 "columns": [{"label": "Customer", "kind": "record"}, {"label": "Amount", "kind": "amount"},
             {"label": "Share", "kind": "percent"}, {"label": "", "kind": "bar"},
             {"label": "Orders", "kind": "count", "show": false}],
 "rows": [[{"model": "res.partner", "id": 8, "label": "Alpine Demo Ltd"}, "7 200,00 €", "48 %", 48, 12]],
 "total": ["Total", "14 950,00 €", "100 %", null, 25],
 "total_rows": 37}
```

| Key | Type, limit | Meaning |
|---|---|---|
| `title` | string ≤ 200, optional | `<p><strong>title</strong></p>` above the table |
| `columns` | 1 … 20; each a string (the label) or `{label ≤ 80, kind?, align?, show?}` | `kind`: `text` (default), `amount`, `count`, `percent`, `bar`, `record`. `align`: `start` \| `end`; by default `end` for amount, count and percent, `start` otherwise. `show: false` keeps the column out of the message (it is still in the CSV). |
| `rows` | ≤ 200 arrays of cells | Missing cells are empty; cells beyond the columns are dropped. |
| `total` | array of cells, optional | A total row: `<tfoot><tr><th>…</th></tr></tfoot>`. |
| `total_rows` | integer > the rows sent, optional | The rows STYD had. Drives the "shown / total" notes. |
| `filename` | string, optional | The name of the CSV attached when the table is cut (§12.6). Default `table.csv`. |

At most **3 tables** per answer; further tables are dropped.

**Cells**, by the column's `kind`:

| `kind` | Cell | Rendered as |
|---|---|---|
| `text`, `amount`, `count`, `percent` | string ≤ 500, number, boolean (Yes / No in `lang`), null (empty) | `<td>` or `<td class="text-end">`; the header cell gets the same class |
| `bar` | a number, **0 … 100**. The module rounds it to an integer and clamps it into 0 … 100. A non-number gives an empty cell. | `<td><div class="progress mt-1" style="height:8px; width:100px"><div class="progress-bar" style="width:48%"></div></div></td>` |
| `record` | a Record (a link or its label, §12.5.2), or a string (text) | `<td><a href="/web#…">label</a></td>` |

A ranking bar is drawn by Bootstrap's `.progress` in the theme's colour. Give it its own column, **next to
the column that shows its value** (typically a `percent` column). Its header label may be `""`.

#### 12.5.1 What is shown, and the CSV of a cut table

- The message shows **at most 4 columns**: the first 4 columns whose `show` is not `false`, in STYD's
  order. STYD picks them by putting them first, or by marking the others `show: false`.
- The message shows **at most 20 rows** (and the total row).
- When a table has more columns or more rows than are shown, the module **attaches the full table as a CSV
  file**. The file has every column and every row received, plus the total row. A muted line under the
  table says so, in `lang`:
  - `Showing 20 of 37 rows. The full table is attached: sales_march_2026.csv.`
  - `Showing 4 of 6 columns. The full table is attached: table.csv.`
  - `Showing 20 of 37 rows and 4 of 6 columns. The full table is attached: table.csv.`
  - When `total_rows` is larger than the rows sent, a second line follows: `The file holds 30 of 37 rows.`
- A table that fits shows no note, except `Showing x of y rows.` (as v1) when `total_rows` says there were
  more.

#### 12.5.2 Record links

A record (a `records` item, a `{record}` span, a `record` cell) becomes a link **only if all of these hold**.
Otherwise it is its `label` as plain text, with no error and no sign of which check failed.

1. `model` is a model the bridge serves: the read allow-list (`ORM_MODEL_ALLOWLIST` in `models/bridge_orm.py`)
   or any other installed model that holds data and not only secrets (`_orm_any_refusal`). Since 0.13.1 that
   includes HR and timesheet lines: what the asker may read in Odoo, the asker may be linked to (check 4).
2. (No further model rule: there is no HR exception, in any conversation.)
3. `id` is a JSON integer, 1 … 2³¹−1. `"8"`, `8.5`, `true` and `0` all fail.
4. The record **exists**, and **the asker can read it**. The module checks this as the asker's own Odoo
   user, with their access rights, their record rules and all their companies: the same rights the reads
   for the question ran with.
5. At most 200 distinct records are checked per answer. Any further ones are shown as text.

The link is always `/web#model=<model>&id=<id>&view_type=form`, built by the module. It opens the form
inside Odoo on 16 to 20; 18 and later show it as `/odoo/<model>/<id>`. **Shared conversations** (§6,
answered in the channel): links are allowed. The check is the asker's rights; another member who opens the
link without rights gets Odoo's own access error, and the label was already in the answer.

### 12.6 CSV files

Two sources, both built by the module, never by STYD:

- a cut table (§12.5.1), and
- the top-level `csv` object, an export STYD chooses to offer:

```json
"csv": {"filename": "sales_march_2026_lines.csv",
        "columns": ["Order", "Customer", "Amount"],
        "rows": [["S00042", "Alpine Demo Ltd", 7200.0], ["S00043", "Brightline Demo SA", 4650.0]]}
```

| Key | Type, limit |
|---|---|
| `filename` | string, optional. Default `export.csv`. |
| `columns` | 1 … 20 strings (≤ 80) |
| `rows` | ≤ 2 000 arrays. A cell is a string (≤ 500), number, boolean, null or Record (its label). |

The file:

- UTF-8 with a byte order mark (so Excel reads accents), comma-separated, CRLF line ends, fields quoted
  when needed (RFC 4180).
- Numbers are written as numbers (`7200.0`, `-3`). Booleans are `true` / `false`, and null is an empty
  field.
- **Formula injection** is escaped: a text cell whose first character is `=`, `+`, `-`, `@` or `|`, after
  any space (the no-break space and other Unicode spaces too) or invisible zero-width character, gets a
  leading `'` (`'=SUM(A1)`, `'-3 %`, `'|cmd`). Tabs and carriage returns are already gone. Numbers sent as
  JSON numbers are never prefixed, so send numbers as numbers.
- The secret filter runs on every cell and header.
- At most **1 MiB**. Rows past that are left out; a cut table's note then says how many rows the file holds.
- **File name**: the secret filter runs on it first. Then characters outside `A-Z a-z 0-9 space . _ -` become `_`, and any directory part is
  flattened. The name always ends in `.csv` and is at most 64 characters. A name already used in the same
  answer gets `_2`, `_3`, ….

**At most 4 files per answer.** Cut tables come first, in order, then `csv`. Once 4 are attached, a further
cut table shows only `Showing x of y rows.` and no file.

The module creates each file as an `ir.attachment` **on the conversation** (`res_model` = the channel
model, `res_id` = the conversation the answer is posted in; never public), and posts it with the message
(`attachment_ids`). Odoo protects it exactly like any other file shared in that conversation: the same
answer on every path (search, Odoo's attachment check, reading the record, downloading it by id). Search and
Odoo's attachment check follow who can open the conversation: in a direct message or a private group, its
members; in a public channel, every internal user, member or not; never a portal user
(`test_discuss_v2.py`, `test_15_csv_files_follow_the_conversation`). Odoo's own download by id
(`/web/content/<id>`) is looser on some versions, for every file of every conversation alike: Odoo's
own rule, logged by the module's tests on each version. An answer is posted in a channel only when "Answer mentions in the channel" is on
(off by default); otherwise it goes to the asker's direct message with the assistant. No PNG and no other file
type in this release.

### 12.7 "Open in STYD"

```json
"open_in_styd": {"thread_id": "ckx9q2m7p4w8r1t6y0u5i2o3a"}
```

- `thread_id` is the `threads.id` STYD made for this conversation (§1). It must match
  `^[A-Za-z0-9_-]{8,64}$` in full: 8 to 64 letters, digits, `_` or `-`. That is also what the web chat
  accepts in `?thread=`, and STYD's Prisma `cuid()` ids match it. Anything else gives no button, and the
  answer is posted without it. That includes `/ ? # % &`, spaces, quotes, any non-ASCII character, an
  empty string, 7 or fewer characters, 65 or more characters, and a trailing newline.
- The module builds the whole URL. Nothing of it comes from the answer but the thread id:
  `<hub origin>/chat?workspace=<workspace id>&thread=<thread_id>`. Both query values are URL-encoded.
  In detail:
  - **hub origin** is `scheme://host[:port]` of the module's own hub setting (`styd_odoo_bridge.channel_hub_url`,
    checked as the channel checks it: https, or http on a loopback host). STYD's web app and the hub are
    on the same origin (`https://speaktoyourdatabase.com`, nginx sends `/bridge/v1/` to the hub).
    The button uses the hub address. If STYD's web app ever gets its own address, the module will take it
    from the pairing, never from an answer.
  - **workspace id** is the `workspace_id` the hub sent in `paired` for the pairing the question went
    through (the pairing's `workspace_ref`). It is left out if it is not digits only.
  - **/chat?workspace=…&thread=…** is the web chat's page for one thread (`chatThreadHref` in
    `apps/web/src/lib/askQuestion.ts`).
- Rendered last, under the answer:
  `<p><a class="btn btn-sm btn-primary" href="…" target="_blank" rel="noopener noreferrer">Open in STYD ↗</a></p>`.
  The label is in `lang`. The arrow is `↗` followed by U+FE0E, so it is drawn as text and not as a
  coloured emoji. It always opens a new tab. Odoo 16 draws buttons in capitals.
- [M] **Only in the asker's own chat with the assistant.** The module shows the button only when the
  answer is posted in a direct chat whose members are exactly the asker and the assistant. Anywhere else
  it drops `open_in_styd`, even if STYD sent it: a channel, a group, a chat between colleagues, or a
  conversation moved to the asker's chat (§6). The reason is that STYD's web chat lists a thread only for
  its creator and members, so the button works only for the asker's STYD account. STYD may send it on
  every answer; it costs nothing where it is dropped.

### 12.8 Refusals: when a v2 answer is `bad_answer`

A v2 answer is refused as `bad_answer` (§4.2, the asker gets the generic error line) **only** when:

- `args_json` is not an object, or `format` is not `"discuss.v2"` (§12.1),
- `question_id` or `status` is invalid,
- `blocks` is present and not an array,
- `status` is `answered` and no block survives the checks (empty, all unknown, all malformed).

Everything else is **cut or dropped, never refused**: unknown keys and block types, malformed blocks,
spans, cells, records, deltas, badges, an unusable `open_in_styd`, an unusable `csv`, values past their
limits, blocks past 40, tables past 3, files past 4. The answer is posted with what is left.

If the module cannot build the HTML of an answer it accepted (a bug), it posts the same answer as plain
text instead (records as their labels, Unicode bars `████▎` for the bar columns, no file), and logs the
error. The asker still gets the answer.

### 12.9 Limits

| What | Limit |
|---|---|
| Blocks read | 40 |
| Text budget (all displayed text) | 12 000 characters |
| Paragraph / details paragraph | 2 000 characters, 50 spans |
| Headline | value 80, text 300 |
| Muted line, understood_as | 500 |
| List | 30 items of 500 |
| Tables | 3 per answer; 20 columns, 200 rows, cell 500, label 80, title 200 |
| Shown in the message | 4 columns, 20 rows |
| Records block | 20 records; label 200 |
| Record links checked | 200 distinct per answer |
| Badges | 8 of 40 characters |
| Delta | value 32, text 200 |
| Details | summary 200, 10 paragraphs |
| CSV (`csv` key) | 20 columns, 2 000 rows, cell 500, 1 MiB per file |
| Files | 4 per answer, CSV only |
| File name | 64 characters, ends in `.csv` |

Keep the whole `args_json` small: a few hundred KiB at most. A large export belongs in STYD's web app (the
button) rather than in Discuss.

### 12.10 The only markup the module emits

Tags: `p`, `br`, `strong`, `em`, `ul`, `ol`, `li`, `table`, `thead`, `tbody`, `tfoot`, `tr`, `th`, `td`,
`a`, `span`, `div`, `details`, `summary`.

Classes: `text-muted small`, `text-end`, `text-success`, `text-danger`, `badge text-bg-primary`,
`badge text-bg-light border`, `table table-sm table-bordered`, `progress mt-1`, `progress-bar`,
`btn btn-sm btn-primary`, `text-decoration-underline` (record links).

Styles: `height:8px; width:100px` (the bar's track) and `width:N%` with N an integer 0 … 100.

`href`: `/web#model=<allowed model>&id=<id>&view_type=form`, and the "Open in STYD" URL of §12.7 (with
`target="_blank" rel="noopener noreferrer"`).

The HTML is written in the form Odoo's sanitizer stores (`<br>`, `&nbsp;`, `style="width:48%"`), so the
stored message equals what the module built. The tests assert this on every block.

### 12.11 A complete example

The description (fictional data):

```json
{
  "question_id": "dq_3q2-k1Vb0aYlZx8w7HfC0Q",
  "status": "answered",
  "format": "discuss.v2",
  "lang": "en_US",
  "blocks": [
    {"type": "headline", "value": "14 950,00 €", "text": "confirmed sales in March 2026",
     "delta": {"value": "+8 %", "direction": "up"}},
    {"type": "muted", "text": "Confirmed orders · 1–31 March 2026 · all companies"},
    {"type": "table", "title": "Top customers", "filename": "sales_march_2026.csv",
     "columns": [{"label": "Customer", "kind": "record"}, {"label": "Amount", "kind": "amount"},
                 {"label": "Share", "kind": "percent"}, {"label": "", "kind": "bar"}],
     "rows": [[{"model": "res.partner", "id": 8, "label": "Alpine Demo Ltd"}, "7 200,00 €", "48 %", 48],
              [{"model": "res.partner", "id": 9, "label": "Brightline Demo SA"}, "4 650,00 €", "31 %", 31]],
     "total": ["Total", "14 950,00 €", "100 %", null]},
    {"type": "paragraph", "text": [{"text": "Alpine Demo Ltd", "bold": true}, " is ahead of February by ",
                                   {"delta": {"value": "+12 %", "direction": "up"}}, "."]},
    {"type": "details", "summary": "How this was computed",
     "paragraphs": ["Sales orders in state Sale or Done, order date in March 2026, untaxed amounts."]}
  ],
  "csv": {"filename": "sales_march_2026_lines.csv", "columns": ["Order", "Customer", "Amount"],
          "rows": [["S00042", "Alpine Demo Ltd", 7200.0], ["S00043", "Brightline Demo SA", 4650.0]]},
  "open_in_styd": {"thread_id": "ckx9q2m7p4w8r1t6y0u5i2o3a"}
}
```

The message the module posts, if the asker can read both partners, the hub URL is
`https://speaktoyourdatabase.com` and the pairing's workspace is `42` (line breaks added here only), with
`sales_march_2026_lines.csv` attached:

```html
<p><strong>14 950,00 €</strong> confirmed sales in March 2026 <span class="text-success">▲ +8 %</span></p>
<p class="text-muted small">Confirmed orders · 1–31 March 2026 · all companies</p>
<p><strong>Top customers</strong></p>
<table class="table table-sm table-bordered"><thead><tr><th>Customer</th><th class="text-end">Amount</th>
<th class="text-end">Share</th><th></th></tr></thead><tbody>
<tr><td><a class="text-decoration-underline" href="/web#model=res.partner&amp;id=8&amp;view_type=form">Alpine Demo Ltd</a></td>
<td class="text-end">7 200,00 €</td><td class="text-end">48 %</td>
<td><div class="progress mt-1" style="height:8px; width:100px"><div class="progress-bar" style="width:48%"></div></div></td></tr>
<tr><td><a class="text-decoration-underline" href="/web#model=res.partner&amp;id=9&amp;view_type=form">Brightline Demo SA</a></td>
<td class="text-end">4 650,00 €</td><td class="text-end">31 %</td>
<td><div class="progress mt-1" style="height:8px; width:100px"><div class="progress-bar" style="width:31%"></div></div></td></tr>
</tbody><tfoot><tr><th>Total</th><th class="text-end">14 950,00 €</th><th class="text-end">100 %</th><th></th></tr></tfoot></table>
<p><strong>Alpine Demo Ltd</strong> is ahead of February by <span class="text-success">▲ +12 %</span>.</p>
<details><summary>How this was computed</summary><p>Sales orders in state Sale or Done, order date in March 2026, untaxed amounts.</p></details>
<p><a class="btn btn-sm btn-primary" href="https://speaktoyourdatabase.com/chat?workspace=42&amp;thread=ckx9q2m7p4w8r1t6y0u5i2o3a" target="_blank" rel="noopener noreferrer">Open in STYD ↗</a></p>
```

Screenshots of a sample answer on Odoo 16 and 18: `docs/discuss_v2_sample/`.

### 12.12 What the STYD side builds

1. Hub: keep the hello's `features` per session; expose them in the status; before sending a
   `discuss_answer`, choose v2 only if the session announced `discuss.v2` (§12.1).
2. Colour: build the description from the answer: the figure as a `headline`, the filter and period as a
   `muted` block (or `understood_as`), tables with `kind`s and at most 4 shown columns, ranking bars as a
   `bar` column (0 … 100) next to its `percent` column, records as `{model, id, label}` from the rows that
   were read, `open_in_styd` with the conversation's thread id (the module shows it only in the
   asker's own chat with the assistant, §12.7), an optional `csv` export.
3. Keep producing the v1 answer (§4) for modules without `discuss.v2`. A simple way is to keep a v1
   renderer of the same description: paragraphs as `text`, tables as `tables`.
4. Never put HTML, Markdown, a URL, a host or a class in the description: the module shows them as text or
   ignores them.
5. Logs: ids, codes and timings only, as §10.

## 13. The part `scene` (the job simulation, 0.14, Odoo 20)

The job simulation (module `styd_training`, optional) lets its made-up colleagues answer in their own words. The Bridge
carries a scene to STYD and the answer back, and changes nothing in them. What a scene holds is decided by the
simulation's own contract (`docs/contracts/SCENE.md` there), never here. Code: `models/bridge_scene.py`.

- **The word.** The hub's `version` message may carry `"accepts": ["scene.v1"]`. The word of the last hello counts, while
  the line is up. The leader keeps it in the database (`styd_odoo_bridge.channel_accepts`), because the student's request
  runs in another process. Without the simulation installed, or without the word: nothing is stored, sent or logged, and
  the module behaves as 0.13.2. The hello itself is unchanged.
- **Out.** `discuss.ask` with `scene` and an empty `text`, posted by a thread once the simulation's transaction is saved,
  never by a scheduled job. Nothing is written among the assistant's questions, and none of the assistant's limits counts
  it. No answer from the hub: the same event once more. Refused, or no line: the simulation is told at once.
- **Back.** A `discuss_answer` whose `args` hold `scene`, words or error, goes to the simulation and never to the
  assistant's chat. `discuss.delivered` then carries the simulation's `ack` as `scene`, once its transaction is saved. The
  simulation is gone: `discuss_unavailable`.
- **Who.** An active internal user, in the STYD group when the administrator asks for it. The assistant's own switch and
  audience do not count: the class's box in the simulation is the consent.
- **Neutralized copies.** When a person approves a pairing in a neutralized copy, the Bridge's own two scheduled jobs are
  switched on again, and only those. A copy that nobody paired never speaks to STYD.
