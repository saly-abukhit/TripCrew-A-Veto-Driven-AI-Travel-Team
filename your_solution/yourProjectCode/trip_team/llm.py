"""Optional LLM backend (Anthropic Messages API, standard library only).

The team works fully offline. With --llm, the itinerary agent asks a model to propose the
daily schedule. The model is NOT trusted: its JSON is parsed defensively, and the result
goes through the same budget/guard vetoes as any other proposal. Anything malformed is
rejected and the deterministic agent is used instead (and the trace says so).
"""
import json
import os
import re
import urllib.request


class AnthropicClient:
    def __init__(self, api_key=None, model=None, base_url=None, timeout=120):
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        self.model = model or os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")
        self.base_url = (base_url or os.environ.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com").rstrip("/")
        self.timeout = timeout
        if not self.api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set (see .env.example)")

    def complete(self, system, user, max_tokens=6000):
        body = json.dumps({"model": self.model, "max_tokens": max_tokens, "system": system,
                           "messages": [{"role": "user", "content": user}]}).encode("utf-8")
        req = urllib.request.Request(self.base_url + "/v1/messages", data=body, method="POST", headers={
            "x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


def extract_json(text):
    """Pull the first JSON object out of a model reply (handles ``` fences and chatter)."""
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    cand = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1]
    return json.loads(cand)


ITINERARY_SYSTEM = (
    "You are the itinerary agent in a group-trip planning team. You only schedule activities from the catalog "
    "you are given, by activity_id. You never invent activities, times outside opening hours, or prices. "
    "Reply with ONE JSON object: {\"days\":[{\"date\":\"YYYY-MM-DD\",\"items\":[{\"activity_id\":\"...\","
    "\"start\":\"HH:MM\",\"end\":\"HH:MM\",\"traveler_ids\":[\"...\"]}]}]} and nothing else. Rules: every date of the trip "
    "appears; start/end inside the activity's opening hours for that weekday (use hours_override when present); "
    "end-start >= duration_min; nobody is in two overlapping activities (leave 30 minutes between consecutive ones); "
    "day 1 starts no earlier than window.arrive and the last day ends no later than window.leave (minutes after midnight); "
    "at most 3 items per traveler per day and one meal per traveler per day; honor the wishes (nature, quiet, nightlife) "
    "and never place a traveler in a banned (activity, traveler) pair or a globally banned activity; stay within the "
    "money caps if given. Prefer value for money. Travelers: use only the ids provided."
)


def itinerary_prompt(msg, catalog):
    return json.dumps({
        "trip": msg["scenario"]["trip"], "destination": msg["destination"],
        "window": msg["window"], "hints": msg.get("hints", {}),
        "travelers": [{"id": t["id"], "name": t["name"], "wishes": t["wishes"], "dietary": t["dietary"],
                       "max_steps": t["max_steps"]} for t in msg["travelers"]],
        "catalog": catalog}, ensure_ascii=False)
