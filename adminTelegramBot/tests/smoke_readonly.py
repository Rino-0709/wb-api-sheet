"""Run explicitly against configured services; never poll or send Telegram messages.

Run from the admin bot directory: python tests/smoke_readonly.py
"""
import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select
from database.models import ClientSyncJob, User
from database.session import get_session
from database.engine import engine
from handlers import clients, jobs, snooze, health, start
from services.daily_summary import _build_summary_text, _build_nightly_report_text
from utils.messages import split_html


async def main():
    async with get_session() as session:
        job_id = (await session.execute(select(ClientSyncJob.id).order_by(ClientSyncJob.id.desc()).limit(1))).scalar()
        username = (await session.execute(select(User.username).where(User.username.is_not(None)).limit(1))).scalar()
    commands = [clients.cmd_clients, clients.cmd_cabinets, clients.cmd_events,
                clients.cmd_export_clients, clients.cmd_find_user, jobs.cmd_jobs,
                jobs.cmd_active, jobs.cmd_last_runs, jobs.cmd_job, snooze.cmd_snoozes,
                snooze.cmd_summary, health.cmd_health, start.cmd_grafana]
    for handler in commands:
        text = '/job ' + str(job_id or 1) if handler == jobs.cmd_job else '/find_user ' + (username or 'missing_test_user')
        message = SimpleNamespace(text=text, bot=SimpleNamespace(send_message=AsyncMock()),
                                  answer=AsyncMock(), answer_document=AsyncMock())
        await handler(message)
        assert message.answer.await_count + message.answer_document.await_count > 0
        for call in message.answer.call_args_list:
            assert len(call.args[0]) <= 4096
        message.bot.send_message.assert_not_awaited()
        print(handler.__name__, 'OK', flush=True)
    for build in [_build_summary_text, _build_nightly_report_text]:
        assert all(len(chunk) <= 3500 for chunk in split_html(await build()))
        print(build.__name__, 'OK', flush=True)
    await engine.dispose()


if __name__ == '__main__':
    asyncio.run(main())
