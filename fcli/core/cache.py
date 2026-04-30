"""Cache implementations - File-based with TTL support."""

import asyncio
import json
import time
from typing import Any

from ..utils.logger import get_logger
from .config import config
from .interfaces.cache import CacheABC

logger = get_logger("fcli.cache")


class FileCache(CacheABC):
    def __init__(self):
        self.file_path = config.data_dir / "cache.json"
        self._ensure_file()
        self._cache: dict[str, Any] = self._load()

    def _ensure_file(self):
        if not self.file_path.exists():
            self.file_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.file_path, "w") as f:
                json.dump({}, f)

    def _load(self) -> dict[str, Any]:
        try:
            with open(self.file_path) as f:
                return json.load(f)
        except (json.JSONDecodeError, FileNotFoundError):
            return {}

    def _save(self):
        with open(self.file_path, "w") as f:
            json.dump(self._cache, f, indent=2, ensure_ascii=False)

    async def _async_save(self):
        try:
            await asyncio.to_thread(self._save)
        except Exception as e:
            logger.error(f"Async save failed: {e}")

    def get(self, key: str) -> Any | None:
        if key in self._cache:
            entry = self._cache[key]
            if entry["expire_at"] > time.time():
                return entry["data"]
            else:
                del self._cache[key]
        return None

    def set(self, key: str, data: Any, ttl: int):
        self._cache[key] = {"data": data, "expire_at": time.time() + ttl}

    def delete(self, key: str):
        if key in self._cache:
            del self._cache[key]

    def clear(self):
        self._cache = {}

    async def async_get(self, key: str) -> Any | None:
        return self.get(key)

    async def async_set(self, key: str, data: Any, ttl: int):
        self.set(key, data, ttl)
        await self._async_save()

    async def async_delete(self, key: str):
        self.delete(key)
        await self._async_save()

    async def async_clear(self):
        self.clear()
        await self._async_save()


# Backward-compatible aliases
HybridCache = FileCache
