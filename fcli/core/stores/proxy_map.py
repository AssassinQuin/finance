"""场外基金 → 代理 ETF 映射存储 (~/.fcli/fund_proxy.json)。

独立于 watchlist:换 watchlist 不丢映射;可手编 JSON,也可由 ``fcli proxy`` 命令维护。
文件格式: ``{"mappings": {"000218": "518800", ...}}``。
损坏/缺失时返回空映射,不抛(R12 兜底)。
"""

import asyncio
import json
import os
import tempfile
from pathlib import Path


class ProxyMapStore:
    """fund_code → etf_code 映射的文件存储。"""

    def __init__(self, file_path: Path | None = None):
        self._file = file_path if file_path is not None else Path.home() / ".fcli" / "fund_proxy.json"
        self._dir = self._file.parent
        self._dir.mkdir(parents=True, exist_ok=True)

    def _read_sync(self) -> dict[str, str]:
        if not self._file.exists():
            return {}
        try:
            with open(self._file, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            return {}
        mappings = data.get("mappings", {}) if isinstance(data, dict) else {}
        # 只保留 str→str,丢弃脏数据
        return {k: v for k, v in mappings.items() if isinstance(k, str) and isinstance(v, str)}

    def _write_sync(self, mappings: dict[str, str]) -> None:
        fd, tmp = tempfile.mkstemp(dir=self._dir, prefix="fund_proxy_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"mappings": mappings}, f, indent=2, ensure_ascii=False)
            os.replace(tmp, self._file)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    async def get(self, code: str) -> str | None:
        return (await asyncio.to_thread(self._read_sync)).get(code)

    async def set(self, code: str, etf_code: str) -> None:
        mappings = await asyncio.to_thread(self._read_sync)
        mappings[code] = etf_code
        await asyncio.to_thread(self._write_sync, mappings)

    async def remove(self, code: str) -> bool:
        mappings = await asyncio.to_thread(self._read_sync)
        if code not in mappings:
            return False
        del mappings[code]
        await asyncio.to_thread(self._write_sync, mappings)
        return True

    async def list_all(self) -> dict[str, str]:
        return await asyncio.to_thread(self._read_sync)
