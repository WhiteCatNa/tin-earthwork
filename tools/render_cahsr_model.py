#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用 Blender(Cycles) 把两期 1 m DEM 渲染成“沙盘”照片，供汇报演示使用（输出到 ppt_assets/，不入库）。

用法：python tools/render_cahsr_model.py [镜头名 ...] [--draft]
依赖：pip install bpy pillow scipy（bpy 需与 Python 版本匹配）。竖向夸大 EXAG 倍，仅用于展示。
每个镜头同时输出 <镜头名>.json，记录若干地物在画面中的位置（0～1），供 PPT 标注对位。
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector
from PIL import Image
from scipy.ndimage import distance_transform_edt, gaussian_filter, zoom

CAHSR = Path(__file__).resolve().parents[1] / "docs" / "paper_cahsr"
OUT = CAHSR / "ppt_assets"
RAW = OUT / "raw"  # 渲染原图；提亮后的成品放在 OUT
EXPO = 0.55
EXAG, S, UP = 2.5, 0.01, 2  # 竖向夸大；1 单位 = 100 m；网格加密倍数
X0, X1, Y0, Y1 = 30, 1000, 50, 600  # 取用范围（相对 DEM 西南角，m）
THICK = 26.0  # 底座厚度（m，已含夸大）

d = np.load(CAHSR / "public_data" / "cahsr_american_ave_2019_2021.npz")
ORG = np.array([d["xs"][0], d["ys"][0]], float)
BASE = float(np.median(d["z2019"]))
Z = {k: (gaussian_filter(d[n].astype(float), 0.55) - BASE) * EXAG for k, n in (("2019", "z2019"), ("2021", "z2021_aligned"))}
ring = np.array(json.loads((CAHSR / "public_data" / "cahsr_case1b.tinproj.json").read_text(encoding="utf-8"))["boundary"]) - ORG


def srgb(h: str) -> np.ndarray:
    c = np.array([int(h[k:k + 2], 16) for k in (0, 2, 4)]) / 255
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def inside_mask() -> np.ndarray:
    from PIL import ImageDraw
    im = Image.new("L", (1060 * 4, 620 * 4))
    ImageDraw.Draw(im).polygon([(x * 4 + 2, y * 4 + 2) for x, y in ring], fill=255)
    return np.asarray(im.resize((1060, 620), Image.LANCZOS)) / 255.0


def material(name, color=None, rough=0.85, vcol=False):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Roughness"].default_value = rough
    b.inputs["Specular IOR Level"].default_value = 0.25
    if vcol:
        a = m.node_tree.nodes.new("ShaderNodeVertexColor")
        a.layer_name = "col"
        m.node_tree.links.new(a.outputs["Color"], b.inputs["Base Color"])
    else:
        b.inputs["Base Color"].default_value = (*srgb(color), 1)
    return m


def terrain(key: str, paint: bool):
    if key.startswith("thin_"):  # 抽稀对比：0.5 m 网格上的局部地形面，移到原点附近
        z = (np.load(OUT / "thin_surfaces.npz")[key[5:]] - BASE) * EXAG
        ny, nx = z.shape
        gx, gy = np.meshgrid(np.arange(nx) * 0.5, np.arange(ny) * 0.5)
    else:
        z = zoom(Z[key][Y0:Y1, X0:X1], UP, order=1)
        ny, nx = z.shape
        gx, gy = np.meshgrid(np.linspace(X0, X1 - 1, nx), np.linspace(Y0, Y1 - 1, ny))
    top = np.c_[gx.ravel(), gy.ravel(), z.ravel()] * S
    # 顶面 + 四周侧壁
    idx = np.arange(nx * ny).reshape(ny, nx)
    q = np.stack([idx[:-1, :-1], idx[:-1, 1:], idx[1:, 1:], idx[1:, :-1]], -1).reshape(-1, 4)
    loop = np.r_[idx[0, :-1], idx[:-1, -1], idx[-1, :0:-1], idx[:0:-1, 0]]
    low = top[loop].copy()
    low[:, 2] = -THICK * S
    k, n0 = len(loop), len(top)
    a, b = np.arange(k), (np.arange(k) + 1) % k
    # 侧壁用独立顶点，保证棱线清晰
    wall_v = np.vstack([top[loop], low])
    wall_f = np.stack([n0 + a, n0 + k + a, n0 + k + b, n0 + b], -1)
    v, f = np.vstack([top, wall_v]), np.vstack([q, wall_f])
    me = bpy.data.meshes.new(key)
    me.vertices.add(len(v)); me.vertices.foreach_set("co", v.astype(np.float32).ravel())
    me.loops.add(f.size); me.loops.foreach_set("vertex_index", f.astype(np.int32).ravel())
    me.polygons.add(len(f)); me.polygons.foreach_set("loop_start", np.arange(0, f.size, 4, dtype=np.int32))
    me.polygons.foreach_set("use_smooth", np.r_[np.ones(len(q), bool), np.zeros(k, bool)])
    me.update(calc_edges=True)

    c = np.tile(srgb("AFABA2"), (len(v), 1))
    rel = (z - gaussian_filter(z, 14)).ravel()
    c[:n0] *= np.clip(1 + 0.10 * rel, 0.78, 1.12)[:, None]
    if paint:
        h = d["h_cut_pos"].astype(float) * (distance_transform_edt(inside_mask() < 0.5) < 9)  # 略外扩，盖住路堤端头
        h = zoom(gaussian_filter(h, 0.5)[Y0:Y1, X0:X1], UP, order=1).ravel()
        t = np.clip((np.abs(h) - 0.22) / 0.16, 0, 1)[:, None]
        tone = np.clip(np.abs(h) / 9, 0, 1)[:, None]
        fill = srgb("6F9DC0") * (1 - tone) + srgb("2A5F8C") * tone
        cut = srgb("CB8068") * (1 - tone) + srgb("A8442C") * tone
        c[:n0] = c[:n0] * (1 - t) + np.where((h > 0)[:, None], cut, fill) * t
    c[n0:] = srgb("8E8A81")
    at = me.color_attributes.new("col", "FLOAT_COLOR", "POINT")
    at.data.foreach_set("color", np.c_[c, np.ones(len(c))].astype(np.float32).ravel())
    ob = bpy.data.objects.new(key, me)
    me.materials.append(material("石膏" + key, vcol=True))
    bpy.context.scene.collection.objects.link(ob)
    return ob


def height(key, x, y):
    return Z[key][int(round(y)), int(round(x))]


def scene(res, samples, floor="FFFFFF", sun=222, cutout=False):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = samples
    sc.cycles.use_adaptive_sampling = True
    sc.cycles.adaptive_threshold = 0.02
    sc.cycles.use_denoising = True
    sc.cycles.max_bounces = 5
    sc.render.resolution_x, sc.render.resolution_y = res
    sc.render.image_settings.file_format = "PNG"
    sc.view_settings.view_transform = "AgX"
    sc.view_settings.look = "AgX - Medium High Contrast"
    sc.view_settings.exposure = EXPO
    w = bpy.data.worlds.new("w")
    sc.world = w
    w.use_nodes = True
    w.node_tree.nodes["Background"].inputs["Color"].default_value = (0.90, 0.95, 1.0, 1)
    w.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.6
    L = bpy.data.lights.new("sun", "SUN")
    L.energy, L.angle, L.color = 4.2, math.radians(1.6), (1.0, 0.95, 0.88)
    lo = bpy.data.objects.new("sun", L)
    lo.rotation_euler = (math.radians(66), 0, math.radians(sun))  # 默认西北方向低角度光
    sc.collection.objects.link(lo)
    bpy.ops.mesh.primitive_plane_add(size=400, location=(5, 3, -THICK * S))
    bpy.context.object.data.materials.append(material("台面", floor, 0.9))
    if cutout:  # 背景透明，只留投影，便于放在白底页面上
        sc.render.film_transparent = True
        bpy.context.object.is_shadow_catcher = True
    return sc


def camera(sc, pos, look, lens, shift=(0, 0), fstop=None, ortho=None):
    c = bpy.data.cameras.new("cam")
    c.lens, c.shift_x, c.shift_y = lens, *shift
    c.clip_end = 1000
    o = bpy.data.objects.new("cam", c)
    p, q = Vector([v * S for v in pos]), Vector([v * S for v in look])
    o.location = p
    o.rotation_euler = (q - p).to_track_quat("-Z", "Y").to_euler()
    if ortho:  # 正射平面图，ortho 为画面宽度（m）
        c.type, c.ortho_scale = "ORTHO", ortho * S
        o.rotation_euler = (0, 0, 0)
    if fstop:
        c.dof.use_dof, c.dof.aperture_fstop, c.dof.focus_distance = True, fstop, (q - p).length
    sc.collection.objects.link(o)
    sc.camera = o
    return o


MARKS = {"西引道": (235, 92), "东引道": (505, 92), "取土坑": (590, 195), "跨线缺口": (372, 92), "坡脚零线": (270, 47), "农田": (330, 5), "高铁线": (392, 20),
         "北坡脚": (520, 128), "西边沟": (215, 55)}
SHOTS = {
    "cover": dict(key="2021", paint=True, pos=(200, -640, 500), look=(478, 225, 0), lens=44, shift=(0.0, 0.135)),
    "site_2019": dict(key="2019", paint=False, pos=(420, -470, 760), look=(512, 285, 0), lens=42, shift=(0, 0.045)),
    "site_2021": dict(key="2021", paint=True, pos=(420, -470, 760), look=(512, 285, 0), lens=42, shift=(0, 0.045)),
    "gap": dict(key="2021", paint=True, pos=(285, -30, 120), look=(500, 225, 12), lens=31, shift=(0, 0.065)),
    "end": dict(key="2021", paint=True, pos=(1010, -330, 330), look=(560, 250, 0), lens=36, shift=(0, 0.16)),
    "plan": dict(key="2021", paint=True, pos=(508, 288, 3000), look=(508, 288, 0), lens=50, shift=(0, 0), ortho=840),
    "plan_gray": dict(key="2021", paint=False, pos=(508, 288, 3000), look=(508, 288, 0), lens=50, shift=(0, 0), ortho=840),
    **{f"thin_{k}": dict(key=f"thin_{k}", paint=False, pos=(-105, -150, 165), look=(62, 62, -4), lens=52, shift=(0, 0), res=(1500, 1200), sun=262, cutout=True) for k in ("full", "adaptive", "grid")},
}


def finish(n: str) -> None:
    """提亮并略加反差；带透明背景的存 PNG，其余存 JPG。"""
    im = Image.open(RAW / f"{n}.png")
    a = np.asarray(im.convert("RGBA")).astype(np.float32) / 255
    c = np.clip(a[..., :3] * 1.105, 0, 1)
    c = np.clip(c + 0.10 * (c - 0.55) * (1 - np.abs(2 * c - 1)), 0, 1)
    g = c @ np.array([0.30, 0.59, 0.11], np.float32)
    c = np.clip(g[..., None] + 0.86 * (c - g[..., None]), 0, 1)
    if n in ("gap", "end"):  # 地面尽头以上补成地面色，标题后面不留分界线
        k = int((0.145 if n == "gap" else 0.03) * c.shape[0])
        c[:k] = c[k:k + 40].mean((0, 1))
        c[k:k + 60] = c[:1, :1] + (c[k:k + 60] - c[:1, :1]) * np.linspace(0, 1, 60)[:, None, None]
    if im.mode == "RGBA" and a[..., 3].min() < 0.99:
        al, w = a[..., 3], a.shape[1]  # 只对半透明的影子做边缘渐隐，避免在画框处被切断
        h = a.shape[0]
        d = np.minimum(np.minimum(np.arange(w), np.arange(w)[::-1])[None] / (0.14 * w), np.minimum(np.arange(h), np.arange(h)[::-1])[:, None] / (0.14 * h))
        al = np.where(al < 0.985, al * np.clip(d, 0, 1) ** 1.5, al)
        Image.fromarray((np.dstack([c, al]) * 255 + 0.5).astype(np.uint8)).save(OUT / f"{n}.png")
    else:
        Image.fromarray((c * 255 + 0.5).astype(np.uint8)).save(OUT / f"{n}.jpg", quality=93, subsampling=0)


def main() -> None:
    draft = "--draft" in sys.argv
    names = [a for a in sys.argv[1:] if not a.startswith("--")] or list(SHOTS)
    RAW.mkdir(parents=True, exist_ok=True)
    for n in names:
        if "--finish" in sys.argv:  # 只重做调色
            finish(n)
            continue
        s = SHOTS[n]
        rx, ry = s.get("res", (2560, 1440))
        sc = scene((rx // 3, ry // 3) if draft else (rx, ry), 24 if draft else 64, sun=s.get("sun", 222), cutout=s.get("cutout", False))
        if "--marks" not in sys.argv:
            terrain(s["key"], s["paint"])
        cam = camera(sc, s["pos"], s["look"], s["lens"], s["shift"], s.get("fstop"), s.get("ortho"))
        sc.render.filepath = str(RAW / f"{n}.png")
        bpy.context.view_layer.update()
        if not n.startswith("thin_"):
            marks = {}
            for m, (x, y) in MARKS.items():  # 工点局部坐标（m）→ 画面位置
                x, y = x + 119.5, y + 119.5
                u = world_to_camera_view(sc, cam, Vector((x * S, y * S, height(s["key"], x, y) * S)))
                marks[m] = [round(u.x, 4), round(1 - u.y, 4)]
            (OUT / f"{n}.json").write_text(json.dumps(marks, ensure_ascii=False), encoding="utf-8")
        if "--marks" in sys.argv:
            continue
        bpy.ops.render.render(write_still=True)
        finish(n)
        print("完成", n, flush=True)


if __name__ == "__main__":
    main()
