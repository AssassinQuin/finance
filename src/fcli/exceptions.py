"""FCLI 异常（v6 精简：仅保留实际使用的异常）。"""


class FcliError(Exception):
    """FCLI 基础异常。"""

    def __init__(self, message: str, *, context: dict | None = None) -> None:
        super().__init__(message)
        self.context = context or {}


class AssetNotFoundError(FcliError):
    """资产未找到（watchlist add 未知代码等，R12 显性化）。"""

    def __init__(self, message: str, *, context: dict | None = None) -> None:
        super().__init__(message, context=context)


__all__ = ["FcliError", "AssetNotFoundError"]
