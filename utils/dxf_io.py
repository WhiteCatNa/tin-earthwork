"""DXF 边界与特征线读写：解析多段线（含圆弧段）、样条曲线及直线，并保留顶点高程与 OCS 坐标转换。"""
import math
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple, Union

from core.breaklines import Breakline
from utils.fileio import read_text_with_encodings

PathLike = Union[str, os.PathLike]
Vec3 = Tuple[float, float, float]
OcsBasis = Tuple[Vec3, Vec3, Vec3]

BOUNDARY_LAYER_HINTS = (
    "boundary",
    "计算边界",
    "用地边界",
    "用地界",
    "红线",
    "边界",
    "kz",
)

# 圆弧段折线化：插入的点偏离圆弧不超过该值（米），每小段圆心角不超过 ARC_MAX_STEP
ARC_SAGITTA_TOLERANCE = 0.005
ARC_MAX_STEP = math.pi / 8
# 单段弧/样条的小段数上限，只为防异常数据；半径 10 km 的整圆约需 3100 段
ARC_MAX_SEGMENTS = 4096
# 弓高小于该值（米）的弧段按直线处理
ARC_MIN_SAGITTA = 1e-6
# 弦长小于该值（米）的退化弧段按直线处理
ARC_MIN_CHORD = 1e-12
# DXF Arbitrary Axis Algorithm 阈值（1/64）
_ARB_AXIS_BOUND = 1.0 / 64.0
# 严格 ASCII 整数组码匹配，防止 "1_0" 或非 ASCII 数字被误解析
_GROUP_CODE_RE = re.compile(r"^[+-]?\d+$", re.ASCII)
# 文本内容组码保留首尾空白，避免 250 字符分块（组码 3 + 1）拼接丢空格
_PRESERVE_SPACE_CODES = frozenset({1, 3})
# SPLINE 采样安全上限
_SPLINE_MAX_DEGREE = 25
_SPLINE_MAX_DEPTH = 10


@dataclass
class DxfPolyline:
    layer: str = "0"
    closed: bool = False
    # 圆弧段/样条已折线化
    points: List[Tuple[float, float]] = field(default_factory=list)
    arc_count: int = 0
    z: List[Optional[float]] = field(default_factory=list)  # 逐点高程（3D 多段线、直线、三维样条）
    elevation: Optional[float] = None  # 2D 多段线的整体标高（LWPOLYLINE 38 组码、POLYLINE 头部 30 组码）
    is_3d: bool = False
    kind: str = "POLYLINE"

    def vertex_elevations(self) -> List[Optional[float]]:
        """每个顶点的高程；没有高程（2D 且标高为 0 或缺省）时为 None。"""
        if self.is_3d:
            values: List[Optional[float]] = []
            for value in self.z[:len(self.points)]:
                if value is None:
                    values.append(None)
                else:
                    number = float(value)
                    values.append(number if math.isfinite(number) else None)
            if len(values) < len(self.points):
                values.extend([None] * (len(self.points) - len(values)))
            return values
        if self.elevation is not None:
            elev = float(self.elevation)
            if math.isfinite(elev) and elev != 0.0:
                return [elev] * len(self.points)
        return [None] * len(self.points)


def _resolve_dxf_path(filepath: PathLike) -> Path:
    """校验 DXF 文件路径，兼容 str 与 os.PathLike。"""
    if filepath is None:
        raise ValueError("DXF 文件路径不能为空")
    raw = os.fspath(filepath)
    if isinstance(raw, bytes):
        raw = os.fsdecode(raw)
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("DXF 文件路径不能为空")
    path = Path(raw)
    if path.is_dir():
        raise ValueError(f"路径是目录而非 DXF 文件: {path}")
    return path


def _read_dxf_text(filepath: PathLike) -> str:
    """读取 ASCII DXF 文本，拦截二进制 DXF 与包含空字节的损坏文件。"""
    path = _resolve_dxf_path(filepath)
    text = read_text_with_encodings(path)
    stripped = text.lstrip("\ufeff")
    if stripped.startswith("AutoCAD Binary DXF"):
        raise ValueError("不支持二进制 DXF 文件，请在 CAD 中另存为文本格式（ASCII）DXF")
    if "\x00" in stripped:
        raise ValueError("DXF 文件包含非法二进制空字节，可能已损坏或为二进制格式")
    return stripped


def _iter_group_pairs(text: str) -> Iterable[Tuple[int, str]]:
    """逐对生成 DXF (组码, 组值)，对畸形组码单行步进自同步。"""
    if not text:
        return
    if text[0] == "\ufeff":
        text = text.lstrip("\ufeff")
    lines = text.splitlines()
    index = 0
    total = len(lines)
    while index + 1 < total:
        code_text = lines[index].strip()
        if not _GROUP_CODE_RE.match(code_text):
            index += 1
            continue
        try:
            code = int(code_text)
        except ValueError:
            index += 1
            continue
        raw_value = lines[index + 1]
        value = raw_value if code in _PRESERVE_SPACE_CODES else raw_value.strip()
        yield code, value
        index += 2


def _as_float(value: Optional[str]) -> Optional[float]:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _as_int_flag(value: Optional[str]) -> int:
    """解析 DXF 16 位无符号位标志；拒绝负数、非整数、NaN/Inf 及超大整数。"""
    if value is None:
        return 0
    text = str(value).strip()
    if not text:
        return 0
    try:
        flag = int(text)
    except ValueError:
        number = _as_float(text)
        if number is None or not number.is_integer():
            return 0
        if number < 0.0 or number > 65535.0:
            return 0
        flag = int(number)
    if flag < 0 or flag > 65535:
        return 0
    return flag


def _as_int(value: Optional[str]) -> Optional[int]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        number = _as_float(text)
        if number is None or not number.is_integer() or abs(number) > 1e12:
            return None
        return int(number)


def _ocs_to_wcs_basis(extrusion: Optional[Sequence[Optional[float]]]) -> Optional[OcsBasis]:
    """根据 DXF 挤压方向 (210, 220, 230) 用 Arbitrary Axis Algorithm 构造 OCS->WCS 基向量。

    默认方向 (0, 0, +1) 返回 None 表示恒等变换，零额外开销；畸形/退化法向量回退为恒等变换。
    """
    if not extrusion or len(extrusion) < 3:
        return None
    nx = 0.0 if extrusion[0] is None else float(extrusion[0])
    ny = 0.0 if extrusion[1] is None else float(extrusion[1])
    nz = 1.0 if extrusion[2] is None else float(extrusion[2])
    if not (math.isfinite(nx) and math.isfinite(ny) and math.isfinite(nz)):
        return None
    if nx == 0.0 and ny == 0.0 and nz > 0.0:
        return None
    length = math.hypot(nx, ny, nz)
    if not math.isfinite(length) or length <= 1e-12:
        return None
    azx, azy, azz = nx / length, ny / length, nz / length
    if abs(azx) < 1e-15 and abs(azy) < 1e-15:
        if azz > 0.0:
            return None
        return ((-1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, -1.0))
    if abs(azx) < _ARB_AXIS_BOUND and abs(azy) < _ARB_AXIS_BOUND:
        # Wy (0, 1, 0) × Az
        axx, axy, axz = azz, 0.0, -azx
    else:
        # Wz (0, 0, 1) × Az
        axx, axy, axz = -azy, azx, 0.0
    ax_len = math.hypot(axx, axy, axz)
    if not math.isfinite(ax_len) or ax_len <= 1e-12:
        return None
    axx, axy, axz = axx / ax_len, axy / ax_len, axz / ax_len
    # Ay = Az × Ax
    ayx = azy * axz - azz * axy
    ayy = azz * axx - azx * axz
    ayz = azx * axy - azy * axx
    ay_len = math.hypot(ayx, ayy, ayz)
    if not math.isfinite(ay_len) or ay_len <= 1e-12:
        return None
    ayx, ayy, ayz = ayx / ay_len, ayy / ay_len, ayz / ay_len
    return (axx, axy, axz), (ayx, ayy, ayz), (azx, azy, azz)


def _ocs_point_to_wcs(x: float, y: float, z: float, basis: Optional[OcsBasis]) -> Optional[Vec3]:
    """把单个 OCS 坐标点变换到 WCS；若结果非有限则返回 None。"""
    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
        return None
    if basis is None:
        return (x, y, z)
    ax, ay, az = basis
    wx = x * ax[0] + y * ay[0] + z * az[0]
    wy = x * ax[1] + y * ay[1] + z * az[1]
    wz = x * ax[2] + y * ay[2] + z * az[2]
    if not (math.isfinite(wx) and math.isfinite(wy) and math.isfinite(wz)):
        return None
    return (wx, wy, wz)


def _ring_points(points: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """去掉相邻重复顶点与首尾闭合重复顶点。"""
    ring: List[Tuple[float, float]] = []
    for point in points:
        if not ring or ring[-1] != point:
            ring.append(point)
    while len(ring) >= 2 and ring[0] == ring[-1]:
        ring.pop()
    return ring


def _bbox_area(points: List[Tuple[float, float]]) -> float:
    ring = _ring_points(points)
    if len(ring) < 2:
        return 0.0
    xs = [point[0] for point in ring]
    ys = [point[1] for point in ring]
    area = (max(xs) - min(xs)) * (max(ys) - min(ys))
    return area if math.isfinite(area) and area > 0.0 else 0.0


def _area_scale_delta(sweep: float, count: int) -> float:
    """返回 r'/r - 1（>= 0），避免小圆心角时 (r'/r) - 1 的有效数字抵消。

    扇形面积 r²·|θ|/2 = 两端三角形 r·r'·sinφ/2 × 2 + 中间三角形 r'²·sinφ/2 × (count − 2)，φ = |θ| / count。
    令 r'/r = 1 + δ，则 (count - 2)sinφ·δ² + 2(count - 1)sinφ·δ - count·(φ - sinφ) = 0。
    """
    angle = abs(sweep)
    if count < 2 or angle <= 0.0 or not math.isfinite(angle):
        return 0.0
    phi = angle / count
    sin_step = math.sin(phi)
    if sin_step <= 0.0 or not math.isfinite(sin_step):
        return 0.0
    if phi < 0.05:
        phi2 = phi * phi
        diff = phi * phi2 * (
            1.0 / 6.0 - phi2 * (1.0 / 120.0 - phi2 * (1.0 / 5040.0 - phi2 / 362880.0))
        )
    else:
        diff = phi - sin_step
    if diff <= 0.0 or not math.isfinite(diff):
        return 0.0
    if count == 2:
        delta = diff / sin_step
        return delta if math.isfinite(delta) and delta > 0.0 else 0.0
    a = (count - 2) * sin_step
    b_lin = 2.0 * (count - 1) * sin_step
    c_rhs = count * diff
    disc = b_lin * b_lin + 4.0 * a * c_rhs
    if disc < 0.0 or not math.isfinite(disc):
        return 0.0
    denom = b_lin + math.sqrt(disc)
    if denom <= 0.0 or not math.isfinite(denom):
        return 0.0
    delta = (2.0 * c_rhs) / denom
    return delta if math.isfinite(delta) and delta > 0.0 else 0.0


def _area_scale(sweep: float, count: int) -> float:
    """圆弧等分成 count 小段时，中间点所在同心圆与圆弧的半径比 r'/r，使折线与圆弧面积相等。"""
    return 1.0 + _area_scale_delta(sweep, count)


def _arc_points(start: Tuple[float, float], end: Tuple[float, float], bulge: float) -> List[Tuple[float, float]]:
    """带凸度线段上插入的中间点（不含两端）。凸度 = tan(圆心角 / 4)，正值为逆时针。

    中间点取在比圆弧半径略大的同心圆上，使折线围出的面积与圆弧严格相等
    （点全落在圆弧上时折线内接，面积总是偏小）；折线偏离圆弧不超过 ARC_SAGITTA_TOLERANCE。
    """
    (x1, y1), (x2, y2) = start, end
    if not (
        math.isfinite(x1)
        and math.isfinite(y1)
        and math.isfinite(x2)
        and math.isfinite(y2)
        and math.isfinite(bulge)
    ):
        return []
    dx, dy = x2 - x1, y2 - y1
    chord = math.hypot(dx, dy)
    abs_bulge = abs(bulge)
    if not math.isfinite(chord) or chord <= ARC_MIN_CHORD:
        return []
    sagitta = abs_bulge * (chord * 0.5)
    if not math.isfinite(sagitta) or sagitta < ARC_MIN_SAGITTA:
        return []

    sweep = 4.0 * math.atan(bulge)
    abs_sweep = abs(sweep)
    if abs_sweep <= 0.0 or not math.isfinite(abs_sweep):
        return []

    # 拆成 (c/4)/b + (c/4)*b 避免极大/极小凸度下中间量溢出
    quarter_chord = chord * 0.25
    r_signed = quarter_chord / bulge + quarter_chord * bulge
    radius = abs(r_signed)
    if not math.isfinite(radius) or radius <= 0.0 or not math.isfinite(radius * 2.0):
        return []

    # 先按内接折线的弓高定小段数；用 (d/2)/R 避免 2*R 溢出及大半径时 1 - d/R 舍入成 1
    step = ARC_MAX_STEP
    if radius > ARC_SAGITTA_TOLERANCE:
        half_ratio = (ARC_SAGITTA_TOLERANCE * 0.5) / radius
        if half_ratio > 0.0 and math.isfinite(half_ratio):
            step = min(step, 4.0 * math.asin(math.sqrt(min(1.0, half_ratio))))
    if step <= 0.0 or abs_sweep >= step * ARC_MAX_SEGMENTS:
        count = ARC_MAX_SEGMENTS
    else:
        count = max(2, math.ceil(abs_sweep / step))

    # 小段数很少时中间点外移较多，再加密到向外也不超限；使用无抵消的 scale_delta
    scale_delta = _area_scale_delta(sweep, count)
    while radius * scale_delta > ARC_SAGITTA_TOLERANCE and count < ARC_MAX_SEGMENTS:
        count += 1
        scale_delta = _area_scale_delta(sweep, count)

    # 在弦中点局部坐标系 (u, n) 下采样，避免极大半径（极小凸度）时大数相减造成有效数字抵消
    mx, my = x1 + dx * 0.5, y1 + dy * 0.5
    ux, uy = dx / chord, dy / chord
    nx, ny = -uy, ux
    scale = 1.0 + scale_delta
    points: List[Tuple[float, float]] = []
    for index in range(1, count):
        t = index / count
        alpha = sweep * (t - 0.5)
        u_pos = r_signed * scale * math.sin(alpha)
        n_pos = r_signed * (
            -2.0 * math.sin(sweep * t * 0.5) * math.sin(sweep * (1.0 - t) * 0.5)
            - scale_delta * math.cos(alpha)
        )
        px = mx + u_pos * ux + n_pos * nx
        py = my + u_pos * uy + n_pos * ny
        if not (math.isfinite(px) and math.isfinite(py)):
            return []
        points.append((px, py))
    return points


def _flatten_2d_with_bulges(
    xy_points: Sequence[Tuple[float, float]],
    bulges: Sequence[float],
    closed: bool,
) -> List[Tuple[float, float]]:
    """把 OCS 2D 折线中的圆弧段（组码 42）折线化，供地形与设计面导入复用。"""
    if not xy_points:
        return []
    if not any(bulges):
        return list(xy_points)
    flattened: List[Tuple[float, float]] = []
    count = len(xy_points)
    for index, vertex in enumerate(xy_points):
        flattened.append(vertex)
        if index + 1 < count:
            following = xy_points[index + 1]
        elif closed and count >= 2:
            following = xy_points[0]
        else:
            break
        bulge = bulges[index] if index < len(bulges) else 0.0
        inserted = _arc_points(vertex, following, bulge)
        if inserted:
            flattened.extend(inserted)
    return flattened


def _flatten_arcs(polyline: DxfPolyline, bulges: List[float]) -> None:
    """把带凸度的线段换成折线。末点的凸度只在多段线闭合时生效（管回到首点的那一段）。"""
    vertices = polyline.points
    if not vertices:
        return
    elevations = list(polyline.z) if len(polyline.z) == len(vertices) else [None] * len(vertices)
    flattened: List[Tuple[float, float]] = []
    flattened_z: List[Optional[float]] = []
    for index, vertex in enumerate(vertices):
        flattened.append(vertex)
        flattened_z.append(elevations[index])
        if index + 1 < len(vertices):
            following = vertices[index + 1]
        elif polyline.closed and len(vertices) >= 2:
            following = vertices[0]
        else:
            break
        bulge = bulges[index] if index < len(bulges) else 0.0
        inserted = _arc_points(vertex, following, bulge)
        if inserted:
            polyline.arc_count += 1
            flattened.extend(inserted)
            start_z, end_z = elevations[index], elevations[(index + 1) % len(vertices)]
            flattened_z.extend(
                start_z + (end_z - start_z) * step / (len(inserted) + 1)
                if start_z is not None and end_z is not None else None
                for step in range(1, len(inserted) + 1)
            )
    polyline.points = flattened
    polyline.z = flattened_z


def _point_to_segment_distance_xy(point: Vec3, start: Vec3, end: Vec3) -> float:
    """XY 平面上点到线段的距离（用于样条自适应细分判定）。"""
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    seg_sq = dx * dx + dy * dy
    px = point[0] - start[0]
    py = point[1] - start[1]
    if seg_sq <= 1e-24:
        return math.hypot(px, py)
    t = max(0.0, min(1.0, (px * dx + py * dy) / seg_sq))
    return math.hypot(px - t * dx, py - t * dy)


def _de_boor_eval(
    u: float,
    degree: int,
    knots: Sequence[float],
    ctrl: Sequence[Tuple[float, ...]],
) -> Optional[Tuple[float, ...]]:
    """Cox-de Boor 递推求值，支持三维 B-Spline（3 元组）与有理 NURBS 齐次坐标（4 元组）。"""
    n = len(ctrl)
    # 定位节点区间 k ∈ [degree, n - 1] 满足 knots[k] <= u <= knots[k + 1] 且 knots[k] < knots[k + 1]
    span = -1
    if u >= knots[n]:
        for k in range(n - 1, degree - 1, -1):
            if knots[k] < knots[k + 1]:
                span = k
                break
    else:
        lo, hi = degree, n - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if u < knots[mid]:
                hi = mid - 1
            elif u >= knots[mid + 1]:
                lo = mid + 1
            else:
                span = mid
                break
    if span < degree or span >= n:
        return None
    dim = len(ctrl[0])
    d = [list(ctrl[span - degree + j]) for j in range(degree + 1)]
    for r in range(1, degree + 1):
        for j in range(degree, r - 1, -1):
            left = knots[j + span - degree]
            right = knots[j + 1 + span - r]
            denom = right - left
            alpha = 0.0 if denom == 0.0 else (u - left) / denom
            one_minus = 1.0 - alpha
            prev = d[j - 1]
            curr = d[j]
            for c in range(dim):
                curr[c] = one_minus * prev[c] + alpha * curr[c]
    result = tuple(d[degree])
    if not all(math.isfinite(v) for v in result):
        return None
    return result


def _sample_spline(
    control_points: Sequence[Vec3],
    knots: Sequence[float],
    weights: Sequence[float],
    degree: Optional[int],
    fit_points: Sequence[Vec3],
    *,
    tolerance: float = ARC_SAGITTA_TOLERANCE,
    max_points: int = ARC_MAX_SEGMENTS,
) -> List[Vec3]:
    """将 DXF SPLINE（B-Spline / 有理 NURBS）自适应离散为三维折线；节点/控制点畸形时回退拟合点。"""
    n = len(control_points)
    valid_bspline = (
        degree is not None
        and 1 <= degree <= _SPLINE_MAX_DEGREE
        and n >= degree + 1
        and len(knots) == n + degree + 1
        and all(math.isfinite(k) for k in knots)
        and all(knots[i] <= knots[i + 1] for i in range(len(knots) - 1))
    )
    if not valid_bspline:
        return [pt for pt in fit_points if all(math.isfinite(v) for v in pt)] if len(fit_points) >= 2 else []

    u_start = knots[degree]
    u_end = knots[n]
    if not (math.isfinite(u_start) and math.isfinite(u_end) and u_end > u_start):
        return [pt for pt in fit_points if all(math.isfinite(v) for v in pt)] if len(fit_points) >= 2 else []

    use_rational = False
    if weights:
        if len(weights) == n and all(math.isfinite(w) and w > 0.0 for w in weights):
            use_rational = any(abs(w - 1.0) > 1e-12 for w in weights)
        else:
            return [pt for pt in fit_points if all(math.isfinite(v) for v in pt)] if len(fit_points) >= 2 else []

    if use_rational:
        ctrl: List[Tuple[float, ...]] = [
            (x * w, y * w, z * w, w) for (x, y, z), w in zip(control_points, weights)
        ]
    else:
        ctrl = list(control_points)

    def eval_point(u: float) -> Optional[Vec3]:
        raw = _de_boor_eval(u, degree, knots, ctrl)
        if raw is None:
            return None
        if use_rational:
            w = raw[3]
            if not math.isfinite(w) or abs(w) <= 1e-15:
                return None
            pt = (raw[0] / w, raw[1] / w, raw[2] / w)
            return pt if all(math.isfinite(v) for v in pt) else None
        return (raw[0], raw[1], raw[2])

    # 收集定义域内的非退化节点区间
    breaks: List[float] = [u_start]
    for k in knots[degree + 1 : n + 1]:
        if k > breaks[-1]:
            breaks.append(k)
    if breaks[-1] < u_end:
        breaks.append(u_end)
    if len(breaks) < 2:
        return []

    if degree == 1:
        # 线性样条：节点断点即折点
        out: List[Vec3] = []
        for u in breaks:
            pt = eval_point(u)
            if pt is None:
                return []
            if not out or out[-1] != pt:
                out.append(pt)
        return out

    # 每个节点区间先粗分，再按弓高容差自适应二分细分，并受 max_points / 深度双保险约束
    span_count = len(breaks) - 1
    if span_count >= max_points:
        denom = max(max_points - 1, 1)
        params = [u_start + (u_end - u_start) * i / denom for i in range(max_points)]
    else:
        initial_sub = 1 if span_count >= max_points // 2 else (2 if span_count >= 128 else 4)
        params = [breaks[0]]
        for a, b in zip(breaks, breaks[1:]):
            for step in range(1, initial_sub + 1):
                params.append(a + (b - a) * step / initial_sub)

    first_pt = eval_point(params[0])
    if first_pt is None:
        return []
    sampled: List[Vec3] = [first_pt]
    stack: List[Tuple[float, Vec3, float, Vec3, int]] = []
    initial_pts: List[Vec3] = [first_pt]
    for u in params[1:]:
        pt = eval_point(u)
        if pt is None:
            return []
        initial_pts.append(pt)

    # 反序入栈以便深度优先按参数递增顺序输出
    for idx in range(len(params) - 2, -1, -1):
        stack.append((params[idx], initial_pts[idx], params[idx + 1], initial_pts[idx + 1], 0))

    while stack:
        ua, pa, ub, pb, depth = stack.pop()
        if depth < _SPLINE_MAX_DEPTH and len(sampled) + len(stack) + 1 < max_points:
            umid = ua + (ub - ua) * 0.5
            if ua < umid < ub:
                pmid = eval_point(umid)
                if pmid is not None:
                    dev = _point_to_segment_distance_xy(pmid, pa, pb)
                    if dev > tolerance:
                        stack.append((umid, pmid, ub, pb, depth + 1))
                        stack.append((ua, pa, umid, pmid, depth + 1))
                        continue
        if sampled[-1] != pb:
            sampled.append(pb)
    return sampled


def _apply_ocs_to_polyline(polyline: DxfPolyline, extrusion: Optional[Sequence[Optional[float]]]) -> bool:
    """把 2D LWPOLYLINE / 2D POLYLINE 从 OCS 转换到 WCS；返回是否有效。"""
    basis = _ocs_to_wcs_basis(extrusion)
    if basis is None:
        return bool(polyline.points)
    elev = 0.0 if polyline.elevation is None else float(polyline.elevation)
    if not math.isfinite(elev):
        elev = 0.0
    wcs_xy: List[Tuple[float, float]] = []
    wcs_z: List[Optional[float]] = []
    has_elev = polyline.elevation is not None
    for ox, oy in polyline.points:
        pt = _ocs_point_to_wcs(ox, oy, elev, basis)
        if pt is None:
            return False
        wcs_xy.append((pt[0], pt[1]))
        wcs_z.append(pt[2])
    polyline.points = wcs_xy
    # 判断挤压方向是否让 Z 随点变化（倾斜平面 vs 纯镜像 (0,0,-1)）
    unique_z = {round(z, 9) for z in wcs_z if z is not None}
    if len(unique_z) > 1:
        polyline.is_3d = True
        polyline.z = wcs_z
        polyline.elevation = None
    else:
        const_z = wcs_z[0] if wcs_z else None
        if const_z is not None and abs(const_z) <= 1e-12:
            const_z = 0.0
        polyline.elevation = const_z if (has_elev or (const_z is not None and const_z != 0.0)) else None
        polyline.z = [None] * len(wcs_xy)
    return bool(polyline.points)


def parse_dxf_polylines(filepath: PathLike) -> List[DxfPolyline]:
    """解析 DXF 多段线、样条曲线与 LINE，保留高程、OCS->WCS 转换并把圆弧段折线化（仅解析 ENTITIES 段）。"""
    text = _read_dxf_text(filepath)
    polylines: List[DxfPolyline] = []
    current: Optional[DxfPolyline] = None
    bulges: List[float] = []          # 与 current.points 一一对应
    extrusion: List[Optional[float]] = [None, None, None]
    in_polyline = False
    skip_polyline = False             # 跳过 3D 网格面 / 多面网格 POLYLINE（标志 16 / 64）
    collect_xy = False
    pending_x: Optional[float] = None
    pending_z: Optional[float] = None
    pending_bulge = 0.0               # LWPOLYLINE 凸度先于 20 出现时暂存
    vertex_has_point = False          # 当前顶点的坐标是否已读到
    # POLYLINE 的 VERTEX 缓存（允许 10/20/30/42/70 任意顺序出现）
    in_vertex = False
    vx: Optional[float] = None
    vy: Optional[float] = None
    vz: Optional[float] = None
    vbulge = 0.0
    vflags = 0
    # LINE 缓存
    line_coords: Dict[int, float] = {}
    line_bad_coord = False
    # SPLINE 缓存
    spline_degree: Optional[int] = None
    spline_knots: List[float] = []
    spline_knots_ok = True
    spline_weights: List[float] = []
    spline_weights_ok = True
    spline_ctrl: List[List[Optional[float]]] = []
    spline_fit: List[List[Optional[float]]] = []

    seen_section = False
    section: Optional[str] = None
    expect_section_name = False

    def flush_vertex():
        nonlocal in_vertex, vx, vy, vz, vbulge, vflags
        if not in_vertex:
            return
        if current is not None and in_polyline and not skip_polyline:
            # 跳过样条框架控制点（16）与多面网格面记录（128 且非 64）
            if not (vflags & 16) and not ((vflags & 128) and not (vflags & 64)):
                if vflags & 32:
                    current.is_3d = True
                if vx is not None and vy is not None:
                    current.points.append((vx, vy))
                    current.z.append(vz)
                    bulges.append(vbulge)
        in_vertex = False
        vx = vy = vz = None
        vbulge = 0.0
        vflags = 0

    def finish_current():
        nonlocal current, bulges, extrusion, in_polyline, skip_polyline, collect_xy
        nonlocal pending_x, pending_z, pending_bulge, vertex_has_point, line_coords, line_bad_coord
        nonlocal spline_degree, spline_knots, spline_knots_ok, spline_weights, spline_weights_ok
        nonlocal spline_ctrl, spline_fit
        flush_vertex()
        if current is not None and not skip_polyline:
            if current.kind == "LINE":
                if not line_bad_coord and all(code in line_coords for code in (10, 20, 11, 21)):
                    current.points = [
                        (line_coords[10], line_coords[20]),
                        (line_coords[11], line_coords[21]),
                    ]
                    current.z = [line_coords.get(30), line_coords.get(31)]
                    if any(current.z):
                        current.is_3d = True
                    polylines.append(current)
            elif current.kind == "SPLINE":
                ctrl_pts = [
                    (p[0], p[1], 0.0 if p[2] is None else p[2])
                    for p in spline_ctrl
                    if p[0] is not None and p[1] is not None and p[3] is None
                ]
                ctrl_valid = spline_knots_ok and len(ctrl_pts) == len(spline_ctrl)
                fit_pts = [
                    (p[0], p[1], 0.0 if p[2] is None else p[2])
                    for p in spline_fit
                    if p[0] is not None and p[1] is not None and p[3] is None
                ]
                sampled = _sample_spline(
                    ctrl_pts if ctrl_valid else [],
                    spline_knots if ctrl_valid else [],
                    spline_weights if spline_weights_ok else [],
                    spline_degree,
                    fit_pts,
                )
                if len(sampled) >= 2:
                    current.points = [(x, y) for x, y, _ in sampled]
                    zs = [z for _, _, z in sampled]
                    if any(z != 0.0 for z in zs):
                        if len({round(z, 9) for z in zs}) == 1:
                            current.elevation = zs[0]
                            current.z = [None] * len(sampled)
                        else:
                            current.is_3d = True
                            current.z = zs
                    else:
                        current.z = [None] * len(sampled)
                    polylines.append(current)
            elif current.points:
                if any(bulges):
                    _flatten_arcs(current, bulges)
                if current.is_3d or _apply_ocs_to_polyline(current, extrusion):
                    polylines.append(current)
        current = None
        bulges = []
        extrusion = [None, None, None]
        in_polyline = False
        skip_polyline = False
        collect_xy = False
        pending_x = pending_z = None
        pending_bulge = 0.0
        vertex_has_point = False
        line_coords = {}
        line_bad_coord = False
        spline_degree = None
        spline_knots = []
        spline_knots_ok = True
        spline_weights = []
        spline_weights_ok = True
        spline_ctrl = []
        spline_fit = []

    for code, value in _iter_group_pairs(text):
        if code == 0:
            expect_section_name = False
            entity = value.upper()
            if entity == "SECTION":
                finish_current()
                seen_section = True
                section = ""
                expect_section_name = True
                continue
            if entity == "ENDSEC":
                finish_current()
                section = None
                continue
            if entity == "EOF":
                finish_current()
                break
            if seen_section and section != "ENTITIES":
                continue

            if entity == "LWPOLYLINE":
                finish_current()
                current = DxfPolyline(kind="LWPOLYLINE")
                collect_xy = True
            elif entity == "LINE":
                finish_current()
                current = DxfPolyline(kind="LINE")
                collect_xy = True
            elif entity == "SPLINE":
                finish_current()
                current = DxfPolyline(kind="SPLINE")
            elif entity == "POLYLINE":
                finish_current()
                current = DxfPolyline()
                in_polyline = True
                collect_xy = False
            elif entity == "VERTEX":
                flush_vertex()
                if current is None or not in_polyline:
                    finish_current()
                    current = DxfPolyline()
                    in_polyline = True
                in_vertex = True
                collect_xy = True
            elif entity == "SEQEND":
                finish_current()
            else:
                # 任何非 VERTEX 实体都终止当前实体（包括缺失 SEQEND 的 POLYLINE）
                finish_current()
            continue

        if code == 2 and expect_section_name:
            section = value.upper()
            expect_section_name = False
            continue
        if seen_section and section != "ENTITIES":
            continue
        if current is None:
            continue

        if code == 8:
            layer_name = value.strip()
            if layer_name and (not in_polyline or not current.layer or current.layer == "0"):
                current.layer = layer_name
        elif current.kind == "LINE":
            if code in (10, 20, 30, 11, 21, 31):
                number = _as_float(value)
                if number is not None:
                    line_coords[code] = number
                else:
                    line_bad_coord = True
                    line_coords.pop(code, None)
        elif current.kind == "SPLINE":
            if code == 70:
                flags = _as_int_flag(value)
                if flags & 1:
                    current.closed = True
            elif code == 71:
                spline_degree = _as_int(value)
            elif code == 40:
                knot = _as_float(value)
                if knot is None:
                    spline_knots_ok = False
                else:
                    spline_knots.append(knot)
            elif code == 41:
                weight = _as_float(value)
                if weight is None or weight <= 0.0:
                    spline_weights_ok = False
                else:
                    spline_weights.append(weight)
            elif code == 10:
                # [x, y, z, invalid_marker]
                spline_ctrl.append([_as_float(value), None, None, None])
            elif code == 20 and spline_ctrl:
                spline_ctrl[-1][1] = _as_float(value)
            elif code == 30 and spline_ctrl:
                z_val = _as_float(value)
                if z_val is None:
                    spline_ctrl[-1][3] = 1.0
                else:
                    spline_ctrl[-1][2] = z_val
            elif code == 11:
                spline_fit.append([_as_float(value), None, None, None])
            elif code == 21 and spline_fit:
                spline_fit[-1][1] = _as_float(value)
            elif code == 31 and spline_fit:
                z_val = _as_float(value)
                if z_val is None:
                    spline_fit[-1][3] = 1.0
                else:
                    spline_fit[-1][2] = z_val
        elif in_polyline and in_vertex:
            if skip_polyline:
                continue
            if code == 70:
                vflags = _as_int_flag(value)
            elif code == 10:
                vx = _as_float(value)
            elif code == 20:
                vy = _as_float(value)
            elif code == 30:
                vz = _as_float(value)
            elif code == 42:
                bulge = _as_float(value)
                vbulge = 0.0 if bulge is None else bulge
        elif in_polyline:
            # POLYLINE 头部属性
            if code == 70:
                flags = _as_int_flag(value)
                if flags & (16 | 64):
                    skip_polyline = True
                if flags & 1:
                    current.closed = True
                if flags & 8:
                    current.is_3d = True
            elif code == 30:
                current.elevation = _as_float(value)
            elif code == 210:
                extrusion[0] = _as_float(value)
            elif code == 220:
                extrusion[1] = _as_float(value)
            elif code == 230:
                extrusion[2] = _as_float(value)
        elif current.kind == "LWPOLYLINE":
            if code == 70:
                if _as_int_flag(value) & 1:
                    current.closed = True
            elif code == 10:
                # LWPOLYLINE 的每个 10 开始一个新顶点
                pending_x = _as_float(value)
                pending_bulge = 0.0
                pending_z = None
                vertex_has_point = False
            elif code == 20:
                y_value = _as_float(value)
                if pending_x is not None and y_value is not None:
                    current.points.append((pending_x, y_value))
                    current.z.append(pending_z)
                    bulges.append(pending_bulge)
                    pending_z = None
                    pending_bulge = 0.0
                    vertex_has_point = True
                pending_x = None
            elif code == 42:
                bulge = _as_float(value)
                if bulge is None:
                    bulge = 0.0
                if vertex_has_point and bulges:
                    bulges[-1] = bulge
                else:
                    pending_bulge = bulge
            elif code == 38:
                current.elevation = _as_float(value)
            elif code == 210:
                extrusion[0] = _as_float(value)
            elif code == 220:
                extrusion[1] = _as_float(value)
            elif code == 230:
                extrusion[2] = _as_float(value)

    finish_current()
    return polylines


def select_boundary_polyline(polylines: List[DxfPolyline]) -> DxfPolyline:
    """优先非退化图形与 BOUNDARY/红线等图层，其次闭合、范围最大的多段线。"""
    usable = [item for item in polylines if len(_ring_points(item.points)) >= 3]
    if not usable:
        raise ValueError("DXF 中未找到可用的计算边界（需要至少 3 个顶点的多段线）")

    def score(item: DxfPolyline) -> Tuple[int, int, int, float, int]:
        layer = (item.layer or "").lower()
        preference = 0
        for rank, hint in enumerate(BOUNDARY_LAYER_HINTS):
            if hint.lower() in layer:
                preference = 100 - rank
                break
        closed = 1 if (item.closed or (len(item.points) >= 2 and item.points[0] == item.points[-1])) else 0
        area = _bbox_area(item.points)
        non_degenerate = 1 if area > 0.0 else 0
        return (non_degenerate, preference, closed, area, len(item.points))

    return max(usable, key=score)


def import_holes_from_dxf(
    filepath: PathLike,
    boundary: Optional[List[Tuple[float, float]]] = None,
) -> List[List[Tuple[float, float]]]:
    """把 DXF 中的闭合多段线作为挖空区读入；给定计算边界时只取完整位于边界以内的。"""
    import numpy as np
    from core.geometry import normalize_ring, ring_inside_ring

    outer = normalize_ring(boundary) if boundary and len(boundary) >= 3 else None
    if outer is not None and (len(outer) < 3 or not np.isfinite(outer).all()):
        outer = None
    holes: List[List[Tuple[float, float]]] = []
    for item in parse_dxf_polylines(filepath):
        closed = item.closed or (len(item.points) >= 2 and item.points[0] == item.points[-1])
        ring = _ring_points(item.points)
        if not closed or len(ring) < 3 or _bbox_area(ring) <= 0.0:
            continue
        if outer is not None and not ring_inside_ring(np.asarray(ring, dtype=float), outer):
            continue
        holes.append(ring)
    if not holes:
        raise ValueError("DXF 中没有位于计算边界以内的闭合多段线")
    return holes


def read_boundary_from_dxf(filepath: PathLike) -> Tuple[List[Tuple[float, float]], int]:
    """从 DXF 取出一条计算边界多边形，同时返回其中折线化了几段圆弧。"""
    chosen = select_boundary_polyline(parse_dxf_polylines(filepath))
    ring = _ring_points(chosen.points)
    if len(ring) < 3:
        raise ValueError("DXF 边界顶点不足 3 个")
    return ring, chosen.arc_count


def import_boundary_from_dxf(filepath: PathLike) -> List[Tuple[float, float]]:
    """从 DXF 取出一条计算边界多边形。"""
    return read_boundary_from_dxf(filepath)[0]


def _parse_dxf_lines(text: str) -> List[DxfPolyline]:
    """LINE 实体，每条作为两点的多段线（底图显示、吸附用，仅解析 ENTITIES 段）。"""
    lines: List[DxfPolyline] = []
    current: Optional[dict] = None
    seen_section = False
    section: Optional[str] = None
    expect_section_name = False

    def finish():
        if current is not None and all(key in current for key in (10, 20, 11, 21)):
            layer = (current.get(8) or "").strip() or "0"
            lines.append(DxfPolyline(layer=layer, closed=False, kind="LINE",
                                     points=[(current[10], current[20]), (current[11], current[21])]))

    for code, value in _iter_group_pairs(text):
        if code == 0:
            expect_section_name = False
            entity = value.upper()
            finish()
            current = None
            if entity == "SECTION":
                seen_section = True
                section = ""
                expect_section_name = True
            elif entity == "ENDSEC":
                section = None
            elif entity == "EOF":
                break
            elif (not seen_section or section == "ENTITIES") and entity == "LINE":
                current = {}
        elif code == 2 and expect_section_name:
            section = value.upper()
            expect_section_name = False
        elif current is not None:
            if code == 8:
                current[8] = value
            elif code in (10, 20, 11, 21):
                number = _as_float(value)
                if number is not None:
                    current[code] = number
    finish()
    return lines


def read_dxf_backdrop(filepath: PathLike) -> List[DxfPolyline]:
    """读取 DXF 里的多段线/样条（圆弧已折线化）和直线，作为边界页的底图。块（INSERT）里的图形不读。"""
    items = [item for item in parse_dxf_polylines(filepath) if len(item.points) >= 2]
    # 保持底图原有顺序：先多段线/样条，再直线；LINE 已在统一解析器中读取，不能重复追加。
    return [item for item in items if item.kind != "LINE"] + [item for item in items if item.kind == "LINE"]


def list_dxf_layers(filepath: PathLike) -> Dict[str, int]:
    """DXF 中各图层的线条数（多段线、样条与直线），供选择特征线图层。"""
    counts = Counter((item.layer or "").strip() or "0" for item in parse_dxf_polylines(filepath) if len(item.points) >= 2)
    return dict(sorted(counts.items()))


def import_breaklines_from_dxf(filepath: PathLike, layers: Optional[Sequence[str]] = None) -> List[Breakline]:
    """把 DXF 中的多段线、样条、直线作为特征线读入；layers 为空时读取全部图层。

    3D 多段线、带高程的直线按顶点高程读入；2D 线（标高为 0 或缺省）不带高程，顶点须落在测点上。
    闭合多段线首尾相连。
    """
    wanted = None if layers is None else {str(layer).strip() or "0" for layer in layers}
    lines: List[Breakline] = []
    for item in parse_dxf_polylines(filepath):
        layer = (item.layer or "").strip() or "0"
        if wanted is not None and layer not in wanted:
            continue
        vertices = [(x, y, z) for (x, y), z in zip(item.points, item.vertex_elevations())]
        if item.closed and len(vertices) >= 3 and vertices[0][:2] != vertices[-1][:2]:
            vertices.append(vertices[0])
        if len(vertices) < 2:
            continue
        lines.append(Breakline(vertices=vertices, name=f"{layer}-{len(lines) + 1}"))
    if not lines:
        raise ValueError("DXF 所选图层中没有多段线或直线")
    return lines
