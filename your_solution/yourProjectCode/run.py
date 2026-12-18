#!/usr/bin/env python3
"""Run the travel-agent team on the four scenarios and write outputs/.

    python3 run.py                 # all scenarios -> ../outputs/
    python3 run.py s2 s4           # only these
    python3 run.py --out DIR       # custom output directory
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from trip_team import TravelAgent  # noqa: E402
from trip_team.report import report  # noqa: E402
from trip_team.tools import find_repo_root, load_json  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenarios", nargs="*", default=["s1", "s2", "s3", "s4"])
    ap.add_argument("--out", default=os.path.join(os.path.dirname(HERE), "outputs"))
    ap.add_argument("--llm", action="store_true",
                    help="let a language model (ANTHROPIC_API_KEY) propose itineraries; vetoes still apply")
    args = ap.parse_args()
    root = find_repo_root()
    os.makedirs(args.out, exist_ok=True)
    llm = None
    if args.llm:
        from trip_team.llm import AnthropicClient
        llm = AnthropicClient()
        if args.out == os.path.join(os.path.dirname(HERE), "outputs"):
            args.out = os.path.join(os.path.dirname(HERE), "outputs_llm")
            os.makedirs(args.out, exist_ok=True)
    team = TravelAgent(llm=llm)
    for sid in args.scenarios:
        scn = load_json(os.path.join(root, "instructions_and_data", "scenarios", f"{sid}.json"))
        plan, trace = team.run(scn)
        with open(os.path.join(args.out, f"trip_plan_{sid}.json"), "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=2)
        with open(os.path.join(args.out, f"trace_{sid}.json"), "w", encoding="utf-8") as f:
            json.dump(trace, f, ensure_ascii=False, indent=2)
        rdir = os.path.join(os.path.dirname(HERE), "reports")
        os.makedirs(rdir, exist_ok=True)
        with open(os.path.join(rdir, f"plan_{sid}{'_llm' if args.llm else ''}.md"), "w", encoding="utf-8") as f:
            f.write(report(scn, plan, trace))
        total = plan.get("budget", {}).get("total")
        print(f"{sid}: {plan['status']}"
              + (f", {plan['destination']}, {total:,} ILS" if plan["status"] == "feasible" else f", {len(plan['alternatives'])} alternatives")
              + f", {len(trace)} trace events")


if __name__ == "__main__":
    main()
