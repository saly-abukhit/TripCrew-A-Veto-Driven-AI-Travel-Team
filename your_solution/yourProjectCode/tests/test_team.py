"""Automated checks. Run:  python3 -m unittest discover -s your_solution/yourProjectCode/tests -v   (from repo root)"""
import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
sys.path.insert(0, CODE)

from trip_team import TravelAgent  # noqa: E402
from trip_team.tools import World, find_repo_root, load_json  # noqa: E402

ROOT = find_repo_root()
W = World()


def scn(sid):
    return load_json(os.path.join(ROOT, "instructions_and_data", "scenarios", f"{sid}.json"))


class FakeLLM:
    def __init__(self, reply):
        self.reply, self.calls = reply, 0

    def complete(self, system, user, max_tokens=0):
        self.calls += 1
        return self.reply(user) if callable(self.reply) else self.reply


class TeamTests(unittest.TestCase):
    def test_official_validator_passes(self):
        out = os.path.join(CODE, "..", "outputs")
        r = subprocess.run([sys.executable, os.path.join(ROOT, "instructions_and_data", "selfValidationTool", "validate.py"), out],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_deterministic(self):
        a = TravelAgent().run(scn("s2"))
        b = TravelAgent().run(scn("s2"))
        self.assertEqual(json.dumps(a, ensure_ascii=False), json.dumps(b, ensure_ascii=False))

    def test_trace_rules(self):
        for sid in ("s1", "s2", "s3", "s4"):
            _, trace = TravelAgent().run(scn(sid))
            self.assertLessEqual(max(e["round"] for e in trace), 3)
            self.assertGreaterEqual(len({e["agent"] for e in trace}), 4)
            self.assertEqual([e["step"] for e in trace], list(range(1, len(trace) + 1)))

    def test_only_grounded_ids(self):
        for sid in ("s1", "s2", "s3"):
            plan, _ = TravelAgent().run(scn(sid))
            for t in plan["transport"]:
                self.assertIn(t["transport_id"], W.transport)
            for lo in plan["lodging"]:
                self.assertIn(lo["hotel_id"], W.hotels)
            for d in plan["days"]:
                for it in d["items"]:
                    self.assertIn(it["activity_id"], W.acts)

    def test_s4_is_infeasible_with_two_valid_alternatives(self):
        plan, trace = TravelAgent().run(scn("s4"))
        self.assertEqual(plan["status"], "infeasible")
        self.assertGreaterEqual(len(plan["alternatives"]), 2)
        self.assertTrue(plan["question_for_human"].strip())
        self.assertIn("escalate", [e["action"] for e in trace])

    def test_passport_rule_blocks_athens(self):
        plan, trace = TravelAgent().run(scn("s1"))
        self.assertNotEqual(plan["destination"], "ATH")
        self.assertTrue(any(e["agent"] == "guard" and e["action"] == "veto" and "אתונה" in e["summary"] for e in trace))

    def test_vetoes_actually_change_the_plan(self):
        _, trace = TravelAgent().run(scn("s2"))
        acts = [e["action"] for e in trace]
        self.assertIn("veto", acts)
        self.assertIn("revise", acts)

    def test_llm_hallucinated_id_is_rejected(self):
        bad = json.dumps({"days": [{"date": "2027-03-11", "items": [
            {"activity_id": "A-ETH-77", "start": "10:00", "end": "11:00", "traveler_ids": ["noa"]}]}]})
        team = TravelAgent(llm=FakeLLM(bad))
        plan, trace = team.run(scn("s2"))
        self.assertEqual(plan["status"], "feasible")
        self.assertTrue(any("נדחתה" in e["summary"] for e in trace))

    def test_llm_garbage_falls_back(self):
        team = TravelAgent(llm=FakeLLM("sorry, I cannot help"))
        plan, _ = team.run(scn("s2"))
        self.assertEqual(plan["status"], "feasible")

    def test_llm_plan_goes_through_vetoes(self):
        """A model proposal that breaks rules (Dana at 40 stairs) must be vetoed by guard, then repaired."""
        def reply(user):
            data = json.loads(user)
            ids = [t["id"] for t in data["travelers"]]
            days = [{"date": d, "items": []} for d in ("2027-03-11", "2027-03-12", "2027-03-13", "2027-03-14", "2027-03-15")]
            days[1]["items"] = [{"activity_id": "A-ETH-03", "start": "10:00", "end": "12:00", "traveler_ids": ids}]
            return json.dumps({"days": days})
        team = TravelAgent(llm=FakeLLM(reply))
        plan, trace = team.run(scn("s2"))
        self.assertTrue(any(e["agent"] == "guard" and e["action"] == "veto" and "מדרגות" in e["summary"] for e in trace))
        for d in plan["days"]:
            for it in d["items"]:
                if it["activity_id"] == "A-ETH-03":
                    self.assertNotIn("dana", it["traveler_ids"])


if __name__ == "__main__":
    unittest.main()
