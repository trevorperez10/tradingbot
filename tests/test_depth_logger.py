import json
import sqlite3
from pathlib import Path

import depth_logger as D

T = 1_800_000_000.0


def make(tmp_path, free=lambda: 50.0):
    d = D.DepthLogger(str(tmp_path / "d.db"), lambda: [], wall=lambda: T, free_gb=free)
    d.set_matches([dict(cid="c1", token="11", start_ts=T)])
    d.conn(True)
    return d


def book(seq, bids, asks, asset="11"):
    f = lambda xs: [dict(price=str(p), size=str(q)) for p, q in xs]
    return json.dumps([dict(event_type="book", asset_id=asset, seq=seq, timestamp=str(int(T * 1000)), bids=f(bids), asks=f(asks))])


def change(seq, price, size, side, asset="11"):
    return json.dumps(dict(event_type="price_change", timestamp=str(int(T * 1000)), price_changes=[
        dict(asset_id=asset, price=str(price), size=str(size), side=side, seq=seq), dict(asset_id="22", price=str(1 - price), size=str(size), side="SELL", seq=seq)]))


def test_the_book_is_rebuilt_at_any_time_and_the_mirror_token_is_dropped(tmp_path):
    d = make(tmp_path)
    d.on_message(book(1, [(0.55, 100), (0.545, 7)], [(0.57, 40)]), T)
    d.on_message(change(2, 0.55, 0, "BUY"), T + 1)
    d.on_message(change(3, 0.56, 12.5, "SELL"), T + 2)
    d.on_message("PONG", T + 2)
    d.flush()
    at = lambda s: D.book_at(d.con, 1, int((T + s) * 1000))
    assert at(-1) is None
    assert at(0.5) == ([(0.55, 100), (0.545, 7)], [(0.57, 40)])
    assert at(1) == ([(0.545, 7)], [(0.57, 40)])
    assert at(2) == ([(0.545, 7)], [(0.56, 12.5), (0.57, 40)])
    assert d.con.execute("SELECT lag, tok, seq, level, size FROM gd_change").fetchall() == [(1000, 1, 2, 550, 0), (2000, 1, 3, -560, 12.5)]
    d._snap(1, int((T + 3) * 1000), 0)                                      # our own copy gives the same answer
    d.flush()
    assert at(3) == at(2)
    d.conns.append((int((T + 4) * 1000), 0, "down"))
    d.flush()
    assert at(5) is None                                                    # the socket was down: unknown, not the old book


def test_gaps_and_books_that_disagree_are_counted(tmp_path):
    d = make(tmp_path)
    d.on_message(book(1, [(0.55, 100)], []), T)
    d.on_message(change(2, 0.54, 5, "BUY"), T)
    assert (d.n["gaps"], d.n["bad_books"]) == (0, 0)
    d.on_message(book(2, [(0.55, 100), (0.54, 5)], []), T)
    assert d.n["bad_books"] == 0
    d.on_message(book(2, [(0.55, 90)], []), T)
    d.on_message(change(5, 0.54, 5, "BUY"), T)
    assert (d.n["gaps"], d.n["bad_books"]) == (2, 1)


def test_recording_pauses_on_a_nearly_full_disk_and_resumes(tmp_path):
    free = [50.0]
    d = make(tmp_path, lambda: free[0])
    d.on_message(book(1, [(0.55, 100)], []), T)
    free[0], v = 4.0, d.version
    d.flush()
    assert d.paused and d.version == v + 1 and d.con.execute("SELECT COUNT(*) FROM gd_snap").fetchone() == (0,)
    assert "disk nearly full" in D.report(str(tmp_path / "d.db"), T)
    free[0] = 50.0
    d.flush()
    assert not d.paused and d.version == v + 2


def test_a_refused_write_is_kept_for_the_next_flush(tmp_path):
    d = make(tmp_path)
    d.on_message(book(1, [(0.55, 100)], []), T)
    good, d.con = d.con, sqlite3.connect(":memory:")
    d.flush()
    d.con = good
    d.flush()
    assert d.con.execute("SELECT COUNT(*) FROM gd_snap").fetchone() == (1,) and "running" in D.report(str(tmp_path / "d.db"), T)


def test_matches_come_from_ten_minutes_before_the_start(tmp_path):
    con = sqlite3.connect(tmp_path / "mm.db")
    con.execute("CREATE TABLE mm_links (cid TEXT, tok0 TEXT, start_ts REAL, seen_ts REAL)")
    con.executemany("INSERT INTO mm_links VALUES (?,?,?,?)", [("on", "1", T - 60, T), ("soon", "2", T + 500, T), ("later", "3", T + 700, T), ("old", "4", T - 5 * 3600, T), ("gone", "5", T, T - 3600)])
    con.commit()
    assert [m["cid"] for m in D.load_matches(str(tmp_path / "mm.db"), T)] == ["on", "soon"]


def test_it_cannot_trade():
    src = (Path(__file__).resolve().parents[1] / "depth_logger.py").read_text()
    assert "import executor" not in src and "from executor" not in src and "requests" not in src and "API_KEY" not in src


def test_the_dashboard_health_shows_it(tmp_path):
    from webapi import data as W
    d = make(tmp_path)
    d.flush()
    paths = W.Paths(None, None, None, None, depth=str(tmp_path / "d.db"))
    st = dict(updated_ts=T, started_ts=T, matches=1, errors=0, note=None)
    row = lambda **k: next(c for c in W.health(dict(now=T + k.pop("late", 1), paths=paths, depth_status=st | k), probe=False)["components"] if c["name"] == "Global depth log")
    assert row()["status"] == "ok" and row(late=500)["status"] == "stale" and row(note="paused: disk nearly full")["status"] == "stale"
