#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用仓库当前代码重跑大坐标谓词与构网耗时，写入 docs/paper_cahsr/cahsr_kernel_recheck.json。

谓词三元组沿用 run_cahsr_unified_rework.run_cahsr_predicates；构网只记录耗时，
每个规模独立进程运行 1 次预热 + 3 次计时，取中位数。
"""
import json
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_cahsr_unified_rework as R  # noqa: E402

OUT = R.CAHSR_DIR / "cahsr_kernel_recheck.json"


def median_ms(cmd: list[str]) -> float:
    rows = subprocess.check_output(cmd, text=True).strip().splitlines()
    return float(np.median([float(r.split()[0]) for r in rows[1:]]))


def main() -> None:
    R.compile_bench_binary()
    npz = np.load(R.NPZ_PATH)
    xs, ys = npz["xs"].astype(float), npz["ys"].astype(float)
    preds = R.run_cahsr_predicates(xs, ys)
    for r in preds:
        for m in r["methods"].values():
            m.pop("ns")
    XX, YY = np.meshgrid(xs, ys)
    rng = np.random.default_rng(202608)
    xy = np.column_stack([XX.ravel(), YY.ravel()]) + rng.uniform(-1e-4, 1e-4, (XX.size, 2))
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        worker = Path(tmp) / "q.py"
        worker.write_text(R.qhull_worker_code(), encoding="utf-8")
        for n in (1_000, 10_000, 100_000, 600_000):
            f = Path(tmp) / f"{n}.bin"
            np.ascontiguousarray(xy[rng.choice(len(xy), n, replace=False)]).tofile(f)
            c = median_ms([str(R.BENCH_BIN), "mesh", str(f)])
            q = median_ms([sys.executable, str(worker), str(f)])
            rows.append({"n": n, "cpp_ms": c, "qhull_ms": q, "speedup": q / c})
            print(rows[-1], flush=True)
    OUT.write_text(json.dumps({"machine": platform.machine(), "system": platform.system(),
                               "predicates": preds, "meshing": rows}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
