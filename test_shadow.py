"""python test_shadow.py: the silent test scores."""
import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import combine
import nscore
import shadow as sh

NOW = datetime(2027, 1, 28, 6, tzinfo=timezone.utc)


def ev(summary, kind="filing", rule="res_plain", title="Acme Ltd (500001)", days=5, t="A.NS"):
    return dict(kind=kind, market="IN", title=title, summary=summary, published=(NOW - timedelta(days=days)).isoformat(),
                cls=dict(type="results", rule=rule), tickers=[dict(ticker=t, market="IN")])


def test_only_real_prints_count():
    assert sh.is_print(ev("Unaudited financial results for the quarter ended December 31, 2026"))
    for s in ("Transcript of earning call on the financial results", "Trading window closed until 48 hours after the financial results",
              "Board meeting to be held to consider financial results", "Financial Results for the Quarter ended March 31, 2025",
              "Financial results for the half year ended 30-09-2026", "Re-submission of financial results"):
        assert not sh.is_print(ev(s)), s
    assert not sh.is_print(ev("", "news", "res_plain", "Acme sets Q4 earnings call"))
    assert sh.is_print(ev("", "news", "res_beat", "Acme Q3 profit rises 20%"))
    for s in ("Why Acme could beat earnings estimates again", "Should investors buy Acme as earnings estimates improve?", "Acme stock slips despite earnings beat"):
        assert not sh.is_print(ev("", "news", "res_beat", s)), s
    assert not sh.is_print(ev("", "news", "res_beat", "Acme to report results; profit up 20% expected"))


def test_first_print_of_a_quarter_is_kept():
    a, b = ev("Financial results", days=5), ev("Financial results", days=2)
    assert sh.update_results({}, [b, a])["A.NS"][1] == a["published"]
    assert sh.update_results({"A.NS": ["IN", (NOW - timedelta(days=90)).isoformat()]}, [b])["A.NS"][1] == b["published"]


def test_drift_fades_and_follows_the_reaction():
    assert sh.drift_pts(0.08, 1) > sh.drift_pts(0.08, 40) > 0 > sh.drift_pts(-0.08, 1)
    assert sh.drift_pts(0.08, 60) == 0 == sh.drift_pts(None, 1) and sh.drift_pts(5, 0) <= 20


def world(fall=False):
    ts = [f"{c}{i}.NS" for c in "TE" for i in range(12)]
    sc = {t: dict(name=t, market="IN", sector="Tech" if t[0] == "T" else "Energy", F=60.0, M=50.0, price=100, tv=1,
                  M_parts=dict(d200=-0.1 if fall else 0.1)) for t in ts}
    snaps, px = {}, {t: 100.0 for t in ts}
    for i in range(40):
        d = (NOW - timedelta(days=39 - i)).strftime("%Y-%m-%d")
        for t in ts:
            px[t] *= (1.03 if i % 2 else 0.965) if fall else (1.004 if t[0] == "T" else 1.0005)
        snaps[d] = dict(px)
    return sc, nscore.Prices(snaps)


def test_ideas_move_only_what_they_should():
    sc, pr = world()
    comb = combine.combine(sc, {}, {})
    rows, bad = sh.compute(sc, comb, {"T1.NS": dict(severe=dict(type="fraud_probe"))}, {"E1.NS": dict(epsg=0.5, fcf=-1), "E2.NS": dict(epsg=0.5, fcf=1)}, {}, pr, NOW)
    base, drift, sector, mood, quality = rows["T0.NS"]
    assert base == drift == mood == quality and sector > rows["E0.NS"][2] and not bad["IN"]
    assert rows["E1.NS"][4] == min(base, 39.9) and rows["T1.NS"][4] <= 39.9 and rows["E2.NS"][4] == base
    sc, pr = world(fall=True)
    comb = combine.combine(sc, {}, {})
    rows, bad = sh.compute(sc, comb, {}, {}, {}, pr, NOW)
    assert bad["IN"] and rows["T0.NS"][3] != rows["T0.NS"][0]


def test_run_writes_once_a_day_and_leaves_live_files_alone():
    sc, pr = world()
    with tempfile.TemporaryDirectory() as d:
        st = Path(d)
        for x in ("state", "data/snapshots", "ref"):
            (st / x).mkdir(parents=True)
        comb = json.dumps(dict(tickers=combine.combine(sc, {}, {})))
        (st / "data/combined.json").write_text(comb)
        (st / "data/scores.json").write_text(json.dumps(dict(meta=dict(ist_date="2027-01-28"), tickers=sc)))
        for day, s in zip(pr.days, pr.snaps):
            (st / f"data/snapshots/{day}.json").write_text(json.dumps({t: [1, 1, p] for t, p in s.items()}))
        out = sh.run(st, dict(tickers={}), [], lambda: [], NOW, lambda m: None)
        assert "would_change" in out and (st / "data/shadow/2027-01-28.json").exists()
        assert sh.run(st, dict(tickers={}), [], lambda: [], NOW, lambda m: None)["note"] == "done today"
        assert (st / "data/combined.json").read_text() == comb


def test_review_needs_both_markets():
    d0 = datetime(2027, 1, 1)
    day = lambda n: (d0 + timedelta(days=n)).strftime("%Y-%m-%d")  # noqa: E731
    up = [f"U{i}.NS" for i in range(110)]
    flat = [f"F{i}.NS" for i in range(300)]
    row = {t: [30, 45, 30, 30, 30] for t in up}
    a = {t: 100.0 for t in up + flat}
    b = {**{t: 110.0 for t in up}, **{t: 100.0 for t in flat}}
    r = sh.review({day(0): row, day(1): row}, {day(1): a, day(2): a, day(31): b, day(32): b})
    assert r["drift"]["IN"]["cases"] == 110 and r["drift"]["IN"]["ok"] and abs(r["drift"]["IN"]["avg"] - 0.1) < 1e-9
    assert not r["drift"]["go_live"] and r["sector"]["IN"]["cases"] == 0


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
            print("ok", k)
