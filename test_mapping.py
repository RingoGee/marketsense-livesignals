"""python test_mapping.py — checks for India company-name matching in headlines."""
import mapping as mp
import nscore


def ref():
    r = mp.RefData.__new__(mp.RefData)
    r.in_names, r.in_symbols, r.in_nse_names = {}, set(), {}
    r.in_prefix, r.in_prefix_n = {}, -1
    r.us_names, r.us_symbols, r.us_single_ok = {}, {}, set()
    r._load_in_static()
    r.in_names = {k: t for k, t in r.in_nse_names.items() if mp._distinctive(k)}
    return r


REF = ref()


def tick(h):
    return mp.tickers_in_headline(REF, h, "IN")


def test_short_form_goes_to_the_sister_company():
    assert tick("Vedanta Aluminium shares fall 2% on buyback record date") == ["VAML.NS"]
    assert tick("Vedanta Aluminium's buyback opens") == ["VAML.NS"]
    assert tick("Vedanta Aluminium Metal shares down nearly 20%") == ["VAML.NS"]
    assert tick("Siemens Energy surges 8%") == ["ENRIN.NS"]


def test_parent_keeps_its_own_news():
    assert tick("Vedanta Share Price Falls Nearly 2%") == ["VEDL.NS"]
    assert tick("Vedanta Ltd declares dividend") == ["VEDL.NS"]
    assert tick("Siemens shares gain") == ["SIEMENS.NS"]
    assert tick("Vedanta Q3 profit rises; Tata Power, NTPC gain") == ["NTPC.NS", "VEDL.NS", "TATAPOWER.NS"]


def test_group_is_not_the_parent():
    assert tick("Buyback after demerger: Vedanta Group company set to announce repurchase") == []


def test_stored_rows_move_once():
    def row(i, t, title, w=1.0, src="et_markets_rss"):
        return dict(id=i, t=t, m="IN", nm="", src=src, title=title, w=w)
    led = [row("a", "VEDL.NS", "Vedanta Aluminium announces buyback"),
           row("b", "VEDL.NS", "Vedanta Share Price Falls"),
           row("c", "VAML.NS", "Vedanta Aluminium in focus; VAML gets status", 0.5),
           row("c", "VEDL.NS", "Vedanta Aluminium in focus; VAML gets status", 0.5),
           row("d", "VEDL.NS", "Vedanta Aluminium buyback", src="bse_announcements_rss")]

    def fix(title, ts):
        return mp.relabel(REF, title, ts)
    out, n = nscore.relabel_ledger(led, fix)
    assert n == 2
    assert [(r["id"], r["t"], r["w"]) for r in out] == [
        ("a", "VAML.NS", 1.0), ("b", "VEDL.NS", 1.0), ("c", "VAML.NS", 1.0), ("d", "VEDL.NS", 1.0)]
    assert nscore.relabel_ledger(out, fix) == (out, 0)


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
            print("ok", k)
