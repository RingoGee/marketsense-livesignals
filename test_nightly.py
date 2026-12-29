"""python test_nightly.py — snapshots must hold the previous close."""
from datetime import datetime, timezone

import nightly as nt


def test_late():
    at = lambda *a: datetime(2026, 12, *a, tzinfo=timezone.utc)  # noqa: E731
    assert not nt.is_late(at(28, 22, 1))    # Tue 03:31 IST
    assert not nt.is_late(at(29, 3, 44))    # Tue 09:14 IST
    assert nt.is_late(at(29, 3, 45))        # Tue 09:15 IST
    assert nt.is_late(at(29, 17, 0))        # Tue 22:30 IST, US session open
    assert not nt.is_late(at(26, 9, 0))     # Saturday


def test_close_is_from_an_earlier_session():
    s = [("2026-12-24", 10.0), ("2026-12-28", 11.0), ("2026-12-29", 12.0)]
    assert nt.last_close_before(s, "2026-12-29") == 11.0
    assert nt.last_close_before(s, "2026-12-28") == 10.0   # holiday and weekend skipped
    assert nt.last_close_before(s, "2026-12-24") is None


def test_snapshot_needs_coverage():
    snap = {f"T{i}": [1, 2, 99.0] for i in range(10)}
    closes = {f"T{i}": [("2026-12-28", 5.0)] for i in range(10)}
    fixed = nt.with_true_closes(snap, "2026-12-29", closes, lambda t: t)
    assert fixed["T3"] == [1, 2, 5.0]
    assert nt.with_true_closes(snap, "2026-12-29", {"T1": closes["T1"]}, lambda t: t) is None


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
            print("ok", k)
