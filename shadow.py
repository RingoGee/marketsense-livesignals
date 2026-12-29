"""Silent test scores: four ideas scored beside the live one. Nothing here changes a label or an alert.

Once a day (the first scan after the nightly scores), data/shadow/<IST day>.json gets every stock's live
positional score and what each idea would have made it. The rules below were fixed on 29 Dec 2026, before
any result was seen; changing one restarts its test.

  drift    After results, stocks tend to keep moving the way they first reacted. Adds up to ±20 points from
           the stock's own two-day move against the market, fading to nothing over 60 days.
  sector   Adds up to ±10 points for the last four weeks of the stock's sector against its market.
  mood     When the market is falling and volatile, momentum counts half.
  quality  Caps the score below Accumulate when profit grows but free cash flow is negative, or a severe
           red flag is open.

    python shadow.py --review --store store      how each idea has done so far

A case is a stock whose label an idea would change, counted once per 30 days. It is right if the stock then
beat (idea higher) or lagged (idea lower) its market's median stock over 30 days. An idea may go live only if,
in India and in the US separately, it has 100+ cases, is right more than half the time and gains on average.
Analysis, not advice.
"""
from __future__ import annotations

import argparse
import json
import math
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from combine import WEIGHTS, label
from nscore import SPLIT_JUMP

IST = timezone(timedelta(hours=5, minutes=30))
H = "positional"
IDEAS = ("drift", "sector", "mood", "quality")
KEEP_DAYS = 200
DRIFT_DAYS, DRIFT_PTS, DRIFT_FULL = 60, 20.0, 0.10
SECTOR_PTS, SECTOR_FULL, SECTOR_DAYS, SECTOR_MIN = 10.0, 0.10, 28, 10
MOOD_VOL = 0.20                 # yearly volatility of the market's median stock
SAME_RESULTS = timedelta(days=45)
CASE_DAYS, CASES = 30, 100

# ── which filings and headlines are an actual results print ─────────────────
NOT_PRINT = re.compile(
    r"transcript|trading window|window for trading|48 hours|newspaper|publication|intimation|will be held|to be held|schedul|to consider|"
    r"revised|corrigend|clarification|recording|presentation|earnings? call|conference call|"
    r"\bsets\b|to (?:report|announce|release|host)|ahead of|preview|expect(?:ed|s) to|forecast|estimate[sd]? (?:for|of)|what to|"
    r"re-? ?submission|non-submission|d[ei]screpancy|email dated|window closure|postponed|observation raised|ovservation|"
    # Opinion pieces about older results would date the print wrongly.
    r"\?|\bcould\b|unlikely|likely to|may (?:be|trade|look)|looks\b|(?:over|under)valued|estimates improve|hold up|price prediction|how investors|\bmeans? for\b|\bwill\b|\bmight\b|\bodds\b|\breviews\b|"
    r"\b(?:why|should|does|after|following|despite)\b.*\b(?:beat|miss|earnings)", re.I)
PRINT = re.compile(r"financial results?|quarterly results?", re.I)
QEND = re.compile(r"(march|june|september|december)\W{1,3}(?:\d{1,2}\W{1,3})?(20\d\d)", re.I)
QEND_NUM = re.compile(r"\b3[01][-./](0[369]|12)[-./](20\d\d)")
MONTH = {"march": 3, "june": 6, "september": 9, "december": 12}
LATEST = 65                     # days; Indian companies have 45, or 60 for the year


def is_print(ev):
    c = ev.get("cls") or {}
    if c.get("type") != "results" or ev.get("noise") or not ev.get("tickers"):
        return False
    text = f"{ev['title']} {ev.get('summary') or ''}"
    if NOT_PRINT.search(text):
        return False
    if ev["kind"] != "filing":
        return c.get("rule") in ("res_beat", "res_miss") and len(ev["tickers"]) == 1
    if not PRINT.search(text):
        return False
    at = datetime.fromisoformat(ev["published"]).date()
    ends = [at.replace(year=int(y), month=MONTH[m.lower()], day=30) for m, y in QEND.findall(text)]
    ends += [at.replace(year=int(y), month=int(m), day=30) for m, y in QEND_NUM.findall(text)]
    return not ends or -10 <= (at - max(ends)).days <= LATEST   # an old quarter filed late isn't news


def update_results(book, events):
    """{ticker: [market, time of the print]}. The first print of a quarter counts; later copies don't."""
    for ev in sorted((e for e in events if is_print(e)), key=lambda e: e["published"]):
        for t in ev["tickers"][:1]:
            old = book.get(t["ticker"])
            if old is None or datetime.fromisoformat(ev["published"]) - datetime.fromisoformat(old[1]) > SAME_RESULTS:
                book[t["ticker"]] = [t.get("market") or ev["market"], ev["published"]]
    return book


# ── the ideas ───────────────────────────────────────────────────────────────
def clamp(x):
    return max(-100.0, min(100.0, x))


def drift_pts(react, age):
    if react is None or not 0 <= age < DRIFT_DAYS:
        return 0.0
    return DRIFT_PTS * math.tanh(react / DRIFT_FULL) * (1 - age / DRIFT_DAYS)


def median(v):
    v = sorted(v)
    return v[len(v) // 2] if v else None


def move(a, b, t):
    p, q = a.get(t), b.get(t)
    return q / p - 1 if p and q and SPLIT_JUMP[0] < q / p < SPLIT_JUMP[1] else None


def sector_strength(scores, prices):
    """{(market, sector): four-week median return minus the market's}."""
    if not prices.days:
        return {}
    start = (datetime.fromisoformat(prices.days[-1]) - timedelta(days=SECTOR_DAYS)).strftime("%Y-%m-%d")
    past = [i for i, d in enumerate(prices.days) if d <= start]
    if not past:
        return {}
    a, b, groups, mkt = prices.snaps[past[-1]], prices.snaps[-1], {}, {}
    for t, s in scores.items():
        r = move(a, b, t)
        if r is not None:
            mkt.setdefault(s["market"], []).append(r)
            if s.get("sector"):
                groups.setdefault((s["market"], s["sector"]), []).append(r)
    return {k: median(v) - median(mkt[k[0]]) for k, v in groups.items() if len(v) >= SECTOR_MIN}


def stressed(scores, prices, market):
    """Falling (the median stock is under its 200-day average) and volatile."""
    d200 = median([s["M_parts"]["d200"] for s in scores.values() if s["market"] == market and (s.get("M_parts") or {}).get("d200") is not None])
    ts, rets = [t for t, s in scores.items() if s["market"] == market], []
    for a, b in list(zip(prices.snaps, prices.snaps[1:]))[-30:]:
        r = median([x for t in ts if (x := move(a, b, t)) is not None])
        if r:                                       # weekends repeat the last close: median exactly 0
            rets.append(r)
    if d200 is None or len(rets) < 10:
        return False
    m = sum(rets) / len(rets)
    vol = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1)) * math.sqrt(252)
    return d200 < 0 and vol > MOOD_VOL


def compute(scores, combined, ns, funds, results, prices, now):
    """{ticker: [live, drift, sector, mood, quality]}, all positional scores."""
    sect, bad = sector_strength(scores, prices), {m: stressed(scores, prices, m) for m in ("IN", "US")}
    w, out = WEIGHTS[H], {}
    for t, r in combined.items():
        base = r["score"][H]
        if base is None:
            continue
        s, f = scores[t], funds.get(t) or {}
        d = 0.0
        if t in results:
            at = datetime.fromisoformat(results[t][1])
            d = drift_pts(prices.reaction(t, s["market"], at, now), (now - at).total_seconds() / 86400)
        k = SECTOR_PTS * math.tanh(sect.get((s["market"], s.get("sector")), 0.0) / SECTOR_FULL)
        mood = base
        if bad[s["market"]] and r["M"] is not None:
            parts = [(w["F"], r["F"]), (w["N"], r["N"][H]), (w["M"] / 2, r["M"])]
            parts = [(a, v) for a, v in parts if v is not None]
            mood = sum(a * v for a, v in parts) / sum(a for a, _ in parts)
        thin = s.get("sector") != "Financial Services" and (f.get("epsg") or 0) > 0 and f.get("fcf") is not None and f["fcf"] < 0
        flag = bool((ns.get(t) or {}).get("severe"))
        out[t] = [base] + [round(x, 1) for x in (clamp(base + d), clamp(base + k), clamp(mood), min(base, 39.9) if thin or flag else base)]
    return out, bad


def run(store: Path, ns_doc, fresh, archive, now, log):
    """Called by scan.py after the live scores are written. Writes only its own two files."""
    def load(p, default):
        return json.loads((store / p).read_text()) if (store / p).exists() else default
    p = store / "state/results.json"
    book = load("state/results.json", None)
    book = update_results(book if book is not None else {}, fresh if book is not None else [*archive(), *fresh])
    book = {t: v for t, v in book.items() if now - datetime.fromisoformat(v[1]) < timedelta(days=DRIFT_DAYS + 30)}
    p.write_text(json.dumps(book, separators=(",", ":")))
    day = now.astimezone(IST).strftime("%Y-%m-%d")
    out = store / f"data/shadow/{day}.json"
    doc = load("data/scores.json", {})
    if out.exists() or (doc.get("meta") or {}).get("ist_date") != day:
        return dict(results=len(book), note="done today" if out.exists() else "waiting for the nightly scores")
    import nscore
    comb = load("data/combined.json", {})["tickers"]
    rows, bad = compute(doc["tickers"], comb, ns_doc["tickers"], load("ref/fundamentals.json", {}), book,
                        nscore.Prices.load(store / "data/snapshots"), now)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(dict(at=now.isoformat(timespec="seconds"), ideas=IDEAS, stressed=bad, t=rows), separators=(",", ":")))
    old = (now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    for q in out.parent.glob("*.json"):
        if q.stem < old:
            q.unlink()
    diff = {k: sum(label(v[0]) != label(v[i + 1]) for v in rows.values()) for i, k in enumerate(IDEAS)}
    log(f"shadow: {len(rows)} stocks, {len(book)} results prints; labels each idea would change {diff}")
    return dict(results=len(book), would_change=diff, stressed=bad)


# ── the review ──────────────────────────────────────────────────────────────
def review(shadow, snaps):
    """shadow {day: {ticker: row}}, snaps {day: {ticker: close}} → {idea: {market: result}}.

    Snapshot D holds the close before D, so a score made on D is entered at the first close after it: D+1."""
    def plus(d, n):
        return (datetime.fromisoformat(d) + timedelta(days=n)).strftime("%Y-%m-%d")
    cases = {k: {"IN": [], "US": []} for k in IDEAS}
    last, typical = {}, {}
    for d in sorted(shadow):
        a, b = snaps.get(plus(d, 1)), snaps.get(plus(d, 1 + CASE_DAYS))
        if not a or not b:
            continue
        for t, row in shadow[d].items():
            m = "IN" if t.endswith((".NS", ".BO")) else "US"
            for i, k in enumerate(IDEAS):
                if label(row[0]) == label(row[i + 1]) or (k, t) in last and d < plus(last[k, t], CASE_DAYS):
                    continue
                r = move(a, b, t)
                if r is None:
                    continue
                if (d, m) not in typical:
                    typical[d, m] = median([x for u in a if u.endswith((".NS", ".BO")) == (m == "IN") and (x := move(a, b, u)) is not None])
                last[k, t] = d
                cases[k][m].append((r - typical[d, m]) * (1 if row[i + 1] > row[0] else -1))
    out = {}
    for k in IDEAS:
        out[k] = {}
        for m, v in cases[k].items():
            avg, right = (sum(v) / len(v), sum(x > 0 for x in v) / len(v)) if v else (None, None)
            out[k][m] = dict(cases=len(v), avg=avg, right=right, ok=len(v) >= CASES and avg > 0 and right > 0.5)
        out[k]["go_live"] = out[k]["IN"]["ok"] and out[k]["US"]["ok"]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--review", action="store_true", required=True)
    ap.add_argument("--store", required=True)
    st = Path(ap.parse_args().store)
    sh = {p.stem: json.loads(p.read_text())["t"] for p in (st / "data/shadow").glob("*.json")}
    sn = {p.stem: {t: v[2] for t, v in json.loads(p.read_text()).items() if v[2]} for p in (st / "data/snapshots").glob("*.json")}
    print(f"{len(sh)} days of test scores")
    for k, r in review(sh, sn).items():
        print(f"{k:8} {'GO LIVE' if r['go_live'] else 'keep testing'}  " + "  ".join(
            f"{m}: {x['cases']} cases" + (f", right {x['right']:.0%}, average {x['avg']:+.2%}" if x["cases"] else "") for m, x in r.items() if m != "go_live"))


if __name__ == "__main__":
    main()
