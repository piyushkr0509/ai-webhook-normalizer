import asyncio
import json
from pathlib import Path

from app.db import SessionLocal, init_db
from app.services.ingestion import ingest_payload
from app.services.processing import process_raw_event_with_session
from app.normalizer.llm import build_normalizer


async def main() -> None:
    init_db()
    samples = json.loads(Path("examples/sample_payloads.json").read_text())
    normalizer = build_normalizer()
    db = SessionLocal()
    try:
        for name, payload in samples.items():
            raw_event, duplicate = ingest_payload(db, payload)
            if not duplicate:
                await process_raw_event_with_session(db, raw_event.id, normalizer)
            print(f"{name}: raw_event_id={raw_event.id} duplicate={duplicate}")
    finally:
        db.close()


if __name__ == "__main__":
    asyncio.run(main())
