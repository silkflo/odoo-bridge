#!/usr/bin/env python3
"""Discuss style probe: which message elements survive Odoo's HTML sanitizer
and how they render in Discuss, on Odoo 16 to 20.

For each version it:
  1. takes styd_odoo_bridge from that version's git ref (git archive, no checkout),
  2. starts PostgreSQL and a fresh database with mail + the module (Docker),
  3. posts one probe message through the module's answer path
     (styd.discuss.question._post_bot) in the admin's chat with the bot,
     plus one message with a PNG and a CSV attachment,
  4. saves the HTML sent and the HTML stored, and diffs them per element,
  5. serves Odoo, opens Discuss in headless Chromium (Playwright), takes light
     and dark screenshots, dumps computed styles and tries each record link,
  6. removes everything it started (unless --keep).

One Odoo at a time. Fictional data only. Changes nothing in the module.

    python tools/discuss_probe/discuss_probe.py                 # 16 17 18 19 20
    python tools/discuss_probe/discuss_probe.py 18 --keep       # one version, keep the stack
    python tools/discuss_probe/discuss_probe.py 17 --no-screens # sanitizer only

Needs Docker, git, Python 3.8+; screenshots need `pip install playwright` and
`playwright install chromium`. Results go to docs/discuss_probe/<version>/.
"""
import argparse
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))
import elements  # noqa: E402

DEFAULT_REFS = {
    16: "claude/bridge-0-12-port-16-0",
    17: "claude/bridge-0-12-port-17-0-a3c257",
    18: "claude/bridge-0-12-port-18-0-fb740f",
    19: "claude/bridge-0-12-port-19-0",
    20: "claude/bridge-0-12-20-0-catchup",
}
DEFAULT_IMAGES = {
    16: "odoo:16.0-20250909",
    17: "odoo:17.0-20260908",
    18: "odoo:18.0-20261015",
    19: "odoo:19.0-20260528",
    20: "odoo:20.0-20261112",
}
PREFIX = "styd-dprobe"
MARK = re.compile(r"\[\[(E\d\d[a-z]?)\]\]")


def log(msg):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def run(cmd, check=True, stdin=None, logfile=None):
    proc = subprocess.run(cmd, input=stdin.encode() if stdin is not None else None,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = proc.stdout.decode("utf-8", "replace")
    if logfile:
        with open(logfile, "a", encoding="utf-8", newline="\n") as fh:
            fh.write("$ %s\n%s\n" % (" ".join(cmd[:12]), out))
    if check and proc.returncode:
        raise RuntimeError("failed (%s): %s\n%s" % (proc.returncode, " ".join(cmd[:8]), out[-3000:]))
    return out


# ---------------------------------------------------------------------------
# sanitizer diff
# ---------------------------------------------------------------------------
class Features(HTMLParser):
    """Tags, attributes, classes, style declarations and link targets in a fragment."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.f = set()
        self.text = []

    def handle_starttag(self, tag, attrs):
        self.f.add("tag:" + tag)
        for name, value in attrs:
            self.f.add("attr:%s@%s" % (tag, name))
            if name == "class":
                self.f.update("class:" + c for c in (value or "").split())
            elif name == "style":
                for decl in (value or "").split(";"):
                    if ":" in decl:
                        k, v = decl.split(":", 1)
                        self.f.add("style:%s:%s" % (k.strip().lower(), v.strip()))
            elif name in ("href", "src", "target", "rel", "open"):
                self.f.add("%s:%s=%s" % (name, tag, value))

    handle_startendtag = handle_starttag

    def handle_data(self, data):
        self.text.append(data)


def features(fragment):
    p = Features()
    p.feed(fragment)
    p.close()
    return p.f, re.sub(r"\s+", " ", "".join(p.text)).strip()


def segments(html):
    parts = MARK.split(html)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def diff_bodies(sent, stored):
    s_sent, s_stored = segments(sent), segments(stored)
    out = {}
    for code, title, _html in elements.ELEMENTS:
        if code not in s_stored:
            out[code] = {"title": title, "segment_missing": True}
            continue
        f_sent, t_sent = features(s_sent[code])
        f_stored, t_stored = features(s_stored[code])
        out[code] = {
            "title": title,
            "removed": sorted(f_sent - f_stored),
            "added": sorted(f_stored - f_sent),
            "text_kept": t_sent == t_stored,
            "text_sent": t_sent if t_sent != t_stored else None,
            "text_stored": t_stored if t_sent != t_stored else None,
        }
    return out


# ---------------------------------------------------------------------------
# browser
# ---------------------------------------------------------------------------
JS_ROOT = r"""
() => {
  const ps = [...document.querySelectorAll('p')].filter(p => p.textContent.trim().startsWith('[[E01]]'));
  if (!ps.length) return null;
  let root = ps[0].parentElement;
  while (root && !root.textContent.includes('[[E15]]')) root = root.parentElement;
  return root;
}
"""

JS_DUMP = r"""
(root) => {
  const out = []; let code = 'head';
  const body = getComputedStyle(root);
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
  let n = walker.currentNode;
  while (n) {
    const m = n.tagName === 'P' && n.textContent.match(/^\s*\[\[(E\d\d[a-z]?)\]\]/);
    if (m) code = m[1];
    else if (n !== root) {
      const cs = getComputedStyle(n);
      const before = getComputedStyle(n, '::before');
      const r = n.getBoundingClientRect();
      out.push({code, tag: n.tagName.toLowerCase(), cls: n.getAttribute('class') || '',
        text: (n.textContent || '').trim().slice(0, 40),
        color: cs.color, bg: cs.backgroundColor, fontSize: cs.fontSize, fontWeight: cs.fontWeight,
        fontFamily: cs.fontFamily.slice(0, 60), textAlign: cs.textAlign, display: cs.display,
        border: cs.borderTopWidth + ' ' + cs.borderTopStyle + ' ' + cs.borderTopColor,
        padding: cs.paddingTop + ' ' + cs.paddingLeft, opacity: cs.opacity, radius: cs.borderTopLeftRadius,
        beforeContent: before.content, beforeFont: before.fontFamily.slice(0, 30),
        w: Math.round(r.width), h: Math.round(r.height),
        open: n.tagName === 'DETAILS' ? n.open : undefined,
        natural: n.tagName === 'IMG' ? n.naturalWidth : undefined,
        href: n.getAttribute('href') || undefined});
    }
    n = walker.nextNode();
  }
  return {bodyColor: body.color, bodyBg: getComputedStyle(document.body).backgroundColor,
          bodyFont: body.fontSize, elements: out};
}
"""

JS_LINKS = r"""
(root) => {
  const marks = {};
  root.querySelectorAll('p').forEach(p => {
    const m = p.textContent.match(/^\s*\[\[(E\d\d[a-z]?)\]\]/); if (m) marks[m[1]] = p; });
  const res = [];
  for (const [code, next] of [['E05', 'E05b'], ['E05b', 'E06'], ['E11', 'E12']]) {
    const a = marks[code], b = marks[next];
    root.querySelectorAll('a').forEach(el => {
      if (a && b && (a.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING)
          && (b.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_PRECEDING)) {
        res.push({code, text: el.textContent.trim(), href: el.getAttribute('href'),
                  target: el.getAttribute('target'), cls: el.getAttribute('class')});
      }
    });
  }
  return res;
}
"""


def discuss_url(base, major, model, channel_id):
    if major >= 18:
        return "%s/odoo/discuss?active_id=%s_%s" % (base, model, channel_id)
    return "%s/web#action=mail.action_discuss&active_id=%s_%s" % (base, model, channel_id)


def browser_checks(base, major, probe, out_dir, db, args):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log("playwright not installed: no screenshots (pip install playwright; playwright install chromium)")
        return None
    url = discuss_url(base, major, probe["channel_model"], probe["channel_id"])
    report = {"discuss_url": url.replace(base, ""), "modes": {}, "links": []}
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        modes = ("light", "dark") if args.dark else ("light",)
        for mode in modes:
            ctx = browser.new_context(viewport={"width": 1400, "height": 4200}, device_scale_factor=1)
            if mode == "dark":
                ctx.add_cookies([{"name": "color_scheme", "value": "dark", "url": base}])
            page = ctx.new_page()
            login(page, base, db)
            try:
                open_chat(page, url)
            except Exception:
                page.screenshot(path=str(out_dir / "failure.png"))
                (out_dir / "failure.html").write_text(page.content(), "utf-8", newline="\n")
                raise
            page.wait_for_timeout(2500)
            root = page.evaluate_handle(JS_ROOT)
            dump = page.evaluate(JS_DUMP, root)
            dark_loaded = page.evaluate(
                "() => [...document.querySelectorAll('link[rel=stylesheet]')].some(l => /dark/.test(l.href))")
            # Community ships the dark bundle's hooks but not its colour variables
            # (they are in web_enterprise): the page then looks exactly like light.
            report["modes"][mode] = {"dark_bundle_loaded": dark_loaded, "body": {k: v for k, v in dump.items()
                                                                                 if k != "elements"}}
            (out_dir / ("computed_%s.json" % mode)).write_text(
                json.dumps(dump, indent=1, ensure_ascii=False), "utf-8", newline="\n")
            shoot(page, out_dir / ("discuss_%s.png" % mode))
            if mode == "light":
                report["links"] = link_clicks(page, url, root)
            ctx.close()
        browser.close()
    return report


def open_chat(page, url):
    """The admin's chat with the bot. Odoo 16 ignores active_id in the URL and
    opens the Inbox: then click the chat in the Discuss sidebar."""
    page.goto(url)
    done = "() => document.body.innerText.includes('[[E15]]')"
    try:
        page.wait_for_function(done, timeout=15000)
    except Exception:  # noqa: BLE001
        page.get_by_text("Speak To Your Database", exact=True).first.click()
        page.wait_for_function(done, timeout=60000)


def login(page, base, db):
    page.goto("%s/web/login?db=%s" % (base, db))
    page.fill("input[name=login]", "admin")
    page.fill("input[name=password]", "admin")  # fresh throwaway local database
    page.click("button[type=submit]")
    page.wait_for_url(re.compile(r".*/(web|odoo)([#?/].*)?$"), timeout=60000)
    page.wait_for_timeout(1000)


def shoot(page, path):
    """The probe message and the attachment message, cut from a tall page."""
    box = page.evaluate(r"""() => {
      const sel = '.o-mail-Message, .o_Message';
      const msgs = [...document.querySelectorAll(sel)].filter(m =>
        m.innerText.includes('[[E01]]') || m.innerText.includes('Attachments: a PNG'));
      if (!msgs.length) return null;
      const rs = msgs.map(m => m.getBoundingClientRect());
      const x = Math.min(...rs.map(r => r.left)), y = Math.min(...rs.map(r => r.top));
      const r2 = Math.max(...rs.map(r => r.right)), b = Math.max(...rs.map(r => r.bottom));
      return {x: Math.max(0, x - 8), y: Math.max(0, y - 8), width: r2 - x + 16, height: b - y + 16};
    }""")
    if box:
        page.screenshot(path=str(path), clip=box)
    else:
        page.screenshot(path=str(path), full_page=True)


def link_clicks(page, url, root):
    """Click each record link and the STYD button once: does it open in-app?"""
    links = page.evaluate(JS_LINKS, root)
    results = []
    for i, link in enumerate(links):
        open_chat(page, url)
        page.wait_for_timeout(1500)
        page.evaluate("() => { window.__probeMark = 1; }")
        handle = page.evaluate_handle(JS_ROOT)
        anchors = page.evaluate_handle(
            "(root) => { const out = []; root.querySelectorAll('a').forEach(a => out.push(a)); return out; }", handle)
        target = None
        for j in range(page.evaluate("(a) => a.length", anchors)):
            el = page.evaluate_handle("([a, j]) => a[j]", [anchors, j])
            if el.evaluate("(e) => e.textContent.trim()") == link["text"] and \
                    el.evaluate("(e) => e.getAttribute('href')") == link["href"] and \
                    el.evaluate("(e) => e.getAttribute('class')") == link["cls"]:
                target = el
                break
        res = dict(link)
        if target is None:
            res["result"] = "not found"
            results.append(res)
            continue
        popups = []

        def on_page(new_page, popups=popups):
            popups.append(new_page)
        page.context.on("page", on_page)
        before = page.url
        try:
            target.as_element().click(timeout=5000)
        except Exception as exc:  # noqa: BLE001
            res["click_error"] = str(exc)[:200]
        page.wait_for_timeout(3500)
        page.context.remove_listener("page", on_page)
        state = page.evaluate("""() => ({
            mark: window.__probeMark === 1,
            form: !!document.querySelector('.o_form_view'),
            breadcrumb: (document.querySelector('.o_breadcrumb, .breadcrumb') || {}).innerText || '',
            dialog: !!document.querySelector('.modal.show, .o_dialog'),
            card: !!document.querySelector('.o_avatar_card, .o-mail-AvatarCard, .o_AvatarCard, .popover')})""")
        res.update(url_before=before.split("#")[-1][-80:], url_after=page.url[-90:],
                   same_page_no_reload=state["mark"], form_view=state["form"],
                   breadcrumb=state["breadcrumb"].replace("\n", " > ")[:80], dialog=state["dialog"],
                   popover=state["card"], popup=[p.url for p in popups])
        for p in popups:
            p.close()
        results.append(res)
    return results


# ---------------------------------------------------------------------------
# one version
# ---------------------------------------------------------------------------
def probe_version(major, args, out_root):
    ref = args.refs.get(major, DEFAULT_REFS[major])
    image = args.images.get(major, DEFAULT_IMAGES[major])
    out_dir = out_root / str(major)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    logfile = out_dir / "docker.log"
    tmp = Path(tempfile.mkdtemp(prefix="styd-dprobe-%d-" % major))
    tree = tmp / "addons"
    tree.mkdir()
    sha = run(["git", "-C", str(REPO), "rev-parse", ref]).strip()
    data = subprocess.run(["git", "-C", str(REPO), "archive", "--format=tar", ref, "styd_odoo_bridge"],
                          stdout=subprocess.PIPE, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        if sys.version_info >= (3, 12):
            tar.extractall(tree, filter="data")
        else:
            tar.extractall(tree)
    manifest = (tree / "styd_odoo_bridge" / "__manifest__.py").read_text("utf-8")
    version = re.search(r'"version":\s*"([^"]+)"', manifest).group(1)
    log("Odoo %d: %s (%s, module %s), image %s" % (major, ref, sha[:9], version, image))

    pg, vol, srv, db = "%s-pg-%d" % (PREFIX, major), "%s-vol-%d" % (PREFIX, major), "%s-odoo-%d" % (PREFIX, major), \
        "probe%d" % major
    for name in (pg, srv):
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    subprocess.run(["docker", "volume", "rm", "-f", vol], capture_output=True)
    try:
        run(["docker", "volume", "create", vol], logfile=logfile)
        run(["docker", "run", "-d", "--name", pg, "-e", "POSTGRES_USER=odoo", "-e", "POSTGRES_PASSWORD=odoo",
             "-e", "POSTGRES_DB=postgres", args.pg_image, "-c", "fsync=off"], logfile=logfile)
        for _ in range(60):
            if subprocess.run(["docker", "exec", pg, "pg_isready", "-U", "odoo"], capture_output=True).returncode == 0:
                break
            time.sleep(1)
        time.sleep(2)
        pg_host = run(["docker", "inspect", "-f", "{{.NetworkSettings.IPAddress}}", pg]).strip()
        run(["docker", "run", "--rm", "--user", "root", "--entrypoint", "bash", "--mount",
             "type=volume,source=%s,target=/var/lib/odoo" % vol, image, "-c", "chown -R odoo /var/lib/odoo"],
            logfile=logfile)
        base_cmd = ["--mount", "type=bind,source=%s,target=/mnt/extra-addons,readonly" % tree,
                    "--mount", "type=volume,source=%s,target=/var/lib/odoo" % vol,
                    "-e", "HOST=%s" % pg_host, "-e", "USER=odoo", "-e", "PASSWORD=odoo"]
        odoo_args = ["-d", db, "--addons-path=/mnt/extra-addons", "--max-cron-threads=0"]
        demo = [] if major >= 19 else ["--without-demo=all"]
        log("  installing mail + styd_odoo_bridge")
        run(["docker", "run", "--rm"] + base_cmd + [image, "odoo"] + odoo_args +
            ["-i", "mail,styd_odoo_bridge", "--stop-after-init"] + demo, logfile=logfile)

        log("  posting the probe message")
        script = "import json\nPROBE_INPUT = json.loads(%r)\n" % json.dumps({"body": elements.build_body()})
        script += (HERE / "probe_shell.py").read_text("utf-8")
        out = run(["docker", "run", "--rm", "-i"] + base_cmd + [image, "odoo", "shell"] + odoo_args + ["--no-http"],
                  stdin=script, logfile=logfile)
        m = re.search(r"PROBE_JSON_BEGIN\s*(\{.*\})\s*PROBE_JSON_END", out, re.S)
        if not m:
            raise RuntimeError("probe shell printed no result; see %s" % logfile)
        probe = json.loads(m.group(1))
        (out_dir / "sent.html").write_text(probe["sent"], "utf-8", newline="\n")
        (out_dir / "stored.html").write_text(probe["stored"], "utf-8", newline="\n")
        report = {"odoo": major, "image": image, "module_ref": ref, "module_sha": sha, "module_version": version,
                  "probe": {k: v for k, v in probe.items() if k not in ("sent", "stored")},
                  "sanitizer_diff": diff_bodies(probe["sent"], probe["stored"])}

        if not args.no_screens:
            log("  serving Odoo for screenshots on 127.0.0.1:%d" % args.port)
            run(["docker", "run", "-d", "--name", srv, "-p", "127.0.0.1:%d:8069" % args.port] + base_cmd +
                [image, "odoo"] + odoo_args + ["--db-filter=^%s$" % db], logfile=logfile)
            base = "http://127.0.0.1:%d" % args.port
            for _ in range(120):
                try:
                    if urllib.request.urlopen(base + "/web/login", timeout=5).status == 200:
                        break
                except Exception:  # noqa: BLE001
                    time.sleep(1)
            report["browser"] = browser_checks(base, major, probe, out_dir, db, args)
        (out_dir / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), "utf-8",
                                             newline="\n")
        log("  done: %s" % out_dir)
        return report
    finally:
        if args.keep:
            log("  kept: %s, %s, volume %s" % (pg, srv, vol))
        else:
            for name in (srv, pg):
                subprocess.run(["docker", "rm", "-f", name], capture_output=True)
            subprocess.run(["docker", "volume", "rm", "-f", vol], capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)


def pairs(values):
    out = {}
    for v in values or ():
        k, _, val = v.partition("=")
        out[int(k)] = val
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("versions", nargs="*", type=int, default=[16, 17, 18, 19, 20])
    ap.add_argument("--ref", action="append", help="VERSION=git-ref of the module (default: the 0.12 port branches)")
    ap.add_argument("--image", action="append", help="VERSION=docker image")
    ap.add_argument("--pg-image", default="postgres:16")
    ap.add_argument("--port", type=int, default=28990)
    ap.add_argument("--out", default=str(REPO / "docs" / "discuss_probe"))
    ap.add_argument("--no-screens", action="store_true")
    ap.add_argument("--dark", action="store_true",
                    help="also a pass with the color_scheme=dark cookie (only changes anything on an Enterprise "
                         "image: Community has no dark colour variables)")
    ap.add_argument("--keep", action="store_true", help="keep the containers and volume of the last version")
    args = ap.parse_args()
    args.refs, args.images = pairs(args.ref), pairs(args.image)
    out_root = Path(args.out).resolve()
    failed = []
    for major in args.versions:  # one Odoo at a time
        try:
            probe_version(major, args, out_root)
        except Exception as exc:  # noqa: BLE001
            log("Odoo %d FAILED: %s" % (major, exc))
            failed.append(major)
    if failed:
        sys.exit("failed: %s" % failed)


if __name__ == "__main__":
    main()
