"""Каждый интеграционный тест получает собственную схему PostgreSQL."""

import asyncio
import json
import os
import secrets
import unittest
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from python_labs.application import build_app
from python_labs.backend.api import create_app
from python_labs.backend.config import Principal, Settings
from python_labs.backend.database import engine_for
from python_labs.backend.executor import Adapter
from python_labs.backend.queue import JobQueue
from python_labs.backend.service import JobService

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
STUDENT = Principal("student", "u1")
OTHER_STUDENT = Principal("student", "u2")
TEACHER = Principal("teacher", "t1", ("even",))
OTHER_TEACHER = Principal("teacher", "t2", ("total",))
SUBMISSIONS = [json.loads(row) for row in (DATA / "submissions.jsonl").read_text().splitlines()]


def migrate(conn: Connection, revision: str) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["connection"] = conn
    command.upgrade(config, revision)


async def wait_job(client: httpx.AsyncClient, job_id: str, *states: str) -> dict[str, Any]:
    async with asyncio.timeout(8):
        while True:
            result = await client.get(f"/jobs/{job_id}")
            result.raise_for_status()
            payload: dict[str, Any] = result.json()
            if payload["status"] in states:
                return payload
            # Только опрос HTTP. Порядок событий контролируют барьеры в адаптере.
            await asyncio.sleep(0.01)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "нужна отдельная TEST_DATABASE_URL")
class PostgresCase(unittest.IsolatedAsyncioTestCase):
    revision = "head"

    async def asyncSetUp(self) -> None:
        url = os.environ["TEST_DATABASE_URL"]
        self.admin = engine_for(url)
        self.addAsyncCleanup(self.admin.dispose)
        self.schema = "labs_test_" + uuid4().hex
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA "{self.schema}"'))
        self.addAsyncCleanup(self.drop_schema)
        self.engine = engine_for(url, schema=self.schema)
        self.addAsyncCleanup(self.engine.dispose)
        async with self.engine.begin() as conn:
            await conn.run_sync(migrate, self.revision)
        self.tokens = {
            actor: secrets.token_hex(16)
            for actor in (STUDENT, OTHER_STUDENT, TEACHER, OTHER_TEACHER)
        }
        self.settings = Settings(
            url,
            {token: actor for actor, token in self.tokens.items()},
            assignments=DATA / "assignments.json",
            concurrency_limit=1,
            queue_limit=1,
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.queue = JobQueue(self.sessions)
        self.service = JobService(
            self.sessions, build_app(self.settings.assignments).assignments, 1
        )

    async def drop_schema(self) -> None:
        async with self.admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{self.schema}" CASCADE'))

    def auth(self, actor: Principal) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.tokens[actor]}"}

    @asynccontextmanager
    async def client(self, adapter: Adapter | None = None) -> AsyncIterator[httpx.AsyncClient]:
        app = create_app(self.settings, engine=self.engine, adapter=adapter)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
                headers=self.auth(STUDENT),
            ) as client,
        ):
            yield client
