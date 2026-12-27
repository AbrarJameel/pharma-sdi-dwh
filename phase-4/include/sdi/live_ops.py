"""Phase 4 - 24/7 real-time simulation: a multi-threaded generator for the whole supply chain.

    python -m sdi.live_ops        (container "simulator" in docker-compose, restart: unless-stopped)
Five producer threads run side by side, each with its own rhythm, on one shared simulated clock (1 simulated day = SDI_LIVE_DAY_SECONDS):
    manufacturing  releases the batches that the enterprise plan ordered
    shipments      transfers and deliveries of the plan leave, travel and arrive
    warehouse      ships packs to customers, counts every shelf four times a day, warns at the reorder point
    sales          pharmacy sales, more during the day than at night
    iot            one reading per hour and sensor, compared with the limits of the room
One writer thread checks every event and commits micro-batches to Postgres. A supervisor restarts a thread that dies.
The simulation starts on the day after the last refresh and carries out the enterprise plan, so the empty shelves really fill up.
It never touches the history: live events are kept in their own fact table (FactLiveEvent).
"""
from __future__ import annotations

import math
import os
import queue
import random
import signal
import threading
import time
from datetime import datetime, timedelta, timezone

import pandas as pd

from sdi import config
from sdi.db import pg_conn, pg_copy_df, pg_exec, pg_query

DAY_SECONDS = float(os.getenv("SDI_LIVE_DAY_SECONDS", "240"))         # one simulated day
MALFORMED = float(os.getenv("SDI_LIVE_MALFORMED", "0.01"))
KEEP_HOURS = int(os.getenv("SDI_LIVE_KEEP_HOURS", "24"))
SALES_PER_DAY = 500
COLS = ["session_no", "domain", "event_type", "business_key", "sim_ts", "warehouse_id", "medicine_id", "qty_packs", "value_usd", "measure", "status", "created_at"]
S = "mart_serving"
utc = lambda: datetime.now(timezone.utc)  # noqa: E731


class World:
    """Shared state: clock, stock and the arrivals of the plan. Every change happens under one lock."""

    def __init__(self):
        self.lock, self.q, self.stop = threading.RLock(), queue.Queue(maxsize=20_000), threading.Event()
        self.beat: dict[str, dict] = {}
        self.load()

    def load(self) -> None:
        k = pg_query(f"SELECT data_as_of FROM {S}.ent_kpi").data_as_of[0]
        n = int(pg_query("SELECT max(refresh_no) n FROM ops.mart_status WHERE mart = 'enterprise'").n[0])
        old = pg_query("SELECT session_no, refresh_no, sim_now FROM ops.live_state WHERE id = 1")
        resume = len(old) and int(old.refresh_no[0]) == n
        p = pg_query(f"""SELECT warehouse_id w, medicine_id m, generic_name g, greatest(CASE WHEN available_packs = 0 AND stock_status NOT IN ('Stockout','Long stockout') THEN on_hand_packs ELSE available_packs END, 0)::float8 stock,
                                planning_demand::float8 d, reorder_point_packs::float8 rop, unit_value_usd::float8 v FROM {S}.ent_position_plan""")
        a = pg_query(f"""SELECT warehouse_id w, medicine_id m, from_transit_packs t, from_transfer_packs f, transfer_from src, from_open_order_packs o, new_order_packs n, days_until_stock dus, ceil(transit_days)::int tr, lead_time_days::int lt,
                                greatest((open_order_eta::date - snapshot_date::date), 0)::int od, first_lever FROM {S}.ent_action_plan""")
        with self.lock:
            self.refresh, self.session = n, (int(old.session_no[0]) + (0 if resume else 1)) if len(old) else 1
            self.sim0 = pd.Timestamp(k).to_pydatetime() + timedelta(days=1)
            start = pd.Timestamp(old.sim_now[0]).to_pydatetime() if resume else self.sim0
            self.t0, self.base = time.monotonic(), start
            self.pos = {(r.w, r.m): dict(g=r.g, start=r.stock, now=r.stock, inn=0.0, out=0.0, miss=0.0, d=r.d, rop=r.rop, v=r.v, warned=r.stock <= r.rop, frac=0.0) for r in p.itertuples()}
            if resume:
                for r in pg_query("SELECT * FROM ops.live_stock").itertuples():
                    x = self.pos.get((r.warehouse_id, r.medicine_id))
                    if x:
                        x.update(now=float(r.now_packs), inn=float(r.in_packs), out=float(r.out_packs), miss=float(r.missed_packs))
            self.arrivals, self.releases = [], []
            for r in a.itertuples():
                for qty, day, kind, src in ((r.t, max(r.dus, 1), "Delivery", "plant"), (r.f, r.tr, "Transfer", r.src), (r.o, (r.od if r.od == r.od else r.lt) + r.tr, "Delivery", "open order"), (r.n, r.lt + r.tr, "Delivery", "new order")):
                    if qty and qty > 0:
                        at = self.sim0 + timedelta(days=float(day), hours=random.Random(f"{r.w}{r.m}{kind}{src}").uniform(6, 18))
                        if at > start:
                            self.arrivals.append([at, r.w, r.m, float(qty), kind, src, max(at - timedelta(days=float(r.tr)), self.sim0), False])
                            if kind == "Delivery" and src != "plant":
                                self.releases.append((at - timedelta(days=float(r.tr), hours=6), r.m, float(qty), src))
                    if kind == "Transfer" and qty and not resume:            # the donor gives the packs away on the first day
                        for f in pg_query(f"SELECT from_warehouse_id f, transfer_packs q FROM {S}.ent_transfer_plan WHERE to_warehouse_id = %s AND medicine_id = %s", (r.w, r.m)).itertuples():
                            if (f.f, r.m) in self.pos:
                                x = self.pos[(f.f, r.m)]; x["now"] = max(x["now"] - f.q, 0); x["out"] += f.q
            self.arrivals.sort(key=lambda x: x[0]); self.releases = sorted(x for x in self.releases if x[0] > start)
        with pg_conn() as c, c.cursor() as cur:
            if not resume:
                cur.execute("DELETE FROM ops.live_stock")
            cur.execute("""INSERT INTO ops.live_state VALUES (1,%s,%s,%s,%s,now(),now()) ON CONFLICT (id) DO UPDATE SET session_no=EXCLUDED.session_no, refresh_no=EXCLUDED.refresh_no,
                           sim_start=EXCLUDED.sim_start, sim_now=EXCLUDED.sim_now, started_at=now(), updated_at=now()""", (self.session, n, self.sim0, start))
        print(f"live session {self.session}: refresh {n}, simulated time starts at {start:%Y-%m-%d %H:%M}, {len(self.arrivals)} arrivals planned", flush=True)

    def now(self) -> datetime:
        return self.base + timedelta(days=(time.monotonic() - self.t0) / DAY_SECONDS)

    def emit(self, domain, typ, key, at, w=None, m=None, qty=None, usd=None, measure=None, status="OK") -> None:
        self.q.put([self.session, domain, typ, key, at, w, m, qty, usd, measure, status, utc()], timeout=30)

    def sim_sleep(self, hours: float) -> None:
        self.stop.wait(max(hours / 24 * DAY_SECONDS, .02))


# ------------------------------------------------------------------ producers (one thread each)
def manufacturing(w: World):
    n = 0
    while not w.stop.is_set():
        now = w.now()
        with w.lock:
            due = [x for x in w.releases if x[0] <= now]; w.releases = [x for x in w.releases if x[0] > now]
        for at, m, qty, src in due:
            n += 1; w.emit("Manufacturing", "Batch released", f"LIVE-MO-{w.session}-{n:05d}", at, None, m, int(qty), None, None, src)
        w.emit("Manufacturing", "Line running", f"PLANT-{random.randint(1, 4)}", now, measure=round(random.gauss(96.5, 1.1), 1))
        w.sim_sleep(1)
        yield


def shipments(w: World):
    n = 0
    while not w.stop.is_set():
        now = w.now()
        with w.lock:
            leave = [x for x in w.arrivals if not x[7] and x[6] <= now]
            for x in leave:
                x[7] = True
            come = [x for x in w.arrivals if x[0] <= now]; w.arrivals = [x for x in w.arrivals if x[0] > now]
            for at, wh, m, qty, *_ in come:
                p = w.pos[(wh, m)]; p["now"] += qty; p["inn"] += qty; p["warned"] = p["now"] <= p["rop"]
        for at, wh, m, qty, kind, src, dep, _ in leave:
            n += 1; w.emit("Shipments", "Transfer sent" if kind == "Transfer" else "Shipment sent", f"LIVE-SHP-{w.session}-{n:05d}", dep, wh, m, int(qty), None, None, str(src))
        for at, wh, m, qty, kind, src, *_ in come:
            n += 1; w.emit("Shipments", "Transfer arrived" if kind == "Transfer" else "Delivery arrived", f"LIVE-SHP-{w.session}-{n:05d}", at, wh, m, int(qty), qty * w.pos[(wh, m)]["v"], None, str(src))
        w.sim_sleep(.5)
        yield


def warehouse(w: World):
    last, count = w.now(), None
    while not w.stop.is_set():
        now = w.now(); days = max((now - last).total_seconds() / 86400, 0); last, ev = now, []
        with w.lock:
            for (wh, m), p in w.pos.items():
                if p["d"] <= 0:
                    continue
                p["frac"] += p["d"] * days
                if p["frac"] < max(p["d"] / 3, 1):            # about three pick waves a day
                    continue
                want = int(p["frac"]); p["frac"] -= want; got = int(min(want, p["now"])); p["now"] -= got; p["out"] += got; p["miss"] += want - got
                if got:
                    ev.append(("Packs shipped", wh, m, got, got * p["v"], "OK"))
                if p["now"] <= 0 and got:
                    ev.append(("Shelf empty", wh, m, 0, None, "Alert"))
                elif p["now"] <= p["rop"] and not p["warned"]:
                    p["warned"] = True; ev.append(("Reorder point reached", wh, m, int(p["now"]), None, "Warning"))
            slot = (now.date(), now.hour // 6)
            if slot != count:                                  # stock count of every shelf, four times a day
                count = slot; ev += [("Stock count", wh, m, int(p["now"]), p["now"] * p["v"], "Empty" if p["now"] <= 0 else "Low" if p["now"] <= p["rop"] else "OK") for (wh, m), p in w.pos.items()]
        for t, wh, m, q, usd, st in ev:
            w.emit("Warehouse", t, f"{wh}-{m}", now, wh, m, q, usd, None, st)
        w.sim_sleep(1)
        yield


def sales(w: World):
    r = pg_query(f"SELECT medicine_id m, warehouse_id w, unit_value_usd::float8 v, planning_demand::float8 d FROM {S}.ent_position_plan WHERE planning_demand > 0")
    ph = list(pg_query(f"SELECT DISTINCT pharmacy_id FROM {S}.dim_pharmacy WHERE pharmacy_id LIKE 'PHR%%'").pharmacy_id); rows = list(r.itertuples()); weights = [x.d for x in rows]; n = 0
    while not w.stop.is_set():
        now = w.now(); day = .35 + 1.3 * max(math.sin((now.hour + now.minute / 60 - 6) / 24 * 2 * math.pi), 0); x = random.choices(rows, weights)[0]; q = random.choices((1, 2, 3, 4), (70, 20, 7, 3))[0]; n += 1
        w.emit("Sales", "Pharmacy sale", f"LIVE-SALE-{w.session}-{n:07d}", now, x.w, x.m, q, round(q * x.v * 1.32, 2), None, random.choice(ph))
        w.sim_sleep(random.expovariate(SALES_PER_DAY * day) * 24)
        yield


def iot(w: World):
    z = list(pg_query(f"SELECT DISTINCT storage_zone_id z, warehouse_id w FROM {S}.trc_zone_status WHERE has_sensor").itertuples()); hot: dict = {}
    while not w.stop.is_set():
        now = w.now()
        for x in z:
            cold = "COLD" in x.z; lo, hi = (2, 8) if cold else (15, 25)
            if x.z in hot:
                hot[x.z] -= 1; t = hi + random.uniform(.6, 4)
                if hot[x.z] <= 0:
                    del hot[x.z]
            else:
                t = random.gauss((lo + hi) / 2, .75 if cold else 1.2)
                if random.random() < .0006:                    # a cooling problem starts: 2 to 6 hours too warm
                    hot[x.z] = random.randint(2, 6)
            st = "In range" if lo <= t <= hi else "Too warm" if t > hi else "Too cold"
            w.emit("IoT", "Sensor reading" if st == "In range" else "Temperature alarm", x.z, now, x.w, None, None, None, round(t, 1), st)
            w.stop.wait(DAY_SECONDS / 24 / len(z) * .8)
        yield


PRODUCERS = {"Manufacturing": manufacturing, "Shipments": shipments, "Warehouse": warehouse, "Sales": sales, "IoT": iot}


# ------------------------------------------------------------------ writer
def check(e: list) -> None:
    """Schema check of one event: raises ValueError for a malformed one."""
    if not e[3] or not isinstance(e[4], datetime):
        raise ValueError("null key or bad time")
    if e[1] in ("Sales", "Warehouse", "Shipments") and (e[6] is None or not isinstance(e[7], int) or e[7] < 0):
        raise ValueError("medicine or quantity missing")


def writer(w: World):
    while not w.stop.is_set() or not w.q.empty():
        batch, bad, t0 = [], [], time.monotonic()
        while len(batch) < 500 and time.monotonic() - t0 < .8:
            try:
                e = w.q.get(timeout=.2)
            except queue.Empty:
                continue
            if random.random() < MALFORMED:                     # test of the check: a broken event now and then
                e = e[:]; e[3 if random.random() < .5 else 4] = None
            try:
                check(e); batch.append(e)
            except ValueError as exc:
                bad.append((e, str(exc)))
        if batch or bad:
            with pg_conn() as c:
                if batch:
                    f = pd.DataFrame(batch, columns=COLS).astype({"qty_packs": "Int64"}); f["created_at"] = [x.isoformat() for x in f.created_at]
                    pg_copy_df(f, "ops.live_event", COLS, conn=c)
                done, agg = utc(), {}
                for e, k in [(e, 0) for e in batch] + [(e, 1) for e, _ in bad]:
                    a = agg.setdefault((e[11].replace(second=0, microsecond=0), e[1]), [0, 0, 0.0, 0.0]); lat = (done - e[11]).total_seconds() * 1000; a[k] += 1; a[2] += lat; a[3] = max(a[3], lat)
                    if k:
                        w.beat.setdefault(e[1], {}).setdefault("bad", 0); w.beat[e[1]]["bad"] += 1
                with c.cursor() as cur:
                    cur.executemany("""INSERT INTO ops.live_minute VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (minute_ts, domain) DO UPDATE SET events = ops.live_minute.events + EXCLUDED.events, malformed = ops.live_minute.malformed + EXCLUDED.malformed,
                                       avg_latency_ms = (ops.live_minute.avg_latency_ms * (ops.live_minute.events + ops.live_minute.malformed) + EXCLUDED.avg_latency_ms * (EXCLUDED.events + EXCLUDED.malformed)) / (ops.live_minute.events + ops.live_minute.malformed + EXCLUDED.events + EXCLUDED.malformed),
                                       max_latency_ms = greatest(ops.live_minute.max_latency_ms, EXCLUDED.max_latency_ms)""", [(m, d, v[0], v[1], v[2] / (v[0] + v[1]), v[3]) for (m, d), v in agg.items()])
        yield


def status(w: World):
    """Every two seconds: heartbeats, clock and the live stock of every shelf. Once an hour: remove old single events."""
    prune = 0.0
    while not w.stop.is_set():
        with w.lock:
            st = [(wh, m, p["g"], int(p["start"]), int(p["now"]), int(p["inn"]), int(p["out"]), int(p["miss"]), p["d"], int(p["rop"]), p["v"], "Empty" if p["now"] <= 0 else "Below reorder point" if p["now"] <= p["rop"] else "OK") for (wh, m), p in w.pos.items()]
        with pg_conn() as c, c.cursor() as cur:
            cur.executemany("""INSERT INTO ops.live_stock VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now()) ON CONFLICT (warehouse_id, medicine_id) DO UPDATE SET now_packs=EXCLUDED.now_packs, in_packs=EXCLUDED.in_packs,
                               out_packs=EXCLUDED.out_packs, missed_packs=EXCLUDED.missed_packs, status=EXCLUDED.status, updated_at=now()""", st)
            cur.executemany("""INSERT INTO ops.live_thread VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (thread) DO UPDATE SET started_at=EXCLUDED.started_at, last_beat=EXCLUDED.last_beat, events=EXCLUDED.events, malformed=EXCLUDED.malformed,
                               restarts=EXCLUDED.restarts, state=EXCLUDED.state""", [(n, b.get("start"), b.get("last"), b.get("n", 0), b.get("bad", 0), b.get("restarts", 0), b.get("state", "running")) for n, b in list(w.beat.items())])
            cur.execute("UPDATE ops.live_state SET sim_now=%s, updated_at=now() WHERE id=1", (w.now(),))
            if time.monotonic() - prune > 3600:
                prune = time.monotonic(); cur.execute("DELETE FROM ops.live_event WHERE created_at < now() - make_interval(hours => %s)", (KEEP_HOURS,))
        w.stop.wait(2)
        yield


# ------------------------------------------------------------------ supervisor
def main() -> None:
    from sdi import pipeline
    while True:                                                 # wait until the enterprise plan of a refresh exists
        try:
            pipeline.init_infrastructure()
            if pg_query("SELECT count(*) n FROM ops.mart_status WHERE mart = 'enterprise'").n[0] and len(pg_query(f"SELECT 1 FROM {S}.ent_kpi")):
                break
        except Exception as exc:
            print("waiting for the database:", str(exc).splitlines()[0][:120], flush=True)
        time.sleep(10)
    quit_, beat = threading.Event(), {}
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: quit_.set())
    while not quit_.is_set():                                   # one round per refresh: new plan, new clock, new threads
        try:
            run_session(quit_, beat)
        except Exception as exc:
            print("session ended:", str(exc).splitlines()[0][:160], flush=True); quit_.wait(5)


def run_session(quit_: threading.Event, beat: dict) -> None:
    w = World(); w.beat = beat; jobs = {**PRODUCERS, "Writer": writer, "Status": status}; th: dict[str, threading.Thread] = {}

    def loop(name):
        b = w.beat.setdefault(name, {}); b.update(start=utc(), last=utc(), state="running")
        try:
            for _ in jobs[name](w):
                b["last"] = utc(); b["n"] = b.get("n", 0) + 1
                if name == os.getenv("SDI_LIVE_CRASH_TEST") and not b.get("restarts") and b["n"] % 20 == 0:
                    raise RuntimeError("test of the supervisor: this thread crashes on purpose")
        except Exception as exc:
            b["state"] = "crashed"; print(f"thread {name} crashed: {exc}", flush=True)

    def launch(name):
        th[name] = threading.Thread(target=loop, args=(name,), name=name, daemon=True); th[name].start()

    for n in jobs:
        launch(n)
    while not quit_.wait(5):
        for n in jobs:
            if not th[n].is_alive():
                w.beat[n]["restarts"] = w.beat[n].get("restarts", 0) + 1; print(f"restarting thread {n}", flush=True); launch(n)
        try:
            n = pg_query("SELECT max(refresh_no) n FROM ops.mart_status WHERE mart = 'enterprise'").n[0]
            if n is not None and int(n) != w.refresh:           # a refresh was loaded: leave, the next round starts from the new plan
                break
        except Exception as exc:
            print("refresh check failed, trying again:", str(exc).splitlines()[0][:120], flush=True)
    w.stop.set()
    for t in th.values():
        t.join(timeout=10)


def load_to_warehouse(limit: int = 200_000) -> dict:
    """Micro-batch: new live events -> dwh.fact_live_event (used by ent_08_live_operations every 2 minutes)."""
    from sdi.db import duck, duck_run_file
    con = duck()
    try:
        duck_run_file(con, "ddl_enterprise.sql")
        last = con.execute("SELECT coalesce(max(live_event_id), 0) FROM dwh.fact_live_event").fetchone()[0]
        f = pg_query("SELECT live_event_id id, domain, event_type, business_key, sim_ts, warehouse_id, medicine_id, qty_packs, value_usd::float8 value_usd, measure::float8 measure, status, extract(epoch FROM committed_at - created_at)::float8 * 1000 lat FROM ops.live_event WHERE live_event_id > %s ORDER BY 1 LIMIT %s", (int(last), limit))
        if len(f):
            con.register("f", f)
            con.execute("""INSERT INTO dwh.fact_live_event SELECT f.id, CAST(strftime(f.sim_ts, '%Y%m%d') AS INT), hour(f.sim_ts), coalesce(m.medicine_key, -1), coalesce(w.warehouse_key, -1), f.domain, f.event_type, f.business_key, f.sim_ts, f.qty_packs, f.value_usd,
                           f.measure, f.status, f.lat, now() FROM f LEFT JOIN dwh.dim_medicine m ON m.medicine_id = f.medicine_id AND m.is_current LEFT JOIN dwh.dim_warehouse w ON w.warehouse_id = f.warehouse_id""")
            pg_exec("INSERT INTO ops.pipeline_state VALUES ('live_loaded_id', %s) ON CONFLICT (k) DO UPDATE SET v = EXCLUDED.v", (str(int(f.id.max())),))
        return {"new_events": len(f), "total": con.execute("SELECT count(*) FROM dwh.fact_live_event").fetchone()[0]}
    finally:
        con.close()


if __name__ == "__main__":
    main()
