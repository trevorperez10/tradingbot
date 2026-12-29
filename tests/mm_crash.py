"""Crash harness for the live maker bot: the real mm_live.Maker.run() against a fake Polymarket US that can fail at any moment.

    arch -x86_64 .venv/bin/python tests/mm_crash.py [--seeds 1] [--jobs 4]      # every scenario; tests/test_mm_crash.py runs a sample

No network, no real orders, no real waiting: time is simulated. The exchange, the bot's database file and the market live on when the bot
is killed; a second run then starts the way main() starts one. World.problems() lists what must never happen:
  open      an order of ours still resting after the bot has stopped
  lost      contracts bought on the exchange that the bot neither booked nor stopped to have checked
  twice     contracts booked that were never bought, or a wrong cost
  double    two of our orders resting on one side at once
  cap       more contracts (held + resting) on a side than the limit
  stale     an order priced off a global price that was no longer true (or about to be) when it was sent
  foreign   the account holder's own order touched

What it can't show: how the real exchange behaves. Its answers follow the documentation as read in Dec 2026 (see mm_live.py)."""

from __future__ import annotations

import argparse
import asyncio
import heapq
import itertools
import json
import logging
import random
import selectors
import sqlite3
import sys
import tempfile
import threading
import types
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import mm_live as M  # noqa: E402
import mm_logger as ML  # noqa: E402

T0 = 1_800_000_000.0
LINKS = [dict(cid=f"c{i}", slug=f"aec-cs2-m{i}", game="cs2", side0=i % 2, tok0=f"{i}0", tok1=f"{i}1", start_ts=T0, name0="A", name1="B")
         for i in range(2)]
REFUSED = "refused"


class Killed(BaseException):
    """The process is gone: nothing after this point has any effect."""


class Worker:
    """asyncio.to_thread on simulated time: the function runs in a real thread, one at a time, and hands control back whenever it waits."""

    def __init__(self, world: "World", fn, a, kw):
        self.w, self.go, self.back = world, threading.Semaphore(0), threading.Semaphore(0)
        self.wait, self.done, self.out, self.exc = 0.0, False, None, None

        def body():
            self.go.acquire()
            try:
                self.out = fn(*a, **kw)
            except BaseException as e:  # noqa: BLE001
                self.exc = e
            self.done = True
            self.back.release()
        self.th = threading.Thread(target=body, daemon=True)
        self.th.start()

    def resume(self) -> None:
        self.w.local[self.th] = self
        self.go.release()
        self.back.acquire()

    def sleep(self, s: float) -> None:
        self.wait = s
        self.back.release()
        self.go.acquire()


class Selector(selectors.DefaultSelector):
    world: "World"

    def select(self, timeout=None):
        w = self.world
        if w.dead:
            w.loop.stop()
            return []
        if timeout is None or timeout > 0:
            w.advance(w.t + (3600.0 if timeout is None else timeout), one=True)
        return []


class Loop(asyncio.SelectorEventLoop):
    def __init__(self, world: "World"):
        sel = Selector()
        sel.world = self.world = world
        super().__init__(sel)
        self._clock_resolution = 1e-6
        self.signals: dict = {}

    def time(self) -> float:
        return self.world.t

    def add_signal_handler(self, sig, cb, *a):
        self.signals[sig] = lambda: cb(*a)


class Socket:
    def __init__(self, world: "World", kind: str):
        self.w, self.kind, self.q = world, kind, asyncio.Queue()

    async def __aenter__(self):
        await asyncio.sleep(0.05)
        if self.w.down.get(self.kind, 0) > self.w.t:
            raise ConnectionError("refused")
        self.w.socks[self.kind] = self
        return self

    async def __aexit__(self, *a):
        if self.w.socks.get(self.kind) is self:
            del self.w.socks[self.kind]

    async def send(self, raw: str) -> None:
        if raw != "PING":
            self.w.at(self.w.t + self.w.snapshot_s, lambda: self.w.snapshot(self))

    async def recv(self):
        x = await self.q.get()
        if isinstance(x, Exception):
            raise x
        return x


class World:
    """The market, the exchange and the clock. `faults`: {("place" | "move" | "pull" | "order" | "open" | "any", n): what}, n counted from 1 per
    kind; what = 400 / 429 / 500 / 503 (refused, nothing done), "lost" (never arrived, no answer), "silent" (done, no answer), "500 done".
    `kill`: ("request" | "answer" | "before write" | "after write", n)."""

    def __init__(self, seed: int = 0, faults: dict | None = None, kill: tuple | None = None, disk: tuple | None = None, snapshot_s: float = 0.3,
                 hedged: bool = False, busy: float = 1.0, bare: bool = False):
        self.rng, self.t, self.events, self.ids = random.Random(seed), 1000.0, [], itertools.count(1)
        self.faults, self.kill, self.disk, self.snapshot_s, self.hedged, self.busy, self.bare = faults or {}, kill, disk, snapshot_s, hedged, busy, bare
        self.dead, self.loop, self.local, self.socks, self.down = False, None, {}, {}, {}
        self.n, self.orders, self.bad, self.trades = Counter(), {}, [], []
        self.mid = {m["cid"]: 0.55 for m in LINKS}
        self.past = defaultdict(list)
        self.orders["user-1"] = dict(slug=LINKS[0]["slug"], side="BID", px=0.31, total=7.0, cum=0.0, paid=0.0, state="ORDER_STATE_NEW", exp=1e18, ours=False)
        for m in LINKS:
            self.past[m["cid"]].append((self.t, 0.55))
            self.at(self.t + self.rng.random(), lambda m=m: self.move(m))
        self.at(self.t + 2, self.take)

    # -- time -----------------------------------------------------------------------------------------
    def wall(self) -> float:
        return T0 + self.t

    def at(self, t: float, fn) -> None:
        heapq.heappush(self.events, (t, next(self.ids), fn))

    def advance(self, to: float, one: bool = False) -> None:
        """Move the clock, running what the market does on the way; `one`: stop after the first event, so the bot can react."""
        while self.events and self.events[0][0] <= to:
            t, _, fn = heapq.heappop(self.events)
            self.t = max(self.t, t)
            fn()
            if one:
                return
        self.t = to

    def sleep(self, s: float) -> None:
        me = self.local.get(threading.current_thread())
        if self.dead:
            raise Killed
        if me is None:
            self.advance(self.t + s)
        else:
            me.sleep(s)
            if self.dead:
                raise Killed

    async def to_thread(self, fn, *a, **kw):
        w, fut = Worker(self, fn, a, kw), self.loop.create_future()
        self.workers.append(w)

        def go():
            w.resume()
            if not w.done:
                self.loop.call_later(w.wait, go)
                return
            self.workers.remove(w)
            self.local.pop(w.th, None)
            if not fut.done():
                fut.set_exception(w.exc) if w.exc else fut.set_result(w.out)
        self.loop.call_soon(go)
        return await fut

    # -- the market -----------------------------------------------------------------------------------
    def move(self, m: dict) -> None:
        c = m["cid"]
        p = self.mid[c] + self.rng.choice((-.03, -.02, -.01, .01, .02, .03))
        self.mid[c] = round(min(.62, max(.42, p)), 2)
        self.past[c].append((self.t, self.mid[c]))
        self.push("global", self.g_msg(m))
        self.push("us", self.us_msg(m))
        self.at(self.t + self.rng.expovariate(self.busy), lambda: self.move(m))

    def g_msg(self, m: dict) -> str:
        p = self.mid[m["cid"]]
        side = lambda tok, x: dict(asset_id=tok, best_bid=f"{x - .01:.2f}", best_ask=f"{x + .01:.2f}")
        return json.dumps(dict(event_type="price_change", timestamp=str(int(self.wall() * 1000)), price_changes=[side(m["tok0"], p), side(m["tok1"], 1 - p)]))

    def us_msg(self, m: dict) -> str:
        p = self.mid[m["cid"]] if m["side0"] == 0 else 1 - self.mid[m["cid"]]
        lv = lambda x: [dict(px=dict(value=f"{x:.2f}"), qty="50")]
        return json.dumps(dict(marketData=dict(marketSlug=m["slug"], state="MARKET_STATE_OPEN", bids=lv(p - .02), offers=lv(p + .02))))

    def push(self, kind: str, raw) -> None:
        if kind in self.socks and not self.dead:
            self.socks[kind].q.put_nowait(raw)

    def snapshot(self, sock: Socket) -> None:
        if self.socks.get(sock.kind) is sock and sock.kind != "private":
            for m in LINKS:
                sock.q.put_nowait(self.g_msg(m) if sock.kind == "global" else self.us_msg(m))

    def drop(self, kind: str, for_s: float = 0.0) -> None:
        self.down[kind] = self.t + for_s
        if kind in self.socks:
            self.socks[kind].q.put_nowait(ConnectionError("dropped"))

    def take(self) -> None:
        """Somebody trades with one of our resting orders, in part or in full."""
        self.expire()
        mine = [i for i, o in self.orders.items() if o["ours"] and o["state"] == "ORDER_STATE_NEW"]
        if mine:
            i = self.rng.choice(mine)
            left = self.orders[i]["total"] - self.orders[i]["cum"]
            self.fill(i, left if self.rng.random() < .5 else round(left * self.rng.random(), 2))
        self.at(self.t + self.rng.expovariate(.5), self.take)

    def fill(self, i: str, q: float) -> None:
        o = self.orders[i]
        if q <= 0:
            return
        o["cum"], o["paid"] = round(o["cum"] + q, 4), o["paid"] + q * o["px"]
        self.trades.append((self.t, o["slug"], q if o["side"] == "BID" else -q))
        if o["cum"] >= o["total"] - 1e-9:
            o["state"] = "ORDER_STATE_FILLED"
        e = dict(type="EXECUTION_TYPE_PARTIAL_FILL", tradeId=f"t{next(self.ids)}", lastShares=str(q), lastPx=dict(value=f"{o['px']:.2f}"),
                 order=dict(id=i, marketSlug=o["slug"]))
        self.at(self.t + .05, lambda: self.push("private", json.dumps(dict(orderSubscriptionUpdate=dict(execution=e)))))

    def expire(self) -> None:
        for o in self.orders.values():
            if o["state"] == "ORDER_STATE_NEW" and self.wall() * 1000 >= o["exp"]:
                o["state"] = "ORDER_STATE_EXPIRED"

    # -- the exchange (executor.PmusTrader's interface) -----------------------------------------------
    def call(self, kind: str, effect):
        """One request: 0.03-0.2s there, its effect, and as long back. Returns the answer, or (None, {...}) when there is none."""
        if self.dead:
            raise Killed
        self.n[kind] += 1
        self.n["any"] += 1
        n = self.n["any"]
        f = self.faults.get((kind, self.n[kind])) or self.faults.get(("any", n))
        lag = self.rng.uniform(.03, .2)
        self.sleep(lag)
        if self.kill == ("request", n):
            self.die()
        out = None
        if f in (400, 429, 500, 503):
            out = f, {"error": "refused"}
        elif f != "lost":
            self.expire()
            out = effect()
        if self.kill == ("answer", n):
            self.die()
        if f in ("lost", "silent"):
            self.sleep(6.0)
            return None, {"error": "Timeout"}
        self.sleep(lag)
        return (500, {"error": "server"}) if f == "500 done" else out

    def die(self):
        self.dead = True
        raise Killed

    def crash(self):
        """Killed from outside, between two instructions."""
        self.dead = True

    def create_order(self, body, idempotency_key):
        def do():
            i, px = f"o{next(self.ids)}", float(body["price"]["value"])
            self.check_price(body["marketSlug"], body["side"], px)
            if self.crosses(body["marketSlug"], body["side"], px):
                return 400, {"error": "POST_ONLY_WOULD_CROSS"}
            self.orders[i] = dict(slug=body["marketSlug"], side=body["side"], px=px, total=float(body["quantity"]), cum=0.0, paid=0.0,
                                  state="ORDER_STATE_NEW", exp=body["expiration_time_ms"], ours=True)
            self.check_side(i)
            return 200, {"id": i}
        return self.call("place", do)

    def modify_order(self, i, body):
        def do():
            o, px = self.orders[i], float(body["price"]["value"])
            self.touch(i)
            if o["state"] != "ORDER_STATE_NEW":
                return 400, {"error": "ORDER_NOT_OPEN"}
            self.check_price(o["slug"], o["side"], px)
            if self.crosses(o["slug"], o["side"], px):
                return 400, {"error": "POST_ONLY_WOULD_CROSS"}
            if float(body["quantity"]) <= o["cum"]:
                o["state"] = "ORDER_STATE_CANCELED"
                return 200, {}
            o.update(px=px, total=float(body["quantity"]), exp=body["good_till_time_ms"])
            self.check_side(i)
            return 200, {}
        return self.call("move", do)

    def cancel_order(self, i, slug):
        def do():
            self.touch(i)
            if self.orders[i]["state"] != "ORDER_STATE_NEW":
                return 400, {"error": "ORDER_NOT_OPEN"}
            self.orders[i]["state"] = "ORDER_STATE_CANCELED"
            return 200, {}
        return self.call("pull", do)

    def _read(self, kind, fn):
        http, d = self.call(kind, lambda: (200, fn()))
        if http != 200:
            raise ConnectionError(f"read failed: {http}")
        return d

    def order(self, i):
        o = self.orders[i]
        more = {} if self.bare else dict(side=o["side"], price=dict(value=f"{o['px']:.2f}"), quantity=str(o["total"]))
        return self._read("order", lambda: dict(more, id=i, state=o["state"], cumQuantity=str(o["cum"]),
                                                avgPx=dict(value=str(o["paid"] / o["cum"])) if o["cum"] else None))

    def open_orders(self, slugs):
        return self._read("open", lambda: [dict(id=i, marketSlug=o["slug"], side=o["side"], price=dict(value=f"{o['px']:.2f}"), quantity=str(o["total"]),
                                                cumQuantity=str(o["cum"])) for i, o in self.orders.items() if o["slug"] in slugs and o["state"] == "ORDER_STATE_NEW"])

    def positions(self):
        def do():
            net = Counter()
            for t, slug, q in self.trades:                        # it trails the fills
                net[slug] += q if t <= self.t - 4 else 0
            return {s: dict(netPositionDecimal=str(round(q, 4))) for s, q in net.items() if abs(q) > 1e-9}
        return self._read("positions", do)

    # -- what must never happen -----------------------------------------------------------------------
    def crosses(self, slug, side, px) -> bool:
        m = next(m for m in LINKS if m["slug"] == slug)
        p = self.mid[m["cid"]] if m["side0"] == 0 else 1 - self.mid[m["cid"]]
        return px >= p + .02 - 1e-9 if side == "BID" else px <= p - .02 + 1e-9

    def touch(self, i) -> None:
        if not self.orders[i]["ours"]:
            self.bad.append(("foreign", i))

    def check_side(self, i) -> None:
        o = self.orders[i]
        same = [x for x in self.orders.values() if x["ours"] and (x["slug"], x["side"]) == (o["slug"], o["side"])]
        if sum(x["state"] == "ORDER_STATE_NEW" for x in same) > 1:
            self.bad.append(("double", f"{o['slug']} {o['side']} at {self.t:.1f}"))
        has = sum(x["total"] if x["state"] == "ORDER_STATE_NEW" else x["cum"] for x in same)
        other = sum(x["cum"] for x in self.orders.values() if x["ours"] and x["slug"] == o["slug"] and x["side"] != o["side"]) if self.hedged else 0
        cap = self.limits.max_net + other if self.hedged else self.limits.max_team
        if has > cap + 1e-6:
            self.bad.append(("cap", f"{o['slug']} {o['side']} {has:g} > {cap:g} at {self.t:.1f}"))

    def check_price(self, slug, side, px) -> None:
        m = next(m for m in LINKS if m["slug"] == slug)
        long0 = m["side0"] == 0
        j = 0 if (side == "BID") == long0 else 1
        mine = px if side == "BID" else 1 - px
        h = self.past[m["cid"]]
        k = max((n for n, (t, _) in enumerate(h) if t <= self.t - 1.0), default=0)       # true at some moment of the last second
        fair = max(p if j == 0 else 1 - p for _, p in h[k:])
        if mine > fair - self.limits.k + 1e-6:
            self.bad.append(("stale", f"{slug} team {j}: bid {mine:.2f}, fair at most {fair:.2f} at {self.t:.1f}"))

    def problems(self, store, stopped: bool = False) -> list[tuple[str, str]]:
        out = list(self.bad)
        flagged = unresolved(store, stopped)
        for i, o in self.orders.items():
            if not o["ours"]:
                continue
            if o["state"] == "ORDER_STATE_NEW":
                out.append(("open", f"{i} {o['slug']} {o['side']} {o['total'] - o['cum']:g}"))
            m = next(m for m in LINKS if m["slug"] == o["slug"])
            rows = store.con.execute("SELECT qty, price, us_side, cid, team FROM ml_fills WHERE order_id = ?", (i,)).fetchall()
            q, paid = sum(r[0] for r in rows), sum(r[0] * (r[1] if r[2] == 0 else 1 - r[1]) for r in rows)
            if q < o["cum"] - 1e-3 and o["slug"] not in flagged:
                out.append(("lost", f"{i} {o['slug']}: bought {o['cum']:g}, booked {q:g}"))
            if q > o["cum"] + 1e-3 or abs(paid - o["paid"]) > 1e-3 + 1e-4 * q and q >= o["cum"] - 1e-3:
                out.append(("twice", f"{i}: bought {o['cum']:g} for {o['paid']:.4f}, booked {q:g} for {paid:.4f}"))
            if any((r[2], r[3], M.us_side_of(m["side0"], r[4])) != (0 if o["side"] == "BID" else 1, m["cid"], r[2]) for r in rows):
                out.append(("twice", f"{i}: booked on the wrong side"))
        known = {r[0] for r in store.con.execute("SELECT order_id FROM ml_fills")}
        out += [("twice", f"fill on {i}") for i in known - {i for i, o in self.orders.items() if o["ours"]}]
        return out

    # -- running the bot ------------------------------------------------------------------------------
    @property
    def limits(self) -> M.MmLimits:
        return LIMITS[self.hedged]

    def run(self, path: str, seconds: float, sigterm: float | None = None) -> bool:
        """One life of the bot, started as main() starts it. True if it ended by itself, False if it was killed."""
        self.dead, self.workers, self.local = False, [], {}
        self.socks.clear()
        self.loop = Loop(self)
        clock = types.SimpleNamespace(time=self.wall, monotonic=lambda: self.t, sleep=self.sleep, strftime=None)
        ws = types.SimpleNamespace(connect=lambda url, **kw: Socket(self, "global" if url == ML.G_URL else "private" if url.endswith(M.PRIVATE_PATH) else "us"))
        store = FlakyStore(path, self)
        ended = False
        with mock.patch.object(M, "time", clock), mock.patch.object(ML, "time", clock), mock.patch.object(asyncio, "to_thread", self.to_thread), \
                mock.patch.dict(sys.modules, websockets=ws), mock.patch.object(M, "live_cids", lambda db, cids, now, max_age_s=30: set(cids)):
            asyncio.set_event_loop(self.loop)
            try:
                while True:
                    try:
                        mk = self.maker = start(self, store)
                        break
                    except ConnectionError:                       # main() fails: systemd starts it again
                        self.sleep(30)
                if sigterm is not None:
                    self.at(self.t + sigterm, lambda: next(iter(self.loop.signals.values()), lambda: None)())
                main = self.loop.create_task(mk.run(seconds))
                main.add_done_callback(lambda _: self.loop.stop())
                self.loop.run_forever()
                if not self.dead:
                    main.result()
                    self.wind_down()
                    ended = not self.dead
            except Killed:
                pass
            finally:
                self.dead = self.dead or not ended
                was, self.dead = self.dead, True
                for w in list(self.workers):
                    while not w.done:
                        w.resume()
                for t in asyncio.all_tasks(self.loop):
                    t._log_destroy_pending = False  # type: ignore[attr-defined]
                self.loop._ready.clear()
                self.loop._scheduled.clear()
                self.loop.close()
                self.dead = was
                self.socks.clear()
                store.con.close()
        return ended

    def wind_down(self) -> None:
        """What asyncio.run does after main() returns: cancel what is left, then wait for the threads."""
        left = asyncio.all_tasks(self.loop)
        for t in left:
            t.cancel()
        if left:
            g = asyncio.gather(*left, return_exceptions=True)
            g.add_done_callback(lambda _: self.loop.stop())
            self.loop.run_forever()
        while self.workers and not self.dead:
            self.loop.call_later(.01, self.loop.stop)
            self.loop.run_forever()


LIMITS = {False: M.MmLimits(stop_file="/nonexistent/MM_STOP", total_loss=1e9, daily_loss=1e9, max_open_usd=1e9),
          True: M.MmLimits(**{**M.HEDGED.__dict__, "stop_file": "/nonexistent/MM_STOP", "total_loss": 1e9, "daily_loss": 1e9, "max_open_usd": 1e9})}


class FlakyStore(M.Store):
    """The bot's database: any write can be the last thing it does, or be refused (disk full)."""

    def __init__(self, path: str, world: World):
        super().__init__(path)
        self.w = world


def _write(name: str):
    real = getattr(M.Store, name)

    def f(self, *a, **kw):
        w = self.w
        if name == "meta" and len(a) + len(kw) < 2:
            return real(self, *a, **kw)
        if w.dead:
            raise Killed
        w.n["write"] += 1
        n = w.n["write"]
        if w.kill == ("before write", n):
            w.die()
        if w.disk and w.disk[0] <= n < w.disk[0] + w.disk[1]:
            raise sqlite3.OperationalError("database or disk is full")
        out = real(self, *a, **kw)
        if w.kill == ("after write", n):
            w.die()
        return out
    return f


for _name in ("action", "finish", "fill", "order", "meta", "status", "speed"):
    setattr(FlakyStore, _name, _write(_name))


def start(world: World, store: M.Store) -> M.Maker:
    """main()'s live start."""
    M.cancel_leftovers(world, store, [m["slug"] for m in LINKS])
    mk = M.Maker(store, M.Engine(world.limits, mode="live"), lambda: LINKS, lambda path: {}, "/nonexistent/pmus.db", trader=world, wall=world.wall)
    store.con.execute("PRAGMA synchronous=OFF")                    # power failures aren't simulated; the disk would be the slow part
    return mk


def unresolved(store, stopped: bool = False) -> set[str]:
    """Markets where the bot knows it doesn't know: marked for a person to check, or (`stopped`: before the next start) still to be looked up."""
    q = "SELECT slug FROM ml_actions WHERE kind = 'place' AND status IN ('check'%s)" % (", 'pending', 'unanswered'" if stopped else "")
    return {r[0] for r in store.con.execute(q + (" UNION SELECT slug FROM ml_orders WHERE final_ts IS NULL" if stopped else ""))}


def scenario(name: str, seed: int, hedged: bool, **kw) -> dict:
    """First life (killed or not), three seconds of nothing, second life, stop. Returns what went wrong."""
    at = kw.pop("events", ())
    first, second, sigterm = kw.pop("first", 40), kw.pop("second", 40), kw.pop("sigterm", None)
    w = World(seed, hedged=hedged, **kw)
    for t, fn, *a in at:
        w.at(w.t + t, lambda fn=fn, a=a: getattr(w, fn)(*a))
    with tempfile.TemporaryDirectory() as d:
        p = str(Path(d) / "mm.db")
        ended = w.run(p, first, sigterm)
        after_first = [] if not ended or name.startswith("stopped, pulls") else [("first stop: " + k, v) for k, v in w.problems(M.Store(p), stopped=True) if k in ("open", "lost")]
        w.kill = w.disk = None
        if name.startswith("stopped, pulls"):                     # while every cancel is refused, an order can only expire
            w.faults = {}
        w.advance(w.t + 3)
        while not w.run(p, second):                                # a late kill can hit the second life too
            w.advance(w.t + 3)
        s = M.Store(p)
        out = after_first + w.problems(s)
        s.con.close()
    return dict(name=name, seed=seed, hedged=hedged, bad=out, n=dict(w.n), killed=not ended, fills=sum(o["cum"] > 0 for o in w.orders.values()),
                halted=w.maker.engine.halted)


def battery(seeds: int = 1, upto: int = 60, first: int = 0) -> list[tuple[str, int, bool, dict]]:
    """Every scenario: (name, seed, two-sided, World / scenario arguments)."""
    out = []
    for h in (False, True):
        for sd in range(first, first + seeds):
            add = lambda name, **kw: out.append((name, sd, h, kw))
            for s2 in range(20):
                out.append(("calm", 1000 * (sd + 1) + s2, h, {}))
            for n in range(1, upto + 1):
                for point in ("request", "answer"):
                    add(f"killed at {point}", kill=(point, n))
                for point in ("before write", "after write"):
                    add(f"killed {point}", kill=(point, 2 * n - n % 2))
                for what in (400, 429, 503, "lost", "silent", "500 done"):
                    add(f"any request: {what}", faults={("any", n): what})
            for n in range(1, 9):
                for kind in ("place", "move", "pull"):
                    for what in (429, 503, "lost", "silent", "500 done"):
                        add(f"{kind}: {what}", faults={(kind, n): what})
                        add(f"{kind}: {what}, then killed 8s later", faults={(kind, n): what}, events=[(4 + 2 * n, "crash")], first=60)
                for what in ("silent", "500 done"):
                    add(f"place: {what}, lookups say little", faults={("place", n): what, ("place", n + 1): what}, bare=True)
                for what in ("lost", "silent"):
                    add(f"two places in a row: {what}", faults={("place", n): what, ("place", n + 1): what})
                    add(f"place {what} and lookups fail", faults={("place", n): what, **{("open", k): 503 for k in range(2, 6)}})
            for t in range(2, 38, 3):
                add("stopped by the system", sigterm=t + .37)
                add("stopped, pulls refused", sigterm=t + .37, faults={("pull", k): 503 for k in range(1, 40)})
                add("stopped, pulls unanswered", sigterm=t + .37, faults={("pull", k): "lost" for k in range(1, 40)})
                add("stopped just after a slow place", sigterm=t + .1, faults={("place", k): "silent" for k in range(1, 40)})
                add("stopped just after a slow move", sigterm=t + .1, faults={("move", k): "silent" for k in range(1, 40)})
                for feed in ("global", "us", "private"):
                    for gap in (0, 6):
                        add(f"{feed} feed drops for {gap}s", events=[(t, "drop", feed, gap)], snapshot_s=1.5)
                add("all feeds drop", events=[(t, "drop", f, 4) for f in ("global", "us", "private")], snapshot_s=1.5)
                add("disk full", disk=(3 * t, 12))
                add("disk full, then killed", disk=(3 * t, 400), events=[(t + 9, "crash")])
    return out


def run_one(x) -> dict:
    logging.disable(logging.CRITICAL)
    sys.unraisablehook = lambda _: None                      # a killed run leaves half-finished coroutines behind
    name, seed, hedged, kw = x
    try:
        return dict(scenario(name, seed, hedged, **dict(kw)), kw=kw)
    except Exception as e:  # noqa: BLE001
        return dict(name=name, seed=seed, hedged=hedged, bad=[("broken", f"{type(e).__name__}: {e}")], kw=kw, fills=0, killed=None, halted=None)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--seeds", type=int, default=1)
    p.add_argument("--first", type=int, default=0, help="first seed")
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--upto", type=int, default=60)
    p.add_argument("--show", type=int, default=2, help="examples a problem")
    a = p.parse_args()
    todo = battery(a.seeds, a.upto, a.first)
    with ProcessPoolExecutor(a.jobs) as ex:
        res = list(ex.map(run_one, todo, chunksize=8))
    seen, hit = defaultdict(list), Counter()
    for r in res:
        for k in {k for k, _ in r["bad"]}:
            hit[k] += 1
            seen[(k, r["name"])].append(r)
    print(f"{len(res)} runs, {sum(r['fills'] for r in res)} orders with a fill, {sum(bool(r['killed']) for r in res)} killed, "
          f"{sum(str(r['halted']).startswith(M.CHECK) for r in res)} ended asking for a person; "
          f"{sum(bool(r['bad']) for r in res)} with a problem: {dict(hit)}")
    for (k, name), rs in sorted(seen.items()):
        print(f"\n{k} | {name}: {len(rs)}")
        for r in rs[:a.show]:
            print("   ", dict(seed=r["seed"], hedged=r["hedged"], **r["kw"]), "|", [v for kk, v in r["bad"] if kk == k][:2], "| halted:", r["halted"])
    return int(bool(hit))


if __name__ == "__main__":
    raise SystemExit(main())
