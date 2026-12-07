"""Deterministic synthetic conversation generator (same output on every run)."""
import random
from datetime import datetime, timedelta, timezone

from app.seed.content import AGENT_NAMES, COMPANY, CUSTOMERS, TEMPLATES, VERIFY

CHANNELS = ["chat", "email", "phone"]


def generate(org_slug: str, count: int, seed: int = 7) -> list[dict]:
    rnd = random.Random(f"{org_slug}-{seed}")
    company = COMPANY[org_slug]
    prefix = org_slug.split("-")[0][:3].upper()
    start = datetime(2026, 11, 6, 9, 0, tzinfo=timezone.utc)
    out = []
    for i in range(count):
        subject, question, good, bad = TEMPLATES[org_slug][i % len(TEMPLATES[org_slug])]
        channel = CHANNELS[i % 3]
        agent_idx = i % 3
        agent_name = AGENT_NAMES[agent_idx]
        customer = CUSTOMERS[(i * 5 + len(org_slug)) % len(CUSTOMERS)]
        bad_answer = rnd.random() < 0.3
        verifies = rnd.random() < 0.75
        polite_close = rnd.random() < 0.85
        n = rnd.randint(10000, 99999)
        when = start + timedelta(days=rnd.randint(0, 30), hours=rnd.randint(0, 9), minutes=rnd.randint(0, 59))

        opening = f"Hello, thank you for contacting {company}, this is {agent_name}."
        if channel == "phone":
            opening = f"Thank you for calling {company}, this is {agent_name}." + (
                " This call may be recorded for quality and training purposes." if rnd.random() < 0.8 else "")
        answer = (bad if bad_answer else good) + (" Is there anything else I can help you with?" if polite_close
                                                  else "")
        turns = []
        if channel != "email":
            turns.append(("agent", opening))
        turns.append(("customer", question))
        if verifies:
            ask, reply = VERIFY[org_slug]
            turns.append(("agent", ask if channel != "email" else f"{opening} {ask}"))
            turns.append(("customer", reply.format(n=n, email=f"{customer.split()[0].lower()}@example.com",
                                                   last4=str(n)[-4:])))
            answer = "Thank you, that is confirmed. " + answer
        elif channel == "email":
            answer = f"{opening} {answer}"
        turns.append(("agent", answer))
        if channel == "email":
            turns[-1] = ("agent", turns[-1][1] + f"\n\n{agent_name}, {company} Support")
        msgs = [{"speaker": s, "name": customer if s == "customer" else agent_name,
                 "timestamp": (when + timedelta(minutes=2 * k)).isoformat(), "text": t}
                for k, (s, t) in enumerate(turns)]
        out.append({"external_id": f"{prefix}-{channel.upper()}-{5000 + i}", "channel": channel,
                    "agent_email": f"agent{agent_idx + 1}@{org_slug}.com", "customer_name": customer,
                    "subject": subject, "messages": msgs,
                    "metadata": {"synthetic": True, "variant": "incorrect" if bad_answer else "correct",
                                 "verified_identity": verifies}})
    return out
