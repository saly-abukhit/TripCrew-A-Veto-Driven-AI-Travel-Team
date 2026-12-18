"""The four specialist agents. Each one is a pure function of its input message
(JSON in, JSON out) and may only touch the data through tools.py.

Separation of duties (see stage2-team-design/roles.md):
  logistics  - proposes transport + lodging            (may not touch activities)
  itinerary  - proposes the daily activity schedule    (may not touch tickets/rooms)
  budget     - exact accountant, VETO on money         (never changes the plan)
  guard      - rules/accessibility auditor, VETO       (never changes the plan)
"""
import datetime as dt

from .tools import (World, d_of, dow, fmt, hours_for, lodging_options, passport_check,
                    price_plan, time_window, tmin, transport_options, trip_dates)

WISH_TAGS = {"שקט": "quiet", "טבע": "nature", "חיי לילה": "nightlife"}
TIME_VALUE_PER_MIN = 0.7      # ILS per person-minute of usable time (transport choice)
QUIET_HOTEL_BONUS = 800       # utility for a quiet hotel for a traveler who asked for quiet
STAR_VALUE = 60               # utility per star per person-night (comfort)
COST_WEIGHT = 0.4             # lodging money matters, but the Budget agent is the one that enforces limits
SPLIT_PENALTY = 150           # utility lost per extra hotel (keeping the group together)
BASE_VALUE = {"culture": 7, "nature": 8, "relax": 7, "food": 5, "nightlife": 7}
MAX_ITEMS_PER_PERSON_DAY = 3
GAP_MIN = 30

_LODGING_CACHE = {}


def wish_tags(traveler):
    return {WISH_TAGS.get(w, w) for w in traveler.get("wishes", [])}


def cached_lodging(world, scn, dest, travelers):
    key = (dest, tuple(t["id"] for t in travelers), scn["trip"]["start_date"], scn["trip"]["end_date"])
    if key not in _LODGING_CACHE:
        _LODGING_CACHE[key] = list(lodging_options(world, scn, dest, travelers))
    return _LODGING_CACHE[key]


def roommate_bonus(layout_rooms, tmap):
    """Roommate heuristic: never pair a quiet-seeker with a nightlife-seeker; otherwise neutral."""
    total = 0
    for r in layout_rooms:
        if len(r) == 2:
            a, b = (wish_tags(tmap[i]) for i in r)
            if ("quiet" in a and "nightlife" in b) or ("quiet" in b and "nightlife" in a):
                total -= 300
            elif ("quiet" in a and "quiet" in b) or ("nightlife" in a and "nightlife" in b):
                total += 60
    return total


# --------------------------------------------------------------------------- logistics
class LogisticsAgent:
    name = "logistics"

    def __init__(self, world: World):
        self.w = world

    def propose(self, msg):
        """msg: scenario, destination, travelers, hints{total_cap, person_cap, banned_hotels}."""
        scn, dest, trav = msg["scenario"], msg["destination"], msg["travelers"]
        hints = msg.get("hints", {})
        s, e, _ = trip_dates(scn)
        outs, rets = transport_options(self.w, scn, dest)
        n = len(trav)
        banned = hints.get("banned_hotels", {})
        lods = [o for o in cached_lodging(self.w, scn, dest, trav)
                if not any(h in banned.get(t, ()) for t, h in o["hotel_of"].items())]
        tmap = {t["id"]: t for t in trav}
        best = None
        for out in outs:
            for ret in rets:
                arrive, leave = time_window(self.w, dest, out, ret)
                usable = max(0, 1320 - arrive) + max(0, leave - 480)
                tcost_pp = out["price_pp"] + ret["price_pp"]
                tutil = TIME_VALUE_PER_MIN * usable * n - tcost_pp * n
                for lo in lods:
                    total = tcost_pp * n + lo["total"]
                    if hints.get("total_cap") is not None and total > hints["total_cap"]:
                        continue
                    ok = True
                    for tid, cap in (hints.get("person_cap") or {}).items():
                        if tid in lo["per_person"] and tcost_pp + lo["per_person"][tid] > cap:
                            ok = False
                            break
                    if not ok:
                        continue
                    nights = (e - s).days
                    stars = sum(self.w.hotels[h]["stars"] for h in lo["hotel_of"].values())
                    util = tutil - COST_WEIGHT * lo["total"] + STAR_VALUE * stars * nights
                    quiet_hits = 0
                    for t in trav:
                        if "quiet" in wish_tags(t) and self.w.hotels[lo["hotel_of"][t["id"]]]["quiet"]:
                            quiet_hits += 1
                    util += QUIET_HOTEL_BONUS * quiet_hits
                    util -= SPLIT_PENALTY * (len(lo["lodging"]) - 1)
                    util += sum(roommate_bonus([r["traveler_ids"] for r in L["rooms"]], tmap) for L in lo["lodging"])
                    key = (util, -total)
                    if best is None or key > best[0]:
                        best = (key, out, ret, lo, arrive, leave, total, quiet_hits)
        if best is None:
            return {"agent": self.name, "error": "no_option",
                    "detail": "אין שילוב טיסה+לינה שעומד במגבלות שהתקבלו"}
        _, out, ret, lo, arrive, leave, total, quiet_hits = best
        ids = [t["id"] for t in trav]
        return {
            "agent": self.name,
            "transport": [
                {"transport_id": out["id"], "date": s.isoformat(), "traveler_ids": ids},
                {"transport_id": ret["id"], "date": e.isoformat(), "traveler_ids": ids}],
            "lodging": lo["lodging"],
            "meta": {"arrive_min": arrive, "leave_min": leave, "transport_total": (out["price_pp"] + ret["price_pp"]) * n,
                     "lodging_total": lo["total"], "total": total, "quiet_hits": quiet_hits,
                     "split_hotels": len(lo["lodging"])},
            "summary": (f"{out['name']} הלוך ו{ret['name']} חזור; "
                        + ", ".join(f"{self.w.hotels[l['hotel_id']]['name'].split(' - ')[0]}" for l in lo["lodging"])),
        }


# --------------------------------------------------------------------------- itinerary
class ItineraryAgent:
    name = "itinerary"

    def __init__(self, world: World, llm=None):
        self.w = world
        self.llm = llm            # optional trip_team.llm client; the output is never trusted blindly
        self.last_source = "rules"

    @staticmethod
    def value(t, a):
        tags = wish_tags(t)
        v = BASE_VALUE.get(a["category"], 5)
        if "nature" in tags and a["category"] == "nature":
            v += 6
        if "quiet" in tags:
            if a["quiet"]:
                v += 3
            if a["category"] == "nightlife":
                return -1
        if "nightlife" in tags and a["category"] == "nightlife":
            v += 9
        return v

    def _starts(self, a, day_code, lo, hi):
        o, c = hours_for(a, day_code)
        o, c = tmin(o), tmin(c)
        lo2, hi2 = max(o, lo), min(c, hi)
        dur = a["duration_min"]
        if lo2 + dur > hi2:
            return []
        if a["category"] == "food":
            res = [s for s in (750, 780, 810, 720) if s >= lo2 and s + dur <= hi2]
            res += [s for s in (1140, 1170, 1110, 1080) if s >= lo2 and s + dur <= hi2]
            return res
        if a["category"] == "nightlife" or "יציאה אחת" in a.get("notes", ""):
            return [o] if o >= lo and o + dur <= hi2 else []
        s0 = ((lo2 + 29) // 30) * 30
        return list(range(s0, hi2 - dur + 1, 30))

    def propose(self, msg):
        """msg: scenario, destination, travelers, window{arrive_min, leave_min}, hints{bans, ban_global, cap_total, pcaps}."""
        self.last_source = "rules"
        if self.llm is not None and not msg.get("force_rules"):
            out = self._propose_llm(msg)
            if out is not None:
                self.last_source = "llm"
                return out
            self.last_source = "rules-fallback"
        return self._propose_rules(msg)

    def _propose_llm(self, msg):
        from .llm import ITINERARY_SYSTEM, extract_json, itinerary_prompt
        scn, dest, trav = msg["scenario"], msg["destination"], msg["travelers"]
        try:
            catalog = [{k: a[k] for k in ("id", "name", "category", "price_pp", "duration_min", "days", "open", "close",
                                          "hours_override", "quiet", "notes")} for a in self.w.city_acts(dest)]
            raw = self.llm.complete(ITINERARY_SYSTEM, itinerary_prompt(msg, catalog))
            data = extract_json(raw)
            s, e, dates = trip_dates(scn)
            ids = {t["id"] for t in trav}
            days = []
            for d in data["days"]:
                items = []
                for it in d["items"]:
                    if it["activity_id"] not in self.w.acts:
                        return None                       # hallucinated id: reject the whole proposal
                    tmin(it["start"]), tmin(it["end"])      # must parse
                    if not it["traveler_ids"] or any(t not in ids for t in it["traveler_ids"]):
                        return None
                    items.append({k: it[k] for k in ("activity_id", "start", "end", "traveler_ids")})
                d_of(d["date"])
                items.sort(key=lambda x: x["start"])
                days.append({"date": d["date"], "items": items})
            if {d["date"] for d in days} != {x.isoformat() for x in dates}:
                return None
            days.sort(key=lambda d: d["date"])
            cost = sum(self.w.acts[i["activity_id"]]["price_pp"] * len(i["traveler_ids"]) for d in days for i in d["items"])
            tm = {t["id"]: t for t in trav}
            value = sum(self.value(tm[t], self.w.acts[i["activity_id"]]) for d in days for i in d["items"] for t in i["traveler_ids"])
            return {"agent": self.name, "days": days, "meta": {"value": value, "activities_cost": cost,
                    "items": sum(len(d["items"]) for d in days)},
                    "summary": f"{sum(len(d['items']) for d in days)} פעילויות (הצעת מודל שפה, כפופה לוטו)"}
        except Exception:                                 # network, parsing, schema: fall back, never crash
            return None

    def _propose_rules(self, msg):
        scn, dest, trav = msg["scenario"], msg["destination"], msg["travelers"]
        hints = msg.get("hints", {})
        arrive, leave = msg["window"]["arrive_min"], msg["window"]["leave_min"]
        bans = {tuple(b) for b in hints.get("bans", [])}
        ban_global = set(hints.get("ban_global", []))
        cap_total = hints.get("cap_total")
        pcaps = hints.get("pcaps")
        s, e, dates = trip_dates(scn)
        acts = sorted(self.w.city_acts(dest), key=lambda a: a["id"])
        taken, busy, count, meal, today = {}, {}, {}, set(), set()
        spent, pspent = 0.0, {t["id"]: 0.0 for t in trav}
        days, total_value = [], 0
        optimistic = cap_total is None and pcaps is None
        for date in dates:
            code = dow(date)
            lo = arrive if date == s else 480
            hi = leave if date == e else 1410
            items = []
            day_filled = False                       # has this day got a real (non-meal, non-night) daytime activity yet?
            for _ in range(6):
                best = None
                for a in acts:
                    if a["id"] in ban_global or code not in a["days"]:
                        continue
                    for st in self._starts(a, code, lo, hi):
                        en = st + a["duration_min"]
                        P, val = [], 0
                        for t in trav:
                            tid = t["id"]
                            v = self.value(t, a)
                            if v <= 0 or (a["id"], tid) in bans:
                                continue
                            times = taken.get((tid, a["id"]), 0)
                            if a["category"] != "food" and (times >= 3 or (tid, date, a["id"]) in today):
                                continue
                            if times:
                                v = v * (0.5 ** times)   # every repeat is worth half of the previous one
                            if a["category"] == "food" and (tid, date) in meal:
                                continue
                            if count.get((tid, date), 0) >= MAX_ITEMS_PER_PERSON_DAY:
                                continue
                            if any(st < be + GAP_MIN and bs < en + GAP_MIN for bs, be in busy.get((tid, date), [])):
                                continue
                            if pcaps is not None and tid in pcaps and pspent[tid] + a["price_pp"] > pcaps[tid]:
                                continue
                            P.append(tid)
                            val += v
                        if len(P) < 2:
                            continue
                        cost = a["price_pp"] * len(P)
                        if cap_total is not None and spent + cost > cap_total:
                            continue
                        key = val if optimistic else val / (cost + 40.0)
                        if not day_filled and st < 1020 and a["category"] not in ("food", "nightlife"):
                            key *= 1.6                # nobody should spend a whole day with nothing to do
                        cand = (key, -st, a["id"])
                        if best is None or cand > best[0]:
                            best = (cand, a, st, en, P, val, cost)
                        break  # first feasible start per activity (earliest / preferred)
                if best is None:
                    break
                _, a, st, en, P, val, cost = best
                spent += cost
                total_value += val
                for tid in P:
                    pspent[tid] += a["price_pp"]
                    busy.setdefault((tid, date), []).append((st, en))
                    count[(tid, date)] = count.get((tid, date), 0) + 1
                    if a["category"] == "food":
                        meal.add((tid, date))
                    else:
                        taken[(tid, a["id"])] = taken.get((tid, a["id"]), 0) + 1
                        today.add((tid, date, a["id"]))
                if st < 1020 and a["category"] not in ("food", "nightlife"):
                    day_filled = True
                items.append({"activity_id": a["id"], "start": fmt(st), "end": fmt(en), "traveler_ids": P})
            items.sort(key=lambda it: it["start"])
            days.append({"date": date.isoformat(), "items": items})
        n_items = sum(len(d["items"]) for d in days)
        return {"agent": self.name, "days": days,
                "meta": {"value": total_value, "activities_cost": spent, "items": n_items},
                "summary": f"{n_items} פעילויות ב-{len(days)} ימים"}


# --------------------------------------------------------------------------- budget
class BudgetAgent:
    name = "budget"
    RESERVE_FRAC = 0.10

    def __init__(self, world: World):
        self.w = world

    def _fixed_extras(self, scn, dest):
        s, e, _ = trip_dates(scn)
        info = self.w.rules["destinations"][dest]
        local = info["local_transport_pp_per_day"] * ((e - s).days + 1)
        docs = sum(self.w.rules["documents"][d]["fee_pp_ils"] for d in info["documents"])
        return local, docs

    def estimate(self, msg):
        """Cheapest legal fixed cost (transport+lodging+docs+local) that respects group and personal caps."""
        scn, dest, trav = msg["scenario"], msg["destination"], msg["travelers"]
        relax = set(msg.get("relax", []))
        limit = None if "budget" in relax else scn["group_budget_ils"]
        caps = {} if "budget" in relax else {t["id"]: t["personal_budget_ils"] for t in trav if t["personal_budget_ils"]}
        outs, rets = transport_options(self.w, scn, dest)
        local, docs = self._fixed_extras(scn, dest)
        n = len(trav)
        lods = cached_lodging(self.w, scn, dest, trav)
        best, best_unconstrained = None, None
        for out in outs:
            for ret in rets:
                tpp = out["price_pp"] + ret["price_pp"]
                for lo in lods:
                    total = tpp * n + lo["total"] + (local + docs) * n
                    if best_unconstrained is None or total < best_unconstrained[0]:
                        best_unconstrained = (total, tpp, lo)
                    if limit is not None and total > limit:
                        continue
                    if any(tpp + lo["per_person"][tid] + local + docs > c for tid, c in caps.items() if tid in lo["per_person"]):
                        continue
                    if best is None or total < best[0]:
                        best = (total, tpp, lo)
        if best_unconstrained is None:
            return {"agent": self.name, "feasible": False, "reason": "אין לינה חוקית (מדרגות) ביעד",
                    "min_total": None}
        total_u = best_unconstrained[0]
        if best is None:
            who = ""
            reasons = []
            if limit is not None and total_u > limit:
                reasons.append(f"העלות הנמוכה ביותר שמצאנו ללא פעילויות היא {round(total_u):,} ₪ והתקציב הוא {limit:,} ₪")
            for tid, c in caps.items():
                mn = min(tpp_ + lo["per_person"][tid] + local + docs
                         for out in outs for ret in rets for tpp_ in [out["price_pp"] + ret["price_pp"]]
                         for lo in lods if tid in lo["per_person"])
                if mn > c:
                    nm = next(t["name"] for t in trav if t["id"] == tid)
                    reasons.append(f"התקרה האישית של {nm} היא {c:,} ₪ והעלות הנמוכה ביותר שלו/ה {round(mn):,} ₪")
            return {"agent": self.name, "feasible": False, "min_total": round(total_u),
                    "reason": "; ".join(reasons) or "אין שילוב שעומד בתקציב"}
        total, tpp, lo = best
        reserve = 0.0
        if limit is not None:
            reserve = min(self.RESERVE_FRAC * limit, max(0.0, limit - total))
        preserve = {}
        for tid, c in caps.items():
            fixed = tpp + lo["per_person"][tid] + local + docs
            preserve[tid] = min(self.RESERVE_FRAC * c, max(0.0, c - fixed))
        return {"agent": self.name, "feasible": True, "min_total": round(total),
                "min_unconstrained": round(total_u), "local_total": local * n, "docs_total": docs * n,
                "local_pp": local, "docs_pp": docs, "limit": limit, "caps": caps,
                "reserve": reserve, "reserve_pp": preserve,
                "summary": f"אומדן מינימום קבוע (טיסות+לינה+מסמכים) {round(total):,} ₪ מתוך {limit if limit else 'ללא הגבלה'}"}

    def caps(self, msg):
        """Remaining money for activities given a plan whose days are still empty."""
        scn, plan, est = msg["scenario"], msg["plan"], msg["estimate"]
        total, cat, per = price_plan(self.w, scn, dict(plan, days=[]))
        trav = {t["id"]: t for t in scn["travelers"]}
        limit = est["limit"]
        cap_total = None if limit is None else max(0.0, limit - total)
        pcaps = {tid: max(0.0, c - per[tid]) for tid, c in est["caps"].items() if tid in per} or None
        return {"cap_total": cap_total, "pcaps": pcaps}

    def review(self, msg):
        """msg: scenario, plan, estimate (from estimate()), relax."""
        scn, plan, est = msg["scenario"], msg["plan"], msg["estimate"]
        relax = set(msg.get("relax", []))
        total, cat, per = price_plan(self.w, scn, plan)
        trav = {t["id"]: t for t in scn["travelers"]}
        limit = msg.get("soft_cap") if msg.get("soft_cap") is not None else (None if "budget" in relax else scn["group_budget_ils"])
        caps = {} if "budget" in relax else {tid: trav[tid]["personal_budget_ils"] for tid in per if trav[tid]["personal_budget_ils"]}
        problems = []
        if limit is not None and total > limit + 0.5:
            problems.append(f"העלות {round(total):,} ₪ חורגת מהתקציב {round(limit):,} ₪ ב-{round(total - limit):,} ₪")
        for tid, c in caps.items():
            if per[tid] > c + 0.5:
                problems.append(f"{trav[tid]['name']}: העלות האישית {round(per[tid]):,} ₪ חורגת מהתקרה {c:,} ₪")
        out = {"agent": self.name, "total": round(total), "by_category": {k: round(v) for k, v in cat.items()},
               "per_traveler": {k: round(v) for k, v in per.items()}}
        if not problems:
            out.update(verdict="approve", summary=f"סה\"כ {round(total):,} ₪" + (f" מתוך {round(limit):,}" if limit else ""))
            return out
        fixed = cat["transport"] + cat["lodging"] + cat["documents"] + cat["local_transport"]
        remedy = {}
        # personal fixed cost = everything except activities
        act_pp = {tid: 0.0 for tid in per}
        for d in plan["days"]:
            for it in d["items"]:
                for tid in it["traveler_ids"]:
                    act_pp[tid] += self.w.acts[it["activity_id"]]["price_pp"]
        pfixed = {tid: per[tid] - act_pp[tid] for tid in per}
        if limit is not None:
            reserve = est["reserve"]
            if fixed > limit - reserve + 0.5:
                remedy["logistics_total_cap"] = limit - est["local_total"] - est["docs_total"] - reserve
            remedy["activities_cap_total"] = max(0.0, limit - fixed)
        pc, pl = {}, {}
        for tid, c in caps.items():
            r = est["reserve_pp"].get(tid, 0.0)
            if pfixed[tid] > c - r + 0.5:
                pl[tid] = c - est["local_pp"] - est["docs_pp"] - r
            pc[tid] = max(0.0, c - pfixed[tid])
        if pl:
            remedy["logistics_person_cap"] = pl
        if pc:
            remedy["activities_person_cap"] = pc
        out.update(verdict="veto", problems=problems, remedy=remedy, summary="; ".join(problems))
        return out


# --------------------------------------------------------------------------- guard
class GuardAgent:
    name = "guard"

    def __init__(self, world: World):
        self.w = world

    def screen(self, msg):
        """Destination-level gate: passports, entry documents, abroad_only."""
        scn, dest, trav = msg["scenario"], msg["destination"], msg["travelers"]
        relax = set(msg.get("relax", []))
        info = self.w.rules["destinations"][dest]
        _, e, _ = trip_dates(scn)
        blocked, reasons = {}, []
        if scn.get("abroad_only") and not info["abroad"] and "abroad_only" not in relax:
            reasons.append(f"ההנהלה דורשת יעד בחו\"ל, ו{info['name']} בארץ")
        if "passport" not in relax:
            for t in trav:
                ok, why, _ = passport_check(self.w, t, dest, e)
                if not ok:
                    blocked[t["id"]] = why
                    reasons.append(why)
        docs = [{"doc_id": d, "traveler_ids": [t["id"] for t in trav]} for d in info["documents"]]
        return {"agent": self.name, "verdict": "approve" if not reasons else "veto", "blocked": blocked,
                "reasons": reasons, "documents": docs,
                "summary": ("; ".join(reasons) if reasons else "דרכונים ומסמכים תקינים")}

    def review(self, msg):
        """Full audit of a draft plan against every hard rule. Never edits the plan."""
        scn, plan = msg["scenario"], msg["plan"]
        relax = set(msg.get("relax", []))
        W = self.w
        s, e, dates = trip_dates(scn)
        dest = plan["destination"]
        info = W.rules["destinations"][dest]
        ids = plan.get("traveler_ids") or [t["id"] for t in scn["travelers"]]
        tmap = {t["id"]: t for t in scn["travelers"]}
        v = []  # violations: {kind, target, traveler, item, text}

        def add(kind, target, text, traveler=None, item=None):
            if any(x["kind"] == kind and x["traveler"] == traveler and x["item"] == item and x["text"] == text for x in v):
                return
            v.append({"kind": kind, "target": target, "traveler": traveler, "item": item, "text": text})

        seen = {}
        arrive, leave = {}, {}
        for tr in plan["transport"]:
            t = W.transport.get(tr["transport_id"])
            if not t or t["city"] != dest:
                add("grounding", "logistics", f"תחבורה לא תקפה {tr['transport_id']}")
                continue
            date = d_of(tr["date"])
            if dow(date) not in t["days"]:
                add("closed", "logistics", f"{t['id']} לא פועל ביום {W.rules['days'][dow(date)]}")
            for i in tr["traveler_ids"]:
                seen.setdefault((i, t["direction"]), []).append(t["id"])
                if t["direction"] == "outbound":
                    arrive[i] = tmin(t["arrive"]) + info["transfer_min"]
                else:
                    buf = W.rules["timing"]["flight_checkin_buffer_min"] if t["mode"] == "flight" else W.rules["timing"]["bus_buffer_min"]
                    leave[i] = tmin(t["depart"]) - buf - info["transfer_min"]
        for i in ids:
            for dr in ("outbound", "return"):
                if len(seen.get((i, dr), [])) != 1:
                    add("tickets", "logistics", f"ל{tmap[i]['name']} אין בדיוק כרטיס {dr} אחד", i)
        bed = {}
        for lo in plan["lodging"]:
            h = W.hotels.get(lo["hotel_id"])
            if not h or h["city"] != dest:
                add("grounding", "logistics", f"מלון לא תקף {lo['hotel_id']}")
                continue
            n = (d_of(lo["check_out"]) - d_of(lo["check_in"])).days
            for r in lo["rooms"]:
                if len(r["traveler_ids"]) > W.rules["room_types"][r["room_type"]]:
                    add("room", "logistics", f"חדר {r['room_type']} עמוס מדי ב-{h['id']}")
                for i in r["traveler_ids"]:
                    mx = tmap[i]["max_steps"]
                    if mx is not None and h["steps"] > mx:
                        add("steps_hotel", "logistics", f"{tmap[i]['name']}: {h['name']} דורש {h['steps']} מדרגות (מקסימום {mx})", i, h["id"])
                    for k in range(n):
                        night = d_of(lo["check_in"]) + dt.timedelta(days=k)
                        bed[(i, night)] = bed.get((i, night), 0) + 1
        for i in ids:
            for k in range((e - s).days):
                d = s + dt.timedelta(days=k)
                if bed.get((i, d), 0) != 1:
                    add("bed", "logistics", f"ל{tmap[i]['name']} אין בדיוק מיטה אחת בלילה של {d}", i)
        busy = {}
        for day in plan["days"]:
            date = d_of(day["date"])
            for it in day["items"]:
                a = W.acts.get(it["activity_id"])
                if not a or a["city"] != dest:
                    add("grounding", "itinerary", f"פעילות לא תקפה {it['activity_id']}")
                    continue
                if dow(date) not in a["days"]:
                    add("closed", "itinerary", f"{a['name']} סגורה ביום {W.rules['days'][dow(date)]}", None, a["id"])
                    continue
                o, c = hours_for(a, dow(date))
                st, en = tmin(it["start"]), tmin(it["end"])
                if st < tmin(o) or en > tmin(c) or en - st < a["duration_min"]:
                    add("hours", "itinerary", f"{a['name']}: שעות {it['start']}-{it['end']} לא מתאימות ({o}-{c}, {a['duration_min']} דק')", None, a["id"])
                for i in it["traveler_ids"]:
                    t = tmap[i]
                    if t["max_steps"] is not None and a["steps"] > t["max_steps"]:
                        add("steps_act", "itinerary", f"{t['name']}: {a['name']} דורש {a['steps']} מדרגות (מקסימום {t['max_steps']})", i, a["id"])
                    if t["dietary"] == "vegetarian" and a["category"] == "food" and not a["vegetarian_ok"]:
                        add("diet", "itinerary", f"{t['name']} צמחוני ו{a['name']} לא מתאימה", i, a["id"])
                    if date == s and i in arrive and st < arrive[i]:
                        add("timing", "itinerary", f"{t['name']} מגיע רק ב-{fmt(arrive[i])} ו{a['name']} מתחילה ב-{it['start']}", i, a["id"])
                    if date == e and i in leave and en > leave[i]:
                        add("timing", "itinerary", f"{t['name']} חייב לצאת ב-{fmt(leave[i])} ו{a['name']} נגמרת ב-{it['end']}", i, a["id"])
                    for bs, be in busy.get((i, date), []):
                        if st < be and bs < en:
                            add("overlap", "itinerary", f"{t['name']} בשתי פעילויות חופפות ב-{date}", i, a["id"])
                    busy.setdefault((i, date), []).append((st, en))
        have = {}
        for d in plan.get("documents", []):
            have.setdefault(d["doc_id"], set()).update(d["traveler_ids"])
        for need in info["documents"]:
            lack = [tmap[i]["name"] for i in ids if i not in have.get(need, set())]
            if lack:
                add("documents", "travel_agent", "חסר " + W.rules["documents"][need]["name"] + " עבור " + ", ".join(lack))
        if v:
            return {"agent": self.name, "verdict": "veto", "violations": v,
                    "summary": "; ".join(dict.fromkeys(x["text"] for x in v))}
        return {"agent": self.name, "verdict": "approve", "violations": [],
                "summary": "מדרגות, תזונה, שעות פתיחה, חפיפות, זמני הגעה, כרטיסים ומיטות: הכול תקין"}
