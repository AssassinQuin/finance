"""Base store class with common database operation patterns."""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel

from ...utils.logger import get_logger
from ..database import Database

T = TypeVar("T", bound=BaseModel)


class BaseStore(Generic[T]):
    """统一 Store 基类，封装 DB 可用检查 + 常见查询模式。

    子类需实现 `_row_to_model(row) -> T`。
    """

    _logger_name: str = ""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if not cls._logger_name:
            cls._logger_name = f"fcli.stores.{cls.__name__.lower()}"

    @property
    def _logger(self) -> Any:
        return get_logger(self._logger_name)

    @property
    def is_enabled(self) -> bool:
        """DB 是否可用（委托给 Database 模块）。供 service 层查询使用。"""
        return Database.is_enabled()

    def _row_to_model(self, row: Any) -> T:
        raise NotImplementedError

    async def _fetch_one(self, sql: str, *args: Any) -> T | None:
        """执行查询，返回单条模型或 None。DB 不可用时返回 None 并记录 warning。"""
        if not Database.is_enabled():
            self._logger.warning("DB not enabled, _fetch_one returning None")
            return None
        row = await Database.fetch_one(sql, *args)
        if not row:
            return None
        return self._row_to_model(row)

    async def _fetch_all(self, sql: str, *args: Any) -> list[T]:
        """执行查询，返回模型列表。DB 不可用时返回空列表并记录 warning。"""
        if not Database.is_enabled():
            self._logger.warning("DB not enabled, _fetch_all returning []")
            return []
        rows = await Database.fetch_all(sql, *args)
        return [self._row_to_model(row) for row in rows]

    async def _fetch_raw_one(self, sql: str, *args: Any) -> dict | None:
        """执行查询，返回原始 dict 或 None。"""
        if not Database.is_enabled():
            self._logger.warning("DB not enabled, _fetch_raw_one returning None")
            return None
        row = await Database.fetch_one(sql, *args)
        return dict(row) if row else None

    async def _fetch_raw_all(self, sql: str, *args: Any) -> list[dict]:
        """执行查询，返回原始 dict 列表。"""
        if not Database.is_enabled():
            self._logger.warning("DB not enabled, _fetch_raw_all returning []")
            return []
        rows = await Database.fetch_all(sql, *args)
        return [dict(row) for row in rows]

    async def _execute(self, sql: str, *args: Any) -> bool:
        """执行写操作。DB 不可用时返回 False 并记录 warning。"""
        if not Database.is_enabled():
            self._logger.warning("DB not enabled, _execute returning False")
            return False
        await Database.execute(sql, *args)
        return True

    async def _execute_many(self, sql: str, args_list: list[tuple]) -> int:
        """批量执行。DB 不可用时返回 0 并记录 warning。"""
        if not Database.is_enabled() or not args_list:
            if not args_list:
                return 0
            self._logger.warning("DB not enabled, _execute_many returning 0")
            return 0
        await Database.execute_many(sql, args_list)
        return len(args_list)

    async def _safe_execute(self, sql: str, *args: Any, error_msg: str = "") -> bool:
        """带异常捕获的执行。"""
        try:
            return await self._execute(sql, *args)
        except Exception as e:
            self._logger.error(f"{error_msg}: {e}")
            return False

    async def _safe_execute_many(self, sql: str, args_list: list[tuple], error_msg: str = "") -> int:
        """带异常捕获的批量执行。"""
        try:
            return await self._execute_many(sql, args_list)
        except Exception as e:
            self._logger.error(f"{error_msg}: {e}")
            return 0
