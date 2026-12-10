"""The candidate elements of the Discuss style probe (fictional data only).

Each element is (code, title, html). The html may hold placeholders that the
Odoo shell side fills once the records exist:

    {P1} {P2} {P3}   ids of three fictional partners the probe creates
    {C1}             id of a country (Belgium, base data): a non-partner record
    {IMG}            id of the PNG attachment (inline image test)

Each element is preceded in the message by a marker paragraph "[[E01]] title",
which survives any sanitizer (plain text), so the stored body can be cut back
into one segment per element and compared with what was sent.

No colour is hard-coded anywhere: only Bootstrap / Odoo theme classes, which
Odoo's dark bundle (17+, and 16's dark assets) re-colours.
"""

BAR_ROWS = [
    ("Alpine Demo Ltd", 42, "▇" * 8),
    ("Brightline Demo SA", 27, "▇" * 5 + "▅"),
    ("Cobalt Demo GmbH", 18, "▇" * 3 + "▂"),
    ("Dunes Demo BV", 13, "▇" * 2 + "▁"),
]

ELEMENTS = [
    ("E01", "Table, Bootstrap classes, header row, right-aligned amounts (3 methods)",
     '<table class="table table-sm table-bordered">'
     "<thead><tr><th>Customer</th>"
     '<th class="text-end">Orders (class text-end, BS5)</th>'
     '<th style="text-align: right">Amount (style text-align)</th>'
     '<th class="text-right">Share (class text-right, BS4)</th></tr></thead>'
     "<tbody>"
     '<tr><td>Alpine Demo Ltd</td><td class="text-end">12</td>'
     '<td style="text-align: right">7 200,00 €</td><td class="text-right">42 %</td></tr>'
     '<tr><td>Brightline Demo SA</td><td class="text-end">8</td>'
     '<td style="text-align: right">4 650,00 €</td><td class="text-right">27 %</td></tr>'
     '<tr><td>Cobalt Demo GmbH</td><td class="text-end">5</td>'
     '<td style="text-align: right">3 100,00 €</td><td class="text-right">18 %</td></tr>'
     "</tbody>"
     '<tfoot><tr><th>Total</th><th class="text-end">25</th>'
     '<th style="text-align: right">14 950,00 €</th><th class="text-right">87 %</th></tr></tfoot>'
     "</table>"),

    ("E02", "Table, no class at all (Discuss default look)",
     "<table><thead><tr><th>Product</th><th>Qty</th></tr></thead>"
     "<tbody><tr><td>Demo Desk</td><td>14</td></tr><tr><td>Demo Chair</td><td>9</td></tr></tbody></table>"),

    ("E03", "Bold, italic, bullet and numbered lists",
     "<p><strong>Confirmed sales, March 2026: 14 950,00 €</strong>, <em>8 % more than February</em>.</p>"
     "<ul><li>Alpine Demo Ltd leads with <b>42 %</b></li><li>Two new customers</li></ul>"
     "<ol><li>First step</li><li>Second step</li></ol>"),

    ("E04", "Muted / small text (filter and period line), 4 forms",
     '<p class="text-muted small">a) p.text-muted.small: Confirmed orders · 1–31 March 2026 · all companies</p>'
     '<p><small class="text-muted">b) small.text-muted: Confirmed orders · 1–31 March 2026</small></p>'
     '<p><small>c) small alone: Confirmed orders · 1–31 March 2026</small></p>'
     '<p class="opacity-75 small">d) p.opacity-75.small (BS5): Confirmed orders · 1–31 March 2026</p>'),

    ("E05", "Record links (fictional partners), 4 forms",
     '<p>a) /web# URL: <a href="/web#model=res.partner&amp;id={P1}&amp;view_type=form">Alpine Demo Ltd</a></p>'
     '<p>b) /odoo/ URL (18+): <a href="/odoo/res.partner/{P1}">Alpine Demo Ltd</a></p>'
     '<p>c) Odoo mention form (data-oe-model / data-oe-id, o_mail_redirect): '
     '<a href="/web#model=res.partner&amp;id={P2}" class="o_mail_redirect" data-oe-model="res.partner" '
     'data-oe-id="{P2}">Brightline Demo SA</a></p>'
     '<p>d) data-oe only, href="#": <a href="#" data-oe-model="res.partner" data-oe-id="{P3}">Cobalt Demo GmbH</a></p>'),

    ("E05b", "Record links on a non-partner model (res.country), 3 forms",
     '<p>a) /web# URL: <a href="/web#model=res.country&amp;id={C1}&amp;view_type=form">Belgium</a></p>'
     '<p>b) /odoo/ URL (18+): <a href="/odoo/res.country/{C1}">Belgium</a></p>'
     '<p>c) data-oe-model / data-oe-id, o_mail_redirect: <a href="/web#model=res.country&amp;id={C1}" '
     'class="o_mail_redirect" data-oe-model="res.country" data-oe-id="{C1}">Belgium</a></p>'),

    ("E06", "Badges, Bootstrap 4 classes",
     '<p><span class="badge badge-primary">badge-primary</span> '
     '<span class="badge badge-pill badge-secondary">badge-pill badge-secondary</span> '
     '<span class="badge badge-success">badge-success</span></p>'),

    ("E07", "Badges, Bootstrap 5 classes",
     '<p><span class="badge text-bg-primary">text-bg-primary</span> '
     '<span class="badge rounded-pill text-bg-secondary">rounded-pill text-bg-secondary</span> '
     '<span class="badge bg-success">bg-success</span> '
     '<span class="badge text-bg-light border">text-bg-light border</span></p>'),

    ("E08", "Unicode text bars for a ranking",
     "<table class=\"table table-sm\"><tbody>"
     + "".join('<tr><td>%s</td><td><span class="font-monospace">%s</span></td><td class="text-end">%d %%</td></tr>'
               % (name, bar, pct) for name, pct, bar in BAR_ROWS)
     + "</tbody></table>"
     "<p>Plain text, no table, <code>code</code>-wrapped:<br/>"
     + "<br/>".join("<code>%s</code> %s %d %%" % (bar.ljust(8, " "), name, pct) for name, pct, bar in BAR_ROWS)
     + "</p>"),

    ("E09", "Native bars: progress, meter, Bootstrap .progress",
     '<p>progress: <progress value="42" max="100">42 %</progress> '
     'meter: <meter value="0.42" min="0" max="1">42 %</meter></p>'
     '<div class="progress" style="height: 8px; width: 240px"><div class="progress-bar" role="progressbar" '
     'style="width: 42%"></div></div>'),

    ("E10", "Deltas with theme colour classes (no hard-coded colour)",
     '<p><span class="text-success">▲ +8 %</span> vs February · '
     '<span class="text-danger">▼ −3 %</span> vs last year · '
     '<span class="text-body-secondary">(text-body-secondary, BS5.3)</span></p>'),

    ("E11", "\"Open in STYD\" button-style link (external, fictional host)",
     '<p><a class="btn btn-sm btn-primary" href="https://styd.example/t/th_demo" target="_blank" '
     'rel="noopener noreferrer">Open in STYD</a> '
     '<a class="btn btn-sm btn-secondary" href="https://styd.example/t/th_demo" target="_blank">btn-secondary</a> '
     '<a class="btn btn-sm btn-outline-primary" href="https://styd.example/t/th_demo">btn-outline-primary</a> '
     '<a class="btn btn-link" href="https://styd.example/t/th_demo">btn-link</a></p>'),

    ("E12", "Icons: Font Awesome 4 and Odoo oi icons",
     '<p><i class="fa fa-external-link" title="fa"></i> fa fa-external-link · '
     '<span class="fa fa-table"></span> span.fa fa-table · '
     '<i class="oi oi-arrow-right"></i> oi oi-arrow-right (17+)</p>'),

    ("E13", "Collapsible section (details / summary)",
     "<details><summary>How this was computed (closed by default)</summary>"
     "<p>Confirmed sale orders, 1–31 March 2026, all companies, amounts excl. tax.</p></details>"
     "<details open=\"open\"><summary>Open by default</summary><p>Second collapsible, open attribute.</p></details>"),

    ("E14", "Headings, quote, code block, rule",
     "<h4>h4 heading</h4><h5>h5 heading</h5>"
     "<blockquote>blockquote: Understood as confirmed sales, March 2026</blockquote>"
     "<pre>pre: SELECT 1  -- fictional</pre><hr/><p>after hr</p>"),

    ("E15", "Inline image from an attachment (/web/image/<id>)",
     '<p><img src="/web/image/{IMG}" alt="Sales by customer (fictional)" style="max-width: 320px"/></p>'),
]


def marker(code, title):
    return "<p>[[%s]] <strong>%s</strong></p>" % (code, title.replace("<", "&lt;").replace(">", "&gt;"))


def build_body():
    """The whole probe message, with placeholders."""
    head = ("<p><strong>STYD Discuss style probe</strong> (fictional data). "
            "Each block below is one candidate element.</p>")
    return head + "".join(marker(c, t) + html for c, t, html in ELEMENTS)
