"""Deterministic tools shared by the agents (data access + exact cost/rule calculators).

Every fact comes from instructions_and_data/data. Nothing here invents items:
agents can only reference ids that exist in these files (grounding).
"""
import calendar
import datetime as dt
import json
import os

DOW = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
HERE = os.path.dirname(os.path.abspath(__file__))


def find_repo_root():
    p = HERE
    for _ in range(6):
        if os.path.isdir(os.path.join(p, "instructions_and_data")):
            return p
        p = os.path.dirname(p)
    raise RuntimeError("instructions_and_data not found above " + HERE)


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def tmin(t):
    h, m = t.split(":")
    return int(h) * 60 + int(m)


def fmt(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def d_of(s):
    return dt.date.fromisoformat(s)


def dow(d):
    return DOW[d.weekday()]


def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year
    m += 1
    return dt.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


class World:
    """The travel world (the only source of truth)."""

    def __init__(self, data_dir=None):
        data_dir = data_dir or os.path.join(find_repo_root(), "instructions_and_data", "data")
        self.rules = load_json(os.path.join(data_dir, "rules.json"))
        self.transport = {t["id"]: t for t in load_json(os.path.join(data_dir, "transport.json"))}
        self.hotels = {h["id"]: h for h in load_json(os.path.join(data_dir, "hotels.json"))}
        self.acts = {a["id"]: a for a in load_json(os.path.join(data_dir, "activities.json"))}

    def city_acts(self, city):
        return [a for a in self.acts.values() if a["city"] == city]

    def city_hotels(self, city):
        return [h for h in self.hotels.values() if h["city"] == city]


def hours_for(act, day_code):
    o = act.get("hours_override", {}).get(day_code)
    return (o[0], o[1]) if o else (act["open"], act["close"])


def trip_dates(scn):
    s, e = d_of(scn["trip"]["start_date"]), d_of(scn["trip"]["end_date"])
    return s, e, [s + dt.timedelta(days=k) for k in range((e - s).days + 1)]


def passport_check(world, traveler, dest, end_date):
    """Returns (ok, reason_he, needed_until)."""
    info = world.rules["destinations"][dest]
    pr = info.get("passport")
    exp = d_of(traveler["passport_expires"])
    if not pr:
        return True, "", None
    if pr["type"] == "schengen":
        need = add_months(end_date, pr["min_validity_months_after_departure"])
        if exp < need:
            return (False,
                    f"הדרכון של {traveler['name']} תקף עד {exp.strftime('%d.%m.%Y')}, "
                    f"וב{info['name']} נדרש תוקף עד {need.strftime('%d.%m.%Y')} לפחות (3 חודשים אחרי היציאה)",
                    need)
    elif pr["type"] == "valid_through_stay" and exp < end_date:
        return False, f"הדרכון של {traveler['name']} פג לפני סוף הטיול", end_date
    return True, "", None


def transport_options(world, scn, dest):
    """All (outbound, return) pairs that operate on the trip dates."""
    s, e, _ = trip_dates(scn)
    outs = [t for t in world.transport.values()
            if t["city"] == dest and t["direction"] == "outbound" and dow(s) in t["days"]]
    rets = [t for t in world.transport.values()
            if t["city"] == dest and t["direction"] == "return" and dow(e) in t["days"]]
    return outs, rets


def time_window(world, dest, out, ret):
    """(earliest activity start on day 1, latest activity end on last day), in minutes."""
    info = world.rules["destinations"][dest]
    tm = world.rules["timing"]
    arrive = tmin(out["arrive"]) + info["transfer_min"]
    buf = tm["flight_checkin_buffer_min"] if ret["mode"] == "flight" else tm["bus_buffer_min"]
    leave = tmin(ret["depart"]) - buf - info["transfer_min"]
    return arrive, leave


def _matchings(items):
    if not items:
        yield []
        return
    a = items[0]
    for i in range(1, len(items)):
        rest = items[1:i] + items[i + 1:]
        for m in _matchings(rest):
            yield [[a, items[i]]] + m


def room_layouts(group):
    """Cheapest layouts: as many doubles as possible, one single if odd."""
    if len(group) % 2 == 0:
        yield from _matchings(group)
    else:
        for i, s in enumerate(group):
            rest = group[:i] + group[i + 1:]
            for m in _matchings(rest):
                yield [[s]] + m


def lodging_options(world, scn, dest, travelers):
    """Enumerate every legal (steps-wise) hotel assignment and room layout."""
    s, e, _ = trip_dates(scn)
    n = (e - s).days
    hotels = world.city_hotels(dest)
    ids = [t["id"] for t in travelers]
    tmap = {t["id"]: t for t in travelers}
    allowed = {}
    for t in travelers:
        allowed[t["id"]] = [h for h in hotels
                            if t["max_steps"] is None or h["steps"] <= t["max_steps"]]
        if not allowed[t["id"]]:
            return

    def rec(i, assign):
        if i == len(ids):
            yield dict(assign)
            return
        for h in allowed[ids[i]]:
            assign[ids[i]] = h["id"]
            yield from rec(i + 1, assign)

    def build(assign):
        groups = {}
        for tid, hid in assign.items():
            groups.setdefault(hid, []).append(tid)
        hids = sorted(groups)
        layouts = [list(room_layouts(groups[h])) for h in hids]

        def prod(k):
            if k == len(hids):
                yield []
                return
            for L in layouts[k]:
                for rest in prod(k + 1):
                    yield [(hids[k], L)] + rest
        for combo in prod(0):
            lodging, total, per = [], 0.0, {}
            for hid, rooms in combo:
                h = world.hotels[hid]
                rl = []
                for r in rooms:
                    rt = "single" if len(r) == 1 else "double"
                    price = h["room_price_per_night"][rt] * n
                    total += price
                    for tid in r:
                        per[tid] = price / len(r)
                    rl.append({"room_type": rt, "traveler_ids": list(r)})
                lodging.append({"hotel_id": hid, "check_in": s.isoformat(),
                                "check_out": e.isoformat(), "rooms": rl})
            yield {"lodging": lodging, "total": total, "per_person": per,
                   "hotel_of": dict(assign)}

    for assign in rec(0, {}):
        yield from build(assign)


def price_plan(world, scn, plan):
    """Exact cost per the rules (same arithmetic the official validator uses)."""
    s, e, _ = trip_dates(scn)
    nights = (e - s).days
    dest = plan["destination"]
    info = world.rules["destinations"][dest]
    ids = plan.get("traveler_ids") or [t["id"] for t in scn["travelers"]]
    cost = {i: 0.0 for i in ids}
    cat = {"transport": 0.0, "lodging": 0.0, "activities": 0.0, "documents": 0.0, "local_transport": 0.0}
    for d in plan.get("documents", []):
        fee = world.rules["documents"][d["doc_id"]]["fee_pp_ils"]
        for i in d["traveler_ids"]:
            if i in cost:
                cost[i] += fee
                cat["documents"] += fee
    for tr in plan.get("transport", []):
        p = world.transport[tr["transport_id"]]["price_pp"]
        for i in tr["traveler_ids"]:
            if i in cost:
                cost[i] += p
                cat["transport"] += p
    for lo in plan.get("lodging", []):
        h = world.hotels[lo["hotel_id"]]
        n = (d_of(lo["check_out"]) - d_of(lo["check_in"])).days
        for r in lo["rooms"]:
            price = h["room_price_per_night"][r["room_type"]] * n
            cat["lodging"] += price
            for i in r["traveler_ids"]:
                if i in cost:
                    cost[i] += price / len(r["traveler_ids"])
    for day in plan.get("days", []):
        for it in day["items"]:
            p = world.acts[it["activity_id"]]["price_pp"]
            for i in it["traveler_ids"]:
                if i in cost:
                    cost[i] += p
                    cat["activities"] += p
    lt = info["local_transport_pp_per_day"] * (nights + 1)
    for i in ids:
        cost[i] += lt
        cat["local_transport"] += lt
    return sum(cat.values()), cat, cost
