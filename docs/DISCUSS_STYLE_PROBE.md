# Discuss style probe: what an assistant answer can look like on Odoo 16 to 20

Status: probe, 2026-12-10. **No change to the module's behaviour.** Script:
[tools/discuss_probe/](../tools/discuss_probe/README.md) (rerunnable). Raw results per version:
[docs/discuss_probe/](discuss_probe/) (`sent.html`, `stored.html`, `report.json`,
`computed_light.json`, `discuss_light.png`).

Goal: find the message elements that survive Odoo's HTML sanitizer **and** render well in Discuss on
16, 17, 18, 19 and 20, so STYD's Discuss answers can look close to the web chat.

## 1. How the module posts an answer today

- The answer is posted by `styd.discuss.question._post_bot(channel, body, parent=None)`
  (`models/bridge_discuss.py`): `channel.sudo().with_context(styd_discuss_bot_post=True).message_post(
  body=body, author_id=<bot partner>, message_type="comment", subtype_xmlid="mail.mt_comment")`.
  Same code on all five 0.12 branches (`mail.channel` on 16, `discuss.channel` from 17).
- The bot is a partner without a user (`ensure_bot`). The channel override of `message_post` refuses any
  post authored by the bot unless it comes from the module (sudo and the flag).
- `body` is a `Markup` built by `bridge_discuss_text`. Everything from STYD is escaped; the only markup is
  the module's own (`<p>`, `<br/>`, `<table class="table table-sm table-bordered">`, `<strong>`, `<em>`),
  see [DISCUSS_CONTRACT.md §4.1](DISCUSS_CONTRACT.md).
- `mail.message.body` is `fields.Html` with `sanitize`, `sanitize_tags`, `sanitize_attributes`,
  `sanitize_style`, `sanitize_form` on, `strip_style` and `strip_classes` off, on every version
  (`report.json` → `probe.body_field`). So the sanitizer runs at `create`, even for a `Markup` body
  posted with sudo: what the module sends is not what is stored.
- `_post_bot` takes no attachments today.

## 2. What was tested

One message with 16 candidate blocks (fictional data: "Alpine Demo Ltd", etc.), each after a
`[[Exx]]` marker, posted with `_post_bot` exactly, in the admin's direct chat with the bot, on a fresh
database with `mail` + the module from that version's 0.12 branch. Plus one message with a PNG and a
CSV attachment (the same `message_post` call plus `attachment_ids`). Then Discuss is opened in headless
Chromium: screenshot, computed style of every element, and one click on every link.

| Odoo | Image | Module |
|---|---|---|
| 16 | `odoo:16.0-20250909` | `claude/bridge-0-12-port-16-0` (16.0.0.12.0) |
| 17 | `odoo:17.0-20260908` | `claude/bridge-0-12-port-17-0-a3c257` (17.0.0.12.0) |
| 18 | `odoo:18.0-20261015` | `claude/bridge-0-12-port-18-0-fb740f` (18.0.0.12.0) |
| 19 | `odoo:19.0-20260528` | `claude/bridge-0-12-port-19-0` (19.0.0.12.0) |
| 20 | `odoo:20.0-20261112` | `claude/bridge-0-12-20-0-catchup` (20.0.0.12.0) |

Screenshots: [16](discuss_probe/16/discuss_light.png) · [17](discuss_probe/17/discuss_light.png) ·
[18](discuss_probe/18/discuss_light.png) · [19](discuss_probe/19/discuss_light.png) ·
[20](discuss_probe/20/discuss_light.png)

## 3. The sanitizer: almost everything survives

The stored body is the same on 16 to 20 (ids aside). All tags, classes and the tested inline styles
(`text-align`, `width`, `height`, `max-width`) are kept, all text is kept (Unicode bars, ▲▼, `−`, narrow
no-break spaces, `€`). Only these are touched:

| Sent | Stored | Versions |
|---|---|---|
| `<details open>` | `open` removed: always closed | 16–20 |
| `<progress max>` | `max` removed (so `max` = 1) | 16–20 |
| `<meter min max>` | `min`, `max` removed (so 0 … 1) | 16–20 |
| `<div role="progressbar">` | `role` removed | 16–19 (kept on 20) |
| `<blockquote>` | `data-o-mail-quote="1" data-o-mail-quote-node="1"` **added**: Discuss folds it as a quoted reply | 16–20 |
| `style="text-align: right"` | normalised to `text-align:right` (kept) | 16–20 |

`class`, `href` (relative and `https`), `target="_blank"`, `rel`, `data-oe-model`, `data-oe-id`,
`<img src="/web/image/<id>">` are all kept. The sanitizer is not the limit: **rendering is.**

## 4. Element × version matrix

S = survives the sanitizer, R = renders well. ✓ yes, ✗ no, ~ partly (see notes).

| # | Element | 16 | 17 | 18 | 19 | 20 | Notes |
|---|---|---|---|---|---|---|---|
| E01 | `table.table.table-sm.table-bordered`, `thead`/`th`, `tfoot` total | S✓ R✓ | S✓ R✓ | S✓ R✓ | S✓ R✓ | S✓ R✓ | Borders, bold header, padded cells. Full message width. |
| E01 | right-align: `class="text-end"` (BS5) | ✓ | ✓ | ✓ | ✓ | ✓ | 16 already ships Bootstrap 5. |
| E01 | right-align: `style="text-align:right"` | ✓ | ✓ | ✓ | ✓ | ✓ | Works; class is enough. |
| E01 | right-align: `class="text-right"` (BS4) | ✗ | ✗ | ✗ | ✗ | ✗ | Kept but no rule: left-aligned. |
| E02 | `<table>` without class | S✓ R✗ | S✓ R✗ | S✓ R✗ | S✓ R✗ | S✓ R✗ | No borders, no padding: reads as loose text. Always put the class. |
| E03 | `strong`, `em`, `b`, `ul`/`ol`/`li` | ✓ | ✓ | ✓ | ✓ | ✓ | |
| E04 | `p.text-muted.small`, `small.text-muted` | ✓ | ✓ | ✓ | ✓ | ✓ | Muted colour via alpha of the body colour (theme-driven). `small` = 11.4 px on 16, 13 px on 17+ (body 13 / 14). |
| E04 | `small` alone | ~ | ~ | ~ | ~ | ~ | Smaller, not muted. |
| E04 | `p.opacity-75.small` | ✓ | ✓ | ✓ | ✓ | ✓ | Works; `text-muted` is the clearer intent. |
| E05 | link `href="/web#model=M&id=N&view_type=form"` | ✓ in-app | ✓ in-app | ✓ in-app¹ | ✓ in-app¹ | ✓ in-app¹ | Opens the form in the same tab, no reload, breadcrumb back to Discuss. ¹ 18+ rewrites it to `/odoo/M/N`. |
| E05 | link `href="/odoo/M/N"` | ✗ reload | ✗ reload | ✓ in-app | ✓ in-app | ✓ in-app | 16–17 have no `/odoo` route: full page load to a 404. |
| E05 | `a.o_mail_redirect[data-oe-model][data-oe-id]` | ✗ | ~ | ~ | ✗ | ✗ | Drawn as a mention pill. On `res.partner` it **opens a chat with that partner**, not the record. On another model: a form dialog on 17–18, nothing on 16, 19, 20. Avoid. |
| E05 | `a[href="#"][data-oe-model][data-oe-id]` (no class) | ✓ in-app | ✓ in-app | ✓ in-app | ✓ in-app | ✓ in-app | Discuss's own record-link handler; the form opens from Discuss (breadcrumb "Speak To Your Database > record" on 18+). Works, but `href="#"` means no "open in new tab". |
| E06 | badges BS4 `badge-primary`, `badge-pill` | S✓ R✗ | S✓ R✗ | S✓ R✗ | S✓ R✗ | S✓ R✗ | No background: plain small bold text. |
| E07 | badge `text-bg-primary` | ✓ | ✓ | ✓ | ✓ | ✓ | Theme primary, white text. |
| E07 | badge `rounded-pill text-bg-secondary` | ~ | ✓ | ✓ | ✓ | ✓ | On 16 "secondary" is white: an outline-less white pill on a light bubble. |
| E07 | badge `bg-success` (without `text-bg-`) | ✗ | ✗ | ✗ | ✗ | ✗ | Text colour not set: black / grey on green, unreadable on 17. Use `text-bg-*`. |
| E07 | badge `text-bg-light border` | ✓ | ✓ | ✓ | ✓ | ✓ | Neutral tag. |
| E08 | Unicode bars `▇▅▂▁` in a table cell, `span.font-monospace` | ✓ | ✓ | ✓ | ✓ | ✓ | Solid, aligned, body colour (follows the theme). Best ranking bar. |
| E08 | Unicode bars in `<code>` with `<br/>` | ~ | ~ | ~ | ~ | ~ | Pink `code` colour, padding misaligns the names. |
| E09 | `<progress value>` | ✗ | ✗ | ✗ | ✗ | ✗ | `max` stripped: any value ≥ 1 shows full. Browser-native colour. |
| E09 | `<meter value>` (0 … 1) | ~ | ~ | ~ | ~ | ~ | Works only as a 0 … 1 fraction; browser-native green, ignores the theme. |
| E09 | Bootstrap `.progress > .progress-bar` with `style="width:42%"` | ✓ | ✓ | ✓ | ✓ | ✓ | Theme primary bar. Needs an inline width the module computes. |
| E10 | `span.text-success` ▲ / `span.text-danger` ▼ | ✓ | ✓ | ✓ | ✓ | ✓ | The arrow carries the meaning without colour. |
| E10 | `text-body-secondary` (BS 5.3) | ✗ | ✗ | ✗ | ✗ | ✗ | No rule in Odoo's Bootstrap build. |
| E11 | `a.btn.btn-sm.btn-primary[target=_blank][rel=noopener noreferrer]` | ✓ | ✓ | ✓ | ✓ | ✓ | Real button in the theme colour; opens a new tab. 16 draws buttons in capitals ("OPEN IN STYD"). |
| E11 | `btn-secondary`, `btn-outline-primary`, `btn-link` | ✓ | ✓ | ✓ | ✓ | ✓ | All drawn. **Without `target="_blank"` the click leaves Odoo in the same tab** (checked). |
| E12 | Font Awesome `i.fa.fa-*` | ✓ | ✓ | ✓ | ✓ | ✗ | **20 has no Font Awesome glyph** in the backend: the icon is empty (0 px). |
| E12 | Odoo icons `i.oi.oi-*` | ✗ | ✓ | ✓ | ✓ | ✗ | 16 has no `oi`; 20 maps it to a font that draws nothing here. |
| E13 | `<details><summary>` | ✓ | ✓ | ✓ | ✓ | ✓ | Collapsed with a ▶ summary. Always closed (`open` stripped). |
| E14 | `h4`, `h5`, `pre`, `hr` | ✓ | ✓ | ✓ | ✓ | ✓ | `pre` gets a light box. Headings are large for a chat. |
| E14 | `<blockquote>` | ✗ | ✗ | ✗ | ✗ | ✗ | Marked as a quoted reply: hidden behind "Read More" (16–19) / "•••" (20). |
| E15 | inline `<img src="/web/image/<id>" style="max-width:320px">` | ✓ | ✓ | ✓ | ✓ | ✓ | Shown in the bubble (the attachment must be readable by the channel's members). |
| — | PNG attachment (`attachment_ids`) | ✓ | ✓ | ✓ | ✓ | ✓ | Image preview under the message; 16 shows it full size, 17+ as a thumbnail. |
| — | CSV attachment (`attachment_ids`) | ✓ | ✓ | ✓ | ✓ | ✓ | File card with download; 20 also shows the first lines. |

### Dark mode

Not verified, and it cannot be on the official images: Odoo **Community** ships only the hooks of the
dark bundle (`color_scheme=dark` cookie, `web.assets_web_dark`), the dark colour variables are in
`web_enterprise`. With the cookie the page loads `web.assets_web_dark` and looks exactly like light
(checked on 18). The recommended set below uses theme classes only (no colour in the HTML), so it is
re-coloured by Enterprise's dark theme; what is worth checking by eye on Enterprise:

- `table-bordered` borders and the header row,
- `text-muted small` contrast,
- `text-bg-light border` badge (a light pill in a dark bubble: intended, but check it is not glaring),
- the PNG chart: transparent background, mid-tone bars and grey labels (readable on both, by design).

**Steps for the owner** (Odoo 17+ Enterprise, any database with the module and a STYD answer, or a
probe database):

1. Run the probe against an Enterprise image you have: `python tools/discuss_probe/discuss_probe.py 18
   --image 18=<your enterprise image> --dark --keep` (it adds `discuss_dark.png`), **or**
2. open the probe message by hand: `python tools/discuss_probe/discuss_probe.py 18 --keep`, log in at
   `http://127.0.0.1:28990` as `admin` / `admin` (throwaway local database), Discuss → "Speak To Your
   Database", then user menu → **Dark Mode** (Enterprise only); on Community set the cookie
   `color_scheme=dark` in the browser's dev tools and reload (no visible change: expected).
3. `docker rm -f styd-dprobe-odoo-18 styd-dprobe-pg-18; docker volume rm styd-dprobe-vol-18` afterwards.

## 5. Recommended element set (works on all of 16–20)

| Use | Markup the module emits |
|---|---|
| Paragraphs, line breaks | `<p>`, `<br/>` |
| Emphasis | `<strong>`, `<em>` |
| Lists | `<ul>`/`<ol>` + `<li>` |
| Headline figure | `<p><strong>14 950,00 €</strong> …</p>` (no `h4`/`h5`: too large in a chat) |
| Filter / period line | `<p class="text-muted small">Confirmed orders · 1–31 March 2026 · all companies</p>` |
| "Understood as" | the same muted line (never `<blockquote>`) |
| Table | `<table class="table table-sm table-bordered">` + `<thead><tr><th>` + `<tbody>` (+ `<tfoot>` for a total row); ≤ 4 columns |
| Amounts, counts | `<td class="text-end">` (and `<th class="text-end">` over them) |
| Record link (opens in Odoo) | `<a href="/web#model=<model>&amp;id=<id>&amp;view_type=form">Name</a>` |
| Status tag | `<span class="badge text-bg-primary">…</span>` or `<span class="badge text-bg-light border">…</span>` |
| Ranking bar | Unicode `▇▆▅▄▃▂▁` (8 steps) in its own `<td><span class="font-monospace">…</span></td>` next to the value |
| Change vs previous | `<span class="text-success">▲ +8 %</span>` / `<span class="text-danger">▼ −3 %</span>` |
| "Open in STYD" | `<a class="btn btn-sm btn-primary" href="<module-built URL>" target="_blank" rel="noopener noreferrer">Open in STYD</a>` |
| Details (how it was computed, the query) | `<details><summary>…</summary><p>…</p></details>` (always closed) |
| Chart, export | PNG and CSV as **attachments** (`attachment_ids`), not inline |

Not to use: Bootstrap 4 classes (`badge-*`, `text-right`), `bg-*` without `text-bg-*`,
`text-body-secondary`, icon fonts (`fa`, `oi`: use a Unicode `↗` / `→` instead), `<blockquote>`,
`<progress>` / `<meter>`, `o_mail_redirect` mention links, `/odoo/…` URLs (16–17), unclassed
`<table>`, `details[open]`, any inline colour.

### Per-version fallbacks

None of the recommended elements needs one. Optional refinements, if wanted:

| Element | Version | Fallback / refinement |
|---|---|---|
| Record link | 18–20 | `/odoo/<model>/<id>` is the native URL (the `/web#` form is rewritten to it, so this is cosmetic only). |
| Record link | 16–20 | Adding `data-oe-model` + `data-oe-id` to the `/web#` link was not tested; `href="#"` + those attributes alone opens the record from Discuss on all five, but loses "open in new tab". Keep the `href` form. |
| Icon in the button | 16–19 | `fa fa-external-link` works there but **not on 20**: use the text arrow `↗` on every version. |
| Bar as a real bar | 16–20 | `.progress > .progress-bar style="width:N%"` also works everywhere (theme colour) if Unicode bars look too coarse; the module computes `N` (0–100, integer). |
| Neutral pill | 16 | `rounded-pill text-bg-secondary` is white on 16: use `text-bg-light border` everywhere. |
| Button text | 16 | Odoo 16 upper-cases `.btn`: "OPEN IN STYD". Accept, or use `btn-link` there. |

## 6. Security model for the layout work that follows

The next session builds richer answers from this set. The rule stays the one of DISCUSS_CONTRACT.md §4.1:
**STYD describes, the module writes all HTML.**

- STYD sends a **structured description** only, for example: text paragraphs, a headline figure, a
  filter/period line, tables as `{title, columns:[{label, align: "start"|"end", kind: "text"|"amount"|
  "count"|"percent"|"bar"|"record"}], rows}`, a delta as `{value, direction: "up"|"down"}`, records as
  `{model, id, label}`, a details block as `{summary, paragraphs}`, attachments as `{kind: "csv", columns,
  rows}`.
- **Never raw HTML, never Markdown, never a URL** from STYD. Every string is escaped by the module.
  Unknown keys are ignored, values out of range are cut (as today).
- **Record links are built by the module**: it accepts `model` only from an allow-list (the models the
  read ops already allow), `id` as a positive integer, checks the record exists **and that the asker can
  read it** (`with_user(asker)`, `check_access` / `exists()`), and builds
  `/web#model=<model>&id=<id>&view_type=form` itself. A record that fails any check is shown as plain
  text. In a shared conversation (a mention answered in the channel), the link is checked against the
  asker's rights but read by everyone there: other members only see the label (already part of the answer)
  and get Odoo's own access error if they click without rights. Never link HR models there (as §5 of the
  contract already refuses HR reads in shared conversations).
- **The "Open in STYD" URL is built by the module** from the pairing's own hub base URL (what the module
  already trusts) and an opaque thread id that must match a strict pattern (`th_[A-Za-z0-9_-]{1,60}`). No
  host, path or query from STYD. `target="_blank" rel="noopener noreferrer"` always.
- **Classes, styles and tags come from a fixed list in the module** (section 5). The only computed inline
  style, if `.progress` bars are used, is `width:<0–100>%` from an integer the module clamps.
- **Attachments are generated by the module** (CSV from the rows it received, escaped against formula
  injection: a cell starting with `= + - @` gets a leading `'`; a PNG, if any, drawn by the module from
  numbers). They are created on the conversation (`res_model` = the channel, `res_id` = its id), so only
  its members can read them. `_post_bot` needs an `attachment_ids` passthrough for this.
- The secret filter of §4.1 runs on every string before the HTML is built, attachments included.
- The sanitizer stays on (it is not ours to switch off): the module's HTML must already be in the
  recommended set, so what is stored equals what was built — a test can assert `stored == sent`.

## 7. Open questions for the owner

1. **Dark mode**: do you have an Enterprise image or instance (17+) to run the `--dark` pass, or to look at
   the probe message by hand? Community cannot show it.
2. **"Open in STYD"**: which URL should it open (the thread in the web app?), and is the pairing's hub URL
   the right base for it, or does STYD's web app live on another host the module should know?
3. **Attachments**: should the module build the CSV (and a PNG chart) from the table rows, or only a CSV?
   A PNG needs drawing code in the module (Pillow is in every Odoo image) and a chart spec from STYD.
4. **Wide tables**: the web chat can show more than 4 columns. In Discuss, keep the first 4 and attach the
   rest as CSV, or let STYD choose the 4 columns?
5. **Feature flag**: richer answers mean a new `args_json` shape. A `discuss.v2` hello feature (STYD sends
   the structured form only to modules that announce it), or extend v1 with optional keys?
6. **Record links in shared conversations**: allowed (name already visible in the answer), or text only
   when the answer is posted in a channel?
