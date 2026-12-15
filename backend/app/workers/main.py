import asyncio
import logging

from app.core.database import SessionFactory
from app.services.queue_compliance import process_queue_batch
from app.services.voice_calls import release_stale_calls

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("doc_crm.worker")


async def run_once() -> dict:
    async with SessionFactory() as db:
        summary = await process_queue_batch(db)
        released = await release_stale_calls(db)
        await db.commit()
        return {**summary, "released_stale": released}


async def main() -> None:
    logger.info("M9 calling queue worker started.")
    while True:
        try:
            res = await run_once()
            if res["claimed"] or res["released_stale"]:
                logger.info("Worker cycle: %s", res)
        except Exception:
            logger.exception("Worker cycle failed")
        await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())
