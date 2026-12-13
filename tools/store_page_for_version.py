#!/usr/bin/env python3
"""Make the store page of one Odoo version (15.0 to 20.0) from the 18.0 reference page.

    python tools/store_page_for_version.py 16 --out index_16.html
    python tools/store_page_for_version.py 16 --check          # builds in memory, prints PASS or FAIL

What it does, and nothing else:
  1. Reads the reference page (written on 18.0): by default `styd_odoo_bridge/static/description/index.html` on the branch
     claude/bridge-0-12-store-rewrite-18-0. Use --reference-ref BRANCH or --reference-file FILE for another one.
  2. 15.0 only (module 0.11.2): replaces every block marked <!-- 15.0: NAME --> ... <!-- end 15.0: NAME --> with the
     block of the same name in tools/store_page_15_blocks.html, drops the 0.12.0 changelog entry and writes 0.11.2 in
     the footer. Every other version keeps the blocks as they are.
  3. Changes the version numbers: every "18.0" becomes "<v>.0" (the line under the hero, "Where it works", the footer).
  4. Rewrites the changelog history (every entry older than 0.12.0). The versions listed are the ones the page live on
     origin/<v>.0 lists today, so a version never lists a release it never had (0.11.10 exists only on 18.0). Each one gets
     the short lines of HISTORY below, with the lines that differ per Odoo version. --full-history copies the live entries
     word for word instead.

Built for 18 it gives the reference page back, byte for byte: --check says so. The checks also hold the page to what
the Odoo Apps store keeps: inline styles only from Odoo's style whitelist (layout comes from Bootstrap classes), no list
that relies on list-style, and tabs whose links all reach a pane.

Needs the remote-tracking branches origin/15.0 ... origin/20.0 (git fetch origin). It only reads git: it never commits,
pushes or changes a branch or a worktree.
"""
import argparse
import html as htmllib
import re
import subprocess
import sys
from pathlib import Path

PAGE = "styd_odoo_bridge/static/description/index.html"
DEFAULT_REFERENCE = "claude/bridge-0-12-store-rewrite-18-0"
H3 = re.compile(r'\n[ \t]*<h3 style="font-size: 16px; font-weight: 800[^>]*>(\d+\.\d+\.\d+)</h3>')
UL = re.compile(r'<ul style="[^"]*">')
BLOCK = re.compile(r"([ \t]*)<!-- 15\.0: ([a-z0-9-]+) -->\n(.*?)\n[ \t]*<!-- end 15\.0: \2 -->", re.S)
BLOCK_15 = re.compile(r"<!-- block: ([a-z0-9-]+) -->\n(.*?)<!-- end block -->", re.S)
REPO = Path(__file__).resolve().parent.parent
BLOCKS_15 = REPO / "tools" / "store_page_15_blocks.html"
SERIES = ("15", "16", "17", "18", "19", "20")
MODULE_VERSION = {"15": "0.11.2"}  # every other series: 0.12.0

# Odoo's inline style whitelist (odoo/tools/mail.py, _Cleaner._style_whitelist, Odoo 18). A sanitizer run with
# sanitize_style drops every other property, so the page must not need one.
STYLE_WHITELIST = {
    "font-size", "font-family", "font-weight", "font-style", "background-color", "color", "text-align", "line-height",
    "letter-spacing", "text-transform", "text-decoration", "opacity", "float", "vertical-align", "display", "object-fit",
    "direction", "padding", "padding-top", "padding-left", "padding-bottom", "padding-right", "margin", "margin-top",
    "margin-left", "margin-bottom", "margin-right", "white-space", "background-image", "background-position",
    "background-size", "background-repeat", "background-origin", "border", "border-color", "border-radius",
    "border-style", "border-width", "border-top", "border-bottom", "height", "width", "max-width", "min-width",
    "min-height", "border-collapse", "border-spacing", "caption-side", "empty-cells", "table-layout",
} | {f"border-{p}-{a}" for p in ("top", "bottom", "left", "right")
       for a in ("style", "color", "width", "left-radius", "right-radius")}

# Words that describe 0.12 only: never on the 15.0 page (module 0.11.2).
ONLY_0_12 = ("0.12", "wake", "Reporting user", "Token path reads", "security mode", "Open in STYD", "CSV",
             "ranking bar", "19 seconds", "90 days", "neutraliz", "standby", "Per member", "discuss-v2",
             "token-read-modes", "upgrade-bridge-0-12", "bridge-security-modes")

# Short changelog lines of the releases before 0.12.0. A line is a string (every version that lists the release) or a
# dict {series: line} with "*" for the others; a series mapped to None does not get that line.
UPGRADE_FIX_REQUIRED = "Fix: an upgrade can no longer fail because of fields that other installed apps make required."
HISTORY = {
    "0.11.10": [
        "No change in behaviour: the module&rsquo;s own tests pass on databases with business apps installed.",
    ],
    "0.11.2": [
        "Fix: reconnecting after archiving a connection no longer leaves an old pairing behind.",
        "Pairing: the approval request appears on the screen by itself, with the reason when it was not approved "
        "automatically. Discuss links straight to the setting a reply needs.",
        {"20": "Works with the newer settings system of Odoo 20.", "*": None},
    ],
    "0.11.1": [
        {
            "15": UPGRADE_FIX_REQUIRED,
            "16": UPGRADE_FIX_REQUIRED,
            "17": UPGRADE_FIX_REQUIRED,
            "20": "Fix: upgrading from 0.10 failed when Accounting or Website is installed.",
            "*": "Fix: upgrading from 0.10 failed when Accounting is installed.",
        },
        "Discuss: every message gets a short reply, never silence, and says how to set up the outbound connection "
        "when it is missing.",
        "Connect without opening a port: a simpler screen, approved automatically when the same verified email shows "
        "and types the code.",
    ],
    "0.11.0": [
        "New: connect without opening a port, the Discuss assistant, and HR questions under the asker&rsquo;s own "
        "Odoo rights (outbound connection only).",
        "More Odoo data: Point of Sale, bank statements, analytic accounting, stock valuation, work centers, project "
        "stages and milestones, currency rates.",
        "A new connection starts only after an administrator approves it; a copy of the database never takes it over.",
        {"15": "Access log: new on Odoo 15.", "16": "Access log: new on Odoo 16.", "*": None},
    ],
    "0.10.2": [
        "Security update, please upgrade.",
    ],
}


def git_show(ref):
    run = subprocess.run(["git", "-C", str(REPO), "show", f"{ref}:{PAGE}"], capture_output=True, text=True, encoding="utf-8")
    if run.returncode:
        sys.exit(f"cannot read {ref}:{PAGE}: {run.stderr.strip()}")
    return run.stdout


def history_of(page, keep_first=True):
    """(offset where the rewritten entries start, offset just after the last entry's </ul>, [versions older than 0.12.0]).

    keep_first=False starts at the 0.12.0 entry itself, so it is dropped (15.0)."""
    start = page.index("<!-- CHANGELOG -->")
    end = page.index("</section>", start)
    hits = list(H3.finditer(page, start, end))
    versions = [m.group(1) for m in hits]
    skip = 1 if versions and versions[0] == "0.12.0" else 0
    last = page.rindex("</ul>", start, end) + len("</ul>")
    cut = hits[skip].start() if keep_first else hits[0].start()
    return cut, last, versions[skip:]


def lines_for(version, series):
    out = []
    for line in HISTORY.get(version, ()):
        if isinstance(line, dict):
            line = line.get(series, line.get("*"))
        if line:
            out.append(line)
    return out


def condensed(reference, versions, series):
    """The history entries in the markup of the reference's 0.12.0 entry."""
    start = reference.index("<!-- CHANGELOG -->")
    first = H3.search(reference, start)
    h3_line = first.group(0)
    indent = re.match(r"\n([ \t]*)", h3_line).group(1)
    ul_open = UL.search(reference, first.end()).group(0)
    parts = []
    for v in versions:
        parts.append(h3_line.replace(">0.12.0</h3>", f">{v}</h3>"))
        parts.append(f"\n{indent}{ul_open}")
        parts.extend(f"\n{indent}  <li>{line}</li>" for line in lines_for(v, series))
        parts.append(f"\n{indent}</ul>")
    return "".join(parts)


def blocks_15(text):
    return {name: body.rstrip("\n") for name, body in BLOCK_15.findall(text)}


def swap_blocks(page, blocks):
    names = [m.group(2) for m in BLOCK.finditer(page)]
    missing = sorted(set(names) - set(blocks))
    unused = sorted(set(blocks) - set(names))
    if missing or unused or len(names) != len(set(names)):
        sys.exit(f"15.0 blocks do not match the reference: missing {missing}, unused {unused}, names {names}")

    def one(m):
        indent, name = m.group(1), m.group(2)
        body = "\n".join((indent + line) if line.strip() else "" for line in blocks[name].split("\n")) if blocks[name] else ""
        inner = f"\n{body}" if body else ""
        return f"{indent}<!-- 15.0: {name} -->{inner}\n{indent}<!-- end 15.0: {name} -->"

    return BLOCK.sub(one, page)


def build(reference, live, series, full_history=False, blocks=None):
    page = reference
    if series == "15":
        page = swap_blocks(page, blocks)
    cut, last, _ = history_of(page, keep_first=series != "15")
    live_cut, live_last, live_versions = history_of(live)
    head, tail = page[:cut], page[last:]
    if series != "18":
        head, tail = head.replace("18.0", f"{series}.0"), tail.replace("18.0", f"{series}.0")
    if series in MODULE_VERSION:
        tail = tail.replace(f"Version: {series}.0.0.12.0", f"Version: {series}.0.{MODULE_VERSION[series]}")
    history = live[live_cut:live_last] if full_history else condensed(reference, live_versions, series)
    return head + history + tail, live_versions


def text_of(fragment):
    return htmllib.unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


def check(page, series, live_versions, full_history=False):
    problems = []
    entries = H3.findall(page)
    expected = ([] if series == "15" else ["0.12.0"]) + live_versions
    if entries != expected:
        problems.append(f"changelog {entries}, expected {expected}")
    if ("0.11.10" in entries) != (series == "18"):
        problems.append("0.11.10 must be listed on 18.0 only")
    if not full_history:
        for v in live_versions:
            if not lines_for(v, series):
                problems.append(f"no short changelog lines for {v} (add it to HISTORY)")
        start = page.index("<!-- CHANGELOG -->")
        section = page[start:page.index("</section>", start)]
        for li in re.findall(r"<li>(.*?)</li>", section, re.S):
            if len(text_of(li)) > 220:
                problems.append(f"changelog line over 220 characters: {text_of(li)[:60]}...")
    if series != "18" and "18.0" in page:
        problems.append('"18.0" is still in the page')
    version = f"{series}.0.{MODULE_VERSION.get(series, '0.12.0')}"
    if f"Version: {version}" not in page:
        problems.append(f"the footer does not say {version}")
    if series == "15":
        visible = re.sub(r"<!--.*?-->", "", page, flags=re.S)
        problems += [f"0.12-only text on the 15.0 page: {w!r}" for w in ONLY_0_12 if w.lower() in visible.lower()]
    for bad in ("<script", "<style", "<link", "<iframe", "<form", " onclick=", " onload=", "javascript:", "list-style"):
        if bad in page.lower():
            problems.append(f"{bad.strip()} is in the page")
    for internal in ("PORT_NOTES", "claude/", "Planned screenshot", "worktree", "localhost:"):
        if internal in page:
            problems.append(f"internal text {internal!r} is in the page")
    for style in re.findall(r'\sstyle="([^"]*)"', page):
        for prop in re.findall(r"([\w-]+)\s*:", style):
            if prop.lower() not in STYLE_WHITELIST:
                problems.append(f"inline style {prop!r} is not on Odoo's whitelist")
    ids = re.findall(r'\sid="([^"]+)"', page)
    if len(ids) != len(set(ids)):
        problems.append("an id is used twice")
    for anchor in sorted(set(re.findall(r'href="#([^"]+)"', page))):
        if anchor not in ids:
            problems.append(f"link to #{anchor} has no target")
    panes = set(re.findall(r'<div class="tab-pane[^"]*" id="([^"]+)"', page))
    tabs = re.findall(r'<a class="nav-link[^"]*"[^>]*href="#([^"]+)"[^>]*data-bs-toggle="tab"', page)
    if sorted(tabs) != sorted(panes):
        problems.append(f"tabs {sorted(tabs)} and panes {sorted(panes)} differ")
    for group in re.findall(r'<div class="nav nav-tabs".*?</div>', page, re.S):
        if group.count('class="nav-link active"') != 1:
            problems.append("a tab group must have exactly one active tab")
    active_panes = re.findall(r'<div class="tab-pane fade show active"', page)
    if len(active_panes) != page.count('class="nav nav-tabs"'):
        problems.append("each tab group needs exactly one pane shown on load")
    if not all(t.startswith("styd-") for t in ids):
        problems.append("every id must start with styd- (no clash with the store's own ids)")
    return entries, sorted(set(problems), key=problems.index)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("series", choices=SERIES)
    ap.add_argument("--out", help="write the page here")
    ap.add_argument("--check", action="store_true", help="build in memory and print PASS or FAIL")
    ap.add_argument("--reference-ref", default=DEFAULT_REFERENCE, help="branch holding the 18.0 reference page")
    ap.add_argument("--reference-file", help="read the 18.0 reference page from this file instead")
    ap.add_argument("--history-from", help="file with the page now live on that version (default: git show origin/<v>.0)")
    ap.add_argument("--blocks-15", default=str(BLOCKS_15), help="the 15.0 blocks (default: tools/store_page_15_blocks.html)")
    ap.add_argument("--full-history", action="store_true", help="copy the live history word for word, not condensed")
    args = ap.parse_args()
    if not args.out and not args.check:
        ap.error("give --out FILE or --check")
    reference = Path(args.reference_file).read_text(encoding="utf-8") if args.reference_file else git_show(args.reference_ref)
    live = Path(args.history_from).read_text(encoding="utf-8") if args.history_from else git_show(f"origin/{args.series}.0")
    blocks = blocks_15(Path(args.blocks_15).read_text(encoding="utf-8")) if args.series == "15" else None
    page, live_versions = build(reference, live, args.series, args.full_history, blocks)
    entries, problems = check(page, args.series, live_versions, args.full_history)
    if args.series == "18" and not args.full_history and page != reference:
        problems.append("built for 18, the page differs from the reference: rebuild the reference with --out")
    if args.out:
        Path(args.out).write_text(page, encoding="utf-8", newline="\n")
    print(f"{args.series}.0 changelog: {', '.join(entries)} ({len(page.encode('utf-8')):,} bytes)")
    if problems:
        print("FAIL: " + "; ".join(problems))
        sys.exit(1)
    print("PASS")


if __name__ == "__main__":
    main()
