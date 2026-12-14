"""Wave 1 (#97) DXF / 地形图 / LAS 点云 / 设计面导入对抗测试（纯合成确定性数据）。"""
from __future__ import annotations

import math
import struct
from pathlib import Path

import numpy as np
import pytest

from utils.design_import import import_design_points_from_dxf, read_design_points
from utils.dxf_io import (
    ARC_SAGITTA_TOLERANCE,
    import_boundary_from_dxf,
    import_holes_from_dxf,
    parse_dxf_polylines,
)
from utils.terrain_import import (
    KIND_CONTOUR,
    KIND_POINT,
    KIND_TEXT,
    LasCloud,
    THIN_ADAPTIVE,
    THIN_CENTER,
    THIN_LOWEST,
    adaptive_thin,
    build_terrain_points,
    cloud_points,
    read_las,
    scan_dxf_terrain,
    suggest_cell,
    thin_cloud,
)


def _dxf(entities: str) -> str:
    return f"0\nSECTION\n2\nENTITIES\n{entities}0\nENDSEC\n0\nEOF\n"


def _write_las_custom(
    path: Path,
    xyz,
    classes,
    *,
    version=(1, 2),
    point_format=1,
    header_size=None,
    offset_to_data=None,
    record_len=None,
    scale=(0.001, 0.001, 0.001),
    offset=(1000.0, 2000.0, 0.0),
    legacy_count=None,
    ext_count=None,
) -> Path:
    rec_default = {0: 20, 1: 28, 6: 30}[point_format]
    rec_len = rec_default if record_len is None else record_len
    hdr_size = (375 if version >= (1, 4) else 227) if header_size is None else header_size
    off_data = hdr_size if offset_to_data is None else offset_to_data
    header = bytearray(max(hdr_size, 227))
    header[0:4] = b"LASF"
    header[24], header[25] = version
    struct.pack_into("<H", header, 94, hdr_size)
    struct.pack_into("<I", header, 96, off_data)
    header[104] = point_format
    struct.pack_into("<H", header, 105, rec_len)
    leg_n = (0 if version >= (1, 4) else len(xyz)) if legacy_count is None else legacy_count
    struct.pack_into("<I", header, 107, leg_n)
    struct.pack_into("<3d", header, 131, *scale)
    struct.pack_into("<3d", header, 155, *offset)
    if version >= (1, 4) and len(header) >= 255:
        ext_n = len(xyz) if ext_count is None else ext_count
        struct.pack_into("<Q", header, 247, ext_n)
    body = bytearray()
    for (x, y, z), cls in zip(xyz, classes):
        rec = bytearray(max(rec_len, 12))
        if all(s > 0 for s in scale):
            struct.pack_into("<3i", rec, 0, *(round((v - o) / s) for v, o, s in zip((x, y, z), offset, scale)))
        cls_off = 16 if point_format >= 6 else 15
        if cls_off < len(rec):
            rec[cls_off] = cls
        body += rec[:rec_len]
    pad = bytearray(max(0, off_data - len(header)))
    path.write_bytes(bytes(header) + bytes(pad) + bytes(body))
    return path


# ---------------------------------------------------------------------------
# 1. dxf_io.py: 极端凸度、OCS 镜像、SPLINE、畸形组码与二进制拦截
# ---------------------------------------------------------------------------

def test_dxf_extreme_bulge_no_nan_or_cancellation(tmp_path: Path):
    # 1) 极小凸度大半径（chord=1e6, bulge=1e-11）不发生灾难性抵消或死循环
    tiny_bulge = (
        "0\nLWPOLYLINE\n8\nBOUNDARY\n90\n4\n70\n1\n"
        "10\n0\n20\n0\n42\n1e-11\n"
        "10\n1000000\n20\n0\n"
        "10\n1000000\n20\n1000\n"
        "10\n0\n20\n1000\n"
    )
    p1 = tmp_path / "tiny_bulge.dxf"
    p1.write_text(_dxf(tiny_bulge), encoding="utf-8")
    ring1 = import_boundary_from_dxf(p1)
    assert len(ring1) >= 4
    assert all(math.isfinite(x) and math.isfinite(y) for x, y in ring1)

    # 2) 近 360° 优弧 + 极大溢出凸度（bulge=4e307）绝不产生 NaN/Inf
    huge_bulge = (
        "0\nLWPOLYLINE\n8\nBOUNDARY\n90\n4\n70\n1\n"
        "10\n0\n20\n0\n42\n4e307\n"
        "10\n10\n20\n0\n42\n1e8\n"
        "10\n10\n20\n10\n"
        "10\n0\n20\n10\n"
    )
    p2 = tmp_path / "huge_bulge.dxf"
    p2.write_text(_dxf(huge_bulge), encoding="utf-8")
    ring2 = import_boundary_from_dxf(p2)
    assert len(ring2) >= 4
    assert all(math.isfinite(x) and math.isfinite(y) for x, y in ring2)


def test_dxf_mirrored_ocs_lwpolyline_and_2d_polyline(tmp_path: Path):
    # 镜像挤压法向量 (0, 0, -1)：WCS x = -x_ocs, y = y_ocs, z = -z_ocs
    lw_mirror = (
        "0\nLWPOLYLINE\n8\nBOUNDARY\n90\n4\n70\n1\n38\n-12.5\n"
        "210\n0\n220\n0\n230\n-1\n"
        "10\n10\n20\n0\n"
        "10\n20\n20\n0\n"
        "10\n20\n20\n5\n"
        "10\n10\n20\n5\n"
    )
    p = tmp_path / "mirror_lw.dxf"
    p.write_text(_dxf(lw_mirror), encoding="utf-8")
    (poly,) = parse_dxf_polylines(p)
    xs = [pt[0] for pt in poly.points]
    assert xs == pytest.approx([-10.0, -20.0, -20.0, -10.0])
    assert poly.elevation == pytest.approx(12.5)

    # 2D POLYLINE 带镜像 OCS
    pl_mirror = (
        "0\nPOLYLINE\n8\nBOUNDARY\n66\n1\n70\n1\n30\n-8.0\n"
        "210\n0\n220\n0\n230\n-1\n"
        "0\nVERTEX\n8\nBOUNDARY\n10\n1\n20\n0\n"
        "0\nVERTEX\n8\nBOUNDARY\n10\n4\n20\n0\n"
        "0\nVERTEX\n8\nBOUNDARY\n10\n4\n20\n3\n"
        "0\nSEQEND\n"
    )
    p2 = tmp_path / "mirror_pl.dxf"
    p2.write_text(_dxf(pl_mirror), encoding="utf-8")
    (poly2,) = parse_dxf_polylines(p2)
    assert [pt[0] for pt in poly2.points] == pytest.approx([-1.0, -4.0, -4.0])


def test_dxf_spline_nurbs_and_malformed_fallback(tmp_path: Path):
    # 标准二次闭/开 B-Spline（degree=2, 4 控制点, 7 节点）+ 畸形权重回退拟合点
    spline_ok = (
        "0\nSPLINE\n8\nBOUNDARY\n70\n1\n71\n2\n72\n7\n73\n4\n"
        "40\n0\n40\n0\n40\n0\n40\n0.5\n40\n1\n40\n1\n40\n1\n"
        "10\n0\n20\n0\n10\n10\n20\n0\n10\n10\n20\n10\n10\n0\n20\n10\n"
    )
    p = tmp_path / "spline.dxf"
    p.write_text(_dxf(spline_ok), encoding="utf-8")
    polys = parse_dxf_polylines(p)
    assert len(polys) == 1 and len(polys[0].points) >= 4
    assert all(math.isfinite(x) and math.isfinite(y) for x, y in polys[0].points)

    # 畸形负权重 + 缺失节点，提供拟合点 (11/21) 应安全回退拟合点
    spline_bad = (
        "0\nSPLINE\n8\nBOUNDARY\n70\n1\n71\n3\n"
        "41\n-5.0\n"
        "10\n0\n20\n0\n"
        "11\n0\n21\n0\n11\n10\n21\n0\n11\n10\n21\n10\n11\n0\n21\n10\n"
    )
    p_bad = tmp_path / "spline_bad.dxf"
    p_bad.write_text(_dxf(spline_bad), encoding="utf-8")
    polys_bad = parse_dxf_polylines(p_bad)
    assert len(polys_bad) == 1 and len(polys_bad[0].points) >= 4


def test_dxf_malformed_binary_nul_missing_seqend_mesh_and_degenerate_ring(tmp_path: Path):
    # 二进制 DXF 头与含 NUL 字节必须拦截
    bin_dxf = tmp_path / "bin.dxf"
    bin_dxf.write_bytes(b"AutoCAD Binary DXF\r\n\x1a\x00rest")
    with pytest.raises(ValueError):
        parse_dxf_polylines(bin_dxf)

    nul_dxf = tmp_path / "nul.dxf"
    nul_dxf.write_bytes(b"0\nSECTION\x00\n2\nENTITIES\n")
    with pytest.raises(ValueError):
        parse_dxf_polylines(nul_dxf)

    # 缺失 SEQEND 后接 POINT + 缺组码 20 + 负标志 70=-1 + 多面网格 70=64 + 退化零面积环
    tricky = (
        # 多面网格 70=64 绝不能被选为边界
        "0\nPOLYLINE\n8\nBOUNDARY\n66\n1\n70\n64\n"
        "0\nVERTEX\n8\nBOUNDARY\n10\n0\n20\n0\n70\n192\n"
        "0\nVERTEX\n8\nBOUNDARY\n10\n500\n20\n0\n70\n192\n"
        "0\nVERTEX\n8\nBOUNDARY\n10\n500\n20\n500\n70\n192\n"
        "0\nSEQEND\n"
        # 连续重复退化环（零面积）不应压过真实边界
        "0\nLWPOLYLINE\n8\nBOUNDARY\n90\n4\n70\n1\n"
        "10\n0\n20\n0\n10\n0\n20\n0\n10\n1000\n20\n0\n10\n1000\n20\n0\n"
        # 缺失 SEQEND 的合法边界后紧跟远处的 POINT（不能泄漏进 POLYLINE！）
        "0\nPOLYLINE\n8\n红线\n66\n1\n70\n1\n"
        "0\nVERTEX\n8\n红线\n10\n0\n20\n0\n"
        "0\nVERTEX\n8\n红线\n10\n20\n20\n0\n"
        "0\nVERTEX\n8\n红线\n10\n20\n20\n15\n"
        "0\nVERTEX\n8\n红线\n10\n0\n20\n15\n"
        "0\nPOINT\n8\nGCD\n10\n9999\n20\n9999\n30\n50\n"
    )
    p = tmp_path / "tricky.dxf"
    p.write_text(_dxf(tricky), encoding="utf-8")
    ring = import_boundary_from_dxf(p)
    assert ring == [(0.0, 0.0), (20.0, 0.0), (20.0, 15.0), (0.0, 15.0)]
    assert (9999.0, 9999.0) not in ring

    # 挖空区零面积退化环过滤
    degen_hole = tmp_path / "degen_hole.dxf"
    degen_hole.write_text(
        _dxf(
            "0\nLWPOLYLINE\n8\nHOLE\n90\n3\n70\n1\n"
            "10\n0\n20\n0\n10\n5\n20\n0\n10\n10\n20\n0\n"
        ),
        encoding="utf-8",
    )
    assert import_holes_from_dxf(degen_hole) == []


# ---------------------------------------------------------------------------
# 2. terrain_import.py: TEXT 对齐、镜像 INSERT、SPLINE 等高线、LAS 版本头与 adaptive_thin
# ---------------------------------------------------------------------------

def test_terrain_import_text_align_mirrored_insert_spline_and_densify_guard(tmp_path: Path):
    entities = (
        # 居中对齐 TEXT：72=1 时真实位置在 11/21=(50,60)，而非 10/20=(0,0)
        "0\nTEXT\n8\nGCZJ\n72\n1\n10\n0\n20\n0\n30\n0\n11\n50\n21\n60\n31\n0\n1\n23.45\n"
        # 镜像 INSERT：230=-1 => x 取反, z 取反
        "0\nINSERT\n8\nGCD\n2\nGC200\n210\n0\n220\n0\n230\n-1\n10\n15\n20\n25\n30\n-18.5\n"
        # SPLINE 等高线（常量 Z=12.0）
        "0\nSPLINE\n8\nDGX\n70\n0\n71\n2\n72\n6\n73\n3\n"
        "40\n0\n40\n0\n40\n0\n40\n1\n40\n1\n40\n1\n"
        "10\n0\n20\n0\n30\n12.0\n10\n10\n20\n5\n30\n12.0\n10\n20\n20\n0\n30\n12.0\n"
    )
    p = tmp_path / "terrain_adv.dxf"
    p.write_text(_dxf(entities), encoding="utf-8")
    sources = scan_dxf_terrain(p)
    by_key = {(s.layer, s.kind): s for s in sources}
    assert by_key[("GCZJ", KIND_TEXT)].points == [(50.0, 60.0, 23.45)]
    assert by_key[("GCD", KIND_POINT)].points == [(-15.0, 25.0, 18.5)]
    assert ("DGX", KIND_CONTOUR) in by_key
    assert len(by_key[("DGX", KIND_CONTOUR)].lines[0]) >= 3

    # 极小 spacing=1e-6 必须在 OOM 前快速报取点过多
    long_line = _dxf("0\nLWPOLYLINE\n8\nDGX\n90\n2\n38\n10\n10\n0\n20\n0\n10\n50000\n20\n0\n")
    p_long = tmp_path / "long_dgx.dxf"
    p_long.write_text(long_line, encoding="utf-8")
    src_long = scan_dxf_terrain(p_long)
    with pytest.raises(ValueError, match="过多|超过"):
        build_terrain_points(src_long, [True], spacing=1e-6)


def test_las_header_attacks_las14_priority_and_adaptive_thin_nan(tmp_path: Path):
    pts = [(1000.0 + i, 2000.0 + j, 10.0 + 0.1 * i) for i in range(4) for j in range(4)]
    cls = [2] * len(pts)

    # 非法版本 2.0
    with pytest.raises(ValueError):
        read_las(_write_las_custom(tmp_path / "v20.las", pts, cls, version=(2, 0)))
    # offset < header_size
    with pytest.raises(ValueError):
        read_las(_write_las_custom(tmp_path / "badoff.las", pts, cls, offset_to_data=100))
    # scale <= 0
    with pytest.raises(ValueError):
        read_las(_write_las_custom(tmp_path / "badscale.las", pts, cls, scale=(0.0, 0.001, 0.001)))
    # 过短记录长
    with pytest.raises(ValueError):
        read_las(_write_las_custom(tmp_path / "shortrec.las", pts, cls, point_format=1, record_len=16))

    # LAS 1.4 同时存在 legacy_count 与 64-bit ext_count 时优先 64-bit count，且支持 Path 输入
    p14 = _write_las_custom(
        tmp_path / "v14.las", pts, cls, version=(1, 4), point_format=6, legacy_count=2, ext_count=len(pts)
    )
    cloud = read_las(p14)
    assert cloud.count == len(pts)

    # 截断文件
    trunc = tmp_path / "trunc.las"
    trunc.write_bytes(p14.read_bytes()[:400])
    with pytest.raises(ValueError):
        read_las(trunc)

    # LasCloud 空/None/失配 classification 防护
    c_none = LasCloud(np.array([[0.0, 0.0, 1.0]]), None, "1.2", 0)
    assert not c_none.has_ground_class
    c_mis = LasCloud(np.array([[0.0, 0.0, 1.0], [1.0, 1.0, 2.0]]), np.array([2]), "1.2", 0)
    assert not c_mis.has_ground_class

    # suggest_cell 对 NaN 与 1D 共线不崩溃
    assert math.isfinite(suggest_cell(np.array([[0.0, 0.0, 1.0], [float("nan"), 1.0, 2.0], [10.0, 0.0, 3.0]])))
    assert suggest_cell(np.array([[0.0, 0.0, 1.0], [50.0, 0.0, 2.0], [100.0, 0.0, 3.0]])) > 0.0

    # thin_cloud 极小 cell 触发 int64 溢出保护（不静默塌缩为单格）
    with pytest.raises(ValueError):
        thin_cloud(np.array([[0.0, 0.0, 1.0], [1e6, 1e6, 2.0]]), cell=1e-12, method=THIN_LOWEST)
    assert len(thin_cloud(np.array([[0.1, 0.1, 1.0], [0.9, 0.9, 2.0]]), cell=1.0, method=THIN_CENTER)) == 1

    # adaptive_thin 对 n<=3 含 NaN 必抛 ValueError，且凸包超 max_points 必拦截
    with pytest.raises(ValueError):
        adaptive_thin(np.array([[0.0, 0.0, 1.0], [1.0, 0.0, float("nan")], [0.0, 1.0, 2.0]]), tolerance=0.05)

    # 凸包有 6 个顶点但 max_points=4 应报错
    angles = np.linspace(0, 2 * math.pi, 6, endpoint=False)
    hex_xyz = np.column_stack([10.0 * np.cos(angles), 10.0 * np.sin(angles), np.zeros(6)])
    with pytest.raises(ValueError):
        adaptive_thin(hex_xyz, tolerance=0.1, max_points=4)

    # 正常 adaptive_thin 精度在容差内
    gx, gy = np.meshgrid(np.linspace(0.0, 20.0, 9), np.linspace(0.0, 20.0, 9))
    surf = np.column_stack([gx.ravel(), gy.ravel(), 5.0 + 0.5 * np.sin(gx.ravel() / 4.0)])
    kept = adaptive_thin(surf, tolerance=0.05)
    assert len(kept) >= 4 and len(kept) <= len(surf)
    pts_out = cloud_points(cloud, 2.0, THIN_ADAPTIVE, ground_only=True, tolerance=0.05)
    assert len(pts_out) >= 4


# ---------------------------------------------------------------------------
# 3. design_import.py: Polyface Mesh 70=64 保留 3D 高程、镜像 OCS、共点 XY 拦截
# ---------------------------------------------------------------------------

def test_design_import_polyface_mesh_mirrored_ocs_and_collinear_xy_rejection(tmp_path: Path):
    # PathLike + 空路径/目录/二进制拦截
    with pytest.raises(ValueError):
        read_design_points("")
    with pytest.raises(ValueError):
        read_design_points(tmp_path)

    # Polyface Mesh (70=64): VERTEX 70=192 为真实 3D 顶点，VERTEX 70=128 为面索引记录应跳过
    mesh_dxf = _dxf(
        "0\nPOLYLINE\n8\nDESIGN\n66\n1\n70\n64\n10\n0\n20\n0\n30\n0\n"
        "0\nVERTEX\n8\nDESIGN\n70\n192\n10\n0\n20\n0\n30\n12.5\n"
        "0\nVERTEX\n8\nDESIGN\n70\n192\n10\n10\n20\n0\n30\n13.0\n"
        "0\nVERTEX\n8\nDESIGN\n70\n192\n10\n0\n20\n10\n30\n13.5\n"
        "0\nVERTEX\n8\nDESIGN\n70\n128\n10\n0\n20\n0\n30\n0\n71\n1\n72\n2\n73\n3\n"
        "0\nSEQEND\n"
        # 镜像 INSERT (230=-1) => (-5, 6, 14.0)
        "0\nINSERT\n8\nGCD\n2\nPT\n210\n0\n220\n0\n230\n-1\n10\n5\n20\n6\n30\n-14.0\n"
        # 含 NaN 的 3DFACE 顶点应被安全过滤不污染结果
        "0\n3DFACE\n8\nDESIGN\n10\nnan\n20\n0\n30\n10\n11\n1\n21\n1\n31\n11\n12\n2\n22\n2\n32\n12\n13\n2\n23\n2\n33\n12\n"
    )
    p_mesh = tmp_path / "polyface.dxf"
    p_mesh.write_text(mesh_dxf, encoding="utf-8")
    pts = import_design_points_from_dxf(p_mesh)
    coords = {(round(p.x, 3), round(p.y, 3), round(p.z, 3)) for p in pts}
    assert (0.0, 0.0, 12.5) in coords
    assert (10.0, 0.0, 13.0) in coords
    assert (0.0, 10.0, 13.5) in coords
    assert (-5.0, 6.0, 14.0) in coords
    assert all(math.isfinite(p.x) and math.isfinite(p.y) and math.isfinite(p.z) for p in pts)

    # 3 个相同 (X,Y) 不同 Z 的共点必须被拦截（不能凑数通过）
    same_xy = tmp_path / "same_xy.dxf"
    same_xy.write_text(
        _dxf(
            "0\nPOINT\n8\nGCD\n10\n5\n20\n5\n30\n10\n"
            "0\nPOINT\n8\nGCD\n10\n5\n20\n5\n30\n11\n"
            "0\nPOINT\n8\nGCD\n10\n5\n20\n5\n30\n12\n"
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="不足 3 个"):
        import_design_points_from_dxf(same_xy)

    # 大极值坐标 1e308 不抛 OverflowError
    huge_xy = tmp_path / "huge_xy.dxf"
    huge_xy.write_text(
        _dxf(
            "0\nPOINT\n8\nGCD\n10\n1e308\n20\n0\n30\n10\n"
            "0\nPOINT\n8\nGCD\n10\n0\n20\n1e308\n30\n11\n"
            "0\nPOINT\n8\nGCD\n10\n0\n20\n0\n30\n12\n"
        ),
        encoding="utf-8",
    )
    try:
        pts_huge = import_design_points_from_dxf(huge_xy)
        assert all(math.isfinite(p.x) and math.isfinite(p.y) and math.isfinite(p.z) for p in pts_huge)
    except ValueError:
        pass
