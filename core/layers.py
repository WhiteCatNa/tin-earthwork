"""
分层土方：把挖方、填方按高程分层（如不同土层分界标高），或按深度分层（如表土 0~0.3 m）。

三角形内地面 N 与设计面 D 都是线性的：
- 高程 h 以上的挖方 = ∫ max(min(N − D, N − h), 0)，高程 h 以上的填方 = ∫ max(min(D − N, D − h), 0)；
- 原地面以下深度 s 以下的挖方 = ∫ max(N − D − s, 0)，填方同理（原地面以上 s 以上的部分）。
被积函数是两个线性函数取小再取正，按半平面精确裁剪后在每块上积分，结果是精确值；
相邻两个分界之差就是该层的方量，各层之和等于总挖方、总填方。计算范围与 TIN 法一致。
"""
from bisect import bisect_left, bisect_right
import math
from dataclasses import dataclass, field
from typing import Iterator, List, Optional, Sequence, Tuple

import numpy as np

from core.calculator import CalculationResult, TINEarthworkCalculator
from core.geometry import clip_ring_halfplane, linear_plane, polygon_integral

Plane = Tuple[float, float, float]      # v = a·x + b·y + c（局部坐标）

LAYER_ELEVATION = "elevation"
LAYER_DEPTH = "depth"
LAYER_MODES = (LAYER_ELEVATION, LAYER_DEPTH)
MAX_LAYERS = 50
# 与 C++20 engineering.cpp::compute_strata_volumes 对齐的分界去重容差 (m)
LAYER_DEDUP_TOL = 1e-9


def _pos_finite(value: float) -> float:
    """将非有限值或负数安全归零，规避 Python max(nan, 0.0) == nan 陷阱。"""
    return float(value) if (math.isfinite(value) and value > 0.0) else 0.0


@dataclass
class LayerRow:
    lower: Optional[float]      # 高程分层：下界高程；深度分层：上界深度（较浅）。None 为不限
    upper: Optional[float]
    cut: float = 0.0
    fill: float = 0.0

    def __post_init__(self) -> None:
        if self.lower is not None:
            if isinstance(self.lower, bool) or not isinstance(self.lower, (int, float, np.floating, np.integer)):
                raise ValueError(f"分层下界无效: {self.lower}")
            self.lower = float(self.lower)
            if not math.isfinite(self.lower):
                raise ValueError(f"分层下界无效: {self.lower}")
        if self.upper is not None:
            if isinstance(self.upper, bool) or not isinstance(self.upper, (int, float, np.floating, np.integer)):
                raise ValueError(f"分层上界无效: {self.upper}")
            self.upper = float(self.upper)
            if not math.isfinite(self.upper):
                raise ValueError(f"分层上界无效: {self.upper}")
        if self.lower is not None and self.upper is not None:
            if self.lower > self.upper:
                raise ValueError(f"分层界限倒置：下界 {self.lower:g} 大于上界 {self.upper:g}")
            if self.lower == self.upper:
                raise ValueError(f"分层界限退化（厚度为 0）：下界与上界均为 {self.lower:g}")
        for label, attr in (("挖方量", "cut"), ("填方量", "fill")):
            val = getattr(self, attr)
            if isinstance(val, bool) or not isinstance(val, (int, float, np.floating, np.integer)):
                raise ValueError(f"分层{label}无效: {val}")
            fval = float(val)
            if not math.isfinite(fval) or fval < 0.0:
                raise ValueError(f"分层{label}无效: {val}")
            setattr(self, attr, 0.0 if fval == 0.0 else fval)

    def label(self, mode: str) -> str:
        if mode == LAYER_DEPTH:
            if self.upper is None:
                return f"{self.lower:g} m 以下" if self.lower else "全部"
            return f"{self.lower or 0:g} ~ {self.upper:g} m"
        if self.lower is None and self.upper is None:
            return "全部"
        if self.lower is None:
            return f"{self.upper:.3f} m 以下"
        if self.upper is None:
            return f"{self.lower:.3f} m 以上"
        return f"{self.lower:.3f} ~ {self.upper:.3f} m"


@dataclass
class LayerResult:
    mode: str
    values: List[float]
    rows: List[LayerRow] = field(default_factory=list)

    @property
    def title(self) -> str:
        return "按高程分层" if self.mode == LAYER_ELEVATION else "按深度分层（挖方自原地面向下、填方自原地面向上）"

    @property
    def total_cut(self) -> float:
        return sum(row.cut for row in self.rows)

    @property
    def total_fill(self) -> float:
        return sum(row.fill for row in self.rows)


def _validate_layer_values(raw_values: Sequence[float], mode: str, empty_message: str) -> List[float]:
    """校验并升序去重分界值（与 C++20 按 1e-9 容差去重对齐），防御非有限数、负/零深度与退化零厚层。"""
    if mode not in LAYER_MODES:
        raise ValueError(f"未知的分层方式: {mode}")
    values: List[float] = []
    for item in raw_values:
        if isinstance(item, bool):
            raise ValueError(f"分层分界值“{item}”不是数字")
        try:
            value = float(item)
        except (TypeError, ValueError):
            raise ValueError(f"分层分界值“{item}”不是数字") from None
        if not math.isfinite(value):
            raise ValueError(f"分层分界值“{item}”不是有效数字")
        if mode == LAYER_DEPTH and value <= 0.0:
            raise ValueError("分层深度必须大于 0")
        values.append(0.0 if value == 0.0 else value)
    if not values:
        raise ValueError(empty_message)
    values.sort()
    dedup: List[float] = [values[0]]
    for value in values[1:]:
        if abs(value - dedup[-1]) >= LAYER_DEDUP_TOL:
            dedup.append(value)
    if len(dedup) > MAX_LAYERS:
        raise ValueError(f"分界值最多 {MAX_LAYERS} 个")
    return dedup


def parse_layer_values(text: str, mode: str) -> List[float]:
    """“48, 50.5 52” → 升序去重的分界值；深度须大于 0。"""
    if mode not in LAYER_MODES:
        raise ValueError(f"未知的分层方式: {mode}")
    raw = "" if text is None else str(text)
    parts = raw.replace("，", ",").replace("；", ",").replace(";", ",").replace(",", " ").split()
    return _validate_layer_values(parts, mode, "请填写分层的分界高程或深度，多个值用逗号或空格分开")


def _evaluate(plane: Plane, polygon: np.ndarray) -> np.ndarray:
    a, b, c = plane
    return polygon[:, 0] * a + polygon[:, 1] * b + c


def _clip(polygon: np.ndarray, plane: Plane) -> np.ndarray:
    return clip_ring_halfplane(polygon, *plane) if len(polygon) >= 3 else polygon


def positive_min_integral(polygon: np.ndarray, first: Plane, second: Optional[Plane] = None) -> float:
    """∫ max(min(f1, f2), 0) dA，f1、f2 为线性函数；second 为 None 时即 ∫ max(f1, 0)。"""
    polygon = np.asarray(polygon, dtype=float)
    if len(polygon) < 3:
        return 0.0
    if (polygon.ndim != 2 or polygon.shape[1] != 2 or not np.all(np.isfinite(polygon))
            or not all(math.isfinite(v) for v in first)
            or (second is not None and not all(math.isfinite(v) for v in second))):
        raise ValueError("分层积分输入包含非有限数字")
    polygon = _clip(polygon, first)
    if second is not None:
        polygon = _clip(polygon, second)
    if len(polygon) < 3:
        return 0.0
    f1_vals = _evaluate(first, polygon)
    if second is None:
        return _pos_finite(polygon_integral(polygon, f1_vals)[1])
    f2_vals = _evaluate(second, polygon)
    diff_vals = f1_vals - f2_vals
    # 避免两平面重合/近似重合（如设计标高恰等于分界标高时的 1e-16 舍入噪声）触发退化半平面裁剪
    scale = max(1.0, float(np.max(np.abs(f1_vals))), float(np.max(np.abs(f2_vals))))
    if float(np.max(np.abs(diff_vals))) <= 1e-12 * scale:
        return _pos_finite(polygon_integral(polygon, f1_vals)[1])
    if np.all(diff_vals >= 0.0):
        return _pos_finite(polygon_integral(polygon, f2_vals)[1])
    if np.all(diff_vals <= 0.0):
        return _pos_finite(polygon_integral(polygon, f1_vals)[1])
    difference = (first[0] - second[0], first[1] - second[1], first[2] - second[2])  # f1 − f2
    total = 0.0
    for keep, plane in (((-difference[0], -difference[1], -difference[2]), first), (difference, second)):
        part = _clip(polygon, keep)                                  # f1 ≤ f2 处取 f1，否则取 f2
        if len(part) >= 3:
            total += _pos_finite(polygon_integral(part, _evaluate(plane, part))[1])
    return total


def surface_pieces(calculator: TINEarthworkCalculator) -> Iterator[Tuple[np.ndarray, Plane, Plane, float]]:
    """计算范围拆成多边形：(局部坐标顶点, 地面线性函数, 设计面线性函数, 符号)；挖空区部分符号为 −1。"""
    ox, oy = calculator.origin
    eps = calculator._eps * calculator._eps
    for tri in calculator.triangles:
        if tri.is_boundary:
            continue
        corners = np.array([(p.x - ox, p.y - oy) for p in tri.vertex_points], dtype=float)
        if not np.all(np.isfinite(corners)):
            raise ValueError("测点坐标包含非有限数字，无法分层")
        planes: List[Plane] = []
        for key in ("z", "design_z"):
            values = [float(getattr(p, key)) for p in tri.vertex_points]
            if not all(math.isfinite(v) for v in values):
                raise ValueError("测点高程或设计高程包含非有限数字，无法分层")
            plane = linear_plane(*map(tuple, corners), *values, eps=eps)
            if plane is None or not all(math.isfinite(v) for v in plane):
                plane = (0.0, 0.0, sum(values) / 3.0)
            planes.append(plane)
        region = calculator._regions.get(tri.id)
        outer = corners if region is None else np.asarray(region, dtype=float)
        if len(outer) >= 3:
            if not np.all(np.isfinite(outer)):
                raise ValueError("计算边界包含非有限数字，无法分层")
            yield outer, planes[0], planes[1], 1.0
        for hole in calculator._hole_regions.get(tri.id, []):
            hole_arr = np.asarray(hole, dtype=float)
            if len(hole_arr) >= 3:
                if not np.all(np.isfinite(hole_arr)):
                    raise ValueError("挖空区包含非有限数字，无法分层")
                yield hole_arr, planes[0], planes[1], -1.0


def run_layers(calculator: TINEarthworkCalculator, mode: str, values: Sequence[float]) -> LayerResult:
    """在已计算的三角网上分层统计挖方、填方（calculator 须已完成计算）。"""
    clean_values = _validate_layer_values(values, mode, "请至少给出一个分界值")
    n_levels = len(clean_values)
    total_cut = 0.0
    total_fill = 0.0
    level_cut = np.zeros(n_levels, dtype=float)
    level_fill = np.zeros(n_levels, dtype=float)
    cut_const_diff = np.zeros(n_levels + 1, dtype=float)
    fill_const_diff = np.zeros(n_levels + 1, dtype=float)
    cut_slope_diff = np.zeros(n_levels + 1, dtype=float) if mode == LAYER_DEPTH else None
    fill_slope_diff = np.zeros(n_levels + 1, dtype=float) if mode == LAYER_DEPTH else None

    piece_count = 0
    for polygon, natural, design, sign in surface_pieces(calculator):
        piece_count += 1
        n_minus_d = (natural[0] - design[0], natural[1] - design[1], natural[2] - design[2])
        d_minus_n = (-n_minus_d[0], -n_minus_d[1], -n_minus_d[2])
        n_vals = _evaluate(natural, polygon)
        d_vals = _evaluate(design, polygon)
        diff_vals = _evaluate(n_minus_d, polygon)
        diff_min = float(diff_vals.min())
        diff_max = float(diff_vals.max())

        piece_area = 0.0
        if diff_max <= 0.0:
            cut_tot = 0.0
            if diff_min < 0.0:
                piece_area, fill_vol = polygon_integral(polygon, -diff_vals)
                fill_tot = _pos_finite(fill_vol)
            else:
                fill_tot = 0.0
        elif diff_min >= 0.0:
            fill_tot = 0.0
            piece_area, cut_vol = polygon_integral(polygon, diff_vals)
            cut_tot = _pos_finite(cut_vol)
        else:
            cut_tot = positive_min_integral(polygon, n_minus_d, None)
            fill_tot = positive_min_integral(polygon, d_minus_n, None)

        total_cut += sign * cut_tot
        total_fill += sign * fill_tot

        if mode == LAYER_ELEVATION:
            n_min, n_max = float(n_vals.min()), float(n_vals.max())
            d_min, d_max = float(d_vals.min()), float(d_vals.max())
            if cut_tot > 0.0:
                i_hi = bisect_left(clean_values, n_max)
                i_lo = min(bisect_right(clean_values, d_min), i_hi)
                if i_lo > 0:
                    w_cut = sign * cut_tot
                    cut_const_diff[0] += w_cut
                    cut_const_diff[i_lo] -= w_cut
                for k in range(i_lo, i_hi):
                    lv = clean_values[k]
                    level_cut[k] += sign * positive_min_integral(
                        polygon, n_minus_d, (natural[0], natural[1], natural[2] - lv)
                    )
            if fill_tot > 0.0:
                f_hi = bisect_left(clean_values, d_max)
                f_lo = min(bisect_right(clean_values, n_min), f_hi)
                if f_lo > 0:
                    w_fill = sign * fill_tot
                    fill_const_diff[0] += w_fill
                    fill_const_diff[f_lo] -= w_fill
                for k in range(f_lo, f_hi):
                    lv = clean_values[k]
                    level_fill[k] += sign * positive_min_integral(
                        polygon, d_minus_n, (design[0], design[1], design[2] - lv)
                    )
        else:
            if cut_tot > 0.0:
                i_hi = bisect_left(clean_values, diff_max)
                i_full = min(bisect_right(clean_values, diff_min), i_hi)
                if i_full > 0:
                    w_cut = sign * cut_tot
                    w_area = -sign * piece_area
                    cut_const_diff[0] += w_cut
                    cut_const_diff[i_full] -= w_cut
                    cut_slope_diff[0] += w_area
                    cut_slope_diff[i_full] -= w_area
                for k in range(i_full, i_hi):
                    lv = clean_values[k]
                    level_cut[k] += sign * positive_min_integral(
                        polygon, (n_minus_d[0], n_minus_d[1], n_minus_d[2] - lv), None
                    )
            if fill_tot > 0.0:
                neg_min = -diff_max
                neg_max = -diff_min
                f_hi = bisect_left(clean_values, neg_max)
                f_full = min(bisect_right(clean_values, neg_min), f_hi)
                if f_full > 0:
                    w_fill = sign * fill_tot
                    w_area = -sign * piece_area
                    fill_const_diff[0] += w_fill
                    fill_const_diff[f_full] -= w_fill
                    fill_slope_diff[0] += w_area
                    fill_slope_diff[f_full] -= w_area
                for k in range(f_full, f_hi):
                    lv = clean_values[k]
                    level_fill[k] += sign * positive_min_integral(
                        polygon, (d_minus_n[0], d_minus_n[1], d_minus_n[2] - lv), None
                    )

    if piece_count == 0:
        raise ValueError("计算范围内没有三角形，无法分层")

    level_cut += np.cumsum(cut_const_diff[:-1])
    level_fill += np.cumsum(fill_const_diff[:-1])
    if mode == LAYER_DEPTH:
        levels_arr = np.asarray(clean_values, dtype=float)
        level_cut += np.cumsum(cut_slope_diff[:-1]) * levels_arr
        level_fill += np.cumsum(fill_slope_diff[:-1]) * levels_arr

    # 各分界“以上/以下”的累计量；强制单调非增且防 NaN，消除浮点误差或挖空扣减导致的层间交叉/倒置
    prev_cut = _pos_finite(total_cut)
    prev_fill = _pos_finite(total_fill)
    cumulative = [(prev_cut, prev_fill)]
    for k in range(n_levels):
        prev_cut = min(_pos_finite(float(level_cut[k])), prev_cut)
        prev_fill = min(_pos_finite(float(level_fill[k])), prev_fill)
        cumulative.append((prev_cut, prev_fill))

    result = LayerResult(mode=mode, values=clean_values)
    bounds: List[Optional[float]] = [0.0 if mode == LAYER_DEPTH else None] + list(clean_values) + [None]
    for index in range(n_levels + 1):
        upper_cum = cumulative[index + 1] if index < n_levels else (0.0, 0.0)
        lower_cum = cumulative[index]
        row = LayerRow(lower=bounds[index], upper=bounds[index + 1],
                       cut=max(lower_cum[0] - upper_cum[0], 0.0),
                       fill=max(lower_cum[1] - upper_cum[1], 0.0))
        result.rows.append(row)
    return result


def layer_summary(result: CalculationResult) -> List[Tuple[str, float, float]]:
    """[(层, 挖方, 填方)]，用于报告。"""
    layers = getattr(result, "layers", None)
    if layers is None:
        return []
    return [(row.label(layers.mode), row.cut, row.fill) for row in layers.rows]
