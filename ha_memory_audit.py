#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ha_memory_audit.py — Full memory-usage review for Home Assistant + add-ons/apps.

Built from a live debugging session (2026-07-08) on a HAOS box where HA Core
ballooned to ~4 GB, exhausted swap and restarted ~10x/day.

What it does (each test is capability-checked; missing access => SKIPPED):
  [T1] Portainer / Docker  : per-container memory + CPU%, mem-limit/%, restart
                             count, uptime, add-on friendly names/versions
  [T2] Host                : RAM/swap, load avg vs cores, disk usage, cgroup
                             memory peak, non-core helper processes
  [T3] HA Core API         : components, entities, unavailable count, AND
                             per-integration footprint (state mem + entity/device
                             counts via the entity registry) + error-state setups
  [T4] HA container files  : custom components w/ version+disk size+pip reqs,
                             .storage size, per-second automations, slow-setup
                             integrations, recorder config, crash/fault logs
  [T5] Recorder DB         : per-table byte sizes, row counts, WAL size, top
                             churn entities, churn by integration group, events
  [T6] History             : restart/crash timeline, uptime distribution,
                             crash time-of-day histogram, memory history from
                             long-term statistics (correlates sawtooth w/ crashes)
  [T7] Profiler (safe)     : object-growth logging via profiler.start_log_objects
                             (never calls profiler.memory / guppy — it can
                             segfault a swap-starved instance; verified live)
  [T8] Live monitor        : sample container RAM every N sec, growth rate,
                             optional --wait-restart to measure from boot
  [A ] Advice              : prioritized recommendations generated from findings

Requires: Python 3.8+, stdlib only.

Usage:
  python ha_memory_audit.py --config ha_audit_config.json            # -> HTML report
  python ha_memory_audit.py --config cfg.json --format md            # markdown instead
  python ha_memory_audit.py --config cfg.json --format both -o audit # audit.html + audit.md
  python ha_memory_audit.py --portainer-url http://IP:9000 --portainer-token X \
      --ha-url http://IP:8123 --ha-token Y --live 15 --profiler 3
  python ha_memory_audit.py --config cfg.json --wait-restart --live 60
"""

import argparse
import base64
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

MB = 1024 * 1024

# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------

def log(msg):
    print("[*] %s" % msg, flush=True)

def warn(msg):
    print("[!] %s" % msg, flush=True)

# TLS certificates are verified unless --insecure (or "insecure": true in the config) is given.
INSECURE_TLS = False

def tls_context():
    """SSL context for every request: verifying by default, unverified only with --insecure."""
    ctx = ssl.create_default_context()
    if INSECURE_TLS:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx

def http_json(url, headers=None, data=None, method=None, timeout=30):
    """GET/POST returning parsed JSON (or raw bytes if not JSON)."""
    req = urllib.request.Request(
        url,
        data=json.dumps(data).encode() if data is not None else None,
        headers={**(headers or {}), **({"Content-Type": "application/json"} if data is not None else {})},
        method=method or ("POST" if data is not None else "GET"),
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=tls_context()) as r:
            raw = r.read()
    except (urllib.error.URLError, ssl.SSLError) as ex:
        if isinstance(getattr(ex, "reason", None), ssl.SSLCertVerificationError) \
                or isinstance(ex, ssl.SSLCertVerificationError):
            host = urllib.parse.urlsplit(url).hostname or "the server"
            raise RuntimeError("the certificate of %s could not be verified; use --insecure "
                               "only if it is your own self-signed certificate" % host) from None
        raise
    try:
        return json.loads(raw)
    except Exception:
        return raw

def fmt_mb(b):
    return "%.0f MB" % (b / MB)

def fmt_bytes(b):
    b = float(b or 0)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if b < 1024 or u == "TB":
            return "%.0f %s" % (b, u) if u in ("B", "KB") else "%.1f %s" % (b, u)
        b /= 1024

def fmt_dur(seconds):
    seconds = int(max(0, seconds))
    d, seconds = divmod(seconds, 86400)
    h, seconds = divmod(seconds, 3600)
    m, _ = divmod(seconds, 60)
    if d: return "%dd %dh" % (d, h)
    if h: return "%dh %dm" % (h, m)
    return "%dm" % m

def parse_iso(ts):
    """Parse Docker's RFC3339 StartedAt into epoch seconds (best-effort)."""
    if not ts:
        return None
    ts = ts.replace("Z", "")
    ts = re.sub(r"\.(\d{6})\d+", r".\1", ts)  # trim ns -> us
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(ts.split("+")[0], fmt).replace(tzinfo=timezone.utc).timestamp()
        except Exception:
            continue
    return None

# keyword -> "where to find & fix it in Home Assistant". First match wins.
HA_LOCATIONS = [
    (r"fire every second|time_pattern|automation",
     "**Settings -> Automations & Scenes -> Automations** - search each name below, open it, and switch "
     "the trigger from a time pattern to a state trigger. You can also edit them directly in "
     "`/config/automations.yaml` (File editor / Studio Code Server add-on). To confirm how often one "
     "runs, open the automation -> the 3-dot menu -> **Traces**."),
    (r"noisy sensor|flooding|recorder db|>100k|churn",
     "**Settings -> Devices & Services -> Entities** tab - paste the entity ID in the search box; the row "
     "shows which integration owns it. To stop recording it, edit `/config/recorder.yaml` and add it under "
     "`recorder:` -> `exclude:` -> `entity_globs:`. See live write volume in **Developer Tools -> Statistics**."),
    (r"purge_keep_days|WAL file|reclaim",
     "Edit `/config/recorder.yaml` (or `configuration.yaml`). Purge immediately from **Developer Tools -> "
     "Actions (Services)** -> run `recorder.purge` with the `repack` option enabled."),
    (r"restarts? .*day|crash cycle|restarted .*time",
     "**Settings -> System -> Logs** (top-right 3-dot menu -> 'Show raw logs' for the full file). Watchdog "
     "restarts show in the **Supervisor / add-on logs**. RAM & CPU history: **Settings -> System -> Hardware**."),
    (r"error/retry|stuck|not fully loaded|not loaded|setup_retry|setup_error",
     "**Settings -> Devices & Services** - the integration card shows a red 'Retrying setup' or 'Failed to set "
     "up'. Click it -> the 3-dot menu -> **Reload**, or **Delete** if you no longer use it."),
    (r"large attributes|attribute",
     "**Developer Tools -> States** - search the entity to see its attributes. Shrink them in the template/"
     "integration that creates it, or exclude its history in `/config/recorder.yaml`."),
    (r"large install|components|integration.*ram",
     "**Settings -> Devices & Services** - every card is one integration. Remove unused ones via the card's "
     "3-dot menu -> **Delete**."),
    (r"custom component|leftover|experiment",
     "Open `/config/custom_components/` with the **File editor** or **Studio Code Server** add-on (or the Samba "
     "share). Delete the unused folder AND remove its lines from your YAML, then **Settings -> System -> Restart**. "
     "If installed via **HACS**, remove it there instead."),
    (r"stopped containers|prune",
     "**Portainer -> Containers** - filter to 'Stopped/Exited', tick them and **Remove**. Or from the SSH "
     "add-on: `docker container prune`."),
    (r"disabled entities",
     "**Settings -> Devices & Services -> Entities** tab -> filter icon -> **Status: Disabled**. These usually "
     "come from removed devices - delete the stale device to clear them."),
    (r"unavailable|unknown",
     "**Settings -> Devices & Services -> Entities** tab -> filter -> **Status: Unavailable**. Also visible in "
     "**Developer Tools -> States**. Remove the dead device under its integration to stop it loading."),
    (r"swap|overcommit|memory peak|cpu is saturated|host",
     "**Settings -> System -> Hardware** (RAM/CPU) and **Settings -> System -> Storage** (disk). Set per-add-on "
     "memory limits under each add-on -> **Configuration**."),
    (r"disk .* full",
     "**Settings -> System -> Storage**. Clear old backups (**Settings -> System -> Backups**), purge the "
     "recorder, and move large media off the system disk."),
    (r"restart frequently|high restart",
     "**Portainer -> Containers** -> click the container -> **Logs** to see why it keeps dying. Add-on version: "
     "the add-on's page -> **Configuration**."),
    (r"slow|takes \d+s|start",
     "**Settings -> System -> Logs** - search 'Setup of domain'. The integration itself is under **Settings -> "
     "Devices & Services**."),
]

# a `seconds: /N` time pattern only earns advice when it fires this often (seconds) or faster
FAST_AUTOMATION_MAX_S = 5

def fast_automation_advice(found):
    """(title, detail, items) for the [alias, interval_s] pairs that fire too often, or None if none do."""
    fast = [(al, secs) for al, secs in found if secs <= FAST_AUTOMATION_MAX_S]
    if not fast:
        return None
    quickest, slowest = min(s for _, s in fast), max(s for _, s in fast)
    if slowest == 1:
        title = "%d automation(s) fire every second" % len(fast)
    else:
        title = "%d automation(s) fire every %d seconds or faster" % (len(fast), slowest)
    if quickest == slowest:
        load = "time_pattern /%d creates ~%s" % (quickest, format(86400 // quickest, ","))
    else:
        load = "time_pattern /%d to /%d creates ~%s to ~%s" % (
            quickest, slowest, format(86400 // slowest, ","), format(86400 // quickest, ","))
    detail = (load + " trigger evaluations/day each, plus event and recorder churn. Rework: trigger on the "
              "input_boolean turning on, then loop with a `repeat` + `delay` while it is on.")
    return title, detail, ["%s  (every %d s)" % (al, secs) for al, secs in fast]

def ha_location(text):
    t = (text or "").lower()
    for pat, loc in HA_LOCATIONS:
        if re.search(pat, t):
            return loc
    return "**Settings -> System** and **Settings -> Devices & Services**."

def addon_cell(friendly, name):
    """Name cell of the container table. Markdown only: the HTML renderer escapes raw tags."""
    if friendly and friendly.lower() not in name.lower():
        return "%s (`%s`)" % (friendly, name)
    return friendly or name

def docker_cpu_pct(st):
    """Compute CPU% from a Docker stats snapshot (stream=false gives 2 reads)."""
    try:
        c = st["cpu_stats"]; p = st["precpu_stats"]
        cd = c["cpu_usage"]["total_usage"] - p["cpu_usage"]["total_usage"]
        sd = c.get("system_cpu_usage", 0) - p.get("system_cpu_usage", 0)
        ncpu = c.get("online_cpus") or len(c["cpu_usage"].get("percpu_usage") or [1])
        if sd > 0 and cd >= 0:
            return round(cd / sd * ncpu * 100, 1)
    except Exception:
        pass
    return None

def ascii_spark(values, width=60):
    """ASCII sparkline (report-safe on any console)."""
    if not values:
        return ""
    chars = " .:-=+*#%@"
    lo, hi = min(values), max(values)
    if hi == lo:
        hi = lo + 1
    # downsample to width
    if len(values) > width:
        step = len(values) / width
        values = [values[int(i * step)] for i in range(width)]
    return "".join(chars[min(int((v - lo) / (hi - lo) * (len(chars) - 1)), len(chars) - 1)] for v in values)


# --------------------------------------------------------------------------
# HTML rendering (self-contained, light/dark, no external assets)
# --------------------------------------------------------------------------

HTML_CSS = """
:root{--bg:#f4f6f9;--card:#ffffff;--fg:#1c2733;--muted:#5b6b7c;--line:#dde4ec;
--accent:#2563eb;--pre:#f0f3f7;--rowalt:#f7f9fc;--p1:#dc2626;--p2:#d97706;--p3:#64748b;
--good:#16a34a;--wherebg:#eef4ff;--whereln:#bcd4ff}
@media (prefers-color-scheme: dark){
:root{--bg:#0d1117;--card:#161b22;--fg:#e6edf3;--muted:#8b98a9;--line:#2b3442;
--accent:#4d8dff;--pre:#0f141b;--rowalt:#1b2230;--p1:#f87171;--p2:#fbbf24;--p3:#94a3b8;
--good:#4ade80;--wherebg:#132033;--whereln:#26405f}}
*{box-sizing:border-box}
body{margin:0;padding:20px 12px;background:var(--bg);color:var(--fg);
font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
.rhead{max-width:1180px;margin:0 auto 14px}
h1{font-size:24px;margin:0 0 3px}
.meta{color:var(--muted);font-size:13px}
.layout{display:flex;gap:22px;max-width:1180px;margin:0 auto;align-items:flex-start}
.sidebar{position:sticky;top:14px;flex:0 0 252px;max-height:calc(100vh - 28px);overflow:auto;
background:var(--card);border:1px solid var(--line);border-radius:12px;padding:8px}
.navgroup{font-size:10.5px;text-transform:uppercase;letter-spacing:.6px;color:var(--muted);
margin:12px 10px 4px;font-weight:700}
.navlink{display:block;padding:7px 10px;border-radius:8px;color:var(--fg);text-decoration:none;
font-size:13px;cursor:pointer;border:none;background:none;width:100%;text-align:left}
.navlink:hover{background:var(--pre)}
.navlink.active{background:var(--accent);color:#fff}
.navlink .badge{float:right;margin:0}
main{flex:1 1 auto;min-width:0}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:18px 24px;box-shadow:0 1px 3px rgba(0,0,0,.06)}
.page{display:block;margin-bottom:16px}
body.js .page{display:none}
body.js .page.active{display:block}
h2{font-size:19px;margin:0 0 14px;padding-bottom:8px;border-bottom:2px solid var(--line)}
table{border-collapse:collapse;width:100%;margin:10px 0;font-size:14px}
th{text-align:left;padding:7px 10px;border-bottom:2px solid var(--line);color:var(--muted);
font-weight:600;white-space:nowrap}
td{padding:6px 10px;border-bottom:1px solid var(--line)}
tbody tr:nth-child(even){background:var(--rowalt)}
.tblwrap{overflow-x:auto}
pre{background:var(--pre);border:1px solid var(--line);border-radius:8px;padding:12px 14px;
overflow-x:auto;font:12.5px/1.5 ui-monospace,Consolas,monospace}
code{background:var(--pre);border:1px solid var(--line);border-radius:4px;
padding:1px 5px;font:12.5px ui-monospace,Consolas,monospace}
ul,ol{margin:8px 0;padding-left:24px}
li{margin:4px 0}
.tiles{list-style:none;display:flex;flex-wrap:wrap;gap:10px;padding:0;margin:12px 0}
.tiles li{flex:1 1 250px;background:var(--pre);border:1px solid var(--line);
border-radius:10px;padding:10px 14px;margin:0;font-size:14px}
.badge{display:inline-block;font-size:11px;font-weight:700;letter-spacing:.4px;
border-radius:5px;padding:2px 8px;margin-right:6px;color:#fff}
.badge.p1{background:var(--p1)} .badge.p2{background:var(--p2)} .badge.p3{background:var(--p3)}
.problem{font-size:15px;margin:10px 0 16px}
.affected{list-style:none;padding:0;margin:8px 0 16px;display:flex;flex-wrap:wrap;gap:6px}
.affected li{background:var(--pre);border:1px solid var(--line);border-radius:6px;
padding:5px 10px;margin:0;font:12.5px ui-monospace,Consolas,monospace}
.afpager{display:flex;align-items:center;gap:12px;margin:2px 0 16px}
.afpager button{background:var(--card);border:1px solid var(--line);border-radius:7px;
padding:5px 12px;color:var(--fg);cursor:pointer;font-size:12.5px}
.afpager button:hover:not(:disabled){border-color:var(--accent);color:var(--accent)}
.afpager button:disabled{opacity:.4;cursor:default}
.afinfo{color:var(--muted);font-size:12.5px}
.advlist{margin-top:14px}
details.adv{border:1px solid var(--line);border-radius:10px;margin:8px 0;padding:0 16px;background:var(--card)}
details.adv[open]{border-color:var(--accent)}
details.adv summary{cursor:pointer;padding:12px 0;list-style:none;font-size:14.5px}
details.adv summary::-webkit-details-marker{display:none}
details.adv summary:before{content:"\\25B8";margin-right:9px;color:var(--muted)}
details.adv[open] summary:before{content:"\\25BE";color:var(--accent)}
details.adv[open] summary{border-bottom:1px solid var(--line);margin-bottom:10px}
details.adv .badge{vertical-align:1px}
.ret{color:var(--muted);font-weight:400;font-size:13px}
.where{background:var(--wherebg);border:1px solid var(--whereln);border-radius:10px;
padding:12px 16px;margin:6px 0}
.where h4{margin:0 0 6px;font-size:13px;color:var(--accent)}
.seclabel{font-size:11px;font-weight:700;letter-spacing:.5px;color:var(--muted);
text-transform:uppercase;margin:16px 0 4px}
.pager{display:flex;justify-content:space-between;margin-top:18px;gap:8px}
.pager button{background:var(--card);border:1px solid var(--line);border-radius:8px;
padding:8px 14px;color:var(--fg);cursor:pointer;font-size:13px}
.pager button:hover:not(:disabled){border-color:var(--accent);color:var(--accent)}
.pager button:disabled{opacity:.4;cursor:default}
em{color:var(--muted)}
.skipnote{color:var(--muted);font-style:italic}
footer{color:var(--muted);font-size:12px;text-align:center;margin:18px auto 0;max-width:1180px}
@media(max-width:760px){
.layout{flex-direction:column}
.sidebar{position:static;flex:auto;max-height:none;width:100%}
}
"""

def _html_inline(s):
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\[P([123])\]", lambda m: '<span class="badge p%s">P%s</span>' % (m.group(1), m.group(1)), s)
    return s

def _nav_label(title):
    """Shorten a long section title for the sidebar."""
    t = re.sub(r"\s*\(.*", "", title)          # drop parenthetical
    return t if len(t) <= 40 else t[:38] + "..."

def _blocks_to_html(lines, cur_h2=""):
    """Render a list of markdown lines (one section's body) into HTML string."""
    out = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("```"):
            block = []; i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                block.append(lines[i]); i += 1
            i += 1
            esc = "\n".join(b.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") for b in block)
            out.append("<pre>%s</pre>" % esc); continue
        if ln.startswith("|"):
            buf = []
            while i < len(lines) and lines[i].startswith("|"):
                buf.append(lines[i]); i += 1
            rows = [[c.strip() for c in r.strip().strip("|").split("|")] for r in buf]
            hdr = rows[0]
            data = rows[2:] if len(rows) > 1 and set("".join(rows[1])) <= set(":- ") else rows[1:]
            t = ['<div class="tblwrap"><table><thead><tr>']
            t += ["<th>%s</th>" % _html_inline(c) for c in hdr]
            t.append("</tr></thead><tbody>")
            for r in data:
                t.append("<tr>" + "".join("<td>%s</td>" % _html_inline(c) for c in r) + "</tr>")
            t.append("</tbody></table></div>")
            out.append("".join(t)); continue
        if re.match(r"^- ", ln):
            items = []
            while i < len(lines) and re.match(r"^- ", lines[i]):
                items.append(lines[i][2:]); i += 1
            cls = ' class="tiles"' if "Executive summary" in cur_h2 else ""
            out.append("<ul%s>%s</ul>" % (cls, "".join("<li>%s</li>" % _html_inline(x) for x in items)))
            continue
        if re.match(r"^_.*_$", ln.strip()):
            out.append('<p class="skipnote">%s</p>' % _html_inline(ln.strip().strip("_")))
            i += 1; continue
        if ln.strip():
            out.append("<p>%s</p>" % _html_inline(ln))
        i += 1
    return "\n".join(out)

# short label describing what an advice item's "Affected" list returns
RETURNS_LABELS = [
    (r"automation", "automation names"),
    (r"noisy sensor|flooding", "entities + row counts"),
    (r"restarts?|crash cycle", "restart timestamps"),
    (r"error/retry|stuck|not loaded", "integration(s) + reason"),
    (r"attribute", "entities + size"),
    (r"custom components installed", "components + version + size"),
    (r"leftover|dev", "component folders"),
    (r"large install|components", "loaded components"),
    (r"recorder db|reclaim", "tables + size + %"),
    (r"stopped container|prune", "container names"),
    (r"restart frequently|high restart", "containers + counts"),
    (r"disabled entities", "entities"),
    (r"unavailable|unknown", "entities"),
]

def returns_label(title):
    t = title.lower()
    for pat, lab in RETURNS_LABELS:
        if re.search(pat, t):
            return lab
    return "items"

def _returns_text(a):
    n = len(a["items"])
    return ("%d %s" % (n, returns_label(a["title"]))) if n else "guidance only"

def _advice_index_page_html(advice, playbook):
    """A single 'Advice' page: overview table + one expandable panel per item."""
    h = ['<h2>Advice (prioritized)</h2>',
         '<p class="skipnote">%d findings. Each row expands to its full list of affected items and where '
         'to fix it in Home Assistant.</p>' % len(advice)]
    # at-a-glance overview table
    h.append('<div class="tblwrap"><table><thead><tr><th>#</th><th>Priority</th><th>Issue</th>'
             '<th>Returns</th></tr></thead><tbody>')
    for i, a in enumerate(advice, 1):
        h.append('<tr><td>%d</td><td><span class="badge p%d">P%d</span></td><td>%s</td><td>%s</td></tr>'
                 % (i, a["prio"], a["prio"], _html_inline(a["title"]), _html_inline(_returns_text(a))))
    h.append('</tbody></table></div>')
    # expandable detail panels (native <details>, works without JS)
    h.append('<div class="advlist">')
    per = 24
    for i, a in enumerate(advice, 1):
        n = len(a["items"])
        p = ['<details class="adv"><summary><span class="badge p%d">P%d</span> %d. %s '
             '<span class="ret">&mdash; %s</span></summary>'
             % (a["prio"], a["prio"], i, _html_inline(a["title"]), _html_inline(_returns_text(a)))]
        p.append('<div class="seclabel">The problem</div><p class="problem">%s</p>' % _html_inline(a["detail"]))
        if a["items"]:
            p.append('<div class="seclabel">Affected (%d)</div>' % n)
            lis = "".join("<li>%s</li>" % _html_inline(str(x)) for x in a["items"])
            cls = "affected paged" if n > per else "affected"
            p.append('<ul class="%s" data-per="%d">%s</ul>' % (cls, per, lis))
        p.append('<div class="where"><h4>&#128205; Where to find &amp; fix it in Home Assistant</h4>'
                 '<div>%s</div></div>' % _html_inline(a["where"]))
        p.append('</details>')
        h.append("".join(p))
    h.append('</div>')
    if playbook:
        h.append('<div class="seclabel">Playbook &amp; next steps</div><p>%s</p>' % _html_inline(playbook))
    return "\n".join(h)

def md_to_html(md, title="Home Assistant memory audit", advice=None, playbook=None):
    """Render the report body + structured advice into a paged, self-contained HTML app."""
    lines = md.splitlines()
    header = []          # h1 + meta (fixed at top)
    pages = []           # [{id,label,group,html}]
    cur_lines = None
    cur_title = None

    def flush():
        if cur_title is not None:
            pages.append({"id": "pg%d" % len(pages), "label": _nav_label(cur_title),
                          "group": "Report", "title": cur_title,
                          "html": _blocks_to_html(cur_lines, cur_title)})

    for ln in lines:
        if ln.startswith("# ") and not ln.startswith("## "):
            header.append("<h1>%s</h1>" % _html_inline(ln[2:]))
        elif ln.startswith("Generated: "):
            header.append('<div class="meta">%s</div>' % _html_inline(ln))
        elif ln.startswith("## "):
            flush()
            cur_title = ln[3:]
            cur_lines = []
        elif cur_lines is not None:
            cur_lines.append(ln)
    flush()

    # single advice page (overview table + expandable per-item panels)
    if advice:
        pages.append({"id": "advice", "label": "Advice (prioritized)", "group": "Fix it",
                      "title": "Advice (prioritized)",
                      "html": _advice_index_page_html(advice, playbook)})

    # sidebar nav (grouped, in page order)
    nav = []
    last_group = None
    for idx, p in enumerate(pages):
        if p["group"] != last_group:
            nav.append('<div class="navgroup">%s</div>' % p["group"])
            last_group = p["group"]
        badge = '<span class="badge p%d">P%d</span>' % (p["prio"], p["prio"]) if p.get("prio") else ""
        nav.append('<button class="navlink" data-pg="%s"%s>%s%s</button>' %
                   (p["id"], ' data-first="1"' if idx == 0 else "",
                    _html_inline(p["label"]), badge))

    # page sections with prev/next pagers
    sections = []
    for idx, p in enumerate(pages):
        prev_id = pages[idx - 1]["id"] if idx > 0 else ""
        next_id = pages[idx + 1]["id"] if idx < len(pages) - 1 else ""
        pager = ('<div class="pager">'
                 '<button class="pgprev" data-go="%s"%s>&#8592; Prev</button>'
                 '<button class="pgnext" data-go="%s"%s>Next &#8594;</button></div>'
                 % (prev_id, "" if prev_id else " disabled",
                    next_id, "" if next_id else " disabled"))
        sections.append('<section class="page%s" id="%s"><div class="card">%s%s</div></section>'
                        % (" active" if idx == 0 else "", p["id"], p["html"], pager))

    js = """
(function(){var b=document.body;b.classList.add('js');
function show(id){var pgs=document.querySelectorAll('.page');for(var i=0;i<pgs.length;i++)pgs[i].classList.remove('active');
var el=document.getElementById(id);if(!el){el=pgs[0];id=el.id;}el.classList.add('active');
var lk=document.querySelectorAll('.navlink');for(var j=0;j<lk.length;j++)lk[j].classList.toggle('active',lk[j].getAttribute('data-pg')===id);
if(history.replaceState)history.replaceState(null,'','#'+id);window.scrollTo(0,0);}
document.addEventListener('click',function(e){var t=e.target.closest('[data-pg],[data-go]');if(!t)return;
var id=t.getAttribute('data-pg')||t.getAttribute('data-go');if(id){e.preventDefault();show(id);}});
var h=location.hash.replace('#','');show(document.getElementById(h)?h:document.querySelector('.page').id);
// paginate long "Affected" lists in place
document.querySelectorAll('ul.affected.paged').forEach(function(ul){
var per=+ul.getAttribute('data-per')||24,items=[].slice.call(ul.children),tot=items.length;
if(tot<=per)return;var pg=0,np=Math.ceil(tot/per);
var bar=document.createElement('div');bar.className='afpager';
var prev=document.createElement('button');prev.textContent='← Prev';
var next=document.createElement('button');next.textContent='Next →';
var info=document.createElement('span');info.className='afinfo';
bar.appendChild(prev);bar.appendChild(info);bar.appendChild(next);
ul.parentNode.insertBefore(bar,ul.nextSibling);
function draw(){for(var k=0;k<tot;k++)items[k].style.display=(k>=pg*per&&k<(pg+1)*per)?'':'none';
info.textContent=(pg*per+1)+'-'+Math.min((pg+1)*per,tot)+' of '+tot;
prev.disabled=pg===0;next.disabled=pg===np-1;}
prev.addEventListener('click',function(){if(pg>0){pg--;draw();}});
next.addEventListener('click',function(){if(pg<np-1){pg++;draw();}});
draw();});})();
"""
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>%s</title><style>%s</style></head><body>"
            "<div class='rhead'>%s</div>"
            "<div class='layout'><aside class='sidebar'><nav>%s</nav></aside>"
            "<main>%s</main></div>"
            "<footer>generated by ha_memory_audit.py &middot; click items in the sidebar to navigate</footer>"
            "<script>%s</script></body></html>"
            % (title, HTML_CSS, "\n".join(header), "\n".join(nav), "\n".join(sections), js))


# --------------------------------------------------------------------------
# Portainer client (also used as docker-exec transport into the HA container)
# --------------------------------------------------------------------------

class Portainer:
    def __init__(self, url, token, endpoint_id=None):
        self.base = url.rstrip("/")
        self.hdr = {"X-API-Key": token}
        self.endpoint_id = endpoint_id
        self.docker = None

    def verify(self):
        eps = http_json(self.base + "/api/endpoints", self.hdr)
        if not isinstance(eps, list) or not eps:
            raise RuntimeError("no endpoints visible with this token")
        if self.endpoint_id is None:
            self.endpoint_id = eps[0]["Id"]
        self.docker = "%s/api/endpoints/%s/docker" % (self.base, self.endpoint_id)
        return True

    def containers(self, all=True):
        return http_json("%s/containers/json?all=%d" % (self.docker, 1 if all else 0), self.hdr)

    def inspect(self, cid):
        return http_json("%s/containers/%s/json" % (self.docker, cid), self.hdr)

    def stats(self, cid):
        return http_json("%s/containers/%s/stats?stream=false" % (self.docker, cid), self.hdr, timeout=45)

    def info(self):
        return http_json(self.docker + "/info", self.hdr)

    def logs(self, cid, tail=2000):
        raw = http_json("%s/containers/%s/logs?stdout=1&stderr=1&tail=%d" % (self.docker, cid, tail), self.hdr)
        if isinstance(raw, (bytes, bytearray)):
            txt = raw.decode("utf-8", errors="replace")
        else:
            txt = str(raw)
        # strip docker stream-multiplex headers / control bytes
        return re.sub(r"[\x00-\x08\x0b-\x1f]", "", txt)

    def exec(self, cid, cmd, timeout=180):
        """Run sh -c <cmd> inside a container, return combined output text."""
        e = http_json("%s/containers/%s/exec" % (self.docker, cid), self.hdr,
                      data={"AttachStdout": True, "AttachStderr": True, "Tty": True,
                            "Cmd": ["sh", "-c", cmd]})
        out = http_json("%s/exec/%s/start" % (self.docker, e["Id"]), self.hdr,
                        data={"Detach": False, "Tty": True}, timeout=timeout)
        if isinstance(out, (bytes, bytearray)):
            return out.decode("utf-8", errors="replace")
        return json.dumps(out)

    def exec_py(self, cid, py_source, timeout=300):
        """Run a python3 snippet inside the container (base64 to dodge quoting).
        The snippet must print a single JSON object as its last line."""
        b64 = base64.b64encode(py_source.encode()).decode()
        out = self.exec(cid, 'python3 -c "import base64;exec(base64.b64decode(\'%s\').decode())"' % b64,
                        timeout=timeout)
        for line in reversed(out.strip().splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    return json.loads(line)
                except Exception:
                    continue
        raise RuntimeError("no JSON in exec output: %s" % out[:300])


# --------------------------------------------------------------------------
# Home Assistant REST client
# --------------------------------------------------------------------------

class HomeAssistant:
    def __init__(self, url, token):
        self.base = url.rstrip("/")
        self.hdr = {"Authorization": "Bearer " + token}

    def verify(self):
        cfg = http_json(self.base + "/api/config", self.hdr)
        if not isinstance(cfg, dict) or "version" not in cfg:
            raise RuntimeError("unexpected /api/config response")
        return cfg

    def states(self):
        return http_json(self.base + "/api/states", self.hdr, timeout=90)

    def call(self, domain, service, data=None, timeout=60):
        return http_json("%s/api/services/%s/%s" % (self.base, domain, service),
                         self.hdr, data=data or {}, timeout=timeout)

    def config_entries(self):
        """Live config entries incl. runtime 'state' (loaded/setup_error/setup_retry).
        Not available from .storage - runtime state is not persisted."""
        try:
            r = http_json(self.base + "/api/config/config_entries/entry", self.hdr, timeout=30)
            return r if isinstance(r, list) else None
        except Exception:
            return None

    def ensure_profiler(self):
        cfg = http_json(self.base + "/api/config", self.hdr)
        if "profiler" in cfg.get("components", []):
            return True
        flow = http_json(self.base + "/api/config/config_entries/flow", self.hdr,
                         data={"handler": "profiler", "show_advanced_options": False})
        if isinstance(flow, dict) and flow.get("type") == "form":
            res = http_json("%s/api/config/config_entries/flow/%s" % (self.base, flow["flow_id"]),
                            self.hdr, data={})
            return isinstance(res, dict) and res.get("type") == "create_entry"
        return isinstance(flow, dict) and flow.get("type") == "create_entry"


# --------------------------------------------------------------------------
# in-container python snippets (run via Portainer exec)
# --------------------------------------------------------------------------

DB_ANALYSIS_PY = r'''
import sqlite3, json, collections, os, glob
out = {"ok": True}
try:
    db = "/config/home-assistant_v2.db"
    out["db_size_mb"] = round(os.path.getsize(db) / 1048576, 1) if os.path.exists(db) else None
    for aux in ("-wal", "-shm"):
        try: out["wal_mb" if aux == "-wal" else "shm_mb"] = round(os.path.getsize(db + aux) / 1048576, 1)
        except Exception: pass
    con = sqlite3.connect("file:%s?mode=ro" % db, uri=True, timeout=30)
    cur = con.cursor()
    cur.execute("SELECT COUNT(*) FROM states")
    out["state_rows"] = cur.fetchone()[0]
    # distinct recorded entities + row counts of the big tables
    tbls = {}
    for t in ("states", "events", "statistics", "statistics_short_term",
              "states_meta", "statistics_meta", "state_attributes"):
        try:
            cur.execute("SELECT COUNT(*) FROM %s" % t); tbls[t] = cur.fetchone()[0]
        except Exception: pass
    out["table_rows"] = tbls
    # per-table byte sizes via dbstat (if available)
    try:
        cur.execute("SELECT name, SUM(pgsize) FROM dbstat GROUP BY name ORDER BY 2 DESC LIMIT 12")
        out["table_bytes"] = [[n, b] for n, b in cur.fetchall()]
    except Exception as ex:
        out["dbstat_err"] = str(ex)
    cur.execute("""SELECT sm.entity_id, COUNT(*) c FROM states s
                   JOIN states_meta sm ON s.metadata_id=sm.metadata_id
                   GROUP BY s.metadata_id ORDER BY c DESC LIMIT 30""")
    top = cur.fetchall()
    out["top_entities"] = [[e, c] for e, c in top]
    groups = collections.Counter()
    cur.execute("""SELECT sm.entity_id, COUNT(*) c FROM states s
                   JOIN states_meta sm ON s.metadata_id=sm.metadata_id
                   GROUP BY s.metadata_id""")
    for eid, c in cur.fetchall():
        if "system_monitor" in eid: g = "system_monitor"
        elif eid.startswith("sensor.udm") or "unifi" in eid: g = "unifi"
        else: g = eid.split(".")[0]
        groups[g] += c
    out["churn_groups"] = groups.most_common(20)
    # events
    try:
        cur.execute("""SELECT et.event_type, COUNT(*) c FROM events e
                       JOIN event_types et ON e.event_type_id=et.event_type_id
                       GROUP BY e.event_type_id ORDER BY c DESC LIMIT 12""")
        out["event_types"] = cur.fetchall()
    except Exception as ex:
        out["event_types_err"] = str(ex)
    # restart history
    try:
        cur.execute("SELECT event_type_id, event_type FROM event_types WHERE event_type IN ('homeassistant_start','homeassistant_stop')")
        ids = dict((n, i) for i, n in cur.fetchall())
        starts, stops = [], 0
        if "homeassistant_start" in ids:
            cur.execute("SELECT time_fired_ts FROM events WHERE event_type_id=? ORDER BY time_fired_ts", (ids["homeassistant_start"],))
            starts = [r[0] for r in cur.fetchall()]
        if "homeassistant_stop" in ids:
            cur.execute("SELECT COUNT(*) FROM events WHERE event_type_id=?", (ids["homeassistant_stop"],))
            stops = cur.fetchone()[0]
        out["starts"] = starts
        out["stops"] = stops
    except Exception as ex:
        out["restarts_err"] = str(ex)
    # memory history from long-term statistics
    try:
        cur.execute("SELECT id, statistic_id FROM statistics_meta WHERE statistic_id LIKE '%memory%'")
        metas = cur.fetchall()
        out["memory_stat_ids"] = [m[1] for m in metas]
        pick = None
        for mid, sid in metas:
            if "memory_use" in sid or "memory_usage" in sid:
                pick = (mid, sid); break
        if not pick and metas:
            pick = metas[0]
        if pick:
            import time as _t
            since = _t.time() - 14 * 86400
            cur.execute("SELECT start_ts, mean, max FROM statistics WHERE metadata_id=? AND start_ts>? ORDER BY start_ts", (pick[0], since))
            rows = cur.fetchall()
            out["memory_history"] = {"id": pick[1],
                "rows": [[round(r[0]), round(r[1] or 0, 1), round(r[2] or 0, 1)] for r in rows]}
    except Exception as ex:
        out["memhist_err"] = str(ex)
    con.close()
except Exception as ex:
    out = {"ok": False, "error": str(ex)}
print(json.dumps(out))
'''

# Runs inside the HA container as the first part of FILES_PY; kept separate so it can be tested on its own.
TIME_PATTERN_PY = r'''
import re
def scan_time_patterns(txt):
    # [[alias, interval in seconds], ...] for automation blocks that have a `seconds: /N` time pattern
    found = []
    for b in re.split(r"\n- ", txt):
        # an automation can have several time-pattern triggers: its fastest one counts
        secs = [int(n) for n in re.findall(r"seconds:\s*['\"]?/(\d+)", b) if int(n) >= 1]
        if not secs: continue
        al = re.search(r"alias:\s*['\"]?([^'\"\n]+)", b)
        found.append([al.group(1).strip() if al else "?", min(secs)])
    return found
'''

FILES_PY = TIME_PATTERN_PY + r'''
import json, os, glob, re
def dirsize(path):
    t = 0
    for root, dirs, files in os.walk(path):
        for f in files:
            try: t += os.path.getsize(os.path.join(root, f))
            except Exception: pass
    return t
out = {"ok": True}
try:
    cc = "/config/custom_components"
    comps = []
    if os.path.isdir(cc):
        for name in sorted(os.listdir(cc)):
            d = os.path.join(cc, name)
            if not os.path.isdir(d): continue
            ver, reqs = "", []
            try:
                man = json.load(open(os.path.join(d, "manifest.json"), encoding="utf-8"))
                ver = man.get("version", "")
                reqs = man.get("requirements", []) or []
            except Exception: pass
            comps.append({"name": name, "version": ver, "size": dirsize(d), "reqs": len(reqs)})
    out["custom_components"] = comps
    logs = {}
    for f in glob.glob("/config/home-assistant.log*"):
        logs[os.path.basename(f)] = os.path.getsize(f)
    out["log_files"] = logs
    out["has_fault_log"] = os.path.exists("/config/home-assistant.log.fault")
    # .storage total (registries, restore_state, etc - all held in RAM)
    try: out["storage_size"] = dirsize("/config/.storage")
    except Exception: pass
    # setup timing from log: "Setup of domain X took Y seconds"
    try:
        setup = []
        for lf in ("/config/home-assistant.log", "/config/home-assistant.log.1"):
            if not os.path.exists(lf): continue
            for line in open(lf, encoding="utf-8", errors="replace"):
                m = re.search(r"Setup of domain (\S+) took ([\d.]+) seconds", line)
                if m: setup.append([m.group(1), float(m.group(2))])
            if setup: break
        setup.sort(key=lambda x: -x[1])
        out["slow_setup"] = setup[:15]
    except Exception as ex:
        out["setup_err"] = str(ex)
    # automations on a `seconds: /N` time_pattern
    fast = []
    try:
        fast = scan_time_patterns(open("/config/automations.yaml", encoding="utf-8", errors="replace").read())
    except Exception as ex:
        out["autom_err"] = str(ex)
    out["fast_automations"] = fast
    # recorder config
    rec = {}
    for path in ("/config/recorder.yaml", "/config/configuration.yaml"):
        try:
            t = open(path, encoding="utf-8", errors="replace").read()
            m = re.search(r"purge_keep_days:\s*(\d+)", t)
            if m: rec["purge_keep_days"] = int(m.group(1))
        except Exception:
            pass
    out["recorder"] = rec
    # warnings summary in current log
    try:
        wl = []
        with open("/config/home-assistant.log", encoding="utf-8", errors="replace") as f:
            for line in f:
                if "WARNING" in line or "ERROR" in line:
                    wl.append(line[24:200].strip())
        import collections
        out["log_warnings"] = collections.Counter(wl).most_common(15)
    except Exception:
        out["log_warnings"] = []
except Exception as ex:
    out = {"ok": False, "error": str(ex)}
print(json.dumps(out))
'''

REGISTRY_PY = r'''
import json, collections
out = {"ok": True}
try:
    reg = json.load(open("/config/.storage/core.entity_registry", encoding="utf-8"))
    ents = reg["data"]["entities"]
    per_platform = collections.Counter()
    disabled = collections.Counter()
    hidden = collections.Counter()
    ent_platform = {}
    disabled_ids = []
    for e in ents:
        p = e.get("platform") or "?"
        per_platform[p] += 1
        ent_platform[e["entity_id"]] = p
        if e.get("disabled_by"):
            disabled[p] += 1
            if len(disabled_ids) < 750:
                disabled_ids.append("%s  [%s, off: %s]" % (e["entity_id"], p, e.get("disabled_by")))
        if e.get("hidden_by"): hidden[p] += 1
    out["registered_entities"] = len(ents)
    out["per_platform"] = per_platform.most_common(60)
    out["disabled_total"] = sum(disabled.values())
    out["disabled_by_platform"] = disabled.most_common(15)
    out["disabled_entities"] = disabled_ids
    out["ent_platform"] = ent_platform
    # config entries: integration setups + their state (loaded / setup_error / ...)
    try:
        ce = json.load(open("/config/.storage/core.config_entries", encoding="utf-8"))
        entries = ce["data"]["entries"]
        by_domain = collections.Counter(e["domain"] for e in entries)
        states = collections.Counter(e.get("state", "?") for e in entries)
        errors = [[e["domain"], e.get("title", ""), e.get("state")] for e in entries
                  if e.get("state") not in ("loaded", None)]
        out["config_entries_total"] = len(entries)
        out["config_by_domain"] = by_domain.most_common(40)
        out["config_states"] = states.most_common()
        out["config_errors"] = errors[:30]
    except Exception as ex:
        out["config_err"] = str(ex)
    # device registry count
    try:
        dev = json.load(open("/config/.storage/core.device_registry", encoding="utf-8"))
        out["device_count"] = len(dev["data"]["devices"])
    except Exception: pass
    # restore_state size (rebuilt each boot, kept in RAM)
    try:
        import os
        out["restore_state_kb"] = round(os.path.getsize("/config/.storage/core.restore_state") / 1024, 1)
    except Exception: pass
except Exception as ex:
    out = {"ok": False, "error": str(ex)}
print(json.dumps(out))
'''

PROC_PY = r'''
import json, subprocess, os
def run(cmd):
    try: return subprocess.run(cmd, capture_output=True, text=True).stdout
    except Exception as e: return ""
out = {"ok": True}
try:
    ps = run(["ps", "-o", "pid,rss,comm,args"])
    rows = []
    for line in ps.strip().splitlines()[1:]:
        parts = line.split(None, 3)
        if len(parts) >= 4:
            rows.append(parts)
    out["processes"] = rows[:40]
    out["free"] = run(["free", "-m"])
    out["df"] = run(["df", "-h", "/config", "/", "/data"])
    try:
        out["loadavg"] = open("/proc/loadavg").read().strip()
    except Exception: out["loadavg"] = ""
    try:
        out["ncpu"] = os.cpu_count()
    except Exception: out["ncpu"] = None
    # cgroup memory peak (how high this container ever climbed)
    for p in ("/sys/fs/cgroup/memory.peak", "/sys/fs/cgroup/memory/memory.max_usage_in_bytes"):
        try:
            out["cgroup_peak"] = int(open(p).read().strip()); break
        except Exception: pass
except Exception as ex:
    out = {"ok": False, "error": str(ex)}
print(json.dumps(out))
'''


# --------------------------------------------------------------------------
# the audit
# --------------------------------------------------------------------------

class Audit:
    def __init__(self, cfg):
        self.cfg = cfg
        self.report = []       # markdown lines
        self.advice = []       # (priority, title, detail)
        self.findings = {}     # raw data used by advice engine
        self.skipped = []
        self.pt = None
        self.ha = None
        self.ha_cid = None

    # ---- report helpers
    def sec(self, title):
        self.report.append("\n## %s\n" % title)

    def line(self, txt=""):
        self.report.append(txt)

    def pre(self, txt):
        """Emit a fenced code block with the closing fence on its own line."""
        self.report.append("```")
        self.report.append(str(txt).rstrip("\n"))
        self.report.append("```")

    def skip(self, test, reason):
        self.skipped.append((test, reason))
        warn("SKIP %s: %s" % (test, reason))
        self.line("_SKIPPED: %s_" % reason)

    def add_advice(self, prio, title, detail, where=None, items=None, fix=None):
        self.advice.append({"prio": prio, "title": title, "detail": detail,
                            "where": where or ha_location(title + " " + detail),
                            "items": items or [], "fix": fix})

    # ---- capability verification
    def connect(self):
        c = self.cfg
        if c.get("portainer_url") and c.get("portainer_token"):
            try:
                pt = Portainer(c["portainer_url"], c["portainer_token"], c.get("endpoint_id"))
                pt.verify()
                self.pt = pt
                log("Portainer OK (endpoint %s)" % pt.endpoint_id)
            except Exception as ex:
                warn("Portainer unavailable: %s" % ex)
        if c.get("ha_url") and c.get("ha_token"):
            try:
                ha = HomeAssistant(c["ha_url"], c["ha_token"])
                info = ha.verify()
                self.ha = ha
                self.findings["ha_version"] = info.get("version")
                self.findings["components"] = info.get("components", [])
                log("HA API OK (version %s, %d components)" % (info.get("version"), len(info.get("components", []))))
            except Exception as ex:
                warn("HA API unavailable: %s" % ex)
        if self.pt:
            try:
                name = self.cfg.get("ha_container", "homeassistant")
                for ct in self.pt.containers():
                    nm = (ct.get("Names") or ["?"])[0].lstrip("/")
                    if nm == name:
                        self.ha_cid = ct["Id"]
                        break
                if self.ha_cid:
                    log("HA container found: %s" % self.ha_cid[:12])
            except Exception as ex:
                warn("container lookup failed: %s" % ex)

    # ---- T1 apps / containers
    def t1_apps(self):
        self.sec("T1. Apps / add-ons (per-container memory)")
        if not self.pt:
            return self.skip("T1", "Portainer URL/token not provided or unreachable")
        try:
            info = self.pt.info()
            total_ram = info.get("MemTotal", 0)
            self.findings["host_ram"] = total_ram
            self.findings["ncpu"] = info.get("NCPU", 0)
            self.findings["docker_ver"] = info.get("ServerVersion")
            self.findings["kernel"] = info.get("KernelVersion")
            conts = self.pt.containers()
            running = [c for c in conts if c["State"] == "running"]
            exited = [c for c in conts if c["State"] != "running"]
            now = time.time()
            rows = []
            for c in running:
                nm = (c.get("Names") or ["?"])[0].lstrip("/")
                labels = c.get("Labels") or {}
                friendly = labels.get("io.hass.name") or ""
                version = labels.get("io.hass.version") or ""
                real, usage, limit, cpu, restarts, uptime = -1, 0, 0, None, 0, 0
                try:
                    st = self.pt.stats(c["Id"])
                    m = st.get("memory_stats", {})
                    usage = m.get("usage", 0)
                    cache = m.get("stats", {}).get("inactive_file", m.get("stats", {}).get("cache", 0))
                    real = usage - cache
                    limit = m.get("limit", 0)
                    cpu = docker_cpu_pct(st)
                except Exception:
                    pass
                try:
                    ins = self.pt.inspect(c["Id"])
                    restarts = ins.get("RestartCount", 0)
                    started = parse_iso(ins.get("State", {}).get("StartedAt"))
                    uptime = (now - started) if started else 0
                except Exception:
                    pass
                rows.append({"name": nm, "friendly": friendly, "version": version,
                             "real": real, "usage": usage, "limit": limit, "cpu": cpu,
                             "restarts": restarts, "uptime": uptime})
            rows.sort(key=lambda r: r["real"], reverse=True)
            self.findings["containers"] = rows
            self.line("Host: **%s RAM**, **%s CPU cores**, Docker %s, kernel %s" %
                      (fmt_mb(total_ram), self.findings.get("ncpu", "?"),
                       self.findings.get("docker_ver", "?"), self.findings.get("kernel", "?")))
            self.line("Containers: **%d running**, %d stopped" % (len(running), len(exited)))
            self.line("")
            self.line("| app / add-on | mem (real) | mem (cache incl.) | mem limit | cpu % | restarts | uptime |")
            self.line("|---|---:|---:|---:|---:|---:|---:|")
            tot = 0
            no_limit_note = False
            for r in rows:
                tot += max(r["real"], 0)
                disp = addon_cell(r["friendly"], r["name"])
                # limit == host RAM means "no limit set"
                lim = "none" if (not r["limit"] or abs(r["limit"] - total_ram) < MB) else fmt_mb(r["limit"])
                if lim == "none":
                    no_limit_note = True
                pct = ("%.0f%%" % (r["real"] / r["limit"] * 100)) if (lim != "none" and r["limit"]) else "-"
                self.line("| %s | %s | %s | %s | %s | %s | %s |" % (
                    disp,
                    fmt_mb(r["real"]) if r["real"] >= 0 else "n/a",
                    fmt_mb(r["usage"]),
                    lim,
                    ("%.1f" % r["cpu"]) if r["cpu"] is not None else "-",
                    r["restarts"] if r["restarts"] else "0",
                    fmt_dur(r["uptime"]) if r["uptime"] else "-"))
            self.line("| **TOTAL (running)** | **%s** | | | | | |" % fmt_mb(tot))
            self.findings["containers_total"] = tot
            if no_limit_note:
                self.line("\n_\"none\" = no memory limit set on the add-on (it can grow until it eats the host). "
                          "Set limits on the heaviest ones in the add-on config._")
            # containers that have restarted a lot
            crashy = [r for r in rows if r["restarts"] >= 5]
            if crashy:
                self.line("\nContainers with high restart counts:")
                for r in sorted(crashy, key=lambda x: -x["restarts"]):
                    self.line("- **%s**: %d restarts" % (r["friendly"] or r["name"], r["restarts"]))
                self.add_advice(2, "%d container(s) restart frequently" % len(crashy),
                                "A high RestartCount means the add-on is crash-looping. Check each one's log.",
                                items=["%s - %d restarts" % (r["friendly"] or r["name"], r["restarts"])
                                       for r in sorted(crashy, key=lambda x: -x["restarts"])])
            if exited:
                self.line("\nStopped containers (0 RAM, consider pruning): " +
                          ", ".join((c.get("Names") or ["?"])[0].lstrip("/") for c in exited))
                self.findings["exited"] = [(c.get("Names") or ["?"])[0].lstrip("/") for c in exited]
                self.add_advice(3, "%d stopped containers left behind" % len(exited),
                                "Prune leftover/one-off containers to reclaim disk and reduce clutter.",
                                items=[(c.get("Names") or ["?"])[0].lstrip("/") for c in exited])
            if total_ram and tot > 0.75 * total_ram:
                self.add_advice(1, "Host is overcommitted",
                                "Running containers use %s of %s total RAM. Add RAM, or move heavy add-ons "
                                "(Plex, Whisper, Deepstack, qBittorrent...) to another machine." % (fmt_mb(tot), fmt_mb(total_ram)))
        except Exception as ex:
            self.skip("T1", str(ex))

    # ---- T2 host / process view
    def t2_host(self):
        self.sec("T2. Host + HA process view")
        if not (self.pt and self.ha_cid):
            return self.skip("T2", "needs Portainer + HA container (docker exec)")
        try:
            data = self.pt.exec_py(self.ha_cid, PROC_PY)
            if not data.get("ok"):
                return self.skip("T2", data.get("error", "?"))
            free = data.get("free", "")
            self.line("Memory + swap:")
            self.pre(free)
            m = re.search(r"Swap:\s+(\d+)\s+(\d+)", free)
            if m:
                swap_total, swap_used = int(m.group(1)), int(m.group(2))
                self.findings["swap"] = (swap_used, swap_total)
                if swap_total and swap_used / swap_total > 0.8:
                    self.add_advice(1, "Swap is nearly exhausted",
                                    "Swap %d/%d MB used. When swap fills, HA slows down and gets killed. "
                                    "This is the direct crash trigger." % (swap_used, swap_total))
            la = data.get("loadavg", "")
            ncpu = data.get("ncpu") or self.findings.get("ncpu") or 0
            if la:
                l1 = float(la.split()[0])
                self.line("\nLoad average: **%s** (over %s CPUs => %s)" %
                          (" ".join(la.split()[:3]), ncpu,
                           "OK" if (ncpu and l1 < ncpu) else "SATURATED"))
                if ncpu and l1 > ncpu * 1.5:
                    self.add_advice(2, "CPU is saturated (load %.1f on %d cores)" % (l1, ncpu),
                                    "Sustained load above core count means work is queuing - often the same "
                                    "runaway automations/sensors that drive memory. Fix the churn items below.")
            if data.get("df"):
                self.line("\nDisk usage:")
                self.pre(data["df"].strip())
                seen_mounts = set()
                for ln in data["df"].splitlines():
                    # capture: Available  Use%  Mount
                    mm = re.search(r"(\d+(?:\.\d+)?[KMGT]?)\s+(\d+)%\s+(/\S*)", ln)
                    if not mm:
                        continue
                    avail_b = self._size_to_bytes(mm.group(1))
                    pct = int(mm.group(2))
                    mount = mm.group(3)
                    if mount in seen_mounts:
                        continue
                    seen_mounts.add(mount)
                    # only a real problem if BOTH high % AND little absolute headroom
                    if pct > 90 and avail_b < 10 * 1024**3:
                        self.add_advice(2, "Disk %s is %d%% full (only %s free)" % (mount, pct, fmt_bytes(avail_b)),
                                        "A full /config or /data corrupts the recorder DB and crashes HA. "
                                        "Purge the recorder, clear old backups/logs, or move media off this disk.")
                    elif pct > 90:
                        self.line("_Note: %s is %d%% full but still has %s free - watch it, not urgent._" %
                                  (mount, pct, fmt_bytes(avail_b)))
            if data.get("cgroup_peak"):
                self.findings["cgroup_peak"] = data["cgroup_peak"]
                self.line("\nContainer memory **peak since boot**: **%s** (highwater mark - how close it got to the limit)" %
                          fmt_bytes(data["cgroup_peak"]))
            procs = sorted(data.get("processes", []),
                           key=lambda p: self._rss_kb(p[1]), reverse=True)[:10]
            self.line("\nTop processes inside HA container (RSS):")
            self.line("")
            self.line("| pid | rss | cmd |")
            self.line("|---|---:|---|")
            for p in procs:
                self.line("| %s | %s | %s |" % (p[0], p[1], (p[3] or p[2])[:90]))
            main = next((p for p in procs if "homeassistant" in (p[3] or "")), None)
            if main:
                self.findings["ha_rss_kb"] = self._rss_kb(main[1])
            # flag non-HA helper processes eating RAM (e.g. go2rtc from custom components)
            helpers = [p for p in procs if "homeassistant --config" not in (p[3] or "")
                       and self._rss_kb(p[1]) > 50 * 1024]
            if helpers:
                self.line("\nNon-core helper processes over 50 MB (spawned by add-ons/custom components):")
                for p in helpers:
                    self.line("- %s MB `%s`" % (int(self._rss_kb(p[1]) / 1024), (p[3] or p[2])[:80]))
        except Exception as ex:
            self.skip("T2", str(ex))

    @staticmethod
    def _size_to_bytes(v):
        v = str(v).strip().upper()
        mult = {"K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}
        if v and v[-1] in mult:
            try:
                return float(v[:-1]) * mult[v[-1]]
            except Exception:
                return 0
        try:
            return float(v)
        except Exception:
            return 0

    @staticmethod
    def _rss_kb(v):
        v = str(v).lower()
        try:
            if v.endswith("g"): return float(v[:-1]) * 1048576
            if v.endswith("m"): return float(v[:-1]) * 1024
            return float(v)
        except Exception:
            return 0

    # ---- T3 HA core / entities / per-integration
    def t3_core(self):
        self.sec("T3. HA Core: components, entities, per-integration footprint")
        if not self.ha:
            return self.skip("T3", "HA URL/long-lived token not provided or invalid")
        try:
            comps = self.findings.get("components", [])
            states = self.ha.states()
            import collections
            counts = collections.Counter()
            sizes = collections.Counter()
            size_by_entity = {}
            big = []
            unavail = 0
            unavail_ids = []
            for e in states:
                dom = e["entity_id"].split(".")[0]
                s = len(json.dumps(e))
                counts[dom] += 1
                sizes[dom] += s
                size_by_entity[e["entity_id"]] = s
                big.append((s, e["entity_id"]))
                if e.get("state") in ("unavailable", "unknown", "none"):
                    unavail += 1
                    if len(unavail_ids) < 750:
                        unavail_ids.append("%s  [%s]" % (e["entity_id"], e.get("state")))
            self.findings["entities"] = len(states)
            self.line("HA **%s** | loaded components: **%d** | live entities: **%d** | unavailable/unknown: **%d**" %
                      (self.findings.get("ha_version"), len(comps), len(states), unavail))

            # ---- per-integration attribution (via entity registry, if exec available)
            reg = None
            if self.pt and self.ha_cid:
                try:
                    reg = self.pt.exec_py(self.ha_cid, REGISTRY_PY, timeout=120)
                    if not reg.get("ok"):
                        reg = None
                except Exception:
                    reg = None

            if reg:
                self.findings["registry"] = reg
                dev = reg.get("device_count")
                self.line("Registered entities: **%d** (of which **%d disabled**) | devices: **%s** | config entries: **%d**" %
                          (reg.get("registered_entities", 0), reg.get("disabled_total", 0),
                           dev if dev is not None else "?", reg.get("config_entries_total", 0)))
                ep = reg.get("ent_platform", {})
                plat_size = collections.Counter()
                plat_count = collections.Counter()
                for eid, sz in size_by_entity.items():
                    p = ep.get(eid, eid.split(".")[0])
                    plat_size[p] += sz
                    plat_count[p] += 1
                # merge in registry counts for platforms with 0 live states too
                for p, c in reg.get("per_platform", []):
                    plat_count.setdefault(p, c)
                self.line("\n**Per-integration footprint** (state memory + entity/device counts - the closest")
                self.line("proxy to \"RAM per integration\"; integrations share one process so this is relative, not exact):")
                self.line("")
                self.line("| integration | live entities | state footprint | disabled |")
                self.line("|---|---:|---:|---:|")
                dis = dict(reg.get("disabled_by_platform", []))
                for p, sz in sorted(plat_size.items(), key=lambda x: -x[1])[:20]:
                    self.line("| %s | %d | %.0f KB | %s |" % (
                        p, plat_count.get(p, 0), sz / 1024, dis.get(p, 0) or ""))
                self.findings["per_integration"] = sorted(
                    [(p, plat_count.get(p, 0), sz) for p, sz in plat_size.items()], key=lambda x: -x[2])[:25]

                # integrations in error / not loaded - use LIVE runtime state from API
                # (.storage does not persist runtime state, so we query the API)
                ce = self.ha.config_entries()
                if ce:
                    import collections as _c
                    st_counts = _c.Counter(e.get("state", "?") for e in ce)
                    self.line("\nConfig-entry runtime states: " +
                              ", ".join("%s=%s" % (s, n) for s, n in st_counts.most_common()))
                    errs = [(e.get("domain"), e.get("title", ""), e.get("state"), e.get("reason", ""))
                            for e in ce if e.get("state") not in ("loaded", "not_loaded", None)]
                    if errs:
                        self.line("\nIntegrations NOT fully loaded (retrying/error - waste RAM + CPU looping):")
                        for dom, title, state, reason in errs[:15]:
                            self.line("- `%s` (%s) - **%s**%s" % (dom, title or "-", state,
                                      (" - %s" % reason) if reason else ""))
                        self.add_advice(2, "%d integration(s) stuck in error/retry state" % len(errs),
                                        "Failed setups retry forever and hold memory. Reload or remove each one.",
                                        items=["%s (%s) - %s%s" % (dom, title or "-", state,
                                               (": %s" % reason) if reason else "")
                                               for dom, title, state, reason in errs[:15]])
                if reg.get("disabled_total", 0) > 50:
                    self.add_advice(3, "%d disabled entities still registered" % reg["disabled_total"],
                                    "Disabled entities keep registry weight. Cleaning up removed devices trims it.",
                                    items=reg.get("disabled_entities", []))
                if reg.get("restore_state_kb"):
                    self.findings["restore_state_kb"] = reg["restore_state_kb"]

            # ---- domain breakdown (always available from API)
            self.line("\nBy entity domain (state size in live API):")
            self.line("")
            self.line("| domain | entities | state size |")
            self.line("|---|---:|---:|")
            for k, v in sorted(sizes.items(), key=lambda x: -x[1])[:12]:
                self.line("| %s | %d | %.0f KB |" % (k, counts[k], v / 1024))
            self.line("\nBiggest single entities (large attributes bloat every state write + recorder row):")
            for s, eid in sorted(big, reverse=True)[:10]:
                self.line("- %.1f KB `%s`" % (s / 1024, eid))
            biggest = sorted(big, reverse=True)
            if biggest and biggest[0][0] > 6000:
                self.add_advice(2, "Some entities carry very large attributes",
                                "Big attribute blobs are re-serialised on every update and stored in every "
                                "recorder row. Exclude their history or shrink the attributes.",
                                items=["%s  (%.1f KB)" % (e, s / 1024) for s, e in biggest if s > 1024][:100])
            if unavail > 100:
                cap = "" if unavail <= len(unavail_ids) else " (showing the first %d)" % len(unavail_ids)
                self.add_advice(3, "%d entities are unavailable/unknown" % unavail,
                                "Dead entities from removed devices/integrations still load and get polled. "
                                "Remove stale devices to cut baseline RAM.%s" % cap,
                                items=unavail_ids)
            if len(comps) > 350:
                self.add_advice(2, "Very large install (%d components)" % len(comps),
                                "Every loaded integration adds baseline RAM. Review Settings > Devices & "
                                "Services and remove integrations you no longer use.",
                                items=sorted(comps))
        except Exception as ex:
            self.skip("T3", str(ex))

    # ---- T4 files inside container
    def t4_files(self):
        self.sec("T4. Custom components, logs, config red flags")
        if not (self.pt and self.ha_cid):
            return self.skip("T4", "needs Portainer + HA container (docker exec)")
        try:
            data = self.pt.exec_py(self.ha_cid, FILES_PY)
            if not data.get("ok"):
                return self.skip("T4", data.get("error", "?"))
            cc = data.get("custom_components", [])
            self.findings["custom_components"] = cc
            if data.get("storage_size"):
                self.line(".storage (registries + restore_state, all kept in RAM): **%s**" % fmt_bytes(data["storage_size"]))
            self.line("\nCustom components (%d) - #1 leak suspects, they skip HA quality review:" % len(cc))
            self.line("")
            self.line("| component | version | disk size | pip reqs |")
            self.line("|---|---|---:|---:|")
            for x in sorted(cc, key=lambda c: -c.get("size", 0)):
                self.line("| `%s` | %s | %s | %s |" % (
                    x["name"], x.get("version") or "-", fmt_bytes(x.get("size", 0)),
                    x.get("reqs") or ""))
            junk = [x["name"] for x in cc if re.search(r"sample|test|proof|demo|tmp", x["name"])]
            if junk:
                self.add_advice(2, "Dev/leftover custom components detected",
                                "These folder names look like experiments left behind. Custom components are the "
                                "#1 leak suspects - delete unused ones and restart.",
                                items=["/config/custom_components/%s" % j for j in junk])
            if len(cc) > 15:
                self.add_advice(2, "%d custom components installed" % len(cc),
                                "Each adds RAM + leak risk (they skip HA's review process). Audit the list.",
                                items=["%s  %s  (%s)" % (x["name"], x.get("version") or "-", fmt_bytes(x.get("size", 0)))
                                       for x in sorted(cc, key=lambda c: -c.get("size", 0))])
            # slow-loading integrations at startup (heavy = often memory-hungry)
            slow = data.get("slow_setup", [])
            if slow:
                self.findings["slow_setup"] = slow
                self.line("\nSlowest integrations to set up at boot (heavy load often = heavy RAM):")
                self.line("")
                self.line("| integration | setup time |")
                self.line("|---|---:|")
                for dom, secs in slow[:10]:
                    self.line("| `%s` | %.1f s |" % (dom, secs))
                if slow[0][1] > 10:
                    self.add_advice(3, "`%s` takes %.0fs to start" % (slow[0][0], slow[0][1]),
                                    "Very slow startup delays recovery after each crash and usually means a "
                                    "heavy integration. Combined with 10 restarts/day this compounds downtime.")
            fast = data.get("fast_automations", [])
            self.findings["fast_automations"] = fast
            if fast:
                self.line("\nAutomations on a seconds time pattern:")
                for al, secs in fast:
                    self.line("- `%s` (time_pattern seconds: /%d)" % (al, secs))
                adv = fast_automation_advice(fast)
                if adv:
                    self.add_advice(1, adv[0], adv[1], items=adv[2])
            rec = data.get("recorder", {})
            self.findings["recorder_cfg"] = rec
            if rec.get("purge_keep_days", 10) > 10:
                self.add_advice(2, "recorder purge_keep_days = %d" % rec["purge_keep_days"],
                                "Long retention multiplies DB size and recorder RAM/IO. Set 7-10 days and add "
                                "excludes for noisy sensors; then call service recorder.purge with repack: true.")
            if data.get("has_fault_log"):
                self.line("\n`home-assistant.log.fault` exists => a previous run crashed hard (segfault/OOM).")
            lw = data.get("log_warnings", [])
            if lw:
                self.line("\nMost frequent current-log warnings/errors:")
                for txt, n in lw[:8]:
                    self.line("- %dx `%s`" % (n, txt[:140]))
        except Exception as ex:
            self.skip("T4", str(ex))

    # ---- T5+T6 recorder DB: churn + history
    def t5_db(self):
        self.sec("T5. Recorder database: churn analysis")
        if not (self.pt and self.ha_cid):
            return self.skip("T5", "needs Portainer + HA container (docker exec)")
        try:
            log("querying recorder DB (read-only, can take 1-3 min)...")
            data = self.pt.exec_py(self.ha_cid, DB_ANALYSIS_PY, timeout=420)
            if not data.get("ok"):
                return self.skip("T5", data.get("error", "?"))
            self.findings["db"] = data
            wal = data.get("wal_mb")
            self.line("DB size: **%s MB**%s | state rows: **%s**" %
                      (data.get("db_size_mb"),
                       (" (+ %s MB WAL)" % wal) if wal else "",
                       "{:,}".format(data.get("state_rows", 0))))
            tr = data.get("table_rows", {})
            if tr:
                self.line("\nRow counts: " + " | ".join(
                    "%s: %s" % (k, "{:,}".format(v)) for k, v in
                    sorted(tr.items(), key=lambda x: -x[1])))
                if tr.get("states_meta"):
                    self.line("\nDistinct entities ever recorded: **%s** (states_meta)" %
                              "{:,}".format(tr["states_meta"]))
            tb = data.get("table_bytes")
            if tb:
                self.line("\nDisk space by table (largest):")
                self.line("")
                self.line("| table | size | share |")
                self.line("|---|---:|---:|")
                total_b = sum(b for _, b in tb) or 1
                for n, b in tb[:8]:
                    self.line("| %s | %s | %.0f%% |" % (n, fmt_bytes(b), b / total_b * 100))
                if wal and wal > 100:
                    self.add_advice(2, "WAL file is %s MB" % wal,
                                    "A large write-ahead log means the recorder cannot keep up with write "
                                    "volume - a direct symptom of the churn above. Cutting churn shrinks it.")
            self.line("\nTop churn entities (rows in retention window):")
            self.line("")
            self.line("| rows | entity |")
            self.line("|---:|---|")
            for eid, c in data.get("top_entities", [])[:15]:
                self.line("| %s | `%s` |" % ("{:,}".format(c), eid))
            self.line("\nChurn by group:")
            for g, c in data.get("churn_groups", [])[:10]:
                self.line("- %s: %s rows" % (g, "{:,}".format(c)))
            top = data.get("top_entities", [])
            noisy = [(e, c) for e, c in top if c > 100000]
            if noisy:
                self.add_advice(1, "Extremely noisy sensors flooding the recorder",
                                "These entities each wrote >100k rows in the retention window. Raise their scan "
                                "interval or exclude them in recorder.yaml (recorder: exclude: entity_globs:). "
                                "system_monitor and UniFi counters rarely need history.",
                                items=["%s  (%s rows)" % (e, "{:,}".format(c)) for e, c in noisy[:12]])
            if (data.get("db_size_mb") or 0) > 1000:
                tb = data.get("table_bytes") or []
                totb = sum(b for _, b in tb) or 1
                self.add_advice(2, "Recorder DB is %.1f GB" % (data["db_size_mb"] / 1024),
                                "After adding excludes, run service recorder.purge with repack: true to reclaim space.",
                                items=["%s  %s  (%.0f%%)" % (n, fmt_bytes(b), b / totb * 100) for n, b in tb])
            ev = dict(data.get("event_types") or [])
            comp_loaded = ev.get("component_loaded", 0)
            self.findings["event_types"] = ev
        except Exception as ex:
            self.skip("T5", str(ex))

    def t6_history(self):
        self.sec("T6. History: restarts, crashes, memory trend")
        data = self.findings.get("db")
        if not data:
            return self.skip("T6", "recorder DB analysis unavailable (T5 skipped/failed)")
        try:
            starts = data.get("starts") or []
            stops = data.get("stops", 0)
            if starts:
                days = max(1.0, (starts[-1] - starts[0]) / 86400)
                per_day = len(starts) / days
                unclean = max(0, len(starts) - stops)
                self.findings["restarts_per_day"] = per_day
                self.findings["unclean"] = unclean
                self.line("Restarts recorded: **%d** over %.0f days => **%.1f/day** | unclean (crash) starts: **~%d**" %
                          (len(starts), days, per_day, unclean))
                import collections
                byday = collections.Counter(datetime.fromtimestamp(t).strftime("%Y-%m-%d") for t in starts)
                self.line("\nRestarts per day (last 14):")
                self.line("```")
                for d in sorted(byday)[-14:]:
                    self.line("%s  %s (%d)" % (d, "#" * min(byday[d], 40), byday[d]))
                self.line("```")
                # uptime distribution between consecutive restarts
                gaps = [starts[i + 1] - starts[i] for i in range(len(starts) - 1)]
                if gaps:
                    gaps_sorted = sorted(gaps)
                    med = gaps_sorted[len(gaps_sorted) // 2]
                    self.line("\nUptime between restarts: shortest **%s**, median **%s**, longest **%s**" %
                              (fmt_dur(min(gaps)), fmt_dur(med), fmt_dur(max(gaps))))
                    self.findings["median_uptime_h"] = med / 3600.0
                    short = sum(1 for g in gaps if g < 3600)
                    if short:
                        self.line("Restarts that happened within 1h of the previous one: **%d** "
                                  "(these are almost certainly crashes, not manual)." % short)
                # crash time-of-day histogram
                import collections
                byhour = collections.Counter(int(datetime.fromtimestamp(t).strftime("%H")) for t in starts)
                self.line("\nRestarts by hour of day (spot recurring triggers - backups, camera activity, cron):")
                self.line("```")
                mx = max(byhour.values()) if byhour else 1
                for h in range(24):
                    n = byhour.get(h, 0)
                    self.line("%02d:00  %-30s %d" % (h, "#" * int(n / mx * 30), n))
                self.line("```")
                peak_h = byhour.most_common(1)[0] if byhour else None
                if peak_h and peak_h[1] > len(starts) * 0.2:
                    self.add_advice(2, "Restarts cluster around %02d:00" % peak_h[0],
                                    "%d of %d restarts happen in that hour - look for a scheduled job "
                                    "(backup, purge, camera event, automation) that spikes memory then." %
                                    (peak_h[1], len(starts)))
                self.line("\nLast 10 restarts:")
                for t in starts[-10:]:
                    self.line("- %s" % datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S"))
                if per_day > 1.5:
                    self.add_advice(1, "HA restarts %.1f times/day - this is a leak/crash cycle" % per_day,
                                    "Memory grows until swap is exhausted, then HA dies and the watchdog "
                                    "restarts it. Fix churn + custom components first; use --live/--wait-restart "
                                    "to measure the growth curve, then binary-search the leaking integration by "
                                    "disabling config entries in halves.",
                                    items=[datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")
                                           for t in reversed(starts)])
            mh = data.get("memory_history")
            if mh and mh.get("rows"):
                rows = mh["rows"]
                means = [r[1] for r in rows]
                self.line("\nMemory history from `%s` (hourly means, last 14 days):" % mh["id"])
                self.line("```")
                self.line(ascii_spark(means, 70))
                self.line("min %.0f  avg %.0f  max %.0f" % (min(means), sum(means) / len(means), max(means)))
                self.line("```")
                self.line("A sawtooth pattern here (climb -> drop at each restart time) confirms the leak cycle.")
            elif data.get("memory_stat_ids") is not None and not data.get("memory_history"):
                self.line("\nNo memory statistics found - install/enable the System Monitor integration "
                          "(just the memory sensor) to build memory history for future audits.")
        except Exception as ex:
            self.skip("T6", str(ex))

    # ---- T7 profiler object growth
    def t7_profiler(self, minutes):
        self.sec("T7. Live object growth (profiler)")
        if minutes <= 0:
            return self.skip("T7", "not requested (use --profiler N minutes)")
        if not self.ha:
            return self.skip("T7", "needs HA API token")
        try:
            if not self.ha.ensure_profiler():
                return self.skip("T7", "could not enable profiler integration")
            log("profiler: logging object growth for %d min (safe mode - never uses heap dump)..." % minutes)
            # ENABLE logging, then guarantee we DISABLE it - even on Ctrl-C or error.
            # Otherwise HA keeps logging object growth every 30s forever (CRITICAL log spam).
            self.ha.call("profiler", "start_log_objects", {"scan_interval": 30})
            try:
                time.sleep(minutes * 60)
            finally:
                try:
                    self.ha.call("profiler", "stop_log_objects")
                    log("profiler: object-growth logging stopped")
                except Exception as ex2:
                    warn("profiler: could NOT stop logging (%s). Run 'profiler.stop_log_objects' "
                         "in Developer Tools > Actions to stop the log spam." % ex2)
            growth = {}
            if self.pt and self.ha_cid:
                txt = self.pt.logs(self.ha_cid, tail=4000)
                lines = [l for l in txt.splitlines() if "Memory Growth" in l]
                for ln in lines[1:]:  # first line is the absolute snapshot, not growth
                    for m in re.finditer(r"\('([\w.]+)', (\d+), (\d+)\)", ln):
                        t, total, delta = m.group(1), int(m.group(2)), int(m.group(3))
                        g = growth.setdefault(t, [0, 0])
                        g[0] = max(g[0], total)
                        g[1] += delta
                if growth:
                    top = sorted(growth.items(), key=lambda kv: -kv[1][1])[:15]
                    self.line("Object types still growing after startup (sum of deltas over window):")
                    self.line("")
                    self.line("| type | total objects | grew by |")
                    self.line("|---|---:|---:|")
                    for t, (total, delta) in top:
                        self.line("| `%s` | %s | +%s |" % (t, "{:,}".format(total), "{:,}".format(delta)))
                    self.findings["obj_growth"] = top
                    susp = [t for t, (tot, d) in top if d > 500 and t not in
                            ("dict", "tuple", "list", "set", "cell", "function", "method", "frozenset", "ReferenceType")]
                    if susp:
                        self.add_advice(2, "Suspicious growing object types: %s" % ", ".join(susp[:5]),
                                        "Call service profiler.dump_log_objects with type: <name> to log where "
                                        "they come from, then match the module to an integration.")
                else:
                    self.line("No growth lines captured (HA may have restarted, or logs rotated).")
            else:
                self.line("Growth was logged into home-assistant.log (CRITICAL 'Memory Growth' lines) - "
                          "no Portainer access to read it automatically.")
            self.line("\nNOTE: `profiler.memory` (guppy heap dump) is deliberately NOT used - "
                      "on a swap-starved instance it can segfault HA (verified in the field).")
        except Exception as ex:
            self.skip("T7", str(ex))

    # ---- T8 live monitor
    def t8_live(self, minutes, wait_restart):
        self.sec("T8. Live memory monitor")
        if minutes <= 0:
            return self.skip("T8", "not requested (use --live N minutes)")
        if not (self.pt and self.ha_cid):
            return self.skip("T8", "needs Portainer + HA container")
        try:
            if wait_restart:
                log("waiting for HA container restart (Ctrl+C to abort)...")
                st0 = self.pt.inspect(self.ha_cid)["State"]["StartedAt"]
                while True:
                    time.sleep(20)
                    st = self.pt.inspect(self.ha_cid)["State"]
                    if st["StartedAt"] != st0 and st["Status"] == "running":
                        log("restart detected - monitoring from boot")
                        break
            interval = 30
            samples = []
            restarts = 0
            started0 = self.pt.inspect(self.ha_cid)["State"]["StartedAt"]
            t_end = time.time() + minutes * 60
            log("sampling every %ds for %d min..." % (interval, minutes))
            while time.time() < t_end:
                try:
                    st = self.pt.stats(self.ha_cid)
                    m = st.get("memory_stats", {})
                    samples.append((time.time(), m.get("usage", 0)))
                    cur = self.pt.inspect(self.ha_cid)["State"]["StartedAt"]
                    if cur != started0:
                        restarts += 1
                        started0 = cur
                        samples.append((time.time(), -1))  # restart marker
                except Exception:
                    samples.append((time.time(), -1))
                time.sleep(interval)
            vals = [(t, v) for t, v in samples if v >= 0]
            self.findings["live_restarts"] = restarts
            if len(vals) >= 3:
                mbs = [v / MB for _, v in vals]
                dur_min = (vals[-1][0] - vals[0][0]) / 60
                rate = (mbs[-1] - mbs[0]) / max(dur_min, 1)
                self.findings["growth_rate"] = rate
                self.line("Window: %.0f min | start %s | end %s | growth **%+.1f MB/min** | restarts during window: %d" %
                          (dur_min, fmt_mb(vals[0][1]), fmt_mb(vals[-1][1]), rate, restarts))
                self.line("```")
                self.line(ascii_spark(mbs, 70))
                self.line("min %.0f MB   max %.0f MB" % (min(mbs), max(mbs)))
                self.line("```")
                self.line("\nSamples (1 per ~2.5 min):")
                self.line("```")
                step = max(1, len(vals) // 24)
                for t, v in vals[::step]:
                    self.line("%s  %s" % (datetime.fromtimestamp(t).strftime("%H:%M:%S"), fmt_mb(v)))
                self.line("```")
                if rate > 8:
                    self.add_advice(1, "Active leak: +%.0f MB/min sustained" % rate,
                                    "At this rate HA gains ~%.1f GB/hour. Run the profiler test (--profiler 5) "
                                    "during this growth, and binary-search integrations: disable half the "
                                    "config entries, restart, re-measure, repeat." % (rate * 60 / 1024))
                elif rate > 2:
                    self.add_advice(2, "Slow creep: +%.1f MB/min" % rate,
                                    "Roughly +%.1f GB/day. Watch camera/stream integrations and recorder commit "
                                    "backlog; re-run with a longer --live window to confirm." % (rate * 1440 / 1024))
            else:
                self.line("Not enough samples collected.")
            if restarts:
                self.add_advice(1, "HA restarted %d time(s) during the monitoring window" % restarts,
                                "The crash cycle is active right now. Prioritize the churn/leak fixes below.")
        except Exception as ex:
            self.skip("T8", str(ex))

    # ---- final advice + render
    def render(self, out_path, fmt="html"):
        # generic advice from combined findings
        rss = self.findings.get("ha_rss_kb", 0) / 1024
        if rss > 1200:
            self.add_advice(2, "HA core baseline is high (%.1f GB RSS)" % (rss / 1024),
                            "Typical installs sit at 0.4-0.9 GB. %d components + %d custom components load "
                            "at boot. Trim what you do not use." %
                            (len(self.findings.get("components", [])), len(self.findings.get("custom_components", []))))
        hdr = []
        hdr.append("# Home Assistant memory audit")
        hdr.append("")
        hdr.append("Generated: %s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        hdr.append("")
        hdr.append("## Executive summary")
        hdr.append("")
        s = self.findings
        bullets = []
        if s.get("host_ram"):
            bullets.append("- Host RAM: **%s**; running containers use **%s**" %
                           (fmt_mb(s["host_ram"]), fmt_mb(s.get("containers_total", 0))))
        if s.get("ha_rss_kb"):
            bullets.append("- HA core process RSS: **%.1f GB**" % (s["ha_rss_kb"] / 1048576))
        if s.get("swap"):
            bullets.append("- Swap: **%d/%d MB used**" % s["swap"])
        if s.get("cgroup_peak"):
            bullets.append("- HA container memory peak (since boot): **%s**" % fmt_bytes(s["cgroup_peak"]))
        if s.get("restarts_per_day"):
            bullets.append("- Restart rate: **%.1f/day** (~%d unclean)%s" %
                           (s["restarts_per_day"], s.get("unclean", 0),
                            (", median uptime **%.1f h**" % s["median_uptime_h"]) if s.get("median_uptime_h") else ""))
        if s.get("db", {}).get("db_size_mb"):
            bullets.append("- Recorder DB: **%s MB**, %s state rows" %
                           (s["db"]["db_size_mb"], "{:,}".format(s["db"].get("state_rows", 0))))
        if s.get("per_integration"):
            top3 = s["per_integration"][:3]
            bullets.append("- Heaviest integrations (state footprint): " +
                           ", ".join("**%s** (%d ent)" % (p, c) for p, c, sz in top3))
        if s.get("entities"):
            reg = s.get("registry", {})
            bullets.append("- Entities: **%d live**%s | custom components: **%d**" %
                           (s["entities"],
                            (", %d registered" % reg.get("registered_entities", 0)) if reg else "",
                            len(s.get("custom_components", []))))
        if s.get("growth_rate") is not None:
            bullets.append("- Live growth rate: **%+.1f MB/min**" % s["growth_rate"])
        hdr.extend(bullets or ["- (limited data - see skipped tests)"])
        if self.skipped:
            hdr.append("")
            hdr.append("Skipped tests: " + "; ".join("%s (%s)" % st for st in self.skipped))

        advice = sorted(self.advice, key=lambda a: a["prio"])
        PLAYBOOK = ("General playbook: 1) kill churn (noisy sensors, per-second automations), "
                    "2) shrink recorder (excludes, purge_keep_days 7-10, purge+repack), "
                    "3) remove unused custom components/integrations, 4) re-measure with --live, "
                    "5) if still leaking, binary-search integrations by disabling halves.")

        # ---- linear advice markdown (used by the .md report) ----
        adv = ["\n## Advice (prioritized)\n"]
        if not advice:
            adv.append("No red flags detected.")
        for i, a in enumerate(advice, 1):
            adv.append("### %d. [P%d] %s\n" % (i, a["prio"], a["title"]))
            adv.append("%s\n" % a["detail"])
            if a["items"]:
                adv.append("**Affected (%d):**" % len(a["items"]))
                for it in a["items"][:40]:
                    adv.append("- `%s`" % it)
                if len(a["items"]) > 40:
                    adv.append("- _... and %d more (see the HTML report for the full paginated list)_"
                               % (len(a["items"]) - 40))
                adv.append("")
            adv.append("**Where to find it in Home Assistant:** %s\n" % a["where"])
        adv.append("\n" + PLAYBOOK)

        body_md = "\n".join(hdr) + "\n" + "\n".join(self.report) + "\n"
        text_md = body_md + "\n".join(adv) + "\n"
        base = re.sub(r"\.(html?|md)$", "", out_path, flags=re.I)
        written = []
        if fmt in ("html", "both"):
            p = base + ".html"
            with open(p, "w", encoding="utf-8") as f:
                f.write(md_to_html(body_md, advice=advice, playbook=PLAYBOOK))
            written.append(p)
        if fmt in ("md", "both"):
            p = base + ".md"
            with open(p, "w", encoding="utf-8") as f:
                f.write(text_md)
            written.append(p)
        for p in written:
            log("report written: %s" % p)
        # console summary (ASCII only)
        print("\n" + "=" * 60)
        print("SUMMARY")
        print("=" * 60)
        for b in bullets:
            print(re.sub(r"\*\*", "", b))
        print("Advice items: %d (see report)" % len(advice))
        for a in advice[:6]:
            print("  [P%d] %s" % (a["prio"], a["title"]))


# --------------------------------------------------------------------------
# entry
# --------------------------------------------------------------------------

def prompt_missing(cfg, non_interactive):
    fields = [
        ("portainer_url", "Portainer URL (e.g. http://192.168.1.10:9000) [enter=skip]"),
        ("portainer_token", "Portainer API token [enter=skip]"),
        ("ha_url", "Home Assistant URL (e.g. http://192.168.1.10:8123) [enter=skip]"),
        ("ha_token", "HA long-lived access token [enter=skip]"),
    ]
    for key, label in fields:
        if cfg.get(key) or non_interactive or not sys.stdin.isatty():
            continue
        try:
            v = input("%s: " % label).strip()
        except EOFError:
            v = ""
        if v:
            cfg[key] = v
    return cfg


def main():
    ap = argparse.ArgumentParser(description="Full HA + apps memory audit (capability-checked tests, history, live monitor, advice)")
    ap.add_argument("--config", help="JSON config file with keys: portainer_url, portainer_token, ha_url, ha_token, ha_container, endpoint_id, insecure")
    ap.add_argument("--portainer-url")
    ap.add_argument("--portainer-token")
    ap.add_argument("--endpoint-id", type=int)
    ap.add_argument("--ha-url")
    ap.add_argument("--ha-token")
    ap.add_argument("--ha-container", default=None, help="HA container name (default: homeassistant)")
    ap.add_argument("--live", type=int, default=0, metavar="MIN", help="live-monitor memory for N minutes")
    ap.add_argument("--wait-restart", action="store_true", help="with --live: wait for HA restart, then monitor from boot")
    ap.add_argument("--profiler", type=int, default=0, metavar="MIN", help="log object growth via HA profiler for N minutes (safe mode)")
    ap.add_argument("--non-interactive", action="store_true", help="never prompt; skip tests with missing credentials")
    ap.add_argument("--insecure", action="store_true",
                    help="do not verify HTTPS certificates (only for your own self-signed certificate)")
    ap.add_argument("--format", choices=["html", "md", "both"], default="html",
                    help="report format (default: html - styled, self-contained, end-user friendly)")
    ap.add_argument("-o", "--output", default="ha_memory_report",
                    help="output file name; extension is added per --format (default: ha_memory_report)")
    args = ap.parse_args()

    cfg = {}
    if args.config:
        with open(args.config, encoding="utf-8") as f:
            cfg = json.load(f)
    for k in ("portainer_url", "portainer_token", "endpoint_id", "ha_url", "ha_token", "ha_container"):
        v = getattr(args, k)
        if v:
            cfg[k] = v
    global INSECURE_TLS
    INSECURE_TLS = bool(args.insecure) or cfg.get("insecure") is True
    if INSECURE_TLS:
        warn("HTTPS certificates are NOT verified (--insecure)")
    cfg = prompt_missing(cfg, args.non_interactive)

    a = Audit(cfg)
    log("verifying access (each missing capability just skips its tests)...")
    a.connect()
    a.t1_apps()
    a.t2_host()
    a.t3_core()
    a.t4_files()
    a.t5_db()
    a.t6_history()
    a.t7_profiler(args.profiler)
    a.t8_live(args.live, args.wait_restart)
    a.render(args.output, args.format)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\naborted")
