"""
土方量不确定度评定与补测点推荐。

TIN 法方量的误差有两部分：
1. 内插误差：三角形内用平面代替真实地面。它不是纯随机的——山包被“削平”、沟谷被“填高”，
   挖方、填方都系统性偏小，测点越稀偏得越多。
2. 测量误差：每个测点高程的随机误差 σm（及可选的系统误差 σb）。方量对测点高程是线性的，
   Var = σm²·Σwi² + σb²·A²，wi 为测点 i 分担的面积。

内插误差用“抽稀外推”（Richardson 外推）从测点自身估计，不需要额外数据：
   随机保留一半内部测点（凸包上的点全部保留，计算范围不变）重算方量 Vk。三角形边长 h 放大 √2 倍，
   线性内插的误差与 h² 成正比，偏差翻倍，于是 TIN 法方量的偏差估计为
       B = mean(Vk − V) / (1/f − 1)        （f 为保留比例，取 0.5）
   修正后估计 V − B；内插部分的不确定度取
       σ² = sd²·(1 + 1/K) + (c·B)²
   sd 为各次 (Vk − V)/(1/f − 1) 的标准差（随机抽稀造成的离散），c·B 计入“偏差估计本身不准”。
   挖填差值的这一项按 c²(B挖² + B填²) 计：挖方、填方偏差相减后大部分抵消，但各自的估计误差并不抵消。
   测点接近规则格网（最近邻距离变异系数 < 0.3）时，随机抽稀打破了规则性，偏差估计不如不规则布点可靠，
   c 取 1.0，否则取 0.5。

补测点推荐：线性内插在三角形内的平均误差约为 κ·Σℓ²/12（ℓ 为边长，κ 为当地地面弯曲程度，1/m），
三角形的方量误差尺度为 κ·g，g = A·Σℓ²/12。κ 由留一交叉验证（逐个去掉内部测点、用相邻点内插、看残差）
按邻域估计。在三角形形心补一点把它分成三个小三角形，g 变小；按“误差尺度减少最多”贪心选点，
被分出的小三角形继续参与竞选。
"""
import heapq
import math
from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional, Sequence, Tuple

import numpy as np

from core.breaklines import Breakline
from core.calculator import DUPLICATE_TOLERANCE, CalculationResult, SurveyPoint, TINEarthworkCalculator
from core.geometry import points_in_ring

XY = Tuple[float, float]
Z95 = 1.959964
FRACTION = 0.5            # 抽稀时保留的内部测点比例
REPEATS = 8               # 抽稀次数
BIAS_INFLATION = 0.5      # c：偏差估计本身的不确定度按 c·B 计（不规则布点）
BIAS_INFLATION_REGULAR = 1.0   # 接近规则格网时随机抽稀破坏了规则性，偏差估计更不准，c 取大一些
MIN_INTERIOR = 20         # 内部测点少于此数时不做抽稀外推
REGULAR_CV = 0.3          # 最近邻距离的变异系数低于此值视为接近规则格网
MAX_LOO_POINTS = 5000
SHRINK = 5.0              # 局部 κ 向全局值收缩的强度（相当于多少个“虚拟邻点”）
LABELS = ("挖方", "填方", "挖填差值")


@dataclass
class LooStats:
    count: int
    rmse: float               # 留一残差的均方根 (m)
    kappa: float              # 全局曲率尺度 κ (1/m)


@dataclass
class Recommendation:
    x: float
    y: float
    reduction: float          # 该点使内插误差指标 Σκ·g 减少 (m³)
    remaining: float          # 补测到这个点为止，内插误差指标剩余的比例


@dataclass
class UncertaintyResult:
    sigma_measure: float
    sigma_bias: float
    repeats: int = 0                                   # 实际完成的抽稀次数
    regular: bool = False                              # 测点接近规则格网
    tin: Tuple[float, float, float] = (0.0, 0.0, 0.0)  # TIN 法 挖方、填方、挖填差值
    bias: Tuple[float, float, float] = (0.0, 0.0, 0.0)   # 估计的 TIN 法偏差（TIN − 真值）
    sigma: Tuple[float, float, float] = (0.0, 0.0, 0.0)  # 修正后估计的 1σ
    interp_sigma: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    measure_sigma: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    loo: Optional[LooStats] = None
    triangle_sigma: List[Tuple[List[XY], float]] = field(default_factory=list)   # 三角形平均内插误差尺度 (m)
    indicator: float = 0.0                              # 内插误差指标 Σκ·g (m³)
    recommendations: List[Recommendation] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    natural_map: Optional["ErrorMap"] = field(default=None, repr=False)   # 实测（前期）地面的内插误差分布
    compare_map: Optional["ErrorMap"] = field(default=None, repr=False)   # 两期对比时后期地面的内插误差分布
    significance: Optional[Any] = None                 # 变化显著性（core.significance.SignificanceResult）

    @property
    def estimate(self) -> Tuple[float, float, float]:
        return tuple(v - b for v, b in zip(self.tin, self.bias))

    def rows(self) -> List[Tuple[str, float, float, float, Optional[float]]]:
        """[(项目, TIN 法方量, 修正后估计, 95% 区间半宽, 半宽占估计值 %)]"""
        out = []
        for label, value, estimate, sigma in zip(LABELS, self.tin, self.estimate, self.sigma):
            half = Z95 * sigma
            pct: Optional[float] = None
            if math.isfinite(half) and math.isfinite(estimate) and abs(estimate) > 1e-9:
                try:
                    raw_pct = half / abs(estimate) * 100.0
                except OverflowError:
                    raw_pct = math.inf
                if math.isfinite(raw_pct):
                    pct = raw_pct
            out.append((label, value, estimate, half, pct))
        return out

    def summary_text(self) -> str:
        cut, fill, _ = self.rows()[:3]
        text = (f"不确定度：挖方 {cut[2]:,.1f} ± {cut[3]:,.1f} m³，填方 {fill[2]:,.1f} ± {fill[3]:,.1f} m³"
                f"（修正后估计 ± 95% 区间半宽）")
        if self.recommendations:
            text += f"；推荐补测 {len(self.recommendations)} 点，内插误差指标可降至 {self.recommendations[-1].remaining:.0%}"
        return text


# ---------------------------------------------------------------------------
# 抽稀外推
# ---------------------------------------------------------------------------

def _copy_points(points: Sequence[SurveyPoint]) -> List[SurveyPoint]:
    return [SurveyPoint(p.id, p.x, p.y, p.z, p.design_z, p.delta_z, p.has_design_z) for p in points]


def _hull_mask(points: Sequence[SurveyPoint]) -> np.ndarray:
    if not points:
        return np.zeros(0, dtype=bool)
    mask = np.zeros(len(points), dtype=bool)
    if len(points) < 3:
        mask[:] = True
        return mask
    from scipy.spatial import ConvexHull, QhullError

    xy = np.array([(p.x, p.y) for p in points], dtype=float)
    if not np.all(np.isfinite(xy)):
        mask[:] = True
        return mask
    try:
        # 首点锚定：对 8 位 CGCS2000 大坐标保持 Sterbenz 无舍入差分
        mask[ConvexHull(xy - xy[0]).vertices] = True
    except QhullError:
        mask[:] = True
    return mask


def _sampling_mask(points: Sequence[SurveyPoint], lines: Sequence[Breakline]) -> np.ndarray:
    """抽稀时固定凸包及不带高程的特征线顶点，保留约束构网所需的测点。"""
    fixed = _hull_mask(points)
    if not points or not lines:
        return fixed
    vertices = [(x, y) for line in lines for x, y, z in line.vertices if z is None]
    if not vertices:
        return fixed
    from scipy.spatial import cKDTree

    xy = np.array([(p.x, p.y) for p in points], dtype=float)
    verts = np.asarray(vertices, dtype=float)
    if not np.all(np.isfinite(xy)):
        return fixed
    finite_v = np.all(np.isfinite(verts), axis=1)
    if not np.any(finite_v):
        return fixed
    origin = xy[0]
    tree = cKDTree(xy - origin)
    distances, indices = tree.query(verts[finite_v] - origin)
    fixed[indices[distances <= DUPLICATE_TOLERANCE]] = True
    return fixed


def _subsample(points: Sequence[SurveyPoint], hull: np.ndarray, fraction: float,
               rng: np.random.Generator) -> List[SurveyPoint]:
    if not points:
        return []
    interior = np.nonzero(~hull)[0]
    count = min(max(int(round(len(interior) * fraction)), 0), len(interior))
    keep = rng.choice(interior, count, replace=False) if count > 0 else np.empty(0, dtype=int)
    chosen = np.sort(np.concatenate([np.nonzero(hull)[0], keep]))
    return [points[i] for i in chosen.tolist()]


def _clone(calculator: TINEarthworkCalculator, points: Sequence[SurveyPoint],
           compare: Optional[Sequence[SurveyPoint]], fraction: float) -> TINEarthworkCalculator:
    """按 calculator 的设置（设计面、边界、挖空区、特征线）用另一组测点建一个计算器。"""
    calc = TINEarthworkCalculator(calculator.design_elevation)
    calc.design_plane = calculator.design_plane
    calc.design_overrides = dict(calculator.design_overrides)
    calc.add_points(_copy_points(points))
    if compare:
        calc.set_compare_points(_copy_points(compare), calculator.compare_kind)
    calc.set_boundary(list(calculator.boundary_polygon or []))
    calc.set_holes(calculator.holes, validate=False)
    if calculator.max_edge_length:
        # 抽稀后边长约放大 1/√f 倍，剔除阈值同步放大，否则凸包边缘会多剔掉三角形
        scaled_edge = calculator.max_edge_length / math.sqrt(fraction)
        if math.isfinite(scaled_edge):
            calc.set_max_edge_length(scaled_edge)
    if hasattr(calculator, "set_breaklines"):
        calc.set_breaklines(getattr(calculator, "breaklines", None), getattr(calculator, "compare_breaklines", None))
    return calc


def _volumes(result: CalculationResult) -> np.ndarray:
    return np.array([result.total_cut, result.total_fill, result.net_volume], dtype=float)


def _nearest_cv(points: Sequence[SurveyPoint]) -> float:
    """最近邻距离的变异系数：随机布点约 0.5，规则格网接近 0。"""
    if len(points) < 10:
        return 1.0
    from scipy.spatial import cKDTree

    xy = np.array([(p.x, p.y) for p in points], dtype=float)
    if not np.all(np.isfinite(xy)):
        return 1.0
    xy = xy - xy[0]
    distance, _ = cKDTree(xy).query(xy, k=2)
    nearest = distance[:, 1]
    mean = float(nearest.mean())
    return float(nearest.std() / mean) if math.isfinite(mean) and mean > 0 else 0.0


# ---------------------------------------------------------------------------
# 测量误差
# ---------------------------------------------------------------------------

def _area_weights_norm(points: Sequence[SurveyPoint], region_area: float) -> float:
    """√(Σwi²)：wi 为测点分担的面积（含该点的三角形面积 / 3），按实际计算面积缩放，抗极端面积上下溢。"""
    if not math.isfinite(region_area) or region_area <= 0.0:
        return 0.0
    if len(points) < 3:
        return float(region_area)
    from scipy.spatial import Delaunay, QhullError

    xy = np.array([(p.x, p.y) for p in points], dtype=float)
    if not np.all(np.isfinite(xy)):
        return float(region_area)
    try:
        tri = Delaunay(xy - xy[0])
    except QhullError:
        return float(region_area)
    if len(tri.simplices) == 0:
        return float(region_area)
    corners = tri.points[tri.simplices]
    u, v = corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]
    area = np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]) / 2.0
    total = float(area.sum())
    if not math.isfinite(total) or total <= 0.0:
        return float(region_area)
    weights = np.bincount(tri.simplices.ravel(), weights=np.repeat(area / 3.0, 3), minlength=len(xy))
    wn = weights / total
    return float(np.linalg.norm(wn)) * float(region_area)


def _area_weights2(points: Sequence[SurveyPoint], region_area: float) -> float:
    """Σwi²：wi 为测点分担的面积（含该点的三角形面积 / 3），按实际计算面积缩放。"""
    norm = _area_weights_norm(points, region_area)
    return norm * norm


# ---------------------------------------------------------------------------
# 留一交叉验证与局部曲率（补测点推荐、误差分布图）
# ---------------------------------------------------------------------------

def _loo_find_simplex_fast(rel: np.ndarray) -> Optional[Tuple[int, int, int, float, float, float]]:
    """对 1 环邻点（已平移至待测点 (0, 0) 为原点）用空外接圆削耳法求包含原点的 Delaunay 三角形。

    仅在满足严格正面积、空外接圆与有效重心坐标时返回 (a, b, c, l0, l1, l2)；
    遇退化、共线或高阶邻域（deg > 12）返回 None，由调用方回退至 scipy.spatial.Delaunay。
    """
    deg = len(rel)
    if deg < 3 or deg > 12:
        return None
    r_scale = float(np.max(np.abs(rel)))
    if not math.isfinite(r_scale) or r_scale <= 0.0:
        return None
    inv_s = 1.0 / r_scale
    ux = (rel[:, 0] * inv_s).tolist()
    uy = (rel[:, 1] * inv_s).tolist()
    ring = sorted(range(deg), key=lambda k: math.atan2(uy[k], ux[k]))
    all_pts = list(range(deg))
    tol_orient = 1e-12
    tol_ic = 1e-12
    tol_bary = -1e-12

    while len(ring) >= 3:
        m = len(ring)
        if m == 3:
            a, b, c = ring[0], ring[1], ring[2]
            ax, ay = ux[a], uy[a]
            bx, by = ux[b], uy[b]
            cx, cy = ux[c], uy[c]
            det = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
            if not math.isfinite(det) or det <= tol_orient:
                return None
            for d in all_pts:
                if d == a or d == b or d == c:
                    continue
                dx, dy = ux[d], uy[d]
                adx, ady = ax - dx, ay - dy
                bdx, bdy = bx - dx, by - dy
                cdx, cdy = cx - dx, cy - dy
                ad2 = adx * adx + ady * ady
                bd2 = bdx * bdx + bdy * bdy
                cd2 = cdx * cdx + cdy * cdy
                ic = (
                    adx * (bdy * cd2 - bd2 * cdy)
                    - ady * (bdx * cd2 - bd2 * cdx)
                    + ad2 * (bdx * cdy - bdy * cdx)
                )
                if not math.isfinite(ic) or ic > tol_ic:
                    return None
            inv_det = 1.0 / det
            l0 = (bx * cy - by * cx) * inv_det
            l1 = (cx * ay - cy * ax) * inv_det
            l2 = 1.0 - l0 - l1
            if (
                math.isfinite(l0) and math.isfinite(l1) and math.isfinite(l2)
                and l0 >= tol_bary and l1 >= tol_bary and l2 >= tol_bary
            ):
                return a, b, c, l0, l1, l2
            return None

        peeled = False
        for pos in range(m):
            a = ring[pos - 1]
            b = ring[pos]
            c = ring[(pos + 1) % m]
            ax, ay = ux[a], uy[a]
            bx, by = ux[b], uy[b]
            cx, cy = ux[c], uy[c]
            det = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
            if not math.isfinite(det) or det <= tol_orient:
                continue
            empty = True
            for d in all_pts:
                if d == a or d == b or d == c:
                    continue
                dx, dy = ux[d], uy[d]
                adx, ady = ax - dx, ay - dy
                bdx, bdy = bx - dx, by - dy
                cdx, cdy = cx - dx, cy - dy
                ad2 = adx * adx + ady * ady
                bd2 = bdx * bdx + bdy * bdy
                cd2 = cdx * cdx + cdy * cdy
                ic = (
                    adx * (bdy * cd2 - bd2 * cdy)
                    - ady * (bdx * cd2 - bd2 * cdx)
                    + ad2 * (bdx * cdy - bdy * cdx)
                )
                if not math.isfinite(ic) or ic > tol_ic:
                    empty = False
                    break
            if not empty:
                continue
            inv_det = 1.0 / det
            l0 = (bx * cy - by * cx) * inv_det
            l1 = (cx * ay - cy * ax) * inv_det
            l2 = 1.0 - l0 - l1
            if (
                math.isfinite(l0) and math.isfinite(l1) and math.isfinite(l2)
                and l0 >= tol_bary and l1 >= tol_bary and l2 >= tol_bary
            ):
                return a, b, c, l0, l1, l2
            ring.pop(pos)
            peeled = True
            break
        if not peeled:
            return None
    return None


def _loo(xy: np.ndarray, z: np.ndarray, rng: np.random.Generator, tri: Optional[Any] = None):
    """返回 (点下标, 残差 r, q, Σλ²)，只含内部测点（凸包上的点去掉后是外推，不参与）。

    r 为去掉该点后由相邻点内插的残差，q = Σλi|p − vi|²（λ 为重心坐标），对二阶光滑地面 r ≈ κ·ξ·q。
    """
    from scipy.spatial import Delaunay, QhullError

    if len(xy) < 4:
        return None
    xy_arr = np.asarray(xy, dtype=float)
    z_arr = np.asarray(z, dtype=float)
    if not (np.all(np.isfinite(xy_arr)) and np.all(np.isfinite(z_arr))):
        return None
    if tri is None:
        xy_work = xy_arr - xy_arr[0]
        try:
            tri = Delaunay(xy_work)
        except QhullError:
            return None
    else:
        xy_work = xy_arr
    indptr, indices = tri.vertex_neighbor_vertices
    hull = np.zeros(len(xy_work), dtype=bool)
    if len(tri.convex_hull):
        hull[np.unique(tri.convex_hull)] = True
    candidates = np.nonzero(~hull)[0]
    if len(candidates) == 0:
        return None
    if len(candidates) > MAX_LOO_POINTS:
        candidates = np.sort(rng.choice(candidates, MAX_LOO_POINTS, replace=False))

    idx_list: List[int] = []
    res_list: List[float] = []
    q_list: List[float] = []
    lam2_list: List[float] = []
    xs = xy_work[:, 0].tolist()
    ys = xy_work[:, 1].tolist()
    zs = z_arr.tolist()
    zero2 = np.zeros(2, dtype=float)
    for i in candidates.tolist():
        neighbors = indices[indptr[i]:indptr[i + 1]]
        deg = len(neighbors)
        if deg < 3:
            continue
        px = xs[i]
        py = ys[i]
        if deg == 3:
            c0, c1, c2 = int(neighbors[0]), int(neighbors[1]), int(neighbors[2])
            rx0, ry0 = xs[c0] - px, ys[c0] - py
            rx1, ry1 = xs[c1] - px, ys[c1] - py
            rx2, ry2 = xs[c2] - px, ys[c2] - py
            det = (rx1 - rx0) * (ry2 - ry0) - (ry1 - ry0) * (rx2 - rx0)
            scale2 = max(rx0 * rx0 + ry0 * ry0, rx1 * rx1 + ry1 * ry1, rx2 * rx2 + ry2 * ry2)
            if not math.isfinite(det) or abs(det) <= max(1e-30, 1e-12 * scale2):
                continue
            inv_det = 1.0 / det
            l0 = (rx1 * ry2 - ry1 * rx2) * inv_det
            l1 = (rx2 * ry0 - ry2 * rx0) * inv_det
            l2 = 1.0 - l0 - l1
            if (
                not (math.isfinite(l0) and math.isfinite(l1) and math.isfinite(l2))
                or l0 < -1e-12 or l1 < -1e-12 or l2 < -1e-12
            ):
                continue
        else:
            # 1 环邻域以待测点为局部原点平移，消除长廊道/大坐标 Qhull 病态误差
            rel = xy_work[neighbors] - xy_work[i]
            found = _loo_find_simplex_fast(rel)
            if found is not None:
                a, b, c, l0, l1, l2 = found
                c0, c1, c2 = int(neighbors[a]), int(neighbors[b]), int(neighbors[c])
                rx0, ry0 = float(rel[a, 0]), float(rel[a, 1])
                rx1, ry1 = float(rel[b, 0]), float(rel[b, 1])
                rx2, ry2 = float(rel[c, 0]), float(rel[c, 1])
            else:
                try:
                    sub = Delaunay(rel)
                except QhullError:
                    continue
                simplex = int(sub.find_simplex(zero2))
                if simplex < 0:
                    continue
                simp = sub.simplices[simplex]
                a, b, c = int(simp[0]), int(simp[1]), int(simp[2])
                rx0, ry0 = float(rel[a, 0]), float(rel[a, 1])
                rx1, ry1 = float(rel[b, 0]), float(rel[b, 1])
                rx2, ry2 = float(rel[c, 0]), float(rel[c, 1])
                det = (rx1 - rx0) * (ry2 - ry0) - (ry1 - ry0) * (rx2 - rx0)
                scale2 = max(rx0 * rx0 + ry0 * ry0, rx1 * rx1 + ry1 * ry1, rx2 * rx2 + ry2 * ry2)
                if not math.isfinite(det) or abs(det) <= max(1e-30, 1e-12 * scale2):
                    continue
                inv_det = 1.0 / det
                l0 = (rx1 * ry2 - ry1 * rx2) * inv_det
                l1 = (rx2 * ry0 - ry2 * rx0) * inv_det
                l2 = 1.0 - l0 - l1
                if (
                    not (math.isfinite(l0) and math.isfinite(l1) and math.isfinite(l2))
                    or l0 < -1e-12 or l1 < -1e-12 or l2 < -1e-12
                ):
                    continue
                c0, c1, c2 = int(neighbors[a]), int(neighbors[b]), int(neighbors[c])
        d0 = rx0 * rx0 + ry0 * ry0
        d1 = rx1 * rx1 + ry1 * ry1
        d2 = rx2 * rx2 + ry2 * ry2
        q = max(l0 * d0 + l1 * d1 + l2 * d2, 0.0)
        z_hat = l0 * zs[c0] + l1 * zs[c1] + l2 * zs[c2]
        res_val = zs[i] - z_hat
        lam2_val = l0 * l0 + l1 * l1 + l2 * l2
        if not (math.isfinite(q) and math.isfinite(res_val) and math.isfinite(lam2_val)):
            continue
        idx_list.append(i)
        res_list.append(res_val)
        q_list.append(q)
        lam2_list.append(lam2_val)
    if not idx_list:
        return None
    return (
        np.asarray(idx_list, dtype=int),
        np.asarray(res_list, dtype=float),
        np.asarray(q_list, dtype=float),
        np.asarray(lam2_list, dtype=float),
    )


def _kappa2(residual: np.ndarray, q: np.ndarray, lam2: np.ndarray, sigma_m: float) -> float:
    """κ² 的加权最小二乘估计：E[r²] = κ²q² + σm²(1 + Σλ²)（对 q 归一化防 q⁴ 上下溢）。"""
    if len(q) == 0:
        return 0.0
    q_scale = float(np.max(q))
    if not math.isfinite(q_scale) or q_scale <= 0.0:
        return 0.0
    qn = q / q_scale
    qn2 = qn * qn
    denominator = float((qn2 * qn2).sum())
    if not math.isfinite(denominator) or denominator <= 0.0:
        return 0.0
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        # 使用 (r/q_scale)² - (σm/q_scale)²*(1+λ²) 同步防大残差或大 σm 平方溢出
        r_scaled = residual / q_scale
        sm_scaled = sigma_m / q_scale
        excess = r_scaled * r_scaled - (sm_scaled * sm_scaled) * (1.0 + lam2)
        num = float(np.sum(excess * qn2))
    if not math.isfinite(num):
        return 0.0
    val = num / denominator
    return max(val, 0.0) if math.isfinite(val) else 0.0


def _local_kappa2(n: int, neighbors: Tuple[np.ndarray, np.ndarray], loo, sigma_m: float,
                  kappa2: float) -> np.ndarray:
    """每个测点处的局部 κ²：本点及相邻点的留一残差加权估计，向全局值收缩（对 q 归一化防 q⁴ 上下溢）。"""
    indptr, indices = neighbors
    index, residual, q, lam2 = loo
    if len(index) == 0:
        return np.full(n, max(kappa2, 0.0), dtype=float)
    q_scale = float(np.max(q))
    if not math.isfinite(q_scale) or q_scale <= 0.0:
        return np.full(n, max(kappa2, 0.0), dtype=float)
    qn = q / q_scale
    qn2 = qn * qn
    num = np.zeros(n, dtype=float)
    den = np.zeros(n, dtype=float)
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        r_scaled = residual / q_scale
        sm_scaled = sigma_m / q_scale
        excess = r_scaled * r_scaled - (sm_scaled * sm_scaled) * (1.0 + lam2)
        num_idx = excess * qn2
        den_idx = qn2 * qn2
    valid = np.isfinite(num_idx) & np.isfinite(den_idx)
    num[index] = np.where(valid, num_idx, 0.0)
    den[index] = np.where(valid, den_idx, 0.0)
    owner = np.repeat(np.arange(n), np.diff(indptr))
    sum_num = num + np.bincount(owner, weights=num[indices], minlength=n)
    sum_den = den + np.bincount(owner, weights=den[indices], minlength=n)
    prior = SHRINK * float(den[index].mean()) if len(index) else 0.0
    denom = sum_den + prior
    safe_denom = np.where(denom > 0.0, denom, 1.0)
    fallback = max(kappa2, 0.0) if math.isfinite(kappa2) else 0.0
    raw = np.where(denom > 0.0, (sum_num + prior * fallback) / safe_denom, fallback)
    return np.where(np.isfinite(raw), np.clip(raw, 0.0, None), fallback)


def _triangle_g(vertices: np.ndarray) -> Tuple[float, float]:
    """(面积, Σℓ²)。"""
    a, b, c = vertices
    area = abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2
    edges = float(((a - b) ** 2).sum() + ((b - c) ** 2).sum() + ((c - a) ** 2).sum())
    return area, edges


def _triangle_g_arrays(vertices: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """批量计算 (面积, Σℓ²)，vertices 形状 [N, 3, 2]。"""
    if len(vertices) == 0:
        empty = np.empty(0, dtype=float)
        return empty, empty
    a, b, c = vertices[:, 0], vertices[:, 1], vertices[:, 2]
    area = np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])) / 2.0
    edges = ((a - b) ** 2).sum(axis=1) + ((b - c) ** 2).sum(axis=1) + ((c - a) ** 2).sum(axis=1)
    return area, edges


def _g_arrays(vertices: np.ndarray) -> np.ndarray:
    """批量计算 A·Σℓ²/12，vertices 形状 [N, 3, 2]。"""
    area, edges = _triangle_g_arrays(vertices)
    return area * edges / 12.0


def _centroid_split_g(vertices: np.ndarray) -> np.ndarray:
    """批量计算在形心补点后三个小三角形的 A·Σℓ²/12 之和（几何恒等式：恒为原值的 5/9）。"""
    return _g_arrays(vertices) * (5.0 / 9.0)


def _split_g(vertices: np.ndarray, point: np.ndarray) -> float:
    """在 point 处补点后，三个小三角形的 A·Σℓ²/12 之和。"""
    total = 0.0
    for k in range(3):
        child = vertices.copy()
        child[k] = point
        area, edges = _triangle_g(child)
        total += area * edges / 12
    return total


def _region_rings(calculator: TINEarthworkCalculator) -> Tuple[Optional[np.ndarray], List[np.ndarray]]:
    """提取计算外边界与挖空区数组，供重复内点判定复用。"""
    raw = calculator.boundary_polygon
    if not raw:
        try:
            raw = calculator.coverage_polygon()
        except ValueError:
            raw = []
    ring_arr = np.asarray(raw, dtype=float) if len(raw) >= 3 else None
    hole_arrs = [np.asarray(hole, dtype=float) for hole in (calculator.holes or ()) if len(hole) >= 3]
    return ring_arr, hole_arrs


def _inside_rings(xy: np.ndarray, ring_arr: Optional[np.ndarray], hole_arrs: Sequence[np.ndarray]) -> np.ndarray:
    pts = np.asarray(xy, dtype=float)
    if pts.size == 0:
        return np.zeros(0, dtype=bool)
    pts = pts.reshape(-1, 2)
    mask = points_in_ring(pts, ring_arr) if ring_arr is not None else np.ones(len(pts), dtype=bool)
    for hole in hole_arrs:
        mask &= ~points_in_ring(pts, hole)
    return mask


def _inside(calculator: TINEarthworkCalculator, xy: np.ndarray) -> np.ndarray:
    """全局坐标的点是否在计算范围内（边界内且不在挖空区内）。未设边界时为测点凸包。"""
    ring_arr, hole_arrs = _region_rings(calculator)
    return _inside_rings(xy, ring_arr, hole_arrs)


@dataclass
class ErrorMap:
    """一期测量的内插误差分布：三角形 k 内平均内插误差尺度 sigma[k] = κ·Σℓ²/12 (m)。"""
    center: np.ndarray
    tri: Any                        # scipy Delaunay（局部坐标 = 全局 − center）
    sigma: np.ndarray
    kappa: np.ndarray               # 各测点的局部 κ
    loo: Optional[LooStats]

    def at(self, xy: np.ndarray) -> np.ndarray:
        """全局坐标处的内插误差尺度；网外或非有限坐标为 NaN。"""
        pts = np.asarray(xy, dtype=float)
        if pts.size == 0:
            return np.empty(0, dtype=float)
        pts = pts.reshape(-1, 2)
        if len(self.sigma) == 0:
            return np.full(len(pts), np.nan, dtype=float)
        finite = np.all(np.isfinite(pts), axis=1)
        if finite.all():
            simplex = self.tri.find_simplex(pts - self.center)
            return np.where(simplex >= 0, self.sigma[np.maximum(simplex, 0)], np.nan)
        out = np.full(len(pts), np.nan, dtype=float)
        if np.any(finite):
            simplex = self.tri.find_simplex(pts[finite] - self.center)
            out[finite] = np.where(simplex >= 0, self.sigma[np.maximum(simplex, 0)], np.nan)
        return out


def error_map(points: Sequence[SurveyPoint], sigma_m: float, rng: np.random.Generator,
              warnings: Optional[List[str]] = None) -> Optional[ErrorMap]:
    """留一交叉验证估计局部弯曲程度 κ，得到每个三角形的平均内插误差尺度。测点太少时返回 None。"""
    from scipy.spatial import Delaunay, QhullError

    warnings = warnings if warnings is not None else []
    if isinstance(sigma_m, bool) or not math.isfinite(float(sigma_m)) or float(sigma_m) < 0.0:
        raise ValueError("测量中误差不能为负数")
    sigma_m = float(sigma_m)
    if len(points) < 3:
        return None
    xy_global = np.array([(p.x, p.y) for p in points], dtype=float)
    z = np.array([p.z for p in points], dtype=float)
    if not (np.all(np.isfinite(xy_global)) and np.all(np.isfinite(z))):
        warnings.append("测点坐标或高程包含非有限数值，无法估计误差分布")
        return None
    # 首点锚定：对 8 位 CGCS2000 大坐标保持 Sterbenz 无舍入差分
    center = xy_global[0].copy()
    xy = xy_global - center
    try:
        tri = Delaunay(xy)
    except QhullError:
        return None
    if len(tri.simplices) == 0:
        return None
    loo = _loo(xy, z, rng, tri=tri)
    if loo is None or len(loo[0]) < 10:
        warnings.append("内部测点太少，无法用留一交叉验证估计误差分布，不推荐补测点")
        return None
    kappa2 = _kappa2(loo[1], loo[2], loo[3], sigma_m)
    rmse = float(np.linalg.norm(loo[1]) / math.sqrt(len(loo[1])))
    stats = LooStats(len(loo[0]), rmse, math.sqrt(kappa2))
    if kappa2 == 0.0:
        warnings.append("留一残差不大于测量中误差，看不出内插误差，不推荐补测点")
        kappa = np.zeros(len(xy), dtype=float)
    else:
        kappa = np.sqrt(_local_kappa2(len(xy), tri.vertex_neighbor_vertices, loo, sigma_m, kappa2))
    vertices = xy[tri.simplices]
    area, edges = _triangle_g_arrays(vertices)
    mean_edges = np.where(area > 0.0, edges / 12.0, 0.0)
    return ErrorMap(center, tri, kappa[tri.simplices].mean(axis=1) * mean_edges, kappa, stats)


def _edge_aabbs(ring_local: Optional[np.ndarray], hole_locals: Sequence[np.ndarray]) -> Optional[Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    """预计算外边界与全部挖空区边段的轴对齐包围盒，用于加速子三角形内点判定。"""
    rings: List[np.ndarray] = []
    if ring_local is not None and len(ring_local) >= 3:
        rings.append(ring_local)
    for hole in hole_locals:
        if len(hole) >= 3:
            rings.append(hole)
    if not rings:
        return None
    starts = np.vstack(rings)
    ends = np.vstack([np.roll(r, -1, axis=0) for r in rings])
    return (
        np.minimum(starts[:, 0], ends[:, 0]),
        np.maximum(starts[:, 0], ends[:, 0]),
        np.minimum(starts[:, 1], ends[:, 1]),
        np.maximum(starts[:, 1], ends[:, 1]),
    )


def _triangle_clear_of_edges(corners: np.ndarray, edge_boxes: Optional[Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]) -> bool:
    """判断单个三角形包围盒是否与全部边界/挖空区边段严格不交（不交则全体后代均严格位于有效区内）。"""
    if edge_boxes is None:
        return True
    ex_min, ex_max, ey_min, ey_max = edge_boxes
    tx_min = float(corners[:, 0].min())
    tx_max = float(corners[:, 0].max())
    ty_min = float(corners[:, 1].min())
    ty_max = float(corners[:, 1].max())
    hit = (ex_max >= tx_min) & (ex_min <= tx_max) & (ey_max >= ty_min) & (ey_min <= ty_max)
    return not bool(hit.any())


def _roughness(calculator: TINEarthworkCalculator, points: Sequence[SurveyPoint], sigma_m: float,
               out: UncertaintyResult, recommend: int, rng: np.random.Generator, role: str = "natural_map",
               emap: Optional[ErrorMap] = None) -> None:
    """留一交叉验证估计局部曲率，生成误差分布图，并贪心推荐补测点。role 为结果中存放误差分布的字段。"""
    if emap is None:
        emap = error_map(points, sigma_m, rng, out.warnings)
    if emap is None:
        return
    out.loo = emap.loo
    setattr(out, role, emap)
    if emap.loo is None or emap.loo.kappa == 0:
        return
    center, tri, kappa = emap.center, emap.tri, emap.kappa
    xy = tri.points

    simplices = tri.simplices
    if len(simplices) == 0:
        return
    vertices = xy[simplices]
    ring_arr, hole_arrs = _region_rings(calculator)
    ring_local = (ring_arr - center) if ring_arr is not None else None
    hole_locals = [h - center for h in hole_arrs]
    keep = _inside_rings(vertices.mean(axis=1), ring_local, hole_locals)
    if calculator.max_edge_length:
        lengths = np.linalg.norm(vertices - np.roll(vertices, -1, axis=1), axis=2)
        keep &= lengths.max(axis=1) <= calculator.max_edge_length
    area, edges = _triangle_g_arrays(vertices)
    g = area * edges / 12.0
    keep &= (area > 0) & (g > 0)
    index = np.nonzero(keep)[0]
    if len(index) == 0:
        out.indicator = 0.0
        out.triangle_sigma = []
        return
    k_tri = kappa[simplices[index]].mean(axis=1)
    g_kept = g[index]
    out.indicator = float((k_tri * g_kept).sum())
    mean_edges = edges[index] / 12.0     # Σℓ²/12：三角形内平均的 q
    polygons = (vertices[index] + center).tolist()
    out.triangle_sigma = [(polygon, value) for polygon, value in zip(polygons, (k_tri * mean_edges).tolist())]
    if not recommend or not math.isfinite(out.indicator) or out.indicator <= 0:
        return
    # 形心分裂使 g 恒缩小为 5/9，故初始收益恒为 k_tri * g * 4/9；
    # 只有初始收益排在前 recommend 名的三角形可能被选中（每选一个点至多让出一个名额），其余不必入堆
    gains = k_tri * g_kept * (4.0 / 9.0)
    if len(gains) > recommend and len(gains) > 4096:
        kth = float(np.partition(gains, len(gains) - recommend)[len(gains) - recommend])
        cand = np.flatnonzero(gains >= kth)
        order = np.argsort(-gains[cand], kind="stable")[:recommend]
        top = cand[order]
    else:
        top = np.argsort(-gains, kind="stable")[:recommend]
    edge_boxes = _edge_aabbs(ring_local, hole_locals)
    heap = [
        (
            -float(gains[j]),
            int(j),
            vertices[index[j]],
            vertices[index[j]].mean(axis=0),
            float(k_tri[j]),
            _triangle_clear_of_edges(vertices[index[j]], edge_boxes),
        )
        for j in top.tolist()
    ]
    heapq.heapify(heap)
    remaining = out.indicator
    serial = len(index)
    while heap and len(out.recommendations) < recommend:
        negative, _, corners, point, k_value, is_clear = heapq.heappop(heap)
        gain = -negative
        if gain <= 0:
            break
        remaining -= gain
        out.recommendations.append(Recommendation(float(point[0] + center[0]), float(point[1] + center[1]), gain,
                                                  max(remaining, 0.0) / out.indicator))
        # 补点后分出的三个小三角形各自继续竞选（若父三角形严格不触碰边界/挖空区则免重复内点射线法）
        children = np.broadcast_to(corners, (3, 3, 2)).copy()
        children[0, 0] = point
        children[1, 1] = point
        children[2, 2] = point
        centroids = children.mean(axis=1)
        if is_clear:
            child_inside = (True, True, True)
        else:
            child_inside_arr = _inside_rings(centroids, ring_local, hole_locals)
            if not child_inside_arr.any():
                continue
            child_inside = (bool(child_inside_arr[0]), bool(child_inside_arr[1]), bool(child_inside_arr[2]))
        child_area, child_edges = _triangle_g_arrays(children)
        child_gains = k_value * (child_area * child_edges / 12.0) * (4.0 / 9.0)
        for j in range(3):
            if not child_inside[j] or child_area[j] <= 0 or child_gains[j] <= 0:
                continue
            serial += 1
            child_clear = True if is_clear else _triangle_clear_of_edges(children[j], edge_boxes)
            heapq.heappush(heap, (-float(child_gains[j]), serial, children[j], centroids[j], k_value, child_clear))


# ---------------------------------------------------------------------------
# 主函数
# ---------------------------------------------------------------------------

def evaluate_uncertainty(calculator: TINEarthworkCalculator, result: CalculationResult, sigma_measure: float = 0.02,
                         sigma_bias: float = 0.0, recommend: int = 0, seed: int = 0,
                         repeats: int = REPEATS,
                         progress: Optional[Callable[[float, str], None]] = None) -> UncertaintyResult:
    """评定 result 的挖方、填方、挖填差值不确定度，并推荐 recommend 个补测点（calculator 须已完成计算）。

    比较面为统一高程、斜面、分区或设计三角网时，只有实测地面有误差；两期对比时前期、后期两次测量都计入，
    补测点推荐针对后期（现状）地面。
    """
    from scipy.spatial import QhullError

    for label, value in (("测量中误差", sigma_measure), ("系统误差", sigma_bias)):
        if isinstance(value, bool):
            raise ValueError(f"{label}不能为负数")
        fval = float(value)
        if not math.isfinite(fval) or fval < 0.0:
            raise ValueError(f"{label}不能为负数")
    sigma_measure = float(sigma_measure)
    sigma_bias = float(sigma_bias)
    if isinstance(recommend, bool) or not isinstance(recommend, (int, np.integer)):
        raise ValueError("推荐补测点数应在 0~1000 之间")
    recommend = int(recommend)
    if recommend < 0 or recommend > 1000:
        raise ValueError("推荐补测点数应在 0~1000 之间")
    if isinstance(repeats, bool) or not isinstance(repeats, (int, np.integer)):
        raise ValueError("抽稀次数必须为整数")
    # 抽稀外推保持与 default_rng(seed) 逐位一致；LOO 误差图使用独立派生随机流，避免 repeats 改变影响大场地抽样
    rng = np.random.default_rng(seed)
    if isinstance(seed, (int, np.integer)) and not isinstance(seed, bool) and int(seed) >= 0:
        map_children = np.random.SeedSequence(int(seed)).spawn(2)
        rng_map0 = np.random.default_rng(map_children[0])
        rng_map1 = np.random.default_rng(map_children[1])
    else:
        rng_map0 = np.random.default_rng(int(rng.integers(0, 2**63 - 1)))
        rng_map1 = np.random.default_rng(int(rng.integers(0, 2**63 - 1)))
    out = UncertaintyResult(sigma_measure, sigma_bias)
    tin = _volumes(result)
    out.tin = tuple(float(v) for v in tin)

    period = result.is_compare and not result.is_design_tin
    surveys = [list(calculator.points)] + ([list(calculator.compare_points)] if period else [])
    lines = [calculator.breaklines] + ([calculator.compare_breaklines] if period else [])
    hulls = [_sampling_mask(points, constraints) for points, constraints in zip(surveys, lines)]
    interior = min(int((~hull).sum()) for hull in hulls)

    bias = np.zeros(3, dtype=float)
    interp_sd = np.zeros(3, dtype=float)
    count = max(int(repeats), 2)
    if interior < MIN_INTERIOR:
        out.warnings.append(f"内部测点少于 {MIN_INTERIOR} 个，无法用抽稀外推估计内插误差，只计测量误差")
    else:
        out.regular = min(_nearest_cv(points) for points in surveys) < REGULAR_CV
        inflation = BIAS_INFLATION_REGULAR if out.regular else BIAS_INFLATION
        if out.regular:
            out.warnings.append("测点接近规则格网：随机抽稀会打破规则性，偏差估计不如不规则布点可靠，区间已相应放宽")
        design = list(calculator.compare_points) if result.is_design_tin else None
        scale = 1.0 / FRACTION - 1.0
        samples = []
        for k in range(count):
            if progress is not None:
                progress(k / (count + 1), f"抽稀重算 {k + 1}/{count}...")
            subsets = [_subsample(points, hull, FRACTION, rng) for points, hull in zip(surveys, hulls)]
            compare = subsets[1] if period else design
            try:
                half = _clone(calculator, subsets[0], compare, FRACTION).run_full_calculation()
            except (ValueError, QhullError):
                continue
            half_vols = _volumes(half)
            if not np.all(np.isfinite(half_vols)):
                continue
            samples.append((half_vols - tin) / scale)
        if len(samples) >= 2:
            samples_arr = np.array(samples, dtype=float)
            out.repeats = len(samples_arr)
            bias = samples_arr.mean(axis=0)
            spread = samples_arr.std(axis=0, ddof=1)
            # 偏差估计本身的误差按 c·B 计；挖填差值 = 挖方 − 填方，两者的偏差估计误差分别计入，
            # 不能用相减后（大部分抵消了）的 B 来计；用 hypot 合成杜绝极端方量平方上下溢
            doubt_sd = np.array(
                [
                    inflation * abs(float(bias[0])),
                    inflation * abs(float(bias[1])),
                    inflation * math.hypot(float(bias[0]), float(bias[1])),
                ],
                dtype=float,
            )
            interp_sd = np.hypot(spread * math.sqrt(1.0 + 1.0 / len(samples_arr)), doubt_sd)
        else:
            out.warnings.append("抽稀后无法重新构网，只计测量误差")

    cut_area = 0.0
    fill_area = 0.0
    for t in result.triangles:
        if not t.is_boundary:
            if math.isfinite(t.cut_area) and t.cut_area > 0.0:
                cut_area += t.cut_area
            if math.isfinite(t.fill_area) and t.fill_area > 0.0:
                fill_area += t.fill_area
    computed_area = float(result.computed_area) if math.isfinite(result.computed_area) and result.computed_area > 0.0 else 0.0
    areas = np.array([cut_area, fill_area, computed_area], dtype=float)
    shares = np.clip(areas / computed_area, 0.0, 1.0) if computed_area > 0.0 else np.array([0.0, 0.0, 1.0])
    sqrt_shares = np.sqrt(shares)
    measure_sd = np.zeros(3, dtype=float)
    for points in surveys:
        # 挖方区、填方区按面积比例分摊随机测量误差；系统误差对整个区域同向（hypot 防极端参数平方溢出/0*inf）
        if sigma_measure > 0.0 and computed_area > 0.0:
            w_norm = _area_weights_norm(points, computed_area)
            measure_sd = np.hypot(measure_sd, (sigma_measure * w_norm) * sqrt_shares)
        if sigma_bias > 0.0 and computed_area > 0.0:
            measure_sd = np.hypot(measure_sd, sigma_bias * areas)
    total_sd = np.hypot(interp_sd, measure_sd)
    out.bias = tuple(float(v) for v in bias)
    out.interp_sigma = tuple(float(v) for v in interp_sd)
    out.measure_sigma = tuple(float(v) for v in measure_sd)
    out.sigma = tuple(float(v) for v in total_sd)

    if progress is not None:
        progress(count / (count + 1), "估计误差分布、推荐补测点...")
    if period:
        out.natural_map = error_map(surveys[0], sigma_measure, rng_map0)
    _roughness(calculator, surveys[-1], sigma_measure, out, recommend, rng_map1,
               "compare_map" if period else "natural_map")
    try:
        from core.significance import detect_changes
        out.significance = detect_changes(calculator, result, out, seed=seed)
    except ValueError as error:
        out.warnings.append(f"变化显著性未计算：{error}")
    return out


def recommendation_points(result: UncertaintyResult) -> List[XY]:
    return [(r.x, r.y) for r in result.recommendations]


def extend_recommendations(calculator: TINEarthworkCalculator, result: CalculationResult, uncertainty: UncertaintyResult,
                           count: int, seed: int = 0) -> None:
    """把 uncertainty 的推荐补测点补到 count 个（优先复用已有误差分布，不重做抽稀外推）。"""
    if isinstance(count, bool) or not isinstance(count, (int, np.integer)):
        raise ValueError("推荐补测点数应在 0~1000 之间")
    count = int(count)
    if count < 0 or count > 1000:
        raise ValueError("推荐补测点数应在 0~1000 之间")
    if count <= len(uncertainty.recommendations):
        return
    period = result.is_compare and not result.is_design_tin
    points = list(calculator.compare_points if period else calculator.points)
    if len(points) < 3:
        return
    role = "compare_map" if period else "natural_map"
    existing_map = getattr(uncertainty, role, None)
    if existing_map is not None and len(existing_map.kappa) != len(points):
        existing_map = None
    scratch = UncertaintyResult(uncertainty.sigma_measure, uncertainty.sigma_bias)
    if isinstance(seed, (int, np.integer)) and not isinstance(seed, bool) and int(seed) >= 0:
        rng_map = np.random.default_rng(np.random.SeedSequence(int(seed)).spawn(2)[1])
    else:
        rng_map = np.random.default_rng(seed)
    _roughness(calculator, points, uncertainty.sigma_measure, scratch, count, rng_map,
               role, emap=existing_map)
    uncertainty.recommendations = scratch.recommendations
    uncertainty.indicator = scratch.indicator or uncertainty.indicator
    if existing_map is None and getattr(scratch, role, None) is not None:
        setattr(uncertainty, role, getattr(scratch, role))


# ---------------------------------------------------------------------------
# 解析 IDW 耦合雅可比与 7 点 Dunavant Fubini 薄层零线整流（式 5、式 7）
# ---------------------------------------------------------------------------

_SQRT15 = math.sqrt(15.0)
_DUNAVANT7_A1 = (6.0 - _SQRT15) / 21.0
_DUNAVANT7_B1 = 1.0 - 2.0 * _DUNAVANT7_A1
_DUNAVANT7_A2 = (6.0 + _SQRT15) / 21.0
_DUNAVANT7_B2 = 1.0 - 2.0 * _DUNAVANT7_A2
_DUNAVANT7_L = np.array(
    [
        [1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0],
        [_DUNAVANT7_B1, _DUNAVANT7_A1, _DUNAVANT7_A1],
        [_DUNAVANT7_A1, _DUNAVANT7_B1, _DUNAVANT7_A1],
        [_DUNAVANT7_A1, _DUNAVANT7_A1, _DUNAVANT7_B1],
        [_DUNAVANT7_B2, _DUNAVANT7_A2, _DUNAVANT7_A2],
        [_DUNAVANT7_A2, _DUNAVANT7_B2, _DUNAVANT7_A2],
        [_DUNAVANT7_A2, _DUNAVANT7_A2, _DUNAVANT7_B2],
    ],
    dtype=np.float64,
)
_DUNAVANT7_W = np.array(
    [
        9.0 / 40.0,
        (155.0 - _SQRT15) / 1200.0,
        (155.0 - _SQRT15) / 1200.0,
        (155.0 - _SQRT15) / 1200.0,
        (155.0 + _SQRT15) / 1200.0,
        (155.0 + _SQRT15) / 1200.0,
        (155.0 + _SQRT15) / 1200.0,
    ],
    dtype=np.float64,
)
_DUNAVANT7_L2 = (_DUNAVANT7_L ** 2).sum(axis=1)
_INV_SQRT_2PI = 1.0 / math.sqrt(2.0 * math.pi)
_IDW_REG_DELTA = 1e-12


@dataclass
class AnalyticalJacobianResult:
    """解析 IDW 耦合雅可比方差与 7 点 Dunavant Fubini 薄层零线整流结果。

    与 C++20 内核 analyze_jacobian_uncertainty 及解析公式（式 5、式 7）严格一致：
    - alpha: 与 points 对齐的每点净方体敏度 ∂V_net/∂z_i (m²)，IDW 边口点为 0，
      恒满足 Σ alpha_i == effective_area_m2 及 ‖alpha‖₂ == alpha_norm_m2；
    - sigma_v_lin_m3 = sigma_z * alpha_norm_m2，ci95_m3 = Z95 * sigma_v_lin_m3；
    - idw_amp_vs_interior = ‖α‖₂ / ‖w_meas‖₂，idw_amp_vs_independent = ‖α‖₂ / ‖w_all‖₂；
    - fubini_false_fill_m3: 期望总补强方量 E[V_-] = V_{-,det} + rectification_excess_m3 (m³)；
    - rectification_excess_m3: 纯噪声零线半波整流增量 ΔV_rect = ∫∫ g(|μ|, σ_loc) dA >= 0 (m³)，
      与 C++20 analytical_false_fill_m3 严格同定义；
    - mean_abs_depth_m: 面积加权绝对高差均值 (1/A_eff) ∫∫ |h| dA (m)，与 C++20 thin_layer_mean_depth_m 一致；
    - sigma_v_corr_m3 / ci95_corr_m3: 计入指数核空间相关 exp(-d/L) 与基准漂移 σ_datum 的净方标准差与 95% 半宽；
    - hbar_m: 面积加权净高差 V_net / A_eff (m)；
    - eta: 薄层信噪比 |h̄| / σ_eff（σ_eff = √(σ_z² + σ_datum²)；σ_eff = 0 且 h̄ ≠ 0 时为 +inf）；
    - thin_layer_safe: 是否满足薄层安全判据 σ_eff ≤ 0.25 |h̄|（即 η ≥ 4.0，或 σ_eff = 0）。
    """

    alpha: np.ndarray
    alpha_norm_m2: float
    sigma_v_lin_m3: float
    ci95_m3: float
    idw_amp_vs_interior: float
    idw_amp_vs_independent: float
    fubini_false_fill_m3: float
    hbar_m: float
    eta: float
    thin_layer_safe: bool
    effective_area_m2: float = 0.0
    measured_count: int = 0
    boundary_count: int = 0
    mean_local_sigma_ratio: float = 0.0
    rectification_excess_m3: float = 0.0
    mean_abs_depth_m: float = 0.0
    sigma_v_corr_m3: float = 0.0
    ci95_corr_m3: float = 0.0


def _extract_points_xy_dh(points: Sequence[Any]) -> Tuple[np.ndarray, np.ndarray]:
    """将 SurveyPoint 序列或 (N, 2)/(N, 3) 坐标数组统一转为 (xy, dh) 双精度数组。"""
    if isinstance(points, np.ndarray):
        if points.size == 0:
            return np.empty((0, 2), dtype=np.float64), np.empty(0, dtype=np.float64)
        arr = np.asarray(points, dtype=np.float64)
        if arr.ndim != 2 or arr.shape[1] < 2:
            raise ValueError(f"points 数组形状应为 (N, 2) 或 (N, 3)，实际为 {arr.shape}")
        xy = np.ascontiguousarray(arr[:, :2], dtype=np.float64)
        dh = np.ascontiguousarray(arr[:, 2], dtype=np.float64) if arr.shape[1] >= 3 else np.zeros(len(arr), dtype=np.float64)
    else:
        pts_list = list(points)
        if not pts_list:
            return np.empty((0, 2), dtype=np.float64), np.empty(0, dtype=np.float64)
        first = pts_list[0]
        if hasattr(first, "x") and hasattr(first, "y"):
            xy = np.array([(float(p.x), float(p.y)) for p in pts_list], dtype=np.float64)
            has_nonzero_delta = any(float(getattr(p, "delta_z", 0.0)) != 0.0 for p in pts_list)
            if has_nonzero_delta:
                dh = np.array([float(getattr(p, "delta_z", 0.0)) for p in pts_list], dtype=np.float64)
            else:
                dh = np.array(
                    [float(getattr(p, "z", 0.0)) - float(getattr(p, "design_z", 0.0)) for p in pts_list],
                    dtype=np.float64,
                )
        else:
            arr = np.asarray(pts_list, dtype=np.float64)
            if arr.ndim != 2 or arr.shape[1] < 2:
                raise ValueError(f"points 序列形状应为 (N, 2) 或 (N, 3)，实际为 {arr.shape}")
            xy = np.ascontiguousarray(arr[:, :2], dtype=np.float64)
            dh = np.ascontiguousarray(arr[:, 2], dtype=np.float64) if arr.shape[1] >= 3 else np.zeros(len(arr), dtype=np.float64)
    if not (np.all(np.isfinite(xy)) and np.all(np.isfinite(dh))):
        raise ValueError("测点坐标或高差包含非有限数值（NaN/Inf）")
    return xy, dh


def _parse_boundary_mask(boundary_nodes: Optional[Any], n: int) -> np.ndarray:
    """将 boundary_nodes（None / 长度 N 布尔掩码 / 整数索引集合）规范化为长度 N 的布尔掩码。"""
    if boundary_nodes is None:
        return np.zeros(n, dtype=bool)
    if isinstance(boundary_nodes, np.ndarray):
        if boundary_nodes.dtype == np.bool_:
            if boundary_nodes.ndim != 1 or len(boundary_nodes) != n:
                raise ValueError(f"boundary_nodes 布尔掩码长度应为 {n}，实际为 {boundary_nodes.shape}")
            return boundary_nodes.copy()
        if boundary_nodes.size == 0:
            return np.zeros(n, dtype=bool)
        if np.issubdtype(boundary_nodes.dtype, np.integer):
            idx = boundary_nodes.ravel().astype(np.int64)
            if int(idx.min()) < 0 or int(idx.max()) >= n:
                raise ValueError("boundary_nodes 索引超出测点范围")
            mask = np.zeros(n, dtype=bool)
            mask[idx] = True
            return mask
        raise ValueError("boundary_nodes 须为长度 N 的布尔掩码或整数索引集合")

    items = list(boundary_nodes)
    if not items:
        return np.zeros(n, dtype=bool)
    if not isinstance(boundary_nodes, (set, frozenset)) and all(isinstance(x, (bool, np.bool_)) for x in items):
        if len(items) != n:
            raise ValueError(f"boundary_nodes 布尔掩码长度应为 {n}，实际为 {len(items)}")
        return np.asarray(items, dtype=bool)
    indices: List[int] = []
    for item in items:
        if isinstance(item, (bool, np.bool_)) or not isinstance(item, (int, np.integer)):
            raise ValueError("boundary_nodes 索引必须为整数")
        idx_val = int(item)
        if idx_val < 0 or idx_val >= n:
            raise ValueError(f"boundary_nodes 索引越界: {idx_val}")
        indices.append(idx_val)
    mask = np.zeros(n, dtype=bool)
    mask[np.asarray(indices, dtype=np.int64)] = True
    return mask


def _extract_triangles(
    triangles: Sequence[Any], n: int
) -> Tuple[np.ndarray, List[Tuple[Tuple[int, int, int], List[List[XY]], float]]]:
    """提取未裁剪三角形索引数组 (M, 3) 与被边界/挖空裁剪的 Triangle 列表。"""
    if isinstance(triangles, np.ndarray):
        if triangles.size == 0:
            return np.empty((0, 3), dtype=np.int64), []
        if triangles.ndim != 2 or triangles.shape[1] != 3:
            raise ValueError(f"triangles 数组形状应为 (M, 3)，实际为 {triangles.shape}")
        if not np.issubdtype(triangles.dtype, np.integer):
            raise ValueError("triangles 顶点索引必须为整数")
        arr = triangles.astype(np.int64, copy=False)
        if len(arr) and (int(arr.min()) < 0 or int(arr.max()) >= n):
            raise ValueError("triangles 顶点索引超出测点范围")
        return arr, []

    tri_list = list(triangles)
    if not tri_list:
        return np.empty((0, 3), dtype=np.int64), []
    if hasattr(tri_list[0], "vertex_ids"):
        full_ids: List[Tuple[int, int, int]] = []
        clipped_entries: List[Tuple[Tuple[int, int, int], List[List[XY]], float]] = []
        for tri in tri_list:
            if getattr(tri, "is_boundary", False):
                continue
            v0, v1, v2 = (int(v) for v in tri.vertex_ids)
            if not (0 <= v0 < n and 0 <= v1 < n and 0 <= v2 < n):
                raise ValueError(f"三角形顶点索引超出测点范围: {(v0, v1, v2)}")
            t_area = float(getattr(tri, "area", 0.0))
            if getattr(tri, "is_clipped", False):
                if not math.isfinite(t_area) or t_area <= 0.0:
                    continue
                polys: List[List[XY]] = []
                cp = getattr(tri, "cut_polygon", None)
                fp = getattr(tri, "fill_polygon", None)
                if cp and len(cp) >= 3:
                    polys.append(cp)
                if fp and len(fp) >= 3:
                    polys.append(fp)
                clipped_entries.append(((v0, v1, v2), polys, t_area))
            else:
                full_ids.append((v0, v1, v2))
        return np.array(full_ids, dtype=np.int64).reshape(-1, 3), clipped_entries

    arr_raw = np.asarray(tri_list)
    if arr_raw.ndim != 2 or arr_raw.shape[1] != 3 or arr_raw.dtype == np.bool_ or not np.issubdtype(arr_raw.dtype, np.integer):
        raise ValueError("triangles 须为 Triangle 对象序列或 (M, 3) 整数顶点索引数组")
    arr = arr_raw.astype(np.int64, copy=False)
    if len(arr) and (int(arr.min()) < 0 or int(arr.max()) >= n):
        raise ValueError("triangles 顶点索引超出测点范围")
    return arr, []


def _half_wave_rect_excess(abs_mu: np.ndarray, sig_loc: np.ndarray, ndtr_fn: Any) -> np.ndarray:
    """截断正态零线半波整流纯噪声增量 g(|μ|, σ) = σ φ(t) - |μ| Φ(-t) >= 0（t = |μ| / σ）。

    - σ <= 1e-15 或 t > 38 严格归零；
    - 0 <= t <= 6 直接用 ndtr(-t) 求值并下界钳 0；
    - 6 < t <= 38 采用 12 阶 Laplace Mills 比连分式 1 - t R(t) = u / (t + u)，
      消除高信噪比区浮点相消误差，与 C++20 half_wave_rect_excess 严格同源。
    """
    a = np.maximum(np.asarray(abs_mu, dtype=np.float64), 0.0)
    s = np.asarray(sig_loc, dtype=np.float64)
    shape = np.broadcast_shapes(a.shape, s.shape)
    out = np.zeros(shape, dtype=np.float64)
    if out.size == 0:
        return out
    a_b, s_b = np.broadcast_arrays(a, s)
    pos = np.isfinite(a_b) & np.isfinite(s_b) & (s_b > 1e-15)
    if not np.any(pos):
        return out
    safe_s = np.where(pos, s_b, 1.0)
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        t = np.where(pos, a_b / safe_s, np.inf)

    low = pos & (t <= 6.0)
    if np.any(low):
        tl = t[low]
        sl = s_b[low]
        al = a_b[low]
        phi_l = _INV_SQRT_2PI * np.exp(-0.5 * tl * tl)
        out[low] = np.maximum(sl * phi_l - al * ndtr_fn(-tl), 0.0)

    high = pos & (t > 6.0) & (t <= 38.0)
    if np.any(high):
        th = t[high]
        sh = s_b[high]
        phi_h = _INV_SQRT_2PI * np.exp(-0.5 * th * th)
        cf = np.zeros_like(th)
        for k in range(12, 1, -1):
            cf = float(k) / (th + cf)
        u = 1.0 / (th + cf)
        out[high] = sh * phi_h * (u / (th + u))
    return out


def _exp_neg_ratio(dist: np.ndarray, corr_length_m: float) -> np.ndarray:
    """数值安全的指数相关核 exp(-dist / corr_length_m)，消除极小相关长度下 1/L 溢出与 0*inf=NaN。"""
    d = np.asarray(dist, dtype=np.float64)
    if d.size == 0:
        return np.empty(d.shape, dtype=np.float64)
    with np.errstate(over="ignore", under="ignore", divide="ignore"):
        ratio = d / corr_length_m
        clamped = np.minimum(np.maximum(ratio, 0.0), 745.2)
        return np.where(d <= 0.0, 1.0, np.where(ratio > 745.2, 0.0, np.exp(-clamped)))


def _correlated_quad_norm(xy_meas: np.ndarray, w_meas: np.ndarray, corr_length_m: float) -> float:
    """计算空间相关二次型平方根 √(αᵀ K α)，K_ij = exp(-‖x_i - x_j‖₂ / L)。

    - 先按 w_scale = max(|α|) 归一化，杜绝极端面积/权重下平方上溢或下溢；
    - diam == 0 或同号权重且 diam / L <= 1e-16（IEEE-754 精确全相干极限）直接 O(m) 闭式求值；
    - m <= 4000 或 12L >= 0.5*稳健场区直径（5%~95% 分位防单离群点诱发 query_pairs 内存爆炸）采用
      上三角对称分块精确求积（2× 加速且峰值内存 < 16 MB）；
    - 大规模局部相关采用 cKDTree.query_pairs(12L) 分块稀疏累加（截断误差 < exp(-12) ≈ 6.1e-6）。
    """
    nz = w_meas != 0.0
    m = int(nz.sum())
    if m == 0:
        return 0.0
    w = np.asarray(w_meas[nz], dtype=np.float64)
    w_scale = float(np.max(np.abs(w)))
    if not math.isfinite(w_scale):
        return math.inf
    if w_scale == 0.0:
        return 0.0
    wn = w / w_scale
    diag = float(np.dot(wn, wn))
    if corr_length_m <= 0.0 or m <= 1:
        return w_scale * math.sqrt(max(diag, 0.0))

    pts = xy_meas[nz]
    diam = math.hypot(
        float(pts[:, 0].max() - pts[:, 0].min()),
        float(pts[:, 1].max() - pts[:, 1].min()),
    )
    if diam == 0.0:
        return w_scale * abs(float(wn.sum()))
    if math.isfinite(diam) and (diam / corr_length_m) <= 1e-16:
        if bool(np.all(wn >= 0.0)) or bool(np.all(wn <= 0.0)):
            return w_scale * abs(float(wn.sum()))

    cutoff = 12.0 * corr_length_m
    use_dense = (m <= 4000) or (not math.isfinite(cutoff))
    if not use_dense:
        q05, q95 = np.percentile(pts, [5.0, 95.0], axis=0)
        robust_diam = math.hypot(float(q95[0] - q05[0]), float(q95[1] - q05[1]))
        use_dense = cutoff >= 0.5 * robust_diam

    if use_dense:
        block = max(1, min(256, 2_000_000 // m))
        total = 0.0
        px = pts[:, 0]
        py = pts[:, 1]
        for s1 in range(0, m, block):
            e1 = min(s1 + block, m)
            w1 = wn[s1:e1]
            x1 = px[s1:e1, None]
            y1 = py[s1:e1, None]
            dx_d = x1 - px[None, s1:e1]
            dy_d = y1 - py[None, s1:e1]
            k_diag = _exp_neg_ratio(np.hypot(dx_d, dy_d), corr_length_m)
            total += float(np.dot(w1, k_diag @ w1))
            if e1 < m:
                col_block = max(block, 2_000_000 // max(e1 - s1, 1))
                for s2 in range(e1, m, col_block):
                    e2 = min(s2 + col_block, m)
                    dx_o = x1 - px[None, s2:e2]
                    dy_o = y1 - py[None, s2:e2]
                    k_off = _exp_neg_ratio(np.hypot(dx_o, dy_o), corr_length_m)
                    total += 2.0 * float(np.dot(w1, k_off @ wn[s2:e2]))
        return w_scale * math.sqrt(max(total, 0.0))

    from scipy.spatial import cKDTree

    pairs = cKDTree(pts).query_pairs(r=cutoff, output_type="ndarray")
    if len(pairs) == 0:
        return w_scale * math.sqrt(max(diag, 0.0))
    off_diag = 0.0
    chunk = 262_144
    for start in range(0, len(pairs), chunk):
        p_c = pairs[start:start + chunk]
        pi = p_c[:, 0]
        pj = p_c[:, 1]
        d = np.hypot(pts[pi, 0] - pts[pj, 0], pts[pi, 1] - pts[pj, 1])
        off_diag += 2.0 * float(np.sum(wn[pi] * wn[pj] * _exp_neg_ratio(d, corr_length_m)))
    return w_scale * math.sqrt(max(diag + off_diag, 0.0))


def _correlated_quad_form(xy_meas: np.ndarray, w_meas: np.ndarray, corr_length_m: float) -> float:
    """计算空间相关二次型 Q = αᵀ K α，K_ij = exp(-‖x_i - x_j‖₂ / L)。"""
    norm = _correlated_quad_norm(xy_meas, w_meas, corr_length_m)
    return norm * norm


def _vertex_pair_cov(
    u: np.ndarray,
    v: np.ndarray,
    node_var: np.ndarray,
    is_bnd: np.ndarray,
    bnd_slot: np.ndarray,
    meas_slot: np.ndarray,
    nbr_pos: Optional[np.ndarray],
    idw_w: Optional[np.ndarray],
    n_meas: int,
    k_eff: int,
    xy_local: Optional[np.ndarray] = None,
    xy_meas: Optional[np.ndarray] = None,
    corr_length_m: float = 0.0,
) -> np.ndarray:
    """向量化计算节点对 (u, v) 的噪声协方差系数 <T_u, K T_v>（不含 σ_z² 因子）。"""
    out = np.where(u == v, node_var[u], 0.0)
    if len(u) == 0:
        return out

    has_corr = corr_length_m > 0.0
    if not has_corr and (nbr_pos is None or idw_w is None):
        return out

    diff = u != v
    if not has_corr:
        bm = diff & is_bnd[u] & ~is_bnd[v]
        if np.any(bm):
            bu = bnd_slot[u[bm]]
            mv = meas_slot[v[bm]]
            out[bm] = np.where(nbr_pos[bu] == mv[:, None], idw_w[bu], 0.0).sum(axis=1)

        mb = diff & ~is_bnd[u] & is_bnd[v]
        if np.any(mb):
            bv = bnd_slot[v[mb]]
            mu_s = meas_slot[u[mb]]
            out[mb] = np.where(nbr_pos[bv] == mu_s[:, None], idw_w[bv], 0.0).sum(axis=1)

        bb = diff & is_bnd[u] & is_bnd[v]
        if np.any(bb):
            bu = bnd_slot[u[bb]]
            bv = bnd_slot[v[bb]]
            if k_eff <= 64:
                cov_bb = np.empty(len(bu), dtype=np.float64)
                chunk = 4096
                for start in range(0, len(bu), chunk):
                    stop = min(start + chunk, len(bu))
                    bu_c = bu[start:stop]
                    bv_c = bv[start:stop]
                    matched_v = np.where(
                        nbr_pos[bu_c, :, None] == nbr_pos[bv_c, None, :],
                        idw_w[bv_c, None, :],
                        0.0,
                    ).sum(axis=2)
                    cov_bb[start:stop] = np.einsum("ij,ij->i", idw_w[bu_c], matched_v)
                out[bb] = cov_bb
            else:
                from scipy.sparse import csr_matrix

                n_bnd = len(nbr_pos)
                rows = np.repeat(np.arange(n_bnd, dtype=np.int64), k_eff)
                b_mat = csr_matrix((idw_w.ravel(), (rows, nbr_pos.ravel())), shape=(n_bnd, n_meas))
                out[bb] = np.asarray(b_mat[bu].multiply(b_mat[bv]).sum(axis=1)).ravel()
        return out

    # 指数核空间相关 K(x, y) = exp(-‖x - y‖₂ / L)
    assert xy_local is not None and xy_meas is not None

    mm = diff & ~is_bnd[u] & ~is_bnd[v]
    if np.any(mm):
        pu = xy_local[u[mm]]
        pv = xy_local[v[mm]]
        out[mm] = _exp_neg_ratio(np.hypot(pu[:, 0] - pv[:, 0], pu[:, 1] - pv[:, 1]), corr_length_m)

    if nbr_pos is None or idw_w is None:
        return out

    bm = diff & is_bnd[u] & ~is_bnd[v]
    if np.any(bm):
        bu = bnd_slot[u[bm]]
        pv = xy_local[v[bm]]
        cov_bm = np.empty(len(bu), dtype=np.float64)
        chunk = max(1, min(2048, 262_144 // max(k_eff, 1)))
        for start in range(0, len(bu), chunk):
            stop = min(start + chunk, len(bu))
            bu_c = bu[start:stop]
            pm = xy_meas[nbr_pos[bu_c]]  # (C, k, 2)
            pv_c = pv[start:stop, None, :]  # (C, 1, 2)
            d = np.hypot(pm[..., 0] - pv_c[..., 0], pm[..., 1] - pv_c[..., 1])
            cov_bm[start:stop] = np.einsum("ij,ij->i", idw_w[bu_c], _exp_neg_ratio(d, corr_length_m))
        out[bm] = cov_bm

    mb = diff & ~is_bnd[u] & is_bnd[v]
    if np.any(mb):
        bv = bnd_slot[v[mb]]
        pu = xy_local[u[mb]]
        cov_mb = np.empty(len(bv), dtype=np.float64)
        chunk = max(1, min(2048, 262_144 // max(k_eff, 1)))
        for start in range(0, len(bv), chunk):
            stop = min(start + chunk, len(bv))
            bv_c = bv[start:stop]
            pm = xy_meas[nbr_pos[bv_c]]
            pu_c = pu[start:stop, None, :]
            d = np.hypot(pm[..., 0] - pu_c[..., 0], pm[..., 1] - pu_c[..., 1])
            cov_mb[start:stop] = np.einsum("ij,ij->i", idw_w[bv_c], _exp_neg_ratio(d, corr_length_m))
        out[mb] = cov_mb

    bb = diff & is_bnd[u] & is_bnd[v]
    if np.any(bb):
        bu = bnd_slot[u[bb]]
        bv = bnd_slot[v[bb]]
        cov_bb = np.empty(len(bu), dtype=np.float64)
        chunk = max(1, min(1024, 262_144 // max(k_eff * k_eff, 1)))
        for start in range(0, len(bu), chunk):
            stop = min(start + chunk, len(bu))
            bu_c = bu[start:stop]
            bv_c = bv[start:stop]
            pma = xy_meas[nbr_pos[bu_c]]  # (C, k, 2)
            pmb = xy_meas[nbr_pos[bv_c]]  # (C, k, 2)
            dx = pma[:, :, None, 0] - pmb[:, None, :, 0]
            dy = pma[:, :, None, 1] - pmb[:, None, :, 1]
            k_mat = _exp_neg_ratio(np.hypot(dx, dy), corr_length_m)
            cov_bb[start:stop] = np.einsum("ij,ijk,ik->i", idw_w[bu_c], k_mat, idw_w[bv_c])
        out[bb] = cov_bb
    return out


def _integrate_mixed_triangles_dunavant7(
    fa: np.ndarray,
    dh_tri: np.ndarray,
    g00: np.ndarray,
    g11: np.ndarray,
    g22: np.ndarray,
    g01: np.ndarray,
    g02: np.ndarray,
    g12: np.ndarray,
    sigma_z: float,
    datum_sigma_m: float,
    eff_sigma: float,
    ndtr_fn: Any,
) -> Tuple[float, float, float, float]:
    """对跨零未裁剪三角形沿零填挖线剖分为 3 个同号子三角形后施加 7 点 Dunavant 求积。

    返回 (rectification_excess, local_sigma_area, det_fill_vol, abs_depth_vol)，
    与 C++20 跨零剖分后分别求积完全同精度且全向量化无 Python 循环。
    """
    n_mix = len(fa)
    pos = dh_tri > 0.0
    neg = dh_tri < 0.0
    solo_is_cut = pos.sum(axis=1) == 1
    solo_idx = np.where(solo_is_cut, np.argmax(pos, axis=1), np.argmax(neg, axis=1))
    a_idx = (solo_idx + 1) % 3
    b_idx = (solo_idx + 2) % 3
    rows = np.arange(n_mix)

    hs = dh_tri[rows, solo_idx]
    ha = dh_tri[rows, a_idx]
    hb = dh_tri[rows, b_idx]

    # 归一化高差后再求零线交点参数，防止超大高差 hs - ha 溢出
    h_scale = np.maximum(np.abs(hs), np.maximum(np.abs(ha), np.abs(hb)))
    safe_h_scale = np.where(h_scale > 0.0, h_scale, 1.0)
    hs_n = hs / safe_h_scale
    ha_n = ha / safe_h_scale
    hb_n = hb / safe_h_scale
    ta = hs_n / (hs_n - ha_n)
    sa = -ha_n / (hs_n - ha_n)
    tb = hs_n / (hs_n - hb_n)
    sb = -hb_n / (hs_n - hb_n)

    a1 = fa * (ta * tb)
    a2 = fa * sa
    a3 = fa * (ta * sb)

    solo_vol = a1 * (np.abs(hs) / 3.0)
    quad_vol = (a2 * (np.abs(ha) + np.abs(hb)) + a3 * np.abs(hb)) / 3.0
    det_fill = float(np.where(solo_is_cut, quad_vol, solo_vol).sum())
    abs_vol = float((solo_vol + quad_vol).sum())

    if eff_sigma <= 1e-15:
        return 0.0, 0.0, det_fill, abs_vol

    # 将高差向量与 3×3 协方差矩阵置换至 (s, a, b) 局部序
    dh_sab = np.column_stack([hs, ha, hb])  # (K, 3)
    g_full = np.empty((n_mix, 3, 3), dtype=np.float64)
    g_full[:, 0, 0] = g00
    g_full[:, 1, 1] = g11
    g_full[:, 2, 2] = g22
    g_full[:, 0, 1] = g_full[:, 1, 0] = g01
    g_full[:, 0, 2] = g_full[:, 2, 0] = g02
    g_full[:, 1, 2] = g_full[:, 2, 1] = g12
    perm = np.column_stack([solo_idx, a_idx, b_idx])  # (K, 3)
    g_sab = g_full[rows[:, None, None], perm[:, :, None], perm[:, None, :]]  # (K, 3, 3)

    # 3 个同号子三角形的角点重心矩阵 (K, 3, 3)
    zeros = np.zeros(n_mix, dtype=np.float64)
    ones = np.ones(n_mix, dtype=np.float64)
    b_sub_list = (
        (
            a1,
            np.stack(
                [
                    np.column_stack([ones, zeros, zeros]),
                    np.column_stack([sa, ta, zeros]),
                    np.column_stack([sb, zeros, tb]),
                ],
                axis=1,
            ),
        ),
        (
            a2,
            np.stack(
                [
                    np.column_stack([sa, ta, zeros]),
                    np.column_stack([zeros, ones, zeros]),
                    np.column_stack([zeros, zeros, ones]),
                ],
                axis=1,
            ),
        ),
        (
            a3,
            np.stack(
                [
                    np.column_stack([sa, ta, zeros]),
                    np.column_stack([zeros, zeros, ones]),
                    np.column_stack([sb, zeros, tb]),
                ],
                axis=1,
            ),
        ),
    )

    rect_excess = 0.0
    sig_area = 0.0
    for a_sub, b_mat in b_sub_list:
        active = a_sub > 0.0
        if not np.any(active):
            continue
        aa = a_sub[active]
        bm = b_mat[active]
        dh_a = dh_sab[active]
        g_a = g_sab[active]
        l_parent = np.einsum("qj,kjm->kqm", _DUNAVANT7_L, bm)  # (Ka, 7, 3)
        mu = np.einsum("kqm,km->kq", l_parent, dh_a)  # (Ka, 7)
        qvar = np.einsum("kqi,kij,kqj->kq", l_parent, g_a, l_parent)  # (Ka, 7)
        sig_loc = np.hypot(sigma_z * np.sqrt(np.maximum(qvar, 0.0)), datum_sigma_m)
        exc = _half_wave_rect_excess(np.abs(mu), sig_loc, ndtr_fn)
        rect_excess += float(np.dot(aa, exc @ _DUNAVANT7_W))
        sig_area += float(np.dot(aa, sig_loc @ _DUNAVANT7_W))
    return rect_excess, sig_area, det_fill, abs_vol


def analytical_jacobian_and_rectification(
    points: Sequence[Any],
    triangles: Sequence[Any],
    sigma_z: float,
    *,
    boundary_nodes: Optional[Any] = None,
    idw_k: int = 12,
    idw_p: float = 2.0,
    corr_length_m: float = 0.0,
    datum_sigma_m: float = 0.0,
) -> AnalyticalJacobianResult:
    """解析 IDW 耦合雅可比方差传播 + 7 点 Dunavant Fubini 薄层零线整流评估（论文式 5、式 7）。

    参数
    ----
    points:
        测点序列（SurveyPoint，或 (N, 3) 数组 [x, y, dh]，或 (N, 2) 数组 [x, y]）。
        含 IDW 边口加密点时，points 包含全部 N = N_m + N_b 个节点。
    triangles:
        有效三角形列表（CalculationResult.triangles 中的 Triangle 对象，或 (M, 3) 整数顶点索引数组）。
    sigma_z:
        独立实测点垂直高程随机中误差 σ_z (m)，须为非负有限数。
    boundary_nodes:
        IDW 插值边口节点标识：None 表示全部节点均为独立实测点；
        可传入长度 N 的布尔掩码，或整数索引序列/集合。
    idw_k:
        边口 IDW 近邻数 k（默认 12，自动截断至不超过实测点数 N_m）。
    idw_p:
        边口 IDW 距离幂指数 p（默认 2.0，须为正有限数）。
    corr_length_m:
        指数核空间相关长度 L (m)，默认 0.0（独立同分布）；> 0 时按 exp(-d/L) 传播方差与面内局部噪声。
    datum_sigma_m:
        全局基准系统漂移标准差 σ_datum (m)，默认 0.0；> 0 时并入净方总方差与面内局部噪声方差。
    """
    from scipy.spatial import cKDTree
    from scipy.special import ndtr

    if isinstance(sigma_z, bool):
        raise ValueError("sigma_z 必须为非负有限数字")
    sigma_z = float(sigma_z)
    if not math.isfinite(sigma_z) or sigma_z < 0.0:
        raise ValueError("sigma_z 必须为非负有限数字")
    if isinstance(idw_k, bool) or not isinstance(idw_k, (int, np.integer)) or int(idw_k) < 1:
        raise ValueError("idw_k 必须为大于等于 1 的整数")
    idw_k = int(idw_k)
    if isinstance(idw_p, bool):
        raise ValueError("idw_p 必须为大于 0 的有限数字")
    idw_p = float(idw_p)
    if not math.isfinite(idw_p) or idw_p <= 0.0:
        raise ValueError("idw_p 必须为大于 0 的有限数字")
    if isinstance(corr_length_m, bool):
        raise ValueError("corr_length_m 必须为非负有限数字")
    corr_length_m = float(corr_length_m)
    if not math.isfinite(corr_length_m) or corr_length_m < 0.0:
        raise ValueError("corr_length_m 必须为非负有限数字")
    if isinstance(datum_sigma_m, bool):
        raise ValueError("datum_sigma_m 必须为非负有限数字")
    datum_sigma_m = float(datum_sigma_m)
    if not math.isfinite(datum_sigma_m) or datum_sigma_m < 0.0:
        raise ValueError("datum_sigma_m 必须为非负有限数字")

    xy, dh = _extract_points_xy_dh(points)
    n = len(xy)
    is_bnd = _parse_boundary_mask(boundary_nodes, n)
    meas_idx = np.flatnonzero(~is_bnd)
    bnd_idx = np.flatnonzero(is_bnd)
    n_meas = len(meas_idx)
    n_bnd = len(bnd_idx)
    if n > 0 and n_meas == 0:
        raise ValueError("至少需要 1 个独立实测节点（不能将全部节点设为 IDW 边口点）")
    full_tris, clipped_entries = _extract_triangles(triangles, n)

    eff_sigma = math.hypot(sigma_z, datum_sigma_m)
    if n == 0 or (len(full_tris) == 0 and not clipped_entries):
        return AnalyticalJacobianResult(
            alpha=np.zeros(n, dtype=np.float64),
            alpha_norm_m2=0.0,
            sigma_v_lin_m3=0.0,
            ci95_m3=0.0,
            idw_amp_vs_interior=1.0,
            idw_amp_vs_independent=1.0,
            fubini_false_fill_m3=0.0,
            hbar_m=0.0,
            eta=0.0,
            thin_layer_safe=(eff_sigma == 0.0),
            effective_area_m2=0.0,
            measured_count=n_meas,
            boundary_count=n_bnd,
            mean_local_sigma_ratio=0.0,
            rectification_excess_m3=0.0,
            mean_abs_depth_m=0.0,
            sigma_v_corr_m3=0.0,
            ci95_corr_m3=0.0,
        )

    # 首点原点锚定（Sterbenz 无舍入差分，对 8 位 CGCS2000 坐标消除均值求和舍入）
    origin = xy[0].copy()
    xy_local = xy - origin
    xy_meas = xy_local[meas_idx]
    has_corr = corr_length_m > 0.0

    # 1. 构建 IDW 边口耦合矩阵 B（稀疏近邻表示，正则化 δ = 1e-12 与 C++20 内核严格一致）
    bnd_slot = np.full(n, -1, dtype=np.int64)
    meas_slot = np.full(n, -1, dtype=np.int64)
    meas_slot[meas_idx] = np.arange(n_meas, dtype=np.int64)
    node_var = np.ones(n, dtype=np.float64)
    nbr_pos: Optional[np.ndarray] = None
    nbr_global: Optional[np.ndarray] = None
    idw_w: Optional[np.ndarray] = None
    k_eff = 0

    if n_bnd > 0:
        bnd_slot[bnd_idx] = np.arange(n_bnd, dtype=np.int64)
        k_eff = min(idw_k, n_meas)
        tree = cKDTree(xy_meas)
        dists, q_pos = tree.query(xy_local[bnd_idx], k=k_eff)
        dists = np.asarray(dists, dtype=np.float64).reshape(n_bnd, k_eff)
        q_pos = np.asarray(q_pos, dtype=np.int64).reshape(n_bnd, k_eff)
        dists = np.maximum(dists, 0.0)
        with np.errstate(over="ignore", under="ignore", divide="ignore", invalid="ignore"):
            if abs(idw_p - 2.0) < 1e-12:
                dp = dists * dists
            else:
                dp = np.power(dists, idw_p)
            inv_w = np.where(np.isfinite(dp), 1.0 / (dp + _IDW_REG_DELTA), 0.0)
        wsum = inv_w.sum(axis=1, keepdims=True)
        bad_row = (~np.isfinite(wsum[:, 0])) | (wsum[:, 0] <= 0.0)
        if np.any(bad_row):
            d_min = dists[bad_row, :1]
            tied = dists[bad_row] <= np.where(d_min > 0.0, d_min * (1.0 + 1e-12), 0.0)
            tied[:, 0] = True
            inv_w[bad_row] = tied.astype(np.float64)
            wsum = inv_w.sum(axis=1, keepdims=True)
        idw_w = inv_w / wsum
        nbr_pos = q_pos
        nbr_global = meas_idx[q_pos]
        if not has_corr:
            node_var[bnd_idx] = np.clip(np.einsum("ij,ij->i", idw_w, idw_w), 0.0, 1.0)
        else:
            bnd_v = np.empty(n_bnd, dtype=np.float64)
            chunk = max(1, min(512, 262_144 // max(k_eff * k_eff, 1)))
            for start in range(0, n_bnd, chunk):
                stop = min(start + chunk, n_bnd)
                p_c = xy_meas[nbr_pos[start:stop]]  # (C, k, 2)
                dx = p_c[:, :, None, 0] - p_c[:, None, :, 0]
                dy = p_c[:, :, None, 1] - p_c[:, None, :, 1]
                k_mat = _exp_neg_ratio(np.hypot(dx, dy), corr_length_m)
                w_c = idw_w[start:stop]
                bnd_v[start:stop] = np.einsum("ij,ijk,ik->i", w_c, k_mat, w_c)
            node_var[bnd_idx] = np.clip(bnd_v, 0.0, 1.0)

    # 2. 原始节点归属面积权重 w_k 及 7 点 Dunavant Fubini 整流积分（跨零单元自动同号子剖分）
    raw_w = np.zeros(n, dtype=np.float64)
    total_area = 0.0
    det_fill_total = 0.0
    abs_depth_vol_total = 0.0
    rect_excess_total = 0.0
    local_sigma_area_sum = 0.0

    if len(full_tris):
        v0 = full_tris[:, 0]
        v1 = full_tris[:, 1]
        v2 = full_tris[:, 2]
        p0 = xy_local[v0]
        p1 = xy_local[v1]
        p2 = xy_local[v2]
        dets = (p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p2[:, 0] - p0[:, 0]) * (p1[:, 1] - p0[:, 1])
        abs_dets = np.abs(dets)
        valid = np.isfinite(abs_dets) & (abs_dets > 1e-18)
        if np.any(valid):
            fv = full_tris[valid]
            fa = 0.5 * abs_dets[valid]
            raw_w += np.bincount(fv.ravel(), weights=np.repeat(fa / 3.0, 3), minlength=n)
            total_area += float(fa.sum())

            dh_tri = dh[fv]  # (M, 3)
            is_mixed = (dh_tri > 0.0).any(axis=1) & (dh_tri < 0.0).any(axis=1)
            unmixed = ~is_mixed

            # 2a. 同号未裁剪三角形
            if np.any(unmixed):
                ua = fa[unmixed]
                u_dh = dh_tri[unmixed]
                u_mean = u_dh.mean(axis=1)
                abs_depth_vol_total += float(np.dot(ua, np.abs(u_mean)))
                det_fill_total += float(np.dot(ua, np.maximum(-u_mean, 0.0)))
                if eff_sigma > 1e-15:
                    mu = u_dh @ _DUNAVANT7_L.T  # (Mu, 7)
                    if sigma_z == 0.0 or (n_bnd == 0 and not has_corr):
                        sig_q = np.hypot(sigma_z * np.sqrt(_DUNAVANT7_L2), datum_sigma_m)  # (7,)
                        sig_loc = np.broadcast_to(sig_q[None, :], mu.shape)
                        local_sigma_area_sum += float(ua.sum()) * float(np.dot(sig_q, _DUNAVANT7_W))
                    else:
                        uv = fv[unmixed]
                        uv0, uv1, uv2 = uv[:, 0], uv[:, 1], uv[:, 2]
                        g00 = node_var[uv0]
                        g11 = node_var[uv1]
                        g22 = node_var[uv2]
                        g01 = _vertex_pair_cov(
                            uv0, uv1, node_var, is_bnd, bnd_slot, meas_slot, nbr_pos, idw_w, n_meas, k_eff,
                            xy_local, xy_meas, corr_length_m,
                        )
                        g02 = _vertex_pair_cov(
                            uv0, uv2, node_var, is_bnd, bnd_slot, meas_slot, nbr_pos, idw_w, n_meas, k_eff,
                            xy_local, xy_meas, corr_length_m,
                        )
                        g12 = _vertex_pair_cov(
                            uv1, uv2, node_var, is_bnd, bnd_slot, meas_slot, nbr_pos, idw_w, n_meas, k_eff,
                            xy_local, xy_meas, corr_length_m,
                        )
                        l0, l1, l2 = _DUNAVANT7_L[:, 0], _DUNAVANT7_L[:, 1], _DUNAVANT7_L[:, 2]
                        qvar = (
                            g00[:, None] * (l0 * l0)[None, :]
                            + g11[:, None] * (l1 * l1)[None, :]
                            + g22[:, None] * (l2 * l2)[None, :]
                            + 2.0 * (
                                g01[:, None] * (l0 * l1)[None, :]
                                + g02[:, None] * (l0 * l2)[None, :]
                                + g12[:, None] * (l1 * l2)[None, :]
                            )
                        )
                        sig_loc = np.hypot(sigma_z * np.sqrt(np.maximum(qvar, 0.0)), datum_sigma_m)
                        local_sigma_area_sum += float(np.dot(ua, sig_loc @ _DUNAVANT7_W))
                    exc = _half_wave_rect_excess(np.abs(mu), sig_loc, ndtr)
                    rect_excess_total += float(np.dot(ua, exc @ _DUNAVANT7_W))

            # 2b. 跨零未裁剪三角形：沿零线剖分为同号子三角形后逐片施加 7 点 Dunavant 求积
            if np.any(is_mixed):
                ma = fa[is_mixed]
                m_dh = dh_tri[is_mixed]
                mv = fv[is_mixed]
                if eff_sigma <= 1e-15:
                    dummy = np.ones(len(ma), dtype=np.float64)
                    zeros = np.zeros(len(ma), dtype=np.float64)
                    m_exc, m_sig, m_fill, m_abs = _integrate_mixed_triangles_dunavant7(
                        ma, m_dh, dummy, dummy, dummy, zeros, zeros, zeros, sigma_z, datum_sigma_m, eff_sigma, ndtr
                    )
                elif sigma_z == 0.0 or (n_bnd == 0 and not has_corr):
                    ones = np.ones(len(ma), dtype=np.float64)
                    zeros = np.zeros(len(ma), dtype=np.float64)
                    m_exc, m_sig, m_fill, m_abs = _integrate_mixed_triangles_dunavant7(
                        ma, m_dh, ones, ones, ones, zeros, zeros, zeros, sigma_z, datum_sigma_m, eff_sigma, ndtr
                    )
                else:
                    mv0, mv1, mv2 = mv[:, 0], mv[:, 1], mv[:, 2]
                    mg00 = node_var[mv0]
                    mg11 = node_var[mv1]
                    mg22 = node_var[mv2]
                    mg01 = _vertex_pair_cov(
                        mv0, mv1, node_var, is_bnd, bnd_slot, meas_slot, nbr_pos, idw_w, n_meas, k_eff,
                        xy_local, xy_meas, corr_length_m,
                    )
                    mg02 = _vertex_pair_cov(
                        mv0, mv2, node_var, is_bnd, bnd_slot, meas_slot, nbr_pos, idw_w, n_meas, k_eff,
                        xy_local, xy_meas, corr_length_m,
                    )
                    mg12 = _vertex_pair_cov(
                        mv1, mv2, node_var, is_bnd, bnd_slot, meas_slot, nbr_pos, idw_w, n_meas, k_eff,
                        xy_local, xy_meas, corr_length_m,
                    )
                    m_exc, m_sig, m_fill, m_abs = _integrate_mixed_triangles_dunavant7(
                        ma, m_dh, mg00, mg11, mg22, mg01, mg02, mg12, sigma_z, datum_sigma_m, eff_sigma, ndtr
                    )
                rect_excess_total += m_exc
                local_sigma_area_sum += m_sig
                det_fill_total += m_fill
                abs_depth_vol_total += m_abs

    if clipped_entries:
        # 批量预计算全部裁剪三角形的边协方差，消除逐三角形调用 _vertex_pair_cov 的 Python/NumPy 分发热点
        clip_v = np.array([entry[0] for entry in clipped_entries], dtype=np.int64)
        if eff_sigma > 1e-15 and sigma_z > 0.0 and (n_bnd > 0 or has_corr):
            cv0, cv1, cv2 = clip_v[:, 0], clip_v[:, 1], clip_v[:, 2]
            cg01 = _vertex_pair_cov(
                cv0, cv1, node_var, is_bnd, bnd_slot, meas_slot, nbr_pos, idw_w, n_meas, k_eff,
                xy_local, xy_meas, corr_length_m,
            )
            cg02 = _vertex_pair_cov(
                cv0, cv2, node_var, is_bnd, bnd_slot, meas_slot, nbr_pos, idw_w, n_meas, k_eff,
                xy_local, xy_meas, corr_length_m,
            )
            cg12 = _vertex_pair_cov(
                cv1, cv2, node_var, is_bnd, bnd_slot, meas_slot, nbr_pos, idw_w, n_meas, k_eff,
                xy_local, xy_meas, corr_length_m,
            )
        else:
            cg01 = cg02 = cg12 = None
        eye3 = np.eye(3, dtype=np.float64)

        for ci, ((v0, v1, v2), polys, reported_area) in enumerate(clipped_entries):
            p0 = xy_local[v0]
            p1 = xy_local[v1]
            p2 = xy_local[v2]
            e1 = p1 - p0
            e2 = p2 - p0
            det = float(e1[0] * e2[1] - e1[1] * e2[0])
            if not math.isfinite(det) or abs(det) <= 1e-18:
                continue
            inv_det = 1.0 / det
            full_area = 0.5 * abs(det)

            idx_arr = clip_v[ci]
            if cg01 is None:
                g_tri = eye3
            else:
                c01 = float(cg01[ci])
                c02 = float(cg02[ci])
                c12 = float(cg12[ci])
                g_tri = np.array(
                    [
                        [node_var[v0], c01, c02],
                        [c01, node_var[v1], c12],
                        [c02, c12, node_var[v2]],
                    ],
                    dtype=np.float64,
                )
            dh_v = dh[idx_arr]

            if not polys:
                scale = min(max(reported_area / full_area, 0.0), 1.0) if reported_area > 0.0 else 1.0
                eff_a = scale * full_area
                w_tri = np.full(3, eff_a / 3.0, dtype=np.float64)
                if np.any(dh_v > 0.0) and np.any(dh_v < 0.0):
                    exc_tri, s_tri, det_f_tri, abs_v_tri = _integrate_mixed_triangles_dunavant7(
                        np.array([eff_a]),
                        dh_v[None, :],
                        np.array([g_tri[0, 0]]),
                        np.array([g_tri[1, 1]]),
                        np.array([g_tri[2, 2]]),
                        np.array([g_tri[0, 1]]),
                        np.array([g_tri[0, 2]]),
                        np.array([g_tri[1, 2]]),
                        sigma_z,
                        datum_sigma_m,
                        eff_sigma,
                        ndtr,
                    )
                else:
                    mean_v = float(dh_v.mean())
                    abs_v_tri = eff_a * abs(mean_v)
                    det_f_tri = eff_a * max(-mean_v, 0.0)
                    if eff_sigma > 1e-15:
                        mu_q = _DUNAVANT7_L @ dh_v
                        qvar_q = np.einsum("qi,ij,qj->q", _DUNAVANT7_L, g_tri, _DUNAVANT7_L)
                        sig_q = np.hypot(sigma_z * np.sqrt(np.maximum(qvar_q, 0.0)), datum_sigma_m)
                        exc_tri = eff_a * float(np.dot(_half_wave_rect_excess(np.abs(mu_q), sig_q, ndtr), _DUNAVANT7_W))
                        s_tri = eff_a * float(np.dot(sig_q, _DUNAVANT7_W))
                    else:
                        exc_tri = 0.0
                        s_tri = 0.0
            else:
                w_tri = np.zeros(3, dtype=np.float64)
                eff_a = 0.0
                exc_tri = 0.0
                s_tri = 0.0
                det_f_tri = 0.0
                abs_v_tri = 0.0
                for poly in polys:
                    q_pts = np.asarray(poly, dtype=np.float64).reshape(-1, 2) - origin
                    if len(q_pts) < 3 or not np.all(np.isfinite(q_pts)):
                        continue
                    rx = q_pts[:, 0] - p0[0]
                    ry = q_pts[:, 1] - p0[1]
                    l1 = (rx * e2[1] - ry * e2[0]) * inv_det
                    l2 = (e1[0] * ry - e1[1] * rx) * inv_det
                    b_poly = np.column_stack([1.0 - l1 - l2, l1, l2])
                    sub_s = 0.5 * (
                        (q_pts[1:-1, 0] - q_pts[0, 0]) * (q_pts[2:, 1] - q_pts[0, 1])
                        - (q_pts[2:, 0] - q_pts[0, 0]) * (q_pts[1:-1, 1] - q_pts[0, 1])
                    )
                    poly_s = float(sub_s.sum())
                    if not math.isfinite(poly_s) or poly_s == 0.0:
                        continue
                    sub_a = -sub_s if poly_s < 0.0 else sub_s
                    eff_a += abs(poly_s)
                    b_sum = b_poly[0] + b_poly[1:-1] + b_poly[2:]
                    w_poly = ((sub_a[:, None] * b_sum).sum(axis=0)) / 3.0
                    w_tri += w_poly
                    # cut_polygon / fill_polygon 各自同号，多边形级求和确保凹裁剪带符号抵消精确
                    poly_v = float(np.dot(w_poly, dh_v))
                    abs_v_tri += abs(poly_v)
                    det_f_tri += max(-poly_v, 0.0)
                    if eff_sigma > 1e-15:
                        nz_sub = sub_a != 0.0
                        if np.any(nz_sub):
                            sa_nz = sub_a[nz_sub]
                            idx_nz = np.flatnonzero(nz_sub)
                            b0_rep = np.broadcast_to(b_poly[0], (len(idx_nz), 3))
                            b_subs = np.stack([b0_rep, b_poly[idx_nz + 1], b_poly[idx_nz + 2]], axis=1)
                            l_parent = np.einsum("qj,sjm->sqm", _DUNAVANT7_L, b_subs)
                            mu_q = np.einsum("sqm,m->sq", l_parent, dh_v)
                            qvar_q = np.einsum("sqi,ij,sqj->sq", l_parent, g_tri, l_parent)
                            sig_q = np.hypot(sigma_z * np.sqrt(np.maximum(qvar_q, 0.0)), datum_sigma_m)
                            exc_q = _half_wave_rect_excess(np.abs(mu_q), sig_q, ndtr)
                            poly_exc = float(np.dot(sa_nz, exc_q @ _DUNAVANT7_W))
                            poly_sig = float(np.dot(sa_nz, sig_q @ _DUNAVANT7_W))
                            exc_tri += max(poly_exc, 0.0)
                            s_tri += max(poly_sig, 0.0)
                if reported_area > 0.0 and eff_a > 1e-18 and abs(eff_a - reported_area) > 1e-6 * eff_a:
                    ratio = reported_area / eff_a
                    w_tri *= ratio
                    exc_tri *= ratio
                    s_tri *= ratio
                    det_f_tri *= ratio
                    abs_v_tri *= ratio
                    eff_a = reported_area

            raw_w[idx_arr] += w_tri
            total_area += eff_a
            rect_excess_total += max(exc_tri, 0.0)
            local_sigma_area_sum += max(s_tri, 0.0)
            det_fill_total += max(det_f_tri, 0.0)
            abs_depth_vol_total += max(abs_v_tri, 0.0)

    # 3. 链式法则耦合雅可比 α_i = w_i^{meas} + Σ_b B_{b,i} w_b^{edge}（论文式 5）
    alpha = raw_w.copy()
    if n_bnd > 0 and nbr_global is not None and idw_w is not None:
        alpha[bnd_idx] = 0.0
        alpha += np.bincount(
            nbr_global.ravel(),
            weights=(idw_w * raw_w[bnd_idx, None]).ravel(),
            minlength=n,
        )

    alpha_norm_m2 = float(np.linalg.norm(alpha))
    interior_norm_m2 = float(np.linalg.norm(raw_w[meas_idx]))
    independent_norm_m2 = float(np.linalg.norm(raw_w))

    idw_amp_vs_interior = (alpha_norm_m2 / interior_norm_m2) if interior_norm_m2 > 1e-12 else 1.0
    idw_amp_vs_independent = (alpha_norm_m2 / independent_norm_m2) if independent_norm_m2 > 1e-12 else 1.0

    sigma_v_lin_m3 = (sigma_z * alpha_norm_m2) if sigma_z > 0.0 else 0.0
    ci95_m3 = Z95 * sigma_v_lin_m3

    # 3b. 空间相关（指数核 exp(-d/L)）与全局基准漂移 σ_datum 总方差传播（hypot 防极端参数平方上下溢）
    if not has_corr and datum_sigma_m == 0.0:
        sigma_v_corr_m3 = sigma_v_lin_m3
        ci95_corr_m3 = ci95_m3
    else:
        alpha_meas = alpha[meas_idx]
        rand_term = (
            sigma_z * _correlated_quad_norm(xy_meas, alpha_meas, corr_length_m)
            if (has_corr and sigma_z > 0.0)
            else sigma_v_lin_m3
        )
        sum_alpha = float(alpha_meas.sum())
        datum_term = (datum_sigma_m * abs(sum_alpha)) if datum_sigma_m > 0.0 else 0.0
        sigma_v_corr_m3 = math.hypot(rand_term, datum_term)
        ci95_corr_m3 = Z95 * sigma_v_corr_m3

    # 4. 面积加权净高差 h̄、绝对高差均值与薄层安全判别
    net_vol = float(np.dot(raw_w, dh))
    hbar_m = (net_vol / total_area) if total_area > 0.0 else 0.0
    mean_abs_depth_m = (abs_depth_vol_total / total_area) if total_area > 0.0 else 0.0
    if eff_sigma == 0.0:
        eta = math.inf if abs(hbar_m) > 0.0 else 0.0
        thin_layer_safe = True
    else:
        try:
            eta = abs(hbar_m) / eff_sigma
        except OverflowError:
            eta = math.inf
        thin_layer_safe = eff_sigma <= 0.25 * abs(hbar_m) * (1.0 + 1e-12)

    rectification_excess_m3 = max(rect_excess_total, 0.0)
    fubini_false_fill_m3 = max(det_fill_total + rectification_excess_m3, 0.0)
    mean_sigma_ratio = 0.0
    if eff_sigma > 1e-15 and total_area > 0.0 and math.isfinite(local_sigma_area_sum):
        try:
            ratio_val = (local_sigma_area_sum / total_area) / eff_sigma
        except OverflowError:
            ratio_val = math.inf
        if math.isfinite(ratio_val) and ratio_val > 0.0:
            mean_sigma_ratio = ratio_val
    return AnalyticalJacobianResult(
        alpha=alpha,
        alpha_norm_m2=alpha_norm_m2,
        sigma_v_lin_m3=sigma_v_lin_m3,
        ci95_m3=ci95_m3,
        idw_amp_vs_interior=idw_amp_vs_interior,
        idw_amp_vs_independent=idw_amp_vs_independent,
        fubini_false_fill_m3=fubini_false_fill_m3,
        hbar_m=hbar_m,
        eta=eta,
        thin_layer_safe=thin_layer_safe,
        effective_area_m2=total_area,
        measured_count=n_meas,
        boundary_count=n_bnd,
        mean_local_sigma_ratio=mean_sigma_ratio,
        rectification_excess_m3=rectification_excess_m3,
        mean_abs_depth_m=mean_abs_depth_m,
        sigma_v_corr_m3=sigma_v_corr_m3,
        ci95_corr_m3=ci95_corr_m3,
    )

