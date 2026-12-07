"""Demo data seeder. Run: python -m app.seed

Idempotent: re-running skips anything that already exists.
Step 1 seeds organizations and users; later steps extend this
(knowledge base, conversations, criteria, prompts, evaluations).
"""
from sqlalchemy import select

from app.core.permissions import Role
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models import Organization, User

DEMO_PASSWORD = "Password123!"

ORGS = [
    ("Acme Retail", "acme-retail"),          # e-commerce: refunds, deliveries
    ("Globex Telecom", "globex-telecom"),    # mobile plans, billing disputes
    ("Initech Bank", "initech-bank"),        # cards, KYC, strict compliance
]

# Per org: 1 admin, 1 quality manager, 2 reviewers, 3 support agents = 7 users x 3 orgs + 1 super admin = 22
ORG_STAFF = [
    (Role.ORG_ADMIN, "admin", "Admin"),
    (Role.QUALITY_MANAGER, "qm", "Quality Manager"),
    (Role.REVIEWER, "reviewer1", "Reviewer One"),
    (Role.REVIEWER, "reviewer2", "Reviewer Two"),
    (Role.SUPPORT_AGENT, "agent1", "Agent One"),
    (Role.SUPPORT_AGENT, "agent2", "Agent Two"),
    (Role.SUPPORT_AGENT, "agent3", "Agent Three"),
]


def seed_orgs_and_users(db) -> dict[str, Organization]:
    pw = hash_password(DEMO_PASSWORD)
    orgs: dict[str, Organization] = {}
    for name, slug in ORGS:
        org = db.scalar(select(Organization).where(Organization.slug == slug))
        if org is None:
            org = Organization(name=name, slug=slug)
            db.add(org)
            db.flush()
        orgs[slug] = org
        prefix = slug.split("-")[0]
        for role, handle, label in ORG_STAFF:
            email = f"{handle}@{slug}.com"
            if db.scalar(select(User.id).where(User.email == email)) is None:
                db.add(User(org_id=org.id, email=email, full_name=f"{prefix.title()} {label}",
                            password_hash=pw, role=role))

    if db.scalar(select(User.id).where(User.email == "super@qaplatform.dev")) is None:
        db.add(User(org_id=None, email="super@qaplatform.dev", full_name="Platform Super Admin",
                    password_hash=pw, role=Role.SUPER_ADMIN))
    db.commit()
    return orgs


def main() -> None:
    from sqlalchemy import func

    from app.models import (Conversation, CriteriaSetVersion, Evaluation, EvaluationReview, KnowledgeDocument,
                            PromptVersion, Purpose)
    from app.seed.demo import seed_org

    with SessionLocal() as db:
        seed_orgs_and_users(db)
        for slug in ("acme-retail", "globex-telecom", "initech-bank"):
            seed_org(db, slug)

        def count(q):
            return db.scalar(q) or 0
        print("Totals:")
        print(f"  organizations {count(select(func.count(Organization.id)))}, users {count(select(func.count(User.id)))}, "
              f"knowledge documents {count(select(func.count(KnowledgeDocument.id)))}, "
              f"conversations {count(select(func.count(Conversation.id)))}")
        print(f"  criteria versions {count(select(func.count(CriteriaSetVersion.id)))}, "
              f"prompt versions {count(select(func.count(PromptVersion.id)))}, "
              f"production evaluations {count(select(func.count(Evaluation.id)).where(Evaluation.purpose == Purpose.PRODUCTION))}, "
              f"reviews {count(select(func.count(EvaluationReview.id)))}")
        print(f"Seed complete. Demo password for every user: {DEMO_PASSWORD}")


if __name__ == "__main__":
    main()
