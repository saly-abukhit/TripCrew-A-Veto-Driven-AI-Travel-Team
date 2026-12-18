"""Human-readable (Hebrew) report for Noa, generated from trip_plan + trace. No new facts: only ids resolved to names."""
from .tools import World, d_of, price_plan

W = World()
HE = {"sun": "ראשון", "mon": "שני", "tue": "שלישי", "wed": "רביעי", "thu": "חמישי", "fri": "שישי", "sat": "שבת"}
DOW = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
ICON = {"propose": "💡", "veto": "⛔", "revise": "🔁", "approve": "✅", "escalate": "🛑"}


def names(scn, ids):
    m = {t["id"]: t["name"] for t in scn["travelers"]}
    return "כולם" if len(ids) == len(m) else ", ".join(m[i] for i in ids)


def plan_block(scn, plan):
    L = []
    dest = W.rules["destinations"][plan["destination"]]["name"]
    total = plan["budget"]["total"]
    L.append(f"**יעד:** {dest} · **עלות:** {total:,} ₪ מתוך {scn['group_budget_ils']:,} ₪")
    L.append("\n**תחבורה**\n")
    for t in plan["transport"]:
        x = W.transport[t["transport_id"]]
        L.append(f"- {t['date']} · {x['name']} ({x['depart']}→{x['arrive']}, {x['price_pp']} ₪ לאדם) · {names(scn, t['traveler_ids'])}")
    L.append("\n**לינה**\n")
    for lo in plan["lodging"]:
        h = W.hotels[lo["hotel_id"]]
        for r in lo["rooms"]:
            L.append(f"- {h['name']} · חדר {'זוגי' if r['room_type'] == 'double' else 'יחיד'}: {names(scn, r['traveler_ids'])}")
    L.append("\n**יום אחר יום**\n")
    for d in plan["days"]:
        dt = d_of(d["date"])
        L.append(f"*{HE[DOW[dt.weekday()]]} {dt.strftime('%d.%m')}*\n")
        if not d["items"]:
            L.append("- (יום חופשי)")
        for it in d["items"]:
            a = W.acts[it["activity_id"]]
            L.append(f"- {it['start']}–{it['end']} · {a['name']} ({a['price_pp']} ₪) · {names(scn, it['traveler_ids'])}")
        L.append("")
    _, cat, per = price_plan(W, scn, plan)
    caps = {t["id"]: t["personal_budget_ils"] for t in scn["travelers"] if t["personal_budget_ils"]}
    L.append("**עלות לפי קטגוריה:** " + " · ".join(f"{k} {round(v):,}" for k, v in cat.items() if v))
    nm = {t["id"]: t["name"] for t in scn["travelers"]}
    L.append("\n**עלות אישית:** " + " · ".join(f"{nm[i]} {round(c):,} ₪" + (f" (תקרה {caps[i]:,})" if i in caps else "") for i, c in per.items()))
    if plan.get("tradeoffs"):
        L.append("\n**פשרות והחלטות**\n")
        for t in plan["tradeoffs"]:
            L.append(f"- {t['issue']}: {t['decision']} ({t['reason']})")
    return "\n".join(L)


def report(scn, plan, trace):
    L = [f"# {scn['title']}", "", scn["story"], ""]
    if plan["status"] == "feasible":
        L += ["## התוכנית", "", plan_block(scn, plan)]
    else:
        L += ["## אי אפשר לעמוד בכל האילוצים: צריך החלטה שלך, נועה", "", "**מה לא מתקיים:**", ""]
        L += [f"- {v}" for v in plan["violated_constraints"]]
        L += ["", f"**השאלה:** {plan['question_for_human']}", "", "| חלופה | מה משחררים | יעד | עלות | סיכון |", "|---|---|---|---|---|"]
        for a in plan["alternatives"]:
            L.append(f"| {a['title']} | {a['relaxes'][0]} | {W.rules['destinations'][a['destination']]['name']} | {a['budget']['total']:,} ₪ | {a['risk']} |")
        for a in plan["alternatives"]:
            L += ["", f"### {a['title']}", "", plan_block(scn, a)]
    L += ["", "## יומן הריצה (מי הציע, מי פסל, מי תיקן)", ""]
    for e in trace:
        L.append(f"{e['step']}. {ICON[e['action']]} **{e['agent']}** · סבב {e['round']} · {e['action']}: {e['summary']}")
    return "\n".join(L) + "\n"
