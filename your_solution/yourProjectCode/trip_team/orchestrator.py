"""travel_agent: the orchestrator.

It is the ONLY component that talks to the specialists. Specialists never message each
other; every proposal / veto / revision flows through here and is written to the trace.
"""
import copy

from .agents import BudgetAgent, GuardAgent, ItineraryAgent, LogisticsAgent, wish_tags
from .tools import World, fmt, trip_dates

MAX_ROUNDS = 3
ALT_ORDER = ["budget", "abroad_only", "everyone_travels", "passport"]
HE_DAYS = {"sun": "ראשון", "mon": "שני", "tue": "שלישי", "wed": "רביעי", "thu": "חמישי", "fri": "שישי", "sat": "שבת"}


class Trace:
    def __init__(self):
        self.events = []

    def log(self, agent, action, summary, rnd, dest=None):
        e = {"step": len(self.events) + 1, "agent": agent, "action": action, "summary": summary, "round": rnd}
        if dest:
            e["destination"] = dest
        self.events.append(e)


def shekel(x):
    return f"{round(x):,} ₪"


class TravelAgent:
    name = "travel_agent"

    def __init__(self, world=None, llm=None):
        self.w = world or World()
        self.logistics = LogisticsAgent(self.w)
        self.itinerary = ItineraryAgent(self.w, llm=llm)
        self.budget = BudgetAgent(self.w)
        self.guard = GuardAgent(self.w)

    # ------------------------------------------------------------------ public API
    def run(self, scn):
        tr = Trace()
        dests = scn["destinations_allowed"]
        names = {d: self.w.rules["destinations"][d]["name"] for d in dests}
        tr.log(self.name, "propose",
               f"פותח משימה ל-{len(scn['travelers'])} מטיילים, תקציב {shekel(scn['group_budget_ils'])}"
               f"{', יעד בחו\"ל בלבד' if scn.get('abroad_only') else ''}; בודק את היעדים {', '.join(names.values())}", 1)
        results = {d: self.attempt(scn, d, set(), tr) for d in dests}
        ok = {d: r for d, r in results.items() if r["ok"]}
        if ok:
            best = max(ok, key=lambda d: ok[d]["score"])
            r = ok[best]
            others = "; ".join(f"{names[d]} (ציון {ok[d]['score']:.0f}, {shekel(ok[d]['cost'])})" for d in ok if d != best)
            failed = "; ".join(f"{names[d]}: {results[d]['why']}" for d in results if not results[d]["ok"])
            tr.log(self.name, "approve",
                   f"התוכנית מוכנה: {names[best]}, {shekel(r['cost'])} (ציון {r['score']:.0f})"
                   + (f". נבחרה על פני {others}" if others else ". היעד היחיד שעומד בכל האילוצים")
                   + (f". נפסלו: {failed}" if failed else ""), r["rounds"], best)
            plan = r["plan"]
            plan["tradeoffs"] = self.tradeoffs(scn, r, results)
            return self.finish(scn, plan), tr.events
        # --- nothing satisfies every constraint: stop and ask the human
        why = "; ".join(f"{names[d]}: {results[d]['why']}" for d in results)
        tr.log(self.name, "escalate",
               f"אף יעד לא עומד בכל האילוצים ({why}). לא ממציא פתרון: בונה חלופות מלאות שמשחררות אילוץ אחד ופונה לנועה", MAX_ROUNDS)
        plan = self.infeasible(scn, results, tr)
        return plan, tr.events

    # ------------------------------------------------------------------ one destination
    def attempt(self, scn, dest, relax, tr, label=""):
        info = self.w.rules["destinations"][dest]
        name = info["name"]
        trav = scn["travelers"]
        scr = self.guard.screen({"scenario": scn, "destination": dest, "travelers": trav, "relax": sorted(relax)})
        if scr["verdict"] == "veto" and "everyone_travels" in relax and scr["blocked"]:
            trav = [t for t in trav if t["id"] not in scr["blocked"]]
            left = [t["name"] for t in scn["travelers"] if t["id"] in scr["blocked"]]
            tr.log("travel_agent", "revise", f"{label}{name}: מוריד מהרשימה את {', '.join(left)} ומבקש בדיקה חוזרת", 1, dest)
            scr = self.guard.screen({"scenario": scn, "destination": dest, "travelers": trav, "relax": sorted(relax)})
            if len(trav) < 3:
                scr = dict(scr, verdict="veto", reasons=["נשארו פחות מ-3 מטיילים"])
        tr.log("guard", "veto" if scr["verdict"] == "veto" else "approve", f"{label}{name}: {scr['summary']}", 1, dest)
        if scr["verdict"] == "veto":
            return {"ok": False, "why": "; ".join(scr["reasons"])}
        # budget scenario (soft cap when the budget constraint is being relaxed)
        bscn = scn
        est = self.budget.estimate({"scenario": scn, "destination": dest, "travelers": trav, "relax": sorted(relax)})
        if "budget" in relax and est.get("min_total"):
            soft = -(-int(est["min_total"] * 1.12) // 100) * 100
            bscn = copy.deepcopy(scn)
            bscn["group_budget_ils"] = soft
            for t in bscn["travelers"]:
                t["personal_budget_ils"] = None
            est = self.budget.estimate({"scenario": bscn, "destination": dest, "travelers": trav, "relax": []})
        if not est["feasible"]:
            tr.log("budget", "veto", f"{label}{name}: {est['reason']}", 1, dest)
            return {"ok": False, "why": est["reason"], "min_total": est.get("min_total")}
        tr.log("budget", "approve", f"{label}{name}: {est['summary']}", 1, dest)
        return self.negotiate(scn, bscn, dest, trav, est, scr, relax, tr, label)

    def negotiate(self, scn, bscn, dest, trav, est, scr, relax, tr, label):
        name = self.w.rules["destinations"][dest]["name"]
        hintsL = {"banned_hotels": {}}
        hintsI = {"bans": [], "ban_global": []}
        history = []                       # all vetoes (for tradeoffs)
        L = I = None
        needL = needI = True
        budget_aware = False
        for rnd in range(1, MAX_ROUNDS + 1):
            verb = "propose" if rnd == 1 else "revise"
            if needL:
                L = self.logistics.propose({"scenario": scn, "destination": dest, "travelers": trav, "hints": hintsL})
                if "error" in L:
                    tr.log("logistics", "veto", f"{label}{name}: {L['detail']}", rnd, dest)
                    return {"ok": False, "why": L["detail"]}
                tr.log("logistics", verb, f"{label}{name}: {L['summary']} ({shekel(L['meta']['total'])})", rnd, dest)
                needI = True
            if needI:
                if budget_aware or self.itinerary.llm is not None:   # a model is always told the money left
                    skeleton = self.skeleton(scn, dest, trav, L, scr)
                    c = self.budget.caps({"scenario": bscn, "plan": skeleton, "estimate": est})
                    hintsI["cap_total"], hintsI["pcaps"] = c["cap_total"], c["pcaps"]
                I = self.itinerary.propose({"scenario": scn, "destination": dest, "travelers": trav,
                                            "window": {"arrive_min": L["meta"]["arrive_min"], "leave_min": L["meta"]["leave_min"]},
                                            "hints": hintsI, "force_rules": rnd == MAX_ROUNDS})
                src = {"llm": " [מודל שפה]", "rules-fallback": " [הצעת המודל נדחתה, סוכן הכללים החליף]"}.get(self.itinerary.last_source, "")
                tr.log("itinerary", verb, f"{label}{name}: {I['summary']}{src}"
                       + (f", עם תקרת פעילויות {shekel(hintsI['cap_total'])}" if hintsI.get("cap_total") is not None else "")
                       + (", בלי הפריטים שנפסלו" if hintsI["bans"] or hintsI["ban_global"] else ""), rnd, dest)
            plan = self.assemble(scn, dest, trav, L, I, scr)
            B = self.budget.review({"scenario": bscn, "plan": plan, "estimate": est, "relax": []})
            G = self.guard.review({"scenario": scn, "plan": plan, "relax": sorted(relax)})
            tr.log("budget", B["verdict"], f"{label}{name}: {B['summary']}", rnd, dest)
            tr.log("guard", G["verdict"], f"{label}{name}: {G['summary']}", rnd, dest)
            if B["verdict"] == "approve" and G["verdict"] == "approve":
                score = (20 * I["meta"]["value"] + 500 * L["meta"]["quiet_hits"]
                         - 150 * (L["meta"]["split_hotels"] - 1) - 0.3 * B["total"])
                plan["budget"] = {"total": B["total"], "by_category": B["by_category"]}
                return {"ok": True, "plan": plan, "score": score, "cost": B["total"], "rounds": rnd, "history": history,
                        "per_traveler": B["per_traveler"], "L": L, "I": I, "trav": trav, "dest": dest}
            if rnd == MAX_ROUNDS:
                break
            history.append({"round": rnd, "budget": B, "guard": G})
            needL = needI = False
            notes = []
            for v in G["violations"]:
                k = v["kind"]
                if k == "steps_hotel":
                    hintsL["banned_hotels"].setdefault(v["traveler"], set()).add(v["item"])
                    needL = True
                elif k == "steps_act":
                    if [v["item"], v["traveler"]] not in hintsI["bans"]:
                        hintsI["bans"].append([v["item"], v["traveler"]])
                    needI = True
                elif k == "diet":
                    if v["item"] not in hintsI["ban_global"]:
                        hintsI["ban_global"].append(v["item"])
                    needI = True
                else:
                    needI = needL = True
            if B["verdict"] == "veto":
                rem = B["remedy"]
                if "logistics_total_cap" in rem:
                    hintsL["total_cap"] = rem["logistics_total_cap"]
                    needL = True
                if "logistics_person_cap" in rem:
                    hintsL["person_cap"] = rem["logistics_person_cap"]
                    needL = True
                budget_aware = True
                needI = True
            who = [a for a, f in (("logistics", needL), ("itinerary", needI)) if f]
            tr.log("travel_agent", "revise",
                   f"{label}{name}: מחזיר לתיקון ({' + '.join(who)}) בעקבות הפסילות; סבב {rnd + 1} מתוך {MAX_ROUNDS}", rnd + 1, dest)
        tr.log("travel_agent", "escalate", f"{label}{name}: אין הסכמה אחרי {MAX_ROUNDS} סבבים", MAX_ROUNDS, dest)
        return {"ok": False, "why": f"אין הסכמה בין הסוכנים אחרי {MAX_ROUNDS} סבבים"}

    # ------------------------------------------------------------------ assembly helpers
    def skeleton(self, scn, dest, trav, L, scr):
        return {"destination": dest, "traveler_ids": [t["id"] for t in trav], "transport": L["transport"],
                "lodging": L["lodging"], "days": [], "documents": scr["documents"]}

    def assemble(self, scn, dest, trav, L, I, scr):
        plan = {"scenario_id": scn["scenario_id"], "status": "feasible", "destination": dest}
        if len(trav) != len(scn["travelers"]):
            plan["traveler_ids"] = [t["id"] for t in trav]
        plan.update(transport=L["transport"], lodging=L["lodging"], days=I["days"], documents=scr["documents"])
        return plan

    def finish(self, scn, plan):
        order = ["scenario_id", "status", "destination", "traveler_ids", "transport", "lodging", "days",
                 "documents", "budget", "tradeoffs"]
        return {k: plan[k] for k in order if k in plan}

    @staticmethod
    def nm(a):
        return "\u05f4" + a["name"].replace('"', "'") + "\u05f4"

    # ------------------------------------------------------------------ tradeoffs
    def tradeoffs(self, scn, r, results):
        W = self.w
        plan, trav = r["plan"], r["trav"]
        tmap = {t["id"]: t for t in trav}
        out = []
        in_plan = {}
        for d in plan["days"]:
            for it in d["items"]:
                in_plan.setdefault(it["activity_id"], set()).update(it["traveler_ids"])
        seen = set()
        for h in r["history"]:
            for v in h["guard"]["violations"]:
                key = (v["kind"], v["traveler"], v["item"])
                if key in seen:
                    continue
                seen.add(key)
                if v["kind"] == "steps_act":
                    a = W.acts[v["item"]]
                    t = tmap[v["traveler"]]
                    stayed = [tmap[i]["name"] for i in sorted(in_plan.get(a["id"], [])) if i != t["id"]]
                    out.append({"traveler_id": t["id"], "issue": f"{t['name']} לא יכולה לעלות יותר מ-{t['max_steps']} מדרגות, ו-{self.nm(a)} דורשת {a['steps']}",
                                "decision": f"{t['name']} לא משתתפת ב-{self.nm(a)}" + (f"; הפעילות נשארת ל{', '.join(stayed)}" if stayed else "; הפעילות הוסרה מהתוכנית"),
                                "reason": "כל פעילות שבה היא משתתפת עומדת במגבלת המדרגות"})
                elif v["kind"] == "diet":
                    a = W.acts[v["item"]]
                    t = tmap[v["traveler"]]
                    out.append({"traveler_id": t["id"], "issue": f"{t['name']} צמחוני, ו-{self.nm(a)} לא מתאימה לצמחונים",
                                "decision": "ארוחות הקבוצה נשמרו רק במסעדות עם אפשרות צמחונית",
                                "reason": "אוכלים יחד, ואף אחד לא נשאר בלי ארוחה מתאימה"})
        bud = [h for h in r["history"] if h["budget"]["verdict"] == "veto"]
        if bud:
            probs = "; ".join(bud[0]["budget"]["problems"])
            out.append({"issue": f"הצעה ראשונה חרגה מהתקציב ({probs})",
                        "decision": "הצוות צמצם פעילויות יקרות לפי תקרת הפעילויות שנותרה, ושמר על הפעילויות עם הערך הגבוה ביותר לשקל",
                        "reason": "אי אפשר לחרוג מהתקציב בלי אישור של נועה"})
        # wishes
        nat = {t["id"]: 0 for t in trav}
        nig = dict(nat)
        for d in plan["days"]:
            for it in d["items"]:
                c = W.acts[it["activity_id"]]["category"]
                for i in it["traveler_ids"]:
                    nat[i] += c == "nature"
                    nig[i] += c == "nightlife"
        for t in trav:
            tags = wish_tags(t)
            if "nightlife" in tags:
                if nig[t["id"]]:
                    out.append({"traveler_id": t["id"], "issue": f"{t['name']} רוצה חיי לילה",
                                "decision": f"{nig[t['id']]} ערבי בילוי בתוכנית, בהשתתפות מי שרוצה",
                                "reason": "נועה ביקשה שקט, ולכן ערבי הבילוי הם אופציונליים ולא של כל הקבוצה"})
                else:
                    out.append({"traveler_id": t["id"], "issue": f"{t['name']} רוצה חיי לילה", "decision": "לא נכנס בלוח הזמנים והתקציב",
                                "reason": "פעילויות לילה לא התאימו לשעות או לתקציב"})
            if "nature" in tags:
                out.append({"traveler_id": t["id"], "issue": f"{t['name']} רוצה טבע",
                            "decision": f"{nat[t['id']]} פעילויות טבע בתוכנית" if nat[t["id"]] else "אין פעילות טבע בתוכנית",
                            "reason": "פעילויות טבע מקבלות עדיפות גבוהה לפי הרצון, בכפוף לשעות ולתקציב"})
            if "quiet" in tags:
                q = [lo for lo in plan["lodging"] for rm in lo["rooms"] if t["id"] in rm["traveler_ids"]]
                quiet = bool(q) and W.hotels[q[0]["hotel_id"]]["quiet"]
                out.append({"traveler_id": t["id"], "issue": f"{t['name']} רוצה שקט",
                            "decision": "לינה במלון שקט" if quiet else "הלינה לא במלון שקט, כי אין מלון שקט שמתאים לכל האילוצים",
                            "reason": "המלון השקט נבחר כשהוא עומד במדרגות ובתקציב" if quiet else "מדרגות או תקציב"})
        # destinations rejected for a rule (not for price)
        for d, res in results.items():
            if d != r["dest"] and not res["ok"] and "תקף" in res.get("why", ""):
                out.append({"issue": f"{W.rules['destinations'][d]['name']}: {res['why']}",
                            "decision": f"{W.rules['destinations'][d]['name']} לא נבחרה",
                            "reason": "חוק כניסה קשיח (תוקף דרכון), לא ניתן לעקוף"})
        caps = [(t, r["per_traveler"][t["id"]]) for t in trav if t["personal_budget_ils"]]
        for t, c in caps:
            if c > 0.85 * t["personal_budget_ils"]:
                out.append({"traveler_id": t["id"], "issue": f"{t['name']} עם תקרה אישית של {t['personal_budget_ils']:,} ₪",
                            "decision": f"העלות האישית היא {round(c):,} ₪ ({round(100 * c / t['personal_budget_ils'])}% מהתקרה)",
                            "reason": "חלוקת חדר זוגי חוסכת לו את מחיר החדר היחיד, והפעילויות הותאמו לתקרה"})
        return out

    # ------------------------------------------------------------------ infeasible
    def infeasible(self, scn, results, tr):
        W = self.w
        names = {d: W.rules["destinations"][d]["name"] for d in scn["destinations_allowed"]}
        viol = [f"אין יעד שעומד בו זמנית בדרישות הקשיחות: {scn['group_budget_ils']:,} ₪ לקבוצה"
                + (", יעד בחו\"ל" if scn.get("abroad_only") else "") + ", תוקף דרכונים וכל חוקי הכניסה"]
        for d, res in results.items():
            viol.append(f"{names[d]}: {res['why']}")
        alts = []
        for k in ALT_ORDER:
            if k == "abroad_only" and not scn.get("abroad_only"):
                continue
            tr.log("travel_agent", "propose", f"בונה חלופה מלאה שמשחררת רק את האילוץ '{k}'", 1)
            cands = []
            for d in scn["destinations_allowed"]:
                res = self.attempt(scn, d, {k}, tr, label=f"[חלופה: {k}] ")
                if res["ok"]:
                    cands.append(res)
            if not cands:
                tr.log("travel_agent", "veto", f"חלופה '{k}': גם עם שחרור האילוץ אין תוכנית מלאה", 1)
                continue
            best = min(cands, key=lambda c: c["cost"]) if k == "budget" else max(cands, key=lambda c: c["score"])
            alt = self.make_alt(scn, best, k)
            alt["title"] = f"חלופה {'אבגד'[len(alts)]}: {alt['title']}"
            alts.append(alt)
            tr.log("travel_agent", "approve",
                   f"חלופה '{k}': {names[best['dest']]}, {shekel(best['cost'])}", best["rounds"], best["dest"])
        plan = {"scenario_id": scn["scenario_id"], "status": "infeasible",
                "violated_constraints": viol,
                "question_for_human": self.question(scn, alts, names),
                "alternatives": alts}
        tr.log("travel_agent", "escalate",
               f"שואל את נועה: {plan['question_for_human']} ({len(alts)} חלופות מלאות)", MAX_ROUNDS)
        return plan

    def make_alt(self, scn, res, relax):
        plan = self.finish(scn, res["plan"])
        plan["tradeoffs"] = self.tradeoffs(scn, res, {})
        plan["relaxes"] = [relax]
        plan["title"], plan["summary"], plan["risk"] = self.alt_text(scn, res, relax)
        plan.pop("scenario_id", None)
        plan.pop("status", None)
        return dict(plan, scenario_id=scn["scenario_id"], status="feasible")

    def alt_text(self, scn, res, relax):
        W = self.w
        name = W.rules["destinations"][res["dest"]]["name"]
        cost = res["cost"]
        n = len(res["trav"])
        if relax == "budget":
            over = cost - scn["group_budget_ils"]
            return (f"להגדיל את התקציב ולטוס ל{name}",
                    f"{name}, כל {n} המטיילים, עלות {shekel(cost)} ({shekel(max(over, 0))} מעל התקציב של {shekel(scn['group_budget_ils'])})",
                    "נמוך: כל החוקים נשמרים, התוספת היא כסף בלבד")
        if relax == "abroad_only":
            return (f"לוותר על הדרישה ליעד בחו\"ל ולנסוע ל{name}",
                    f"{name}, כולם נוסעים, עלות {shekel(cost)} בתוך התקציב", "בינוני: דורש אישור הנהלה לשינוי הדרישה")
        if relax == "everyone_travels":
            left = [t["name"] for t in scn["travelers"] if t["id"] not in [x["id"] for x in res["trav"]]]
            return (f"לנסוע ל{name} בלי {', '.join(left)}",
                    f"{name}, {n} מטיילים, עלות {shekel(cost)} בתוך התקציב",
                    f"בינוני: הטיול יוצא בלי {', '.join(left)}")
        return (f"להתעלם מכלל הדרכון ולטוס ל{name}",
                f"{name}, כולם נוסעים, עלות {shekel(cost)}",
                "גבוה, לא מומלץ: מטייל עם דרכון שאינו עומד בחוקי הכניסה עלול להיות מסורב כניסה")

    def question(self, scn, alts, names):
        opts = {"budget": "להגדיל את התקציב", "abroad_only": "לוותר על הדרישה ליעד בחו\"ל",
                "everyone_travels": "לצאת בלי המטייל שהדרכון שלו לא מתאים", "passport": "לסכן כניסה עם דרכון שאינו תקף מספיק"}
        parts = [opts[a["relaxes"][0]] for a in alts]
        return ("איזה אילוץ אפשר לשחרר כדי שהטיול יצא לפועל: "
                + (", ".join(parts[:-1]) + " או " + parts[-1] if len(parts) > 1 else parts[0]) + "?")
