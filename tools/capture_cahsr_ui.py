#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用真实工点数据（工况1B）逐步操作桌面端并截图，裁成汇报用的局部（输出到 ppt_assets/，不入库）。

用法：python tools/capture_cahsr_ui.py <ui_snapshot 可执行文件> [<tin_earthwork_cli 可执行文件>]
ui_snapshot 由 cpp/tools/ui_snapshot.cpp 编译得到；给出 CLI 时同时导出成果文件并把图纸转成图片（需要 node 版 playwright）。
"""
from __future__ import annotations

import csv
import json
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
CAHSR = ROOT / "docs" / "paper_cahsr"
PROJ, OUT = CAHSR / "public_data" / "cahsr_case1b.tinproj.json", CAHSR / "ppt_assets"
SITE = (300, 340, 1160, 615)  # 画布上工点所在范围（界面逻辑像素，截图为2倍）
SHOTS = {  # 名称: (检查器页签, 操作, {裁剪名: 范围})
    "load": (1, ["hide=result"], {"map": (187, 179, 1176, 757), "table": (1187, 72, 1588, 757)}),
    "calc": (2, ["hide=points,contours"], {"full": (0, 0, 1600, 900)}),
    "tri": (2, ["tri=auto,20", "hide=contours"], {"map": (265, 201, 1176, 757)}),
    "grid": (2, ["grid=20", "hide=points,tin,contours"], {"map": SITE}),
    "sec": (3, ["sections=20,0,26", "hide=points,tin,contours"], {"map": SITE, "plot": (1187, 418, 1588, 752)}),
}
JS = """const {chromium}=require('playwright');(async()=>{const b=await chromium.launch();
const p=await b.newPage({viewport:{width:1400,height:1000},deviceScaleFactor:2});
for(const n of ['site_plan','sections']){await p.goto('file://'+process.argv[2]+'/'+n+'.svg');await p.screenshot({path:process.argv[2]+'/'+n+'.png'});}
await b.close()})()"""


def shoot(snap: str, name: str, tmp: Path) -> str:
    tab, ops, crops = SHOTS[name]
    ppm = tmp / f"{name}.ppm"
    r = subprocess.run([snap, str(PROJ), str(ppm), "2d", "light", str(tab), "2", *ops], check=True, capture_output=True, text=True, timeout=60)
    im = Image.open(ppm)
    for part, box in crops.items():
        im.crop([2 * v for v in box]).save(OUT / f"ui_{name}_{part}.png", optimize=True)
    return f"{name}: {r.stdout.strip()}"


def grid_check(snap: str, g: int, tmp: Path) -> list:
    r = subprocess.run([snap, str(PROJ), str(tmp / f"g{g}.ppm"), "2d", "light", "2", "1", f"grid={g}"], check=True, capture_output=True, text=True, timeout=60)
    return [float(v) for v in re.search(r"grid=\S+ cut=(\S+) fill=(\S+)", r.stdout).groups()]


def exports(cli: str, tmp: Path) -> dict:
    subprocess.run([cli, "--input", str(PROJ), "--sections", "20", "--svg", "--out-dir", str(tmp / "out")], check=True, capture_output=True, timeout=60)
    (tmp / "shot.js").write_text(JS, encoding="utf-8")
    subprocess.run(["node", str(tmp / "shot.js"), str(tmp / "out")], check=True, timeout=60)
    Image.open(tmp / "out" / "site_plan.png").crop((172, 540, 1860, 1100)).save(OUT / "exp_plan.png", optimize=True)
    Image.open(tmp / "out" / "sections.png").crop((60, 240, 2380, 1640)).save(OUT / "exp_sections.png", optimize=True)
    v = {r["项目"]: r["数值"] for r in csv.DictReader(open(tmp / "out" / "summary.csv", encoding="utf-8-sig"))}
    print("导出文件：", " ".join(sorted(p.name for p in (tmp / "out").iterdir())))
    rows = {r["三角形编号"]: list(r.values()) for r in csv.DictReader(open(tmp / "out" / "detail.csv", encoding="utf-8-sig"))}
    return {"sections20": [float(v["横断面法挖方"]), float(v["横断面法填方"])], "detail": [rows[k] for k in ("0", "1", "3", "2427")]}


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        with ThreadPoolExecutor(4) as ex:
            print("\n".join(ex.map(lambda n: shoot(sys.argv[1], n, Path(d)), SHOTS)))
            vals = {f"grid{g}": f for g, f in zip((5, 10, 20), ex.map(lambda g: grid_check(sys.argv[1], g, Path(d)), (5, 10, 20)))}
        if len(sys.argv) > 2:
            vals.update(exports(sys.argv[2], Path(d)))
        (OUT / "ui_values.json").write_text(json.dumps(vals), encoding="utf-8")
        print(vals)
