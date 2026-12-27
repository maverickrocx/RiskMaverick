#!/usr/bin/env python3
"""Refresh benchmark marks from free primary sources into _data/marks.yml.

Every mark endpoint here is free and needs no API key. Most are the primary
publisher's own; the grains and TTF come from Yahoo Finance's public chart
feed, as CBOT and ICE Endex publish none. The live-feed fallbacks (ticker and
market tiles) also come from Yahoo's chart feed, with FMP_API_KEY as a backup.
Run daily by .github/workflows/refresh-marks.yml, and again by the risk-wire
routine so the hub tiles are current before the brief goes out.

Design rules:
  * A mark is only written if it parses cleanly AND passes a sanity band.
  * On any failure the previous value is preserved untouched — a stale-but-true
    mark is always better than a wrong one, and the `asof` date makes the
    staleness visible on the page.
  * Every mark carries its own asof date and source label.
"""

import csv, io, json, os, re, sys, urllib.parse, urllib.request, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "_data" / "marks.yml"
UA = {"User-Agent": "RiskMaverick-marks-refresh/1.0 (+https://riskmaverick.com)"}
TIMEOUT = 45


def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read().decode("utf-8", errors="replace")


def fmt_date(d):
    """Portable '5 Jul 2026' — %-d is glibc-only and fails on Windows."""
    return f"{d.day} {d:%b %Y}"


def band(name, value, lo, hi):
    """Reject implausible values — a parser that silently grabs the wrong
    column is more dangerous than no update at all."""
    if not (lo <= value <= hi):
        raise ValueError(f"{name} out of band: {value} not in [{lo}, {hi}]")
    return value


# ── Fetchers: each returns (price_string, asof_string, source) ───────────

_EIA_DAILY = {}


def eia_daily():
    """EIA's own daily prices page, updated each weekday morning (US ET).

    FRED's copies of the EIA spot series (DCOILWTICO etc.) only update when
    EIA posts its weekly history file, so they run up to ~8 days behind. This
    page carries the prior session's WTI, Brent and Henry Hub the next morning.
    Returns {"date": date, "wti": float, "brent": float, "henry_hub": float};
    raises if the page layout has changed."""
    if not _EIA_DAILY:
        html = get("https://www.eia.gov/todayinenergy/prices.php")
        m = re.search(r"Wholesale Spot Petroleum Prices,\s*(\d{1,2})/(\d{1,2})/(\d{2})\s*Close", html)
        if not m:
            raise ValueError("EIA daily page: no spot-petroleum close date")
        out = {"date": datetime.date(2000 + int(m.group(3)), int(m.group(1)), int(m.group(2)))}
        # Henry Hub is the "Louisiana" row of the spot gas table.
        for key, label in (("wti", "WTI"), ("brent", "Brent"), ("henry_hub", "Louisiana")):
            r = re.search(r'<td class="s[12]">\s*' + label + r'\s*</td>\s*<td class="d1">\s*([\d.,]+)\s*</td>', html)
            if not r:
                raise ValueError(f"EIA daily page: no {label} row")
            out[key] = float(r.group(1).replace(",", ""))
        _EIA_DAILY.update(out)
    return _EIA_DAILY


def _eia_or_fred(key, series_id, lo, hi):
    """Newest of EIA's daily page and FRED's copy of the same EIA series —
    FRED stays as the fallback if the daily page is down or changes layout."""
    cands = []
    try:
        e = eia_daily()
        cands.append((e["date"], band(key, e[key if key != "brent_spot" else "brent"], lo, hi)))
    except Exception as ex:
        print(f"  note {key:10s} EIA daily page unavailable ({ex}); using FRED")
    try:
        obs = fred(series_id)
        if obs:
            d = max(obs)
            cands.append((d, band(key, obs[d], lo, hi)))
    except Exception as ex:
        print(f"  note {key:10s} FRED unavailable ({ex})")
    if not cands:
        raise ValueError(f"no {key} observation from EIA or FRED")
    d, v = max(cands)
    return f"${v:,.2f}", fmt_date(d), "EIA"


def henry_hub():
    return _eia_or_fred("henry_hub", "DHHNGSP", 0.5, 40)


def treasury():
    year = datetime.date.today().year
    txt = get("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
              f"daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve&_format=csv")
    rdr = list(csv.DictReader(io.StringIO(txt)))
    if not rdr:
        raise ValueError("empty treasury csv")
    row = rdr[0]  # newest first
    d = datetime.datetime.strptime(row["Date"], "%m/%d/%Y").date()
    out = {}
    for key, col in (("us2y", "2 Yr"), ("us10y", "10 Yr"), ("us30y", "30 Yr")):
        v = band(key, float(row[col]), 0.0, 20.0)
        out[key] = (f"{v:.2f}%", fmt_date(d), "US Treasury")
    return out


def sofr():
    d = json.loads(get("https://markets.newyorkfed.org/api/rates/secured/sofr/last/1.json"))
    r = d["refRates"][0]
    v = band("sofr", float(r["percentRate"]), 0.0, 20.0)
    dt = datetime.date.fromisoformat(r["effectiveDate"])
    return f"{v:.2f}%", fmt_date(dt), "NY Fed"


def estr():
    txt = get("https://data-api.ecb.europa.eu/service/data/EST/B.EU000A2X2A25.WT"
              "?lastNObservations=1&format=csvdata")
    row = list(csv.DictReader(io.StringIO(txt)))[-1]
    v = band("estr", float(row["OBS_VALUE"]), -2.0, 20.0)
    dt = datetime.date.fromisoformat(row["TIME_PERIOD"])
    return f"{v:.3f}%", fmt_date(dt), "ECB"


def german_power():
    d = json.loads(get("https://api.energy-charts.info/price?bzn=DE-LU"))
    px = [x for x in d["price"] if x is not None]
    if len(px) < 20:
        raise ValueError("too few German price points")
    avg = band("de_da", sum(px) / len(px), -500, 3000)
    lo, hi = min(px), max(px)
    dt = datetime.datetime.fromtimestamp(d["unix_seconds"][len(d["unix_seconds"]) // 2], datetime.timezone.utc).date()
    return (f"€{avg:,.2f}", fmt_date(dt), "SMARD",
            {"low": round(lo, 2), "high": round(hi, 2), "points": len(px)})


def lme(field, key, lo, hi):
    html = get(f"https://www.westmetall.com/en/markdaten.php?action=table&field={field}")
    # Dates render as "23. September 2026" — 18 chars. The cap must fit the
    # longest month name, or long months are skipped and the parser silently
    # falls through to an older row (it froze at 28 Aug for all of September).
    cells = re.findall(r"<td[^>]*>([^<]{3,30})</td>", html)
    for i, c in enumerate(cells):
        m = re.match(r"^\s*(\d{1,2})\.\s*([A-Za-z]+)\s*(\d{4})\s*$", c)
        if m and i + 1 < len(cells):
            v = float(cells[i + 1].strip().replace(",", ""))
            v = band(key, v, lo, hi)
            dt = datetime.datetime.strptime(
                f"{m.group(1)} {m.group(2)[:3]} {m.group(3)}", "%d %b %Y").date()
            return f"${v:,.0f}", fmt_date(dt), "LME"
    raise ValueError(f"no {key} row parsed")


_FRED_CACHE = {}


def fred(series_id):
    """Return {date: float} for a FRED/EIA daily series, skipping '.' gaps.

    Memoised: the crude tiles read Brent and WTI three times between them,
    and FRED is the flakiest endpoint here — one fetch per series per run."""
    if series_id not in _FRED_CACHE:
        rows = [r for r in csv.reader(io.StringIO(get(
            f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"))) if len(r) == 2]
        _FRED_CACHE[series_id] = {datetime.date.fromisoformat(d): float(v)
                                  for d, v in rows[1:] if v not in (".", "")}
    return _FRED_CACHE[series_id]


def wti():
    """EIA Cushing WTI spot — the primary published US crude benchmark."""
    return _eia_or_fred("wti", "DCOILWTICO", 5, 300)


def brent_spot():
    """EIA Europe Brent spot. Feeds the Brent-WTI tile; the Brent tile
    itself hydrates live in the browser from the market feed."""
    return _eia_or_fred("brent_spot", "DCOILBRENTEU", 5, 300)


def brent_wti():
    """Transatlantic spread, derived from the two EIA spot series on the
    latest date both publish — never mix dates across the two legs."""
    cands = []
    try:
        e = eia_daily()   # both legs sit in one table under one close date
        cands.append((e["date"], e["brent"] - e["wti"]))
    except Exception:
        pass
    try:
        b, w = fred("DCOILBRENTEU"), fred("DCOILWTICO")
        common = set(b) & set(w)
        if common:
            d = max(common)
            cands.append((d, b[d] - w[d]))
    except Exception:
        pass
    if not cands:
        raise ValueError("no common Brent/WTI date")
    d, v = max(cands)
    v = band("brent_wti", v, -30, 40)
    return f"${v:,.2f}", fmt_date(d), "derived"


def fed_target():
    """FOMC target range from the Board's own published series."""
    lo_s, hi_s = fred("DFEDTARL"), fred("DFEDTARU")
    d = max(set(lo_s) & set(hi_s))
    lo = band("fed_target_lo", lo_s[d], 0.0, 25.0)
    hi = band("fed_target_hi", hi_s[d], 0.0, 25.0)
    if hi < lo:
        raise ValueError(f"inverted fed target range {lo}-{hi}")
    return f"{lo:.2f}–{hi:.2f}%", fmt_date(d), "Federal Reserve"


def rggi():
    """Latest RGGI allowance auction clearing price. Quarterly, not a
    continuous quote, so the `asof` is the auction, not a trade date."""
    txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", get(
        "https://www.rggi.org/auctions/auction-results/prices-volumes")))
    m = re.search(r"Auction (\d+) (\d{4}-\d{2}-\d{2}) [\d,]+ [\d,]+ [\d,]+ \$([\d.]+)", txt)
    if not m:
        raise ValueError("no RGGI auction row parsed")
    v = band("rggi", float(m.group(3)), 1, 200)
    d = datetime.date.fromisoformat(m.group(2))
    return f"${v:,.2f}", f"Auction {m.group(1)}, {d:%b %Y}", "RGGI"


def eua():
    """Latest successful EU ETS primary auction on EEX — the official auction
    platform's own clearing price, published as a public workbook each day.
    Like RGGI it is an auction result, not the ICE December future, so the
    tile labels it as such. Parsed with the stdlib: no openpyxl in CI."""
    import zipfile
    year = datetime.date.today().year
    req = urllib.request.Request(
        "https://public.eex-group.com/eex/eua-auction-report/"
        f"emission-spot-primary-market-auction-report-{year}-data.xlsx", headers=UA)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        z = zipfile.ZipFile(io.BytesIO(r.read()))
    strings = [re.sub(r"<[^>]+>", "", s) for s in re.findall(
        r"<si>(.*?)</si>", z.read("xl/sharedStrings.xml").decode("utf-8"), re.S)]
    best = None
    for row in re.findall(r"<row[^>]*>(.*?)</row>",
                          z.read("xl/worksheets/sheet1.xml").decode("utf-8"), re.S):
        cells = {}
        for col, attrs, body in re.findall(
                r'<c r="([A-Z]+)\d+"([^>]*?)(?:/>|>(.*?)</c>)', row, re.S):
            v = re.search(r"<v>(.*?)</v>", body or "")
            v = v.group(1) if v else ""
            cells[col] = strings[int(v)] if 't="s"' in attrs and v else v
        # B = Excel serial date, F = status, G = auction clearing price €/t.
        try:
            serial, price = float(cells.get("B", "")), float(cells.get("G", ""))
        except ValueError:
            continue          # header and title rows
        if cells.get("F", "").strip().lower() != "successful":
            continue
        d = datetime.date(1899, 12, 30) + datetime.timedelta(days=int(serial))
        if best is None or d > best[0]:
            best = (d, price)
    if not best:
        raise ValueError("no successful EUA auction row parsed")
    v = band("eua", best[1], 5, 300)
    return f"€{v:,.2f}", fmt_date(best[0]), "EEX auction"


def yahoo_future(sym, key, pfx, scale, lo, hi, source):
    """Front-month settlement from Yahoo Finance's public chart endpoint, for
    benchmarks whose exchange (CBOT, ICE Endex) publishes no free feed. Only
    `v8/finance/chart` answers scripts; `quoteSummary` is blocked. Delayed,
    third-party data — the tile's source label says so."""
    req = urllib.request.Request(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}"
        "?range=5d&interval=1d", headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        meta = json.loads(r.read().decode("utf-8"))["chart"]["result"][0]["meta"]
    v = band(key, float(meta["regularMarketPrice"]) * scale, lo, hi)
    d = datetime.datetime.fromtimestamp(meta["regularMarketTime"], datetime.timezone.utc).date()
    return f"{pfx}{v:,.2f}", fmt_date(d), source


# ── Live-feed fallbacks ─────────────────────────────────────────────────
# The tiles carrying `symbol:` and the topbar ticker hydrate in the browser
# from FMP (see assets/js/rm-data.js). When that feed is unavailable (its free
# tier has answered 429 to every call since 21 Dec 2026) the page shows the
# last close written here instead — so it has to be current on its own.
# Source order: Yahoo Finance's public chart feed (no key), then FMP if
# FMP_API_KEY is set. Each mark also carries `close` and `chg` (day change %,
# last close vs the close before it) as plain numbers for the ticker.
#   key:      (FMP symbol, Yahoo symbol, prefix, decimals, lo, hi)
FEED_TILES = {
    "sp500":   ("^GSPC",     "^GSPC",     "",  2, 1_000, 20_000),
    "stoxx50": ("^STOXX50E", "^STOXX50E", "",  2, 1_000, 20_000),
    "n225":    ("^N225",     "^N225",     "",  2, 5_000, 200_000),
    "eurusd":  ("EURUSD",    "EURUSD=X",  "",  4, 0.5, 2),
    "usdjpy":  ("USDJPY",    "JPY=X",     "",  2, 50, 400),
    "gbpusd":  ("GBPUSD",    "GBPUSD=X",  "",  4, 0.5, 3),
    "brent":   ("BZUSD",     "BZ=F",      "$", 2, 10, 300),
    "gold":    ("GCUSD",     "GC=F",      "$", 2, 500, 20_000),
    "silver":  ("SIUSD",     "SI=F",      "$", 2, 5, 500),
    "vix":     ("^VIX",      "^VIX",      "",  2, 5, 150),
}


def _yahoo_last_close(ysym):
    """(close, prev_close, date) from the last two daily closes on Yahoo."""
    req = urllib.request.Request(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ysym)}"
        "?range=10d&interval=1d", headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        res = json.loads(r.read().decode("utf-8"))["chart"]["result"][0]
    rows = [(t, c) for t, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"])
            if c is not None]
    if len(rows) < 2:
        raise ValueError("fewer than two daily closes")
    (t, c), (_, p) = rows[-1], rows[-2]
    return float(c), float(p), datetime.datetime.fromtimestamp(t, datetime.timezone.utc).date()


def _fmp_last_close(sym, api_key):
    d = json.loads(get("https://financialmodelingprep.com/stable/quote"
                       f"?symbol={urllib.parse.quote(sym)}&apikey={api_key}"))
    if not d or d[0].get("price") is None:
        raise ValueError("empty quote")
    q = d[0]
    ts = q.get("timestamp")
    when = (datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).date()
            if ts else datetime.date.today())
    prev = q.get("previousClose") or q["price"]
    return float(q["price"]), float(prev), when


def feed_marks():
    """Yield (key, (price, asof, source, extra)) for each live tile's fallback."""
    api_key = os.environ.get("FMP_API_KEY")
    for key, (fsym, ysym, pfx, dec, lo, hi) in FEED_TILES.items():
        tries = [("Yahoo Finance", lambda: _yahoo_last_close(ysym))]
        if api_key:
            tries.append(("market feed", lambda: _fmp_last_close(fsym, api_key)))
        errs = []
        for source, fn in tries:
            try:
                c, p, when = fn()
                band(key, c, lo, hi)
                chg = round((c / p - 1) * 100, 2) if p else 0.0
                yield key, (f"{pfx}{c:,.{dec}f}", fmt_date(when), source,
                            {"close": round(c, dec), "chg": chg})
                break
            except Exception as e:
                errs.append(f"{source}: {e}")
        else:
            print(f"  KEEP {key:10s} (feed fallback refresh failed: {'; '.join(errs)})")


# ── Stale-tile report ───────────────────────────────────────────────────
# JKM is the one tile with no free feed at all (Platts is proprietary). It is
# curated by hand, so the only thing automation can do is say out loud when it
# has drifted past its shelf life and needs a named published source.
# JKM comes from a weekly report (Friday data, out Saturday), and the owner
# wants site prices no older than 10 days. Flag it after 7 so the run that
# follows each new weekly report goes and looks, before the 10-day limit.
STALE_AFTER_DAYS = 7
# Automated daily marks: a long weekend plus a local holiday run (e.g. Japan's
# September "Silver Week") can legitimately leave a gap of ~6 days.
MARK_STALE_DAYS = 7
_BENCH_RE = re.compile(r'^\s*-\s*\{(?P<body>.*)\}\s*$')


def stale_tiles():
    """Report hand-curated benchmark tiles whose `asof` has gone stale."""
    today, out = datetime.date.today(), []
    for md in sorted((ROOT / "markets").rglob("*.md")):
        for line in md.read_text(encoding="utf-8").splitlines():
            m = _BENCH_RE.match(line)
            if not m:
                continue
            body = m.group("body")
            if "asof:" not in body or "key:" in body or "symbol:" in body:
                continue          # automated or live — not our problem
            name = re.search(r'name:\s*"([^"]*)"', body)
            asof = re.search(r'asof:\s*"([^"]*)"', body)
            if not (name and asof):
                continue
            try:
                d = datetime.datetime.strptime(asof.group(1), "%d %b %Y").date()
                age = (today - d).days
            except ValueError:
                age = None        # e.g. "Auction 72, Jun 2026" — not a date
            if age is None or age > STALE_AFTER_DAYS:
                out.append((md.relative_to(ROOT).as_posix(), name.group(1),
                            asof.group(1), age))
    return out


TASKS = {
    "henry_hub": henry_hub,
    "sofr": sofr,
    "estr": estr,
    "de_da": german_power,
    "lme_cu": lambda: lme("LME_Cu_cash", "lme_cu", 1000, 40000),
    "lme_al": lambda: lme("LME_Al_cash", "lme_al", 500, 15000),
    "wti": wti,
    "brent_spot": brent_spot,
    "brent_wti": brent_wti,
    "fed_target": fed_target,
    "rggi": rggi,
    "eua": eua,
    # CBOT quotes grains in cents per bushel; the tiles show dollars.
    "corn": lambda: yahoo_future("ZC=F", "corn", "$", 0.01, 1.5, 20, "CBOT via Yahoo"),
    "soybeans": lambda: yahoo_future("ZS=F", "soybeans", "$", 0.01, 4, 40, "CBOT via Yahoo"),
    "wheat": lambda: yahoo_future("ZW=F", "wheat", "$", 0.01, 2, 30, "CBOT via Yahoo"),
    "ttf": lambda: yahoo_future("TTF=F", "ttf", "€", 1, 3, 500, "ICE Endex via Yahoo"),
}


def load_existing():
    """Parse the previous marks.yml well enough to preserve failed entries."""
    if not OUT.exists():
        return {}
    out, cur = {}, None
    for line in OUT.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^(\w+):\s*$", line)
        if m:
            cur = m.group(1); out[cur] = {}
        elif cur:
            kv = re.match(r'^\s+(\w+):\s*"?(.*?)"?\s*$', line)
            if kv:
                out[cur][kv.group(1)] = kv.group(2)
    return out


def main():
    marks = load_existing()
    failures = []

    for key, fn in TASKS.items():
        try:
            res = fn()
            extra = res[3] if len(res) > 3 else {}
            marks[key] = {"price": res[0], "asof": res[1], "source": res[2], **extra}
            print(f"  ok   {key:10s} {res[0]:>12s}  as of {res[1]} ({res[2]})")
        except Exception as e:
            failures.append(f"{key}: {e}")
            kept = marks.get(key, {}).get("price", "—")
            print(f"  KEEP {key:10s} {kept:>12s}  (refresh failed: {e})")

    try:
        for key, val in treasury().items():
            marks[key] = {"price": val[0], "asof": val[1], "source": val[2]}
            print(f"  ok   {key:10s} {val[0]:>12s}  as of {val[1]} ({val[2]})")
    except Exception as e:
        failures.append(f"treasury: {e}")
        print(f"  KEEP treasury curve (refresh failed: {e})")

    for key, val in feed_marks():
        marks[key] = {"price": val[0], "asof": val[1], "source": val[2], **val[3]}
        print(f"  ok   {key:10s} {val[0]:>12s}  as of {val[1]} ({val[2]})")

    if not marks:
        print("FATAL: no marks at all", file=sys.stderr)
        return 1

    # Deliberately no run timestamp: it would change on every run and commit a
    # no-op daily. Each mark's own `asof` records data freshness, and the git
    # commit date records when the refresh ran.
    lines = ["# Generated by scripts/refresh_marks.py — do not edit by hand.",
             "# Each mark carries the date and publisher it came from.", ""]
    for key in sorted(marks):
        lines.append(f"{key}:")
        for k, v in marks[key].items():
            lines.append(f'  {k}: "{v}"' if isinstance(v, str) else f"  {k}: {v}")
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nwrote {OUT.relative_to(ROOT)} ({len(marks)} marks, {len(failures)} failed)")

    # A fetch can "succeed" and still return an old observation — a parser
    # that skips the newest row, or a source that stopped publishing. Say so
    # loudly (and as a GitHub annotation) instead of printing "ok" forever.
    today, old = datetime.date.today(), []
    for key in sorted(marks):
        try:
            d = datetime.datetime.strptime(marks[key].get("asof", ""), "%d %b %Y").date()
        except ValueError:
            continue          # e.g. "Auction 73, Sep 2026" — not a daily mark
        if (today - d).days > MARK_STALE_DAYS:
            old.append(f"{key} as of {marks[key]['asof']} ({(today - d).days}d)")
    if old:
        print(f"\nAutomated marks older than {MARK_STALE_DAYS}d — check the source/parser:")
        for s in old:
            print(f"  STALE {s}")
            if os.environ.get("GITHUB_ACTIONS"):
                print(f"::warning title=Stale benchmark mark::{s}")

    stale = stale_tiles()
    if stale:
        print(f"\nHand-curated tiles needing attention "
              f"(no free feed, older than {STALE_AFTER_DAYS}d):")
        for path, name, asof, age in stale:
            age_s = f"{age}d" if age is not None else "not a date"
            print(f"  {name:16s} as of {asof:22s} ({age_s})  {path}")
        print("  Refresh each from a named published report and cite it, or leave\n"
              "  the value and its date rather than guessing "
              "(docs/risk-wire-runbook.md \u00a73).")
    else:
        print("\nAll hand-curated tiles are within their shelf life.")

    return 0  # partial failure is not a build failure — old values persist


if __name__ == "__main__":
    sys.exit(main())
