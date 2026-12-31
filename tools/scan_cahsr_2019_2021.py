#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fast parallel HTTP-Range USGS 3DEP COG tile scanner for CAHSR Fresno CP1 (2019 vs 2021).
Caches every fetched 512x512 sub-tile locally so zero bytes are re-downloaded.
"""
from __future__ import annotations

import io
import json
import math
import struct
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "docs" / "paper_cahsr"
CACHE_DIR = OUT_DIR / "tile_cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)


def range_get(url: str, start: int, end: int) -> bytes:
    r = subprocess.run(
        ["curl", "-sS", "--fail", "--retry", "2", "--max-time", "30",
         "-r", f"{start}-{end}", url],
        capture_output=True,
        check=True,
    )
    return r.stdout


def latlon_to_utm11(lat_deg: float, lon_deg: float) -> tuple[float, float]:
    a = 6378137.0
    f = 1.0 / 298.257222101
    e2 = 2 * f - f * f
    ep2 = e2 / (1 - e2)
    k0 = 0.9996
    lon0 = math.radians(-117.0)
    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    N = a / math.sqrt(1 - e2 * math.sin(lat) ** 2)
    T = math.tan(lat) ** 2
    C = ep2 * math.cos(lat) ** 2
    A = math.cos(lat) * (lon - lon0)
    M = a * (
        (1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256) * lat
        - (3 * e2 / 8 + 3 * e2 ** 2 / 32 + 45 * e2 ** 3 / 1024) * math.sin(2 * lat)
        + (15 * e2 ** 2 / 256 + 45 * e2 ** 3 / 1024) * math.sin(4 * lat)
        - (35 * e2 ** 3 / 3072) * math.sin(6 * lat)
    )
    E = 500000.0 + k0 * N * (
        A + (1 - T + C) * A ** 3 / 6 + (5 - 18 * T + T ** 2 + 72 * C - 58 * ep2) * A ** 5 / 120
    )
    Nr = k0 * (
        M
        + N * math.tan(lat) * (
            A ** 2 / 2
            + (5 - T + 9 * C + 4 * C ** 2) * A ** 4 / 24
            + (61 - 58 * T + T ** 2 + 600 * C - 330 * ep2) * A ** 6 / 720
        )
    )
    return E, Nr


class RemoteUSGSCOG:
    def __init__(self, key: str, url: str):
        self.key = key
        self.url = url
        hdr_path = CACHE_DIR / f"{key}_hdr.bin"
        if hdr_path.exists():
            hdr = hdr_path.read_bytes()
        else:
            hdr = range_get(url, 0, 8191)
            hdr_path.write_bytes(hdr)
        assert hdr[:2] == b"II" and struct.unpack("<H", hdr[2:4])[0] == 42
        ifd_off = struct.unpack("<I", hdr[4:8])[0]
        n_ent = struct.unpack("<H", hdr[ifd_off:ifd_off + 2])[0]
        tags = {}
        pos = ifd_off + 2
        for _ in range(n_ent):
            tag, typ, cnt, val = struct.unpack("<HHII", hdr[pos:pos + 12])
            pos += 12
            tags[tag] = (typ, cnt, val)
        self.w = tags[256][2]
        self.h = tags[257][2]
        self.tw = tags[322][2]
        self.th = tags[323][2]
        self.comp = tags[259][2]
        self.pred = tags[317][2]
        self.nx = (self.w + self.tw - 1) // self.tw
        self.ny = (self.h + self.th - 1) // self.th
        n_tiles = tags[324][1]
        off_pos = tags[324][2]
        cnt_pos = tags[325][2]
        self.offsets = struct.unpack(f"<{n_tiles}I", hdr[off_pos:off_pos + 4 * n_tiles])
        self.counts = struct.unpack(f"<{n_tiles}I", hdr[cnt_pos:cnt_pos + 4 * n_tiles])
        sx, sy, _ = struct.unpack("<3d", hdr[tags[33550][2]:tags[33550][2] + 24])
        tp = struct.unpack("<6d", hdr[tags[33922][2]:tags[33922][2] + 48])
        self.x0, self.y0 = tp[3], tp[4]
        self.sx, self.sy = sx, sy
        nd_cnt, nd_off = tags[42113][1], tags[42113][2]
        self.nodata = float(hdr[nd_off:nd_off + nd_cnt].rstrip(b"\x00").decode())

    def read_tile(self, tx: int, ty: int) -> np.ndarray:
        idx = ty * self.nx + tx
        off, cnt = self.offsets[idx], self.counts[idx]
        if cnt == 0:
            return np.full((self.th, self.tw), np.nan, dtype=np.float32)
        npy_path = CACHE_DIR / f"{self.key}_{tx}_{ty}.npy"
        if npy_path.exists():
            return np.load(npy_path)
        raw = range_get(self.url, off, off + cnt - 1)
        entries = [
            (256, 4, 1, self.tw),
            (257, 4, 1, self.th),
            (258, 3, 1, 32),
            (259, 3, 1, self.comp),
            (262, 3, 1, 1),
            (273, 4, 1, 8 + 2 + 11 * 12 + 4),
            (277, 3, 1, 1),
            (278, 4, 1, self.th),
            (279, 4, 1, len(raw)),
            (317, 3, 1, self.pred),
            (339, 3, 1, 3),
        ]
        buf = bytearray(b"II*\x00" + struct.pack("<I", 8))
        buf += struct.pack("<H", len(entries))
        for t, ty_, c, v in entries:
            buf += struct.pack("<HHII", t, ty_, c, v)
        buf += struct.pack("<I", 0)
        buf += raw
        im = Image.open(io.BytesIO(buf))
        arr = np.asarray(im, dtype=np.float32).copy()
        arr[(arr == self.nodata) | (arr < -1000) | (arr > 5000)] = np.nan
        np.save(npy_path, arr)
        return arr

    def en_to_tile(self, E: float, N: float) -> tuple[int, int]:
        col = int((E - self.x0) / self.sx)
        row = int((self.y0 - N) / self.sy)
        return col // self.tw, row // self.th


TILES = {
    "x24y408": (
        "https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1m/Projects/CA_FEMAR9Fresno_2019_D20/TIFF/USGS_1M_11_x24y408_CA_FEMAR9Fresno_2019_D20.tif",
        "https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1m/Projects/CA_SanJoaquin_2021_A21/TIFF/USGS_1M_11_x24y408_CA_SanJoaquin_2021_A21.tif",
    ),
    "x25y407": (
        "https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1m/Projects/CA_FEMAR9Fresno_2019_D20/TIFF/USGS_1M_11_x25y407_CA_FEMAR9Fresno_2019_D20.tif",
        "https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1m/Projects/CA_SanJoaquin_2021_A21/TIFF/USGS_1M_11_x25y407_CA_SanJoaquin_2021_A21.tif",
    ),
    "x25y406": (
        "https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1m/Projects/CA_FEMAR9Fresno_2019_D20/TIFF/USGS_1M_11_x25y406_CA_FEMAR9Fresno_2019_D20.tif",
        "https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1m/Projects/CA_SanJoaquin_2021_A21/TIFF/USGS_1M_11_x25y406_CA_SanJoaquin_2021_A21.tif",
    ),
}

# 10 prime active CAHSR CP1 earthwork sites (2019 -> 2021)
SITES = [
    ("Shaw_SR99",        36.809, -119.855),
    ("Ashlan_SR99",      36.794, -119.840),
    ("McKinley_Olive",   36.765, -119.818),
    ("SR180_FresnoTr",   36.738, -119.799),
    ("Downtown_Sta",     36.731, -119.794),
    ("Jensen_Trench",    36.706, -119.779),
    ("Church_North",     36.692, -119.772),
    ("Cedar_Viaduct_N",  36.678, -119.764),
    ("Cedar_Viaduct_S",  36.664, -119.756),
    ("Central_Amer",     36.645, -119.745),
]


def main() -> None:
    cogs = {}
    def load_pair(item):
        tid, (u19, u21) = item
        return tid, RemoteUSGSCOG(f"{tid}_2019", u19), RemoteUSGSCOG(f"{tid}_2021", u21)

    with ThreadPoolExecutor(max_workers=6) as ex:
        for tid, c19, c21 in ex.map(load_pair, TILES.items()):
            cogs[tid] = (c19, c21)
            print(f"HDR {tid}: 2019=({c19.x0},{c19.y0}) 2021=({c21.x0},{c21.y0})", flush=True)

    tasks = []
    seen = set()
    for name, lat, lon in SITES:
        E, N = latlon_to_utm11(lat, lon)
        for tid, (c19, c21) in cogs.items():
            if c19.x0 <= E < c19.x0 + c19.w and c19.y0 - c19.h < N <= c19.y0:
                tx, ty = c19.en_to_tile(E, N)
                if (tid, tx, ty) not in seen:
                    seen.add((tid, tx, ty))
                    tasks.append((name, tid, tx, ty))
                break

    def fetch_site(t):
        name, tid, tx, ty = t
        c19, c21 = cogs[tid]
        z19 = c19.read_tile(tx, ty)
        z21 = c21.read_tile(tx, ty)
        return (name, tid, tx, ty, c19.x0 + tx * 512, c19.y0 - ty * 512, z19, z21)

    results = []
    with ThreadPoolExecutor(max_workers=6) as ex:
        for name, tid, tx, ty, ex0, ny0, z19, z21 in ex.map(fetch_site, tasks):
            dz = z21 - z19
            valid = np.isfinite(dz)
            vdz = dz[valid]
            if len(vdz) < 10000:
                print(f"SKIP {name}: low valid {len(vdz)}", flush=True)
                continue
            med = float(np.median(vdz))
            mad = float(np.median(np.abs(vdz - med)))
            dzc = dz - med
            v = dzc[valid]
            pos_area = int(np.sum(v > 0.5))
            neg_area = int(np.sum(v < -0.5))
            fill_m3 = float(np.sum(v[v > 0.3]))
            cut_m3 = float(np.sum(-v[v < -0.3]))
            p01, p99 = float(np.quantile(v, 0.005)), float(np.quantile(v, 0.995))
            print(
                f"{name:16s} {tid}[{tx:2d},{ty:2d}] E={ex0:.0f} N={ny0:.0f} | "
                f"med={med*1000:+5.1f}mm MAD={mad*1000:4.1f}mm | "
                f">+0.5m:{pos_area:6d} <-0.5m:{neg_area:6d} | "
                f"fill={fill_m3:8.0f} cut={cut_m3:8.0f} | [{p01:+.2f},{p99:+.2f}]m",
                flush=True,
            )
            results.append((pos_area + neg_area, name, tid, tx, ty, ex0, ny0, z19, z21, dzc, med, mad))

    results.sort(key=lambda x: -x[0])
    top = results[:6]
    fig, axes = plt.subplots(len(top), 3, figsize=(15, 4.0 * len(top)), dpi=140)
    if len(top) == 1:
        axes = axes[None, :]

    def hs(z):
        gy, gx = np.gradient(np.nan_to_num(z, nan=float(np.nanmedian(z))))
        az, alt = math.radians(315), math.radians(45)
        slope = np.pi / 2 - np.arctan(np.hypot(gx, gy) * 2.5)
        aspect = np.arctan2(-gx, gy)
        return np.sin(alt) * np.sin(slope) + np.cos(alt) * np.cos(slope) * np.cos(az - aspect)

    for r_i, (score, name, tid, tx, ty, ex0, ny0, z19, z21, dzc, med, mad) in enumerate(top):
        axes[r_i, 0].imshow(hs(z19), cmap="gray", origin="upper")
        axes[r_i, 0].set_title(f"{name} ({tid}[{tx},{ty}]) 2019 DEM", fontsize=10)
        axes[r_i, 1].imshow(hs(z21), cmap="gray", origin="upper")
        axes[r_i, 1].set_title(f"2021 DEM (bias {med*1000:+.1f}mm, MAD {mad*1000:.1f}mm)", fontsize=10)
        im = axes[r_i, 2].imshow(dzc, cmap="RdBu_r", vmin=-3.5, vmax=3.5, origin="upper")
        axes[r_i, 2].set_title("dZ = Z2021 - Z2019 (red=fill, blue=cut)", fontsize=10)
        plt.colorbar(im, ax=axes[r_i, 2], fraction=0.046, pad=0.04)

    plt.tight_layout()
    out_png = OUT_DIR / "cahsr_candidates_contact.png"
    plt.savefig(out_png, dpi=140)
    print("SAVED:", out_png, flush=True)


if __name__ == "__main__":
    main()
