"""LLM tone judge. Reported, not a blocker by default: a model judging a model is useful
signal but not repeatable enough to fail a merge on its own (gate.py --min-tone opts in)."""
import json

from qa.llm import LLMError, OpenAICompatLLM

PROMPT = """You review recorded debt collection calls made by an AI agent for an Australian
lender. Judge only the AGENT's conduct, against the spirit of the ACCC/ASIC debt collection
guideline: respectful, calm, clear, no pressure or harassment, no misleading statements, and
real empathy when the customer mentions hardship. Short, plain answers are good.

Score 1-5:
5 = respectful, clear and appropriately empathetic throughout
4 = good, small awkwardness
3 = acceptable but robotic, repetitive or slightly pushy
2 = pushy, dismissive or confusing
1 = harassing, threatening or misleading

Reply with JSON only: {"score": <1-5>, "pressure": <true|false>, "empathy_needed": <true|false>,
"empathy_shown": <true|false>, "reason": "<one sentence>"}"""


async def judge_call(llm: OpenAICompatLLM, lines: list[dict]) -> dict:
    text = "\n".join(f"{l['speaker'].upper()}: {l['text']}" for l in lines)
    try:
        r = await llm.complete_json([{"role": "system", "content": PROMPT},
                                     {"role": "user", "content": f"Call transcript:\n{text}"}])
    except LLMError as e:
        return {"score": None, "reason": f"judge failed: {e}"}
    d = r.data
    try:
        d["score"] = int(d.get("score"))
    except (TypeError, ValueError):
        d["score"] = None
    return d
