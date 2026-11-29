"""Usage statistics without cookies or third parties.

Every page view and every query is written as one JSON line to
<log_dir>/usage-YYYY-MM.jsonl. Visitors are counted per day with a hash of
their address and browser under a random key that changes every day and is
never stored, so a visitor can be counted on one day but not followed from
day to day, and no address is written to disk.

    tbs stats --log-dir logs          summary in the terminal
    /stats?key=...                    the same in the browser
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import secrets
import statistics
import threading
from collections import Counter, defaultdict
from pathlib import Path


class UsageLog:
    def __init__(self, log_dir: str | Path | None):
        self.dir = Path(log_dir) if log_dir else None
        if self.dir:
            self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self._day, self._salt = None, None

    def visitor(self, ip: str, agent: str) -> str:
        today = dt.date.today().isoformat()
        with self.lock:
            if self._day != today:
                self._day, self._salt = today, secrets.token_bytes(16)
            salt = self._salt
        return hashlib.sha256(salt + f"{ip}|{agent}".encode()).hexdigest()[:16]

    def _write(self, record: dict):
        if not self.dir:
            return
        now = dt.datetime.now(dt.timezone.utc)
        record = {"t": now.isoformat(timespec="seconds"), **record}
        path = self.dir / f"usage-{now:%Y-%m}.jsonl"
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with self.lock, open(path, "a", encoding="utf-8") as f:
            f.write(line)

    def view(self, path: str, visitor: str):
        self._write({"type": "view", "path": path, "visitor": visitor})

    def query(self, corpus: str, state: str, seconds: float, results: int | None,
              visitor: str, error: str | None = None, lane: str = "quick",
              restarted: bool = False):
        rec = {"type": "query", "corpus": corpus, "state": state, "ms": round(seconds * 1000),
               "results": results, "visitor": visitor}
        if error:
            rec["error"] = error
        if lane != "quick":             # a large query (web/jobs.py); ms: its run in the heavy lane
            rec["lane"] = lane
        if restarted:
            rec["restarted"] = True
        self._write(rec)


def summarize(log_dir: str | Path, days: int = 30) -> dict:
    """Per day: page views, visitors, queries; per corpus: queries; overall:
    query states and times."""
    log_dir = Path(log_dir)
    since = (dt.date.today() - dt.timedelta(days=days - 1)).isoformat()
    per_day = defaultdict(lambda: {"views": 0, "visitors": set(), "queries": 0, "query_visitors": set()})
    corpora, states, ms, pages = Counter(), Counter(), [], Counter()
    for path in sorted(log_dir.glob("usage-*.jsonl")):
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                day = r.get("t", "")[:10]
                if day < since:
                    continue
                d = per_day[day]
                if r.get("type") == "view":
                    d["views"] += 1
                    d["visitors"].add(r.get("visitor"))
                    pages[r.get("path", "")] += 1
                elif r.get("type") == "query":
                    d["queries"] += 1
                    d["query_visitors"].add(r.get("visitor"))
                    corpora[r.get("corpus", "")] += 1
                    states[r.get("state", "")] += 1
                    if r.get("state") == "done" and r.get("ms") is not None:
                        ms.append(r["ms"])
    days_out = [{"day": day, "views": d["views"], "visitors": len(d["visitors"] | d["query_visitors"]),
                 "queries": d["queries"], "querying_visitors": len(d["query_visitors"])}
                for day, d in sorted(per_day.items())]
    return {
        "since": since, "days": days_out,
        "totals": {k: sum(d[k] for d in days_out) for k in ("views", "queries")},
        "corpora": corpora.most_common(), "states": dict(states), "pages": pages.most_common(10),
        "query_ms": {"median": statistics.median(ms) if ms else None,
                     "p95": sorted(ms)[max(0, math.ceil(0.95 * len(ms)) - 1)] if ms else None, "n": len(ms)},
    }


def render_text(s: dict) -> str:
    out = [f"Usage since {s['since']}: {s['totals']['views']:,} page views, {s['totals']['queries']:,} queries", "",
           f"{'day':12}{'visitors':>10}{'views':>8}{'queries':>9}{'querying':>10}"]
    for d in s["days"]:
        out.append(f"{d['day']:12}{d['visitors']:>10}{d['views']:>8}{d['queries']:>9}{d['querying_visitors']:>10}")
    out += ["", "queries per corpus:"] + [f"  {n:>7}  {c}" for c, n in s["corpora"]]
    out += ["", "query outcomes: " + ", ".join(f"{k} {v}" for k, v in sorted(s["states"].items()))]
    q = s["query_ms"]
    if q["n"]:
        out.append(f"query time: median {q['median'] / 1000:.2f} s, 95% under {q['p95'] / 1000:.2f} s")
    return "\n".join(out) + "\n"


def render_html(s: dict) -> str:
    import html
    rows = "".join(f"<tr><td>{d['day']}</td><td>{d['visitors']}</td><td>{d['views']}</td>"
                   f"<td>{d['queries']}</td><td>{d['querying_visitors']}</td></tr>" for d in s["days"])
    corp = "".join(f"<tr><td>{html.escape(c)}</td><td>{n}</td></tr>" for c, n in s["corpora"])
    q = s["query_ms"]
    qt = (f"median {q['median'] / 1000:.2f} s, 95% under {q['p95'] / 1000:.2f} s" if q["n"] else "–")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Usage · Treebank Studio</title>
<link rel="stylesheet" href="/static/style.css"><link rel="stylesheet" href="/static/docs.css"></head>
<body><main class="wrap doc"><h1>Usage since {s['since']}</h1>
<p>{s['totals']['views']:,} page views, {s['totals']['queries']:,} queries.
Outcomes: {html.escape(', '.join(f'{k} {v}' for k, v in sorted(s['states'].items())))}. Query time: {qt}.</p>
<h2>Per day</h2><table><tr><th>day</th><th>visitors</th><th>page views</th><th>queries</th><th>visitors who queried</th></tr>{rows}</table>
<h2>Queries per corpus</h2><table>{corp}</table>
<p class="hint">Visitors are counted per day without cookies; see stats.py.</p></main></body></html>"""
