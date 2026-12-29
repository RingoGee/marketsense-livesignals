"""L2 News score (N), per ticker, on −100…+100, for each horizon.

    contribution = dir × mag × credibility × weight × 0.5^(age / half-life)
    N            = 100 × tanh(Σ contributions / SCALE)

- One contribution per (ticker, story). News and releases are grouped by cluster id; filings by
  (ticker, type, IST day), so a filing posted twice counts once. A story seen in several sources
  gets a credibility bonus (+0.1 per extra source, capped at 1.0).
- A headline naming several companies splits its weight between them (max 3).
- One corporate action is one story, however long it runs (28 Dec 2026). A buyback files a daily report
  for weeks, and results get previews, the print and follow-ups. For CAMPAIGN types, items of the same
  type and direction no more than CAMPAIGN_GAP apart count once, aged from the first item.
- Price check (28 Dec 2026): if the stock moved against the news, relative to its market's median
  stock, the story counts for less (see price_factor). Severe events are never reduced.
- Half-lives: swing 2 days, positional 10, long-term 30 (PLAN §5).
The ledger (state/signals.json) keeps 90 days of scored rows so long-term N has history.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
HALF_LIFE = {"swing": 2.0, "positional": 10.0, "long": 30.0}
SCALE = 60.0
KEEP = timedelta(days=90)

# Source credibility (PLAN §4b: filings, rating agencies and press releases are high-credibility).
CRED = {
    "bse_announcements_rss": 1.0, "edgar_8k": 1.0, "edgar_form4": 1.0, "crisil_ratings": 1.0,
    "sebi_rss": 1.0, "bse_notices_rss": 0.9,
    "prnewswire_rss": 0.85, "businesswire_rss": 0.85,
    "et_markets_rss": 0.6, "livemint_markets_rss": 0.6, "business_standard_rss": 0.6, "finnhub_news": 0.6,
    "google_news_in": 0.5, "google_news_us": 0.5,
}
IN_NEWS = {"et_markets_rss", "livemint_markets_rss", "business_standard_rss", "google_news_in"}
CAMPAIGN = {"buyback", "bonus_split", "dividend", "results"}
CAMPAIGN_GAP = timedelta(days=21)
REACT_ITEMS = timedelta(days=10)   # how far past a results preview the actual print may be
REACT_MIN = 0.02                   # smaller moves against the news are noise
REACT_FLOOR = 0.2                  # news the market rejects still counts a little
SPLIT_JUMP = (0.55, 1.8)           # snapshot prices aren't split-adjusted; beyond this, no price check
GEMINI_FACTOR = 0.8   # model-classified items count for less than rule-classified ones


def _dt(s):
    return datetime.fromisoformat(s)


def ledger_rows(ev):
    """Scored rows for one classified event: one per ticker, only if it moves N."""
    c = ev.get("cls") or {}
    if ev["kind"] == "context" or ev.get("noise") or not c.get("dir") or not c.get("mag") or not ev.get("tickers"):
        return []
    eq = [t for t in ev["tickers"] if t.get("security", "equity") == "equity"][:3]
    if not eq:
        return []
    w = 1.0 / len(eq) if ev["kind"] in ("news", "release") else 1.0
    cred = CRED.get(ev["source"], 0.5) * (GEMINI_FACTOR if c.get("by") == "gemini" else 1.0)
    day = _dt(ev["published"]).astimezone(IST).strftime("%Y-%m-%d")
    rows = []
    for t in eq:
        story = ev.get("cluster") or ev["id"]
        if ev["kind"] not in ("news", "release"):
            story = f"{t['ticker']}|{c['type']}|{day}"
        rows.append(dict(id=ev["id"], t=t["ticker"], m=t.get("market") or ev["market"], nm=t.get("name", ""),
                         ts=ev["published"], src=ev["source"], story=story, type=c["type"], dir=c["dir"],
                         mag=c["mag"], cred=round(cred, 2), w=round(w, 3), sev=bool(c.get("severe")),
                         title=ev["title"][:160], link=ev.get("link", "")))
    return rows


def update_ledger(ledger, events, now):
    have = {(r["id"], r["t"]) for r in ledger}
    for ev in events:
        for r in ledger_rows(ev):
            if (r["id"], r["t"]) not in have:
                ledger.append(r)
                have.add((r["id"], r["t"]))
    return [r for r in ledger if now - _dt(r["ts"]) < KEEP]


def relabel_ledger(ledger, fix):
    """Move stored India news rows to the right company. fix(title, tickers) → new tickers or None.
    Returns (ledger, items changed); a second pass changes nothing."""
    items = {}
    for r in ledger:
        if r["m"] == "IN" and r["src"] in IN_NEWS:
            items.setdefault(r["id"], []).append(r)
    new = {i: t for i, rows in items.items() if (t := fix(rows[0]["title"], [r["t"] for r in rows])) is not None}
    out, done = [], set()
    for r in ledger:
        if r["id"] not in new or r["src"] not in IN_NEWS:
            out.append(r)
        elif r["id"] not in done:
            done.add(r["id"])
            ts = new[r["id"]]
            out += [dict(r, t=t, nm="", w=round(1.0 / len(ts), 3)) for t in ts]
    return out, len(new)


class Prices:
    """Daily closes from data/snapshots (written by nightly.py), for the price check.

    The snapshot dated D is taken early on D (IST), so it holds the close of D−1 in both markets:
    10:00 UTC for India, 21:00 UTC for the US."""

    CLOSE_UTC = {"IN": 10, "US": 21}

    def __init__(self, snaps):
        self.days = sorted(snaps)
        self.snaps = [snaps[d] for d in self.days]
        self._mkt = {}

    @classmethod
    def load(cls, folder, days=100):
        snaps = {}
        for p in sorted(Path(folder).glob("*.json"))[-days:]:
            try:
                snaps[p.stem] = {t: v[2] for t, v in json.loads(p.read_text()).items() if v[2]}
            except (json.JSONDecodeError, IndexError, TypeError, AttributeError):
                continue
        return cls(snaps)

    def _at(self, i, market):
        d = datetime.fromisoformat(self.days[i]).replace(tzinfo=timezone.utc)
        return d - timedelta(days=1) + timedelta(hours=self.CLOSE_UTC[market])

    def _median(self, i, j, market):
        if (i, j, market) not in self._mkt:
            a, b = self.snaps[i], self.snaps[j]
            rs = sorted(b[t] / a[t] - 1 for t in a if t in b and t.endswith((".NS", ".BO")) == (market == "IN"))
            self._mkt[(i, j, market)] = rs[len(rs) // 2] if rs else 0.0
        return self._mkt[(i, j, market)]

    def reaction(self, t, market, ts, until):
        """Return over the two sessions after ts, minus the market's median stock. None if unknown."""
        if market not in self.CLOSE_UTC:
            return None
        base = next((i for i in range(len(self.days) - 1, -1, -1) if self._at(i, market) <= ts), None)
        if base is None or t not in self.snaps[base]:
            return None
        prev, end, sessions = self.snaps[base][t], None, 0
        for j in range(base + 1, len(self.days)):
            if self._at(j, market) > until or sessions == 2:
                break
            px = self.snaps[j].get(t)
            if px is None or px == prev:      # weekend or holiday repeats the last close
                continue
            if not SPLIT_JUMP[0] < px / prev < SPLIT_JUMP[1]:
                return None
            prev, end, sessions = px, j, sessions + 1
        if end is None:
            return None
        return self.snaps[end][t] / self.snaps[base][t] - 1 - self._median(base, end, market)


def price_factor(direction, react):
    """1.0 unless the stock moved against the news by ≥ 2%; 0.5 at 5% against, 0.2 from 8%."""
    if react is None or direction * react > -REACT_MIN:
        return 1.0
    return max(REACT_FLOOR, 1.0 - abs(react) / 0.10)


def group_stories(ledger):
    """Ledger rows → list of stories, merging long-running corporate actions into one."""
    stories, runs = {}, {}
    for r in ledger:
        if r["type"] in CAMPAIGN:
            runs.setdefault((r["t"], r["type"], r["dir"]), []).append(r)
        else:
            stories.setdefault((r["t"], r["story"]), []).append(r)
    out = [(k[0], rows) for k, rows in stories.items()]
    for k, rows in runs.items():
        rows.sort(key=lambda r: _dt(r["ts"]))
        cur = [rows[0]]
        for r in rows[1:]:
            if _dt(r["ts"]) - _dt(cur[-1]["ts"]) > CAMPAIGN_GAP:
                out.append((k[0], cur))
                cur = []
            cur.append(r)
        out.append((k[0], cur))
    return out


def compute(ledger, now, prices=None):
    out = {}
    for tick, rows in group_stories(ledger):
        best = max(rows, key=lambda r: r["mag"] * r["cred"] * r["w"])
        first = min(_dt(r["ts"]) for r in rows)
        nsrc = len({r["src"] for r in rows})
        cred = min(1.0, best["cred"] + 0.1 * (nsrc - 1))
        react = None
        if prices and not best["sev"]:
            # Results: previews come first, so measure from the last item. Anything else: from the first.
            near = [t for t in (_dt(r["ts"]) for r in rows) if t - first <= REACT_ITEMS]
            react = prices.reaction(tick, best["m"], max(near) if best["type"] == "results" else first, now)
        fac = price_factor(best["dir"], react)
        base = best["dir"] * best["mag"] * cred * best["w"] * fac
        age = max(0.0, (now - first).total_seconds() / 86400)
        o = out.setdefault(tick, dict(market=best["m"], name="", sums={h: 0.0 for h in HALF_LIFE},
                                      events_30d=0, last=None, severe=None, top=[]))
        o["name"] = o["name"] or best["nm"]
        contrib = {}
        for h, hl in HALF_LIFE.items():
            contrib[h] = base * 0.5 ** (age / hl)
            o["sums"][h] += contrib[h]
        if age <= 30:
            o["events_30d"] += 1
        o["last"] = max(o["last"] or best["ts"], best["ts"])
        if best["sev"] and best["dir"] < 0 and age <= 7:
            o["severe"] = dict(type=best["type"], ts=best["ts"], title=best["title"], link=best["link"])
        o["top"].append(dict(id=best["id"], type=best["type"], dir=best["dir"], ts=best["ts"], src=best["src"],
                             sources=nsrc, title=best["title"], link=best["link"],
                             pts=round(contrib["positional"], 1), first=first.isoformat(), items=len(rows),
                             react=None if react is None else round(react, 4), fac=round(fac, 2)))
    result = {}
    for tick, o in out.items():
        n = {h: round(100 * math.tanh(v / SCALE), 1) for h, v in o["sums"].items()}
        if all(abs(v) < 0.5 for v in n.values()):
            continue
        o["top"].sort(key=lambda x: abs(x["pts"]), reverse=True)
        result[tick] = dict(market=o["market"], name=o["name"], n=n, events_30d=o["events_30d"],
                            last=o["last"], severe=o["severe"], top=o["top"][:3])
    return dict(run_utc=now.isoformat(timespec="seconds"),
                params=dict(half_life_days=HALF_LIFE, scale=SCALE, cred=CRED, gemini_factor=GEMINI_FACTOR,
                            campaign=sorted(CAMPAIGN), campaign_gap_days=CAMPAIGN_GAP.days,
                            price_check=dict(min=REACT_MIN, floor=REACT_FLOOR)),
                tickers=dict(sorted(result.items(), key=lambda kv: -abs(kv[1]["n"]["positional"]))))
