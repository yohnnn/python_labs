from asyncpg.exceptions import PostgresError  # type: ignore[import-untyped]
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

STORAGE_ERRORS = (SQLAlchemyError, PostgresError, OSError)


def engine_for(url: str, *, schema: str = "public") -> AsyncEngine:
    return create_async_engine(
        url,
        pool_pre_ping=True,
        hide_parameters=True,
        pool_timeout=5,
        connect_args={
            "timeout": 3,
            "command_timeout": 10,
            "server_settings": {"search_path": schema},
        },
    )
