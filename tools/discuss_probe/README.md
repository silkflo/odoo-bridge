# Discuss style probe

Finds which message elements survive Odoo's HTML sanitizer and how they render in Discuss, on
Odoo 16 to 20. A probe only: it changes nothing in `styd_odoo_bridge`. Results and the matrix are in
[docs/DISCUSS_STYLE_PROBE.md](../../docs/DISCUSS_STYLE_PROBE.md).

```
python tools/discuss_probe/discuss_probe.py                  # 16 17 18 19 20, one after the other
python tools/discuss_probe/discuss_probe.py 18 --keep        # one version, keep its containers
python tools/discuss_probe/discuss_probe.py 17 --no-screens  # sanitizer only, no browser
python tools/discuss_probe/discuss_probe.py 18 --image 18=odoo:18.0 --ref 18=origin/18.0
```

Needs Docker, git and Python 3.8+. Screenshots need Playwright (`pip install playwright`,
`playwright install chromium`); without it the sanitizer part still runs.

For each version it takes the module from that version's 0.12 branch (`git archive`, nothing is
checked out), starts PostgreSQL and a fresh database with `mail` and the module, and in an
`odoo shell`:

- creates three fictional partners, a PNG chart and a CSV attachment,
- posts the probe message with `styd.discuss.question._post_bot(chat, Markup(body))`, the module's
  own answer path, in the admin's direct chat with the bot,
- posts one more message with the two attachments (the same `message_post` call plus
  `attachment_ids`: `_post_bot` takes no attachments today),
- prints the stored bodies and the `mail.message.body` field's sanitizer options.

Then it serves Odoo on `127.0.0.1:28990`, opens the chat in headless Chromium, takes a screenshot,
dumps the computed style of every element of the message, and clicks each record link and the
"Open in STYD" button once (in-app or not, reload or not, new tab or not). Everything it started is
removed at the end (`--keep` keeps it).

`--dark` adds a pass with the `color_scheme=dark` cookie. Odoo Community ships no dark colour
variables (they are in `web_enterprise`), so on the official images that pass looks exactly like
light; it is only useful with an Enterprise image.

Output, per version, in `docs/discuss_probe/<version>/`:

| File | What |
|---|---|
| `sent.html` | The body given to `_post_bot` (placeholders filled) |
| `stored.html` | `mail.message.body` after the sanitizer |
| `report.json` | Versions and refs, the per-element sanitizer diff (`removed` / `added` tags, attributes, classes, styles), link click results |
| `computed_light.json` | Computed style of every element in the rendered message |
| `discuss_light.png` | The two messages as Discuss shows them |
| `docker.log` | Install and shell output |

The candidate elements are in `elements.py` (each one after a `[[Exx]]` marker paragraph, which is
how the stored body is cut back into per-element segments).
