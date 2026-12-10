# Runs inside `odoo shell` (piped on stdin by discuss_probe.py, after a line
# that defines PROBE_INPUT). `env` is the shell's environment, as admin.
# Posts the probe message as the Discuss assistant, through the module's own
# answer path (styd.discuss.question._post_bot), in the admin's direct chat
# with the bot, then prints what was stored. Fictional data only.
# Attachments use `raw` (20 refuses `datas` together with a mimetype).
import io
import json

from markupsafe import Markup

from odoo.addons.styd_odoo_bridge.models.bridge_discuss import BOT_POST_CTX

Question = env["styd.discuss.question"].sudo()  # noqa: F821 (shell global)
Partner = env["res.partner"].sudo()  # noqa: F821

partners = [Partner.create({"name": n, "is_company": True})
            for n in ("Alpine Demo Ltd", "Brightline Demo SA", "Cobalt Demo GmbH")]

bot = Question._bot()
admin = env.ref("base.user_admin")  # noqa: F821
chat = Question._bot_chat(admin)


def png_chart():
    """A small fictional bar chart, transparent background, mid-tone bars
    (readable on light and dark)."""
    from PIL import Image, ImageDraw
    w, h = 360, 150
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    for i, (label, pct) in enumerate((("Alpine", 42), ("Brightline", 27), ("Cobalt", 18), ("Dunes", 13))):
        y = 12 + i * 34
        draw.rectangle([90, y, 90 + pct * 6, y + 22], fill=(113, 99, 158, 255))
        draw.text((6, y + 5), label, fill=(128, 128, 128, 255))
        draw.text((96 + pct * 6, y + 5), "%d %%" % pct, fill=(128, 128, 128, 255))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


Attachment = env["ir.attachment"].sudo()  # noqa: F821
common = {"res_model": chat._name, "res_id": chat.id}
png = Attachment.create(dict(common, name="sales_by_customer.png", mimetype="image/png",
                             raw=png_chart()))
csv_text = ("Customer,Orders,Amount EUR,Share\n"
            "Alpine Demo Ltd,12,7200.00,42%\nBrightline Demo SA,8,4650.00,27%\n"
            "Cobalt Demo GmbH,5,3100.00,18%\n")
csv = Attachment.create(dict(common, name="sales_by_customer.csv", mimetype="text/csv",
                             raw=csv_text.encode()))

country = env.ref("base.be")  # noqa: F821
subst = {"{P1}": partners[0].id, "{P2}": partners[1].id, "{P3}": partners[2].id, "{C1}": country.id,
         "{IMG}": png.id}
sent = PROBE_INPUT["body"]  # noqa: F821 (defined by the runner)
for key, value in subst.items():
    sent = sent.replace(key, str(value))

# 1. The answer path, exactly as the module posts an answer.
msg = Question._post_bot(chat, Markup(sent))
# 2. Attachments: _post_bot takes none today, so the same call plus attachment_ids.
msg_att = chat.sudo().with_context(**{BOT_POST_CTX: True}).message_post(
    body=Markup("<p>Attachments: a PNG chart and a CSV (same call as _post_bot, plus attachment_ids).</p>"),
    author_id=bot.id, message_type="comment", subtype_xmlid="mail.mt_comment",
    attachment_ids=[png.id, csv.id])
env.cr.commit()  # noqa: F821

field = env["mail.message"]._fields["body"]  # noqa: F821
field_attrs = {k: getattr(field, k, None) for k in (
    "sanitize", "sanitize_tags", "sanitize_attributes", "sanitize_style", "sanitize_form",
    "sanitize_conditional_comments", "sanitize_output", "strip_style", "strip_classes")}
att_after = Attachment.browse([png.id, csv.id]).read(["name", "res_model", "res_id", "mimetype"])
result = {
    "channel_model": chat._name,
    "channel_id": chat.id,
    "bot_id": bot.id,
    "message_id": msg.id,
    "attachment_message_id": msg_att.id,
    "partners": [p.id for p in partners],
    "country_id": country.id,
    "image_attachment_id": png.id,
    "attachments": att_after,
    "attachment_message_attachment_ids": msg_att.attachment_ids.ids,
    "body_field": {k: (v if isinstance(v, (bool, int, str, type(None))) else repr(v)) for k, v in field_attrs.items()},
    "sent": sent,
    "stored": str(msg.body),
    "stored_attachment_message": str(msg_att.body),
}
print("PROBE_JSON_BEGIN")
print(json.dumps(result, default=str))
print("PROBE_JSON_END")
