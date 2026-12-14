import asyncio
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("doc_crm.worker")


async def main() -> None:
    logger.info("M0 worker placeholder started; no jobs are configured yet.")
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
