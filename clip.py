"""Clip NOAA CUDEM 1/9 arc-second tiles (public S3, noaa-nos-coastal-lidar-pds) into 1x1 degree blocks.

    python clip.py N29W091 [N29W090 ...]

For each block: download its tiles (listed in regions.json, newest first), mosaic them on the
1/9" grid of the block, set land (> +3 m NAVD88) to nodata, and write out/<block>.tif
(Float32, LERC_DEFLATE with 1 cm max error, nodata -9999). Blocks with no water are skipped.
Only public data is read. No credentials are used.
"""
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import rasterio
from rasterio.merge import merge
from rasterio.transform import from_origin
from rasterio.windows import Window

PX = 1 / 32400          # 1/9 arc-second in degrees
LAND = 3.0              # metres above NAVD88
NODATA = -9999.0
REG = json.loads(Path(__file__).with_name("regions.json").read_text())
TMP = Path("tiles")
OUT = Path("out")


def block_box(c):
    lat = int(c[1:3]) * (1 if c[0] == "N" else -1)
    lon = int(c[4:7]) * (1 if c[3] == "E" else -1)
    return lon, lat


def download(urls):
    TMP.mkdir(exist_ok=True)
    paths = []
    procs = []
    for u, n in urls:
        p = TMP / u.rsplit("/", 1)[1]
        paths.append((p, n))
        procs.append(subprocess.Popen(["curl", "-sSfL", "--retry", "8", "--retry-all-errors", "--retry-delay", "10",
                                       "-o", str(p), u]))
        if len(procs) >= 4:
            procs.pop(0).wait()
    for pr in procs:
        pr.wait()
    for p, n in paths:
        if not p.exists() or p.stat().st_size != n:
            raise IOError(f"bad download {p}")
    return [p for p, _ in paths]


def clip(c):
    lon, lat = block_box(c)
    files = download(REG[c])
    OUT.mkdir(exist_ok=True)
    tmp = OUT / f"{c}.raw.tif"
    srcs = [rasterio.open(p) for p in files]
    # pixel centres on k/32400 degrees, like the tiles; first source wins (newest first)
    bounds = (lon - PX / 2, lat - PX / 2, lon + 1 + PX / 2, lat + 1 + PX / 2)
    merge(srcs, bounds=bounds, res=PX, nodata=NODATA, dst_path=str(tmp),
          dst_kwds={"tiled": True, "blockxsize": 512, "blockysize": 512, "compress": "deflate"})
    for s in srcs:
        s.close()
    for p in files:
        p.unlink()
    dst = OUT / f"{c}.tif"
    water = 0
    with rasterio.open(tmp) as r:
        prof = r.profile | {"driver": "GTiff", "dtype": "float32", "nodata": NODATA, "tiled": True,
                            "blockxsize": 512, "blockysize": 512, "compress": "LERC_DEFLATE", "max_z_error": 0.01,
                            "BIGTIFF": "IF_SAFER"}
        with rasterio.open(dst, "w", **prof) as w:
            for _, win in r.block_windows(1):
                a = r.read(1, window=win)
                a[(a > LAND) | (a <= NODATA + 1)] = NODATA
                water += int((a != NODATA).sum())
                w.write(a, 1, window=win)
    tmp.unlink()
    if water == 0:
        dst.unlink()
        print(f"{c}: no water, skipped", flush=True)
    else:
        print(f"{c}: {water} water cells, {dst.stat().st_size / 1e6:.0f} MB", flush=True)


if __name__ == "__main__":
    for i, c in enumerate(sys.argv[1:]):
        if i:
            time.sleep(20)
        t = time.time()
        clip(c)
        print(f"{c}: {time.time() - t:.0f} s", flush=True)
