"""
变化显著性：逐处判断高差（实测 − 设计，两期对比为前期 − 后期）是真实的挖填，还是测量误差与内插误差。

每期测量在 p 处的误差尺度 s(p) = √(σm² + e(p)²)，e(p) 为该期三角网的内插误差尺度
（core.uncertainty.error_map：留一交叉验证估计的局部弯曲程度 κ × 所在三角形的 Σℓ²/12）。

内插误差是重尾的（山顶、沟底处远大于平均），按正态分布取 1.96 倍会严重偏窄（仿真中误判率 17%）。
所以检测限的倍数用“分裂共形预测”标定：随机留出 10% 的测点（重复 3 次），用其余测点构网内插留出点，
取 |残差| / s 的 95% 分位数 q。只要留出点与场内各处可交换，|误差| ≤ q·s 的概率就不低于 95%。
检测限 LoD(p) = √(Σ_每期 (q·s(p))²)；设计面（统一高程、斜面、设计三角网）没有误差。
|高差| > LoD 的地方判为显著挖方或显著填方，其余为“不显著”（变化可能只是误差）。

与地貌学“DEM 差值 + 检测限”（DoD/LoD）的做法相同，但检测限随地面起伏和点距逐处变化，
而不是全场一个只含测量误差的常数：起伏大、点稀的地方内插误差大，常数检测限会把这些地方的
内插误差误判成挖填。
"""
import math
from dataclasses import dataclass
from typing import Optional

import numpy as np

from core.calculator import CalculationResult, TINEarthworkCalculator

Z95 = 1.959964
TARGET_CELLS = 40000
MAX_AUTO_CELLS = 400000
MAX_MANUAL_CELLS = 4_000_000
HOLDOUT = 0.1          # 共形标定时留出的测点比例
HOLDOUT_REPEATS = 3
MIN_HOLDOUT = 30       # 留出残差少于此数时不标定，按正态分布取倍数
ZERO_VARIANCE_TOL = 1e-12   # 除零与全零方差下的浮点舍入防护阈值


@dataclass
class SignificanceResult:
    confidence: float
    cell: float
    origin: tuple                   # 格网左下角（全局坐标）
    dz: np.ndarray                  # [ny, nx] 高差，范围外为 NaN
    lod: np.ndarray                 # [ny, nx] 检测限
    classes: np.ndarray             # [ny, nx] 1 显著挖方、−1 显著填方、0 不显著、NaN 范围外
    significant_cut: float = 0.0    # 显著挖方区内的挖方 (m³)
    significant_fill: float = 0.0
    uncertain_cut: float = 0.0      # 不显著区内的挖方 (m³)
    uncertain_fill: float = 0.0
    uncertain_area: float = 0.0     # 不显著区面积 (m²)
    area: float = 0.0               # 计入的总面积 (m²)
    fixed_lod: float = 0.0          # 只计测量误差的常数检测限 (m)，供对照
    fixed_significant_area: float = 0.0   # 按常数检测限判为显著的面积
    factors: Optional[list] = None  # 各期共形标定的倍数 q（None 为测点太少，按正态分布）

    @property
    def uncertain_ratio(self) -> float:
        return self.uncertain_area / self.area if math.isfinite(self.area) and self.area > 0 else 0.0

    def summary_text(self) -> str:
        return (f"显著挖方 {self.significant_cut:,.1f} m³、显著填方 {self.significant_fill:,.1f} m³；"
                f"{self.uncertain_ratio:.0%} 的面积高差不显著（其中挖 {self.uncertain_cut:,.1f}、填 {self.uncertain_fill:,.1f} m³）")

    def rows(self):
        return [
            ("显著挖方", self.significant_cut, "m³", f"|高差| > 检测限（{self.confidence:.0%}）的挖方"),
            ("显著填方", self.significant_fill, "m³", "|高差| > 检测限的填方"),
            ("不显著挖方", self.uncertain_cut, "m³", "高差小于检测限，可能只是测量与内插误差"),
            ("不显著填方", self.uncertain_fill, "m³", ""),
            ("不显著面积", self.uncertain_area, "m²", f"占 {self.uncertain_ratio:.1%}"),
        ]


def _nice(value: float) -> float:
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise ValueError("格网间距必须为正数")
    exponent = math.floor(math.log10(value))
    try:
        base = 10.0 ** exponent
    except OverflowError:
        return float(value)
    if base <= 0.0 or not math.isfinite(base):
        return float(value)
    for nice in (1.0, 2.0, 2.5, 5.0, 10.0):
        cand = nice * base
        if math.isfinite(cand) and cand >= value:
            return float(cand)
    return float(value)


def conformal_factor(points, sigma_m: float, confidence: float, rng: np.random.Generator) -> Optional[float]:
    """分裂共形预测：|留出点残差| / s 的 confidence 分位数（有限样本修正）。测点太少或全零方差时返回 None。"""
    from scipy.interpolate import LinearNDInterpolator

    from core.uncertainty import _hull_mask, error_map

    if not points or len(points) < 3:
        return None
    if isinstance(sigma_m, bool) or not math.isfinite(float(sigma_m)) or float(sigma_m) < 0:
        raise ValueError("测量中误差不能为负数")
    if isinstance(confidence, bool) or not math.isfinite(float(confidence)) or not 0 < float(confidence) < 1:
        raise ValueError("置信水平应在 0%~100% 之间")
    sigma_m = float(sigma_m)
    confidence = float(confidence)
    xy = np.array([(p.x, p.y) for p in points], dtype=float)
    z = np.array([p.z for p in points], dtype=float)
    if not (np.all(np.isfinite(xy)) and np.all(np.isfinite(z))):
        return None
    interior = np.nonzero(~_hull_mask(points))[0]
    count = int(len(interior) * HOLDOUT)
    if count <= 0 or count * HOLDOUT_REPEATS < MIN_HOLDOUT:
        return None
    scores = []
    for _ in range(HOLDOUT_REPEATS):
        hold = np.zeros(len(xy), dtype=bool)
        hold[rng.choice(interior, count, replace=False)] = True
        kept = [p for p, h in zip(points, hold) if not h]
        emap = error_map(kept, sigma_m, rng)
        if emap is None:
            continue
        # 直接复用 emap.tri 构造线性插值器，避免重复 Delaunay 构网
        residual = LinearNDInterpolator(emap.tri, z[~hold])(xy[hold] - emap.center) - z[hold]
        e_hold = emap.at(xy[hold])
        e_safe = np.where(np.isfinite(e_hold), np.abs(e_hold), 0.0)
        scale = np.hypot(e_safe, sigma_m)
        ok = np.isfinite(residual) & np.isfinite(e_hold) & np.isfinite(scale) & (scale > ZERO_VARIANCE_TOL)
        if np.any(ok):
            with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
                ratio = np.abs(residual[ok]) / scale[ok]
            ratio = ratio[np.isfinite(ratio)]
            if len(ratio):
                scores.append(ratio)
    if not scores:
        return None
    scores_arr = np.sort(np.concatenate(scores))
    if len(scores_arr) < MIN_HOLDOUT:
        return None
    rank = max(0, min(int(math.ceil((len(scores_arr) + 1) * confidence)) - 1, len(scores_arr) - 1))
    value = float(scores_arr[rank])
    return value if math.isfinite(value) else None


def detect_changes(calculator: TINEarthworkCalculator, result: CalculationResult, uncertainty,
                   confidence: float = 0.95, cell: Optional[float] = None, seed: int = 0) -> SignificanceResult:
    """uncertainty 为 evaluate_uncertainty 的结果（提供测量中误差与各期内插误差分布）。"""
    from scipy.stats import norm

    from core.uncertainty import _inside_rings

    if isinstance(confidence, bool) or not math.isfinite(float(confidence)) or not 0.5 < float(confidence) < 1.0:
        raise ValueError("置信水平应在 50%~100% 之间")
    confidence = float(confidence)
    if not math.isfinite(result.computed_area) or result.computed_area <= 0:
        raise ValueError("计算面积为 0")
    raw_sigma = uncertainty.sigma_measure
    if isinstance(raw_sigma, bool) or not math.isfinite(float(raw_sigma)) or float(raw_sigma) < 0:
        raise ValueError("测量中误差不能为负数")
    sigma_m = float(raw_sigma)
    # 用生存函数逆 isf((1-c)/2) 替代 ppf(0.5+c/2)，防止 c→1 时舍入到 1.0 产生 +inf 与 0*inf=NaN
    z = float(norm.isf((1.0 - confidence) / 2.0))
    if not math.isfinite(z) or z <= 0.0:
        raise ValueError("置信水平过于接近 100%，超出数值可计算范围")
    raw_ring = calculator.boundary_polygon or calculator.coverage_polygon()
    if len(raw_ring) < 3:
        raise ValueError("有效计算范围为空")
    ring = np.asarray(raw_ring, dtype=float)
    if not np.all(np.isfinite(ring)):
        raise ValueError("有效计算范围包含非有限坐标")
    low, high = ring.min(axis=0), ring.max(axis=0)
    span_x = float(high[0] - low[0])
    span_y = float(high[1] - low[1])
    if not (math.isfinite(span_x) and math.isfinite(span_y)) or span_x <= 0.0 or span_y <= 0.0:
        raise ValueError("有效计算范围退化")
    if cell is not None:
        if isinstance(cell, bool):
            raise ValueError("格网间距必须为正数")
        cell = float(cell)
        if not math.isfinite(cell) or cell <= 0:
            raise ValueError("格网间距必须为正数")
    else:
        cell = _nice(math.sqrt(result.computed_area / TARGET_CELLS))
        # 狭长斜向边界的外接矩形面积可能远大于有效面积，防止自动格网导致内存溢出
        auto_ratio_x = span_x / cell
        auto_ratio_y = span_y / cell
        if (not math.isfinite(auto_ratio_x)) or (not math.isfinite(auto_ratio_y)) or (auto_ratio_x * auto_ratio_y > MAX_AUTO_CELLS):
            cell = _nice(math.sqrt(span_x / MAX_AUTO_CELLS) * math.sqrt(span_y))
    with np.errstate(over="ignore", divide="ignore"):
        ratio_x = span_x / cell
        ratio_y = span_y / cell
    if not (math.isfinite(ratio_x) and math.isfinite(ratio_y)):
        raise ValueError(f"格网间距 {cell:g} m 过小，超出可计算范围")
    nx = max(int(math.ceil(ratio_x)), 1)
    ny = max(int(math.ceil(ratio_y)), 1)
    if nx * ny > MAX_MANUAL_CELLS:
        raise ValueError(f"格网间距 {cell:g} m 过小（将生成 {nx}×{ny} 格网），超出可计算范围")
    gx, gy = np.meshgrid(low[0] + (np.arange(nx) + 0.5) * cell, low[1] + (np.arange(ny) + 0.5) * cell)
    xy = np.column_stack([gx.ravel(), gy.ravel()])

    hole_arrs = [np.asarray(hole, dtype=float) for hole in (calculator.holes or ()) if len(hole) >= 3]
    inside = _inside_rings(xy, ring, hole_arrs)
    dz = np.full(len(xy), np.nan, dtype=float)
    if inside.all():
        natural, compare = calculator.sample_surfaces(xy)
        dz = natural - compare
    elif inside.any():
        natural, compare = calculator.sample_surfaces(xy[inside])
        dz[inside] = natural - compare

    period = result.is_compare and not result.is_design_tin
    rng = np.random.default_rng(seed)
    surveys = [(calculator.points, uncertainty.natural_map)]
    if period:
        surveys.append((calculator.compare_points, uncertainty.compare_map))

    valid = np.isfinite(dz)
    valid_all = bool(valid.all())
    n_valid = len(xy) if valid_all else int(valid.sum())
    xy_valid = xy if valid_all else (xy[valid] if n_valid > 0 else None)
    lod_valid = np.zeros(n_valid, dtype=float) if n_valid > 0 else None
    factors = []
    for points, emap in surveys:
        factor = conformal_factor(points, sigma_m, confidence, rng)
        factors.append(factor)
        used_factor = factor if (factor is not None and math.isfinite(factor)) else z
        if xy_valid is None or lod_valid is None:
            continue
        if emap is not None:
            e_vals = np.nan_to_num(emap.at(xy_valid), nan=0.0, posinf=0.0, neginf=0.0)
            scale = np.hypot(sigma_m, e_vals)
        else:
            scale = sigma_m
        lod_valid = np.hypot(lod_valid, used_factor * scale)

    lod = np.full(len(xy), np.nan, dtype=float)
    if lod_valid is not None:
        if valid_all:
            lod = lod_valid
        else:
            lod[valid] = lod_valid
    # 全零方差（测量误差与内插误差均为 0）时用极小阈值防护浮点舍入误判
    threshold = np.where(valid, np.maximum(lod, ZERO_VARIANCE_TOL), np.nan)
    classes = np.where(~valid, np.nan, np.where(dz > threshold, 1.0, np.where(dz < -threshold, -1.0, 0.0)))

    a = cell * cell
    out = SignificanceResult(confidence, cell, (float(low[0]), float(low[1])), dz.reshape(ny, nx),
                             lod.reshape(ny, nx), classes.reshape(ny, nx))
    out.factors = factors
    d = np.nan_to_num(dz, nan=0.0, posinf=0.0, neginf=0.0)
    out.significant_cut = float(d[classes == 1].sum() * a)
    out.significant_fill = float(-d[classes == -1].sum() * a)
    uncertain = classes == 0
    out.uncertain_cut = float(np.clip(d[uncertain], 0.0, None).sum() * a)
    out.uncertain_fill = float(-np.clip(d[uncertain], None, 0.0).sum() * a)
    out.uncertain_area = float(uncertain.sum() * a)
    out.area = float(valid.sum() * a)
    out.fixed_lod = z * sigma_m * math.sqrt(2 if period else 1)
    fixed_threshold = max(out.fixed_lod, ZERO_VARIANCE_TOL)
    out.fixed_significant_area = float((np.abs(d[valid]) > fixed_threshold).sum() * a)
    return out
