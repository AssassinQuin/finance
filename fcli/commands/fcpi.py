"""fcli fcpi —— 金融危机压力指数命令。

把 BIS AI 泡沫 + 对冲基金杠杆 + 中美利差等信号合成为 0-100 分 + 红黄绿灯，
用于持续追踪全球金融危机压力（详见 datastore/themes/cn-low-rate-outlook/FCPI 设计文档）。
"""

from typing import Annotated

import typer

from ..core.container import container
from ..utils.command import run_command
from ..utils.presenter import ConsolePresenter

app = typer.Typer(help="金融危机压力指数", context_settings={"help_option_names": ["-h", "--help"]})


def _parse_overrides(items: list[str] | None) -> dict[str, float]:
    """解析 --override key=value 列表为 dict。无效项警告并跳过。"""
    result: dict[str, float] = {}
    if not items:
        return result
    for item in items:
        if "=" not in item:
            ConsolePresenter.print_warning(f"忽略无效 override（需 key=value）: {item}")
            continue
        key, _, val = item.partition("=")
        key = key.strip()
        try:
            result[key] = float(val)
        except ValueError:
            ConsolePresenter.print_warning(f"忽略无效 override 值（需数字）: {item}")
    return result


@app.callback(invoke_without_command=True)
def index(
    override: Annotated[
        list[str] | None,
        typer.Option("--override", "-o", help="覆盖指标值，格式 key=value（可多次）。可用 key 见 fcli fcpi 报告的指标列"),
    ] = None,
    save: Annotated[bool, typer.Option("--save", "-s", help="存当日历史快照")] = False,
):
    """金融危机压力指数 (FCPI) —— 5 维合成 0-100 分 + 红黄绿灯

    示例:\n
        fcli fcpi                              # 计算当前 FCPI\n
        fcli fcpi --override basis_trade=900   # 覆盖基差交易规模（$B）\n
        fcli fcpi -o move=115 -o vix=20        # 多指标覆盖\n
        fcli fcpi --save                       # 存历史快照\n
        fcli fcpi history                      # 历史趋势图\n

    需手动获取的 [默认] 指标（用 --override 覆盖，数据源见 README FCPI 章节）:\n
        basis_trade     基差交易($B)            Fed FEDS Notes (季度)\n
        hf_treasury     对冲基金Treasury暴露($B) Fed FEDS Notes (季度)\n
        private_credit  私募信贷($B)            BIS AER (季度)\n
        move            MOVE指数                ICE/新闻 (月度)\n
    """
    overrides = _parse_overrides(override)
    run_command(_index(overrides, save), "获取 FCPI 数据失败")


async def _index(overrides: dict[str, float], save: bool) -> None:
    async with container.session():
        with ConsolePresenter.status("计算金融危机压力指数..."):
            analysis = await container.fcpi_service.get_fcpi_analysis(overrides=overrides)
        if not analysis:
            ConsolePresenter.print_warning("FCPI 计算失败")
            return

        ConsolePresenter.print_fcpi_report(analysis)

        if save:
            ok = await container.fcpi_service.save_snapshot(analysis)
            if ok:
                ConsolePresenter.print_success("已保存 FCPI 当日快照")
            else:
                ConsolePresenter.print_warning("快照未保存（DB 未启用或写入失败）")


@app.command()
def history(
    limit: Annotated[int, typer.Option("-m", "--limit", help="显示快照数")] = 30,
):
    """FCPI 历史趋势图（需先 fcli fcpi --save 存过快照）

    示例:\n
        fcli fcpi history\n
        fcli fcpi history -m 12\n
    """
    run_command(_history(limit), "获取 FCPI 历史失败")


async def _history(limit: int) -> None:
    async with container.session():
        with ConsolePresenter.status("获取历史快照..."):
            data = await container.fcpi_service.get_fcpi_history(limit=limit)
        if data:
            ConsolePresenter.print_fcpi_chart(data)
        else:
            ConsolePresenter.print_warning("暂无历史快照，先用 fcli fcpi --save 存一条")
