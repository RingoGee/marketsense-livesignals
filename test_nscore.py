"""python test_nscore.py — checks for story merging and the price check."""
from datetime import datetime, timedelta, timezone

import nscore as ns

NOW = datetime(2026, 12, 28, 16, tzinfo=timezone.utc)


def row(day, typ="buyback", d=1, mag=25, t="AAA.NS", sev=False, src="bse_announcements_rss"):
    ts = (NOW - timedelta(days=day)).isoformat()
    return dict(id=f"{t}{typ}{day}{d}", t=t, m="IN", nm=t, ts=ts, src=src, story=f"{t}|{typ}|{day}", type=typ,
                dir=d, mag=mag, cred=1.0, w=1.0, sev=sev, title="x", link="")


def n(rows, prices=None):
    return ns.compute(rows, NOW, prices)["tickers"].get("AAA.NS", {"n": {"positional": 0.0}})["n"]["positional"]


def prices(path, others=100.0):
    """path: AAA.NS closes for consecutive days ending today; the market stays flat."""
    out = {}
    for i, px in enumerate(path):
        d = (NOW - timedelta(days=len(path) - 1 - i)).strftime("%Y-%m-%d")
        out[d] = {"AAA.NS": px, **{f"X{k}.NS": others for k in range(9)}}
    return ns.Prices(out)


def test_daily_buyback_reports_count_once():
    assert n([row(d) for d in range(0, 20)]) == n([row(19)])


def test_new_buyback_after_a_gap_counts_again():
    assert n([row(40), row(1)]) > n([row(40)])


def test_separate_orders_still_add_up():
    assert n([row(1, "order_win"), row(2, "order_win")]) > n([row(1, "order_win")])


def test_opposite_results_offset():
    assert abs(n([row(2, "results"), row(2, "results", -1)])) < 0.5


def test_price_factor():
    assert ns.price_factor(1, None) == 1 and ns.price_factor(1, 0.05) == 1 and ns.price_factor(1, -0.01) == 1
    assert abs(ns.price_factor(1, -0.05) - 0.5) < 1e-9 and ns.price_factor(1, -0.3) == 0.2
    assert ns.price_factor(-1, 0.05) == 0.5


def test_good_news_with_a_falling_price_counts_less():
    ev = [row(3, "order_win")]
    up, down = prices([100, 100, 100, 100, 103, 106]), prices([100, 100, 100, 100, 96, 93])
    assert n(ev, up) == n(ev) and n(ev, down) < 0.5 * n(ev)


def test_results_reaction_is_measured_after_the_print_not_the_preview():
    ev = [row(6, "results"), row(2, "results")]          # preview rally, then a fall on the print
    p = prices([100, 100, 100, 104, 108, 112, 112, 100])
    assert ns.compute(ev, NOW, p)["tickers"]["AAA.NS"]["top"][0]["react"] < 0


def test_split_is_not_a_crash():
    ev = [row(3, "order_win")]
    assert n(ev, prices([100, 100, 100, 100, 5, 5.1])) == n(ev)


def test_severe_never_reduced():
    ev = [row(3, "fraud_probe", -1, 55, sev=True)]
    assert n(ev, prices([100, 100, 100, 100, 110, 120])) == n(ev)


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
            print("ok ", k)
