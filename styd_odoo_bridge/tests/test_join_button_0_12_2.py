"""0.12.2: the join button under STYD's join reply (B2_PROTOCOL.md section 18).

STYD's ``join_required`` refusal carries the personal join link in its message
(shown defused, as every address) and in a top-level ``action``. That one
address becomes a button only when it is https, on exactly the host of the hub
this module is set to pair with, on /join/odoo, with a t= token, and only in the
asker's own chat with the assistant. Every other address stays plain text.
Fictional hosts only, apart from the look-alike checks."""

import http.client
import re
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.styd_odoo_bridge.models import bridge_discuss as discuss
from odoo.addons.styd_odoo_bridge.models import bridge_discuss_text as text_mod

from .test_discuss import CHANNEL, DiscussCase

ORIGIN = "https://speaktoyourdatabase.com"
TOKEN = ("dj1.42.bp_AbCdEfGhIjKlMnOpQrStUv.7.1795000000."
         "0123456789abcdef0123456789abcdef."
         "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
LINK = ORIGIN + "/join/odoo?t=" + TOKEN
SHOWN = "speaktoyourdatabase[.]com/join/odoo?t=" + TOKEN
WORDS = "To get answers here, join your team on Speak To Your Database:\n%s\nThis link is for you only. It works once, for 30 minutes."
LABEL = "Join your team on Speak To Your Database"

REFUSED = {
    "http": "http://speaktoyourdatabase.com/join/odoo?t=" + TOKEN,
    "other host": "https://styd.example/join/odoo?t=" + TOKEN,
    "look-alike host": "https://speaktoyourdatabase.com.evil.com/join/odoo?t=" + TOKEN,
    "sub-domain": "https://app.speaktoyourdatabase.com/join/odoo?t=" + TOKEN,
    "other port": "https://speaktoyourdatabase.com:8443/join/odoo?t=" + TOKEN,
    "credentials": "https://someone@speaktoyourdatabase.com/join/odoo?t=" + TOKEN,
    "backslash": "https://speaktoyourdatabase.com\\@evil.com/join/odoo?t=" + TOKEN,
    "other path": "https://speaktoyourdatabase.com/join/other?t=" + TOKEN,
    "longer path": "https://speaktoyourdatabase.com/join/odoox?t=" + TOKEN,
    "no t": "https://speaktoyourdatabase.com/join/odoo",
    "empty t": "https://speaktoyourdatabase.com/join/odoo?t=",
    "other parameter": "https://speaktoyourdatabase.com/join/odoo?x=" + TOKEN,
    "two parameters": "https://speaktoyourdatabase.com/join/odoo?t=" + TOKEN + "&next=https://evil.com",
    "fragment": "https://speaktoyourdatabase.com/join/odoo?t=" + TOKEN + "#top",
    "javascript": "javascript:alert(1)//speaktoyourdatabase.com/join/odoo?t=" + TOKEN,
}


def join_args(url=LINK, message=None, code="join_required", status="refused", label="Join your team", kind="open_url"):
    return {
        "question_id": "dq_" + "a" * 22,
        "status": status,
        "lang": "en",
        "refusal": {"code": code, "message": WORDS % LINK if message is None else message},
        "action": {"type": kind, "label": label, "url": url},
    }


def render(args, origin=ORIGIN):
    return str(text_mod.render_answer(text_mod.validate_answer(args), "en_US", join_origin=origin))


def links(html):
    return re.findall(r'<a [^>]*href="([^"]*)"', html)


@tagged("post_install", "-at_install")
class TestJoinButtonRules(TransactionCase):
    def test_01_good_link_gives_one_button(self):
        html = render(join_args())
        self.assertEqual(links(html), [LINK], "one link: the button")
        self.assertIn(LABEL, html)
        self.assertIn('target="_blank"', html)
        self.assertIn('rel="noopener noreferrer"', html)
        self.assertIn('class="btn btn-primary"', html)
        # The message keeps the current rule: its address stays defused, on its own line.
        self.assertIn("<br/>%s<br/>" % SHOWN, html)
        self.assertEqual(html.count("https://"), 1, "only the button's address is a full address")

    def test_02_label_in_the_answer_language(self):
        args = dict(join_args(), lang="fr_FR")
        self.assertIn(text_mod.say("join_button", "fr_FR"), render(args))
        self.assertEqual(text_mod.say("join_button", "en_US"), LABEL)

    def test_03_every_other_address_gives_no_button(self):
        plain = render(join_args(), origin=None)
        self.assertEqual(links(plain), [])
        for name, url in REFUSED.items():
            html = render(join_args(url=url))
            self.assertEqual(links(html), [], name)
            self.assertNotIn(LABEL, html, name)
            self.assertEqual(html, plain, "%s: the reply text is unchanged" % name)

    def test_04_host_comes_from_the_module_not_the_message(self):
        # No origin, an http origin, or another paired host: no button for the same link.
        for origin in (None, "", "http://speaktoyourdatabase.com", "http://127.0.0.1:9", "https://styd.example",
                       "https://speaktoyourdatabase.com/path"):
            self.assertEqual(links(render(join_args(), origin=origin)), [], origin)
        # A link on the paired host is accepted whatever host the message names in its text.
        html = render(join_args(url="https://styd.example/join/odoo?t=" + TOKEN), origin="https://styd.example")
        self.assertEqual(links(html), ["https://styd.example/join/odoo?t=" + TOKEN])

    def test_05_action_only_on_a_join_required_refusal_with_its_shape(self):
        for args in (join_args(code="prompts_exhausted"), join_args(code="ask_in_direct_message"),
                     join_args(kind="open_app"), join_args(label=""), join_args(label="x" * 81),
                     join_args(label=None), join_args(url=None), join_args(url="https://speaktoyourdatabase.com/" + "a" * 2100)):
            answer = text_mod.validate_answer(args)
            self.assertNotIn("action", answer)
            self.assertEqual(links(str(text_mod.render_answer(answer, "en_US", join_origin=ORIGIN))), [])
        answered = dict(join_args(), status="answered", text="Sales were 12 400.")
        self.assertNotIn("action", text_mod.validate_answer(answered))
        error = dict(join_args(), status="error", error={"code": "x", "message": "No."})
        self.assertNotIn("action", text_mod.validate_answer(error))
        self.assertEqual(text_mod.validate_answer(join_args())["action"], {"url": LINK}, "only the address is kept")

    def test_06_addresses_planted_in_odoo_data_stay_bracketed(self):
        planted = "https://speaktoyourdatabase.com/join/odoo?t=" + TOKEN
        answered = {
            "question_id": "dq_" + "b" * 22, "status": "answered", "lang": "en",
            "text": "The customer's website is %s and www.evil.example." % planted,
            "tables": [{"title": "Partners", "columns": ["Name", "Website"],
                        "rows": [["Fictional Co", planted], ["Other Co", "https://evil.example/join/odoo?t=x"]]}],
            "action": {"type": "open_url", "label": "Join your team", "url": planted},
        }
        html = str(text_mod.render_answer(text_mod.validate_answer(answered), "en_US", join_origin=ORIGIN))
        self.assertEqual(links(html), [])
        self.assertNotIn("https://", html)
        self.assertIn(SHOWN, html)
        self.assertIn("evil[.]example", html)
        # A join reply whose message also names another address: only the action's address is a button.
        message = (WORDS % LINK) + "\nSee https://evil.example/join/odoo?t=" + TOKEN
        html = render(join_args(message=message))
        self.assertEqual(links(html), [LINK])
        self.assertIn("evil[.]example/join/odoo", html)


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestJoinButtonPosted(DiscussCase):
    """Through the answer job: the button in the asker's own chat only, and
    posting it fetches nothing (no link preview of a one-time link)."""

    def room(self):
        """A channel the asker shares with another internal user (as TestDiscussAsk.room)."""
        room = self.env[CHANNEL].sudo().create({"name": "STYD sales room", "channel_type": "channel"})
        self.join(room, self.asker.partner_id | self.outsider.partner_id)
        return room

    def sent_question(self, channel=None, mention=False):
        chat = channel or self.dm(self.asker)
        self.ask(self.asker, chat, "Ventes de mars ?", mention=mention)
        self.run_job()
        return self.Question.search([], order="id desc", limit=1)

    def post_answer(self, question, url=LINK):
        args = join_args(url=url)
        args["question_id"] = question.question_id
        self.assertEqual(self.deliver(question, args), "ok")
        fetched = []

        def no_network(*a, **k):
            fetched.append(a[0] if a else None)
            raise OSError("no network while the answer is posted")

        Question = type(self.Question)
        # The hub origin as this module's own setting gives it (the test hub is a loopback http address).
        with patch.object(Question, "_v2_styd_target", lambda rec: (ORIGIN, None)), \
                patch("requests.sessions.Session.send", no_network), \
                patch.object(http.client.HTTPConnection, "connect", no_network):
            self.Question._process_answers()
        self.reload()
        self.assertEqual(fetched, [], "posting the reply fetches nothing")
        return question

    def last_bot_message(self, channel):
        return self.env["mail.message"].sudo().search(
            [("model", "=", channel._name), ("res_id", "=", channel.id), ("author_id", "=", self.bot.id)],
            order="id desc", limit=1)

    def test_10_button_in_the_asker_own_chat(self):
        question = self.post_answer(self.sent_question())
        chat = question.channel_id
        message = self.last_bot_message(chat)
        body = str(message.body)
        self.assertEqual(links(body), [LINK])
        self.assertIn(SHOWN, body)
        for model in ("mail.link.preview", "mail.message.link.preview"):  # the model's name differs by version
            if model in self.env and "message_id" in self.env[model]._fields:
                self.assertFalse(self.env[model].sudo().search([("message_id", "=", message.id)]),
                                 "no link preview of the join link")
        self.assertEqual(question.state, "done")

    def test_11_no_button_where_others_read(self):
        self.icp.set_param(discuss.ICP_ANSWER_IN_CHANNEL, "True")
        room = self.room()
        question = self.post_answer(self.sent_question(channel=room, mention=True))
        self.assertEqual(question.channel_id, room)
        body = str(self.last_bot_message(room).body)
        self.assertEqual(links(body), [])
        self.assertIn(SHOWN, body)

    def test_12_no_button_for_another_host(self):
        question = self.post_answer(self.sent_question(), url=REFUSED["look-alike host"])
        body = str(self.last_bot_message(question.channel_id).body)
        self.assertEqual(links(body), [])
