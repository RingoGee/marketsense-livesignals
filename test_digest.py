"""python test_digest.py — what the daily digest keeps, drops and merges."""
from datetime import datetime, timedelta, timezone

import classify as cl
import digest

AT = datetime(2026, 12, 29, 6, tzinfo=timezone.utc)
SC = {"HAL.NS": {}}


def ev(title, src="et_economy_rss", kind="context", tickers=(), summary="", h=1):
    e = dict(id=title[:20] + src, source=src, kind=kind, market="IN", title=title, summary=summary, link=src + title[:9],
             published=(AT - timedelta(hours=h)).isoformat(), tickers=[dict(ticker=t) for t in tickers])
    e["cls"] = cl.classify(e)
    return e


def titles(*evs):
    return [x["title"] for x in digest.build(list(evs), SC, AT)["events"]]


def test_economy_story_without_a_ticker_is_kept():
    assert titles(ev("India boosts duty-free sugar imports after global prices slump"))
    assert titles(ev("Monthly LPG under-recovery rises 32% to ₹339 per cylinder in November"))


def test_economic_data_outranks_colour():
    got = titles(ev("Inside the race track featured in a new film"),
                 ev("Growth of factory output dips sharply to 2.8% in November", h=5))
    assert got[0].startswith("Growth of factory")


def test_fluff_is_dropped():
    assert not titles(ev("Today's Gold Rate in India December 29: Gold prices up in Delhi"),
                      ev("Top 10 stocks to buy in 2027: Motilal Oswal sees 37% upside", "google_news_in", "news"),
                      ev("GMDC shares surge 7.5% on massive volume", "livemint_markets_rss", "news", ["GMDCLTD.NS"]),
                      ev("Listing of Units of ETF", "bse_notices_rss", "policy"))


def test_same_story_merges_and_keeps_links():
    d = digest.build([ev("Policies put electronics sector in top gear in 2026, exports to cross $60 bn by FY27-end"),
                      ev("Policies put electronics sector in top gear in 2026, exports to cross $60 billion by FY27-end",
                         "businessline_economy_rss")], SC, AT)["events"]
    assert len(d) == 1 and len(d[0]["links"]) == 2


def test_filings_need_weight_and_a_liquid_company():
    big = dict(src="bse_announcements_rss", kind="filing", summary="Company has bagged order worth Rs 5000 crore")
    assert titles(ev("Hindustan Aeronautics Ltd (541154)", tickers=["HAL.NS"], **big))
    assert not titles(ev("Tiny Ltd (500001)", tickers=["500001.BO"], **big))


def test_window():
    assert not titles(ev("Govt raises steel import duty", h=40))


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
            print("ok", k)
