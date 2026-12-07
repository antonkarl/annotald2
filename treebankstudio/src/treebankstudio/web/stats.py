"""Usage statistics without third parties, and without cookies for visitors.

Every page view and every query is written as one JSON line to
<log_dir>/usage-YYYY-MM.jsonl. Visitors are counted per day with a hash of
their address and browser under a random key that changes every day and is
never stored, so a visitor can be counted on one day but not followed from
day to day, and no address is written to disk.

A view also records, when known:
  country  two letters, looked up in a local copy of DB-IP's free country
           database (dbip-country-lite.csv.gz; see Geo); only the country
           is kept
  ref      where the visitor came from: a search engine's name, or the host
           of the linking page (other sites only; Referer header)
  bot      true for crawlers and scripts (by the browser name, or a request
           without Accept-Language, which browsers always send)
  owner    true for the site owner's own browsers: a cookie set by opening
           /stats with the key (the only cookie the site sets, and only there)
Queries carry the same flags, from the visitor's views that day. The summary
counts people (not bots, not the owner) and shows bots and the owner apart.

    tbs stats --log-dir logs          summary in the terminal
    /stats?key=...                    the same in the browser
"""
from __future__ import annotations

import array
import bisect
import csv
import datetime as dt
import gzip
import hashlib
import ipaddress
import json
import math
import os
import re
import secrets
import socket
import statistics
import threading
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit

GEO_FILE = "dbip-country-lite.csv.gz"

BOT_AGENT = re.compile(
    r"bot|crawl|spider|slurp|scrap|fetch|curl|wget|python|httpx|aiohttp|go-http|java/|okhttp|"
    r"libwww|axios|node|headless|phantom|lighthouse|pagespeed|preview|monitor|uptime|check|scan|"
    r"facebookexternalhit|embedly|whatsapp|telegram|discord|slack|ahrefs|semrush|majestic|"
    r"petal|bytespider|gpt|claude|anthropic|perplexity|ccbot|bingpreview|yandex|baidu|"
    r"feed|archive|validator|^mozilla/5\.0$", re.I)

SEARCH_ENGINES = [("google.", "Google"), ("bing.com", "Bing"), ("duckduckgo.", "DuckDuckGo"),
                  ("ecosia.", "Ecosia"), ("yahoo.", "Yahoo"), ("yandex.", "Yandex"),
                  ("baidu.", "Baidu"), ("startpage.", "Startpage"), ("qwant.", "Qwant"),
                  ("search.brave.", "Brave Search"), ("kagi.", "Kagi"), ("scholar.google", "Google Scholar")]


# ISO 3166-1 country names (from the iso-codes package)
COUNTRY_NAMES = {
    "AD": "Andorra", "AE": "United Arab Emirates", "AF": "Afghanistan",
    "AG": "Antigua and Barbuda", "AI": "Anguilla", "AL": "Albania", "AM": "Armenia",
    "AO": "Angola", "AQ": "Antarctica", "AR": "Argentina", "AS": "American Samoa", "AT": "Austria",
    "AU": "Australia", "AW": "Aruba", "AX": "Åland Islands", "AZ": "Azerbaijan",
    "BA": "Bosnia and Herzegovina", "BB": "Barbados", "BD": "Bangladesh", "BE": "Belgium",
    "BF": "Burkina Faso", "BG": "Bulgaria", "BH": "Bahrain", "BI": "Burundi", "BJ": "Benin",
    "BL": "Saint Barthélemy", "BM": "Bermuda", "BN": "Brunei Darussalam", "BO": "Bolivia",
    "BQ": "Bonaire, Sint Eustatius and Saba", "BR": "Brazil", "BS": "Bahamas", "BT": "Bhutan",
    "BV": "Bouvet Island", "BW": "Botswana", "BY": "Belarus", "BZ": "Belize", "CA": "Canada",
    "CC": "Cocos (Keeling) Islands", "CD": "Congo, The Democratic Republic of the",
    "CF": "Central African Republic", "CG": "Congo", "CH": "Switzerland", "CI": "Côte d'Ivoire",
    "CK": "Cook Islands", "CL": "Chile", "CM": "Cameroon", "CN": "China", "CO": "Colombia",
    "CR": "Costa Rica", "CU": "Cuba", "CV": "Cabo Verde", "CW": "Curaçao",
    "CX": "Christmas Island", "CY": "Cyprus", "CZ": "Czechia", "DE": "Germany", "DJ": "Djibouti",
    "DK": "Denmark", "DM": "Dominica", "DO": "Dominican Republic", "DZ": "Algeria",
    "EC": "Ecuador", "EE": "Estonia", "EG": "Egypt", "EH": "Western Sahara", "ER": "Eritrea",
    "ES": "Spain", "ET": "Ethiopia", "FI": "Finland", "FJ": "Fiji",
    "FK": "Falkland Islands (Malvinas)", "FM": "Micronesia, Federated States of",
    "FO": "Faroe Islands", "FR": "France", "GA": "Gabon", "GB": "United Kingdom", "GD": "Grenada",
    "GE": "Georgia", "GF": "French Guiana", "GG": "Guernsey", "GH": "Ghana", "GI": "Gibraltar",
    "GL": "Greenland", "GM": "Gambia", "GN": "Guinea", "GP": "Guadeloupe",
    "GQ": "Equatorial Guinea", "GR": "Greece",
    "GS": "South Georgia and the South Sandwich Islands", "GT": "Guatemala", "GU": "Guam",
    "GW": "Guinea-Bissau", "GY": "Guyana", "HK": "Hong Kong",
    "HM": "Heard Island and McDonald Islands", "HN": "Honduras", "HR": "Croatia", "HT": "Haiti",
    "HU": "Hungary", "ID": "Indonesia", "IE": "Ireland", "IL": "Israel", "IM": "Isle of Man",
    "IN": "India", "IO": "British Indian Ocean Territory", "IQ": "Iraq", "IR": "Iran",
    "IS": "Iceland", "IT": "Italy", "JE": "Jersey", "JM": "Jamaica", "JO": "Jordan", "JP": "Japan",
    "KE": "Kenya", "KG": "Kyrgyzstan", "KH": "Cambodia", "KI": "Kiribati", "KM": "Comoros",
    "KN": "Saint Kitts and Nevis", "KP": "North Korea", "KR": "South Korea", "KW": "Kuwait",
    "KY": "Cayman Islands", "KZ": "Kazakhstan", "LA": "Laos", "LB": "Lebanon", "LC": "Saint Lucia",
    "LI": "Liechtenstein", "LK": "Sri Lanka", "LR": "Liberia", "LS": "Lesotho", "LT": "Lithuania",
    "LU": "Luxembourg", "LV": "Latvia", "LY": "Libya", "MA": "Morocco", "MC": "Monaco",
    "MD": "Moldova", "ME": "Montenegro", "MF": "Saint Martin (French part)", "MG": "Madagascar",
    "MH": "Marshall Islands", "MK": "North Macedonia", "ML": "Mali", "MM": "Myanmar",
    "MN": "Mongolia", "MO": "Macao", "MP": "Northern Mariana Islands", "MQ": "Martinique",
    "MR": "Mauritania", "MS": "Montserrat", "MT": "Malta", "MU": "Mauritius", "MV": "Maldives",
    "MW": "Malawi", "MX": "Mexico", "MY": "Malaysia", "MZ": "Mozambique", "NA": "Namibia",
    "NC": "New Caledonia", "NE": "Niger", "NF": "Norfolk Island", "NG": "Nigeria",
    "NI": "Nicaragua", "NL": "Netherlands", "NO": "Norway", "NP": "Nepal", "NR": "Nauru",
    "NU": "Niue", "NZ": "New Zealand", "OM": "Oman", "PA": "Panama", "PE": "Peru",
    "PF": "French Polynesia", "PG": "Papua New Guinea", "PH": "Philippines", "PK": "Pakistan",
    "PL": "Poland", "PM": "Saint Pierre and Miquelon", "PN": "Pitcairn", "PR": "Puerto Rico",
    "PS": "Palestine, State of", "PT": "Portugal", "PW": "Palau", "PY": "Paraguay", "QA": "Qatar",
    "RE": "Réunion", "RO": "Romania", "RS": "Serbia", "RU": "Russian Federation", "RW": "Rwanda",
    "SA": "Saudi Arabia", "SB": "Solomon Islands", "SC": "Seychelles", "SD": "Sudan",
    "SE": "Sweden", "SG": "Singapore", "SH": "Saint Helena, Ascension and Tristan da Cunha",
    "SI": "Slovenia", "SJ": "Svalbard and Jan Mayen", "SK": "Slovakia", "SL": "Sierra Leone",
    "SM": "San Marino", "SN": "Senegal", "SO": "Somalia", "SR": "Suriname", "SS": "South Sudan",
    "ST": "Sao Tome and Principe", "SV": "El Salvador", "SX": "Sint Maarten (Dutch part)",
    "SY": "Syria", "SZ": "Eswatini", "TC": "Turks and Caicos Islands", "TD": "Chad",
    "TF": "French Southern Territories", "TG": "Togo", "TH": "Thailand", "TJ": "Tajikistan",
    "TK": "Tokelau", "TL": "Timor-Leste", "TM": "Turkmenistan", "TN": "Tunisia", "TO": "Tonga",
    "TR": "Türkiye", "TT": "Trinidad and Tobago", "TV": "Tuvalu", "TW": "Taiwan", "TZ": "Tanzania",
    "UA": "Ukraine", "UG": "Uganda", "UM": "United States Minor Outlying Islands",
    "US": "United States", "UY": "Uruguay", "UZ": "Uzbekistan",
    "VA": "Holy See (Vatican City State)", "VC": "Saint Vincent and the Grenadines",
    "VE": "Venezuela", "VG": "Virgin Islands, British", "VI": "Virgin Islands, U.S.",
    "VN": "Vietnam", "VU": "Vanuatu", "WF": "Wallis and Futuna", "WS": "Samoa", "YE": "Yemen",
    "YT": "Mayotte", "ZA": "South Africa", "ZM": "Zambia", "ZW": "Zimbabwe",
}


def is_bot(agent: str, accept_language: str) -> bool:
    return not agent or not accept_language or bool(BOT_AGENT.search(agent))


def referrer(ref: str, own_host: str) -> str | None:
    """A search engine's name, or the other site's host; None for none or this site."""
    if not ref:
        return None
    try:
        host = (urlsplit(ref).hostname or "").lower()
    except ValueError:
        return None
    if not host or host == own_host or host.removeprefix("www.") == own_host.removeprefix("www."):
        return None
    for part, name in sorted(SEARCH_ENGINES, key=lambda e: -len(e[0])):
        if part in host:
            return "search: " + name
    return host.removeprefix("www.")


class Geo:
    """Country of an address, from DB-IP's free country database (CSV:
    first address, last address, country; CC BY 4.0, https://db-ip.com).
    Kept compact: the first address of each range in an array, IPv6 by its
    first 64 bits (a network's prefix; countries are not assigned below
    it), and two letters per range. Loaded in a thread at start; until then,
    and without the file, the country is unknown."""

    def __init__(self, path: Path | None):
        self.ready = False
        self.v4, self.v4c = array.array("I"), bytearray()
        self.v6, self.v6c = array.array("Q"), bytearray()
        if path and path.exists():
            threading.Thread(target=self._load, args=(path,), daemon=True).start()

    def _load(self, path: Path):
        v4, v4c, v6, v6c = array.array("I"), bytearray(), array.array("Q"), bytearray()
        with gzip.open(path, "rt", encoding="ascii", newline="") as f:
            for row in csv.reader(f):
                if len(row) < 3 or len(row[2]) != 2:
                    continue
                try:
                    if ":" in row[0]:
                        first = int.from_bytes(socket.inet_pton(socket.AF_INET6, row[0]), "big")
                        v6_range = True
                    else:
                        first = int.from_bytes(socket.inet_aton(row[0]), "big")
                        last = int.from_bytes(socket.inet_aton(row[1]), "big")
                        v6_range = False
                except OSError:
                    continue
                code = row[2].encode()
                if not v6_range:
                    # each range, then the address after it marked '--' (a gap,
                    # unless the next range starts there and takes the place)
                    if v4 and v4[-1] == first:
                        v4c[-2:] = code
                    elif not v4 or v4[-1] < first:
                        v4.append(first); v4c += code
                    else:
                        continue
                    if last < 2**32 - 1:
                        v4.append(last + 1); v4c += b"--"
                else:
                    top = first >> 64
                    if v6 and v6[-1] >= top:        # a range inside a /64 already listed
                        continue
                    v6.append(top); v6c += code
        self.v4, self.v4c, self.v6, self.v6c = v4, v4c, v6, v6c
        self.ready = True

    def country(self, address: str) -> str | None:
        if not self.ready:
            return None
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            return None
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if ip.version == 4:
            keys, codes, key = self.v4, self.v4c, int(ip)
        else:
            keys, codes, key = self.v6, self.v6c, int(ip) >> 64
        i = bisect.bisect_right(keys, key) - 1
        if i < 0:
            return None
        code = codes[2 * i:2 * i + 2].decode()
        return None if code in ("--", "ZZ") else code


class UsageLog:
    def __init__(self, log_dir: str | Path | None, geo_file: str | Path | None = None):
        self.dir = Path(log_dir) if log_dir else None
        if self.dir:
            self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self._day, self._salt = None, None
        self._flags: dict[str, dict] = {}       # today's visitors: bot/owner, for their queries
        if geo_file is None and self.dir:
            geo_file = os.environ.get("TBS_GEO_FILE") or self.dir.parent / "geo" / GEO_FILE
        self.geo = Geo(Path(geo_file) if geo_file else None)

    def visitor(self, ip: str, agent: str) -> str:
        today = dt.date.today().isoformat()
        with self.lock:
            if self._day != today:
                self._day, self._salt = today, secrets.token_bytes(16)
                self._flags = {}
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

    def mark(self, visitor: str, *, bot: bool = False, owner: bool = False):
        """Remember today's flags of a visitor, for the queries they run."""
        flags = {k: True for k, v in (("bot", bot), ("owner", owner)) if v}
        with self.lock:
            if flags:
                self._flags[visitor] = flags
            else:
                self._flags.pop(visitor, None)

    def view(self, path: str, visitor: str, *, ip: str = "", ref: str | None = None,
             bot: bool = False, owner: bool = False):
        self.mark(visitor, bot=bot, owner=owner)
        rec = {"type": "view", "path": path, "visitor": visitor}
        country = self.geo.country(ip) if ip and not bot else None
        if country:
            rec["country"] = country
        if ref:
            rec["ref"] = ref
        if bot:
            rec["bot"] = True
        if owner:
            rec["owner"] = True
        self._write(rec)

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
        with self.lock:
            rec.update(self._flags.get(visitor, {}))
        self._write(rec)


# from this day the log tells bots and the owner apart and records countries
# and referrers; before it, everything counts as people
FLAGS_SINCE = "2026-12-03"


def _kind(r: dict) -> str:
    return "owner" if r.get("owner") else "bot" if r.get("bot") else "people"


def summarize(log_dir: str | Path, days: int = 30) -> dict:
    """Per day: visitors, page views and queries of people (not bots, not the
    owner), and the views of bots and the owner; for people: countries
    (visitors), where they came from and pages (views), queries per corpus,
    query states and times."""
    log_dir = Path(log_dir)
    since = (dt.date.today() - dt.timedelta(days=days - 1)).isoformat()
    per_day = defaultdict(lambda: {"views": 0, "visitors": set(), "queries": 0, "query_visitors": set(),
                                   "bot_views": 0, "owner_views": 0, "owner_queries": 0})
    corpora, states, ms, pages, refs = Counter(), Counter(), [], Counter(), Counter()
    countries = defaultdict(set)                 # country -> {(day, visitor)}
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
                d, kind = per_day[day], _kind(r)
                if r.get("type") == "view":
                    if kind != "people":
                        d[f"{kind}_views"] += 1
                        continue
                    d["views"] += 1
                    d["visitors"].add(r.get("visitor"))
                    pages[r.get("path", "")] += 1
                    if r.get("ref"):
                        refs[r["ref"]] += 1
                    if day >= FLAGS_SINCE:
                        countries[r.get("country") or "?"].add((day, r.get("visitor")))
                elif r.get("type") == "query":
                    if kind == "owner":
                        d["owner_queries"] += 1
                        continue
                    if kind == "bot":
                        continue
                    d["queries"] += 1
                    d["query_visitors"].add(r.get("visitor"))
                    corpora[r.get("corpus", "")] += 1
                    states[r.get("state", "")] += 1
                    if r.get("state") == "done" and r.get("ms") is not None:
                        ms.append(r["ms"])
    days_out = [{"day": day, "views": d["views"], "visitors": len(d["visitors"] | d["query_visitors"]),
                 "queries": d["queries"], "querying_visitors": len(d["query_visitors"]),
                 "bot_views": d["bot_views"], "owner_views": d["owner_views"],
                 "owner_queries": d["owner_queries"], "filtered": day >= FLAGS_SINCE}
                for day, d in sorted(per_day.items())]
    return {
        "since": since, "flags_since": FLAGS_SINCE, "days": days_out,
        "totals": {k: sum(d[k] for d in days_out)
                   for k in ("views", "queries", "bot_views", "owner_views", "owner_queries")},
        "corpora": corpora.most_common(), "states": dict(states), "pages": pages.most_common(20),
        "referrers": refs.most_common(30),
        "countries": sorted(((c, len(v)) for c, v in countries.items()), key=lambda x: (-x[1], x[0])),
        "query_ms": {"median": statistics.median(ms) if ms else None,
                     "p95": sorted(ms)[max(0, math.ceil(0.95 * len(ms)) - 1)] if ms else None, "n": len(ms)},
    }


def _country_name(code: str) -> str:
    return COUNTRY_NAMES.get(code, code) if code != "?" else "unknown"


def render_text(s: dict) -> str:
    t = s["totals"]
    out = [f"Usage since {s['since']}: {t['views']:,} page views and {t['queries']:,} queries by people",
           f"(not counted: {t['bot_views']:,} views by bots; {t['owner_views']:,} views and "
           f"{t['owner_queries']:,} queries of your own; bots and you are told apart from {s['flags_since']})", "",
           f"{'day':12}{'visitors':>10}{'views':>8}{'queries':>9}{'querying':>10}{'bots':>7}{'you':>6}"]
    for d in s["days"]:
        mark = "" if d["filtered"] else "  (bots and you included)"
        out.append(f"{d['day']:12}{d['visitors']:>10}{d['views']:>8}{d['queries']:>9}{d['querying_visitors']:>10}"
                   f"{d['bot_views']:>7}{d['owner_views']:>6}{mark}")
    if s["countries"]:
        out += ["", f"visitors per country (since {s['flags_since']}; a visitor counts once a day):"]
        out += [f"  {n:>7}  {_country_name(c)}" for c, n in s["countries"]]
    if s["referrers"]:
        out += ["", "page views from other sites:"] + [f"  {n:>7}  {r}" for r, n in s["referrers"]]
    out += ["", "pages:"] + [f"  {n:>7}  {p}" for p, n in s["pages"]]
    out += ["", "queries per corpus:"] + [f"  {n:>7}  {c}" for c, n in s["corpora"]]
    out += ["", "query outcomes: " + ", ".join(f"{k} {v}" for k, v in sorted(s["states"].items()))]
    q = s["query_ms"]
    if q["n"]:
        out.append(f"query time: median {q['median'] / 1000:.2f} s, 95% under {q['p95'] / 1000:.2f} s")
    return "\n".join(out) + "\n"


def render_html(s: dict, owner: bool = False, key: str = "") -> str:
    import html
    from urllib.parse import quote
    t = s["totals"]
    rows = "".join(f"<tr><td>{d['day']}{'' if d['filtered'] else ' *'}</td><td>{d['visitors']}</td>"
                   f"<td>{d['views']}</td><td>{d['queries']}</td><td>{d['querying_visitors']}</td>"
                   f"<td>{d['bot_views']}</td><td>{d['owner_views']}</td></tr>" for d in s["days"])
    def table(items, name=lambda x: x):
        return "<table>" + "".join(f"<tr><td>{html.escape(name(a))}</td><td>{n}</td></tr>"
                                   for a, n in items) + "</table>" if items else "<p>None yet.</p>"
    q = s["query_ms"]
    qt = (f"median {q['median'] / 1000:.2f} s, 95% under {q['p95'] / 1000:.2f} s" if q["n"] else "–")
    k = quote(key)
    me = ("<p><strong>This browser is marked as yours</strong>: its views and queries are counted apart. "
          f"<a href=\"/stats?key={k}&amp;forget=1\">Stop marking it</a>.</p>" if owner else
          "<p>This browser is not marked as yours. "
          f"<a href=\"/stats?key={k}&amp;mark=1\">Mark it</a> (a cookie on this browser only), "
          "so that your own visits and queries are counted apart.</p>")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Usage · Treebank Studio</title>
<meta name="robots" content="noindex">
<link rel="stylesheet" href="/static/style.css"><link rel="stylesheet" href="/static/docs.css"></head>
<body><main class="wrap doc"><h1>Usage since {s['since']}</h1>
{me}
<p>By people: {t['views']:,} page views, {t['queries']:,} queries.
Not counted: {t['bot_views']:,} views by bots; {t['owner_views']:,} views and {t['owner_queries']:,} queries of your own.
Outcomes: {html.escape(', '.join(f'{k} {v}' for k, v in sorted(s['states'].items())))}. Query time: {qt}.</p>
<h2>Per day</h2><table><tr><th>day</th><th>visitors</th><th>page views</th><th>queries</th>
<th>visitors who queried</th><th>bot views</th><th>your views</th></tr>{rows}</table>
<p class="hint">* Before {s['flags_since']}, bots and your own visits were not told apart and are counted as people.</p>
<h2>Visitors per country</h2><p class="hint">Since {s['flags_since']}; a visitor counts once a day.</p>
{table(s['countries'], _country_name)}
<h2>Came from</h2><p class="hint">Page views that came from a search engine or another site.
Search engines no longer pass on the words searched for; Google Search Console shows them.</p>
{table(s['referrers'])}
<h2>Pages</h2>{table(s['pages'])}
<h2>Queries per corpus</h2>{table(s['corpora'])}
<p class="hint">Visitors are counted per day without cookies; see stats.py.
<a href="https://db-ip.com">IP Geolocation by DB-IP</a> (CC BY 4.0).</p></main></body></html>"""
