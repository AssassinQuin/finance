# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

FCLI is a CLI financial tool (`fcli`) for querying A-share, HK, US stocks, mutual funds, forex, and gold reserves. Built with Python 3.10+, async throughout, Typer for CLI, Pydantic v2 for models, PostgreSQL for persistence with JSON file fallback.

## Development Commands

```bash
# Run the CLI
python run.py                          # default: query watchlist
python run.py -h                       # help

# Tests
pytest                                 # all tests
pytest tests/unit/test_gold_cmd.py     # single test file
pytest -k "test_watchlist"             # by name pattern

# Lint & Format
ruff check fcli                        # lint
ruff check fcli --fix                  # auto-fix
ruff format fcli                       # format

# Type check
mypy fcli                              # strict mode (disallow_untyped_defs, etc.)
```

## Database Setup

PostgreSQL runs in Docker. Config file: `/Users/ganjie/skills/dockerfile/postgres/docker-compose.yml`.

```bash
# Start database
cd /Users/ganjie/skills/dockerfile/postgres && docker compose up -d

# Connection (matches .env)
host=127.0.0.1 port=5432 user=postgres db=fcli
```

Tables (V4): `gold_reserves`, `gpr_history`, `fx_rates`, `gold_supply_demand`, `funds`. No JOINs, single-table queries only. Watchlist uses `~/.fcli/watchlist.json` (no DB table).

## Architecture

Layered design with dependency injection:

```
run.py → CLI (commands/) → Services (services/) → Container (core/container.py) → Data Sources / Stores / Infra
```

- **Container** (`core/container.py`): Lazy-loaded singleton DI. All services constructed here. Replaceable dependencies for testing.
- **Services** (`services/`): Business logic. Each service receives its dependencies (scrapers, cache, stores) via constructor injection.
- **Scrapers** (`services/scrapers/`): Data source layer. `BaseScraper[T]` generic pattern. `QuoteSourceABC` / `ForexSourceABC` for quote and forex sources. Multiple sources with fallback.
- **Stores** (`core/stores/`): Data access layer. Single-table queries only (no JOINs). All stores extend `BaseStore[T]` generic base class. PostgreSQL via asyncpg.
- **Models** (`core/models/`): Pydantic v2 domain models. `Asset`, `AssetType`, `Market`, `GoldReserve`, `GPRHistory`, `Fund`, `WatchlistAssetDB`, etc.
- **Interfaces** (`core/interfaces/`): Protocol and ABC definitions for cache, database, http, source, storage.
- **Cache** (`core/cache.py`): `FileCache` — file-based cache with TTL support. Dynamic TTL via `AssetTypeCacheStrategy`.
- **Storage** (`core/storage.py`): `FileStorage` — file-based JSON storage for watchlist.
- **Config** (`core/config.py`): Nested Pydantic Settings. Env prefix `FCLI_`, nested delimiter `__` (e.g., `FCLI__DB__HOST`).
- **Code Mapper** (`core/code_mapper.py`): Unified code↔api_code/secid conversion across markets.

## Key Patterns

- All I/O is async (`asyncio`). Services use `async def` throughout.
- Scraper results are wrapped in `ScraperResult[T]` with status and error info.
- Quote sources are tried in priority order with fallback (`datasource.quote_priority`).
- The global `container` singleton in `core/container.py` is the single source of truth for wiring.
- CLI commands import from `container` and call service methods.

## Code Style

- Strict mypy: all functions must have type annotations (`->` return types required).
- Ruff with line-length 120. Rules: E, W, F, I, B, C4, UP.
- Chinese docstrings and comments are used throughout.
- Snake_case for variables/functions, PascalCase for classes, UPPER_CASE for constants.
- Pydantic model fields use `Field(default=..., description="...")`.
