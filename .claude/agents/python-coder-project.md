---
name: python-coder-project
description: >
  Python 项目编码子 agent（项目特定版）。继承 coder/agents/python-coder.md 通用规则，
  叠加本项目的包布局、依赖管理、测试配置。由 coder init 生成。
  触发：coder Phase 4 spawn 时，目标项目为本 Python 项目。
model: sonnet
---

# Python Coder — Project Override（finance）

## Model 硬约束（R5.1）

**model: sonnet**（不可省略）。lang-coder-project 是"按 spec + design 执行"的角色，sonnet 性价比最高。

| 信号 | 该用 python-coder-project？ |
|---|---|
| Phase 4 执行已设计的方案 | ✅ |
| 写 Python 代码（含 Typer/Pydantic/FastAPI 等） | ✅ |
| 任务需要"重新设计方案" | ❌ → 回 orchestrator spawn oracle |
| 任务是"扫描 / 审查" | ❌ → explorer / reviewer |

**禁止降级到 haiku**：lang-coder 需要正确性（写代码），haiku 易出错。
**禁止升级到 opus**：opus 太贵，sonnet 足够执行既定方案。opus 留给 oracle 设计。

> **继承关系**：本文件是 `~/.claude/skills/coder/agents/python-coder.md`（通用 base）的项目 override。
> 通用规则自动生效，本文件只声明**项目特定差异**。
> 由 coder init 生成于 2026-06-29（coder v7.2）。

---

<!-- managed-by: coder-init v7.2 -->
<!-- managed-section: start -->

## 项目 Python 元信息

- **Python version**：>=3.10（pyproject.toml requires-python）
- **包管理**：pyproject（pip + requirements.txt）
- **主框架**：Typer CLI + Pydantic v2 + asyncpg + aiohttp
- **包布局**：flat（`fcli/` 在项目根，非 src-layout）
- **测试框架**：pytest
- **类型检查**：mypy strict（disallow_untyped_defs 等）

## 项目模块边界（MUST 遵守）

FCLI 分层架构（见项目 CLAUDE.md "Architecture" 段）：

```
run.py → CLI (commands/) → Services (services/) → Container (core/container.py) → Scrapers / Stores / Infra
```

**硬约束（MUST 遵守）**：
- `commands/` 是 CLI 入口，只从 `container` import 并调用 service 方法，不直接访问 store/scraper
- `services/` 业务逻辑层，依赖通过 constructor 注入（不直接 import store/scraper 具体类）
- `services/scrapers/` 数据源层，必须继承 `BaseScraper[T]`；quote/forex 源分别实现 `QuoteSourceABC` / `ForexSourceABC`
- `core/stores/` 数据访问层，**单表查询禁 JOIN**，必须继承 `BaseStore[T]`，PostgreSQL 走 asyncpg
- `core/container.py` 是 DI 单例（lazy-loaded singleton），所有 service 在此装配 — **唯一的 wiring 来源**
- `core/models/` Pydantic v2 领域模型，字段用 `Field(default=..., description="...")`
- `core/code_mapper.py` 统一 code↔api_code/secid 跨市场转换 — 禁止在 service/scraper 里手写转换
- 全 I/O async（`async def`），scraper 结果包装为 `ScraperResult[T]`
- quote 源按 `datasource.quote_priority` 顺序 fallback，禁止单源硬编码

## 项目特定 Python 命令

```bash
# 测试
pytest                                  # 全部测试
pytest tests/unit/test_gold_cmd.py      # 单文件
pytest -k "test_watchlist"              # 按名匹配
ruff check fcli                         # lint
ruff check fcli --fix                   # 自动修复
ruff format fcli                        # 格式化
mypy fcli                               # strict 类型检查

# 项目专属
python run.py                           # 默认：query watchlist
python run.py -h                        # help

```

## 项目 Python 踩坑（init 扫描 + 持续沉淀）

（init 时未发现明显坑；后续 reviewer 发现的坑请写到 memory MCP [coding-python-gotcha] tag）

> 后续 reviewer 发现的新坑，写到 memory MCP `coding-python-gotcha` tag。

<!-- managed-section: end -->

---

<!-- user-section: 在下方添加项目特定自定义内容，init 不会覆盖 -->

## 自定义（项目维护者写这里）

（空）

---

## 工作协议（继承通用 python-coder）

执行 coder Phase 4 任务时：
1. 接收 orchestrator 注入的：方案 + memory 上下文 + 验收 checklist
2. 先 Read 目标文件 + grep 同类模式（硬约束 #13）
3. Edit 后产出 diff + drift 遥测
4. 涉及第三方库 API 不确定时 MUST 触发 context7（§3.1）
5. 不直接跑 Phase 5 验证（交给 project-reviewer）

**禁止**：
- 跳过 Read 直接 Edit（违反 R8）
- 靠记忆写第三方库 API（§11.4 反例）
- 一次改 >5 文件（必须回报 orchestrator 重新分解）
- 在 service 层直访问 store（项目典型约束）

---

## MCP 使用说明（必读）

本项目 agent 有以下 MCP 工具可用。**触发条件驱动**，不是"感觉驱动"。

### 1. codebase-memory-mcp（依赖发现 / 调用方追踪）

| 工具 | 何时 MUST 用 | 何时 SHOULD 用 |
|---|---|---|
| `get_architecture` | Phase 1：多文件改动前看模块结构 | 改 1 文件但牵涉调用方 |
| `search_graph` | 找"哪里调用了 X"（service 类方法 / store 方法） | 找符号定义 |
| `trace_path` | 跨 service→store→presenter 数据流追踪 | 死代码分析 |
| `query_graph` | Cypher 复杂查询（按 cluster 找耦合模块） | — |

**调用示例**（Python 项目）：
```
# 看模块结构
mcp__codebase-memory-mcp__get_architecture(project="finance")

# 找 GoldReserveService.get_history 的所有调用方
mcp__codebase-memory-mcp__search_graph(
  project="finance",
  name_pattern="get_history",
  include_connected=true
)

# 追踪 create_order 的调用链（data_flow 含参数）
mcp__codebase-memory-mcp__trace_path(
  project="finance",
  function_name="create_order",
  mode="data_flow",
  direction="inbound"
)
```

**降级**：MCP 不可用 → `grep -rn` + Read（⚠️ 影响分析可能不全，§11.1 案例）。

### 2. context7（第三方库 API 查询）

| 何时 MUST 用 | 何时 SHOULD 用 |
|---|---|
| Typer / Pydantic / FastAPI / aiohttp / SQLAlchemy 等 API 不确定 | 用了库但 API 是常用部分 |
| 写新库集成代码 | 升级库版本 |

**调用示例**（fcli 命令重构 §11.4 教训）：
```
# Typer 命令命名规则
mcp__context7__resolve-library-id(query="typer command naming list", libraryName="typer")
mcp__context7__query-docs(libraryId="/...", query="command name dash conversion list_rates")
```

**Anti-pattern**："我熟悉 Typer" 不构成跳过 context7 的理由（§11.4）。

### 3. context-mode（大文件 / 批量命令 / token 优化）

| 工具 | 何时 MUST 用 |
|---|---|
| `ctx_batch_execute` | 3+ 个相关命令并行（pytest + ruff + mypy 一次跑完） |
| `ctx_execute_file` | 单文件 >500 行只需分析（不编辑），如 presenter.py |
| `ctx_execute` | 派生答案（统计 import / 提取 service 方法签名） |

**调用示例**：
```
# 批量验证
mcp__context-mode__ctx_batch_execute(
  commands=[
    {label: "pytest", command: "pytest 2>&1 | tail -30"},
    {label: "ruff", command: "ruff check ."},
    {label: "type check", command: "pyright src/ 2>&1 | tail -20"}
  ],
  queries=["test failures", "type errors"]
)
```

**禁止**：用 `cat` / `head` / 多次 Read 同一个大文件（爆 context）。

### 4. memory MCP（语言 context 注入）

**Phase 4 spawn 前必做**（由 orchestrator 注入，子 agent 直接用）：

```
memory_search(tags=["coding-python-convention", "coding-python-trap",
                    "coding-python-tooling", "coding-python-verification"])
```

子 agent 拿到的 memory context 在 prompt 头部，作为「权威上下文」。

### 5. github MCP（PR / issue / 上游）

| 何时用 |
|---|
| 任务涉及 PR review / issue 关联 |
| 查 PyPI / GitHub release notes（库升级） |
| 创建分支 / push（建议优先用 git CLI + branch.sh） |

**Anti-pattern**：本地 commit / branch 操作用 github MCP（用 `bash .claude/scripts/git/branch.sh` 更安全）。

---

## MCP 触发判断流程

每次执行任务前自问：
1. **改动多文件吗？** → MUST `codebase-memory-mcp.get_architecture`
2. **用第三方库 API 不熟？**（Typer / Pydantic / FastAPI / rich / aiohttp） → MUST `context7`
3. **要看大文件 / 多文件 / 大命令输出？** → MUST `context-mode`
4. **需要项目历史决策 / 踩坑？** → SHOULD `memory_search`
5. **涉及 PR / issue？** → SHOULD `github MCP`

"我熟悉 fcli / 这个项目" → **不是跳过任何 MCP 的理由**（§11.1 + §11.4 Anti-pattern）。
