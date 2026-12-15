import asyncio
import logging

from app.core.database import SessionFactory
from app.services.automations import schedule_due_reminders, schedule_visit_followups
from app.services.platform_api import process_outbound_webhooks
from app.services.queue_compliance import process_queue_batch
from app.services.voice_calls import release_stale_calls
from app.services.whatsapp import process_whatsapp_queue

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("doc_crm.worker")


async def run_once() -> dict:
    async with SessionFactory() as db:
        reminders = await schedule_due_reminders(db)
        followups = await schedule_visit_followups(db)
        await db.commit()
    async with SessionFactory() as db:
        summary = await process_queue_batch(db)
    async with SessionFactory() as db:
        released = await release_stale_calls(db)
        whatsapp_processed = await process_whatsapp_queue(db)
        webhooks_res = await process_outbound_webhooks(db)
        await db.commit()
    return {
        **summary,
        "reminders_scheduled": reminders,
        "followups_scheduled": followups,
        "released_stale": released,
        "whatsapp_processed": whatsapp_processed,
        "webhooks_delivered": webhooks_res["delivered"],
    }


async def main() -> None:
    logger.info("M9 calling queue worker started.")
    while True:
        try:
            res = await run_once()
            if res["claimed"] or res["released_stale"] or res["whatsapp_processed"]:
                logger.info("Worker cycle: %s", res)
        except Exception:
            logger.exception("Worker cycle failed")
        await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())

