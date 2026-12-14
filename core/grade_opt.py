"""
设计标高与土方调配联合优化：在坡度范围内找一个斜面设计面 H = H0 + ix·(x − X0) + iy·(y − Y0)，
使总费用最小：

  费用 = 挖方单价 × 挖方 + 填方单价 × 填方 + 运输单价 × 场内运输量（m³·km）
       + 外运单价 × 余土 + 借土单价 × 借土

场内运输量来自土方调配（core.haul：按方格分区，运输问题线性规划），所以设计面的高低、坡向直接影响
运距和余缺。常规做法只求“挖填平衡”的标高或最小二乘斜面，再另行调配；这里把两者放在一起优化。

费用对 (H0, ix, iy) 不光滑（调配方案随设计面跳变），用带边界的 Powell 法从几个起点搜索，
起点取两个对照方案（挖填平衡的水平面、最小二乘最优斜面截到坡度范围内再调平衡）中费用较低且满足坡度范围的一个。

仿真（200 m 场地、默认单价）中，费用最小斜面比挖填平衡水平面省 25%~54%，比最小二乘斜面只省 0~1%：
单价以挖填方量为主时，最小二乘斜面已接近最优；运距单价高、坡度受排水要求限制、或外运/借土便宜时差别才明显。
"""
import math
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

import numpy as np

from core.balance import (
    SoilFactors,
    _active_vertices,
    _balance_elevation_on_copy,
    _balance_plane_on_copy,
    _best_fit_plane_on_copy,
    _central_moments,
    _design_copy,
)
from core.calculator import TINEarthworkCalculator
from core.haul import prepare_haul_grid, suggest_zone_size
from core.surface import PlaneDesign

MAX_EVALUATIONS = 160
MAX_SLOPE_PERCENT = 50.0


@dataclass
class CostRates:
    """单价（元）：挖、填按 m³，运输按 m³·km，外运、借土按 m³（自然方）。"""
    cut: float = 8.0
    fill: float = 10.0
    haul: float = 1.5
    waste: float = 30.0
    borrow: float = 40.0

    def validate(self) -> "CostRates":
        for name, value in (("挖方单价", self.cut), ("填方单价", self.fill), ("运输单价", self.haul),
                            ("外运单价", self.waste), ("借土单价", self.borrow)):
            if isinstance(value, bool) or not isinstance(value, (int, float, np.floating, np.integer)):
                raise ValueError(f"{name}不是有效数字")
            num = float(value)
            if not math.isfinite(num):
                raise ValueError(f"{name}不是有效数字")
            if num < 0:
                raise ValueError(f"{name}不能为负数")
        return self

    def total(self, cut: float, fill: float, work: float, waste: float, borrow: float) -> float:
        return (self.cut * cut + self.fill * fill + self.haul * work / 1000.0
                + self.waste * waste + self.borrow * borrow)

    def to_dict(self):
        return {"cut": self.cut, "fill": self.fill, "haul": self.haul, "waste": self.waste, "borrow": self.borrow}


@dataclass
class GradeOption:
    label: str
    plane: PlaneDesign
    cut: float
    fill: float
    work: float            # 场内运输量 (m³·m)
    waste: float
    borrow: float
    cost: float

    def cost_parts(self, rates: CostRates) -> List[Tuple[str, float]]:
        return [("挖方", rates.cut * self.cut), ("填方", rates.fill * self.fill),
                ("场内运输", rates.haul * self.work / 1000.0), ("余土外运", rates.waste * self.waste),
                ("借土", rates.borrow * self.borrow)]

    def with_label(self, label: str) -> "GradeOption":
        return GradeOption(label, self.plane, self.cut, self.fill, self.work, self.waste, self.borrow, self.cost)


@dataclass
class GradeResult:
    rates: CostRates
    slope_x: Tuple[float, float]
    slope_y: Tuple[float, float]
    zone_size: float
    best: GradeOption
    baselines: List[GradeOption] = field(default_factory=list)
    evaluations: int = 0

    @property
    def saving(self) -> float:
        """与基准方案中最便宜者相比节省的费用。"""
        return min(b.cost for b in self.baselines) - self.best.cost if self.baselines else 0.0

    def rows(self) -> List[list]:
        out = []
        for option in [self.best] + self.baselines:
            p = option.plane
            out.append([option.label, round(p.h0, 3), round(p.slope_x, 3), round(p.slope_y, 3), round(option.cut, 1),
                        round(option.fill, 1), round(option.work / 1000, 1), round(option.waste, 1),
                        round(option.borrow, 1), round(option.cost, 0)])
        return out


HEADERS = ["方案", "基准高程 H0", "X 坡度 %", "Y 坡度 %", "挖方 m³", "填方 m³", "运输量 m³·km", "余土 m³", "借土 m³",
           "费用 元"]


def _validate_slope_range(name: str, bounds: Tuple[float, float]) -> Tuple[float, float]:
    if isinstance(bounds, (str, bytes)):
        raise ValueError(f"{name}范围必须是包含下限与上限的二元组")
    try:
        low, high = bounds
    except (TypeError, ValueError):
        raise ValueError(f"{name}范围必须是包含下限与上限的二元组") from None
    if isinstance(low, bool) or isinstance(high, bool):
        raise ValueError(f"{name}范围必须是包含下限与上限的二元组")
    try:
        low, high = float(low), float(high)
    except (TypeError, ValueError):
        raise ValueError(f"{name}范围必须是包含下限与上限的二元组") from None
    if not (math.isfinite(low) and math.isfinite(high)) or low > high:
        raise ValueError(f"{name}范围无效：下限应不大于上限")
    if max(abs(low), abs(high)) > MAX_SLOPE_PERCENT:
        raise ValueError(f"{name}范围超过 ±50%，请核对")
    return low, high


def optimize_grade(calculator: TINEarthworkCalculator, rates: Optional[CostRates] = None,
                   slope_x: Tuple[float, float] = (-2.0, 2.0), slope_y: Tuple[float, float] = (-2.0, 2.0),
                   zone_size: Optional[float] = None, factors: Optional[SoilFactors] = None,
                   progress: Optional[Callable[[int], None]] = None) -> GradeResult:
    """calculator 须为与设计面比较的模式（不支持两期对比、设计三角网）。坡度范围单位 %。"""
    from scipy.optimize import minimize

    rates = (rates or CostRates()).validate()
    factors = (factors or SoilFactors()).validate()
    sx_bounds = _validate_slope_range("X 坡度", slope_x)
    sy_bounds = _validate_slope_range("Y 坡度", slope_y)
    if zone_size is not None:
        if isinstance(zone_size, bool):
            raise ValueError("调配区边长必须大于 0")
        try:
            zone_size = float(zone_size)
        except (TypeError, ValueError):
            raise ValueError("调配区边长必须大于 0") from None
        if not math.isfinite(zone_size) or zone_size <= 0:
            raise ValueError("调配区边长必须大于 0")

    copy = _design_copy(calculator)
    if zone_size is None:
        zone_size = suggest_zone_size(copy)
    balanced_flat = _balance_elevation_on_copy(copy, factors)
    try:
        fitted = _best_fit_plane_on_copy(copy, factors).plane
    except ValueError as exc:
        if "过于狭长" not in str(exc):
            raise
        # 狭长廊道 2D 最小二乘矩阵奇异时，退回形心水平基准并在坡度约束内继续优化
        area, xc, yc, _, _, _, _, _, _ = _central_moments(copy.computed_pieces())
        ox, oy = copy.origin
        if math.isfinite(area) and area > 0 and math.isfinite(xc) and math.isfinite(yc):
            x0, y0 = round(float(xc + ox), 3), round(float(yc + oy), 3)
        else:
            verts = _active_vertices(copy)
            x0 = round(sum(p.x for p in verts) / len(verts), 3)
            y0 = round(sum(p.y for p in verts) / len(verts), 3)
        fitted = PlaneDesign(x0, y0, balanced_flat.elevation, 0.0, 0.0)

    x0, y0 = fitted.x0, fitted.y0
    clipped = PlaneDesign(x0, y0, fitted.h0, float(np.clip(fitted.slope_x, *sx_bounds)),
                          float(np.clip(fitted.slope_y, *sy_bounds)))
    clipped = _balance_plane_on_copy(copy, clipped, factors).plane

    # 仅按参与计算的边界内顶点确定高程跨度与最大倾斜幅值，并预裁剪调配网格供所有评估复用
    active_verts = _active_vertices(copy)
    zs = np.array([p.z for p in active_verts], dtype=float)
    xs = np.array([p.x - x0 for p in active_verts], dtype=float)
    ys = np.array([p.y - y0 for p in active_verts], dtype=float)
    z_min, z_max = float(zs.min()), float(zs.max())
    span = max(z_max - z_min, 1.0)
    dx_max = float(np.max(np.abs(xs))) if len(xs) else 0.0
    dy_max = float(np.max(np.abs(ys))) if len(ys) else 0.0
    tilt_span = (
        max(abs(sx_bounds[0]), abs(sx_bounds[1])) * dx_max
        + max(abs(sy_bounds[0]), abs(sy_bounds[1])) * dy_max
    ) / 100.0
    h_margin = max(span, tilt_span, 1.0)

    haul_grid = prepare_haul_grid(copy, zone_size)
    compact = float(factors.compact)
    count = [0]

    def evaluate(h0: float, sx: float, sy: float, label: str = "") -> GradeOption:
        plane = PlaneDesign(x0, y0, float(h0), float(sx), float(sy))
        haul = haul_grid.solve_plane(plane, compact)
        cut = sum(z.cut for z in haul.zones)
        fill = sum(z.fill for z in haul.zones)
        cost = rates.total(cut, fill, haul.work, haul.waste, haul.borrow)
        count[0] += 1
        if progress is not None:
            progress(count[0])
        return GradeOption(label, plane, cut, fill, haul.work, haul.waste, haul.borrow, cost)

    # 水平面的基准点换到同一个 (X0, Y0)，高程不变
    flat = PlaneDesign(x0, y0, balanced_flat.elevation, 0.0, 0.0)
    flat_ok = sx_bounds[0] <= 0.0 <= sx_bounds[1] and sy_bounds[0] <= 0.0 <= sy_bounds[1]
    baselines = [
        evaluate(flat.h0, flat.slope_x, flat.slope_y,
                 "挖填平衡水平面" if flat_ok else "挖填平衡水平面（超出坡度范围，仅供对照）"),
        evaluate(clipped.h0, clipped.slope_x, clipped.slope_y, "最小二乘斜面（挖填平衡）"),
    ]
    feasible = [b for b, ok in zip(baselines, (flat_ok, True)) if ok]
    start = min(feasible, key=lambda b: b.cost)

    h0_bounds = (min(z_min - h_margin, start.plane.h0 - h_margin),
                 max(z_max + h_margin, start.plane.h0 + h_margin))
    full_bounds = (h0_bounds, sx_bounds, sy_bounds)
    full_start = (start.plane.h0, start.plane.slope_x, start.plane.slope_y)
    # 仅对上下界严格不同的自由维度优化，避免固定坡度（low == high）导致 Powell 退化
    free_idx = [i for i, (low, high) in enumerate(full_bounds) if low < high]

    def unpack(u: np.ndarray) -> Tuple[float, float, float]:
        arr = np.atleast_1d(np.asarray(u, dtype=float))
        vals = [low for low, _ in full_bounds]
        for pos, idx in enumerate(free_idx):
            low, high = full_bounds[idx]
            vals[idx] = float(np.clip(arr[pos], low, high))
        return vals[0], vals[1], vals[2]

    best_seen = start

    def objective(u: np.ndarray) -> float:
        nonlocal best_seen
        if not np.all(np.isfinite(u)):
            return math.inf
        try:
            cand = evaluate(*unpack(u))
        except ValueError:
            return math.inf
        if math.isfinite(cand.cost) and cand.cost < best_seen.cost:
            best_seen = cand
        return cand.cost if math.isfinite(cand.cost) else math.inf

    # 总费用非负，若起点费用已为 0（如零单价或全平场精确拟合）则已达全局最优，无需继续搜索
    if free_idx and best_seen.cost > 0.0:
        u0 = np.array([
            float(np.clip(full_start[i], full_bounds[i][0], full_bounds[i][1]))
            for i in free_idx
        ], dtype=float)
        active_bounds = [full_bounds[i] for i in free_idx]
        try:
            found = minimize(objective, u0, method="Powell", bounds=active_bounds,
                             options={"maxfev": max(int(MAX_EVALUATIONS), 1), "xtol": 1e-3, "ftol": 1e-6})
        except (ValueError, RuntimeError):
            found = None
        if found is not None and found.x is not None and np.all(np.isfinite(found.x)):
            fx = unpack(np.asarray(found.x, dtype=float))
            bp = best_seen.plane
            if max(abs(fx[0] - bp.h0), abs(fx[1] - bp.slope_x), abs(fx[2] - bp.slope_y)) > 1e-12:
                try:
                    cand = evaluate(*fx)
                except ValueError:
                    cand = None
                if cand is not None and math.isfinite(cand.cost) and cand.cost < best_seen.cost:
                    best_seen = cand

    best = best_seen.with_label("费用最小斜面")
    return GradeResult(rates, sx_bounds, sy_bounds, zone_size, best, baselines, count[0])


def summary_text(result: GradeResult) -> str:
    best = result.best
    reference = min(result.baselines, key=lambda b: b.cost) if result.baselines else None
    text = (f"费用最小斜面：H0 = {best.plane.h0:.3f} m，X 向 {best.plane.slope_x:+.3f}%，Y 向 {best.plane.slope_y:+.3f}%，"
            f"总费用 {best.cost:,.0f} 元")
    if reference is not None and reference.cost > 0:
        text += f"，比“{reference.label}”省 {result.saving:,.0f} 元（{result.saving / reference.cost:.1%}）"
    return text
