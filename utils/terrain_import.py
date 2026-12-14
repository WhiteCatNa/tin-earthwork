"""
地形数据导入：
- DXF 地形图：高程点（POINT、带高程的块）、高程注记（数字 TEXT/MTEXT）、等高线与三维线（LWPOLYLINE/POLYLINE/SPLINE）。
  支持圆弧凸度折线化、OCS->WCS 坐标转换、TEXT 对齐点识别，按图层与类型分组由用户选择；等高线按给定间距加密取点。
- LAS 点云（1.0~1.4，未压缩）：流式分块读取、校验头字段与坐标有限性，可只取地面点（分类 2），
  按分块格网抽稀或低峰值内存保精度抽稀（adaptive thinning）。
"""
import math
import os
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from core.calculator import SurveyPoint
from utils.dxf_io import (
    PathLike,
    _as_float,
    _as_int,
    _as_int_flag,
    _flatten_2d_with_bulges,
    _iter_group_pairs,
    _ocs_point_to_wcs,
    _ocs_to_wcs_basis,
    _read_dxf_text,
    _sample_spline,
)

XYZ = Tuple[float, float, float]
_TERRAIN_ENTITIES = frozenset({
    "POINT", "INSERT", "TEXT", "MTEXT",
    "LWPOLYLINE", "POLYLINE", "VERTEX", "SEQEND", "SPLINE",
})

# LAS 1.0~1.4 各点格式最小记录长度（字节）
_LAS_MIN_RECORD_LEN: Dict[int, int] = {
    0: 20, 1: 28, 2: 26, 3: 34, 4: 57, 5: 63,
    6: 30, 7: 36, 8: 38, 9: 59, 10: 67,
}
_LAS_READ_CHUNK = 500_000
_THIN_CHUNK_THRESHOLD = 2_000_000
_THIN_CHUNK_SIZE = 1_000_000
_ADAPTIVE_EVAL_CHUNK = 250_000
_MAX_GRID_INDEX = 1 << 52   # float64 可精确表示的最大连续整数格网跨度


def _finite_float(value: Optional[str]) -> Optional[float]:
    return _as_float(value)


def _int_flag(value: Optional[str]) -> int:
    return _as_int_flag(value)


KIND_POINT = "高程点"
KIND_TEXT = "高程注记"
KIND_CONTOUR = "等高线"
KIND_LINE3D = "三维线"       # 高程逐点变化的 3D 多段线（地形特征线）
LINE_KINDS = (KIND_CONTOUR, KIND_LINE3D)
DEDUPE = 1e-3               # 平面距离小于 1 mm 视为同一点
MAX_CLOUD_POINTS = 2_000_000


@dataclass
class TerrainSource:
    """DXF 中的一组地形数据：同一图层、同一类型。"""
    layer: str
    kind: str
    points: List[XYZ] = field(default_factory=list)          # 高程点、高程注记
    lines: List[List[XYZ]] = field(default_factory=list)     # 等高线（每条为顶点序列）

    @property
    def count(self) -> int:
        return len(self.lines) if self.kind in LINE_KINDS else len(self.points)

    @property
    def description(self) -> str:
        if self.kind in LINE_KINDS:
            levels = sorted({z for line in self.lines for _, _, z in line if math.isfinite(z)})
            span = f"{levels[0]:g} ~ {levels[-1]:g} m" if levels else ""
            return f"{len(self.lines)} 条，高程 {span}"
        zs = [p[2] for p in self.points if math.isfinite(p[2])]
        return f"{len(self.points)} 个，高程 {min(zs):.3f} ~ {max(zs):.3f} m" if zs else "0 个"


NUMBER = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)$", re.ASCII)
_MTEXT_FMT_SEMI_RE = re.compile(r"\\[A-Za-z][^;\\]*;")
_MTEXT_TOGGLE_RE = re.compile(r"\\[LlOoKk]")
_TEXT_STYLE_RE = re.compile(r"%%[UuOo]")


def _text_value(raw: Optional[str]) -> Optional[float]:
    """高程注记文字 → 数值；带格式码的 MTEXT/TEXT 先去掉格式。不是纯数字时返回 None。"""
    if not raw:
        return None
    text = _MTEXT_FMT_SEMI_RE.sub("", raw)               # \fArial|b0;、\H2.5;、\pxqc; 等
    text = _MTEXT_TOGGLE_RE.sub("", text)                # \L/\l/\O/\o/\K/\k 等无分号开关
    text = _TEXT_STYLE_RE.sub("", text)                  # %%u/%%o 下划线/上划线
    text = text.replace("\\P", " ").replace("\\~", " ").replace("{", "").replace("}", "").strip()
    if not NUMBER.match(text):
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def scan_dxf_terrain(filepath: PathLike) -> List[TerrainSource]:
    """扫描 DXF 中的地形数据，按 (图层, 类型) 分组；高程为 0 的点、线不算。"""
    text = _read_dxf_text(filepath)
    groups_by_key: Dict[Tuple[str, str], TerrainSource] = {}

    def source(layer: str, kind: str) -> TerrainSource:
        key = (layer, kind)
        if key not in groups_by_key:
            groups_by_key[key] = TerrainSource(layer, kind)
        return groups_by_key[key]

    section = ""
    expect_name = False
    entity: Optional[str] = None
    groups: Dict[int, List[str]] = {}
    polyline: Optional[dict] = None
    # LWPOLYLINE 顺序顶点缓冲（避免缺失组码 20 时 XY 错位，同时保留圆弧凸度 42）
    lw_xy: List[Tuple[float, float]] = []
    lw_bulges: List[float] = []
    lw_pending_x: Optional[float] = None
    lw_pending_bulge = 0.0
    lw_vertex_ready = False
    # SPLINE 顺序控制点 / 拟合点缓冲
    sp_knots: List[float] = []
    sp_knots_ok = True
    sp_weights: List[float] = []
    sp_weights_ok = True
    sp_ctrl: List[List[Optional[float]]] = []
    sp_fit: List[List[Optional[float]]] = []

    def reset_entity_buffers():
        nonlocal lw_xy, lw_bulges, lw_pending_x, lw_pending_bulge, lw_vertex_ready
        nonlocal sp_knots, sp_knots_ok, sp_weights, sp_weights_ok, sp_ctrl, sp_fit
        lw_xy = []
        lw_bulges = []
        lw_pending_x = None
        lw_pending_bulge = 0.0
        lw_vertex_ready = False
        sp_knots = []
        sp_knots_ok = True
        sp_weights = []
        sp_weights_ok = True
        sp_ctrl = []
        sp_fit = []

    def first(code: int, default: Optional[str] = None) -> Optional[str]:
        values = groups.get(code)
        return values[0] if values else default

    def extrusion_basis():
        if not any(c in groups for c in (210, 220, 230)):
            return None
        return _ocs_to_wcs_basis((
            _finite_float(first(210)),
            _finite_float(first(220)),
            _finite_float(first(230)),
        ))

    def xyz(index: int = 0, xc: int = 10) -> Optional[XYZ]:
        try:
            x, y = _finite_float(groups[xc][index]), _finite_float(groups[xc + 10][index])
        except (KeyError, IndexError):
            return None
        zs = groups.get(xc + 20, [])
        z = _finite_float(zs[index]) if index < len(zs) else 0.0
        if x is None or y is None or z is None:
            return None
        return x, y, z

    def emit_line(layer: str, vertices: List[XYZ], closed: bool):
        if len(vertices) < 2 or not all(v[2] != 0.0 for v in vertices):
            return
        if closed and vertices[0] != vertices[-1]:
            vertices = vertices + [vertices[0]]
        kind = KIND_CONTOUR if len({round(v[2], 6) for v in vertices}) == 1 else KIND_LINE3D
        source(layer, kind).lines.append(vertices)

    def flush_polyline():
        nonlocal polyline
        if polyline is None:
            return
        flags = polyline["flags"]
        closed = bool(flags & 1)
        layer = polyline["layer"]
        if flags & 8:
            vertices = polyline["vertices"]
            emit_line(layer, vertices, closed)
        else:
            xy_pts = polyline["xy"]
            bulges = polyline["bulges"]
            elev = polyline["elevation"]
            basis = polyline["basis"]
            flat_xy = _flatten_2d_with_bulges(xy_pts, bulges, closed)
            vertices = []
            valid = True
            for ox, oy in flat_xy:
                pt = _ocs_point_to_wcs(ox, oy, elev, basis)
                if pt is None:
                    valid = False
                    break
                vertices.append(pt)
            if valid:
                emit_line(layer, vertices, closed)
        polyline = None

    def finish():
        nonlocal polyline
        if entity is None or section != "ENTITIES":
            reset_entity_buffers()
            return
        layer = (first(8, "0") or "0").strip() or "0"
        if entity == "POINT":
            point = xyz()
            if point is not None and point[2] != 0.0:
                source(layer, KIND_POINT).points.append(point)
        elif entity == "INSERT":
            point = xyz()
            if point is not None:
                wcs = _ocs_point_to_wcs(point[0], point[1], point[2], extrusion_basis())
                if wcs is not None and wcs[2] != 0.0:
                    source(layer, KIND_POINT).points.append(wcs)
        elif entity == "TEXT":
            value = _text_value(first(1, "") or "")
            if value is not None:
                halign = _int_flag(first(72, "0"))
                valign = _int_flag(first(73, "0"))
                # 非左基线对齐（且非 Aligned/Fit）时，AutoCAD 把真实坐标放在 11/21/31
                point = xyz(0, 11) if (halign in (1, 2, 4) or valign != 0) else None
                if point is None:
                    point = xyz(0, 10)
                if point is not None:
                    wcs = _ocs_point_to_wcs(point[0], point[1], point[2], extrusion_basis())
                    if wcs is not None:
                        source(layer, KIND_TEXT).points.append((wcs[0], wcs[1], value))
        elif entity == "MTEXT":
            raw = "".join(groups.get(3, [])) + (first(1, "") or "")
            value = _text_value(raw)
            point = xyz()
            if value is not None and point is not None:
                source(layer, KIND_TEXT).points.append((point[0], point[1], value))
        elif entity == "LWPOLYLINE":
            elevation = _finite_float(first(38, "0") or "0")
            if elevation is not None and len(lw_xy) >= 2:
                closed = bool(_int_flag(first(70, "0")) & 1)
                basis = extrusion_basis()
                # 仅当标高非零或存在非恒等倾斜法向量时可能得到非零高程
                if elevation != 0.0 or basis is not None:
                    flat_xy = _flatten_2d_with_bulges(lw_xy, lw_bulges, closed)
                    vertices: List[XYZ] = []
                    valid = True
                    for ox, oy in flat_xy:
                        pt = _ocs_point_to_wcs(ox, oy, elevation, basis)
                        if pt is None:
                            valid = False
                            break
                        vertices.append(pt)
                    if valid:
                        emit_line(layer, vertices, closed)
        elif entity == "POLYLINE":
            flags = _int_flag(first(70, "0"))
            polyline = None
            if not flags & (16 | 64):        # 16、64：网格面、多面网格，不是线
                raw_elev = first(30)
                if raw_elev is None or not raw_elev.strip():
                    elev: Optional[float] = 0.0
                else:
                    elev = _finite_float(raw_elev)
                if (flags & 8) or elev is not None:
                    polyline = {
                        "layer": layer,
                        "flags": flags,
                        "vertices": [],
                        "xy": [],
                        "bulges": [],
                        "elevation": 0.0 if elev is None else elev,
                        "basis": extrusion_basis(),
                    }
        elif entity == "VERTEX" and polyline is not None:
            vflags = _int_flag(first(70, "0"))
            point = xyz()
            # 16：样条框架控制点；128 且非 64：多面网格面记录
            if point is not None and not (vflags & 16) and not ((vflags & 128) and not (vflags & 64)):
                x, y, z = point
                if polyline["flags"] & 8:
                    polyline["vertices"].append((x, y, z))
                else:
                    polyline["xy"].append((x, y))
                    bulge = _finite_float(first(42))
                    polyline["bulges"].append(0.0 if bulge is None else bulge)
        elif entity == "SEQEND":
            flush_polyline()
        elif entity == "SPLINE":
            ctrl_pts = [
                (p[0], p[1], 0.0 if p[2] is None else p[2])
                for p in sp_ctrl
                if p[0] is not None and p[1] is not None and p[3] is None
            ]
            ctrl_valid = sp_knots_ok and len(ctrl_pts) == len(sp_ctrl)
            fit_pts = [
                (p[0], p[1], 0.0 if p[2] is None else p[2])
                for p in sp_fit
                if p[0] is not None and p[1] is not None and p[3] is None
            ]
            sampled = _sample_spline(
                ctrl_pts if ctrl_valid else [],
                sp_knots if ctrl_valid else [],
                sp_weights if sp_weights_ok else [],
                _as_int(first(71)),
                fit_pts,
            )
            if len(sampled) >= 2:
                closed = bool(_int_flag(first(70, "0")) & 1)
                emit_line(layer, sampled, closed)
        reset_entity_buffers()

    for code, value in _iter_group_pairs(text):
        if code == 0:
            finish()
            next_entity = value.upper()
            # 缺失 SEQEND 时，任何非 VERTEX/SEQEND 实体到达前先收尾活跃 POLYLINE
            if polyline is not None and next_entity not in ("VERTEX", "SEQEND"):
                flush_polyline()
            entity, groups = next_entity, {}
            expect_name = entity == "SECTION"
            if entity == "ENDSEC":
                section = ""
            elif entity == "EOF":
                entity = None
                break
            continue
        if code == 2 and expect_name:
            section = value.upper()
            expect_name = False
            continue
        if section != "ENTITIES" or entity not in _TERRAIN_ENTITIES:
            continue
        if entity == "LWPOLYLINE":
            if code == 10:
                lw_pending_x = _finite_float(value)
                lw_pending_bulge = 0.0
                lw_vertex_ready = False
                continue
            if code == 20:
                y_val = _finite_float(value)
                if lw_pending_x is not None and y_val is not None:
                    lw_xy.append((lw_pending_x, y_val))
                    lw_bulges.append(lw_pending_bulge)
                    lw_pending_bulge = 0.0
                    lw_vertex_ready = True
                lw_pending_x = None
                continue
            if code == 42:
                bulge = _finite_float(value)
                bulge_val = 0.0 if bulge is None else bulge
                if lw_vertex_ready and lw_bulges:
                    lw_bulges[-1] = bulge_val
                else:
                    lw_pending_bulge = bulge_val
                continue
        elif entity == "SPLINE":
            if code == 40:
                knot = _finite_float(value)
                if knot is None:
                    sp_knots_ok = False
                else:
                    sp_knots.append(knot)
                continue
            if code == 41:
                weight = _finite_float(value)
                if weight is None or weight <= 0.0:
                    sp_weights_ok = False
                else:
                    sp_weights.append(weight)
                continue
            if code == 10:
                sp_ctrl.append([_finite_float(value), None, None, None])
                continue
            if code == 20 and sp_ctrl:
                sp_ctrl[-1][1] = _finite_float(value)
                continue
            if code == 30 and sp_ctrl:
                z_val = _finite_float(value)
                if z_val is None:
                    sp_ctrl[-1][3] = 1.0
                else:
                    sp_ctrl[-1][2] = z_val
                continue
            if code == 11:
                sp_fit.append([_finite_float(value), None, None, None])
                continue
            if code == 21 and sp_fit:
                sp_fit[-1][1] = _finite_float(value)
                continue
            if code == 31 and sp_fit:
                z_val = _finite_float(value)
                if z_val is None:
                    sp_fit[-1][3] = 1.0
                else:
                    sp_fit[-1][2] = z_val
                continue
        groups.setdefault(code, []).append(value)
    finish()
    flush_polyline()
    order = {KIND_POINT: 0, KIND_TEXT: 1, KIND_CONTOUR: 2, KIND_LINE3D: 3}
    return sorted((s for s in groups_by_key.values() if s.count), key=lambda s: (order[s.kind], s.layer))


def default_selection(sources: Sequence[TerrainSource]) -> List[bool]:
    """默认选择：全部高程点和等高线；高程注记只在没有高程点时选上（注记常与高程点重复）。"""
    has_points = any(s.kind == KIND_POINT for s in sources)
    return [s.kind != KIND_TEXT or not has_points for s in sources]


def _iter_densify(line: Sequence[XYZ], spacing: float, max_parts: Optional[int] = None) -> Iterator[XYZ]:
    """流式等高线加密生成器：避免极小 spacing 在单段上一次性分配超大列表导致内存峰值爆炸。"""
    if not line:
        return
    yield line[0]
    valid_spacing = math.isfinite(spacing) and spacing > 0.0
    for (x0, y0, z0), (x1, y1, z1) in zip(line, line[1:]):
        if not (
            math.isfinite(x0) and math.isfinite(y0) and math.isfinite(z0)
            and math.isfinite(x1) and math.isfinite(y1) and math.isfinite(z1)
        ):
            continue
        dx, dy, dz = x1 - x0, y1 - y0, z1 - z0
        length = math.hypot(dx, dy)
        if valid_spacing and math.isfinite(length) and length > 0.0:
            ratio = length / spacing
            if not math.isfinite(ratio):
                if max_parts is not None:
                    raise ValueError(f"取点过多（超过 {max_parts} 个），请加大等高线取点间距")
                parts = 1
            elif max_parts is not None and ratio > max_parts:
                raise ValueError(f"取点过多（超过 {max_parts} 个），请加大等高线取点间距")
            else:
                parts = max(1, math.ceil(ratio - 1e-9))
        else:
            parts = 1
        for k in range(1, parts + 1):
            t = k / parts
            yield (x0 + t * dx, y0 + t * dy, z0 + t * dz)


def densify(line: Sequence[XYZ], spacing: float) -> List[XYZ]:
    """等高线按间距加密：保留原顶点，长于 spacing 的线段等分插点。"""
    return list(_iter_densify(line, spacing))


@dataclass
class TerrainPoints:
    points: List[SurveyPoint]
    conflicts: int = 0          # 平面位置相同而高程不同、被舍弃的点
    flat_triangles: int = 0     # 三个顶点在同一条等高线上的三角形
    triangle_count: int = 0

    @property
    def flat_ratio(self) -> float:
        return self.flat_triangles / self.triangle_count if self.triangle_count else 0.0


def build_terrain_points(sources: Sequence[TerrainSource], selected: Sequence[bool],
                         spacing: float = 5.0) -> TerrainPoints:
    """把选中的地形数据合成测点；等高线点号为 C{线号}-{序号}，其他为 G{序号}。"""
    if not any(selected):
        raise ValueError("请至少选择一组地形数据")
    if not math.isfinite(spacing) or spacing <= 0:
        raise ValueError("等高线取点间距必须大于 0")
    seen: Dict[Tuple[int, int], float] = {}
    points: List[SurveyPoint] = []
    line_of: List[int] = []           # 每个点所属等高线编号，非等高线点为 −1
    conflicts = set()

    def add(point_id: str, x: float, y: float, z: float, line: int):
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
            return
        rx, ry = x / DEDUPE, y / DEDUPE
        if not (math.isfinite(rx) and math.isfinite(ry)):
            return
        key = (round(rx), round(ry))
        if key in seen:
            if abs(seen[key] - z) > DEDUPE:
                conflicts.add(key)
            return
        if len(points) >= MAX_CLOUD_POINTS:
            raise ValueError(f"取点过多（超过 {MAX_CLOUD_POINTS} 个），请加大等高线取点间距")
        seen[key] = z
        points.append(SurveyPoint(point_id, x, y, z))
        line_of.append(line)

    counter = line_counter = 0
    for source, use in zip(sources, selected):
        if not use or source.kind in LINE_KINDS:
            continue
        for x, y, z in source.points:
            counter += 1
            add(f"G{counter}", x, y, z, -1)
    for source, use in zip(sources, selected):
        if not use or source.kind not in LINE_KINDS:
            continue
        for line in source.lines:
            line_counter += 1
            contour = line_counter if source.kind == KIND_CONTOUR else -1   # 只有等高线会产生平三角形
            for k, (x, y, z) in enumerate(_iter_densify(line, spacing, max_parts=MAX_CLOUD_POINTS), 1):
                add(f"C{line_counter}-{k}", x, y, z, contour)
    if len(points) < 3:
        raise ValueError("选中的地形数据不足 3 个点")
    if len(points) > MAX_CLOUD_POINTS:
        raise ValueError(f"取点过多（{len(points)} 个），请加大等高线取点间距")

    result = TerrainPoints(points, len(conflicts))
    if line_counter:
        from scipy.spatial import Delaunay, QhullError
        xy = np.array([(p.x, p.y) for p in points], dtype=float)
        xy_min = xy.min(axis=0)
        xy_max = xy.max(axis=0)
        shifted = xy - (xy_min + 0.5 * (xy_max - xy_min))
        if not np.isfinite(shifted).all():
            return result
        try:
            tri = Delaunay(shifted)
        except (QhullError, ValueError):
            return result
        lines = np.array(line_of)[tri.simplices]
        result.triangle_count = len(tri.simplices)
        result.flat_triangles = int(((lines[:, 0] >= 0) & (lines[:, 0] == lines[:, 1])
                                     & (lines[:, 1] == lines[:, 2])).sum())
    return result


# ---------------------------------------------------------------------------
# LAS 点云
# ---------------------------------------------------------------------------

@dataclass
class LasCloud:
    xyz: np.ndarray                   # [n, 3]
    classification: np.ndarray        # [n]
    version: str
    point_format: int

    @property
    def count(self) -> int:
        return 0 if self.xyz is None else len(self.xyz)

    @property
    def has_ground_class(self) -> bool:
        if self.classification is None or self.xyz is None:
            return False
        if len(self.classification) == 0 or len(self.classification) != len(self.xyz):
            return False
        return bool(np.any(self.classification == 2))


def _resolve_las_path(filepath: PathLike) -> Path:
    if filepath is None:
        raise ValueError("LAS 文件路径不能为空")
    raw = os.fspath(filepath)
    if isinstance(raw, bytes):
        raw = os.fsdecode(raw)
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("LAS 文件路径不能为空")
    path = Path(raw)
    if path.is_dir():
        raise ValueError(f"路径是目录而非 LAS 文件: {path}")
    return path


def read_las(filepath: PathLike) -> LasCloud:
    """流式分块读取未压缩的 LAS 1.0~1.4 点云（点格式 0~10），兼容 PathLike 并校验头字段与坐标有限性。"""
    path = _resolve_las_path(filepath)
    file_size = path.stat().st_size
    with open(path, "rb") as handle:
        header = handle.read(375)
        if len(header) < 227 or header[:4] != b"LASF":
            raise ValueError("不是 LAS 点云文件")
        major, minor = header[24], header[25]
        if major != 1 or minor > 4:
            raise ValueError(f"不支持的 LAS 版本 {major}.{minor}（仅支持 1.0~1.4）")
        header_size = struct.unpack_from("<H", header, 94)[0]
        if header_size < 227:
            raise ValueError(f"LAS 头文件长度无效（{header_size} 字节）")
        if (major, minor) >= (1, 4) and len(header) < 255:
            raise ValueError("LAS 1.4 头文件不完整")
        offset = struct.unpack_from("<I", header, 96)[0]
        if offset < header_size:
            raise ValueError(f"LAS 点数据偏移量无效（{offset} 小于头文件长度 {header_size}）")
        raw_format = header[104]
        if raw_format & 0xC0:
            raise ValueError("这是压缩的 LAZ 点云，请先用 LAStools / CloudCompare 等转为 LAS")
        point_format = raw_format & 0x3F
        if point_format > 10:
            raise ValueError(f"不支持的 LAS 点格式 {point_format}")
        record_length = struct.unpack_from("<H", header, 105)[0]
        min_record = _LAS_MIN_RECORD_LEN[point_format]
        if record_length < min_record:
            raise ValueError(
                f"LAS 点记录长度无效（点格式 {point_format} 至少 {min_record} 字节，实际 {record_length} 字节）"
            )
        legacy_count = struct.unpack_from("<I", header, 107)[0]
        if (major, minor) >= (1, 4):
            ext_count = struct.unpack_from("<Q", header, 247)[0]
            count = ext_count if ext_count > 0 else legacy_count
        else:
            count = legacy_count
        scale = struct.unpack_from("<3d", header, 131)
        origin = struct.unpack_from("<3d", header, 155)
        if not all(math.isfinite(v) and v > 0.0 for v in scale) or not all(math.isfinite(v) for v in origin):
            raise ValueError("LAS 头文件中的坐标缩放或偏移量无效")
        if count == 0:
            raise ValueError("点云中没有点")
        expected_end = offset + count * record_length
        if offset > file_size or expected_end > file_size:
            raise ValueError(f"LAS 文件不完整：期望至少 {expected_end} 字节，实际仅 {file_size} 字节")

        class_offset = 16 if point_format >= 6 else 15
        dtype = np.dtype({
            "names": ["X", "Y", "Z", "cls"],
            "formats": ["<i4", "<i4", "<i4", "u1"],
            "offsets": [0, 4, 8, class_offset],
            "itemsize": record_length,
        })

        xyz = np.empty((count, 3), dtype=np.float64)
        classification = np.empty(count, dtype=np.uint8)
        handle.seek(offset)
        pos = 0
        while pos < count:
            take = min(_LAS_READ_CHUNK, count - pos)
            need_bytes = take * record_length
            raw = handle.read(need_bytes)
            if len(raw) != need_bytes:
                raise ValueError(f"LAS 文件读取提前结束：偏移 {offset + pos * record_length} 处数据不完整")
            chunk = np.frombuffer(raw, dtype=dtype, count=take)
            end = pos + take
            xyz_slice = xyz[pos:end]
            np.multiply(chunk["X"], scale[0], out=xyz_slice[:, 0])
            xyz_slice[:, 0] += origin[0]
            np.multiply(chunk["Y"], scale[1], out=xyz_slice[:, 1])
            xyz_slice[:, 1] += origin[1]
            np.multiply(chunk["Z"], scale[2], out=xyz_slice[:, 2])
            xyz_slice[:, 2] += origin[2]
            if not np.isfinite(xyz_slice).all():
                raise ValueError("LAS 点云包含无效坐标（NaN 或 Inf）")
            if point_format < 6:
                np.bitwise_and(chunk["cls"], 0x1F, out=classification[pos:end])
            else:
                classification[pos:end] = chunk["cls"]
            pos = end
    return LasCloud(xyz, classification, f"{major}.{minor}", point_format)


THIN_LOWEST = "lowest"
THIN_CENTER = "center"
THIN_ADAPTIVE = "adaptive"      # 保精度抽稀：保证每个原始点到抽稀后三角网的高程差不超过给定值
DEFAULT_TOLERANCE = 0.05
MAX_ADAPTIVE_CANDIDATES = 2_000_000


def _as_xyz_array(xyz: Optional[np.ndarray]) -> np.ndarray:
    if xyz is None:
        return np.empty((0, 3), dtype=np.float64)
    arr = np.asarray(xyz, dtype=np.float64)
    if arr.size == 0:
        return np.empty((0, 3), dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] != 3:
        raise ValueError("点云坐标数组必须为 N×3 形状")
    return arr


def _scan_xyz_bounds(arr: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """分块校验有限性并求 XY 包围盒，避免全量 (N, 3) 布尔掩码带来的内存峰值。"""
    n = len(arr)
    xy_min = np.array([math.inf, math.inf], dtype=np.float64)
    xy_max = np.array([-math.inf, -math.inf], dtype=np.float64)
    for start in range(0, n, _LAS_READ_CHUNK):
        chunk = arr[start : start + _LAS_READ_CHUNK]
        if not np.isfinite(chunk).all():
            raise ValueError("点云包含无效坐标（NaN 或 Inf）")
        np.minimum(xy_min, chunk[:, :2].min(axis=0), out=xy_min)
        np.maximum(xy_max, chunk[:, :2].max(axis=0), out=xy_max)
    return xy_min, xy_max


def suggest_cell(xyz: Optional[np.ndarray], target: int = 50_000) -> float:
    """抽稀格网边长：使保留点数约为 target（取 0.1/0.2/0.5×10ⁿ 的整齐值）。"""
    if xyz is None:
        return 1.0
    arr = np.asarray(xyz, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] < 2 or len(arr) == 0:
        return 1.0
    xy_min = np.array([math.inf, math.inf], dtype=np.float64)
    xy_max = np.array([-math.inf, -math.inf], dtype=np.float64)
    any_finite = False
    for start in range(0, len(arr), _LAS_READ_CHUNK):
        chunk = arr[start : start + _LAS_READ_CHUNK, :2]
        finite_rows = np.isfinite(chunk).all(axis=1)
        if not finite_rows.any():
            continue
        valid = chunk if finite_rows.all() else chunk[finite_rows]
        np.minimum(xy_min, valid.min(axis=0), out=xy_min)
        np.maximum(xy_max, valid.max(axis=0), out=xy_max)
        any_finite = True
    if not any_finite:
        return 1.0
    span_x = float(xy_max[0] - xy_min[0])
    span_y = float(xy_max[1] - xy_min[1])
    if not (math.isfinite(span_x) and math.isfinite(span_y)):
        return 1.0
    denom = max(int(target), 1)
    if span_x > 0.0 and span_y > 0.0:
        area = span_x * span_y
        if not math.isfinite(area):
            raw = max(span_x, span_y) / math.sqrt(denom)
        else:
            raw = math.sqrt(max(area, 1e-6) / denom)
    else:
        max_span = max(span_x, span_y)
        if max_span <= 0.0:
            return 1.0
        raw = max_span / denom
    if not math.isfinite(raw) or raw <= 0.0:
        return 1.0
    exponent = math.floor(math.log10(raw))
    scale = 10.0 ** exponent
    for nice in (1, 2, 5, 10):
        cell = nice * scale
        if cell >= raw:
            return float(cell)
    return float(10.0 ** (exponent + 1))


def _thin_block(block: np.ndarray, base: np.ndarray, cell: float, method: str) -> np.ndarray:
    """对单个连续点块做格网抽稀，返回块内局部保留下标。"""
    fx = (block[:, 0] - base[0]) / cell
    fy = (block[:, 1] - base[1]) / cell
    cx = np.floor(fx).astype(np.int64)
    cy = np.floor(fy).astype(np.int64)
    if method == THIN_LOWEST:
        score = block[:, 2]
    else:
        # 格网内相对偏心距平方（范围 [0, 0.5]），避免大/小 cell 下 hypot 溢出或下溢
        dx = fx - cx - 0.5
        dy = fy - cy - 0.5
        score = dx * dx + dy * dy
    max_x = int(cx.max())
    max_y = int(cy.max())
    stride = max_y + 1
    if stride > 0 and max_x >= 0 and max_y >= 0 and max_x * stride + max_y < (1 << 62):
        key = cx * np.int64(stride) + cy
        order = np.lexsort((score, key))
        sorted_key = key[order]
        first = np.ones(len(order), dtype=bool)
        first[1:] = sorted_key[1:] != sorted_key[:-1]
    else:
        order = np.lexsort((score, cy, cx))
        sx, sy = cx[order], cy[order]
        first = np.ones(len(order), dtype=bool)
        first[1:] = (sx[1:] != sx[:-1]) | (sy[1:] != sy[:-1])
    return order[first]


def thin_cloud(xyz: np.ndarray, cell: float, method: str = THIN_LOWEST) -> np.ndarray:
    """格网抽稀：每格保留一个点（最低点，或离格心最近的点），返回保留点的下标。"""
    if not math.isfinite(cell) or cell <= 0:
        raise ValueError("抽稀格网边长必须大于 0")
    if method not in (THIN_LOWEST, THIN_CENTER):
        raise ValueError(f"未知的抽稀方式: {method}")

    arr = _as_xyz_array(xyz)
    n = len(arr)
    if n == 0:
        return np.zeros(0, dtype=int)
    base, xy_max = _scan_xyz_bounds(arr)
    span = xy_max - base
    if not np.isfinite(span).all():
        raise ValueError("点云坐标跨度过大，无法格网抽稀")
    grid_span = span / cell
    if not np.isfinite(grid_span).all() or float(grid_span.max()) > _MAX_GRID_INDEX:
        raise ValueError("抽稀格网边长相对点云范围过小，请加大格网边长")

    if n <= _THIN_CHUNK_THRESHOLD:
        return _thin_block(arr, base, cell, method)

    # 超大点云分块归约：先块内取优并保持原下标顺序（确保并列最值决胜与单趟完全一致），最后统一归并
    chunk_winners: List[np.ndarray] = []
    for start in range(0, n, _THIN_CHUNK_SIZE):
        block = arr[start : start + _THIN_CHUNK_SIZE]
        local_keep = _thin_block(block, base, cell, method)
        local_keep.sort()
        chunk_winners.append(local_keep + start)
    candidates = np.concatenate(chunk_winners)
    final_local = _thin_block(arr[candidates], base, cell, method)
    return candidates[final_local]


def adaptive_thin(xyz: np.ndarray, tolerance: float, max_points: int = MAX_CLOUD_POINTS,
                  rounds: int = 60) -> np.ndarray:
    """保精度抽稀（批量贪心插入）：从凸包顶点开始构网，每轮在每个三角形里加入高程差最大、且超过
    tolerance 的那个点，直到所有点到三角网的高程差都不超过 tolerance。返回保留点的下标。

    采用分块误差评估与按三角形逐块打擂台，显著降低大点云峰值内存。
    """
    from scipy.spatial import ConvexHull, Delaunay, QhullError

    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("高程容差必须大于 0")
    if max_points < 1:
        raise ValueError("最大保留点数必须大于 0")
    if rounds < 1:
        raise ValueError("最大迭代轮数必须大于 0")

    arr = _as_xyz_array(xyz)
    n = len(arr)
    if n == 0:
        return np.zeros(0, dtype=int)
    xy_min, xy_max = _scan_xyz_bounds(arr)
    if n <= 3:
        if n > max_points:
            raise ValueError(f"保精度抽稀后超过 {max_points} 个点，请加大高程容差")
        return np.arange(n)

    center_xy = xy_min + 0.5 * (xy_max - xy_min)
    xy = arr[:, :2] - center_xy
    if not np.isfinite(xy).all():
        raise ValueError("点云坐标跨度过大，无法构网")
    z = arr[:, 2]
    try:
        selected = np.zeros(n, dtype=bool)
        selected[ConvexHull(xy).vertices] = True
    except (QhullError, ValueError):
        raise ValueError("点云的点共线，无法构网") from None
    if int(selected.sum()) > max_points:
        raise ValueError(f"保精度抽稀后超过 {max_points} 个点，请加大高程容差")

    for round_idx in range(rounds):
        index = np.nonzero(selected)[0]
        try:
            tri = Delaunay(xy[index])
        except (QhullError, ValueError):
            if round_idx == 0:
                raise ValueError("点云无法构网（共线或退化）") from None
            break
        rest = np.nonzero(~selected)[0]
        if not len(rest):
            break
        n_tri = len(tri.simplices)
        if n_tri == 0:
            break
        tri_best_err = np.full(n_tri, tolerance, dtype=np.float64)
        tri_best_idx = np.full(n_tri, -1, dtype=np.intp)
        z_sel = z[index]
        simplices = tri.simplices
        transforms = tri.transform

        for start in range(0, len(rest), _ADAPTIVE_EVAL_CHUNK):
            chunk_rest = rest[start : start + _ADAPTIVE_EVAL_CHUNK]
            chunk_xy = xy[chunk_rest]
            simplex = tri.find_simplex(chunk_xy)
            inside = simplex >= 0
            if not inside.any():
                continue
            sub_rest = chunk_rest[inside]
            sub_simplex = simplex[inside]
            sub_xy = chunk_xy[inside]
            t_mat = transforms[sub_simplex]
            dx = sub_xy[:, 0] - t_mat[:, 2, 0]
            dy = sub_xy[:, 1] - t_mat[:, 2, 1]
            b0 = t_mat[:, 0, 0] * dx + t_mat[:, 0, 1] * dy
            b1 = t_mat[:, 1, 0] * dx + t_mat[:, 1, 1] * dy
            b2 = 1.0 - b0 - b1
            tri_verts = simplices[sub_simplex]
            estimate = (
                b0 * z_sel[tri_verts[:, 0]]
                + b1 * z_sel[tri_verts[:, 1]]
                + b2 * z_sel[tri_verts[:, 2]]
            )
            error = np.abs(z[sub_rest] - estimate)
            bad = error > tri_best_err[sub_simplex]
            if not bad.any():
                continue
            bad_simplex = sub_simplex[bad]
            bad_error = error[bad]
            bad_rest = sub_rest[bad]
            order = np.lexsort((-bad_error, bad_simplex))
            tri_sorted = bad_simplex[order]
            first = np.ones(len(order), dtype=bool)
            first[1:] = tri_sorted[1:] != tri_sorted[:-1]
            win_order = order[first]
            win_tri = tri_sorted[first]
            tri_best_err[win_tri] = bad_error[win_order]
            tri_best_idx[win_tri] = bad_rest[win_order]

        winners = tri_best_idx[tri_best_idx >= 0]
        if not len(winners):
            break
        selected[winners] = True
        if int(selected.sum()) > max_points:
            raise ValueError(f"保精度抽稀后超过 {max_points} 个点，请加大高程容差")
    return np.nonzero(selected)[0]


def cloud_points(cloud: LasCloud, cell: float, method: str = THIN_LOWEST, ground_only: bool = True,
                 tolerance: float = DEFAULT_TOLERANCE, prefix: str = "L") -> List[SurveyPoint]:
    """点云 → 测点：可只取地面点，再按格网抽稀或保精度抽稀。

    保精度抽稀时 cell 只用于预筛：点数超过 200 万时先按 cell 格网取最低点。
    """
    if cloud is None:
        raise ValueError("点云对象不能为空")
    xyz = _as_xyz_array(cloud.xyz)
    if ground_only and cloud.has_ground_class:
        xyz = xyz[np.asarray(cloud.classification) == 2]
    if method == THIN_ADAPTIVE:
        if len(xyz) > MAX_ADAPTIVE_CANDIDATES:
            xyz = xyz[thin_cloud(xyz, cell, THIN_LOWEST)]
            if len(xyz) > MAX_ADAPTIVE_CANDIDATES:
                raise ValueError(
                    f"预筛后仍有 {len(xyz)} 个点（超过 {MAX_ADAPTIVE_CANDIDATES}），请加大抽稀格网边长"
                )
        keep = adaptive_thin(xyz, tolerance)
    else:
        keep = thin_cloud(xyz, cell, method)
    if len(keep) > MAX_CLOUD_POINTS:
        raise ValueError(f"抽稀后仍有 {len(keep)} 个点，请加大格网边长")
    if len(keep) < 3:
        raise ValueError("抽稀后不足 3 个点")
    kept = xyz[np.sort(keep)]
    return [SurveyPoint(f"{prefix}{i}", float(x), float(y), float(z)) for i, (x, y, z) in enumerate(kept, 1)]


def points_frame(points: Sequence[SurveyPoint]) -> pd.DataFrame:
    """测点 → 预览用 DataFrame（与表格导入的列名一致，便于复用列映射显示）。"""
    return pd.DataFrame({"点号": [p.id for p in points], "X": [p.x for p in points],
                         "Y": [p.y for p in points], "Z": [p.z for p in points]})
