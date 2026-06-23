"""Market command - fund search and detail."""

from typing import Annotated

import typer

from ..core.container import container
from ..core.models import Fund, FundType
from ..utils.command import run_command
from ..utils.presenter import ConsolePresenter

app = typer.Typer(help="基金市场", context_settings={"help_option_names": ["-h", "--help"]})

POPULAR_FUNDS = ["510300", "159915", "513100", "513500", "518880"]


@app.callback(invoke_without_command=True)
def main(ctx: typer.Context):
    """基金市场 (默认命令 = 显示热门基金)

    示例:
        fcli market              # 5 只热门指数基金
        fcli market search 沪深 300
        fcli market detail 510300
        fcli market update
    """
    if ctx.invoked_subcommand is not None:
        return
    run_command(_popular(), "获取热门基金失败")


async def _popular() -> None:
    async with container.session():
        with ConsolePresenter.status("获取热门基金..."):
            funds: list[Fund] = []
            for code in POPULAR_FUNDS:
                fund = await container.fund_service.get_by_code(code)
                if fund:
                    funds.append(fund)
        if not funds:
            ConsolePresenter.print_warning("暂无基金数据，使用 'fcli market update' 初始化")
            return
        ConsolePresenter.print_fund_table(funds)


@app.command()
def search(
    query: Annotated[str, typer.Argument(help="搜索关键词 (代码或名称)")],
    type: Annotated[str | None, typer.Option("--type", "-t", help="基金类型 (INDEX/ETF/FUND)")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="返回结果数量")] = 20,
):
    """搜索基金

    示例:
        fcli market search 沪深 300
        fcli market search 510300 -t ETF
        fcli market search 黄金 -n 5
    """
    fund_type_enum = None
    if type:
        fund_type_enum = FundType(type.upper())

    funds = run_command(_search_funds(query, fund_type_enum, limit), "搜索失败")

    if not funds:
        ConsolePresenter.print_warning("未找到匹配的基金")
        return

    ConsolePresenter.print_fund_table(funds)


@app.command()
def detail(
    code: Annotated[str, typer.Argument(help="基金代码")],
):
    """查看基金详情

    示例:
        fcli market detail 510300
    """
    fund = run_command(_get_fund_detail(code), "查询失败")

    if not fund:
        ConsolePresenter.print_error(f"未找到基金: {code}")
        return

    ConsolePresenter.print_fund_detail(fund)


@app.command()
def update(
    type: Annotated[str | None, typer.Option("--type", "-t", help="基金类型 (INDEX/ETF/FUND)")] = None,
    force: Annotated[bool, typer.Option("--force", "-f", help="强制更新")] = False,
):
    """更新基金数据

    示例:
        fcli market update
        fcli market update -t ETF
        fcli market update -f
    """
    ConsolePresenter.print_info("正在更新基金数据...")
    count = run_command(_update_fund_data(type, force), "更新失败")

    if count > 0:
        ConsolePresenter.print_success(f"成功更新 {count} 只基金")
    else:
        ConsolePresenter.print_warning("未更新任何基金")


async def _search_funds(query: str, fund_type: FundType | None, limit: int) -> list[Fund]:
    async with container.session():
        return await container.fund_service.search(query, fund_type, limit)


async def _get_fund_detail(code: str) -> Fund | None:
    async with container.session():
        return await container.fund_service.get_by_code(code)


async def _update_fund_data(type: str | None, force: bool) -> int:
    async with container.session():
        return await container.fund_service.update_fund_data(type, force=force)
