"""
设计面数据导入：从 DXF 中取出带高程的设计点，构成设计三角网。

读取 ENTITIES 段中的：
- POINT（高程点）、3DFACE（设计面三角形/四边形的顶点）、3D 网格/多面网格顶点——总是读入；
- INSERT（CASS 等软件的高程点块，经 OCS->WCS 转换后 Z 不为 0）、LINE、2D/3D 多段线（含圆弧凸度折线化
  与 OCS->WCS 转换）以及 SPLINE 采样点——Z 不为 0 时读入，可用于设计等高线、带高程的设计特征线。
平面位置相同且高程相同的点只保留一个，且至少需要 3 个平面位置不同的设计点。
"""
import math
from typing import Dict, List, Optional, Tuple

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
ROUND = 1e-3   # 判定重复点的平面、高程容差 (m)
MAX_DESIGN_POINTS = 2_000_000
_DESIGN_ENTITIES = frozenset({
    "POINT", "3DFACE", "INSERT", "LINE",
    "LWPOLYLINE", "POLYLINE", "VERTEX", "SEQEND", "SPLINE",
})


def _finite_float(value: Optional[str]) -> Optional[float]:
    return _as_float(value)


def _int_flag(value: Optional[str]) -> int:
    return _as_int_flag(value)


def _xyz(groups: Dict[int, List[str]], xc: int, index: int = 0) -> Optional[XYZ]:
    try:
        x = _finite_float(groups[xc][index])
        y = _finite_float(groups[xc + 10][index])
    except (KeyError, IndexError):
        return None
    z_values = groups.get(xc + 20, [])
    z = _finite_float(z_values[index]) if index < len(z_values) else 0.0
    if x is None or y is None or z is None:
        return None
    return x, y, z


def read_design_points(filepath: PathLike) -> List[XYZ]:
    """读取 DXF 中所有带高程的设计点（去重前），兼容 str 与 os.PathLike。"""
    text = _read_dxf_text(filepath)
    points: List[XYZ] = []
    section = ""
    expect_section_name = False
    entity: Optional[str] = None
    groups: Dict[int, List[str]] = {}
    polyline: Optional[dict] = None
    # LWPOLYLINE 顺序顶点缓冲（避免缺组码 20 时 XY 错位，同时保留圆弧凸度 42）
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

    def reset_buffers():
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

    def flush_polyline():
        nonlocal polyline
        if polyline is None:
            return
        if not polyline["is_3d"] and polyline["xy"]:
            closed = bool(polyline["flags"] & 1)
            elev = polyline["elevation"]
            basis = polyline["basis"]
            flat_xy = _flatten_2d_with_bulges(polyline["xy"], polyline["bulges"], closed)
            for ox, oy in flat_xy:
                wcs = _ocs_point_to_wcs(ox, oy, elev, basis)
                if wcs is not None and wcs[2] != 0.0:
                    points.append(wcs)
        polyline = None

    def finish():
        nonlocal polyline
        if entity is None or section != "ENTITIES":
            reset_buffers()
            return
        if entity in ("POINT", "3DFACE"):
            for code in ((10,) if entity == "POINT" else (10, 11, 12, 13)):
                point = _xyz(groups, code)
                if point is not None:
                    points.append(point)
        elif entity == "INSERT":
            point = _xyz(groups, 10)
            if point is not None:
                wcs = _ocs_point_to_wcs(point[0], point[1], point[2], extrusion_basis())
                if wcs is not None and wcs[2] != 0.0:
                    points.append(wcs)
        elif entity == "LINE":
            for code in (10, 11):
                point = _xyz(groups, code)
                if point is not None and point[2] != 0.0:
                    points.append(point)
        elif entity == "LWPOLYLINE":
            raw_elev = first(38)
            if raw_elev is None or not raw_elev.strip():
                elevation: Optional[float] = 0.0
            else:
                elevation = _finite_float(raw_elev)
            if elevation is not None and lw_xy:
                basis = extrusion_basis()
                if elevation != 0.0 or basis is not None:
                    closed = bool(_int_flag(first(70, "0")) & 1)
                    flat_xy = _flatten_2d_with_bulges(lw_xy, lw_bulges, closed)
                    for ox, oy in flat_xy:
                        wcs = _ocs_point_to_wcs(ox, oy, elevation, basis)
                        if wcs is not None and wcs[2] != 0.0:
                            points.append(wcs)
        elif entity == "POLYLINE":
            flags = _int_flag(first(70, "0"))
            is_mesh = bool(flags & (16 | 64))
            is_3d = bool(flags & (8 | 16 | 64))
            raw_elev = first(30)
            if raw_elev is None or not raw_elev.strip():
                elev: Optional[float] = 0.0
            else:
                elev = _finite_float(raw_elev)
            if is_3d or elev is not None:
                polyline = {
                    "flags": flags,
                    "is_mesh": is_mesh,
                    "is_3d": is_3d,
                    "elevation": 0.0 if elev is None else elev,
                    "basis": None if is_3d else extrusion_basis(),
                    "xy": [],
                    "bulges": [],
                }
            else:
                polyline = None
        elif entity == "VERTEX" and polyline is not None:
            vflags = _int_flag(first(70, "0"))
            # 跳过样条控制框架点（16）以及多面网格的面索引记录（128 且非 64）
            if (vflags & 16) or ((vflags & 128) and not (vflags & 64)):
                reset_buffers()
                return
            point = _xyz(groups, 10)
            if point is not None:
                x, y, z = point
                if polyline["is_3d"] or (vflags & (32 | 64)):
                    # 3D 网格/多面网格与 3DFACE 一致允许高程为 0；3D 多段线仍按非零高程读入
                    if polyline["is_mesh"] or (vflags & 64) or z != 0.0:
                        points.append((x, y, z))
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
            for pt in sampled:
                if pt[2] != 0.0:
                    points.append(pt)
        reset_buffers()

    for code, value in _iter_group_pairs(text):
        if code == 0:
            finish()
            next_entity = value.upper()
            # 缺失 SEQEND 时，任何非 VERTEX/SEQEND 实体到达前先收尾活跃 POLYLINE，防止状态泄漏
            if polyline is not None and next_entity not in ("VERTEX", "SEQEND"):
                flush_polyline()
            entity, groups = next_entity, {}
            expect_section_name = entity == "SECTION"
            if entity == "ENDSEC":
                section = ""
            elif entity == "EOF":
                entity = None
                break
            continue
        if code == 2 and expect_section_name:
            section = value.upper()
            expect_section_name = False
            continue
        if section != "ENTITIES" or entity not in _DESIGN_ENTITIES:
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
    return points


def import_design_points_from_dxf(filepath: PathLike) -> List[SurveyPoint]:
    """读入设计点（去掉重复点），点号依次为 D1、D2……，兼容 str 与 os.PathLike。"""
    unique: Dict[Tuple[int, int, int], XYZ] = {}
    unique_xy = set()
    for x, y, z in read_design_points(filepath):
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
            continue
        rx, ry, rz = x / ROUND, y / ROUND, z / ROUND
        if not (math.isfinite(rx) and math.isfinite(ry) and math.isfinite(rz)):
            continue
        ix, iy, iz = round(rx), round(ry), round(rz)
        key = (ix, iy, iz)
        if key not in unique:
            if len(unique) >= MAX_DESIGN_POINTS:
                raise ValueError(f"DXF 中设计点过多（超过 {MAX_DESIGN_POINTS} 个），请抽稀后导入")
            unique[key] = (x, y, z)
            unique_xy.add((ix, iy))
    if len(unique) < 3 or len(unique_xy) < 3:
        raise ValueError(
            "DXF 中带高程的设计点不足 3 个（至少需要 3 个平面位置不同的设计点）。"
            "设计点可以是高程点（POINT/块）、3DFACE，或标高不为 0 的设计等高线、3D 多段线"
        )
    return [SurveyPoint(f"D{i}", x, y, z) for i, (x, y, z) in enumerate(unique.values(), 1)]
