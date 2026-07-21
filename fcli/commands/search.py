"""fcli search —— 统一资产搜索（股票/基金/指数）。

跨资产类型模糊匹配，复用 ``AssetSearchService``（DB 优先 → eastmoney suggest 兜底 → 回写）。
与 ``fcli market search`` 共用同一 service，实现零重复。
"""

from typing import Annotated

import typer

from ..core.container import container
from ..core.models import AssetMaster
from ..core.models.base import AssetType
from ..utils.command import run_command
from ..utils.presenter import ConsolePresenter

app = typer.Typer(help="统一资产搜索", context_settings={"help_option_names": ["-h", "--help"]})


def _parse_asset_types(raw: list[str] | None) -> list[AssetType] | None:
    """解析 ``-t`` 选项为 ``AssetType`` 列表。

    大小写不敏感（``stock``/``STOCK`` 均可）；非法值抛 ``typer.BadParameter``（R12）。
    返回 ``None`` 表示不限类型。
    """
    if not raw:
        return None
    valid = {t.value: t for t in AssetType}
    result: list[AssetType] = []
    for item in raw:
        key = item.strip().upper()
        if key not in valid:
            raise typer.BadParameter(f"未知资产类型 '{item}'，可选：STOCK/FUND/INDEX（大小写不敏感）")
        result.append(valid[key])
    return result


@app.callback(invoke_without_command=True)
def search(
    query: Annotated[str, typer.Argument(help="搜索关键词 (代码或名称，如 茅台/沪深300/600519/AAPL)")],
    type: Annotated[
        list[str] | None,
        typer.Option("--type", "-t", help="资产类型过滤 (STOCK/FUND/INDEX)，可多次指定"),
    ] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="返回结果数量")] = 30,
):
    """统一资产搜索 (股票/基金/指数) —— 跨资产模糊匹配

    示例:\n
        fcli search 茅台              # 名称搜股票\n
        fcli search 沪深300           # 同时返回 ETF + 市场指数\n
        fcli search 600519            # 代码直查\n
        fcli search AAPL              # 美股\n
        fcli search 黄金 -t FUND      # 只搜基金\n
    """
    asset_types = _parse_asset_types(type)
    results = run_command(_search(query, asset_types, limit), "搜索失败")

    if not results:
        ConsolePresenter.print_warning(f"未找到匹配的资产: {query}")
        return

    ConsolePresenter.print_asset_master_table(results)


async def _search(query: str, asset_types: list[AssetType] | None, limit: int) -> list[AssetMaster]:
    async with container.session():
        return await container.asset_search_service.search(query, asset_types, None, limit)
