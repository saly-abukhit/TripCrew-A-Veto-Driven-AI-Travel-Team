#!/usr/bin/env python3
"""Stage 3: run every specialist ALONE on a fixed input and save test_input.json / test_output.json.

    python3 agent_tests.py            # writes ../stage3-agents/<agent>/test_{input,output}.json
Inputs reference scenario / traveler / item ids only (grounding); the harness expands them.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from trip_team.agents import BudgetAgent, GuardAgent, ItineraryAgent, LogisticsAgent  # noqa: E402
from trip_team.tools import World, find_repo_root, load_json  # noqa: E402

OUT = os.path.join(os.path.dirname(HERE), "stage3-agents")
W = World()
SCN = lambda sid: load_json(os.path.join(find_repo_root(), "instructions_and_data", "scenarios", f"{sid}.json"))  # noqa: E731


def travelers(scn, ids):
    return [t for t in scn["travelers"] if t["id"] in ids]


def save(agent, tin, tout):
    d = os.path.join(OUT, agent)
    os.makedirs(d, exist_ok=True)
    for fn, obj in (("test_input.json", tin), ("test_output.json", tout)):
        with open(os.path.join(d, fn), "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
    print("wrote", agent)


def main():
    scn = SCN("s2")
    ids = [t["id"] for t in scn["travelers"]]
    # --- logistics: tight money hints (as the orchestrator sends after a budget veto)
    tin = {"scenario_id": "s2", "destination": "ETH", "traveler_ids": ids,
           "hints": {"total_cap": 9000, "person_cap": {"ran": 1900}, "banned_hotels": {}}}
    L = LogisticsAgent(W).propose({"scenario": scn, "destination": "ETH", "travelers": scn["travelers"], "hints": tin["hints"]})
    save("logistics", tin, L)
    # --- the unconstrained first proposal, used as the plan under review
    L1 = LogisticsAgent(W).propose({"scenario": scn, "destination": "ETH", "travelers": scn["travelers"], "hints": {}})
    win = {"arrive_min": L1["meta"]["arrive_min"], "leave_min": L1["meta"]["leave_min"]}
    # --- itinerary: first (optimistic) proposal vs revised after vetoes
    tin = {"scenario_id": "s2", "destination": "ETH", "traveler_ids": ids, "window": win,
           "hints": {"bans": [["A-ETH-03", "dana"]], "ban_global": ["A-ETH-05", "A-ETH-09"],
                     "cap_total": 5100, "pcaps": {"ran": 1100}}}
    I = ItineraryAgent(W).propose({"scenario": scn, "destination": "ETH", "travelers": scn["travelers"], "window": win, "hints": tin["hints"]})
    save("itinerary", tin, I)
    I1 = ItineraryAgent(W).propose({"scenario": scn, "destination": "ETH", "travelers": scn["travelers"], "window": win, "hints": {}})
    draft = {"scenario_id": "s2", "status": "feasible", "destination": "ETH", "transport": L1["transport"],
             "lodging": L1["lodging"], "days": I1["days"], "documents": []}
    # --- budget: reviews the optimistic draft (must veto, with a remedy)
    B = BudgetAgent(W)
    est = B.estimate({"scenario": scn, "destination": "ETH", "travelers": scn["travelers"], "relax": []})
    tin = {"scenario_id": "s2", "task": "review", "plan": draft}
    out = B.review({"scenario": scn, "plan": draft, "estimate": est, "relax": []})
    save("budget", tin, {"estimate_before_proposals": est, "review": out})
    # --- guard: audits the same draft (must veto on steps + dietary)
    G = GuardAgent(W)
    tin = {"scenario_id": "s2", "task": "review", "plan": draft}
    save("guard", tin, G.review({"scenario": scn, "plan": draft, "relax": []}))


if __name__ == "__main__":
    main()
