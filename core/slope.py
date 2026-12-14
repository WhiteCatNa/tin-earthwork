"""
场地放坡：一个或多个设计平台（多边形 + 平台高程），平台外按挖方坡比、填方坡比自动放坡，直到与原地面相交。

平台外一点到最近平台的水平距离为 d，挖方坡面 Ds = H + d / m挖，填方坡面 Df = H − d / m填（平台内 d = 0，即 H）。
放坡后的设计面是“地面高于 Ds 处削到 Ds，低于 Df 处填到 Df，其余不动”，所以
    挖方 = ∫ max(地面 − Ds, 0)，填方 = ∫ max(Df − 地面, 0)，
两项各自是“地面三角网对设计三角网”的标准算法（与设计三角网模式相同，逐三角形精确叠加）。
Ds、Df 由平台边线加密点和规则格网点构成三角网：平台内、每条平台边对应的坡面条带内是平面，
三角网精确；只有平台转角外的锥面和两个平台坡面相接处是近似，误差随取样间距减小。
多个平台时，平台外每一点按最近的平台放坡。
"""
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from core.calculator import (COMPARE_DESIGN, CalculationResult, SurveyPoint, TINEarthworkCalculator,
                             chain_segments, extract_zero_contour_segments)
from core.geometry import (clip_segment_to_ring, normalize_ring, points_in_ring, ring_self_intersects,
                           rings_overlap, signed_area)

XY = Tuple[float, float]
MAX_SAMPLES = 400_000


@dataclass
class Platform:
    name: str
    ring: List[XY]
    elevation: float
    cut_ratio: float = 1.0      # 挖方坡比 1 : m
    fill_ratio: float = 1.5     # 填方坡比 1 : n

    def validate(self):
        if len(self.ring) < 3:
            raise ValueError(f"平台“{self.name}”至少需要 3 个顶点")
        try:
            coords = np.asarray(self.ring, dtype=float)
        except (TypeError, ValueError):
            raise ValueError(f"平台“{self.name}”的顶点坐标包含无效数字") from None
        if coords.ndim != 2 or coords.shape[1] != 2 or not np.all(np.isfinite(coords)):
            raise ValueError(f"平台“{self.name}”的顶点坐标包含无效数字")
        norm = normalize_ring(self.ring)
        if len(norm) < 3:
            raise ValueError(f"平台“{self.name}”至少需要 3 个不重复顶点")
        if abs(signed_area(norm)) <= 1e-12:
            raise ValueError(f"平台“{self.name}”的面积为 0，请检查顶点是否共线")
        if ring_self_intersects(norm):
            raise ValueError(f"平台“{self.name}”的边线自相交")
        for label, value in (("高程", self.elevation), ("挖方坡比", self.cut_ratio), ("填方坡比", self.fill_ratio)):
            if isinstance(value, bool) or not isinstance(value, (int, float, np.floating, np.integer)):
                raise ValueError(f"平台“{self.name}”的{label}不是有效数字")
            if not math.isfinite(float(value)):
                raise ValueError(f"平台“{self.name}”的{label}不是有效数字")
        if self.cut_ratio <= 0 or self.fill_ratio <= 0:
            raise ValueError(f"平台“{self.name}”的坡比必须大于 0（1 : m 中的 m）")

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "elevation": self.elevation, "cut_ratio": self.cut_ratio,
                "fill_ratio": self.fill_ratio, "ring": [[float(x), float(y)] for x, y in self.ring]}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Platform":
        return cls(str(data.get("name") or "平台"), [(float(x), float(y)) for x, y in data["ring"]],
                   float(data["elevation"]), float(data.get("cut_ratio", 1.0)), float(data.get("fill_ratio", 1.5)))


@dataclass
class SlopeResult:
    platforms: List[Platform]
    spacing: float
    total_cut: float = 0.0
    total_fill: float = 0.0
    platform_cut: float = 0.0
    platform_fill: float = 0.0
    cut_line: List[Tuple[XY, XY]] = field(default_factory=list)     # 坡顶线（挖方坡面与地面交线）
    fill_line: List[Tuple[XY, XY]] = field(default_factory=list)    # 坡脚线（填方坡面与地面交线）
    cut_polygons: List[List[XY]] = field(default_factory=list)      # 挖方范围（含平台内）
    fill_polygons: List[List[XY]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def slope_cut(self) -> float:
        return max(self.total_cut - self.platform_cut, 0.0)

    @property
    def slope_fill(self) -> float:
        return max(self.total_fill - self.platform_fill, 0.0)

    def rows(self) -> List[Tuple[str, float, float]]:
        return [("平台范围", self.platform_cut, self.platform_fill),
                ("边坡", self.slope_cut, self.slope_fill),
                ("合计", self.total_cut, self.total_fill)]


def _interior_point(ring: np.ndarray) -> Optional[np.ndarray]:
    """返回简单逆时针多边形（凸或凹）的严格内点，采用局部差分保证 CGCS2000 大坐标精度。"""
    n = len(ring)
    if n < 3:
        return None
    # 按 (y, x) 找最下最左的严格凸角（跳过共线冗余顶点）
    order = np.lexsort((ring[:, 0], ring[:, 1]))
    chosen = -1
    e1 = e2 = None
    det = 0.0
    for idx in order.tolist():
        prev = ring[(idx - 1) % n]
        curr = ring[idx]
        nxt = ring[(idx + 1) % n]
        v1 = nxt - curr
        v2 = prev - curr
        cross = float(v1[0] * v2[1] - v1[1] * v2[0])
        scale = float(math.hypot(v1[0], v1[1]) * math.hypot(v2[0], v2[1]))
        if scale > 0.0 and cross > 1e-15 * scale:
            chosen = idx
            e1, e2, det = v1, v2, cross
            break
    if chosen < 0:
        return None
    curr = ring[chosen]
    prev_idx = (chosen - 1) % n
    next_idx = (chosen + 1) % n
    best_depth = math.inf
    best_dist2 = math.inf
    best_d = None
    for k in range(n):
        if k == chosen or k == prev_idx or k == next_idx:
            continue
        d = ring[k] - curr
        u = (float(d[0]) * float(e2[1]) - float(d[1]) * float(e2[0])) / det
        v = (float(e1[0]) * float(d[1]) - float(e1[1]) * float(d[0])) / det
        uv = u + v
        if u >= -1e-12 and v >= -1e-12 and uv <= 1.0 + 1e-12:
            dist2 = float(d[0] * d[0] + d[1] * d[1])
            if uv < best_depth - 1e-12 or (abs(uv - best_depth) <= 1e-12 and dist2 < best_dist2):
                best_depth = uv
                best_dist2 = dist2
                best_d = d
    if best_d is None:
        return curr + (e1 + e2) / 3.0
    return curr + 0.5 * best_d


def _rings_overlap_strict(a: np.ndarray, b: np.ndarray) -> bool:
    """严格判定两个规范化多边形是否重叠（补齐完全重合三角形与顶点全落边上的内接多边形盲区）。"""
    if rings_overlap(a, b):
        return True
    for first, second in ((a, b), (b, a)):
        pt = _interior_point(first)
        if pt is not None:
            probe = pt.reshape(1, 2)
            if bool(points_in_ring(probe, second)[0]) and float(_distance_to_edges(probe, second)[0]) > 1e-12:
                return True
    return False


def check_platforms(platforms: Sequence[Platform]) -> None:
    if not platforms:
        raise ValueError("请先添加设计平台")
    for platform in platforms:
        platform.validate()
    rings = [normalize_ring(p.ring) for p in platforms]
    for i in range(len(rings)):
        for j in range(i + 1, len(rings)):
            if _rings_overlap_strict(rings[i], rings[j]):
                raise ValueError(f"平台“{platforms[i].name}”与“{platforms[j].name}”重叠")


def _distance_to_edges(xy: np.ndarray, ring: np.ndarray) -> np.ndarray:
    """点到多边形边线的水平距离（不分内外）；先减端点再投影，消除 CGCS2000 大坐标相消。"""
    xy = np.asarray(xy, dtype=float).reshape(-1, 2)
    ring = np.asarray(ring, dtype=float).reshape(-1, 2)
    if not len(xy):
        return np.zeros(0, dtype=float)
    best = np.full(len(xy), np.inf, dtype=float)
    if not len(ring):
        return best
    for a, b in zip(ring, np.roll(ring, -1, axis=0)):
        edge = b - a
        length2 = float(edge @ edge)
        dxy = xy - a
        if length2 > 1e-24:
            t = np.clip((dxy @ edge) / length2, 0.0, 1.0)
            diff = dxy - t[:, None] * edge
        else:
            diff = dxy
        best = np.minimum(best, np.hypot(diff[:, 0], diff[:, 1]))
    return best


def _distance_to_ring(xy: np.ndarray, ring: np.ndarray) -> np.ndarray:
    """点到多边形的水平距离，多边形内为 0。"""
    xy = np.asarray(xy, dtype=float).reshape(-1, 2)
    if not len(xy):
        return np.zeros(0, dtype=float)
    distance = _distance_to_edges(xy, ring)
    distance[points_in_ring(xy, ring)] = 0.0
    return distance


def slope_surfaces(platforms: Sequence[Platform], xy: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """各点的 (挖方坡面 Ds, 填方坡面 Df)，按最近平台。"""
    if not platforms:
        raise ValueError("请先添加设计平台")
    rings: List[np.ndarray] = []
    for p in platforms:
        if (any(isinstance(v, bool) or not isinstance(v, (int, float, np.floating, np.integer))
                for v in (p.elevation, p.cut_ratio, p.fill_ratio))
                or not math.isfinite(float(p.elevation))
                or not math.isfinite(float(p.cut_ratio))
                or not math.isfinite(float(p.fill_ratio))
                or p.cut_ratio <= 0 or p.fill_ratio <= 0):
            raise ValueError(f"平台“{p.name}”的高程或坡比无效（坡比必须大于 0）")
        ring = normalize_ring(p.ring)
        if len(ring) < 3 or not np.all(np.isfinite(ring)):
            raise ValueError(f"平台“{p.name}”的顶点坐标无效")
        rings.append(ring)
    xy = np.asarray(xy, dtype=float).reshape(-1, 2)
    if not len(xy):
        return np.zeros(0, dtype=float), np.zeros(0, dtype=float)
    if not np.all(np.isfinite(xy)):
        raise ValueError("求坡面高程的坐标包含无效数字")
    distances = np.array([_distance_to_ring(xy, ring) for ring in rings])
    nearest = distances.argmin(axis=0)
    d = distances[nearest, np.arange(len(xy))]
    h = np.array([p.elevation for p in platforms], dtype=float)[nearest]
    m_cut = np.array([p.cut_ratio for p in platforms], dtype=float)[nearest]
    m_fill = np.array([p.fill_ratio for p in platforms], dtype=float)[nearest]
    return h + d / m_cut, h - d / m_fill


def _densify_ring(ring: Sequence[XY], step: float, max_points: int = MAX_SAMPLES) -> np.ndarray:
    if isinstance(step, bool) or not math.isfinite(step) or step <= 0:
        raise ValueError("放坡取样间距必须大于 0")
    if not ring:
        return np.zeros((0, 2), dtype=float)
    closed = list(ring) + [ring[0]]
    total_parts = 0
    edge_specs: List[Tuple[float, float, float, float, int]] = []
    for (x0, y0), (x1, y1) in zip(closed, closed[1:]):
        length = math.hypot(x1 - x0, y1 - y0)
        if not math.isfinite(length):
            raise ValueError("平台边线包含无效坐标")
        if length <= 1e-12:
            continue
        raw_parts = length / step
        if not math.isfinite(raw_parts) or raw_parts > max_points:
            raise ValueError(f"放坡取样间距 {step:g} m 过小，超出可计算范围，请加大")
        parts = max(1, math.ceil(raw_parts))
        total_parts += parts
        if total_parts > max_points:
            raise ValueError(f"放坡取样间距 {step:g} m 过小（边线加密超过 {max_points} 个点），请加大")
        edge_specs.append((float(x0), float(y0), float(x1 - x0), float(y1 - y0), parts))
    if not edge_specs:
        return np.asarray([ring[0]], dtype=float)
    chunks = []
    for x0, y0, dx, dy, parts in edge_specs:
        ts = np.arange(parts, dtype=float) / parts
        chunks.append(np.column_stack([x0 + ts * dx, y0 + ts * dy]))
    return np.concatenate(chunks, axis=0)


def _nice_step(raw: float) -> float:
    if not math.isfinite(raw) or raw <= 0:
        return 0.1
    exponent = math.floor(math.log10(raw))
    if exponent >= 307:
        return float(raw)
    for nice in (1, 2, 2.5, 5, 10):
        step = nice * (10.0 ** exponent)
        if step >= raw:
            return float(step)
    return float(10.0 ** (exponent + 1))


def suggest_spacing(ground: Sequence[SurveyPoint]) -> float:
    xy = np.array([(p.x, p.y) for p in ground], dtype=float).reshape(-1, 2)
    span = float(np.ptp(xy, axis=0).max()) if len(xy) else 1.0
    if not math.isfinite(span):
        span = 1.0
    return _nice_step(max(span / 150, 0.1))


def _validate_ground(ground: Sequence[SurveyPoint]) -> Tuple[np.ndarray, np.ndarray]:
    if len(ground) < 3:
        raise ValueError("测点不足 3 个")
    ground_xy = np.array([(p.x, p.y) for p in ground], dtype=float)
    ground_z = np.array([p.z for p in ground], dtype=float)
    if not (np.all(np.isfinite(ground_xy)) and np.all(np.isfinite(ground_z))):
        raise ValueError("测点坐标或高程包含无效数字")
    return ground_xy, ground_z


def _resolve_spacing(ground: Sequence[SurveyPoint], spacing: Optional[float]) -> float:
    if spacing is None:
        resolved = suggest_spacing(ground)
    else:
        if isinstance(spacing, bool):
            raise ValueError("放坡取样间距必须大于 0")
        try:
            resolved = float(spacing)
        except (TypeError, ValueError):
            raise ValueError("放坡取样间距必须大于 0") from None
    if not math.isfinite(resolved) or resolved <= 0:
        raise ValueError("放坡取样间距必须大于 0")
    return resolved


def _reach_box(platforms: Sequence[Platform], ground_xy: np.ndarray, ground_z: np.ndarray, spacing: float,
               cut: bool) -> Optional[np.ndarray]:
    """挖方（或填方）坡面可能与地面相交的范围 [xmin, ymin, xmax, ymax]；必无挖/填时返回 None。

    挖方坡面 Ds = H + d/m 到距离 d > m·(地面最高 − H) 处已高过所有地面，不会再有挖方；填方同理。
    设计三角网只需铺满这个范围，范围外的方量本来就是 0，测点多时可省去大部分叠加计算。
    """
    g_zmax = float(ground_z.max())
    g_zmin = float(ground_z.min())
    boxes = []
    for platform in platforms:
        ring = np.asarray(platform.ring, dtype=float)
        if cut:
            if g_zmax <= platform.elevation:
                continue
            reach = platform.cut_ratio * (g_zmax - platform.elevation)
        else:
            if g_zmin >= platform.elevation:
                continue
            reach = platform.fill_ratio * (platform.elevation - g_zmin)
        reach = max(reach, 0.0) + 2.0 * spacing
        boxes.append(np.r_[ring.min(axis=0) - reach, ring.max(axis=0) + reach])
    if not boxes:
        return None
    box = np.array(boxes)
    g_min = ground_xy.min(axis=0)
    g_max = ground_xy.max(axis=0)
    lower = np.maximum(box[:, :2].min(axis=0), g_min - spacing)
    upper = np.minimum(box[:, 2:].max(axis=0), g_max + spacing)
    if np.any(upper < lower):
        return None
    return np.r_[lower, np.maximum(upper, lower + spacing)]


def _sample_points(platforms: Sequence[Platform], ground_xy: np.ndarray, spacing: float,
                   box: Optional[np.ndarray] = None) -> np.ndarray:
    g_min = ground_xy.min(axis=0)
    if box is None:
        box = np.r_[g_min - spacing, ground_xy.max(axis=0) + spacing]
    xmin, ymin, xmax, ymax = (float(v) for v in box)
    # 将格网起点对齐到地面固定网格相位，消除 balance_platforms 迭代中 reach 变化引起的数值抖动
    gx0, gy0 = float(g_min[0]), float(g_min[1])
    xmin_snap = gx0 + math.floor((xmin - gx0) / spacing) * spacing
    ymin_snap = gy0 + math.floor((ymin - gy0) / spacing) * spacing
    span_x = (xmax - xmin_snap) / spacing
    span_y = (ymax - ymin_snap) / spacing
    if not (math.isfinite(span_x) and math.isfinite(span_y)):
        raise ValueError(f"放坡取样间距 {spacing:g} m 过小，超出可计算范围，请加大")
    nx = int(math.ceil(span_x)) + 1
    ny = int(math.ceil(span_y)) + 1
    if nx * ny > MAX_SAMPLES:
        raise ValueError(f"放坡取样间距 {spacing:g} m 过小（{nx * ny} 个点），请加大")
    gx, gy = np.meshgrid(xmin_snap + np.arange(nx) * spacing, ymin_snap + np.arange(ny) * spacing)
    grid = np.column_stack([gx.ravel(), gy.ravel()])

    edges: List[np.ndarray] = []
    edge_budget = max(MAX_SAMPLES - len(grid), 1024)
    edge_total = 0
    for platform in platforms:
        edge_pts = _densify_ring(normalize_ring(platform.ring).tolist(), spacing / 2.0, max_points=edge_budget)
        edge_total += len(edge_pts)
        if edge_total > edge_budget:
            raise ValueError(f"放坡取样间距 {spacing:g} m 过小（边线加密超过 {edge_budget} 个点），请加大")
        edges.append(edge_pts)
    # 紧贴平台边线的格网点去掉，避免与边线点形成狭长三角形或落入 1mm 重复点容差冲突
    near_tol = min(spacing * 0.45, max(spacing * 0.3, 1.5e-3))
    near = np.zeros(len(grid), dtype=bool)
    for platform in platforms:
        near |= _distance_to_edges(grid, np.asarray(platform.ring, dtype=float)) < near_tol
    edge_all = np.concatenate(edges, axis=0) if edges else np.empty((0, 2), dtype=float)
    if len(platforms) > 1 and len(edge_all) > 1:
        _, unique_idx = np.unique(edge_all, axis=0, return_index=True)
        edge_all = edge_all[np.sort(unique_idx)]
    return np.concatenate([grid[~near], edge_all], axis=0)


def _design_points(prefix: str, xy: np.ndarray, z: np.ndarray) -> List[SurveyPoint]:
    return [SurveyPoint(f"{prefix}{i}", float(x), float(y), float(h)) for i, ((x, y), h) in enumerate(zip(xy, z), 1)]


def _run_surface(ground: Sequence[SurveyPoint], design: List[SurveyPoint]) -> Optional[CalculationResult]:
    if len(design) < 3:
        return None
    calc = TINEarthworkCalculator()
    calc.add_points(list(ground))
    calc.set_compare_points(design, kind=COMPARE_DESIGN)
    try:
        return calc.run_full_calculation()
    except ValueError as exc:
        if "没有重叠" in str(exc):
            return None
        raise


def _slope_runs(ground: Sequence[SurveyPoint], ground_xy: np.ndarray, ground_z: np.ndarray,
                platforms: Sequence[Platform], spacing: float) -> Tuple[Optional[CalculationResult], Optional[CalculationResult]]:
    cut_box = _reach_box(platforms, ground_xy, ground_z, spacing, True)
    fill_box = _reach_box(platforms, ground_xy, ground_z, spacing, False)
    cut_run: Optional[CalculationResult] = None
    fill_run: Optional[CalculationResult] = None
    if cut_box is not None:
        cut_samples = _sample_points(platforms, ground_xy, spacing, cut_box)
        cut_run = _run_surface(ground, _design_points("S", cut_samples, slope_surfaces(platforms, cut_samples)[0]))
    if fill_box is not None:
        fill_samples = _sample_points(platforms, ground_xy, spacing, fill_box)
        fill_run = _run_surface(ground, _design_points("F", fill_samples, slope_surfaces(platforms, fill_samples)[1]))
    return cut_run, fill_run


def _outside(segments, rings) -> List[Tuple[XY, XY]]:
    out = segments
    for ring in rings:
        clipped = []
        for a, b in out:
            clipped.extend(clip_segment_to_ring(a, b, ring, inside=False))
        out = clipped
    return out


def run_slope(ground: Sequence[SurveyPoint], platforms: Sequence[Platform], spacing: Optional[float] = None,
              lines: bool = True) -> SlopeResult:
    """放坡土方：平台 + 自动放坡的挖方、填方，坡顶线、坡脚线。"""
    check_platforms(platforms)
    ground_xy, ground_z = _validate_ground(ground)
    spacing = _resolve_spacing(ground, spacing)
    cut_run, fill_run = _slope_runs(ground, ground_xy, ground_z, platforms, spacing)
    result = SlopeResult(
        list(platforms),
        spacing,
        cut_run.total_cut if cut_run is not None else 0.0,
        fill_run.total_fill if fill_run is not None else 0.0,
    )

    for platform in platforms:
        calc = TINEarthworkCalculator(platform.elevation)
        calc.add_points(list(ground))
        calc.set_boundary(list(platform.ring))
        flat = calc.run_full_calculation()
        result.platform_cut += flat.total_cut
        result.platform_fill += flat.total_fill
        if flat.computed_area < abs(_ring_area(platform.ring)) * 0.995:
            result.warnings.append(f"平台“{platform.name}”有部分不在测点覆盖范围内，该部分不计方量")

    if lines:
        rings = [normalize_ring(p.ring) for p in platforms]
        result.cut_line = _outside(extract_zero_contour_segments(cut_run), rings) if cut_run is not None else []
        result.fill_line = _outside(extract_zero_contour_segments(fill_run), rings) if fill_run is not None else []
        result.cut_polygons = _region_polygons(cut_run, positive=True) if cut_run is not None else []
        result.fill_polygons = _region_polygons(fill_run, positive=False) if fill_run is not None else []

    # 测区边缘仍在挖、填：坡面到测区边上还没与地面相交
    hull_edge = _hull_samples(ground_xy, spacing)
    if len(hull_edge):
        natural = _ground_heights(ground, hull_edge)
        valid = np.isfinite(natural)
        if np.any(valid):
            hull_ds, hull_df = slope_surfaces(platforms, hull_edge[valid])
            tol = 1e-6
            if np.max(natural[valid] - hull_ds) > tol or np.max(hull_df - natural[valid]) > tol:
                result.warnings.append("部分边坡到测区边缘仍未与地面相交，坡顶线/坡脚线不闭合，测区外的边坡方量未计入")
    return result


def _ring_area(ring: Sequence[XY]) -> float:
    return signed_area(np.asarray(ring, dtype=float).reshape(-1, 2))


def _region_polygons(result: CalculationResult, positive: bool) -> List[List[XY]]:
    polygons = []
    for tri in result.triangles:
        if tri.is_boundary:
            continue
        if tri.cut_polygon or tri.fill_polygon:
            polygon = tri.cut_polygon if positive else tri.fill_polygon
            if len(polygon) >= 3:
                polygons.append(polygon)
        elif (tri.volume > 0) == positive and tri.volume != 0:
            polygons.append([(p.x, p.y) for p in tri.vertex_points])
    return polygons


def _hull_samples(xy: np.ndarray, spacing: float) -> np.ndarray:
    from scipy.spatial import ConvexHull, QhullError
    if len(xy) < 3:
        return np.zeros((0, 2))
    try:
        hull = xy[ConvexHull(xy - xy.mean(axis=0)).vertices]
    except QhullError:
        return np.zeros((0, 2))
    centroid = hull.mean(axis=0)
    shrunk = centroid + (hull - centroid) * (1 - 1e-6)     # 稍向内收，保证在三角网内
    edges = np.roll(shrunk, -1, axis=0) - shrunk
    perimeter = float(np.hypot(edges[:, 0], edges[:, 1]).sum())
    hull_step = max(spacing, perimeter / 4000.0) if math.isfinite(perimeter) and perimeter > 0.0 else spacing
    return _densify_ring([tuple(p) for p in shrunk], hull_step)


def _ground_heights(ground: Sequence[SurveyPoint], xy: np.ndarray) -> np.ndarray:
    from scipy.interpolate import LinearNDInterpolator
    from scipy.spatial import QhullError

    data = np.array([(p.x, p.y, p.z) for p in ground], dtype=float)
    origin = data[:, :2].mean(axis=0)
    try:
        return LinearNDInterpolator(data[:, :2] - origin, data[:, 2])(xy - origin)
    except QhullError:
        return np.full(len(xy), np.nan, dtype=float)


def balance_platforms(ground: Sequence[SurveyPoint], platforms: Sequence[Platform], compact: float = 1.0,
                      spacing: Optional[float] = None) -> Tuple[float, SlopeResult]:
    """各平台同时升降同一高度，使放坡后挖方 = 填方 ÷ Ks'；返回 (升降量, 平衡后的结果)。"""
    from scipy.optimize import brentq

    check_platforms(platforms)
    ground_xy, ground_z = _validate_ground(ground)
    if isinstance(compact, bool):
        raise ValueError("最终可松性系数 Ks' 必须大于 0")
    try:
        compact = float(compact)
    except (TypeError, ValueError):
        raise ValueError("最终可松性系数 Ks' 必须大于 0") from None
    if not math.isfinite(compact) or compact <= 0:
        raise ValueError("最终可松性系数 Ks' 必须大于 0")
    spacing = _resolve_spacing(ground, spacing)
    heights = [p.elevation for p in platforms]
    low = float(ground_z.min()) - max(heights)
    high = float(ground_z.max()) - min(heights)
    margin = max(0.5, (high - low) * 1e-3, max(abs(low), abs(high)) * 1e-6)
    low -= margin
    high += margin
    search_spacing = spacing * 2.0

    def shifted(delta: float) -> List[Platform]:
        return [Platform(p.name, p.ring, p.elevation + delta, p.cut_ratio, p.fill_ratio) for p in platforms]

    def gap(delta: float) -> float:
        # 搜索时取样加倍稀疏且跳过平台重算与包络告警以节省时间，最后按原间距复算
        cut_run, fill_run = _slope_runs(ground, ground_xy, ground_z, shifted(delta), search_spacing)
        cut = cut_run.total_cut if cut_run is not None else 0.0
        fill = fill_run.total_fill if fill_run is not None else 0.0
        return cut - fill / compact

    g_low, g_high = gap(low), gap(high)
    if not (math.isfinite(g_low) and math.isfinite(g_high)) or g_low < 0.0 or g_high > 0.0:
        raise ValueError("在测点高程范围内找不到挖填平衡的平台高程")
    if g_low == 0.0 and g_high == 0.0:
        raise ValueError("平台与测点覆盖范围无重叠，无法求平衡高程")
    if g_low == 0.0:
        delta = low
    elif g_high == 0.0:
        delta = high
    else:
        delta_opt: Optional[float] = None
        try:
            root, info = brentq(gap, low, high, xtol=1e-4, maxiter=100, full_output=True, disp=False)
            if info.converged and math.isfinite(root):
                delta_opt = float(root)
        except ValueError:
            delta_opt = None
        if delta_opt is None:
            lo, hi = low, high
            for _ in range(60):
                if hi - lo <= 1e-4:
                    break
                mid = lo + 0.5 * (hi - lo)
                if mid <= lo or mid >= hi or not math.isfinite(mid):
                    break
                g_mid = gap(mid)
                if not math.isfinite(g_mid):
                    raise ValueError("在测点高程范围内找不到挖填平衡的平台高程")
                if g_mid == 0.0:
                    lo = hi = mid
                    break
                if g_mid > 0.0:
                    lo = mid
                else:
                    hi = mid
            delta_opt = lo + 0.5 * (hi - lo)
        delta = delta_opt
    delta = round(delta, 3)
    return delta, run_slope(ground, shifted(delta), spacing)


def export_slope_dxf(result: SlopeResult, filepath: str) -> None:
    """平台边线（带平台高程）、坡顶线、坡脚线，R12 DXF。"""
    from utils.data_handler import DataExporter
    from utils.fileio import atomic_write_text

    parts = ["0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n0\nENDSEC\n", "0\nSECTION\n2\nENTITIES\n"]
    for platform in result.platforms:
        parts.append(DataExporter._dxf_polyline("PLATFORM", platform.ring, closed=True, elevation=platform.elevation))
    for layer, segments in (("SLOPE_TOP", result.cut_line), ("SLOPE_TOE", result.fill_line)):
        for polyline in chain_segments(segments):
            if len(polyline) >= 2:
                parts.append(DataExporter._dxf_polyline(layer, polyline, closed=False))
    parts.append("0\nENDSEC\n0\nEOF\n")
    atomic_write_text(filepath, "".join(parts), encoding="utf-8", create_parents=False)
