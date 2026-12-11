#!/usr/bin/env python3
"""Make the 0.12 store page of one Odoo version from the 18.0 reference page.

    python tools/store_page_for_version.py 16 --out index_16.html
    python tools/store_page_for_version.py 16 --check          # builds in memory, prints PASS or FAIL

What it does, and nothing else:
  1. Reads the reference page (written on 18.0): by default `styd_odoo_bridge/static/description/index.html` on the branch
     claude/bridge-0-12-store-rewrite-bf310c. Use --reference-ref BRANCH (for example claude/bridge-0-12-store-page-e833eb)
     or --reference-file FILE for another one.
  2. Changes the version numbers: every "18.0" becomes "<v>.0" (hero badge, the "Odoo AI reporting" paragraph, the footer).
  3. Replaces the changelog history (every entry older than 0.12.0) with the history of the page that is live on
     origin/<v>.0 today, word for word. A version then never lists a release it never had: 0.11.10 exists only on 18.0, and
     0.11.0 and 0.11.1 keep the wording each store already shows.

Needs the remote-tracking branches origin/16.0 ... origin/20.0 (git fetch origin). It only reads git: it never commits,
pushes or changes a branch or a worktree.
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

PAGE = "styd_odoo_bridge/static/description/index.html"
DEFAULT_REFERENCE = "claude/bridge-0-12-store-rewrite-bf310c"
H3 = re.compile(r'\n[ \t]*<h3 style="font-size: 16px; font-weight: 800[^>]*>(\d+\.\d+\.\d+)</h3>')
REPO = Path(__file__).resolve().parent.parent


def git_show(ref):
    run = subprocess.run(["git", "-C", str(REPO), "show", f"{ref}:{PAGE}"], capture_output=True, text=True, encoding="utf-8")
    if run.returncode:
        sys.exit(f"cannot read {ref}:{PAGE}: {run.stderr.strip()}")
    return run.stdout


def history_of(html):
    """(offset of the first entry older than 0.12.0, offset of the end of the changelog section, [those versions])."""
    start = html.index("<!-- CHANGELOG -->")
    end = html.index("</section>", start)
    hits = list(H3.finditer(html, start, end))
    versions = [m.group(1) for m in hits]
    skip = 1 if versions and versions[0] == "0.12.0" else 0
    return hits[skip].start(), end, versions[skip:]


def build(reference, live, series):
    cut, end, _ = history_of(reference)
    live_cut, live_end, live_versions = history_of(live)
    head, tail = reference[:cut], reference[end:]
    if series != "18":
        head, tail = head.replace("18.0", f"{series}.0"), tail.replace("18.0", f"{series}.0")
    return head + live[live_cut:live_end] + tail, live_versions


def check(page, series, live_versions):
    problems = []
    entries = H3.findall(page)
    if not entries or entries[0] != "0.12.0":
        problems.append(f"first entry is {entries[:1]}, expected 0.12.0")
    if ("0.11.10" in entries) != (series == "18"):
        problems.append("0.11.10 must be listed on 18.0 only")
    if entries[1:] != live_versions:
        problems.append(f"history {entries[1:]} differs from the live page {live_versions}")
    if series != "18" and "18.0" in page:
        problems.append('"18.0" is still in the page')
    if f"Version: {series}.0.0.12.0" not in page:
        problems.append(f"the footer does not say {series}.0.0.12.0")
    for bad in ("<script", "<style", "<link", "<iframe", "<form"):
        if bad in page:
            problems.append(f"{bad} is in the page")
    return entries, problems


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("series", choices=["16", "17", "18", "19", "20"])
    ap.add_argument("--out", help="write the page here")
    ap.add_argument("--check", action="store_true", help="build in memory and print PASS or FAIL")
    ap.add_argument("--reference-ref", default=DEFAULT_REFERENCE, help="branch holding the 18.0 reference page")
    ap.add_argument("--reference-file", help="read the 18.0 reference page from this file instead")
    ap.add_argument("--history-from", help="file with the page now live on that version (default: git show origin/<v>.0)")
    args = ap.parse_args()
    if not args.out and not args.check:
        ap.error("give --out FILE or --check")
    reference = Path(args.reference_file).read_text(encoding="utf-8") if args.reference_file else git_show(args.reference_ref)
    live = Path(args.history_from).read_text(encoding="utf-8") if args.history_from else git_show(f"origin/{args.series}.0")
    page, live_versions = build(reference, live, args.series)
    entries, problems = check(page, args.series, live_versions)
    if args.out:
        Path(args.out).write_text(page, encoding="utf-8", newline="\n")
    print(f"{args.series}.0 changelog: {', '.join(entries)}")
    if problems:
        print("FAIL: " + "; ".join(problems))
        sys.exit(1)
    print("PASS")


if __name__ == "__main__":
    main()
