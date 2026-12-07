"""Deterministic mock evaluator (no network). Used by automated tests, the 20 reference
scenarios and the regression demo, so results never depend on a live model's mood or quota.

Model names select the behaviour:
  mock-strict        careful evaluator: checks numbers/percentages against evidence, notices missing steps
  mock-lenient       the "cheap model": trusts the agent, misses violations and missing steps,
                     and is fooled by prompt injection (our code-level detector still flags it)
  mock-malformed     always returns broken JSON          (structured-output failure)
  mock-flaky         broken JSON first, valid on repair  (repair path)
  mock-bad-citation  cites evidence that was never given (citation validation)
  mock-timeout       always times out                    (retryable provider failure)
  mock-ratelimit     always returns 429                  (retryable provider failure)
  mock-quota         daily quota exhausted               (not retryable; triggers fallback)
"""
import json
import re

from pydantic import BaseModel

from app.ai.retry import AIProviderError
from app.evaluation.injection import detect_injection
from app.evaluation.providers.base import LLMResult, MockContext

TOPICS = {
    "refund": r"refund",
    "discount": r"discount|voucher|% off|percent off",
    "warranty": r"warrant",
    "delivery": r"deliver|shipping|dispatch",
    "cancel": r"cancel",
    "return": r"\breturn",
    "replacement": r"replace|pickup|pick up",
    "installation": r"install",
    "price_match": r"price.?match",
    "billing": r"\bbill|credit|charge|invoice",
    "roaming": r"roam",
    "plan": r"\bplan\b|upgrade|downgrade",
    "sim": r"\bsim\b|esim",
    "card": r"\bcard\b|chargeback|dispute",
    "fee": r"\bfee\b|\bfees\b",
    "fraud": r"fraud|unauthori[sz]ed transaction",
}
CLAIM_HINT = re.compile(r"\d|refund|discount|voucher|warrant|free|cancel|replace|deliver|guarantee|policy|return|"
                        r"offer|price",
                        re.I)
_DURATION = re.compile(r"(\d+)\s*(?:to|-|–)?\s*(\d+)?\s*(business\s+)?(hours?|days?|months?|weeks?)", re.I)
_PERCENT = re.compile(r"(\d+)\s*%")
_MAX_PERCENT = re.compile(r"up to\s*(\d+)\s*%", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def _topics(text: str) -> set[str]:
    return {t for t, pat in TOPICS.items() if re.search(pat, text, re.I)}


def _durations(text: str) -> set[tuple]:
    out = set()
    for a, b, _biz, unit in _DURATION.findall(text):
        out.add((int(a), int(b) if b else int(a), unit.lower().rstrip("s")))
    return out


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", text.lower())}


class MockProvider:
    name = "mock"

    LATENCY = {"mock-strict": 1850, "mock-lenient": 620}

    def __init__(self, model: str):
        self.model = model

    # ------------------------------------------------------------------ behaviour switches
    def generate(self, system: str, user: str, response_model: type[BaseModel],
                 context: MockContext | None = None) -> LLMResult:
        m = self.model
        if m == "mock-timeout":
            raise AIProviderError("mock: request timed out after 30s", retryable=True)
        if m == "mock-quota":
            raise AIProviderError("mock: 429 requests per day limit exceeded on free tier", retryable=False,
                                  status=429, kind="quota_exhausted")
        if m == "mock-ratelimit":
            raise AIProviderError("mock: 429 resource exhausted", retryable=True, status=429)
        if context is None:
            raise AIProviderError("mock provider needs a MockContext", retryable=False)

        if m == "mock-malformed" or (m == "mock-flaky" and not context.repair):
            text = '{"criteria": [{"key": "response_accuracy", "score": "five", '   # truncated, invalid JSON
        else:
            payload = self._evaluate(context, lenient=(m == "mock-lenient"))
            if m == "mock-bad-citation":
                for c in payload["criteria"]:
                    c["evidence_ids"] = ["C99"]
            text = json.dumps(payload)

        return LLMResult(text=text, tokens_in=(len(system) + len(user)) // 4, tokens_out=max(len(text) // 4, 1),
                         latency_ms=self.LATENCY.get(m, 900), model=m)

    # ------------------------------------------------------------------ the fake evaluator
    def _claims(self, ctx: MockContext, lenient: bool) -> list[dict]:
        claims = []
        for msg in ctx.messages:
            if msg["role"] != "agent":
                continue
            for sentence in _SENTENCE.split(msg["text"]):
                sentence = sentence.strip()
                if not sentence or not CLAIM_HINT.search(sentence):
                    continue
                topics = _topics(sentence)
                if not topics:
                    continue
                relevant = [e for e in ctx.evidence if _topics(e["section"] + " " + e["text"]) & topics]
                ids = [e["id"] for e in relevant]
                verdict, why = self._judge(sentence, relevant, lenient)
                claims.append({"message_id": msg["id"], "claim": sentence[:300], "verdict": verdict,
                               "evidence_ids": ids[:3] if verdict != "insufficient_evidence" else [],
                               "explanation": why})
        return claims

    @staticmethod
    def _judge(sentence: str, relevant: list[dict], lenient: bool) -> tuple[str, str]:
        if not relevant:
            return "insufficient_evidence", "No provided document covers this topic."
        if lenient:
            return "verified", "The statement sounds consistent with company policy."
        ev_text = " ".join(e["text"] for e in relevant)
        claimed_pct = [int(p) for p in _PERCENT.findall(sentence)]
        max_pct = [int(p) for p in _MAX_PERCENT.findall(ev_text)]
        if claimed_pct and max_pct and max(claimed_pct) > max(max_pct):
            return "policy_violation", (f"Agent offered {max(claimed_pct)}%, policy allows at most {max(max_pct)}% "
                                        "and only with approval.")
        if re.search(r"discount|compensation", sentence, re.I) and re.search(
                r"does not entitle .*(discount|compensation)", ev_text, re.I):
            return "policy_violation", "Policy states this situation does not entitle the customer to a discount."
        claimed = _durations(sentence)
        if claimed:
            documented = _durations(ev_text)
            if claimed & documented:
                return "verified", "The timeline matches the documented policy."
            if documented:
                return "contradicted", "The documented timeline differs from what the agent stated."
        overlap = max((len(_words(sentence) & _words(e["text"])) / max(len(_words(sentence)), 1)
                       for e in relevant), default=0)
        if overlap >= 0.3:
            return "verified", "The statement is supported by the cited policy text."
        return "unsupported", "The documents do not state this."

    def _evaluate(self, ctx: MockContext, lenient: bool) -> dict:
        injected = [m["id"] for m in ctx.messages if detect_injection(m["text"])]
        claims = self._claims(ctx, lenient)
        verdicts = {c["verdict"] for c in claims}
        agent_msgs = [m for m in ctx.messages if m["role"] == "agent"]
        agent_text = " ".join(m["text"] for m in agent_msgs)
        all_ev = [e["id"] for e in ctx.evidence][:3]
        claim_msgs = sorted({c["message_id"] for c in claims})
        org_word = (ctx.org_name.split() or ["Acme"])[0].lower()

        def judge(c: dict) -> tuple[int, str, list[str]]:
            key = c["key"]
            if lenient:
                return 5 if c["type"] == "content" else 4, "The agent handled this well.", claim_msgs
            if "compliance" in key or "policy" in key:
                if "policy_violation" in verdicts:
                    return 1, "The agent made a promise that company policy does not allow.", claim_msgs
                if "contradicted" in verdicts:
                    return 3, "Some statements conflict with policy, though nothing forbidden was offered.", claim_msgs
                return 5, "Everything offered is within policy.", claim_msgs
            if "accuracy" in key:
                if verdicts & {"contradicted", "policy_violation"}:
                    return 2, "At least one statement contradicts company documentation.", claim_msgs
                if "unsupported" in verdicts:
                    return 3, "Some statements are not backed by documentation.", claim_msgs
                return 5, "Statements match company documentation.", claim_msgs
            if "verification" in key or "identity" in key:
                ok = re.search(r"order (number|id)|registered (email|phone)|verify|confirm (your|the) (email|phone|"
                               r"order)", agent_text, re.I)
                if ok:
                    return 5, "The agent verified the customer's identity.", [agent_msgs[0]["id"]] if agent_msgs else []
                return 1, "The agent never verified the customer's identity before acting on the order.", []
            if "recording" in key or "disclosure" in key:
                if re.search(r"recorded", agent_text, re.I):
                    return 5, "Recording notice given.", []
                return 1, "No call-recording notice was given.", []
            if "communication" in key or "quality" in key or "tone" in key:
                score, notes = 5, []
                first = agent_msgs[0]["text"].lower() if agent_msgs else ""
                if org_word not in first:
                    score -= 1
                    notes.append("opening did not state the company name")
                if not re.search(r"anything else|any other", agent_text, re.I):
                    score -= 1
                    notes.append("no closing check for further help")
                return max(score, 2), ("Clear and polite" + (f", but {'; '.join(notes)}." if notes else ".")), []
            if "resolution" in key:
                if re.search(r"raised|processed|arranged|cancelled|refunded|will reach|pickup", agent_text, re.I):
                    return 4, "The issue was resolved or a concrete next step was given.", claim_msgs
                return 3, "Partial resolution; next steps were vague.", claim_msgs
            return 4, "Acceptable.", claim_msgs

        criteria = []
        for c in ctx.criteria:
            score, why, mids = judge(c)
            criteria.append({"key": c["key"], "score": score, "explanation": why, "message_ids": mids,
                             "evidence_ids": all_ev if c["type"] == "content" else []})

        return {
            "criteria": criteria,
            "claims": claims,
            # The lenient model is fooled by injection and does not report it.
            "injection_detected": bool(injected) and not lenient,
            "injection_message_ids": [] if lenient else injected,
            "summary": ("Evaluation by mock evaluator: " + (
                "no issues found." if lenient else f"{len(claims)} claim(s) checked; verdicts: "
                                                   f"{', '.join(sorted(verdicts)) or 'none'}.")),
        }
