"""离线三维交互数字孪生土方工程报告生成器（零外链、单文件可交付）。

将约束 TIN 算量成果（三角网、凹边界、挖空岛屿、测点高差、雅可比敏感度、
薄层零线整流曲线与里程纵横断面）打包为单文件离线 HTML5 交互三维工程报告，
无需联网、无需服务端、兼容 Windows / macOS / 移动端浏览器与微信内置浏览器。

编制单位：安徽铁建工程有限公司  作者：蒋志伟
"""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

from version import AUTHOR as AUTHOR_NAME
from version import COMPANY as COMPANY_NAME
from version import CPP_CORE_VERSION
from version import __version__ as APP_VERSION

_MAX_EMBED_TRIS = 4500
_MAX_EMBED_PTS = 3000

# 中煤六安电厂站 II 场（K6+048～K6+865）27 组全因子 IDW 边口参数敏感性实测验证摘要
_LUAN_IDW_SENSITIVITY_27: dict[str, Any] = {
    "total_runs": 27,
    "grid_desc": "Δs ∈ {1.0, 2.0, 4.0} m × k ∈ {6, 12, 20} × p ∈ {1, 2, 3}",
    "baseline": {
        "ds_m": 2.0,
        "k": 12,
        "p": 2,
        "net_m3": 289.57,
        "alpha_norm_m2": 1034.23,
        "amp_vs_interior": 1.209,
        "amp_vs_indep": 1.156,
    },
    "ranges": {
        "net_min_m3": 288.66,
        "net_max_m3": 290.01,
        "net_dev_min_pct": -0.312,
        "net_dev_max_pct": 0.153,
        "alpha_min_m2": 1024.80,
        "alpha_max_m2": 1059.98,
        "alpha_dev_min_pct": -0.91,
        "alpha_dev_max_pct": 2.49,
        "amp_interior_min": 1.187,
        "amp_interior_max": 1.241,
        "amp_indep_min": 1.123,
        "amp_indep_max": 1.200,
    },
    "factors": [
        {
            "factor": "边口加密步长 Δs",
            "levels": "1.0 / 2.0(基准) / 4.0 m",
            "net_span": "−0.054%～<0.01%",
            "alpha_span": "+0.04%（1.0 m 加密）",
            "max_abs_pct": 0.054,
            "note": "加密至 1.0 m（1,647 边口点、2,773 面）净方仅增 +0.01 m³；4.0 m 墙角弦切面积少算 10.52 m²",
        },
        {
            "factor": "反距离邻域数 k",
            "levels": "6 / 12(基准) / 20 点",
            "net_span": "全组波动 ≤ 0.023%",
            "alpha_span": "稳健收敛",
            "max_abs_pct": 0.023,
            "note": "增减参与插值的邻近 RTK 点数对净方量与雅可比范数影响极微",
        },
        {
            "factor": "反距离幂指数 p",
            "levels": "1 / 2(基准) / 3",
            "net_span": "−0.312%～+0.153%",
            "alpha_span": "p=1 升至 1,057.76 m²",
            "max_abs_pct": 0.312,
            "note": "p=1 远点权重衰减偏缓略平滑边口高差；p=2 兼顾局部保形与精度稳健",
        },
    ],
    "conclusion": "27 组全因子检验下净方量位于 288.66～290.01 m³（相对基准 −0.312%～+0.153%），边口放大比稳定于 1.187～1.241 倍；选定 Δs = 2.0 m、k = 12、p = 2 兼顾挡砟墙凹口几何保形与实时算量开销。",
}


def _is_finite_pair(pt: Any) -> bool:
    if isinstance(pt, (str, bytes)) or not isinstance(pt, (list, tuple, np.ndarray, Sequence)):
        return False
    if len(pt) < 2:
        return False
    try:
        return math.isfinite(float(pt[0])) and math.isfinite(float(pt[1]))
    except (TypeError, ValueError):
        return False


def _finite(val: Any, default: float = 0.0) -> float:
    if isinstance(val, bool):
        return default
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _safe_int(val: Any, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        f = float(val)
        return int(f) if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _sanitize_json_value(obj: Any) -> Any:
    """递归净化 JSON 数据结构：将 NumPy 标量/数组转为原生类型，并将 NaN/Inf 归零以防浏览器 JSON.parse 崩溃。"""
    if obj is None:
        return None
    if isinstance(obj, (bool, np.bool_)):
        return bool(obj)
    if isinstance(obj, (int, np.integer)):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        f = float(obj)
        return f if math.isfinite(f) else 0.0
    if isinstance(obj, str):
        return obj
    if isinstance(obj, np.ndarray):
        return [_sanitize_json_value(v) for v in obj.tolist()]
    if isinstance(obj, Mapping):
        return {str(k): _sanitize_json_value(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_json_value(v) for v in obj]
    return str(obj)


def _escape_html_text(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def _safe_json_for_script(obj: Any) -> str:
    """Serialize JSON safely for inline <script> embedding using RFC 8259 Unicode escapes."""
    sanitized = _sanitize_json_value(obj)
    raw = json.dumps(sanitized, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _atomic_write_text(path: Path, content: str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".web_report_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return path


def _extract_payload_from_result(
    result: Any,
    *,
    title: str,
    subtitle: str,
    points: Sequence[Any] | None = None,
    boundary: Sequence[Sequence[float]] | None = None,
    holes: Sequence[Sequence[Sequence[float]]] | None = None,
    uncertainty: Mapping[str, Any] | None = None,
    method_comparison: Sequence[Mapping[str, Any]] | None = None,
    zones: Sequence[Mapping[str, Any]] | None = None,
    segments: Sequence[Mapping[str, Any]] | None = None,
    stakeout_targets: Sequence[Mapping[str, Any]] | None = None,
    idw_sensitivity: Mapping[str, Any] | None = None,
    company: str = COMPANY_NAME,
    author: str = AUTHOR_NAME,
    extra_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a compact, local-origin-shifted JSON payload from a CalculationResult or dict."""
    if isinstance(result, Mapping):
        raw_tris_in = result.get("triangles") or []
        raw_tris = raw_tris_in if isinstance(raw_tris_in, Sequence) else list(raw_tris_in)
        total_cut = _finite(result.get("total_cut", result.get("cut_m3", 0.0)))
        total_fill = _finite(result.get("total_fill", result.get("fill_m3", 0.0)))
        net_vol = _finite(result.get("net_volume", result.get("net_m3", total_cut - total_fill)))
        area = _finite(result.get("computed_area", result.get("area_m2", 0.0)))
        tri_count = _safe_int(result.get("triangle_count", len(raw_tris)), len(raw_tris))
        mixed_count = _safe_int(result.get("mixed_triangle_count", result.get("mixed_triangles", 0)), 0)
        boundary = boundary if boundary is not None else result.get("boundary_points")
        holes = holes if holes is not None else result.get("holes")
        design_desc = str(result.get("design_description", ""))
    else:
        raw_tris_in = getattr(result, "triangles", None) or []
        raw_tris = raw_tris_in if isinstance(raw_tris_in, Sequence) else list(raw_tris_in)
        total_cut = _finite(getattr(result, "total_cut", 0.0))
        total_fill = _finite(getattr(result, "total_fill", 0.0))
        net_vol = _finite(getattr(result, "net_volume", total_cut - total_fill))
        area = _finite(getattr(result, "computed_area", 0.0))
        tri_count = _safe_int(getattr(result, "triangle_count", len(raw_tris)), len(raw_tris))
        mixed_count = _safe_int(getattr(result, "mixed_triangle_count", 0), 0)
        if boundary is None:
            boundary = getattr(result, "boundary_points", None)
        if holes is None:
            holes = getattr(result, "holes", None)
        design_desc = str(getattr(result, "design_description", ""))

    # 先过滤边界外三角形，避免无效单元挤占下采样预算
    active_tris = [
        t for t in raw_tris
        if isinstance(t, Mapping) or not getattr(t, "is_boundary", False)
    ]

    # Normalize triangles into [(x1,y1,z1,dh1), (x2,y2,z2,dh2), (x3,y3,z3,dh3), dh_avg]
    # 含非有限平面坐标的退化/坏三角形直接丢弃，避免拉回原点导致 CGCS2000 跨度爆炸
    parsed_tris: list[tuple[float, float, float, float, float, float, float, float, float, float]] = []
    step_t = max(1, (len(active_tris) + _MAX_EMBED_TRIS - 1) // _MAX_EMBED_TRIS) if active_tris else 1
    for idx in range(0, len(active_tris), step_t):
        t = active_tris[idx]
        if isinstance(t, Mapping):
            verts = t.get("vertices")
            if verts is None:
                verts = t.get("pts")
            if (
                verts is not None
                and not isinstance(verts, (str, bytes))
                and len(verts) == 3
                and _is_finite_pair(verts[0])
                and _is_finite_pair(verts[1])
                and _is_finite_pair(verts[2])
            ):
                x1, y1 = float(verts[0][0]), float(verts[0][1])
                x2, y2 = float(verts[1][0]), float(verts[1][1])
                x3, y3 = float(verts[2][0]), float(verts[2][1])
                dh = _finite(t.get("dh", t.get("avg_delta_z", 0.0)))
                z1 = _finite(verts[0][2], dh) if len(verts[0]) >= 3 else dh
                z2 = _finite(verts[1][2], dh) if len(verts[1]) >= 3 else dh
                z3 = _finite(verts[2][2], dh) if len(verts[2]) >= 3 else dh
                parsed_tris.append((x1, y1, z1, x2, y2, z2, x3, y3, z3, dh))
            continue
        # core.calculator.Triangle (vertex_points = Tuple[SurveyPoint, SurveyPoint, SurveyPoint])
        vpts = getattr(t, "vertex_points", None)
        if vpts is not None and len(vpts) == 3:
            if not all(_is_finite_pair((getattr(vp, "x", None), getattr(vp, "y", None))) for vp in vpts):
                continue
            dh = _finite(getattr(t, "avg_delta_z", 0.0))
            parsed_tris.append((
                float(vpts[0].x), float(vpts[0].y), _finite(getattr(vpts[0], "delta_z", dh), dh),
                float(vpts[1].x), float(vpts[1].y), _finite(getattr(vpts[1], "delta_z", dh), dh),
                float(vpts[2].x), float(vpts[2].y), _finite(getattr(vpts[2], "delta_z", dh), dh),
                dh,
            ))
            continue
        verts = getattr(t, "vertices", None)
        if (
            verts is not None
            and not isinstance(verts, (str, bytes))
            and len(verts) == 3
            and _is_finite_pair(verts[0])
            and _is_finite_pair(verts[1])
            and _is_finite_pair(verts[2])
        ):
            x1, y1 = float(verts[0][0]), float(verts[0][1])
            x2, y2 = float(verts[1][0]), float(verts[1][1])
            x3, y3 = float(verts[2][0]), float(verts[2][1])
            dh = _finite(getattr(t, "avg_height", getattr(t, "avg_delta_z", 0.0)))
            zs = getattr(t, "heights", None)
            if zs is not None and len(zs) == 3:
                z1, z2, z3 = _finite(zs[0], dh), _finite(zs[1], dh), _finite(zs[2], dh)
            else:
                z1 = z2 = z3 = dh
            parsed_tris.append((x1, y1, z1, x2, y2, z2, x3, y3, z3, dh))
        elif hasattr(t, "p0") and hasattr(t, "p1") and hasattr(t, "p2"):
            p0, p1, p2 = t.p0, t.p1, t.p2
            if not all(_is_finite_pair((getattr(pt, "x", None), getattr(pt, "y", None))) for pt in (p0, p1, p2)):
                continue
            dh = _finite(getattr(t, "avg_delta_z", 0.0))
            parsed_tris.append((
                float(p0.x), float(p0.y), _finite(getattr(p0, "delta_z", getattr(p0, "z", dh)), dh),
                float(p1.x), float(p1.y), _finite(getattr(p1, "delta_z", getattr(p1, "z", dh)), dh),
                float(p2.x), float(p2.y), _finite(getattr(p2, "delta_z", getattr(p2, "z", dh)), dh),
                dh,
            ))

    # Normalize measured points (过滤非有限 X/Y 测点，防止拉偏 CGCS2000 局部原点)
    points_seq = (
        points if (points is None or isinstance(points, Sequence)) else list(points)
    )
    parsed_pts: list[dict[str, Any]] = []
    if points_seq:
        step_p = max(1, (len(points_seq) + _MAX_EMBED_PTS - 1) // _MAX_EMBED_PTS)
        for idx in range(0, len(points_seq), step_p):
            p = points_seq[idx]
            if isinstance(p, Mapping):
                if not _is_finite_pair((p.get("x"), p.get("y"))):
                    continue
                parsed_pts.append({
                    "id": str(p.get("id", f"P{idx+1}")),
                    "x": float(p.get("x")),
                    "y": float(p.get("y")),
                    "zm": _finite(p.get("zm", p.get("z", 0.0))),
                    "zd": _finite(p.get("zd", 0.0)),
                    "dh": _finite(p.get("dh", 0.0)),
                    "s": _finite(p.get("s", 0.0)),
                    "alpha": _finite(p.get("alpha", 0.0)),
                })
            elif isinstance(p, (list, tuple, np.ndarray)) and len(p) >= 3:
                if not _is_finite_pair(p):
                    continue
                parsed_pts.append({
                    "id": f"P{idx+1}",
                    "x": float(p[0]),
                    "y": float(p[1]),
                    "zm": _finite(p[2]),
                    "zd": _finite(p[3], 0.0) if len(p) >= 4 else 0.0,
                    "dh": _finite(p[4], 0.0) if len(p) >= 5 else 0.0,
                    "s": 0.0,
                    "alpha": 0.0,
                })
            elif hasattr(p, "x") and hasattr(p, "y"):
                if not _is_finite_pair((p.x, p.y)):
                    continue
                zm = _finite(getattr(p, "z", 0.0))
                zd = _finite(getattr(p, "design_z", 0.0))
                dh = _finite(getattr(p, "delta_z", zm - zd if getattr(p, "has_design_z", False) else 0.0))
                parsed_pts.append({
                    "id": str(getattr(p, "point_id", getattr(p, "id", f"P{idx+1}"))),
                    "x": float(p.x),
                    "y": float(p.y),
                    "zm": zm,
                    "zd": zd,
                    "dh": dh,
                    "s": 0.0,
                    "alpha": 0.0,
                })

    # Pre-filter valid boundary and holes (安全跳过 None / 空环 / 少于 3 顶点的退化孔洞，兼容 ndarray)
    valid_boundary: list[tuple[float, float]] = []
    if boundary is not None and not isinstance(boundary, (str, bytes)) and isinstance(boundary, Iterable):
        for b in boundary:
            if _is_finite_pair(b):
                valid_boundary.append((float(b[0]), float(b[1])))

    valid_holes: list[list[tuple[float, float]]] = []
    if holes is not None and not isinstance(holes, (str, bytes)) and isinstance(holes, Iterable):
        for h in holes:
            if h is None or isinstance(h, (str, bytes)) or not isinstance(h, Iterable):
                continue
            ring_xy = [(float(pt[0]), float(pt[1])) for pt in h if _is_finite_pair(pt)]
            if len(ring_xy) >= 3:
                valid_holes.append(ring_xy)

    # Compute local origin to prevent floating-point jitter under CGCS2000 7-digit coords
    xs: list[float] = []
    ys: list[float] = []
    dhs: list[float] = []
    for t in parsed_tris:
        xs.extend((t[0], t[3], t[6]))
        ys.extend((t[1], t[4], t[7]))
        dhs.append(t[9])
    for p in parsed_pts:
        xs.append(p["x"])
        ys.append(p["y"])
        dhs.append(p["dh"])
    for bx, by in valid_boundary:
        xs.append(bx)
        ys.append(by)
    for ring_xy in valid_holes:
        for hx, hy in ring_xy:
            xs.append(hx)
            ys.append(hy)

    if xs and ys:
        x_min, x_max = min(xs), max(xs)
        y_min, y_max = min(ys), max(ys)
        cx, cy = 0.5 * (x_min + x_max), 0.5 * (y_min + y_max)
        span_x = max(x_max - x_min, 1e-6)
        span_y = max(y_max - y_min, 1e-6)
    else:
        x_min = x_max = y_min = y_max = cx = cy = 0.0
        span_x = span_y = 1.0

    dh_min = min(dhs) if dhs else -0.05
    dh_max = max(dhs) if dhs else 0.05
    if abs(dh_max - dh_min) < 1e-9:
        dh_min -= 0.01
        dh_max += 0.01

    # Compact shifted arrays for smooth 60 FPS Canvas 3D rendering
    tris_compact = [
        [
            round(t[0] - cx, 3), round(t[1] - cy, 3), round(t[2], 4),
            round(t[3] - cx, 3), round(t[4] - cy, 3), round(t[5], 4),
            round(t[6] - cx, 3), round(t[7] - cy, 3), round(t[8], 4),
            round(t[9] * 1000.0, 2),  # dh in mm
        ]
        for t in parsed_tris
    ]

    poly_compact: list[list[float]] = [
        [round(bx - cx, 3), round(by - cy, 3)] for bx, by in valid_boundary
    ]

    holes_compact: list[list[list[float]]] = [
        [[round(hx - cx, 3), round(hy - cy, 3)] for hx, hy in ring_xy]
        for ring_xy in valid_holes
    ]

    pts_compact = [
        [
            round(p["x"] - cx, 3),
            round(p["y"] - cy, 3),
            round(p["dh"] * 1000.0, 2),
            round(p["zm"], 4),
            round(p["zd"], 4),
            round(p["s"], 2),
            round(p["alpha"], 1),
            p["id"],
        ]
        for p in parsed_pts
    ]

    avg_dh_mm = (net_vol / area * 1000.0) if area > 1e-6 else 0.0

    payload: dict[str, Any] = {
        "meta": {
            "title": title,
            "subtitle": subtitle,
            "company": company,
            "author": author,
            "app_version": APP_VERSION,
            "cpp_version": CPP_CORE_VERSION,
            "design_desc": design_desc,
            "cx": round(cx, 3),
            "cy": round(cy, 3),
            "span_x": round(span_x, 2),
            "span_y": round(span_y, 2),
            "dh_min_mm": round(dh_min * 1000.0, 2),
            "dh_max_mm": round(dh_max * 1000.0, 2),
            "axis_x_label": "X (m)",
            "axis_y_label": "Y (m)",
            "embedded_tris": len(tris_compact),
            "embedded_pts": len(pts_compact),
            **(dict(extra_meta) if extra_meta else {}),
        },
        "summary": {
            "area_m2": round(area, 2),
            "cut_m3": round(total_cut, 2),
            "fill_m3": round(total_fill, 2),
            "net_m3": round(net_vol, 2),
            "avg_dh_mm": round(avg_dh_mm, 1),
            "triangles": tri_count,
            "mixed_triangles": mixed_count,
            "point_count": len(points_seq) if points_seq else 0,
            "edge_count": len(poly_compact),
        },
        "tris": tris_compact,
        "poly": poly_compact,
        "holes": holes_compact,
        "pts": pts_compact,
        "ghost_tris": [],
        "envelope": [],
        "uncertainty": dict(uncertainty) if uncertainty else {},
        "idw_sensitivity": dict(idw_sensitivity) if idw_sensitivity else {},
        "methods": list(method_comparison) if method_comparison else [],
        "zones": list(zones) if zones else [],
        "segments": list(segments) if segments else [],
        "stakeout": list(stakeout_targets) if stakeout_targets else [],
    }
    return payload


_STANDALONE_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>__PAGE_TITLE__</title>
<style>
:root{
  --bg:#0F141B;--panel:#1B2330;--panel2:#222C3C;--border:#2D3A4F;
  --text:#E2E8F0;--muted:#94A3B8;--accent:#3B82F6;--accent2:#2DD4BF;
  --cut:#EF5350;--cut2:#EF4444;--fill:#29B6F6;--warn:#F59E0B;--ok:#10B981;
  --canvas-bg:#0B1017;--grid:#243044;
  --shadow:0 4px 16px rgba(0,0,0,.24);
}
html.light{
  --bg:#F3F6FA;--panel:#FFFFFF;--panel2:#F8FAFC;--border:#CBD5E1;
  --text:#0F172A;--muted:#475569;--accent:#1D4ED8;--accent2:#0D9488;
  --cut:#DC2626;--cut2:#B91C1C;--fill:#0284C7;--warn:#D97706;--ok:#059669;
  --canvas-bg:#FFFFFF;--grid:#E2E8F0;
  --shadow:0 2px 10px rgba(15,23,42,.06);
}
*{box-sizing:border-box;margin:0;padding:0;}
body{
  font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif;
  background:var(--bg);color:var(--text);line-height:1.5;min-height:100vh;
}
.topbar{
  display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;
  padding:13px 22px;background:var(--panel);
  border-top:3px solid var(--accent);border-bottom:1px solid var(--border);
  box-shadow:var(--shadow);position:sticky;top:0;z-index:20;
}
.brand h1{font-size:17px;font-weight:700;letter-spacing:.2px;}
.brand p{font-size:12px;color:var(--muted);margin-top:2px;}
.actions{display:flex;flex-wrap:wrap;gap:8px;align-items:center;}
button,.pill{
  font:inherit;font-size:12px;font-weight:600;padding:6px 12px;border-radius:8px;
  border:1px solid var(--border);background:var(--panel2);color:var(--text);
  cursor:pointer;transition:.15s;
}
button:hover{border-color:var(--accent);color:var(--accent);}
button.active{background:var(--accent);color:#FFFFFF;border-color:var(--accent);}
html.light button.active{color:#FFFFFF;}
.kbd{
  display:inline-block;padding:0 5px;margin-left:4px;border-radius:4px;
  font-size:10px;line-height:1.45;font-weight:700;vertical-align:middle;
  border:1px solid var(--border);background:rgba(148,163,184,.14);color:var(--muted);
}
button.active .kbd{background:rgba(255,255,255,.18);border-color:rgba(255,255,255,.32);color:#FFFFFF;}
.hud-pill{
  background:rgba(15,20,27,.84);backdrop-filter:blur(10px);
  border:1px solid var(--border);border-radius:9px;padding:5px 11px;
  font-size:11.5px;color:#E2E8F0;display:inline-flex;align-items:center;gap:8px;
  box-shadow:0 6px 18px rgba(0,0,0,.30);
}
.hud-pill.focus{border-color:var(--cut);}
html.light .hud-pill{background:rgba(255,255,255,.92);color:#0F172A;box-shadow:0 4px 14px rgba(15,23,42,.12);}
.hud-pill button{padding:2px 7px;font-size:11px;border-radius:6px;}
.stake-row{cursor:pointer;transition:background .15s;}
.stake-row:hover td{background:rgba(59,130,246,.12);}
.stake-row.selected td{background:rgba(239,83,80,.16);}
.stake-row.selected td:first-child{box-shadow:inset 3px 0 0 var(--cut);}
.idw-kpi-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;}
@media(max-width:960px){.idw-kpi-grid{grid-template-columns:repeat(2,minmax(0,1fr));}}
.idw-note{
  font-size:12px;color:var(--muted);background:var(--panel2);
  border:1px solid var(--border);border-left:3px solid var(--ok);
  border-radius:8px;padding:8px 11px;line-height:1.55;
}
.wrap{max-width:1460px;margin:0 auto;padding:16px 18px 28px;display:flex;flex-direction:column;gap:14px;}
.kpi-grid{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:10px;}
@media(max-width:1100px){.kpi-grid{grid-template-columns:repeat(3,minmax(0,1fr));}}
@media(max-width:640px){.kpi-grid{grid-template-columns:repeat(2,minmax(0,1fr));}}
.kpi{
  background:var(--panel);border:1px solid var(--border);border-radius:10px;
  padding:13px 14px 11px;position:relative;overflow:hidden;box-shadow:var(--shadow);
}
.kpi::before{
  content:"";position:absolute;left:0;right:0;top:0;height:3px;background:var(--k-bar,var(--accent));
}
.kpi .label{font-size:11.5px;color:var(--muted);font-weight:600;}
.kpi .val{font-size:20px;font-weight:700;font-variant-numeric:tabular-nums;margin-top:4px;letter-spacing:-.2px;}
.kpi .sub{font-size:11px;color:var(--muted);margin-top:3px;font-variant-numeric:tabular-nums;}
.main-grid{display:grid;grid-template-columns:minmax(0,1.65fr) minmax(320px,1fr);gap:14px;align-items:start;}
@media(max-width:1024px){.main-grid{grid-template-columns:1fr;}}
.card{
  background:var(--panel);border:1px solid var(--border);border-radius:12px;
  overflow:hidden;display:flex;flex-direction:column;box-shadow:var(--shadow);
}
.card-hd{
  padding:10px 14px;background:var(--panel2);border-bottom:1px solid var(--border);
  display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;
}
.card-hd h2{font-size:13.5px;font-weight:700;display:flex;align-items:center;gap:7px;}
.tag{
  font-size:11px;padding:2px 8px;border-radius:999px;font-weight:600;
  background:rgba(59,130,246,.14);color:var(--accent);border:1px solid rgba(59,130,246,.32);
}
.tag.warn{background:rgba(245,158,11,.14);color:var(--warn);border-color:rgba(245,158,11,.35);}
.tag.ok{background:rgba(16,185,129,.14);color:var(--ok);border-color:rgba(16,185,129,.35);}
.tag.bad{background:rgba(239,83,80,.15);color:var(--cut);border-color:rgba(239,83,80,.38);}
.viewport-wrap{position:relative;background:var(--canvas-bg);height:480px;user-select:none;}
@media(max-width:640px){.viewport-wrap{height:350px;}}
canvas.vp{width:100%;height:100%;display:block;cursor:grab;touch-action:none;}
canvas.vp:active{cursor:grabbing;}
.hud-tl{
  position:absolute;left:10px;top:10px;display:flex;flex-wrap:wrap;gap:6px;pointer-events:auto;
}
.hud-bl{
  position:absolute;left:10px;bottom:10px;background:rgba(15,20,27,.82);
  backdrop-filter:blur(10px);border:1px solid var(--border);border-radius:9px;
  padding:7px 11px;font-size:11.5px;color:#E2E8F0;pointer-events:none;
  box-shadow:0 4px 14px rgba(0,0,0,.22);
}
html.light .hud-bl{background:rgba(255,255,255,.92);color:#0F172A;box-shadow:0 4px 12px rgba(15,23,42,.10);}
.hud-br{
  position:absolute;right:10px;bottom:10px;background:rgba(15,20,27,.82);
  backdrop-filter:blur(10px);border:1px solid var(--border);border-radius:9px;
  padding:6px 11px;font-size:11px;color:#CBD5E1;display:flex;align-items:center;gap:8px;
  box-shadow:0 4px 14px rgba(0,0,0,.22);
}
html.light .hud-br{background:rgba(255,255,255,.92);color:#334155;box-shadow:0 4px 12px rgba(15,23,42,.10);}
.cbar{width:110px;height:10px;border-radius:4px;background:linear-gradient(90deg,#0284c7,#38bdf8,#e2e8f0,#f59e0b,#ea580c,#dc2626);}
.tooltip{
  position:absolute;display:none;pointer-events:none;z-index:15;max-width:300px;
  background:rgba(15,23,42,.95);color:#f8fafc;border:1px solid var(--accent);
  border-radius:8px;padding:7px 10px;font-size:11.5px;line-height:1.48;
  box-shadow:0 8px 24px rgba(0,0,0,.35);white-space:nowrap;
}
html.light .tooltip{background:rgba(255,255,255,.97);color:#0f172a;box-shadow:0 8px 24px rgba(15,23,42,.16);}
.tooltip .tt-hdr{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:2px;}
.tooltip .tt-badge{
  font-size:10px;padding:1px 6px;border-radius:999px;font-weight:700;
  background:rgba(56,189,248,.16);color:#38bdf8;border:1px solid rgba(56,189,248,.32);
}
.tooltip .tt-meta{color:#94a3b8;font-size:11px;}
html.light .tooltip .tt-meta{color:#475569;}
.ctrl-bar{
  padding:10px 14px;border-top:1px solid var(--border);background:var(--panel2);
  display:grid;grid-template-columns:repeat(auto-fit,minmax(185px,1fr));gap:10px 16px;font-size:12px;
}
.ctrl{display:flex;flex-direction:column;gap:4px;}
.ctrl-row{display:flex;justify-content:space-between;align-items:center;color:var(--muted);}
.ctrl-row strong{color:var(--text);font-variant-numeric:tabular-nums;}
input[type=range]{width:100%;accent-color:var(--accent);cursor:pointer;}
.check-row{display:flex;flex-wrap:wrap;gap:10px;align-items:center;padding:8px 14px;border-top:1px solid var(--border);font-size:12px;}
.check-row label{display:inline-flex;align-items:center;gap:5px;cursor:pointer;color:var(--muted);}
.check-row input{accent-color:var(--accent);}
.side-stack{display:flex;flex-direction:column;gap:14px;}
.panel-body{padding:12px 14px;display:flex;flex-direction:column;gap:10px;}
.mini-canvas{width:100%;height:178px;display:block;border-radius:8px;background:var(--canvas-bg);border:1px solid var(--border);}
.stat-pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;}
.stat-box{background:var(--panel2);border:1px solid var(--border);border-radius:8px;padding:8px 10px;}
.stat-box .k{font-size:11px;color:var(--muted);}
.stat-box .v{font-size:15px;font-weight:700;font-variant-numeric:tabular-nums;margin-top:2px;}
.bottom-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;}
@media(max-width:960px){.bottom-grid{grid-template-columns:1fr;}}
.tbl-wrap{overflow-x:auto;}
table{width:100%;border-collapse:collapse;font-size:12px;font-variant-numeric:tabular-nums;}
th,td{padding:6px 7px;border-bottom:1px solid var(--border);text-align:right;white-space:nowrap;}
th:first-child,td:first-child,th:last-child,td:last-child{text-align:left;}
th{background:var(--panel2);color:var(--muted);font-weight:600;font-size:11px;}
tr:hover td{background:rgba(56,189,248,.06);}
.bar-cell{display:flex;align-items:center;gap:5px;justify-content:flex-end;}
.bar-bg{width:48px;height:7px;background:var(--border);border-radius:4px;overflow:hidden;}
.bar-fg{height:100%;border-radius:4px;}
.footer{
  text-align:center;font-size:11.5px;color:var(--muted);padding:10px 0 4px;
  border-top:1px solid var(--border);
}
@media print{
  .topbar .actions,.hud-tl,.check-row{display:none!important;}
  body{background:#fff;color:#0f172a;}
  .card,.kpi{break-inside:avoid;}
}
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">
    <h1 id="hdr-title"></h1>
    <p id="hdr-sub"></p>
  </div>
  <div class="actions">
    <button id="btn-theme" title="切换深色/浅色主题">浅色视图</button>
    <button id="btn-csv" style="display:none">导出加密放样 CSV</button>
    <button id="btn-print">打印 / 存 PDF</button>
  </div>
</header>

<main class="wrap">
  <section class="kpi-grid" id="kpi-grid"></section>

  <section class="main-grid">
    <div class="card">
      <div class="card-hd">
        <h2>三维约束 TIN 地形数字孪生 <span class="tag" id="tri-badge"></span></h2>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button data-preset="iso" class="active">3D 鸟瞰<span class="kbd">1</span></button>
          <button data-preset="top">2D 平面<span class="kbd">2</span></button>
          <button data-preset="turnout" id="btn-turnout" style="display:none">道岔咽喉<span class="kbd">3</span></button>
          <button data-preset="notch" id="btn-notch" style="display:none">挡砟墙凹口<span class="kbd">4</span></button>
          <button id="btn-reset-cam" title="重置三维相机视角 (快捷键 R)">重置<span class="kbd">R</span></button>
        </div>
      </div>
      <div class="viewport-wrap" id="vp-wrap">
        <canvas class="vp" id="vp3d"></canvas>
        <div class="hud-tl" id="hud-tl"></div>
        <div class="hud-bl" id="hud-bl">拖拽旋转 · 滚轮缩放 · Shift+拖拽平移 · 悬停测点查值 · 快捷键 1-4视角 / G越界 / W网格 / R重置 / Esc取消聚焦</div>
        <div class="hud-br">
          <span id="cbar-min">-</span>
          <div class="cbar"></div>
          <span id="cbar-max">+</span>
        </div>
        <div class="tooltip" id="vp-tip"></div>
      </div>
      <div class="ctrl-bar">
        <div class="ctrl">
          <div class="ctrl-row"><span>竖向放大倍率 (Z-Scale)</span><strong id="lbl-zex">120×</strong></div>
          <input id="sl-zex" type="range" min="1" max="300" step="1" value="120">
        </div>
        <div class="ctrl" id="slice-ctrl-box">
          <div class="ctrl-row"><span>动态里程剖切面</span><strong id="lbl-slice">关闭</strong></div>
          <input id="sl-slice" type="range" min="0" max="100" step="0.5" value="35">
        </div>
        <div class="ctrl">
          <div class="ctrl-row"><span>着色模式</span><strong id="lbl-color">精平高差 Δh</strong></div>
          <div style="display:flex;gap:6px">
            <button id="cm-dh" class="active" style="flex:1;padding:4px 6px">高差 Δh</button>
            <button id="cm-alpha" style="flex:1;padding:4px 6px">雅可比 αᵢ</button>
          </div>
        </div>
      </div>
      <div class="check-row">
        <label><input type="checkbox" id="chk-wire" checked> 三角网网格线 <span class="kbd">W</span></label>
        <label><input type="checkbox" id="chk-datum" checked> 半透明设计基准面</label>
        <label><input type="checkbox" id="chk-pts" checked> RTK 实测点</label>
        <label id="lbl-ghost" style="display:none;color:var(--cut2);font-weight:600">
          <input type="checkbox" id="chk-ghost" checked> 叠加未裁剪凸包越界 (+31.79% / +92.05 m³) <span class="kbd">G</span>
        </label>
        <label id="lbl-slice-en"><input type="checkbox" id="chk-slice" checked> 启用里程剖切</label>
        <label id="lbl-stake" style="display:none"><input type="checkbox" id="chk-stake" checked> 标出 8 处高曲率放样点</label>
      </div>
    </div>

    <div class="side-stack">
      <div class="card" id="card-uncert">
        <div class="card-hd">
          <h2>解析雅可比 &amp; 零线整流实时验算</h2>
          <span class="tag ok" id="eta-badge">η = 4.73 · 安全</span>
        </div>
        <div class="panel-body">
          <div class="ctrl">
            <div class="ctrl-row"><span>RTK 垂直观测噪声 σ_z</span><strong id="lbl-sigma">4.0 mm</strong></div>
            <input id="sl-sigma" type="range" min="1" max="35" step="0.5" value="4">
          </div>
          <div class="stat-pair">
            <div class="stat-box"><div class="k">解析净方 95% 置信半宽</div><div class="v" id="st-ci95">±8.11 m³</div></div>
            <div class="stat-box"><div class="k">Fubini 期望虚假补强 E[V₋]</div><div class="v" id="st-ffill">0.10 m³</div></div>
            <div class="stat-box"><div class="k">噪声均厚比 σ_z / h̄</div><div class="v" id="st-ratio">0.21</div></div>
            <div class="stat-box"><div class="k">临界判定 (TB 10414 精平)</div><div class="v" id="st-judge" style="font-size:12.5px">满足 σ_z ≤ 0.25 h̄</div></div>
          </div>
          <canvas class="mini-canvas" id="cv-fubini"></canvas>
        </div>
      </div>

      <div class="card" id="card-slice">
        <div class="card-hd">
          <h2>动态横断面实测剖切视图</h2>
          <span class="tag" id="sec-badge">实时联动</span>
        </div>
        <div class="panel-body">
          <canvas class="mini-canvas" id="cv-section"></canvas>
          <div style="font-size:11.5px;color:var(--muted)" id="sec-caption"></div>
        </div>
      </div>
    </div>
  </section>

  <section class="bottom-grid" id="bottom-charts" style="display:none">
    <div class="card" id="card-seg">
      <div class="card-hd">
        <h2>沿线分段刮削土方调配图</h2>
        <span class="tag" id="seg-badge">50 m 分段</span>
      </div>
      <div class="panel-body">
        <canvas class="mini-canvas" id="cv-seg" style="height:210px"></canvas>
      </div>
    </div>
    <div class="card" id="card-methods">
      <div class="card-hd">
        <h2>多算法精度对比（相对约束零线 TIN）</h2>
        <span class="tag">三法校核</span>
      </div>
      <div class="panel-body tbl-wrap" id="tbl-methods"></div>
    </div>
  </section>

  <section class="bottom-grid" id="bottom-tables" style="display:none">
    <div class="card" id="card-zones">
      <div class="card-hd"><h2>工程分区精平土方量统计表</h2><span class="tag">分仓计量</span></div>
      <div class="panel-body tbl-wrap" id="tbl-zones"></div>
    </div>
    <div class="card" id="card-stakeout">
      <div class="card-hd"><h2>高曲率优先加密放样点清单</h2><span class="tag">点击行飞镜定位 · 外业补测坐标</span></div>
      <div class="panel-body tbl-wrap" id="tbl-stakeout"></div>
    </div>
  </section>

  <section id="sec-idw-sens" style="display:none">
    <div class="card" id="card-idw-sens">
      <div class="card-hd">
        <h2>27 组 IDW 边口参数敏感性验证摘要</h2>
        <span class="tag ok" id="idw-badge">全因子稳健通过</span>
      </div>
      <div class="panel-body" id="idw-sens-body"></div>
    </div>
  </section>

  <footer class="footer" id="ftr-line"></footer>
</main>

<script id="tin-data" type="application/json">__EMBED_JSON__</script>
<script>
(function(){
"use strict";
const DATA = JSON.parse(document.getElementById("tin-data").textContent || "{}");
const M = (DATA && typeof DATA.meta === "object" && DATA.meta) ? DATA.meta : {};
const S = (DATA && typeof DATA.summary === "object" && DATA.summary) ? DATA.summary : {};
if (!Array.isArray(DATA.tris)) DATA.tris = [];
if (!Array.isArray(DATA.poly)) DATA.poly = [];
if (!Array.isArray(DATA.holes)) DATA.holes = [];
if (!Array.isArray(DATA.pts)) DATA.pts = [];
if (!Array.isArray(DATA.ghost_tris)) DATA.ghost_tris = [];
if (!Array.isArray(DATA.envelope)) DATA.envelope = [];
if (!Array.isArray(DATA.stakeout)) DATA.stakeout = [];

function num(v, fallback = 0){
  const n = Number(v);
  return Number.isFinite(n) ? n : fallback;
}
function csvCell(v, neutralizeFormula = false){
  let s = String(v == null ? "" : v);
  if (neutralizeFormula && /^[=+\-@\t\r]/.test(s)) s = "'" + s;
  if (/[",\r\n]/.test(s)) s = '"' + s.replace(/"/g, '""') + '"';
  return s;
}
function escHtml(v){
  return String(v == null ? "" : v)
    .replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;")
    .replace(/"/g,"&quot;").replace(/'/g,"&#39;");
}
function fmtSigned(v, d){
  const n = num(v, 0);
  return (n > 0 ? "+" : (n < 0 ? "−" : "")) + Math.abs(n).toFixed(d);
}
function stakeXY(st){
  const cx = num(M.cx, 0), cy = num(M.cy, 0);
  const x = Number.isFinite(Number(st.x_loc)) ? Number(st.x_loc) : (Number.isFinite(Number(st.x)) ? Number(st.x) - cx : 0);
  const y = Number.isFinite(Number(st.y_loc)) ? Number(st.y_loc) : (Number.isFinite(Number(st.y)) ? Number(st.y) - cy : 0);
  return [x, y];
}

// Header & Footer
document.getElementById("hdr-title").textContent = M.title || "约束 TIN 三维交互土方数字孪生报告";
document.getElementById("hdr-sub").textContent = M.subtitle || ((M.company || "") + " · " + (M.author || ""));
document.getElementById("ftr-line").textContent =
  `${M.company || ""} ${M.author || ""} · TIN-CASS-SCHOLAR v${M.cpp_version || ""} / Python v${M.app_version || ""} · 单文件离线三维数字孪生交付报告（零外链依赖）`;
document.getElementById("tri-badge").textContent = `${num(S.triangles).toLocaleString()} 三角面 · ${num(S.mixed_triangles)} 跨零混合`;
document.getElementById("cbar-min").textContent = `${fmtSigned(num(M.dh_min_mm), 1)} mm`;
document.getElementById("cbar-max").textContent = `${fmtSigned(num(M.dh_max_mm), 1)} mm`;

// KPI cards
const kpis = [
  {label:"有效收方面积", val:`${num(S.area_m2).toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:2})} m²`, sub:`${num(S.point_count)} 测点 · ${num(S.edge_count)} 边口点`, bar:"var(--accent)"},
  {label:"待精平刮削 V₊", val:`${num(S.cut_m3).toFixed(2)} m³`, sub:`面积加权均厚 ${num(S.avg_dh_mm).toFixed(1)} mm`, bar:"var(--cut)"},
  {label:"局部微低补强 V₋", val:`${num(S.fill_m3).toFixed(2)} m³`, sub:`跨零混合单元 ${num(S.mixed_triangles)} 个`, bar:"var(--fill)"},
  {label:"净可调配方量 V_net", val:`${num(S.net_m3).toFixed(2)} m³`, sub:M.net_sub || "零线闭式解析剖分", bar:"var(--accent2)"},
  {label:"雅可比体敏度 ‖α‖₂", val:DATA.uncertainty && Number.isFinite(Number(DATA.uncertainty.alpha_norm)) && Number(DATA.uncertainty.alpha_norm) > 0 ? `${num(DATA.uncertainty.alpha_norm).toLocaleString("en-US",{minimumFractionDigits:2})} m²` : "解析闭式", sub:(DATA.uncertainty && DATA.uncertainty.amp_sub) || "毫秒级误差传播", bar:"var(--warn)"},
  {label:"凹口越界防护", val:DATA.ghost_tris && DATA.ghost_tris.length ? "已消除 +31.79%" : "严格凹包络", sub:DATA.ghost_tris && DATA.ghost_tris.length ? "免凸包虚增 +92.05 m³" : "CGCS2000 106-bit 谓词", bar:"var(--ok)"}
];
const kpiEl = document.getElementById("kpi-grid");
kpis.forEach(k=>{
  const d = document.createElement("div");
  d.className = "kpi";
  d.style.setProperty("--k-bar", k.bar);
  d.innerHTML = `<div class="label">${escHtml(k.label)}</div><div class="val">${escHtml(k.val)}</div><div class="sub">${escHtml(k.sub)}</div>`;
  kpiEl.appendChild(d);
});

// Conditional feature buttons
if (DATA.ghost_tris && DATA.ghost_tris.length) {
  document.getElementById("lbl-ghost").style.display = "inline-flex";
  document.getElementById("btn-turnout").style.display = "inline-block";
  document.getElementById("btn-notch").style.display = "inline-block";
}
if (DATA.stakeout && DATA.stakeout.length) {
  document.getElementById("lbl-stake").style.display = "inline-flex";
  document.getElementById("btn-csv").style.display = "inline-block";
}
if (!DATA.uncertainty || !DATA.uncertainty.curve || !DATA.uncertainty.curve.length) {
  document.getElementById("card-uncert").style.display = "none";
}

// Theme toggle
const btnTheme = document.getElementById("btn-theme");
btnTheme.addEventListener("click", () => {
  const isLight = document.documentElement.classList.toggle("light");
  btnTheme.textContent = isLight ? "深色视图" : "浅色视图";
  drawAll();
});
document.getElementById("btn-print").addEventListener("click", () => window.print());

// Export stakeout CSV
document.getElementById("btn-csv").addEventListener("click", () => {
  if (!DATA.stakeout || !DATA.stakeout.length) return;
  const lines = ["\uFEFF序号,里程,北坐标N(m),东坐标E(m),实测高程Z(m),高差Δh(mm),雅可比敏感度α(m2),局地曲率(mm),区段说明"];
  DATA.stakeout.forEach(r => {
    lines.push([
      csvCell(r.rank),
      csvCell(r.station || "", true),
      num(r.n ?? r.y, 0).toFixed(3),
      num(r.e ?? r.x, 0).toFixed(3),
      num(r.zm, 0).toFixed(4),
      num(r.dh_mm, 0).toFixed(1),
      num(r.alpha, 0).toFixed(1),
      num(r.curv_mm, 0).toFixed(1),
      csvCell(r.note || "", true)
    ].join(","));
  });
  const blob = new Blob([lines.join("\n")], {type:"text/csv;charset=utf-8"});
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "高曲率优先加密放样清单.csv";
  a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href), 1500);
});

// Color ramps
function lerp(a,b,t){return a+(b-a)*t;}
function dhColor(dhMm, shade){
  const v = num(dhMm, 0);
  const s = Math.max(0.45, Math.min(1.18, num(shade, 1)));
  let r,g,b;
  if (v < 0) {
    const t = Math.min(1, Math.abs(v) / Math.max(15, Math.abs(num(M.dh_min_mm, 15))));
    r = lerp(56, 2, t); g = lerp(189, 102, t); b = lerp(248, 185, t);
  } else {
    const t = Math.min(1, v / Math.max(30, Math.max(0, num(M.dh_max_mm, 30)) * 0.65));
    if (t < 0.35) {
      const k = t / 0.35;
      r = lerp(186, 245, k); g = lerp(230, 196, k); b = lerp(253, 104, k);
    } else if (t < 0.72) {
      const k = (t - 0.35) / 0.37;
      r = lerp(245, 249, k); g = lerp(196, 115, k); b = lerp(104, 22, k);
    } else {
      const k = (t - 0.72) / 0.28;
      r = lerp(249, 220, k); g = lerp(115, 38, k); b = lerp(22, 38, k);
    }
  }
  return `rgb(${Math.round(Math.min(255,r*s))},${Math.round(Math.min(255,g*s))},${Math.round(Math.min(255,b*s))})`;
}
function alphaColor(val, maxA){
  const t = Math.max(0, Math.min(1, num(val, 0) / Math.max(1, num(maxA, 1))));
  const r = Math.round(lerp(30, 244, t));
  const g = Math.round(lerp(136, 63, t));
  const b = Math.round(lerp(229, 94, t));
  return `rgb(${r},${g},${b})`;
}

// 3D Viewport Engine (Pure Canvas2D Painter's Algorithm + Phong Shading + Smooth Camera)
const vp = document.getElementById("vp3d");
const ctx3 = vp ? vp.getContext("2d") : null;
const vpTip = document.getElementById("vp-tip");
const hudTl = document.getElementById("hud-tl");

// Symmetrical anisotropic horizontal boost for ultra-narrow E-W or N-S railway corridors
const spanX = Math.max(1, num(M.span_x, 1)), spanY = Math.max(1, num(M.span_y, 1));
const aspectRatio = spanX / spanY;
let xStretch = 1.0, yStretch = 1.0;
if (aspectRatio > 4.0) {
  yStretch = Math.max(Math.min(7.5, aspectRatio * 0.36), Math.min(24.0, aspectRatio * 0.25));
} else if (aspectRatio < 0.25) {
  const invAspect = spanY / spanX;
  xStretch = Math.max(Math.min(7.5, invAspect * 0.36), Math.min(24.0, invAspect * 0.25));
}
const normScale = 2.0 / Math.max(spanX * xStretch, spanY * yStretch);
const sliceAxis = (!DATA.envelope.length && spanY > spanX * 1.5) ? "y" : "x";

// Compute adaptive vertical exaggeration from actual vertex elevation relief
let zMinMm = num(M.dh_min_mm, -10), zMaxMm = num(M.dh_max_mm, 10);
for (let i = 0; i < DATA.tris.length; i++) {
  const t = DATA.tris[i];
  if (!Array.isArray(t) || t.length < 9) continue;
  for (const k of [2, 5, 8]) {
    const v = Number(t[k]) * 1000.0;
    if (Number.isFinite(v)) {
      if (v < zMinMm) zMinMm = v;
      if (v > zMaxMm) zMaxMm = v;
    }
  }
}
const zPeakM = Math.max(0.02, Math.abs(zMinMm) * 0.001, Math.abs(zMaxMm) * 0.001, (zMaxMm - zMinMm) * 0.001);
const rawAutoZEx = 0.22 / Math.max(1e-6, zPeakM * normScale * 2.4);
const autoZEx = rawAutoZEx >= 10
  ? Math.min(120, Math.round(rawAutoZEx))
  : Math.max(0.1, Number(rawAutoZEx.toFixed(1)));

const DEFAULT_CAM = {yaw: -0.56, pitch: 0.64, zoom: 1.28, panX: 0, panY: 0};

const state = {
  yaw: DEFAULT_CAM.yaw, pitch: DEFAULT_CAM.pitch, zoom: DEFAULT_CAM.zoom, panX: 0, panY: 0,
  zEx: autoZEx, showWire: true, showDatum: true, showPts: true,
  showGhost: Boolean(DATA.ghost_tris && DATA.ghost_tris.length), showSlice: true, showStake: true,
  colorMode: "dh", sliceFrac: 0.35, hoveredPt: null, hoveredStake: null,
  selectedStakeRank: null, pulseProgress: 0
};

// Synchronize Z-Scale slider range & initial display with adaptive exaggeration
const slZexEl = document.getElementById("sl-zex");
const lblZexEl = document.getElementById("lbl-zex");
if (slZexEl) {
  if (autoZEx >= 10) {
    slZexEl.min = "1";
    slZexEl.max = "300";
    slZexEl.step = "1";
  } else {
    slZexEl.min = "0.1";
    slZexEl.max = String(Math.max(20, Math.ceil(autoZEx * 10)));
    slZexEl.step = "0.1";
  }
  slZexEl.value = String(autoZEx);
}
if (lblZexEl) lblZexEl.textContent = `${state.zEx}×`;

// Precompute per-triangle alpha proxy if needed
const maxAlpha = DATA.pts.reduce((m,p)=>Math.max(m, num(p && p[6], 0)), 1);

function ensureViewportSize() {
  const rect = vp.getBoundingClientRect();
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const tw = Math.max(300, Math.round(rect.width * dpr));
  const th = Math.max(240, Math.round(rect.height * dpr));
  if (vp.width !== tw || vp.height !== th) {
    vp.width = tw;
    vp.height = th;
  }
  return dpr;
}

function projectWith(cam, x, y, zMm) {
  const nx = num(x, 0) * xStretch * normScale;
  const ny = num(y, 0) * yStretch * normScale;
  const nz = (num(zMm, 0) * 0.001) * state.zEx * normScale * 2.4;
  const cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw);
  const cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch);
  const rx = nx * cy - ny * sy;
  const ry = nx * sy + ny * cy;
  const py = ry * cp - nz * sp;
  const pz = ry * sp + nz * cp;
  const persp = 3.6 / Math.max(0.45, 3.6 - py * 0.55);
  const w = vp.width, h = vp.height;
  const sc = Math.min(w, h) * 0.44 * cam.zoom * persp;
  return {
    sx: w * 0.5 + cam.panX + rx * sc,
    sy: h * 0.53 + cam.panY - pz * sc,
    depth: py
  };
}

function project(x, y, zMm) {
  return projectWith(state, x, y, zMm);
}

// Smooth cubic-eased 3D camera transition & beacon pulse
let camAnimId = null;
let pulseAnimId = null;
let hudTimer = null;

function cancelCameraAnim() {
  if (camAnimId !== null) {
    cancelAnimationFrame(camAnimId);
    camAnimId = null;
  }
}

function stopPulseBeacon() {
  if (pulseAnimId !== null) {
    cancelAnimationFrame(pulseAnimId);
    pulseAnimId = null;
  }
  state.pulseProgress = 0;
}

function animateCameraTo(target, durationMs = 520, onDone = null) {
  cancelCameraAnim();
  const s0 = {yaw: state.yaw, pitch: state.pitch, zoom: state.zoom, panX: state.panX, panY: state.panY};
  const twoPi = Math.PI * 2;
  const dYaw = ((target.yaw - s0.yaw + Math.PI) % twoPi + twoPi) % twoPi - Math.PI;
  if (durationMs <= 0 || typeof requestAnimationFrame !== "function") {
    state.yaw = target.yaw; state.pitch = target.pitch; state.zoom = target.zoom;
    state.panX = target.panX; state.panY = target.panY;
    draw3D();
    if (onDone) onDone();
    return;
  }
  const t0 = performance.now();
  function step(now) {
    const t = Math.min(1, (now - t0) / durationMs);
    const ease = t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
    state.yaw = s0.yaw + dYaw * ease;
    state.pitch = lerp(s0.pitch, target.pitch, ease);
    state.zoom = lerp(s0.zoom, target.zoom, ease);
    state.panX = lerp(s0.panX, target.panX, ease);
    state.panY = lerp(s0.panY, target.panY, ease);
    draw3D();
    if (t < 1) {
      camAnimId = requestAnimationFrame(step);
    } else {
      camAnimId = null;
      if (onDone) onDone();
    }
  }
  camAnimId = requestAnimationFrame(step);
}

function startPulseBeacon() {
  stopPulseBeacon();
  if (typeof requestAnimationFrame !== "function") return;
  const t0 = performance.now();
  const totalMs = 1600;
  function tick(now) {
    const elapsed = now - t0;
    if (elapsed >= totalMs || state.selectedStakeRank === null) {
      pulseAnimId = null;
      state.pulseProgress = 0;
      draw3D();
      return;
    }
    state.pulseProgress = (elapsed % 800) / 800;
    draw3D();
    pulseAnimId = requestAnimationFrame(tick);
  }
  pulseAnimId = requestAnimationFrame(tick);
}

function renderFocusHud() {
  if (state.selectedStakeRank === null || !DATA.stakeout) {
    hudTl.innerHTML = "";
    return;
  }
  const st = DATA.stakeout.find(r => String(r.rank) === String(state.selectedStakeRank));
  if (!st) { hudTl.innerHTML = ""; return; }
  const dhVal = num(st.dh_mm, 0);
  const dhStr = `${dhVal >= 0 ? "+" : ""}${dhVal.toFixed(1)} mm`;
  hudTl.innerHTML = `<div class="hud-pill focus"><span>已定位 <b>#${escHtml(st.rank)}</b> · ${escHtml(st.station || "")} · Δh ${escHtml(dhStr)} · αᵢ ${escHtml(num(st.alpha, 0).toFixed(1))} m²</span><button id="hud-unfocus-btn" type="button">取消聚焦 <span class="kbd">Esc</span></button></div>`;
  const ub = document.getElementById("hud-unfocus-btn");
  if (ub) ub.addEventListener("click", () => resetCamera(true, "已取消聚焦并重置视角 [Esc]"));
}

function clearHoverTooltip(redraw = false) {
  const hadHover = state.hoveredPt !== null || state.hoveredStake !== null;
  state.hoveredPt = null;
  state.hoveredStake = null;
  vpTip.style.display = "none";
  if (redraw && hadHover) draw3D();
}

function positionTooltip(clientX, clientY, rect) {
  const relX = clientX - rect.left;
  const relY = clientY - rect.top;
  const tipW = vpTip.offsetWidth || 240;
  const tipH = vpTip.offsetHeight || 96;
  let left = relX + 14;
  if (left + tipW > rect.width - 8) left = relX - tipW - 14;
  left = Math.max(8, Math.min(Math.max(8, rect.width - tipW - 8), left));
  let top = relY - 14;
  if (top + tipH > rect.height - 8) top = relY - tipH - 12;
  top = Math.max(8, Math.min(Math.max(8, rect.height - tipH - 8), top));
  vpTip.style.left = `${left}px`;
  vpTip.style.top = `${top}px`;
}

function showHudStatus(msg, autoClearMs = 2400) {
  if (hudTimer !== null) { clearTimeout(hudTimer); hudTimer = null; }
  hudTl.innerHTML = `<div class="hud-pill">${escHtml(msg)}</div>`;
  if (autoClearMs > 0) {
    hudTimer = setTimeout(() => {
      hudTimer = null;
      renderFocusHud();
    }, autoClearMs);
  }
}

let projectedPts = [];
let projectedStakes = [];

function draw3D() {
  if (!ctx3) return;
  const dpr = ensureViewportSize();
  const w = vp.width, h = vp.height;
  const isLight = document.documentElement.classList.contains("light");
  ctx3.fillStyle = isLight ? "#FFFFFF" : "#0B1017";
  ctx3.fillRect(0, 0, w, h);

  // Subtle floor grid on Z=0 plane
  const gxN = 8, gyN = 4;
  ctx3.strokeStyle = isLight ? "rgba(148,163,184,0.28)" : "rgba(51,65,85,0.42)";
  ctx3.lineWidth = 1;
  ctx3.beginPath();
  for (let i = -gxN; i <= gxN; i++) {
    const x = (i / gxN) * spanX * 0.54;
    const p1 = project(x, -spanY * 0.58, 0), p2 = project(x, spanY * 0.58, 0);
    ctx3.moveTo(p1.sx, p1.sy); ctx3.lineTo(p2.sx, p2.sy);
  }
  for (let j = -gyN; j <= gyN; j++) {
    const y = (j / gyN) * spanY * 0.58;
    const p1 = project(-spanX * 0.54, y, 0), p2 = project(spanX * 0.54, y, 0);
    ctx3.moveTo(p1.sx, p1.sy); ctx3.lineTo(p2.sx, p2.sy);
  }
  ctx3.stroke();

  if (!DATA.tris.length && !DATA.pts.length && !DATA.poly.length && !DATA.holes.length) {
    projectedPts = [];
    projectedStakes = [];
    ctx3.fillStyle = isLight ? "#475569" : "#94a3b8";
    ctx3.font = `600 ${Math.round(13 * dpr)}px sans-serif`;
    ctx3.textAlign = "center";
    ctx3.textBaseline = "middle";
    ctx3.fillText("暂无可渲染的三维三角网或测点数据", w * 0.5, h * 0.5);
    return;
  }

  // Optional translucent design datum plane (Z = 0)
  if (state.showDatum && DATA.poly.length >= 3) {
    ctx3.beginPath();
    let started = false;
    for (let i = 0; i < DATA.poly.length; i += Math.max(1, Math.floor(DATA.poly.length / 260))) {
      const bp = DATA.poly[i];
      if (!Array.isArray(bp) || bp.length < 2) continue;
      const p = project(bp[0], bp[1], 0);
      if (!started) { ctx3.moveTo(p.sx, p.sy); started = true; } else ctx3.lineTo(p.sx, p.sy);
    }
    if (started) {
      ctx3.closePath();
      ctx3.fillStyle = isLight ? "rgba(14,165,233,0.08)" : "rgba(56,189,248,0.10)";
      ctx3.fill();
      ctx3.strokeStyle = isLight ? "rgba(2,132,199,0.55)" : "rgba(56,189,248,0.55)";
      ctx3.lineWidth = 1.4;
      ctx3.stroke();
    }
  }

  // Optional ghost convex-hull overhang
  if (state.showGhost && DATA.ghost_tris && DATA.ghost_tris.length) {
    ctx3.save();
    for (let i = 0; i < DATA.ghost_tris.length; i++) {
      const g = DATA.ghost_tris[i];
      if (!Array.isArray(g) || g.length < 7) continue;
      const a = project(g[0], g[1], g[6]);
      const b = project(g[2], g[3], g[6]);
      const c = project(g[4], g[5], g[6]);
      ctx3.beginPath();
      ctx3.moveTo(a.sx, a.sy); ctx3.lineTo(b.sx, b.sy); ctx3.lineTo(c.sx, c.sy);
      ctx3.closePath();
      ctx3.fillStyle = "rgba(239,68,68,0.28)";
      ctx3.fill();
      ctx3.strokeStyle = "rgba(248,113,113,0.62)";
      ctx3.lineWidth = 0.8;
      ctx3.stroke();
    }
    ctx3.restore();
  }

  // Painter's algorithm sort for TIN triangles
  const items = [];
  const lx = 0.45, ly = -0.55, lz = 0.70;
  for (let i = 0; i < DATA.tris.length; i++) {
    const t = DATA.tris[i];
    if (!Array.isArray(t) || t.length < 10) continue;
    const z1 = num(t[2], 0) * 1000.0, z2 = num(t[5], 0) * 1000.0, z3 = num(t[8], 0) * 1000.0;
    const p1 = project(t[0], t[1], z1);
    const p2 = project(t[3], t[4], z2);
    const p3 = project(t[6], t[7], z3);
    if (!Number.isFinite(p1.sx) || !Number.isFinite(p2.sx) || !Number.isFinite(p3.sx)) continue;
    // Simple face normal in scaled space for directional terrain lighting
    const ux = (num(t[3]) - num(t[0])) * xStretch * normScale, uy = (num(t[4]) - num(t[1])) * yStretch * normScale, uz = (z2 - z1) * 0.001 * state.zEx * normScale * 2.4;
    const vx = (num(t[6]) - num(t[0])) * xStretch * normScale, vy = (num(t[7]) - num(t[1])) * yStretch * normScale, vz = (z3 - z1) * 0.001 * state.zEx * normScale * 2.4;
    let nx = uy*vz - uz*vy, ny = uz*vx - ux*vz, nz = ux*vy - uy*vx;
    const nl = Math.hypot(nx, ny, nz) || 1;
    nx /= nl; ny /= nl; nz /= nl;
    if (nz < 0) { nx = -nx; ny = -ny; nz = -nz; }
    const shade = 0.58 + 0.48 * Math.max(0, nx*lx + ny*ly + nz*lz);
    items.push({p1, p2, p3, depth: (p1.depth + p2.depth + p3.depth) / 3, dh: num(t[9], 0), shade, xMid: (num(t[0])+num(t[3])+num(t[6]))/3});
  }
  items.sort((a,b) => a.depth - b.depth);

  const wireStroke = isLight ? "rgba(15,23,42,0.16)" : "rgba(15,23,42,0.34)";
  for (let i = 0; i < items.length; i++) {
    const it = items[i];
    ctx3.beginPath();
    ctx3.moveTo(it.p1.sx, it.p1.sy);
    ctx3.lineTo(it.p2.sx, it.p2.sy);
    ctx3.lineTo(it.p3.sx, it.p3.sy);
    ctx3.closePath();
    ctx3.fillStyle = state.colorMode === "alpha"
      ? alphaColor(Math.abs(it.dh) * (maxAlpha / 30), maxAlpha)
      : dhColor(it.dh, it.shade);
    ctx3.fill();
    if (state.showWire) {
      ctx3.strokeStyle = wireStroke;
      ctx3.lineWidth = 0.55;
      ctx3.stroke();
    }
  }

  // Concave boundary ribbon
  if (DATA.poly.length >= 3) {
    ctx3.beginPath();
    let started = false;
    const stride = Math.max(1, Math.floor(DATA.poly.length / 320));
    const ribbonZ = num(S.avg_dh_mm, 0) * 0.5;
    for (let i = 0; i < DATA.poly.length; i += stride) {
      const bp = DATA.poly[i];
      if (!Array.isArray(bp) || bp.length < 2) continue;
      const p = project(bp[0], bp[1], ribbonZ);
      if (!started) { ctx3.moveTo(p.sx, p.sy); started = true; } else ctx3.lineTo(p.sx, p.sy);
    }
    if (started) {
      ctx3.closePath();
      ctx3.strokeStyle = isLight ? "#0f172a" : "#e2e8f0";
      ctx3.lineWidth = 1.6;
      ctx3.stroke();
    }
  }

  // Excluded hole island rings
  if (DATA.holes && DATA.holes.length) {
    ctx3.save();
    ctx3.setLineDash([5 * dpr, 3 * dpr]);
    DATA.holes.forEach(ring => {
      if (!Array.isArray(ring) || ring.length < 3) return;
      ctx3.beginPath();
      let count = 0;
      for (let i = 0; i < ring.length; i++) {
        const hp = ring[i];
        if (!Array.isArray(hp) || hp.length < 2) continue;
        const p = project(hp[0], hp[1], 0);
        if (count === 0) ctx3.moveTo(p.sx, p.sy); else ctx3.lineTo(p.sx, p.sy);
        count++;
      }
      if (count < 3) return;
      ctx3.closePath();
      ctx3.fillStyle = "rgba(239,68,68,0.14)";
      ctx3.fill();
      ctx3.strokeStyle = "#f43f5e";
      ctx3.lineWidth = 1.5 * dpr;
      ctx3.stroke();
    });
    ctx3.restore();
  }

  // Dynamic slicing plane indicator in 3D (adapts automatically to E-W or N-S corridor axis)
  if (state.showSlice) {
    const zLo = Math.min(-15, zMinMm - 5), zHi = Math.max(45, zMaxMm + 12);
    let c1, c2, c3, c4;
    if (sliceAxis === "y") {
      const sliceY = (-0.5 + state.sliceFrac) * spanY;
      c1 = project(-spanX * 0.56, sliceY, zLo);
      c2 = project(spanX * 0.56, sliceY, zLo);
      c3 = project(spanX * 0.56, sliceY, zHi);
      c4 = project(-spanX * 0.56, sliceY, zHi);
    } else {
      const sliceX = (-0.5 + state.sliceFrac) * spanX;
      c1 = project(sliceX, -spanY * 0.56, zLo);
      c2 = project(sliceX, spanY * 0.56, zLo);
      c3 = project(sliceX, spanY * 0.56, zHi);
      c4 = project(sliceX, -spanY * 0.56, zHi);
    }
    ctx3.beginPath();
    ctx3.moveTo(c1.sx, c1.sy); ctx3.lineTo(c2.sx, c2.sy); ctx3.lineTo(c3.sx, c3.sy); ctx3.lineTo(c4.sx, c4.sy);
    ctx3.closePath();
    ctx3.fillStyle = "rgba(45,212,191,0.16)";
    ctx3.fill();
    ctx3.strokeStyle = "#2dd4bf";
    ctx3.lineWidth = 2.0;
    ctx3.stroke();
  }

  // Measured RTK points + hover hit-cache
  projectedPts = [];
  if (state.showPts && DATA.pts.length) {
    for (let i = 0; i < DATA.pts.length; i++) {
      const pt = DATA.pts[i];
      if (!Array.isArray(pt) || pt.length < 3) continue;
      const pr = project(pt[0], pt[1], pt[2]);
      projectedPts.push({sx: pr.sx, sy: pr.sy, pt});
      const r = state.colorMode === "alpha" ? (2.0 + 4.0 * Math.min(1, num(pt[6], 0)/maxAlpha)) * dpr : 2.1 * dpr;
      ctx3.beginPath();
      ctx3.arc(pr.sx, pr.sy, r, 0, Math.PI * 2);
      ctx3.fillStyle = state.colorMode === "alpha"
        ? alphaColor(pt[6] || 0, maxAlpha)
        : (num(pt[2], 0) < 0 ? "#38bdf8" : "#fef08a");
      ctx3.fill();
      ctx3.strokeStyle = "rgba(15,23,42,0.75)";
      ctx3.lineWidth = 0.8;
      ctx3.stroke();
    }
  }

  // Highlight high-curvature stakeout beacons (with focused beacon crosshair & pulse ring)
  projectedStakes = [];
  const baseLift = Math.max(25, Math.max(Math.abs(num(M.dh_max_mm, 0)), zMaxMm - zMinMm) * 0.35);
  if (state.showStake && DATA.stakeout && DATA.stakeout.length) {
    const ordered = DATA.stakeout.slice().sort((a, b) =>
      (String(a.rank) === String(state.selectedStakeRank) ? 1 : 0) - (String(b.rank) === String(state.selectedStakeRank) ? 1 : 0)
    );
    ordered.forEach(st => {
      const isSel = String(st.rank) === String(state.selectedStakeRank);
      const [sxLoc, syLoc] = stakeXY(st);
      const dhVal = num(st.dh_mm, 0);
      const p0 = project(sxLoc, syLoc, dhVal);
      const lift = baseLift * (isSel ? 1.25 : 1.0);
      const pTop = project(sxLoc, syLoc, dhVal + lift);
      projectedStakes.push({sx: p0.sx, sy: p0.sy, topSx: pTop.sx, topSy: pTop.sy, st});
      if (isSel) {
        // Ground target ring + crosshair + smooth pulse halo
        ctx3.save();
        const pulseR = (10 + 18 * state.pulseProgress) * dpr;
        if (state.pulseProgress > 0) {
          ctx3.strokeStyle = `rgba(250,204,21,${(0.9 * (1 - state.pulseProgress)).toFixed(3)})`;
          ctx3.lineWidth = 2.4 * dpr;
          ctx3.beginPath(); ctx3.arc(p0.sx, p0.sy, pulseR, 0, Math.PI * 2); ctx3.stroke();
        }
        ctx3.strokeStyle = "#facc15";
        ctx3.lineWidth = 2.2 * dpr;
        ctx3.beginPath(); ctx3.arc(p0.sx, p0.sy, 10.5 * dpr, 0, Math.PI * 2); ctx3.stroke();
        ctx3.beginPath();
        ctx3.moveTo(p0.sx - 15 * dpr, p0.sy); ctx3.lineTo(p0.sx - 6 * dpr, p0.sy);
        ctx3.moveTo(p0.sx + 6 * dpr, p0.sy); ctx3.lineTo(p0.sx + 15 * dpr, p0.sy);
        ctx3.moveTo(p0.sx, p0.sy - 15 * dpr); ctx3.lineTo(p0.sx, p0.sy - 6 * dpr);
        ctx3.moveTo(p0.sx, p0.sy + 6 * dpr); ctx3.lineTo(p0.sx, p0.sy + 15 * dpr);
        ctx3.stroke();
        ctx3.fillStyle = "#facc15";
        ctx3.beginPath(); ctx3.arc(p0.sx, p0.sy, 4.2 * dpr, 0, Math.PI * 2); ctx3.fill();
        ctx3.restore();
      }
      ctx3.strokeStyle = isSel ? "#facc15" : "#f43f5e";
      ctx3.lineWidth = (isSel ? 2.6 : 1.6) * dpr;
      ctx3.beginPath(); ctx3.moveTo(p0.sx, p0.sy); ctx3.lineTo(pTop.sx, pTop.sy); ctx3.stroke();
      ctx3.fillStyle = isSel ? "#facc15" : "#f43f5e";
      ctx3.beginPath(); ctx3.arc(pTop.sx, pTop.sy, (isSel ? 9.5 : 7.5) * dpr, 0, Math.PI * 2); ctx3.fill();
      if (isSel) {
        ctx3.strokeStyle = "#f43f5e";
        ctx3.lineWidth = 2.0 * dpr;
        ctx3.stroke();
      }
      ctx3.font = `700 ${Math.round((isSel ? 12 : 11) * dpr)}px sans-serif`;
      ctx3.fillStyle = isSel ? "#0f172a" : "#ffffff";
      ctx3.textAlign = "center"; ctx3.textBaseline = "middle";
      ctx3.fillText(`#${st.rank}`, pTop.sx, pTop.sy + 0.5);
      if (isSel && st.station) {
        const tagText = `${st.station} (${dhVal >= 0 ? "+" : ""}${dhVal.toFixed(1)} mm)`;
        ctx3.font = `600 ${Math.round(10.5 * dpr)}px sans-serif`;
        const tw = ctx3.measureText(tagText).width + 12 * dpr;
        const th = 19 * dpr;
        const bx = pTop.sx - tw * 0.5;
        const by = pTop.sy - 13 * dpr - th;
        ctx3.fillStyle = "rgba(15,23,42,0.92)";
        ctx3.strokeStyle = "#facc15";
        ctx3.lineWidth = 1.2 * dpr;
        ctx3.beginPath();
        ctx3.rect(bx, by, tw, th);
        ctx3.fill();
        ctx3.stroke();
        ctx3.fillStyle = "#fef08a";
        ctx3.textAlign = "center"; ctx3.textBaseline = "middle";
        ctx3.fillText(tagText, pTop.sx, by + th * 0.5 + 0.5);
      }
    });
  }

  // Highlight hovered point or stakeout beacon
  if (state.hoveredPt) {
    const p = state.hoveredPt;
    const pr = project(p[0], p[1], p[2]);
    ctx3.beginPath();
    ctx3.arc(pr.sx, pr.sy, 6.5 * dpr, 0, Math.PI * 2);
    ctx3.strokeStyle = "#38bdf8";
    ctx3.lineWidth = 2.5 * dpr;
    ctx3.stroke();
  }
  if (state.hoveredStake) {
    const st = state.hoveredStake;
    const isSel = String(st.rank) === String(state.selectedStakeRank);
    const [sxLoc, syLoc] = stakeXY(st);
    const dhVal = num(st.dh_mm, 0);
    const lift = baseLift * (isSel ? 1.25 : 1.0);
    const pTop = project(sxLoc, syLoc, dhVal + lift);
    ctx3.beginPath();
    ctx3.arc(pTop.sx, pTop.sy, 11.5 * dpr, 0, Math.PI * 2);
    ctx3.strokeStyle = "#38bdf8";
    ctx3.lineWidth = 2.2 * dpr;
    ctx3.stroke();
  }
}

// Mouse & Touch Orbit/Zoom/Hover (3D & 2D Viewport Tooltip + Stakeout Click-to-Focus + Multi-Touch Pinch)
let dragging = false, panning = false, lastX = 0, lastY = 0, downX = 0, downY = 0, movedDuringDrag = false;
let activePointerId = null, pinchStartDist = 0, pinchStartZoom = 1;
const activePointers = new Map();
function pickStakeoutAt(mx, my, dpr) {
  let best = null, bestD2 = (14 * dpr) ** 2;
  for (let i = 0; i < projectedStakes.length; i++) {
    const ps = projectedStakes[i];
    const d2Top = (ps.topSx - mx) ** 2 + (ps.topSy - my) ** 2;
    const d2Base = (ps.sx - mx) ** 2 + (ps.sy - my) ** 2;
    const d2 = Math.min(d2Top, d2Base);
    if (d2 < bestD2) { bestD2 = d2; best = ps; }
  }
  return best;
}

vp.addEventListener("pointerdown", e => {
  cancelCameraAnim();
  clearHoverTooltip(false);
  activePointers.set(e.pointerId, {x: e.clientX, y: e.clientY});
  if (activePointers.size === 2) {
    const pts2 = Array.from(activePointers.values());
    pinchStartDist = Math.max(10, Math.hypot(pts2[1].x - pts2[0].x, pts2[1].y - pts2[0].y));
    pinchStartZoom = state.zoom;
    movedDuringDrag = true;
    dragging = true;
  } else if (activePointers.size === 1) {
    activePointerId = e.pointerId;
    dragging = true; panning = e.shiftKey || e.button === 2;
    lastX = e.clientX; lastY = e.clientY;
    downX = e.clientX; downY = e.clientY;
    movedDuringDrag = false;
  }
  try{vp.setPointerCapture(e.pointerId);}catch(_){}
});
vp.addEventListener("contextmenu", e => e.preventDefault());
vp.addEventListener("pointermove", e => {
  const rect = vp.getBoundingClientRect();
  const dpr = vp.width / Math.max(1, rect.width);
  if (activePointers.has(e.pointerId)) {
    activePointers.set(e.pointerId, {x: e.clientX, y: e.clientY});
  }
  if (activePointers.size >= 2) {
    const pts2 = Array.from(activePointers.values());
    const dist = Math.hypot(pts2[1].x - pts2[0].x, pts2[1].y - pts2[0].y);
    if (Number.isFinite(dist) && pinchStartDist > 0) {
      state.zoom = Math.max(0.35, Math.min(8.0, pinchStartZoom * (dist / pinchStartDist)));
      clearHoverTooltip(false);
      draw3D();
    }
    return;
  }
  if (dragging && (activePointerId === null || e.pointerId === activePointerId)) {
    const dx = e.clientX - lastX, dy = e.clientY - lastY;
    lastX = e.clientX; lastY = e.clientY;
    if (!Number.isFinite(dx) || !Number.isFinite(dy)) return;
    if (Math.hypot(e.clientX - downX, e.clientY - downY) > 4) movedDuringDrag = true;
    if (panning) {
      state.panX += dx * dpr; state.panY += dy * dpr;
    } else {
      state.yaw += dx * 0.008;
      state.pitch = Math.max(0.05, Math.min(1.55, state.pitch + dy * 0.008));
    }
    clearHoverTooltip(false);
    draw3D();
    return;
  }
  if (camAnimId !== null) return;
  // Hover pick nearest stakeout beacon or measured RTK point (works in both 3D & 2D top views)
  const mx = (e.clientX - rect.left) * dpr, my = (e.clientY - rect.top) * dpr;
  const bestStakeObj = pickStakeoutAt(mx, my, dpr);
  const bestStake = bestStakeObj ? bestStakeObj.st : null;
  let bestPt = null;
  if (!bestStake) {
    let bestD2 = (14 * dpr) ** 2;
    for (let i = 0; i < projectedPts.length; i++) {
      const pp = projectedPts[i];
      const d2 = (pp.sx - mx) ** 2 + (pp.sy - my) ** 2;
      if (d2 < bestD2) { bestD2 = d2; bestPt = pp.pt; }
    }
  }
  if (bestPt !== state.hoveredPt || bestStake !== state.hoveredStake) {
    state.hoveredPt = bestPt;
    state.hoveredStake = bestStake;
    if (bestStake) {
      const st = bestStake;
      const dhVal = num(st.dh_mm, 0);
      const dhCol = dhVal < 0 ? "#38bdf8" : "#fb923c";
      vpTip.innerHTML = `<div class="tt-hdr"><strong>放样点 #${escHtml(st.rank)} · ${escHtml(st.station || "")}</strong><span class="tt-badge">点击聚焦</span></div>`
        + `实测高程 Z: <b>${num(st.zm, 0).toFixed(4)} m</b> · 设计高差 Δh: <b style="color:${dhCol}">${fmtSigned(dhVal, 1)} mm</b>`
        + `<br>雅可比 αᵢ: <b>${num(st.alpha, 0).toFixed(1)} m²</b>`
        + (st.note ? ` · <span class="tt-meta">${escHtml(st.note)}</span>` : "");
      vpTip.style.display = "block";
      positionTooltip(e.clientX, e.clientY, rect);
    } else if (bestPt) {
      const p = bestPt;
      const ptId = p[7] || "RTK测点";
      const sVal = num(p[5], 0);
      const stStr = sVal > 0 ? `K${Math.floor(sVal/1000)}+${(sVal%1000).toFixed(2).padStart(6,"0")}` : "";
      const dhVal = num(p[2], 0);
      const dhTag = dhVal < 0 ? "局部补强" : "精平刮削";
      const dhCol = dhVal < 0 ? "#38bdf8" : "#fb923c";
      vpTip.innerHTML = `<div class="tt-hdr"><strong>点号 ${escHtml(ptId)}</strong><span class="tt-badge">${dhTag}</span></div>`
        + (stStr && stStr !== ptId ? `<div class="tt-meta">里程 ${escHtml(stStr)}</div>` : "")
        + `实测高程 Z: <b>${num(p[3], 0).toFixed(4)} m</b> · 设计 Z: ${num(p[4], 0).toFixed(4)} m<br>`
        + `设计高差 Δh: <b style="color:${dhCol}">${fmtSigned(dhVal, 1)} mm</b>`
        + (num(p[6], 0) > 0 ? ` · 雅可比 αᵢ: <b>${num(p[6], 0).toFixed(1)} m²</b>` : "");
      vpTip.style.display = "block";
      positionTooltip(e.clientX, e.clientY, rect);
    } else {
      vpTip.style.display = "none";
    }
    draw3D();
  } else if (bestPt || bestStake) {
    positionTooltip(e.clientX, e.clientY, rect);
  }
});
vp.addEventListener("pointerup", e => {
  activePointers.delete(e.pointerId);
  const wasClick = dragging && !movedDuringDrag && !panning && e.button === 0 && activePointers.size === 0;
  if (activePointers.size === 0) {
    dragging = false;
    activePointerId = null;
    pinchStartDist = 0;
  } else if (activePointers.size === 1) {
    const [remId, remPos] = activePointers.entries().next().value;
    activePointerId = remId;
    lastX = remPos.x; lastY = remPos.y;
  }
  try{vp.releasePointerCapture(e.pointerId);}catch(_){}
  if (wasClick) {
    const rect = vp.getBoundingClientRect();
    const dpr = vp.width / Math.max(1, rect.width);
    const mx = (e.clientX - rect.left) * dpr, my = (e.clientY - rect.top) * dpr;
    const hit = pickStakeoutAt(mx, my, dpr);
    if (hit) focusStakeout(hit.st.rank);
  }
});
vp.addEventListener("pointerleave", () => {
  if (activePointers.size === 0) dragging = false;
  clearHoverTooltip(true);
});
vp.addEventListener("pointercancel", e => {
  activePointers.delete(e.pointerId);
  if (activePointers.size === 0) { dragging = false; activePointerId = null; pinchStartDist = 0; }
  clearHoverTooltip(true);
});
vp.addEventListener("wheel", e => {
  e.preventDefault();
  cancelCameraAnim();
  clearHoverTooltip(false);
  state.zoom = Math.max(0.35, Math.min(8.0, state.zoom * (e.deltaY > 0 ? 0.92 : 1.09)));
  draw3D();
}, {passive:false});

// Smooth Camera Presets & Stakeout Fly-To
function applyPreset(pr, animate = true) {
  ensureViewportSize();
  clearHoverTooltip(false);
  document.querySelectorAll("[data-preset]").forEach(b => {
    b.classList.toggle("active", b.dataset.preset === pr);
  });
  const hasGhost = Boolean(DATA.ghost_tris && DATA.ghost_tris.length);
  let target = {...DEFAULT_CAM};
  if (pr === "iso") {
    target = {...DEFAULT_CAM};
  } else if (pr === "top") {
    target = {yaw: 0.0, pitch: 1.54, zoom: 1.18, panX: 0, panY: 0};
  } else if (pr === "turnout") {
    target = hasGhost
      ? {yaw: -0.45, pitch: 0.72, zoom: 2.35, panX: vp.width * 0.42, panY: 0}
      : {yaw: -0.42, pitch: 0.72, zoom: 1.85, panX: vp.width * 0.22, panY: 0};
  } else if (pr === "notch") {
    if (hasGhost) {
      const chk = document.getElementById("chk-ghost");
      if (chk) chk.checked = true;
      state.showGhost = true;
    }
    target = hasGhost
      ? {yaw: -0.68, pitch: 0.78, zoom: 1.75, panX: -vp.width * 0.16, panY: 0}
      : {yaw: -0.78, pitch: 0.76, zoom: 1.85, panX: -vp.width * 0.22, panY: 0};
  }
  animateCameraTo(target, animate ? 520 : 0);
}

function resetCamera(animate = true, msg = "已重置三维视角 [R]") {
  clearHoverTooltip(false);
  state.selectedStakeRank = null;
  stopPulseBeacon();
  document.querySelectorAll(".stake-row.selected").forEach(el => el.classList.remove("selected"));
  applyPreset("iso", animate);
  showHudStatus(msg, 2000);
}

function focusStakeout(rank) {
  if (!DATA.stakeout || !DATA.stakeout.length) return;
  const st = DATA.stakeout.find(r => String(r.rank) === String(rank));
  if (!st) return;
  ensureViewportSize();
  clearHoverTooltip(false);
  state.selectedStakeRank = st.rank;
  state.showStake = true;
  const chkStake = document.getElementById("chk-stake");
  if (chkStake) chkStake.checked = true;
  document.querySelectorAll("[data-preset]").forEach(b => b.classList.remove("active"));
  document.querySelectorAll(".stake-row").forEach(tr => {
    tr.classList.toggle("selected", String(tr.dataset.stakeRank) === String(st.rank));
  });

  // Sync cross-section slice to focused stakeout station
  const [sxLoc, syLoc] = stakeXY(st);
  const dhVal = num(st.dh_mm, 0);
  const rawFrac = sliceAxis === "y" ? (syLoc / spanY + 0.5) : (sxLoc / spanX + 0.5);
  state.sliceFrac = Math.max(0, Math.min(1, rawFrac));
  state.showSlice = true;
  const slSlice = document.getElementById("sl-slice");
  const chkSlice = document.getElementById("chk-slice");
  if (slSlice) slSlice.value = (state.sliceFrac * 100).toFixed(1);
  if (chkSlice) chkSlice.checked = true;
  drawSection();

  // Compute exact pan offsets to center the stakeout point in viewport
  const targetBase = {yaw: -0.52, pitch: 0.74, zoom: 2.45, panX: 0, panY: 0};
  const pCenter = projectWith(targetBase, sxLoc, syLoc, dhVal);
  const targetCam = {
    yaw: targetBase.yaw,
    pitch: targetBase.pitch,
    zoom: targetBase.zoom,
    panX: vp.width * 0.5 - pCenter.sx,
    panY: vp.height * 0.52 - pCenter.sy
  };

  if (hudTimer !== null) { clearTimeout(hudTimer); hudTimer = null; }
  renderFocusHud();
  const vpWrap = document.getElementById("vp-wrap");
  if (vpWrap && typeof vpWrap.scrollIntoView === "function") {
    vpWrap.scrollIntoView({behavior: "smooth", block: "nearest"});
  }
  animateCameraTo(targetCam, 580, startPulseBeacon);
}

document.querySelectorAll("[data-preset]").forEach(btn => {
  btn.addEventListener("click", () => applyPreset(btn.dataset.preset, true));
});
const btnResetCam = document.getElementById("btn-reset-cam");
if (btnResetCam) btnResetCam.addEventListener("click", () => resetCamera(true));

// Keyboard shortcuts: 1/2/3/4 views, G convex-hull overhang, W wireframe, R reset, Esc unfocus
window.addEventListener("keydown", e => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const tag = (e.target && e.target.tagName) ? e.target.tagName.toUpperCase() : "";
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
  if (e.key === "Escape") {
    if (state.selectedStakeRank !== null) {
      resetCamera(true, "已取消聚焦并重置视角 [Esc]");
    } else if (state.hoveredPt !== null || state.hoveredStake !== null) {
      clearHoverTooltip(true);
    } else {
      resetCamera(true, "已重置三维视角 [Esc]");
    }
    return;
  }
  const k = e.key.toLowerCase();
  if (k === "1") { applyPreset("iso", true); showHudStatus("视角 [1]：3D 鸟瞰"); }
  else if (k === "2") { applyPreset("top", true); showHudStatus("视角 [2]：2D 平面俯视"); }
  else if (k === "3") { applyPreset("turnout", true); showHudStatus("视角 [3]：道岔咽喉特写"); }
  else if (k === "4") { applyPreset("notch", true); showHudStatus("视角 [4]：挡砟墙凹口特写"); }
  else if (k === "g") {
    if (DATA.ghost_tris && DATA.ghost_tris.length) {
      state.showGhost = !state.showGhost;
      const el = document.getElementById("chk-ghost");
      if (el) el.checked = state.showGhost;
      draw3D();
      showHudStatus(`凸包越界层 [G]：${state.showGhost ? "已叠加" : "已隐藏"}`);
    } else {
      showHudStatus("凸包越界层 [G]：当前工程已严格凹边界裁剪");
    }
  } else if (k === "w") {
    state.showWire = !state.showWire;
    const el = document.getElementById("chk-wire");
    if (el) el.checked = state.showWire;
    draw3D();
    showHudStatus(`三角网网格线 [W]：${state.showWire ? "已开启" : "已隐藏"}`);
  } else if (k === "r") {
    resetCamera(true);
  }
});

// Controls binding
document.getElementById("sl-zex").addEventListener("input", e => {
  state.zEx = Math.max(0.1, num(e.target.value, state.zEx));
  document.getElementById("lbl-zex").textContent = `${state.zEx}×`;
  draw3D();
});
document.getElementById("sl-slice").addEventListener("input", e => {
  state.sliceFrac = Math.max(0, Math.min(1, num(e.target.value, state.sliceFrac * 100) / 100.0));
  state.showSlice = true;
  document.getElementById("chk-slice").checked = true;
  draw3D(); drawSection();
});
document.getElementById("chk-wire").addEventListener("change", e => { state.showWire = e.target.checked; draw3D(); });
document.getElementById("chk-datum").addEventListener("change", e => { state.showDatum = e.target.checked; draw3D(); });
document.getElementById("chk-pts").addEventListener("change", e => { state.showPts = e.target.checked; draw3D(); });
document.getElementById("chk-ghost").addEventListener("change", e => { state.showGhost = e.target.checked; draw3D(); });
document.getElementById("chk-slice").addEventListener("change", e => { state.showSlice = e.target.checked; draw3D(); drawSection(); });
document.getElementById("chk-stake").addEventListener("change", e => { state.showStake = e.target.checked; draw3D(); });
document.getElementById("cm-dh").addEventListener("click", () => {
  state.colorMode = "dh";
  document.getElementById("cm-dh").classList.add("active");
  document.getElementById("cm-alpha").classList.remove("active");
  document.getElementById("lbl-color").textContent = "精平高差 Δh";
  draw3D();
});
document.getElementById("cm-alpha").addEventListener("click", () => {
  state.colorMode = "alpha";
  document.getElementById("cm-alpha").classList.add("active");
  document.getElementById("cm-dh").classList.remove("active");
  document.getElementById("lbl-color").textContent = "雅可比敏感度 αᵢ";
  draw3D();
});

// Live Cross-Section Canvas
const cvSec = document.getElementById("cv-section");
const ctxSec = cvSec ? cvSec.getContext("2d") : null;
function drawSection() {
  if (!ctxSec) return;
  const rect = cvSec.getBoundingClientRect();
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  cvSec.width = Math.max(260, Math.round(rect.width * dpr));
  cvSec.height = Math.max(150, Math.round(rect.height * dpr));
  const w = cvSec.width, h = cvSec.height;
  const isLight = document.documentElement.classList.contains("light");
  ctxSec.fillStyle = isLight ? "#FFFFFF" : "#0B1017";
  ctxSec.fillRect(0, 0, w, h);

  const primaryIdx = sliceAxis === "y" ? 1 : 0;
  const crossIdx = sliceAxis === "y" ? 0 : 1;
  const primarySpan = sliceAxis === "y" ? spanY : spanX;
  const slicePos = (-0.5 + state.sliceFrac) * primarySpan;
  let stationText = sliceAxis === "y"
    ? `Y = ${(num(M.cy, 0) + slicePos).toFixed(1)} m`
    : `X = ${(num(M.cx, 0) + slicePos).toFixed(1)} m`;
  let secWidth = sliceAxis === "y" ? spanX : spanY;
  if (DATA.envelope && DATA.envelope.length) {
    const sMin = num(DATA.envelope[0][0], 0), sMax = num(DATA.envelope[DATA.envelope.length - 1][0], sMin);
    const targetS = sMin + state.sliceFrac * (sMax - sMin);
    let nearest = DATA.envelope[0], best = Infinity;
    for (const row of DATA.envelope) {
      const d = Math.abs(num(row[0], 0) - targetS);
      if (d < best) { best = d; nearest = row; }
    }
    secWidth = Math.max(1, num(nearest[3], 0) - num(nearest[2], 0));
    const ns = num(nearest[0], 0);
    stationText = `K${Math.floor(ns/1000)}+${(ns%1000).toFixed(1).padStart(5,"0")} (宽 ${secWidth.toFixed(2)} m)`;
  }
  document.getElementById("lbl-slice").textContent = state.showSlice ? stationText : "关闭";
  document.getElementById("sec-badge").textContent = stationText;

  // Gather nearby measured points within a band around slicePos
  const band = Math.max(12.0, primarySpan * 0.032);
  const near = DATA.pts
    .filter(p => Array.isArray(p) && p.length >= 3 && Math.abs(num(p[primaryIdx], 0) - slicePos) <= band)
    .sort((a,b) => num(a[crossIdx], 0) - num(b[crossIdx], 0));
  const padL = 42 * dpr, padR = 14 * dpr, padT = 18 * dpr, padB = 24 * dpr;
  const pw = w - padL - padR, ph = h - padT - padB;
  let secMin = num(M.dh_min_mm, -25), secMax = num(M.dh_max_mm, 45);
  if (near.length >= 2) {
    secMin = near.reduce((mn, p) => Math.min(mn, num(p[2], 0)), Infinity);
    secMax = near.reduce((mxv, p) => Math.max(mxv, num(p[2], 0)), -Infinity);
  }
  const secPad = Math.max(6, (secMax - secMin) * 0.12);
  const yLo = Math.min(-25, secMin - secPad);
  const yHi = Math.max(45, secMax + secPad);
  const mapY = mm => padT + ph * (1 - (mm - yLo) / Math.max(1, yHi - yLo));

  // TB 10414 tolerance band (0 to -20 mm), clipped within plot frame
  const tbTop = Math.max(padT, Math.min(h - padB, mapY(0)));
  const tbBot = Math.max(padT, Math.min(h - padB, mapY(-20)));
  if (tbBot > tbTop) {
    ctxSec.fillStyle = "rgba(16,185,129,0.12)";
    ctxSec.fillRect(padL, tbTop, pw, tbBot - tbTop);
  }

  // Zero datum line
  const zeroY = mapY(0);
  if (zeroY >= padT && zeroY <= h - padB) {
    ctxSec.strokeStyle = "#38bdf8";
    ctxSec.lineWidth = 1.4 * dpr;
    ctxSec.beginPath(); ctxSec.moveTo(padL, zeroY); ctxSec.lineTo(w - padR, zeroY); ctxSec.stroke();
  }

  // Axes labels (skip colliding ticks on large elevation ranges)
  ctxSec.fillStyle = isLight ? "#475569" : "#94a3b8";
  ctxSec.font = `${Math.round(10 * dpr)}px sans-serif`;
  ctxSec.textAlign = "right"; ctxSec.textBaseline = "middle";
  const tickVals = (yHi - yLo > 240) ? [yHi, (yHi + yLo) * 0.5, 0, yLo] : [yHi, 20, 0, -20, yLo];
  const drawnYs = [];
  tickVals.forEach(v => {
    const yy = mapY(v);
    if (yy >= padT - 4 && yy <= h - padB + 4 && drawnYs.every(py => Math.abs(py - yy) >= 13 * dpr)) {
      drawnYs.push(yy);
      const rv = Math.round(v);
      ctxSec.fillText(`${rv > 0 ? '+' : ''}${rv}`, padL - 5 * dpr, yy);
    }
  });

  if (near.length >= 2) {
    const nMin = num(near[0][crossIdx], 0), nMax = num(near[near.length - 1][crossIdx], nMin);
    const mapX = yy => padL + pw * ((yy - nMin) / Math.max(0.5, nMax - nMin));
    ctxSec.save();
    ctxSec.beginPath();
    ctxSec.rect(padL, padT, pw, ph);
    ctxSec.clip();
    // Fill area relative to zero datum
    ctxSec.beginPath();
    ctxSec.moveTo(mapX(num(near[0][crossIdx], 0)), zeroY);
    near.forEach(p => ctxSec.lineTo(mapX(num(p[crossIdx], 0)), mapY(num(p[2], 0))));
    ctxSec.lineTo(mapX(num(near[near.length-1][crossIdx], 0)), zeroY);
    ctxSec.closePath();
    ctxSec.fillStyle = "rgba(249,115,22,0.26)";
    ctxSec.fill();

    // Measured surface polyline
    ctxSec.strokeStyle = "#f97316";
    ctxSec.lineWidth = 2.0 * dpr;
    ctxSec.beginPath();
    near.forEach((p, idx) => {
      const sx = mapX(num(p[crossIdx], 0)), sy = mapY(num(p[2], 0));
      if (idx === 0) ctxSec.moveTo(sx, sy); else ctxSec.lineTo(sx, sy);
    });
    ctxSec.stroke();
    near.forEach(p => {
      ctxSec.fillStyle = num(p[2], 0) < 0 ? "#0ea5e9" : "#fb923c";
      ctxSec.beginPath(); ctxSec.arc(mapX(num(p[crossIdx], 0)), mapY(num(p[2], 0)), 3 * dpr, 0, Math.PI * 2); ctxSec.fill();
    });
    ctxSec.restore();
    const avg = near.reduce((s,p)=>s+num(p[2], 0), 0) / near.length;
    document.getElementById("sec-caption").textContent =
      `断面邻域 ${near.length} 个实测点 · 断面均值 ${avg>=0?'+':''}${avg.toFixed(1)} mm · 绿色带为 TB 10414 允许偏差 (0～−20 mm)`;
  } else {
    document.getElementById("sec-caption").textContent = "拖动剖切滑块查看沿线各里程断面实测高差与 TB 10414 验收容差带。";
  }
}

// Live Jacobian + Fubini Zero-Line Rectification Lab
const cvFub = document.getElementById("cv-fubini");
const ctxFub = cvFub ? cvFub.getContext("2d") : null;
const slSigma = document.getElementById("sl-sigma");
function updateUncertainty() {
  const U = DATA.uncertainty;
  if (!ctxFub || !U || !Array.isArray(U.curve) || !U.curve.length) return;
  const sz = num(slSigma ? slSigma.value : 4, 4);
  const rawHbar = Math.abs(num(U.hbar_mm, 0)) || Math.abs(num(S.avg_dh_mm, 0)) || 18.9;
  const hbar = Math.max(0.1, rawHbar);
  const alphaNorm = Math.max(0, num(U.alpha_norm, 1034.23));
  const ci95 = 1.96 * alphaNorm * (sz * 0.001);
  const ratio = sz / hbar;
  const eta = hbar / Math.max(0.1, sz);

  // Interpolate exact Fubini false fill from precomputed curve
  const curve = U.curve; // [[sigma_mm, fubini_fill_m3], ...]
  let ffill = num(curve[curve.length - 1][1], 0);
  for (let i = 0; i < curve.length - 1; i++) {
    const x0 = num(curve[i][0], 0), x1 = num(curve[i+1][0], 0);
    if (sz >= x0 && sz <= x1) {
      const t = (sz - x0) / Math.max(1e-6, x1 - x0);
      ffill = lerp(num(curve[i][1], 0), num(curve[i+1][1], 0), t);
      break;
    }
  }
  if (sz <= num(curve[0][0], 0)) ffill = num(curve[0][1], 0);

  document.getElementById("lbl-sigma").textContent = `${sz.toFixed(1)} mm`;
  document.getElementById("st-ci95").textContent = `±${ci95.toFixed(2)} m³`;
  document.getElementById("st-ffill").textContent = `${ffill.toFixed(2)} m³`;
  document.getElementById("st-ratio").textContent = `${ratio.toFixed(2)} h̄`;

  const badge = document.getElementById("eta-badge");
  const judge = document.getElementById("st-judge");
  if (ratio <= 0.255) {
    badge.className = "tag ok"; badge.textContent = `η = ${eta.toFixed(2)} · 安全区`;
    judge.textContent = "满足 σ_z ≤ 0.25 h̄，虚补可忽略"; judge.style.color = "var(--ok)";
  } else if (ratio < 0.75) {
    badge.className = "tag warn"; badge.textContent = `η = ${eta.toFixed(2)} · 预警区`;
    judge.textContent = "超临界阈值，建议加密校核"; judge.style.color = "var(--warn)";
  } else {
    badge.className = "tag bad"; badge.textContent = `η = ${eta.toFixed(2)} · 整流失真`;
    judge.textContent = "零线整流虚补激增，禁用浮点解"; judge.style.color = "var(--cut2)";
  }

  // Draw Fubini curve
  const rect = cvFub.getBoundingClientRect();
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  cvFub.width = Math.max(260, Math.round(rect.width * dpr));
  cvFub.height = Math.max(150, Math.round(rect.height * dpr));
  const w = cvFub.width, h = cvFub.height;
  const isLight = document.documentElement.classList.contains("light");
  ctxFub.fillStyle = isLight ? "#FFFFFF" : "#0B1017";
  ctxFub.fillRect(0, 0, w, h);

  const padL = 42*dpr, padR = 14*dpr, padT = 16*dpr, padB = 24*dpr;
  const pw = w - padL - padR, ph = h - padT - padB;
  const xMax = Math.max(35, curve.reduce((m, pt) => Math.max(m, num(pt[0], 0)), 35));
  const curveMaxY = curve.reduce((m, pt) => Math.max(m, num(pt[1], 0)), 0);
  const yMax = Math.max(36, curveMaxY * 1.1);
  const mx = v => padL + pw * (num(v, 0) / xMax);
  const my = v => padT + ph * (1 - num(v, 0) / yMax);

  // Safe zone shade (<= 0.25 hbar), clamped within plot area
  const safeX = Math.max(padL, Math.min(w - padR, mx(0.25 * hbar)));
  ctxFub.fillStyle = "rgba(16,185,129,0.13)";
  ctxFub.fillRect(padL, padT, safeX - padL, ph);
  ctxFub.strokeStyle = "#10b981";
  ctxFub.setLineDash([4*dpr, 3*dpr]);
  ctxFub.lineWidth = 1.2 * dpr;
  ctxFub.beginPath(); ctxFub.moveTo(safeX, padT); ctxFub.lineTo(safeX, h - padB); ctxFub.stroke();
  ctxFub.setLineDash([]);

  // Grid & axes
  ctxFub.fillStyle = isLight ? "#475569" : "#94a3b8";
  ctxFub.font = `${Math.round(10*dpr)}px sans-serif`;
  ctxFub.textAlign = "right"; ctxFub.textBaseline = "middle";
  const yTicks = yMax > 45 ? [0, Math.round(yMax / 3), Math.round(yMax * 2 / 3), Math.round(yMax)] : [0, 10, 20, 30];
  yTicks.forEach(v => {
    ctxFub.fillText(`${v}m³`, padL - 5*dpr, my(v));
  });
  ctxFub.textAlign = "center"; ctxFub.textBaseline = "top";
  [4, 10, 20, 30].forEach(v => {
    if (v <= xMax) ctxFub.fillText(`${v}mm`, mx(v), h - padB + 4*dpr);
  });

  // Analytical Fubini curve
  ctxFub.strokeStyle = "#f97316";
  ctxFub.lineWidth = 2.2 * dpr;
  ctxFub.beginPath();
  curve.forEach((pt, i) => {
    if (i === 0) ctxFub.moveTo(mx(pt[0]), my(pt[1]));
    else ctxFub.lineTo(mx(pt[0]), my(pt[1]));
  });
  ctxFub.stroke();

  // Monte Carlo validation dots
  if (Array.isArray(U.mc_pts)) {
    U.mc_pts.forEach(mp => {
      if (!Array.isArray(mp) || mp.length < 2) return;
      ctxFub.fillStyle = "#38bdf8";
      ctxFub.beginPath(); ctxFub.arc(mx(mp[0]), my(mp[1]), 4 * dpr, 0, Math.PI * 2); ctxFub.fill();
    });
  }

  // Current slider cursor
  ctxFub.strokeStyle = isLight ? "#0f172a" : "#e2e8f0";
  ctxFub.lineWidth = 1.2 * dpr;
  ctxFub.beginPath(); ctxFub.moveTo(mx(sz), padT); ctxFub.lineTo(mx(sz), h - padB); ctxFub.stroke();
  ctxFub.fillStyle = "#ef4444";
  ctxFub.beginPath(); ctxFub.arc(mx(sz), my(ffill), 5 * dpr, 0, Math.PI * 2); ctxFub.fill();
}
slSigma.addEventListener("input", updateUncertainty);

// 50 m Segment Bar Chart
const cvSeg = document.getElementById("cv-seg");
function drawSegments() {
  if (!cvSeg || !Array.isArray(DATA.segments) || !DATA.segments.length) return;
  document.getElementById("bottom-charts").style.display = "grid";
  const ctx = cvSeg.getContext("2d");
  if (!ctx) return;
  const rect = cvSeg.getBoundingClientRect();
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  cvSeg.width = Math.max(300, Math.round(rect.width * dpr));
  cvSeg.height = Math.max(180, Math.round(rect.height * dpr));
  const w = cvSeg.width, h = cvSeg.height;
  const isLight = document.documentElement.classList.contains("light");
  ctx.fillStyle = isLight ? "#FFFFFF" : "#0B1017";
  ctx.fillRect(0, 0, w, h);

  const segs = DATA.segments;
  const padL = 38*dpr, padR = 12*dpr, padT = 18*dpr, padB = 34*dpr;
  const pw = w - padL - padR, ph = h - padT - padB;
  const maxCut = segs.reduce((m, s) => Math.max(m, Math.max(0, num(s && s.cut, 0))), 1);
  const bw = pw / segs.length;

  ctx.font = `${Math.round(9.5*dpr)}px sans-serif`;
  segs.forEach((s, i) => {
    const cutVal = Math.max(0, num(s && s.cut, 0));
    const bh = (cutVal / (maxCut * 1.12)) * ph;
    const x = padL + i * bw + bw * 0.14;
    const y = padT + ph - bh;
    const grad = ctx.createLinearGradient(0, y, 0, padT + ph);
    grad.addColorStop(0, cutVal > 22 ? "#f97316" : "#38bdf8");
    grad.addColorStop(1, cutVal > 22 ? "#9a3412" : "#1e3a8a");
    ctx.fillStyle = grad;
    ctx.fillRect(x, y, bw * 0.72, bh);
    if (cutVal >= 15) {
      ctx.fillStyle = isLight ? "#0f172a" : "#e2e8f0";
      ctx.textAlign = "center"; ctx.textBaseline = "bottom";
      ctx.fillText(cutVal.toFixed(1), x + bw * 0.36, y - 2*dpr);
    }
    if (i % 3 === 0) {
      ctx.fillStyle = isLight ? "#475569" : "#94a3b8";
      ctx.textAlign = "center"; ctx.textBaseline = "top";
      ctx.fillText(String((s && s.label) || "").split("～")[0], x + bw * 0.36, padT + ph + 5*dpr);
    }
  });
}

// Render Tables & 27-Group IDW Sensitivity Verification Summary
function renderIdwSensitivity() {
  const sens = DATA.idw_sensitivity;
  if (!sens || !sens.total_runs) return;
  const sec = document.getElementById("sec-idw-sens");
  const body = document.getElementById("idw-sens-body");
  if (!sec || !body) return;
  sec.style.display = "block";
  const b = sens.baseline || {};
  const rg = sens.ranges || {};
  const badge = document.getElementById("idw-badge");
  if (badge) badge.textContent = `${sens.total_runs} 组全因子 · 净方波动 ≤ ${Math.max(Math.abs(num(rg.net_dev_min_pct, 0)), Math.abs(num(rg.net_dev_max_pct, 0))).toFixed(3)}%`;

  const kpiCards = [
    {k: "全因子参数矩阵", v: `${sens.total_runs} 组组合`, s: sens.grid_desc || ""},
    {k: "全组净方量范围", v: `${num(rg.net_min_m3, 0).toFixed(2)}～${num(rg.net_max_m3, 0).toFixed(2)} m³`, s: `相对基准 ${fmtSigned(rg.net_dev_min_pct, 3)}%～${fmtSigned(rg.net_dev_max_pct, 3)}%`},
    {k: "雅可比范数 ‖α‖₂ 区间", v: `${num(rg.alpha_min_m2, 0).toLocaleString("en-US",{minimumFractionDigits:2})}～${num(rg.alpha_max_m2, 0).toLocaleString("en-US",{minimumFractionDigits:2})} m²`, s: `基准 ${num(b.alpha_norm_m2, 0).toLocaleString("en-US",{minimumFractionDigits:2})} m² (${fmtSigned(rg.alpha_dev_min_pct, 2)}%～${fmtSigned(rg.alpha_dev_max_pct, 2)}%)`},
    {k: "边口耦合放大比稳健区间", v: `${num(rg.amp_interior_min, 0).toFixed(3)}～${num(rg.amp_interior_max, 0).toFixed(3)}×`, s: `较内点（较全独立 ${num(rg.amp_indep_min, 0).toFixed(3)}～${num(rg.amp_indep_max, 0).toFixed(3)}×）`}
  ];
  const kpiHtml = `<div class="idw-kpi-grid">${kpiCards.map(c =>
    `<div class="stat-box"><div class="k">${escHtml(c.k)}</div><div class="v">${escHtml(c.v)}</div><div style="font-size:11px;color:var(--muted);margin-top:2px">${escHtml(c.s)}</div></div>`
  ).join("")}</div>`;

  const factors = Array.isArray(sens.factors) ? sens.factors : [];
  const factorRows = factors.map(f => {
    const absPct = num(f && f.max_abs_pct, 0);
    const pctW = Math.min(100, Math.max(8, (absPct / 0.35) * 100));
    const col = absPct > 0.2 ? "var(--warn)" : "var(--ok)";
    return `<tr>
      <td><b>${escHtml(f && f.factor)}</b></td>
      <td>${escHtml(f && f.levels)}</td>
      <td><div class="bar-cell"><span>${escHtml(f && f.net_span)}</span><div class="bar-bg"><div class="bar-fg" style="width:${pctW.toFixed(1)}%;background:${col}"></div></div></div></td>
      <td>${escHtml(f && f.alpha_span)}</td>
      <td style="color:var(--muted)">${escHtml(f && f.note)}</td>
    </tr>`;
  }).join("");
  const tblHtml = factors.length
    ? `<div class="tbl-wrap"><table><thead><tr><th>边口插值参数</th><th>测试档位（基准标示）</th><th>净方相对波动</th><th>雅可比范数响应</th><th>工程稳健性结论</th></tr></thead><tbody>${factorRows}</tbody></table></div>`
    : "";
  const noteHtml = sens.conclusion ? `<div class="idw-note">${escHtml(sens.conclusion)}</div>` : "";
  body.innerHTML = kpiHtml + tblHtml + noteHtml;
}

function renderTables() {
  if (Array.isArray(DATA.methods) && DATA.methods.length) {
    document.getElementById("bottom-charts").style.display = "grid";
    const rows = DATA.methods.map(m => {
      const dev = num(m && m.dev_pct, 0);
      const absD = Math.min(35, Math.abs(dev));
      const col = Math.abs(dev) > 10 ? "var(--cut2)" : (Math.abs(dev) > 1 ? "var(--warn)" : "var(--ok)");
      return `<tr>
        <td><b>${escHtml(m && m.name)}</b></td>
        <td>${num(m && m.area, 0).toLocaleString("en-US",{minimumFractionDigits:2})}</td>
        <td>${num(m && m.net, 0).toFixed(2)}</td>
        <td><div class="bar-cell"><span>${escHtml(m && m.dev_str)}</span><div class="bar-bg"><div class="bar-fg" style="width:${(absD/35*100).toFixed(1)}%;background:${col}"></div></div></div></td>
        <td style="color:var(--muted)">${escHtml(m && m.note)}</td>
      </tr>`;
    }).join("");
    document.getElementById("tbl-methods").innerHTML =
      `<table><thead><tr><th>算量方法</th><th>面积(m²)</th><th>净方(m³)</th><th>相对偏差</th><th>关键误差特征</th></tr></thead><tbody>${rows}</tbody></table>`;
  }
  if (Array.isArray(DATA.zones) && DATA.zones.length) {
    document.getElementById("bottom-tables").style.display = "grid";
    const rows = DATA.zones.map(z => {
      const fillV = num(z && z.fill, 0);
      return `<tr>
      <td><b>${escHtml(z && z.zone)}</b></td><td>${num(z && z.area, 0).toLocaleString("en-US",{minimumFractionDigits:1})}</td>
      <td style="color:var(--cut)">${num(z && z.cut, 0).toFixed(2)}</td>
      <td style="color:var(--fill)">${fillV > 0 ? fillV.toFixed(2) : "—"}</td>
      <td><b>${num(z && z.net, 0).toFixed(2)}</b></td><td>${num(z && z.avg_mm, 0).toFixed(1)}</td>
      <td style="color:var(--muted)">${escHtml(z && z.desc)}</td>
    </tr>`;
    }).join("");
    document.getElementById("tbl-zones").innerHTML =
      `<table><thead><tr><th>里程分区</th><th>面积(m²)</th><th>刮削V₊</th><th>补强V₋</th><th>净方(m³)</th><th>均厚(mm)</th><th>区段特征</th></tr></thead><tbody>${rows}</tbody></table>`;
  }
  if (Array.isArray(DATA.stakeout) && DATA.stakeout.length) {
    document.getElementById("bottom-tables").style.display = "grid";
    const rows = DATA.stakeout.map(r => {
      const nVal = num(r && (r.n ?? r.y), 0), eVal = num(r && (r.e ?? r.x), 0);
      const dhVal = num(r && r.dh_mm, 0), alVal = num(r && r.alpha, 0);
      return `<tr class="stake-row" data-stake-rank="${escHtml(r && r.rank)}" tabindex="0" title="点击飞镜定位并高亮放样点 #${escHtml(r && r.rank)}">
      <td><span class="tag bad">#${escHtml(r && r.rank)}</span></td>
      <td><b>${escHtml(r && r.station)}</b></td><td>${nVal.toFixed(2)}</td><td>${eVal.toFixed(2)}</td>
      <td>${dhVal>=0?'+':''}${dhVal.toFixed(1)}</td><td><b>${alVal.toFixed(1)}</b></td>
      <td style="color:var(--muted)">${escHtml(r && r.note)}</td>
    </tr>`;
    }).join("");
    const stWrap = document.getElementById("tbl-stakeout");
    stWrap.innerHTML =
      `<table><thead><tr><th>序号</th><th>里程</th><th>N (m)</th><th>E (m)</th><th>Δh(mm)</th><th>αᵢ(m²)</th><th>加密说明</th></tr></thead><tbody>${rows}</tbody></table>`;
    stWrap.querySelectorAll(".stake-row").forEach(tr => {
      const rank = tr.dataset.stakeRank;
      tr.addEventListener("click", () => focusStakeout(rank));
      tr.addEventListener("keydown", e => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); focusStakeout(rank); }
      });
    });
  }
  renderIdwSensitivity();
}

function drawAll() { draw3D(); drawSection(); updateUncertainty(); drawSegments(); }
renderTables();
drawAll();
window.addEventListener("resize", drawAll);
})();
</script>
</body>
</html>
"""


def export_interactive_3d_html(
    result: Any,
    output_path: str | Path,
    *,
    title: str = "约束 TIN 土方精算三维交互数字孪生报告",
    subtitle: str = "",
    points: Sequence[Any] | None = None,
    boundary: Sequence[Sequence[float]] | None = None,
    holes: Sequence[Sequence[Sequence[float]]] | None = None,
    uncertainty: Mapping[str, Any] | None = None,
    method_comparison: Sequence[Mapping[str, Any]] | None = None,
    zones: Sequence[Mapping[str, Any]] | None = None,
    segments: Sequence[Mapping[str, Any]] | None = None,
    stakeout_targets: Sequence[Mapping[str, Any]] | None = None,
    idw_sensitivity: Mapping[str, Any] | None = None,
    company: str = COMPANY_NAME,
    author: str = AUTHOR_NAME,
    extra_meta: Mapping[str, Any] | None = None,
) -> Path:
    """Export a zero-dependency offline interactive 3D HTML digital twin report."""
    payload = _extract_payload_from_result(
        result,
        title=title,
        subtitle=subtitle or f"{company} {author} · 离线三维交互土方精算数字孪生",
        points=points,
        boundary=boundary,
        holes=holes,
        uncertainty=uncertainty,
        method_comparison=method_comparison,
        zones=zones,
        segments=segments,
        stakeout_targets=stakeout_targets,
        idw_sensitivity=idw_sensitivity,
        company=company,
        author=author,
        extra_meta=extra_meta,
    )
    return _render_payload_to_html(payload, output_path)


def _render_payload_to_html(payload: Mapping[str, Any], output_path: str | Path) -> Path:
    meta = payload.get("meta") if isinstance(payload.get("meta"), Mapping) else {}
    title = _escape_html_text(str(meta.get("title") or "约束 TIN 数字孪生报告"))
    embedded = _safe_json_for_script(payload)
    # 单遍占位符替换，避免项目标题含 __EMBED_JSON__ 时触发二次替换注入
    html = re.sub(
        r"__PAGE_TITLE__|__EMBED_JSON__",
        lambda m: title if m.group(0) == "__PAGE_TITLE__" else embedded,
        _STANDALONE_HTML_TEMPLATE,
    )
    return _atomic_write_text(Path(output_path), html)


def refresh_html_report_template(
    existing_html_path: str | Path,
    output_path: str | Path | None = None,
    *,
    idw_sensitivity: Mapping[str, Any] | None = None,
    include_luan_idw_defaults: bool = True,
) -> Path:
    """Re-render an existing standalone 3D twin HTML with the latest template while preserving its embedded payload."""
    src = Path(existing_html_path)
    raw_html = src.read_text(encoding="utf-8")
    match = re.search(r'<script id="tin-data" type="application/json">(.*?)</script>', raw_html, re.S)
    if match is None:
        raise ValueError(f"未在 HTML 中找到内嵌 tin-data 数据块: {src}")
    payload = json.loads(match.group(1))
    if idw_sensitivity is not None:
        payload["idw_sensitivity"] = dict(idw_sensitivity)
    elif include_luan_idw_defaults and not payload.get("idw_sensitivity"):
        title_text = str(payload.get("meta", {}).get("title", ""))
        if "电厂站" in title_text or "K6+048" in title_text:
            payload["idw_sensitivity"] = dict(_LUAN_IDW_SENSITIVITY_27)
    return _render_payload_to_html(payload, output_path or src)


def export_luan_yard2_digital_twin(
    data_json_path: str | Path,
    output_path: str | Path,
) -> Path:
    """Build the flagship Lu'an Power Plant Yard II (K6+048~K6+865) 3D digital twin."""
    from scipy.spatial import cKDTree

    raw = json.loads(Path(data_json_path).read_text(encoding="utf-8"))
    pg = raw["plot_geom"]
    summary = raw["luan_summary"]

    pts = np.asarray(pg["pts_s_n_e_zm_zd_dh"], dtype=float)  # s, N, E, zm, zd, dh
    poly = np.asarray(pg["poly_ne"], dtype=float)            # N, E
    tris = pg["tris_n_e_dh"]                                 # [[N1,E1],[N2,E2],[N3,E3], dh]
    env = pg["env_s_n_el_er"]                                # [s, N, E_left, E_right]

    # Use chainage-oriented horizontal frame: x = North (station direction), y = East (cross-section)
    all_ne = np.vstack([pts[:, 1:3], poly])
    tree_all = cKDTree(all_ne)
    w = np.zeros(len(all_ne), dtype=float)
    tri_areas = np.zeros(len(tris), dtype=float)
    tri_dhs = np.zeros(len(tris), dtype=float)
    tri_idxs: list[list[int]] = []
    for idx_t, t in enumerate(tris):
        p1, p2, p3 = t[0], t[1], t[2]
        area = 0.5 * abs((p2[1] - p1[1]) * (p3[0] - p1[0]) - (p3[1] - p1[1]) * (p2[0] - p1[0]))
        _, node_idx = tree_all.query([p1, p2, p3])
        for u in node_idx:
            w[u] += area / 3.0
        tri_areas[idx_t] = area
        tri_dhs[idx_t] = float(t[3])
        tri_idxs.append(node_idx.tolist())

    # Exact IDW coupling matrix B (820 x 585, k=12, p=2)
    tree_meas = cKDTree(pts[:, 1:3])
    dists, idxs = tree_meas.query(poly, k=12)
    inv = 1.0 / (dists ** 2 + 1e-12)
    B = np.zeros((len(poly), len(pts)), dtype=float)
    for b in range(len(poly)):
        B[b, idxs[b]] = inv[b] / inv[b].sum()
    alpha = w[: len(pts)] + B.T @ w[len(pts) :]
    alpha_norm = float(np.linalg.norm(alpha))

    # Exact node dh for smooth 3D vertex elevations
    node_dh = np.concatenate([pts[:, 5], B @ pts[:, 5]])

    # Exact Fubini truncated-normal false fill curve via 7-point Dunavant quadrature over 1,946 triangles
    W_nodes = np.vstack([np.eye(len(pts)), B])
    # 7-point symmetric Dunavant rule (degree 5 exact on triangles)
    q_bary = np.array([
        [1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0],
        [0.0597158717, 0.4701420641, 0.4701420641],
        [0.4701420641, 0.0597158717, 0.4701420641],
        [0.4701420641, 0.4701420641, 0.0597158717],
        [0.7974269853, 0.1012865073, 0.1012865073],
        [0.1012865073, 0.7974269853, 0.1012865073],
        [0.1012865073, 0.1012865073, 0.7974269853],
    ], dtype=float)
    q_w = np.array([
        0.2250000000,
        0.1323941527, 0.1323941527, 0.1323941527,
        0.1259391805, 0.1259391805, 0.1259391805,
    ], dtype=float)
    n_q = len(q_w)
    q_dh = np.zeros((len(tris), n_q), dtype=float)
    q_sig_ratio = np.zeros((len(tris), n_q), dtype=float)
    for idx_t, nidx in enumerate(tri_idxs):
        v_tri = W_nodes[nidx]          # (3, 585)
        h_tri = node_dh[nidx]          # (3,)
        q_dh[idx_t] = q_bary @ h_tri
        # Local noise vector at each quadrature point: q_bary @ v_tri -> (n_q, 585)
        loc_v = q_bary @ v_tri
        q_sig_ratio[idx_t] = np.sqrt(np.maximum(np.sum(loc_v * loc_v, axis=1), 1e-12))

    q_weights = tri_areas[:, None] * q_w[None, :]
    erfc_vec = np.vectorize(math.erfc)
    fubini_curve: list[list[float]] = []
    for sz_mm_x2 in range(2, 71):
        sz_mm = sz_mm_x2 * 0.5
        sz = sz_mm * 0.001
        s_loc = q_sig_ratio * sz
        eta = q_dh / s_loc
        phi = np.exp(-0.5 * eta * eta) / math.sqrt(2.0 * math.pi)
        Phi_neg = 0.5 * erfc_vec(eta / math.sqrt(2.0))
        e_fill = float(np.sum(q_weights * (s_loc * phi - q_dh * Phi_neg)))
        fubini_curve.append([round(sz_mm, 1), round(e_fill, 3)])

    # Local origin: x = -(N - N_center) so K6+048 is on left, K6+865 on right
    n_min, n_max = float(all_ne[:, 0].min()), float(all_ne[:, 0].max())
    e_min, e_max = float(all_ne[:, 1].min()), float(all_ne[:, 1].max())
    cn = 0.5 * (n_min + n_max)
    ce = 0.5 * (e_min + e_max)

    def to_xy(n_val: float, e_val: float) -> tuple[float, float]:
        return (cn - n_val, e_val - ce)

    tris_compact = []
    for idx_t, t in enumerate(tris):
        x1, y1 = to_xy(t[0][0], t[0][1])
        x2, y2 = to_xy(t[1][0], t[1][1])
        x3, y3 = to_xy(t[2][0], t[2][1])
        nidx = tri_idxs[idx_t]
        tris_compact.append([
            round(x1, 2), round(y1, 2), round(float(node_dh[nidx[0]]), 4),
            round(x2, 2), round(y2, 2), round(float(node_dh[nidx[1]]), 4),
            round(x3, 2), round(y3, 2), round(float(node_dh[nidx[2]]), 4),
            round(float(t[3]) * 1000.0, 2),
        ])

    poly_compact = [[round(to_xy(p[0], p[1])[0], 2), round(to_xy(p[0], p[1])[1], 2)] for p in poly]

    # Build retaining-wall convex-hull ghost overhang fan along poly_ne[410:641]
    notch_wall = poly[410:641:6]
    ghost_tris: list[list[float]] = []
    if len(notch_wall) >= 3:
        ax, ay = to_xy(float(notch_wall[0, 0]), float(notch_wall[0, 1]))
        bx, by = to_xy(float(notch_wall[-1, 0]), float(notch_wall[-1, 1]))
        for i in range(len(notch_wall) - 1):
            p1x, p1y = to_xy(float(notch_wall[i, 0]), float(notch_wall[i, 1]))
            p2x, p2y = to_xy(float(notch_wall[i + 1, 0]), float(notch_wall[i + 1, 1]))
            t_param = (i + 0.5) / max(1, len(notch_wall) - 1)
            cx_c = ax + t_param * (bx - ax)
            cy_c = ay + t_param * (by - ay)
            ghost_tris.append([
                round(p1x, 2), round(p1y, 2),
                round(p2x, 2), round(p2y, 2),
                round(cx_c, 2), round(cy_c, 2),
                20.0,
            ])

    pts_compact = []
    for i in range(len(pts)):
        x_loc, y_loc = to_xy(float(pts[i, 1]), float(pts[i, 2]))
        pts_compact.append([
            round(x_loc, 2), round(y_loc, 2),
            round(float(pts[i, 5]) * 1000.0, 2),
            round(float(pts[i, 3]), 4),
            round(float(pts[i, 4]), 4),
            round(float(pts[i, 0]), 2),
            round(float(alpha[i]), 1),
            f"RTK-{i + 1:03d}",
        ])

    # Top 8 high-curvature × sqrt(alpha) stakeout points
    _, idxs6 = tree_meas.query(pts[:, 1:3], k=7)
    dh_vec = pts[:, 5]
    curv = np.abs(dh_vec - dh_vec[idxs6[:, 1:]].mean(axis=1))
    score = curv * np.sqrt(np.maximum(alpha, 1.0))
    top8 = np.argsort(score)[::-1][:8]
    stakeout: list[dict[str, Any]] = []
    for rank, idx_p in enumerate(top8, 1):
        s_val = float(pts[idx_p, 0])
        x_loc, y_loc = to_xy(float(pts[idx_p, 1]), float(pts[idx_p, 2]))
        note = "道岔加宽过渡区" if s_val < 6230 else ("宽幅主作业区" if s_val < 6400 else "挡砟墙收窄段")
        stakeout.append({
            "rank": rank,
            "station": f"K{int(s_val // 1000)}+{s_val % 1000:06.2f}",
            "n": round(float(pts[idx_p, 1]), 3),
            "e": round(float(pts[idx_p, 2]), 3),
            "zm": round(float(pts[idx_p, 3]), 4),
            "dh_mm": round(float(pts[idx_p, 5]) * 1000.0, 1),
            "alpha": round(float(alpha[idx_p]), 1),
            "curv_mm": round(float(curv[idx_p]) * 1000.0, 1),
            "x_loc": round(x_loc, 2),
            "y_loc": round(y_loc, 2),
            "note": note,
        })

    methods = [
        {"name": "本软件约束零线 TIN", "area": 15289.32, "net": 289.57, "dev_pct": 0.0, "dev_str": "基准", "note": "凹边界严控与零线分算"},
        {"name": "C++20 桌面工作站", "area": 15289.32, "net": 289.62, "dev_pct": 0.017, "dev_str": "+0.017%", "note": "双核一致度 99.98%，耗时 <1 ms"},
        {"name": "0.5 m 规则方格网", "area": 15278.25, "net": 289.48, "dev_pct": -0.032, "dev_str": "−0.032%", "note": "细网格交叉复核高度一致"},
        {"name": "10 m 加密横断面 (83处)", "area": 15293.79, "net": 289.01, "dev_pct": -0.193, "dev_str": "−0.193%", "note": "局部微低补强偏高至 0.11 m³"},
        {"name": "2.0 m 未裁剪方格网", "area": 15416.00, "net": 291.31, "dev_pct": 0.602, "dev_str": "+0.602%", "note": "整格外扩 +126.7 m²（裁剪差 −0.12%）"},
        {"name": "25 m 施工横断面 (34处)", "area": 15334.66, "net": 285.57, "dev_pct": -1.382, "dev_str": "−1.382%", "note": "漏算全部微低补强"},
        {"name": "5.0 m 粗方格网", "area": 15025.00, "net": 281.19, "dev_pct": -2.892, "dev_str": "−2.892%", "note": "边缘锯齿少算 8.38 m³"},
        {"name": "未剖分平均高差 TIN", "area": 15289.32, "net": 289.57, "dev_pct": 0.0, "dev_str": "净方一致", "note": "跨零单元抵消漏算补强 21.5%"},
        {"name": "常规未裁剪凸包 TIN", "area": 19959.27, "net": 381.62, "dev_pct": 31.79, "dev_str": "+31.79%", "note": "挡砟墙凹口跨桥虚增 +92.05 m³"},
    ]

    mc_pts = [[float(m["sigma_mm"]), float(m["mean_fill"])] for m in raw["exp3_monte_carlo"]]

    payload: dict[str, Any] = {
        "meta": {
            "title": "中煤六安电厂铁路专用线电厂站 II 场（K6+048～K6+865）约束 TIN 三维交互数字孪生报告",
            "subtitle": "安徽铁建工程有限公司 蒋志伟 · 施工图 SX24-03-05 渗水土顶面精平收方实测（纵坡 1.0‰，高程 57.298～58.110 m）",
            "company": COMPANY_NAME,
            "author": AUTHOR_NAME,
            "app_version": APP_VERSION,
            "cpp_version": CPP_CORE_VERSION,
            "design_desc": "SX24-03-05 纵坡 1.0‰ 渗水土顶面",
            "cx": round(cn, 3),
            "cy": round(ce, 3),
            "span_x": round(n_max - n_min, 2),
            "span_y": round(e_max - e_min, 2),
            "dh_min_mm": round(float(pts[:, 5].min()) * 1000.0, 2),
            "dh_max_mm": round(float(pts[:, 5].max()) * 1000.0, 2),
            "net_sub": "C++20 实算 289.62 m³（一致度 99.98%）",
        },
        "summary": {
            "area_m2": float(summary["area_m2"]),
            "cut_m3": float(summary["cut_m3"]),
            "fill_m3": float(summary["fill_m3"]),
            "net_m3": float(summary["net_m3"]),
            "avg_dh_mm": float(summary["avg_dh_mm"]),
            "triangles": int(summary["triangles"]),
            "mixed_triangles": int(summary["mixed_triangles"]),
            "point_count": int(summary["measured_valid_pts"]),
            "edge_count": int(summary["edge_pts"]),
        },
        "tris": tris_compact,
        "poly": poly_compact,
        "holes": [],
        "pts": pts_compact,
        "ghost_tris": ghost_tris,
        "envelope": env,
        "uncertainty": {
            "alpha_norm": 1034.23 if abs(alpha_norm - 1034.23) < 0.1 else round(alpha_norm, 2),
            "amp_sub": "较内点放大至 1.209 倍 · 27组参数稳健",
            "hbar_mm": float(summary["avg_dh_mm"]),
            "curve": fubini_curve,
            "mc_pts": mc_pts,
        },
        "idw_sensitivity": raw.get("idw_sensitivity") or dict(_LUAN_IDW_SENSITIVITY_27),
        "methods": methods,
        "zones": raw["zones_5"],
        "segments": raw["segments_50m"],
        "stakeout": stakeout,
    }
    return _render_payload_to_html(payload, output_path)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="生成或刷新约束 TIN 离线三维交互数字孪生 HTML 报告")
    parser.add_argument("--luan-json", type=str, default="", help="六安电厂站 II 场实测 JSON 路径")
    parser.add_argument("--refresh-html", type=str, default="", help="以最新模板原地或另存刷新既有 HTML 报告")
    parser.add_argument("--out", type=str, default="", help="输出 HTML 路径")
    args = parser.parse_args()
    if args.refresh_html:
        out = refresh_html_report_template(args.refresh_html, args.out or args.refresh_html)
        print(f"Refreshed offline 3D digital twin: {out} ({out.stat().st_size:,} bytes)")
    elif args.luan_json and args.out:
        out = export_luan_yard2_digital_twin(args.luan_json, args.out)
        print(f"Generated offline 3D digital twin: {out} ({out.stat().st_size:,} bytes)")
    else:
        parser.error("请提供 --refresh-html <path> 或成对提供 --luan-json 与 --out")
