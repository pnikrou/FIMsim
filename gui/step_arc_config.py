"""ARC-Curve2Flood Step 6 — Run.

Multi-AOI controller matching the other steps:
  * 1 AOI   → one ArcRunConfigPanel embedded directly.
  * >1 AOIs → accordion of AOIArcRunCard widgets (Edit / Remove chrome)
              with "Apply current AOI's settings to all".

Per AOI it assembles the inputs (DEM, LandCover, Manning table, streams, flow
file) into the layout ARC expects, then runs the full pipeline in-app:
Process_ARC_Geospatial_Data → Arc().run() → Curve2Flood.  Clicking a finished
AOI previews its flood-inundation raster.

All options are real switches of the two tools (verified in their source):
  * mapper                        — Curve2Flood flood-spreading algorithm
  * Make_Output_GPKG              — also save the flood map as GeoPackage
  * dem_flattens_rivers           — interpretation of the DEM's river surfaces
  * specified_bathyflow_field     — ARC's Flow_File_BF statistic
"""
import re
from pathlib import Path
from typing import List, Optional

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame,
    QGroupBox, QProgressBar, QScrollArea, QStackedWidget, QMessageBox,
    QComboBox, QCheckBox, QDoubleSpinBox, QLineEdit, QFileDialog, QFormLayout,
)
from PyQt6.QtCore import pyqtSignal, Qt

from core.arc_orchestrate import run_arc_curve2flood_for_all_aois
from gui.worker import Worker
from gui.run_button import set_running, set_ready
from gui.triton_raster_preview import RasterPreviewCanvas

_RUN_STEP_RE = re.compile(r"^▶\s+ARC-Curve2Flood\s+\[(\d+)/(\d+)\]")
_RUN_DONE_RE = re.compile(r"^✓\s+ARC-Curve2Flood\s+\[(\d+)/(\d+)\]\s+finished")

# Real Curve2Flood mapper options (see curve2flood.core).
# NenCarta's own mapper list (nencarta/main.py :: ALL_MAPPERS).
_MAPPERS = [
    "Curve2Flood-Kernel Weighted",
    "Curve2Flood-FLDPLNpy",
    "Curve2Flood-Multi-Point Interpolation",
    "FloodSpreader",
]


# Historical settings from the 2026-10-20 screen-share, kept for the
# recommended Kernel Weighted preset. The exact FLDPLNpy preset below uses
# Joseph's subsequently supplied NenCarta configuration.
# "bathy_args" and "extra" have no widget here: they travel with the preset.
_JOSEPH_SETTINGS = {
    "find_banks_based_on_landcover": False,
    "bathy_use_banks": True,
    "disable_bathymetry": False,
    "use_power_laws_for_bathymetry": False,
    "coefficient_depth": 0.27, "exponent_depth": 0.21,
    "coefficient_width": 2.44, "exponent_width": 0.34,
    "clean_dem": False,
    "specified_bathyflow_field": "rp2",
    "make_depth_maps": False, "make_wse_maps": False, "make_velocity_maps": False,
    "bathy_args": {"Degree_Manip": 90, "Gen_Slope_Dist": 100,
                   "Drop_Edge_Sections": False},
    "extra": {
        "move_stream_network_to_thalweg": True, "burn_streams": True,
        "new_strm_threshold_km2": 5.0, "area_km2_field": "TotDASqKM",
        "StrmOrder_Field": "StreamOrde", "use_specified_depth_for_bathy_mask": False,
        "make_vdt": True, "make_ap_database": False,
        "make_cross_section_file": False, "estimate_consequences": False,
        "use_yaml": True,
    },
}

# What FIMsim ran until Nov 2026 (benchmarked Sep 2026): bathymetry switched off.
_CLASSIC_SETTINGS = {
    "mapper": "Curve2Flood-Kernel Weighted",
    "find_banks_based_on_landcover": True,
    "bathy_use_banks": False,
    "disable_bathymetry": True,
    "use_power_laws_for_bathymetry": False,
    "coefficient_depth": 0.27, "exponent_depth": 0.21,
    "coefficient_width": 2.44, "exponent_width": 0.34,
    "clean_dem": False,
    "make_depth_maps": True, "make_wse_maps": False, "make_velocity_maps": False,
    "bathy_args": None, "extra": None,
}

# The first entry is the default.  Custom is only ever a state (a preset the user
# then edited), never something to apply.
_PRESET_RECOMMENDED = "Recommended: Joseph's settings, Kernel Weighted mapper"
_PRESET_CLASSIC = "FIMsim classic settings (bathymetry off)"
_PRESET_JOSEPH_EXACT = "Joseph's settings exactly as he ran them (FLDPLNpy mapper)"
_PRESET_CUSTOM = "Custom (edited)"
_PRESETS = {
    # "fallbacks": override dicts tried in order when NenCarta cannot finish with
    # these settings (see core.arc_orchestrate._run_fallbacks).
    _PRESET_RECOMMENDED: {
        **_JOSEPH_SETTINGS, "mapper": "Curve2Flood-Kernel Weighted",
        "fallbacks": [{"label": "the FIMsim classic settings", **_CLASSIC_SETTINGS}],
    },
    _PRESET_CLASSIC: dict(_CLASSIC_SETTINGS),
    _PRESET_JOSEPH_EXACT: {
        **_JOSEPH_SETTINGS,
        "mapper": "Curve2Flood-FLDPLNpy",
        "make_wse_maps": False,
        # These saved preset keys become arc_args when the JSON is written.
        # Bank settings are assumed by the preset; power laws remain editable.
        "bathy_args": {
            "Depth_Varying_N": True,
            "shallow_factor": 4.83,
            "k_decay": 12.9,
            "deep_factor": 1,
            "Subcell_Channels": True,
            "Standard_Step_Eddy_Length": 943,
            "Bathy_Smooth_Banks": False,
            "Bathy_Smooth_Bed": True,
            "Bathy_Bed_Cap": False,
            "Gen_Dir_Dist": 13,
            "Degree_Manip": 0.0,
            "Degree_Interval": 1.0,
            "Low_Spot_Range": 0,
            "Bathy_Trap_H": 0.012,
            "Stream_Slope_Method": "local_average",
            "Gen_Slope_Dist": 120,
            "Standard_Step": True,
            "Valley_Sections": True,
            "Valley_Dir_Widths": 13.9,
            "Valley_Dir_Dist": 120,
            "Drop_Edge_Sections": False,
            "VDT_Database_NumIterations": 15,
        },
        "extra": {
            **_JOSEPH_SETTINGS["extra"],
            # Domain paths, event dates and streamflow selection still come
            # from the project/input steps; the flow statistics file is part
            # of this supplied preset.
            "representative_cross_section_creation": False,
            "make_representative_cross_section_file": False,
            "buffer": False,
            "streams_as_parquet": False,
            "specified_highflow_field": "rp100_premium",
            "reanalysis_file": "D:/Gutenson_ERDC/2022_Microhydro/Streamflow_Data/NWM/NWM_return_period_data.csv",
            "lakes": "C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/data/all_lakes_filtered_trimmed_tiled.gpkg",
            "ocean": "C:/Users/jlgut/OneDrive/Desktop/nencarta_libraries/data/World_Seas_IHO_v3_tiled.gpkg",
            "remove_old_forecast_files": False,
            "relocate_misplaced_streams": True,
            "minimize_output_files": True,
            "new_strm_threshold_km2": 0.25,
            "use_dem_derived_channel_mask": True,
            "dem_flattens_rivers": "no",
            "drop_multilinestrings": False,
            "land_watervalue": 80,
            "outlet_exchange": "off",
            "make_curvefile": True,
            "vdt_file_extension": "txt",
            "use_parquet": False,
            "fldpln_library_args": {
                "max_profile_deviation": 0.277,
                "spill_decay": 0.089,
            },
            "curve2flood_args": {
                "FLDPLN_Min_Flood_Depth": 0.034,
                "Flood_WaterLC_and_STRM_Cells": True,
                "Make_Output_GPKG": True,
            },
            "make_fist_inputs": False,
            "estimate_consequences": False,
            "overwrite": True,
            "overwrite_floodmaps": True,
            "compression": "ZSTD",
            "raise_errors_if_nothing_in_domain": True,
            "parallel": False,
            "profile": True,
            "quiet": False,
            "use_yaml": True,
            "short_file_names": False,
        },
    },
}


# ── Config panel (shared by single-AOI page and each card) ────────────────────

class ArcRunConfigPanel(QWidget):
    """Run options for ONE AOI (mapper + ARC bank/bathymetry switches)."""

    config_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._extra = {}          # NenCarta keys with no widget (set by a preset)
        self._bathy_args = {}
        self._fallbacks = []      # settings to retry with if NenCarta cannot finish
        self._find_banks_based_on_landcover = _JOSEPH_SETTINGS["find_banks_based_on_landcover"]
        self._bathy_use_banks = _JOSEPH_SETTINGS["bathy_use_banks"]
        self._baselines = {}      # what each preset's config looks like once applied
        self._applying = True     # no edits until construction is done
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(8)

        input_settings_group = QGroupBox("Input Settings")
        input_layout = QVBoxLayout(input_settings_group)
        input_layout.setSpacing(8)
        layout.addWidget(input_settings_group)

        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Settings:"))
        self._preset = QComboBox()
        self._preset.addItems([*_PRESETS, _PRESET_CUSTOM])
        self._preset.setFixedWidth(440)
        self._preset.setToolTip(
            "Recommended = the settings Joseph Gutenson (NenCarta author) used "
            "in his own NenCarta-GUI run (screen-share, 2026-10-20): bank-based "
            "bathymetry with the bankfull power laws, the stream network moved "
            "to the thalweg, streams burned into the DEM and a 5 km² stream "
            "threshold - with the Kernel Weighted mapper, because his FLDPLNpy "
            "mapper gave empty flood maps on some sites. If NenCarta cannot "
            "finish with them, FIMsim reruns the AOI with the classic settings "
            "and says so in the log.\n\n"
            "Classic = what FIMsim used before (bathymetry switched off).\n\n"
            "Joseph's exact FLDPLNpy preset = the supplied NenCarta configuration, "
            "with depth-varying roughness, subcell channels, standard-step and "
            "valley sections, a 0.25 km² stream threshold, the specified NWM "
            "return-period CSV, and depth and water-surface-elevation maps. "
            "The DEM, streamflow and event date come from your input steps.\n\n"
            "Needs ARC 67308c1 or newer (the power laws).")
        self._preset.activated.connect(self._on_preset_chosen)
        preset_row.addWidget(self._preset)
        preset_row.addStretch()
        input_layout.addLayout(preset_row)

        self._preset_note = QLabel("")
        self._preset_note.setWordWrap(True)
        self._preset_note.setStyleSheet("color:#718096; font-size:11px;")
        self._preset_note.setVisible(False)
        input_layout.addWidget(self._preset_note)
        self.config_changed.connect(self._on_edited)

        mp_row = QHBoxLayout()
        mp_row.addWidget(QLabel("Flood mapper:"))
        self._mapper = QComboBox()
        self._mapper.addItems(_MAPPERS)
        self._mapper.setFixedWidth(300)
        self._mapper.setToolTip(
            "Curve2Flood's flood-spreading algorithm. Kernel Weighted is the "
            "default; FLDPLNpy mimics the Kansas FLDPLN model; Multi-Point "
            "Interpolation interpolates the water surface between stream "
            "points.")
        self._mapper.currentIndexChanged.connect(
            lambda *_: self.config_changed.emit())
        mp_row.addWidget(self._mapper)
        mp_row.addStretch()
        input_layout.addLayout(mp_row)

        dem_flattening_row = QHBoxLayout()
        dem_flattening_label = QLabel(
            "The DEM flattens every river wide enough to show "
            "[recommended for DEM resolutions >10 m] (dem_flattens_rivers):")
        dem_flattening_label.setWordWrap(True)
        dem_flattening_row.addWidget(dem_flattening_label, 1)
        self._dem_flattens_rivers = QComboBox()
        self._dem_flattens_rivers.addItems(["auto", "yes", "no"])
        self._dem_flattens_rivers.setToolTip(
            "Whether the DEM flattens all rivers wide enough to show. "
            "auto lets NenCarta detect this from the DEM. Used with DEM-derived channel masks.")
        self._dem_flattens_rivers.currentTextChanged.connect(lambda *_: self.config_changed.emit())
        dem_flattening_row.addWidget(self._dem_flattens_rivers)
        input_layout.addLayout(dem_flattening_row)

        baseflow_row = QHBoxLayout()
        baseflow_row.addWidget(QLabel("Flow for the bathymetry (Flow_File_BF):"))
        self._baseflow_field = QLineEdit("rp2")
        self._baseflow_field.setPlaceholderText("rp2")
        self._baseflow_field.setToolTip(
            "Flow-statistic column passed to NenCarta as specified_bathyflow_field "
            "and written to ARC as Flow_File_BF. Default: rp2.")
        self._baseflow_field.textChanged.connect(lambda *_: self.config_changed.emit())
        baseflow_row.addWidget(self._baseflow_field, 1)
        input_layout.addLayout(baseflow_row)

        # ── Power-law bankfull regression (refines bathy_use_banks) ──────────
        self._power_laws = QCheckBox(
            "Use bankfull depth regression coefficients  (use_power_laws_for_bathymetry)")
        self._power_laws.setChecked(False)
        self._power_laws.setToolTip(
            "Estimate the channel-forming (bankfull) depth from a "
            "regionalized hydraulic-geometry power law instead of NenCarta's "
            "own bank-elevation search. Joseph's presets assume bank-based "
            "bathymetry. Defaults are "
            "Table 7 of Bieger et al. (2015), JAWRA — the same coefficients "
            "Joseph Gutenson (NenCarta author) recommended by email.\n\n"
            "Needs ARC 67308c1 (Sep 2026) or newer: earlier ARC versions "
            "(FIMsim's pin until Nov 2026 was 522d591) never read these "
            "coefficients and silently ignored them - the output was "
            "pixel-identical to plain bank-elevation bathymetry.")
        self._power_laws.toggled.connect(self._on_bathy_toggled)
        self._coef_spins = {}
        for name, title, coefficients in (
            ("width", "Width regression (required for all runs)", (
                ("coefficient_width", "Width coefficient", 2.44),
                ("exponent_width", "Width exponent", 0.34),
            )),
            ("depth", "Depth regression", (
                ("coefficient_depth", "Depth coefficient", 0.27),
                ("exponent_depth", "Depth exponent", 0.21),
            )),
        ):
            group = QGroupBox(title)
            coef_row = QHBoxLayout(group)
            for key, label, default in coefficients:
                coef_row.addWidget(QLabel(f"{label} ({key}):"))
                spin = QDoubleSpinBox()
                spin.setDecimals(3)
                spin.setRange(0.0, 100.0)
                spin.setSingleStep(0.01)
                spin.setValue(default)
                spin.setFixedWidth(80)
                spin.valueChanged.connect(lambda *_: self.config_changed.emit())
                spin.lineEdit().textChanged.connect(lambda *_: self.config_changed.emit())
                self._coef_spins[key] = spin
                coef_row.addWidget(spin)
            coef_row.addStretch()
            setattr(self, f"_{name}_coef_group", group)
        input_layout.addWidget(self._width_coef_group)
        input_layout.addWidget(self._power_laws)
        input_layout.addWidget(self._depth_coef_group)

        self._disable_bathy = QCheckBox(
            "Disable bathymetry entirely  (disable_bathymetry)")
        self._disable_bathy.setChecked(True)
        self._disable_bathy.setToolTip(
            "Turn off ARC/Curve2Flood/FloodSpreader bathymetry estimation "
            "altogether (the classic FIMsim setting). In a 5-AOI benchmark "
            "against real flood-extent imagery (T2_05/08/09/15/17, Sep 2026) "
            "it beat both the plain default and bank-only bathymetry (mean CSI "
            "0.35 vs. 0.27 vs. 0.26). Overrides the two options above when "
            "checked.\n\n"
            "Known fault of ARC 67308c1 and newer: with this on, ARC stops "
            "with KeyError: '' on some sites (T2_06, T2_09, T2_17 of the "
            "8 tested) - which is why the recommended settings do not use it.")
        self._disable_bathy.toggled.connect(self._on_bathy_toggled)
        input_layout.addWidget(self._disable_bathy)

        self._on_bathy_toggled()

        input_layout.addWidget(QLabel("Reanalysis flow file (required):"))
        reanalysis_row = QHBoxLayout()
        self._reanalysis_file = QLineEdit()
        self._reanalysis_file.setPlaceholderText("Leave blank to retrieve flow statistics automatically")
        self._reanalysis_file.setClearButtonEnabled(True)
        self._reanalysis_file.setToolTip(
            "CSV or Parquet flow statistics file passed to NenCarta as reanalysis_file. "
            "Leave blank to let NenCarta retrieve the statistics.")
        self._reanalysis_file.textChanged.connect(lambda *_: self.config_changed.emit())
        reanalysis_row.addWidget(self._reanalysis_file, 1)
        self._reanalysis_browse = QPushButton("Browse…")
        self._reanalysis_browse.clicked.connect(self._browse_reanalysis_file)
        reanalysis_row.addWidget(self._reanalysis_browse)
        input_layout.addLayout(reanalysis_row)

        input_layout.addWidget(QLabel("Lake polygons (recommended) (lakes):"))
        lakes_row = QHBoxLayout()
        self._lakes = QLineEdit()
        self._lakes.setPlaceholderText("Recommended lake polygon file for filtering")
        self._lakes.setClearButtonEnabled(True)
        self._lakes.setToolTip(
            "Lake polygons are excluded from burned channels and cut the moved stream network. "
            "Leave blank if no lake polygon file is supplied.")
        self._lakes.textChanged.connect(lambda *_: self.config_changed.emit())
        lakes_row.addWidget(self._lakes, 1)
        self._lakes_browse = QPushButton("Browse…")
        self._lakes_browse.clicked.connect(self._browse_lakes)
        lakes_row.addWidget(self._lakes_browse)
        input_layout.addLayout(lakes_row)

        input_layout.addWidget(QLabel("Ocean mask polygons (recommended) (ocean):"))
        ocean_row = QHBoxLayout()
        self._ocean = QLineEdit()
        self._ocean.setPlaceholderText("Recommended ocean polygon file for filtering")
        self._ocean.setClearButtonEnabled(True)
        self._ocean.setToolTip(
            "Ocean polygons define areas set to NoData in the burned DEM and where streams end at the coast. "
            "NenCarta uses this mask when burn_streams is enabled. Leave blank if no ocean mask is supplied.")
        self._ocean.textChanged.connect(lambda *_: self.config_changed.emit())
        ocean_row.addWidget(self._ocean, 1)
        self._ocean_browse = QPushButton("Browse…")
        self._ocean_browse.clicked.connect(self._browse_ocean)
        ocean_row.addWidget(self._ocean_browse)
        input_layout.addLayout(ocean_row)

        stream_fields_group = QGroupBox("Stream attribute fields")
        stream_fields_layout = QFormLayout(stream_fields_group)
        self._stream_fields = {}
        for key, label, placeholder, tooltip in (
            ("area_km2_field", "Drainage area field (km²)", "Required, NenCarta default: DSContArea_km2",
             "Stream attribute in provided flowline data containing drainage area in square kilometres."),
            ("area_m2_field", "Drainage area field (m²)", "Required, if area_km2_field is missing. NenCarta default: DSContArea",
             "Stream attribute in provided flowline data containing drainage area in square metres, used when the km² field is missing."),
            ("StrmOrder_Field", "Stream order field", "stream-order attribute",
             "Stream attribute in provided flowline data containing stream order. Leave blank if unused."),
        ):
            edit = QLineEdit()
            edit.setObjectName(key)
            edit.setPlaceholderText(placeholder)
            edit.setClearButtonEnabled(True)
            edit.setToolTip(tooltip + " Blank entries use NenCarta's default.")
            edit.textChanged.connect(lambda *_: self.config_changed.emit())
            self._stream_fields[key] = edit
            stream_fields_layout.addRow(f"{key} ({label}):", edit)
        input_layout.addWidget(stream_fields_group)

        output_settings_group = QGroupBox("Output Settings")
        output_layout = QVBoxLayout(output_settings_group)
        output_layout.setSpacing(8)
        layout.addWidget(output_settings_group)

        # Extra products NenCarta can write alongside the flood extent.
        self._depth = QCheckBox("Water-depth maps  (make_depth_maps)")
        self._depth.setChecked(True)
        self._depth.toggled.connect(lambda *_: self.config_changed.emit())
        output_layout.addWidget(self._depth)

        self._wse = QCheckBox("Water-surface-elevation maps  (make_wse_maps)")
        self._wse.toggled.connect(lambda *_: self.config_changed.emit())
        output_layout.addWidget(self._wse)

        self._vel = QCheckBox("Velocity maps  (make_velocity_maps)")
        self._vel.toggled.connect(lambda *_: self.config_changed.emit())
        output_layout.addWidget(self._vel)

        self._overwrite = QCheckBox("Remake everything that already exists (overwrite)")
        self._overwrite.setChecked(True)
        self._overwrite.setToolTip("Remake NenCarta's intermediate files when they already exist.")
        self._overwrite.toggled.connect(lambda *_: self.config_changed.emit())
        output_layout.addWidget(self._overwrite)

        self._overwrite_floodmaps = QCheckBox(
            "Remake just the flood maps that already exist (overwrite_floodmaps)")
        self._overwrite_floodmaps.setChecked(True)
        self._overwrite_floodmaps.toggled.connect(lambda *_: self.config_changed.emit())
        output_layout.addWidget(self._overwrite_floodmaps)

        note = QLabel(
            "FIMsim passes these settings to NenCarta's Python API, "
            "which drives ARC (rating curves) and "
            "Curve2Flood (flood mapping) and fetches its own streamflow and "
            "land cover. The streamflow source and event date come from the "
            "Streamflow step. This can take several minutes per AOI.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#718096; font-size:11px;")
        layout.addWidget(note)

        # Record what each preset looks like applied, so a later edit (or a loaded
        # project) can be matched back to it; then start on the recommended one.
        for name in _PRESETS:
            self._apply_named(name)
            self._baselines[name] = self._plain(self.get_config())
        self._apply_named(_PRESET_RECOMMENDED)
        self._applying = False

    def _on_bathy_toggled(self, *_):
        disabled = self._disable_bathy.isChecked()
        self._power_laws.setEnabled(not disabled and self._bathy_use_banks)
        self._depth_coef_group.setVisible(self._power_laws.isChecked())
        self.config_changed.emit()

    def _on_preset_chosen(self, index: int):
        name = self._preset.itemText(index)
        if name in _PRESETS:
            self._apply_named(name)

    def _apply_named(self, name: str):
        was, self._applying = self._applying, True   # our own edits are not the user's
        try:
            self.set_config(_PRESETS[name])
            self._preset.setCurrentText(name)
            self._refresh_preset_note()
            self.config_changed.emit()
        finally:
            self._applying = was

    def _on_edited(self):
        """Show the preset the settings match, or Custom once they were edited."""
        if self._applying or not self._baselines:
            return
        now = self._plain(self.get_config())
        for name, base in self._baselines.items():
            if now == base:
                self._preset.setCurrentText(name)
                return
        self._preset.setCurrentText(_PRESET_CUSTOM)

    @staticmethod
    def _plain(cfg: dict) -> dict:
        return {k: v for k, v in cfg.items() if k != "settings_label"}

    def _refresh_preset_note(self):
        if not (self._extra or self._bathy_args or self._fallbacks):
            self._preset_note.setVisible(False)
            return
        parts = [f"{k}={v}" for k, v in {**self._bathy_args, **self._extra}.items()]
        text = "Also sent to NenCarta: " + ", ".join(parts) + "."
        if self._fallbacks:
            text += ("  If NenCarta cannot finish, the AOI is rerun with: "
                     + ", ".join(f["label"] for f in self._fallbacks) + ".")
        from core.nencarta_run import arc_supports_power_laws
        if arc_supports_power_laws() is False:
            text += ("  <b>The installed ARC predates the power laws "
                     "(needs automated-rating-curve 67308c1 or newer), so these "
                     "settings will not give the intended results.</b>")
        self._preset_note.setText(text)
        self._preset_note.setVisible(True)

    def is_ready(self) -> bool:
        return all(self._coef_spins[key].hasAcceptableInput()
                   for key in ("coefficient_width", "exponent_width"))

    def _browse_reanalysis_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select reanalysis flow file", self._reanalysis_file.text().strip(),
            "Flow statistics (*.csv *.parquet);;CSV files (*.csv);;Parquet files (*.parquet);;All files (*)",
        )
        if path:
            self._reanalysis_file.setText(path)

    def _browse_lakes(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select lake polygons", self._lakes.text().strip(),
            "Vector files (*.gpkg *.shp *.geojson *.json *.parquet *.fgb);;All files (*)",
        )
        if path:
            self._lakes.setText(path)

    def _browse_ocean(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select ocean mask polygons", self._ocean.text().strip(),
            "Vector files (*.gpkg *.shp *.geojson *.json *.parquet *.fgb);;All files (*)",
        )
        if path:
            self._ocean.setText(path)

    def get_config(self) -> dict:
        """Keys here are NenCarta watershed keys, passed straight through."""
        cfg = {
            "mapper":  self._mapper.currentText(),
            "find_banks_based_on_landcover": self._find_banks_based_on_landcover,
            "bathy_use_banks": self._bathy_use_banks,
            "dem_flattens_rivers": self._dem_flattens_rivers.currentText(),
            "specified_bathyflow_field": self._baseflow_field.text().strip() or "rp2",
            "disable_bathymetry": self._disable_bathy.isChecked(),
            "use_power_laws_for_bathymetry": self._power_laws.isChecked(),
            "clean_dem": _JOSEPH_SETTINGS["clean_dem"],
            "make_depth_maps":   self._depth.isChecked(),
            "make_wse_maps":     self._wse.isChecked(),
            "make_velocity_maps": self._vel.isChecked(),
            "reanalysis_file": self._reanalysis_file.text().strip(),
            "lakes": self._lakes.text().strip(),
            "ocean": self._ocean.text().strip(),
            "overwrite": self._overwrite.isChecked(),
            "overwrite_floodmaps": self._overwrite_floodmaps.isChecked(),
        }
        cfg.update({key: edit.text().strip() for key, edit in self._stream_fields.items()})
        for key, spin in self._coef_spins.items():
            if key.endswith("_width") or self._power_laws.isChecked():
                cfg[key] = float(spin.value())
        cfg["bathy_args"] = {
            **self._bathy_args,
            "Drop_Edge_Sections": False,
        }
        if self._extra:
            cfg["extra"] = dict(self._extra)
        if self._fallbacks:
            cfg["fallbacks"] = [dict(f) for f in self._fallbacks]
        if self._extra or self._fallbacks:
            cfg["settings_label"] = self._preset.currentText()
        return cfg

    def set_config(self, cfg: dict):
        cfg = cfg or {}
        edge_keys = {"drop_edge_sections", "edge_margin"}
        self._bathy_args = {key: value for key, value in (cfg.get("bathy_args") or {}).items()
                            if key.lower() not in edge_keys}
        self._extra = {key: value for key, value in (cfg.get("extra") or {}).items()
                       if key.lower() not in edge_keys}
        for group in ("arc_args", "bathy_args"):
            if self._extra.get(group):
                self._extra[group] = {key: value for key, value in self._extra[group].items()
                                      if key.lower() not in edge_keys}
        self._extra.pop("clean_dem", None)
        self._find_banks_based_on_landcover = bool(cfg.get(
            "find_banks_based_on_landcover", cfg.get("use_land_cover_to_find_banks",
                                                     _JOSEPH_SETTINGS["find_banks_based_on_landcover"])))
        self._bathy_use_banks = bool(cfg.get("bathy_use_banks", _JOSEPH_SETTINGS["bathy_use_banks"]))
        flattening = cfg.get("dem_flattens_rivers", self._extra.pop("dem_flattens_rivers", "auto"))
        if isinstance(flattening, bool):
            flattening = "yes" if flattening else "no"
        self._dem_flattens_rivers.setCurrentText(str(flattening or "auto").lower())
        baseflow = cfg.get("specified_bathyflow_field", self._extra.pop("specified_bathyflow_field", "rp2"))
        self._baseflow_field.setText(str(baseflow or "rp2"))
        for key, edit in self._stream_fields.items():
            value = cfg.get(key, self._extra.pop(key, ""))
            edit.setText(str(value or ""))
        reanalysis_file = cfg.get("reanalysis_file", self._extra.pop("reanalysis_file", ""))
        self._reanalysis_file.setText(str(reanalysis_file or ""))
        lakes = cfg.get("lakes", self._extra.pop("lakes", ""))
        self._lakes.setText(str(lakes or ""))
        ocean = cfg.get("ocean", self._extra.pop("ocean", ""))
        self._ocean.setText(str(ocean or ""))
        for key, checkbox in (("overwrite", self._overwrite),
                              ("overwrite_floodmaps", self._overwrite_floodmaps)):
            checkbox.setChecked(bool(cfg.get(key, self._extra.pop(key, True))))
        self._fallbacks = [dict(f) for f in (cfg.get("fallbacks") or [])]
        if cfg.get("mapper") in _MAPPERS:
            self._mapper.setCurrentText(cfg["mapper"])
        for key, w in (("disable_bathymetry", self._disable_bathy),
                       ("use_power_laws_for_bathymetry", self._power_laws),
                       ("make_depth_maps",    self._depth),
                       ("make_wse_maps",      self._wse),
                       ("make_velocity_maps", self._vel)):
            if key in cfg:
                w.setChecked(bool(cfg[key]))
        for key, spin in self._coef_spins.items():
            if key in cfg and cfg[key] is not None:
                spin.setValue(float(cfg[key]))
        self._refresh_preset_note()
        self._on_bathy_toggled()

    def reset(self):
        """Back to the just-opened state: the recommended settings.  (A dedicated
        method rather than set_config() with a sparse dict - see the LISFLOOD/
        TRITON config panels' reset() for why.)"""
        self._apply_named(_PRESET_RECOMMENDED)


# ── Per-AOI card (mirrors AOIDEMCard chrome) ──────────────────────────────────

class AOIArcRunCard(QFrame):
    expand_requested = pyqtSignal(object)
    config_changed   = pyqtSignal(object)
    remove_requested = pyqtSignal(object)

    EXPANDED_STYLE = (
        "QFrame#card { background:#f9fafb; border:2px solid #a0aec0; "
        "border-radius:6px; padding:8px; }"
    )
    COLLAPSED_STYLE = (
        "QFrame#card { background:#f9fafb; border:1px solid #e2e8f0; "
        "border-radius:6px; padding:6px; }"
    )

    def __init__(self, aoi_name: str, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self._aoi_name = aoi_name
        self._expanded = False
        self._build_ui()
        self.setStyleSheet(self.COLLAPSED_STYLE)
        self._refresh_status()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(2, 2, 2, 2)
        outer.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)

        self._caret = QLabel("▶")
        self._caret.setFixedWidth(14)
        self._caret.setStyleSheet("color:#4a5568; font-weight:bold;")
        header.addWidget(self._caret)

        self._name_lbl = QLabel(f"<b>{self._aoi_name}</b>")
        self._name_lbl.setStyleSheet("color:#2d3748;")
        header.addWidget(self._name_lbl)
        header.addStretch()

        self._status_lbl = QLabel("")
        self._status_lbl.setStyleSheet("color:#666; font-size:11px;")
        header.addWidget(self._status_lbl)

        self._toggle_btn = QPushButton("Edit")
        self._toggle_btn.setFixedWidth(80)
        self._toggle_btn.clicked.connect(self._on_toggle_clicked)
        header.addWidget(self._toggle_btn)

        self._remove_btn = QPushButton("Remove")
        self._remove_btn.setFixedWidth(70)
        self._remove_btn.setStyleSheet(
            "background:#e53e3e; color:white; border-radius:3px; "
            "font-size:11px; padding:2px 4px;"
        )
        self._remove_btn.setToolTip(f"Remove {self._aoi_name} from this run")
        self._remove_btn.clicked.connect(lambda: self.remove_requested.emit(self))
        header.addWidget(self._remove_btn)

        outer.addLayout(header)

        self._panel = ArcRunConfigPanel(self)
        self._panel.setVisible(False)
        self._panel.config_changed.connect(self._forward_config_changed)
        outer.addWidget(self._panel)

    # ── expand / collapse ─────────────────────────────────────────────────────

    def is_expanded(self) -> bool:
        return self._expanded

    def expand(self):
        if self._expanded:
            return
        self._expanded = True
        self._panel.setVisible(True)
        self._toggle_btn.setText("Done")
        self._caret.setText("▼")
        self.setStyleSheet(self.EXPANDED_STYLE)

    def collapse(self):
        if not self._expanded:
            return
        self._expanded = False
        self._panel.setVisible(False)
        self._toggle_btn.setText("Edit")
        self._caret.setText("▶")
        self.setStyleSheet(self.COLLAPSED_STYLE)
        self._refresh_status()

    def _on_toggle_clicked(self):
        if self._expanded:
            self.collapse()
        else:
            self.expand_requested.emit(self)

    # ── status line ───────────────────────────────────────────────────────────

    def _refresh_status(self):
        cfg = self._panel.get_config()
        mapper_short = cfg["mapper"].replace("Curve2Flood-", "")
        opts = []
        if cfg.get("find_banks_based_on_landcover"):
            opts.append("LC banks")
        if cfg.get("bathy_use_banks"):
            opts.append("bank bathy")
        if cfg.get("clean_dem"):
            opts.append("clean DEM")
        for key, label in (("make_depth_maps", "depth"),
                           ("make_wse_maps", "WSE"),
                           ("make_velocity_maps", "velocity")):
            if cfg.get(key):
                opts.append(label)
        self._status_lbl.setText(
            f"<i>Mapper:</i> {mapper_short}"
            + (f" &nbsp;·&nbsp; {', '.join(opts)}" if opts else ""))

    def _forward_config_changed(self):
        self._refresh_status()
        self.config_changed.emit(self)

    # ── public proxies ────────────────────────────────────────────────────────

    def panel(self) -> ArcRunConfigPanel:
        return self._panel

    def is_ready(self) -> bool:
        return self._panel.is_ready()

    def get_config(self) -> dict:
        return self._panel.get_config()

    def set_config(self, cfg: dict):
        self._panel.set_config(cfg)
        self._refresh_status()


# ── Step widget ───────────────────────────────────────────────────────────────

class StepArcConfigWidget(QWidget):
    step_completed = pyqtSignal(dict)

    def __init__(self, log_fn=print, parent=None):
        super().__init__(parent)
        self._log = log_fn
        self._worker = None
        self._ctx_path = None
        self._ctx = None
        self._aoi_features: list = []
        self._cards: List[AOIArcRunCard] = []
        self._cards_layout: QVBoxLayout = None
        self._stack: QStackedWidget = None
        self._single_panel: ArcRunConfigPanel = None
        self._setup_ui()

    # ── public API ────────────────────────────────────────────────────────────

    def set_context(self, ctx_path, ctx):
        self._ctx_path = ctx_path
        self._ctx = ctx or {}
        self._aoi_features = list(self._ctx.get("aoi_features", []) or [])
        self._clear_results()
        self._rebuild_for_aoi_count()

    def reset(self):
        self._aoi_features = []
        self._clear_cards()
        self._clear_results()
        if self._single_panel is not None:
            self._single_panel.reset()
        self._error_lbl.setVisible(False)
        self._progress.setValue(0)
        self._progress.setVisible(False)
        self._status_lbl.setVisible(False)
        self._stack.setCurrentIndex(0)

    # ── UI construction ───────────────────────────────────────────────────────

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        self._aoi_count_lbl = QLabel("")
        self._aoi_count_lbl.setStyleSheet(
            "padding:6px 10px; background:#f7fafc; border:1px solid #cbd5e0; "
            "border-radius:4px; color:#2d3748; font-size:11px;"
        )
        self._aoi_count_lbl.setWordWrap(True)
        self._aoi_count_lbl.setVisible(False)
        layout.addWidget(self._aoi_count_lbl)

        self._stack = QStackedWidget()
        layout.addWidget(self._stack)

        # Page 0 — single-AOI form
        single_page = QWidget()
        sp_layout = QVBoxLayout(single_page)
        sp_layout.setContentsMargins(0, 0, 0, 0)
        gb = QGroupBox("6. Run ARC-Curve2Flood")
        gb_layout = QVBoxLayout(gb)
        self._single_panel = ArcRunConfigPanel(self)
        self._single_panel.config_changed.connect(self._on_single_config_changed)
        gb_layout.addWidget(self._single_panel)
        sp_layout.addWidget(gb)
        sp_layout.addStretch()
        self._stack.addWidget(single_page)

        # Page 1 — multi-AOI accordion
        multi_page = QWidget()
        mp_layout = QVBoxLayout(multi_page)
        mp_layout.setContentsMargins(0, 0, 0, 0)

        top_row = QHBoxLayout()
        self._apply_all_btn = QPushButton("Apply current AOI's settings to all")
        self._apply_all_btn.setStyleSheet(
            "background:#2b6cb0; color:white; padding:6px 14px; "
            "border-radius:3px; font-weight:bold;"
        )
        self._apply_all_btn.setToolTip(
            "Copy the currently expanded AOI's run configuration "
            "to every other AOI in this list."
        )
        self._apply_all_btn.clicked.connect(self._apply_to_all)
        self._apply_all_btn.setEnabled(False)
        top_row.addStretch()
        top_row.addWidget(self._apply_all_btn)
        mp_layout.addLayout(top_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        cards_host = QWidget()
        self._cards_layout = QVBoxLayout(cards_host)
        self._cards_layout.setSpacing(6)
        self._cards_layout.addStretch()
        scroll.setWidget(cards_host)
        mp_layout.addWidget(scroll, 1)
        self._stack.addWidget(multi_page)

        # Run button
        btn_row = QHBoxLayout()
        self._run_btn = QPushButton("Run ARC-Curve2Flood")
        self._run_btn.setStyleSheet(
            "font-weight:bold; padding:7px 20px; background:#2b6cb0; "
            "color:white; border-radius:4px;"
        )
        self._run_btn.clicked.connect(self._run_step)
        self._run_btn.setVisible(False)
        btn_row.addWidget(self._run_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        # Progress + status + error
        self._progress = QProgressBar()
        self._progress.setRange(0, 100)
        self._progress.setValue(0)
        self._progress.setVisible(False)
        self._progress.setStyleSheet("QProgressBar { height: 18px; }")
        layout.addWidget(self._progress)

        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setStyleSheet(
            "color:#276749; font-weight:bold; font-size:12px; padding:2px 0px;"
        )
        self._status_lbl.setVisible(False)
        layout.addWidget(self._status_lbl)

        self._error_lbl = QLabel("")
        self._error_lbl.setWordWrap(True)
        self._error_lbl.setStyleSheet(
            "padding:10px; background:#fff5f5; border:1px solid #fc8181; "
            "border-radius:4px; font-size:12px; color:#c53030;"
        )
        self._error_lbl.setVisible(False)
        layout.addWidget(self._error_lbl)

        # Post-run results: clickable AOI list
        self._results_gb = QGroupBox(
            "Per-AOI flood maps  —  click an AOI to preview its flood raster"
        )
        self._results_gb.setStyleSheet("QGroupBox { font-weight:bold; }")
        rgl = QVBoxLayout(self._results_gb)
        self._results_inner = QVBoxLayout()
        self._results_inner.setSpacing(0)
        rgl.addLayout(self._results_inner)
        self._results_gb.setVisible(False)
        layout.addWidget(self._results_gb)

        # Preview: the flood raster
        self._gb_preview = QGroupBox("Flood map preview")
        self._gb_preview.setStyleSheet("QGroupBox { font-weight:bold; }")
        self._gb_preview.setMinimumHeight(400)
        pv = QVBoxLayout(self._gb_preview)
        pv.setSpacing(6)
        pv.setContentsMargins(6, 8, 6, 6)

        self._preview_placeholder = QLabel(
            "<i>Click an AOI above to preview its flood inundation raster.</i>"
        )
        self._preview_placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview_placeholder.setStyleSheet(
            "color:#888; padding:30px; background:#fafafa; "
            "border:1px dashed #cbd5e0; border-radius:4px;"
        )
        pv.addWidget(self._preview_placeholder)

        self._raster_preview = RasterPreviewCanvas(self, width=8, height=4.5)
        self._raster_preview.setVisible(False)
        pv.addWidget(self._raster_preview, 1)

        self._gb_preview.setVisible(False)
        layout.addWidget(self._gb_preview, 1)

        layout.addStretch()

    # ── Layout switching ──────────────────────────────────────────────────────

    def _rebuild_for_aoi_count(self):
        n = len(self._aoi_features)
        if n == 0:
            self._aoi_count_lbl.setText(
                "<i>No AOIs confirmed yet — go back to the AOI step first.</i>"
            )
            self._aoi_count_lbl.setVisible(True)
            self._stack.setCurrentIndex(0)
            self._run_btn.setVisible(False)
            return
        if n == 1:
            self._aoi_count_lbl.setText("<b>1</b> AOI confirmed.")
            self._aoi_count_lbl.setVisible(True)
            self._stack.setCurrentIndex(0)
            self._run_btn.setText("Run ARC-Curve2Flood")
            self._run_btn.setVisible(True)
            return
        self._aoi_count_lbl.setText(
            f"<b>{n}</b> AOI(s) confirmed — set each AOI's run options below. "
            "Click an AOI to expand its settings."
        )
        self._aoi_count_lbl.setVisible(True)
        self._stack.setCurrentIndex(1)
        self._run_btn.setText("Run ARC-Curve2Flood for all")
        self._build_cards()

    def _clear_cards(self):
        for c in list(self._cards):
            c.setParent(None)
            c.deleteLater()
        self._cards.clear()

    def _build_cards(self):
        self._clear_cards()
        for feat in self._aoi_features:
            card = AOIArcRunCard(feat.get("name", "(unnamed)"), self)
            card.expand_requested.connect(self._on_expand_requested)
            card.config_changed.connect(self._on_card_config_changed)
            card.remove_requested.connect(self._on_remove_requested)
            self._cards_layout.insertWidget(self._cards_layout.count() - 1, card)
            self._cards.append(card)
        self._on_card_config_changed(None)

    def _on_remove_requested(self, card):
        idx = self._cards.index(card) if card in self._cards else -1
        if idx < 0:
            return
        aoi_name = (self._aoi_features[idx].get("name", f"AOI {idx+1}")
                    if idx < len(self._aoi_features) else "this AOI")
        reply = QMessageBox.question(
            self, "Remove AOI",
            f"Remove <b>{aoi_name}</b> from this step?\n\n"
            "The AOI's data folder is NOT deleted — only removed from the current run.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._cards.pop(idx)
        if idx < len(self._aoi_features):
            self._aoi_features.pop(idx)
        card.setParent(None)
        card.deleteLater()
        self._on_card_config_changed(None)
        self._aoi_count_lbl.setText(
            f"<b>{len(self._aoi_features)}</b> AOI(s) remaining."
        )

    # ── Accordion ─────────────────────────────────────────────────────────────

    def _on_expand_requested(self, card: AOIArcRunCard):
        for c in self._cards:
            if c is card:
                c.expand()
            else:
                c.collapse()
        self._apply_all_btn.setEnabled(True)

    def _expanded_card(self) -> Optional[AOIArcRunCard]:
        for c in self._cards:
            if c.is_expanded():
                return c
        return None

    def _on_card_config_changed(self, _card):
        all_ready = bool(self._cards) and all(c.is_ready() for c in self._cards)
        self._run_btn.setVisible(all_ready)

    def _on_single_config_changed(self):
        if self._stack.currentIndex() == 0 and len(self._aoi_features) <= 1:
            self._run_btn.setVisible(self._single_panel.is_ready())

    def _apply_to_all(self):
        src = self._expanded_card()
        if src is None:
            return
        cfg = src.get_config()
        for c in self._cards:
            if c is not src:
                c.set_config(cfg)
        self._on_card_config_changed(None)

    # ── Run ───────────────────────────────────────────────────────────────────

    def _run_step(self):
        if not self._ctx_path or not self._ctx:
            self._log("Complete earlier steps first.")
            return
        if not self._aoi_features:
            QMessageBox.warning(
                self, "No AOI Confirmed",
                "No AOIs are confirmed.\n\n"
                "Go back to the AOI step and confirm at least one feature first."
            )
            return

        panels = ([self._single_panel] if len(self._aoi_features) <= 1
                  else self._cards)
        if not all(panel.is_ready() for panel in panels):
            self._log("Enter a valid width coefficient and width exponent for every AOI.")
            return

        if len(self._aoi_features) <= 1:
            per_aoi = [self._single_panel.get_config()]
        else:
            per_aoi = [c.get_config() for c in self._cards]

        self._error_lbl.setVisible(False)
        self._clear_results()
        self._progress.setValue(0)
        self._progress.setVisible(True)
        self._status_lbl.setText(
            "Running ARC (rating curves) + Curve2Flood (flood mapping) … "
            "this can take several minutes per AOI.")
        self._status_lbl.setVisible(True)
        set_running(self._run_btn)

        self._worker = Worker(
            run_arc_curve2flood_for_all_aois,
            ctx_path=self._ctx_path, ctx=self._ctx,
            per_aoi_configs=per_aoi,
        )
        self._worker.message.connect(self._on_message)
        self._worker.finished.connect(self._on_done)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    # ── progress / log ────────────────────────────────────────────────────────

    def _on_message(self, msg):
        self._log(msg)
        m = _RUN_STEP_RE.match(msg)
        if m:
            i, total = int(m.group(1)), int(m.group(2))
            self._status_lbl.setText(
                f"Running ARC-Curve2Flood {i} / {total} …")
            self._status_lbl.setVisible(True)
            return
        m = _RUN_DONE_RE.match(msg)
        if m:
            i, total = int(m.group(1)), int(m.group(2))
            self._progress.setValue(int(i / max(total, 1) * 100))

    def _on_done(self, ctx):
        self._error_lbl.setVisible(False)
        self._ctx = ctx
        self._progress.setValue(100)
        n = max(len(self._aoi_features), 1)
        self._status_lbl.setText(f"All {n} AOI(s) processed.")
        self._status_lbl.setVisible(True)
        set_ready(self._run_btn)
        self._build_results(ctx)
        self.step_completed.emit({"ctx_path": self._ctx_path, "ctx": ctx})

    def _on_error(self, msg):
        self._log(f"ERROR: {msg}")
        self._progress.setVisible(False)
        set_ready(self._run_btn)
        first_line = msg.split("\n")[0]
        self._error_lbl.setText(
            f"<b>Error:</b> {first_line}<br>"
            "<small>(See log panel below for full details)</small>"
        )
        self._error_lbl.setVisible(True)

    # ── results + preview ───────────────────────────────────────────────────────

    def _clear_results(self):
        if not hasattr(self, "_results_inner"):
            return
        while self._results_inner.count():
            item = self._results_inner.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
        if hasattr(self, "_results_gb"):
            self._results_gb.setVisible(False)
        if hasattr(self, "_gb_preview"):
            self._gb_preview.setVisible(False)
            self._preview_placeholder.setVisible(True)
            self._raster_preview.setVisible(False)
            self._raster_preview.clear()

    def _build_results(self, ctx):
        self._clear_results()
        per_aoi = ctx.get("arc_run_per_aoi", []) or []
        if not per_aoi:
            fm = ctx.get("arc_flood_map")
            if fm:
                per_aoi = [{
                    "name":       ctx.get("aoi_name", "AOI"),
                    "flood_map":  fm,
                    "curve_file": ctx.get("arc_curve_file"),
                }]
        if not per_aoi:
            return

        for entry in per_aoi:
            name = entry.get("name", "?")
            row = QFrame()
            row.setStyleSheet(
                "QFrame { background:#f9fafb; border:1px solid #e2e8f0; "
                "border-radius:3px; padding:3px 6px; }"
                "QFrame:hover { background:#f0f2f5; }"
            )
            rl = QHBoxLayout(row)
            rl.setContentsMargins(6, 2, 6, 2)
            rl.setSpacing(8)
            if entry.get("failed"):
                lbl = QLabel(f"✗  <b>{name}</b> — {entry.get('error', 'failed')}")
                lbl.setStyleSheet("color:#c53030; font-size:11px;")
                lbl.setWordWrap(True)
                rl.addWidget(lbl, 1)
                self._results_inner.addWidget(row)
                continue
            btn = QPushButton(f"  {name}")
            btn.setStyleSheet(
                "QPushButton { text-align:left; background:transparent; "
                "border:none; color:#2d3748; font-weight:bold; padding:2px; }"
                "QPushButton:hover { color:#1a202c; text-decoration:underline; }"
            )
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(
                lambda _checked, e=entry: self._show_preview_for(e)
            )
            rl.addWidget(btn, 1)
            fm = entry.get("flood_map")
            hint = QLabel(f"<small>{fm or '(no flood raster)'}</small>")
            hint.setStyleSheet("color:#718096; font-size:10px;")
            rl.addWidget(hint)
            self._results_inner.addWidget(row)

        self._results_gb.setVisible(True)
        self._gb_preview.setVisible(True)
        self._preview_placeholder.setVisible(True)
        self._raster_preview.setVisible(False)

    def _show_preview_for(self, entry: dict):
        fm = entry.get("flood_map")
        if not fm or not Path(fm).exists():
            self._preview_placeholder.setText(
                f"<span style='color:#c53030;'>Flood raster not found: "
                f"{fm}</span>"
            )
            self._preview_placeholder.setVisible(True)
            self._raster_preview.setVisible(False)
            return
        self._raster_preview.show_raster(
            fm, title=f"Flood inundation — {entry.get('name')}",
            cmap="Blues", colorbar_label="Flood depth / extent",
        )
        self._preview_placeholder.setVisible(False)
        self._raster_preview.setVisible(True)
