#!/usr/bin/env python3
"""Make the 0.12 store page of one Odoo version from the 18.0 reference page.

    python tools/store_page_for_version.py 16 --out index_16.html
    python tools/store_page_for_version.py 16 --check          # builds in memory, prints PASS or FAIL

What it does, and nothing else:
  1. Reads the reference page (written on 18.0): by default `styd_odoo_bridge/static/description/index.html` on the branch
     claude/bridge-0-12-store-rewrite-18-0. Use --reference-ref BRANCH or --reference-file FILE for another one.
  2. Changes the version numbers: every "18.0" becomes "<v>.0" (the line under the hero, "Where it works", the footer).
  3. Rewrites the changelog history (every entry older than 0.12.0). The versions listed are the ones the page live on
     origin/<v>.0 lists today, so a version never lists a release it never had (0.11.10 exists only on 18.0). Each one gets
     the short lines of HISTORY below, with the lines that differ per Odoo version. --full-history copies the live entries
     word for word instead (the behaviour before the condensed changelog).

Built for 18 it gives the reference page back, byte for byte: --check says so.

Needs the remote-tracking branches origin/16.0 ... origin/20.0 (git fetch origin). It only reads git: it never commits,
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
REPO = Path(__file__).resolve().parent.parent
SERIES = ("16", "17", "18", "19", "20")

# Short changelog lines of the releases before 0.12.0. A line is a string (every version that lists the release) or a
# dict {series: line} with "*" for the others; a series mapped to None does not get that line.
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
            "16": "Fix: an upgrade can no longer fail because of fields that other installed apps make required.",
            "17": "Fix: an upgrade can no longer fail because of fields that other installed apps make required.",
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
        {"16": "Access log: new on Odoo 16.", "*": None},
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


def history_of(page):
    """(offset of the first entry older than 0.12.0, offset just after the last entry's </ul>, [those versions])."""
    start = page.index("<!-- CHANGELOG -->")
    end = page.index("</section>", start)
    hits = list(H3.finditer(page, start, end))
    versions = [m.group(1) for m in hits]
    skip = 1 if versions and versions[0] == "0.12.0" else 0
    last = page.rindex("</ul>", start, end) + len("</ul>")
    return hits[skip].start(), last, versions[skip:]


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


def build(reference, live, series, full_history=False):
    cut, last, _ = history_of(reference)
    live_cut, live_last, live_versions = history_of(live)
    head, tail = reference[:cut], reference[last:]
    if series != "18":
        head, tail = head.replace("18.0", f"{series}.0"), tail.replace("18.0", f"{series}.0")
    history = live[live_cut:live_last] if full_history else condensed(reference, live_versions, series)
    return head + history + tail, live_versions


def text_of(fragment):
    return htmllib.unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


def check(page, series, live_versions, full_history=False):
    problems = []
    entries = H3.findall(page)
    if not entries or entries[0] != "0.12.0":
        problems.append(f"first entry is {entries[:1]}, expected 0.12.0")
    if ("0.11.10" in entries) != (series == "18"):
        problems.append("0.11.10 must be listed on 18.0 only")
    if entries[1:] != live_versions:
        problems.append(f"history {entries[1:]} differs from the live page {live_versions}")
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
    if f"Version: {series}.0.0.12.0" not in page:
        problems.append(f"the footer does not say {series}.0.0.12.0")
    for bad in ("<script", "<style", "<link", "<iframe", "<form", " onclick=", " onload=", "javascript:"):
        if bad in page.lower():
            problems.append(f"{bad.strip()} is in the page")
    for internal in ("PORT_NOTES", "claude/", "Planned screenshot", "worktree", "localhost:"):
        if internal in page:
            problems.append(f"internal text {internal!r} is in the page")
    ids = set(re.findall(r'\sid="([^"]+)"', page))
    for anchor in sorted(set(re.findall(r'href="#([^"]+)"', page))):
        if anchor not in ids:
            problems.append(f"link to #{anchor} has no target")
    return entries, problems


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("series", choices=SERIES)
    ap.add_argument("--out", help="write the page here")
    ap.add_argument("--check", action="store_true", help="build in memory and print PASS or FAIL")
    ap.add_argument("--reference-ref", default=DEFAULT_REFERENCE, help="branch holding the 18.0 reference page")
    ap.add_argument("--reference-file", help="read the 18.0 reference page from this file instead")
    ap.add_argument("--history-from", help="file with the page now live on that version (default: git show origin/<v>.0)")
    ap.add_argument("--full-history", action="store_true", help="copy the live history word for word, not condensed")
    args = ap.parse_args()
    if not args.out and not args.check:
        ap.error("give --out FILE or --check")
    reference = Path(args.reference_file).read_text(encoding="utf-8") if args.reference_file else git_show(args.reference_ref)
    live = Path(args.history_from).read_text(encoding="utf-8") if args.history_from else git_show(f"origin/{args.series}.0")
    page, live_versions = build(reference, live, args.series, args.full_history)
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
