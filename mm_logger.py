"""Sub-second log of Polymarket US and global Polymarket for esports matches, for the resting-order (maker) test in
mm_sim.py. Read-only: two market-data WebSockets, no order code.

    python mm_logger.py --seconds 86400 --db mm.db --pmus-db pmus.db     # the server runs this as mm-logger.service
    python mm_logger.py --report --db mm.db

Why: the 1.5s price log (pmus_logger) can't say whether a resting bid on US could be pulled before global's moves pick
it off (research/pmus_maker_sim.py assumed 1.5s re-quotes and failed on adverse selection). This log keeps every best
price change on both venues and every US trade with its taker side, stamped with our receive time in ms.

Feeds (checked Dec 2 2026 from the server):
- Global: wss://ws-subscriptions-clob.polymarket.com/ws/market, public. {"assets_ids": [...], "type": "market",
  "custom_feature_enabled": true}; events book / price_change (best_bid / best_ask per asset) / best_bid_ask /
  last_trade_price; text PING every 10s.
- Polymarket US: wss://api.polymarket.us/v1/ws/markets needs the API key in the handshake (X-PM-Access-Key /
  X-PM-Timestamp / X-PM-Signature over timestamp + "GET" + "/v1/ws/markets"). We use the user's key for this read-only
  socket only, like pmus_tax_ledger.py; the markets socket has no way to send orders. Subscriptions
  SUBSCRIPTION_TYPE_MARKET_DATA (a full-book snapshot on every change, long side: bids / offers) and
  SUBSCRIPTION_TYPE_TRADE (price, quantity, taker / maker side on the long book), at most 100 slugs each.
Links: matches pmus_logger has linked (pmus.db pmus_matches, read-only) joined to global token ids from Gamma, every 5 min.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal
import sqlite3
import ssl
import time
from datetime import datetime, timezone
from typing import Any, Callable

log = logging.getLogger(__name__)

G_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
US_HOST, US_PATH = "wss://api.polymarket.us", "/v1/ws/markets"
LEVELS = 5                     # US book levels kept a side
AHEAD_S, IN_PLAY_S = 6 * 3600.0, 4 * 3600.0
SCHEMA = """
CREATE TABLE IF NOT EXISTS mm_links (cid TEXT PRIMARY KEY, slug TEXT NOT NULL, game TEXT, side0 INTEGER NOT NULL,
    tok0 TEXT NOT NULL, tok1 TEXT NOT NULL, start_ts REAL, name0 TEXT, name1 TEXT, seen_ts REAL);
CREATE TABLE IF NOT EXISTS mm_g (ts REAL NOT NULL, ex_ts REAL, cid TEXT NOT NULL, j INTEGER NOT NULL, bid REAL, ask REAL);
CREATE INDEX IF NOT EXISTS idx_mm_g ON mm_g (cid, ts);
CREATE TABLE IF NOT EXISTS mm_g_trades (ts REAL NOT NULL, ex_ts REAL, cid TEXT NOT NULL, j INTEGER NOT NULL, price REAL, size REAL, side TEXT);
CREATE INDEX IF NOT EXISTS idx_mm_g_trades ON mm_g_trades (cid, ts);
CREATE TABLE IF NOT EXISTS mm_us (ts REAL NOT NULL, ex_ts REAL, slug TEXT NOT NULL, state TEXT, bids TEXT, asks TEXT);
CREATE INDEX IF NOT EXISTS idx_mm_us ON mm_us (slug, ts);
CREATE TABLE IF NOT EXISTS mm_us_trades (id TEXT PRIMARY KEY, ts REAL NOT NULL, ex_ts REAL, slug TEXT NOT NULL, price REAL,
    qty REAL, taker_side TEXT, maker_side TEXT, taker_intent TEXT, maker_intent TEXT);
CREATE INDEX IF NOT EXISTS idx_mm_us_trades ON mm_us_trades (slug, ts);
CREATE TABLE IF NOT EXISTS mm_conn (ts REAL NOT NULL, feed TEXT NOT NULL, up INTEGER NOT NULL, note TEXT);
CREATE TABLE IF NOT EXISTS mm_status (id INTEGER PRIMARY KEY CHECK (id = 1), started_ts REAL, updated_ts REAL, links INTEGER,
    g_msgs INTEGER, us_msgs INTEGER, g_rows INTEGER, us_rows INTEGER, us_trades INTEGER, errors INTEGER, note TEXT);
"""


def iso_ts(s: str | None) -> float | None:
    """'2026-12-02T07:24:00.028406278Z' -> epoch seconds (nanoseconds dropped to microseconds)."""
    if not s:
        return None
    try:
        head, _, frac = s.rstrip("Z").partition(".")
        t = datetime.strptime(head, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
        return t + (float("0." + frac[:9]) if frac else 0.0)
    except ValueError:
        return None


def ms_ts(s: Any) -> float | None:
    try:
        return float(s) / 1000.0
    except (TypeError, ValueError):
        return None


def num(x: Any) -> float | None:
    if isinstance(x, dict):
        x = x.get("value")
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def us_levels(levels: list[dict] | None) -> str:
    """Top LEVELS levels as compact JSON [[price, qty], ...] in the order sent (bids high first, offers low first)."""
    return json.dumps([[num(l.get("px")), num(l.get("qty"))] for l in (levels or [])[:LEVELS]], separators=(",", ":"))


class MmDB:
    def __init__(self, path: str):
        self.con = sqlite3.connect(path, timeout=30)
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.executescript(SCHEMA)

    def close(self) -> None:
        self.con.close()

    def write(self, buf: dict[str, list[tuple]]) -> None:
        sql = {"mm_g": "INSERT INTO mm_g VALUES (?,?,?,?,?,?)", "mm_g_trades": "INSERT INTO mm_g_trades VALUES (?,?,?,?,?,?,?)",
               "mm_us": "INSERT INTO mm_us VALUES (?,?,?,?,?,?)", "mm_us_trades": "INSERT OR IGNORE INTO mm_us_trades VALUES (?,?,?,?,?,?,?,?,?,?)",
               "mm_conn": "INSERT INTO mm_conn VALUES (?,?,?,?)"}
        with self.con:
            for table, rows in buf.items():
                if rows:
                    self.con.executemany(sql[table], rows)

    def upsert_links(self, links: list[dict], now: float) -> None:
        with self.con:
            for m in links:
                self.con.execute("INSERT INTO mm_links VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(cid) DO UPDATE SET seen_ts=excluded.seen_ts, "
                                 "start_ts=excluded.start_ts", (m["cid"], m["slug"], m["game"], m["side0"], m["tok0"], m["tok1"], m["start_ts"],
                                                                 m["name0"], m["name1"], now))

    def set_status(self, **s: Any) -> None:
        cols = ", ".join(s)
        with self.con:
            self.con.execute(f"INSERT INTO mm_status (id, {cols}) VALUES (1, {', '.join('?' * len(s))}) ON CONFLICT(id) DO UPDATE SET "
                             + ", ".join(f"{k}=excluded.{k}" for k in s), tuple(s.values()))


def load_links(pmus_db: str, upcoming: Callable[[], list], now: float) -> list[dict]:
    """pmus_logger's links (read-only) for matches Gamma still lists, with their global token ids."""
    tokens = {m.condition_id: (m.token_ids, m.game) for m in upcoming()}
    con = sqlite3.connect(f"file:{pmus_db}?mode=ro", uri=True, timeout=30)
    try:
        rows = con.execute("SELECT cid, slug, game, side0, start_ts, name0, name1 FROM pmus_matches WHERE result IS NULL").fetchall()
    finally:
        con.close()
    out = []
    for cid, slug, game, side0, start_ts, n0, n1 in rows:
        if cid in tokens and start_ts is not None and now - IN_PLAY_S <= start_ts <= now + AHEAD_S:
            (t0, t1), _ = tokens[cid]
            out.append(dict(cid=cid, slug=slug, game=game, side0=int(side0), tok0=t0, tok1=t1, start_ts=start_ts, name0=n0, name1=n1))
    return out


class MmLogger:
    """Two WebSocket readers in one asyncio loop, a flush every 2s, links every 5 min. Reconnects when the links change."""

    def __init__(self, db: MmDB, links_fn: Callable[[], list[dict]], us_headers: Callable[[], dict[str, str]],
                 refresh_s: float = 300.0, flush_s: float = 2.0, wall: Callable[[], float] = time.time):
        self.db, self.links_fn, self.us_headers = db, links_fn, us_headers
        self.refresh_s, self.flush_s, self.wall = refresh_s, flush_s, wall
        self.links: list[dict] = []
        self.by_tok: dict[str, tuple[str, int]] = {}
        self.g_last: dict[tuple[str, int], tuple] = {}
        self.us_last: dict[str, tuple] = {}
        self.buf: dict[str, list[tuple]] = {k: [] for k in ("mm_g", "mm_g_trades", "mm_us", "mm_us_trades", "mm_conn")}
        self.counts = dict(g_msgs=0, us_msgs=0, g_rows=0, us_rows=0, us_trades=0, errors=0)
        self.version = 0
        self.started = self.wall()

    # -- parsing (pure; tests call these) -----------------------------------------------------------
    def set_links(self, links: list[dict]) -> bool:
        key = sorted((m["cid"], m["slug"]) for m in links)
        changed = key != sorted((m["cid"], m["slug"]) for m in self.links)
        self.links = links
        self.by_tok = {}
        for m in links:
            self.by_tok[m["tok0"]], self.by_tok[m["tok1"]] = (m["cid"], 0), (m["cid"], 1)
        if changed:
            self.version += 1
        return changed

    def _g_bbo(self, ts: float, ex: float | None, asset: str, bid: Any, ask: Any) -> None:
        ref = self.by_tok.get(str(asset))
        if ref is None:
            return
        b, a = num(bid), num(ask)
        if self.g_last.get(ref) == (b, a):
            return
        self.g_last[ref] = (b, a)
        self.buf["mm_g"].append((ts, ex, ref[0], ref[1], b, a))
        self.counts["g_rows"] += 1

    def on_global(self, raw: str, ts: float) -> None:
        if raw in ("PONG", "PING"):
            return
        self.counts["g_msgs"] += 1
        d = json.loads(raw)
        for x in d if isinstance(d, list) else [d]:
            e, ex = x.get("event_type"), ms_ts(x.get("timestamp"))
            if e == "book":
                bids = [num(l.get("price")) for l in x.get("bids") or []]
                asks = [num(l.get("price")) for l in x.get("asks") or []]
                self._g_bbo(ts, ex, x.get("asset_id"), max([p for p in bids if p is not None], default=None),
                            min([p for p in asks if p is not None], default=None))
            elif e == "price_change":
                for c in x.get("price_changes") or []:
                    self._g_bbo(ts, ex, c.get("asset_id"), c.get("best_bid"), c.get("best_ask"))
            elif e == "best_bid_ask":
                self._g_bbo(ts, ex, x.get("asset_id"), x.get("best_bid"), x.get("best_ask"))
            elif e == "last_trade_price":
                ref = self.by_tok.get(str(x.get("asset_id")))
                if ref is not None:
                    self.buf["mm_g_trades"].append((ts, ex, ref[0], ref[1], num(x.get("price")), num(x.get("size")), x.get("side")))

    def on_us(self, raw: str, ts: float) -> None:
        self.counts["us_msgs"] += 1
        d = json.loads(raw)
        md, tr = d.get("marketData"), d.get("trade")
        if md:
            slug = md.get("marketSlug")
            row = (md.get("state"), us_levels(md.get("bids")), us_levels(md.get("offers")))
            if slug and self.us_last.get(slug) != row:
                self.us_last[slug] = row
                self.buf["mm_us"].append((ts, iso_ts(md.get("transactTime")), slug) + row)
                self.counts["us_rows"] += 1
        if tr and tr.get("id"):
            mk, tk = tr.get("maker") or {}, tr.get("taker") or {}
            self.buf["mm_us_trades"].append((tr["id"], ts, iso_ts(tr.get("tradeTime")), tr.get("marketSlug"), num(tr.get("price")),
                                             num(tr.get("quantity")), tk.get("side"), mk.get("side"), tk.get("intent"), mk.get("intent")))
            self.counts["us_trades"] += 1
        if d.get("error"):
            log.warning("US socket error: %s", str(d.get("error"))[:200])

    def conn(self, feed: str, up: bool, note: str = "") -> None:
        self.buf["mm_conn"].append((self.wall(), feed, int(up), note[:200]))

    def flush(self) -> None:
        buf, self.buf = self.buf, {k: [] for k in self.buf}
        try:
            self.db.write(buf)
        except sqlite3.OperationalError as e:      # keep the rows and try again next flush
            log.warning("flush failed (%s); retrying", e)
            for k, v in buf.items():
                self.buf[k] = v + self.buf[k]

    # -- the loop -----------------------------------------------------------------------------------
    async def _global(self, ssl_ctx: ssl.SSLContext | None) -> None:
        import websockets
        while True:
            version, toks = self.version, [t for m in self.links for t in (m["tok0"], m["tok1"])]
            if not toks:
                await asyncio.sleep(5)
                continue
            try:
                async with websockets.connect(G_URL, max_size=2 ** 24, ssl=ssl_ctx, ping_interval=None) as ws:
                    await ws.send(json.dumps({"assets_ids": toks, "type": "market", "custom_feature_enabled": True}))
                    self.conn("global", True, f"{len(toks)} tokens")
                    last_ping = time.monotonic()
                    while self.version == version:
                        if time.monotonic() - last_ping >= 10:
                            await ws.send("PING")
                            last_ping = time.monotonic()
                        try:
                            raw = await asyncio.wait_for(ws.recv(), 2)
                        except asyncio.TimeoutError:
                            continue
                        self.on_global(raw, self.wall())
                self.conn("global", False, "links changed")
            except asyncio.CancelledError:
                raise
            except Exception as e:                  # network trouble: mark the gap, back off, reconnect
                self.counts["errors"] += 1
                self.conn("global", False, f"{type(e).__name__}: {e}")
                await asyncio.sleep(3)

    async def _us(self, ssl_ctx: ssl.SSLContext | None) -> None:
        import websockets
        while True:
            version, slugs = self.version, sorted({m["slug"] for m in self.links})
            if not slugs:
                await asyncio.sleep(5)
                continue
            try:
                async with websockets.connect(US_HOST + US_PATH, additional_headers=self.us_headers(), max_size=2 ** 24, ssl=ssl_ctx,
                                              ping_interval=20) as ws:
                    for i in range(0, len(slugs), 100):
                        part = slugs[i:i + 100]
                        for kind, rid in (("SUBSCRIPTION_TYPE_MARKET_DATA", "md"), ("SUBSCRIPTION_TYPE_TRADE", "tr")):
                            await ws.send(json.dumps({"subscribe": {"requestId": f"{rid}{i}", "subscriptionType": kind, "marketSlugs": part}}))
                    self.conn("us", True, f"{len(slugs)} markets")
                    while self.version == version:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), 2)
                        except asyncio.TimeoutError:
                            continue
                        self.on_us(raw, self.wall())
                self.conn("us", False, "links changed")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.counts["errors"] += 1
                self.conn("us", False, f"{type(e).__name__}: {e}")
                await asyncio.sleep(5)

    async def _housekeeping(self, seconds: float) -> None:
        end, refreshed = time.monotonic() + seconds, -1e18
        while time.monotonic() < end:
            if time.monotonic() - refreshed >= self.refresh_s:
                refreshed = time.monotonic()
                try:
                    links = await asyncio.to_thread(self.links_fn)
                    if self.set_links(links):
                        log.info("links: %d matches", len(links))
                    self.db.upsert_links(links, self.wall())
                except Exception as e:
                    self.counts["errors"] += 1
                    log.warning("link refresh failed: %s", e)
            self.flush()
            self.db.set_status(started_ts=self.started, updated_ts=self.wall(), links=len(self.links), **self.counts)
            await asyncio.sleep(self.flush_s)

    async def run(self, seconds: float, ssl_ctx: ssl.SSLContext | None = None) -> None:
        tasks = [asyncio.create_task(self._global(ssl_ctx)), asyncio.create_task(self._us(ssl_ctx))]
        loop = asyncio.get_running_loop()
        hk = asyncio.create_task(self._housekeeping(seconds))
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, hk.cancel)
            except (NotImplementedError, RuntimeError):
                pass
        try:
            await hk
        except asyncio.CancelledError:
            pass
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.conn("global", False, "stop")
            self.conn("us", False, "stop")
            self.flush()


def report(db_path: str, now: float | None = None) -> str:
    now = time.time() if now is None else now
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)
    try:
        st = con.execute("SELECT started_ts, updated_ts, links, g_msgs, us_msgs, errors FROM mm_status WHERE id = 1").fetchone()
        if st is None:
            return "Maker log: not started"
        first = con.execute("SELECT MIN(ts) FROM mm_conn").fetchone()[0] or st[0]
        n = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("mm_g", "mm_us", "mm_us_trades", "mm_g_trades")}
        day = now - 86400
        recent = {t: con.execute(f"SELECT COUNT(*) FROM {t} WHERE ts >= ?", (day,)).fetchone()[0] for t in ("mm_g", "mm_us", "mm_us_trades")}
        matches = con.execute("SELECT COUNT(DISTINCT slug) FROM mm_us_trades").fetchone()[0]
        drops = con.execute("SELECT feed, COUNT(*) FROM mm_conn WHERE up = 0 AND note NOT IN ('links changed', 'stop') GROUP BY feed").fetchall()
        # Medians: a book snapshot carries the time of the book's last change, so its delay looks like seconds or minutes.
        med = lambda xs: sorted(xs)[len(xs) // 2] if xs else None
        lag = med([r[0] for r in con.execute("SELECT ts - ex_ts FROM mm_us_trades WHERE ex_ts IS NOT NULL ORDER BY rowid DESC LIMIT 2000")])
        glag = med([r[0] for r in con.execute("SELECT ts - ex_ts FROM mm_g_trades WHERE ex_ts IS NOT NULL ORDER BY rowid DESC LIMIT 2000")])
    finally:
        con.close()
    age = now - st[1]
    out = [f"Maker log (since {datetime.fromtimestamp(first, timezone.utc):%b %d %H:%M} UTC, {(now - first) / 86400:.1f} days; "
           f"{'running' if age < 60 else f'NOT UPDATING for {age / 60:.0f} min'}): {st[2]} matches linked now",
           f"rows: global best prices {n['mm_g']:,} ({recent['mm_g']:,} in 24h), global trades {n['mm_g_trades']:,}, US books {n['mm_us']:,} "
           f"({recent['mm_us']:,}), US trades {n['mm_us_trades']:,} ({recent['mm_us_trades']:,}) on {matches} markets",
           f"median receive delay vs exchange time: global trades {glag * 1000 if glag is not None else float('nan'):.0f} ms, US trades "
           f"{lag * 1000 if lag is not None else float('nan'):.0f} ms; dropped connections {dict(drops) or 0}; errors {st[5]}"]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", default="mm.db")
    ap.add_argument("--pmus-db", default="pmus.db")
    ap.add_argument("--seconds", type=float, default=3600.0)
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if a.report:
        print(report(a.db))
        return 0
    from executor import pmus_auth_from_env          # read-only use: signs the market-data handshake, nothing else
    from polymarket_client import ESPORTS_SERIES, PolymarketClient
    auth, poly = pmus_auth_from_env(), PolymarketClient()
    games = sorted(ESPORTS_SERIES)
    upcoming = lambda: poly.upcoming(games, datetime.now(timezone.utc), AHEAD_S, IN_PLAY_S)
    db = MmDB(a.db)
    lg = MmLogger(db, lambda: load_links(a.pmus_db, upcoming, time.time()), lambda: auth.headers("GET", US_PATH))
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        ctx = None
    try:
        asyncio.run(lg.run(a.seconds, ctx))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
