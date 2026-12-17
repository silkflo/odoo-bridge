"""Discuss assistant, richer answers (feature ``discuss.v2``).

STYD describes the answer, the module writes every byte of HTML. Pure Python
(no ORM, no I/O): the caller checks record links against the asker's rights
and passes the hub origin; this file validates the description, renders it
with a fixed set of tags, classes and styles (those Odoo's
sanitizer keeps on 16 to 20), and builds the CSV files.

  * Every string from STYD is cut to its limit, passed through the secret
    filter and the address filter of v1 (``bridge_discuss_text._plain``), and
    escaped. No HTML, Markdown or URL from STYD is ever used as such.
  * The HTML is written in the form Odoo's sanitizer stores (``<br>``,
    ``style="width:42%"``, quotes left as text; Odoo 15 keeps a no-break space
    as the character itself, 16 and later write ``&nbsp;``), so the stored
    message equals what was built.
  * Record links: ``/web#model=<m>&id=<id>&view_type=form``, only for a model of
    the read allow-list (never HR), an id > 0, and a record the asker can read
    (checked by the caller); anything else is its label as plain text.
  * "Open in STYD": the module's own hub origin + STYD's fixed web chat path +
    the pairing's workspace id + a thread id that matches STYD's id pattern.
    Nothing of it comes from the answer but the id.
  * CSV: built here from rows STYD sent; a text cell starting with = + - @
    (or a tab or carriage return) gets a leading apostrophe.

Contract: docs/DISCUSS_CONTRACT.md, section 12.
"""

import csv
import io
import math
import re
import urllib.parse

from markupsafe import Markup

from . import bridge_channel_protocol as proto
from . import bridge_discuss_text as text_mod

FORMAT = "discuss.v2"
FEATURE = "discuss.v2"

# ---------------------------------------------------------------------------
# limits (docs/DISCUSS_CONTRACT.md section 12.6)
# ---------------------------------------------------------------------------
BLOCKS_MAX = 40
TEXT_BUDGET = 12000          # characters of text over the whole answer
SPANS_MAX = 50
PARAGRAPH_MAX = 2000
HEADLINE_VALUE_MAX = 80
HEADLINE_TEXT_MAX = 300
MUTED_MAX = 500
LIST_ITEMS_MAX = 30
ITEM_MAX = 500
TABLES_MAX = 3
TITLE_MAX = 200
COLUMNS_MAX = 20
LABEL_MAX = 80
ROWS_MAX = 200
CELL_MAX = 500
VISIBLE_COLUMNS = 4
VISIBLE_ROWS = 20
BADGES_MAX = 8
BADGE_MAX = 40
DELTA_VALUE_MAX = 32
DELTA_TEXT_MAX = 200
RECORDS_MAX = 20
RECORD_LABEL_MAX = 200
RECORD_LINKS_MAX = 200       # distinct records checked per answer
DETAILS_PARAGRAPHS_MAX = 10
SUMMARY_MAX = 200
CSV_COLUMNS_MAX = 20
CSV_ROWS_MAX = 2000
CSV_BYTES_MAX = 1024 * 1024
FILENAME_MAX = 64
ATTACHMENTS_MAX = 4
ID_MAX = 2 ** 31 - 1

KINDS = ("text", "amount", "count", "percent", "bar", "record")
END_KINDS = ("amount", "count", "percent")
ALIGNS = ("start", "end")
# Odoo 15 ships Bootstrap 4 (16+: Bootstrap 5): badge-*, not text-bg-*.
TONES = {"primary": "badge badge-primary", "neutral": "badge badge-light border"}
DIRECTIONS = {"up": ("text-success", "▲"), "down": ("text-danger", "▼")}

# The web chat of STYD (apps/web, chatThreadHref): one thread is
# /chat?workspace=<workspace id>&thread=<thread id>. A thread id is 8 to 64 of
# A-Z a-z 0-9 _ - (what the web chat accepts in ?thread=; STYD's ids are Prisma
# cuids today). The workspace id is the one the hub sent at pairing (the
# pairing's workspace_ref), digits only. Both are URL-encoded in the link.
THREAD_PATH = "/chat"
THREAD_ID_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")
WORKSPACE_RE = re.compile(r"[0-9]{1,18}")
MODEL_RE = re.compile(r"[a-z][a-z0-9_]*(\.[a-z0-9_]+)+")
ORIGIN_RE = re.compile(r"https?://[A-Za-z0-9.\-\[\]:]+")

# The fixed markup. Nothing else is ever emitted.
TABLE_OPEN = Markup('<table class="table table-sm table-bordered">')
BAR = Markup('<div class="progress mt-1" style="height:8px; width:100px">'
             '<div class="progress-bar" style="width:%d%%"></div></div>')
MUTED = Markup('<p class="text-muted small">%s</p>')
# Underlined: Odoo's link colour alone is too close to the message text to read as a link.
# Bootstrap 4 (Odoo 15) has no text-decoration-underline class: the style, which
# Odoo 15's sanitizer keeps (and writes back as key:value, as here).
RECORD_LINK = Markup('<a style="text-decoration:underline" '
                     'href="/web#model=%s&amp;id=%d&amp;view_type=form">%s</a>')
BUTTON = Markup('<p><a class="btn btn-sm btn-primary" href="%s" target="_blank" '
                'rel="noopener noreferrer">%s \u2197\ufe0e</a></p>')

# Models a record link may point to: the read allow-list, never HR (as the
# shared-conversation rule of section 5: HR is not shown where others read).
HR_PREFIXES = ("hr.", "resource.")
TIMESHEET_MODEL = "account.analytic.line"


class V2Error(ValueError):
    pass


# ---------------------------------------------------------------------------
# text: cut, filtered, escaped the way the sanitizer stores it
# ---------------------------------------------------------------------------
_CONTROL_RE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff\ufdd0-\ufdef\ufffe\uffff]")


def _clean(text):
    """No control character (the newline aside), no tab, no lone surrogate."""
    text = str(text).replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    return _CONTROL_RE.sub("", text)


def esc(text):
    """Escaped text, exactly as Odoo 15's sanitizer stores a text node: & < > only
    (quotes stay), and the no-break space left as the character (Odoo 15's
    html_sanitize does not turn it into ``&nbsp;``, as 16 and later do)."""
    text = _clean(text)
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return Markup(text)


def _lines(text):
    """Escaped text with its newlines as ``<br>``."""
    return Markup("<br>").join(esc(line) for line in str(text).split("\n"))


class _Budget:
    """The text budget of one answer: once spent, further text is cut."""

    def __init__(self, total=TEXT_BUDGET):
        self.left = total

    def take(self, value, limit):
        if value is None or isinstance(value, (dict, list)):
            return None
        if isinstance(value, bool):
            return None
        if isinstance(value, float) and not math.isfinite(value):
            return None
        text = value if isinstance(value, str) else str(value)
        text = _clean(text)[:max(0, min(limit, self.left))]
        self.left -= len(text)
        return text


def _str(value):
    return value if isinstance(value, str) else None


def _int(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float):
        if not math.isfinite(value) or value != int(value):
            return None
    value = int(value)
    return value if 0 < value <= ID_MAX else None


# ---------------------------------------------------------------------------
# validation: the description becomes a normalised answer (JSON again)
# ---------------------------------------------------------------------------
def _record(raw, budget):
    if not isinstance(raw, dict):
        return None
    label = budget.take(raw.get("label"), RECORD_LABEL_MAX)
    if not label:
        return None
    model = _str(raw.get("model"))
    model = model if model and len(model) <= 64 and MODEL_RE.fullmatch(model) else None
    return {"model": model, "id": _int(raw.get("id")), "label": label}


def _delta(raw, budget, value_max=DELTA_VALUE_MAX):
    if not isinstance(raw, dict) or raw.get("direction") not in DIRECTIONS:
        return None
    value = budget.take(raw.get("value"), value_max)
    if not value:
        return None
    return {"value": value, "direction": raw["direction"]}


def _badge(raw, budget):
    if isinstance(raw, str):
        raw = {"text": raw}
    if not isinstance(raw, dict):
        return None
    text = budget.take(raw.get("text"), BADGE_MAX)
    if not text:
        return None
    return {"text": text, "tone": raw.get("tone") if raw.get("tone") in TONES else "neutral"}


def _spans(raw, budget, limit):
    """Inline text: a string, or a list of spans. A span is a string,
    ``{text, bold?, italic?}``, ``{record}``, ``{delta}`` or ``{badge}``."""
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out, left = [], limit
    for item in raw[:SPANS_MAX]:
        if left <= 0:
            break
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict):
            continue
        if "record" in item:
            record = _record(item["record"], budget)
            if record:
                out.append({"record": record})
                left -= len(record["label"])
            continue
        if "delta" in item:
            delta = _delta(item["delta"], budget)
            if delta:
                out.append({"delta": delta})
                left -= len(delta["value"])
            continue
        if "badge" in item:
            badge = _badge(item["badge"], budget)
            if badge:
                out.append({"badge": badge})
                left -= len(badge["text"])
            continue
        text = budget.take(item.get("text"), left)
        if text:
            out.append({"text": text, "bold": item.get("bold") is True, "italic": item.get("italic") is True})
            left -= len(text)
    return out


def _cell(value, kind, budget):
    if kind == "bar":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return None
        return max(0, min(100, int(round(value))))
    if kind == "record":
        if isinstance(value, dict):
            return _record(value, budget)
        text = budget.take(value, CELL_MAX)
        return {"model": None, "id": None, "label": text} if text else None
    if value is True or value is False:
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value if math.isfinite(value) else None
    return budget.take(value, CELL_MAX)


def _columns(raw, budget):
    out = []
    for col in raw[:COLUMNS_MAX]:
        if isinstance(col, str):
            col = {"label": col}
        if not isinstance(col, dict):
            return None
        kind = col.get("kind") if col.get("kind") in KINDS else "text"
        align = col.get("align") if col.get("align") in ALIGNS else ("end" if kind in END_KINDS else "start")
        out.append({"label": budget.take(col.get("label"), LABEL_MAX) or "", "kind": kind, "align": align,
                     "show": col.get("show") is not False})
    return out


def _row(raw, columns, budget):
    if not isinstance(raw, list):
        return None
    cells = [_cell(v, col["kind"], budget) for v, col in zip(raw, columns)]
    return cells + [None] * (len(columns) - len(cells))


def _table(raw, budget):
    if not isinstance(raw.get("columns"), list) or not isinstance(raw.get("rows", []), list):
        return None
    columns = _columns(raw["columns"], budget)
    if not columns:
        return None
    rows = []
    for row in (raw.get("rows") or [])[:ROWS_MAX]:
        cells = _row(row, columns, budget)
        if cells is not None:
            rows.append(cells)
    total = _row(raw.get("total"), columns, budget) if raw.get("total") is not None else None
    total_rows = raw.get("total_rows")
    total_rows = total_rows if isinstance(total_rows, int) and not isinstance(total_rows, bool) \
        and total_rows > len(rows) else None
    return {"type": "table", "title": budget.take(raw.get("title"), TITLE_MAX), "columns": columns,
            "rows": rows, "total": total, "total_rows": total_rows,
            "filename": _filename(raw.get("filename"))}


def _filename(raw):
    """A plain file name ending in .csv, or None (the module names it)."""
    if not isinstance(raw, str):
        return None
    stem = text_mod.redact(raw.strip())  # a name is shown too: no secret in it
    if stem.lower().endswith(".csv"):
        stem = stem[:-4]
    stem = re.sub(r"[^A-Za-z0-9 ._-]+", "_", stem).strip(" ._")[:FILENAME_MAX - 4]
    return (stem + ".csv") if stem else None


def _csv_spec(raw, budget):
    if not isinstance(raw, dict) or not isinstance(raw.get("columns"), list) \
            or not isinstance(raw.get("rows"), list):
        return None
    # CSV headers and cells are a file, not the message: not counted in the text budget.
    columns = [_csv_value(c) if isinstance(c, str) else "" for c in raw["columns"][:CSV_COLUMNS_MAX]]
    columns = [c[:LABEL_MAX] for c in columns]
    if not columns:
        return None
    rows = []
    for row in raw["rows"][:CSV_ROWS_MAX]:
        if isinstance(row, list):
            cells = [_csv_value(v) for v in row[:len(columns)]]
            rows.append(cells + [None] * (len(columns) - len(cells)))
    return {"filename": _filename(raw.get("filename")) or "export.csv", "columns": columns, "rows": rows}


def _csv_value(value):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):  # a record: its label
        value = value.get("label")
        return _clean(value)[:CELL_MAX] if isinstance(value, str) else None
    if isinstance(value, str):
        return _clean(value)[:CELL_MAX]
    return None


def _block(raw, budget):
    kind = raw.get("type")
    if kind == "paragraph":
        spans = _spans(raw.get("text"), budget, PARAGRAPH_MAX)
        return {"type": kind, "spans": spans} if spans else None
    if kind == "headline":
        value = budget.take(raw.get("value"), HEADLINE_VALUE_MAX)
        if not value:
            return None
        return {"type": kind, "value": value, "spans": _spans(raw.get("text"), budget, HEADLINE_TEXT_MAX),
                "delta": _delta(raw.get("delta"), budget)}
    if kind == "muted":
        text = budget.take(raw.get("text"), MUTED_MAX)
        return {"type": kind, "text": text} if text else None
    if kind == "list":
        if not isinstance(raw.get("items"), list):
            return None
        items = [s for s in (_spans(i, budget, ITEM_MAX) for i in raw["items"][:LIST_ITEMS_MAX]) if s]
        return {"type": kind, "ordered": raw.get("ordered") is True, "items": items} if items else None
    if kind == "table":
        return _table(raw, budget)
    if kind == "records":
        if not isinstance(raw.get("items"), list):
            return None
        items = [r for r in (_record(i, budget) for i in raw["items"][:RECORDS_MAX]) if r]
        return {"type": kind, "items": items} if items else None
    if kind == "delta":
        delta = _delta(raw, budget)
        if not delta:
            return None
        return dict(delta, type=kind, text=budget.take(raw.get("text"), DELTA_TEXT_MAX))
    if kind == "badges":
        if not isinstance(raw.get("items"), list):
            return None
        items = [b for b in (_badge(i, budget) for i in raw["items"][:BADGES_MAX]) if b]
        return {"type": kind, "items": items} if items else None
    if kind == "details":
        summary = budget.take(raw.get("summary"), SUMMARY_MAX)
        paragraphs = raw.get("paragraphs")
        if isinstance(paragraphs, str):
            paragraphs = [paragraphs]
        if not summary or not isinstance(paragraphs, list):
            return None
        paras = [s for s in (_spans(p, budget, PARAGRAPH_MAX) for p in paragraphs[:DETAILS_PARAGRAPHS_MAX]) if s]
        return {"type": kind, "summary": summary, "paragraphs": paras} if paras else None
    return None  # an unknown block type: ignored (a later STYD may send more)


def validate(args):
    """Check and normalise a ``discuss.v2`` answer. Raises V2Error ("bad_answer")
    only for what makes it unusable; any other fault drops or cuts the value."""
    if not isinstance(args, dict) or args.get("format") != FORMAT:
        raise V2Error("bad_answer")
    qid = args.get("question_id")
    if not isinstance(qid, str) or not proto.QUESTION_ID_RE.match(qid):
        raise V2Error("bad_answer")
    status = args.get("status")
    if status not in text_mod.ANSWER_STATUSES:
        raise V2Error("bad_answer")
    blocks_raw = args.get("blocks", [])
    if not isinstance(blocks_raw, list):
        raise V2Error("bad_answer")
    lang = args.get("lang")
    lang = lang if isinstance(lang, str) and text_mod.LANG_RE.match(lang) else None
    budget = _Budget()
    answer = {
        "question_id": qid,
        "status": status,
        "format": FORMAT,
        "lang": lang,
        "understood_as": budget.take(_str(args.get("understood_as")), text_mod.UNDERSTOOD_MAX),
        "blocks": [],
        "csv": None,
        "open_in_styd": None,
        "refusal": text_mod._problem(args.get("refusal") if isinstance(args.get("refusal"), dict) else None,
                                     text_mod.MESSAGE_MAX),
        "error": text_mod._problem(args.get("error") if isinstance(args.get("error"), dict) else None,
                                   text_mod.MESSAGE_MAX),
    }
    tables = 0
    for raw in blocks_raw[:BLOCKS_MAX]:
        if not isinstance(raw, dict):
            continue
        if raw.get("type") == "table" and tables >= TABLES_MAX:
            continue
        block = _block(raw, budget)
        if block:
            tables += block["type"] == "table"
            answer["blocks"].append(block)
    answer["csv"] = _csv_spec(args.get("csv"), budget)
    link = args.get("open_in_styd")
    if isinstance(link, dict) and isinstance(link.get("thread_id"), str) \
            and THREAD_ID_RE.fullmatch(link["thread_id"]):
        answer["open_in_styd"] = {"thread_id": link["thread_id"]}
    if status == "answered" and not answer["blocks"]:
        raise V2Error("bad_answer")
    return answer


# ---------------------------------------------------------------------------
# what the caller checks: record links
# ---------------------------------------------------------------------------
def link_model_allowed(model, allowlist, hr_models=()):
    """A model a record link may point to: in the read allow-list, never HR."""
    if not isinstance(model, str) or model not in allowlist or model in hr_models:
        return False
    return model != TIMESHEET_MODEL and not model.startswith(HR_PREFIXES)


def _walk_records(answer):
    for block in answer.get("blocks") or []:
        for spans in _block_spans(block):
            for span in spans:
                if "record" in span:
                    yield span["record"]
        if block["type"] == "records":
            yield from block["items"]
        if block["type"] == "table":
            for i, col in enumerate(block["columns"]):
                if col["kind"] != "record":
                    continue
                for row in block["rows"] + ([block["total"]] if block.get("total") else []):
                    if isinstance(row[i], dict):
                        yield row[i]


def _block_spans(block):
    if block["type"] in ("paragraph", "headline"):
        yield block.get("spans") or []
    elif block["type"] == "list":
        yield from block["items"]
    elif block["type"] == "details":
        yield from block["paragraphs"]


def record_refs(answer, allowlist, hr_models=()):
    """The (model, id) pairs worth checking: allowed model, valid id. At most
    RECORD_LINKS_MAX, in the order they appear (the rest show as text)."""
    out = []
    for record in _walk_records(answer):
        ref = (record.get("model"), record.get("id"))
        if ref[1] and link_model_allowed(ref[0], allowlist, hr_models) and ref not in out:
            out.append(ref)
            if len(out) >= RECORD_LINKS_MAX:
                break
    return out


# ---------------------------------------------------------------------------
# rendering
# ---------------------------------------------------------------------------
class _Render:
    def __init__(self, answer, lang, secrets, links, origin, workspace):
        self.answer = answer
        self.workspace = workspace
        self.lang = lang
        self.secrets = secrets or ()
        self.links = links or set()
        self.origin = origin
        self.files = []

    def text(self, value):
        """STYD's text as shown: secrets hidden, addresses not links, escaped."""
        return _lines(text_mod._plain(value, self.secrets))

    def record(self, record):
        label = self.text(record["label"])
        ref = (record.get("model"), record.get("id"))
        if ref in self.links:
            return RECORD_LINK % (
                Markup(ref[0]), ref[1], label)
        return label

    def delta(self, delta):
        css, arrow = DIRECTIONS[delta["direction"]]
        return Markup('<span class="%s">%s %s</span>') % (Markup(css), Markup(arrow), self.text(delta["value"]))

    def badge(self, badge):
        return Markup('<span class="%s">%s</span>') % (Markup(TONES[badge["tone"]]), self.text(badge["text"]))

    def spans(self, spans):
        out = []
        for span in spans:
            if "record" in span:
                out.append(self.record(span["record"]))
            elif "delta" in span:
                out.append(self.delta(span["delta"]))
            elif "badge" in span:
                out.append(self.badge(span["badge"]))
            else:
                html = self.text(span["text"])
                if span.get("italic"):
                    html = Markup("<em>%s</em>") % html
                if span.get("bold"):
                    html = Markup("<strong>%s</strong>") % html
                out.append(html)
        return Markup("").join(out)

    def cell_text(self, value):
        if value is True:
            return text_mod.say("yes", self.lang)
        if value is False:
            return text_mod.say("no", self.lang)
        return "" if value is None else str(value)

    def cell(self, value, col, tag="td"):
        # Bootstrap 4 (Odoo 15): text-right (16+: text-end).
        cls = Markup(' class="text-right"') if col["align"] == "end" else Markup("")
        if col["kind"] == "bar":
            inner = BAR % value if isinstance(value, int) else Markup("")
        elif col["kind"] == "record" and isinstance(value, dict):
            inner = self.record(value)
        else:
            inner = self.text(self.cell_text(value))
        return Markup("<%s%s>%s</%s>") % (Markup(tag), cls, inner, Markup(tag))

    def table(self, block):
        shown = [i for i, c in enumerate(block["columns"]) if c["show"]][:VISIBLE_COLUMNS]
        cols = [block["columns"][i] for i in shown]
        rows = block["rows"][:VISIBLE_ROWS]
        html = Markup("")
        if block.get("title"):
            html += Markup("<p><strong>%s</strong></p>") % self.text(block["title"])
        head = Markup("").join(self.cell(c["label"], dict(c, kind="text"), "th") for c in cols)
        body = Markup("").join(
            Markup("<tr>%s</tr>") % Markup("").join(self.cell(row[i], block["columns"][i]) for i in shown)
            for row in rows)
        html += TABLE_OPEN + Markup("<thead><tr>%s</tr></thead><tbody>%s</tbody>") % (head, body)
        if block.get("total"):
            html += Markup("<tfoot><tr>%s</tr></tfoot>") % Markup("").join(
                self.cell(block["total"][i], block["columns"][i], "th") for i in shown)
        html += Markup("</table>")
        cut_cols = len(shown) < len(block["columns"])
        cut_rows = len(rows) < len(block["rows"])
        total = block.get("total_rows")
        notes = []
        if (cut_cols or cut_rows) and len(self.files) < ATTACHMENTS_MAX:
            name = self.unique_name(self.file_name(block.get("filename"), "table.csv"))
            data, written = build_csv([c["label"] for c in block["columns"]],
                                      block["rows"] + ([block["total"]] if block.get("total") else []),
                                      self.secrets)
            self.files.append((name, data))
            if cut_cols and cut_rows:
                notes.append(text_mod.say("v2_cut_both", self.lang, rows=len(rows), total=total or len(block["rows"]),
                                          cols=len(shown), all_cols=len(block["columns"]), file=name))
            elif cut_rows:
                notes.append(text_mod.say("v2_cut_rows", self.lang, rows=len(rows), total=total or len(block["rows"]),
                                          file=name))
            else:
                notes.append(text_mod.say("v2_cut_cols", self.lang, cols=len(shown),
                                          all_cols=len(block["columns"]), file=name))
            if total or written < len(block["rows"]) + (1 if block.get("total") else 0):
                notes.append(text_mod.say("v2_file_partial", self.lang, rows=min(written, len(block["rows"])),
                                          total=total or len(block["rows"])))
        elif cut_cols or cut_rows:
            # No room for one more file: say how much is shown.
            notes.append(text_mod.say("rows_shown", self.lang, shown=len(rows), total=total or len(block["rows"])))
        elif total:
            notes.append(text_mod.say("rows_shown", self.lang, shown=len(rows), total=total))
        for note in notes:
            html += MUTED % esc(note)
        return html

    def file_name(self, name, default):
        """The validated name, with the module's own secrets hidden as well."""
        return _filename(text_mod.redact(name or "", self.secrets)) or default

    def unique_name(self, name):
        taken = {f[0] for f in self.files}
        if name not in taken:
            return name
        stem = name[:-4]
        n = 2
        while "%s_%d.csv" % (stem, n) in taken:
            n += 1
        return "%s_%d.csv" % (stem, n)

    def block(self, block):
        kind = block["type"]
        if kind == "paragraph":
            return Markup("<p>%s</p>") % self.spans(block["spans"])
        if kind == "headline":
            html = Markup("<strong>%s</strong>") % self.text(block["value"])
            if block.get("spans"):
                html += Markup(" ") + self.spans(block["spans"])
            if block.get("delta"):
                html += Markup(" ") + self.delta(block["delta"])
            return Markup("<p>%s</p>") % html
        if kind == "muted":
            return MUTED % self.text(block["text"])
        if kind == "list":
            tag = Markup("ol" if block["ordered"] else "ul")
            return Markup("<%s>%s</%s>") % (tag, Markup("").join(
                Markup("<li>%s</li>") % self.spans(item) for item in block["items"]), tag)
        if kind == "table":
            return self.table(block)
        if kind == "records":
            return Markup("<ul>%s</ul>") % Markup("").join(
                Markup("<li>%s</li>") % self.record(r) for r in block["items"])
        if kind == "delta":
            html = self.delta(block)
            if block.get("text"):
                html += Markup(" ") + self.text(block["text"])
            return Markup("<p>%s</p>") % html
        if kind == "badges":
            return Markup("<p>%s</p>") % Markup(" ").join(self.badge(b) for b in block["items"])
        if kind == "details":
            return Markup("<details><summary>%s</summary>%s</details>") % (
                self.text(block["summary"]),
                Markup("").join(Markup("<p>%s</p>") % self.spans(p) for p in block["paragraphs"]))
        return Markup("")

    def render(self):
        answer = self.answer
        if answer["status"] in ("refused", "error"):
            problem = answer.get("refusal" if answer["status"] == "refused" else "error") or {}
            text = problem.get("message") or text_mod.say(answer["status"], self.lang)
            return _paragraphs(text, self.secrets), []
        html = Markup("")
        if answer.get("understood_as"):
            html += MUTED % (esc(text_mod.say("understood_as", self.lang) + ": ")
                             + self.text(answer["understood_as"]))
        for block in answer["blocks"]:
            html += self.block(block)
        spec = answer.get("csv")
        if spec and len(self.files) < ATTACHMENTS_MAX:
            data, _written = build_csv(spec["columns"], spec["rows"], self.secrets)
            self.files.append((self.unique_name(self.file_name(spec["filename"], "export.csv")), data))
        link = answer.get("open_in_styd")
        url = thread_url(self.origin, self.workspace, link and link.get("thread_id"))
        if url:
            html += BUTTON % (esc(url), esc(text_mod.say("open_in_styd", self.lang)))
        return html, self.files


def _paragraphs(text, secrets):
    """Refusals and errors, as v1 shows them, in the sanitizer's form."""
    parts = []
    for block in re.split(r"\n\s*\n", text_mod._plain(text, secrets).strip()):
        if block.strip():
            parts.append(Markup("<p>%s</p>") % _lines(block.strip()))
    return Markup("").join(parts)


def thread_url(origin, workspace, thread_id):
    """The web chat's page for ``thread_id``: ``origin`` (the module's own hub
    origin, checked: scheme and host only) + the fixed path + the pairing's
    workspace id (left out when it is not digits) + the thread id, both
    URL-encoded. None when the origin or the thread id is unusable."""
    if not origin or not isinstance(thread_id, str) or not THREAD_ID_RE.fullmatch(thread_id):
        return None
    if not ORIGIN_RE.fullmatch(origin):
        return None
    params = [("thread", thread_id)]
    if isinstance(workspace, str) and WORKSPACE_RE.fullmatch(workspace):
        params.insert(0, ("workspace", workspace))
    return "%s%s?%s" % (origin, THREAD_PATH, urllib.parse.urlencode(params, quote_via=urllib.parse.quote, safe=""))


def render(answer, user_lang, secrets=(), links=(), origin=None, workspace=None):
    """``(body, files)`` for a validated v2 answer: the message (Markup, only the
    fixed markup of this file) and the CSV files ``[(name, bytes)]`` to attach.
    ``links``: the (model, id) the asker may open (checked by the caller).
    ``origin``: the hub's ``scheme://host`` for "Open in STYD" (None: no button);
    ``workspace``: the pairing's STYD workspace id."""
    lang = answer.get("lang") or user_lang
    return _Render(answer, lang, secrets, set(map(tuple, links or ())), origin, workspace).render()


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------
_FORMULA_START = ("=", "+", "-", "@", "|", "\t", "\r")
# What a spreadsheet may skip before a formula: any space (the no-break space
# too), and the invisible zero-width characters.
_CSV_LEAD_RE = re.compile("^[\\s\u200b-\u200d\u2060\ufeff]*")


def csv_cell(value, secrets=()):
    """One CSV cell: numbers as numbers, text filtered for secrets and escaped
    against formula injection (a leading apostrophe when the text starts with
    = + - @ | after any space or invisible character)."""
    if value is None:
        return ""
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return repr(value) if isinstance(value, float) else str(value)
    if isinstance(value, dict):  # a record of a table column
        value = value.get("label") or ""
    text = text_mod.redact(_clean(str(value)), secrets)
    if text[_CSV_LEAD_RE.match(text).end():].startswith(_FORMULA_START):
        text = "'" + text
    return text


def build_csv(columns, rows, secrets=()):
    """``(bytes, rows written)``: UTF-8 with a byte order mark (Excel reads the
    accents), comma separated, every field quoted when needed. Stops before
    CSV_BYTES_MAX."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow([csv_cell(c, secrets) for c in columns])
    size = len(out.getvalue().encode("utf-8")) + 3
    written = 0
    for row in rows:
        line = io.StringIO()
        csv.writer(line, lineterminator="\r\n").writerow([csv_cell(v, secrets) for v in row])
        chunk = line.getvalue()
        size += len(chunk.encode("utf-8"))
        if size > CSV_BYTES_MAX:
            break
        out.write(chunk)
        written += 1
    return b"\xef\xbb\xbf" + out.getvalue().encode("utf-8"), written


# ---------------------------------------------------------------------------
# plain text (when the HTML cannot be built): Unicode bars live only here
# ---------------------------------------------------------------------------
_EIGHTHS = " ▏▎▍▌▋▊▉"


def text_bar(percent, width=10):
    """A bar of ``width`` characters for 0..100, in eighths of a block."""
    eighths = int(round(max(0, min(100, percent)) * width * 8 / 100.0))
    full, part = divmod(eighths, 8)
    return ("█" * full + (_EIGHTHS[part] if part else "")).ljust(width)


def render_text(answer, user_lang):
    """The answer as plain text (no markup at all): the fallback when the HTML
    cannot be built. Records are their labels, bars Unicode blocks."""
    lang = answer.get("lang") or user_lang
    lines = []

    def spans(items):
        out = []
        for span in items:
            if "record" in span:
                out.append(span["record"]["label"])
            elif "delta" in span:
                out.append(delta(span["delta"]))
            elif "badge" in span:
                out.append("[%s]" % span["badge"]["text"])
            else:
                out.append(span["text"])
        return "".join(out)

    def delta(d):
        return "%s %s" % (DIRECTIONS[d["direction"]][1], d["value"])

    def cell(value, col):
        if col["kind"] == "bar":
            return text_bar(value) if isinstance(value, int) else ""
        if isinstance(value, dict):
            return value["label"]
        if value is True:
            return text_mod.say("yes", lang)
        if value is False:
            return text_mod.say("no", lang)
        return "" if value is None else str(value)

    if answer.get("understood_as"):
        lines.append("%s: %s" % (text_mod.say("understood_as", lang), answer["understood_as"]))
    for block in answer.get("blocks") or []:
        kind = block["type"]
        if kind == "paragraph":
            lines.append(spans(block["spans"]))
        elif kind == "headline":
            parts = [block["value"]] + ([spans(block["spans"])] if block.get("spans") else [])
            parts += [delta(block["delta"])] if block.get("delta") else []
            lines.append(" ".join(parts))
        elif kind == "muted":
            lines.append(block["text"])
        elif kind == "list":
            lines.append("\n".join(("%d. " % (n + 1) if block["ordered"] else "• ") + spans(item)
                                   for n, item in enumerate(block["items"])))
        elif kind == "records":
            lines.append("\n".join("• " + r["label"] for r in block["items"]))
        elif kind == "delta":
            lines.append(" ".join([delta(block)] + ([block["text"]] if block.get("text") else [])))
        elif kind == "badges":
            lines.append(" ".join("[%s]" % b["text"] for b in block["items"]))
        elif kind == "details":
            lines.append("\n".join([block["summary"]] + [spans(p) for p in block["paragraphs"]]))
        elif kind == "table":
            cols = block["columns"]
            rows = [" | ".join(c["label"] for c in cols)]
            for row in block["rows"][:VISIBLE_ROWS] + ([block["total"]] if block.get("total") else []):
                rows.append(" | ".join(cell(v, c) for v, c in zip(row, cols)))
            if block.get("title"):
                rows.insert(0, block["title"])
            lines.append("\n".join(rows))
    return "\n\n".join(line for line in lines if line)
