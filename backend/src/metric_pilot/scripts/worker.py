"""Standalone background worker process for multi-instance HA deployments.

Run with: python -m metric_pilot.scripts.worker
"""

import asyncio
import signal

from metric_pilot.config.logging import configure_logging, get_logger
from metric_pilot.config.settings import get_settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.reports.scheduler import ReportSubscriptionScheduler

logger = get_logger(__name__)


async def main() -> None:
    configure_logging()
    settings = get_settings()
    db_manager = DatabaseManager(settings.database_url)
    db_manager.init()
    await db_manager.init_schema()

    scheduler = ReportSubscriptionScheduler(db_manager, settings)
    await scheduler.start()
    logger.info("standalone_worker_started", poll_seconds=settings.subscription_poll_seconds)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            # Windows fallback relies on KeyboardInterrupt
            pass

    try:
        await stop_event.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await scheduler.stop()
        await db_manager.close()
        logger.info("standalone_worker_stopped")


if __name__ == "__main__":
    asyncio.run(main())
