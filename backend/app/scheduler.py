"""APScheduler: agent crons, connector sync crons, platform scan cron and daily retention purge."""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from .config import get_settings

log = logging.getLogger(__name__)

try:
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
except ImportError:  # pragma: no cover
    BackgroundScheduler = None  # type: ignore
    CronTrigger = None  # type: ignore

_scheduler = None


def start() -> None:
    global _scheduler
    if BackgroundScheduler is None or _scheduler is not None:
        return
    _scheduler = BackgroundScheduler(timezone=get_settings().scheduler_timezone)
    _scheduler.start()


def shutdown() -> None:
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)


def validate_cron(expr: str, min_interval_minutes: int = 0) -> None:
    if CronTrigger is None:
        return
    trigger = CronTrigger.from_crontab(expr, timezone=get_settings().scheduler_timezone)
    if min_interval_minutes:
        from datetime import datetime, timedelta

        prev = None
        nxt = trigger.get_next_fire_time(None, datetime.now(trigger.timezone))
        for _ in range(200):  # enough fires to cover irregular lists such as "0,5 * * * *"
            if nxt is None:
                return
            if prev is not None and nxt - prev < timedelta(minutes=min_interval_minutes):
                raise ValueError(f"runs more often than every {min_interval_minutes} minutes")
            prev, nxt = nxt, trigger.get_next_fire_time(nxt, nxt + timedelta(seconds=1))


def next_run_at(job_id: str):
    job = _scheduler.get_job(job_id) if _scheduler is not None else None
    return job.next_run_time if job else None


def _scheduled_scan() -> None:
    from .database import SessionLocal
    from .services import scanner

    db = SessionLocal()
    try:
        scanner.start_scan(db, None, "schedule", "scheduler")
    except scanner.ScanBusy:
        log.info("Scheduled scan skipped: a scan is already running.")
    finally:
        db.close()


def _purge() -> None:
    from .database import SessionLocal
    from .services import scanner

    db = SessionLocal()
    try:
        log.info("Retention purge: %s", scanner.purge_old_data(db))
    finally:
        db.close()


def reload_jobs(db: Session) -> None:
    if _scheduler is None:
        return
    from .models.agent import Agent
    from .services.agent_service import run_scheduled
    from .services.settings_service import get_platform_settings

    tz = get_settings().scheduler_timezone
    for job in _scheduler.get_jobs():
        job.remove()

    for agent in db.query(Agent).filter(Agent.enabled.is_(True), Agent.schedule_cron.isnot(None)).all():
        if not agent.schedule_cron:
            continue
        try:
            _scheduler.add_job(run_scheduled, CronTrigger.from_crontab(agent.schedule_cron, timezone=tz),
                               args=[agent.id], id=f"agent-{agent.id}", replace_existing=True, max_instances=1)
        except ValueError as e:
            log.warning("Invalid cron for agent %s: %s", agent.name, e)

    from .models.taxonomy import ReferentialConnector
    from .services.connector_service import run_scheduled as sync_connector

    for conn in db.query(ReferentialConnector).filter(ReferentialConnector.enabled.is_(True),
                                                      ReferentialConnector.schedule_cron.isnot(None)).all():
        try:
            _scheduler.add_job(sync_connector, CronTrigger.from_crontab(conn.schedule_cron, timezone=tz),
                               args=[conn.id], id=f"connector-{conn.id}", replace_existing=True, max_instances=1)
        except ValueError as e:
            log.warning("Invalid cron for connector %s: %s", conn.name, e)

    ps = get_platform_settings(db)
    if ps.scan_cron:
        try:
            _scheduler.add_job(_scheduled_scan, CronTrigger.from_crontab(ps.scan_cron, timezone=tz),
                               id="platform-scan", replace_existing=True, max_instances=1)
        except ValueError as e:
            log.warning("Invalid platform scan cron: %s", e)

    _scheduler.add_job(_purge, CronTrigger(hour=3, minute=30, timezone=tz), id="purge", replace_existing=True)
    log.info("Scheduler reloaded: %d job(s).", len(_scheduler.get_jobs()))
