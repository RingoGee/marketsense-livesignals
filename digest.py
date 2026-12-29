"""Daily digest: many headlines → a short list of distinct events worth reasoning about.

    python digest.py --events data/events.json --scores data/scores.json [--hours 36] [--at ISO]

The dashboard's morning job reads this list, picks the few events that change the fundamentals of an
industry or company, and explains them. Nothing here is scored or published.

1. Drop what can't change fundamentals: tips, price moves, index wraps, IPO allotment, city gold rates,
   exchange housekeeping.
2. Keep exchange filings only when the rules call them material and the company is liquid.
3. Merge the same story across outlets (word overlap), keeping every link.
4. Rank by outlets, official source and economic words, then cap.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scan import tokens

CAP = 140
FILING_CAP = 20
MERGE = 0.45
OFFICIAL = {"rbi_press_rss", "sebi_rss", "fed_press_rss", "bea_rss", "bse_announcements_rss", "crisil_ratings"}
DROP_TYPES = {"roundup", "listing", "law_firm_ad", "exchange_query", "board_meeting", "routine"}
DROP_SOURCES = {"bse_notices_rss"}         # index changes, ETF names, debt listings
FLUFF = re.compile(
    r"gold rate|silver rate|gold prices? (?:up|down) in|share price (?:today|target|live)|price target|target price|"
    r"stocks? to (?:buy|watch|sell)|multibagger|penny stock|\bGMP\b|allotment|52-week|record date|ex-dividend|"
    r"^who is\b|net worth|horoscope|holiday|flights? (?:cancel|operation)|fog\b|celebrit|lottery|"
    r"should you (?:buy|sell)|do you own|prediction:|better buy|top \d+|\bquiz\b|webinar|\brecipe|"
    r"sensex|nifty|dow jones|s&p 500|futures (?:rise|fall|slip)|wall street|d-street|dalal street|"
    r"trading window|daily (?:buy-?back|report)|report on daily|monetary penalty on|co-operative bank|ESG report|"
    r"share price,|\bstock (?:looks|may look)|trading ideas|statistical tables|securities exchange act|"
    r"technical (?:view|analysis)|chart check|market (?:wrap|live)|pre-market|premarket", re.I)
ECON = re.compile(
    r"tariff|dut(?:y|ies)\b|export|import|\bban\b|quota|subsid|scheme|\bPLI\b|polic|\bbill\b|regulat|norms|rules|"
    r"budget|\btax|\bGST\b|inflation|\bGDP\b|\bIIP\b|interest rate|repo|rupee|dollar|yield|crude|\boil\b|\bgas\b|"
    r"\bLNG\b|\bLPG\b|coal|power demand|electricity|solar|wind|copper|alumini?um|steel|\bzinc|lithium|rare earth|"
    r"chip|semiconductor|memory|fertili[sz]er|monsoon|rabi|kharif|sowing|reservoir|el ni|sugar|wheat|rice|rubber|"
    r"freight|shipping|strait|hormuz|red sea|sanction|war\b|strike|ceasefire|trade (?:deal|pact)|\bFTA\b|"
    r"capacity|shortage|supply|demand|cost|margin|price hike|raises? prices|capex|order book|cyber|"
    r"industrial output|factory output|industrial growth|manufacturing|mining|rate hike|credit growth|deposits|"
    r"stake|acqui|merger|insolvency|default|defen[cs]e|railway|\bFDA\b|\bUSFDA\b|patent|drug", re.I)


def _dt(s):
    return datetime.fromisoformat(s)


def keep(ev, scores):
    c = ev.get("cls") or {}
    if ev.get("noise") or ev["source"] in DROP_SOURCES or c.get("rule") in ("policy_noise", "non_english"):
        return False
    if ev["kind"] in ("filing", "rating"):
        ts = [scores[t["ticker"]] for t in ev["tickers"] if t["ticker"] in scores]
        return bool(ts) and not FLUFF.search(ev.get("summary") or "") and (c.get("severe") or (c.get("mag") or 0) >= 20)
    if ev["kind"] == "release" and not (ev["tickers"] and (c.get("mag") or 0) >= 20):
        return False
    if c.get("type") in DROP_TYPES or FLUFF.search(ev["title"]):
        return False
    # "LPG losses rise 32%" reads as a price move to the rules; only drop moves of a named stock.
    return not (c.get("type") == "price_move" and (ev["tickers"] or ev["kind"] == "news"))


def headline(ev, scores):
    if ev["kind"] != "filing":
        return ev["title"]
    return f"{ev['title']}: {(ev.get('summary') or '')[:220]}"


def build(events, scores, at, hours=36):
    since = at - timedelta(hours=hours)
    evs = [e for e in events if since < _dt(e["published"]) <= at and keep(e, scores)]
    evs.sort(key=lambda e: e["published"])
    groups = []
    for e in evs:
        title = headline(e, scores)
        tk = tokens(title)
        for g in groups:
            if e["kind"] == "filing" or g["kind"] == "filing" or len(tk) < 4:
                continue
            if any(len(tk & o) / len(tk | o) >= MERGE for o in g["toks"]):
                break
        else:
            g = dict(kind=e["kind"], toks=[], items=[], title=title)
            groups.append(g)
        g["toks"].append(tk)
        g["items"].append(e)
    out = []
    for g in groups:
        its = g["items"]
        srcs, links = sorted({e["source"] for e in its}), []
        for e in its:
            if e["link"] and e["link"] not in [x["url"] for x in links]:
                links.append(dict(src=e["source"], url=e["link"]))
        best = max(its, key=lambda e: len(e.get("summary") or ""))
        rank = (2.0 * (len({s.split("_")[0] for s in srcs}) - 1) + 1.5 * bool(OFFICIAL & set(srcs))
                + min(3, len(set(m.lower() for m in ECON.findall(g["title"])))) + (2 if (best["cls"] or {}).get("severe") else 0))
        out.append(dict(id=its[0]["id"], kind=g["kind"], title=g["title"][:300], text=(best.get("summary") or "")[:300],
                        at=its[-1]["published"][:16], links=links[:5], rank=round(rank, 1),
                        type=its[0]["cls"]["type"], tickers=sorted({t["ticker"] for e in its for t in e["tickers"]})[:6]))
    # Same rank: economy and industry desks before market-page stories, then the newest.
    out.sort(key=lambda x: x["at"], reverse=True)
    out.sort(key=lambda x: (-x["rank"], x["kind"] != "context"))
    fil = [x for x in out if x["kind"] in ("filing", "rating")][:FILING_CAP]
    rest = [x for x in out if x["kind"] not in ("filing", "rating")][:CAP - len(fil)]
    return dict(at=at.isoformat(timespec="minutes"), hours=hours, read=len(events), kept=len(evs), events=rest + fil)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--events", required=True)
    ap.add_argument("--scores", required=True)
    ap.add_argument("--hours", type=int, default=36)
    ap.add_argument("--at")
    ap.add_argument("--out")
    a = ap.parse_args()
    p = Path(a.events)
    ev = [json.loads(x) for x in p.open()] if p.suffix == ".jsonl" else json.loads(p.read_text())
    at = _dt(a.at) if a.at else datetime.now(timezone.utc)
    d = build(ev, json.loads(Path(a.scores).read_text())["tickers"], at, a.hours)
    s = json.dumps(d, ensure_ascii=False, indent=0)
    Path(a.out).write_text(s) if a.out else print(s)


if __name__ == "__main__":
    main()
