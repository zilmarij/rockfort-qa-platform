"""Fix knowledge-base documents uploaded with Swagger's placeholder values (title "string",
doc_type "other"), using the real filename to look up the right title and type.

    docker compose exec api python -m app.scripts.fix_kb_metadata            # dry run: show changes
    docker compose exec api python -m app.scripts.fix_kb_metadata --apply    # write changes

Updates Postgres and the doc_type payload in Qdrant. No re-embedding, so no Gemini quota used.
"""
import sys

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models import KnowledgeDocument
from app.rag.vector_store import get_vector_store
from app.seed.content import KB

CORRECT = {fn: (dt, t) for docs in KB.values() for fn, dt, t in docs}  # same file names map to the same type


def main(apply: bool) -> None:
    store = get_vector_store() if apply else None
    with SessionLocal() as db:
        docs = db.scalars(select(KnowledgeDocument).order_by(KnowledgeDocument.filename)).all()
        changed = 0
        for d in docs:
            if d.filename not in CORRECT:
                print(f"  skip   {d.filename!r} (no known metadata)  type={d.doc_type.value} title={d.title!r}")
                continue
            doc_type, title = CORRECT[d.filename]
            if d.doc_type == doc_type and d.title == title:
                print(f"  ok     {d.filename}")
                continue
            print(f"  {'fix' if apply else 'would fix'}  {d.filename}: type {d.doc_type.value} -> {doc_type.value}, "
                  f"title {d.title!r} -> {title!r}")
            if apply:
                d.doc_type, d.title = doc_type, title
                store.set_doc_type(d.org_id, d.id, doc_type.value)
            changed += 1
        if apply:
            db.commit()
        print(f"{changed} document(s) {'updated' if apply else 'to update; run again with --apply'}.")


if __name__ == "__main__":
    main(apply="--apply" in sys.argv)
