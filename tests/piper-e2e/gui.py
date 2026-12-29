#!/usr/bin/env python3
"""tests/piper-e2e/gui.py - the GUI regression gate: every view, dialog and the palette under every feature preset, at
two widths, with the DOM scans of tests/piper-e2e/scans on each screen. Self-checking: exit 0 = no finding, 1 = findings,
2 = the harness could not run (no agent-browser, serve.py did not come up).

Starts tests/piper-e2e/serve.py (own PIPER_HOME, fake-hole, fake GitLab; killed by PID at the end) unless --url names a
running one, and drives a headless Chromium with `agent-browser` (AGENT_BROWSER=<path> overrides the one on PATH).
Per preset (basic, dev, all; POST /api/features) and width (1024, 1920) it opens the session tabs, the global views,
the grid, the agent drawer, the main dialogs, the palette, the session menu and every Settings section, and fails on:
  - a scan finding: rlo.js (raw bidi / split ZWJ), clip.js (text cut without an ellipsis), reach.js (a control that
    cannot be clicked) - see scans/*.js
  - a JS error, unhandled rejection, console.error/warn, or an HTTP answer >= 400 / a failed request (scans/errors.js)
  - a view that does not open, or a module's command / icon / tab that is shown while the module is off (or vice versa)
Known, accepted findings go to scans/allow.json ({"scan", "match" (regex), "why", optional "screen"
(regex) and "width_max"}) - the one place
to look for them; the summary still lists every allowed hit.
Prints one line per finding, then a JSON summary (also <out>/gui.json); screenshots of failing screens go to <out>.

Run OUTSIDE any sandbox:  python3 tests/piper-e2e/gui.py [--port 17961] [--url URL] [--presets basic,dev,all]
    [--widths 1024,1920] [--out DIR]
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SCANS = os.path.join(HERE, "scans")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "piper"))
import testsandbox  # noqa: E402  only inside the OS sandbox of scripts/piper-sandbox.py
testsandbox.require()
sys.path.pop(0)
ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("--port", type=int, default=17961, help="serve.py's port (it also takes +1, +2, +7, +9)")
ap.add_argument("--url", default="", help="a running serve.py's GUI url with #token=... (no serve.py started)")
ap.add_argument("--presets", default="basic,dev,all")
ap.add_argument("--widths", default="1024,1920")
ap.add_argument("--profile", action="store_true", help="report browser command and settling counts/times (no command payloads)")
ap.add_argument("--out", default="", help="summary + screenshots of failing screens (default: a temp dir)")
ap.add_argument("--security-settings-only", action="store_true", help="verify Claude Security redesign against the real isolated piperd (use --security-tree)")
ap.add_argument("--security-required-only", action="store_true", help="verify legacy profile migration, custom preservation and mandatory cards (use --security-tree)")
ap.add_argument("--security-tree", action="store_true", help="verify Security profiles and direct details with the tree enabled")
ap.add_argument("--approvals-only", action="store_true", help="exercise session approval cards only (also part of the full walk)")
ap.add_argument("--grid-only", action="store_true", help="exercise grid interactions only (also part of the full walk)")
ap.add_argument("--project-options-only", action="store_true", help="exercise project start preferences only (also part of the full gate)")
ap.add_argument("--clipboard-only", action="store_true", help="exercise terminal clipboard interactions only (also part of the full gate)")
ap.add_argument("--inbox-notifications-only", action="store_true", help="verify historical inbox rows stay silent and real new events notify once")
ap.add_argument("--alerts-only", action="store_true", help="exercise alert expiry and Clear all positioning")
ap.add_argument("--database-only", action="store_true", help="exercise database overview search and grid chooser")
ap.add_argument("--overview-only", action="store_true", help="exercise the Overview icon folding and reopening the queue")
ap.add_argument("--limits-only", action="store_true", help="exercise compact plan usage, stale data and feature gates")
ap.add_argument("--sidebar-only", action="store_true", help="exercise compact sessions, search, header and Last turn")
ap.add_argument("--inspector-only", action="store_true", help="exercise Last turn placement, default fold and manual toggles")
ap.add_argument("--navigation-only", action="store_true", help="exercise Halo navigation, all tools, pins and keyboard control")
ap.add_argument("--walk-only", action="store_true", help="only the preset walks, from the state the whole gate walks in (its own shard; piper:e2e runs the whole gate)")
ap.add_argument("--update-banner", action="store_true", help="own fixture reports code_outdated for persistent update-banner geometry coverage")
ap.add_argument("--chrome-only", action="store_true", help="verify update banner, workspace bar and Agent drawer geometry and pointer actions")
ap.add_argument("--host-compact-only", action="store_true", help="real nine-pane HOST header with inline approval, then CSS content-box boundaries")
ap.add_argument("--approval-toast-only", action="store_true", help="real grid-capacity toasts never cover inline approval controls across viewports")
ap.add_argument("--session-launcher-only", action="store_true", help="verify compact New session combobox, task drafts, issue selection and fixed footer")
ap.add_argument("--session-images-only", action="store_true", help="verify clipboard images in New session, draft retention and atomic launch")
ap.add_argument("--pen-fidelity-only", action="store_true", help="capture Claude L1/L2/L3 with identical task and exact component geometry")
ap.add_argument("--session-feedback-only", action="store_true", help="verify session naming, expanded options, workflow, quiet GitLab and review tree/numbers")
ap.add_argument("--auto-title-only", action="store_true", help="verify empty-task sessions acquire stable conversation and issue names for both agents")
ap.add_argument("--log-recovery-only", action="store_true", help="verify native questions, failed persistence and unavailable snapshot history")
ap.add_argument("--quiet-only", action="store_true", help="complete Quiet window GUI/controller/mailbox regression")
ap.add_argument("--servers-only", action="store_true", help="verify native Servers settings, unified queue, host/runtime selection and isolated offline state")
ap.add_argument("--settings-only", action="store_true", help="Settings A: every section, themes, search, drafts, validation and saving")
ap.add_argument("--feedback-only", action="store_true", help="verify DB privacy, Markdown editing, index controls and per-session tools")
A = ap.parse_args()
if A.port == 17895 or ":17895/" in A.url:
    sys.exit("gui.py: never the live piperd (:17895)")
if A.url:   # it POSTs presets: only a serve.py on this machine's loopback, never the live ports
    import urllib.parse
    _u = urllib.parse.urlsplit(A.url)
    if _u.hostname not in ("127.0.0.1", "localhost") or (_u.port or 80) in (80, 17890, 17895, 17896):
        sys.exit("gui.py: --url must be a serve.py on 127.0.0.1:<its port>, not %s" % A.url.split("#")[0])
HEIGHT = {1024: 768}
SESSION = "piper-gui-%d" % os.getpid()
OUT = os.path.abspath(A.out) if A.out else tempfile.mkdtemp(prefix="piper-gui-")
os.makedirs(OUT, exist_ok=True)


def find_browser() -> str:
    ab = os.environ.get("AGENT_BROWSER") or "agent-browser"
    path = ab if os.path.isfile(ab) and os.access(ab, os.X_OK) else shutil.which(ab)
    if not path:
        print("gui.py: agent-browser not found (%s). Install it (npm i -g agent-browser && agent-browser install) "
              "or set AGENT_BROWSER=<path>." % ab, file=sys.stderr)
        sys.exit(2)
    return path


AB = find_browser()
TIMINGS: dict = {}


def record_timing(key: str, start: float) -> None:
    if A.profile:
        item = TIMINGS.setdefault(key, {"calls": 0, "seconds": 0.0})
        item["calls"] += 1
        item["seconds"] += time.perf_counter() - start


def ab(*args, timeout=60, session=SESSION) -> dict:
    env = dict(os.environ)
    if session != SESSION:   # the OS test sandbox otherwise gives all sessions the same Chrome profile
        env["AGENT_BROWSER_PROFILE"] = os.path.join(OUT, session + "-profile")
    started = time.perf_counter()
    try:
        r = subprocess.run([AB, "--session", session, "--json", *args], env=env, capture_output=True, text=True, timeout=timeout)
    finally:
        record_timing("browser:" + args[0], started)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"success": False, "error": (r.stdout + r.stderr).strip()[:500]}


def js(expr: str):
    """Evaluates expr in the page; a string result that is JSON comes back parsed."""
    r = ab("eval", expr)
    if not r.get("success"):
        raise RuntimeError("eval failed: %s" % r.get("error"))
    res = (r.get("data") or {}).get("result")
    if isinstance(res, str) and res[:1] in "{[":
        try:
            return json.loads(res)
        except ValueError:
            pass
    return res


def jq(s: str) -> str:
    return json.dumps(s)


def scan_src(name: str) -> str:
    with open(os.path.join(SCANS, name)) as f:
        return "\n".join(ln for ln in f.read().splitlines() if not ln.startswith("//"))


SETTLED = scan_src("settled.js")

SCAN_ALL = "JSON.stringify({rlo: %s, clip: %s, reach: %s, err: JSON.parse(%s)})" % (
    scan_src("rlo.js"), scan_src("clip.js"), scan_src("reach.js"), scan_src("errors.js"))
with open(os.path.join(SCANS, "allow.json")) as _f:
    ALLOW = [dict(a, rx=re.compile(a["match"])) for a in json.load(_f)]

KEY = """(k) => { const mac = /mac|iphone|ipad|ipod/i.test(navigator.platform);
  document.body.dispatchEvent(new KeyboardEvent('keydown', {key: k, code: k === 'Escape' ? 'Escape' : 'Key' + k.toUpperCase(),
    metaKey: k !== 'Escape' && mac, altKey: k !== 'Escape' && !mac, bubbles: true, cancelable: true})); }"""


def key(k: str) -> None:
    """Piper's ⌘-key (Alt off a Mac) as a synthetic keydown: real modifier chords are unreliable in headless Chromium."""
    js("(%s)(%s)" % (KEY, jq(k)))


def settle(extra=0.0) -> None:
    """Wait for rendered UI; explicit delays still test real polling/time behaviour."""
    started = time.perf_counter()
    try:
        js(SETTLED)
        if extra:
            time.sleep(extra)
            js(SETTLED)
    finally:
        record_timing("settle (includes browser calls)", started)


def reload() -> None:
    """Wait for the new document AND its initial session render, not just the HTML response."""
    js("window.__e2eOldPage = true")
    if not ab("reload").get("success"):
        raise RuntimeError("GUI reload failed")
    if not ab("wait", "--fn", "!window.__e2eOldPage && document.readyState === 'complete' && !!document.querySelector('#main > header')?.dataset.sid").get("success"):
        raise RuntimeError("GUI reload did not receive the initial application state")


def overlay_open() -> bool:
    return bool(js("!!document.querySelector('#overlay.open')"))


def close_overlay() -> None:
    # A confirmed discard must close its own hint together with the dialog. Track previous
    # notifications so this assertion never treats an unrelated/earlier toast as this hint.
    js("window.__e2eCloseToasts = new Set(document.querySelectorAll('#toasts .toast'))")
    for _ in range(3):
        if not overlay_open():
            break
        key("Escape")
        time.sleep(0.15)
    if overlay_open():
        ab("press", "Escape")
    if not overlay_open():
        hints = js("""(() => {
          const before=window.__e2eCloseToasts;
          const hints=[...document.querySelectorAll('#toasts .toast')].filter(t=>!before.has(t) && /^(The unfinished text will be discarded|The unfinished task or images will be discarded)/.test(t.textContent)).map(t=>t.textContent);
          delete window.__e2eCloseToasts;
          return hints;
        })()""")
        expect('discard hint closes with dialog', hints == [], 'a confirmed close left its discard hint over the next screen: ' + str(hints))


def palette_items() -> list:
    close_overlay()
    key("k")
    time.sleep(0.25)
    # 9.136: the Ended group is one "N ended" row - opened here so an ended session's row can be run
    js("document.querySelector('#overlay.open .pitem.punfold')?.click()")
    return js("JSON.stringify([...document.querySelectorAll('#overlay.open .pitem .name')].map(x => (x.querySelector('.plabel') ?? x).textContent))") or []


def palette_run(label: str) -> bool:
    """Runs a palette command by its exact label; False when the palette does not offer it."""
    items = palette_items()
    if label not in items:   # a second look: a state poll can move a row (live -> Ended) while the palette opens
        settle()
        items = palette_items()
    if label not in items:
        close_overlay()
        return False
    js("[...document.querySelectorAll('#overlay.open .pitem')].find(b => (b.querySelector('.plabel') ?? b.querySelector('.name')).textContent === %s).click()"
       % jq(label))
    settle()
    return True


def click(selector: str, text: str | None = None, attr: str = "") -> bool:
    cond = "true" if text is None else ("e.getAttribute(%s) === %s" % (jq(attr), jq(text)) if attr
                                        else "e.textContent.trim() === %s" % jq(text))
    ok = js("(() => { const e = [...document.querySelectorAll(%s)].find(e => %s && e.getBoundingClientRect().width > 0); "
            "if (!e) return false; e.click(); return true; })()" % (jq(selector), cond))
    if ok:
        settle()
    return bool(ok)


def click_start(selector: str, text: str) -> bool:
    """click() for a label with a count after it (a filter pill "All 2")"""
    ok = js("(() => { const e = [...document.querySelectorAll(%s)].find(e => e.textContent.trim().startsWith(%s) "
            "&& e.getBoundingClientRect().width > 0); if (!e) return false; e.click(); return true; })()" % (jq(selector), jq(text)))
    if ok:
        settle()
    return bool(ok)


def whole_queue(on: bool) -> bool:
    """N10-A: the whole queue instead of the strip (gui.py scanned the strip only); True = it changed.
    F01: the strip's "open" button is gone - the rail's Overview icon unfolds a folded queue."""
    if on:
        return bool(js("document.body.classList.contains('queue-mini')")) and click('#actbar button[aria-label="Overview"]') \
            and not js("document.body.classList.contains('queue-mini')")
    return click("[aria-label='collapse to the strip']")


def view() -> str:
    return (js("JSON.stringify(JSON.parse(localStorage.getItem('piper.last') || '{}'))") or {}).get("view", "")


def api(path: str, body=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None,
                                 method="POST" if body is not None else "GET",
                                 headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"null")


# ------------------------------------------------------------------ findings
FINDINGS: list = []
ALLOWED: list = []
SCREENS: list = []
CTX = {"preset": "", "width": 0}


def finding(screen: str, scan: str, line: str) -> None:
    rec = {"preset": CTX["preset"], "width": CTX["width"], "screen": screen, "scan": scan, "finding": line}
    for a in ALLOW:
        if a["scan"] == scan and a["rx"].search(line) and CTX["width"] <= a.get("width_max", 99999) \
                and re.search(a.get("screen", ""), screen):
            ALLOWED.append(dict(rec, why=a["why"]))
            return
    FINDINGS.append(rec)
    print("FAIL [%s %d] %s: %s %s" % (CTX["preset"], CTX["width"], screen, scan, line), flush=True)


def scan(screen: str, expected_errors: tuple[str, ...] = ()) -> None:
    settle()
    r = js(SCAN_ALL)
    SCREENS.append("%s/%d/%s" % (CTX["preset"], CTX["width"], screen))
    bad = len(FINDINGS)
    if not str(r["rlo"]).startswith("clean"):
        for ln in str(r["rlo"]).split(" | ")[0].splitlines():
            finding(screen, "rlo", ln)
    for name, ok in (("clip", "noclip"), ("reach", "reach-ok")):
        if r[name] != ok:
            for ln in str(r[name]).splitlines():
                finding(screen, name, ln)
    err = r["err"]
    if not isinstance(err, dict):
        finding(screen, "errors", "the error collector is not installed (init script did not run): %r" % err)
    else:
        for ln in err["errors"]:
            if ln not in expected_errors:
                finding(screen, "errors", ln)
    if len(FINDINGS) > bad:
        shot(screen)


def shot(screen: str) -> None:
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", "%s-%d-%s" % (CTX["preset"], CTX["width"], screen)) + ".png"
    ab("screenshot", os.path.join(OUT, name))


def expect(screen: str, cond: bool, what: str) -> bool:
    if not cond:
        finding(screen, "nav", what)
        shot(screen)
    return cond


def grid(on: bool) -> bool:
    """⌘G from the palette. Its label follows the grid (9.45): "Grid: up to n panes at once" / "Grid: its n panes"
    turns it on, "Grid: off (Single, ...)" off - matched by prefix, not by a copy of the label."""
    starts = ("Grid: up to ", "Grid: its ") if on else ("Grid: off",)
    label = next((x for x in palette_items() if x.startswith(starts)), None)
    if label is None:
        close_overlay()
        return False
    return palette_run(label)


# F03: the header's one "Beside ▾" replaced the Single | Grid segment, "+ Add pane", the layout menu
# button and the tabs' "Files pane" / "DB pane" toggles. Its menu (besideMenu in main.ts): .bitem rows Files, Database,
# HTTP, Host shell, "Another session… / Grid n" (closed grid; ⌘G restores n panes) or "Another session…" (open grid:
# an Add cell), Composer; then the Layout presets (.lcard) and, while the grid is open, .lfoot "Choose panes…" / "Single".
BESIDE_MENU = ".layoutmenu.besidemenu"
GRID_ITEM = "Another session…"
RESTORE_ITEM = "Restore previous layout"   # the saved pane count is its secondary caption
ADD_ITEM = "Another session…"           # the same row while the grid is open: an Add cell


def beside_close() -> None:
    if js("!!document.querySelector(%s)" % jq(BESIDE_MENU)):
        click(".layoutctl button.beside")   # the anchor toggles the menu (closeBeside)


def beside_menu() -> bool:
    """opens Beside ▾ afresh (a stale one closed first); False when it did not open"""
    beside_close()
    return click(".layoutctl button.beside") and bool(js("!!document.querySelector(%s)" % jq(BESIDE_MENU)))


def beside_items() -> list:
    """Beside ▾'s rows as {label, checked, disabled}; the menu is closed again"""
    if not beside_menu():
        return []
    rows = js("JSON.stringify([...document.querySelectorAll(%s)].map(b => ({label: b.querySelector('.grow').firstChild.textContent.trim(), caption: b.querySelector('.grow .small')?.textContent.trim() ?? '', "
              "checked: b.getAttribute('aria-checked') === 'true', disabled: b.disabled})))" % jq(BESIDE_MENU + " button.bitem")) or []
    beside_close()
    return rows


def beside_item(label: str, start: bool = False):
    """one Beside ▾ row by its exact label (start: by its prefix, "Another session… / Grid 2"); None = not offered"""
    return next((r for r in beside_items() if (r["label"].startswith(label) if start else r["label"] == label)), None)


def beside_click(label: str, start: bool = False) -> bool:
    """clicks an enabled Beside ▾ row (Files, Database, HTTP, Host shell, Another session… / Grid n, Composer)"""
    if not beside_menu():
        return False
    cond = "t.startsWith(%s)" % jq(label) if start else "t === %s" % jq(label)
    ok = js("(() => { const b = [...document.querySelectorAll(%s)].find(b => { const t = b.querySelector('.grow').textContent.trim(); "
            "return %s && !b.disabled; }); if (!b) return false; b.click(); return true; })()" % (jq(BESIDE_MENU + " button.bitem"), cond))
    if ok:
        settle()
    else:
        beside_close()
    return bool(ok)


def beside_layout(preset: str, start: bool = False) -> bool:
    """a Layout preset (Rows, Columns, Auto, …) from Beside ▾; a disabled one (does not fit) leaves the menu closed"""
    if not beside_menu():
        return False
    sel = BESIDE_MENU + " button[role=menuitemradio]:not(:disabled)"
    ok = click_start(sel, preset) if start else click(sel, preset)
    if not ok:
        beside_close()
    return ok


def layout_cards() -> list:
    """the Layout cards Beside ▾ offers now (9.135: open grid with 2+ panes only, one per shape), enabled ones"""
    if not beside_menu():
        return []
    cards = js("JSON.stringify([...document.querySelectorAll(%s)].map(b => b.querySelector('.llabel').textContent.trim()))"
               % jq(BESIDE_MENU + " button[role=menuitemradio]:not(:disabled)")) or []
    beside_close()
    return cards


def grid_shown() -> bool:
    """the grid is on screen (Beside ▾ carries .on: grid, not zoomed, Terminal view)"""
    return bool(js("!!document.querySelector('.layoutctl button.beside.on')"))


def layout_grid() -> bool:
    """Restore a saved grid through its dedicated row, or use ⌘G for a fresh grid with an Add cell."""
    if grid_shown():
        return True
    restore = beside_item(RESTORE_ITEM)
    if restore and not restore['disabled']:
        return beside_click(RESTORE_ITEM, start=True)
    key('g')
    settle()
    return grid_shown()


def layout_single() -> bool:
    """the old "Single" segment: Beside ▾ > Single ⌘G (only offered while the grid is shown; elsewhere nothing to do)"""
    if not grid_shown():
        return False
    if not beside_menu():
        return False
    ok = click_start(BESIDE_MENU + " .lfoot button", "Single")
    if not ok:
        beside_close()
    return ok


def add_pane() -> bool:
    """the old "+ Add pane": in the shown grid Beside ▾ > Another session… (an Add cell); from Single the palette's
    "Grid: add a pane…" (Beside ▾'s row restores the grid there instead - the same addCell is only in the palette)"""
    return beside_click(ADD_ITEM) if grid_shown() else palette_run(GRID_ADD)


# F14: the Add cell (.term.slot) is one "+ Add pane" (.slot-add) whose popover (.cmenu.addpane, openMenu)
# lists Sessions / Host shells / Beside the active session / Database; it opens by itself when the cell appears. × = .slot-x
ADD_MENU = ".cmenu.addpane"


def slot_menu() -> bool:
    """the Add cell's popover, opened by "+ Add pane" when it is not open already"""
    if js("!!document.querySelector(%s)" % jq(ADD_MENU)):
        return True
    return click("#main .term.slot .slot-add") and bool(js("!!document.querySelector(%s)" % jq(ADD_MENU)))


def slot_pick(text: str, contains: bool = False) -> bool:
    """an enabled row of the Add cell's popover by the start of its label (contains: anywhere - a session row is
    "<dot> <title> — <state>")"""
    if not slot_menu():
        return False
    cond = "t.includes(%s)" % jq(text) if contains else "t.startsWith(%s)" % jq(text)
    ok = js("(() => { const b = [...document.querySelectorAll(%s)].find(b => { const t = b.querySelector('.grow').textContent.trim(); "
            "return %s && b.getAttribute('aria-disabled') !== 'true'; }); if (!b) return false; b.click(); return true; })()"
            % (jq(ADD_MENU + " button[role^=menuitem]"), cond))
    if ok:
        settle()
    return bool(ok)


def slot_close() -> bool:
    """× of the Add cell; an open popover closes first (a real click's mousedown would close it)"""
    if js("!!document.querySelector(%s)" % jq(ADD_MENU)):
        key("Escape")
    return click("#main .term.slot .slot-x")


def pane_menu_items(pane: str) -> dict:
    """F14: a grid pane's ⋯ menu ({label: disabled}); ◀ ▶ are its Move left / Move right now. The menu is closed again"""
    for _ in range(2):   # a second try: the menu closes on a window blur / resize, which CI's browser can send
        if not click(pane + " .tlabel button[aria-label='pane menu']"):
            return {}
        rows = js("JSON.stringify(Object.fromEntries([...document.querySelectorAll('.cmenu[aria-label=\"pane menu\"] button[role^=menuitem]')]"
                  ".map(b => [b.querySelector('.grow').textContent.trim(), b.getAttribute('aria-disabled') === 'true'])))") or {}
        if rows:
            break
    key("Escape")
    return rows


def pane_menu(pane: str, label: str) -> bool:
    """runs an enabled item of a grid pane's ⋯ menu (Move left / Move right / Remove from grid …)"""
    if not click(pane + " .tlabel button[aria-label='pane menu']"):
        return False
    ok = js("(() => { const b = [...document.querySelectorAll('.cmenu[aria-label=\"pane menu\"] button[role^=menuitem]')]"
            ".find(b => b.querySelector('.grow').textContent.trim() === %s && b.getAttribute('aria-disabled') !== 'true'); "
            "if (!b) return false; b.click(); return true; })()" % jq(label))
    if ok:
        settle()
    else:
        key("Escape")
    return bool(ok)


# ------------------------------------------------------------------ the walk
# the grid module's palette command whose label does not follow the grid's state (9.45)
GRID_ADD = "Grid: add a pane…"
# the inbox rows are named by the forge (inboxName, D9) - added per preset in walk(), gated on gitlab or github
MODULE_COMMANDS = {"db": "Database", "usage": "Token usage", "timesheet": "Timesheet",
                   "grid": GRID_ADD, "http": "HTTP requests", "prod": "Production check"}
# the grid has no rail icon since D1-D3: its Beside ▾ row "Another session… / Grid" is checked in walk() (F03, 9.69)
MODULE_ICONS = {"agent": "Agent", "db": "Database", "usage": "Usage", "timesheet": "Time"}
VIEWS = [("Database", "db", "db"), ("Token usage", "usage", "usage"),
         ("Timesheet", "timesheet", "timesheet"), ("Piper audit", "audit", None), ("Settings", "settings", None),
         ("Production check", "prod", "prod"), ("Setup: installation check & features", "setup", None)]
# "Git: repository history" became the Git window; "from an issue" is added per preset in walk()
DIALOGS = [("New session…", None), ("Resume conversation…", None),
           ("Keyboard shortcuts", None), ("Git window", None), ("GitLab automation…", "gitlab"),
           ("Mattermost: notifications and test", "mattermost")]
SESSION_TABS = [("Terminal", "term", None), ("Conversation", "convo", None), ("Files", "files", None),
                ("HTTP", "http", "http"), ("History", "history", None)]


def load_preset(preset: str) -> dict:
    api("/api/features", {"preset": preset, "modules": {"host": preset == "all"}, "onboarded": True})
    mods = api("/api/state")["features"]["modules"]
    js("localStorage.setItem('piper.last', JSON.stringify({view: 'term', active: %s}))" % jq(DEMO_SID))
    reload()
    end = time.time() + 20
    while time.time() < end:
        try:
            if js("document.querySelectorAll('#actbar button').length > 0 && !!document.querySelector('nav.tabs')"):
                break
        except RuntimeError:
            pass
        time.sleep(0.3)
    settle(0.6)
    return mods


def forge_name(inbox) -> str:
    """inboxName() of inbox.ts: GitLab alone, GitHub alone (GitLab off), Inbox with both"""
    if not (inbox or {}).get("github"):
        return "GitLab"
    return "GitHub" if inbox.get("status") == "off" else "Inbox"


def walk(preset: str, width: int, mods: dict) -> None:
    CTX.update(preset=preset, width=width)
    # D9: the inbox (view, palette rows, "from an issue") follows the forge modules, named by inboxName()
    forge_on = bool(mods.get("gitlab") or mods.get("github"))
    forge = forge_name(api("/api/state").get("inbox"))
    inbox_row = "Inbox" if forge == "Inbox" else forge + " inbox"
    from_issue = "New session from %s issue…" % ("an" if forge == "Inbox" else "a " + forge)
    commands = dict(MODULE_COMMANDS, forge=inbox_row)
    views = [(inbox_row, "gitlab", "forge")] + VIEWS
    dialogs = DIALOGS[:1] + [(from_issue, "forge")] + DIALOGS[1:]
    mods = dict(mods, forge=forge_on)
    ab("set", "viewport", str(width), str(HEIGHT.get(width, 1080)))
    close_overlay()
    click("nav.tabs button", "Terminal")
    scan("overview")
    overview_toggle()
    # The whole session list has no source filters; text search covers every section.
    opened = whole_queue(True)
    scan("queue whole")
    if opened:
        whole_queue(False)
    click("nav.tabs button", "Terminal")
    # the module switches: icons, palette commands, tabs follow the preset
    icons = js("JSON.stringify([...document.querySelectorAll('#actbar button')].map(b => b.getAttribute('aria-label')))") or []
    click('#actbar button[aria-label="All tools"]')
    icons += js("[...document.querySelectorAll('.nav-tools .nav-tool-label > span:first-of-type')].map(e => e.textContent)") or []
    ab("press", "Escape")
    for m, label in dict(MODULE_ICONS, forge=forge).items():
        expect("actbar", (label in icons) == bool(mods.get(m)), "icon %s shown=%s with module %s=%s"
               % (label, label in icons, m, mods.get(m)))
    # F03: the Single / Grid segment is Beside ▾'s "Another session… / Grid" row; Database / HTTP rows follow their modules
    rows = [r["label"] for r in beside_items()]
    expect("layout", bool(rows), "Beside ▾ did not open")
    seg = any(r.startswith(ADD_ITEM) for r in rows)   # "Another session… / Grid n" (closed grid) or "Another session…" (open)
    expect("layout", seg == bool(mods.get("grid")), "Beside ▾ grid row shown=%s with module grid=%s: %r" % (seg, mods.get("grid"), rows))
    for m, label in (("db", "Database"), ("http", "HTTP")):
        expect("layout", (label in rows) == bool(mods.get(m)), "Beside ▾ row %s shown=%s with module %s=%s"
               % (label, label in rows, m, mods.get(m)))
    items = palette_items()
    scan("palette")
    close_overlay()
    for m, label in commands.items():
        expect("palette", (label in items) == bool(mods.get(m)), "command %r offered=%s with module %s=%s"
               % (label, label in items, m, mods.get(m)))
    tabs = js("JSON.stringify([...document.querySelectorAll('nav.tabs button')].map(b => b.textContent.trim()))") or []
    for label, v, m in SESSION_TABS:
        if m and not mods.get(m):
            expect("tabs", label not in tabs, "tab %s shown with module %s off" % (label, m))
            continue
        if expect("tab " + label, click("nav.tabs button", label) and view() == v, "tab %s did not open (view %r)" % (label, view())):
            scan("tab " + label)
    click("nav.tabs button", "Terminal")
    grid_ux(mods)
    files_deep(mods)
    http_deep(mods)
    # the session's menu
    if expect("session menu", click("[aria-label='more actions']"), "the session's ⋯ menu did not open"):
        scan("session menu")
        ab("press", "Escape")
        js("document.body.click()")
    # global views
    for label, v, m in views:
        if m and not mods.get(m):
            continue
        if expect(label, palette_run(label) and view() == v, "%r did not open view %s (view %r)" % (label, v, view())):
            scan(label)
            if v == "timesheet":   # N10-D-6: a long unbroken manual-row label ran past the card (no scan sees it)
                expect(label + " / long row", js("(() => { const li = document.querySelector('.tsheet ul.small li'); "
                                                 "return !li || li.getBoundingClientRect().right <= document.querySelector('.tsheet')"
                                                 ".getBoundingClientRect().right + 1; })()"), "a manual row runs past the timesheet card")
            if v == "settings":
                # the Advanced fold is a .st-gfold (its caret is a .fi icon since the pages polish, no ▾/▸ text)
                names = js("JSON.stringify([...document.querySelectorAll('nav.st-side button:not(.st-gfold)')]"
                           ".map(b => b.textContent.trim()).filter(t => !/^[▾▸]/.test(t)))") or []
                for n in names:
                    if expect("settings " + n, click("nav.st-side button", n), "settings section %r did not open" % n):
                        scan("settings " + n)
    palette_run(DEMO_TITLE) or click("nav.tabs button", "Terminal")
    click("nav.tabs button", "Terminal")
    # the grid and the agent drawer
    if mods.get("grid") and expect("grid", grid(True), "Grid did not open"):
        scan("grid")
        # G-N11-6: a global view opened from the grid - the grid's splitter (z-index 3) stayed over it (Database's Add)
        if palette_run("Settings") and view() == "settings":
            scan("grid -> Settings")
            expect("grid -> Settings", js("document.querySelectorAll('#main .gsplit, #main .term.slot').length === 0"),
                   "the grid's splitter / Add cell stayed over Settings")
            # G-N11-7: Grid from a global view shows the grid (it turned the unseen grid off: a second click showed it)
            expect("grid from Settings", grid(True) and view() == "term"
                   and js("document.querySelector('#main .body').classList.contains('grid')"), "Grid from Settings did not show the grid")
        grid(False)
    if mods.get("agent") and api("/api/state").get("feed", {}).get("on"):
        if expect("agent drawer", click("#actbar button", "Agent", attr="aria-label"), "the Agent icon did not react"):
            scan("agent drawer")
            # G-N11-4 / 5: the grid beside the drawer (1024: the isolation chip squeezed to 0 px; 768: tile names 0 px)
            if mods.get("grid") and grid(True):
                scan("agent drawer + grid")
                grid(False)
            if whole_queue(True):   # N10-A: the drawer beside the whole queue (1024: the detail keeps 271 px)
                scan("agent drawer + whole queue")
                whole_queue(False)
            click("#actbar button", "Agent", attr="aria-label")
    # G-N11-1: a phone-width window (390 px) with the context panel open (the detail was 0 px, the panel's toggle under it)
    if width == min(int(w) for w in A.widths.split(",")):
        ab("set", "viewport", "390", "844")
        settle(0.3)
        was_off = js("document.body.classList.contains('no-inspector')")
        if not was_off or click("[aria-label='context panel']"):
            scan("phone 390 + context panel")
            expect("phone 390 commit hint", js("(() => { const hints = Array.from(document.querySelectorAll('#inspector .gfoot > .grow'))"
                                              ".filter(e => e.getBoundingClientRect().width && e.getBoundingClientRect().height)"
                                              "; return hints.length > 0 && hints.every(e => e.scrollWidth <= e.clientWidth + 1); })()"),
                   "commit hint is clipped in the narrow context panel")
            shot("phone 390 + context panel")
            expect("phone 390 + context panel", js("document.documentElement.scrollWidth <= innerWidth && "
                                                   "document.querySelector('#main').getBoundingClientRect().width >= 200"),
                   "the detail is under 200 px or the page scrolls sideways at 390 px")
            if was_off:
                click("[aria-label='context panel']")
        # the whole queue at 390 px left the detail 46 px: it takes the detail's place, a pick folds it to the strip
        if whole_queue(True):
            scan("phone 390 + whole queue")
            shot("phone 390 whole queue")
            expect("phone 390 + whole queue", js("document.documentElement.scrollWidth <= innerWidth && "
                                                 "document.querySelector('#queue').getBoundingClientRect().width >= 300 && "
                                                 "getComputedStyle(document.querySelector('#main')).display === 'none'"),
                   "the whole queue does not take the detail's place at 390 px")
            # the demo session's row: the first row is serve.py's Global agent card now (9.76) - picking it left the
            # advisor active and the walk's dialogs (Git window) without a project
            if expect("phone 390 queue pick", click("#queue .qi[data-sid=%s] .qi-title" % jq(DEMO_SID)), "no queue item to pick"):
                settle(0.3)
                expect("phone 390 queue pick", js("document.body.classList.contains('queue-mini') && "
                                                  "document.querySelector('#main').getBoundingClientRect().width >= 200"),
                       "picking an item left the whole queue over the detail")
                scan("phone 390 queue pick")
            else:
                whole_queue(False)
        ab("set", "viewport", str(width), str(HEIGHT.get(width, 1080)))
        settle(0.3)
    # dialogs
    for label, m in dialogs:
        if m and not mods.get(m):
            continue
        if expect(label, palette_run(label) and overlay_open(), "%r opened no dialog" % label):
            scan(label)
            # N10-A: the issue picker open with an issue picked (1024 x 768 squeezed the task box to 14 px)
            if label == from_issue and click("#overlay .wk-project-pop .pitem") \
                    and click("#overlay .issues .pitem"):
                scan(label + " / issue picked")
                expect(label + " / issue picked", (js("Math.round(document.querySelector('#overlay #new-session-task')"
                                                     ".getBoundingClientRect().height)") or 0) >= 60,
                       "the task box of the start dialog is squeezed under 60 px")
        close_overlay()
    expect("dialogs", not overlay_open(), "a dialog stayed open after Escape")
    # N10-D-7: the morning check's session (no checkout): its context panel asked for Git / CI of project "prodcheck"
    # (piperd's handler crashed, CI 404) - started once, then looked at under every preset that has Production
    if mods.get("prod") and prodcheck_session():
        # the API has the session before the GUI's next poll does: on a slow runner the palette lacked it (CI flake)
        end, opened = time.time() + 15, False
        while not opened and time.time() < end:
            opened = palette_run("Morning production check")   # D12: a session's row is its title
            if not opened:
                time.sleep(1.0)
        if expect("prodcheck session", opened, "the morning check's session did not open"):
            scan("prodcheck session")
        palette_run(DEMO_TITLE)


def grid_ux(mods: dict) -> None:
    """Visible-workspace regressions: Single/tools, split, add/cancel, focus, zoom, order, resize and presets."""
    # A fresh Grid must open beside the active agent, also after the agent ends.
    js("localStorage.setItem('piper.grid', '[]'); localStorage.setItem('piper.gridlayout', 'rows')")
    reload()
    settle()
    expect("grid ended agent", palette_run("demo/plain"), "the palette did not offer demo/plain (every ended-agent check below would test another session)")
    click("nav.tabs button", "Terminal")
    ended = js("document.querySelector('#main > header').dataset.sid")

    def beside(label, selector, sid=None):
        r = js("""(() => {
            const agent = [...document.querySelectorAll('#main .body > .term:not(.hidden)')]
                .find(e => e.dataset.sid === %s);
            const tool = document.querySelector(%s);
            if (!agent || !tool) return null;
            const box = (e) => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round); };
            const a = agent.getBoundingClientRect(), t = tool.getBoundingClientRect();
            return {ok: a.width > 80 && t.width > 80 && Math.abs(a.y - t.y) < 2
                && a.right <= t.x + 1 && Math.abs(a.height - t.height) < 2, agent: box(agent), tool: box(tool)};
        })()""" % (jq(sid or ended), jq(selector))) or {}
        expect(label, bool(r.get("ok")), "agent must remain on the left, tool on the right at full workspace height"
               " (agent x,y,w,h %s, tool %s)" % (r.get("agent"), r.get("tool")))
        if "slot" not in selector:
            # F14 (9.78): ◀ ▶ are the pane menu's Move left / Move right - disabled in the fixed pair
            n = js("""(() => {
                const panes = [...document.querySelectorAll('#main .body > .term:not(.hidden)')];
                panes.forEach((p, i) => p.dataset.e2ePane = String(i));
                return panes.length === 2 && panes.every(p => !p.querySelector('.tlabel').draggable) ? panes.length : 0;
            })()""")
            moves = [pane_menu_items('#main .body > .term[data-e2e-pane="%d"]' % i) for i in range(n or 0)]
            expect(label + " / fixed sides", bool(n) and all(m.get("Move left") is True and m.get("Move right") is True for m in moves),
                   "the simple pair must not offer swapping its agent to the right: %r" % moves)
        scan(label)

    if mods.get("grid"):
        # Reset the actual layout through its canonical UI too: clearing piper.grid alone
        # can leave persisted center:grid with zero members, so the first Cmd-G turns it off.
        single = next((label for label in palette_items() if label.startswith('Single terminal')), '')
        expect('grid fresh Single setup', bool(single) and palette_run(single), 'canonical Single terminal reset was unavailable')
        expect('grid fresh Single setup', not grid_shown(), 'fresh Grid fixture retained a visible grid')
        expect("grid first opening", layout_grid(), "⌘G did not open a fresh grid")
        beside("grid first opening after exit", "#main .term.slot")
        # An exited session can still have a terminal transcript, so statePanel's exit bar is absent.
        js(r"""(() => {
            const realFetch = window.fetch.bind(window);
            window.__gridRetries = [];
            window.__gridConversation = '00000000-0000-4000-8000-000000000001';
            window.fetch = async (input, init) => {
                const path = new URL(String(input), location.href).pathname;
                if (/^\/api\/sessions\/[^/]+\/retry$/.test(path)) {
                    window.__gridRetries.push(path);
                    return new Response('{}', {status: 200, headers: {'Content-Type': 'application/json'}});
                }
                if (path === '/api/state') {
                    const headers = new Headers(init?.headers); headers.delete('If-None-Match');
                    const r = await realFetch(input, {...init, headers}), data = await r.json();
                    const s = data.sessions.find(s => s.id === %s);
                    if (s) s.claude_session = window.__gridConversation;
                    return new Response(JSON.stringify(data), {status: r.status, headers: r.headers});
                }
                return realFetch(input, init);
            };
            window.__gridRestoreFetch = () => { window.fetch = realFetch; };
        })()""" % jq(ended))
        for action in ("Continue", "Retry"):
            if action == "Retry":
                js("window.__gridConversation = null")
            if not ab("wait", "--fn", "[...document.querySelectorAll('#main > header .actions button')].some(b => b.textContent === %s)" % jq(action)).get("success"):
                finding("grid %s / wait" % action, "nav", "no %s in the header: %r, state %r" % (action, js(
                    "JSON.stringify([...document.querySelectorAll('#main > header .actions button')].map(b => b.textContent))"),
                    js("document.querySelector('#main > header').dataset.state")))
            for label, selector in [("header", "#main > header .actions button"),
                                    ("pane", "#main .term[data-sid=%s]:not(.hidden) .tlabel button" % jq(ended))]:
                expect("grid %s / %s" % (action, label), click(selector, action), "exited session must offer %s above the terminal" % action)
            scan("grid %s after exit" % action)
            shot("grid %s after exit" % action)
        expect("grid Continue target", js("window.__gridRetries") == ["/api/sessions/%s/retry" % ended] * 4,
               "both Continue buttons must resume their own session")
        js("window.__gridRestoreFetch()")
        scan("grid Continue after exit")
        shot("grid first opening after exit")
        slot_close()
        expect("grid first opening cancelled", js("!document.querySelector('#main .body.grid')"), "Cancel must return to Single")
        layout_grid()
        expect("grid first Add popover", js("!!document.querySelector(%s)" % jq(ADD_MENU)), "the Add cell's popover did not open by itself")
        expect("grid first Add session", slot_pick(DEMO_TITLE, contains=True), "session choice missing in first Grid")
        expect("grid first Add session", js("document.querySelectorAll('#main .body > .term:not(.hidden)').length === 2 && !document.querySelector('#main .term.slot') && !!document.querySelector('#main .term[data-sid=%s]:not(.hidden)')" % jq(ended)),
               "choosing a session must create two panes and keep the original agent")
        scan("grid first Add session")
        layout_single()
    # F03: the tabs' "Files pane" / "DB pane" toggles are Beside ▾'s Files / Database rows (labels kept for the screens)
    for label, row, selector in [("Files pane", "Files", "#main .filespane:not(.hidden)"), ("DB pane", "Database", "#main .dbpane:not(.hidden)")]:
        if label == "DB pane" and not mods.get("db"):
            continue
        expect(label + " after exit", beside_click(row), "Beside ▾ row %s missing" % row)
        beside(label + " after exit", selector)
        shot(label + " after exit")
        beside_click(row)
        expect(label + " after exit closed", js("!document.querySelector('#main .body.grid') && document.querySelector('#main > header').dataset.sid === %s" % jq(ended)),
               "closing a tool must restore the ended agent alone")
    if CTX["preset"] == "all" and CTX["width"] == min(int(w) for w in A.widths.split(",")):
        # Browser-only incoming state fixtures: exercise no-PTY rendering without mutating real session lifecycle.
        js("""(() => {
            const realFetch = window.fetch.bind(window);
            window.__gridState = 'preflight';
            window.fetch = async (input, init) => {
                if (!String(input).includes('/api/state')) return realFetch(input, init);
                const headers = new Headers(init?.headers); headers.delete('If-None-Match');
                const r = await realFetch(input, {...init, headers});
                const data = await r.json(), s = data.sessions.find(s => s.id === %s);
                if (s) { s.state = window.__gridState; s.pid = null; s.detail = 'Grid state fixture'; s.blocks = []; }
                return new Response(JSON.stringify(data), {status: r.status, headers: r.headers});
            };
        })()""" % jq(ended))
        for status in ("preflight", "blocked", "error", "exited"):
            js("window.__gridState = %s" % jq(status))
            ab("wait", "--fn", "!!document.querySelector('#main > header[data-state=%s]')" % status)
            layout_single()
            layout_grid()
            beside("grid no PTY / " + status, "#main .term.slot")
            expect("grid status readable / " + status, js("""(() => {
                const s = document.querySelector('#main .sessionpane:not(.hidden) .sessionstatus');
                const label = s?.querySelector('h2, .endbar, [role=status]');
                if (!label) return false;
                const p = s.getBoundingClientRect(), r = label.getBoundingClientRect();
                return r.height > 10 && r.y >= p.y && r.bottom <= p.bottom && r.x >= p.x && r.right <= p.right;
            })()"""), "session status / start controls must remain readable inside the left pane")
            if status == "preflight":
                slot_pick(DEMO_TITLE, contains=True)
                ab("focus", "#main .term[data-sid=%s] .xterm-helper-textarea" % jq(DEMO_SID))
                expect("grid focus live partner", js("document.querySelector('#main > header').dataset.sid") == DEMO_SID,
                       "focus in the live terminal must activate its session")
                ab("focus", "#main .sessionpane[data-sid=%s]" % jq(ended))
                expect("grid focus status pane", js("document.querySelector('#main > header').dataset.sid") == ended,
                       "focus in the status pane must return to its own session")
                scan("grid focus status pane")
                layout_single()
            else:
                slot_close()
            for label, row, selector in [("Files pane", "Files", "#main .filespane:not(.hidden)"), ("DB pane", "Database", "#main .dbpane:not(.hidden)")]:
                beside_click(row)
                beside(label + " no PTY / " + status, selector)
                shot(label + " no PTY / " + status)
                beside_click(row)
    js("localStorage.setItem('piper.gridlayout', 'auto')")
    reload()
    settle()
    palette_run(DEMO_TITLE)
    click("nav.tabs button", "Terminal")
    if CTX["width"] == 1024 and js("document.body.classList.contains('no-inspector')"):
        click("[aria-label='context panel']")
        settle()
    cells = "[...document.querySelectorAll('#main .body > .term')].filter(e => !e.classList.contains('hidden') && e.getBoundingClientRect().width > 0 && !e.classList.contains('slot'))"

    def check(label, count, terminals=None):
        settle(0.1)
        counts = js("""(() => {
            const panes = %s;
            return {all: panes.length, terminals: panes.filter(e => !!e.querySelector('.xterm')).length,
                keys: panes.flatMap(p => {
                    const keys = p.querySelector('.termkeys:not([hidden])');
                    if (!keys) return [];
                    const pane = p.getBoundingClientRect(), box = keys.getBoundingClientRect();
                    const buttons = [...keys.querySelectorAll('button')].map(b => b.getBoundingClientRect());
                    return [{ok: buttons.length === 11 && box.top >= pane.top - 1 && box.bottom <= pane.bottom + 1
                        && buttons.every(b => b.height >= 44 && b.left >= pane.left - 1 && b.right <= pane.right + 1),
                        pane: [pane.top, pane.bottom], keys: [box.top, box.bottom]}];
                })};
        })()""" % cells)
        actual = counts["all"]
        expect(label, actual == count, "expected %d visible panes, got %s" % (count, actual))
        expect(label + " / touch keys contained", all(k["ok"] for k in counts["keys"]),
               "all ten 44px-high touch keys and Close must remain inside their pane: %r" % counts["keys"])
        if terminals is not None:
            expect(label, counts["terminals"] == terminals,
                   "expected %d terminals" % terminals)
        scan(label)

    def single():
        if mods.get("grid"):
            layout_single()

    def split() -> bool:   # ⌘\ / Alt+\ - the toolbar's Split button is gone (2026-10-15 toolbar cleanup)
        return ab("press", "Meta+Backslash" if js("/mac|iphone|ipad|ipod/i.test(navigator.platform)") else "Alt+Backslash").get("success", False)

    def tool(label, pane):
        if mods.get("grid"):
            single()
            expect(label, split(), "the split key did not reach the page")
            check(label + " / split", 2, 2)
            beside_layout("Rows")
            single()  # remembered two-terminal grid is the original bug trigger
        expect(label, pane(), "tool did not open")
        check(label + " / Single + tool", 2, 1)
        beside(label + " / right column over remembered Rows", {"grid Files": "#main .filespane:not(.hidden)", "grid DB": "#main .dbpane:not(.hidden)", "grid HTTP": "#main .httppane:not(.hidden)"}[label], DEMO_SID)
        if label == "grid Files":
            if not click("#main .filespane .tnode", "README.md"):
                click("#main .filespane button", "tree")
                click("#main .filespane .tnode", "README.md")
            expect("grid Files editor width", js("(() => { const f=document.querySelector('#main .filespane .files'); const r=f.querySelector('.fright'); return !f.classList.contains('tree-off') || r.getBoundingClientRect().width >= f.getBoundingClientRect().width - 3; })()"),
                   "hidden tree left the editor in a narrow column")
            expect("grid Files name visible", js("document.querySelector('#main .filespane .fhead .crumbs strong')?.getBoundingClientRect().width > 0"),
                   "compact editor hides the open file name")
            scan("grid Files open file")
            shot("grid Files open file")
        expect(label, pane(), "tool did not close")
        check(label + " / tool closed", 1, 1)
        expect(label, js("!document.querySelector('#main .body.grid') && !document.querySelector('#main .gsplit')"),
               "closing the tool left a grid / splitter over Single")

    tool("grid Files", lambda: beside_click("Files"))
    if mods.get("db"):
        tool("grid DB", lambda: beside_click("Database"))
    if mods.get("http"):
        tool("grid HTTP", lambda: palette_run("HTTP pane: close") or palette_run("HTTP pane beside the session (this project's .http requests)"))
    # Beside is one full-height tool slot, including Basic (without the grid module).
    expect("beside switching / Files", beside_click("Files"), "Files missing")
    js("window.__besideFiles = document.querySelector('#main .filespane > .files')")
    for row, selector in [("Database", ".dbpane"), ("HTTP", ".httppane"), ("Files", ".filespane")]:
        if row == "Database" and not mods.get("db") or row == "HTTP" and not mods.get("http"):
            continue
        if row == "Files" and not (mods.get("db") or mods.get("http")):
            continue
        expect("beside switching / " + row, beside_click(row), "tool missing")
        check("beside switching / " + row, 2, 1)
        beside("beside switching / " + row, "#main " + selector + ":not(.hidden)", DEMO_SID)
        shot("beside switching / " + row)
    expect("beside switching / Files retained", js("window.__besideFiles === document.querySelector('#main .filespane > .files')"),
           "switching tools must retain the Files instance and its editor state")
    if mods.get("grid") and mods.get("db"):
        add_pane()
        expect("explicit tools / add Database", slot_pick("Database · this project"), "project Database missing in Add")
        check("explicit tools / three panes", 3, 1)
        release_synthetic_approval_for_rows()
        expect("explicit tools / Rows", beside_layout("Rows"), "explicit tool grid must offer Rows")
        expect("explicit tools / Rows shape", js("""(() => {
            const r = %s.map(e => e.getBoundingClientRect()).sort((a,b)=>a.y-b.y);
            return r.length === 3 && r.every(p=>Math.abs(p.x-r[0].x)<2 && Math.abs(p.width-r[0].width)<2)
                && r.every((p,i)=>!i || r[i-1].bottom<=p.y+1)
                && r.every(p=>p.y>=0 && p.bottom<=innerHeight);
        })()""" % cells), "tools ignored Rows or escaped the viewport")
        scan("explicit tools / Rows")
        shot("explicit tools / Rows")
        if CTX["width"] >= 1920:
            expect("explicit tools / Columns", beside_layout("Columns"), "wide explicit tool grid must offer Columns")
            expect("explicit tools / Columns shape", js("""(() => {
                const r = %s.map(e => e.getBoundingClientRect()).sort((a,b)=>a.x-b.x);
                return r.length === 3 && r.every(p=>Math.abs(p.y-r[0].y)<2 && Math.abs(p.height-r[0].height)<2)
                    && r.every((p,i)=>!i || r[i-1].right<=p.x+1)
                    && r.every(p=>p.x>=0 && p.right<=innerWidth);
            })()""" % cells), "tools ignored Columns or escaped the viewport")
            scan("explicit tools / Columns")
            shot("explicit tools / Columns")
        # Return to a single tool through Beside (including old stacked layouts).
        if mods.get("http"):
            beside_click("HTTP")
            check("beside switching / old stack", 2, 1)
            beside_click("HTTP")
        else:
            beside_click("Database")
            beside_click("Files")
    else:
        beside_click("Files")
    if not mods.get("grid"):
        return
    single()
    palette_run(DEMO_TITLE)
    split()
    check("grid before removing idle session", 2, 2)
    click("#main .term[data-sid=%s] .tlabel button" % jq(DEMO_SID), "remove", "data-act")
    single()
    palette_run(DEMO_TITLE)
    check("removed session reopened in Single", 1, 1)
    expect("removed session fills Single", js("""(() => {
        const body = document.querySelector('#main .body');
        const pane = body.querySelector('.term:not(.hidden)');
        const style = getComputedStyle(body);
        const width = body.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
        return !body.classList.contains('grid') && !pane.classList.contains('gcell') &&
            !pane.style.width && Math.abs(pane.getBoundingClientRect().width - width) < 2;
    })()"""), "a removed terminal kept its old grid width after reopening in Single")
    shot("removed session reopened in Single")
    split()
    beside_layout("Auto")
    single()
    # F03: Beside ▾ in Single restores the grid (⌘G); an Add cell beside Single is the palette's "Grid: add a pane…"
    expect("grid Add from Single", add_pane(), "Grid: add a pane… missing")
    check("grid Add from Single", 1, 1)
    expect("grid Add from Single", js("document.querySelectorAll('#main .term.slot').length === 1"), "Add cell missing")
    slot_close()
    check("grid Add cancelled", 1, 1)
    expect("grid Add cancelled", js("!document.querySelector('#main .body.grid') && !document.querySelector('#main .gsplit')"),
           "cancelling Add left a grid / splitter")
    grid(True)
    check("grid Add cancelled / remembered grid", 2, 2)
    single()
    split()
    check("grid keyboard split", 2, 2)
    # Arrow order is CSS order; the terminal DOM keeps the order of first mount.
    names = "JSON.stringify(%s.sort((a,b) => Number(a.style.order) - Number(b.style.order)).map(e => e.querySelector('.tlabel .name')?.textContent))" % cells
    before = js(names)
    # F14 (9.78): ▶ is the pane menu's Move right (of the left pane)
    js("(() => { document.querySelectorAll('[data-e2e-left]').forEach(e => delete e.dataset.e2eLeft); "
       "%s.sort((a,b) => Number(a.style.order) - Number(b.style.order))[0].dataset.e2eLeft = '1'; })()" % cells)
    expect("grid reorder", pane_menu("#main .term[data-e2e-left]", "Move right"), "the pane menu offers no Move right")
    expect("grid reorder", js(names) == list(reversed(before)), "arrow did not swap the two panes")
    scan("grid reorder")
    ab("drag", "#main .term.focused .tlabel .name", "#main .term:not(.focused):not(.hidden) .tlabel .name")
    expect("grid title drag", js(names) == before, "dragging the title did not swap the panes back")
    scan("grid title drag")
    # Real pointer events: drag a splitter, then double-click to reset it.
    bar = js("(() => { const r = document.querySelector('#main .gsplit.v').getBoundingClientRect(); return {x:r.x+r.width/2, y:r.y+r.height/2}; })()")
    ab("mouse", "move", str(round(bar["x"])), str(round(bar["y"])))
    ab("mouse", "down")
    ab("mouse", "move", str(round(bar["x"] + 60)), str(round(bar["y"])), "--steps", "8")
    ab("mouse", "up")
    after = js("document.querySelector('#main .gsplit.v').getBoundingClientRect().x + 7")
    expect("grid resize", abs(after - bar["x"] - 60) < 3, "drag did not resize the split")
    ab("dblclick", "#main .gsplit.v")
    reset = js("(() => { const b=document.querySelector('#main .body').getBoundingClientRect(); const r=document.querySelector('#main .gsplit.v').getBoundingClientRect(); return Math.abs(r.x+7-b.x-b.width/2)<2; })()")
    expect("grid reset split", reset, "double-click did not centre the split")
    # Session zoom and explicit Grid return keep the original pick.
    click("#main .term:not(.hidden) .tlabel button", "zoom", "data-act")
    check("grid session zoom", 1, 1)
    grid(True)
    check("grid session unzoom", 2, 2)
    palette_run(DEMO_TITLE)  # title dragging / zoom may focus the other (non-project) terminal
    expect("grid existing split + Files", beside_click("Files"), "Beside ▾ Files missing for the demo project")
    expect("grid existing split + Files / checked", (beside_item("Files") or {}).get("checked"), "Beside ▾ Files is not ticked while the pane is shown")
    check("grid existing split + Files", 3, 2)
    click("#main .filespane .tlabel button", "zoom", "data-act")
    check("grid Files zoom", 1, 0)
    click("#main .filespane .tlabel button", "unzoom", "data-act")
    check("grid Files unzoom", 3, 2)
    click("#main .filespane .tlabel button", "remove", "data-act")
    check("grid Files remove", 2, 2)
    expect("grid Files remove", js("document.querySelector('#main > header').dataset.sid") == DEMO_SID,
           "closing Files switched to a neighbouring session instead of the project terminal")
    # Multi-agent tools are ordinary cells: preserve Rows / Columns, insert after focus,
    # allow reordering, and retain both agents across zoom and close.
    for preset in ("Rows", "Columns"):
        for label, row, selector in [("Files pane", "Files", ".filespane"), ("DB pane", "Database", ".dbpane"), ("HTTP pane", "HTTP", ".httppane")]:
            if label == "DB pane" and not mods.get("db") or label == "HTTP pane" and not mods.get("http"):
                continue
            palette_run(DEMO_TITLE)
            ordered = "[...document.querySelectorAll('#main .body > .term:not(.hidden)')].sort((a,b)=>Number(a.style.order)-Number(b.style.order))"
            agents = js("%s.map(p=>p.dataset.sid)" % ordered)
            # 9.135: two agents offer one card per shape - Columns is Auto's two columns there, so it may be absent;
            # the pick below, with the tool in, is the one the shape check needs
            beside_layout(preset) or beside_layout("Auto")
            if label == "HTTP pane":
                expect("grid multi-agent HTTP open", palette_run("HTTP pane beside the session (this project's .http requests)"), "HTTP pane did not open")
            else:
                expect("grid multi-agent tool open", beside_click(row), "project tool did not open")
            check("grid multi-agent " + preset + " / " + label, 3, 2)
            fits = beside_layout(preset)
            screen = "grid multi-agent " + preset + " / " + label
            selected_preset = js("localStorage.getItem('piper.gridlayout')")
            if fits:
                expect(screen + " / selected preset", selected_preset == preset.lower(), "available preset was not selected")
            expect(screen + " / insertion", js("""(() => {
                const panes = %s, a = panes.findIndex(p=>p.dataset.sid === %s);
                return panes[a+1]?.matches(%s) && panes.filter(p=>p.dataset.sid).map(p=>p.dataset.sid).join() === %s;
            })()""" % (ordered, jq(DEMO_SID), jq(selector), jq(",".join(agents)))), "tool must join after focused agent without changing the agents' order")
            if fits:
                expect(screen + " / shape", js("""(() => {
                    const r = %s.map(p=>p.getBoundingClientRect());
                    return %s ? r.every(p=>Math.abs(p.x-r[0].x)<2 && Math.abs(p.width-r[0].width)<2)
                        && r.every((p,i)=>!i || r[i-1].bottom<=p.y+1)
                        : r.every(p=>Math.abs(p.y-r[0].y)<2 && Math.abs(p.height-r[0].height)<2)
                        && r.every((p,i)=>!i || r[i-1].right<=p.x+1);
                })()""" % (ordered, "true" if preset == "Rows" else "false")), "project tool overrode the selected multi-agent layout")
            expect(screen + " / movable", js("document.querySelector('#main %s .tlabel').draggable" % selector), "ordinary grid tool must allow title reordering")
            scan(screen)
            shot(screen)
            click("#main %s .tlabel button" % selector, "zoom", "data-act")
            check(screen + " / zoom", 1, 0)
            click("#main %s .tlabel button" % selector, "unzoom", "data-act")
            check(screen + " / unzoom", 3, 2)
            click("#main %s .tlabel button" % selector, "remove", "data-act")
            check(screen + " / close", 2, 2)
            expect(screen + " / agents", js("%s.map(p=>p.dataset.sid)" % ordered) == agents, "closing tool changed the agent pick")
            expect(screen + " / preset", js("localStorage.getItem('piper.gridlayout')") == selected_preset, "zoom or closing tool changed the selected preset")
    # The Add cell lists tools too; exercise every available pane kind and every layout without losing panes.
    if mods.get("db"):
        beside_click("Database")
        for _ in range(3):
            add_pane()
            expect("grid independent databases", slot_pick("+ Database pane"), "project DB consumed an independent DB slot")
    if mods.get("http"):
        add_pane()
        slot_pick("HTTP · ")
    beside_click("Files")
    n = 3 + (4 if mods.get("db") else 0) + (1 if mods.get("http") else 0)
    check("grid all tool panes", n, 2)
    host_id = ""
    if mods.get("host"):
        add_pane()
        expect("grid host", slot_pick("+ New host shell", contains=True), "host shell did not start")
        ab("wait", "#main .hostpane:not(.hidden)")
        settle()
        host_id = next((h["id"] for h in api("/api/state").get("host_terms", {}).get("items", []) if h.get("alive")), "")
        n += 1
        check("grid nine panes with host", n, 3)
        toggle = '#main .hostpane.focused:not(.hidden) .termkeys-toggle:not([hidden])'
        touch_zoomed = False
        if js("matchMedia('(pointer: coarse)').matches"):
            # Nine panes can be narrower than 252 px: maximise before expecting keys.
            click('#main .hostpane:not(.hidden) .tlabel button', 'zoom', 'data-act')
            touch_zoomed = True
            ab('wait', toggle)
            expect('grid maximised host exposes key toggle', js("!!document.querySelector(%s)" % jq(toggle)), 'maximised live host shell has no explicit keys control')
        if js("!!document.querySelector(%s)" % jq(toggle)):
            expect("grid touch keys initially closed", js("document.querySelector('#main .hostpane.focused .termkeys').hidden"), "a new focused pane opened its keys without a click")
            expect("grid touch key toggle reachable", ab("click", toggle).get("success"), "focused pane key toggle is covered")
        touch_right = '#main .hostpane:not(.hidden) .termkeys:not([hidden]) button[aria-label="Right arrow"]'
        if js("!!document.querySelector(%s)" % jq(touch_right)):
            expect("grid touch keys connected", ab("wait", "--fn", "document.querySelector(%s)?.getAttribute('aria-disabled')==='false'" % jq(touch_right)).get("success"), "selected host touch keys did not connect")
            # Observe only input at the real socket boundary; still send the harmless arrow to this fixture's shell.
            js("""(() => {
                const send = WebSocket.prototype.send;
                window.__gridTouchInputs = [];
                WebSocket.prototype.send = function(data) {
                    try {
                        const value = JSON.parse(data);
                        if (value.t === 'in') window.__gridTouchInputs.push({path: new URL(this.url).pathname, data: value.d});
                    } catch {}
                    return send.call(this, data);
                };
                window.__gridTouchRestore = () => { WebSocket.prototype.send = send; };
            })()""")
            try:
                expect("grid touch right arrow reachable", ab("click", touch_right).get("success"), "the bottom touch-key row is covered by a neighboring pane or splitter")
                sent = js("window.__gridTouchInputs")
                expect("grid touch input target", len(sent) == 1 and sent[0]["path"] == "/ws/" + host_id and sent[0]["data"] in ("\x1b[C", "\x1bOC"),
                       "one arrow must reach only the selected fixture shell: %r" % sent)
                shot("grid touch keys contained")
            finally:
                js("window.__gridTouchRestore(); delete window.__gridTouchInputs; delete window.__gridTouchRestore")
        if touch_zoomed:
            click('#main .hostpane:not(.hidden) .tlabel button', 'unzoom', 'data-act')
            check('grid restored after touch input', n, 3)
        # F03: Split / + Add pane are Beside ▾'s Another session… and Host shell rows (Split is only ⌘\ now)
        full = {r["label"]: r["disabled"] for r in beside_items()}
        expect("grid full", full.get(ADD_ITEM) is True and full.get("Terminal") is True,
               "full grid still offers Another session… / Host shell: %r" % full)
        # A full remembered grid must not silently switch away from a different Single session.
        single()
        palette_run("demo/plain")
        layout_grid()
        expect("grid full restore preserves current", js("!document.querySelector('#main .body.grid') && document.querySelector('#main > header').dataset.sid === %s" % jq(ended)),
               "full restore silently replaced the current session")
        expect("grid full restore explanation", js("document.body.textContent.includes('Remove a pane before adding this session.')"), "capacity refusal must explain how to continue")
        js("""(() => { for (const toast of document.querySelectorAll('#toasts .toast')) {
          if (toast.textContent.includes('Remove a pane before adding this session.')) toast.querySelector('button.tclose')?.click();
        } })()""")
        palette_run(DEMO_TITLE)
        layout_grid()
        check("grid full restore existing member", n, 3)
        # On a different tab, Add capacity is the editable grid, not the smaller restore preview.
        other_id = js("%s.find(p=>p.dataset.sid && p.dataset.sid !== %s).dataset.sid" % (cells, jq(DEMO_SID)))
        js("""(() => {
            const realFetch = window.fetch.bind(window);
            window.__capacityEnded = true; window.__capacitySeen = false;
            window.fetch = async (input, init) => {
                if (!String(input).includes('/api/state')) return realFetch(input, init);
                const headers = new Headers(init?.headers); headers.delete('If-None-Match');
                const r = await realFetch(input, {...init, headers}), data = await r.json();
                const s = data.sessions.find(s => s.id === %s);
                if (s && window.__capacityEnded) s.state = 'exited';
                window.__capacitySeen = true;
                return new Response(JSON.stringify(data), {status: r.status, headers: r.headers});
            };
            window.__capacityRestore = () => { window.fetch = realFetch; };
        })()""" % jq(other_id))
        ab("wait", "--fn", "window.__capacitySeen")
        click("nav.tabs button", "Files")
        expect("grid full Add from Files disabled", (beside_item(GRID_ITEM, start=True) or {}).get("disabled") is True,
               "Another session… became enabled because restore preview excluded an ended pane")
        click("nav.tabs button", "Terminal")
        js("window.__capacityEnded = false; window.__capacitySeen = false")
        ab("wait", "--fn", "window.__capacitySeen")
        js("window.__capacityRestore()")
        click("#main .hostpane .tlabel button", "zoom", "data-act")
        check("grid host zoom", 1, 1)
        if A.update_banner:
            shot('HOST-zoom')
            host_toolbar_boundaries()
        click("#main .hostpane .tlabel button", "unzoom", "data-act")
        check("grid host unzoom", n, 3)
    for label in ("Auto", "Columns", "Rows", "1 + rest", "Big top", "2 × 2", "2 × 3", "3 × 3", "3 visible"):
        beside_layout(label, start=True)
        expect("grid preset " + label, js("%s.length" % cells) == n, "preset hid a pane")
        scan("grid preset " + label)
        if A.update_banner:
            shot('HOST-preset-'+label)
    # 9.135: every Layout card Beside ▾ offers is another arrangement - a click on one always changes the screen
    offered = layout_cards()
    expected_cards = js("""(async () => {
        const {layoutFor,layoutChoices,presetOf}=await import('/piper/dist/gridlayout.js');
        const box=document.querySelector('#main .body'), n=%s.length;
        const effective=layoutFor(localStorage.getItem('piper.gridlayout') || 'auto',n,box.clientWidth,box.clientHeight);
        return layoutChoices(n,effective,id=>layoutFor(id,n,box.clientWidth,box.clientHeight)===id)
            .filter(c=>!c.disabled).map(c=>presetOf(c.id).label);
    })()""" % cells)
    expect("grid available preset cards", offered == expected_cards,
           "Layout cards do not match the arrangements that fit: offered %r expected %r" % (offered,expected_cards))
    seen = {}
    for label in offered:
        beside_layout(label)
        seen.setdefault(js("%s.map(p => { const r = p.getBoundingClientRect(); return [p.dataset.sid || p.className, Math.round(r.x), Math.round(r.y), Math.round(r.width)].join(); }).sort().join(' | ')" % cells), []).append(label)
    expect("grid preset cards distinct", len(seen) == len(offered),
           "Layout cards with the same arrangement: %s" % [v for v in seen.values() if len(v) > 1])
    beside_layout("Auto")
    # Queue focus must keep pane count; tools follow the newly active project.
    hidden_session = next(s for s in api('/api/state')['sessions'] if s['project'] == 'demo/hidden')
    expect('grid queue focus target', palette_run(hidden_session['title']), 'the current stored session name is missing from the palette')
    expect('grid queue focus selected', ab('wait', '--fn', "document.querySelector('#main > header')?.dataset.sid === " + jq(hidden_session['id'])).get('success'), 'palette did not select the other project session')
    expect("grid queue focus", js("%s.length" % cells) == n, "focusing another session changed grid size")
    scan("grid queue focus")
    expect("grid Files project accessible", js("""(() => {
        const chip=document.querySelector('#main .filespane .pchip'), label=chip?.querySelector('.pl');
        if(!chip || !label || !chip.getAttribute('aria-label')?.includes('demo/hidden') || !chip.title.includes('demo/hidden')) return false;
        const tree=chip.closest('.fleft'), css=getComputedStyle(label), bounds=label.getBoundingClientRect();
        return tree.clientWidth<112 ? bounds.width<=1 && css.clipPath==='inset(50%)' : bounds.width>=8;
    })()"""), "narrow project switcher lost its full accessible name or still shows a text sliver")
    if CTX["width"] == 1024:
        expect("grid Files narrow fixture", js("document.querySelector('#main .filespane .fleft').clientWidth < 112"),
               "toolbar regression requires the actual narrow tree column with inspector open")
    expect("grid Files compact controls fit the tree", js("""(() => {
        const top=document.querySelector('#main .filespane .ftop');
        if(!top) return false;
        const tree=top.closest('.fleft');
        if(tree.clientWidth>=112) return true;
        const chip=top.querySelector('.pchip').getBoundingClientRect();
        const buttons=[...top.querySelectorAll('button.icon')].filter(b=>b.getClientRects().length);
        const names=buttons.map(b=>b.getAttribute('aria-label'));
        const rects=buttons.map(b=>b.getBoundingClientRect());
        const bounds=tree.getBoundingClientRect();
        return names.join('|')==='Refresh from disk|collapse all|hide tree'
            && rects.every(b=>b.top>=chip.bottom && b.width>=22 && b.height>=22 && b.left>=bounds.left && b.right<=bounds.right)
            && rects.every((b,i)=>!i || b.top>=rects[i-1].bottom || b.left>=rects[i-1].right);
    })()"""), "compact Files requires three usable 22px controls within the tree below the project switcher")
    shot("grid Files responsive toolbar")
    ab('focus','#main .filespane .pchip')
    ab('press','Enter')
    expect('grid Files keyboard project picker',overlay_open(),'icon-only project switcher did not open with Enter')
    close_overlay()
    ab('focus','#main .filespane .pchip')
    ab('press','Tab')
    expect('grid Files keyboard refresh',js("document.activeElement.getAttribute('aria-label')==='Refresh from disk'"),'Tab skipped refresh')
    ab('press','Tab')
    expect('grid Files keyboard collapse',js("document.activeElement.getAttribute('aria-label')==='collapse all'"),'Tab skipped collapse all')
    ab('press','Tab')
    expect('grid Files keyboard hide',js("document.activeElement.getAttribute('aria-label')==='hide tree'"),'Tab skipped hide tree')
    palette_run(DEMO_TITLE)
    if host_id:
        click("#main .hostpane .tlabel button", "remove", "data-act")
        check("grid host remove", n - 1, 2)
        expect("grid host remove", any(h["id"] == host_id and h.get("alive") for h in api("/api/state")["host_terms"]["items"]),
               "removing a host pane stopped the shell")
        api("/api/host-terminals/%s/close" % host_id, {})  # only the shell this isolated fixture started
    single()
    add_pane()
    slot_close()  # leave a clean Single for the rest of the walk
    check("grid clean Single", 1, 1)
    grid_choose_ux(mods)



def grid_choose_ux(mods: dict) -> None:
    """Choose panes applies exactly the draft, without reopening hidden sessions or changing focus on open."""
    if not mods.get("grid"):
        return
    composer_was_on = mods.get("composer", False)
    if not composer_was_on:
        api("/api/features", {"modules": {"composer": True}})
        reload()
        settle()
    mods = dict(mods, composer=True)  # Composer is opt-in, even in All; exercise its grid context too.
    sid = api("/api/sessions", {"project": "demo/http", "title": "Grid chooser third project"})["id"]
    try:
        end = time.time() + 30
        while time.time() < end:
            third = next(x for x in api("/api/state")["sessions"] if x["id"] == sid)
            if third["state"] == "blocked":
                api("/api/sessions/%s/approve" % sid, {})
            if third["state"] in ("ready", "waiting"):
                break
            time.sleep(0.2)
        expect("chooser third project", third["state"] in ("ready", "waiting"), "third project did not start")
        sessions = api("/api/state")["sessions"]
        other = next(x["id"] for x in sessions if x["project"] == "demo/hidden")
        ended = next(x["id"] for x in sessions if x["project"] == "demo/plain" and x["state"] == "exited")
        palette_run(DEMO_TITLE)
        layout_single()
        cells = "[...document.querySelectorAll('#main .body > .term:not(.hidden):not(.slot)')].sort((a,b)=>Number(a.style.order)-Number(b.style.order))"
        def shown():
            return js("%s.map(e=>e.dataset.sid || (e.classList.contains('filespane') ? 'files' : 'tool'))" % cells)
        def current():
            ab("wait", "--fn", "!!document.querySelector('#main > header')")   # a reload can catch #main between renders
            return js("document.querySelector('#main > header').dataset.sid")
        def open_chooser(menu=False):
            before, panes = current(), shown()
            if menu:
                expect("chooser menu open", ab("click", ".layoutctl button.beside").get("success"), "Beside ▾ did not open")
                expect("chooser menu", ab("click", BESIDE_MENU + " .lfoot button:first-child").get("success"), "Choose panes missing from Beside ▾")
            else:
                expect("chooser palette", palette_run("Grid: choose panes…"), "Choose panes command missing")
            expect("chooser open focus", current() == before and shown() == panes, "opening chooser changed session or panes")
            expect("chooser excludes ended", js("window.__pastGridLive || !document.querySelector('#overlay input[data-id=%s]')" % jq(ended)),
                   "ended sessions must not be offered in Choose panes")
        def draft(ids):
            available = js("[...document.querySelectorAll('#overlay input[data-id]')].map(e=>e.dataset.id)")
            expect("chooser available panes", all(x in available for x in ids), "a selected session is missing from the chooser")
            # Each change redraws the list. Resolve a fresh checkbox for every user action.
            for ident in available:
                selector = '#overlay input[data-id="%s"]' % ident
                checked = js("document.querySelector(%s).checked" % jq(selector))
                if checked != (ident in ids):
                    ab("scrollintoview", selector)
                    # Toggle by pointer: an unchecked draft-only DB panel removes its row, so
                    # check/uncheck's post-action element lookup cannot verify it. The final
                    # draft assertion below verifies the resulting selection after every redraw.
                    result = ab("click", selector)
                    expect("chooser checkbox reachable", result.get("success"), result.get("error") or "checkbox pointer action failed")
            expect("chooser draft", sorted(js("[...document.querySelectorAll('#overlay input:checked')].map(e=>e.dataset.id)")) == sorted(ids), "checkbox draft differs from requested panes")
        def apply(ids, menu=False):
            open_chooser(menu)
            before = current()
            draft(ids)
            expect("chooser editing focus", current() == before, "editing checkboxes changed the active session")
            expect("chooser Show", ab("click", "#overlay button.primary").get("success"), "Show did not respond to a pointer click")
            settle()
            label = "chooser exact %d panes" % len(ids)
            state = js("""({
                shown: %s.map(e=>e.dataset.sid || (e.classList.contains('filespane') ? 'files' : 'tool')),
                noAdd: !document.querySelector('#main .slot:not(.hidden)'),
                active: document.querySelector('#main > header').dataset.sid,
                saved: JSON.parse(localStorage.getItem('piper.grid')),
                focus: document.activeElement?.closest('#main .term')?.dataset.sid,
                typing: !!document.activeElement?.matches('.xterm-helper-textarea')
            })""" % cells)
            expect(label, sorted(state["shown"]) == sorted(ids), "Show must display exactly the checked panes; got %r, wanted %r" % (state["shown"], ids))
            expect(label + " / no Add", state["noAdd"], "Show unexpectedly opened an Add cell")
            chosen_sessions = [x for x in ids if any(v["id"] == x for v in sessions)]
            expect(label + " / active", state["active"] == before if before in ids or not chosen_sessions else state["active"] in chosen_sessions,
                   "active session must stay when selected, otherwise move to a selected session")
            expect(label + " / saved", sorted(state["saved"]) == sorted(ids), "saved pick differs from the chosen panes")
            if chosen_sessions:
                if js("matchMedia('(pointer: coarse)').matches"):
                    expect(label + " / touch focus", not state.get("typing"),
                           "Show must not open the native keyboard on a touch device")
                else:
                    expect(label + " / keyboard focus", state.get("focus") == state["active"],
                           "Show must focus the selected active terminal so typing cannot stay in the old session")
            scan(label)
            shot(label)
        def past_grid(ids):
            # Model a pane selected while running and ending later; ended sessions are no longer selectable.
            js("""(() => {
                const real = window.fetch.bind(window);
                window.__pastGridPolls = 0; window.__pastGridLive = true;
                window.fetch = async (input, init) => {
                    if (!String(input).includes('/api/state')) return real(input, init);
                    const headers = new Headers(init?.headers); headers.delete('If-None-Match');
                    const r = await real(input, {...init, headers}), data = await r.json();
                    const s = data.sessions.find(s => s.id === %s);
                    if (s && window.__pastGridLive) s.state = 'ready';
                    window.__pastGridPolls++;
                    return new Response(JSON.stringify(data), {status:r.status, headers:r.headers});
                };
                window.__pastGridRestore = () => { window.fetch = real; };
            })()""" % jq(ended))
            ab("wait", "--fn", "window.__pastGridPolls >= 2")
            apply(ids)
            js("window.__pastGridLive = false; window.__pastGridPolls = 0")
            ab("wait", "--fn", "window.__pastGridPolls >= 2")
            js("window.__pastGridRestore()")

        def follow_focus(ids):
            composer_target = js("JSON.parse(sessionStorage.getItem('piper.composer.draft')).to") if mods.get("composer") else ""
            inspector_was_open = js("document.querySelector('[aria-label=\"context panel\"]').getAttribute('aria-pressed') === 'true'")
            if not inspector_was_open:
                ab("click", "[aria-label='context panel']")
            beside_click("Files")
            pick = js("localStorage.getItem('piper.grid')")
            projects = {s["id"]: s["project"] for s in sessions}
            for ident in ids + list(reversed(ids)):
                selector = '#main .term[data-sid="%s"] .xterm-screen' % ident
                # Touch mode (CI's headless Chromium reports hover: none) adds the Keys toggle to the pane header one
                # frame later and the terminal refits after it: click once its rows fit the pane, not the stale size.
                ab("wait", "--fn", """(() => { const e = document.querySelector(%s), t = e?.closest('.terminal');
                    return !!t && e.getBoundingClientRect().height <= t.getBoundingClientRect().height + 1; })()""" % jq(selector))
                clicked = ab("click", selector)
                expect("chooser focus pointer", clicked.get("success"), "terminal click failed: %s" % (clicked.get("error") or clicked))
                settle()
                expect("chooser context header", current() == ident, "header did not follow the focused session")
                expect("chooser context inspector", js("document.querySelector('#inspector').dataset.session") == ident,
                       "visible inspector did not follow the focused session")
                expect("chooser context Files", projects[ident] in js("document.querySelector('#main .filespane .tlabel').textContent"),
                       "Files did not follow the focused project")
                expect("chooser context grid", js("localStorage.getItem('piper.grid')") == pick, "focusing a session changed the grid pick")
                if mods.get("composer"):
                    expect("chooser context composer", js("document.querySelector('.ctarget-label').classList.contains('warn')") == (ident != composer_target),
                           "the original draft target must stay, with a warning when another session is active")
                    expect("chooser focus keeps draft", js("JSON.parse(sessionStorage.getItem('piper.composer.draft')).to") == composer_target,
                           "terminal focus silently retargeted the draft")
                scan("chooser context follows focus")
            shot("chooser context follows focus")
            click("#main .filespane .tlabel button", "remove", "data-act")
            if not inspector_was_open:
                ab("click", "[aria-label='context panel']")
        # Restoring a remembered grid must drop its ended session and count the active newcomer.
        past_grid([other, ended])
        layout_single()
        palette_run(DEMO_TITLE)
        expect("restore grid preview", (beside_item(RESTORE_ITEM) or {}).get("caption") == "Grid 2",
               "Grid preview must include the current session and exclude the ended one")
        layout_grid()
        expect("restore grid without ended", sorted(shown()) == sorted([other, DEMO_SID]),
               "restoring Grid 2 resurrected the ended session or omitted the current one")
        scan("restore grid without ended")
        shot("restore grid without ended")
        # Exact reported lifecycle: old remembered pair, a finished session, current one still starting.
        js("""(() => {
            const realFetch = window.fetch.bind(window);
            window.__restoreStage = 'starting';
            window.fetch = async (input, init) => {
                if (!String(input).includes('/api/state')) return realFetch(input, init);
                const headers = new Headers(init?.headers); headers.delete('If-None-Match');
                const r = await realFetch(input, {...init, headers}), data = await r.json();
                const s = data.sessions.find(s => s.id === %s);
                if (s && window.__restoreStage) {
                    s.state = window.__restoreStage; s.pid = null; s.phase = 'hooks';
                    s.detail = 'Grid lifecycle fixture'; s.blocks = [];
                }
                return new Response(JSON.stringify(data), {status: r.status, headers: r.headers});
            };
            window.__restoreRealFetch = () => { window.fetch = realFetch; };
        })()""" % jq(DEMO_SID))
        for stage, entry in [("starting", "button"), ("preflight", "palette"), ("blocked", "keyboard")]:
            js("window.__restoreStage = %s" % jq(stage))
            past_grid([other, ended])
            layout_single()
            palette_run(DEMO_TITLE)
            ab("wait", "--fn", "!!document.querySelector('#main > header[data-state=%s]')" % stage)
            expect("restore lifecycle preview / " + entry, (beside_item(RESTORE_ITEM) or {}).get("caption") == "Grid 2", "preview must count the starting session")
            if entry == "button":
                layout_grid()
            elif entry == "palette":
                expect("restore lifecycle palette", palette_run("Grid: its 2 panes"), "palette restore count differs from button")
            else:
                key('g')
                settle()
            expect("restore lifecycle panes / " + entry, sorted(shown()) == sorted([other, DEMO_SID]), "restore must keep the current no-PTY session and exclude the ended one")
            expect("restore lifecycle active / " + entry, current() == DEMO_SID, "restore switched away from the current session")
            expect("restore lifecycle status / " + entry, js("!!document.querySelector('#main .sessionpane[data-sid=%s]:not(.hidden)')" % jq(DEMO_SID)), "the starting session must occupy its own pane")
            scan("restore lifecycle / " + entry)
            shot("restore lifecycle / " + entry)
        js("window.__restoreRealFetch()")
        ab("wait", "--fn", "!document.querySelector('#main > header[data-state=blocked]')")
        expect("restore lifecycle PTY attaches", sorted(shown()) == sorted([other, DEMO_SID]), "PTY attachment changed pane membership")
        reload()
        settle()
        expect("restore lifecycle reload pick", sorted(js("JSON.parse(localStorage.getItem('piper.grid'))")) == sorted([other, DEMO_SID]), "reload resurrected the ended pane")
        palette_run(DEMO_TITLE)
        if not js("!!document.querySelector('#main .body.grid')"):
            layout_grid()
        expect("restore lifecycle reload panes", sorted(shown()) == sorted([other, DEMO_SID]), "restoring after reload changed the selected pair")
        layout_single()
        reload()
        settle()
        expect("restore lifecycle reload Single", js("!document.querySelector('#main .body.grid')"), "reload lost the explicit Single choice")
        layout_grid()
        expect("restore lifecycle Single reload pair", sorted(shown()) == sorted([other, DEMO_SID]), "Single reload resurrected a stale session")
        shot("restore lifecycle after reload")
        apply([DEMO_SID, other, sid])
        # Cancel and Escape discard edits; opening from a pane menu must also preserve the active session.
        for escape in (False, True):
            before, panes = current(), shown()
            open_chooser(menu=True)
            draft([other])
            if escape:
                ab("press", "Escape")
            else:
                click("#overlay button", "Cancel")
            expect("chooser cancel", current() == before and shown() == panes, "Cancel / Escape changed the session or grid")
        apply([DEMO_SID], menu=True)
        expect("chooser one is Single", js("!document.querySelector('#main .body.grid')"), "one chosen session must be Single")
        if mods.get("composer"):
            palette_run("Composer")
            ab("fill", "#main .composer textarea", "Grid context draft")
        apply([other, sid])  # neither is the previously active session
        if mods.get("composer"):
            expect("chooser draft target", js("document.querySelector('.ctarget-label').classList.contains('warn')"),
                   "Show switched sessions but did not warn that the draft still belongs to the original session")
            expect("chooser keeps draft", js("JSON.parse(sessionStorage.getItem('piper.composer.draft')).to") == DEMO_SID,
                   "changing focus must not retarget an existing draft")
            ab("fill", "#main .composer textarea", "")
            ab("fill", "#main .composer textarea", "Grid focus draft")  # now belongs to one of the visible terminals
        follow_focus([other, sid])
        if mods.get("composer"):
            ab("fill", "#main .composer textarea", "")
        apply([DEMO_SID])
        if mods.get("composer"):
            expect("chooser empty composer target", DEMO_TITLE in js("document.querySelector('.ctarget-label').textContent")
                   and not js("document.querySelector('.ctarget-label').classList.contains('warn')"), "empty composer did not follow Show")
            ab("focus", "#main .composer textarea")
            ab("press", "Escape")
        apply([DEMO_SID, other, sid])
        apply([other], menu=True)  # a different single session, from a three-project grid
        apply([DEMO_SID, other])
        past_grid([DEMO_SID, ended])
        open_chooser(menu=True)
        expect("chooser drops ended draft", js("[...document.querySelectorAll('#overlay input:checked')].map(e=>e.dataset.id)") == [DEMO_SID],
               "ended saved picks must not count towards Show or the pane limit")
        # Long real-world titles/paths plus a non-overlay scrollbar must stay inside the list.
        js("""(() => {
            const list = document.querySelector('#overlay .gridchooser');
            const name = list.querySelector('.pitem .name');
            name.lastChild.textContent = ' #4821 Split the ordering API into a frontend / backend part and implement a very long name';
            const notes = [...list.querySelectorAll('.pitem > .mut')];
            notes[0].textContent = 'waiting for your approval';
            notes.at(-1).textContent = '/Users/developer/projects/a-very-long-project-directory/checkout';
        })()""")
        expect("chooser columns contained", js("""(() => {
            const list = document.querySelector('#overlay .gridchooser'), box = list.getBoundingClientRect();
            return list.scrollWidth <= list.clientWidth + 1 && [...list.querySelectorAll('.pitem')].every(row => {
                const r = row.getBoundingClientRect(), cb = row.querySelector('input').getBoundingClientRect();
                const note = row.querySelector(':scope > .mut'), n = note.getBoundingClientRect();
                return r.left >= box.left && r.right <= box.left + list.clientWidth + 1 &&
                    cb.width > 8 && cb.left >= r.left && n.width > 40 && n.right <= r.right + 1 &&
                    (note.scrollWidth <= note.clientWidth + 1 || getComputedStyle(note).textOverflow === 'ellipsis');
            });
        })()"""), "chooser columns or checkboxes extend beyond the scrollport")
        scan("chooser long labels")
        shot("chooser without ended sessions")
        ab("click", "#overlay button.primary")
        settle()
        expect("chooser Show drops ended", shown() == [DEMO_SID], "Show retained an invisible ended pick")
        apply(["files"])  # a tool alone must remain selected without adding its agent back
        apply([DEMO_SID])
        # Empty draft is not a hidden "show all": keep Show disabled until a pane is selected.
        open_chooser()
        draft([])
        expect("chooser empty", js("[...document.querySelectorAll('#overlay button')].find(b=>b.textContent==='Show').disabled"), "empty selection must not apply an unrelated grid")
        click("#overlay button", "Cancel")
        expect("chooser empty cancelled", shown() == [DEMO_SID], "cancelling empty draft changed the workspace")
        reload()
        settle()
        expect("chooser remembered exact pick", js("JSON.parse(localStorage.getItem('piper.grid'))") == [DEMO_SID], "reload resurrected unselected panes")
        # Browser-only incoming state fixture: a blocked session can be chosen before a PTY exists.
        js("""(() => {
            const realFetch = window.fetch.bind(window);
            window.__chooserBlocked = false; window.__chooserPolls = 0;
            window.fetch = async (input, init) => {
                if (!String(input).includes('/api/state')) return realFetch(input, init);
                const headers = new Headers(init?.headers); headers.delete('If-None-Match');
                const r = await realFetch(input, {...init, headers});
                const data = await r.json(), s = data.sessions.find(s => s.id === %s);
                if (s) { s.state = 'blocked'; s.pid = null; s.detail = 'Chooser focus fixture'; s.blocks = []; }
                window.__chooserBlocked = true; window.__chooserPolls++;
                return new Response(JSON.stringify(data), {status: r.status, headers: r.headers});
            };
        })()""" % jq(other))
        ab("wait", "--fn", "window.__chooserBlocked")
        open_chooser()
        draft([other])
        ab("click", "#overlay button.primary")
        settle()
        expect("chooser blocked Single focus", js("!!document.activeElement?.closest('#main .body')"),
               "a chosen session without a PTY must receive keyboard focus in its status panel")
        js("window.__chooserPolls = 0")
        ab("wait", "--fn", "window.__chooserPolls >= 2")
        expect("chooser blocked Single focus after polling", js("!!document.activeElement?.closest('#main .body')"),
               "polling replaced the focused status panel and lost keyboard focus")
        scan("chooser blocked Single")
        apply([other, DEMO_SID])
        expect("chooser blocked grid focus", js("document.activeElement?.closest('#main .sessionpane')?.dataset.sid") == other,
               "a chosen grid session without a PTY must focus its own status panel")
        shot("chooser blocked grid")
        apply([DEMO_SID])
        reload()  # remove only the incoming-state fixture
        settle()
        palette_run(DEMO_TITLE)
        layout_single()
    finally:
        api("/api/sessions/%s/stop" % sid, {})
        if not composer_was_on:
            api("/api/features", {"modules": {"composer": False}})
            reload()
            settle()


def prodcheck_session() -> bool:
    """the morning check's session (fake claude: it stays at the prompt); started by the first call"""
    has = lambda: any(x.get("kind") == "prodcheck" for x in api("/api/state")["sessions"])  # noqa: E731
    if not has():
        try:
            api("/api/prod/run", {"mode": "check"})
        except urllib.error.HTTPError:
            return False
        end = time.time() + 30
        while time.time() < end and not has():
            time.sleep(0.5)
        settle(1.0)
    return has()


def files_deep(mods: dict) -> None:
    """N10-B: Files with a long-named file open (tab, breadcrumbs, status bar), the search panel with hits, the same
    beside the agent drawer, and the Review dialog - the gate scanned only the empty Files tab (B-1/B-3/B-4/B-8 were
    outside it)"""
    if not (click("nav.tabs button", "Files") and view() == "files"):
        return
    js("(() => { const d = document.querySelector('.tree [data-nav=\"docs\"]'); if (d && d.dataset.open !== '1') d.click(); })()")
    settle()
    if not expect("files: long file", click(".tree [data-nav=%s]" % jq(LONG)), "the long-named file is not in the tree"):
        return
    scan("files: long file")
    # "Search 3" once it has hits; a click on the open tab folds the panel
    if click_start(".fstatus .pt", "Search") and (js("!!document.querySelector('.fpanel input.sq')")
                                                   or click_start(".fstatus .pt", "Search")):
        js("(() => { const i = document.querySelector('.fpanel input.sq'); i.value = 'long-name-hit'; "
           "i.dispatchEvent(new Event('input', {bubbles: true})); "
           "i.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true})); })()")
        ready = "[%s, %s].every(path=>[...document.querySelectorAll('.fpanel .hfile')].some(node=>node.title===path))" % (jq(LONG), jq(SEARCH_FIXTURE))
        expect("files: search hits", ab("wait", "--fn", ready).get("success"), "the two public fixture files were not found")
        scan("files: search hits")
    if mods.get("agent") and api("/api/state").get("feed", {}).get("on") and click("#actbar button", "Agent", attr="aria-label"):
        scan("files: long file + agent drawer")
        click("#actbar button", "Agent", attr="aria-label")
    if click("#inspector button", "Review"):
        time.sleep(1)
        settle()
        scan("review")
        close_overlay()
    click("nav.tabs button", "Terminal")


def http_deep(mods: dict) -> None:
    """N10-C: the HTTP tab after a run (results, a request's detail), Environment settings (N10-C-9: the focus on the
    tunnel choice), the same beside the agent drawer - the gate scanned only the HTTP tab as it opens"""
    if not mods.get("http") or not (click("nav.tabs button", "HTTP") and view() == "http"):
        return
    if click_start("button", "Run all on dev"):
        time.sleep(1.5)
        settle()
        scan("http: run results")
    if click(".hpreqname", "ping"):
        scan("http: request detail")
    if click_start("button", "Environment"):
        time.sleep(0.8)
        settle()
        expect("http: environment settings", bool(js("document.activeElement?.getAttribute('role') === 'radio'")),
               "the dialog did not put the focus on the tunnel choice")
        scan("http: environment settings")
        close_overlay()
    if mods.get("agent") and api("/api/state").get("feed", {}).get("on") and click("#actbar button", "Agent", attr="aria-label"):
        scan("http: results + agent drawer")
        click("#actbar button", "Agent", attr="aria-label")
    click("nav.tabs button", "Terminal")


def security_notice(widths):
    """The one-time Security screen for a user onboarded before the update:
    Minimal preselected, shown once, an own mix only informed. Needs the harness's files (SERVE_WORK)."""
    if not SERVE_WORK:
        return
    ff, pf = os.path.join(SERVE_WORK, "ph", "features.json"), os.path.join(SERVE_WORK, "ph", "policy.json")
    with open(pf) as f:
        pol = f.read()
    def unseen(security=None):
        with open(ff) as f:
            d = json.load(f)
        d.pop("seen", None)
        with open(ff, "w") as f:
            json.dump(dict(d, onboarded=True), f)
        with open(pf, "w") as f:
            f.write(pol if security is None else json.dumps(dict(json.loads(pol), security=security)))
        reload()
        settle(1)
    try:
        for w in widths:
            CTX.update(preset="security-notice", width=w)
            ab("set", "viewport", str(w), str(HEIGHT.get(w, 1000)))
            unseen()
            expect("notice: minimal", js("document.querySelector('.sn input[name=sn-profile]:checked')?.value === 'hole' && document.querySelector('[data-notice=apply]')?.textContent === 'Keep Minimal'"),
                   "an onboarded user without a choice must see the notice with Minimal preselected")
            scan("notice: minimal")
            shot("notice: minimal")
            click("[data-notice=apply]")
            reload()
            settle(1)
            expect("notice: once", js("!document.querySelector('.sn')"), "the notice must not come back after it was shown")
        unseen({"db_prod_where": True, "piper_port": True})
        expect("notice: custom", js("!document.querySelector('.sn input') && document.querySelector('.sn-own')?.textContent.includes('Custom, 2 of')"),
               "an own mix must only be informed, nothing preselected")
        scan("notice: custom")
        shot("notice: custom")
        click("[data-notice=dismiss]")
        expect("notice: dismissed", not overlay_open(), "Got it must close the notice")
    finally:
        with open(pf, "w") as f:
            f.write(pol)


def security_profiles(widths):
    """Claude Security redesign: real saved presets, in-place details, drafts, search and module gates."""
    load_preset('all')
    click_start('#pending button', 'Deny')
    field = next(s for s in api('/api/settings')['sections'] if s['id'] == 'security')['fields'][0]
    ids = [i['id'] for g in field['tree'] for i in (g.get('items', []) + [i for sg in g.get('groups', []) for i in sg['items'] + sg.get('guards', [])])]
    required = {i['id'] for g in field['tree'] for sg in g.get('groups', []) for i in sg['items'] if i.get('required')}
    presets = field['presets']
    def selected():
        f = next(s for s in api('/api/settings')['sections'] if s['id'] == 'security')['fields'][0]
        return {k for k, on in f['value'].items() if on}
    def chosen(profile):
        return {k for k, on in presets[profile].items() if on}
    def active(profile):
        return js("[...document.querySelectorAll('[data-profile][aria-pressed=true]')].map(e=>e.dataset.profile)") == [profile]
    def open_area(area):
        sel = '[data-area="%s"] > .sc-area button' % area
        if js('document.querySelector(%s)?.getAttribute("aria-expanded") !== "true"' % jq(sel)):
            click(sel)
    for width in widths:
        CTX.update(preset='security-redesign', width=width)
        ab('set', 'viewport', str(width), str(844 if width == 390 else 1560 if width == 1440 else HEIGHT.get(width, 900)))
        api('/api/settings', {'section': 'security', 'values': {'security': presets['recommended']}, 'confirm': ['security']})
        js("localStorage.removeItem('piper.settings.secopen')")
        reload()
        settle()
        palette_run('Settings')
        click('[data-nav="security"]')
        expect('security unified panel', js("!!document.querySelector('.sc-panel') && !document.querySelector('.sc-overview,.sc-back') && !document.querySelector('.sc-options:not([hidden])')"), 'separate mode or details open by default')
        expect('security stored mix stays Custom', not active('recommended') and selected() == chosen('recommended') and js("document.querySelector('.sc-profile-status')?.textContent.includes('saved switches are kept')"), 'matching saved switches must not opt in to new profile rules')
        click('[data-profile="recommended"]')
        click('#overlay.open button', 'Apply Recommended')
        expect('security saved profile', active('recommended'), 'explicitly applied Recommended must be selected exactly')
        # ProfilePolicyTest.test_presets_and_new_default includes the worktree stack card.
        expect('security stack approval', all('ask.stack_mode' in chosen(p) for p in ('hole', 'recommended', 'guarded')),
               'every profile must include the worktree stack approval')
        expect('security profiles scope', js("document.querySelector('.sc-profile-lead')?.textContent.includes('sets all 65 approvals and protections on this page') && document.querySelectorAll('.sc-profiles [data-profile]').length === 3 && document.querySelector('.sc-profiles .on .sn-current')?.textContent === 'CURRENT'"), 'profile cards must identify their page-wide scope and current selection')
        expect('security profile counts', js("[...document.querySelectorAll('.sc-profile-count')].map(e=>e.textContent)") == ['17 of 65 switches on', '38 of 65 switches on', '65 of 65 switches on'], 'profile counts do not match the tree')
        click('[data-profile="recommended"]')
        expect('security current profile is stable', not overlay_open() and active('recommended'), 'current profile opens an unnecessary confirmation')
        scan('security S1 main')
        shot('security-S1-main')
        click('[data-profile="hole"]')
        click('#overlay.open button', 'Cancel')
        expect('security preset cancel', active('recommended') and selected() == chosen('recommended'), 'cancel modified security')
        click('[data-profile="guarded"]')
        expect('security preset scope confirmation', js("document.querySelector('#overlay.open').textContent.includes('Apply the Strict profile?') && document.querySelector('.sc-profile-impact')?.textContent.includes('Sets all 65 approvals and protections') && document.querySelector('.sc-profile-impact')?.textContent.includes('27 switches change')"), 'confirmation does not explain replacing the full profile')
        shot('security-profile-confirm')
        click('#overlay.open button', 'Apply Strict')
        expect('security Strict', selected() == set(ids) and active('guarded'), 'Strict did not enable the full tree')
        click('[data-nav="databases"]')
        expect('Strict effective fields visible', js("!document.querySelector('#st-databases-prod_read') && document.querySelector('#st-databases-mask_test')?.checked && document.querySelector('#st-databases-mask_test')?.disabled"), 'Production read approvals are mandatory and Strict locks its masking option')
        scan('security Strict database')
        shot('security-strict-database')
        click('[data-nav="security"]')
        click('[data-profile="recommended"]')
        click('#overlay.open button', 'Apply Recommended')
        expect('security timing', js("document.querySelector('.st-note')?.textContent.includes('sandbox at next start')"), 'missing effective timing')
        open_area('db')
        expect('security required locked', js("[...document.querySelectorAll('[data-area=db] [data-sec] input:disabled')].length") == 2, 'production approvals must stay locked')
        js("(() => { const s=document.querySelector('.st-sec'), a=document.querySelector('[data-area=db]'); s.scrollTop += a.getBoundingClientRect().top-s.getBoundingClientRect().top; })()")
        scan('security S2 required')
        shot('security-S2-db-required')
        open_area('http')
        js("(() => { const s=document.querySelector('.st-sec'), a=document.querySelector('[data-area=http]'); s.scrollTop += a.getBoundingClientRect().top-s.getBoundingClientRect().top; })()")
        scan('security S4 HTTP')
        shot('security-S4-http')
        open_area('start')
        js("(() => { const s=document.querySelector('.st-sec'), a=document.querySelector('[data-area=start]'); s.scrollTop += a.getBoundingClientRect().top-s.getBoundingClientRect().top; })()")
        scan('security S2 expanded')
        shot('security-S2-expanded')
        open_area('git')
        click('[data-sec="ask.git_push"] label.switch')
        click('[data-sec="ask.git_commit"] label.switch')
        expect('security counts individual changes', js("document.querySelector('.st-scount').textContent.includes('2 unsaved changes')"), 'whole tree counted as one changed field')
        js("document.querySelector('.st-sec').scrollTop = 0")
        shot('security-S3-two-changes')
        click('[data-profile="hole"]')
        expect('security preset draft warning', js("document.querySelector('#overlay.open').textContent.includes('Your 2 unsaved changes in this section are replaced')"), 'preset can replace a draft without explaining it')
        click('#overlay.open button', 'Cancel')
        click('.st-undo')
        open_area('tools')
        ab('focus', '[data-sec="db_prod_where"] input')
        ab('press', 'Space')
        expect('security keyboard focus', js("document.activeElement === document.querySelector('[data-sec=db_prod_where] input')"), 'switch redraw lost keyboard focus')
        expect('security draft pending', selected() == chosen('recommended') and js("!document.querySelector('.st-savebar').hidden"), 'draft must not save at once')
        expect('security custom exact', js("!document.querySelector('[data-profile][aria-pressed=true]') && document.querySelector('.sc-profile-status')?.textContent.includes('Custom') && !document.querySelector('.sc-profile-status [role=radio]')"), 'custom draft claims a full preset')
        click('[data-nav="sessions"]')
        click('[data-nav="security"]')
        expect('security retained draft', js("!document.querySelector('[data-sec=db_prod_where] input').checked"), 'section navigation discarded security draft')
        shot('security-unsaved-guard')
        click('.st-undo')
        expect('security discarded', active('recommended') and js("document.querySelector('[data-sec=db_prod_where] input').checked && document.querySelector('.st-savebar').hidden"), 'Discard did not restore saved security')
        click('[data-sec="db_prod_where"] label.switch')
        click('.st-save')
        if overlay_open():
            expect('security weakening locked', js("document.querySelector('#overlay.open button.danger').disabled"), 'weakening must wait for acknowledgment')
            click('#overlay.open .st-ack')
            click('#overlay.open button', 'Save anyway')
        expect('security custom saved', selected() == chosen('recommended') - {'db_prod_where'}, 'custom draft was not persisted')
        click('.sc-custom-actions button', 'Show changes')
        expect('security differences filter', js("[...document.querySelectorAll('[data-sec]')].map(e=>e.dataset.sec)") == ['db_prod_where'], 'filter must show exactly differing switches')
        expect('security reset opens confirmation', click('.sc-custom-actions button', 'Reset to Recommended…'), 'reset action missing')
        click('#overlay.open button', 'Apply Recommended')
        expect('security reset clears filter', selected() == chosen('recommended') and js("!document.querySelector('.sc-filter')"), 'reset kept a stale changes filter')
        # Search the displayed label for db_unmask in the Databases approval group (security.ASK_GROUPS).
        ab('fill', '.st-search', 'Unmask values')
        settle()
        expect('security search', js("!!document.querySelector('[data-sec=\"ask.db_unmask\"]')"), 'search did not open matching approval area')
        ab('fill', '.st-search', '')
        settle()
        click('[data-profile="hole"]')
        click('#overlay.open button', 'Apply Minimal')
        expect('security Minimal', selected() == chosen('hole') and active('hole'), 'Minimal changed its policy')
        click('.sc-plain')
        click('#overlay.open button', 'Turn off')
        if overlay_open():
            click('#overlay.open .st-ack')
            click('#overlay.open button', 'Save anyway')
        expect('security optional off', selected() == required, 'plain profile disabled required approvals')
        expect('security Plain hole label', js("document.querySelector('.sc-profile-status').textContent.includes('Only the 4 required approvals') && !document.querySelector('.sc-plain')"), 'plain state conceals required protection')
        js("document.querySelector('.st-sec').scrollTop = 0")
        shot('security-plain-profile')
        # A governed field must open its exact item, without changing the policy.
        ab('fill', '.st-search', 'Protected branches')
        click('[data-nav="git"]')
        expect('security governed link', click('.sc-governed button', 'Turn on'), 'governed field has no Security link')
        expect('security deep link', js("!!document.querySelector('[data-sec=protected_branches] input') && !document.querySelector('[data-sec=protected_branches] input').checked"), 'deep link failed to reveal exact protection')
        # Searching into a governed link must not leave an unrelated search hiding its target.
        expect('security link clears search', js("document.querySelector('.st-search').value === ''"), 'deep link kept unrelated search')
        api('/api/features', {'modules': {'github': False}})
        reload()
        settle()
        palette_run('Settings')
        click('[data-nav="security"]')
        expect('security github off', js("!document.querySelector('[data-area=github]')"), 'disabled GitHub module still shows an approval area')
        expect('security profile counts follow modules', js("document.querySelector('.sc-profile-lead')?.textContent.includes('sets all 60 approvals and protections') && document.querySelector('[data-profile=guarded] .sc-profile-count')?.textContent === '60 of 60 switches on'"), 'profile totals include hidden GitHub rows')
        click('[data-profile="guarded"]')
        expect('security confirmation follows modules', js("document.querySelector('.sc-profile-impact')?.textContent.includes('Sets all 60 approvals and protections')"), 'confirmation count disagrees with the page')
        click('#overlay.open button', 'Cancel')
        api('/api/features', {'modules': {'github': True}})
        api('/api/settings', {'section': 'security', 'values': {'security': presets['hole']}, 'confirm': ['security']})
        reload()
        settle()


def security_required(widths):
    """Actual piperd startup migration, Settings round trips and locked individual/group/profile switches."""
    required = {"ask.db_read_prod", "ask.db_write_prod", "ask.http_prod", "ask.http_host"}
    restore = required | {"ask.db_write_test", "ask.http_test", "ask.settings_change", "ask.allow_domain"}
    path = os.path.join(SERVE_WORK, "ph", "policy.json")
    with open(path) as f:
        policy = json.load(f)
    expect("startup migration marker", policy.get("security_profiles_migration") == 4, "main did not migrate policy")
    # Historical REV-2 snapshots, independent of today's profile definitions.
    old_minimal = set("db_prod_where ask.http_test ask.http_prod ask.http_host ask.db_write_test ask.db_read_prod ask.db_write_prod ask.settings_change ask.allow_domain protected_mounts piper_port docker_proxy git_fail_closed write_guard ask.write_exec stack_scope forbidden_keys".split())
    old_recommended = old_minimal | set("strip_secrets hidden_files db_masking ask.git_push ask.git_run ask.git_run_project ask.gitlab_mr_merge ask.gitlab_job_play ask.gitlab_job_protected ask.edit_file ask.write_file ask.db_unmask ask.db_other ask.stop_session".split())
    field = next(s for s in api("/api/settings")["sections"] if s["id"] == "security")["fields"][0]
    for profile, old in (("hole", old_minimal), ("recommended", old_recommended), ("guarded", set(field["presets"]["guarded"]))):
        policy.pop("security_profiles_migration", None)
        policy.pop("security_profile", None)
        policy.update(security={i: True for i in old}, security_rev=2)
        with open(path, "w") as f:
            json.dump(policy, f)
        expect("legacy profile restart " + profile, restart_piperd(), "isolated piperd did not restart")
        migrated = next(s for s in api("/api/settings")["sections"] if s["id"] == "security")["fields"][0]
        expect("legacy profile upgraded " + profile, migrated["profile"] == profile and
               {k for k, on in migrated["value"].items() if on} == set(field["presets"][profile]), "legacy profile did not upgrade exactly")
        width = widths[0]
        CTX.update(preset="migration", width=width)
        ab("set", "viewport", str(width), str(HEIGHT.get(width, 1080)))
        reload()
        settle()
        palette_run("Settings")
        click("button[data-nav='security']")
        selector = '[data-profile="%s"]' % profile
        expect("migrated profile selected " + profile, js("document.querySelector(%s)?.getAttribute('aria-pressed') === 'true'" % jq(selector)), "migrated profile not selected in GUI")
        shot("legacy-profile-" + profile)
    # New manual saves stay Custom across a restart, even with all Strict bits.
    api("/api/settings", {"section": "security", "values": {"security": field["presets"]["guarded"]}, "confirm": ["security"]})
    expect("current custom restart", restart_piperd(), "isolated piperd did not restart")
    current = next(s for s in api("/api/settings")["sections"] if s["id"] == "security")["fields"][0]
    expect("current custom preserved", current["profile"] == "custom", "new manual save was converted to Strict")
    # A legacy custom mix must retain every effective switch.
    policy.pop("security_profiles_migration", None)
    policy.pop("security_profile", None)
    policy.update(security={"ask.gitlab_comment": True}, security_rev=2)
    with open(path, "w") as f:
        json.dump(policy, f)
    expect("startup restore restart", restart_piperd(), "isolated piperd did not restart")
    def value():
        sec = next(s for s in api("/api/settings")["sections"] if s["id"] == "security")
        return {k for k, v in sec["fields"][0]["value"].items() if v}
    expect("startup preserves manually selected switches", value() == required | {"ask.gitlab_comment"}, "migration changed existing optional switches")
    api("/api/settings", {"section": "security", "values": {"security": {}}, "confirm": ["security"]})
    expect("settings cannot disable production", value() == required, "API disabled a required approval")
    expect("second startup", restart_piperd(), "isolated piperd did not restart twice")
    expect("restore runs once", value() == required, "restart re-enabled optional approvals")
    for width in widths:
        CTX.update(preset="required", width=width)
        ab("set", "viewport", str(width), str(HEIGHT.get(width, 1080)))
        reload()
        settle()
        expect("required settings opens", palette_run("Settings"), "Settings unavailable")
        click("button[data-nav='security']")
        # Search opens Details directly without depending on saved fold state.
        ab("fill", ".st-search", "Approvals")
        settle()
        locked = js("JSON.stringify([...document.querySelectorAll('.sc-kind input:disabled')].map(b => b.closest('[data-sec]').dataset.sec))")
        expect("required switches locked", set(locked) == required, "mandatory buttons are not disabled")
        expect("optional switch editable", js("!document.querySelector('[data-sec=\"ask.db_write_test\"] input').disabled"), "test write unexpectedly locked")
        shot("required-approvals")
        # Toggle every approval on and off through the parent control; required rows stay on.
        for area in ('git', 'gitlab', 'github', 'projects', 'db', 'http', 'agents'):
            click('[data-area="%s"] .sc-all label.switch' % area)
            click('[data-area="%s"] .sc-all label.switch' % area)
        expect("group preserves required", set(js("JSON.stringify([...document.querySelectorAll('.sc-kind.on')].map(e => e.dataset.sec))")) == required,
               "group toggle disabled production or retained optional cards")
        click("button.st-save")
        if overlay_open():
            click("#overlay.open button", "Save anyway")
        expect("group saved required", value() == required, "group save weakened required approvals")
        # Plain profile still retains production authorization.
        ab("fill", ".st-search", "Approvals")
        settle()
        click("button.link", "Turn off optional guards…")
        click("#overlay.open button", "Turn off")
        expect("plain profile preserves required", value() == required, "plain profile disabled production approvals")
        shot("required-profile")
    api("/api/settings", {"section": "git", "values": {"protected_branches": ["main"]}, "confirm": ["protected_branches"]})
    api("/api/settings", {"section": "security", "values": {"security": {"ask.gitlab_job_protected": True}}, "confirm": ["security"]})
    reload()
    settle()
    palette_run("Settings")
    ab("fill", ".st-search", "Protected branches")
    settle()
    click("button[data-nav='git']")
    expect("CI branch setting is active", js("!!document.querySelector('[data-field=protected_branches]:not(.governed)') && !document.querySelector('[data-field=protected_branches] .sc-governed')"),
           "branch list is marked unused despite enabled CI approval")
    expect("CI branch setting copy", js("document.querySelector('[data-field=protected_branches]')?.textContent.includes('protected CI-job approval')"),
           "branch setting describes only push blocking while CI approval uses it")
    shot("ci-protected-branches")


def quiet_windows(widths):
    """Actual GUI + controller + mailbox, including first use, drain, work, FIFO and queued worktree."""
    if not SERVE_WORK:
        raise RuntimeError("Quiet tests require their own disposable controller")
    load_preset("all")
    live = {"preflight", "preparing", "spawning", "trust", "starting", "attesting", "ready", "working", "waiting", "attention", "stopping"}
    def until(fn, seconds=20):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            value = fn()
            if value: return value
            time.sleep(.1)
        raise RuntimeError("Quiet GUI condition timed out")
    def state(): return api('/api/state')
    def active(): return state()['quiet']['active']
    def wait_js(expression):
        ab('wait', '--fn', expression)
        expect('Quiet DOM condition', js(expression), expression)
    def restore_desktop(width, queue_open):
        ab('set', 'viewport', str(width), str(HEIGHT.get(width, 900)))
        settle()
        if queue_open:
            whole_queue(True)
        visible = "!!document.querySelector('.quiet-view')?.getClientRects().length"
        if not js(visible):
            expect('Quiet return after restoring viewport', click('button[aria-label="Back to Quiet window"]'),
                   'session return chip is not available')
        wait_js(visible)
    def set_quiet_feature(enabled):
        # Menu entries are a snapshot: wait until the browser has received the change before opening one.
        js("""(async()=>{const {api}=await import('/piper/dist/api.js');const original=api.state;
          window.__quietFeatureObserved=false;window.__quietFeatureRestore=()=>{api.state=original};
          api.state=async()=>{const r=await original('');
            if(r.data?.features?.modules?.quiet===%s)window.__quietFeatureObserved=true;return r};
          window.__quietFeatureInstalled=true;})()""" % json.dumps(enabled))
        try:
            wait_js('window.__quietFeatureInstalled===true')
            api('/api/features', {'modules': {'quiet': enabled}})
            wait_js('window.__quietFeatureObserved===true')
            settle()
        finally:
            js('window.__quietFeatureRestore();delete window.__quietFeatureInstalled')
    def mailbox(sid, tool, args):
        s = next(s for s in state()['sessions'] if s['id'] == sid)
        cfg = 'claude' if s.get('claude_mode', 'session') == 'session' else 'piper'
        mb = os.path.join(SERVE_WORK, 'ph', 'sessions', sid, cfg, 'piper-mailbox')
        rid = os.urandom(16).hex()
        dest = os.path.join(mb, 'out', rid + '.json')
        with open(dest + '.tmp', 'w') as f: json.dump({'id': rid, 'tool': tool, 'args': args}, f)
        os.rename(dest + '.tmp', dest)
        answer = os.path.join(mb, 'in', rid + '.json')
        until(lambda: os.path.isfile(answer))
        with open(answer) as f: return json.load(f)
    def owner_context(phase, name='Quiet owner'):
        wait_js("!!document.querySelector('.quiet-owner')?.getClientRects().length && document.querySelector('.quiet-owner-name')?.textContent === " + json.dumps(name))
        context = js("""(() => {const c=document.querySelector('.quiet-owner');return {
          id:c?.dataset.quietOwner,reason:c?.querySelector('.quiet-owner-reason')?.title,
          outsideDetails:!c?.closest('details'),banner:document.querySelector('.quiet-banner-owner')?.textContent,
          button:!!c?.querySelector('button')};})()""")
        a = active()
        if a['phase'] != 'recovering': mailbox(DEMO_SID, 'quiet_renew', {'id': a['id']})
        expect('Quiet owner context ' + phase, context.get('id') == DEMO_SID and context.get('reason') == a['reason'] and
               context.get('outsideDetails') and context.get('button') and name in (context.get('banner') or ''), str(context))
        rid = a['id']
        click('.quiet-owner button')
        wait_js("!document.querySelector('.quiet-view')?.getClientRects().length")
        expect('Quiet owner navigation ' + phase, js("JSON.parse(localStorage.getItem('piper.last')).active") == DEMO_SID,
               'owner link selected a different session')
        expect('Quiet owner navigation preserves reservation ' + phase, active()['id'] == rid, 'navigation changed the reservation')
        expect('Quiet return from owner ' + phase, click('button[aria-label="Back to Quiet window"]'), 'Quiet return chip is not reachable')
        wait_js("!!document.querySelector('.quiet-owner')?.getClientRects().length")
    for pending in state().get('pending', []):
        api('/api/pending/' + pending['id'], {'approve': False})
    until(lambda: not state()['quiet']['operations'])
    for s in state()['sessions']:
        if s['id'] != DEMO_SID and s['state'] in live:
            api('/api/sessions/' + s['id'] + '/stop', {})
    until(lambda: all(s['id'] == DEMO_SID or s['state'] not in live for s in state()['sessions']))
    api('/api/sessions/' + DEMO_SID + '/title', {'title': 'Quiet owner'})
    # The fourth disposable project normally exercises uncovered-file approvals.
    # Quiet scenarios need a normal covered checkout, not that independent guard fixture.
    allow_settings = os.path.join(SERVE_WORK, 'projects', 'demo', 'allow', '.hole', 'settings.json')
    os.makedirs(os.path.dirname(allow_settings), exist_ok=True)
    with open(allow_settings, 'w') as f: json.dump({'files': {'exclude': ['fixture.key']}}, f)
    workers = []
    for i, project in enumerate(('demo/plain', 'demo/http', 'demo/hidden', 'demo/allow')):
        sid = api('/api/sessions', {'project': project, 'title': 'Quiet worker ' + str(i), 'task': ''})['id']
        def ready():
            return next((s for s in state()['sessions'] if s['id'] == sid and s['state'] in ('blocked','ready','working','waiting','attention','error','exited')), None)
        row = until(ready)
        if row['state'] == 'blocked':
            api('/api/sessions/' + sid + '/approve', {})
            row = until(lambda: (lambda r: r if r and r['state'] != 'blocked' else None)(ready()))
        if row['state'] not in ('ready','working','waiting','attention'):
            raise RuntimeError('Quiet worker did not start: ' + str({k: row.get(k) for k in ('state','phase','detail')}))
        workers.append(sid)
    expect('Quiet actual coordinator', isinstance(state().get('quiet'), dict), 'running controller has no coordinator')
    health = api('/api/ping')
    expect('Quiet boot health', health.get('capabilities', {}).get('quiet') and health.get('pid'), 'activation must prove actual coordinator/PID')
    for width in widths:
        for theme in ('dark', 'light'):
            CTX.update(preset='quiet-' + theme, width=width)
            ab('set', 'viewport', str(width), str(HEIGHT.get(width, 900)))
            api('/api/settings', {'section': 'interface', 'values': {'theme': theme}})
            reload(); settle()
            js("localStorage.removeItem('piper.quiet.seen')")
            expect('Quiet owner navigation', palette_run('Quiet owner'), 'owner missing')
            click('button[aria-label="more actions"]')
            expect('Quiet menu', click('[role=menuitem]', 'Request a quiet window…'), 'request entry missing')
            wait_js("!!document.querySelector('.quiet-intro')")
            geometry = js("""(() => {
              const b=[...document.querySelectorAll('.quiet-head button')].find(b=>b.textContent==='How it works');
              const icon=b?.querySelector('.fi'); const text=b&&[...b.childNodes].find(n=>n.nodeType===3&&n.textContent.trim());
              if(!icon||!text)return null;
              const r=document.createRange();r.selectNodeContents(text);const t=r.getBoundingClientRect(),i=icon.getBoundingClientRect();
              return {gap:t.left-i.right,offset:Math.abs((t.top+t.bottom-i.top-i.bottom)/2)};
            })()""")
            expect('Quiet help icon gap/alignment', geometry and geometry['gap'] >= 5 and geometry['offset'] <= 2,
                   'How it works icon touches or is not aligned with text: ' + str(geometry))
            expect('Quiet help is read-only', active() is None, 'opening help acquired a window')
            scan('Quiet first use'); shot('Quiet first use')
            click('.quiet-intro button', 'Got it')
            ab('fill', '#quiet-reason', 'Full build ' + str(width) + ' ' + theme)
            expect('Quiet request has no duration cap', not js("!!document.querySelector('.quiet-duration')") and js("document.querySelector('.quiet-request').textContent.includes('Until you release it')"), 'normal request requires a time limit')
            expect('Quiet request exposes owner immediately', js("document.querySelector('.quiet-owner')?.dataset.quietOwner") == DEMO_SID, 'request form has no owner')
            click('.quiet-owner button')
            expect('Quiet draft does not claim an active hold', not js("document.querySelector('button[aria-label=\"Back to Quiet window\"]')?.textContent.includes('Held')"), 'draft session is falsely labelled held')
            expect('Quiet draft return chip', click('button[aria-label="Back to Quiet window"]'), 'draft owner has no return')
            wait_js("!!document.querySelector('#quiet-reason')")
            ab('focus', '#quiet-reason')
            js("window.__quietInput=document.querySelector('#quiet-reason')")
            js("(async()=>{const {api}=await import('/piper/dist/api.js');const original=api.state;window.__quietFormPolls=0;window.__quietFormRestore=()=>{api.state=original};api.state=async(...args)=>{const r=await original(...args);window.__quietFormPolls++;return r};})()")
            wait_js("window.__quietFormPolls>=2")
            js("window.__quietFormRestore()")
            expect('Quiet polling preserves input and focus', js("window.__quietInput===document.querySelector('#quiet-reason') && document.activeElement===window.__quietInput"), 'poll rebuilt input or stole focus')
            click('.quiet-head button', 'How it works')
            click('.quiet-intro button', 'Got it')
            expect('Quiet help preserves draft', js("document.querySelector('#quiet-reason').value").startswith('Full build '), 'help discarded reason')
            expect('Quiet help has no hidden duration choice', not js("!!document.querySelector('.quiet-duration')"), 'help restored old time limit')
            if width == widths[0] and theme == 'dark':
                js("(async()=>{const {api}=await import('/piper/dist/api.js');const original=api.state;api.state=async()=>{const r=await original('');return {...r,data:r.data?{...r.data,gui_build:'changed-gui-fixture'}:null};};})()")
                wait_js("!!document.querySelector('.quiet-update')")
                expect('Quiet updated client disables new request', js("document.querySelector('.quiet-request button.primary').disabled"), 'version mismatch still creates requests')
                scan('Quiet update notice'); shot('Quiet update notice')
                # Reload navigates: settle() inside click() could run in the unloading document (no documentElement)
                js("window.__e2eOldPage = true")
                expect('Quiet update Reload button', js("(() => { const b = [...document.querySelectorAll('.quiet-update button')].find(e => e.textContent.trim() === 'Reload'); if (!b) return false; b.click(); return true; })()"), 'no Reload button')
                wait_js("!window.__e2eOldPage && document.readyState === 'complete' && !!document.querySelector('#quiet-reason')")
                settle()
                expect('Quiet update preserves draft after real reload', js("document.querySelector('#quiet-reason').value").startswith('Full build '), 'reload lost draft')
                expect('Quiet reload clears version warning', not js("!!document.querySelector('.quiet-update')"), 'fresh client still thinks it is stale')
            click('.quiet-request button', 'Cancel')
            expect('Quiet Cancel has no effect', active() is None, 'Cancel submitted reservation')
            click('button[aria-label="more actions"]'); click('[role=menuitem]', 'Request a quiet window…')
            ab('fill', '#quiet-reason', 'Full build ' + str(width) + ' ' + theme)
            scan('Quiet request'); shot('Quiet request')
            click('.quiet-request button', 'Request quiet window')
            a = until(lambda: active())
            rid = a['id']
            expect('Quiet captures four workers', a['owner'] == DEMO_SID and len(a['participants']) == 4, str(a))
            expect('Quiet GUI request lasts until released', a.get('minutes') is None and a.get('deadline') is None, 'GUI injected a hidden cap')
            wait_js("!!document.querySelector('.quiet-state')")
            owner_context('draining')
            scan('Quiet draining'); shot('Quiet draining')
            # Actual authenticated progress must appear without confirming quiet.
            reported = mailbox(workers[1], 'piper_session', {'quiet': {'action': 'ack', 'id': rid,
                                  'finished': False, 'detail': 'Running 2 test jobs'}})
            expect('Quiet actual progress report', reported.get('ok'), str(reported))
            wait_js("document.querySelector('.quiet-participants')?.textContent.includes('Running 2 test jobs')")
            expect('Quiet progress is not ready', active()['phase'] == 'draining' and
                   next(p for p in active()['participants'] if p['id'] == workers[1])['status'] == 'finishing', 'progress granted quiet')
            # Browser-only clock/state fixture draws stale/no-reply states; server state and ACKs stay real.
            js("""(async()=>{const {api}=await import('/piper/dist/api.js');const original=api.state;
              const now=Date.now()/1000;
              window.__quietProgressRestore=()=>{api.state=original};
              api.state=async(...args)=>{const r=await original(...args);if(!r.data?.quiet?.active)return r;
                const data=structuredClone(r.data),a=data.quiet.active;
                const p=%s.map(id=>a.participants.find(row=>row.id===id));
                Object.assign(p[0],{title:'Storefront checkout migration with a very long session title '.repeat(2),status:'waiting',meta:'Web app',stale:false});
                Object.assign(p[1],{title:'API',at:now-25,detail:'Running 2 test jobs',stale:false});
                Object.assign(p[2],{title:'Search',at:now-180,detail:'Stopping indexer',stale:true});
                Object.assign(p[3],{title:'Docs',at:null,delivered_at:now-120,stale:true});
                return {...r,data};};window.__quietProgressReady=true;})()""" % json.dumps(workers))
            wait_js("document.querySelector('.quiet-participants')?.textContent.includes('No update') && document.querySelector('.quiet-participants')?.textContent.includes('No response')")
            expect('Quiet stale progress is advisory', active()['phase'] == 'draining', 'browser fixture changed controller state')
            scan('Quiet supervised long wait'); shot('Quiet supervised long wait')
            participant = workers[0]
            expect('Quiet participant link', click('[data-quiet-participant="' + participant + '"] button[aria-label^="Open session"]'), 'participant link missing')
            wait_js("!document.querySelector('.quiet-view')?.getClientRects().length")
            expect('Quiet participant identity', js("JSON.parse(localStorage.getItem('piper.last')).active") == participant, 'participant opened wrong session')
            if js("document.body.classList.contains('queue-mini') || document.body.classList.contains('no-queue')"):
                click('#actbar button[aria-label="Overview"]')
            expect('Quiet return after participant', click('.quiet-banner'), 'summary unreachable')
            wait_js("!!document.querySelector('.quiet-participants')?.getClientRects().length")
            if width == widths[0]:
                queue_open = not js("document.body.classList.contains('queue-mini') || document.body.classList.contains('no-queue')")
                if queue_open: whole_queue(False)
                ab('set', 'viewport', '390', '900'); settle()
                geometry = js("""[...document.querySelectorAll('[data-quiet-participant]')].map(r=>{
                  const n=r.querySelector('.quiet-participant-name'),bs=[...r.querySelectorAll('button')].map(b=>b.getBoundingClientRect()),rr=r.getBoundingClientRect(),nr=n.getBoundingClientRect();
                  return {fits:rr.left>=0&&rr.right<=innerWidth+1&&bs.length>0&&bs.every(br=>br.right<=rr.right&&br.left>=rr.left),nameLine:nr.height<25,truncated:n.title.length<60||n.scrollWidth>n.clientWidth,nameRoom:nr.width>=Math.min(n.scrollWidth,80)};})""")
                expect('Quiet narrow long participants', all(all(v.values()) for v in geometry), str(geometry))
                expect('Quiet mobile who-can-work fields stack without clipping', js("""(() => {
                  const f=[...document.querySelector('.quiet-who').children].map(e=>e.getBoundingClientRect());
                  return f.length===3&&f.every((r,i)=>r.left>=0&&r.right<=innerWidth+1&&(!i||r.top>=f[i-1].bottom));
                })()"""), 'compact work/hold fields overlap or do not follow the narrow design')
                scan('Quiet long participant mobile'); shot('Quiet long participant mobile')
                restore_desktop(width, queue_open)
            for section in ('.quiet-details', '.quiet-technical'):
                is_open = "document.querySelector(%s)?.open" % jq(section)
                if not js(is_open):
                    result = ab('click', section + ' > summary')
                    if not result.get('success'):
                        raise RuntimeError(f"Quiet disclosure {section} could not open: {result.get('error')}")
                wait_js(is_open)
            manual = '[data-quiet-manual="' + workers[2] + '"] button'
            if not click(manual):
                raise RuntimeError('Quiet manual fallback for the stale worker was unreachable')
            click('#overlay.open button', 'Cancel')
            def search_worker():
                return next(p for p in active()['participants'] if p['id'] == workers[2])
            expect('Quiet manual Cancel preserves status', search_worker()['status'] != 'waiting', 'opening modal acknowledged')
            click(manual); click('#overlay.open button', 'Confirm waiting')
            until(lambda: search_worker()['status'] == 'waiting')
            expect('Quiet manual source is recorded', any(e['kind']=='waiting' and e['session']==workers[2] and e['source']=='operator' for e in state()['quiet']['events']), 'operator ACK is indistinguishable from agent ACK')
            js("window.__quietProgressRestore()")
            wait_js("!document.querySelector('.quiet-participants')?.textContent.includes('No update') && !document.querySelector('.quiet-participants')?.textContent.includes('No response')")
            if theme == 'dark' and width == widths[0]:
                long_title = ('Storefront checkout migration with a very long session title ' * 2).strip()
                api('/api/sessions/' + DEMO_SID + '/title', {'title': long_title})
                owner_context('renamed', long_title)
                scan('Quiet long owner'); shot('Quiet long owner')
                queue_open = not js("document.body.classList.contains('queue-mini') || document.body.classList.contains('no-queue')")
                if queue_open: expect('Quiet mobile fold queue', whole_queue(False), 'queue fold control missing')
                ab('set', 'viewport', '390', '844')
                settle()
                geometry = js("""(() => {const c=document.querySelector('.quiet-owner'),t=c.querySelector('.quiet-owner-text'),b=c.querySelector('button');
                  const r=c.getBoundingClientRect(),tr=t.getBoundingClientRect(),br=b.getBoundingClientRect();return {
                    fits:r.width>200&&r.height>40&&r.left>=0&&r.right<=innerWidth+1&&br.right<=r.right,
                    below:br.top>=tr.bottom,text:t.textContent.includes('Storefront checkout migration')};})()""")
                expect('Quiet mobile owner context', all(geometry.values()), str(geometry))
                shot('Quiet owner mobile')
                restore_desktop(width, queue_open)
                api('/api/sessions/' + DEMO_SID + '/title', {'title': 'Quiet owner'})
                wait_js("document.querySelector('.quiet-owner-name')?.textContent === 'Quiet owner'")
            expect('Quiet fresh sessions need no manual confirmation', not js("[...document.querySelectorAll('.quiet-details button')].some(b=>b.textContent==='Confirm waiting…')"), 'fresh or confirmed session offers manual confirmation')
            for sid in workers:
                if next(p for p in active()['participants'] if p['id'] == sid)['status'] != 'waiting':
                    reply = mailbox(sid, 'quiet_ack', {'id': rid, 'finished': True, 'detail': 'Own jobs ended; checkpoint saved'})
                    expect('Quiet agent confirms own completion', reply.get('ok'), str(reply))
            until(lambda: active()['phase'] == 'ready')
            wait_js("document.querySelector('.quiet-top')?.textContent.includes('can start work')")
            owner_context('ready')
            if theme == 'dark' and width == widths[-1]:
                # Match the design's ready viewport/state for visual comparison.
                was_open = js("document.querySelector('.quiet-details').open")
                if was_open: click('.quiet-details > summary')
                ab('set', 'viewport', '1440', '900'); settle()
                shot('Quiet ready Claude 1440')
                ab('set', 'viewport', str(width), str(HEIGHT.get(width, 900))); settle()
                if was_open: click('.quiet-details > summary')
            if not js("document.querySelector('.quiet-details').open"): click('.quiet-details > summary')
            expect('Quiet persisted activity is visible', js("document.querySelector('.quiet-activity').textContent.includes('Confirmed waiting')"), 'actual ACK events are missing')
            expect('Quiet confirmed sessions have no manual action', not js("[...document.querySelectorAll('.quiet-details button')].some(b=>b.textContent==='Confirm waiting…')"), 'already waiting session requires confirmation again')
            scan('Quiet ready details'); shot('Quiet ready details')
            js("""(async()=>{const el=document.querySelector('.quiet-view');window.__quietDetails=document.querySelector('.quiet-details');window.__quietFocus=document.querySelector('.quiet-owner button');window.__quietFocus.focus({preventScroll:true});el.scrollTop=100;window.__quietScroll=el.scrollTop;
              const {api}=await import('/piper/dist/api.js');const original=api.state;window.__quietStablePolls=0;window.__quietStableRestore=()=>{api.state=original};api.state=async(...args)=>{const r=await original(...args);window.__quietStablePolls++;return r};})()""")
            mailbox(DEMO_SID, 'quiet_renew', {'id': rid})
            wait_js("window.__quietStablePolls>=2")
            expect('Quiet heartbeat preserves open history focus and scroll', js("window.__quietDetails===document.querySelector('.quiet-details') && window.__quietDetails.open && document.activeElement===window.__quietFocus && Math.abs(document.querySelector('.quiet-view').scrollTop-window.__quietScroll)<2"), 'heartbeat recreated interactive DOM or lost scroll/focus')
            js("window.__quietStableRestore()")
            # Only the operator grants an exception, from the participant row; removing it needs a fresh ACK.
            first = workers[0]
            expect('Quiet exception grant control', click('[data-quiet-focus="grant ' + first + '"]'), 'grant control missing')
            expect('Quiet exception grant confirm', click_start('#overlay.open button', 'Let '), 'grant dialog missing')
            until(lambda: next(p for p in active()['participants'] if p['id'] == first).get('exempt') == 'allowed')
            wait_js("document.querySelector('.quiet-top')?.textContent.includes('Shared')")
            expect('Quiet exception is not quiet', js("document.querySelector('.quiet-view').textContent.includes('Not quiet')"), 'shared window looks quiet')
            expect('Quiet exception event source', any(e['kind'] == 'exempt_granted' and e['session'] == first and e['source'] == 'operator' for e in state()['quiet']['events']), 'grant not recorded as operator')
            scan('Quiet shared exception'); shot('Quiet shared exception')
            expect('Quiet exception remove control', click('[data-quiet-focus="remove ' + first + '"]'), 'remove control missing')
            expect('Quiet exception remove confirm', click('#overlay.open button', 'Remove exception'), 'remove dialog missing')
            until(lambda: next(p for p in active()['participants'] if p['id'] == first).get('exempt') == 'returning')
            wait_js("document.querySelector('.quiet-top')?.textContent.includes('is stopping its work')")
            scan('Quiet exception removed'); shot('Quiet exception removed')
            rev = next(p for p in active()['participants'] if p['id'] == first)['rev']
            stale = mailbox(first, 'quiet_ack', {'id': rid, 'finished': True, 'detail': 'Own jobs ended'})
            expect('Quiet removed exception needs the revision', not stale.get('ok') and next(p for p in active()['participants'] if p['id'] == first)['status'] != 'waiting', str(stale))
            fresh = mailbox(first, 'quiet_ack', {'id': rid, 'finished': True, 'detail': 'Own jobs ended', 'revision': rev})
            expect('Quiet revision ACK restores the hold', fresh.get('ok'), str(fresh))
            until(lambda: next(p for p in active()['participants'] if p['id'] == first)['status'] == 'waiting' and not active().get('shared'))
            wait_js("document.querySelector('.quiet-top')?.textContent.includes('can start work')")

            if width == widths[0] and theme == 'dark':
                js("""(async()=>{const {api}=await import('/piper/dist/api.js');const original=api.state;
                  window.__quietNullRestore=()=>{api.state=original};window.__quietNullPhase='ready';
                  api.state=async()=>{const r=await original('');if(!r.data?.quiet?.active)return r;
                    const data=structuredClone(r.data),q=data.quiet,a=q.active;
                    a.phase=window.__quietNullPhase;a.title=null;a.reason=null;a.minutes=null;a.lease_until=null;
                    for(const p of a.participants){p.title=null;p.detail=null;p.at=null;p.meta=null;}
                    q.events=[{seq:1,window:a.id,at:null,title:null,source:null,detail:null,kind:null}];window.__quietNullObserved=a.phase;return {...r,data};};})()""")
                for phase, expected in [('draining', 'Asking'), ('ready', 'can start work'), ('working', 'reports work is running'), ('recovering', 'can’t confirm')]:
                    js('window.__quietNullPhase=' + json.dumps(phase))
                    wait_js('window.__quietNullObserved===' + json.dumps(phase) + ' && document.querySelector(".quiet-top")?.textContent.includes(' + json.dumps(expected) + ')')
                    expect('Quiet missing values never leak ' + phase, not js("/\\b(null|undefined|NaN|Infinity|Invalid Date)\\b/.test(document.querySelector('.quiet-view').innerText)"), 'missing values leaked into rendered text')
                    scan('Quiet missing values ' + phase); shot('Quiet missing values ' + phase)
                js("window.__quietNullRestore()")
                wait_js("document.querySelector('.quiet-owner-reason')?.textContent.includes('Full build')")
                mailbox(DEMO_SID, 'quiet_renew', {'id': rid})
            click('.quiet-head button', 'How it works')
            expect('Quiet active help preserves reservation', active()['id'] == rid, 'help modified active window')
            click('.quiet-intro button', 'Got it')
            wait_js("document.querySelector('.quiet-top')?.textContent.includes('can start work')")
            for work_index, running in enumerate((True, False, True, False)):
                result = mailbox(DEMO_SID, 'quiet_work', {'id': rid, 'running': running})
                expect('Quiet consecutive owner work', result.get('ok') and active()['phase'] == ('working' if running else 'ready'), str(result))
                if work_index == 0: owner_context('working')
            queued_name = 'quiet-' + str(width) + '-' + theme
            queued_task = 'Import after the quiet window ' + queued_name
            queued_project = 'demo/plain@' + queued_name
            if theme == 'dark':
                expect('Quiet open queued launcher', palette_run('New session…'), 'launcher missing')
                if js("document.querySelector('.wk-project').getAttribute('aria-expanded')") != 'true': click('.wk-project')
                ab('fill', '.wk-search > input', 'demo/plain')
                click('[data-project="demo/plain"]')
                ab('fill', '#new-session-task', queued_task)
                click('.where label', 'New worktree')
                ab('fill', 'input[aria-label="Worktree name"]', queued_name)
                click('.wk-start')
                wait_js("!!document.querySelector('#overlay > .olayer:last-child button.primary') && document.querySelector('#overlay > .olayer:last-child').textContent.includes('Wait until the window ends')")
                expect('Quiet gate creates no worktree', not any(w.get('key') == queued_project for w in api('/api/git/branches?project=demo/plain')['worktrees']), 'worktree created before gate')
                click('#overlay > .olayer:last-child button', 'Cancel')
                expect('Quiet gate cancellation preserves draft', js("document.querySelector('#new-session-task').value") == queued_task and js("document.querySelector('input[aria-label=\"Worktree name\"]').value") == queued_name, 'Cancel discarded task or worktree name')
                click('.wk-start')
                scan('Quiet queued worktree gate'); shot('Quiet queued worktree gate')
                click('#overlay > .olayer:last-child button', 'Wait until the window ends')
                until(lambda: any(q['task'] == queued_task for q in state()['quiet']['starts']))
                expect('Quiet queued intent has no worktree', not any(w.get('key') == queued_project for w in api('/api/git/branches?project=demo/plain')['worktrees']), 'worktree created while held')
                wait_js("!document.querySelector('#overlay.open')")
                expect('Quiet queued launcher closes', not overlay_open(), 'queued start left launcher open')
                wait_js("!!document.querySelector('.quiet-state')")
            denied = mailbox(workers[0], 'list_projects', {})
            expect('Quiet participant gate', not denied.get('ok') and 'Quiet window' in denied.get('error',''), str(denied))
            # Native-like authenticated control queues the next owner; previous ACKs must not be reused.
            queued = mailbox(workers[0], 'quiet_request', {'reason': 'Import after build', 'minutes': 10, 'user_requested': True})
            expect('Quiet FIFO queued', queued.get('ok') and len(state()['quiet']['queue']) == 1, str(queued))
            wait_js("!!document.querySelector('.quiet-queue-summary button')")
            click('.quiet-queue-summary button', 'View request')
            wait_js("!!document.querySelector('.quiet-queued-state')")
            expect('Quiet own queue context', js("document.querySelector('.quiet-state').textContent.includes('you’re next') && document.querySelectorAll('.quiet-owner').length===2 && ![...document.querySelectorAll('.quiet-top button')].some(b=>b.textContent==='Release window')"), 'queued session sees wrong owner controls')
            expect('Quiet queued summary names own state', js("document.querySelector('.quiet-banner')?.textContent.includes('Queued · you’re next')"), 'summary shows holder readiness instead of own queued state')
            click('.quiet-banner')
            wait_js("!!document.querySelector('.quiet-queued-state')")
            scan('Quiet my queued request'); shot('Quiet my queued request')
            click('.quiet-owner button')
            expect('Quiet queued owner returns', click('button[aria-label="Back to Quiet window"]'), 'owner return missing')
            wait_js("document.querySelector('.quiet-top')?.textContent.includes('can start work')")
            click('.quiet-top button', 'Release window')
            click('#overlay.open button', 'Cancel')
            expect('Quiet release cancellation', active()['id'] == rid, 'opening release resumed competitors')
            click('.quiet-top button', 'Release window'); click('#overlay.open button', 'Confirm and release')
            until(lambda: active() and active()['id'] != rid)
            expect('Quiet FIFO next owner', active()['owner'] == workers[0] and active()['phase'] == 'draining' and all(p['status'] == 'finishing' for p in active()['participants']), str(active()))
            wait_js("document.querySelector('.quiet-top')?.textContent.includes('Cancel request')")
            click('.quiet-top button', 'Cancel request')
            until(lambda: active() is None)
            wait_js("document.querySelector('.quiet-top')?.textContent.includes('Window released')")
            scan('Quiet released'); shot('Quiet released')
            expect('Quiet participants observe resume', mailbox(workers[0], 'quiet_wait', {'id': rid, 'seconds': 0}).get('ok'), 'wait failed')
            if theme == 'dark':
                started = until(lambda: next((s for s in state()['sessions'] if s['project'] == queued_project and s['state'] in ('ready','working','waiting','attention')), None), 30)
                matching = [s for s in state()['sessions'] if s['project'] == queued_project]
                expect('Quiet worktree starts exactly once with preserved task', len(matching) == 1 and started['task'] == queued_task, 'queued session duplicated or task lost')
                api('/api/sessions/' + started['id'] + '/stop', {})
                until(lambda: next(s for s in state()['sessions'] if s['id'] == started['id'])['state'] not in live)
            # Feature off removes the actual entry, not merely a label in a mock DOM.
            set_quiet_feature(False)
            expect('Quiet return to owner', palette_run('Quiet owner'), 'owner missing')
            click('button[aria-label="more actions"]')
            expect('Quiet disabled entry hidden', not js("[...document.querySelectorAll('[role=menuitem]')].some(b=>b.textContent.includes('Request a quiet window'))"), 'disabled feature still offers request')
            close_overlay(); set_quiet_feature(True)
    # A GUI served beside an older controller must not offer a request that will fail with HTTP 500.
    js("(async()=>{const {api}=await import('/piper/dist/api.js');const original=api.state;window.__quietUnsupportedObserved=false;api.state=async()=>{const r=await original('');if(r.data)window.__quietUnsupportedObserved=true;return {...r,data:r.data?{...r.data,quiet:null}:null}};})()")
    wait_js('window.__quietUnsupportedObserved===true')
    expect('Quiet unsupported controller owner', palette_run('Quiet owner'), 'owner missing')
    until(lambda: js("!document.querySelector('.quiet-banner')"))
    click('button[aria-label="more actions"]')
    until(lambda: js("[...document.querySelectorAll('[role=menuitem]')].some(b=>b.textContent.includes('Request a quiet window') && b.getAttribute('aria-disabled')==='true' && b.title.includes('Restart Piper'))"))
    expect('Quiet unsupported controller request disabled', js("[...document.querySelectorAll('[role=menuitem]')].some(b=>b.textContent.includes('Request a quiet window') && b.getAttribute('aria-disabled')==='true')"), 'missing coordinator offered a broken request')
    close_overlay(); reload(); settle()
    # Simulate an owner failure only in this disposable controller. Holds remain until checked release.
    expect('Quiet recovery owner', palette_run('Quiet owner'), 'owner missing')
    click('button[aria-label="more actions"]'); click('[role=menuitem]', 'Request a quiet window…')
    ab('fill', '#quiet-reason', 'Work interrupted by owner failure')
    click('.quiet-request button', 'Request quiet window')
    until(lambda: active())
    for sid in workers:
        reply = mailbox(sid, 'quiet_ack', {'id': active()['id'], 'finished': True, 'detail': 'All own work ended'})
        expect('Quiet recovery setup confirmation', reply.get('ok'), str(reply))
    until(lambda: active()['phase'] == 'ready')
    api('/api/sessions/' + DEMO_SID + '/stop', {})
    until(lambda: active()['phase'] == 'recovering')
    wait_js("document.querySelector('.quiet-top')?.textContent.includes('Release after checking…')")
    expect('Quiet recovery cannot renew', not js("[...document.querySelectorAll('.quiet-details button')].some(b=>b.textContent==='Still needed')"), 'recovering grant offers renewal')
    click('.quiet-head button', 'How it works'); click('.quiet-intro button', 'Got it')
    expect('Quiet recovery help preserves hold', active()['phase'] == 'recovering', 'help released holds')
    owner_context('recovering ended owner')
    expect('Quiet ended owner remains inspectable', js("document.querySelector('.quiet-owner-tag').textContent") == 'Ended', 'ended owner has no inspection context')
    scan('Quiet recovery'); shot('Quiet recovery')
    click('.quiet-top button', 'Release after checking…'); click('#overlay.open button', 'Cancel')
    expect('Quiet recovery cancellation retains hold', active()['phase'] == 'recovering', 'Cancel released holds')
    click('.quiet-top button', 'Release after checking…'); click('#overlay.open button', 'Confirm and release')
    until(lambda: active() is None)
    # An ended participant before readiness is a different recovery state: no Work step/grant.
    before = api('/api/quiet', {'action': 'request', 'session': workers[0], 'reason': 'Before-grant recovery'})
    until(lambda: active() and active()['phase'] == 'draining')
    api('/api/sessions/' + workers[1] + '/stop', {})
    until(lambda: active()['phase'] == 'recovering')
    wait_js("document.querySelector('.quiet-top')?.textContent.includes('before your window started')")
    expect('Quiet before-ready recovery stays at Wait', js("!document.querySelector('.quiet-progress') && document.querySelector('.quiet-stale').textContent.includes('No work was allowed')"), 'Work falsely shown before any grant')
    expect('Quiet before-ready recovery cancel', click('.quiet-top button', 'Cancel request'), 'pre-grant cancel missing')
    until(lambda: active() is None)
    scan('Quiet before grant cancelled'); shot('Quiet before grant cancelled')
    for sid in workers: api('/api/sessions/' + sid + '/stop', {})


def session_cards(widths):
    """Real mailbox -> card -> browser decision -> persisted session grant (never live piperd)."""
    if not SERVE_WORK:  # --url may point at a harness whose filesystem is unavailable
        return
    load_preset("all")

    def until(pred, seconds=12):
        end = time.time() + seconds
        while time.time() < end:
            hit = pred()
            if hit:
                return hit
            time.sleep(0.1)
        raise RuntimeError("session approval scenario timed out")

    def request(sid, cls):
        rid = os.urandom(16).hex()
        s = next(x for x in api("/api/state")["sessions"] if x["id"] == sid)
        cfg = "claude" if s.get("claude_mode", "session") == "session" else "piper"
        mb = os.path.join(SERVE_WORK, "ph", "sessions", sid, cfg, "piper-mailbox")
        dest = os.path.join(mb, "out", rid + ".json")
        with open(dest + ".tmp", "w") as f:
            json.dump({"id": rid, "tool": "http_run", "args": {"file": "http-client/ping.http", "env": cls}}, f)
        os.rename(dest + ".tmp", dest)
        return os.path.join(mb, "in", rid + ".json")

    def show_card(card):
        """F17 (9.63): #pending shows one card (a red one, else the oldest - serve.py's Global agent card waits
        all along); its bar "N more waiting" (.pmore) shows the next one in its place"""
        shown = "(() => { const t = document.querySelector('#pending .pending .phead strong'); return !!t && t.textContent === %s; })()" % jq(card["title"])
        return until(lambda: js(shown) or (click("#pending .pmore") and False))

    for width in widths:
        CTX.update(preset="all", width=width)
        ab("set", "viewport", str(width), str(HEIGHT.get(width, 1080)))
        sid = api("/api/sessions", {"project": "demo/http", "title": "Session approvals %s" % width})["id"]
        try:
            state = until(lambda: next((x for x in api("/api/state")["sessions"] if x["id"] == sid and x["state"] in ("blocked", "ready", "waiting")), None))
            if state["state"] == "blocked":
                api("/api/sessions/%s/approve" % sid, {})
            until(lambda: any(x["id"] == sid and x["state"] in ("ready", "waiting") for x in api("/api/state")["sessions"]))
            whole_queue(True)
            for cls in ("prod", "test"):
                label = "Allow for this session on " + cls.upper()
                if cls == "prod":
                    # Regress the long notification-help toast that covered grants at 1024 px.
                    js("(() => { let box=document.getElementById('toasts'); if(!box){box=document.createElement('div');box.id='toasts';document.body.append(box);} const t=document.createElement('div');t.className='toast notification-help';t.dataset.approvalFixture='1';const text=document.createElement('span');text.textContent=\"Desktop notifications are blocked for Piper - allow them in the browser's site settings (and macOS System Settings → Notifications)\";t.append(text);box.append(t); })()")
                response = request(sid, cls)
                card = until(lambda: next((x for x in api("/api/state")["pending"] if x["session"] == sid), None))
                # F17: the floating card's session grant is in Allow's ▾ menu (.pcaret -> .cmenu)
                grant = ".cmenu button[data-menu-id=%s]" % jq(label)
                show_card(card)
                until(lambda: click("#pending .pcaret") and js("!!document.querySelector(%s)" % jq(grant)))
                screen = "session approval " + cls
                expect(screen, card.get("session_always") == label, "card has no environment-specific session grant")
                expect(screen, js("document.querySelector(%s).classList.contains('danger')" % jq(grant)) == (cls == "prod"), "production session grant must be red")
                ab("press", "Escape")   # the ▾ menu: scanned without it
                settle(0.2)
                scan(screen)
                shot(screen)
                if cls == "prod":
                    expect(screen, js("[...document.querySelectorAll(\".notification-help[data-approval-fixture]\")].every(t => !t.getBoundingClientRect().width)"), "notification setup help covers the approval")
                # Queue and floating cards send the same session-only decision.
                if cls == "prod":
                    hit = click("#queue .qi[data-key='a:p:%s'] button" % card["id"], label)
                else:
                    hit = show_card(card) and click("#pending .pcaret") and click(grant)
                expect(screen, hit, "session grant button did not react")
                until(lambda: os.path.exists(response))
                with open(response) as f:
                    expect(screen, json.load(f).get("ok"), "approved HTTP request did not run")
                until(lambda: not any(x["id"] == card["id"] for x in api("/api/state")["pending"]))
                js("document.querySelectorAll(\"[data-approval-fixture]\").forEach(t => t.remove())")
                reload()
                settle()
                response = request(sid, cls)
                until(lambda: os.path.exists(response))
                with open(response) as f:
                    expect(screen + " remembered", json.load(f).get("ok"), "next request did not reuse the session grant after reload")
                expect(screen + " remembered", not any(x["session"] == sid for x in api("/api/state")["pending"]), "remembered action opened another card")
        finally:
            api("/api/sessions/%s/stop" % sid, {})
            until(lambda: any(x["id"] == sid and x["state"] in ("exited", "error") for x in api("/api/state")["sessions"]))


def allow_in_project() -> None:
    """Real blocked preflight: cancelling has no effect, confirming persists for this project."""
    sid = api("/api/sessions", {"project": "demo/allow"})["id"]
    def state():
        return next(s for s in api("/api/state")["sessions"] if s["id"] == sid)
    end = time.time() + 20
    while time.time() < end and state()["state"] != "blocked":
        time.sleep(.2)
    expect("allow blocked", state()["state"] == "blocked", "fixture must block")
    js("localStorage.setItem('piper.last', JSON.stringify({view:'term', active:%s}))" % jq(sid))
    reload()
    settle(2)
    expect("allow dialog", click_start("button", "Allow in this project ("), "Allow button missing")
    scan("Allow in this project confirmation")
    shot("Allow in this project confirmation")
    print("ALLOW-SCREENSHOT " + OUT, flush=True)
    expect("allow cancel", click("#overlay.open .modal button", "Cancel"), "Cancel missing")
    expect("allow cancel", state()["state"] == "blocked", "Cancel changed session state")
    click_start("button", "Allow in this project (")
    expect("allow confirm", click("#overlay.open .modal button", "Allow"), "Allow confirmation missing")
    end = time.time() + 20
    while time.time() < end and state()["state"] in ("blocked", "preflight", "preparing", "spawning", "trust", "starting", "attesting"):
        time.sleep(.2)
    current = state()
    expect("allow started", current["state"] in ("ready", "waiting", "working", "attention"),
           str({k: current.get(k) for k in ("state", "detail", "blocks")}))
    api("/api/sessions/%s/stop" % sid, {})
    end = time.time() + 20
    while time.time() < end and state()["state"] not in ("exited", "error"):
        time.sleep(.2)
    later = api("/api/sessions", {"project": "demo/allow"})["id"]
    end = time.time() + 20
    while time.time() < end:
        ss = next(s for s in api("/api/state")["sessions"] if s["id"] == later)
        if ss["state"] not in ("preflight", "preparing", "spawning", "trust", "starting", "attesting"):
            break
        time.sleep(.2)
    expect("allow later session", ss["state"] in ("ready", "waiting", "working", "attention"),
           str({k: ss.get(k) for k in ("state", "detail", "blocks")}))
    api("/api/sessions/%s/stop" % later, {})


def http_install_resume():
    """An unfinished installation pauses while hidden and resumes in the same Files/HTTP pane."""
    api("/api/features", {"modules": {"http": True, "grid": True}})
    settle(2)
    js("""(async () => {
        const {httpApi} = await import('/piper/dist/httpview.js');
        const original = httpApi.envs;
        window.__installing = true;
        window.__installReads = 0;
        httpApi.envs = async (...args) => {
            const r = await original(...args);
            window.__installReads++;
            if (r.data && window.__installing) r.data = {...r.data, ijhttp: null, installing: true};
            return r;
        };
        window.__restoreInstall = () => { httpApi.envs = original; };
    })()""")
    try:
        for mode in ("Files tab", "Files pane", "HTTP pane"):
            js("window.__installing = true")
            if mode == "HTTP pane":
                palette_run("HTTP pane beside the session (this project's .http requests)")
            else:
                click("nav.tabs button", "Files")
                js("(() => { const d = document.querySelector('.tree [data-nav=\"api\"]'); if (d && d.dataset.open !== '1') d.click(); })()")
                settle()
                click(".tree [data-nav=\"api/demo.http\"]")
            ab("wait", "--fn", "[...document.querySelectorAll('.httpbar')].some(b => b.offsetParent && b.textContent.includes('Installing'))")
            js("window.__retainedHttpBar = [...document.querySelectorAll('.httpbar')].find(b => b.offsetParent && b.textContent.includes('Installing'))")
            if mode == "HTTP pane":
                palette_run("HTTP pane: close")
            else:
                click("nav.tabs button", "Terminal")
            settle(4)
            before = js("window.__installReads")
            settle(3.3)
            expect(mode + " hidden install", js("window.__installReads") == before, "hidden HTTP view kept polling")
            js("window.__installing = false")
            if mode == "Files tab":
                click("nav.tabs button", "Files")
            else:
                palette_run("Files pane beside the session" if mode == "Files pane"
                            else "HTTP pane beside the session (this project's .http requests)")
            ab("wait", "--fn", "window.__installReads > %s && window.__retainedHttpBar.offsetParent && !window.__retainedHttpBar.textContent.includes('Installing')" % before)
            expect(mode + " resumed install", js("window.__retainedHttpBar.isConnected && !!window.__retainedHttpBar.offsetParent"), "return replaced or hid the retained HTTP view")
            scan(mode + " installation resumed")
            shot(mode + " installation resumed")
            if mode != "Files tab":
                palette_run(mode + ": close")
            else:
                click("nav.tabs button", "Terminal")
    finally:
        js("window.__restoreInstall()")


def disabled_controls():
    """Exercise the real L5 worker lifecycle and optional polls through the running test piperd."""
    CTX.update(preset="disabled-controls", width=1920)
    ab("set", "viewport", "1920", "1080")
    sec = next(s for s in api("/api/settings")["sections"] if s["id"] == "security")
    minimal = sec["fields"][0]["presets"]["hole"]
    def save(value):
        api("/api/settings", {"section": "security", "values": {"security": value}, "confirm": ["security"]})
    def watched():
        return next(s for s in api("/api/state")["sessions"] if s["id"] == DEMO_SID).get("watch") or []
    def await_watch(on):
        end = time.time() + 15
        while time.time() < end:
            if bool(watched()) == on:
                return True
            time.sleep(0.25)
        return False
    save(minimal)
    api("/api/fs/create", {"project": "grp/demo", "path": "audit-disabled-key.pem", "kind": "file", "text": "synthetic test fixture"})
    palette_run(DEMO_TITLE)
    if js("document.body.classList.contains('no-inspector')"):
        click("[aria-label='context panel']")
    save(dict(minimal, l5_watch=True))
    expect("L5 enabled finds fixture", await_watch(True), "enabled watcher did not find the uncovered fixture")
    settle(2)
    expect("L5 enabled inspector", js("document.querySelector('#inspector')?.textContent.includes('New sensitive files (L5)')"), "enabled finding missing in inspector")
    save(minimal)
    expect("L5 disabled clears findings", await_watch(False), "disabled watcher kept findings")
    settle(2)
    expect("L5 disabled inspector", js("!document.querySelector('#inspector')?.textContent.includes('New sensitive files (L5)')"), "disabled L5 still shows warning")
    expect("attestation off inspector", js("!document.querySelector('#inspector')?.textContent.includes('Isolation check')"), "old verification still displayed")
    shot("Minimal without active isolation warnings")
    save(dict(minimal, l5_watch=True))
    expect("L5 re-enabled", await_watch(True), "watcher did not restart")
    save(minimal)
    http_install_resume()
    api("/api/features", {"modules": {"gitlab": False, "github": False, "stack": False, "timesheet": False}})
    settle(2)
    js("""(() => {
        const original = window.fetch;
        window.__disabledRequests = [];
        window.fetch = (...args) => {
            window.__disabledRequests.push(String(args[0]));
            return original(...args);
        };
        window.__restoreDisabledFetch = () => { window.fetch = original; };
    })()""")
    palette_run(DEMO_TITLE)
    settle(4)
    requests = js("window.__disabledRequests") or []
    expect("optional polls off", not any('/api/git/ci' in p or '/api/timesheet/' in p for p in requests), "disabled CI/Timesheet requests: %s" % requests)
    expect("Stack off state", api("/api/state").get("stack_up") is False, "disabled Stack still reports a live stack provider")
    shot("Features off without optional polls")
    js("window.__restoreDisabledFetch()")


def project_options(widths) -> None:
    """Actual dialog + piperd: drafts, Cancel, one-time choices, server persistence and worktrees."""
    load_preset("all")

    def until(pred, seconds=15):
        end = time.time() + seconds
        while time.time() < end:
            if pred():
                return True
            time.sleep(.15)
        return False

    def stop(sid):
        api("/api/sessions/%s/stop" % sid, {})
        until(lambda: next(s for s in api("/api/state")["sessions"] if s["id"] == sid)["state"] in ("exited", "error", "blocked"))

    def seed(project, opts, agent="claude"):
        r = api("/api/sessions", {"project": project, "opts": opts, "agent": agent, "remember_for_project": True})
        expect("project seed", not r.get("defaults_warning"), str(r))
        stop(r["id"])

    def choose(project):
        if js("document.querySelector('.wk-project')?.getAttribute('aria-expanded')") != "true":
            click(".wk-project")
        ab("fill", "#overlay.open .wk-search > input[type=search]", project)
        click('[data-project=%s]' % jq(project))
        settle()
        if not js("document.querySelector('.startopts').open"):
            click(".startopts > summary")

    def open_for(project):
        expect("project dialog ready", until(lambda: js("document.querySelectorAll('#actbar button').length > 0")), "GUI did not finish loading")
        # A real notification-denied toast after reload covered Cancel at 1024 px in the full gate.
        js("(() => { let box=document.getElementById('toasts'); if(!box){box=document.createElement('div');box.id='toasts';document.body.append(box);} if(box.querySelector('[data-project-options-fixture]'))return; const t=document.createElement('div');t.className='toast notification-help';t.dataset.projectOptionsFixture='1';const text=document.createElement('span');text.textContent=\"Desktop notifications are blocked for Piper - allow them in the browser's site settings (and macOS System Settings → Notifications)\";t.append(text);box.append(t); })()")
        expect("project dialog", palette_run("New session…"), "New session command missing")
        choose(project)
        expect("project dialog no rebuild button",
               js("[...document.querySelectorAll('.startopts button')].every(b => !/rebuild image|image rebuilds|rebuilding now/i.test(b.textContent))"),
               "the removed image rebuild button is still present")
        expect("project dialog controls", js("[...document.querySelectorAll('#toasts .notification-help')].every(t => !t.getBoundingClientRect().width)"), "notification setup help covers the dialog")

    def choice(label):
        return js("(() => { const l = [...document.querySelectorAll('.workdlg label')].find(l => l.textContent.trim().startsWith(%s)); "
                  "const e = l?.querySelector('input'); return e ? {checked:e.checked,disabled:e.disabled} : null; })()" % jq(label))

    def set_choice(label, checked):
        js("(() => { const l = [...document.querySelectorAll('.workdlg label')].find(l => l.textContent.trim().startsWith(%s)); "
           "const e = l?.querySelector('input'); if (!e || e.disabled) throw new Error('missing enabled choice'); "
           "if (e.checked !== %s) e.click(); })()" % (jq(label), jq(checked)))
        settle()

    def cancel():
        expect("project cancel", click("#overlay.open button", "Cancel"), "Cancel missing")

    def launch():
        before = {s["id"] for s in api("/api/state")["sessions"]}
        expect("project launch", click_start("#overlay.open button.primary", "Start"), "Start missing")
        expect("project launch", until(lambda: not overlay_open()), "dialog stayed open")
        fresh = [s for s in api("/api/state")["sessions"] if s["id"] not in before]
        expect("project launch", len(fresh) == 1, "start must create exactly one session")
        if fresh:
            stop(fresh[0]["id"])
            return fresh[0]
        raise RuntimeError("no created session")

    for width in widths:
        CTX.update(preset="project-options", width=width)
        ab("set", "viewport", str(width), str(HEIGHT.get(width, 1080)))
        seed("demo/http", {"docker": True})
        seed("demo/plain", {})
        reload()
        settle(1)
        # A legacy browser-wide choice must not seed any project anymore.
        js("localStorage.setItem('piper.startopts', JSON.stringify({agent:'codex',opts:['idea']}))")
        open_for("demo/http")
        expect("project A", choice("Docker") == {"checked": True, "disabled": False}, "A did not load its saved Docker")
        set_choice("Unfiltered network", True)
        choose("demo/plain")
        expect("project B", choice("Docker")["checked"] is False and choice("IntelliJ")["checked"] is False, "A or browser-wide defaults leaked to B")
        choose("demo/http")
        expect("project draft", choice("Unfiltered network")["checked"], "A → B → A lost the draft")
        scan("Project options draft")
        shot("Project options draft")
        cancel()
        open_for("demo/http")
        expect("project cancel", not choice("Unfiltered network")["checked"], "Cancel persisted a draft")
        set_choice("Docker", False)
        set_choice("Remember", False)
        once = launch()
        expect("project once", once.get("opts") == {}, "one-time session did not use its own choices")
        open_for("demo/http")
        expect("project once", choice("Docker")["checked"], "one-time session changed project defaults")
        set_choice("Docker", False)
        launch()
        reload()
        settle(1)
        open_for("demo/http")
        expect("project empty", not choice("Docker")["checked"] and choice("Remember")["checked"], "empty preferences or Remember did not survive reload")
        scan("Project options saved empty")
        shot("Project options saved empty")
        cancel()

    # A new browser context has no piper.startopts or draft, but loads the same server profile.
    other = SESSION + "-project-options"
    seed("demo/http", {"docker": True})
    try:
        expect("project second browser", ab("open", BASE + "/#token=" + TOKEN, session=other).get("success"), "second browser did not open")
        ab("wait", "--fn", "document.querySelectorAll('#actbar button').length > 0", session=other)
        ab("eval", "(%s)('k')" % KEY, session=other)
        ab("wait", "--fn", "[...document.querySelectorAll('#overlay.open .pitem .plabel')].some(e => e.textContent === 'New session…')", session=other)
        ab("eval", "[...document.querySelectorAll('#overlay.open .pitem')].find(e => e.querySelector('.plabel')?.textContent === 'New session…').click()", session=other)
        ab("fill", "#overlay.open .wk-search > input[type=search]", "demo/http", session=other)
        ab("click", '[data-project="demo/http"]', session=other)
        result = ab("eval", "(() => { const l = [...document.querySelectorAll('.workdlg label')].find(e => e.textContent.trim().startsWith('Docker')); return l?.querySelector('input').checked; })()", session=other)
        expect("project second browser", (result.get("data") or {}).get("result") is True, str(result))
    finally:
        ab("close", session=other)

    seed("demo/http", {}, "codex")
    api("/api/features", {"modules": {"codex": False}})
    reload()
    settle(1)
    open_for("demo/http")
    expect("project unavailable agent", "Codex is switched off" in js("document.querySelector('.startopts').textContent"), "missing unavailable-agent explanation")
    fallback = launch()
    expect("project unavailable agent", fallback["agent"] == "claude", "disabled Codex was used for the session")
    expect("project unavailable agent", api("/api/state")["project_session_defaults"]["demo/http"]["agent"] == "codex", "temporary Claude overwrote the saved Codex")
    api("/api/features", {"modules": {"codex": True}})

    # A linked worktree shares the base preferences and has no independent saved record.
    seed("grp/demo", {"idea": True})
    wt = api("/api/git/worktree", {"project": "grp/demo", "action": "add", "name": "start-options", "branch": "feat/start-options", "new": True})
    seed(wt["key"], {"docker": True})
    st = api("/api/state")
    expect("project worktree", st["project_session_defaults"]["grp/demo"]["opts"] == ["docker"], "worktree did not update its base")
    expect("project worktree", wt["key"] not in st["project_session_defaults"], "worktree got its own defaults")
    reload()
    settle(1)
    open_for("grp/demo")
    expect("project worktree", choice("Docker")["checked"] and not choice("IntelliJ")["checked"], "base dialog did not load worktree's choices")
    cancel()
    # Global enforcement is displayed as effective, but it is not saved as an explicit choice.
    api("/api/settings", {"section": "sandbox", "values": {"unrestricted_network": True}, "confirm": ["unrestricted_network"]})
    reload()
    settle(1)
    open_for("demo/http")
    expect("project enforced", choice("Unfiltered network") == {"checked": True, "disabled": True}, "global enforcement is hidden or editable")
    scan("Project options globally enabled")
    shot("Project options globally enabled")
    cancel()
    api("/api/settings", {"section": "sandbox", "values": {"unrestricted_network": False}})
    js("document.querySelectorAll('[data-project-options-fixture]').forEach(t => t.remove())")


def grid_geometry():
    return js("""(async()=>{
      const {layoutFor}=await import('/piper/dist/gridlayout.js');
      const b=document.querySelector('#main .body'),p=b.querySelector('.hostpane');
      const box=e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height,right:r.right,bottom:r.bottom}};
      return {body:box(b),rowsFit:layoutFor('rows',3,b.clientWidth,b.clientHeight),host:p?box(p):null,
        header:p?box(p.querySelector('.tlabel')):null,
        tools:p?[...p.querySelectorAll('.pane-tools button')].filter(e=>e.getBoundingClientRect().width).map(box):[],
        pending:document.querySelector('#pending')?box(document.querySelector('#pending')):null};})()""")


def own_synthetic_spawn(pending):
    """serve.py's own waiting request (seed_agent), identified by everything it says - never another card."""
    return [p for p in pending if p.get('kind')=='spawn_session' and p.get('title')=='Global agent'
            and 'project demo/plain ("Review CSV export MR")' in p.get('summary','')
            and 'Review the CSV export merge request.' in p.get('summary','')]


def walk_without_synthetic_spawn():
    """The walks of the whole gate start after automatic_session_titles restarted the fixture daemon, which ends
    serve.py's waiting request. The --walk-only and --grid-only shards have no such scenario before them: the card stayed, lifted the
    capacity toast over Choose panes and covered the terminal at 1024 px (17 findings on an unchanged tree).
    Start the shard from the gate's state: answer that one request, and only on this run's own fixture."""
    if not (SERVE_PROC and SERVE_WORK and not A.url and SERVE_PROC.poll() is None):
        return
    pending = api('/api/state')['pending']
    own = own_synthetic_spawn(pending)
    if not own:
        return
    if not expect('walk shard own approval guard', len(own)==1 and len(pending)==1, 'only serve.py synthetic Global agent spawn may be answered before the walks'):
        return
    api('/api/pending/' + own[0]['id'], {'approve': False})
    end = time.time() + 20
    while time.time() < end and any(p['id']==own[0]['id'] for p in api('/api/state')['pending']):
        time.sleep(.2)
    expect('walk shard starts without the synthetic approval', not api('/api/state')['pending'], 'backend retained the answered fixture request')


def deny_synthetic_spawn():
    """Resolve only serve.py's own, specifically identified request through the real Deny button."""
    if not expect('own live fixture server guard', bool(SERVE_PROC and SERVE_WORK and not A.url and SERVE_PROC.poll() is None),
                  'Deny requires this run\'s own live serve.py, never an attached --url'):
        return False
    pending = api('/api/state')['pending']
    own = own_synthetic_spawn(pending)
    if not expect('own synthetic approval guard', len(own)==1 and len(pending)==1, 'expected exactly serve.py synthetic Global agent spawn; no other request may be denied'):
        return False
    pid = own[0]['id']
    if not expect('own synthetic approval shown', js("document.querySelector('#pending')?.dataset.ids.split(' ')[0].replace(/!$/,'')===%s" % jq(pid)), 'Deny would target a different card'):
        return False
    js("""(()=>{const b=[...document.querySelectorAll('#pending .pbtns button')].find(b=>b.firstChild.textContent.trim()==='Deny');
      if(b)b.dataset.fixtureSpawnDeny='1';})()""")
    expect('synthetic spawn actual Deny', ab('click','[data-fixture-spawn-deny]').get('success'), 'synthetic Deny pointer failed')
    expect('synthetic spawn resolved', ab('wait','--fn',"!document.querySelector('#pending')").get('success'), 'own pending did not disappear after Deny')
    expect('synthetic spawn API resolved', not any(p['id']==pid for p in api('/api/state')['pending']), 'backend retained denied own request')
    settle()
    return True


def release_synthetic_approval_for_rows():
    before = grid_geometry()
    if before['rowsFit']=='rows':
        return
    expect('Rows constrained by inline approval', before['pending'] is not None and before['body']['height']<440,
           'Rows unavailable for an unexplained reason: '+json.dumps(before))
    beside_menu()
    row = js("""(()=>{const b=[...document.querySelectorAll('.besidemenu [role=menuitemradio]')].find(b=>b.querySelector('.llabel')?.textContent==='Rows');
      return b?{disabled:b.disabled}:null;})()""")
    beside_close()
    # The menu omits its Layout section when fewer than two shapes fit (layoutChoices).
    expect('Rows disabled until enough height', row is None or row['disabled'], 'Rows was enabled despite less than3*140px plus2*10px gaps')
    print('GUI_ROWS_BEFORE_DENY '+json.dumps(dict(CTX,geometry=before,row=row)),flush=True)
    shot('Rows-unavailable-with-own-approval')
    if deny_synthetic_spawn():
        after = grid_geometry()
        print('GUI_ROWS_AFTER_DENY '+json.dumps(dict(CTX,geometry=after)),flush=True)
        expect('Rows height released', after['pending'] is None and after['body']['height']>before['body']['height'] and after['rowsFit']=='rows',
               'Deny did not release enough workspace for the original Rows assertion: '+json.dumps(after))


def approval_toasts_pending():
    """Real capacity refusal creates the toast; all test notifications keep the normal lifetime."""
    for width,height,native,drawer in ((1024,768,False,False),(1920,1080,False,False),(390,844,False,False),
                                       (320,568,False,False),(1024,768,False,True),(390,844,False,True),(320,568,True,False)):
        CTX.update(preset='approval-toast',width=width)
        if js("document.body.classList.contains('drawer-open')"):
            ab('click','#drawer button[aria-label="close"]')
        if not js("document.body.classList.contains('no-inspector')"):
            click('[aria-label="context panel"]')
        ab('set','viewport',str(width),str(height))
        js("document.querySelector('#winbar').classList.toggle('native',%s)" % json.dumps(native))
        layout_single()
        expect('capacity toast ended fixture',palette_run('demo/plain'),'ended fixture missing')
        # Three genuine key actions, three genuine app refusal toasts; no DOM-made messages or clock overrides.
        js("(()=>{const fire=%s;fire('g');fire('g');fire('g')})()" % KEY)
        expect('capacity refusal explanation visible',js("[...document.querySelectorAll('#toasts .toast')].some(e=>e.textContent.includes('Remove a pane before adding this session.'))"),'actual capacity refusal did not explain how to continue')
        palette_run(DEMO_TITLE)
        if drawer:
            ab('click','#actbar button[aria-label="Agent"]')
        settle(.1)
        metrics = js("""(async()=>{
          const p=document.querySelector('#pending'),m=document.querySelector('#main'),t=document.querySelector('#toasts');
          const box=e=>{const r=e.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,height:r.height,width:r.width}};
          const controls=[],scroll=p.scrollTop;
          for(const e of [...p.querySelectorAll('.pwhy a,.pbtns button')].filter(e=>e.getBoundingClientRect().width)){
            e.scrollIntoView({block:'nearest',inline:'nearest'});await new Promise(requestAnimationFrame);
            const r=[...e.getClientRects()].find(r=>r.width&&r.height),hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
            controls.push({text:e.textContent,hit:e===hit||e.contains(hit),coveredBy:hit?.tagName+'.'+hit?.className});
          }
          p.scrollTop=scroll;await new Promise(requestAnimationFrame);
          const last=t.lastElementChild?.querySelector('button.tclose'),toastScroll=t.scrollTop;
          let tailHit=true;
          if(t.scrollHeight>t.clientHeight+1&&last){
            last.scrollIntoView({block:'nearest',inline:'nearest'});await new Promise(requestAnimationFrame);
            const r=last.getBoundingClientRect(),hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);tailHit=last===hit||last.contains(hit);
            t.scrollTop=toastScroll;await new Promise(requestAnimationFrame);
          }
          return {pending:box(p),main:box(m),toasts:box(t),count:t.children.length,mainInert:m.inert,controls,
            scrollHeight:t.scrollHeight,clientHeight:t.clientHeight,tailHit};})()""")
        print('GUI_APPROVAL_TOAST '+json.dumps(dict(CTX,native=native,drawer=drawer,metrics=metrics)),flush=True)
        expect('toast remains above inline approval',metrics['count']>0 and metrics['toasts']['bottom']<=metrics['pending']['top']-7.5,
               'toast overlaps approval: '+json.dumps(metrics))
        expect('toast stays in main horizontal bounds',metrics['toasts']['left']>=metrics['main']['left']+11.5 and metrics['toasts']['right']<=metrics['main']['right']-11.5,
               'toast escaped main column: '+json.dumps(metrics))
        expect('overflow toast stack remains reachable',metrics['tailHit'],'scrolling did not reveal the last toast Close: '+json.dumps(metrics))
        if not metrics['mainInert']:
            expect('approval rule Deny Allow reachable',all(c['hit'] for c in metrics['controls']),'toast covered approval control: '+json.dumps(metrics))
        scan('capacity toast with pending native%d drawer%d' % (native,drawer))
        shot('approval-toast-native%d-drawer%d' % (native,drawer))
        # Dismiss only this case's own capacity explanations, through their real Close buttons after all scans.
        js("""(()=>{for(const t of document.querySelectorAll('#toasts .toast'))
          if(t.textContent.includes('Remove a pane before adding this session.'))t.querySelector('button.tclose')?.click();})()""")
        js("document.querySelector('#winbar').classList.remove('native')")
    if js("document.body.classList.contains('drawer-open')"):
        ab('click','#drawer button[aria-label="close"]')
    ab('set','viewport','1024','768')
    CTX.update(preset='approval-toast',width=1024)


def host_compact_grid(approval_toasts=False):
    """Actual UI Add x9, including the reachable short-pane state while approval waits."""
    load_preset('all')
    CTX.update(preset='host-compact',width=1024)
    ab('set','viewport','1024','768')
    palette_run(DEMO_TITLE)
    click('nav.tabs button','Terminal')
    if js("document.body.classList.contains('no-inspector')"):
        click('[aria-label="context panel"]')
    expect('compact Files UI',beside_click('Files'),'Files missing')
    add_pane();expect('compact project DB UI',slot_pick('Database · this project'),'project DB missing')
    initial_rows = grid_geometry()
    print('GUI_COMPACT_ROWS_INITIAL '+json.dumps(initial_rows),flush=True)
    expect('compact Rows keep workspace while approval waits', initial_rows['pending'] is not None and initial_rows['body']['height']>=440 and initial_rows['rowsFit']=='rows',
           'floating approval carved a strip out of the three-row workspace')
    for _ in range(3):
        add_pane();expect('compact independent DB UI',slot_pick('+ Database pane'),'independent DB missing')
    add_pane();expect('compact HTTP UI',slot_pick('HTTP · '),'HTTP missing')
    other = next(s for s in api('/api/state')['sessions'] if s['id']!=DEMO_SID and s.get('kind')=='project' and s['state']=='ready' and s.get('project')=='grp/demo')
    add_pane();expect('compact other agent UI',slot_pick(other['title'],contains=True),'other agent missing')
    add_pane();expect('compact Host UI',slot_pick('+ New host shell',contains=True),'Host missing')
    ab('hover','#main .hostpane .tlabel')
    settle()
    metrics = grid_geometry()
    print('GUI_NINE_WITH_PENDING '+json.dumps(metrics),flush=True)
    expect('nine real panes with pending', metrics['pending'] is not None and js("document.querySelectorAll('#main .body > .term:not(.hidden)').length===9"), 'fixture did not reach actual nine-pane approval state')
    expect('compact header remains in real pane',metrics['header']['bottom']<=metrics['host']['bottom']+1,
           'HOST compact header escaped its real pane: '+json.dumps(metrics))
    for tool in metrics['tools']:
        expect('compact tools remain in real pane',tool['bottom']<=metrics['host']['bottom']+1 and tool['right']<=metrics['host']['right']+1,
               'HOST tool escaped into a splitter or neighbouring cell: '+json.dumps(metrics))
    scan('nine via actual UI with pending');shot('HOST-nine-with-pending')
    if approval_toasts:
        approval_toasts_pending()
        expect('nine restored after toast cases',layout_grid(),'original nine-pane UI did not restore after capacity toast cases')
    waiting = grid_geometry()
    if deny_synthetic_spawn():
        released = grid_geometry()
        print('GUI_NINE_AFTER_DENY '+json.dumps(released),flush=True)
        expect('compact Rows height preserved after Deny',released['pending'] is None and abs(released['body']['height']-waiting['body']['height'])<1 and released['rowsFit']=='rows',
               'resolving a floating approval changed the terminal workspace height')
        scan('nine actual UI after Deny');shot('HOST-nine-after-Deny')
        if approval_toasts:
            layout_single();palette_run('demo/plain');key('g');palette_run(DEMO_TITLE)
            fallback = js("""(()=>{const t=document.querySelector('#toasts'),s=getComputedStyle(t),r=t.getBoundingClientRect();
              return {body:t.parentElement===document.body,inline:document.body.classList.contains('pending-inline'),position:s.position,
                bottom:s.bottom,left:r.left,width:r.width,right:r.right,viewport:innerWidth,count:t.children.length};})()""")
            print('GUI_TOAST_FALLBACK '+json.dumps(fallback),flush=True)
            expect('toast fallback after Deny',fallback['body'] and not fallback['inline'] and fallback['position']=='fixed' and fallback['bottom']=='20px'
                   and fallback['count']>0 and abs((fallback['left']+fallback['right'])/2-fallback['viewport']/2)<1,
                   'toast retained inline approval placement after Deny: '+json.dumps(fallback))
            scan('capacity toast without pending fallback');shot('approval-toast-no-pending-fallback')
    if not approval_toasts:
        click('#main .hostpane .tlabel button','zoom','data-act')
        host_toolbar_boundaries()


def host_toolbar_boundaries():
    """The real zoomed HOST pane at both sides of its responsive breakpoints; no shell input."""
    selector = '#main .hostpane'
    js("const style=document.createElement('style');style.id='e2e-host-boundary';document.head.append(style)")
    try:
        for width in (640, 521, 520, 360, 160):
            js("""(() => {const e=document.querySelector(%s),s=getComputedStyle(e);
              const width=%d+parseFloat(s.borderLeftWidth)+parseFloat(s.borderRightWidth)+parseFloat(s.paddingLeft)+parseFloat(s.paddingRight);
              document.querySelector('#e2e-host-boundary').textContent=%s+'{width:'+width+'px!important}';})()""" % (jq(selector), width, jq(selector)))
            settle(.1)
            metrics = js("""(() => {
              const pane=document.querySelector(%s),h=pane.querySelector('.tlabel'),r=h.getBoundingClientRect();
              const box=e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,right:r.right,bottom:r.bottom,width:r.width,height:r.height,display:getComputedStyle(e).display}};
              const s=getComputedStyle(pane);
              return {width:pane.clientWidth-parseFloat(s.paddingLeft)-parseFloat(s.paddingRight),header:box(h),cwd:box(h.querySelector(':scope > .mono')),
                badge:box(h.querySelector('.ht-pill')),name:box(h.querySelector('.name')),
                owner:h.querySelector('.pane-owner')?box(h.querySelector('.pane-owner')):null,
                tools:[...h.querySelectorAll('.pane-tools button')].filter(e=>e.getBoundingClientRect().width).map(box),
                overflow:h.scrollWidth>h.clientWidth+1};})()""" % jq(selector))
            print('GUI_HOST_BOUNDARY ' + json.dumps(dict(CTX, requested=width, metrics=metrics)), flush=True)
            expect('HOST boundary %d' % width, abs(metrics['width']-width)<=1, 'container width differs from requested boundary')
            expect('HOST boundary %d' % width, not metrics['overflow'], 'HOST toolbar overflows: '+json.dumps(metrics))
            expect('HOST boundary %d' % width, (metrics['cwd']['width'] > 1) == (width > 520), 'cwd visibility does not follow 520px boundary: '+json.dumps(metrics))
            if width == 640:
                expect('HOST cwd remains readable', metrics['cwd']['width']>=96 and metrics['name']['width']>0,
                       'Claude wide toolbar requires at least96px cwd: '+json.dumps(metrics))
            for item in [metrics['badge'], *metrics['tools']]:
                expect('HOST boundary %d' % width, item['width']>0 and item['x']>=metrics['header']['x']-1 and item['right']<=metrics['header']['right']+1,
                       'HOST safety badge/tools escaped header: '+json.dumps(metrics))
            scan('HOST boundary %d' % width)
            shot('HOST-boundary-%d' % width)
    finally:
        js("document.querySelector('#e2e-host-boundary').remove()")


def shell_chrome(widths):
    """Claude F12: shell content owns the drawer below a real persistent update notice."""
    load_preset('all')
    advisor = next((s['id'] for s in api('/api/state')['sessions'] if s.get('kind')=='advisor' and s['state'] not in ('exited','ended')), '')
    expect('drawer advisor fixture', bool(advisor), 'own running Global agent is required for Terminal action')
    for width in dict.fromkeys([*widths, 390, 320]):
        CTX.update(preset='chrome', width=width)
        ab('set', 'viewport', str(width), str(HEIGHT.get(width,844 if width<500 else 1080)))
        for native in (False, True):
            js("document.querySelector('#winbar').classList.toggle('native',%s)" % json.dumps(native))
            close_overlay()
            if not js("document.body.classList.contains('drawer-open')"):
                click('#actbar button[aria-label="Agent"]')
            settle(.2)
            rects = js("""(() => {
              const rect=s=>{const r=document.querySelector(s).getBoundingClientRect();return {top:r.top,bottom:r.bottom,left:r.left,right:r.right,height:r.height}};
              return {banner:rect('#update-banner'),bar:rect('#winbar'),app:rect('#app'),drawer:rect('#drawer'),
                head:rect('#drawer .drawer-head'),input:rect('#drawer .feed-input'),viewport:innerHeight};})()""")
            print('GUI_CHROME_RECTS '+json.dumps(dict(CTX,native=native,rects=rects)),flush=True)
            expect('drawer narrow background inert', js("document.querySelector('#main').inert === matchMedia('(max-width:640px)').matches"), 'covered main remains interactive or wide workspace became inert')
            expect('drawer activity bar stays usable', js("!document.querySelector('#actbar').closest('[inert]') && !document.querySelector('#queue').closest('[inert]')"), 'drawer disabled activity bar or queue strip')
            expect('drawer shell geometry', abs(rects['bar']['height']-(38 if native else 32))<=1
                   and abs(rects['banner']['bottom']-rects['bar']['top'])<=1
                   and abs(rects['bar']['bottom']-rects['app']['top'])<=1
                   and abs(rects['drawer']['top']-rects['app']['top'])<=1
                   and abs(rects['drawer']['bottom']-rects['viewport'])<=1
                   and rects['input']['bottom']<=rects['viewport']+1,
                   'banner/bar/app/drawer have overlap, gap or offscreen composer: '+json.dumps(rects))
            if width < 500:
                expect('wrapped update banner', rects['banner']['height']>38, 'narrow fixture did not exercise a wrapped banner')
            scan('drawer banner native38' if native else 'drawer banner browser32')
            shot('drawer-banner-native38' if native else 'drawer-banner-browser32')
            if width <= 640:
                ab('click','#drawer .feed-input')
                for chord in ('Tab','Shift+Tab'):
                    for _ in range(12):
                        ab('press',chord)
                        expect('drawer Tab avoids hidden workspace', js("!document.querySelector('#main').contains(document.activeElement)"), 'actual '+chord+' entered hidden main beneath drawer')
                if width==390 and not native:
                    expect('drawer overlay opens', palette_run('Keyboard shortcuts'), 'shortcut dialog did not open above drawer')
                    close_overlay()
                    expect('drawer overlay focus restores composer', js("document.body.classList.contains('drawer-open') && document.querySelector('#drawer').contains(document.activeElement)"), 'closing overlay lost focus to body or inert main')
            expect('drawer pointer Close', ab('click','#drawer button[aria-label="close"]').get('success') and not js("document.body.classList.contains('drawer-open')"), 'real pointer Close failed')
            expect('drawer close restores workspace', js("!document.querySelector('#main').inert"), 'Close retained inert workspace')
            expect('drawer activity bar pointer', ab('click','#actbar button[aria-label="Agent"]').get('success'), 'actual Agent activity button was unreachable')
            expect('drawer pointer Terminal', ab('click','#drawer button.ghost').get('success'), 'real pointer Terminal failed')
            settle()
            expect('drawer Terminal selected advisor', js("!document.body.classList.contains('drawer-open') && document.querySelector('#main > header').dataset.sid===%s" % jq(advisor)), 'Terminal did not select own running advisor')
            expect('drawer Terminal restores workspace', js("!document.querySelector('#main').inert"), 'Terminal retained inert workspace')
            if width <= 640:
                for close_key in ('Escape','command0'):
                    ab('click','#actbar button[aria-label="Agent"]')
                    if close_key=='Escape':
                        ab('press','Escape')
                    else:
                        key('0')
                    expect('drawer '+close_key+' restores workspace', js("!document.body.classList.contains('drawer-open') && !document.querySelector('#main').inert"), 'keyboard close left hidden or inert workspace')
            js("document.querySelector('#winbar').classList.remove('native')")
    ab('set','viewport','1024','844')
    click('#actbar button[aria-label="Agent"]')
    ab('click','nav.tabs button.on')
    expect('wide drawer workspace interactive', js("document.querySelector('#main').contains(document.activeElement) && !document.querySelector('#main').inert"), 'wide workspace could not take real pointer focus beside drawer')
    ab('set','viewport','390','844')
    expect('drawer narrow resize moves hidden focus', js("document.querySelector('#drawer .feed-input')===document.activeElement"), 'resize left focus in covered main')
    ab('set','viewport','1024','844')
    js("document.querySelector('#actbar button[aria-label=Agent]').focus()")
    ab('set','viewport','390','844')
    expect('drawer resize preserves activity focus', js("document.querySelector('#actbar').contains(document.activeElement)"), 'resize stole focus from activity bar')
    for width in (640,641,390,1024):
        ab('set','viewport',str(width),'844')
        expect('drawer resize boundary %d' % width, js("document.querySelector('#main').inert === matchMedia('(max-width:640px)').matches"), 'open drawer did not update inert at responsive boundary')
    ab('click','#drawer button[aria-label="close"]')
    for width in (640,641):
        ab('set','viewport',str(width),'844')
        expect('closed drawer resize %d' % width, js("!document.querySelector('#main').inert"), 'closed drawer disabled main after resize')


def grant_clipboard() -> subprocess.Popen:
    """Only this disposable browser gets clipboard access. Headless Chrome has no permission UI; the grant
    lasts while the returned process holds its CDP connection."""
    cdp = ab("get", "cdp-url")["data"]["cdpUrl"]
    grant = subprocess.Popen(["node", "-e", """
      const ws = new WebSocket(process.argv[1]);
      const timer = setTimeout(() => process.exit(1), 5000);
      ws.onopen = () => ws.send(JSON.stringify({id: 1, method: 'Target.getTargets'}));
      ws.onmessage = e => { const reply = JSON.parse(e.data);
        if (reply.id === 1) {
          const target = reply.result.targetInfos.find(t => t.type === 'page' && t.url.startsWith(process.argv[2]));
          ws.send(JSON.stringify({id: 2, method: 'Browser.grantPermissions', params: {
            origin: process.argv[2], browserContextId: target.browserContextId,
            permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite']}}));
        } else if (reply.id === 2) {
          clearTimeout(timer);
          if (reply.error) { console.error(reply.error); process.exit(1); }
          // Chrome resets these overrides when the granting CDP connection closes.
          console.log('READY');
        }
      };
    """, cdp, BASE], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if grant.stdout.readline().strip() != "READY":
        raise RuntimeError("clipboard permission setup failed: " + grant.communicate(timeout=10)[1])
    return grant


def terminal_clipboard():
    """Real xterm, browser clipboard and keyboard; emulate only the TUI's asynchronous OSC52 reply."""
    close_overlay()
    grant = grant_clipboard()
    js("""(async () => {
      const {TermView} = await import('/piper/dist/term.js');
      const fixture = document.createElement('section'); fixture.id = 'clipboard-fixture';
      fixture.style.cssText = 'position:fixed;inset:40px auto auto 40px;width:720px;height:320px;z-index:99999;background:#13171e;padding:20px;display:flex;flex-direction:column';
      const title = document.createElement('h3'); title.textContent = 'Terminal clipboard regression'; fixture.append(title);
      const notices = [];
      const view = new TermView('clipboard-test', '/demo', {onRefused(message, retry) {
        notices.push(message);
        const button = document.createElement('button'); button.textContent = retry.label;
        button.dataset.clipboardRetry = '';
        button.onclick = retry.run; fixture.append(button);
      }});
      fixture.append(view.el); document.body.append(fixture);
      // Opening xterm directly avoids a fake WebSocket and cannot type into a running session.
      view.term.open(view.host); view.term.resize(65, 8);
      await new Promise(done => view.term.write('Native terminal selection\\r\\nCodex TUI selection via OSC 52', done));
      const inputs = []; view.term.onData(data => inputs.push(data));
      window.__copyProbe = {view, fixture, notices, inputs, respond: true, text: 'Grüße aus Köln Codex', write: navigator.clipboard.write, writeText: navigator.clipboard.writeText};
      view.host.addEventListener('mouseup', () => {
        const probe = window.__copyProbe;
        if (probe.respond) setTimeout(() => view.term.write('\\x1b]52;c;' + btoa(unescape(encodeURIComponent(probe.text))) + '\\x07'), 0);
      });
      return true;
    })()""")
    mod = "Meta" if js("/mac|iphone|ipad|ipod/i.test(navigator.platform)") else "Control"
    chord = mod + "+c"

    def clipboard():
        return js("navigator.clipboard.readText()")

    try:
        ab("clipboard", "write", "unrelated clipboard")
        ab("click", "#clipboard-fixture .xterm-screen")
        settle(0.1)
        expect("clipboard automatic", clipboard() == "Grüße aus Köln Codex", "OSC52 after mouse release did not copy UTF-8 text")
        ab("clipboard", "write", "another app replaced the clipboard")
        ab("press", chord)
        expect("clipboard repeat", clipboard() == "Grüße aus Köln Codex", "copy shortcut did not repeat the TUI selection")
        expect("clipboard no input", js("window.__copyProbe.inputs.length") == 0, "copy shortcut typed into the terminal")
        js("window.__copyProbe.view.term.select(0, 0, 6)")
        ab("press", chord)
        expect("clipboard native", clipboard() == "Native", "xterm selection must take priority over cached TUI text")
        js("""(() => {
          const probe = window.__copyProbe; probe.view.term.clearSelection(); probe.text = 'Retry selected text';
          navigator.clipboard.write = navigator.clipboard.writeText = () => Promise.reject(new DOMException('test denial', 'NotAllowedError'));
        })()""")
        ab("click", "#clipboard-fixture .xterm-screen")
        settle(0.1)
        expect("clipboard refusal", js("window.__copyProbe.notices.length") == 1, "early denial was swallowed")
        js("""(() => {
          const p=window.__copyProbe, original=document.execCommand;
          p.execCommand=original; p.execLog=[];
          document.execCommand=function(...args){
            const field=document.activeElement;
            const before={focused:document.hasFocus(), active:field?.tagName, value:field?.value,
              selection:String(window.getSelection()), native:p.view.term.getSelection(),
              fields:[...document.querySelectorAll('textarea')].map(e=>({value:e.value,start:e.selectionStart,end:e.selectionEnd,active:e===field}))};
            const result=original.apply(this,args);p.execLog.push({args,before,result});return result;
          };
        })()""")
        pointer = ab('click','#clipboard-fixture button[data-clipboard-retry]')
        expect('clipboard retry pointer', pointer.get('success'), 'retry pointer click failed: '+str(pointer.get('error')))
        copied = clipboard()
        diagnostic = js("({copiedSelection:window.__copyProbe.view.term.getSelection(),focused:document.hasFocus(),active:document.activeElement?.tagName,exec:window.__copyProbe.execLog})")
        print('GUI_CLIPBOARD_RETRY ' + json.dumps(dict(diagnostic, copied=copied)), flush=True)
        expect("clipboard retry", copied == "Retry selected text", "Copy retry did not use the selected text: " + json.dumps(dict(diagnostic, copied=copied)))
        js("document.execCommand=window.__copyProbe.execCommand")
        js("window.__copyProbe.respond = false; navigator.clipboard.writeText = window.__copyProbe.writeText; navigator.clipboard.write = window.__copyProbe.write")
        ab("click", "#clipboard-fixture .xterm-screen")
        ab("clipboard", "write", "new selection pending")
        ab("press", chord)
        expect("clipboard invalidation", clipboard() == "new selection pending", "a new mouse interaction restored obsolete text")
        ab("press", "Control+c")
        expect("clipboard interrupt", js("window.__copyProbe.inputs.at(-1)") == "\x03", "Ctrl+C without a selection must remain the interrupt")
        # Codex and a shell leave the mouse to xterm: no OSC 52 answers, the release itself copies
        box = js("(() => { const r = document.querySelector('#clipboard-fixture .xterm-screen').getBoundingClientRect(); return [r.x, r.y, r.width / 65, r.height / 8]; })()")
        def drag(from_x, to_x, to_y):
            ab("mouse", "move", str(int(from_x)), str(int(box[1] + box[3] / 2)))
            ab("mouse", "down")
            ab("mouse", "move", str(int((from_x + to_x) / 2)), str(int(to_y)))
            ab("mouse", "move", str(int(to_x)), str(int(to_y)))
            ab("mouse", "up")
            settle(0.1)
        ab("clipboard", "write", "before the drag")
        drag(box[0] + 1, box[0] + box[2] * 15, box[1] + box[3] / 2)
        expect("clipboard native drag", clipboard() == "Native terminal", "a native selection was not copied on release: " + repr(clipboard()))
        ab("screenshot", os.path.join(OUT, "terminal-clipboard.png"))
        ab("clipboard", "write", "before the outside drag")
        drag(box[0] + box[2] * 15, box[0] + 1, box[1] - 30)   # released on the title above the terminal
        expect("clipboard native outside", clipboard() == "Native terminal",
               "a drag that ends outside the terminal was not copied: " + repr(clipboard()))
        ab("clipboard", "write", "kept by a click")
        ab("click", "#clipboard-fixture .xterm-screen")
        settle(0.1)
        expect("clipboard native click", clipboard() == "kept by a click", "a plain click replaced the clipboard")
    finally:
        js("if(window.__copyProbe?.execCommand)document.execCommand=window.__copyProbe.execCommand")
        js("navigator.clipboard.writeText = window.__copyProbe.writeText; navigator.clipboard.write = window.__copyProbe.write; window.__copyProbe.view.dispose(); window.__copyProbe.fixture.remove(); delete window.__copyProbe")
        grant.terminate()
        grant.communicate(timeout=10)


def terminal_file_drop():
    """A spreadsheet from the file manager onto a live session's terminal: Chrome's own drag with a file on disk,
    piperd's upload, the path at the prompt without Enter."""
    if not SERVE_WORK:
        return
    load_preset("all")
    ab("set", "viewport", "1280", "800")
    click('#queue .qi[data-sid=%s] .qi-title' % jq(DEMO_SID))
    screen = '#main .term[data-sid="%s"] .xterm-screen' % DEMO_SID
    if not expect("drop terminal", ab("wait", "--fn", "!!document.querySelector(%s)" % jq(screen)).get("success"), "no session terminal"):
        return
    settle(0.5)
    source = os.path.join(SERVE_WORK, "Umsätze März.xlsx")
    data = b"PK\x03\x04 synthetic workbook"
    with open(source, "wb") as f:
        f.write(data)
    js("""(() => {
      const p = window.__dropProbe = {sent: [], send: WebSocket.prototype.send};
      WebSocket.prototype.send = function(d) { if (typeof d === 'string') p.sent.push(d); return p.send.call(this, d); };
    })()""")
    x, y = js("(() => { const r = document.querySelector(%s).getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()" % jq(screen))
    cdp = ab("get", "cdp-url")["data"]["cdpUrl"]

    def drag(*types):
        run = subprocess.run(["node", "-e", """
          const [cdp, base, file, x, y, types] = process.argv.slice(1);
          const u = new URL(cdp.replace(/^ws/, 'http'));
          (async () => {
            const page = (await (await fetch(`${u.protocol}//${u.host}/json/list`)).json()).find(p => p.type === 'page' && p.url.startsWith(base));
            const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = no; });
            let id = 0;
            for (const type of types.split(',')) await new Promise((ok, no) => {
              const my = ++id;
              ws.onmessage = m => { const r = JSON.parse(m.data); if (r.id === my) r.error ? no(new Error(r.error.message)) : ok(); };
              ws.send(JSON.stringify({id: my, method: 'Input.dispatchDragEvent', params: {type, x: +x, y: +y,
                data: {items: [], files: [file], dragOperationsMask: 1}}}));
            });
            ws.close();
          })().catch(e => { console.error(e); process.exit(1); });
        """, cdp, BASE, source, str(x), str(y), ",".join(types)], capture_output=True, text=True, timeout=30)
        if run.returncode:
            raise RuntimeError("drag failed: " + run.stderr)
    try:
        drag("dragEnter", "dragOver")
        expect("drop target shown", js("!!document.querySelector('#main .term.droptarget')"), "the terminal does not show that it takes the file")
        ab("screenshot", os.path.join(OUT, "terminal-file-drag.png"))
        drag("drop")
        ab("wait", "--fn", "window.__dropProbe.sent.some(d => d.includes('piper-drop'))")
        settle(0.5)
        sent = "".join(json.loads(d).get("d", "") for d in js("window.__dropProbe.sent") if '"in"' in d)
        found = re.search(r"/piper-drop/([0-9a-f]{8}-Umsätze-März\.xlsx) ", sent)
        expect("drop path typed", found and "\r" not in sent, "the prompt got %r" % sent)
        kept = [os.path.join(d, found.group(1)) for d, _, names in os.walk(os.path.join(SERVE_WORK, "ph", "sessions", DEMO_SID))
                if found and found.group(1) in names]
        expect("drop file stored", len(kept) == 1 and open(kept[0], "rb").read() == data, "stored at %s" % kept)
        expect("drop target cleared", js("!document.querySelector('.term.droptarget')"), "the mark stayed after the drop")
        ab("screenshot", os.path.join(OUT, "terminal-file-drop.png"))
    finally:
        js("WebSocket.prototype.send = window.__dropProbe.send; delete window.__dropProbe")
        # leave the shared session as it was: the path off its prompt, the viewport of the walks
        ab("focus", '#main .term[data-sid="%s"] .xterm-helper-textarea' % DEMO_SID)
        ab("press", "Control+u")
        ab("set", "viewport", "1920", "1080")


def files_clipboard():
    """Files copies a mouse selection on release, like the agent TUIs (policy files_copy_on_select): the Markdown
    preview, the editor and a diff with the real browser clipboard and pointer; keyboard selection and the
    setting off leave the clipboard alone."""
    close_overlay()
    if not (click("nav.tabs button", "Files") and view() == "files"):
        expect("files clipboard: Files tab", False, "the Files tab did not open")
        return
    grant = grant_clipboard()

    def clipboard():
        return js("navigator.clipboard.readText()")

    def drag(selector: str) -> str:
        """press at the start of the first match, release in the middle of the last one"""
        box = js("(() => { const els = [...document.querySelectorAll(%s)].filter(e => e.getClientRects().length && e.textContent.trim());"
                 " if (!els.length) return null; const a = els[0].getBoundingClientRect(), b = els.at(-1).getBoundingClientRect();"
                 " return [a.left + 2, a.top + a.height / 2, b.left + b.width / 2, b.top + b.height / 2]; })()" % jq(selector))
        if not box:
            return ""
        ab("mouse", "move", str(int(box[0])), str(int(box[1])))
        ab("mouse", "down")
        ab("mouse", "move", str(int((box[0] + box[2]) / 2)), str(int((box[1] + box[3]) / 2)))
        ab("mouse", "move", str(int(box[2])), str(int(box[3])))
        ab("mouse", "up")
        settle(0.1)
        return clipboard()

    def set_policy(on: bool, key: str = "files_copy_on_select") -> None:
        api("/api/settings", {"section": "interface", "values": {key: on}})
        expect("files clipboard: %s %s" % (key, on), api("/api/state")["gui_flags"][key] is on,
               "/api/state does not carry the saved setting")
        time.sleep(3.5)   # the GUI picks gui_flags up with its next state poll

    def open_file(path: str) -> bool:
        for _ in range(20):
            if click(".tree [data-nav]", path, attr="data-nav"):
                return True
            time.sleep(0.25)
        return False

    try:
        if not expect("files clipboard: README", open_file("README.md"),
                      "README.md is not in the tree: %s" % js("[...document.querySelectorAll('.tree [data-nav]')].map(e => e.dataset.nav).join(' ')")):
            return
        # the gate runs it on whichever project the session shows: compare against what is selected, not fixed text
        click(".file-md-mode button", "Preview")
        settle()
        ab("clipboard", "write", "unrelated clipboard")
        got = drag(".fbody .fmd :is(h1, h2, h3, p, li, pre)")
        selected = js("String(window.getSelection())") or ""
        expect("files clipboard: preview", bool(selected.strip()) and got == selected,
               "a drag in the Markdown preview did not copy it: %r (selected %r)" % (got, selected))
        click(".file-md-mode button", "Edit")
        settle()
        ab("clipboard", "write", "unrelated clipboard")
        got = drag(".fbody .cm-content .cm-line")
        doc = js("document.querySelector('.fbody .cm-content')?.innerText") or ""
        expect("files clipboard: editor", got not in ("", "unrelated clipboard") and all(l in doc for l in got.split("\n")),
               "a drag in the editor did not copy its selection: %r" % got)
        ab("clipboard", "write", "keyboard stays out")
        ab("press", "Shift+ArrowUp")
        settle(0.1)
        expect("files clipboard: keyboard", clipboard() == "keyboard stays out", "a keyboard selection overwrote the clipboard")
        ab("screenshot", os.path.join(OUT, "files-clipboard.png"))
        # a changed text file opens as its diff against HEAD
        changed = js("[...document.querySelectorAll('.tree .tnode.file')].map(e => e.dataset.nav)"
                     ".find(p => /\\.(txt|md|java|ts|js|json|ya?ml|py|sh|properties|xml|html|css)$/i.test(p)"
                     " && document.querySelector('.tree .tnode.file[data-nav=\"' + CSS.escape(p) + '\"]').className.includes(' gs-'))")
        if changed and open_file(changed):
            settle(0.5)
            ab("clipboard", "write", "unrelated clipboard")
            got = drag(".fbody .cm-line")
            expect("files clipboard: diff", got not in ("", "unrelated clipboard"), "a drag in the diff of %s did not copy it" % changed)
        else:
            print("files clipboard: no changed text file in the tree - the diff drag is not exercised", flush=True)
        open_file("README.md")
        settle()
        # editable file off: the editor keeps the clipboard (a paste target), the preview still copies
        set_policy(False, "files_copy_on_select_editor")
        click(".file-md-mode button", "Edit")
        settle()
        ab("clipboard", "write", "paste me")
        got = drag(".fbody .cm-content .cm-line")
        expect("files clipboard: editable off", got == "paste me", "the editor copied with the editable file off: %r" % got)
        click(".file-md-mode button", "Preview")
        settle()
        got = drag(".fbody .fmd :is(h1, h2, h3, p, li, pre)")
        expect("files clipboard: editable off, preview", got not in ("", "paste me"),
               "the preview stopped copying with only the editable file off: %r" % got)
        set_policy(True, "files_copy_on_select_editor")
        set_policy(False)
        ab("clipboard", "write", "setting off")
        drag(".fbody .cm-content .cm-line, .fbody .fmd p")
        expect("files clipboard: setting off", clipboard() == "setting off", "Copy on select in Files off still copied")
    finally:
        set_policy(True, "files_copy_on_select_editor")
        set_policy(True)
        grant.terminate()
        grant.communicate(timeout=10)


def cli_title(sid: str, title: str) -> bool:
    """9.144: an explicit CLI /rename (custom-title) in the session's own transcript, as Claude writes it."""
    import glob
    paths = glob.glob(os.path.join(SERVE_WORK, "ph", "sessions", sid, "claude", "projects", "*", "*.jsonl"))
    for p in paths:
        with open(p, "a") as f:
            f.write(json.dumps({"type": "custom-title", "sessionId": os.path.basename(p)[:-6], "customTitle": title}) + "\n")
    return bool(paths)


def restart_piperd() -> bool:
    """9.144: serve.py restarts its piperd on SIGUSR1 (sessions keep running in ptyhost); True once it answers."""
    if not SERVE_PROC or not SERVE_WORK:
        return False
    mark = os.path.join(SERVE_WORK, "piperd.restarts")
    before = open(mark).read() if os.path.exists(mark) else ""
    # This helper deliberately takes down its own fixture daemon. Keep earlier errors and
    # classify only exact poll connection failures created inside this restart window: the state / ping poll and
    # the board poll (BOARD_MS), whichever of them happens to fall into the window.
    js("""(() => {
      const array=window.__piperScan.errors, push=array.push;
      const capture=window.__e2eRestartErrors={array,push,events:[]};
      array.push=function(...values){
        const at=Date.now();
        values.forEach((text,i)=>capture.events.push({text,index:this.length+i,at}));
        return push.apply(this,values);
      };
    })()""")
    start_ms = int(time.time() * 1000)
    ready_ms = None
    try:
        os.kill(SERVE_PROC.pid, signal.SIGUSR1)
        end = time.time() + 60
        while time.time() < end:
            if os.path.exists(mark) and open(mark).read() != before:
                try:
                    api("/api/state")
                    ready_ms = int(time.time() * 1000)   # close the window at the first successful ready check
                    return True
                except OSError:
                    pass
            time.sleep(0.5)
        return False
    finally:
        expected = js("""(() => {
          const s=window.__piperScan,c=window.__e2eRestartErrors,expected=[],end=%s;
          c.array.push=c.push;
          if(s.errors===c.array && end!==null){
            const remove=new Set(c.events.filter(e=>e.at>=%d && e.at<=end && /^FETCH-FAILED GET \\/api\\/(state|ping|board(\\?\\S*)?) Failed to fetch$/.test(e.text)).map(e=>e.index));
            s.errors=c.array.filter((text,index)=>{if(remove.has(index)){expected.push(text);return false;}return true;});
          }
          delete window.__e2eRestartErrors;return expected;
        })()""" % (json.dumps(ready_ms), start_ms))
        print('GUI_RESTART_EXPECTED_TRANSPORT ' + json.dumps({'count':len(expected), 'events':expected}), flush=True)


def start_serve():
    global SERVE_WORK
    SERVE_WORK = os.path.join(OUT, "serve")
    p = subprocess.Popen([sys.executable, os.path.join(HERE, "serve.py"), "--port", str(A.port), "--work", SERVE_WORK] + (["--security-tree"] if A.security_tree else []), stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, start_new_session=True)
    log = []
    end = time.time() + 180
    while time.time() < end:
        ln = p.stdout.readline()
        if not ln:
            break
        log.append(ln)
        if ln.startswith("SERVE "):
            return p, ln.split()[1], log
    p.poll() is None and os.kill(p.pid, signal.SIGTERM)
    print("gui.py: serve.py did not come up:\n" + "".join(log[-30:]), file=sys.stderr)
    sys.exit(2)


def recent_alerts(widths):
    for width in widths:
        ab("set", "viewport", str(width), str(HEIGHT.get(width, 1080)))
        js("localStorage.setItem('piper.alerts', JSON.stringify([{text:'expired alert probe',ts:Date.now()-86400001}, ...Array.from({length:30},(_,i)=>({text:'recent alert probe '+i,ts:Date.now(),src:'toast'}))]))")
        reload()
        settle(1)
        expect("alerts open", click('button[aria-label="Recent alerts"]'), "bell missing")
        settle()
        expect("alerts expiry", js("!document.querySelector('#notices').textContent.includes('expired alert probe')"), "expired alert remained")
        before = js("(() => {const r=document.querySelector('#notices').getBoundingClientRect(); return [r.x,r.y,r.width,r.height]})()")
        ab("screenshot", os.path.join(OUT, "alerts-before-%s.png" % width))
        foot_before = js("document.querySelector('#notices .nt-foot').getBoundingClientRect().y")
        expect("alerts clear", click('#notices button', 'Clear all'), "Clear all missing")
        settle()
        after = js("(() => {const r=document.querySelector('#notices').getBoundingClientRect(); return [r.x,r.y,r.width,r.height]})()")
        expect("alerts position", before == after, "Clear all moved panel: %s -> %s" % (before, after))
        expect("alerts footer", foot_before == js("document.querySelector('#notices .nt-foot').getBoundingClientRect().y"), "Clear all moved the footer")
        expect("alerts empty", js("document.querySelector('#notices .nt-empty') !== null && document.querySelector('#notices button').disabled"), "list was not cleared")
        expect("alerts storage", js("JSON.parse(localStorage.getItem('piper.alerts')).length === 0"), "cleared history remains stored")
        ab("screenshot", os.path.join(OUT, "alerts-after-%s.png" % width))
        ab("press", "Escape")
        click('button[aria-label="Recent alerts"]')
        settle()
        expect("alerts reopen", js("document.querySelector('#notices .nt-empty') !== null"), "cleared alerts returned")
        ab("press", "Escape")

    # Two browser tabs share storage but retain independent in-memory NoticeLogs.
    js("localStorage.setItem('piper.alerts', JSON.stringify([{text:'cross-window probe',ts:Date.now(),src:'toast'}]))")
    reload()
    settle()
    url = BASE + '/'
    expect("alerts new tab", ab("tab", "new", "--label", "alerts-peer", url).get("success"), "cannot open second tab")
    settle(1)
    click('button[aria-label="Recent alerts"]')
    settle()
    expect("alerts first tab", ab("tab", "t1").get("success"), "cannot switch to first tab")
    click('button[aria-label="Recent alerts"]')
    settle()
    click('#notices button', 'Clear all')
    settle()
    expect("alerts second tab", ab("tab", "alerts-peer").get("success"), "cannot switch to second tab")
    settle()
    expect("alerts cross-window", js("document.querySelector('#notices .nt-empty') !== null"), "other tab retained cleared rows")
    ab("press", "Escape")
    expect("alerts no resurrection", js("JSON.parse(localStorage.getItem('piper.alerts')).length === 0"), "other tab resurrected cleared history")
    ab("tab", "close", "alerts-peer")
    expect("alerts first tab", ab("tab", "t1").get("success"), "cannot switch to first tab")
    ab("press", "Escape")
    js("localStorage.setItem('piper.alerts', JSON.stringify([{text:'read probe',ts:Date.now(),src:'toast'}]))")
    reload()
    settle()
    click('button[aria-label="Recent alerts"]')
    settle()
    ab("press", "Escape")
    settle()
    expect("alerts dismiss read", js("JSON.parse(localStorage.getItem('piper.alerts')).length === 0"), "read alerts survived closing")

    expect("settings opens", palette_run("Settings"), "Settings did not open")
    expect("features opens", click('button[data-nav="features"]'), "Features did not open")
    settle()
    expect("features toggle", click('[data-module="timesheet"] button[role="switch"]'), "Timesheet toggle missing")
    expect("features save", click('section[data-sid="features"] button.st-save'), "Save missing")
    settle(1)
    expect("features inline confirmation", js("document.querySelector('section[data-sid=features] .st-note')?.textContent?.includes('Saved:')"), "inline saved feedback missing")
    expect("features no alert", js("!JSON.parse(localStorage.getItem('piper.alerts') || '[]').some(n => n.text === 'Features: saved')"), "own save added a persistent alert")
    ab("screenshot", os.path.join(OUT, "features-saved-inline.png"))



def database_search_and_chooser(widths):
    mods = load_preset("all")
    for width in widths:
        CTX.update(preset="all", width=width)
        ab("set", "viewport", str(width), str(HEIGHT.get(width, 1080)))
        expect("database overview", palette_run("Database"), "Database did not open")
        settle()
        search = '.db-connpage input[type=search]'
        expect("database search exists", js("!!document.querySelector(%s)" % jq(search)), "overview search missing")
        total = js("document.querySelectorAll('.db-ctable .db-crow:not(.db-chead)').length")
        expect("database search fixtures", total > 0, "no test connections")
        ab("fill", search, "no-such-connection-xyz")
        expect("database search no results", js("document.querySelector('.db-connpage [role=status]')?.textContent") == "No matching connections.", "missing empty state")
        expect("database search focus", js("document.activeElement === document.querySelector(%s)" % jq(search)), "typing lost focus")
        shot("database-search-empty")
        ab("fill", search, "DEMO")
        expect("database search matching", js("document.querySelectorAll('.db-ctable .db-crow:not(.db-chead)').length") > 0, "case-insensitive project search failed")
        ab("fill", search, "demo MYSQL")
        expect("database search narrows", js("document.querySelectorAll('.db-ctable .db-crow:not(.db-chead)').length") == 1, "combined project and engine search did not narrow results")
        scan("database search")
        shot("database-search")
        ab("click", '[aria-label="Clear database search"]')
        expect("database search clear", js("document.querySelectorAll('.db-ctable .db-crow:not(.db-chead)').length") == total, "clearing did not restore connections")
        expect("database clear focus", js("document.activeElement === document.querySelector(%s)" % jq(search)), "clear did not return focus")
        expect("database compact search", js("document.querySelector('.db-cp-head .db-find').getBoundingClientRect().width <= 420"), "overview search stretches across the table")
        # IDEA metadata only: no connection is saved and no database is contacted.
        js("""(async () => {
          const {dbApi} = await import('/piper/dist/dbview.js');
          window.__ideaConnections = dbApi.connections;
          dbApi.connections = async project => ({data:{project,idea:[
            {name:'Reporting',engine:'postgres',user:'reader',database:'catalog',cls_guess:'test'},
            {name:'Local',engine:'mysql',user:'local',database:'dev',cls_guess:'dev'}
          ],tunnel_targets:[]}});
        })()""")
        try:
            # F10: Scan stacks and Import from IDEA live in one Import ▾ (the caret a mask icon since the pages polish)
            expect("IDEA import opens", click(".db-cp-head button", "Import") and click(".cmenu button[role=menuitem]", "Import from IDEA…"),
                   "import button missing")
            project = '#overlay button[aria-label="Project"]'
            find = '#overlay input[aria-label="Find project"]'
            ab("click", project)
            expect("IDEA project search focus", js("document.activeElement === document.querySelector(%s)" % jq(find)), "search should focus when project picker opens")
            ab("fill", find, "no-such-project-xyz")
            expect("IDEA project no matches", js("document.querySelector('.db-project-options [role=status]')?.textContent") == "No matching projects.", "missing project empty state")
            ab("press", "Enter")
            expect("IDEA no accidental selection", js("document.querySelector('.db-project-trigger').getAttribute('aria-expanded')") == "true", "Enter selected a nonexistent project")
            ab("fill", find, "demo/plain")
            expect("IDEA search matches project key", js("document.querySelectorAll('.db-project-option').length") == 1, "project key search failed")
            expect("IDEA picker contained", js("(() => {const m=document.querySelector('#overlay .modal'); return m.scrollWidth <= m.clientWidth;})()"), "project picker overflows modal")
            scan("IDEA project search")
            shot("idea-project-search")
            ab("press", "Escape")
            expect("IDEA Escape closes picker only", js("!!document.querySelector('.db-idea-import') && document.querySelector('.db-project-popup').classList.contains('hidden')"), "Escape closed the whole import dialog")
            ab("press", "ArrowDown")
            ab("fill", find, "PLAIN")
            ab("press", "ArrowDown")
            ab("press", "Enter")
            ab("wait", "--fn", "document.querySelectorAll('.db-ider').length === 2")
            expect("IDEA no connection search", js("document.querySelectorAll('.db-idea-import input[type=search]').length") == 1, "unexpected connections search field")
            expect("IDEA project selected", js("document.querySelector('.db-project-trigger').textContent.includes('plain')"), "project selection missing")
            expect("IDEA sources contained", js("(() => {const m=document.querySelector('#overlay .modal'),r=m.getBoundingClientRect(); return m.scrollWidth<=m.clientWidth && [...m.querySelectorAll('.db-ider button')].every(b=>b.getBoundingClientRect().right<=r.right-20);})()"), "Use buttons clipped by modal")
            scan("IDEA selected project")
            shot("idea-selected-project")
            ab("click", '#overlay button[aria-label="Use Reporting"]')
            expect("IDEA preset project", js("document.querySelector('#overlay select[name=project]').value") == "demo/plain", "Use lost project key")
            expect("IDEA preset database", js("document.querySelector('#overlay input[name=database]').value") == "catalog", "Use lost database")
            ab("press", "Escape")
        finally:
            js("import('/piper/dist/dbview.js').then(({dbApi})=>{dbApi.connections=window.__ideaConnections;})")
        palette_run(DEMO_TITLE)
        palette_run("Grid: choose panes…")
        initial = js("[...document.querySelectorAll('#overlay input[data-id]')].filter(e=>/^db:[1-3]$/.test(e.dataset.id)).length")
        expect("database unused slots hidden", initial == 0, "uncreated database slots shown")
        add = '#overlay .grid-db-add'
        ab("scrollintoview", add)
        expect("database add row size", js("document.querySelector(%s).getBoundingClientRect().height >= 36" % jq(add)), "add action shrank inside the scrolling list")
        shot("database-add-default")
        ab("hover", add)
        shot("database-add-hover")
        js("document.querySelector(%s).focus()" % jq(add))
        ab("press", "Tab")
        ab("press", "Shift+Tab")
        expect("database add keyboard focus", js("document.activeElement.matches(%s)" % jq(add)), "add action not reachable by keyboard")
        shot("database-add-focus")
        expect("database add draft", ab("press", "Enter").get("success"), "add keyboard action failed")
        expect("database new draft checked", js("document.querySelector('#overlay input[data-id=\"db:1\"]')?.checked"), "new panel not selected")
        shot("database-panel-chooser")
        click("#overlay button", "Cancel")
        palette_run("Grid: choose panes…")
        expect("database cancel", not js("!!document.querySelector('#overlay input[data-id=\"db:1\"]')"), "Cancel created a panel")
        click("#overlay button", "Cancel")


def compact_sessions(widths: list[int]) -> None:
    """Real queue interactions, including an obsolete persisted filter and hidden ended results."""
    for width in widths:
        CTX.update(preset="all", width=width)
        ab("set", "viewport", str(width), str(HEIGHT.get(width, 1080)))
        js("localStorage.setItem('piper.queue.filter', 'ci'); localStorage.setItem('piper.queue.ended', '0')")
        load_preset("all")
        grid(False)
        whole_queue(True)
        expect("sessions no filters", js("!document.querySelector('#queue .q-filters')"), "filter pills remain")
        expect("sessions compact toolbar", js("document.querySelector('#queue .q-title h2')?.textContent === 'Overview' && !!document.querySelector('#queue .q-title .q-cmdk') && !!document.querySelector('#queue .q-title .q-collapse')"), "Overview toolbar is incomplete")
        expect("sessions visible collapse icon", js("(() => { const icon = document.querySelector('#queue .q-collapse svg'); return !!icon && icon.getBoundingClientRect().width >= 16 && getComputedStyle(icon).stroke !== 'none'; })()"), "collapse icon is not drawn")
        expect("sessions no workflow labels", js("![...document.querySelectorAll('#queue .qi-meta')].some(x => x.title.startsWith('next step:'))"), "workflow next-step labels remain")
        expect("sessions persistent search", js("document.querySelector('#queue .q-search')?.getBoundingClientRect().width > 80"), "search is not visible")
        expect("sessions ignore old filter", js("!!document.querySelector('#queue .qi[data-sid=%s]')" % jq(DEMO_SID)), "old CI filter hid sessions")
        # F01 (9.64): a running row's second line is its state + time ("ready 4 min", working: the time alone), never the message
        expect("sessions no preview", js("[...document.querySelectorAll('#queue .running .qi:not(.g-stuck) .qi-sub')].every(x => /^([a-z][a-z ]*)?(now|\\d+ (min|h|d))$/.test(x.textContent.trim()))"), "ordinary session still shows its last message")
        # F01: the project chip is gone from these rows - the title starts with the project's last segment ("demo — …")
        proj = {x["id"]: x["project"] for x in api("/api/state")["sessions"]}
        rows = js("JSON.stringify([...document.querySelectorAll('#queue .running .qi[data-sid]')].map(r => [r.dataset.sid, r.querySelector('.qi-title').textContent.trim()]))") or []
        expect("sessions flat metadata", js("!document.querySelector('#queue .q-group')") and bool(rows) and all(t.startswith(proj.get(sid, "?")) for sid, t in rows),
               "project missing from a running row's title: %r" % rows)
        expect("header no status summary", js("!document.querySelector('#main > header .dh-state') && !!document.querySelector('#main > header .st[aria-label]')"), "header still duplicates metadata or lacks accessible status")
        scan("compact sessions")
        shot("compact-sessions")
        terminal_app = api("/api/state").get("terminal_app")
        attach_label = "Attach in " + terminal_app if terminal_app else "Open in terminal"
        active_sid = js("JSON.parse(localStorage.getItem('piper.last')).active")
        expect("attach absent from header", js("![...document.querySelectorAll('#main > header button')].some(b => b.textContent === %s)" % jq(attach_label)), "attach is still a separate header button")
        js(r"""(() => {
          window.__attachOriginalFetch = window.fetch;
          window.__attachCalls = [];
          window.fetch = (url, opts) => {
            if (new URL(typeof url === 'string' ? url : url.url, location.href).pathname.endsWith('/open-terminal')) {
              window.__attachCalls.push({url: String(url), method: opts?.method});
              return Promise.resolve(new Response(JSON.stringify({ok:true, terminal:'test terminal'}), {status:200, headers:{'Content-Type':'application/json'}}));
            }
            return window.__attachOriginalFetch(url, opts);
          };
        })()""")
        try:
            expect("attach overflow menu", ab("click", '#main > header [aria-label="more actions"]').get("success"), "more actions did not open")
            expect("attach visible in menu", js("[...document.querySelectorAll('[role=menu] [role=menuitem] .grow')].some(b => b.textContent.trim() === %s)" % jq(attach_label)), "attach is missing from overflow menu")
            shot("attach-overflow")
            expect("attach menu invokes action", click('[role=menu] [role=menuitem] .grow', attach_label), "attach item could not be clicked")   # F28 (9.80): an icon column before the label
            calls = js("window.__attachCalls")
            expect("attach correct session request", calls == [{"url": "/api/sessions/%s/open-terminal" % active_sid, "method": "POST"}], "attach invoked the wrong request")
        finally:
            js("window.fetch = window.__attachOriginalFetch; delete window.__attachOriginalFetch")
            ab("press", "Escape")
        expect("sessions search", ab("fill", "#queue .q-search", "grp/demo").get("success"), "search input failed")
        expect("sessions query", js("[...document.querySelectorAll('#queue .qi')].every(r => r.textContent.includes('grp/demo')) && !!document.querySelector('#queue .qi')"), "query did not filter rows")
        expect("sessions search retains focus", js("document.activeElement.classList.contains('q-search') && document.activeElement.value === 'grp/demo'"), "render lost search focus/value")
        ab("press", "Escape")
        expect("sessions Escape clears", js("document.querySelector('#queue .q-search').value === ''"), "Escape did not reset search")
        expect("sessions keyboard search", ab("press", "/").get("success") and js("document.activeElement.classList.contains('q-search')"), "/ did not focus search")
        ended = next((x for x in api("/api/state")["sessions"] if x["state"] == "exited" and not x.get("hidden")), None)
        expect("sessions ended fixture", bool(ended), "no ended session in fixture")
        if ended:
            ab("fill", "#queue .q-search", ended["id"])
            expect("sessions search ended", js("!!document.querySelector('#queue .ended .qi[data-sid=%s]')" % jq(ended["id"])), "search did not reveal a folded ended session")
            scan("sessions ended search")
            shot("sessions-ended-search")
            ab("press", "Escape")
        # 9.136: dead things wait folded - the queue's ended sessions and the palette's Ended group, until a click
        expect("sessions ended folded", js("document.querySelector('#queue .ended .q-fold').getAttribute('aria-expanded') === 'false'"), "Ended was not folded")
        expect("sessions palette ended folded", ab("click", "#queue .q-cmdk").get("success") and js(
            "!!document.querySelector('#overlay.open .pitem.punfold') && ![...document.querySelectorAll('#overlay.open .pitem .plabel')].some(x => x.textContent === %s)"
            % jq(ended["title"] if ended else "")), "the palette listed the ended sessions unfolded")
        if ended:
            js("document.querySelector('#overlay.open .pitem.punfold').click()")
            expect("sessions palette ended unfold", js("[...document.querySelectorAll('#overlay.open .pitem .plabel')].some(x => x.textContent === %s)" % jq(ended["title"])),
                   "the \"N ended\" row did not open the group")
        close_overlay()
        ab("click", "#queue .ended .q-fold")
        expect("sessions expand ended", js("document.querySelector('#queue .ended .q-fold').getAttribute('aria-expanded') === 'true'"), "Ended did not expand")
        expect("sessions resume picker", js("!!document.querySelector('#queue [aria-label=\"Find ended conversations\"]')"), "resume picker disappeared")
        ab("click", "#queue .ended .q-fold")
        expect("sessions new button", ab("click", "#queue .q-new").get("success"), "new-session button failed")
        expect("sessions new dialog", overlay_open(), "new-session dialog did not open")
        close_overlay()
        expect("sessions commands", ab("click", "#queue .q-cmdk").get("success") and overlay_open(), "commands did not open")
        close_overlay()
        expect("sessions toolbar collapse", ab("click", "#queue .q-collapse").get("success") and js("document.body.classList.contains('queue-mini')"), "toolbar did not fold the list")
        ab("click", '#actbar button[aria-label="Overview"]')
        expect("sessions toolbar reopen", js("!document.body.classList.contains('queue-mini')"), "list did not reopen")
        ab("fill", "#queue .q-search", DEMO_TITLE)
        ab("press", "Enter")
        expect("sessions keyboard opens", js("JSON.parse(localStorage.getItem('piper.last')).active") == DEMO_SID, "Enter opened the wrong session")
        ab("fill", "#queue .q-search", "")
        row = '#queue .qi[data-sid="%s"]' % DEMO_SID
        ab("scrollintoview", row)
        js("document.querySelector(%s).dispatchEvent(new MouseEvent('contextmenu', {bubbles:true, cancelable:true, clientX:150, clientY:200}))" % jq(row))
        expect("sessions context menu", js("!!document.querySelector('[role=menu]')"), "session context menu failed")
        ab("press", "Escape")
        icon = '#actbar button[aria-label="Overview"]'
        ab("click", icon)
        expect("sessions fold", js("document.body.classList.contains('queue-mini')"), "Overview did not fold the list")
        ab("click", icon)
        expect("sessions reopen", js("!document.body.classList.contains('queue-mini')"), "Overview did not reopen the list")
        # Render edge cases through the normal polling path, without mutating the test daemon.
        js(r"""(() => {
          const real = window.fetch.bind(window);
          window.__sidebarConfirm = false;
          window.fetch = async (input, init) => {
            if (String(input).includes('/api/board')) {   // F01: a row's title is "project — sentence" - no sentence, so the titles show
              const headers = new Headers(init?.headers); headers.delete('If-None-Match');
              const response = await real(input, {...init, headers}), data = await response.json();
              for (const c of data.cards || []) { c.last = ''; c.asked = ''; }
              return new Response(JSON.stringify(data), {status: response.status, headers: response.headers});
            }
            if (!String(input).includes('/api/state')) return real(input, init);
            const headers = new Headers(init?.headers); headers.delete('If-None-Match');
            const response = await real(input, {...init, headers}), data = await response.json();
            const demo = data.sessions.find(x => x.id === %s);
            const waiting = data.sessions.find(x => x.project === 'demo/hidden');
            demo.title = 'Split the ordering api into a frontend / backend part';
            demo.since = Date.now() / 1000 - 18000;
            demo.issue = {iid: 4821, type: 'issue', title: demo.title, gl: 'demo', web_url: '#'};
            waiting.title = 'Configurator: validate the personal questionnaire'; waiting.state = 'waiting';
            const action = (session, level, body) => ({key: 'fixture:' + session.id, kind: 'action', level, source: level === 'confirm' ? 'confirm' : 'session',
              title: session.title, body, since: Date.now() / 1000 - 21600, actions: [],
              subject: {type: 'session', key: session.id, session: session.id, label: session.title}});
            data.queue.actions = data.queue.actions.filter(a => ![demo.id, waiting.id].includes(a.subject.session || a.subject.key));
            data.queue.actions.push(action(waiting, 'waiting', 'Last message must not be visible'));
            if (window.__sidebarConfirm) {
              const confirmation = action(demo, 'confirm', 'edit_file src/App.java\n- old text\n+ new text');
              confirmation.title = 'Allow edit_file: src/App.java';
              confirmation.actions = [false, true].map(ok => ({op:'decide', label: ok ? 'Allow' : 'Deny', args: {id: 'fixture-only', ok}}));
              data.queue.actions.push(confirmation);
            }
            return new Response(JSON.stringify(data), {status: response.status, headers: response.headers});
          };
        })()""" % jq(DEMO_SID))
        expect("sessions wrapped title", ab("wait", "--fn", "[...document.querySelectorAll('#queue .qi-title')].some(x => x.textContent.includes('Split the ordering'))").get("success"), "fixture title did not render")
        # F01: a waiting row's second line is its state + time, never the last message
        expect("sessions no waiting preview", js("[...document.querySelectorAll('#queue .needs .qi:not(.confirm) .qi-sub')].every(x => /^(turn done|question|asks) /.test(x.textContent))"), "waiting row still shows a preview")
        expect("sessions title two lines", js("(() => { const t = [...document.querySelectorAll('#queue .qi-title')].find(x => x.textContent.includes('Split the ordering')); return t.clientHeight <= 2 * parseFloat(getComputedStyle(t).lineHeight) + 1; })()"), "title exceeded two lines")
        ab("mouse", "move", "600", "400")
        ab("click", "#main > header .title")
        scan("sessions long titles")
        shot("sessions-long-titles")
        js("window.__sidebarConfirm = true")
        # F01: the row is "project — the card's fact" + "asks … · Allow / Deny ⌘J"; the whole body (the diff) is only the
        # floating card's (⌘J) - which this queue-only fixture (no /api/state pending) does not get, so it is not looked for
        expect("sessions confirmation body", ab("wait", "--fn", "(() => { const r = document.querySelector('#queue .qi.confirm'); return !!r && r.querySelector('.qi-title').textContent.includes('edit_file src/App.java') && /^asks /.test(r.querySelector('.qi-sub')?.textContent ?? '') && !r.textContent.includes('+ new text'); })()").get("success"), "confirmation row lost its fact / status or repeats the body")
        expect("sessions confirmation buttons", js("document.querySelectorAll('#queue .qi.confirm .qi-ops button').length === 2"), "decision buttons were lost")
        scan("sessions confirmation")
        shot("sessions-confirmation")


def inspector_last_turn(widths: list[int]) -> None:
    """Last turn was removed; the context panel keeps the other session tools."""
    load_preset("all")
    palette_run(DEMO_TITLE)
    for width in widths:
        CTX.update(preset="all", width=width)
        ab("set", "viewport", str(width), str(HEIGHT.get(width, 1080)))
        if js("document.body.classList.contains('no-inspector')"):
            click("[aria-label='context panel']")
        settle(2)
        expect("Last turn removed", js("!document.querySelector('#inspector .sec[data-k=turn]')"), "Last turn still rendered")
        shot("context-without-last-turn")


def runtime_pen_fidelity():
    """Claude SFh35 L1/L2/L3: filled segments and the Direct explanation's actual layout."""
    expect('Pen runtime selected segment', js("""(() => {
        const selected=document.querySelector('.wk-runtime button.on'), agent=document.querySelector('.wk-agent button.on');
        if(!selected || !agent) return false;
        const style=getComputedStyle(selected), expected=getComputedStyle(agent);
        return parseFloat(style.borderTopWidth)===0 && style.backgroundColor===expected.backgroundColor
          && style.backgroundColor!=='rgba(0, 0, 0, 0)';
    })()"""), 'selected runtime must use the same filled segment as the Pen Agent control, without an outline')
    expect('Pen Direct explanation icon', js("!!document.querySelector('.so-native:not(.hidden) .fi-shield-off')"),
           'Claude L2/L3 requires the shield-off icon with the native-permissions explanation')
    if CTX['width'] > 600:
        expect('Pen Direct explanation inline', js("""(() => {
            const control=document.querySelector('.wk-runtime').getBoundingClientRect(), note=document.querySelector('.so-native').getBoundingClientRect();
            return note.left>=control.right && Math.abs((control.top+control.bottom)/2-(note.top+note.bottom)/2)<=1;
        })()"""), 'Claude L2 places the Direct explanation beside the runtime selector, vertically centered')


def pen_fidelity(widths):
    load_preset('all')
    palette_run('New session…')
    click('[data-project="grp/demo"]')
    ab('fill', '#new-session-task', 'Fix the rounding in OrderService.place() and add a regression test.')
    js("document.activeElement.blur()")
    ab('wait', '--fn', "document.fonts.status==='loaded'")
    metrics = {}
    for width in widths:
        CTX.update(preset='pen',width=width)
        ab('set','viewport',str(width),'900','2')
        click('.wk-runtime button','Direct')
        js("document.activeElement.blur()")
        runtime_pen_fidelity()
        expect('Pen Start session stays on one line', js("(() => { const r=document.createRange();r.selectNode(document.querySelector('.wk-start').firstChild);return r.getClientRects().length===1; })()"), 'Start session wraps beside its shortcut')
        metrics[str(width)] = js("""(() => { const root=document.querySelector('.modal').getBoundingClientRect();
          return Object.fromEntries(['.modal','.wk-tabs','.wk-form','.wk-project-row','.wk-project','.wk-agent','.wk-task','.wk-tasklabel','.where','.startopts','.so-line','.so-native','.wk-foot','.wk-start'].map(sel=>{
            const el=document.querySelector(sel),b=el.getBoundingClientRect(),s=getComputedStyle(el);
            return [sel,{x:b.x-root.x,y:b.y-root.y,w:b.width,h:b.height,font:s.fontFamily,size:s.fontSize,line:s.lineHeight,gap:s.gap,padding:s.padding,margin:s.margin}]; })); })()""")
        m=metrics[str(width)]
        expect('Native Piper font in launcher',js("getComputedStyle(document.querySelector('.wk-project')).fontFamily===getComputedStyle(document.body).fontFamily"),'the launcher introduces a different font from the application')
        expect('Pen form order',m['.wk-task']['y']>m['.wk-project-row']['y'] and m['.where']['y']>m['.wk-task']['y'] and m['.startopts']['y']>m['.where']['y'],'Project / Task / Where / Sandbox order differs from Pen')
        expect('Pen footer after scroll body',m['.wk-foot']['y']>=m['.wk-form']['y']+m['.wk-form']['h']-.1,'footer overlaps the form')
        if width<=600:
            expect('Pen narrow stacked agent',m['.wk-agent']['y']>m['.wk-project']['y']+m['.wk-project']['h'],'Agent must sit below Project on a narrow screen')
        else:
            expect('Pen desktop inline agent',abs(m['.wk-agent']['y']-m['.wk-project']['y'])<1,'Agent must sit beside Project')
        scan('Claude-L3' if width<=600 else 'Claude-L2');shot('Claude-L3' if width<=600 else 'Claude-L2')
        if width>600:
            click('.wk-runtime button','Hole')
            js("document.activeElement.blur()")
            scan('Claude-L1');shot('Claude-L1')
    with open(os.path.join(OUT,'pen-metrics.json'),'w') as f: json.dump(metrics,f,indent=2)
    close_overlay()


@contextlib.contextmanager
def clipboard_access():
    cdp = ab("get", "cdp-url")["data"]["cdpUrl"]
    grant = subprocess.Popen(["node", "-e", """
      const ws = new WebSocket(process.argv[1]);
      const timer = setTimeout(() => process.exit(1), 5000);
      ws.onopen = () => ws.send(JSON.stringify({id: 1, method: 'Target.getTargets'}));
      ws.onmessage = e => { const reply = JSON.parse(e.data);
        if (reply.id === 1) {
          const target = reply.result.targetInfos.find(t => t.type === 'page' && t.url.startsWith(process.argv[2]));
          ws.send(JSON.stringify({id: 2, method: 'Browser.grantPermissions', params: {
            origin: process.argv[2], browserContextId: target.browserContextId,
            permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite']}}));
        } else if (reply.id === 2) {
          clearTimeout(timer);
          if (reply.error) { console.error(reply.error); process.exit(1); }
          // Chrome resets these overrides when the granting CDP connection closes.
          console.log('READY');
        }
      };
    """, cdp, BASE], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if grant.stdout.readline().strip() != "READY":
        raise RuntimeError("clipboard permission setup failed: " + grant.communicate(timeout=10)[1])
    try:
        yield
    finally:
        grant.terminate()
        grant.communicate(timeout=10)


def native_paste():
    """Chromium on macOS needs the editing command; synthetic Meta+V has no native menu action."""
    subprocess.run(["node", "-e", """
      const ws = new WebSocket(process.argv[1]); let session;
      const timer = setTimeout(() => process.exit(1), 5000);
      ws.onopen = () => ws.send(JSON.stringify({id:1,method:'Target.getTargets'}));
      ws.onmessage = e => { const r = JSON.parse(e.data);
        if (r.error) { console.error(r.error); process.exit(1); }
        if (r.id === 1) {
          const target = r.result.targetInfos.find(t => t.type === 'page' && t.url.startsWith(process.argv[2]));
          ws.send(JSON.stringify({id:2,method:'Target.attachToTarget',params:{targetId:target.targetId,flatten:true}}));
        } else if (r.id === 2) {
          session = r.result.sessionId;
          ws.send(JSON.stringify({id:3,sessionId:session,method:'Input.dispatchKeyEvent',params:{type:'keyDown',key:'v',code:'KeyV',windowsVirtualKeyCode:86,modifiers:4,commands:['paste']}}));
        } else if (r.id === 3) {
          ws.send(JSON.stringify({id:4,sessionId:session,method:'Input.dispatchKeyEvent',params:{type:'keyUp',key:'v',code:'KeyV',windowsVirtualKeyCode:86,modifiers:4}}));
        } else if (r.id === 4) {clearTimeout(timer);ws.close();}
      };
    """, ab("get", "cdp-url")["data"]["cdpUrl"], BASE], check=True, timeout=10)


def session_images(widths):
    """Headless native clipboard paste plus multi-image and failure cases against the real launcher/API."""
    load_preset("all")
    palette_run("New session…")
    if js("document.querySelector('#new-session-project').getAttribute('aria-expanded')") != "true":
        click("#new-session-project")
    ab("fill", "#new-session-project-search", "grp/demo")
    if not expect("image project chosen", click('[data-project="grp/demo"]'), "initial project was not selected"):
        return
    expect("images can start", js("!document.querySelector('.wk-start').disabled"), "confirmed project cannot start")
    CTX.update(preset="all", width=1920)
    ab("set", "viewport", "1920", "900")
    ab("fill", "#new-session-task", "Explain these screenshots")
    js("""(async () => {
      const canvas = document.createElement('canvas'); canvas.width = canvas.height = 64;
      const ctx = canvas.getContext('2d'); ctx.fillStyle = '#24303f'; ctx.fillRect(0, 0, 64, 64);
      ctx.fillStyle = '#fff'; for (let i=0; i<3; i++) ctx.fillRect(10, 18+i*10, 30+i*4, 4);
      const png = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
      window.__imagePng = png;
      document.querySelector('#new-session-task').addEventListener('paste', event => {
        window.__imagePasteProbe = [...event.clipboardData.items].map(item=>({type:item.type,kind:item.kind}));
      }, true);
      await navigator.clipboard.write([new ClipboardItem({'image/png': png})]);
      window.__pasteImages = files => {
        const data = new DataTransfer(); files.forEach(file => data.items.add(file));
        const event = new ClipboardEvent('paste', {clipboardData:data, bubbles:true, cancelable:true});
        document.querySelector('#new-session-task').dispatchEvent(event); return event.defaultPrevented;
      };
    })()""")
    ab("focus", "#new-session-task")
    native_paste()
    if not expect("native image paste", ab("wait", "--fn", "document.querySelectorAll('.wk-image img').length === 1 && document.querySelector('.wk-image img').naturalWidth === 64").get("success"), "clipboard image did not attach"):
        print('clipboard diagnostics: ' + json.dumps(js("({platform:navigator.platform,event:window.__imagePasteProbe,images:document.querySelectorAll('.wk-image').length,focus:document.activeElement.id})")), flush=True)
        return
    expect("image keeps task", js("document.querySelector('#new-session-task').value === 'Explain these screenshots'"), "image paste overwrote task")
    js("window.__pasteImages([new File([window.__imagePng], 'second.png', {type:'image/png'})])")
    ab("wait", "--fn", "document.querySelectorAll('.wk-image img').length === 2")
    # Delay the browser's real Blob read to exercise the spinner and project drafts during a pending read.
    js("""(() => {
      const original = Blob.prototype.arrayBuffer;
      Blob.prototype.arrayBuffer = async function() { await new Promise(resolve => window.__finishImageRead = resolve); return original.call(this); };
      window.__restoreImageRead = () => Blob.prototype.arrayBuffer = original;
      window.__pasteImages([new File([window.__imagePng, new Uint8Array(Math.floor(9.1*1024*1024))], 'pending.png', {type:'image/png'})]);
    })()""")
    expect("image read pending", js("!!document.querySelector('.wk-image .spinner') && document.querySelector('.wk-start').disabled"), "pending read can start or has no spinner")
    js("window.__pasteImages([new File([new Uint8Array(11*1024*1024)], 'too-large.png', {type:'image/png'})])")
    shot("new-session-images-reading-rejected")
    click("#new-session-project")
    ab("fill", "#new-session-project-search", "demo/http")
    click('[data-project="demo/http"]')
    expect("image draft isolated", js("!document.querySelector('.wk-image')"), "images leaked to another project's draft")
    js("window.__restoreImageRead(); window.__finishImageRead()")
    click("#new-session-project")
    ab("fill", "#new-session-project-search", "grp/demo")
    click('[data-project="grp/demo"]')
    expect("image draft restored", ab("wait", "--fn", "document.querySelectorAll('.wk-image img').length === 3 && !document.querySelector('.wk-start').disabled").get("success"), "project switch lost pending attachment")
    expect("multi image paste", js("window.__pasteImages([new File([window.__imagePng], 'third.png', {type:'image/png'}), new File([window.__imagePng], 'fourth.png', {type:'image/png'})])"), "image-only event was not handled")
    ab("wait", "--fn", "document.querySelectorAll('.wk-image img').length === 5")
    click('[aria-label="Remove image 5"]')
    click('[aria-label="Remove image 4"]')
    expect("remove image", js("document.querySelectorAll('.wk-image').length === 3"), "remove did not remove just one image")
    js("window.__pasteImages([new File([new Uint8Array(11*1024*1024)], 'big.png', {type:'image/png'})])")
    expect("oversize rejected", js("document.querySelectorAll('.wk-image').length === 3 && !!document.querySelector('.wk-image-error')"), "oversized paste lost existing images or showed no error")
    for width in widths:
        CTX.update(preset="all", width=width)
        ab("set", "viewport", str(width), str(HEIGHT.get(width, 900)))
        shot("new-session-images-rejected")
    js("window.__pasteImages([new File(['<svg/>'], 'unsafe.svg', {type:'image/svg+xml'})])")
    expect("unsupported image rejected", js("document.querySelector('.wk-image-error').textContent.includes('PNG') && document.querySelectorAll('.wk-image').length === 3"), "unsupported image accepted")
    expect("mixed paste keeps default text", js("""(() => {
      const data = new DataTransfer(); data.items.add('extra text', 'text/plain');
      data.items.add(new File([window.__imagePng], 'mixed.png', {type:'image/png'}));
      const event = new ClipboardEvent('paste', {clipboardData:data,bubbles:true,cancelable:true});
      document.querySelector('#new-session-task').dispatchEvent(event); return !event.defaultPrevented;
    })()"""), "mixed paste swallowed text")
    ab("wait", "--fn", "document.querySelectorAll('.wk-image img').length === 4")
    click('[aria-label="Remove image 4"]')
    # A normal text paste still follows the browser's default insertion.
    ab("clipboard", "write", " with details")
    ab("focus", "#new-session-task")
    ab("press", "End")
    native_paste()
    expect("text paste preserved", ab("wait", "--fn", "document.querySelector('#new-session-task').value.includes('with details')").get("success"), "plain text paste stopped working")
    js("""(() => {
      const real = window.fetch; window.__imagePosts = [];
      window.fetch = async (url, init) => {
        if (String(url).endsWith('/api/sessions') && init?.method === 'POST') {
          window.__imagePosts.push(JSON.parse(init.body));
          if (window.__imagePosts.length === 1) {
            await new Promise(resolve => window.__releaseImageStart = resolve);
            return new Response('{"error":"test start refusal"}', {status:409,headers:{'Content-Type':'application/json'}});
          }
          const response = await real(url, init); window.__imageStarted = await response.clone().json(); return response;
        }
        return real(url, init);
      };
      window.__restoreImageFetch = () => window.fetch = real;
    })()""")
    click(".wk-start")
    ab("wait", "--fn", "!!window.__releaseImageStart")
    expect("images starting locked", js("document.querySelector('.wk-start').disabled && document.querySelector('#new-session-task').readOnly && [...document.querySelectorAll('.wk-image-remove')].every(b=>b.disabled)"), "start allowed attachment mutation")
    shot("new-session-images-starting")
    js("window.__releaseImageStart()")
    ab("wait", "--fn", "!document.querySelector('.wk-start').disabled")
    expect("start failure keeps images", js("document.querySelectorAll('.wk-image img').length === 3 && document.querySelector('#new-session-task').value.includes('with details')"), "failed start discarded draft")
    shot("new-session-images-retry")
    click(".wk-start")
    expect("images real API start", ab("wait", "--fn", "!!window.__imageStarted?.id && !document.querySelector('.workdlg')").get("success"), "atomic image start failed")
    expect("images payload", js("window.__imagePosts.length === 2 && window.__imagePosts.every(p=>p.images.length === 3 && p.images.every(i=>i.type==='image/png' && i.data.startsWith('iVBOR')))"), "start request lost attachments")
    sid = js("window.__imageStarted.id")
    expect("initial task references images", ab("wait", "--fn", "document.querySelector('#main > header')?.dataset.sid === %s" % jq(sid)).get("success"), "new session was not selected")
    state = api("/api/state")
    row = next((s for s in state.get("sessions", []) if s["id"] == sid), {})
    expect("server attached image paths", "initial-1.png" in row.get("task", "") and "initial-3.png" in row.get("task", ""), "initial prompt has no runtime image paths")
    js("window.__restoreImageFetch()")


def session_launcher(widths):
    """The approved compact form uses Piper's theme and preserves the start flows."""
    load_preset("all")
    palette_run("New session…")
    if not expect("project combobox", js("!!document.querySelector('.wk-project[role=combobox]')"), "compact project selector missing"):
        close_overlay()
        return

    def choose(project):
        if js("document.querySelector('.wk-project').getAttribute('aria-expanded')") != "true":
            click(".wk-project")
        ab("fill", ".wk-search > input", project)
        click('[data-project=%s]' % jq(project))
        settle()

    choose("grp/demo")
    CTX.update(preset="all", width=1440)
    ab("set", "viewport", "1440", "900")
    click('.wk-runtime button', 'Direct')
    runtime_pen_fidelity()
    shot('Pen L2 local Direct')
    click('.wk-runtime button', 'Hole')
    scan("compact-new-session-empty-task"); shot("compact-new-session-empty-task")
    api("/api/settings", {"section":"interface", "values":{"theme":"light"}})
    ab("wait", "--fn", "document.documentElement.dataset.scheme === 'light'")
    scan("compact-new-session-light"); shot("compact-new-session-light")
    api("/api/settings", {"section":"interface", "values":{"theme":"dark"}})
    ab("wait", "--fn", "document.documentElement.dataset.scheme === 'dark'")
    ab("fill", "#new-session-task", "Keep this checkout draft")
    click(".wk-project")
    ab("fill", ".wk-search > input", "demo/http")
    expect("filter is not selection", js("document.querySelector('.wk-project .name').textContent === 'grp/demo' && document.querySelector('#new-session-task').value === 'Keep this checkout draft'"), "filter changed project or task")
    ab("press", "Escape")
    expect("project Escape stays in dialog", js("document.activeElement.matches('.wk-project') && !!document.querySelector('.workdlg') && document.querySelector('.wk-project').getAttribute('aria-expanded') === 'false'"), "Escape discarded the dialog")
    click(".wk-project")
    ab("fill", ".wk-search > input", "no-such-project")
    expect("project no matches", js("document.querySelector('.wk-project-pop').textContent.includes('No project matches') && !document.querySelector('.wk-start').disabled"), "empty filter changed the confirmed selection")
    ab("fill", ".wk-search > input", "demo/http")
    ab("press", "Enter")
    expect("project keyboard selects only", js("document.querySelector('.wk-project .name').textContent === 'demo/http' && !!document.querySelector('.workdlg')"), "Enter launched or failed to select")
    expect("unmapped issue state", js("document.querySelector('.wk-issuelink').disabled && !document.querySelector('.issues .bad')"), "unmapped project offered an error-producing issue action")
    ab("fill", "#new-session-task", "Another project draft")
    choose("grp/demo")
    expect("project task restored", js("document.querySelector('#new-session-task').value === 'Keep this checkout draft'"), "project switch lost draft")
    click(".wk-issuelink")
    expect("picker replaces task", js("document.querySelector('#new-session-task').classList.contains('hidden') && !document.querySelector('.issues').classList.contains('hidden')"), "issue picker stacks above the task")
    expect("issues load", ab("wait", "--fn", "!!document.querySelector('.issues .pitem')").get("success"), "no issue to choose")
    click(".wk-issue-preview")
    expect("issue preview layer", js("document.querySelectorAll('.olayer').length === 2"), "issue preview unavailable")
    ab("wait", "--fn", "document.querySelector('.olayer:last-child .ipreview .body')")
    scan("compact-issue-preview"); shot("compact-issue-preview")
    ab("press", "Escape")
    expect("preview returns to picker", js("document.querySelectorAll('.olayer').length === 1 && !!document.querySelector('.issues .pitem')"), "preview lost form")
    click(".issues .pitem")
    expect("issue keeps task", js("document.querySelector('#new-session-task').value === 'Keep this checkout draft' && !document.querySelector('#new-session-task').classList.contains('hidden') && !!document.querySelector('.wk-refchip')"), "choosing an issue overwrote draft")
    # 9.146: From is a searchable picker floating over the dialog - opening it scrolls nothing
    click(".where label", "New worktree")
    ab("wait", "--fn", "!!document.querySelector('.wk-from')")
    form_top = js("document.querySelector('.wk-form').scrollTop")
    click(".wk-from")
    expect("From picker floats", js("(() => { const p=document.querySelector('.wk-from-pop'), r=p.getBoundingClientRect(); return !p.classList.contains('hidden') && getComputedStyle(p).position === 'fixed' && r.top >= 0 && r.bottom <= innerHeight && document.activeElement.matches('.wk-from-pop input'); })()") and js("document.querySelector('.wk-form').scrollTop") == form_top, "From list scrolls the dialog or leaves the viewport")
    ab("keyboard", "type", "mai")
    expect("From search filters", js("(() => { const t=[...document.querySelectorAll('.wk-from-pop .pitem .name')].map(e => e.textContent); return t[0] === 'main' && t.every(x => x.includes('mai')) && !t.includes('feat/demo'); })()"), "branch search did not filter")
    ab("press", "Enter")
    expect("From chosen", js("document.querySelector('.wk-from .name').textContent === 'main' && document.querySelector('.wnew').textContent.endsWith('from main') && !!document.querySelector('.workdlg') && document.querySelector('.wk-from-pop').classList.contains('hidden')"), "Enter did not choose the branch")
    click(".wk-from")
    ab("press", "Escape")
    expect("From Escape stays in dialog", js("!!document.querySelector('.workdlg') && document.activeElement.matches('.wk-from')"), "Escape closed the dialog")
    scan("compact-new-worktree"); shot("compact-new-worktree")
    click(".where label", "Main checkout")
    for width in widths:
        CTX.update(preset="all", width=width)
        ab("set", "viewport", str(width), str(HEIGHT.get(width, 900)))
        expect("footer in viewport", js("(() => { const b=document.querySelector('.wk-foot').getBoundingClientRect(); return b.bottom <= innerHeight && b.top > 0 && document.documentElement.scrollWidth <= innerWidth; })()"), "footer or form extends beyond viewport")
        scan("compact-new-session")
        shot("compact-new-session")
    ab("set", "viewport", "1024", "360")  # Pen dialog fits normally; only a shorter window must scroll
    expect("short window footer", js("document.querySelector('.wk-foot').getBoundingClientRect().bottom <= innerHeight && document.querySelector('.wk-form').scrollHeight > document.querySelector('.wk-form').clientHeight"), "short window loses the footer")
    CTX.update(preset="all", width=1440)
    ab("set", "viewport", "1440", "900")
    ab("focus", ".wk-start")
    ab("press", "Tab")
    expect("dialog wraps focus", js("document.activeElement === document.querySelector('.workdlg button')"), "Tab left the start dialog")
    click(".wk-kind:not(.on)")
    expect("Resume heading", js("document.querySelector('.wk-kind.on').textContent.includes('Resume conversation')"), "Resume pane missing")
    scan("compact-resume"); shot("compact-resume")
    click(".wk-kind:not(.on)")
    expect("Resume keeps new draft", js("document.querySelector('#new-session-task').value === 'Keep this checkout draft'"), "Resume switch discarded the new task")
    js("""(() => { const real=window.fetch.bind(window); window.__launcherRestore=()=>{window.fetch=real;}; window.fetch=(input,init)=>{ if(String(input).endsWith('/api/sessions') && init?.method==='POST') window.__launcherPayload=JSON.parse(init.body); return real(input,init); }; })()""")
    before = {s["id"] for s in api("/api/state")["sessions"]}
    ab("focus", ".wk-start")
    js("document.querySelector('.wk-start').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',code:'Enter',metaKey:true,bubbles:true,cancelable:true}))")
    expect("attached issue sent with draft", ab("wait", "--fn", "window.__launcherPayload?.task.includes('Keep this checkout draft') && window.__launcherPayload.task.includes('gitlab_issue')").get("success"), "launch omitted attached issue or task")
    expect("launch finishes", ab("wait", "--fn", "!document.querySelector('#overlay.open')").get("success"), "session create did not finish")
    js("window.__launcherRestore()")
    for sess in api("/api/state")["sessions"]:
        if sess["id"] not in before:
            expect("created session selected", ab("wait", "--fn", "JSON.parse(localStorage.getItem('piper.last') || '{}').active === %s" % jq(sess["id"])).get("success"), "late session selection would race navigation")
            api("/api/sessions/%s/stop" % sess["id"], {})
    close_overlay()
    palette_run(DEMO_TITLE)
    inbox_data = api("/api/inbox")
    mapped = next(i for i in inbox_data["items"] if i.get("project") == "grp/demo" and i["type"] == "issue")
    name = forge_name(inbox_data)
    expect("inbox opens", palette_run("Inbox" if name == "Inbox" else name + " inbox"), "inbox command missing")
    expect("inbox view ready", ab("wait", "--fn", "!!document.querySelector('.ibx-search')").get("success"), "inbox did not render")
    ab("fill", ".ibx-search", str(mapped["iid"]))
    expect("inbox prefill menu", click('.irow[data-key=%s] button[aria-haspopup=menu]' % jq(mapped["key"])), "mapped issue menu unavailable")
    expect("inbox analysis prefill", click('[role=menuitem]', "Analyze only"), "prefill action missing")
    expect("inbox compact prefill", js("document.querySelector('.wk-project .name')?.textContent === 'grp/demo' && document.querySelector('#new-session-task').value.includes('gitlab_issue')"), "prefill lost project or task")
    scan("compact-inbox-prefill"); shot("compact-inbox-prefill")
    close_overlay()
    for preset in ("basic", "dev", "all"):
        mods = load_preset(preset)
        CTX.update(preset=preset, width=1024)
        ab("set", "viewport", "1024", "768")
        palette_run("New session…")
        expect("empty project cannot start", js("document.querySelector('.wk-start').disabled"), "start enabled without project")
        expect("agent follows Features", js("!document.querySelector('.wk-agent [data-agent=codex]').hidden") == bool(mods.get("codex")), "Codex visibility ignores host Features")
        choose("grp/demo")
        scan("compact-dialog-preset"); shot("compact-dialog-preset")
        close_overlay()


def inbox_notifications(widths):
    load_preset("all")
    api("/api/settings", {"section": "gitlab", "values": {"gitlab_notifications": True}})
    palette_run(DEMO_TITLE)  # notifications also exercise the desktop subscriber while Inbox is hidden
    ab("wait", "--fn", "!!document.querySelector('#app')")
    js("""window.__inboxLoaded = -1;
      const real = window.fetch.bind(window);
      window.fetch = async (...args) => {
        const response = await real(...args);
        if (new URL(String(args[0]), location.href).pathname === '/api/inbox') {
          const d = await response.clone().json(); window.__inboxLoaded = d.notification_seq; window.__inboxKeys = d.items.map(i => i.key).sort().join();
        }
        return response;
      };
      window.__inboxRestore = () => {window.fetch = real};
      window.__inboxNotices = () => Object.keys(localStorage).filter(k => k.includes('piper.alerts'))
        .flatMap(k => JSON.parse(localStorage.getItem(k) || '[]'));
    """)

    def fake(path, body):
        req = urllib.request.Request('http://127.0.0.1:%d/api/v4/_fake/%s' % (urllib.parse.urlsplit(BASE).port + 2, path),
                                     data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())

    def poll_until(predicate):
        until = time.monotonic() + 15
        while time.monotonic() < until:
            d = api('/api/inbox/refresh', {})
            if predicate(d):
                ab('wait', '--fn', 'window.__inboxLoaded >= %d && window.__inboxKeys === %s' % (d['notification_seq'], jq(','.join(sorted(i['key'] for i in d['items'])))))
                settle(2)
                return d
            time.sleep(0.3)
        raise RuntimeError('inbox poll did not reach the expected fixture state')

    initial = api('/api/inbox')
    js('window.__inboxLoaded = %d; window.__inboxKeys = %s' % (initial['notification_seq'], jq(','.join(sorted(i['key'] for i in initial['items'])))))
    before = poll_until(lambda d: d['status'] == 'ok')['notification_seq']
    key = 'grp/demo#issue#2633'
    fake('inbox-history', {'visible': True})
    old = poll_until(lambda d: any(i['key'] == key for i in d['items']))
    expect('late old row is not new', not next(i for i in old['items'] if i['key'] == key)['new'], 'historical assignment marked new')
    expect('late old row is silent', old['notification_seq'] == before and js("!__inboxNotices().some(n => n.text.includes('Historical inbox regression'))"), 'historical row notified')
    fake('inbox-history', {'visible': False})
    poll_until(lambda d: all(i['key'] != key for i in d['items']))
    fake('inbox-history', {'visible': True})
    old = poll_until(lambda d: any(i['key'] == key for i in d['items']))
    expect('old row reentry is silent', old['notification_seq'] == before and js("!__inboxNotices().some(n => n.text.includes('Historical inbox regression'))"), 'returning row notified')
    fake('news', {})
    fresh = poll_until(lambda d: d['notification_seq'] > before)
    ab('wait', '--fn', "__inboxNotices().some(n => n.src === 'desktop' && n.text.includes('#106'))")
    first = js("__inboxNotices().filter(n => n.src === 'desktop' && n.text.includes('#106')).length")
    expect('new mention notifies once', first == 1, 'missing or duplicated fresh mention')
    api('/api/inbox/seen', {'keys': ['grp/demo#issue#106']})
    api('/api/inbox/unseen', {'key': 'grp/demo#issue#106'})
    settle(3)
    expect('unread is not a new mention', js("__inboxNotices().filter(n => n.src === 'desktop' && n.text.includes('#106')).length") == first, 'unread replayed the alert')
    expect('old row stays silent after real news', js("!__inboxNotices().some(n => n.text.includes('Historical inbox regression'))"), 'unrelated fresh poll replayed historical row')
    expect('fresh count from actual comments', any(n.get('added') == 2 for n in fresh['notifications']), 'new comments not represented in the journal')
    palette_run('Inbox' if forge_name(fresh) == 'Inbox' else forge_name(fresh) + ' inbox')
    for width in widths:
        CTX.update(preset='all', width=width)
        ab('set', 'viewport', str(width), str(HEIGHT.get(width, 900)))
        settle()
        shot('inbox-new-events')
    js('window.__inboxRestore()')


def log_recovery(widths):
    """Real Codex rollout and hooks; failed writes and snapshots only in our disposable fixture."""
    import uuid
    from pathlib import Path
    if not SERVE_WORK:
        raise RuntimeError("log recovery needs its own serve.py fixture")
    load_preset("all")
    for pending in api('/api/state')['pending']:
        api('/api/pending/' + pending['id'], {'approve': False})
    sid = api('/api/sessions', dict(project='demo/plain', agent='codex', task=''))['id']

    def row():
        return next((s for s in api('/api/state')['sessions'] if s['id'] == sid), {})

    def wait_for(predicate):
        end = time.monotonic() + 25
        while time.monotonic() < end:
            s = row()
            if predicate(s):
                return s
            time.sleep(0.2)
        raise RuntimeError('log recovery fixture did not reach expected state')

    s = wait_for(lambda s: s.get('state') in ('ready', 'waiting', 'blocked', 'error'))
    if s['state'] == 'blocked':
        api('/api/sessions/%s/approve' % sid, {})
        wait_for(lambda s: s.get('state') == 'ready')
    root = Path(SERVE_WORK) / 'ph' / 'sessions' / sid
    native = str(uuid.uuid4())
    path = root / 'codex' / 'sessions' / ('rollout-' + native + '.jsonl')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(type='session_meta', payload=dict(id=native))) + '\n')

    def hook(ev, **fields):
        with (root / 'piper' / 'piper-events.jsonl').open('a') as f:
            f.write(json.dumps(dict(ev=ev, ts=time.time(), **fields)) + '\n')

    hook('SessionStart', session_id=native, source='startup')
    hook('UserPromptSubmit', prompt='Inspect invoice totals')
    wait_for(lambda s: s.get('state') == 'working')
    question = 'Should the discount apply before VAT?'
    with path.open('a') as f:
        f.write(json.dumps(dict(type='response_item', timestamp='2026-11-04T10:00:00Z', payload=dict(
            type='function_call', name='request_user_input_async', call_id='question-fixture',
            arguments=json.dumps(dict(questions=[dict(title=question, options=['Before VAT', 'After VAT'])]))))) + '\n')
    wait_for(lambda s: bool(s.get('questions')))
    with path.open('a') as f:
        f.write(json.dumps(dict(type='response_item', payload=dict(type='message', role='user',
            content=[dict(type='input_text', text='How long will this take?')]))) + '\n')
    time.sleep(1.2)   # consume the unrelated user message through the real poller
    expect('status retains unanswered question', bool(row().get('questions')), 'status message removed the open question')
    q = '#queue [data-sid=%s]' % jq(sid)
    # Exercise the attached-TTY navigation hint without opening a native terminal
    # application. Transport and terminal content still come from the real fixture.
    js("""(() => {
      const original=window.fetch; window.__questionFetch=original; window.__questionTTYSeen=false;
      window.fetch=async function(input,init) {
        const state=String(input).includes('/api/state');
        if(state) { const headers=new Headers(init?.headers); headers.delete('If-None-Match'); init={...init,headers}; }
        const r=await original.call(this,input,init);
        if(!state||!r.ok) return r;
        const data=await r.clone().json(), s=data.sessions?.find(s=>s.id===%s);
        if(s) { s.tty=1; window.__questionTTYSeen=true; }
        return new Response(JSON.stringify(data),{status:r.status,headers:r.headers});
      };
    })()""" % jq(sid))
    ab('wait', '--fn', 'window.__questionTTYSeen')
    for width in widths:
        CTX.update(preset='all', width=width)
        ab('set', 'viewport', str(width), '768')
        whole_queue(True)
        ab('wait', '--fn', 'Array.from(document.querySelectorAll(%s)).some(e=>e.textContent.includes(%s))' % (jq(q), jq(question)))
        expect('question is not duplicated as Running', js('document.querySelectorAll(%s).length === 1' % jq(q)), 'duplicate session row')
        click('nav.tabs button', 'Conversation')
        click(q)
        routed = expect('question opens Terminal', view() == 'term', 'question redirected to Conversation instead of Terminal')
        if routed:
            expect('question focuses its own terminal', js("document.activeElement?.matches('.xterm-helper-textarea') && document.activeElement.closest('.term')?.dataset.sid === %s" % jq(sid)), 'terminal did not receive keyboard focus')
        else:
            click('nav.tabs button', 'Terminal')
        expect('composer untouched', js("(document.querySelector('.composer textarea')?.value || '') === ''"), 'opening question changed input')
        scan('log-recovery-question')
        shot('log-recovery-question')
    js('window.fetch=window.__questionFetch')

    # A directory at meta.json simulates a write failure without touching live data.
    meta = root / 'meta.json'
    saved = meta.read_bytes()
    meta.unlink(); meta.mkdir()
    try:
        hook('Notification', notification_type='permission_prompt', message='Permission fixture')
        wait_for(lambda s: bool(s.get('storage_error')) and s.get('state') == 'attention')
        for width in widths:
            CTX.update(preset='all', width=width)
            ab('set', 'viewport', str(width), '768')
            click('nav.tabs button', 'Terminal')
            ab('wait', '--fn', "document.querySelector('#pane').textContent.includes('History not saved')")
            expect('history warning above terminal', js("(()=>{const bar=document.querySelector('.statusbars'),body=bar?.nextElementSibling;return !!bar&&body?.classList.contains('body')&&bar.getBoundingClientRect().bottom<=body.getBoundingClientRect().top+1})()"), 'warning is below the terminal instead of above it')
            scan('log-recovery-storage')
            shot('log-recovery-storage')
    finally:
        meta.rmdir(); meta.write_bytes(saved)
    wait_for(lambda s: not s.get('storage_error'))
    ab('wait', '--fn', "!document.querySelector('#pane').textContent.includes('History not saved')")
    hook('Stop')
    wait_for(lambda s: s.get('state') == 'waiting')
    # Wait for the first valid snapshot to close before injecting the failed next one.
    end = time.monotonic() + 20
    while time.monotonic() < end:
        turns = api('/api/sessions/%s/turns' % sid)['turns']
        if turns and turns[-1].get('ended'):
            break
        time.sleep(0.2)
    waiting_since = row()['since']
    for kind in ('idle_prompt', 'auth_success', 'agent_completed'):
        hook('Notification', notification_type=kind, message='Informational fixture')
    time.sleep(1.2)
    expect('idle reminder remains the same waiting turn', row()['state'] == 'waiting' and row()['since'] == waiting_since,
           'reminder changed the waiting state or its identity')
    for width in widths:
        CTX.update(preset='all', width=width)
        ab('set', 'viewport', str(width), '768')
        whole_queue(True)
        ab('wait', '--fn', 'Array.from(document.querySelectorAll(%s)).some(e=>e.textContent.includes(%s))' % (jq(q), jq(question)))
        shot('log-recovery-idle-reminder')
    marker = root / 'test-snapshot-unavailable'
    marker.touch()
    try:
        hook('UserPromptSubmit', prompt='Inspect the unavailable snapshot')
        wait_for(lambda s: s.get('state') == 'working')
        hook('Stop')
        wait_for(lambda s: bool(s.get('snapshot_error')) and s.get('state') == 'waiting')
    finally:
        marker.unlink()
    # Stop updates process activity before the snapshot worker closes history.
    # Review must be opened on the completed fixture, not on that transient state.
    end = time.monotonic() + 20
    while time.monotonic() < end:
        history = api('/api/sessions/%s/turns' % sid)['turns']
        if len(history) == 2 and history[-1].get('ended'):
            break
        time.sleep(0.2)
    else:
        raise RuntimeError('failed snapshot fixture did not close its actual turn boundary')
    for width in widths:
        CTX.update(preset='all', width=width)
        ab('set', 'viewport', str(width), '768')
        click('nav.tabs button', 'Review')
        ab('wait', '--fn', "document.querySelector('.tr-turn[data-turn=\"2\"]')?.textContent.includes('snapshot unavailable')")
        click('.tr-turn[data-turn="2"] .tr-pick')
        ab('wait', '--fn', "document.querySelector('.tr-detail').textContent.includes('Other turns keep their own snapshots and times')")
        expect('failed snapshot closed', js("!document.querySelector('.tr-turn[data-turn=\"2\"]').textContent.includes('running')"), 'closed turn shown running')
        expect('only failed turn disabled', js("document.querySelector('.tr-turn[data-turn=\"2\"] .tr-revert').disabled && !document.querySelector('.tr-turn[data-turn=\"1\"] .tr-revert').disabled"), 'available turn cannot be reverted')
        # The comparison's 400 is intentional: the real API refuses an unavailable snapshot.
        expected = tuple('HTTP 409 GET /api/sessions/%s/review?scope=%s&n=%d' % (sid, scope, n)
                         for scope, n in (('session', 0), ('turn', 2)))
        expect('snapshot has no invented counts', js("!document.querySelector('.turn-review').textContent.includes('undefined')"), 'empty summary rendered invented counts')
        scan('log-recovery-snapshot', expected_errors=expected)
        shot('log-recovery-snapshot')


def automatic_session_titles(widths):
    """Real empty-task launch, native transcript stand-ins, state polling, reload and daemon restart."""
    import uuid
    if not SERVE_WORK:
        raise RuntimeError("automatic title scenario needs its own serve.py fixture")
    load_preset("all")

    def session(sid):
        return next((s for s in api("/api/state")["sessions"] if s["id"] == sid), {})

    def wait_session(sid, predicate):
        end = time.monotonic() + 25
        while time.monotonic() < end:
            row = session(sid)
            if predicate(row):
                return row
            time.sleep(0.2)
        raise RuntimeError("automatic title session did not reach the expected state")

    for agent in ("claude", "codex"):
        before = {s["id"] for s in api("/api/state")["sessions"]}
        palette_run("New session…")
        if js("document.querySelector('.wk-project').getAttribute('aria-expanded')") != "true":
            click(".wk-project")
        ab("fill", ".wk-search > input", "grp/demo")
        click('[data-project="grp/demo"]')
        click('.wk-agent [data-agent="%s"]' % agent)
        expect("empty task " + agent, js("document.querySelector('#new-session-task').value === ''"), "task was prefilled")
        expect("start empty task " + agent, click(".wk-start"), "Start session button missing")
        end = time.monotonic() + 25
        sid = ""
        while time.monotonic() < end:
            new = [s for s in api("/api/state")["sessions"] if s["id"] not in before and s["project"] == "grp/demo"]
            if new:
                sid = new[0]["id"]
                break
            time.sleep(0.2)
        if not sid:
            raise RuntimeError("empty task did not start a session")
        row = wait_session(sid, lambda s: s.get("state") in ("ready", "waiting", "blocked", "error"))
        if row["state"] == "blocked":
            api("/api/sessions/%s/approve" % sid, {})
            row = wait_session(sid, lambda s: s.get("state") == "ready")
        expect("automatic source " + agent, row["title_source"] == "auto", "blank task became a manual title")
        root = os.path.join(SERVE_WORK, "ph", "sessions", sid)
        native = str(uuid.uuid4())
        cfg = os.path.join(root, "claude" if agent == "claude" else "codex")
        rel = os.path.join("projects", "-automatic", native + ".jsonl") if agent == "claude" else os.path.join("sessions", "rollout-" + native + ".jsonl")
        path = os.path.join(cfg, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            if agent == "codex":
                f.write(json.dumps({"type": "session_meta", "payload": {"id": native, "cwd": row["path"]}}) + "\n")
        box = os.path.join(root, "claude" if agent == "claude" else "piper")
        with open(os.path.join(box, "piper-events.jsonl"), "a") as f:
            f.write(json.dumps({"ev": "SessionStart", "ts": time.time(), "session_id": native, "source": "startup"}) + "\n")

        def prompt(text):
            record = {"type": "user", "sessionId": native, "message": {"content": text}}
            if agent == "codex":
                record = {"type": "response_item", "payload": {"type": "message", "role": "user", "content": text}}
            with open(path, "a") as f:
                f.write(json.dumps(record) + "\n")

        prompt("Repair invoice export")
        wait_session(sid, lambda s: s.get("title") == "Repair invoice export")
        prompt("Fix issue #123")
        expected = "#123 · Repair invoice export"
        row = wait_session(sid, lambda s: s.get("title") == expected)
        expect("title does not attach " + agent, row.get("issue") is None, "title attached an issue")
        queue = "document.querySelector('#queue [data-sid=%s] .qi-title')" % jq(sid)
        for width in widths:
            CTX.update(preset="all", width=width)
            ab("set", "viewport", str(width), str(HEIGHT.get(width, 900)))
            ab("wait", "--fn", "%s?.textContent.includes(%s)" % (queue, jq(expected)))
            click('#queue [data-sid=%s]' % jq(sid))
            whole_queue(True)
            settle()
            expect("visible automatic name " + agent, js("%s.getBoundingClientRect().width > 0" % queue), "name is hidden")
            screen = "automatic-title-" + agent
            scan(screen)
            saved = ab("screenshot", os.path.join(OUT, "all-%d-%s.png" % (width, screen)))
            if not saved.get("success"):
                raise RuntimeError("automatic title screenshot failed: %s" % saved.get("error"))
        prompt("Otestuj to")
        reload()
        ab("wait", "--fn", "%s?.textContent.includes(%s)" % (queue, jq(expected)))
        expect("automatic restart " + agent, restart_piperd(), "fixture daemon did not restart")
        expect("automatic persisted " + agent, session(sid)["title"] == expected, "automatic name lost on restart")
        api("/api/sessions/%s/title" % sid, {"title": "My invoice session"})
        prompt("Fix issue #456")
        expect("manual restart " + agent, restart_piperd(), "fixture daemon did not restart")
        expect("manual persisted " + agent, session(sid)["title"] == "My invoice session", "manual name was overwritten")
        api("/api/sessions/%s/stop" % sid, {})
        wait_session(sid, lambda s: s.get("state") in ("exited", "error"))


def session_feedback(widths):
    load_preset("all")
    palette_run(DEMO_TITLE)
    if js("document.body.classList.contains('no-inspector')"):
        click("[aria-label='context panel']")
    expect("workflow on", ab("wait", "--fn", "!!document.querySelector('.fbar, .cflow')").get("success"), "workflow did not render")
    api("/api/features", {"modules": {"workflow": False}})
    settle(3)
    expect("workflow off", js("!document.querySelector('.fbar, .cflow')"), "workflow still rendered")
    expect("Last turn removed", js("!document.querySelector('#inspector .sec[data-k=turn]')"), "Last turn still rendered")
    api("/api/features", {"modules": {"workflow": True}})
    api("/api/settings", {"section": "gitlab", "values": {"gitlab_notifications": False}})
    expect("quiet GitLab", api("/api/state")["gui_flags"].get("gitlab_notifications") is False, "notification choice missing from state")
    expect("GitLab enabled", api("/api/state")["features"]["modules"]["gitlab"], "quiet mode disabled GitLab")
    settle(3)
    js("""(() => {
      const real = window.fetch.bind(window);
      window.__quietTitle = 'Quiet GitLab regression';
      window.__quietLoaded = false;
      window.fetch = async (input, init) => {
        const name = new URL(String(input), location.href).pathname;
        if (!['/api/state', '/api/inbox'].includes(name)) return real(input, init);
        const headers = new Headers(init?.headers); headers.delete('If-None-Match');
        const response = await real(input, {...init, headers}), data = await response.json();
        if (name === '/api/state') data.inbox.v += 10000;
        else if (data.items.length) {
          const probe = structuredClone(data.items.find(x => x.forge !== 'github'));
          Object.assign(probe, {key:'grp/demo#issue#999', iid:999, title:window.__quietTitle,
            reasons:['mentioned'], seen:false, todos:[{id:999}], auto:[], new_notes:0});
          data.items.push(probe);
          data.notification_seq = (data.notification_seq || 0) + 1;
          data.notifications = [...(data.notifications || []), {id:data.notification_seq, key:probe.key,
            forge:'gitlab', kind:'todo', reason:'mentioned', added:0, expires_at:Date.now()/1000+300}];
          window.__quietLoaded = true;
        }
        return new Response(JSON.stringify(data), {status:200, headers:{'Content-Type':'application/json'}});
      };
      window.__quietRestore = () => { window.fetch = real; };
    })()""")
    expect("quiet inbox loaded", ab("wait", "--fn", "window.__quietLoaded").get("success"), "inbox event fixture not loaded")
    settle(2)
    expect("quiet event no alerts", js("!document.querySelector('#toasts')?.textContent.includes('Quiet GitLab regression') && !localStorage.getItem('piper.alerts')?.includes('Quiet GitLab regression')"), "muted GitLab update notified")
    js("window.__quietRestore()")
    for width in widths:
        CTX.update(preset="all", width=width)
        ab("set", "viewport", str(width), str(HEIGHT.get(width, 900)))
        palette_run("New session…")
        ab("fill", ".wk-search > input", "grp/demo")
        expect("qualified project", js("[...document.querySelectorAll('.wk-project-pop .pitem .name')].some(n => n.textContent === 'grp/demo')"), "project namespace lost")
        click('[data-project="grp/demo"]')
        settle()
        expect("options expanded", js("document.querySelector('.startopts')?.open === true"), "Options collapsed")
        expect("no start warnings", js("!document.querySelector('.wk-pane .warn')"), "start warning remains")
        expect("qualified selected project", js("document.querySelector('.wk-project .name').textContent === 'grp/demo'"), "project namespace lost")
        scan("expanded-new-session")
        shot("expanded-new-session")
        close_overlay()
    CTX.update(preset="all", width=1440)
    ab("set", "viewport", "1440", "1000")
    palette_run(DEMO_TITLE)
    expect("grid opens", grid(True), "Grid unavailable")
    other = next(x for x in api("/api/state")["sessions"] if x["id"] != DEMO_SID and x["kind"] == "project" and not x["hidden"])
    if js("!!document.querySelector('#main .term.slot')"):
        expect("second pane", slot_pick(other["title"], contains=True), "second session unavailable")
    # 9.144: "after a reload not every renamed session kept its name" - both sessions carry an older CLI /rename
    # that a restarted piperd replays from the start of the transcript; the GUI names must win over it
    if SERVE_WORK:
        expect("CLI titles", cli_title(DEMO_SID, "Old CLI name A") and cli_title(other["id"], "Old CLI name B"), "session transcripts missing")
        settle(3)
    selector = '#main .term[data-sid="%s"] .tlabel .name' % DEMO_SID
    expect("grid double click", ab("dblclick", selector).get("success"), "session title did not accept double click")
    expect("rename dialog", js("document.querySelector('#overlay.open h2')?.textContent === 'Rename session'"), "rename did not open")
    ab("fill", "#overlay.open input", "Checkout rename regression")
    click("#overlay.open button", "Save")
    settle(2)
    expect("sidebar rename immediate", js("[...document.querySelectorAll('#queue .qi-title')].some(n => n.textContent === 'Checkout rename regression')"), "sidebar still has old title")
    expect("rename saved", next(x for x in api("/api/state")["sessions"] if x["id"] == DEMO_SID)["title"] == "Checkout rename regression", "server did not save title")
    reload()
    settle(3)
    expect("sidebar rename reload", js("[...document.querySelectorAll('#queue .qi-title')].some(n => n.textContent === 'Checkout rename regression')"), "reload reverted title")
    if SERVE_PROC and SERVE_WORK:
        api("/api/sessions/%s/title" % other["id"], {"title": "Second rename regression"})
        expect("piperd restart", restart_piperd(), "serve.py did not restart piperd")
        reload()
        settle(3)
        titles = {x["id"]: x["title"] for x in api("/api/state")["sessions"]}
        expect("renames survive restart", (titles.get(DEMO_SID), titles.get(other["id"])) == ("Checkout rename regression", "Second rename regression"),
               "restart reverted a rename: %s / %s" % (titles.get(DEMO_SID), titles.get(other["id"])))
        expect("sidebar after restart", js("['Checkout rename regression', 'Second rename regression'].every(t => [...document.querySelectorAll('#queue .qi-title')].some(n => n.textContent === t))"), "sidebar lost a rename after restart")
    shot("grid-rename")
    layout_single()
    if js("document.body.classList.contains('no-inspector')"):
        click("[aria-label='context panel']")
    expect("review opens", click("#inspector button", "Review"), "Review button missing")
    # 9.144: the scope select is disabled while the first comparison loads (a change then is ignored) - 1 in 6 runs
    # selected too early and stayed on Uncommitted; wait for it, then for the head scope's file before clicking it
    expect("review scope ready", ab("wait", "--fn", "document.querySelector(\"[aria-label='Review scope']\")?.disabled === false").get("success"), "scope select stays disabled")
    ab("select", "[aria-label='Review scope']", "head")
    expect("review loaded", ab("wait", "--fn", "!!document.querySelector(\"[aria-label='Review src/main/java/Util.java']:not(:disabled)\") && document.querySelector(\"[aria-label='Review scope']\").disabled === false").get("success"), "review did not load")
    ab("click", "[aria-label='Review src/main/java/Util.java']")
    expect("review numeric menu visible", ab("wait", "--fn", "!!document.querySelector('.review-palette .review-action-menu button') && document.querySelector('.review-palette').getBoundingClientRect().height > 0").get("success"), "numbered actions hidden")
    expect("flat full paths", js("document.querySelector('[aria-label=\"Review src/main/java/Util.java\"]').textContent === 'src/main/java/Util.java'"), "flat names ambiguous")
    click("[aria-label='Tree view']")
    expect("tree directories", js("document.querySelectorAll('.review-directory').length >= 3"), "nested tree missing")
    expect("tree basenames", js("document.querySelector('[aria-label=\"Review src/main/java/Util.java\"]').textContent === 'Util.java'"), "tree names not compact")
    ab("click", ".review-code .cm-content")
    js("document.querySelector('.review-code .cm-content').dispatchEvent(new KeyboardEvent('keydown',{key:'+',code:'Digit1',bubbles:true,cancelable:true}))")
    expect("number action", js("document.querySelector('.review-action-menu [aria-keyshortcuts=\"1\"]').getAttribute('aria-pressed') === 'true'"), "Digit1 not handled in diff")
    js("document.querySelector('.review-code .cm-content').dispatchEvent(new KeyboardEvent('keydown',{key:'0',code:'Digit0',bubbles:true,cancelable:true}))")
    expect("zero clears", js("document.querySelector('.review-action-menu [aria-keyshortcuts=\"1\"]').getAttribute('aria-pressed') === 'false'"), "Digit0 did not clear")
    scan("review-tree-and-numbers")
    shot("review-tree-and-numbers")
    close_overlay()
    click("#inspector button", "Review")
    expect("tree remembered", js("document.querySelector('[aria-label=\"Tree view\"]').getAttribute('aria-pressed') === 'true'"), "tree preference lost")
    close_overlay()


def plan_limits(widths: list[int]) -> None:
    """Real piperd + GUI, deterministic usage responses; never contact provider services."""
    load_preset("all")
    js(r"""(() => {
      const real = window.fetch.bind(window), now = Date.now() / 1000;
      const quota = (session, week) => ({v: 1, status: 'ok', fetched_at: now, plan: 'pro',
        session: {percent: session, resets_at: now + 7200, severity: 'normal'},
        week: {percent: week, resets_at: now + 200000, severity: 'normal'}, scoped: []});
      window.__planLimits = {claude: quota(4, 54), codex: quota(24, 61)};
      window.__planLimits.claude.scoped = [{label: 'Fable', percent: 90, resets_at: now + 86400, severity: 'warning'}];
      window.__planDefaultCodex = structuredClone(window.__planLimits.codex);
      window.fetch = async (input, init) => {
        if (new URL(String(input), location.href).pathname !== '/api/state') return real(input, init);
        const headers = new Headers(init?.headers); headers.delete('If-None-Match');
        const response = await real(input, {...init, headers}), state = await response.json();
        state.limits = window.__planLimits.claude;
        state.codex_limits = window.__planLimits.codex;
        return new Response(JSON.stringify(state), {status: 200, headers: {'Content-Type': 'application/json'}});
      };
      window.__restorePlanLimits = () => {window.fetch = real;};
    })()""")
    def wait_for(expression):
        expect("plan limits state", ab("wait", "--fn", expression).get("success"), expression)
    visible = "e => !e.hidden && e.getBoundingClientRect().width > 0"
    codex_row = ".ql-provider[data-provider=codex]"
    try:
        for width in widths:
            CTX.update(preset="all", width=width)
            ab("set", "viewport", str(width), str(HEIGHT.get(width, 1080)))
            palette_run("Queue")   # F18 (9.79): the four "Queue: …" rows are one, its run = the whole queue
            wait_for("[...document.querySelectorAll('.ql-provider')].filter(%s).length === 2" % visible)
            wait_for("document.querySelector('.ql-provider[data-provider=claude] .ql-cell:last-child .ql-pct').textContent === '54 %'")
            expect("compact limits height", js("document.querySelector('.q-limits').getBoundingClientRect().height <= 84"), "usage block exceeds 84 px")
            scan("plan limits expanded")
            shot("plan-limits-expanded")
            expect("Claude limits hover", ab("hover", ".ql-provider[data-provider=claude]").get("success"), "Claude hover failed")
            wait_for("!document.querySelector('.qm-peek').hidden && document.querySelector('.qm-peek').textContent.includes('Week · Fable90 %')")
            expect("Claude Weekly hover", js("document.querySelector('.qm-peek').textContent.includes('Week54 %')"), "all-model Weekly missing in detail")
            shot("plan-limits-claude-hover")
            ab("hover", "#actbar")
            js("document.activeElement?.blur(); document.querySelector(%s).focus()" % jq(codex_row))
            wait_for("!document.querySelector('.qm-peek').hidden")
            settle(2)  # a state poll must not dismiss a focused provider's detail
            expect("limits focus survives poll", js("!document.querySelector('.qm-peek').hidden"), "poll dismissed the focused detail")
            expect("limits keyboard detail", js("document.querySelector('.qm-peek').textContent.includes('Codex limits · pro') && document.querySelector('.qm-peek').textContent.includes('in 1h')"), "Codex detail/reset missing")
            shot("plan-limits-focus")
            ab("press", "Escape")
            wait_for("document.querySelector('.qm-peek').hidden")
            whole_queue(False)
            wait_for("[...document.querySelectorAll('.qm-lim')].filter(%s).length === 2" % visible)
            expect("Claude Weekly strip", js("document.querySelector('.qm-lim[data-provider=claude] .qml-bar:last-child b').style.width === '54%'"), "strip uses scoped quota instead of Weekly")
            scan("plan limits strip")
            shot("plan-limits-strip")
            # A stale payload still contains Codex: the frontend must enforce Features itself.
            api("/api/features", {"modules": {"codex": False}, "onboarded": True})
            wait_for("document.querySelector('.qm-lim[data-provider=codex]').hidden")
            expect("Codex API off", api("/api/state")["codex_limits"] is None, "backend still exposes limits")
            whole_queue(True)
            expect("Codex row off", js("document.querySelector(%s).hidden" % jq(codex_row)), "Codex row visible with Features off")
            shot("plan-limits-codex-off")
            api("/api/features", {"modules": {"codex": True}, "onboarded": True})
            wait_for("!document.querySelector(%s).hidden" % jq(codex_row))
            js("window.__planLimits.codex.status = 'expired'")
            wait_for("document.querySelector(%s).classList.contains('dim')" % jq(codex_row))
            expect("stale keeps numbers", js("document.querySelector(%s).textContent.includes('24 %%')" % jq(codex_row)), "stale values disappeared")
            shot("plan-limits-stale")
            js("window.__planLimits.codex.status = 'ok'")
            js("window.__planLimits.codex.session = null")
            wait_for("document.querySelector('.ql-provider[data-provider=codex] .ql-pct').textContent === '– %'")
            whole_queue(False)
            wait_for("document.querySelector('.qm-lim[data-provider=codex] .qml-pct').textContent === '61%'")
            scan("plan limits weekly-only strip")
            shot("plan-limits-weekly-only")
            whole_queue(True)
            js("window.__planLimits.codex = structuredClone(window.__planDefaultCodex)")
            api("/api/features", {"modules": {"usage": False}, "onboarded": True})
            wait_for("document.querySelector('.q-limits').hidden")
            whole_queue(False)
            wait_for("document.querySelector('.qm-limits').hidden")
            whole_queue(True)
            api("/api/features", {"modules": {"usage": True}, "onboarded": True})
    finally:
        js("window.__restorePlanLimits()")


def navigation_pins(widths: list[int]) -> None:
    """Actual UI clicks on a sandboxed piperd; only deterministic badge/availability responses are patched."""
    trigger = '#actbar button[aria-label="All tools"]'
    def wait_for(expr):
        return expect("navigation state", ab("wait", "--fn", expr).get("success"), expr)
    def tool(tool_id):
        return '.nav-tools button[data-menu-id="%s"]:not(.msecondary)' % tool_id
    def pin(tool_id):
        return '.nav-tools .msecondary[data-menu-id="%s"]' % tool_id
    def menu():
        # the picker closes on a window blur, and a freshly opened / switched tab can still get one after the click
        # (CI: the peer tab's picker never showed, its pin was lost) - click again while it is not there
        for _ in range(3):
            if not js("!!document.querySelector('.nav-tools')"):
                expect("navigation open", ab("click", trigger).get("success"), "All tools did not open")
            end = time.time() + 2
            while time.time() < end and not js("!!document.querySelector('.nav-tools')"):
                time.sleep(0.1)
            if js("!!document.querySelector('.nav-tools')"):
                break
        wait_for("!!document.querySelector('.nav-tools')")
        expect("expanded tools trigger", js("document.querySelector(%s).matches('.expanded[aria-expanded=true]')" % jq(trigger)), "open menu lost its trigger state")
    def pinned():
        return js("JSON.parse(localStorage.getItem('piper.navigation.pins') || '{}').pins ?? []")
    for width in widths:
        CTX.update(preset="all", width=width)
        load_preset("all")
        js("localStorage.removeItem('piper.navigation.pins')")
        reload()
        wait_for("!!document.querySelector(%s)" % jq(trigger))
        ab("set", "viewport", str(width), str(HEIGHT.get(width, 1080)))
        # the rail renders before /api/state brings the modules (CI: the second width read it too early) - wait for it
        expect("default navigation", ab("wait", "--fn", "!!document.querySelector('#actbar [aria-label=Database]') && !!document.querySelector('#actbar [aria-label=\"Host shells\"]') && !document.querySelector('#actbar [aria-label=Usage]')").get("success"), "default pins differ from Database + Host shells")
        # F01 (9.64): the folded queue's plan limits (.qm-limits) sit by the bell, between All tools and Settings
        expect("overflow beside settings", js("(() => {const all=[...document.querySelector('.ab-foot').children], f=all.filter(e=>!e.matches('.qm-limits')), l=all.findIndex(e=>e.matches('.qm-limits')); return f.map(e=>e.getAttribute('aria-label')).join('|')==='All tools|Settings|Recent alerts' && (l < 0 || l === 1) && f[0].getBoundingClientRect().top > innerHeight/2})()"), "overflow is not at the bottom above Settings")
        menu()
        expect("separate controls", js("!document.querySelector('.nav-tools button button') && document.querySelectorAll('.nav-tools .msecondary').length >= 7"), "pin is nested or a tool is missing")
        scan("navigation all tools")
        shot("navigation-all-tools")
        ab("click", pin("audit"))
        wait_for("!!document.querySelector('#actbar [aria-label=Audit]')")
        expect("pin keeps menu", js("!!document.querySelector('.nav-tools') && document.activeElement.getAttribute('aria-label')==='Unpin Audit'"), "pin closed the menu or lost focus")
        settle(2)
        expect("pin survives poll", js("!!document.querySelector('.nav-tools')"), "poll closed the tools picker")
        ab("click", pin("db"))
        # An unavailable Dev stacks tool retains its default pin; unpinning Database must not erase it.
        expect("pin persists", pinned() == ["inbox", "host", "audit", "stacks", "notes", "lines"], "wrong saved pins/order: %r" % pinned())
        ab("press", "Escape")
        expect("escape focus", js("!document.querySelector('.nav-tools') && document.activeElement.getAttribute('aria-label')==='All tools' && document.activeElement.getAttribute('aria-expanded')==='false'"), "Escape did not restore trigger focus")
        reload()
        wait_for("!!document.querySelector('#actbar [aria-label=Audit]')")
        expect("reload pins", not js("!!document.querySelector('#actbar [aria-label=Database]')"), "reload restored an unpinned tool")
        # Real same-origin tab: the browser emits storage events to the other document.
        ab("tab", "new", "--label", "navigation-peer", BASE + "/")
        wait_for("!!document.querySelector('#actbar [aria-label=Audit]')")
        menu(); ab("click", pin("usage")); ab("press", "Escape")
        ab("tab", "t1")
        wait_for("!!document.querySelector('#actbar [aria-label=Usage]')")
        menu(); ab("click", pin("usage")); ab("press", "Escape")
        ab("tab", "navigation-peer")
        wait_for("!document.querySelector('#actbar [aria-label=Usage]')")
        ab("tab", "close", "navigation-peer")
        ab("tab", "t1")
        menu()
        ab("press", "a"); ab("press", "u"); ab("press", "d")
        expect("tools search", js("document.querySelectorAll('.nav-tools button:not(.msecondary)').length===1 && document.activeElement.dataset.menuId==='audit'"), "speed search did not filter Audit")
        ab("press", "ArrowRight")
        expect("keyboard pin column", js("document.activeElement.classList.contains('msecondary')"), "Right did not focus pin")
        ab("press", "Space")
        expect("keyboard unpin", "audit" not in pinned() and js("document.activeElement.getAttribute('aria-label')==='Pin Audit'"), "Space did not unpin a filtered tool")
        ab("press", "ArrowLeft"); ab("press", "Enter")
        wait_for("JSON.parse(localStorage.getItem('piper.last')).view==='audit'")
        expect("hidden active destination", js("document.querySelector(%s).getAttribute('aria-pressed')==='true' && !document.querySelector('.nav-tools')" % jq(trigger)), "hidden Audit did not light All tools")
        menu()
        ab("click", pin("db"))
        api("/api/features", {"modules": {"db": False}, "onboarded": True})
        wait_for("!document.querySelector('#actbar [aria-label=Database]') && !document.querySelector('.nav-tools [data-menu-id=db]')")
        expect("disabled pin retained", "db" in pinned(), "module disable erased the pin")
        api("/api/features", {"modules": {"db": True}, "onboarded": True})
        wait_for("!!document.querySelector('#actbar [aria-label=Database]') && !!document.querySelector('.nav-tools [data-menu-id=db]')")
        ab("press", "Escape")
        # Storage events use the same path as another tab; reload separately checks durable storage.
        js("localStorage.setItem('piper.navigation.pins',JSON.stringify({pins:[]})); window.dispatchEvent(new StorageEvent('storage',{key:'piper.navigation.pins'}))")
        expect("empty pin set", js("!document.querySelector('.ab-main [aria-label=Database]') && !document.querySelector('.ab-main [aria-label=\"Host shells\"]')"), "empty choice reverted to defaults")
        menu()
        ab("click", tool("host"))
        wait_for("JSON.parse(localStorage.getItem('piper.last')).view==='host'")
        expect("hidden host danger", js("document.querySelector(%s).matches('.host.on')" % jq(trigger)), "hidden host lost its danger indication")
        # Walk every tool's real action. External stacks is intercepted at the browser launch boundary.
        for tool_id, target in [("db", "db"), ("usage", "usage"), ("time", "timesheet"), ("audit", "audit"), ("prod", "prod")]:
            menu()
            expect("navigation " + tool_id, ab("click", tool(tool_id)).get("success"), "destination missing")
            wait_for("JSON.parse(localStorage.getItem('piper.last')).view===%s" % jq(target))
            expect("navigation active " + tool_id, js("document.querySelector(%s).getAttribute('aria-pressed')==='true'" % jq(trigger)), "hidden destination is not selected")
        menu(); ab("click", tool("keys"))
        expect("keys destination", overlay_open(), "Keys did not open shortcuts")
        close_overlay()
        # Give both hidden alert sources fixed counts, independent of earlier Inbox scenarios.
        # Never open a real dashboard.
        js(r"""(() => {const real=window.fetch.bind(window); window.__navRestore=()=>{window.fetch=real};
          window.__navBadge=7; window.__navStack=true;
          window.__PIPER__.dashboardUrl=window.__PIPER__.dashboardUrl||'http://127.0.0.1:9/stacks';   /* an extension's provider page */
          window.fetch=async(input,init)=>{if(new URL(String(input),location.href).pathname!=='/api/state')return real(input,init);
          const headers=new Headers(init?.headers);headers.delete('If-None-Match');
          const r=await real(input,{...init,headers}),s=await r.json();s.prod={...s.prod,on:true,new:window.__navBadge};
          s.inbox={...s.inbox,new:2};s.stack_up=window.__navStack;
          s.features={...s.features,modules:{...s.features?.modules,stack:true}};   /* the stack module comes from an extension (9.150) */
          return new Response(JSON.stringify(s),{status:200,headers:{'Content-Type':'application/json'}})};})()""")
        wait_for("document.querySelector(%s+' .ab-badge')?.textContent==='9'" % jq(trigger))
        menu()
        wait_for("!!document.querySelector(%s)" % jq(tool("stacks")))
        js("window.__navOpen=window.open; window.__navOpened=null; window.open=(...args)=>{window.__navOpened=args; return null}")
        ab("click", tool("stacks"))
        expect("stacks destination", js("window.__navOpened?.[0]===window.__PIPER__.dashboardUrl && window.__navOpened?.[1]==='dev-stacks' && window.__navOpened?.[2]==='noopener'"), "Dev stacks did not open the configured dashboard safely")
        js("window.open=window.__navOpen")
        menu(); ab("click", pin("stacks"))
        expect("pinned stacks link", js("(()=>{const a=document.querySelector('#actbar a[aria-label=\"Dev stacks\"]');return a?.target==='dev-stacks'&&a.rel==='noopener'&&a.href===window.__PIPER__.dashboardUrl})()"), "pinned dashboard link lost its target or URL")
        js("window.__navStack=false")
        wait_for("!document.querySelector('#actbar [aria-label=\"Dev stacks\"]') && !document.querySelector('.nav-tools [data-menu-id=stacks]')")
        expect("unavailable stacks pin retained", "stacks" in pinned(), "stack availability erased the pin")
        js("window.__navStack=true")
        wait_for("!!document.querySelector('#actbar [aria-label=\"Dev stacks\"]')")
        ab("click", pin("prod"))
        wait_for("document.querySelector(%s+' .ab-badge')?.textContent==='2' && document.querySelector('#actbar [aria-label=Production] .ab-badge')?.textContent==='7'" % jq(trigger))
        ab("press", "Escape")
        menu(); ab("click", trigger)
        expect("second click closes", not js("!!document.querySelector('.nav-tools')"), "second click left menu open")
        menu(); ab("click", "#actbar .ab-brand")
        expect("outside closes", not js("!!document.querySelector('.nav-tools')"), "outside click left menu open")
        menu(); ab("click", '#actbar button[aria-label="Settings"]')
        wait_for("JSON.parse(localStorage.getItem('piper.last')).view==='settings'")
        expect("outside navigation closes", not js("!!document.querySelector('.nav-tools')"), "Settings click left menu open")
        menu(); ab("click", '#actbar button[aria-label="Overview"]')
        wait_for("JSON.parse(localStorage.getItem('piper.last')).view==='term'")
        # Pin every available destination and ensure fixed utilities remain reachable in a short viewport.
        menu()
        ids = js("[...document.querySelectorAll('.nav-tools .msecondary[aria-checked=false]')].map(e=>e.dataset.menuId)") or []
        for tool_id in ids:
            ab("click", pin(tool_id))
        ab("press", "Escape")
        # Touch terminals apply visualViewport.height on its asynchronous resize event. A browser viewport
        # command may return while the shell still has its old height, when the rail cannot scroll yet.
        # The workspace header now shares that height with #app; neither may overlap or escape the viewport.
        for short_width in (320, 390):
            ab("set", "viewport", str(short_width), "480")
            wait_for("(()=>{const bar=document.querySelector('#winbar').getBoundingClientRect(),app=document.querySelector('#app').getBoundingClientRect();return Math.abs(bar.top)<1 && bar.height>0 && Math.abs(app.top-bar.bottom)<1 && Math.abs(app.bottom-(window.visualViewport?.height ?? innerHeight))<1})()")
        js("document.querySelector('.ab-main').scrollTop=999; window.__navScroll=document.querySelector('.ab-main').scrollTop")
        expect("short rail scroll fixture", js("window.__navScroll>0"), "all pinned tools must overflow before testing scroll preservation")
        js("window.__navBadge=8")
        wait_for("document.querySelector('#actbar [aria-label=Production] .ab-badge')?.textContent==='8'")
        expect("poll preserves rail scroll", js("window.__navScroll>0 && document.querySelector('.ab-main').scrollTop===window.__navScroll"), "badge update reset the scrolled pins")
        utilities = js("""[...document.querySelectorAll('.ab-foot button')].filter(e=>e.getClientRects().length).map(e=>{
          const r=e.getBoundingClientRect(), hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
          return {label:e.getAttribute('aria-label'), reachable:r.top>=0&&r.bottom<=innerHeight&&e.contains(hit)};
        })""")
        expect("short rail utility reach", {"All tools", "Settings", "Recent alerts"} <= {u["label"] for u in utilities}
               and all(u["reachable"] for u in utilities), "fixed utilities are unreachable with all pins: " + str(utilities))
        menu()
        expect("short popup bounds", js("(()=>{const r=document.querySelector('.nav-tools').getBoundingClientRect();return r.left>=0&&r.top>=0&&r.right<=innerWidth&&r.bottom<=innerHeight})()"), "tools popup outside short window")
        shot("navigation-short-all-pins")
        js("window.__navRestore()")
        ab("press", "Escape")
        ab("set", "viewport", str(width), str(HEIGHT.get(width, 1080)))
        js("localStorage.removeItem('piper.navigation.pins'); window.dispatchEvent(new StorageEvent('storage',{key:'piper.navigation.pins'}))")
        palette_run(DEMO_TITLE)
        menu()
        js("import('/piper/dist/theme.js').then(m=>m.applyTheme(window.__PIPER__?.themes,'light'))")
        settle(); scan("navigation light"); shot("navigation-light")
        js("import('/piper/dist/theme.js').then(m=>m.applyTheme(window.__PIPER__?.themes,'dark'))")
        ab("press", "Escape")
        palette_run(DEMO_TITLE)
        whole_queue(True)
        scan("navigation default"); shot("navigation-default")


def overview_toggle() -> None:
    palette_run(DEMO_TITLE)
    grid(False)
    palette_run("Queue")   # F18 (9.79): the four "Queue: …" rows are one, its run = the whole queue
    icon = '#actbar button[aria-label="Overview"]'
    expect("overview active", js("document.querySelector(%s).getAttribute('aria-pressed') === 'true'" % jq(icon)), "Overview not active")
    shot("overview-expanded")
    expect("overview collapse click", ab("click", icon).get("success"), "icon click failed")
    settle()
    expect("overview collapsed", js("document.body.classList.contains('queue-mini') && !document.body.classList.contains('no-queue') && document.querySelector(%s).getAttribute('aria-pressed') === 'false'" % jq(icon)), "active Overview did not fold to the session strip")
    scan("overview collapsed")
    shot("overview-collapsed")
    expect("overview reopen click", ab("click", icon).get("success"), "icon click failed")
    settle()
    expect("overview reopened", js("!document.body.classList.contains('queue-mini') && !document.body.classList.contains('no-queue') && document.querySelector(%s).getAttribute('aria-pressed') === 'true'" % jq(icon)), "Overview did not reopen the whole queue")
    palette_run("Queue")   # F18 (9.79): the four "Queue: …" rows are one, its run = the whole queue
    expect("overview palette stays expanded", js("!document.body.classList.contains('queue-mini')"), "palette folded the queue")
    scan("overview reopened")
    mods = api("/api/state")["features"]["modules"]
    sources = [("Project files", "files"), ("Conversation", "convo"), ("Settings", "settings")]
    if mods.get("db"):
        sources.append(("Database", "db"))
    if mods.get("gitlab") or mods.get("github"):
        forge = forge_name(api("/api/state").get("inbox"))
        sources.append(("Inbox" if forge == "Inbox" else forge + " inbox", "gitlab"))
    if mods.get("grid"):
        sources.append((None, "grid"))
    for label, source in sources:
        grid_on = "document.querySelector('#main .body').classList.contains('grid')"
        # the palette's Grid row can miss right after another view (seen at 1024 px): retry once, then the grid must show
        opened = palette_run(label) and view() == source if label else (grid(True) and js(grid_on)) or (grid(True) and js(grid_on))
        expect("overview source " + source, opened, "source view did not open")
        returns_before_unfolding = js("document.querySelector(%s).title.includes('click again')" % jq(icon))
        expect("overview return click " + source, ab("click", icon).get("success"), "icon click failed")
        settle()
        if returns_before_unfolding:
            expect("overview returns before unfolding " + source,
                   view() == "term" and js("document.querySelector(%s).getAttribute('aria-pressed') === 'false'" % jq(icon)),
                   "Overview should return to the session before expanding the queue")
            expect("overview unfold click " + source, ab("click", icon).get("success"), "icon click failed")
            settle()
        expect("overview return " + source, view() == "term" and js("document.querySelector(%s).getAttribute('aria-pressed') === 'true'" % jq(icon)), "Overview did not return to the session with the whole queue")
        if source == "grid":
            expect("overview opens the queue beside the grid", js(grid_on), "Overview turned the grid off")
        expect("overview selected session " + source, js("JSON.parse(localStorage.getItem('piper.last')).active") == DEMO_SID, "Overview changed the selected session")
        expect("overview collapse after " + source, ab("click", icon).get("success"), "second click failed")
        settle()
        expect("overview folded after " + source, view() == "term" and js("document.body.classList.contains('queue-mini')"), "second click did not fold the queue")
        if source == "grid":
            expect("overview keeps the grid", js(grid_on), "Overview turned the grid off")
        scan("overview return and fold " + source)
        shot("overview-return-and-fold-" + source)
    # ends in the strip, as the walk found it (a whole queue left open hid later checks' state, e.g. phone 390)


def settings_redesign(widths) -> None:
    """Exercise real settings without changing the user's Piper home or configuration."""
    load_preset("all")
    expect("settings opens", palette_run("Settings"), "Settings did not open")
    # Decline the fixture's agent-start request so it does not cover settings screenshots.
    click_start('#pending button', 'Deny')
    for width in widths:
        CTX.update(preset="settings-A", width=width)
        ab("set", "viewport", str(width), str(HEIGHT.get(width, 900)))
        for theme in ("dark", "light"):
            api('/api/settings', {"section": "interface", "values": {"theme": theme}})
            reload()
            settle()
            palette_run('Settings')
            if js("document.querySelector('.st-gfold')?.getAttribute('aria-expanded') === 'false'"):
                click('.st-gfold')
            ids = js("[...document.querySelectorAll('[data-nav]')].map(e=>e.dataset.nav)")
            for sid in ids:
                click('[data-nav="%s"]' % sid)
                if sid == 'review':
                    expect('settings review help', js("document.querySelector('.st-sec').textContent.includes('Numbers 1–9 toggle actions')"),
                           'the full-width review editor lost its keyboard instructions')
                scan("settings A %s %s" % (sid, theme))
                if sid in ("sessions", "security", "projects", "databases"):
                    shot("settings-A-%s-%s" % (sid, theme))
    click('[data-nav="sessions"]')
    expect("settings groups", js("[...document.querySelectorAll('.st-fieldgroup h3')].some(e=>e.textContent==='Tools')"), "missing Tools heading")
    ab("fill", "#st-sessions-language", "Settings regression")
    ab("fill", "#st-sessions-max_sessions", "999")
    expect("settings validation", js("document.querySelector('.st-save').disabled && document.querySelector('#st-sessions-max_sessions').getAttribute('aria-invalid')==='true'"), "invalid input was saveable")
    click('[data-nav="interface"]')
    click('[data-nav="sessions"]')
    expect("settings retained draft", js("document.querySelector('#st-sessions-language').value==='Settings regression'"), "navigation discarded draft")
    click('.st-undo')
    expect("settings discard", js("document.querySelector('.st-savebar').hidden && !document.querySelector('.st-field.modified')"), "discard kept dirty markers")
    ab("fill", ".st-search", "maximum number of active")
    expect("settings new copy search", js("!!document.querySelector('#st-sessions-max_sessions')"), "visible explanation not searchable")
    ab("fill", ".st-search", "no-such-setting-123")
    expect("settings empty search", click('.st-found button', 'Clear search'), "missing clear-search action")
    click('[data-nav="sessions"]')
    ab("fill", "#st-sessions-language", "Settings regression")
    expect("settings editor above save bar", js("document.querySelector('#st-sessions-language').getBoundingClientRect().bottom <= document.querySelector('.st-savebar').getBoundingClientRect().top"),
           "the save bar covers the focused input after the first edit")
    shot('settings-A-unsaved')
    click('.st-save')
    expect("settings saved", js("document.querySelector('.st-savebar').hidden && !!document.querySelector('.st-note')"), "save did not finish")
    saved = next(s for s in api('/api/settings')['sections'] if s['id'] == 'sessions')
    expect("settings persisted", any(f['key'] == 'language' and f.get('value') == 'Settings regression' for f in saved['fields']), "API did not persist language")
    shot('settings-A-saved')

    # Match the dark design board for runtime state screenshots.
    api('/api/settings', {'section': 'interface', 'values': {'theme': 'dark'}})
    reload()
    palette_run('Settings')
    click('[data-nav="sessions"]')
    runtime = '#st-sessions-advisor_runtime'
    expect('global runtime defaults to Hole', js("document.querySelector(%s)?.value === 'hole'" % jq(runtime)), 'Global agent default is not Hole')
    expect('global runtime group', js("document.querySelector('[data-field=advisor_runtime]').closest('.st-fieldgroup').querySelector('h3').textContent === 'Global agent'"), 'runtime is outside Global agent group')
    js("document.querySelector(%s).scrollIntoView({block:'center'})" % jq(runtime))
    shot('global-agent-runtime-hole')
    ab('select', runtime, 'direct')
    expect('global runtime explains Direct', js("document.querySelector('[data-field=advisor_runtime]').textContent.includes('No Hole filesystem or network isolation.')"), 'Direct isolation explanation missing')
    shot('global-agent-runtime-direct-draft')
    click('.st-save')
    expect('global runtime warning', ab('wait', '--fn', "document.querySelector('#overlay')?.textContent.includes('Weakening the isolation')").get('success'), 'Direct saved without an isolation warning')
    shot('global-agent-runtime-confirm')
    click_start('#overlay button', 'Cancel')
    saved_runtime = lambda: next(f['value'] for s in api('/api/settings')['sections'] if s['id'] == 'sessions' for f in s['fields'] if f['key'] == 'advisor_runtime')
    def runtime_saved(value):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if saved_runtime() == value:
                return True
            time.sleep(0.05)
        return False
    expect('global runtime cancel preserves Hole', saved_runtime() == 'hole', 'cancel changed the stored runtime')
    click('.st-save')
    ab('wait', '--fn', "!!document.querySelector('#overlay .st-ack input')")
    click('#overlay .st-ack input')
    click_start('#overlay button', 'Save anyway')
    expect('global runtime saves Direct', runtime_saved('direct'), 'confirmed Direct was not persisted')
    reload()
    palette_run('Settings')
    click('[data-nav="sessions"]')
    expect('global runtime survives reload', js("document.querySelector(%s)?.value === 'direct'" % jq(runtime)), 'reload lost Direct')
    js("document.querySelector(%s).scrollIntoView({block:'center'})" % jq(runtime))
    shot('global-agent-runtime-direct-saved')
    click('[data-field="advisor_runtime"] .st-reset')
    click('.st-save')
    expect('global runtime reset to Hole', runtime_saved('hole'), 'reset did not restore Hole')
    sec = next((s for s in api('/api/settings')['sections'] if s['id'] == 'security'), None)
    if sec:
        f = sec['fields'][0]
        api('/api/settings', {'section': 'security', 'values': {'security': f['presets']['guarded']}, 'security_profile': 'guarded'})
        reload()
        palette_run('Settings')
        click('[data-nav="sessions"]')
        expect('global runtime Strict blocks Direct', js("document.querySelector(%s + ' option[value=direct]').disabled && document.querySelector('[data-field=advisor_runtime]').textContent.includes('Strict security blocks Direct.')" % jq(runtime)), 'Strict permits Direct in Settings')
        js("document.querySelector(%s).scrollIntoView({block:'center'})" % jq(runtime))
        shot('global-agent-runtime-strict')


def servers_remote(widths):
    """Actual piperd/API and browser, with an explicitly fake SSH transport (no real server)."""
    if not SERVE_WORK:
        raise RuntimeError("Servers scenario requires its own serve.py fixture")
    from pathlib import Path
    config = dict(work=SERVE_WORK, base=BASE, token=TOKEN)
    ssh = Path(SERVE_WORK, 'bin', 'ssh')
    old = ssh.read_bytes() if ssh.exists() else None
    offline = Path(SERVE_WORK, 'ssh-offline')
    local_approval = Path(SERVE_WORK, 'ssh-local-approval')
    ssh.write_text('#!' + sys.executable + '\n' + """
import base64,io,json,sys,tarfile,time,urllib.request
from pathlib import Path
C = """ + repr(config) + """
if '-N' in sys.argv: sys.exit(255)  # provider tunnel is deliberately unavailable in this GUI fixture
if Path(C['work'],'ssh-offline').exists(): sys.exit(255)
r=json.load(sys.stdin)
def reply(value):
    value['_peer_identity']='f'*32
    print(json.dumps(value))
with Path(C['work'],'ssh-calls.jsonl').open('a') as f: f.write(json.dumps({'op':r['op'],'mode':r['mode']})+'\\n')
if r['op'] in ('probe','setup_status'):
    mismatch=Path(C['work'],'ssh-root-mismatch').exists()
    status=dict(service_installed=Path(C['work'],'ssh-service-installed').exists(),service_running=Path(C['work'],'ssh-service-installed').exists(),project_root_matches=not mismatch,requested_project_root=r['project_path'],service_project_root='/old/projects' if mismatch else r['project_path'],systemd=True,linger=Path(C['work'],'ssh-linger').exists(),tmux=True,claude=True,codex=True,platform='linux')
    if r['op']=='setup_status':
        bundle=Path(C['work'],'ssh-bundle-sha')
        ext=Path(C['work'],'ssh-extension-snapshot.json')
        status.update(home='/home/server',state='/home/server/.piper-server',python=[3,12,0],
            bundle_sha=bundle.read_text() if bundle.exists() else None,
            docker=dict(present=False,usable=False),hole=dict(present=False,current=False),
            git_key=dict(public_key='ssh-ed25519 '+'A'*68+' piper-fixture'),
            agent_login=dict(claude='ok',codex='unknown'),projects=[],project_origins={})
        status.update(json.loads(ext.read_text()) if ext.exists() else dict(extensions=[],extensions_sha=None))
    reply(status)
elif r['op']=='install':
    if Path(C['work'],'ssh-root-active').exists():
        reply(dict(error="Can't update yet: 2 server sessions are active. Stop them, then try Update service again. No configuration was changed.",not_executed=True));sys.exit(0)
    time.sleep(2)
    Path(C['work'],'ssh-root-mismatch').unlink(missing_ok=True)
    Path(C['work'],'ssh-service-installed').touch()
    Path(C['work'],'ssh-bundle-sha').write_text(r.get('sha',''))
    if Path(C['work'],'ssh-install-unknown').exists(): sys.exit(255)
    reply(dict(service_installed=True,autonomous_after_logout=False,notice='Fixture service installed; lingering is not enabled.'))
elif r['op']=='sync_extensions':
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(r['archive'])),mode='r:gz') as archive:
        names=[json.load(archive.extractfile(member))['name'] for member in archive.getmembers() if member.name.endswith('/piper-extension.json')]
    Path(C['work'],'ssh-extension-snapshot.json').write_text(json.dumps(dict(extensions=names,extensions_sha=r['sha'])))
    reply(dict(sha=r['sha'],extensions=names))
elif r['op']=='enable_linger':
    Path(C['work'],'ssh-linger').touch()
    reply(dict(linger=True))
elif r['op']=='git_access': reply(dict(access={url:'setup' for url in r['urls']}))
elif r['op']=='configuration_manifest': reply(dict(files={},previous={},left_out=[],revision='fixture'))
elif r['op']=='secrets_status': reply(dict(secrets=[]))
elif r['op']=='run_requirement': reply(dict(returncode=0))
elif r['op']=='clone_project': reply(dict(path=r['project_path'].rstrip('/')+'/'+r['relative_path']))
elif r['op']=='provider': reply({})
else:
    req=urllib.request.Request(C['base']+r['path'],data=base64.b64decode(r['body']) if r['method']=='POST' else None,method=r['method'],headers={'Authorization':'Bearer '+C['token'],'Content-Type':r['ctype']})
    with urllib.request.urlopen(req,timeout=20) as response:
        raw=response.read()
        if r['path']=='/api/state':
            data=json.loads(raw)
            data['features']['modules']['codex']=False
            if Path(C['work'],'ssh-saved-codex').exists(): data['project_session_defaults']={'grp/demo':{'agent':'codex','opts':[]}}
            data['agent_availability']={name:not Path(C['work'],'ssh-missing-'+name).exists() for name in ('claude','codex')}
            if Path(C['work'],'ssh-agents-unknown').exists(): data.pop('agent_availability')
            if r['mode']=='ssh':
                for session in data['sessions']: session['process_only']=True; session['runtime']='direct'
            if Path(C['work'],'ssh-local-approval').exists():
                data['features']['modules'].update(http=False,db=False)
                data['pending']=[dict(id='local-approval-fixture',session=data['sessions'][0]['id'],
                    title='Local tools · Notebook fixture',kind='http_host',local_provider=True,
                    summary='notebook.http',payload=dict(file='notebook.http',env='dev',hosts=['127.0.0.1']))]
            raw=json.dumps(data).encode()
        reply(dict(status=response.status,ctype=response.headers.get('Content-Type','application/json'),body=base64.b64encode(raw).decode()))
""")
    ssh.chmod(0o700)
    local_url = BASE + '/#token=' + TOKEN
    server_id = ''
    ssh_id = 'ssh-fixture'
    installed = Path(SERVE_WORK, 'ssh-service-installed')
    unknown_install = Path(SERVE_WORK, 'ssh-install-unknown')
    def install_calls():
        calls = Path(SERVE_WORK, 'ssh-calls.jsonl')
        return sum(json.loads(line)['op'] == 'install' for line in calls.read_text().splitlines()) if calls.exists() else 0
    def choose_host(label):
        expect('Host picker', click('.wk-host'), 'host picker missing')
        expect('Choose '+label, click_start('[role^="menuitem"]',label), 'host option missing')
        ab('wait','--fn',"!document.querySelector('.wk-host-status')?.textContent.includes('Loading')")
    def choose_project(key):
        click('#new-session-project')
        expect('Choose project',click('[data-project='+jq(key)+']'),'target project missing')
    def discard_launcher():
        # This scenario deliberately leaves a task draft. Cancel now asks once before discarding it;
        # finish that interaction before the next viewport; its hint must close with its owner.
        expect('Draft Cancel',click('.wk-foot button','Cancel'),'launcher Cancel missing')
        hint = "[...document.querySelectorAll('#toasts .toast')].find(t=>t.textContent.includes('The unfinished task or images will be discarded'))"
        expect('Draft discard confirmation',js("!!document.querySelector('.wk-form') && !!("+hint+")"),'first Cancel did not retain the unfinished draft and explain discard')
        expect('Draft discard',click('.wk-foot button','Cancel'),'second Cancel missing')
        expect('Draft closed',not overlay_open(),'confirmed discard left the launcher open')
        expect('Discard hint closed with launcher',js("!("+hint+")"),'confirmed discard left its hint over the next viewport')
    try:
        load_preset('all')
        click_start('#pending button','Deny')
        expect('Native Servers settings',palette_run('Server settings…'),'settings command missing')
        ab('wait','--fn',"document.querySelector('.server-empty')")
        scan('servers-empty');shot('servers-empty')
        expect('No Machines navigation',js("!document.querySelector('.ab-machine,#machine-context,.machine-dialog')"),'old global machine mode survived')
        expect('Add server',click('.server-empty button'),'empty state missing')
        for field,value in [('label','Build box'),('host','fixture.example.test'),('project_path','/srv/projects')]:
            ab('fill','#server-'+field,value)
        for width in dict.fromkeys([*widths,390]):
            CTX.update(preset='servers',width=width)
            ab('set','viewport',str(width),'1000' if width>600 else '900','2')
            js('document.activeElement.blur()')
            geometry=js("""(() => { const root=document.querySelector('.server-settings').getBoundingClientRect();
              return Object.fromEntries(['.server-crumb','.server-back','.server-title','.server-group','.server-field','.server-levels','.server-levels .sc-level','.server-fixed','.server-more'].map(sel=>{const b=document.querySelector(sel).getBoundingClientRect();return [sel,{x:b.x-root.x,y:b.y-root.y,w:b.width,h:b.height}];})); })()""")
            with open(os.path.join(OUT,f'server-new-{width}-metrics.json'),'w') as f: json.dump(geometry,f,indent=2)
            expect('Native Piper font in Servers',js("getComputedStyle(document.querySelector('#server-label')).fontFamily===getComputedStyle(document.body).fontFamily"),'server editor introduces its own font')
            expect('Claude R3 order',geometry['.server-group']['y']>geometry['.server-title']['y'] and geometry['.server-field']['y']>geometry['.server-group']['y'] and geometry['.server-levels']['y']>geometry['.server-field']['y'] and geometry['.server-more']['y']>geometry['.server-levels']['y'],'server editor hierarchy differs from Pen')
            expect('Recommended badge',js("!!document.querySelector('.server-mode-title>.server-recommended')"),'service recommendation must be a separate badge')
            scan('server-new');shot('server-new')
        ab('set','viewport',str(widths[0]),'1080')
        expect('Install only after probe',js("!document.querySelector('.server-setup')"),'unchecked target offers installation')
        expect('Add and connect',click('.server-settings .st-save'),'cannot save server')
        ab('wait','--fn',"document.querySelector('.server-status')?.textContent.includes('not installed yet')")
        server_id=api('/api/environments')['environments'][0]['id']
        expect('Probe never installs the service',install_calls()==0,'adding and probing the server mutated its service')
        expect('Unconfigured logout persistence is honest',api('/api/environments/'+server_id+'/probe',{}).get('linger') is False,'probe fabricated logout persistence for the unconfigured fixture')
        expect('Saved identity fixed',js("document.querySelector('#server-host').readOnly && document.querySelector('#server-project_path').readOnly && !document.querySelector('.server-levels')"),'saved transport identity can be edited')
        for width in dict.fromkeys([*widths,390]):
            CTX.update(preset='servers',width=width)
            ab('set','viewport',str(width),'1000' if width>600 else '900','2')
            js('document.activeElement.blur()')
            if width<=600:
                expect('Narrow status dot stays with its label',js("(() => {const dot=document.querySelector('.server-status .server-dot').getBoundingClientRect(),label=document.querySelector('.server-status .mut'),r=label.getBoundingClientRect();return dot.top>=r.top && dot.top<r.top+parseFloat(getComputedStyle(label).lineHeight);})()"),'status dot wraps onto an empty line above its label')
            scan('server-install-offer');shot('server-install-offer')
        CTX.update(preset='servers',width=widths[0])
        ab('set','viewport',str(widths[0]),'1080')
        # The lost-install reconciliation checks every service prerequisite read-only. Model a
        # server whose administrator enabled lingering before installation, rather than claiming
        # an unconfigured service is current. Lingering repair has its own backend regressions.
        Path(SERVE_WORK, 'ssh-linger').touch()
        unknown_install.touch()
        expect('Install offered after successful probe',click('.server-setup-header button','Set up server'),'missing service cannot be set up')
        ab('wait','--fn',"document.querySelector('[data-setup-step=service][aria-current=step]')")
        expect('Install progress',js("!!document.querySelector('.server-setup-progress[role=status] .spinner') && document.querySelector('.server-setup-header button').disabled"),'durable service progress missing or duplicate setup enabled')
        shot('server-install-progress')
        ab('wait','--fn',"document.querySelector('.server-setup-header button')?.textContent==='Check result'")
        unknown = api('/api/environments/'+server_id+'/setup')
        expect('Unknown install cannot be repeated',unknown.get('unknown',{}).get('step')=='service' and js("[...document.querySelectorAll('.server-setup-header button,[data-setup-step=service] button')].every(b=>b.textContent==='Check result')"),'unknown outcome offers a duplicate setup instead of reconciliation')
        expect('Unknown write sent once',install_calls()==1,'lost answer replayed the install')
        scan('server-install-unknown');shot('server-install-unknown')
        click('.server-setup-header button','Check result')
        ab('wait','--fn',"document.querySelector('[data-setup-step=service]')?.classList.contains('server-setup-row-ok')")
        expect('Reconcile does not reinstall',install_calls()==1 and not api('/api/environments/'+server_id+'/setup').get('unknown'),'reconciliation repeated installation or retained the unknown outcome')
        click('.server-status button','Test again')
        ab('wait','--fn',"document.querySelector('.server-status')?.textContent.includes('Connected · Piper service')")
        unknown_install.unlink()
        root_mismatch = Path(SERVE_WORK, 'ssh-root-mismatch')
        root_active = Path(SERVE_WORK, 'ssh-root-active')
        root_mismatch.touch()
        click('.server-status button','Test again')
        ab('wait','--fn',"document.querySelector('.server-status')?.textContent.includes('another projects folder')")
        expect('Root update explicit',install_calls()==1 and js("document.querySelector('.server-settings').textContent.includes('/old/projects') && document.querySelector('#server-project_path').value==='/srv/projects' && document.querySelector('.server-setup-header button').textContent==='Update server'"),'mismatch lost the running/requested roots or updated without an explicit action')
        for width in dict.fromkeys([*widths,390]):
            CTX.update(preset='servers',width=width)
            ab('set','viewport',str(width),'1000' if width>600 else '900','2')
            js("document.querySelector('.server-settings').scrollIntoView({block:'start'})")
            scan('server-root-mismatch');shot('server-root-mismatch')
        root_active.touch()
        click('.server-setup-header button','Update server')
        ab('wait','--fn',"document.querySelector('[data-setup-step=service]')?.textContent.includes('2 server sessions') && [...document.querySelectorAll('[data-setup-step=service] button')].some(b=>b.textContent==='Fix'&&!b.disabled)")
        expect('Known refusal keeps update available',not api('/api/environments/'+server_id+'/setup').get('unknown') and root_mismatch.exists() and js("[...document.querySelectorAll('[data-setup-step=service] button')].some(b=>b.textContent==='Fix'&&!b.disabled)"),'known refusal was mislabeled unknown, changed the root or hid explicit retry')
        for width in dict.fromkeys([*widths,390]):
            CTX.update(preset='servers',width=width)
            ab('set','viewport',str(width),'1000' if width>600 else '900','2')
            js("document.querySelector('.server-settings').scrollIntoView({block:'start'})")
            scan('server-root-active');shot('server-root-active')
        root_active.unlink()
        click('[data-setup-step=service] button','Fix')
        ab('wait','--fn',"document.querySelector('[data-setup-step=service]')?.classList.contains('server-setup-row-ok')")
        expect('Explicit retry updates service once',install_calls()==3 and not root_mismatch.exists(),'service retry was omitted or replayed')
        click('.server-status button','Test again')
        ab('wait','--fn',"document.querySelector('.server-status')?.textContent.includes('Connected · Piper service')")
        expect('Service uses setup facts',js("!!document.querySelector('[data-setup-step=agents]') && !document.querySelector('.server-capabilities')"),'service setup retained the obsolete probe capability panel')
        expect('Configured logout persistence is honest',api('/api/environments/'+server_id+'/probe',{}).get('linger') is True,'probe lost the configured logout persistence')
        for width in dict.fromkeys([*widths,390]):
            CTX.update(preset='servers',width=width)
            ab('set','viewport',str(width),'844' if width==390 else '1080')
            scan('server-editor');shot('server-editor')
            expect('Editor controls fit',js("[...document.querySelectorAll('.server-settings input,.server-settings button')].filter(e=>e.getBoundingClientRect().width).every(e=>e.getBoundingClientRect().right<=innerWidth)"),'server fields overflow viewport')
            click('.server-back')
            expect('Native list spacing',js("document.querySelector('.server-row').getBoundingClientRect().height>=60"),'compressed Settings row')
            scan('servers-list');shot('servers-list')
            click('.server-row')
        CTX.update(preset='servers',width=widths[0])
        ab('set','viewport',str(widths[0]),'1080')
        click('.server-providers summary')
        ab('fill','.server-provider-new input[aria-label="Project on Build box"]','grp/demo')
        expect('Mapping requires both projects',js("document.querySelector('.server-provider-add').disabled"),'empty local project accepted')
        ab('fill','.server-provider-new input[aria-label="Project on this computer"]','grp/demo')
        click('.server-provider-add')
        ab('wait','--fn',"document.querySelectorAll('.server-provider:not(.server-provider-new)').length===1")
        expect('Mapping immediate and status retained',js("document.querySelector('.server-providers').open && !document.querySelector('.server-settings .st-savebar:not([hidden])') && document.querySelector('.server-status').textContent.includes('Connected')"),'mapping dirtied form, closed disclosure or replaced connection status')
        for width in dict.fromkeys([*widths,390]):
            CTX.update(preset='servers',width=width)
            ab('set','viewport',str(width),'844' if width==390 else '1080')
            js("document.querySelector('.server-providers').scrollIntoView({block:'start'})")
            scan('server-local-tools');shot('server-local-tools')
        CTX.update(preset='servers',width=widths[0])
        ab('set','viewport',str(widths[0]),'1080')
        click('.server-provider:not(.server-provider-new) button')
        ab('wait','--fn',"document.querySelectorAll('.server-provider:not(.server-provider-new)').length===0")
        ab('fill','.server-provider-new input[aria-label="Project on Build box"]','grp/demo')
        ab('fill','.server-provider-new input[aria-label="Project on this computer"]','grp/demo')
        click('.server-provider-add')
        ab('wait','--fn',"document.querySelectorAll('.server-provider:not(.server-provider-new)').length===1")
        offline.touch()
        try:
            click('.server-provider:not(.server-provider-new) button')
            ab('wait','--fn',"!!document.querySelector('.server-providers [role=alert]') && !document.querySelector('.server-provider:not(.server-provider-new)')")
            expect('Offline revoke authoritative',not any(p['enabled'] for p in api('/api/environments')['providers']),'local grant remains enabled after failed remote delivery')
            expect('Offline revoke disclosure retained',js("document.querySelector('.server-providers').open && !document.querySelector('.server-settings .st-savebar:not([hidden])')"),'failed remote delivery hid the error or dirtied the form')
            # The outage is deliberate: consume only its exact expected responses, retaining JS/other HTTP errors.
            expect('Offline revoke not replayed',js("(() => { const s=window.__piperScan, expected='HTTP 502 POST /api/environments/provider'; const n=s.errors.filter(e=>e===expected).length; s.errors=s.errors.filter(e=>e!==expected); return n; })()") == 1,'revoke was replayed or did not exercise failed delivery')
            # Polls may finish during scan's settle: classify their deliberate failure at collection,
            # only on this offline screen. Any other endpoint/status/JS error still fails.
            scan('offline-revoke', expected_errors=('HTTP 502 GET /api/state',));shot('offline-revoke')
        finally:
            offline.unlink(missing_ok=True)
        api('/api/environments',dict(id=ssh_id,label='SSH fixture',host='ssh-fixture.example.test',project_path='/srv/projects',mode='ssh'))
        # Service setup replaces the former capability panel; the supported SSH-only panel
        # must still follow the host's live availability instead of retaining its last probe.
        reload()
        palette_run('Server settings…')
        expect('SSH settings',click_start('.server-row','SSH fixture'),'SSH-only settings row missing')
        click('.server-status button','Test again')
        ab('wait','--fn',"!!document.querySelector('.server-capabilities [data-agent-capability=codex]')")
        expect('SSH-only keeps capabilities without setup',js("!!document.querySelector('.server-capabilities')&&!document.querySelector('.server-setup')"),'SSH-only has service setup or lost its capability panel')
        missing_cap = Path(SERVE_WORK, 'ssh-missing-codex')
        missing_cap.touch()
        ab('wait','--fn',"document.querySelector('[data-agent-capability=codex]')?.classList.contains('mut')")
        expect('Settings live capability changes',js("document.querySelector('[data-agent-capability=codex]').classList.contains('mut')"),'SSH-only Settings kept a stale probe')
        missing_cap.unlink()
        ab('wait','--fn',"!document.querySelector('[data-agent-capability=codex]')?.classList.contains('mut')")
        CTX.update(preset='servers',width=widths[0])
        ab('set','viewport',str(widths[0]),'1080')
        # The same raw session ID on three hosts must coexist in the ordinary queue.
        remote_sid='piper-ref:'+server_id+':session:'+DEMO_SID
        remote_project='piper-ref:'+server_id+':project:grp%2Fdemo'
        ssh_project='piper-ref:'+ssh_id+':project:grp%2Fdemo'
        js("localStorage.setItem('piper.last',JSON.stringify({view:'term',active:"+jq(remote_sid)+"}))")
        reload()
        ab('wait','--fn',"document.querySelector('.dh-host')?.textContent.includes('Build box')")
        expect('Shared queue IDs',js("!!document.querySelector('.qi[data-sid='+CSS.escape("+jq(DEMO_SID)+")+']') && !!document.querySelector('.qi[data-sid='+CSS.escape("+jq(remote_sid)+")+']')"),'same session ids collided or one host is missing')
        if js("document.body.classList.contains('no-inspector')"): key('i')
        expect('Session host info',js("document.querySelector('#inspector').textContent.includes('fixture.example.test') && document.querySelector('#inspector').textContent.includes('Piper service')"),'session info lost host')
        expect('No serialized identity in labels',js("![...document.querySelectorAll('.qi-title,.qi-sub,.dt-header')].some(e=>e.textContent.includes('piper-ref:'))"),'internal reference exposed')
        shot('unified-queue-remote')
        expect('Remote Files tab',click('nav.tabs button','Files'),'remote Files missing')
        ab('wait','--fn',"document.querySelector('#main .pchip')?.getAttribute('aria-label')==='Project grp/demo – switch project'")
        # A poll can rebuild the Files header between focus and Enter (seen on the slower CI box): the key then
        # lands on a detached chip and no picker opens. Retry the keyboard open until the picker has its rows.
        for _ in range(3):
            ab('focus','#main .pchip')
            ab('press','Enter')
            deadline=time.time()+5
            while time.time()<deadline and not js("document.querySelectorAll('#overlay.open .pitem .name').length>0"):
                time.sleep(0.2)
            if js("document.querySelectorAll('#overlay.open .pitem .name').length>0"):
                break
        names=js("[...document.querySelectorAll('#overlay.open .pitem .name')].map(e=>e.textContent)")
        expected=[p['key'] for p in api('/api/state')['projects'] if p['exists']]
        expect('Files picker owned by host',len(names)==len(expected) and set(names)==set(expected),'remote Files mixed host projects or exposed serialized identities: %s vs %s'%(sorted(names),sorted(expected)))
        close_overlay()
        click('nav.tabs button','Terminal')
        expect('Remote host shell boundary', beside_menu() and js("[...document.querySelectorAll('.besidemenu .bitem')].some(b=>b.textContent.includes('Terminal')&&b.disabled&&b.title.includes('remote Piper'))"), 'linked remote session offered a local-only host-shell workspace')
        beside_close()
        for width in dict.fromkeys([*widths,390]):
            CTX.update(preset='servers',width=width)
            ab('set','viewport',str(width),'844' if width==390 else '1080')
            expect('New session',palette_run('New session…'),'launcher missing')
            missing_claude = Path(SERVE_WORK, 'ssh-missing-claude')
            missing_codex = Path(SERVE_WORK, 'ssh-missing-codex')
            missing_claude.touch()
            choose_host('Build box')
            choose_project(remote_project)
            ab('wait','--fn',"document.querySelector('.wk-agent [data-agent=codex]')?.getAttribute('aria-checked')==='true'")
            expect('Installed Codex ignores old remote module off',js("!document.querySelector('.wk-agent [data-agent=codex]').hidden && !document.querySelector('.wk-agent [data-agent=codex]').disabled && document.querySelector('.wk-agent [data-agent=claude]').disabled"),'remote capability not used')
            scan('only-codex'); shot('only-codex')
            ab('fill','#new-session-task','KEEP THIS TASK ACROSS HOSTS')
            missing_claude.unlink()
            ab('wait','--fn',"!document.querySelector('.wk-agent [data-agent=claude]').disabled")
            expect('Later install preserves chosen agent',js("document.querySelector('.wk-agent [data-agent=codex]').getAttribute('aria-checked')==='true' && document.querySelector('#new-session-task').value==='KEEP THIS TASK ACROSS HOSTS'"),'poll changed model or draft')
            click('.wk-agent button','Claude')
            missing_claude.touch()
            ab('wait','--fn',"document.querySelector('.wk-start').disabled && !document.querySelector('.wk-agent-note').classList.contains('hidden')")
            expect('Removed selected agent stays selected',js("document.querySelector('.wk-agent [data-agent=claude]').getAttribute('aria-checked')==='true' && document.querySelector('#new-session-task').value==='KEEP THIS TASK ACROSS HOSTS'"),'removed agent silently switched')
            scan('selected-agent-missing'); shot('selected-agent-missing')
            session_count = len(api('/api/state')['sessions'])
            js("document.querySelector('#new-session-task').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',code:'Enter',metaKey:/Mac/i.test(navigator.platform),ctrlKey:!/Mac/i.test(navigator.platform),bubbles:true,cancelable:true}))")
            expect('Missing agent keyboard start blocked', len(api('/api/state')['sessions']) == session_count and js("!!document.querySelector('.wk-form')"),'keyboard started a missing agent')
            missing_codex.touch()
            ab('wait','--fn',"document.querySelector('.wk-agent-status').textContent==='none installed'")
            expect('No CLI blocks launch',js("[...document.querySelectorAll('.wk-agent button')].every(b=>b.disabled) && document.querySelector('.wk-start').disabled"),'no-agent start remained available')
            scan('no-agents'); shot('no-agents')
            missing_claude.unlink(); missing_codex.unlink()
            ab('wait','--fn',"!document.querySelector('.wk-start').disabled && document.querySelector('.wk-agent-note').classList.contains('hidden')")
            unknown_agents = Path(SERVE_WORK, 'ssh-agents-unknown'); unknown_agents.touch()
            ab('wait','--fn',"document.querySelector('.wk-agent-status').textContent===''")
            expect('Legacy metadata is unknown, not missing',js("[...document.querySelectorAll('.wk-agent button')].every(b=>!b.disabled) && document.querySelector('.wk-agent-note').classList.contains('hidden')"),'unknown metadata disabled an installed agent')
            unknown_agents.unlink()
            click('.wk-agent button','Codex')
            choose_host('This computer')
            expect('Host resets project only',js("document.querySelector('#new-session-task').value==='KEEP THIS TASK ACROSS HOSTS' && document.querySelector('.wk-start').disabled && document.querySelector('#new-session-project-name').textContent==='Choose a project…'"),'switch lost task or kept a project from another host')
            choose_project('grp/demo')
            expect('Task survives choosing target project',js("document.querySelector('#new-session-task').value==='KEEP THIS TASK ACROSS HOSTS'"),'target project replaced the carried task')
            click('.wk-runtime button','Direct')
            expect('Local Direct hides Hole only',js("document.querySelector('.so-choices').classList.contains('hidden') && !document.querySelector('.so-native').classList.contains('hidden')"),'Direct offers Hole controls')
            scan('local-direct-start');shot('local-direct-start')
            click('.wk-host')
            scan('host-menu');shot('host-menu')
            ab('press','Escape')
            choose_host('Build box')
            choose_project(remote_project)
            click('.wk-runtime button','Hole')
            expect('Remote hides IntelliJ option visually',js("[...document.querySelectorAll('.so-choice')].filter(e=>e.textContent.includes('IntelliJ')).every(e=>getComputedStyle(e).display==='none')"),'notebook IntelliJ option is rendered on the remote host')
            scan('remote-hole-start');shot('remote-hole-start')
            expect('Narrow footer reachable',js("document.querySelector('.wk-foot').getBoundingClientRect().bottom<=innerHeight && document.documentElement.scrollWidth<=innerWidth"),'launcher overflow')
            choose_host('SSH fixture')
            choose_project(ssh_project)
            expect('SSH Direct only',js("""(() => {
              const direct=document.querySelector('.wk-direct-only'), worktree=document.querySelector('.where');
              return direct.getClientRects().length > 0 && worktree.getClientRects().length === 0 &&
                [...document.querySelectorAll('.wk-runtime button')].every(b=>b.hidden && b.disabled);
            })()"""),'SSH offers Hole or worktrees')
            scan('ssh-only-start');shot('ssh-only-start')
            missing_codex.touch()
            ab('wait','--fn',"document.querySelector('.wk-agent [data-agent=codex]').disabled")
            expect('SSH-only detects removal',js("document.querySelector('.wk-start').disabled && document.querySelector('.wk-agent [data-agent=codex]').getAttribute('aria-checked')==='true'"),'SSH mode retained a stale CLI')
            missing_codex.unlink()
            ab('wait','--fn',"!document.querySelector('.wk-start').disabled")
            discard_launcher()
        ab('set','viewport',str(widths[0]),'1080')
        unknown_agents = Path(SERVE_WORK, 'ssh-agents-unknown'); unknown_agents.touch()
        saved_codex = Path(SERVE_WORK, 'ssh-saved-codex')
        expect('Late defaults launcher',palette_run('New session…'),'launcher missing')
        choose_host('Build box'); choose_project(remote_project)
        ab('fill','#new-session-task','KEEP LATE DEFAULTS TASK')
        saved_codex.touch(); unknown_agents.unlink()
        ab('wait','--fn',"document.querySelector('.wk-agent [data-agent=codex]').getAttribute('aria-checked')==='true'")
        expect('Late server preference wins over placeholder',js("document.querySelector('.wk-agent [data-agent=codex]').getAttribute('aria-checked')==='true' && document.querySelector('#new-session-task').value==='KEEP LATE DEFAULTS TASK'"),'first real metadata ignored the saved server agent')
        saved_codex.unlink()
        discard_launcher()
        expect('Resume launcher',palette_run('New session…'),'launcher missing')
        ab('fill','#new-session-task','RESUME TAB MUST KEEP NEW TASK')
        click('.wk-kind:not(.on)')
        ab('fill','[aria-label="Search saved conversations"]','rounding')
        click('.resume-host')
        click_start('[role^="menuitem"]','SSH fixture')
        ab('wait','--fn',"!!document.querySelector('.resume-no-history:not(.hidden)')")
        expect('SSH history honest',js("document.querySelector('.resume-no-history').textContent.includes('No conversation history on SSH fixture') && document.querySelector('[aria-label=\"Search saved conversations\"]').value==='rounding' && document.querySelector('[aria-label=\"Search saved conversations\"]').disabled"),'SSH offered unavailable history or discarded search')
        scan('ssh-resume-unavailable');shot('ssh-resume-unavailable')
        click('.resume-new-direct')
        ab('wait','--fn',"document.querySelector('.wk-host')?.textContent.includes('SSH fixture')")
        expect('Resume new-session target',js("document.querySelector('#new-session-task').value==='RESUME TAB MUST KEEP NEW TASK' && !!document.querySelector('.wk-direct-only:not(.hidden)')"),'Resume transferred wrong host or lost New task')
        discard_launcher()
        # Exercise the real launcher POST through piperd and the fake SSH peer. No model is called:
        # the shared fixture checkout is already occupied, so the normal preflight may block the agent.
        expect('Remote launch dialog',palette_run('New session…'),'launcher missing')
        choose_host('Build box')
        choose_project(remote_project)
        click('.wk-agent button','Claude')
        click('.wk-runtime button','Hole')
        ab('fill','#new-session-task','SERVER ROUTING REGRESSION FIXTURE')
        ab('uncheck','.so-remember input')
        js("""(() => { const original=window.fetch; window.__remoteStartCapture=null;
          window.fetch=async function(path,init) { const start=path==='/api/sessions' && init?.method==='POST';
            if(start){const b=JSON.parse(init.body);window.__remoteStartCapture={host:new Headers(init.headers).get('X-Piper-Environment'),project:b.project,runtime:b.runtime,agent:b.agent||'claude'};}
            const r=await original.apply(this,arguments);
            if(start)window.__remoteStartCapture.id=(await r.clone().json()).id;
            return r; }; })()""")
        click('.wk-start')
        ab('wait','--fn',"window.__remoteStartCapture?.id && !document.querySelector('.workdlg')")
        launch=js('window.__remoteStartCapture')
        expect('Remote launch transport',launch and launch.get('host')==server_id and launch.get('project')=='grp/demo' and launch.get('runtime')=='hole' and launch.get('agent')=='claude','launcher sent a change to the wrong host/runtime: '+str(launch))
        started=launch.get('id','') if launch else ''
        if started:
            qualified='piper-ref:'+server_id+':session:'+started
            ab('wait','--fn',"document.querySelector('.dt-header')?.dataset.session==="+jq(qualified)+" || document.querySelector('#inspector')?.dataset.session==="+jq(qualified))
            expect('Remote launch selected owner',js("document.querySelector('.dh-host')?.textContent.includes('Build box')"),'new remote session became a local session')
            api('/api/sessions/'+started+'/stop',{})
            # Stop is asynchronous: cleanup must wait for authoritative terminal state.
            deadline = time.monotonic() + 10
            while True:
                stopped = next(s for s in api('/api/state')['sessions'] if s['id'] == started)
                if stopped['state'] in ('exited','error','blocked') and not stopped.get('alive'): break
                if time.monotonic() >= deadline: raise RuntimeError('Fixture session did not stop before cleanup')
                time.sleep(.05)
            api('/api/sessions/'+started+'/forget',{})
        if js("document.body.classList.contains('queue-mini')"): click('[aria-label=Overview]')
        click('.qi[data-sid='+jq(remote_sid)+']')
        local_approval.touch()
        ab('wait','--fn',"document.querySelector('#pending')?.textContent.includes('Local tools · Notebook fixture')")
        expect('Notebook provider approval survives remote modules off',js("document.querySelector('#pending').textContent.includes('notebook.http')"),'remote modules hid notebook approvals')
        expect('Notebook decisions remain one time',js("[...document.querySelectorAll('#pending .pbtns button')].map(b=>b.firstChild.textContent.trim()).join('|')==='Deny|Allow host'"),'unsupported persistent grant offered')
        shot('notebook-approval')
        local_approval.unlink()
        ab('wait','--fn',"!document.querySelector('#pending')?.textContent.includes('Local tools · Notebook fixture')")
        offline.touch()
        ab('wait','--fn',"document.querySelector('.server-unavailable')")
        expect('Offline is not stopped',js("document.querySelector('.server-unavailable').textContent.includes('may still be running') && !!document.querySelector('.qi.qi-offline')"),'offline status claims the process stopped')
        shot('server-unavailable')
        # Local sessions remain usable, even while all remote fixture transports are down.
        if js("document.body.classList.contains('queue-mini')"): click('[aria-label=Overview]')
        click('.qi[data-sid='+jq(DEMO_SID)+']')
        expect('Local unaffected',js("!document.querySelector('.server-unavailable') && !document.querySelector('#banner')"),'remote outage blocked local session')
        offline.unlink()
        ab('wait','--fn',"!!!document.querySelector('.qi.qi-offline')")
        js("JSON.parse(("+scan_src('errors.js')+"))")  # expected transport failures during outage; no whitelist changes
    finally:
        offline.unlink(missing_ok=True)
        local_approval.unlink(missing_ok=True)
        installed.unlink(missing_ok=True)
        unknown_install.unlink(missing_ok=True)
        for eid in [server_id,ssh_id]:
            if eid:
                try: api('/api/environments/'+eid+'/remove',{})
                except urllib.error.HTTPError: pass
        if old is None: ssh.unlink(missing_ok=True)
        else: ssh.write_bytes(old)
        ab('open',local_url)
        settle()



def feedback_feedback(widths):
    def until(pred, seconds=15):
        deadline = time.time() + seconds
        while time.time() < deadline:
            if pred(): return
            time.sleep(.1)
        raise RuntimeError('feedback workflow did not reach its expected state')
    load_preset("all")
    for pending in api('/api/state').get('pending', []):
        api('/api/pending/' + pending['id'], {'approve': False})
    settle()
    width = widths[0]
    CTX.update(preset="all", width=width)
    ab("set", "viewport", str(width), "1080")
    expect("new session rail", click('#actbar [aria-label="New session"]'), "New session tile missing")
    expect("new session context", js("!!document.querySelector('#new-session-task') && document.querySelector('#main > header').dataset.sid === %s" % jq(DEMO_SID)), "dialog changed the current session")
    shot("fb-new-session")
    close_overlay()
    expect("resume opens", palette_run("Resume conversation…"), "resume missing")
    expect("resume source default", js("[...document.querySelectorAll('.resume-source button')].find(b=>b.textContent==='Everywhere')?.getAttribute('aria-pressed')==='true'"), "external histories are not the default")
    ab("fill", '[aria-label="Search saved conversations"]', "External CLI")
    expect("resume outside", ab("wait", "--fn", "[...document.querySelectorAll('.resume-result')].some(b=>b.textContent.includes('outside Piper'))").get("success"), "external CLI transcript not found")
    shot("fb-resume")
    click('.resume-source button', 'Piper sessions')
    expect("resume source persistence", js("localStorage.getItem('piper.resume.source')==='piper'"), "source choice not stored")
    close_overlay()
    expect("files beside", beside_click("Files"), "Files unavailable")
    expect("markdown opens", click('#main .filespane .tnode', 'README.md'), "README missing")
    ab("wait", "--fn", "document.querySelector('.filespane .file-md-mode')")
    expect("markdown edit", click('.filespane .file-md-mode button', 'Edit'), "Edit mode missing")
    expect("markdown editor", ab("wait", "--fn", "document.querySelector('.filespane .cm-editor')").get("success"), "Markdown editor did not open")
    expect("markdown typing", ab("fill", ".filespane .cm-content", "# Edited Markdown\n\nManual editing regression.\n").get("success"), "could not type into the Markdown editor")
    ab("wait", "--fn", "document.querySelector('.filespane .wstate')?.textContent.includes('saved')")
    saved = api('/api/fs/read?project=grp%2Fdemo&path=README.md')
    expect("markdown saved", any('Manual editing regression.' in line for line in saved.get('lines',[])), "Markdown edit did not reach the checkout")
    shot("fb-markdown-edit")
    click('.filespane .file-md-mode button', 'Preview')
    expect("markdown preview", js("document.querySelector('.filespane .file-md-mode button').getAttribute('aria-pressed')==='true'"), "Preview missing")
    expect("markdown preview after edit", js("document.querySelector('.filespane .fmd')?.textContent.includes('Manual editing regression.')"), "Preview retained the pre-edit text")
    # Actual accessible splitter in the running Files pane.
    click('nav.tabs button', 'Files')
    ab('wait', '--fn', "document.querySelector('.files:not(.hidden) .fleft').getBoundingClientRect().width > 160")
    handle = '.files:not(.hidden) .side-splitter'
    js("document.querySelector(%s).dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true,cancelable:true}))" % jq(handle))
    expect("files resize", js("Number(localStorage.getItem('piper.w.tree')) >= 264"), "tree width did not persist")
    # IDEA-like scratch files of a chosen type, in development/scratch, never committed
    expect("scratch menu", click('.files:not(.hidden) .ftop .scratch-new'), "New scratch file button missing")
    expect("scratch types", js("(()=>{const m=document.querySelector('.cmenu[aria-label=\"new scratch file\"]'); return !!m && m.querySelectorAll('[role=menuitem]').length===10 && m.querySelector('.mfoot').textContent.includes('never committed')})()"), "scratch type menu incomplete")
    shot("fb-scratch-menu")
    expect("scratch sql", click('.cmenu[aria-label="new scratch file"] [role=menuitem]', 'SQL.sql') or click_start('.cmenu[aria-label="new scratch file"] [role=menuitem]', 'SQL'), "SQL type missing")
    expect("scratch opened", ab("wait", "--fn", "document.querySelector('.files:not(.hidden) .fhead .scratch-chip')&&document.querySelector('.files:not(.hidden) .fhead .crumbs')?.textContent.includes('Scratches')&&document.querySelector('.files:not(.hidden) .fhead .crumbs strong')?.textContent.startsWith('scratch')&&document.querySelector('.files:not(.hidden) .fhead .crumbs strong')?.textContent.endsWith('.sql')").get('success'), "the scratch file did not open")
    expect("scratch scope", js("[...document.querySelectorAll('.files:not(.hidden) .scope button.on')].some(b=>b.textContent.startsWith('Scratches'))&&[...document.querySelectorAll('.files:not(.hidden) .tree [data-nav]')].some(e=>e.dataset.nav.startsWith('development/scratch/scratch'))"), "Scratches scope does not list it")
    listing = api('/api/fs/list?project=grp%2Fdemo&path=development%2Fscratch')
    expect("scratch on disk", any(e.get('name', '').endswith('.sql') for e in listing.get('entries', [])), "the scratch file is not in the checkout")
    status = api('/api/git/status?project=grp%2Fdemo')
    expect("scratch not in git", 'development/scratch' not in json.dumps(status), "the scratch file shows up in git status")
    shot("fb-scratch-open")
    # ⌥⇧S from anywhere (here the terminal): the type menu in the middle of the window; the type opens the NEW file
    click('nav.tabs button', 'Terminal')
    alt_s = "(document.activeElement||document).dispatchEvent(new KeyboardEvent('keydown',{key:'Í',code:'KeyS',altKey:true,shiftKey:true,bubbles:true,cancelable:true}))"
    menu_q = "document.querySelector('.cmenu[aria-label=\"new scratch file\"]')"
    js(alt_s)
    expect("scratch shortcut", ab("wait", "--fn", "%s?.querySelectorAll('[role=menuitem]').length===10" % menu_q).get('success'), "⌥⇧S did not open the scratch type menu")
    expect("scratch menu centred", js("(()=>{const r=%s.getBoundingClientRect(); return Math.abs((r.left+r.right)/2-innerWidth/2)<=4 && r.top>=40})()" % menu_q), "the scratch menu is not in the middle of the window")
    shot("fb-scratch-shortcut")
    expect("scratch shortcut json", click('.cmenu[aria-label="new scratch file"] [role=menuitem]', 'JSON.json') or click_start('.cmenu[aria-label="new scratch file"] [role=menuitem]', 'JSON'), "JSON type missing")
    expect("scratch shortcut opens the new file", ab("wait", "--fn", "[...document.querySelectorAll('.files:not(.hidden) .fhead .crumbs strong')].some(e=>e.textContent==='scratch.json')").get('success'), "the new scratch file is not the open one: " + str(js("JSON.stringify([...document.querySelectorAll('.files:not(.hidden) .fhead .crumbs strong')].map(e=>e.textContent))")))
    # ⌘K offers it everywhere: from History it opens the same centred menu
    click('nav.tabs button', 'History')
    expect("scratch in palette", palette_run('New scratch file…'), "⌘K does not offer New scratch file outside Files")
    expect("scratch from palette", ab("wait", "--fn", "%s?.querySelectorAll('[role=menuitem]').length===10" % menu_q).get('success'), "the palette command did not open the type menu")
    ab('press', 'Escape')
    # The actual Git index changes, without creating a commit in the fixture.
    click('nav.tabs button', 'Terminal')
    key('i')
    ab('wait', '--fn', "document.querySelector('#inspector .git-source')")
    before_inspector = js("document.querySelector('#inspector').getBoundingClientRect().width")
    js("document.querySelector('#app > .side-splitter[aria-label=\"Resize inspector panel\"]').dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowLeft',bubbles:true,cancelable:true}))")
    expect("inspector resize", js("Number(localStorage.getItem('piper.w.ctx'))") > before_inspector, "inspector width did not persist")
    expect("git source", click('#inspector .git-source button', 'Staged'), "Commit from Staged switch missing")
    # 2026-10-27: each source explains itself on hover and the active one in a hint line
    expect("git source help", js("[...document.querySelectorAll('#inspector .git-source button')].every(b => b.title.length > 40) && document.querySelector('#inspector .git-source-hint')?.textContent.includes('git add')"), "Commit from explanation missing")
    expect("git groups", js("document.querySelector('#inspector .index-head')?.textContent.includes('Staged')"), "staged group missing")
    # the panel's Tree toggle also groups the Staged / Unstaged lists by directory
    tree_btn = "document.querySelector('#inspector .fi-tree')?.closest('button')"
    js("(()=>{const b=%s; if(b&&b.getAttribute('aria-pressed')!=='true') b.click()})()" % tree_btn)
    expect("git index tree", ab("wait", "--fn", "[...document.querySelectorAll('#inspector .index-files.tree li.gdir')].some(e=>e.textContent.includes('src/main/java'))&&[...document.querySelectorAll('#inspector .index-files.tree li.index-file.in')].some(e=>e.textContent.includes('Util.java'))").get('success'), "Git index ignores the Tree toggle")
    shot("fb-git-index-tree")
    stage = "[...document.querySelectorAll('#inspector .index-file')].find(e=>e.textContent.includes('Util.java'))"
    expect("git stage", js("(()=>{const e=%s; const b=e&&[...e.querySelectorAll('button')].find(b=>b.textContent==='Stage'); b?.click(); return !!b})()" % stage), "README Stage missing")
    expect("git stage refreshed", ab("wait", "--fn", "[...document.querySelectorAll('#inspector .index-file')].some(e=>e.textContent.includes('Util.java')&&[...e.querySelectorAll('button')].some(b=>b.textContent==='Unstage'))").get('success'), "staging did not move README")
    shot("fb-git-index")
    js("(()=>{const e=%s;[...e.querySelectorAll('button')].find(b=>b.textContent==='Unstage').click()})()" % stage)
    settle()
    # Per-session DB keeps its own consoles, and a terminal belongs to this checkout.
    expect("db beside", beside_click("Database"), "Database unavailable")
    ab('wait', '--fn', "document.querySelector('.dbpane .db-pick-row[title=\"grp/demo/dev/feedback\"]')")
    expect("session DB connection", click('.dbpane .db-pick-row', 'grp/demo/dev/feedback', 'title'), "session DB picker missing")
    expect("session console opens directly", ab('wait', '--fn', "document.querySelector('.dbpane .db-editor textarea')").get('success'), "compact console did not open")
    ab('fill', '.dbpane .db-editor textarea', 'SELECT 101 /* session A */')
    expect("terminal beside", beside_click("Terminal"), "Terminal unavailable")
    expect("session terminal owner", ab("wait", "--fn", "document.querySelectorAll('.hostterm:not(.hidden)').length || [...document.querySelectorAll('#main .tlabel')].some(e=>e.textContent.includes('HOST'))").get('success'), "host terminal missing")
    shells = api('/api/state').get('host_terms',{}).get('items',[])
    expect("host shell cwd", any(t.get('session')==DEMO_SID and t['path']==next(s['path'] for s in api('/api/state')['sessions'] if s['id']==DEMO_SID) for t in shells), "shell did not use the session checkout")
    shot("fb-session-tools")
    # a worktree session uses the main checkout's dev stack + DB; Settings can switch to its own
    expect("settings opens", palette_run("Settings"), "Settings did not open")
    click("button[data-nav='sandbox']")
    expect("worktree stack setting", ab("wait", "--fn", "document.querySelector('[data-field=worktree_stack]')?.textContent.includes('Dev stack of a worktree session')&&document.querySelector('[data-field=worktree_stack]').textContent.includes(\"main checkout's stack\")").get('success'), "worktree_stack switch missing")
    js("document.querySelector('[data-field=worktree_stack]').scrollIntoView({block:'center'})")
    shot("fb-worktree-stack-setting")
    sessions = api('/api/state')['sessions']
    sibling = next(s for s in sessions if s.get('project')=='grp/demo' and s['id']!=DEMO_SID and s['state']!='exited')
    other = next(s for s in sessions if s.get('project')=='demo/hidden' and s['state']!='exited')
    for target in (sibling, other):
        expect("switch other", palette_run(target['title']), "other session missing")
        expect("other tools separate", js("!document.querySelector('.dbpane:not(.hidden)')"), "DB panel leaked to another session")
        if target is sibling:
            expect("sibling DB beside", beside_click("Database"), "sibling DB unavailable")
            ab('wait', '--fn', "document.querySelector('.dbpane:not(.hidden) .db-pick-row[title=\"grp/demo/dev/feedback\"]')")
            click('.dbpane:not(.hidden) .db-pick-row', 'grp/demo/dev/feedback', 'title')
            expect("sibling console opens directly", ab('wait', '--fn', "document.querySelector('.dbpane:not(.hidden) .db-editor textarea')").get('success'), "compact sibling console did not open")
            ab('fill', '.dbpane:not(.hidden) .db-editor textarea', 'SELECT 202 /* session B */')
        expect("switch back", palette_run(DEMO_TITLE), "original session missing")
        expect("restore db", js("!!document.querySelector('.dbpane:not(.hidden)')"), "DB pane not restored")
        expect("same-project consoles separate", js("document.querySelector('.dbpane:not(.hidden) .db-editor textarea')?.value.includes('session A')"), "another session replaced the first session's console")
        expect("restore terminal", js("[...document.querySelectorAll('#main .tlabel')].some(e=>e.textContent.includes('HOST')&&e.getBoundingClientRect().width>0)"), "terminal not restored")
    # Connection editor: new prod is user-only, existing dev remains enabled.
    expect("database view", palette_run("Database"), "Database global view missing")
    expect("hidden inspector frees width", js("Math.abs(document.querySelector('#main').getBoundingClientRect().right - innerWidth) < 2"), "resized inspector left an empty column after hiding")
    expect("add connection", click('.db-cp-head button', 'Add connection'), "Add connection missing")
    ab('select', '#overlay select[name=cls]', 'prod')
    expect('prod private default', js("!document.querySelector('#overlay [name=agent_enabled]').checked && document.querySelector('#overlay [name=mask]').disabled"), 'new production DB exposed to agents')
    expect('prod writes off by default', js("(()=>{const w=document.querySelector('#overlay [name=agent_write_enabled]');return !!w.getClientRects().length && w.disabled && !w.checked})()"), 'new production DB enabled agent writes')
    shot("fb-db-form")
    ab('click', '#overlay label.switch:has([name=agent_enabled])')
    expect('prod read-only access', js("(()=>{const w=document.querySelector('#overlay [name=agent_write_enabled]');return !w.disabled && !w.checked})()"), 'enabling access also enabled production writes')
    ab('click', '#overlay label.switch:has([name=agent_write_enabled])')
    expect('prod writes explicitly enabled', js("document.querySelector('#overlay [name=agent_write_enabled]').checked"), 'production write switch did not change')
    ab('select', '#overlay select[name=cls]', 'test')
    expect('prod switch hidden on test', js("!document.querySelector('#overlay [name=agent_write_enabled]').getClientRects().length"), 'production write switch shown for test')
    ab('select', '#overlay select[name=cls]', 'prod')
    expect('prod draft choice retained', js("document.querySelector('#overlay [name=agent_write_enabled]').checked"), 'class preview lost the production write choice')
    close_overlay()
    # Only you affects the agent, not the human's mandatory production confirmation.
    expect('private prod opens', ab('find', 'role', 'button', 'click', '--name', 'prod / private-feedback only you', '--exact').get('success'), 'private production fixture missing')
    expect('private table opens', ab('wait', '--fn', "[...document.querySelectorAll('.db-ti')].some(e=>e.textContent.trim()==='customer')").get('success'), 'customer table unavailable')
    click('.db-ti', 'customer')
    expect('private table loaded', ab('wait', '--fn', "document.querySelector('.db-gc[data-r=\"0\"][data-c=\"1\"]')").get('success'), 'private table did not load')
    ab('click', '.db-gc[data-r="0"][data-c="1"]')
    ab('press', 'Enter')
    expect('private grid editable', ab('fill', '.db-grid input', 'Private human edit').get('success'), 'private grid editor missing')
    ab('press', 'Enter')
    expect('private submit', click('.db-pending button.danger'), 'production Submit unavailable')
    expect('private prod confirmation', js("document.querySelector('#overlay.open')?.textContent.includes('Change PRODUCTION data?')"), 'Only you skipped production confirmation')
    shot('fb-private-prod-confirm')
    expect('private confirm save', click('#overlay button', 'Change production'), 'production confirmation missing')
    expect('private save done', ab('wait', '--fn', "!document.querySelector('.db-pending')").get('success'), 'private production edit was not saved')
    saved = api('/api/db/query', {'project':'grp/demo','connection':'grp/demo/prod/private-feedback','sql':'SELECT name FROM customer WHERE id=1'})
    expect('private data saved', saved.get('rows') == [['Private human edit']], 'private production Submit did not reach the database')
    expect('all databases', click('.db-left button', 'Switch'), 'connection switch missing')
    expect('database overview', ab('find', 'role', 'menuitem', 'click', '--name', 'All databases · overview', '--exact').get('success'), 'database overview missing')
    expect('feedback DB', click('.db-cname2', 'dev / feedback'), 'SQLite fixture missing')
    click('.db-empty button.primary')
    expect('rw console', click('.db-bar .db-seg', 'Read-write'), 'RW mode unavailable')
    expect('shared mode', click('.db-bar .db-seg', 'Shared'), 'Shared mode unavailable')
    ab('fill', '.db-editor textarea', 'SELECT missing_column FROM customer')
    click('.db-bar button.primary')
    expect('failed first query retains rollback', ab('wait', '--fn', "!!document.querySelector('.db-tx') && document.querySelector('.db-body').textContent.includes('no such column')").get('success'), 'first SQL error hid its open transaction')
    shot('fb-first-sql-error')
    expect('rollback failed first query', js("(()=>{const b=[...document.querySelectorAll('.db-tx button')].find(b=>b.textContent.startsWith('Rollback'));b?.click();return !!b})()"), 'rollback missing after first SQL error')
    expect('rollback clears failed query', ab('wait', '--fn', "!document.querySelector('.db-tx')").get('success'), 'rollback did not end the failed first transaction')
    # Slow query stays cancellable and cannot lose its console before the first tx reply arrives.
    ab('fill', '.db-editor textarea', 'WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<100000000) SELECT SUM(x) FROM n')
    js("document.querySelector('.db-editor textarea').setSelectionRange(0,0)")
    ab('click', '.db-bar button.primary')   # intentionally busy: do not wait for network-idle settle()
    expect('slow SQL running', ab('wait', '--fn', "!!document.querySelector('.db-bar button.danger')").get('success'), 'slow SQL never started')
    ab('click', '.db-tab.on .db-tab-x')
    expect('running console kept', js("!!document.querySelector('.db-editor textarea') && !!document.querySelector('.db-bar button.danger')"), 'running console disappeared')
    expect('running console locks context', js("[...document.querySelectorAll('.db-connpick,.db-bar .db-seg')].filter(b=>b.getBoundingClientRect().width>0).every(b=>b.disabled)"), 'running query could change its connection or mode')
    ab('click', '.db-bar button.danger')
    expect('SQL cancelled', ab('wait', '--fn', "!document.querySelector('.db-bar button.danger')").get('success'), 'Cancel did not finish the running query')
    if js("!!document.querySelector('.db-tx')"):
        js("[...document.querySelectorAll('.db-tx button')].find(b=>b.textContent.startsWith('Rollback')).click()")
        expect('cancel cleanup', ab('wait', '--fn', "!document.querySelector('.db-tx')").get('success'), 'cancelled query left an open transaction')
    def sql(text):
        ab('fill', '.db-editor textarea', text)
        js("document.querySelector('.db-editor textarea').setSelectionRange(0,0)")
        click('.db-bar button.primary')
        ab('wait', '--fn', "!document.querySelector('.db-bar button.danger') && !!document.querySelector('.db-tx')")
    sql("UPDATE customer SET name='Shared' WHERE id=1")
    expect('scope locked', js("[...document.querySelectorAll('[aria-label=\"Transaction scope\"] button')].every(b=>b.disabled)"), 'scope changes during transaction')
    click('.db-tab-new')
    click('.db-bar .db-seg', 'Read-write')
    sql('SELECT name FROM customer WHERE id=1')
    expect('shared read', js("document.querySelector('.db-body').textContent.includes('Shared') && document.querySelector('.db-tx').textContent.includes('2 consoles')"), 'second console cannot see uncommitted first-console changes')
    before_width = js("document.querySelector('.dbview:not(.hidden) .db-left').getBoundingClientRect().width")
    splitter = '.dbview:not(.hidden) > .side-splitter[aria-label="Resize dbl panel"]'
    js("document.querySelector(%s).dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true,cancelable:true}))" % jq(splitter))
    expect('DB resize', js("Number(localStorage.getItem('piper.w.dbl'))") > before_width, 'DB object pane did not resize')
    shot('fb-db-shared')
    js("[...document.querySelectorAll('.db-tx button')].find(b=>b.textContent.startsWith('Commit all')).click()")
    ab('wait', '--fn', "!document.querySelector('.db-tx')")
    click('.db-tab-b', 'Console 1')
    expect('shared commit clears peers', js("!document.querySelector('.db-tx')"), 'first console retained committed state')
    reload()
    palette_run("Database")
    ab('wait', '--fn', "document.querySelector('.dbview:not(.hidden) .db-left')?.getBoundingClientRect().width > 0")
    expect('DB restored width', js("Math.abs(document.querySelector('.dbview:not(.hidden) .db-left').getBoundingClientRect().width - Number(localStorage.getItem('piper.w.dbl'))) < 2"), 'saved DB width was clamped before mounting after reload')
    # Complete the launch/import workflows, not just their entry dialogs. Only fake fixture agents run.
    expect('rail launch context', palette_run(DEMO_TITLE), 'initial session unavailable')
    before = {s['id'] for s in api('/api/state')['sessions']}
    expect('rail launcher', click('#actbar [aria-label="New session"]'), 'rail launcher missing')
    ab('fill', '#new-session-task', 'Feedback regression: launch from rail')
    ab('click', '.wk-start')
    expect('rail launch accepted', ab('wait', '--fn', "!document.querySelector('#overlay.open')").get('success'), 'new session did not start')
    until(lambda: any(s['id'] not in before for s in api('/api/state')['sessions']))
    created = next(s for s in api('/api/state')['sessions'] if s['id'] not in before)
    expect('rail launch project', created['project'] == 'grp/demo', 'launcher lost the active project')
    expect('rail launch opened', ab('wait', '--fn', "document.querySelector('#main > header')?.dataset.sid === %s" % jq(created['id'])).get('success'), 'created session did not open')
    shot('fb-rail-created')
    expect('external resume launcher', palette_run('Resume conversation…'), 'resume launcher missing')
    click('.resume-source button', 'Everywhere')
    ab('fill', '[aria-label="Search saved conversations"]', 'External CLI')
    expect('external resume found', ab('wait', '--fn', "[...document.querySelectorAll('.resume-result')].some(b=>b.textContent.includes('outside Piper'))").get('success'), 'external transcript missing')
    before = {s['id'] for s in api('/api/state')['sessions']}
    expect('external resume ready', ab('wait', '--fn', "document.querySelector('.resume-footer button.primary')?.textContent.includes('Import and continue') && !document.querySelector('.resume-footer button.primary').disabled").get('success'), 'external conversation preview did not become importable')
    expect('external resume submit', ab('click', '.resume-footer button.primary').get('success'), 'import action unavailable')
    expect('external resume accepted', ab('wait', '--fn', "!document.querySelector('#overlay.open')").get('success'), 'external conversation did not import')
    until(lambda: any(s['id'] not in before for s in api('/api/state')['sessions']))
    imported = next(s for s in api('/api/state')['sessions'] if s['id'] not in before)
    expect('external resume project', imported['project'] == 'grp/demo' and imported['title'].startswith('External CLI'), 'imported the wrong transcript or project')
    expect('external resume opened', ab('wait', '--fn', "document.querySelector('#main > header')?.dataset.sid === %s" % jq(imported['id'])).get('success'), 'imported session did not open')
    transcript = api('/api/sessions/' + imported['id'] + '/conversation')
    expect('external session transcript retained', 'Util refactored.' in json.dumps(transcript), 'import lost the original session text')
    api('/api/conversations')
    until(lambda: 'Util refactored.' in json.dumps(api('/api/conversations/' + imported['id'] + '/preview')))
    preview = api('/api/conversations/' + imported['id'] + '/preview')
    expect('external transcript retained', 'Util refactored.' in json.dumps(preview), 'import lost the original conversation text')
    expect('external conversation view', click('nav.tabs button', 'Conversation'), 'Conversation tab unavailable')
    expect('external conversation rendered', ab('wait', '--fn', "document.querySelector('#main')?.textContent.includes('Util refactored.')").get('success'), 'imported transcript not rendered')
    shot('fb-external-resumed')
    feedback_worktree_stack()
    feedback_direct_inspector()
    scan("fb-feedback-final")


def feedback_worktree_stack():
    """a linked worktree's Stack panel - the main checkout's stack (A), its own not set up (B),
    "Set up and start" (confirm, then the provider's worktree_adopt job, C), its own stack running (D). The harness
    has no dev stack, so /api/stack answers from the page."""
    expect('wt stack session', palette_run(DEMO_TITLE), 'initial session unavailable')
    js("""(() => {
        const real = window.fetch.bind(window);
        const svc = (n) => ({name: n, state: 'running', age: '2 h', verbs: ['stop', 'restart']});
        const base = {services: ['app', 'mysql', 'search', 'nginx'].map(svc), running: 4, total: 4, verbs: ['restart', 'rebuild', 'stop', 'down'],
                      primary: {verb: 'stop', label: 'Stop'}, dashboard: 'http://127.0.0.1:1/', jobs: []};
        const job = (state) => ({id: 'aaaaaaaaaaaa', verb: 'worktree_adopt', state, stage: state === 'running' ? 'restore' : '', rc: state === 'running' ? null : 0,
                                 error: '', started: Math.floor(Date.now() / 1000) - 72, services: []});
        window.__wtPosts = [];
        window.__wtStates = {
          A: {...base, stack: 'demo', domainBase: 'demo.local', worktree: {mode: 'main', main: '/work/grp/demo'}},
          B: {stack: null, services: [], dashboard: 'http://127.0.0.1:1/', jobs: [], worktree: {mode: 'own', main: '/work/grp/demo'}},
          C: {stack: null, services: [], dashboard: 'http://127.0.0.1:1/', jobs: [job('running')], worktree: {mode: 'own', main: '/work/grp/demo'}},
          D: {...base, stack: 'demo-x', domainBase: 'demo-x.local', jobs: [job('done')], worktree: {mode: 'own', main: '/work/grp/demo'}},
        };
        window.__wtStack = 'A';
        const ok = (d) => new Response(JSON.stringify(d), {status: 200, headers: {'Content-Type': 'application/json'}});
        window.fetch = async (input, init) => {
          const u = String(input);
          if (u.includes('/api/state')) {
            const headers = new Headers(init?.headers); headers.delete('If-None-Match');
            const r = await real(input, {...init, headers}), s = await r.json();
            s.stack_up = true;
            return new Response(JSON.stringify(s), {status: r.status, headers: r.headers});
          }
          if (u.includes('/api/stack/mode')) { const b = JSON.parse(init.body); window.__wtPosts.push(['mode', b.mode]); window.__wtStack = b.mode === 'own' ? 'B' : 'A'; return ok({ok: true, mode: b.mode}); }
          if (u.includes('/api/stack/setup')) { window.__wtPosts.push(['setup', JSON.parse(init.body).project]); window.__wtStack = 'C'; return ok({ok: true, job: job('running')}); }
          if (u.includes('/api/stack/job')) return ok({job: job(window.__wtStack === 'D' ? 'done' : 'running'), offset: 60, state: window.__wtStack === 'D' ? 'done' : 'running',
                                                       chunk: new URL(u, location.href).searchParams.get('offset') === '0' ? 'adopt: worktree adopted\\nrestore: mysql 412 MB of 1.2 GB\\nrestore: search waiting\\n' : ''});
          if (new URL(u, location.href).pathname === '/api/stack') return ok(window.__wtStates[window.__wtStack]);
          return real(input, init);
        };
        window.__wtRestore = () => { window.fetch = real; };
    })()""")
    if js("document.body.classList.contains('no-inspector')"): key('i')
    stk = "document.querySelector('#inspector .sec[data-k=stack]')"
    expect('wt stack section', ab('wait', '--fn', "!!%s?.querySelector('.stack-src')" % stk).get('success'), 'Stack panel has no source row')
    js("(()=>{const s=%s; if(!s.classList.contains('open')) s.querySelector('.sec-tg').click(); s.scrollIntoView({block:'start'})})()" % stk)
    expect('wt stack A', js("(()=>{const r=%s.querySelector('.stack-src.main'); return !!r && r.textContent.includes('MAIN CHECKOUT') && r.textContent.includes('grp/demo') && r.textContent.includes('Own stack…')})()" % stk), 'main checkout source row missing')
    shot('fb-wt-stack-main')
    expect('wt own click', click('#inspector .stack-src button.link', 'Own stack…'), 'Own stack… missing')
    expect('wt stack B', ab('wait', '--fn', "(()=>{const s=%s; return !!s.querySelector('.stack-src.own') && s.querySelector('.stack-src').textContent.includes('not set up') && s.querySelector('.stack-setup')?.textContent.includes('no stack of its own yet')})()" % stk).get('success'), 'own-not-set-up state missing')
    expect('wt stack B visible', js("!%s.hasAttribute('data-empty')" % stk), 'the not-set-up panel was folded away as unused')
    shot('fb-wt-stack-own-empty')
    expect('wt setup click', click('#inspector .stack-setup button', '▶ Set up and start'), 'Set up and start missing')
    expect('wt setup confirm', ab('wait', '--fn', "document.querySelector('#overlay.open')?.textContent.includes(\"Set up this worktree's own stack?\")").get('success'), 'setup confirmation missing')
    shot('fb-wt-stack-confirm')
    expect('wt setup start', click('#overlay button.primary', 'Set up and start'), 'confirm button missing')
    expect('wt stack C', ab('wait', '--fn', "(()=>{const j=%s.querySelector('.stackjob.run'); return !!j && j.textContent.includes('Setting up the stack') && j.textContent.includes('restore')})()" % stk).get('success'), 'setup job box missing')
    expect('wt setup posts', js("window.__wtPosts") == [["mode", "own"], ["setup", "grp/demo"]], 'mode/setup were not posted once each')
    shot('fb-wt-stack-setting-up')
    js("window.__wtStack = 'D'")
    expect('wt stack D', ab('wait', '--timeout', '20000', '--fn', "(()=>{const s=%s; return !!s.querySelector('.stack-src.own') && s.querySelector('.stack-src').textContent.includes('demo-x') && s.querySelector('.stack-src').textContent.includes('Use main') && s.querySelectorAll('.services li.svc').length===4})()" % stk).get('success'), 'own running stack missing')
    expect('wt menu', js("(()=>{const b=%s.querySelector('.sec-a button[aria-label=\"more stack actions\"]'); b.click(); return true})()" % stk), 'stack menu missing')
    expect('wt menu use main', ab('wait', '--fn', "[...document.querySelectorAll('.cmenu [role=menuitem]')].some(e=>e.textContent.includes(\"Use the main checkout's stack\"))").get('success'), 'Use the main checkout\'s stack missing in ⋯')
    shot('fb-wt-stack-own-running')
    ab('press', 'Escape')
    expect('wt use main', click('#inspector .stack-src button.link', 'Use main'), 'Use main missing')
    expect('wt back to A', ab('wait', '--fn', "!!%s.querySelector('.stack-src.main')" % stk).get('success'), 'Use main did not go back to the main stack')
    # The agent's piper_worktree_stack card (kind stack_mode): sessions.py raises it only for a linked worktree, which
    # this harness has none of, so the page's /api/state carries the item piperd would show (test_worktree_stack.py).
    js("""(() => {
        const real = window.fetch, me = document.querySelector('#main > header')?.dataset.sid;
        window.__wtCardPosts = [];
        window.__wtCard = {id: 'wtstk001', kind: 'stack_mode', session: me, title: %s, created: Date.now() / 1000,
          summary: "Set up and start this worktree's own dev stack (/work/grp/demo-x): the dev stack adopts it (configuration, a copy of the main checkout's databases) and starts it.\\nReason: the migration test needs its own database",
          payload: {worktree: '/work/grp/demo-x', mode: 'own', setup: true}, session_always: 'Allow for this session',
          why: {group: 'Agents and Piper', label: "Switch / set up a worktree's dev stack"}};
        window.fetch = async (input, init) => {
          const u = String(input);
          if (u.includes('/api/pending/wtstk001')) { window.__wtCardPosts.push(JSON.parse(init.body)); window.__wtCard = null;
            return new Response('{"ok":true}', {status: 200, headers: {'Content-Type': 'application/json'}}); }
          if (u.includes('/api/state')) {
            const headers = new Headers(init?.headers); headers.delete('If-None-Match');
            const r = await real(input, {...init, headers}), s = await r.json();
            s.pending = window.__wtCard ? [window.__wtCard] : [];
            return new Response(JSON.stringify(s), {status: r.status, headers: r.headers});
          }
          return real(input, init);
        };
        window.__wtCardRestore = () => { window.fetch = real; };
    })()""" % jq(DEMO_TITLE))
    card = "document.querySelector('#pending .pending')"
    expect('wt agent card', ab('wait', '--timeout', '20000', '--fn', "(()=>{const c=%s; return !!c && c.textContent.includes(\"own dev stack\") && c.textContent.includes(\"Switch / set up a worktree's dev stack\")})()" % card).get('success'),
           'stack_mode card or its Security reason missing')
    shot('fb-wt-stack-agent-card')
    expect('wt agent card allow', js("(()=>{const b=[...document.querySelectorAll('#pending .pbtns button')].find(b=>b.firstChild.textContent.trim()==='Allow'); b?.click(); return !!b})()"), 'Allow missing on the stack_mode card')
    expect('wt agent card answered', ab('wait', '--fn', "window.__wtCardPosts.length===1 && window.__wtCardPosts[0].approve===true && !%s" % card).get('success'),
           'Allow did not answer the card')
    js("window.__wtCardRestore()")
    # Settings › Security › Approvals › Agents and Piper: the switch that decides whether that card is shown.
    expect('wt security settings', palette_run('Settings'), 'Settings unavailable')
    click("button[data-nav='security']")
    ab('fill', '.st-search', 'dev stack')
    expect('wt security switch', ab('wait', '--fn', "(()=>{const r=document.querySelector('[data-sec=\"ask.stack_mode\"]'); return !!r && !!r.getClientRects().length && r.textContent.includes(\"Switch / set up a worktree's dev stack\") && !r.querySelector('input').disabled})()").get('success'),
           'ask.stack_mode switch missing in Security')
    shot('fb-wt-stack-security')
    ab('press', 'Escape')
    js("window.__wtRestore()")
    click('nav.tabs button', 'Conversation')



def feedback_direct_inspector():
    """a direct session's inspector had "DIRECT EXECUTION · THIS COMPUTER" as a loose heading outside
    the section rows (no inset, no rule). It is the Isolation section now - header in amber, a Sandbox row, the note.
    The page's /api/state marks the demo session direct, as the ssh fixture does."""
    expect('direct session', palette_run(DEMO_TITLE), 'initial session unavailable')
    js("""(() => {
        const real = window.fetch.bind(window), sid = %s;
        window.fetch = async (input, init) => {
          if (!String(input).includes('/api/state')) return real(input, init);
          const headers = new Headers(init?.headers); headers.delete('If-None-Match');
          const r = await real(input, {...init, headers}), s = await r.json();
          for (const x of s.sessions) if (x.id === sid) { x.runtime = 'direct'; x.instance = null; }
          return new Response(JSON.stringify(s), {status: r.status, headers: r.headers});
        };
        window.__directRestore = () => { window.fetch = real; };
    })()""" % jq(DEMO_SID))
    if js("document.body.classList.contains('no-inspector')"): key('i')
    iso = "document.querySelector('#inspector .sec[data-k=iso]')"
    expect('direct isolation section', ab('wait', '--timeout', '20000', '--fn', "(()=>{const s=%s; return !!s && s.textContent.includes('direct · this computer')})()" % iso).get('success'),
           'direct session has no Isolation section')
    js("(()=>{const s=%s; if(!s.classList.contains('open')) s.querySelector('.sec-tg').click(); s.scrollIntoView({block:'center'})})()" % iso)
    got = js("""(() => {
        const s=%s, other=[...document.querySelectorAll('#inspector .sec')].find(x=>x!==s);
        const head=(x)=>x.querySelector('.sec-tg, h3, summary')?.getBoundingClientRect().left;
        return {loose: [...document.querySelectorAll('#inspector > section > h3')].some(e=>e.textContent.includes('Direct execution')),
                row: !!s.querySelector('.prop') && s.textContent.includes('Sandbox') && s.textContent.includes('none - runs directly'),
                note: s.textContent.includes('Hole isolation and network filtering are unavailable'),
                aligned: other ? Math.abs(head(s)-head(other)) < 1 : false};
    })()""" % iso)
    expect('direct isolation rows', got == {'loose': False, 'row': True, 'note': True, 'aligned': True}, str(got))
    shot('fb-direct-inspector')
    js("window.__directRestore()")
    click('nav.tabs button', 'Conversation')

def main() -> int:
    global BASE, TOKEN, DEMO_SID, DEMO_TITLE, SERVE_PROC
    t0 = time.time()
    serve, log = None, []
    if (A.database_only or A.feedback_only) and not A.url:
        # Metadata-only fixtures: these checks never connect to either database.
        os.environ.setdefault("SERVE_MYSQL", "127.0.0.1:9:demo::orders")
        os.environ.setdefault("SERVE_PG", "127.0.0.1:9:reader::reporting")
    if A.feedback_only:
        os.environ["SERVE_FEEDBACK_DB"] = "1"
    if A.log_recovery_only:
        os.environ["SERVE_LOG_RECOVERY"] = "1"
    if A.update_banner or A.chrome_only or A.host_compact_only or A.approval_toast_only:
        if A.url:
            raise RuntimeError("update-banner fixture requires its own serve.py")
        os.environ["SERVE_CODE_OUTDATED"] = "1"
    if A.url:
        url = A.url
    else:
        serve, url, log = start_serve()
        SERVE_PROC = serve
    BASE, TOKEN = url.split("/#token=")[0], url.split("#token=")[1]
    rc = 2
    try:
        st = api("/api/state")
        demo = [s for s in st["sessions"] if s.get("project") == "grp/demo" and s["state"] != "exited"]
        if not demo:
            print("gui.py: no live grp/demo session (is this serve.py?)", file=sys.stderr)
            return 2
        DEMO_SID, DEMO_TITLE = demo[0]["id"], demo[0].get("title") or "grp/demo"
        for path in (LONG, SEARCH_FIXTURE):
            try:   # An existing file from a reused serve.py is fine.
                api("/api/fs/create", {"project": "grp/demo", "path": path, "kind": "file", "text": "long-name-hit\n"})
            except urllib.error.HTTPError as error:
                if error.code != 409 or json.load(error).get("error") != f"{path} already exists":
                    raise
        try:   # N10-D-6: a manual timesheet row with a long unbroken label (once per serve.py)
            ts = api("/api/timesheet")
            if not any(m["label"].startswith("N10-D ") for m in ts.get("manual", [])):
                api("/api/timesheet/manual", {"week": ts["week"], "day": ts["days"][0], "label": "N10-D " + "W" * 150,
                                              "minutes": 30, "text": "long label"})
        except (urllib.error.HTTPError, KeyError):
            pass   # no timesheet: the check finds no row and passes
        r = ab("--init-script", os.path.join(SCANS, "errors.js"), "open", url, timeout=120)
        if not r.get("success"):
            print("gui.py: agent-browser could not open the GUI: %s" % r.get("error"), file=sys.stderr)
            return 2
        presets = [p for p in A.presets.split(",") if p]
        widths = [int(w) for w in A.widths.split(",") if w]
        if A.host_compact_only or A.approval_toast_only:
            host_compact_grid(approval_toasts=A.approval_toast_only)
            rc = 1 if FINDINGS else 0
            print(json.dumps(dict(ok=rc==0,scenario='HOST compact',screens=len(SCREENS),findings=FINDINGS,out=OUT)),flush=True)
            return rc
        if A.chrome_only:
            shell_chrome(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps(dict(ok=rc==0, scenario='shell chrome',screens=len(SCREENS),findings=FINDINGS,out=OUT)),flush=True)
            return rc
        if A.quiet_only:
            quiet_windows(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps({"ok": rc == 0, "scenario": "Quiet window", "screens": len(SCREENS), "findings": FINDINGS, "allowed": ALLOWED, "out": OUT}), flush=True)
            return rc

        if A.feedback_only:
            feedback_feedback(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps({"ok": rc == 0, "scenario": "feedback", "findings": FINDINGS, "out": OUT}), flush=True)
            return rc
        if A.security_settings_only:
            security_profiles(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps({"ok": rc == 0, "scenario": "Security redesign", "findings": FINDINGS, "out": OUT}), flush=True)
            return rc
        if A.security_required_only:
            security_required(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps({"ok": rc == 0, "scenario": "Required approvals", "findings": FINDINGS, "out": OUT}), flush=True)
            return rc
        if A.pen_fidelity_only:
            pen_fidelity(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps({"ok": rc == 0, "scenario": "Claude Pen fidelity", "findings": FINDINGS, "out": OUT}), flush=True)
            return rc
        if A.session_launcher_only:
            session_launcher(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps({"ok": rc == 0, "scenario": "Compact session launcher", "findings": FINDINGS, "out": OUT}), flush=True)
            return rc
        if A.session_images_only:
            with clipboard_access():
                session_images(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps({"ok": rc == 0, "scenario": "New session clipboard images", "findings": FINDINGS, "out": OUT}), flush=True)
            return rc
        if A.inbox_notifications_only:
            inbox_notifications(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps({"ok": rc == 0, "scenario": "Inbox notifications", "findings": FINDINGS, "out": OUT}), flush=True)
            return rc
        if A.session_feedback_only:
            session_feedback(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps({"ok": rc == 0, "scenario": "Session feedback", "findings": FINDINGS, "out": OUT}), flush=True)
            return rc
        if A.log_recovery_only:
            log_recovery(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps(dict(ok=rc == 0, scenario='Log recovery', findings=FINDINGS, allowed=ALLOWED, out=OUT)), flush=True)
            return rc
        if A.auto_title_only:
            automatic_session_titles(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps({"ok": rc == 0, "scenario": "Automatic session titles", "screens": len(SCREENS),
                              "findings": FINDINGS, "allowed": ALLOWED}), flush=True)
            return rc
        if A.servers_only:
            servers_remote(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps({"ok": rc == 0, "scenario": "Servers", "screens": len(SCREENS), "findings": FINDINGS, "out": OUT}), flush=True)
            return rc
        if A.settings_only:
            settings_redesign(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps({"ok": rc == 0, "scenario": "Settings A", "screens": len(SCREENS), "findings": FINDINGS, "out": OUT}), flush=True)
            return rc
        if A.navigation_only:
            navigation_pins(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps({"ok": rc == 0, "scenario": "Halo navigation", "widths": widths, "findings": FINDINGS, "out": OUT}), flush=True)
            return rc
        if A.sidebar_only or A.inspector_only:
            if A.sidebar_only:
                compact_sessions(widths)
            inspector_last_turn(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps({"ok": rc == 0, "scenario": "Sessions and Last turn" if A.sidebar_only else "Last turn inspector", "widths": widths,
                              "findings": FINDINGS, "out": OUT}), flush=True)
            return rc
        if A.limits_only:
            plan_limits(widths)
            rc = 1 if FINDINGS else 0
            print(json.dumps({"ok": rc == 0, "scenario": "plan limits", "widths": widths,
                              "findings": FINDINGS, "out": OUT}), flush=True)
            return rc
        if A.overview_only:
            for preset in presets:
                load_preset(preset)
                for width in widths:
                    CTX.update(preset=preset, width=width)
                    ab("set", "viewport", str(width), str(HEIGHT.get(width, 1080)))
                    overview_toggle()
            rc = 1 if FINDINGS else 0
            return rc
        if A.database_only:
            database_search_and_chooser(widths)
            rc = 1 if FINDINGS else 0
            return rc
        if A.alerts_only:
            recent_alerts(widths)
            rc = 1 if FINDINGS else 0
            return rc
        only = A.grid_only or A.approvals_only or A.security_tree or A.project_options_only or A.clipboard_only or A.walk_only
        if not only:
            automatic_session_titles(widths)
            inbox_notifications(widths)
            servers_remote(widths)
            navigation_pins(widths)
            recent_alerts(widths)
        if not only or A.approvals_only:
            allow_in_project()
        if A.walk_only or A.grid_only:
            walk_without_synthetic_spawn()
        print("== gui scenarios before the walks: %d s" % (time.time() - t0), flush=True)
        if A.security_tree:
            security_notice(widths)
            security_profiles(widths)
            disabled_controls()
        for preset in ([] if A.approvals_only or A.project_options_only or A.clipboard_only else presets):
            mods = load_preset(preset)
            for w in widths:
                if A.grid_only:
                    CTX.update(preset=preset, width=w)
                    ab("set", "viewport", str(w), str(HEIGHT.get(w, 1080)))
                    touch = None
                    if os.environ.get('PIPER_E2E_TOUCH_GRID') == '1':
                        # Keep CDP attached: a device preset alone leaves a fine pointer.
                        cdp = ab('get', 'cdp-url')['data']['cdpUrl']
                        touch = subprocess.Popen(['node', '-e', """
                          const ws = new WebSocket(process.argv[1]);
                          const timer = setTimeout(()=>process.exit(1),5000);
                          ws.onopen=()=>ws.send(JSON.stringify({id:1,method:'Target.getTargets'}));
                          ws.onmessage=e=>{const r=JSON.parse(e.data);if(r.error)process.exit(1);
                            if(r.id===1){const t=r.result.targetInfos.find(t=>t.type==='page'&&t.url.startsWith(process.argv[2]));
                              ws.send(JSON.stringify({id:2,method:'Target.attachToTarget',params:{targetId:t.targetId,flatten:true}}));
                            }else if(r.id===2){ws.send(JSON.stringify({id:3,sessionId:r.result.sessionId,method:'Emulation.setTouchEmulationEnabled',params:{enabled:true,maxTouchPoints:1}}));
                            }else if(r.id===3){clearTimeout(timer);console.log('READY');}
                          };
                        """, cdp, BASE], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                        if touch.stdout.readline().strip() != 'READY':
                            raise RuntimeError('touch emulation failed')
                        expect('touch grid media', js("matchMedia('(pointer: coarse)').matches"), 'grid must have an actual coarse pointer')
                    try:
                        grid_ux(mods)
                    finally:
                        if touch:
                            touch.terminate();touch.wait(timeout=10)
                else:
                    tw = time.time()
                    walk(preset, w, mods)
                    print("== gui walk %s %d: %d s" % (preset, w, time.time() - tw), flush=True)   # shard balance
        if not A.walk_only:
            if not A.grid_only and not A.project_options_only and not A.clipboard_only:
                session_cards(widths)
            if not A.grid_only and not A.approvals_only and not A.security_tree and not A.clipboard_only:
                project_options(widths)
            if A.clipboard_only or not (A.grid_only or A.approvals_only or A.security_tree or A.project_options_only):
                terminal_clipboard()
                files_clipboard()
                terminal_file_drop()   # last: it switches to the demo session
            if not only:
                quiet_windows(widths)
        rc = 1 if FINDINGS else 0
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        finding("harness", "error", "%s: %s" % (type(e).__name__, e))
        rc = 2
    finally:
        try:
            if TOKEN:
                api("/api/features", {"preset": "all", "onboarded": True})
        except Exception:  # noqa: BLE001
            pass
        ab("close", timeout=30)
        if serve:
            if serve.poll() is None:
                os.kill(serve.pid, signal.SIGTERM)   # by PID only; serve.py tears its own children down
            try:
                rest, _ = serve.communicate(timeout=60)
                log.append(rest or "")
            except subprocess.TimeoutExpired:
                os.kill(serve.pid, signal.SIGKILL)
                log.append("serve.py did not end in 60 s - killed\n")
            if "TORN DOWN" not in "".join(log):
                print("gui.py: serve.py did not report its teardown:\n" + "".join(log[-20:]), file=sys.stderr)
    if A.profile:
        print("GUI_PROFILE " + json.dumps(TIMINGS, sort_keys=True), flush=True)
    summary = {"ok": rc == 0, "rc": rc, "screens": len(SCREENS), "findings": FINDINGS, "allowed": ALLOWED,
               "runtime_s": round(time.time() - t0), "presets": A.presets, "widths": A.widths, "out": OUT}
    with open(os.path.join(OUT, "gui.json"), "w") as f:
        json.dump(dict(summary, screen_list=SCREENS), f, indent=1, ensure_ascii=False)
    print(json.dumps(summary, ensure_ascii=False))
    print("\n== gui.py: %d screens, %d findings, %d allowed, %d s  (%s)" % (len(SCREENS), len(FINDINGS), len(ALLOWED),
                                                                             summary["runtime_s"], OUT))
    return rc


BASE = TOKEN = DEMO_SID = DEMO_TITLE = SERVE_WORK = ""
SERVE_PROC = None
LONG = "docs/" + "very-long-file-name-" * 9 + "end  two spaces.md"
SEARCH_FIXTURE = "docs/search-fixture.md"
if __name__ == "__main__":
    sys.exit(main())
