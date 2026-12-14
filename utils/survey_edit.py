"""测点列表的增删改与统一坐标平移（不改动土方体积公式）。"""
import math
import operator
from typing import List, Optional, Tuple

import numpy as np

from core.calculator import SurveyPoint


def _is_bool(value: object) -> bool:
    return isinstance(value, (bool, np.bool_))


def _validate_index(points: List[SurveyPoint], index: int) -> int:
    if _is_bool(index):
        raise IndexError("测点序号超出范围")
    try:
        idx = operator.index(index)
    except TypeError as exc:
        raise IndexError("测点序号超出范围") from exc
    if idx < 0 or idx >= len(points):
        raise IndexError("测点序号超出范围")
    return idx


def _finite_float(value: object, label: str) -> float:
    if _is_bool(value):
        raise ValueError(f"{label}必须是有限数值")
    if isinstance(value, str):
        text = value.strip()
        if not text or "_" in text:
            raise ValueError(f"{label}必须是有限数值")
        value = text
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}必须是有限数值") from exc
    if not math.isfinite(number):
        raise ValueError(f"{label}必须是有限数值")
    return number


def _finite_delta(z: float, design_z: float) -> float:
    delta = z - design_z
    if not math.isfinite(delta):
        raise ValueError("实测高程与设计高程之差超出有效数值范围")
    return delta


def _normalize_point_id(point_id: object) -> str:
    if point_id is None or _is_bool(point_id) or isinstance(point_id, (list, dict, tuple, set)):
        raise ValueError("点号不能为空")
    text = str(point_id).strip()
    if not text:
        raise ValueError("点号不能为空")
    return text


def add_survey_point(points: List[SurveyPoint], point: SurveyPoint) -> SurveyPoint:
    text = _normalize_point_id(point.id)
    new_x = _finite_float(point.x, "X坐标")
    new_y = _finite_float(point.y, "Y坐标")
    new_z = _finite_float(point.z, "实测高程")
    has_design = bool(point.has_design_z)
    new_design_z = _finite_float(point.design_z, "设计高程") if has_design else 0.0
    new_delta_z = _finite_delta(new_z, new_design_z) if has_design else 0.0

    point.id = text
    point.x = new_x
    point.y = new_y
    point.z = new_z
    point.has_design_z = has_design
    point.design_z = new_design_z
    point.delta_z = new_delta_z
    points.append(point)
    return point


def delete_survey_point_at(points: List[SurveyPoint], index: int) -> SurveyPoint:
    idx = _validate_index(points, index)
    return points.pop(idx)


def update_survey_point(
    points: List[SurveyPoint],
    index: int,
    *,
    point_id: Optional[str] = None,
    x: Optional[float] = None,
    y: Optional[float] = None,
    z: Optional[float] = None,
    design_z: Optional[float] = None,
    clear_design_z: bool = False,
) -> SurveyPoint:
    idx = _validate_index(points, index)
    point = points[idx]

    # 先完整校验所有字段再写入，避免中途抛错导致测点状态半更新
    new_id = _normalize_point_id(point_id) if point_id is not None else None
    new_x = _finite_float(x, "X坐标") if x is not None else None
    new_y = _finite_float(y, "Y坐标") if y is not None else None
    new_z = _finite_float(z, "实测高程") if z is not None else None
    new_design_z = _finite_float(design_z, "设计高程") if (not clear_design_z and design_z is not None) else None

    target_z = new_z if new_z is not None else _finite_float(point.z, "实测高程")
    if clear_design_z:
        target_has_design = False
        target_design_z = 0.0
        target_delta_z = 0.0
    elif new_design_z is not None:
        target_has_design = True
        target_design_z = new_design_z
        target_delta_z = _finite_delta(target_z, target_design_z)
    elif point.has_design_z:
        target_has_design = True
        target_design_z = _finite_float(point.design_z, "设计高程")
        target_delta_z = _finite_delta(target_z, target_design_z)
    else:
        target_has_design = False
        target_design_z = point.design_z
        target_delta_z = point.delta_z

    if new_id is not None:
        point.id = new_id
    if new_x is not None:
        point.x = new_x
    if new_y is not None:
        point.y = new_y
    if new_z is not None:
        point.z = new_z
    point.has_design_z = target_has_design
    point.design_z = target_design_z
    point.delta_z = target_delta_z
    return point


def offset_survey_data(
    points: List[SurveyPoint],
    dx: float,
    dy: float,
    dz: float,
    boundary: Optional[List[Tuple[float, float]]] = None,
) -> Optional[List[Tuple[float, float]]]:
    """把测点平移到施工坐标；若有边界则同步平移平面坐标。"""
    shift_x = _finite_float(dx, "ΔX")
    shift_y = _finite_float(dy, "ΔY")
    shift_z = _finite_float(dz, "ΔZ")

    moved_boundary: Optional[List[Tuple[float, float]]] = None
    if boundary is not None:
        moved_boundary = []
        for idx, vertex in enumerate(boundary, 1):
            if not isinstance(vertex, (tuple, list)) or len(vertex) != 2:
                raise ValueError(f"第 {idx} 个边界顶点格式无效")
            bx, by = vertex
            nx = _finite_float(bx, "边界X") + shift_x
            ny = _finite_float(by, "边界Y") + shift_y
            if not (math.isfinite(nx) and math.isfinite(ny)):
                raise ValueError("平移后的边界坐标超出有效数值范围")
            moved_boundary.append((nx, ny))

    shifted: List[Tuple[float, float, float, Optional[float], Optional[float]]] = []
    for point in points:
        nx = _finite_float(point.x, "X坐标") + shift_x
        ny = _finite_float(point.y, "Y坐标") + shift_y
        nz = _finite_float(point.z, "实测高程") + shift_z
        if not (math.isfinite(nx) and math.isfinite(ny) and math.isfinite(nz)):
            raise ValueError("平移后的测点坐标超出有效数值范围")
        ndz: Optional[float] = None
        ndelta: Optional[float] = None
        if point.has_design_z:
            ndz = _finite_float(point.design_z, "设计高程") + shift_z
            if not math.isfinite(ndz):
                raise ValueError("平移后的设计高程超出有效数值范围")
            ndelta = _finite_delta(nz, ndz)
        shifted.append((nx, ny, nz, ndz, ndelta))

    for point, (nx, ny, nz, ndz, ndelta) in zip(points, shifted):
        point.x = nx
        point.y = ny
        point.z = nz
        if ndz is not None and ndelta is not None:
            point.design_z = ndz
            point.delta_z = ndelta
    return moved_boundary


def swap_survey_xy(points: List[SurveyPoint]) -> None:
    """交换每个测点的 X、Y（测量坐标 X 为北向，与 CAD 图纸方向相反时使用）。"""
    swapped = [
        (_finite_float(point.y, "Y坐标"), _finite_float(point.x, "X坐标"))
        for point in points
    ]
    for point, (new_x, new_y) in zip(points, swapped):
        point.x = new_x
        point.y = new_y
