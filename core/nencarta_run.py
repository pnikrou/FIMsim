"""Drive ARC + Curve2Flood through NenCarta — the authors' own orchestrator.

FIMsim passes one settings dictionary per AOI to NenCarta's Python batch API,
``process_many_watersheds``. The API runs in a separate Python process to keep
the model environment and deterministic hash seed separate from the GUI.
FIMsim supplies the required name, stream network, DEM folder and output folder::

    name, flowline, dem_dir, output_dir

Everything else is optional and NenCarta supplies its own defaults; the keys
below mirror those defaults exactly rather than inventing any, so a FIMsim run
and a hand-written NenCarta run behave identically.
"""
from __future__ import annotations

import json
import os
import pickle
import shutil
import subprocess
import sys
from copy import deepcopy
from functools import cache
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from typing import Dict, List, Optional

# NenCarta accepts GEOGLOWS or an NWM forecast range.  get_streamids_from_source
# matches any name starting "NWM", but validate_forecast_hours only knows these
# three, and each constrains the forecast hour differently.
STREAMFLOW_SOURCES = ("GEOGLOWS", "NWM_short_range",
                      "NWM_medium_range", "NWM_long_range")

# nencarta/main.py :: validate_forecast_hours
FORECAST_HOURS = {
    "NWM_short_range":  [f"{i:02d}" for i in range(24)],
    "NWM_medium_range": ["00", "06", "12", "18"],
    "NWM_long_range":   ["00"],
}

# The reach-id / downstream-id fields NenCarta reads off the flowline for each
# source.  GEOGLOWS keys on its own TDX-Hydro network, NWM on NHD COMIDs.
STREAM_ID_FIELDS = {
    "GEOGLOWS": ("LINKNO", "DSLINKNO"),
    "NWM": ("COMID", "TOCOMID"),
}

# nencarta/main.py :: CURVE2FLOOD_MAPPERS / ALL_MAPPERS
CURVE2FLOOD_MAPPERS = [
    "Curve2Flood-Kernel Weighted",
    "Curve2Flood-FLDPLNpy",
    "Curve2Flood-Multi-Point Interpolation",
]
ALL_MAPPERS = ["FloodSpreader"] + CURVE2FLOOD_MAPPERS

FLOODMAP_MODES = ("forecast", "user")

# Older NenCarta reads several of these with bathy_args["key"] — direct indexing, not
# .get() — so an empty dict dies with KeyError: 'X_Section_Dist' part-way into
# the run.  These are NenCarta's OWN defaults, copied verbatim from the values
# its GUI ships with (nencarta/gui_app.py), so a FIMsim run matches what a user
# of their GUI would get. Saved FIMsim projects still use this format; it is
# translated to arc_args/curve2flood_args for current NenCarta at the boundary.
DEFAULT_BATHY_ARGS = {
    "VDT_Database_NumIterations": 30,
    "Make_Output_GPKG": "True",
    "FS_ADJUST_FLOW_BY_FRACTION": 1.0,
    "TW_MultFact": 1.5,
    "TopWidthPlausibleLimit": 2000,
    "Bathy_Trap_H": 0.2,
    "X_Section_Dist": 5000.0,
    "Degree_Manip": 6.1,
    "Degree_Interval": 1.5,
    "Low_Spot_Range": 2,
    "Str_Limit_Val": 1,
    "Gen_Dir_Dist": 10,
    "Gen_Slope_Dist": 10,
    "Stream_Slope_Method": "local_average_corrected",
}

# NenCarta's own built-in defaults for the power-law bankfull regression
# (nencarta/core/defaults.py, verified against the installed 0.3.0 package —
# also the exact values Follum Hydrologic Solutions' Joseph Gutenson gave us
# by email on 2026-09-18 to fix ARC-Curve2Flood's under-prediction, sourced
# from Table 7 of https://onlinelibrary.wiley.com/doi/abs/10.1111/1752-1688.12540).
# Width values apply to all runs; depth values require the bathymetry switch.
POWER_LAW_BATHY_DEFAULTS = {
    "coefficient_depth": 0.27,
    "exponent_depth": 0.21,
    "coefficient_width": 2.44,
    "exponent_width": 0.34,
}

DEFAULT_FLOODMAP_ARGS = {
    "Make_Output_GPKG": "True",
    "FS_ADJUST_FLOW_BY_FRACTION": 1.0,
    "TW_MultFact": 1.5,
    "TopWidthPlausibleLimit": 6000,
}


class NenCartaError(RuntimeError):
    """NenCarta could not be run, or reported a failure."""


_MOVED_MODEL_KEYS = {
    "arc_args": {
        "bathy_use_banks": "Bathy_Use_Banks",
        "find_banks_based_on_landcover": "FindBanksBasedOnLandCover",
        "coefficient_depth": "coefficient_depth",
        "exponent_depth": "exponent_depth",
        "coefficient_width": "coefficient_width",
        "exponent_width": "exponent_width",
        "slope_low_percentile": "Slope_Low_Percentile",
        "slope_high_percentile": "Slope_High_Percentile",
        "create_reach_average_curve_file": "Reach_Average_Curve_File",
        "standard_step": "Standard_Step",
        "valley_sections": "Valley_Sections",
        "valley_dir_widths": "Valley_Dir_Widths",
        "valley_dir_dist": "Valley_Dir_Dist",
        "drop_edge_sections": "Drop_Edge_Sections",
        "edge_margin": "Edge_Margin",
    },
    "curve2flood_args": {
        "flood_waterlc_and_strm_cells": "Flood_WaterLC_and_STRM_Cells",
        "flood_bathy_mask": "Flood_Bathy_Mask",
        "fldpln_min_flood_depth": "FLDPLN_Min_Flood_Depth",
    },
    "fldpln_library_args": {
        "fldpln_dh": "dh",
        "fldpln_min_depth": "fldmn",
        "fldpln_max_depth": "fldmx",
        "fldpln_spill_decay": "spill_decay",
        "fldpln_max_cells_per_segment": "max_cells_per_segment",
        "fldpln_keep_spilling": "iterative_spill",
        "fldpln_solver": "solver",
        "fldpln_parallel": "parallel",
    },
}
_RETIRED_MODEL_ARGS = {"str_limit_val", "fs_adjust_flow_by_fraction", "x_section_dist"}


def _merge_model_args(start: Dict, given: Dict) -> Dict:
    """Merge model keys case-insensitively; preserve None to cancel defaults."""
    result = dict(start)
    for key, value in given.items():
        for old in list(result):
            if old.lower() == key.lower():
                del result[old]
        result[key] = value
    return result


def normalize_model_settings(watershed: Dict) -> Dict:
    """Translate FIMsim's saved presets to NenCarta's current model arguments.

    Keep the GUI/project format intact. Explicit new argument dictionaries win
    over old settings, including when their keys use different capitalization.
    """
    w = deepcopy(watershed)
    arc = {}
    for key, value in (w.pop("bathy_args", None) or {}).items():
        lower = key.lower()
        if lower == "topwidthplausiblelimit":
            if w.get("depth_mask_distance") is None and value is not None:
                w["depth_mask_distance"] = float(value)
        elif lower not in _RETIRED_MODEL_ARGS | {"make_output_gpkg", "tw_multfact"}:
            arc[key] = value
    curve = {key: value for key, value in (w.pop("floodmap_args", None) or {}).items()
             if key.lower() not in _RETIRED_MODEL_ARGS}
    groups = {"arc_args": arc, "curve2flood_args": curve, "fldpln_library_args": {}}

    power_laws = w.pop("use_power_laws_for_bathymetry", None)
    if power_laws:
        for key, default in POWER_LAW_BATHY_DEFAULTS.items():
            if w.get(key) is None:
                w[key] = default
    elif power_laws is False:
        # The switch controls only depth. Width applies to every run. Explicit
        # arc_args values can still override this saved switch.
        for key in ("coefficient_depth", "exponent_depth"):
            w.pop(key, None)

    for group, moved in _MOVED_MODEL_KEYS.items():
        for old, new in moved.items():
            if old in w:
                value = w.pop(old)
                if value is not None:
                    groups[group] = _merge_model_args(groups[group], {new: value})
        explicit = w.pop(group, None) or {}
        merged = _merge_model_args(groups[group], explicit)
        if merged:
            w[group] = merged
    return w


@cache
def _uses_model_args() -> bool:
    """Inspect the installed format without importing NenCarta/Qt into FIMsim."""
    try:
        defaults = distribution("nencarta").locate_file("nencarta/core/defaults.py")
        return "MOVED_KEYS" in defaults.read_text(encoding="utf-8")
    except (PackageNotFoundError, OSError):
        return True


def _prepare_watershed(watershed: Dict) -> Dict:
    # Keep supporting the older libraries pinned by FIMsim's installer.
    uses_model_args = _uses_model_args()
    prepared = normalize_model_settings(watershed) if uses_model_args else deepcopy(watershed)
    # Edge filtering is disabled for every FIMsim run, including saved presets
    # and fallbacks that previously enabled it.
    group = "arc_args" if uses_model_args else "bathy_args"
    prepared[group] = _merge_model_args(prepared.get(group) or {}, {"Drop_Edge_Sections": False})
    if "drop_edge_sections" in prepared:
        prepared["drop_edge_sections"] = False
    return prepared


def _as_yyyymmdd(value) -> str:
    """NenCarta's forensic_forecast_date format, from anything date-like."""
    import datetime as _dt
    text = str(value).strip()
    if isinstance(value, (_dt.date, _dt.datetime)):
        return value.strftime("%Y%m%d")
    for fmt in ("%Y%m%d", "%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M"):
        try:
            return _dt.datetime.strptime(text, fmt).strftime("%Y%m%d")
        except ValueError:
            continue
    raise NenCartaError(
        f"Could not read {value!r} as a date — NenCarta wants YYYYMMDD.")


def arc_supports_power_laws() -> Optional[bool]:
    """Whether the installed ARC reads the bankfull power-law coefficients.

    NenCarta hands ``coefficient_depth`` etc. to ARC, but ARC releases before
    commit 67308c1 (Sep 2026) never look at them: the run silently falls back to
    plain bank-elevation bathymetry (checked: pixel-identical output).  None
    when ARC cannot be located.
    """
    import importlib.util
    spec = importlib.util.find_spec("arc")
    if spec is None or not spec.submodule_search_locations:
        return None
    for folder in spec.submodule_search_locations:
        for src in Path(folder).glob("*.py"):
            try:
                if "coefficient_depth" in src.read_text(encoding="utf-8", errors="ignore"):
                    return True
            except OSError:
                continue
    return False


def build_watershed(
    *,
    name: str,
    flowline: str,
    dem_dir: str,
    output_dir: str,
    streamflow_source: str = "GEOGLOWS",
    geoglows_vpu=None,
    nwm_api_key: Optional[str] = None,
    forensic_forecast_date: Optional[str] = None,
    forensic_forecast_hour=None,
    age_of_forecast_days: int = 7,
    mapper: str = "Curve2Flood-Kernel Weighted",
    floodmap_mode: str = "forecast",
    user_flow_files: Optional[List[str]] = None,
    specified_bathyflow_field: Optional[str] = None,
    specified_highflow_field: Optional[str] = None,
    mannings_text_file: Optional[str] = None,
    reanalysis_file: Optional[str] = None,
    lakes: Optional[str] = None,
    ocean: Optional[str] = None,
    dem_flattens_rivers: Optional[str] = None,
    area_km2_field: Optional[str] = None,
    area_m2_field: Optional[str] = None,
    strm_order_field: Optional[str] = None,
    bathy_args: Optional[Dict] = None,
    floodmap_args: Optional[Dict] = None,
    arc_args: Optional[Dict] = None,
    curve2flood_args: Optional[Dict] = None,
    fldpln_library_args: Optional[Dict] = None,
    specify_depths_for_bathy_mask: Optional[List[float]] = None,
    dem_filter: str = "*",
    clean_dem: bool = False,
    bathy_use_banks: bool = False,
    disable_bathymetry: bool = False,
    use_power_laws_for_bathymetry: bool = False,
    coefficient_depth: Optional[float] = None,
    exponent_depth: Optional[float] = None,
    coefficient_width: Optional[float] = None,
    exponent_width: Optional[float] = None,
    find_banks_based_on_landcover: bool = True,
    make_depth_maps: bool = True,
    make_velocity_maps: bool = True,
    make_wse_maps: bool = True,
    make_curvefile: bool = True,
    make_fist_inputs: bool = False,
    overwrite_floodmaps: bool = True,
    overwrite: bool = True,
    quiet: bool = False,
    extra: Optional[Dict] = None,
) -> Dict:
    """One ``watersheds[]`` entry, validated the way NenCarta validates it.

    Only keys NenCarta actually reads are emitted.  Optional values left as
    None are omitted entirely so NenCarta applies its own default rather than
    being handed a null it did not expect.
    """
    src = streamflow_source or "GEOGLOWS"
    # Match NenCarta's own casing: it compares GEOGLOWS upper-cased but the NWM
    # names carry their lowercase range suffix.
    src = "GEOGLOWS" if src.upper() == "GEOGLOWS" else src
    if src not in STREAMFLOW_SOURCES:
        raise NenCartaError(
            f"streamflow_source must be one of {', '.join(STREAMFLOW_SOURCES)} "
            f"— got {streamflow_source!r}.")
    # NenCarta demands nwm_api_key for an NWM source whatever else is set:
    # process_watershed validates it (main.py :: validate_nwm_api_key) before it
    # reads floodmap_mode, so supplying user_flow_files does NOT excuse it.  Nor
    # would it want to — the flow files replace NenCarta's forecast download,
    # while the key also buys the rp2/rp100 return periods the bathymetry step
    # asks nwm-api.ciroh.org for.  Refusing here beats writing a JSON that dies
    # at the CLI's first check with nothing produced.
    if src.upper().startswith("NWM") and not nwm_api_key:
        raise NenCartaError(
            "NWM needs a CIROH API key — NenCarta refuses to start without "
            "one, and its bathymetry step asks nwm-api.ciroh.org for the "
            "return periods. Enter it in the Streamflow step, or use GEOGLOWS.")
    if mapper not in ALL_MAPPERS:
        raise NenCartaError(
            f"mapper must be one of {ALL_MAPPERS} — got {mapper!r}.")
    if floodmap_mode not in FLOODMAP_MODES:
        raise NenCartaError(
            f"floodmap_mode must be 'forecast' or 'user' — got {floodmap_mode!r}.")
    if floodmap_mode == "user" and not user_flow_files:
        raise NenCartaError(
            "floodmap_mode 'user' requires user_flow_files.")

    for label, p in (("flowline", flowline), ("dem_dir", dem_dir)):
        if not p or not Path(p).exists():
            raise NenCartaError(f"{label} does not exist: {p}")

    w: Dict = {
        # required
        "name": name,
        "flowline": os.path.normpath(str(flowline)),
        "dem_dir": os.path.normpath(str(dem_dir)),
        "output_dir": os.path.normpath(str(output_dir)),
        # streamflow
        "streamflow_source": src,
        "age_of_forecast_days": int(age_of_forecast_days),
        # mapping
        "mapper": mapper,
        "floodmap_mode": floodmap_mode,
        "dem_filter": dem_filter or "*",
        "clean_dem": bool(clean_dem),
        "bathy_use_banks": bool(bathy_use_banks),
        "disable_bathymetry": bool(disable_bathymetry),
        "find_banks_based_on_landcover": bool(find_banks_based_on_landcover),
        "make_depth_maps": bool(make_depth_maps),
        "make_velocity_maps": bool(make_velocity_maps),
        "make_wse_maps": bool(make_wse_maps),
        # Start from NenCarta's defaults so every directly-indexed key exists,
        # then let the caller override individual entries.
        "bathy_args": {**DEFAULT_BATHY_ARGS, **(bathy_args or {})},
        "floodmap_args": {**DEFAULT_FLOODMAP_ARGS, **(floodmap_args or {})},
        "make_curvefile": bool(make_curvefile),
        # FIST inputs are a separate downstream product, built AFTER the flood
        # map.  ARC's Create_GeoJSON.find_SEED_locations walks the stream
        # network as a graph and dies with
        #   networkx.exception.NodeNotFound: Source (lon, lat) is not in G
        # when a seed point is not a node of it — which happens on an NHD
        # network clipped to an AOI, where reaches are cut mid-line.  The flood
        # map and depth raster are already written by then, so the crash throws
        # away a finished result.  NenCarta defaults this to True; FIMsim does
        # not ask for it.
        "make_fist_inputs": bool(make_fist_inputs),
        "overwrite_floodmaps": bool(overwrite_floodmaps),
        # NenCarta defaults this to False, which makes it SKIP any step whose
        # product already exists in the output folder.  Re-running after changing
        # an option (say, turning bathymetry on) then reused the previous run's
        # leftovers, ARC was skipped (0.002 s), and a later step died looking for
        # a file that was never made - while the exit code stayed 0.  True makes
        # every run a function of its inputs, not of the folder's history.
        "overwrite": bool(overwrite),
        "quiet": bool(quiet),
    }
    if src == "GEOGLOWS" and geoglows_vpu not in (None, ""):
        w["geoglows_vpu"] = int(geoglows_vpu)
    if src.upper().startswith("NWM"):
        w["nwm_api_key"] = nwm_api_key

    # The two flow fields ARC reads have GEOGLOWS-only defaults.  NenCarta's
    # NWM branch returns ONLY return periods — rp2…rp100 plus a derived
    # rp100_premium (streamflow_processing.py: cols starting "rp") — so
    # "p_exceed_50" does not exist there and ARC would look for a missing
    # column.  rp2 is the standard bankfull proxy for the channel-forming flow.
    is_nwm = src.upper().startswith("NWM")
    w["specified_bathyflow_field"] = (
        specified_bathyflow_field or ("rp2" if is_nwm else "p_exceed_50"))
    w["specified_highflow_field"] = (
        specified_highflow_field or "rp100_premium")
    if forensic_forecast_date:
        # NenCarta parses this as YYYYMMDD (or "%Y-%m-%d %H:%M:%S %Z") and
        # raises on anything else — and it does so at RUN time, long after the
        # config looks fine, so normalise here.
        w["forensic_forecast_date"] = _as_yyyymmdd(forensic_forecast_date)
        # GEOGLOWS is daily — NenCarta ignores the hour for it.
        if forensic_forecast_hour not in (None, "") and src != "GEOGLOWS":
            # It must be a TWO-DIGIT STRING, and each NWM range allows a
            # different set (validate_forecast_hours).
            hour = f"{int(forensic_forecast_hour):02d}"
            allowed = FORECAST_HOURS.get(src)
            if allowed and hour not in allowed:
                raise NenCartaError(
                    f"forecast hour {hour} is not valid for {src} — "
                    f"allowed: {', '.join(allowed)}.")
            w["forensic_forecast_hour"] = hour

    # Width regression is required for every run, independently of depth.
    for key, val in (("coefficient_width", coefficient_width),
                     ("exponent_width", exponent_width)):
        w[key] = float(val) if val is not None else POWER_LAW_BATHY_DEFAULTS[key]

    # The current NenCarta format moves these values into arc_args.
    if use_power_laws_for_bathymetry:
        coeffs = {
            "coefficient_depth": coefficient_depth,
            "exponent_depth":    exponent_depth,
        }
        w["use_power_laws_for_bathymetry"] = True
        for key, val in coeffs.items():
            w[key] = float(val) if val is not None else POWER_LAW_BATHY_DEFAULTS[key]

    # NenCarta defaults use_specified_depth_for_bathy_mask to True and then
    # REQUIRES specify_depths_for_bathy_mask — one float when clean_dem is
    # False, two when it is True — so its own defaults cannot run.  State the
    # choice explicitly rather than tripping that at run time.
    if specify_depths_for_bathy_mask:
        depths = [float(d) for d in specify_depths_for_bathy_mask]
        want = 2 if clean_dem else 1
        if len(depths) != want:
            raise NenCartaError(
                f"specify_depths_for_bathy_mask needs exactly {want} value(s) "
                f"when clean_dem is {bool(clean_dem)} — got {len(depths)}.")
        w["use_specified_depth_for_bathy_mask"] = True
        w["specify_depths_for_bathy_mask"] = depths
    else:
        w["use_specified_depth_for_bathy_mask"] = False
    # Always emit user_flow_files, even empty.  NenCarta 0.2.1's
    # validate_user_floodmaps() ends with
    #     return floodmap_mode, [os.path.normpath(f) for f in user_flow_files]
    # without guarding None, so a plain forecast run that omits the key dies
    # with "TypeError: 'NoneType' object is not iterable" before any work
    # starts.  An empty list is a valid value and takes the same path.
    w["user_flow_files"] = [os.path.normpath(str(f)) for f in (user_flow_files or [])]
    if mannings_text_file:
        w["mannings_text_file"] = os.path.normpath(str(mannings_text_file))
    if extra:
        w.update(extra)
    if dem_flattens_rivers is not None:
        w["dem_flattens_rivers"] = dem_flattens_rivers
    # Editable inputs override values held in older presets. A blank input
    # removes the override so NenCarta applies its default.
    for key, value in (("reanalysis_file", reanalysis_file),
                       ("lakes", lakes),
                       ("ocean", ocean),
                       ("area_km2_field", area_km2_field),
                       ("area_m2_field", area_m2_field),
                       ("StrmOrder_Field", strm_order_field)):
        if value is None:
            continue
        selected = str(value).strip()
        if selected:
            w[key] = selected
        else:
            w.pop(key, None)
    for key, args in (("arc_args", arc_args), ("curve2flood_args", curve2flood_args),
                      ("fldpln_library_args", fldpln_library_args)):
        if args is not None:
            w[key] = _merge_model_args(args, w.get(key) or {})
    return _prepare_watershed(w)


def write_nencarta_json(json_path, watersheds: List[Dict], log_fn=print) -> str:
    """Optional configuration export; FIMsim's API runner does not use this file."""
    if not watersheds:
        raise NenCartaError("No watersheds to write.")
    p = Path(json_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        json.dump({"watersheds": [_prepare_watershed(w) for w in watersheds]}, fh, indent=2)
    log_fn(f"Wrote NenCarta input: {p}  ({len(watersheds)} watershed(s))")
    return str(p)


_API_WORKER = Path(__file__).with_name("nencarta_api_worker.py")


def _api_command(mode: str) -> List[str]:
    return [sys.executable, "-u", str(_API_WORKER), mode]


def validate_with_nencarta(watersheds: List[Dict], log_fn=print) -> None:
    """Call NenCarta's own configuration validator before running its API.

    Validation keeps its existing process isolation and timeout. Settings go
    over stdin rather than through a temporary configuration file.
    """
    payload = pickle.dumps([_prepare_watershed(w) for w in watersheds])
    env = dict(os.environ)
    env.pop("QT_API", None)
    # Only validate settings in this subprocess. Compiling ARC/Curve2Flood's
    # numerical kernels on import can exceed the pre-validation timeout.
    env["NUMBA_DISABLE_JIT"] = "1"
    env["PYTHONIOENCODING"] = "utf-8:replace"
    try:
        r = subprocess.run(_api_command("validate"), input=payload,
                           capture_output=True, timeout=120, env=env)
    except Exception as exc:                       # pragma: no cover
        log_fn(f"(Skipping NenCarta pre-validation — {exc})")
        return
    if r.returncode == 0:
        log_fn(f"NenCarta accepted all {len(watersheds)} watershed entry(s).")
        return
    stderr = (r.stderr or b"").decode("utf-8", errors="replace")
    stdout = (r.stdout or b"").decode("utf-8", errors="replace")
    detail = (stderr or stdout).strip().splitlines()
    last = detail[-1] if detail else "unknown error"
    if "ImportError" in stderr or "ModuleNotFoundError" in stderr:
        # A missing validator/dependency prevents this check from running;
        # let the API report whether it can actually process the watershed.
        log_fn(f"(Skipping NenCarta pre-validation — validator import failed: {last})")
        return
    raise NenCartaError(
        "NenCarta rejected the watershed configuration: " + last)


def _uses_thalweg_step(watersheds: List[Dict]) -> bool:
    """True when any watershed turns on NenCarta's thalweg mover."""
    return any(bool(w.get("move_stream_network_to_thalweg"))
               for w in watersheds)


def _wants_power_laws(watersheds: List[Dict]) -> bool:
    """True when any watershed asks ARC to size the channel from the power laws."""
    return any(bool(w.get("use_power_laws_for_bathymetry"))
               and not w.get("disable_bathymetry")
               for w in watersheds)


def _run_flood_mapping_once(watersheds: List[Dict], serial: bool = True, num_workers=None,
                            log_fn=print, cwd=None) -> int:
    """Call the batch API once and stream its output to the GUI log."""
    if not watersheds:
        raise NenCartaError("No watersheds to run.")
    configured = [_prepare_watershed(w) for w in watersheds]
    # Match the overrides previously supplied by --serial / --parallel.
    for watershed in configured:
        watershed["parallel"] = not serial
        if not serial and num_workers:
            watershed["num_workers"] = int(num_workers)
    payload = pickle.dumps(configured)
    log_fn(f"Running NenCarta API: process_many_watersheds ({len(configured)} watershed(s))")

    env = dict(os.environ)
    # Preserve the separate model environment, including compatibility with
    # older NenCarta releases that import a different Qt binding.
    env.pop("QT_API", None)
    env["PYTHONIOENCODING"] = "utf-8:replace"
    # FIMsim's DEM and HAND downloads limit GDAL's remote reads to raster files
    # (CPL_VSIL_CURL_ALLOWED_EXTENSIONS in core/dem.py and core/hand.py).  This
    # process would inherit that, and GDAL then treats every other remote file as
    # missing: NenCarta cannot download the ESA WorldCover tile index
    # (esa_worldcover_grid.geojson) and stops with "Failed to download grid after
    # 10 attempts".  It only shows on a new install - NenCarta caches the index in
    # its own package folder after the first successful download.  NenCarta runs
    # with GDAL's default here, as it does when its authors run it.
    env.pop("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", None)
    if _uses_thalweg_step(configured) and "PYTHONHASHSEED" not in env:
        # "Move stream network to thalweg" iterates sets whose order follows
        # Python's per-process string-hash seed.  Measured on one case: six runs
        # of identical inputs gave six different flood maps (and three crashed);
        # with the seed fixed, every run was identical.  Fixing it makes the run
        # repeatable without touching NenCarta's code.
        env["PYTHONHASHSEED"] = "0"
        log_fn("  (thalweg step on: PYTHONHASHSEED=0 so the run is repeatable)")
    if _wants_power_laws(configured) and arc_supports_power_laws() is False:
        log_fn("  WARNING: the installed ARC predates power-law bathymetry "
               "(needs automated-rating-curve 67308c1 or newer), so the "
               "bankfull coefficients are ignored and results will differ from "
               "a NenCarta run on a current ARC.")
    try:
        proc = subprocess.Popen(
            _api_command("run"), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            cwd=str(cwd) if cwd else None, env=env)
    except OSError as exc:
        raise NenCartaError(f"Could not start the NenCarta API worker: {exc}") from exc

    reported = None
    etype = ""
    try:
        try:
            proc.stdin.buffer.write(payload)
            proc.stdin.buffer.flush()
        except BrokenPipeError:
            pass  # Read the worker's error below, including an early import failure.
        finally:
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass
        for line in proc.stdout:
            line = line.rstrip()
            if line:
                log_fn(f"  [nencarta] {line}")
                # Older API versions print an ErrorSnapshot and return None.
                # Preserve detection of those failures as well as False returns.
                if "Exception type:" in line:
                    etype = line.split("Exception type:", 1)[1].strip()
                if reported is None and "Exception message:" in line:
                    msg = line.split("Exception message:", 1)[1].strip()
                    reported = f"{etype}: {msg}" if etype else msg
        code = proc.wait()
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait()
        proc.stdout.close()
    if reported is not None:
        hint = ""
        if reported.startswith("KeyError: ''"):
            hint = ("(A known fault of ARC 67308c1 and newer with 'Disable "
                    "bathymetry' on some sites; the recommended settings avoid it.)\n")
        raise NenCartaError(
            f"NenCarta reported an error and did not finish: {reported}\n{hint}"
            "See the [nencarta] lines above.")
    if code != 0:
        raise NenCartaError(
            f"NenCarta API run failed (worker exit code {code}) — "
            "see the [nencarta] lines above.")
    log_fn("NenCarta finished successfully.")
    return code


_TRANSIENT_ATTEMPTS = 3


def _is_transient(message: str) -> bool:
    """WhiteboxTools panics (exit code 101) on a minority of runs.

    NenCarta documents this itself (tasks/move_streams.py :: _run_whitebox):
    the identical inputs succeed on the next attempt.  Measured here: a site that
    crashed on its first two tries then finished on five of five.
    """
    return "whitebox_tools exited with" in message and "101" in message


def clear_watershed_outputs(watersheds: List[Dict], log_fn=print) -> None:
    """Delete ``<output_dir>/<name>`` of every supplied watershed.

    Used after a failed attempt so the next one starts from the inputs alone and
    cannot pick up half-written products (the next attempt must give exactly what
    a first attempt would have).
    """
    for w in watersheds:
        out, name = w.get("output_dir"), w.get("name")
        if not out or not name:
            continue
        target = (Path(out) / name).resolve()
        # only ever inside the watershed's own output folder
        if Path(out).resolve() in target.parents and target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
            log_fn(f"  (cleared the unfinished products in {target})")


def run_flood_mapping(watersheds: List[Dict], serial: bool = True, num_workers=None,
                      log_fn=print, cwd=None) -> int:
    """Run NenCarta's batch API; retry if WhiteboxTools crashed.

    Returns the exit code; raises NenCartaError when the API is missing or the
    run fails, so a failure cannot be reported as success.
    """
    for attempt in range(1, _TRANSIENT_ATTEMPTS + 1):
        try:
            return _run_flood_mapping_once(watersheds, serial, num_workers, log_fn, cwd)
        except NenCartaError as exc:
            if attempt == _TRANSIENT_ATTEMPTS or not _is_transient(str(exc)):
                raise
            log_fn(f"  WARNING: WhiteboxTools crashed (a known intermittent fault, "
                   f"exit code 101) - running NenCarta again "
                   f"({attempt + 1}/{_TRANSIENT_ATTEMPTS}).")
            clear_watershed_outputs(watersheds, log_fn)


def find_flood_maps(output_dir, watershed_name: str) -> List[str]:
    """Flood rasters NenCarta produced for one watershed."""
    base = Path(output_dir) / watershed_name
    if not base.is_dir():
        base = Path(output_dir)
    hits = []
    for pat in ("**/*FloodMap*.tif", "**/*flood*.tif", "**/*Flood*.tif"):
        hits += [str(p) for p in base.glob(pat)]
    return sorted(set(hits))
