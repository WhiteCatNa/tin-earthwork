"""
土方平衡：松散/压实系数换算、挖填平衡的设计标高、最小二乘最优斜面。

可松性系数按《土方与爆破工程施工及验收规范》的习惯：
  最初可松性系数 Ks  = 挖出后的松散体积 / 自然状态体积
  最终可松性系数 Ks' = 回填压实后的体积 / 自然状态体积
挖方按自然方计，填方按压实方计；填方需要的自然方 = 填方 / Ks'。
"""
import math
from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np
from scipy.optimize import brentq

from core.calculator import SurveyPoint, TINEarthworkCalculator
from core.surface import PlaneDesign

# 设计标高的求解精度 (m)
ELEVATION_TOLERANCE = 1e-5
# 斜面坡度的保留位数（%），求出后按此取整，再按取整后的坡度求平衡高程
SLOPE_DECIMALS = 4


@dataclass
class SoilFactors:
    """可松性系数。默认 1.0 表示不换算。"""
    loose: float = 1.0     # 最初可松性系数 Ks
    compact: float = 1.0   # 最终可松性系数 Ks'

    def validate(self) -> "SoilFactors":
        for value, name in ((self.loose, "最初可松性系数 Ks"), (self.compact, "最终可松性系数 Ks'")):
            if isinstance(value, bool) or not isinstance(value, (int, float, np.floating, np.integer)):
                raise ValueError(f"{name}必须是大于 0 的数字")
            num = float(value)
            if not math.isfinite(num) or num <= 0:
                raise ValueError(f"{name}必须是大于 0 的数字")
            if num > 3:
                raise ValueError(f"{name}一般在 1.0～1.5 之间，{num:g} 明显偏大，请核对")
        return self

    @property
    def is_default(self) -> bool:
        return self.loose == 1.0 and self.compact == 1.0

    def describe(self) -> str:
        return f"Ks = {self.loose:g}，Ks' = {self.compact:g}"

    def to_dict(self):
        return {"loose": self.loose, "compact": self.compact}

    @classmethod
    def from_dict(cls, data) -> "SoilFactors":
        data = data or {}
        raw_loose = data.get("loose")
        raw_compact = data.get("compact")
        try:
            loose = 1.0 if raw_loose is None else float(raw_loose)
            compact = 1.0 if raw_compact is None else float(raw_compact)
        except (TypeError, ValueError):
            raise ValueError("可松性系数必须是数字") from None
        return cls(loose, compact)


@dataclass
class SoilBalance:
    """场内土方平衡：挖方（自然方）回填后余多少、缺多少。"""
    cut: float
    fill: float
    factors: SoilFactors

    @property
    def cut_loose(self) -> float:
        """挖方的松方量（装车运输量）。"""
        return self.cut * self.factors.loose

    @property
    def fill_natural(self) -> float:
        """填方需要的自然方。"""
        return self.fill / self.factors.compact

    @property
    def surplus(self) -> float:
        """余土（自然方），负值为缺土。"""
        return self.cut - self.fill_natural

    @property
    def export_loose(self) -> float:
        """余土外运的松方量。"""
        return max(self.surplus, 0.0) * self.factors.loose

    @property
    def borrow_natural(self) -> float:
        """缺土时需外借的自然方。"""
        return max(-self.surplus, 0.0)

    def rows(self) -> List[List]:
        """汇总表各行：项目、数值、单位、说明。"""
        rows = [
            ['可松性系数', self.factors.describe(), '', '挖方按自然方、填方按压实方计'],
            ['挖方松方量', round(self.cut_loose, 3), 'm³', '挖方 × Ks，装车运输量'],
            ['填方所需自然方', round(self.fill_natural, 3), 'm³', "填方 ÷ Ks'"],
        ]
        if self.surplus >= 0:
            rows += [
                ['余土（自然方）', round(self.surplus, 3), 'm³', '挖方回填后剩余'],
                ['余土外运（松方）', round(self.export_loose, 3), 'm³', '余土 × Ks'],
            ]
        else:
            rows.append(['缺土外借（自然方）', round(self.borrow_natural, 3), 'm³', '挖方不够回填，需外借'])
        return rows


def soil_balance(cut: float, fill: float, factors: Optional[SoilFactors] = None) -> SoilBalance:
    if isinstance(cut, bool) or isinstance(fill, bool):
        raise ValueError("挖方量与填方量必须是有限数字")
    try:
        cut_val, fill_val = float(cut), float(fill)
    except (TypeError, ValueError):
        raise ValueError("挖方量与填方量必须是有限数字") from None
    if not (math.isfinite(cut_val) and math.isfinite(fill_val)):
        raise ValueError("挖方量与填方量必须是有限数字")
    if cut_val < -1e-9 or fill_val < -1e-9:
        raise ValueError("挖方量与填方量不能为负数")
    return SoilBalance(max(cut_val, 0.0), max(fill_val, 0.0), (factors or SoilFactors()).validate())


@dataclass
class BalancedDesign:
    """挖填平衡的设计面及其方量。"""
    elevation: Optional[float]          # 统一设计高程；斜面时为 None
    plane: Optional[PlaneDesign]        # 斜面；统一高程时为 None
    cut: float
    fill: float
    balance: SoilBalance


def _design_copy(calculator: TINEarthworkCalculator) -> TINEarthworkCalculator:
    """复制测点、特征线、边界、挖空区和三角网清理设置，不影响界面上的计算器。"""
    if calculator.compare_points:
        raise ValueError("两期对比没有设计面，不能求平衡标高")
    if len(calculator.points) < 3:
        raise ValueError("至少需要 3 个测量点")
    copy = TINEarthworkCalculator()
    copy.add_points([SurveyPoint(p.id, p.x, p.y, p.z) for p in calculator.points])
    copy.set_breaklines(calculator.breaklines)
    copy.set_boundary(list(calculator.boundary_polygon))
    copy.set_holes(calculator.holes, validate=getattr(calculator, "_validate_holes", True))
    copy.set_max_edge_length(calculator.max_edge_length)
    copy.build_tin()
    return copy


def _active_vertices(copy: TINEarthworkCalculator) -> List[SurveyPoint]:
    """返回参与计算的边界内三角形顶点（去重），避免边界外离群点污染求根区间。"""
    seen = set()
    vertices: List[SurveyPoint] = []
    for tri in copy.triangles:
        if tri.is_boundary:
            continue
        for pt in tri.vertex_points:
            key = id(pt)
            if key not in seen:
                seen.add(key)
                vertices.append(pt)
    if not vertices:
        raise ValueError("计算范围内没有测点覆盖，无法求平衡标高")
    return vertices


def _bracket(values: List[float]) -> Tuple[float, float]:
    if not values:
        raise ValueError("无法求得挖填平衡的设计高程，请检查测点高程")
    lo, hi = min(values), max(values)
    if not (math.isfinite(lo) and math.isfinite(hi)):
        raise ValueError("无法求得挖填平衡的设计高程，请检查测点高程")
    margin = max(1.0, (hi - lo) * 1e-3, max(abs(lo), abs(hi)) * 1e-6)
    low, high = lo - margin, hi + margin
    if not (math.isfinite(low) and math.isfinite(high)) or low >= high:
        raise ValueError("无法求得挖填平衡的设计高程，请检查测点高程")
    return low, high


def _bisect_monotone(gap, a: float, b: float, g_a: float, g_b: float) -> float:
    """单调递减函数 gap(a) >= 0 >= gap(b) 的有界二分回退，带 ULP 终止保护，绝不死循环。"""
    lo, hi = a, b
    if g_a == 0.0:
        return lo
    if g_b == 0.0:
        return hi
    for _ in range(100):
        tol = max(ELEVATION_TOLERANCE, 1e-12 * max(abs(lo), abs(hi), 1.0))
        if hi - lo <= tol:
            break
        mid = lo + 0.5 * (hi - lo)
        if mid <= lo or mid >= hi or not math.isfinite(mid):
            break
        g_mid = gap(mid)
        if not math.isfinite(g_mid):
            raise ValueError("平衡标高求解失败：目标函数出现非有限值")
        if g_mid == 0.0:
            return mid
        if g_mid > 0.0:
            lo = mid
        else:
            hi = mid
    return lo + 0.5 * (hi - lo)


def _solve(copy: TINEarthworkCalculator, apply, low: float, high: float,
           factors: SoilFactors) -> Tuple[float, float, float]:
    """求设计面整体高低 h，使 挖方 = 填方 / Ks'。apply(h) 把设计面设到 copy 上。"""
    if not (math.isfinite(low) and math.isfinite(high)) or low >= high:
        raise ValueError("无法求得挖填平衡的设计高程，请检查测点高程")
    compact = float(factors.compact)
    last: List[Optional[Tuple[float, float, float]]] = [None]

    def evaluate(h: float) -> Tuple[float, float, float]:
        apply(h)
        result = copy.calculate_volumes()
        if not math.isfinite(result.computed_area) or result.computed_area <= 0.0:
            raise ValueError("计算范围内没有测点覆盖，无法求平衡标高")
        if not (math.isfinite(result.total_cut) and math.isfinite(result.total_fill)):
            raise ValueError("无法求得挖填平衡的设计高程，请检查测点高程")
        last[0] = (h, result.total_cut, result.total_fill)
        return result.total_cut, result.total_fill, result.computed_area

    def gap(h: float) -> float:
        cut, fill, _ = evaluate(h)
        return cut - fill / compact

    # Ks' ≈ 1 时 净方量 = ∫(z − s)dA − h·A 对 h 严格线性，解析求根并做多步精修；
    # Ks' ≠ 1 时先用该均高收窄区间，自适应扩界后以 brentq + 单调二分回退求根。
    h0 = low + 0.5 * (high - low)
    cut0, fill0, area0 = evaluate(h0)
    h_lin = h0 + (cut0 - fill0) / area0
    if not math.isfinite(h_lin):
        raise ValueError("无法求得挖填平衡的设计高程，请检查测点高程")
    if abs(compact - 1.0) <= 1e-12:
        for _ in range(4):
            cut, fill, area = evaluate(h_lin)
            residual = (cut - fill) / area
            if not math.isfinite(residual):
                raise ValueError("无法求得挖填平衡的设计高程，请检查测点高程")
            if abs(residual) <= ELEVATION_TOLERANCE * 1e-2:
                return h_lin, cut, fill
            next_h = h_lin + residual
            if not math.isfinite(next_h) or next_h == h_lin:
                return h_lin, cut, fill
            h_lin = next_h
        cut, fill, area = evaluate(h_lin)
        if abs((cut - fill) / area) <= ELEVATION_TOLERANCE:
            return h_lin, cut, fill

    h_mid = min(max(h_lin, low), high)
    mid_gap = gap(h_mid)
    if not math.isfinite(mid_gap):
        raise ValueError("无法求得挖填平衡的设计高程，请检查测点高程")
    if mid_gap == 0.0:
        return h_mid, last[0][1], last[0][2]

    span = max(high - low, 1.0)
    if mid_gap > 0.0:
        a, g_a = h_mid, mid_gap
        b = high if high > a else a + span
        g_b = gap(b)
        step = max(b - a, span)
        for _ in range(32):
            if not math.isfinite(g_b):
                raise ValueError("无法求得挖填平衡的设计高程，请检查测点高程")
            if g_b <= 0.0:
                break
            a, g_a = b, g_b
            step *= 2.0
            b = a + step
            if not math.isfinite(b):
                raise ValueError("无法求得挖填平衡的设计高程，请检查测点高程")
            g_b = gap(b)
        if not math.isfinite(g_b) or g_b > 0.0:
            raise ValueError("无法求得挖填平衡的设计高程，请检查测点高程")
        if g_b == 0.0:
            return b, last[0][1], last[0][2]
    else:
        b, g_b = h_mid, mid_gap
        a = low if low < b else b - span
        g_a = gap(a)
        step = max(b - a, span)
        for _ in range(32):
            if not math.isfinite(g_a):
                raise ValueError("无法求得挖填平衡的设计高程，请检查测点高程")
            if g_a >= 0.0:
                break
            b, g_b = a, g_a
            step *= 2.0
            a = b - step
            if not math.isfinite(a):
                raise ValueError("无法求得挖填平衡的设计高程，请检查测点高程")
            g_a = gap(a)
        if not math.isfinite(g_a) or g_a < 0.0:
            raise ValueError("无法求得挖填平衡的设计高程，请检查测点高程")
        if g_a == 0.0:
            return a, last[0][1], last[0][2]

    h: Optional[float] = None
    if b - a <= max(ELEVATION_TOLERANCE, 1e-12 * max(abs(a), abs(b), 1.0)):
        h = a + 0.5 * (b - a)
    else:
        try:
            root, info = brentq(
                gap, a, b, xtol=ELEVATION_TOLERANCE, rtol=1e-12, maxiter=200,
                full_output=True, disp=False,
            )
            if info.converged and math.isfinite(root):
                h = float(root)
        except ValueError:
            h = None
        if h is None:
            h = _bisect_monotone(gap, a, b, g_a, g_b)
    if not math.isfinite(h):
        raise ValueError("平衡标高求解未收敛，请检查测点高程与可松性系数")
    if last[0] is not None and last[0][0] == h:
        return h, last[0][1], last[0][2]
    cut, fill, _ = evaluate(h)
    return h, cut, fill


def _balance_elevation_on_copy(copy: TINEarthworkCalculator, factors: SoilFactors) -> BalancedDesign:
    zs = [p.z for p in _active_vertices(copy)]
    low, high = _bracket(zs)
    h, cut, fill = _solve(copy, copy.set_design_elevation, low, high, factors)
    return BalancedDesign(h, None, cut, fill, soil_balance(cut, fill, factors))


def balance_elevation(calculator: TINEarthworkCalculator, factors: Optional[SoilFactors] = None) -> BalancedDesign:
    """挖填平衡的统一设计高程（考虑可松性系数时，挖方自然方恰好够回填）。"""
    factors = (factors or SoilFactors()).validate()
    copy = _design_copy(calculator)
    return _balance_elevation_on_copy(copy, factors)


def _balance_plane_on_copy(copy: TINEarthworkCalculator, plane: PlaneDesign,
                           factors: SoilFactors) -> BalancedDesign:
    if not all(
        not isinstance(v, bool) and isinstance(v, (int, float, np.floating, np.integer)) and math.isfinite(float(v))
        for v in (plane.x0, plane.y0, plane.slope_x, plane.slope_y)
    ):
        raise ValueError("斜面基准点坐标或坡度不是有限数字")
    sx, sy = float(plane.slope_x) / 100.0, float(plane.slope_y) / 100.0
    x0, y0 = float(plane.x0), float(plane.y0)
    offsets = [
        p.z - (sx * (p.x - x0) + sy * (p.y - y0))
        for p in _active_vertices(copy)
    ]
    low, high = _bracket(offsets)

    def apply(h: float):
        copy.set_design_plane(PlaneDesign(x0, y0, h, float(plane.slope_x), float(plane.slope_y)))

    h, cut, fill = _solve(copy, apply, low, high, factors)
    solved = PlaneDesign(x0, y0, h, float(plane.slope_x), float(plane.slope_y))
    return BalancedDesign(None, solved, cut, fill, soil_balance(cut, fill, factors))


def balance_plane(calculator: TINEarthworkCalculator, plane: PlaneDesign,
                  factors: Optional[SoilFactors] = None) -> BalancedDesign:
    """保持斜面的基准点和坡度不变，求挖填平衡的基准高程 H0。"""
    factors = (factors or SoilFactors()).validate()
    copy = _design_copy(calculator)
    return _balance_plane_on_copy(copy, plane, factors)


def _central_moments(pieces) -> Tuple[float, float, float, float, float, float, float, float, float]:
    """两趟中心矩积分：(area, xc, yc, zc, cxx, cxy, cyy, cxz, cyz)，消除高程/坐标大基数相消误差。"""
    tri_xy_list: List[np.ndarray] = []
    tri_z_list: List[np.ndarray] = []
    tri_sign_list: List[float] = []
    fan_x0: List[np.ndarray] = []
    fan_y0: List[np.ndarray] = []
    fan_z0: List[np.ndarray] = []
    fan_x1: List[np.ndarray] = []
    fan_y1: List[np.ndarray] = []
    fan_z1: List[np.ndarray] = []
    fan_x2: List[np.ndarray] = []
    fan_y2: List[np.ndarray] = []
    fan_z2: List[np.ndarray] = []
    fan_w: List[np.ndarray] = []

    for polygon, heights, sign in pieces:
        n = len(polygon)
        if n < 3:
            continue
        if n == 3:
            tri_xy_list.append(polygon)
            tri_z_list.append(heights)
            tri_sign_list.append(sign)
            continue
        poly = np.asarray(polygon, dtype=float)
        hs = np.asarray(heights, dtype=float)
        k = n - 2
        x0_v, y0_v, z0_v = poly[0, 0], poly[0, 1], hs[0]
        x1_v, y1_v, z1_v = poly[1:-1, 0], poly[1:-1, 1], hs[1:-1]
        x2_v, y2_v, z2_v = poly[2:, 0], poly[2:, 1], hs[2:]
        areas = ((x1_v - x0_v) * (y2_v - y0_v) - (x2_v - x0_v) * (y1_v - y0_v)) * 0.5
        if float(areas.sum()) < 0.0:
            areas = -areas
        fan_x0.append(np.full(k, x0_v, dtype=float))
        fan_y0.append(np.full(k, y0_v, dtype=float))
        fan_z0.append(np.full(k, z0_v, dtype=float))
        fan_x1.append(x1_v)
        fan_y1.append(y1_v)
        fan_z1.append(z1_v)
        fan_x2.append(x2_v)
        fan_y2.append(y2_v)
        fan_z2.append(z2_v)
        fan_w.append(sign * (areas / 3.0))

    if tri_xy_list:
        tri_xy = np.asarray(tri_xy_list, dtype=float)
        tri_z = np.asarray(tri_z_list, dtype=float)
        tri_sign = np.asarray(tri_sign_list, dtype=float)
        tx0, ty0 = tri_xy[:, 0, 0], tri_xy[:, 0, 1]
        tx1, ty1 = tri_xy[:, 1, 0], tri_xy[:, 1, 1]
        tx2, ty2 = tri_xy[:, 2, 0], tri_xy[:, 2, 1]
        t_area = np.abs(((tx1 - tx0) * (ty2 - ty0) - (tx2 - tx0) * (ty1 - ty0)) * 0.5)
        fan_x0.append(tx0)
        fan_y0.append(ty0)
        fan_z0.append(tri_z[:, 0])
        fan_x1.append(tx1)
        fan_y1.append(ty1)
        fan_z1.append(tri_z[:, 1])
        fan_x2.append(tx2)
        fan_y2.append(ty2)
        fan_z2.append(tri_z[:, 2])
        fan_w.append(tri_sign * (t_area / 3.0))

    if not fan_w:
        return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0

    x0 = np.concatenate(fan_x0)
    y0 = np.concatenate(fan_y0)
    z0 = np.concatenate(fan_z0)
    x1 = np.concatenate(fan_x1)
    y1 = np.concatenate(fan_y1)
    z1 = np.concatenate(fan_z1)
    x2 = np.concatenate(fan_x2)
    y2 = np.concatenate(fan_y2)
    z2 = np.concatenate(fan_z2)
    w = np.concatenate(fan_w)

    area = float(3.0 * np.sum(w))
    if not math.isfinite(area) or area <= 0.0:
        return area, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0

    # 第一趟先减去参考锚点，消除高海拔（如 4500m）或偏置局部坐标与挖空扣减的相消误差
    x_ref, y_ref, z_ref = float(x0[0]), float(y0[0]), float(z0[0])
    sx = float(np.sum(w * ((x0 - x_ref) + (x1 - x_ref) + (x2 - x_ref))))
    sy = float(np.sum(w * ((y0 - y_ref) + (y1 - y_ref) + (y2 - y_ref))))
    sz = float(np.sum(w * ((z0 - z_ref) + (z1 - z_ref) + (z2 - z_ref))))
    if not (math.isfinite(sx) and math.isfinite(sy) and math.isfinite(sz)):
        return area, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0

    xc, yc, zc = x_ref + sx / area, y_ref + sy / area, z_ref + sz / area
    dx0, dx1, dx2 = x0 - xc, x1 - xc, x2 - xc
    dy0, dy1, dy2 = y0 - yc, y1 - yc, y2 - yc
    dz0, dz1, dz2 = z0 - zc, z1 - zc, z2 - zc
    mx0, mx1, mx2 = 0.5 * (dx0 + dx1), 0.5 * (dx1 + dx2), 0.5 * (dx2 + dx0)
    my0, my1, my2 = 0.5 * (dy0 + dy1), 0.5 * (dy1 + dy2), 0.5 * (dy2 + dy0)
    mz0, mz1, mz2 = 0.5 * (dz0 + dz1), 0.5 * (dz1 + dz2), 0.5 * (dz2 + dz0)

    cxx = float(np.sum(w * (mx0 * mx0 + mx1 * mx1 + mx2 * mx2)))
    cxy = float(np.sum(w * (mx0 * my0 + mx1 * my1 + mx2 * my2)))
    cyy = float(np.sum(w * (my0 * my0 + my1 * my1 + my2 * my2)))
    cxz = float(np.sum(w * (mx0 * mz0 + mx1 * mz1 + mx2 * mz2)))
    cyz = float(np.sum(w * (my0 * mz0 + my1 * mz1 + my2 * mz2)))
    return area, xc, yc, zc, cxx, cxy, cyy, cxz, cyz


def _best_fit_plane_on_copy(copy: TINEarthworkCalculator, factors: SoilFactors) -> BalancedDesign:
    area, xc, yc, zc, cxx, cxy, cyy, cxz, cyz = _central_moments(copy.computed_pieces())
    if not all(math.isfinite(v) for v in (area, xc, yc, zc, cxx, cxy, cyy, cxz, cyz)) or area <= 0:
        raise ValueError("计算范围内没有测点覆盖，无法求最优斜面")
    if cxx <= 0.0 or cyy <= 0.0:
        raise ValueError("计算范围过于狭长，无法确定最优斜面的坡度")
    # 归一化 2×2 正定协方差矩阵，防止 cxx*cyy 溢出/下溢并严格拦截负行列式
    scale = max(cxx, cyy)
    nxx, nxy, nyy = cxx / scale, cxy / scale, cyy / scale
    ndet = nxx * nyy - nxy * nxy
    if not math.isfinite(ndet) or ndet <= 1e-12 * max(nxx * nyy, 1e-30):
        raise ValueError("计算范围过于狭长，无法确定最优斜面的坡度")
    nxz, nyz = cxz / scale, cyz / scale
    a = (nyy * nxz - nxy * nyz) / ndet
    b = (nxx * nyz - nxy * nxz) / ndet
    if not (math.isfinite(a) and math.isfinite(b)):
        raise ValueError("计算范围过于狭长，无法确定最优斜面的坡度")
    ox, oy = copy.origin
    plane = PlaneDesign(
        x0=round(float(xc + ox), 3), y0=round(float(yc + oy), 3), h0=float(zc),
        slope_x=round(float(a) * 100, SLOPE_DECIMALS), slope_y=round(float(b) * 100, SLOPE_DECIMALS),
    )
    return _balance_plane_on_copy(copy, plane, factors)


def best_fit_plane(calculator: TINEarthworkCalculator, factors: Optional[SoilFactors] = None) -> BalancedDesign:
    """最小二乘最优斜面：使 ∫(地面 − 设计面)² 最小（挖填总量最小的平面），再按可松性系数调到挖填平衡。

    基准点取计算范围的形心。
    """
    factors = (factors or SoilFactors()).validate()
    copy = _design_copy(calculator)
    return _best_fit_plane_on_copy(copy, factors)
