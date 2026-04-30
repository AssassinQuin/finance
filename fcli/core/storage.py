"""Storage implementations - File-based JSON storage."""

import asyncio
import json
import os
import tempfile
from pathlib import Path

from .interfaces.storage import StorageABC
from .models import Asset


class FileStorage(StorageABC):
    def __init__(self):
        self.storage_dir = Path.home() / ".fcli"
        self.storage_file = self.storage_dir / "watchlist.json"
        self._ensure_storage_dir()

    def _ensure_storage_dir(self):
        self.storage_dir.mkdir(parents=True, exist_ok=True)

    def _atomic_write(self, data: dict):
        fd, temp_path = tempfile.mkstemp(dir=self.storage_dir, prefix="watchlist_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False, default=str)
            os.replace(temp_path, self.storage_file)
        except Exception:
            if os.path.exists(temp_path):
                os.unlink(temp_path)
            raise

    def _read_json(self) -> dict:
        if not self.storage_file.exists():
            return {"assets": []}
        try:
            with open(self.storage_file, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return {"assets": []}

    async def load(self) -> list[Asset]:
        data = await asyncio.to_thread(self._read_json)
        assets = []
        for asset_dict in data.get("assets", []):
            try:
                assets.append(Asset(**asset_dict))
            except Exception:
                continue
        return assets

    async def save(self, assets: list[Asset]):
        data = {"assets": [asset.model_dump() for asset in assets]}
        await asyncio.to_thread(self._atomic_write, data)

    async def add(self, asset: Asset) -> bool:
        assets = await self.load()
        if any(a.code == asset.code for a in assets):
            return False
        assets.append(asset)
        await self.save(assets)
        return True

    async def remove(self, code: str) -> bool:
        assets = await self.load()
        original_count = len(assets)
        assets = [a for a in assets if a.code != code]
        if len(assets) < original_count:
            await self.save(assets)
            return True
        return False

    async def get(self, code: str) -> Asset | None:
        assets = await self.load()
        for asset in assets:
            if asset.code == code:
                return asset
        return None

    async def clear(self) -> int:
        assets = await self.load()
        count = len(assets)
        if count > 0:
            await self.save([])
        return count


# Backward-compatible aliases
HybridStorage = FileStorage
