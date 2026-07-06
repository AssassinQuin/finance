"""数据管理命令（刷新资产主表等）。

当前命令：
- ``refresh-master``: 全量刷新 asset_master 表（A股/港股/美股股票 + 全球指数 + funds 镜像）

示例:
    fcli data refresh-master
    fcli data refresh-master -m cn
    fcli data refresh-master -m cn -m hk
"""

from typing import Annotated

import typer
from rich.table import Table

from ..core.container import container
from ..core.models.base import Market
from ..utils.base_presenter import console
from ..utils.command import run_command

app = typer.Typer(help="数据管理（刷新 asset_master 等）", context_settings={"help_option_names": ["-h", "--help"]})


@app.command("refresh-master")
def refresh_master(
    markets: Annotated[
        list[str],
        typer.Option(
            "--market",
            "-m",
            help="限定刷新的市场 (cn/hk/us)，可重复指定；默认全部 + 指数 + funds 镜像",
        ),
    ] = [],  # noqa: B006 — Typer 需要可变默认值来允许多次 -m 选项
) -> None:
    """全量刷新 asset_master 表（A股/港股/美股股票 + 全球指数 + funds 镜像）

    单目标失败不阻塞其他（R12 显性化）：返回表格中用 ❌ 标记失败项。

    示例:
        fcli data refresh-master
        fcli data refresh-master -m cn
        fcli data refresh-master -m cn -m hk
    """
    market_list = [Market(m) for m in markets] if markets else None
    result = run_command(_refresh(market_list), "刷新 asset_master 失败")
    _print_refresh_result(result)


async def _refresh(markets: list[Market] | None) -> dict[str, int]:
    async with container.session():
        return await container.asset_search_service.refresh_master(markets)


def _print_refresh_result(result: dict[str, int]) -> None:
    table = Table(title="asset_master 刷新结果")
    table.add_column("目标", style="bold")
    table.add_column("行数")
    for k, v in result.items():
        marker = "[red]❌[/red]" if v < 0 else "[green]✓[/green]"
        table.add_row(k, f"{marker} {v}")
    console.print(table)
