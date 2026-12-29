"""Input datasets published by the NenCarta authors for NWM runs.

* NWM return periods - ``NWM_return_period_data.csv`` (HydroShare resource
  47ec7f3e6ab84aebadf451872417a324, ~126 MB): rp2 ... rp100 and rp100_premium
  for every NWM reach (COMID).  NenCarta reads it as ``reanalysis_file``, so no
  NWM API key is needed.  Downloaded once into FIMsim's data folder and reused.
* NHDPlus v2.1 flowlines with ``TOCOMID`` - ``nhdflowlines.gpkg`` (6.3 GB),
  the stream network the NenCarta authors use for NWM runs.  Only the reaches
  around an AOI are read (GDAL range requests with a bounding box); the file
  itself is never downloaded.
"""
from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path

NWM_RETURN_PERIODS_URL = (
    "https://www.hydroshare.org/resource/47ec7f3e6ab84aebadf451872417a324"
    "/data/contents/NWM_return_period_data.csv")
NWM_RETURN_PERIODS_NAME = "NWM_return_period_data.csv"
_RP_COLUMNS = ("COMID", "rp2", "rp100", "rp100_premium")

NWM_FLOWLINES_URL = (
    "https://drive.usercontent.google.com/download"
    "?id=1IPV_nF49V47L3kT8JqEbS3BnQ9RuvPvh&export=download&confirm=t")
NWM_FLOWLINES_CRS = "EPSG:4269"


def data_dir() -> Path:
    """Folder for downloaded datasets shared by all projects.

    FIMSIM_DATA_DIR overrides it.  Otherwise the platform's user cache folder:
    ~/Library/Caches/FIMsim, %LOCALAPPDATA%\\FIMsim\\Cache or ~/.cache/FIMsim.
    """
    if os.environ.get("FIMSIM_DATA_DIR"):
        return Path(os.environ["FIMSIM_DATA_DIR"]).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "FIMsim"
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "FIMsim" / "Cache"
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "FIMsim"


def _rp_header_ok(path: Path) -> bool:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            header = [c.strip() for c in fh.readline().split(",")]
    except OSError:
        return False
    return all(c in header for c in _RP_COLUMNS)


def nwm_return_period_file(log_fn=print) -> str:
    """Path to the NWM return-period table, downloading it the first time."""
    dest = data_dir() / "nencarta" / NWM_RETURN_PERIODS_NAME
    if dest.exists() and dest.stat().st_size > 1_000_000 and _rp_header_ok(dest):
        return str(dest)

    import requests

    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    log_fn(f"Downloading the NWM return-period table (~126 MB, once) to {dest.parent} …")
    try:
        with requests.get(NWM_RETURN_PERIODS_URL, stream=True, timeout=(30, 300)) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length") or 0)
            done, step = 0, 10
            with open(part, "wb") as fh:
                for chunk in r.iter_content(chunk_size=1 << 20):
                    fh.write(chunk)
                    done += len(chunk)
                    if total and done * 100 // total >= step:
                        log_fn(f"  {done * 100 // total}%  ({done / 1e6:.0f} MB)")
                        step += 10
        if not _rp_header_ok(part):
            raise RuntimeError("the file does not have the expected columns "
                               f"({', '.join(_RP_COLUMNS)})")
        os.replace(part, dest)
    except Exception as exc:
        with contextlib.suppress(OSError):
            part.unlink()
        raise RuntimeError(
            f"Could not download the NWM return-period table ({exc}). Check the "
            f"internet connection and run again, or download it from "
            f"{NWM_RETURN_PERIODS_URL} and select it under 'Return-period flow "
            "file' in the Run step.") from exc
    log_fn(f"  Saved {dest.name} ({dest.stat().st_size / 1e6:.0f} MB)")
    return str(dest)


@contextlib.contextmanager
def _remote_vector_env():
    """GDAL settings for a range-request read of a remote GeoPackage.

    The DEM step limits GDAL's remote reads to raster extensions for the whole
    process (CPL_VSIL_CURL_ALLOWED_EXTENSIONS, core/dem.py).  The flowline URL
    has no extension, so lift that limit for this read only.
    """
    saved = {k: os.environ.get(k) for k in
             ("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", "GDAL_DISABLE_READDIR_ON_OPEN")}
    os.environ.pop("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", None)
    os.environ["GDAL_DISABLE_READDIR_ON_OPEN"] = "EMPTY_DIR"
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _host_refusal():
    """A short reason when the flowline host answers with a page instead of the file.

    Google Drive does this once a file's daily download quota is used up; the
    file is readable again later.  None when no such page is seen.
    """
    try:
        import requests
        with requests.get(NWM_FLOWLINES_URL, stream=True, timeout=30) as r:
            if "text/html" not in r.headers.get("content-type", ""):
                return None
            head = next(r.iter_content(8192), b"").decode("utf-8", "replace")
    except Exception:
        return None
    if "quota exceeded" in head.lower():
        return ("Google Drive's download limit for the NHDPlus v2.1 flowlines file "
                "has been reached; it is usually lifted within 24 hours")
    return "the file host returned a web page instead of the file"


def read_nwm_flowlines(aoi_gdf, log_fn=print):
    """The NHDPlus v2.1 reaches (with TOCOMID) clipped to ``aoi_gdf``.

    Returned in the AOI's CRS, as 2-D lines.  Raises when the file cannot be
    read; returns an empty GeoDataFrame when no reach crosses the AOI.
    """
    import geopandas as gpd

    aoi = aoi_gdf[["geometry"]]
    bbox = tuple(aoi.to_crs(NWM_FLOWLINES_CRS).total_bounds)
    log_fn("Reading the NHDPlus v2.1 flowlines (COMID / TOCOMID) for the AOI …")
    try:
        with _remote_vector_env():
            lines = gpd.read_file(f"/vsicurl/{NWM_FLOWLINES_URL}", bbox=bbox,
                                  engine="pyogrio")
    except Exception as exc:
        reason = _host_refusal()
        if reason:
            raise RuntimeError(reason) from exc
        raise
    if lines.crs is None:
        lines = lines.set_crs(NWM_FLOWLINES_CRS)
    if lines.empty:
        return lines
    lines = lines.set_geometry(lines.geometry.force_2d())
    lines = lines.to_crs(aoi.crs)
    clipped = gpd.overlay(lines, aoi, how="intersection")
    return clipped[clipped.geometry.type.isin(["LineString", "MultiLineString"])].copy()
