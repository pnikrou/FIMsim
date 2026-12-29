"""ARC step 5 — Flowline.

Save the AOI's stream network as the shapefile NenCarta uses as its
``flowline`` input (the stream reaches):

    <AOI>/arc-files/flowline.shp

For NWM the reaches come from the NHDPlus v2.1 flowlines the NenCarta authors
use (with TOCOMID, the downstream reach); the USGS NHD service is the fallback
when that file cannot be read.  GEOGLOWS reaches come from the GEOGLOWS v2
network, or the user supplies a file.  The whole clipped network is saved (not
just the main river) because ARC builds a rating curve for every reach.
"""
from pathlib import Path

from core.context import save_context
from core.aoi_info import lookup_nhd_flowlines_clipped


_ID_CANDIDATES = ("comid", "linkno", "featureid", "feature_id", "nhdplusid")


def _load_user_flowline(user_path, log_fn=print):
    """Read a user-provided stream vector and verify it carries a reach id."""
    import geopandas as gpd

    if not user_path or not Path(user_path).exists():
        raise RuntimeError(
            "No user flowline file selected — browse to a stream shapefile / "
            "GeoPackage first.")
    log_fn(f"Reading user flowline: {Path(user_path).name}")
    gdf = gpd.read_file(user_path)
    if gdf.empty:
        raise RuntimeError(f"{Path(user_path).name} contains no features.")
    lower = {c.lower() for c in gdf.columns}
    if not any(k in lower for k in _ID_CANDIDATES):
        raise RuntimeError(
            f"{Path(user_path).name} has no reach-id column "
            "(COMID / LINKNO / feature_id) — ARC needs one to link "
            f"streamflow to reaches. Columns: {list(gdf.columns)}")
    return gdf


def _read_nencarta_nhdplus(aoi_path, fidx, log_fn=print):
    """The AOI's reaches from the NHDPlus v2.1 flowlines the NenCarta authors use.

    Those carry TOCOMID (the downstream reach, from the NHDPlus flow table),
    which NenCarta needs for an NWM run.  None when the file cannot be read, so
    the caller can fall back to the USGS NHD service.
    """
    from core.aoi_info import get_single_feature_gdf
    from core.nencarta_data import read_nwm_flowlines
    try:
        lines = read_nwm_flowlines(get_single_feature_gdf(aoi_path, fidx), log_fn)
    except Exception as exc:
        msg = str(exc).strip().splitlines()[0][:160] if str(exc).strip() else ""
        if not isinstance(exc, RuntimeError):
            msg = f"{type(exc).__name__}: {msg}"
        log_fn(f"  Could not read the NHDPlus v2.1 flowlines ({msg}).")
        return None
    log_fn(f"  {len(lines)} reach(es) cross the AOI.")
    return lines


def prepare_arc_flowline(ctx_path, ctx: dict, source: str = "nhd",
                         user_path=None, log_fn=print, **_opts) -> dict:
    """Save the AOI's stream network as ARC's flowline shapefile.

    ``source``: "nhd" downloads the NHD network clipped to the AOI;
    "user" imports the user's own stream vector (``user_path``).
    Writes ``arc_flowline_path`` (+ ``arc_flowline_count``) back into ctx and
    returns the updated ctx.  Raises on failure so the caller can report it
    per AOI.
    """
    aoi_path = ctx.get("aoi_path")
    if not aoi_path:
        raise RuntimeError("No AOI selected — complete the AOI step first.")
    fidx = int(ctx.get("aoi_feature_index", 0) or 0)

    arc_dir = ctx.get("arc_dir") or str(
        Path(ctx.get("project_dir", ".")) / "arc-files")
    Path(arc_dir).mkdir(parents=True, exist_ok=True)

    geoglows_vpu = None
    if source == "user":
        clipped = _load_user_flowline(user_path, log_fn)
    elif source == "geoglows":
        # NenCarta keys GEOGLOWS streamflow on the flowline's LINKNO values,
        # which must be real GEOGLOWS v2 (TDX-Hydro) reach ids — an NHD network
        # renamed to LINKNO matches nothing in their forecast.
        from core.geoglows_streams import read_geoglows_streams
        clipped, geoglows_vpu = read_geoglows_streams(aoi_path, log_fn=log_fn)
    else:
        clipped = _read_nencarta_nhdplus(aoi_path, fidx, log_fn)
        if clipped is None:
            log_fn("Downloading NHD flowlines for the AOI from the USGS service …")
            # A service outage raises with its own explanation; let that through
            # rather than replacing it with a guess about the AOI.
            clipped, _main = lookup_nhd_flowlines_clipped(aoi_path, fidx, log_fn=log_fn)
    if clipped is None or clipped.empty:
        raise RuntimeError(
            f"The {source.upper()} service returned no flowlines for this AOI. "
            "If the AOI is in the United States and has a river in it, this is "
            "usually the service being briefly unavailable rather than the AOI "
            "— wait a minute and run the step again."
            + ("  You can also switch the source to GEOGLOWS, which does not "
               "use NHD." if source not in ("geoglows", "user") else ""))

    # Fail loudly here rather than at run time if the reach-id column is
    # missing.  Which id NenCarta reads depends on the streamflow source:
    # LINKNO/DSLINKNO for GEOGLOWS, COMID/TOCOMID for NWM
    # (nencarta/main.py :: get_streamids_from_source).
    if source == "geoglows":
        id_candidates = ("linkno",)
        id_label = "LINKNO"
    else:
        id_candidates = ("comid", "featureid", "feature_id", "nhdplusid", "linkno")
        id_label = "COMID / feature-id"
    comid_col = next(
        (c for c in clipped.columns if c.lower() in id_candidates), None)
    if comid_col is None:
        raise RuntimeError(
            f"The flowlines have no {id_label} column — streamflow cannot be "
            f"linked to reaches. Columns: {list(clipped.columns)}")
    n_ids = int(clipped[comid_col].dropna().nunique())
    log_fn(f"  Stream id column: '{comid_col}' ({n_ids} unique reach ids)")

    # NenCarta walks NWM topology through COMID -> TOCOMID.  The NenCarta
    # NHDPlus file already has TOCOMID; the USGS service (fallback) and many
    # user files do not, but carry DnHydroseq, which points at the Hydroseq of
    # the next reach.  Derive it from that, or the run has the ids but no
    # connectivity.  0 marks a reach whose downstream neighbour is outside the
    # AOI, which is the NHD convention for a terminal reach.
    if source != "geoglows" and "TOCOMID" not in clipped.columns:
        cols = {c.lower(): c for c in clipped.columns}
        hs, dhs = cols.get("hydroseq"), cols.get("dnhydroseq")
        if hs and dhs:
            look = dict(zip(clipped[hs], clipped[comid_col]))
            clipped["TOCOMID"] = (clipped[dhs].map(look)
                                  .fillna(0).astype("int64"))
            linked = int((clipped["TOCOMID"] != 0).sum())
            log_fn(f"  Derived TOCOMID from DnHydroseq → {linked}/{len(clipped)} "
                   f"reach(es) linked downstream (0 = leaves the AOI)")
        else:
            log_fn("  ⚠ No Hydroseq/DnHydroseq columns — TOCOMID could not be "
                   "derived, so NWM topology will be missing.")

    # NenCarta's power-law bathymetry option (use_power_laws_for_bathymetry)
    # requires a drainage-area attribute named DSContArea, in square meters
    # (nencarta/core/defaults.py / nencarta/tasks/make_stream_geometry.py).
    # NHDPlus already carries the same quantity as TotDASqKM, in square
    # kilometers — expose it under NenCarta's expected name/units here so
    # that option works without a separate download step.
    if source == "nhd":
        area_col = next((c for c in clipped.columns if c.lower() == "totdasqkm"), None)
        if area_col and "DSContArea" not in clipped.columns:
            clipped["DSContArea"] = clipped[area_col] * 1e6
            log_fn(f"  Derived DSContArea (m²) from '{area_col}' for power-law bathymetry")

    out = Path(arc_dir) / "flowline.shp"
    # Remove any stale shapefile sidecars before writing.
    for ext in (".shp", ".shx", ".dbf", ".prj", ".cpg"):
        p = out.with_suffix(ext)
        try:
            if p.exists():
                p.unlink()
        except Exception:
            pass
    from core.flowline_mode import _save_shapefile
    saved = _save_shapefile(clipped, out, log_fn)

    ctx["arc_flowline_path"]   = str(saved)
    ctx["arc_flowline_count"]  = int(len(clipped))
    ctx["arc_flowline_source"] = source
    if geoglows_vpu is not None:
        # Passed straight through to NenCarta as geoglows_vpu.
        ctx["geoglows_vpu"] = int(geoglows_vpu)
    log_fn(f"✓ Saved {len(clipped)} flowline reach(es) → {Path(saved).name}")

    if ctx_path:
        try:
            save_context(ctx_path, ctx)
        except Exception:
            pass
    return ctx
