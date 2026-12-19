"""discuss.v2: STYD describes the answer, the module writes every byte of HTML
(docs/DISCUSS_CONTRACT.md section 12)."""

import csv
import io
import logging
import re
from unittest.mock import patch

from markupsafe import Markup

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.styd_odoo_bridge.models import bridge_channel as channel_mod
from odoo.addons.styd_odoo_bridge.models import bridge_channel_protocol as proto
from odoo.addons.styd_odoo_bridge.models import bridge_discuss as discuss
from odoo.addons.styd_odoo_bridge.models import bridge_discuss_text as text_mod
from odoo.addons.styd_odoo_bridge.models import bridge_discuss_v2 as v2
from odoo.addons.styd_odoo_bridge.models.bridge_orm import ORM_MODEL_ALLOWLIST

from .channel_common import GROUPS
from .test_discuss import CHANNEL, DiscussCase

_logger = logging.getLogger(__name__)

THREAD = "c" + "k3x9q2m7p4w8r1t6y0u5i2o3"  # a Prisma cuid (v1): "c" + 24 base36
NASTY = "<script>alert(1)</script> & \"q\" 'a' \xa0nbsp\x00\x07  \U0001F600 &amp; <b>x</b>\r\nline2"


def blocks_of_every_kind(text=NASTY, partner=None):
    rec = {"model": "res.partner", "id": partner.id if partner else 1, "label": text}
    return [
        {"type": "headline", "value": text, "text": [text, {"text": text, "bold": True}],
         "delta": {"value": text, "direction": "up"}},
        {"type": "muted", "text": text},
        {"type": "paragraph", "text": [text, {"text": text, "italic": True}, {"text": text, "bold": True, "italic": True},
                                       {"record": rec}, {"delta": {"value": text, "direction": "down"}},
                                       {"badge": {"text": text, "tone": "primary"}}]},
        {"type": "list", "items": [text, [text, {"text": text, "bold": True}]]},
        {"type": "list", "ordered": True, "items": [text]},
        {"type": "table", "title": text,
         "columns": [{"label": text, "kind": "record"}, {"label": text, "kind": "amount"},
                     {"label": text, "kind": "percent"}, {"label": text, "kind": "bar"}],
         "rows": [[rec, text, text, 42], [text, 12.5, None, 7]], "total": [text, text, True, None]},
        {"type": "records", "items": [rec]},
        {"type": "delta", "value": text, "direction": "down", "text": text},
        {"type": "badges", "items": [{"text": text, "tone": "primary"}, {"text": text, "tone": "neutral"}, text]},
        {"type": "details", "summary": text, "paragraphs": [text, [text, {"text": text, "bold": True}]]},
    ]


class V2Case(DiscussCase):
    def setUp(self):
        super().setUp()
        self.patch(discuss, "BURST_USER_PER_MINUTE", 100)  # several questions per test
        self.row.workspace_ref = "42"
        Partner = self.env["res.partner"].sudo()
        self.p1 = Partner.create({"name": "Alpine Demo Ltd", "is_company": True})
        self.p2 = Partner.create({"name": "Brightline Demo SA", "is_company": True})
        self.other_company = self.env["res.company"].sudo().create({"name": "STYD other company"})
        self.hidden = Partner.create({"name": "Hidden Demo BV", "is_company": True,
                                      "company_id": self.other_company.id})

    def sent_question(self, user=None, text="Ventes de mars ?"):
        user = user or self.asker
        chat = self.dm(user)
        self.ask(user, chat, text)
        self.run_job()
        return self.Question.search([("channel_id", "=", chat.id)], order="id desc", limit=1), chat

    def v2_args(self, question, blocks=None, **extra):
        args = {"question_id": question.question_id, "status": "answered", "format": "discuss.v2", "lang": "en_US",
                "blocks": blocks if blocks is not None else [{"type": "paragraph", "text": "Sales: 12 400 €."}]}
        args.update(extra)
        return args

    def post_v2(self, question, args):
        """Deliver and post ``args``; returns (message, the body the module built, its files)."""
        self.assertEqual(self.deliver(question, args), "ok")
        answer = v2.validate(args)
        if not question._v2_own_chat(question.channel_id):
            answer = dict(answer, open_in_styd=None)  # as _post_v2: the button only in the asker's own chat
        links = self.Question._v2_readable(question.user_id, v2.record_refs(answer, ORM_MODEL_ALLOWLIST))
        origin, workspace = question._v2_styd_target()
        built, files = v2.render(answer, question.lang, self.Question._known_secrets(), links, origin, workspace)
        self.run_job()
        self.assertEqual(question.state, "done")
        channel = question.channel_id
        message = self.env["mail.message"].sudo().search(
            [("model", "=", "mail.channel"), ("res_id", "=", channel.id), ("author_id", "=", self.bot.id)],
            order="id desc", limit=1)
        return message, built, files

    def assertStoredAsBuilt(self, message, built):
        self.assertEqual(str(message.body), str(built), "the sanitizer changed nothing")


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestDiscussV2Render(V2Case):
    def test_01_each_block_renders_the_recommended_markup(self):
        q, chat = self.sent_question()
        url = self.hub.url + "/chat?workspace=42&amp;thread=" + THREAD
        cases = [
            ({"type": "paragraph", "text": ["Sales ", {"text": "rose", "bold": True}, " in ",
                                            {"text": "March", "italic": True}, ".\nSee below."]},
             '<p>Sales <strong>rose</strong> in <em>March</em>.<br>See below.</p>'),
            ({"type": "headline", "value": "14\xa0950,00 €", "text": "confirmed sales",
              "delta": {"value": "+8 %", "direction": "up"}},
             '<p><strong>14\xa0950,00 €</strong> confirmed sales <span class="text-success">▲ +8 %</span></p>'),
            ({"type": "muted", "text": "Confirmed orders · 1–31 March 2026 · all companies"},
             '<p class="text-muted small">Confirmed orders · 1–31 March 2026 · all companies</p>'),
            ({"type": "list", "items": ["One", [{"text": "Two", "bold": True}]]},
             '<ul><li>One</li><li><strong>Two</strong></li></ul>'),
            ({"type": "list", "ordered": True, "items": ["First", "Second"]},
             '<ol><li>First</li><li>Second</li></ol>'),
            ({"type": "delta", "value": "−3 %", "direction": "down", "text": "vs last year"},
             '<p><span class="text-danger">▼ −3 %</span> vs last year</p>'),
            ({"type": "badges", "items": [{"text": "New", "tone": "primary"}, {"text": "Draft", "tone": "neutral"},
                                          {"text": "Other", "tone": "bg-danger"}]},
             '<p><span class="badge badge-primary">New</span> <span class="badge badge-light border">Draft</span>'
             ' <span class="badge badge-light border">Other</span></p>'),
            ({"type": "details", "summary": "How it was computed", "paragraphs": ["Confirmed orders.", "No taxes."]},
             '<details><summary>How it was computed</summary><p>Confirmed orders.</p><p>No taxes.</p></details>'),
            ({"type": "records", "items": [{"model": "res.partner", "id": self.p1.id, "label": "Alpine"}]},
             '<ul><li><a style="text-decoration:underline" href="/web#model=res.partner&amp;id=%d&amp;view_type=form">Alpine</a></li></ul>' % self.p1.id),
            ({"type": "table", "title": "By customer",
              "columns": [{"label": "Customer", "kind": "record"}, {"label": "Amount", "kind": "amount"},
                          {"label": "Share", "kind": "percent"}, {"label": "", "kind": "bar"}],
              "rows": [[{"model": "res.partner", "id": self.p1.id, "label": "Alpine"}, "7 200 €", "42 %", 42]],
              "total": ["Total", "7 200 €", "100 %", None]},
             '<p><strong>By customer</strong></p><table class="table table-sm table-bordered"><thead><tr>'
             '<th>Customer</th><th class="text-right">Amount</th><th class="text-right">Share</th><th></th></tr></thead>'
             '<tbody><tr><td><a style="text-decoration:underline" href="/web#model=res.partner&amp;id=%d&amp;view_type=form">Alpine</a></td>'
             '<td class="text-right">7 200 €</td><td class="text-right">42 %%</td><td><div class="progress mt-1" '
             'style="height:8px; width:100px"><div class="progress-bar" style="width:42%%"></div></div></td></tr>'
             '</tbody><tfoot><tr><th>Total</th><th class="text-right">7 200 €</th><th class="text-right">100 %%</th>'
             '<th></th></tr></tfoot></table>' % self.p1.id),
        ]
        for block, expected in cases:
            with self.subTest(block=block["type"]):
                answer = v2.validate(self.v2_args(q, [block]))
                links = self.Question._v2_readable(self.asker, v2.record_refs(answer, ORM_MODEL_ALLOWLIST))
                body, files = v2.render(answer, "en_US", links=links)
                self.assertEqual(str(body), expected)
                self.assertEqual(files, [])
        # understood_as is the muted line; "Open in STYD" the button, last
        answer = v2.validate(self.v2_args(q, understood_as="sales, March", open_in_styd={"thread_id": THREAD}))
        body, _files = v2.render(answer, "fr_FR", origin=self.hub.url, workspace="42")
        self.assertEqual(str(body), '<p class="text-muted small">Understood as: sales, March</p>'
                                    '<p>Sales: 12 400 €.</p>'
                                    '<p><a class="btn btn-sm btn-primary" href="%s" target="_blank" '
                                    'rel="noopener noreferrer">Open in STYD \u2197\ufe0e</a></p>' % url)

    def test_02_stored_equals_built(self):
        """One answer with every block, posted for real: the stored body is what was built."""
        q, chat = self.sent_question()
        blocks = blocks_of_every_kind("Alpine Demo Ltd · 7\xa0200,00 € «ok» \"q\" 'a' & <b>", self.p1)
        message, built, _files = self.post_v2(q, self.v2_args(q, blocks, understood_as="sales «March»",
                                                              open_in_styd={"thread_id": THREAD}))
        self.assertStoredAsBuilt(message, built)
        self.assertIn("progress-bar", str(message.body))
        self.assertIn("btn btn-sm btn-primary", str(message.body))
        self.assertIn('<a style="text-decoration:underline" href="/web#model=res.partner&amp;id=%d&amp;view_type=form"'
                      % self.p1.id, str(message.body))

    def test_03_every_string_is_escaped(self):
        q, chat = self.sent_question()
        message, built, files = self.post_v2(q, self.v2_args(q, blocks_of_every_kind(NASTY, self.p1),
                                                              understood_as=NASTY))
        self.assertStoredAsBuilt(message, built)
        body = str(message.body)
        self.assertNotIn("<script", body)
        self.assertNotIn("<b>", body)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", body)
        self.assertIn("&amp;amp;", body, "an entity from STYD is text, shown as typed")
        self.assertNotIn("\x00", body)
        self.assertNotIn("\x07", body)
        # Only the fixed tags, classes and styles of the module.
        tags = set(re.findall(r"<([a-z0-9]+)", body))
        self.assertLessEqual(tags, {"p", "br", "strong", "em", "ul", "ol", "li", "table", "thead", "tbody", "tfoot",
                                    "tr", "th", "td", "a", "span", "div", "details", "summary"})
        # Odoo 15: the Bootstrap 4 classes, and the record links' underline as a style.
        classes = set(re.findall(r'class="([^"]*)"', body))
        self.assertLessEqual(classes, {"text-muted small", "text-right", "text-success", "text-danger",
                                       "badge badge-primary", "badge badge-light border",
                                       "table table-sm table-bordered", "progress mt-1", "progress-bar",
                                       "btn btn-sm btn-primary"})
        styles = set(re.findall(r'style="([^"]*)"', body))
        self.assertTrue(all(s in ("height:8px; width:100px", "text-decoration:underline")
                            or re.match(r"^width:\d{1,3}%$", s) for s in styles), styles)
        hrefs = re.findall(r'href="([^"]*)"', body)
        self.assertTrue(all(h.startswith("/web#model=res.partner&amp;id=") for h in hrefs), hrefs)

    def test_04_secret_filter_on_every_text_and_the_csv(self):
        q, chat = self.sent_question()
        secret = self.row.secret
        leak = "k %s Bearer abcdefghijklmnop123 password = hunter2 sk-live-ABCDEFGHIJKLMNOPQRST %s" % (
            secret, "B" * 43)
        blocks = blocks_of_every_kind(leak, self.p1)
        blocks.append({"type": "table", "columns": ["a", "b", "c", "d", "e"], "rows": [[leak] * 5],
                       "filename": "t %s.csv" % secret})
        message, built, files = self.post_v2(q, self.v2_args(
            q, blocks, understood_as=leak, csv={"filename": "x " + "C" * 43, "columns": [leak], "rows": [[leak]]}))
        self.assertStoredAsBuilt(message, built)
        self.assertEqual(sorted(message.attachment_ids.mapped("name")), ["t _hidden.csv", "x _hidden.csv"])
        texts = [str(message.body)] + [a.raw.decode("utf-8") for a in message.attachment_ids]
        for text in texts:
            for leaked in (secret, "abcdefghijklmnop123", "hunter2", "ABCDEFGHIJKLMNOPQRST", "B" * 43):
                self.assertNotIn(leaked, text)
            self.assertIn("[hidden]", text)

    def test_05_progress_width_is_clamped(self):
        q, _chat = self.sent_question()
        answer = v2.validate(self.v2_args(q, [{"type": "table", "columns": [{"label": "x", "kind": "bar"}],
                                               "rows": [[-5], [140], [42.6], ["50"], [True], [None], [float("nan")],
                                                        [1e300]]}]))
        body = str(v2.render(answer, "en_US")[0])
        widths = re.findall(r'class="progress-bar" style="width:(\d+)%"', body)
        self.assertEqual(widths, ["0", "100", "43", "100"])
        self.assertEqual(body.count("<td></td>"), 4, "a bar that is not a number is an empty cell")

    def test_06_wide_or_long_tables_attach_the_csv(self):
        q, chat = self.sent_question()
        cols = [{"label": "Customer"}, {"label": "Orders", "kind": "count"}, {"label": "Amount", "kind": "amount"},
                {"label": "Internal", "show": False}, {"label": "Share", "kind": "percent"},
                {"label": "City"}]
        rows = [["Customer %d" % i, i, "%d €" % (i * 10), "note %d" % i, "%d %%" % i, "=HYPERLINK(\"x\")"]
                for i in range(1, 31)]
        message, built, files = self.post_v2(q, self.v2_args(q, [
            {"type": "table", "filename": "sales by customer.csv", "columns": cols, "rows": rows,
             "total": ["Total", 465, "4 650 €", "", "100 %", ""]}]))
        self.assertStoredAsBuilt(message, built)
        body = str(message.body)
        head = re.search(r"<thead>(.*?)</thead>", body).group(1)
        self.assertEqual(re.findall(r"<th[^>]*>([^<]*)</th>", head), ["Customer", "Orders", "Amount", "Share"],
                         "the first 4 columns STYD shows, never the hidden one")
        self.assertEqual(body.count("<tr>"), 1 + v2.VISIBLE_ROWS + 1)
        note = text_mod.say("v2_cut_both", "en_US", rows=20, total=30, cols=4, all_cols=6, file="sales by customer.csv")
        self.assertIn('<p class="text-muted small">%s</p>' % note, body)
        att = message.attachment_ids
        self.assertEqual(att.mapped("name"), ["sales by customer.csv"])
        self.assertEqual((att.res_model, att.res_id, att.mimetype), (chat._name, chat.id, "text/csv"),
                         "on the conversation only")
        self.assertFalse(att.public)
        data = list(csv.reader(io.StringIO(att.raw.decode("utf-8-sig"))))
        self.assertEqual(data[0], ["Customer", "Orders", "Amount", "Internal", "Share", "City"])
        self.assertEqual(len(data), 1 + 30 + 1, "every row received, and the total")
        self.assertEqual(data[1], ["Customer 1", "1", "10 €", "note 1", "1 %", "'=HYPERLINK(\"x\")"])
        # rows only / columns only
        q2, chat = self.sent_question(text="Encore ?")
        message, built, _files = self.post_v2(q2, self.v2_args(q2, [
            {"type": "table", "columns": ["a"], "rows": [[i] for i in range(25)], "total_rows": 500}]))
        self.assertStoredAsBuilt(message, built)
        self.assertIn(text_mod.say("v2_cut_rows", "en_US", rows=20, total=500, file="table.csv"), str(message.body))
        self.assertIn(text_mod.say("v2_file_partial", "en_US", rows=25, total=500), str(message.body))
        q3, chat = self.sent_question(text="Et encore ?")
        message, built, _files = self.post_v2(q3, self.v2_args(q3, [
            {"type": "table", "columns": ["a", "b", "c", "d", "e"], "rows": [[1, 2, 3, 4, 5]]}]))
        self.assertIn(text_mod.say("v2_cut_cols", "en_US", cols=4, all_cols=5, file="table.csv"), str(message.body))
        # a table that fits: no file, no note
        q4, chat = self.sent_question(text="Et puis ?")
        message, built, _files = self.post_v2(q4, self.v2_args(q4, [
            {"type": "table", "columns": ["a", "b"], "rows": [[1, 2]]}]))
        self.assertFalse(message.attachment_ids)
        self.assertNotIn("text-muted", str(message.body))

    def test_07_csv_injection_and_the_explicit_csv(self):
        q, chat = self.sent_question()
        rows = [["=1+1", "+cmd", "-2+3", "@SUM(A1)", "\t=x", "  @x", "safe", -3, 2.5, None, True]]
        message, built, _files = self.post_v2(q, self.v2_args(q, csv={
            "filename": "../../etc/passwd", "columns": ["a"] * 11, "rows": rows}))
        att = message.attachment_ids
        self.assertEqual(att.name, "etc_passwd.csv", "a plain file name, always .csv")
        self.assertEqual((att.res_model, att.res_id), (chat._name, chat.id))
        self.assertTrue(att.raw.startswith(b"\xef\xbb\xbf"), "UTF-8 with a byte order mark")
        data = list(csv.reader(io.StringIO(att.raw.decode("utf-8-sig"), newline="")))
        self.assertEqual(data[1], ["'=1+1", "'+cmd", "'-2+3", "'@SUM(A1)", "' =x", "'  @x",
                                   "safe", "-3", "2.5", "", "true"])
        for cell in data[1][:6]:
            self.assertTrue(cell.startswith("'"))
        self.assertEqual(v2.csv_cell("-3"), "'-3", "text that looks like a formula, even a number in text")
        self.assertEqual(v2.csv_cell(-3), "-3", "a number stays a number")
        # size caps
        big = v2.build_csv(["a"], [["x" * 500]] * 5000)
        self.assertLessEqual(len(big[0]), v2.CSV_BYTES_MAX + 3)
        self.assertLess(big[1], 5000)

    def test_08_plain_text_fallback_uses_unicode_bars(self):
        q, chat = self.sent_question()
        with patch.object(v2, "render", side_effect=RuntimeError("boom")), \
                mute_logger("odoo.addons.styd_odoo_bridge.models.bridge_discuss"):
            self.deliver(q, self.v2_args(q, [{"type": "table", "columns": ["Who", {"label": "", "kind": "bar"}],
                                              "rows": [["Alpine", 50]]}]))
            self.run_job()
        self.assertEqual(q.state, "done")
        body = self.bot_bodies(chat)[-1]
        self.assertIn("Alpine | █████", body)
        self.assertNotIn("progress", body)
        self.assertEqual(v2.text_bar(0), " " * 10)
        self.assertEqual(v2.text_bar(100), "█" * 10)
        self.assertEqual(v2.text_bar(42), "█" * 4 + "▎" + " " * 5)


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestDiscussV2Links(V2Case):
    def record_html(self, question, record):
        answer = v2.validate(self.v2_args(question, [{"type": "records", "items": [record]}]))
        links = self.Question._v2_readable(question.user_id, v2.record_refs(answer, ORM_MODEL_ALLOWLIST))
        return str(v2.render(answer, "en_US", links=links)[0])

    def test_10_record_links(self):
        q, chat = self.sent_question()
        link = '<ul><li><a style="text-decoration:underline" href="/web#model=res.partner&amp;id=%d&amp;view_type=form">X</a></li></ul>'
        self.assertEqual(self.record_html(q, {"model": "res.partner", "id": self.p1.id, "label": "X"}),
                         link % self.p1.id, "allowed model, readable: a link")
        plain = "<ul><li>X</li></ul>"
        for record in (
            {"model": "res.country", "id": self.env.ref("base.be").id, "label": "X"},     # not in the allow-list
            {"model": "res.partner", "id": 2 ** 31 - 2, "label": "X"},                    # missing
            {"model": "res.partner", "id": self.hidden.id, "label": "X"},                 # not readable by the asker
            {"model": "res.partner", "id": -1, "label": "X"},
            {"model": "res.partner", "id": 0, "label": "X"},
            {"model": "res.partner", "id": True, "label": "X"},
            {"model": "res.partner", "id": "%d" % self.p1.id, "label": "X"},
            {"model": "res.partner", "id": 1.5, "label": "X"},
            {"model": "Res.Partner", "id": self.p1.id, "label": "X"},
            {"model": "res.partner\" onclick=\"x", "id": self.p1.id, "label": "X"},
            {"model": "ir.config_parameter", "id": 1, "label": "X"},
            {"model": "hr.employee.public", "id": 2 ** 31 - 2, "label": "X"},           # missing
            {"id": self.p1.id, "label": "X"},
        ):
            with self.subTest(record=record):
                self.assertEqual(self.record_html(q, record), plain)
        # The admin may read the other company's partner: the check is the asker's own.
        q_admin = self.Question.create({"question_id": proto.new_question_id(), "user_id": self.admin.id,
                                        "channel_id": chat.id, "state": "sent", "pairing_ref": self.row.pairing_id})
        self.admin.sudo().write({"company_ids": [Command.link(self.other_company.id)]})
        self.assertEqual(self.record_html(q_admin, {"model": "res.partner", "id": self.hidden.id, "label": "X"}),
                         link.replace("X", "X") % self.hidden.id)

    def test_11_hr_links_like_every_model(self):
        """0.13.1: a link may point to HR and timesheet lines like every served model; the
        asker's own rights decide."""
        for model in ("hr.employee.public", "hr.leave", "hr.department", "account.analytic.line",
                      "resource.calendar.leaves", "hr.anything"):
            self.assertTrue(v2.link_model_allowed(model, ORM_MODEL_ALLOWLIST | {model}), model)
        self.assertTrue(v2.link_model_allowed("res.partner", ORM_MODEL_ALLOWLIST))
        self.assertFalse(v2.link_model_allowed("ir.config_parameter", ORM_MODEL_ALLOWLIST))
        if "hr.employee.public" in self.env:
            mine = self.env["hr.employee.public"].with_user(self.asker).search([], limit=1)
            if mine:
                self.assertEqual(self.Question._v2_readable(self.asker, [("hr.employee.public", mine.id)]),
                                 {("hr.employee.public", mine.id)})

    def test_12_shared_channel(self):
        """Answer in the channel (admin setting): links checked against the asker's
        rights, read by everyone there; missing and unreadable records stay text."""
        self.icp.set_param(discuss.ICP_ANSWER_IN_CHANNEL, "True")
        room = self.env["mail.channel"].sudo().create({"name": "STYD v2 room", "channel_type": "channel"})
        self.join(room, self.asker.partner_id | self.outsider.partner_id)
        self.ask(self.asker, room, "Ventes ?", mention=True)
        q = self.Question.search([("channel_id", "=", room.id), ("state", "!=", "blocked")])
        self.assertTrue(q.shared)
        self.run_job()
        message, built, _files = self.post_v2(q, self.v2_args(q, [{"type": "records", "items": [
            {"model": "res.partner", "id": self.p1.id, "label": "Alpine"},
            {"model": "res.partner", "id": self.hidden.id, "label": "Hidden"},
            {"model": "hr.employee.public", "id": 2 ** 31 - 2, "label": "Someone"}]}], open_in_styd={"thread_id": THREAD}))
        self.assertEqual(message.res_id, room.id)
        self.assertStoredAsBuilt(message, built)
        self.assertEqual(str(message.body), '<ul><li><a style="text-decoration:underline" href="/web#model=res.partner&amp;id=%d&amp;view_type=form">'
                                            'Alpine</a></li><li>Hidden</li><li>Someone</li></ul>' % self.p1.id,
                         "no Open in STYD button in a shared channel, even though STYD sent one")

    def test_14_no_button_outside_the_askers_own_chat(self):
        """A group, a chat with a colleague, a channel: the answer has no button there.
        The asker's own chat with the assistant: it has."""
        self.icp.set_param(discuss.ICP_ANSWER_IN_CHANNEL, "True")
        group = self.env["mail.channel"].sudo().create({"name": "", "channel_type": "group"})
        self.join(group, self.asker.partner_id | self.outsider.partner_id)
        self.ask(self.asker, group, "Ventes ?", mention=True)
        q = self.Question.search([("channel_id", "=", group.id), ("state", "!=", "blocked")])
        self.run_job()
        self.assertFalse(q._v2_own_chat(group))
        message, _built, _files = self.post_v2(q, self.v2_args(q, open_in_styd={"thread_id": THREAD}))
        self.assertEqual(message.res_id, group.id)
        self.assertEqual(str(message.body), "<p>Sales: 12 400 €.</p>")
        # a direct chat of two colleagues where the assistant was mentioned
        pair = discuss.open_chat(self.env["mail.channel"].with_user(self.asker), [self.outsider.partner_id.id])
        self.assertFalse(q._v2_own_chat(pair))
        # the asker's own chat with the assistant, and someone else's
        own = self.dm(self.asker)
        self.assertTrue(q._v2_own_chat(own))
        self.assertFalse(q._v2_own_chat(self.dm(self.outsider)))
        q2, chat = self.sent_question(text="Et en direct ?")
        message, built, _files = self.post_v2(q2, self.v2_args(q2, open_in_styd={"thread_id": THREAD}))
        self.assertStoredAsBuilt(message, built)
        self.assertIn('class="btn btn-sm btn-primary"', str(message.body))

    def test_15_csv_files_follow_the_conversation(self):
        """A CSV file is attached to its conversation, never public, so Odoo protects it
        exactly like any other file shared in that conversation: the same answer on every
        path (search, Odoo's attachment check, reading it, downloading it by id). Search and
        the check follow who can open the conversation: in a public channel, every internal
        user, member or not; in a private group, its members; never a portal user.
        Answering in the channel stays off by default."""
        self.assertFalse(self.env["res.config.settings"].create({}).styd_discuss_answer_in_channel)
        self.icp.set_param(discuss.ICP_ANSWER_IN_CHANNEL, "True")
        Users = self.env["res.users"].with_context(no_reset_password=True)
        bystander = Users.create({"name": "STYD v2 bystander", "login": "styd_v2_bystander",
                                  GROUPS: [Command.set([self.env.ref("base.group_user").id])]})
        portal = Users.create({"name": "STYD v2 portal", "login": "styd_v2_portal",
                               GROUPS: [Command.set([self.env.ref("base.group_portal").id])]})
        room = self.env[CHANNEL].sudo().create({"name": "STYD v2 public room", "channel_type": "channel"})
        self.join(room, self.asker.partner_id | self.outsider.partner_id)
        self.ask(self.asker, room, "Ventes ?", mention=True)
        q = self.Question.search([("channel_id", "=", room.id), ("state", "!=", "blocked")])
        self.run_job()
        message, _built, _files = self.post_v2(q, self.v2_args(q, csv={
            "filename": "sales.csv", "columns": ["a"], "rows": [["1"]]}))
        csv_file = message.attachment_ids
        self.assertEqual((csv_file.res_model, csv_file.res_id, csv_file.public), (room._name, room.id, False))
        Attachment = self.env["ir.attachment"]

        def shared_file(conversation):
            """A file as a person shares it in the conversation (Discuss's upload)."""
            return Attachment.sudo().create({"name": "shared.csv", "raw": b"a\n1\n", "mimetype": "text/csv",
                                             "res_model": conversation._name, "res_id": conversation.id})

        def opens(record, user):
            try:
                record.with_user(user).read(["name"])
                return True
            except AccessError:
                return False

        def paths(record, user):
            out = {"read": opens(record, user)}
            try:
                out["search"] = bool(Attachment.with_user(user).search([("id", "=", record.id)]))
            except AccessError:
                out["search"] = False
            try:
                record.with_user(user).check("read")
                out["check"] = True
            except AccessError:
                out["check"] = False
            # Odoo 15: the download by id is ir.http.binary_content (no ir.binary before 16);
            # a record the user may not read raises AccessError there (the route answers 403).
            try:
                status, _headers, content = self.env["ir.http"].with_user(user).binary_content(
                    model="ir.attachment", id=record.id)
                out["download"] = status == 200 and bool(content)
            except AccessError:
                out["download"] = False
            return out

        plain = shared_file(room)
        for user in (self.asker, self.outsider, bystander, portal):
            got = paths(csv_file, user)
            self.assertEqual(got, paths(plain, user), user.login)
            self.assertEqual((got["search"], got["check"]), (opens(room, user),) * 2, user.login)
        self.assertTrue(paths(csv_file, bystander)["search"], "a public channel: an internal non-member too")
        self.assertFalse(any(paths(csv_file, portal).values()), "never a portal user")
        # A private group: the same rule as its other files.
        values = {"name": "", "channel_type": "group"}
        if "public" in self.env[CHANNEL]._fields:
            # Odoo 15: a channel is readable by internal users by default (public="groups");
            # Discuss creates its group chats with public="private".
            values["public"] = "private"
        group = self.env[CHANNEL].sudo().create(values)
        self.join(group, self.asker.partner_id | self.outsider.partner_id)
        ours = Attachment.sudo().create({"name": "group.csv", "raw": b"a\n1\n", "mimetype": "text/csv",
                                         "res_model": group._name, "res_id": group.id})
        theirs = shared_file(group)
        for user in (self.asker, bystander, portal):
            got = paths(ours, user)
            self.assertEqual(got, paths(theirs, user), user.login)
            self.assertEqual((got["search"], got["check"]), (opens(group, user),) * 2, user.login)
        self.assertFalse(paths(ours, bystander)["search"], "a private group: its members only")
        # Download by id is Odoo's own rule for every attachment; logged per version.
        _logger.info("STYD CSV in a private group, non-member paths: %s", paths(ours, bystander))

    def test_13_open_in_styd(self):
        q, chat = self.sent_question()
        message, built, _files = self.post_v2(q, self.v2_args(
            q, open_in_styd={"thread_id": THREAD, "url": "https://evil.example/x", "host": "evil.example"},
            url="https://evil.example/", hub_url="https://evil.example"))
        self.assertStoredAsBuilt(message, built)
        href = re.search(r'<a class="btn btn-sm btn-primary" href="([^"]*)" target="_blank" '
                         r'rel="noopener noreferrer">', str(message.body)).group(1)
        self.assertEqual(href, "%s/chat?workspace=42&amp;thread=%s" % (self.hub.url, THREAD),
                         "the module's own hub origin, STYD's path, the pairing's workspace, the thread")
        self.assertNotIn("evil", str(message.body))
        for bad in ("abc/defgh", "abcdefgh?x=1", "abcdefgh#x", "abcd%2Fefgh", "abcd&efgh", "abcd efgh",
                    " abcdefgh", "abcdefgh ", "abcd\"efgh", "abcd'efgh", "abcdéfgh", "abcd\u202fefgh",
                    "abc\U0001F600defgh", "", "a" * 65, "abcdefg", "../" + THREAD, THREAD + "\n",
                    "abcd\tefgh", 42, None, ["abcdefgh"]):
            answer = v2.validate(self.v2_args(q, open_in_styd={"thread_id": bad}))
            self.assertIsNone(answer["open_in_styd"], bad)
            self.assertNotIn("btn", str(v2.render(answer, "en_US", origin=self.hub.url, workspace="42")[0]))
            self.assertIsNone(v2.thread_url(self.hub.url, "42", bad), bad)
        for good in (THREAD, "abcd1234", "Ab-_9xyZ", "a" * 64):
            answer = v2.validate(self.v2_args(q, open_in_styd={"thread_id": good}))
            self.assertEqual(answer["open_in_styd"], {"thread_id": good})
            self.assertIn('href="%s/chat?workspace=42&amp;thread=%s"' % (self.hub.url, good),
                          str(v2.render(answer, "en_US", origin=self.hub.url, workspace="42")[0]))
        # The URL itself: no origin, a bad origin or a bad workspace never makes a bad link.
        self.assertIsNone(v2.thread_url(None, "42", THREAD))
        self.assertIsNone(v2.thread_url("https://x.example/path", "42", THREAD))
        self.assertIsNone(v2.thread_url("javascript:alert(1)", "42", THREAD))
        self.assertEqual(v2.thread_url("https://x.example", "4&2", THREAD), "https://x.example/chat?thread=" + THREAD)
        self.assertEqual(v2.thread_url("https://x.example", "42 ", THREAD), "https://x.example/chat?thread=" + THREAD)
        # Both values are URL-encoded (the checks already keep them to safe characters).
        with patch.object(v2, "THREAD_ID_RE", re.compile(r".{1,64}")), \
                patch.object(v2, "WORKSPACE_RE", re.compile(r".{1,18}")):
            self.assertEqual(v2.thread_url("https://x.example", "4&2 /", "a b/c?d#e%f&g\"é"),
                             "https://x.example/chat?workspace=4%262%20%2F&thread=a%20b%2Fc%3Fd%23e%25f%26g%22%C3%A9")
        self.assertEqual(v2.thread_url("https://x.example", None, THREAD), "https://x.example/chat?thread=" + THREAD)
        # A hub URL the channel refuses gives no button at all.
        self.icp.set_param(channel_mod.ICP_HUB_URL, "http://styd.example")
        self.assertEqual(q._v2_styd_target(), (None, "42"))
        self.icp.set_param(channel_mod.ICP_HUB_URL, "https://styd.example/")
        self.assertEqual(q._v2_styd_target(), ("https://styd.example", "42"))


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestDiscussV2Contract(V2Case):
    def test_20_v1_answers_unchanged(self):
        """An answer without "format" (or "discuss.v1") is rendered by v1, byte for byte."""
        for fmt in (None, "discuss.v1"):
            q, chat = self.sent_question(text="Ventes %s ?" % fmt)
            args = self.answer_args(q, tables=[{"title": "T", "columns": ["a", "b"], "rows": [["x", 1]],
                                               "total_rows": 3}],
                                    blocks=[{"type": "muted", "text": "ignored by v1"}])
            if fmt:
                args["format"] = fmt
            expected = text_mod.render_answer(text_mod.validate_answer(args), q.lang, self.Question._known_secrets())
            self.assertEqual(self.deliver(q, args), "ok")
            self.run_job()
            self.assertIn("Compris comme", self.bot_texts(chat)[-1])
            self.assertNotIn("ignored by v1", self.bot_bodies(chat)[-1])
            self.assertEqual(str(expected).replace("<br/>", "<br>"), self.bot_bodies(chat)[-1].replace("<br/>", "<br>"))
        q, _chat = self.sent_question(text="Format inconnu ?")
        self.assertEqual(self.deliver(q, self.answer_args(q, format="discuss.v9")), "bad_answer")

    def test_21_feature_gates_v2(self):
        """The module announces discuss.v2; STYD (the reference hub) sends the
        structured form only to a module that announced it."""
        self.assertEqual(list(proto.FEATURES), ["discuss.v1", "discuss.v2", "wake.v1"])
        q, chat = self.sent_question()
        pid, asker_id = self.row.pairing_id, self.asker.id
        v2_args, v1_args = self.v2_args(q), self.answer_args(q)
        # An older module: its hello has only discuss.v1.
        with self.hub.cond:
            self.hub.sessions[pid] = {"queue": [], "hello": {"features": ["discuss.v1"]}, "held": 0}
        with self.assertRaises(ValueError):
            self.hub.send_answer(pid, asker_id, v2_args)
        _msg, sent = self.hub.send_discuss(pid, asker_id, v2_args, v1_args)
        self.assertNotIn("format", sent, "an older module gets the v1 answer")
        with self.hub.cond:
            self.hub.sessions.pop(pid, None)
        # This module, through a real poll: v2.
        stream = self.make_stream(self.row)
        stream.start()
        self.addCleanup(self.join_stream, stream)
        self.assertTrue(self.hub.wait_for(lambda: self.hub.hellos))
        self.assertIn("discuss.v2", self.hub.hellos[-1][1]["features"])
        _msg, sent = self.hub.send_discuss(pid, asker_id, v2_args, v1_args)
        self.assertEqual(sent["format"], "discuss.v2")
        self.assertTrue(self.hub.wait_for(lambda: self.hub.discuss_delivered, timeout=10))
        self.join_stream(stream)
        self.assertEqual(self.hub.discuss_delivered[-1]["code"], "ok")
        self.run_job()
        self.assertEqual(self.bot_bodies(chat)[-1], "<p>Sales: 12 400 €.</p>")

    def test_22_validation(self):
        qid = proto.new_question_id()
        base = {"question_id": qid, "status": "answered", "format": "discuss.v2"}
        for bad in ({}, dict(base, format="discuss.v1"), dict(base, question_id="x"), dict(base, status="maybe"),
                    dict(base, blocks={"type": "muted"}), dict(base, blocks=[]),
                    dict(base, blocks=[{"type": "unknown"}, {"type": "muted", "text": ""}, "x", 5])):
            with self.assertRaises(v2.V2Error):
                v2.validate(bad)
        # refusals and errors need no block, and render as v1 does
        refused = v2.validate(dict(base, status="refused", refusal={"code": "hr_closed", "message": "Non."}))
        self.assertEqual(str(v2.render(refused, "fr_FR")[0]), "<p>Non.</p>")
        error = v2.validate(dict(base, status="error"))
        self.assertEqual(str(v2.render(error, "fr_FR")[0]), "<p>%s</p>" % text_mod.say("error", "fr_FR"))
        # unknown keys and block types ignored, wrong blocks dropped, values cut
        answer = v2.validate(dict(base, html="<b>x</b>", markdown="**x**", blocks=[
            {"type": "html", "html": "<script>"}, {"type": "paragraph", "text": "ok", "class": "evil", "style": "x"},
            {"type": "table", "columns": "a"}, {"type": "list", "items": "a"},
            {"type": "delta", "value": "1", "direction": "sideways"},
            {"type": "muted", "text": "m" * 5000},
            {"type": "table", "columns": ["c%d" % i for i in range(50)], "rows": [[1] * 50] * 500},
        ] + [{"type": "table", "columns": ["a"], "rows": [[1]]}] * 5 + [{"type": "muted", "text": "x"}] * 100))
        kinds = [b["type"] for b in answer["blocks"]]
        self.assertEqual(kinds[:3], ["paragraph", "muted", "table"])
        self.assertEqual(kinds.count("table"), v2.TABLES_MAX)
        # 40 blocks read: html, the bad table, the bad list, the bad delta and 3 extra tables are not kept
        self.assertEqual(len(answer["blocks"]), v2.BLOCKS_MAX - 7)
        self.assertEqual(answer["blocks"][0], {"type": "paragraph", "spans": [{"text": "ok", "bold": False,
                                                                                "italic": False}]})
        self.assertEqual(len(answer["blocks"][1]["text"]), v2.MUTED_MAX)
        table = answer["blocks"][2]
        self.assertEqual((len(table["columns"]), len(table["rows"])), (v2.COLUMNS_MAX, v2.ROWS_MAX))
        # the text budget of the whole answer
        long = v2.validate(dict(base, blocks=[{"type": "paragraph", "text": "y" * 5000}] * 10))
        self.assertEqual(sum(len(b["spans"][0]["text"]) for b in long["blocks"]), v2.TEXT_BUDGET)
        # spans, records, csv shape
        spans = v2.validate(dict(base, blocks=[{"type": "paragraph", "text": [
            "a", {"text": "b", "bold": "yes"}, {"record": {"model": "res.partner", "id": 3}}, 7, None,
            {"badge": "B"}] + ["z"] * 100}]))["blocks"][0]["spans"]
        self.assertEqual(spans[:3], [{"text": "a", "bold": False, "italic": False},
                                     {"text": "b", "bold": False, "italic": False},
                                     {"badge": {"text": "B", "tone": "neutral"}}])
        self.assertEqual(len(spans), v2.SPANS_MAX - 3, "a record without a label, a number and null are dropped")
        csv_spec = v2.validate(dict(base, blocks=[{"type": "muted", "text": "x"}], csv={
            "columns": ["c%d" % i for i in range(30)], "rows": [[1]] * 3000}))["csv"]
        self.assertEqual((len(csv_spec["columns"]), len(csv_spec["rows"]), csv_spec["filename"]),
                         (v2.CSV_COLUMNS_MAX, v2.CSV_ROWS_MAX, "export.csv"))

    def test_23_attachments_capped(self):
        q, chat = self.sent_question()
        wide = {"type": "table", "columns": ["a", "b", "c", "d", "e"], "rows": [[1, 2, 3, 4, 5]]}
        message, built, _files = self.post_v2(q, self.v2_args(q, [wide] * 3, csv={"columns": ["x"], "rows": [[1]]}))
        self.assertStoredAsBuilt(message, built)
        self.assertEqual(sorted(message.attachment_ids.mapped("name")),
                         ["export.csv", "table.csv", "table_2.csv", "table_3.csv"])
        self.assertEqual(set(message.attachment_ids.mapped("res_id")), {chat.id})


@tagged("post_install", "-at_install")
class TestDiscussV2Text(TransactionCase):
    """Pure checks, no business data: these run on every database."""

    def test_30_languages(self):
        for key in ("open_in_styd", "v2_cut_rows", "v2_cut_cols", "v2_cut_both", "v2_file_partial"):
            self.assertEqual(set(text_mod.MESSAGES[key]), set(text_mod.LANGS), key)

    def test_32_csv_formula_escaping(self):
        for text in ("=1+1", "+1", "-1", "@x", "|cmd", " =x", "\xa0=x", "\u3000+x", "\u200b@x", "\ufeff=x",
                     "\n-x", "\t=x"):
            self.assertTrue(v2.csv_cell(text).startswith("'"), repr(text))
        for text in ("safe", "a|b", "a=b", "\xa0x"):
            self.assertEqual(v2.csv_cell(text), text, repr(text))

    def test_31_escape_matches_the_sanitizer(self):
        self.assertEqual(str(v2.esc("a<b>&\"'\xa0\x00\x1f\t\r\nz")), "a&lt;b&gt;&amp;\"'\xa0 \nz")
        self.assertIsInstance(v2.esc("x"), Markup)
