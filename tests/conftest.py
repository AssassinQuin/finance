"""Pytest configuration and fixtures."""

from collections.abc import AsyncGenerator

import pytest_asyncio

from fcli.core.config import Settings
from fcli.core.database import Database


@pytest_asyncio.fixture(scope="session")
async def db_setup() -> AsyncGenerator:
    """Setup database connection for tests."""
    settings = Settings()
    await Database.init(settings)
    yield
    await Database.close()
