# HA Health Check

A single-file, dependency-free **memory & health audit** for Home Assistant and its add-ons.

It answers the question *"why is Home Assistant eating all my RAM and restarting?"* by pulling
hard data from Portainer/Docker, the HA REST API, and the recorder database — then writing a
styled, self-contained **HTML report** (or Markdown) with a prioritized advice list.

It was built from a real investigation of a HAOS box where HA Core ballooned to ~4 GB,
exhausted swap, and restarted ~10×/day.

---

## What it checks

Every test is **capability-checked**: if you don't provide the access it needs, that test is
**skipped** and the rest still run. Give it only Portainer, only the HA token, or both.

| # | Test | Data it collects | Needs |
|---|------|------------------|-------|
| T1 | **Apps / add-ons** | Per-container real vs cached memory, CPU %, memory limit + %, restart count, uptime, add-on friendly names/versions | Portainer |
| T2 | **Host** | RAM/swap, load average vs cores, disk usage per mount, container memory **peak since boot**, non-core helper processes | Portainer (docker exec) |
| T3 | **HA Core** | Components, live/registered/unavailable entities, **per-integration footprint** (state memory + entity/device counts via the entity registry), config-entry error states | HA token (+ Portainer for per-integration) |
| T4 | **Config files** | Custom components with version + disk size + pip-reqs, `.storage` size, per-second automations, slowest-to-start integrations, recorder config, crash/fault logs | Portainer (docker exec) |
| T5 | **Recorder DB** | Per-table byte sizes, row counts, WAL size, top churn entities, churn grouped by integration, event stats | Portainer (docker exec) |
| T6 | **History** | Restart/crash timeline, uptime distribution, crash time-of-day histogram, memory trend from long-term statistics | T5 data |
| T7 | **Profiler** *(opt-in)* | Live Python object-growth over N minutes (**safe mode** — never the guppy heap dump, which can segfault a swap-starved instance) | HA token |
| T8 | **Live monitor** *(opt-in)* | Samples RAM over N minutes, growth rate (MB/min), detects restarts; `--wait-restart` measures from boot | Portainer |

Every finding feeds an **advice engine** that emits prioritized (P1/P2/P3) recommendations.

### See a sample report

A fictional, PII-free example of the output is in [`examples/`](examples/):

- [`ha_memory_report.example.md`](examples/ha_memory_report.example.md) — view it right here on GitHub
- `ha_memory_report.example.html` — download and open in a browser for the full styled version

(Synthetic data — it shows the format and the advice engine, not a real home.)

---

## Requirements

- **Python 3.8+** — standard library only, nothing to `pip install`.
- One or both of:
  - A **Portainer** instance managing your HA host, with an **API access token**.
  - A Home Assistant **long-lived access token**.

> The per-integration breakdown (T3) and the deep DB/file tests (T2, T4, T5) use Portainer's
> Docker *exec* to run small read-only Python snippets inside the HA container. If you only
> supply the HA token, you still get components/entities/profiler.

---

## Getting the credentials

**Portainer API token** — Portainer → *My account* → *Access tokens* → *Add access token*.

**HA long-lived token** — HA → your profile (bottom-left) → *Security* → *Long-lived access
tokens* → *Create token*.

---

## Setup

```bash
git clone https://github.com/niruse/HA-Health-Check.git
cd HA-Health-Check
cp ha_audit_config.sample.json ha_audit_config.json   # then edit in your URLs + tokens
```

`ha_audit_config.json` is **gitignored** — your real tokens never get committed.

```json
{
  "portainer_url": "http://YOUR_HA_IP:9000",
  "portainer_token": "ptr_XXXXXXXX...",
  "ha_url": "http://YOUR_HA_IP:8123",
  "ha_token": "eyJhbGci...",
  "ha_container": "homeassistant",
  "endpoint_id": 1
}
```

You can also skip the file and pass flags, or let it **prompt** you interactively (press Enter
to skip any credential you don't have).

---

## Usage

```bash
# Standard audit -> styled HTML report (default)
python ha_memory_audit.py --config ha_audit_config.json

# Markdown instead, or both
python ha_memory_audit.py --config ha_audit_config.json --format md
python ha_memory_audit.py --config ha_audit_config.json --format both -o audit

# Add a 15-minute live memory monitor + 5-minute object-growth profile
python ha_memory_audit.py --config ha_audit_config.json --live 15 --profiler 5

# Catch a full balloon cycle: wait for the next restart, then monitor 90 min from boot
python ha_memory_audit.py --config ha_audit_config.json --wait-restart --live 90 --profiler 5

# No config file — pass everything on the command line
python ha_memory_audit.py \
  --portainer-url http://IP:9000 --portainer-token ptr_xxx \
  --ha-url http://IP:8123 --ha-token eyJ... --format html
```

### Options

| Flag | Description |
|------|-------------|
| `--config FILE` | JSON config (see sample) |
| `--portainer-url` / `--portainer-token` / `--endpoint-id` | Portainer access |
| `--ha-url` / `--ha-token` / `--ha-container` | Home Assistant access (container defaults to `homeassistant`) |
| `--live MIN` | Live-monitor memory for N minutes (T8) |
| `--wait-restart` | With `--live`: wait for an HA restart, then monitor from boot |
| `--profiler MIN` | Log object growth via the HA profiler for N minutes (T7, safe mode) |
| `--format {html,md,both}` | Report format (default **html**) |
| `-o, --output NAME` | Output base name; extension added per format (default `ha_memory_report`) |
| `--non-interactive` | Never prompt; just skip tests with missing credentials |
| `--insecure` | Do not verify HTTPS certificates. Only for your own self-signed certificate (for example Portainer on port 9443); same as `"insecure": true` in the config |

For `https://` addresses the certificate is verified by default, so your tokens are sent only to
the server the address names. Plain `http://` addresses are not affected.

---

## About the "per-integration memory" number

Home Assistant has **no native per-integration memory metric** — every integration runs inside
one shared Python process, so the OS only sees one number. This tool gives the closest usable
proxy: it maps every entity to the integration that created it (via the entity registry) and
sums each integration's **state footprint** plus entity/device counts. Treat it as *relative*
ranking ("which integrations are heavy"), **not** an exact byte count of RAM per integration.

For a true leak hunt, use `--profiler` to see which Python object types grow after startup, and
then binary-search by disabling config entries in halves.

---

## Safety

- All checks are **read-only**. The in-container snippets only read files and query the DB in
  read-only mode; the live monitor only reads stats.
- The script **deliberately never calls `profiler.memory`** (the guppy heap dump). On a
  swap-starved instance that call can segfault HA Core — this was observed in the field. Only
  the lightweight `start_log_objects` growth logger is used.
- **Nothing is uploaded anywhere.** Reports are written to local files, which are gitignored.

---

## Output

The default HTML report is a single self-contained file (no external assets, light/dark aware,
mobile-friendly) containing: an executive summary, every test's tables, and the prioritized
advice list. The Markdown version has the same content in plain text.

> Generated reports (`ha_memory_report.*`) are **gitignored** because they contain your internal
> IPs, entity names, and container names.

---

## Disclaimer

Provided as-is, for use on infrastructure you own or are authorized to audit. Read-only by
design, but you are responsible for how you run it against your systems.
