#!/usr/bin/env python3

import typer

from fcli.commands.market import app as market_app
from fcli.commands.watchlist import app as watchlist_app

app = typer.Typer(
    name="fcli",
    help="FCLI - 命令行金融工具",
    add_completion=False,
    rich_markup_mode="rich",
    context_settings={"help_option_names": ["-h", "--help"]},
)


@app.callback(invoke_without_command=True)
def main(ctx: typer.Context):
    """FCLI - 命令行金融工具

    默认行为：查询所有自选行情 (等同于 'fcli watchlist')
    """
    if ctx.invoked_subcommand is not None:
        return

    from fcli.commands.watchlist import query_quotes

    query_quotes(ctx)


app.add_typer(watchlist_app, name="watchlist", help="自选管理 (add/rm/ls/clear)")
app.add_typer(market_app, name="market", help="ETF 折溢价 (premium/history)")

if __name__ == "__main__":
    app()
