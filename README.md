# FCLI

小而美的自选行情 / ETF 折溢价命令行工具。SQLite 单文件存储，零服务依赖。

## 安装

```bash
pip install -e .        # 或 uv pip install -e .
```

## 使用（全部命令）

```bash
fcli                              # 关注列表行情（价格/涨跌/振幅/累计收益/溢价，多源路由）
fcli --refresh                    # 强制刷新低频数据（历史平时按代码增量；本命令全量重拉 5 年）
fcli watchlist add 513100 159612  # 添加自选（纯代码；自动回填历史价格/净值）
fcli watchlist rm 513100          # 删除
fcli watchlist ls                 # 列表
fcli watchlist clear              # 清空
fcli premium                      # ETF 折溢价历史 + 今年/近3年/历史百分位
                                  # 默认 = watchlist 中的场内 ETF
fcli premium 513100 159659 --since 2023-11-03   # 指定代码 + 3 年回填
fcli gold                         # 黄金月度复核（伦敦金/200日均线 + FRED/ECB宏观 + IMF央行净购金）
fcli gold --skip-imf              # 跳过 IMF 快查金价与宏观
fcli gold --save /tmp/gold-snap   # 同时落盘原始 JSON 快照
```

`fcli` 等价于 `python -m fcli`。

## 数据与口径

- **存储**：`~/.fcli/fcli.db`（SQLite 单文件）+ `~/.fcli/watchlist.json`；无服务器、无 PG
- **行情源**：东财 → 新浪 → 易天富估算 → 基金净值，按能力声明自动路由与降级
- **折溢价口径**：T 日收盘价 ÷ T 日官方单位净值（QDII 净值滞后 T+1~T+2，为官方/套利口径；App 的实时估算口径与本工具数字有结构性差异，属正常）

## 配置（可选，`.env`）

```bash
FCLI_LOG_LEVEL=INFO
FCLI_DATA_DIR=~/.fcli        # watchlist/db/cache 共同根目录
FCLI_QUOTE_PRIORITY=["eastmoney","sina","etf88","fund_nav"]
FCLI_SYNC_TTL=43200          # 低频数据同步缓存 TTL（秒，默认 12 小时）
FRED_API_KEY=...             # 可选，fcli gold 拉取 FRED 宏观序列（也支持 FCLI_FRED_API_KEY）
```

## 开发

```bash
python -m pytest tests/ -q        # 91 用例
ruff check --fix && ruff format
python -m mypy src/fcli/
```

架构与决策记录见 `AGENTS.md`；v6 重构 spec/plan 见 `docs/superpowers/`。
