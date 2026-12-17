"""Clip NOAA Coastal Relief Model (CRM, NCEI THREDDS) and GEBCO 2024 into 1x1 degree blocks.

    python crm_gebco.py            (blocks listed in cells.txt)

out/crm/<block>.tif    CRM resampled to 1 arc-second (bilinear), first file in CRM that covers a cell wins
out/gebco/<block>.tif  GEBCO 2024 at its own 15 arc-second grid
Land (> +3 m) is set to nodata. Float32, LERC_DEFLATE (5 cm max error), nodata -9999.
Only public data is read. No credentials are used.
"""
import subprocess
import time
import sys
import zipfile
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin

CRM = ["cudem/crm_vol1_2023", "cudem/crm_vol2_2023", "crm_socal_1as_vers2", "crm_vol3", "crm_vol4", "crm_vol5",
       "crm_vol6", "crm_vol7", "crm_vol8"]
GEBCO = "https://www.bodc.ac.uk/data/open_download/gebco/gebco_2024/geotiff/"
NODATA = -9999.0
LAND = 3.0
SRC = Path("src")
OUT = Path("out")


def get(url, dest, limit_s=None):
    """Download with retries. limit_s: give up on this file after that many seconds (NCEI THREDDS can answer 503 for hours)."""
    if dest.exists():
        return
    part = dest.with_name(dest.name + ".part")
    t0 = time.time()
    for k in range(20):
        if limit_s and time.time() - t0 > limit_s:
            break
        if k:
            time.sleep(min(60 * k, 600))      # NCEI THREDDS answers 503 when busy: wait longer each time
        r = subprocess.run(["curl", "-sSfL", "--http1.1", "--retry", "8", "--retry-all-errors", "--retry-delay", "30",
                            "-C", "-", "-o", str(part), url])
        if r.returncode == 0:
            part.replace(dest)
            print("got", dest, dest.stat().st_size // 10**6, "MB", flush=True)
            return
        if r.returncode == 33:
            part.unlink(missing_ok=True)
    print("FAILED", url, flush=True)


def opener(p):
    r = rasterio.open(p)
    if r.count == 0 or (r.subdatasets and r.width < 10):
        sd = [s for s in r.subdatasets if s.endswith((":z", ":Band1", ":elevation"))] or r.subdatasets
        r.close()
        r = rasterio.open(sd[0])
    return r


def cell_box(c):
    lat = int(c[1:3]) * (1 if c[0] == "N" else -1)
    lon = int(c[4:7]) * (1 if c[3] == "E" else -1)
    return lon, lat


def clip(srcs, lon, lat, n):
    out = np.full((n, n), np.nan, np.float32)
    for r in srcs:
        b = r.bounds
        if b.right <= lon or b.left >= lon + 1 or b.top <= lat or b.bottom >= lat + 1:
            continue
        w = r.window(lon, lat, lon + 1, lat + 1)
        a = r.read(1, window=w, out_shape=(n, n), boundless=True, masked=True,
                   resampling=Resampling.bilinear).astype(np.float32).filled(np.nan)
        if r.nodata is not None:
            a[a == r.nodata] = np.nan
        if b.top < b.bottom or r.transform.e > 0:   # rows bottom-up
            a = a[::-1]
        hole = np.isnan(out)
        out[hole] = a[hole]
        if not np.isnan(out).any():
            break
    out[(out > LAND) | np.isnan(out)] = NODATA
    return out


def write(p, a, lon, lat, n):
    p.parent.mkdir(parents=True, exist_ok=True)
    if (a != NODATA).sum() == 0:
        return 0
    prof = {"driver": "GTiff", "dtype": "float32", "width": n, "height": n, "count": 1, "crs": "EPSG:4326",
            "transform": from_origin(lon, lat + 1, 1 / n, 1 / n), "nodata": NODATA, "tiled": True,
            "blockxsize": 256, "blockysize": 256, "compress": "LERC_DEFLATE", "max_z_error": 0.05}
    with rasterio.open(p, "w", **prof) as w:
        w.write(a, 1)
    return 1


def main():
    SRC.mkdir(exist_ok=True)
    cells = Path("cells.txt").read_text().split()
    # 1. GEBCO first (BODC, one file, not affected by NCEI being busy)
    get(GEBCO, SRC / "gebco.zip")
    if not (SRC / "gebco.zip").exists():
        raise IOError("GEBCO download failed")
    with zipfile.ZipFile(SRC / "gebco.zip") as z:
        tifs = [n for n in z.namelist() if n.lower().endswith(".tif")]
        z.extractall(SRC / "gebco", members=tifs)
    (SRC / "gebco.zip").unlink()
    geb = [rasterio.open(p) for p in sorted((SRC / "gebco").rglob("*.tif"))]
    ng = 0
    for c in cells:
        lon, lat = cell_box(c)
        ng += write(OUT / "gebco" / f"{c}.tif", clip(geb, lon, lat, 240), lon, lat, 240)
    print(f"gebco: {ng} blocks", flush=True)
    for r in geb:
        r.close()
    # 2. CRM, one file at a time, at most 40 minutes per file and 200 minutes in all; use whatever arrived
    t0 = time.time()
    for f in CRM:
        left = 200 * 60 - (time.time() - t0)
        if left <= 0:
            print("CRM time budget used up; skipping", f, flush=True)
            continue
        get(f"https://www.ngdc.noaa.gov/thredds/fileServer/crm/{f}.nc", SRC / (f.rsplit("/", 1)[-1] + ".nc"),
            limit_s=min(40 * 60, left))
    crm = [opener(SRC / (f.rsplit("/", 1)[-1] + ".nc")) for f in CRM if (SRC / (f.rsplit("/", 1)[-1] + ".nc")).exists()]
    for r in crm:
        print(r.name, r.width, r.height, r.bounds, r.nodata, r.transform.e, flush=True)
    nc = 0
    if crm:
        for c in cells:
            lon, lat = cell_box(c)
            nc += write(OUT / "crm" / f"{c}.tif", clip(crm, lon, lat, 3600), lon, lat, 3600)
    print(f"cells {len(cells)}: crm {nc}, gebco {ng}", flush=True)


if __name__ == "__main__":
    main()
