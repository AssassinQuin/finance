"""FCPI (Financial Crisis Pressure Index) models.

金融危机压力指数 —— 把 BIS AI 泡沫警告 + 对冲基金杠杆 + 中美利差等信号
从主观判断转为可监测的量化指标（5 维合成 0-100 分 + 红黄绿灯）。

设计依据：datastore/themes/cn-low-rate-outlook/logic-audit-and-FCPI-2026-07-07.md
"""

from datetime import date
from enum import Enum

from pydantic import BaseModel, ConfigDict

# ============================================================
# 维度与状态
# ============================================================


class FCPIDimension(str, Enum):
    """FCPI 5 维度（传导链分层）"""

    SHOCK = "shock"  # ① 震源：AI 泡沫 / 估值极值
    LEVERAGE = "leverage"  # ② 金融杠杆：对冲基金 / 基差交易（BIS 重点）
    BOND = "bond"  # ③ 债市压力：流动性 / 期限溢价
    SENTIMENT = "sentiment"  # ④ 风险情绪：VIX / 美元
    CHINA = "china"  # ⑤ 中国传导：中美利差 / A 股估值

    @property
    def display_name(self) -> str:
        return {
            "shock": "①震源(AI)",
            "leverage": "②金融杠杆",
            "bond": "③债市压力",
            "sentiment": "④风险情绪",
            "china": "⑤中国传导",
        }[self.value]

    @property
    def weight(self) -> float:
        """维度权重（BIS 强调杠杆层，给最高）"""
        return {
            "shock": 0.25,
            "leverage": 0.30,
            "bond": 0.20,
            "sentiment": 0.10,
            "china": 0.15,
        }[self.value]


class FCPIStatus(str, Enum):
    """指标/总分灯"""

    GREEN = "green"  # 平静
    YELLOW = "yellow"  # 警惕
    RED = "red"  # 危机压力

    @property
    def emoji(self) -> str:
        return {"green": "🟢", "yellow": "🟡", "red": "🔴"}[self.value]

    @property
    def rich_color(self) -> str:
        return {"green": "green", "yellow": "yellow", "red": "bold red"}[self.value]


def status_from_score(score: float) -> FCPIStatus:
    """0-1 分数 → 灯（<0.34 绿 / 0.34-0.67 黄 / >0.67 红）"""
    if score >= 0.67:
        return FCPIStatus.RED
    if score >= 0.34:
        return FCPIStatus.YELLOW
    return FCPIStatus.GREEN


# ============================================================
# 指标规格表（驱动整个计算，单一来源）
# ============================================================
# direction 语义：
#   "high"  : value 越高越危险（如 VIX / 基差交易规模）
#   "low"   : value 越低越危险（如 期限溢价倒挂 / 中美利差深负）
#   "band"  : 区间内安全，双向偏离都危险（如 中国10Y 1.5-2%）
# source_type：
#   "fred"    : FRED API 自动抓（需 api_key）
#   "akshare" : akshare 自动抓（中国 10Y）
#   "calc"    : 由其他指标计算（中美利差 = 美10Y - 中10Y）
#   "manual"  : 难抓（付费/SPA），用 default + --override 手动覆盖

INDICATOR_SPECS: list[dict] = [
    # ① 震源 25% ─────────────────────────────────────────
    {
        "key": "us_10y", "name": "美10Y国债(%)", "dim": "shock",
        "direction": "high", "green": 3.0, "yellow": 4.5,
        "source": "fred", "fred_id": "GS10",
    },
    {
        "key": "vix", "name": "VIX", "dim": "shock",
        "direction": "high", "green": 15.0, "yellow": 25.0,
        "source": "fred", "fred_id": "VIXCLS",
    },
    {
        "key": "hy_oas", "name": "HY高收益利差(%)", "dim": "shock",
        "direction": "high", "green": 3.0, "yellow": 5.0,
        "source": "fred", "fred_id": "BAMLH0A0HYM2",
    },
    {
        "key": "term_premium", "name": "期限溢价T10Y3M(%)", "dim": "shock",
        "direction": "low", "green": 0.0, "yellow": -0.5,
        "source": "fred", "fred_id": "T10Y3M",
    },
    # ② 金融杠杆 30% ─────────────────────────────────────
    {
        "key": "basis_trade", "name": "基差交易($B)", "dim": "leverage",
        "direction": "high", "green": 500.0, "yellow": 1000.0,
        "source": "manual", "default": 830.0,
        "note": "Fed OFR 季度发布，难自动抓",
    },
    {
        "key": "hf_treasury", "name": "对冲基金Treasury暴露($B)", "dim": "leverage",
        "direction": "high", "green": 2000.0, "yellow": 4000.0,
        "source": "manual", "default": 4000.0,
        "note": "Fed FEDS Notes",
    },
    {
        "key": "private_credit", "name": "私募信贷($B)", "dim": "leverage",
        "direction": "high", "green": 1000.0, "yellow": 2000.0,
        "source": "manual", "default": 1500.0,
    },
    {
        "key": "move", "name": "MOVE指数", "dim": "leverage",
        "direction": "high", "green": 80.0, "yellow": 120.0,
        "source": "manual", "default": 100.0,
        "note": "ICE 付费",
    },
    # ③ 债市压力 20%（复用震源 term_premium + HY + 杠杆 MOVE，避免重复抓）
    # 见 service 层维度合成逻辑
    # ④ 风险情绪 10% ─────────────────────────────────────
    {
        "key": "dxy", "name": "美元指数", "dim": "sentiment",
        "direction": "high", "green": 100.0, "yellow": 110.0,
        "source": "fred", "fred_id": "DTWEXBGS",
        "note": "VIX 复用震源",
    },
    # ⑤ 中国传导 15% ─────────────────────────────────────
    {
        "key": "cn_10y", "name": "中国10Y国债(%)", "dim": "china",
        "direction": "band", "band_low": 1.5, "band_high": 2.0,
        "green": 0.0, "yellow": 0.5,  # band 模式下：偏离量
        "source": "akshare",
    },
    {
        "key": "cn_us_spread", "name": "中美10Y利差(BP)", "dim": "china",
        "direction": "low", "green": -150.0, "yellow": -250.0,
        "source": "calc",
        "note": "= 美10Y - 中10Y（深度倒挂危险）",
    },
    {
        "key": "kechuang_pe", "name": "科创50 PE(TTM)", "dim": "china",
        "direction": "high", "green": 50.0, "yellow": 100.0,
        "source": "csindex", "csindex_code": "000688",
        "note": "中证指数官网 akshare stock_zh_index_value_csindex（T0）",
    },
]

# 维度→所属指标 key 的映射（债市/情绪维度复用其他维度指标）
# 债市 20% = term_premium + hy_oas + move 的组合
# 情绪 10% = vix + dxy
DIMENSION_INDICATORS: dict[str, list[str]] = {
    "shock": ["us_10y", "vix", "hy_oas", "term_premium"],
    "leverage": ["basis_trade", "hf_treasury", "private_credit", "move"],
    "bond": ["term_premium", "hy_oas", "move"],  # 复用
    "sentiment": ["vix", "dxy"],  # vix 复用
    "china": ["cn_10y", "cn_us_spread", "kechuang_pe"],
}


# ============================================================
# 计算模型
# ============================================================


class FCPIIndicator(BaseModel):
    """单个指标的计算结果"""

    model_config = ConfigDict(from_attributes=True)

    key: str
    name: str
    dimension: str
    value: float | None = None
    score: float = 0.0  # 0-1
    status: FCPIStatus = FCPIStatus.GREEN
    source_tag: str = "[默认]"  # [live] / [默认] / [override]
    note: str = ""


class FCPIHistory(BaseModel):
    """FCPI 历史快照（存数据库追踪趋势）"""

    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    snapshot_date: date
    total_score: float  # 0-100
    level: str = "平静"  # 平静 / 警惕 / 危机压力高
    dimension_scores: str = ""  # JSON: {dim: score}
    indicators_json: str = ""  # JSON: 完整指标明细


# ============================================================
# 计算函数（核心逻辑，纯函数便于测试）
# ============================================================


def compute_score(value: float | None, spec: dict) -> float:
    """根据指标规格把原始 value 映射到 0-1 分数。

    direction:
      high : value 越高越危，green→0, yellow→1（线性，>yellow 截断 1）
      low  : value 越低越危，green→0, yellow→1
      band : 区间内 0，偏离越大越接近 1（band_low/band_high 为安全区间）
    """
    if value is None:
        return 0.0  # 无数据不虚高，按平静处理（但 source_tag 会标注）

    direction = spec["direction"]
    green = spec["green"]
    yellow = spec["yellow"]

    if direction == "high":
        if value <= green:
            return 0.0
        if value >= yellow:
            return 1.0
        return (value - green) / (yellow - green)

    if direction == "low":
        if value >= green:
            return 0.0
        if value <= yellow:
            return 1.0
        return (green - value) / (green - yellow)

    if direction == "band":
        lo = spec["band_low"]
        hi = spec["band_high"]
        if lo <= value <= hi:
            return 0.0
        # 偏离量 / 区间宽度作为危险度（粗略线性）
        deviation = min(abs(value - lo), abs(value - hi))
        width = max(hi - lo, 0.1)
        return min(deviation / width, 1.0)

    return 0.0


def level_from_total(total: float, green: float = 40.0, yellow: float = 65.0) -> tuple[str, FCPIStatus]:
    """总分 → (中文等级, 灯)"""
    if total >= yellow:
        return "危机压力高", FCPIStatus.RED
    if total >= green:
        return "警惕", FCPIStatus.YELLOW
    return "平静", FCPIStatus.GREEN
