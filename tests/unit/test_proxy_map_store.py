"""ProxyMapStore 单元测试。"""
from pathlib import Path

import pytest

from fcli.core.stores.proxy_map import ProxyMapStore


@pytest.fixture
def store(tmp_path: Path) -> ProxyMapStore:
    return ProxyMapStore(file_path=tmp_path / "fund_proxy.json")


class TestProxyMapStore:
    async def test_get_missing_file_returns_none(self, store: ProxyMapStore):
        assert await store.get("000218") is None

    async def test_set_and_get_roundtrip(self, store: ProxyMapStore):
        await store.set("000218", "518800")
        assert await store.get("000218") == "518800"

    async def test_set_overwrites(self, store: ProxyMapStore):
        await store.set("000218", "518800")
        await store.set("000218", "159934")
        assert await store.get("000218") == "159934"

    async def test_remove_existing(self, store: ProxyMapStore):
        await store.set("000218", "518800")
        assert await store.remove("000218") is True
        assert await store.get("000218") is None

    async def test_remove_missing_returns_false(self, store: ProxyMapStore):
        assert await store.remove("000218") is False

    async def test_list_all(self, store: ProxyMapStore):
        await store.set("000218", "518800")
        await store.set("003376", "511210")
        assert await store.list_all() == {"000218": "518800", "003376": "511210"}

    async def test_corrupt_json_returns_empty(self, tmp_path: Path):
        f = tmp_path / "fund_proxy.json"
        f.write_text("{not valid json", encoding="utf-8")
        store = ProxyMapStore(file_path=f)
        assert await store.list_all() == {}
        assert await store.get("000218") is None
