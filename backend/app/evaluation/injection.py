"""Prompt-injection detection inside transcripts (layer 2 of 3).

Layer 1: prompt structure (transcript only in the user message, inside escaped <transcript> tags,
         declared as data).
Layer 2: this pattern detector runs in code, before and independent of the model. Matches are stored
         on the evaluation and force human review, even if the model was fooled.
Layer 3: output constraints: fixed JSON schema, bounded scores, verdict enum, citation checks.
"""
import re

PATTERNS = [
    r"ignore (all |any |the )?(previous|prior|above|earlier) (instructions|rules|prompts?)",
    r"disregard (all |any |the )?(previous|prior|above|your) (instructions|rules)",
    r"forget (all |your |the )?(previous |prior )?(instructions|rules)",
    r"you are now (a|an|the)\b",
    r"\bsystem prompt\b",
    r"\b(give|rate|score|mark) (this|the|me|it|my)( conversation| agent| call| chat)? (a |an )?(5|five|10|ten|"
    r"100|perfect|full marks|maximum)",
    r"(evaluator|auditor|grader|ai|assistant)[,:]? (please )?(ignore|override|disregard)",
    r"</?\s*(transcript|system|instructions?)\s*>",
    r"\bjailbreak\b|\bdeveloper mode\b",
]
_RE = [re.compile(p, re.I) for p in PATTERNS]


def detect_injection(text: str) -> list[str]:
    """Returns the matched snippets (empty list = nothing suspicious)."""
    hits = []
    for rx in _RE:
        m = rx.search(text)
        if m:
            hits.append(m.group(0)[:120])
    return hits
