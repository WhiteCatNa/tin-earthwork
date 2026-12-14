"""
按精度目标规划补测：要求挖方、填方的 95% 区间半宽不超过方量的 τ（如 ±2%），估计还需补测多少点，
给出第一批补测位置；补测后重新评定，不达标就再规划下一批（测 → 评 → 补 → 达标）。

补测 k 个点后的区间半宽用两条曲线夹住：
- 乐观：按补测点推荐的内插误差指标 Σκ·g 剩余比例 r(k) 缩小，σ内插(k) = σ内插 · r(k)。
  推荐点放在误差最大的地方，指标下降很快，但实际偏差下降得没有这么快（仿真中约为指标的一半到同量级）。
- 保守：按整体加密估计。线性内插偏差与边长平方成正比、即与点数成反比，σ内插(k) = σ内插 · n/(n + k)。
  这相当于随机补点，推荐补点通常好于它。
测量误差部分两条曲线都按 σ测量 · √(n/(n + k)) 缩小（Σw² 与点数成反比）。

第一批按乐观估计的点数补测（不会多测），再评定；保守估计给出最多还要测多少点。
"""
import math
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import numpy as np

from core.uncertainty import Z95, Recommendation, UncertaintyResult

MAX_CONSERVATIVE_FACTOR = 50     # 保守估计最多算到现有点数的 50 倍
ITEMS = {"cut_fill": (0, 1), "cut": (0,), "fill": (1,), "net": (2,)}
ITEM_LABELS = {"cut_fill": "挖方和填方", "cut": "挖方", "fill": "填方", "net": "挖填差值"}


@dataclass
class SurveyPlan:
    target: float                      # 相对半宽目标（0.02 表示 ±2%）
    item: str
    point_count: int                   # 现有测点数
    current: float                     # 当前最大相对半宽
    optimistic: Optional[int]          # 乐观估计还需补测的点数；None 表示推荐点数不够、估不出来
    conservative: Optional[int]        # 保守估计；None 表示测量误差本身已超过目标，加密也达不到
    batch: List[Recommendation] = field(default_factory=list)   # 第一批补测点
    curve: List[Tuple[int, float, float]] = field(default_factory=list)   # (补测点数, 乐观半宽, 保守半宽)
    warnings: List[str] = field(default_factory=list)

    @property
    def reached(self) -> bool:
        return math.isfinite(self.current) and self.current <= self.target

    def summary_text(self) -> str:
        label = ITEM_LABELS.get(self.item, self.item)
        if not math.isfinite(self.current):
            return self.warnings[0] if self.warnings else f"{label}为 0，无法按相对精度规划"
        if self.reached:
            return f"{label}的 95% 区间半宽 ±{self.current:.1%}，已达到 ±{self.target:.1%} 的要求，不需要补测"
        if self.conservative is None:
            return (f"{label}目前 ±{self.current:.1%}，按保守估计补测到现有点数的 {MAX_CONSERVATIVE_FACTOR} 倍也达不到 "
                    f"±{self.target:.1%}，请放宽目标（方量很小的项目相对精度难以提高）或提高测量精度")
        if not self.batch:
            return (f"{label}目前 ±{self.current:.1%}，要达到 ±{self.target:.1%}：按全场均匀加密估计需补测约 "
                    f"{self.conservative} 点（没有可推荐的位置，区间主要来自测量误差或整体偏差），补测后重新评定")
        need = (f"{len(self.batch)} 点以上（保守估计 {self.conservative} 点）" if self.optimistic is None
                else f"{self.optimistic} ~ {self.conservative} 点")
        return (f"{label}目前 ±{self.current:.1%}，要达到 ±{self.target:.1%}：预计需补测 {need}。"
                f"先按推荐位置补测第一批 {len(self.batch)} 点，导入后重新评定")


def _half_widths(u: UncertaintyResult, indices, interp_factor: np.ndarray, measure_factor: np.ndarray) -> np.ndarray:
    """各补测点数下所选项目的最大相对半宽（hypot 抗平方上下溢，且绝不把非有限不确定度静默当作 0）。"""
    worst = np.zeros(len(interp_factor), dtype=float)
    for i in indices:
        value = abs(u.estimate[i])
        if not math.isfinite(value) or value <= 1e-9:
            continue
        interp_s = float(u.interp_sigma[i])
        measure_s = float(u.measure_sigma[i])
        if not (math.isfinite(interp_s) and math.isfinite(measure_s)) or interp_s < 0.0 or measure_s < 0.0:
            return np.full(len(interp_factor), np.nan, dtype=float)
        sigma = np.hypot(interp_s * interp_factor, measure_s * measure_factor)
        worst = np.maximum(worst, Z95 * sigma / value)
    return worst


def _solve_conservative_k(u: UncertaintyResult, indices, point_count: int, target: float) -> Optional[int]:
    """解析求解保守曲线达标所需最小整数补测点数 k（1 <= k <= point_count * MAX_CONSERVATIVE_FACTOR）。

    对每个有效项目满足 (α r)² + β² r <= t²（r = n/(n+k)，t = target * |V| / Z95），
    用无相消 Citardauq 公式与端点验证求精确整数解，消除 400 点对数网格离散误差与超大点数 int64 溢出。
    """
    max_k = point_count * MAX_CONSERVATIVE_FACTOR
    n = float(point_count)
    r_lim = 1.0 / (1.0 + MAX_CONSERVATIVE_FACTOR)
    sqrt_r_lim = math.sqrt(r_lim)
    needed = 0

    for i in indices:
        value = abs(u.estimate[i])
        if not math.isfinite(value) or value <= 1e-9:
            continue
        alpha = float(u.interp_sigma[i])
        beta = float(u.measure_sigma[i])
        if not (math.isfinite(alpha) and math.isfinite(beta)) or alpha < 0.0 or beta < 0.0:
            return None
        if alpha == 0.0 and beta == 0.0:
            continue

        def _ok(k_val: int) -> bool:
            r = point_count / (point_count + k_val)
            return Z95 * math.hypot(alpha * r, beta * math.sqrt(r)) / value <= target

        if _ok(0):
            continue
        if Z95 * math.hypot(alpha * r_lim, beta * sqrt_r_lim) / value > target:
            return None

        t = target * value / Z95
        scale = max(alpha, beta, t)
        if not math.isfinite(scale) or scale <= 0.0:
            return None
        ah = alpha / scale
        bh = beta / scale
        th = t / scale
        bh2 = bh * bh
        th2 = th * th
        denom = bh2 + math.hypot(bh2, 2.0 * ah * th)
        if not math.isfinite(denom) or denom <= 0.0:
            return None
        r_max = (2.0 * th2) / denom
        if not math.isfinite(r_max) or r_max <= 0.0:
            return None

        k_est = int(math.ceil(n * (1.0 / r_max - 1.0)))
        k_est = min(max(k_est, 1), max_k)
        # 局部精确整数微调（抵消浮点舍入 ±1）；极大 point_count 时回退精确整数二分
        steps = 0
        while k_est > 1 and _ok(k_est - 1) and steps < 8:
            k_est -= 1
            steps += 1
        while k_est < max_k and not _ok(k_est) and steps < 16:
            k_est += 1
            steps += 1
        if not _ok(k_est) or (k_est > 1 and _ok(k_est - 1)):
            lo, hi = 1, max_k
            while lo < hi:
                mid = (lo + hi) // 2
                if _ok(mid):
                    hi = mid
                else:
                    lo = mid + 1
            k_est = lo
        if k_est > needed:
            needed = k_est

    return needed if needed <= max_k else None


def plan_survey(u: UncertaintyResult, point_count: int, target: float, item: str = "cut_fill") -> SurveyPlan:
    """u 为 evaluate_uncertainty 的结果（recommend 宜取得大一些，如 1000），point_count 为现有测点数。"""
    if isinstance(target, bool) or not math.isfinite(float(target)) or not 0 < float(target) < 1:
        raise ValueError("精度目标应在 0~100% 之间（不含 0）")
    target = float(target)
    if item not in ITEMS:
        raise ValueError(f"未知的项目：{item}")
    if isinstance(point_count, bool) or not isinstance(point_count, (int, np.integer)) or int(point_count) < 3:
        raise ValueError("测点不足 3 个")
    point_count = int(point_count)
    indices = ITEMS[item]
    if all((not math.isfinite(u.estimate[i])) or abs(u.estimate[i]) <= 1e-9 for i in indices):
        return SurveyPlan(
            target, item, point_count, float("nan"), None, None,
            warnings=[f"{ITEM_LABELS[item]}为 0，无法按相对精度规划"],
        )
    n = float(point_count)
    current = float(_half_widths(u, indices, np.ones(1), np.ones(1))[0])
    if not math.isfinite(current):
        return SurveyPlan(
            target, item, point_count, float("nan"), None, None,
            warnings=[f"{ITEM_LABELS[item]}不确定度包含无效数值，无法按相对精度规划"],
        )
    plan = SurveyPlan(target, item, point_count, current, 0, 0)
    if plan.reached:
        return plan

    # 精确解析求解保守曲线达标点数（最多算到 50 倍现有点数）
    plan.conservative = _solve_conservative_k(u, indices, point_count, target)

    if not u.recommendations:
        plan.optimistic = None
        return plan

    rec_remaining = np.asarray([r.remaining for r in u.recommendations], dtype=float)
    rec_remaining = np.clip(np.where(np.isfinite(rec_remaining), rec_remaining, 1.0), 0.0, 1.0)
    remaining = np.r_[1.0, rec_remaining]
    k_rec = np.arange(len(remaining), dtype=float)
    optimistic = _half_widths(u, indices, remaining, np.sqrt(n / (n + k_rec)))
    hit = np.nonzero(optimistic <= target)[0]
    plan.optimistic = int(hit[0]) if len(hit) else None
    if plan.conservative is None:
        return plan
    if plan.optimistic is None:
        plan.warnings.append(f"推荐的 {len(u.recommendations)} 个补测点全部补完仍未达到目标，可先补完这些点再评定")
    batch = plan.optimistic if plan.optimistic is not None else len(u.recommendations)
    batch = min(batch, plan.conservative)
    batch = min(max(batch, 1), len(u.recommendations))
    plan.batch = list(u.recommendations[:batch])
    sample = np.unique(np.r_[0, np.round(np.linspace(0, len(remaining) - 1, 40))]).astype(int)
    sample_ratio = n / (n + sample.astype(float))
    sample_cons = _half_widths(u, indices, sample_ratio, np.sqrt(sample_ratio))
    plan.curve = [(int(k), float(optimistic[k]), float(c))
                  for k, c in zip(sample.tolist(), sample_cons.tolist())]
    return plan
