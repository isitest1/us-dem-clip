"""Clip NOAA CUDEM 1/9 arc-second tiles (public S3, noaa-nos-coastal-lidar-pds) into 1x1 degree blocks.

    python clip.py N29W091 [N29W090 ...]

For each block: download its tiles (listed in regions.json, newest first), mosaic them on the
1/9" grid of the block, set land (> +3 m NAVD88) to nodata, and write out/<block>.tif (all water, 2/9" = 2x2 average), Float32, LERC_DEFLATE with 5 cm max
error, nodata -9999. Blocks with no water are skipped.
Only public data is read. No credentials are used.
"""
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.merge import merge
from rasterio.vrt import WarpedVRT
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
        procs.append(subprocess.Popen(["curl", "-sSfL", "--retry", "8", "--retry-all-errors", "--retry-delay", "10", "--max-time", "1800", "--speed-time", "120", "--speed-limit", "100000",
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
    # a few tiles carry a different (but geographic NAD83) CRS label; warp them onto the first tile's CRS
    ref = srcs[0].crs
    srcs = [s if s.crs == ref else WarpedVRT(s, crs=ref, resampling=Resampling.nearest) for s in srcs]
    # pixel centres on k/32400 degrees, like the tiles; first source wins (newest first)
    bounds = (lon - PX / 2, lat - PX / 2, lon + 1 + PX / 2, lat + 1 + PX / 2)
    merge(srcs, bounds=bounds, res=PX, nodata=NODATA, dst_path=str(tmp),
          dst_kwds={"tiled": True, "blockxsize": 512, "blockysize": 512, "compress": "deflate"})
    for s in srcs:
        s.close()
    for p in files:
        p.unlink()
    # output: <block>.tif, all water, 2/9" (2x2 average of the 1/9" mosaic), to keep artifacts small
    water = 0
    with rasterio.open(tmp) as r:
        base = r.profile | {"driver": "GTiff", "dtype": "float32", "nodata": NODATA, "tiled": True,
                            "blockxsize": 512, "blockysize": 512, "compress": "LERC_DEFLATE", "max_z_error": 0.05,
                            "BIGTIFF": "IF_SAFER"}
        W2, H2 = r.width // 2, r.height // 2
        t2 = r.transform * rasterio.Affine.scale(2)
        with rasterio.open(OUT / f"{c}.tif", "w", **(base | {"width": W2, "height": H2, "transform": t2})) as w2:
            for y in range(0, H2, 512):
                for x in range(0, W2, 512):
                    win2 = Window(x, y, min(512, W2 - x), min(512, H2 - y))
                    win = Window(2 * x, 2 * y, 2 * win2.width, 2 * win2.height)
                    a = r.read(1, window=win)
                    a[(a > LAND) | (a <= NODATA + 1)] = NODATA
                    m = a != NODATA
                    water += int(m.sum())
                    h, w = win2.height, win2.width
                    v = np.where(m, a, 0.0).reshape(h, 2, w, 2).sum(axis=(1, 3))
                    n = m.reshape(h, 2, w, 2).sum(axis=(1, 3))
                    w2.write(np.where(n > 0, v / np.maximum(n, 1), NODATA).astype("float32"), 1, window=win2)
    tmp.unlink()
    if water == 0:
        for f in OUT.glob(f"{c}*.tif"):
            f.unlink()
        print(f"{c}: no water, skipped", flush=True)
    else:
        print(f"{c}: {water} water cells, " + ", ".join(f"{f.name} {f.stat().st_size / 1e6:.0f} MB" for f in sorted(OUT.glob(f"{c}*.tif"))), flush=True)


if __name__ == "__main__":
    for i, c in enumerate(sys.argv[1:]):
        if i:
            time.sleep(20)
        t = time.time()
        try:
            clip(c)
        except Exception as e:            # one bad block should not lose the rest of the batch
            print(f"{c}: FAILED {e!r}", flush=True)
            for f in list(TMP.glob("*")) + list(OUT.glob(f"{c}*")):
                f.unlink()
            continue
        print(f"{c}: {time.time() - t:.0f} s", flush=True)
