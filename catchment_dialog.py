# -*- coding: utf-8 -*-
"""
catchment_dialog.py
Universal QGIS Dialog (Qt5/Qt6, QGIS 3.0 - 4.x) for:
1) Picking a pour point on the map canvas
2) Delineating the upslope catchment area & creating its bounding box
3) Running the 3D Rainfall & Overland Flow Simulator (in-app WebEngine or system browser fallback)
"""

import os
import json
import base64
import webbrowser
from qgis.PyQt.QtCore import Qt, QUrl, QSize, QThread, pyqtSignal
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
    QPushButton, QDoubleSpinBox, QSpinBox, QCheckBox, QLineEdit,
    QFileDialog, QProgressBar, QTextEdit, QGroupBox, QGridLayout,
    QMessageBox, QFrame, QTabWidget, QWidget
)
from qgis.core import (
    QgsProject, QgsRasterLayer, QgsVectorLayer,
    QgsCoordinateTransform, QgsCoordinateReferenceSystem,
    QgsRectangle, QgsMapSettings, QgsMapRendererSequentialJob,
    QgsFillSymbol, QgsMarkerSymbol, QgsSingleSymbolRenderer
)
from qgis.gui import QgsMapToolEmitPoint

from .catchment_engine import delineate_catchment_at_point, extract_bbox_dem_for_3d

# Safe Qt5 / Qt6 WebEngine detection
HAS_WEBENGINE = False
QWebEngineView = None
QWebEngineSettings = None
try:
    from qgis.PyQt.QtWebEngineWidgets import QWebEngineView as _WEV
    QWebEngineView = _WEV
    try:
        from qgis.PyQt.QtWebEngineWidgets import QWebEngineSettings as _WES
        QWebEngineSettings = _WES
    except ImportError:
        from qgis.PyQt.QtWebEngineCore import QWebEngineSettings as _WES
        QWebEngineSettings = _WES
    HAS_WEBENGINE = True
except Exception:
    HAS_WEBENGINE = False


def _qt_flag(group_name, name):
    if hasattr(Qt, name):
        return getattr(Qt, name)
    grp = getattr(Qt, group_name, None)
    return getattr(grp, name) if grp is not None else 0


class DelineationWorker(QThread):
    progress = pyqtSignal(int, str)
    finished = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(self, kwargs):
        super().__init__()
        self.kwargs = kwargs

    def run(self):
        try:
            self.kwargs["progress_callback"] = lambda p, m: self.progress.emit(p, m)
            res = delineate_catchment_at_point(**self.kwargs)
            self.finished.emit(res)
        except Exception as e:
            self.error.emit(str(e))


class CatchmentDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.iface = iface
        self.plugin_dir = os.path.dirname(os.path.abspath(__file__))
        self.flow_dir = os.path.join(self.plugin_dir, "flow_3d")
        self.map_tool = None
        self.prev_map_tool = None
        self.last_stats = None
        self.last_dem_path = None

        self.setWindowTitle("CatchmentFlow 3D — Point Catchment, Bounding Box & Rainfall Simulator")
        self.setWindowFlags(
            _qt_flag("WindowType", "Window")
            | _qt_flag("WindowType", "WindowMinimizeButtonHint")
            | _qt_flag("WindowType", "WindowMaximizeButtonHint")
            | _qt_flag("WindowType", "WindowCloseButtonHint")
        )
        self.resize(980, 740)
        self.init_ui()
        self.populate_rasters()

    def init_ui(self):
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(8, 8, 8, 8)
        root_layout.setSpacing(8)

        # Header
        header = QFrame(self)
        header.setStyleSheet("background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0f172a, stop:1 #064e3b); border-radius: 8px; padding: 8px;")
        h_layout = QHBoxLayout(header)
        icon_lbl = QLabel()
        icon_path = os.path.join(self.plugin_dir, "icon.png")
        if os.path.exists(icon_path):
            icon_lbl.setPixmap(QIcon(icon_path).pixmap(44, 44))
        h_layout.addWidget(icon_lbl)

        t_vbox = QVBoxLayout()
        t_lbl = QLabel("CatchmentFlow 3D: Point Catchment & Rainfall Flow Simulator")
        t_lbl.setStyleSheet("color: #34d399; font-size: 15px; font-weight: bold;")
        s_lbl = QLabel("1. Click outlet point on map  ->  2. Delineate catchment & bounding box  ->  3. Simulate 3D rainfall flow")
        s_lbl.setStyleSheet("color: #cbd5e1; font-size: 11px;")
        t_vbox.addWidget(t_lbl)
        t_vbox.addWidget(s_lbl)
        h_layout.addLayout(t_vbox)
        h_layout.addStretch()
        root_layout.addWidget(header)

        self.tabs = QTabWidget()
        root_layout.addWidget(self.tabs, 1)

        # ---------------- TAB 1: Catchment Setup ----------------
        tab_setup = QWidget()
        setup_layout = QVBoxLayout(tab_setup)
        setup_layout.setSpacing(10)

        grp_dem = QGroupBox("1. Select Elevation Raster (DEM)")
        g_dem = QGridLayout(grp_dem)
        g_dem.addWidget(QLabel("Active QGIS DEM Layer:"), 0, 0)
        self.cmb_raster = QComboBox()
        self.cmb_raster.currentIndexChanged.connect(self.on_raster_changed)
        g_dem.addWidget(self.cmb_raster, 0, 1)

        btn_ref = QPushButton("Refresh")
        btn_ref.clicked.connect(self.populate_rasters)
        g_dem.addWidget(btn_ref, 0, 2)

        g_dem.addWidget(QLabel("Or Browse File:"), 1, 0)
        self.txt_dem = QLineEdit()
        g_dem.addWidget(self.txt_dem, 1, 1)
        btn_browse = QPushButton("Browse...")
        btn_browse.clicked.connect(self.browse_dem)
        g_dem.addWidget(btn_browse, 1, 2)
        setup_layout.addWidget(grp_dem)

        grp_pt = QGroupBox("2. Pick Pour Point / Outlet Location")
        g_pt = QGridLayout(grp_pt)

        self.btn_pick = QPushButton("Click Outlet Point on QGIS Map")
        self.btn_pick.setStyleSheet("background: #059669; color: white; font-weight: bold; padding: 8px 14px; border-radius: 5px; font-size: 13px;")
        self.btn_pick.clicked.connect(self.activate_point_picker)
        g_pt.addWidget(self.btn_pick, 0, 0, 1, 4)

        g_pt.addWidget(QLabel("X / Lon:"), 1, 0)
        self.txt_x = QLineEdit()
        self.txt_x.setPlaceholderText("e.g. 70.5200")
        g_pt.addWidget(self.txt_x, 1, 1)

        g_pt.addWidget(QLabel("Y / Lat:"), 1, 2)
        self.txt_y = QLineEdit()
        self.txt_y.setPlaceholderText("e.g. 21.5000")
        g_pt.addWidget(self.txt_y, 1, 3)

        g_pt.addWidget(QLabel("Stream Snap Radius:"), 2, 0)
        self.spn_snap = QSpinBox()
        self.spn_snap.setRange(0, 10)
        self.spn_snap.setValue(2)
        self.spn_snap.setSuffix(" cells")
        g_pt.addWidget(self.spn_snap, 2, 1)

        g_pt.addWidget(QLabel("Bounding Box Padding:"), 2, 2)
        self.spn_pad = QDoubleSpinBox()
        self.spn_pad.setRange(0.0, 50.0)
        self.spn_pad.setValue(10.0)
        self.spn_pad.setSuffix(" %")
        g_pt.addWidget(self.spn_pad, 2, 3)

        self.chk_autorun = QCheckBox("Auto-delineate catchment & bounding box immediately when map is clicked")
        self.chk_autorun.setChecked(True)
        g_pt.addWidget(self.chk_autorun, 3, 0, 1, 4)

        setup_layout.addWidget(grp_pt)

        act_row = QHBoxLayout()
        self.btn_delineate = QPushButton("1. Delineate Catchment & Bounding Box")
        self.btn_delineate.setStyleSheet("background: #0284c7; color: white; font-weight: bold; padding: 9px 16px; border-radius: 5px;")
        self.btn_delineate.clicked.connect(self.run_delineation)
        act_row.addWidget(self.btn_delineate)

        self.btn_sim3d = QPushButton("2. Run 3D Rainfall & Flow in Bounding Box")
        self.btn_sim3d.setEnabled(False)
        self.btn_sim3d.setStyleSheet("background: #7c3aed; color: white; font-weight: bold; padding: 9px 16px; border-radius: 5px;")
        self.btn_sim3d.clicked.connect(self.launch_3d_in_bbox)
        act_row.addWidget(self.btn_sim3d)
        setup_layout.addLayout(act_row)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        setup_layout.addWidget(self.progress)

        self.lbl_status = QLabel("Ready. Select a DEM and click 'Click Outlet Point on QGIS Map'.")
        self.lbl_status.setStyleSheet("color: #64748b; font-style: italic;")
        setup_layout.addWidget(self.lbl_status)

        self.txt_summary = QTextEdit()
        self.txt_summary.setReadOnly(True)
        self.txt_summary.setStyleSheet("background: #0f172a; color: #e2e8f0; font-family: Consolas, monospace; font-size: 12px; border-radius: 6px; padding: 8px;")
        setup_layout.addWidget(self.txt_summary, 1)

        self.tabs.addTab(tab_setup, "1. Point & Catchment Setup")

        # ---------------- TAB 2: 3D Rainfall Simulator ----------------
        tab_3d = QWidget()
        l3d = QVBoxLayout(tab_3d)
        l3d.setContentsMargins(4, 4, 4, 4)

        bar3d = QHBoxLayout()
        self.chk_drape = QCheckBox("Drape QGIS Map Texture")
        self.chk_drape.setChecked(True)
        bar3d.addWidget(self.chk_drape)

        bar3d.addWidget(QLabel("Grid Quality:"))
        self.cmb_q = QComboBox()
        self.cmb_q.addItem("Balanced (220px)", 220)
        self.cmb_q.addItem("Fast (160px)", 160)
        self.cmb_q.addItem("High (256px)", 256)
        bar3d.addWidget(self.cmb_q)

        btn_reload_3d = QPushButton("Reload 3D Bounding Box")
        btn_reload_3d.clicked.connect(self.launch_3d_in_bbox)
        bar3d.addWidget(btn_reload_3d)

        btn_ext_browser = QPushButton("Open in System Browser")
        btn_ext_browser.clicked.connect(self.open_3d_in_browser)
        bar3d.addWidget(btn_ext_browser)

        bar3d.addStretch()
        l3d.addLayout(bar3d)

        if HAS_WEBENGINE:
            self.webview = QWebEngineView(tab_3d)
            s = self.webview.settings()
            if QWebEngineSettings is not None:
                for attr in ("WebGLEnabled", "Accelerated2dCanvasEnabled", "LocalContentCanAccessFileUrls", "LocalContentCanAccessRemoteUrls"):
                    if hasattr(QWebEngineSettings, attr):
                        s.setAttribute(getattr(QWebEngineSettings, attr), True)
                    elif hasattr(QWebEngineSettings, "WebAttribute") and hasattr(QWebEngineSettings.WebAttribute, attr):
                        s.setAttribute(getattr(QWebEngineSettings.WebAttribute, attr), True)
            l3d.addWidget(self.webview, 1)
        else:
            self.webview = None
            lbl_fb = QLabel(
                "This QGIS build does not include QtWebEngineWidgets.\n\n"
                "Click '2. Run 3D Rainfall & Flow in Bounding Box' (or 'Open in System Browser' above)\n"
                "to launch the WebGL2 3D Rain & Flow Simulator in your default web browser."
            )
            lbl_fb.setAlignment(_qt_flag("AlignmentFlag", "AlignCenter"))
            lbl_fb.setStyleSheet("background: #0f172a; color: #38bdf8; font-size: 13px; padding: 24px; border-radius: 6px;")
            l3d.addWidget(lbl_fb, 1)

        self.tabs.addTab(tab_3d, "2. 3D Rainfall & Flow Simulator")

    def populate_rasters(self):
        self.cmb_raster.clear()
        for lyr in QgsProject.instance().mapLayers().values():
            # lyr.type() == 1 is RasterLayer across all QGIS 3.x and 4.x versions
            if int(lyr.type()) == 1:
                self.cmb_raster.addItem(lyr.name(), lyr.source())
        default_girnar = r"D:\Girnar\DEM_30m.tif"
        if self.cmb_raster.count() == 0 and os.path.exists(default_girnar):
            self.cmb_raster.addItem("DEM_30m.tif (D:\\Girnar)", default_girnar)

    def on_raster_changed(self):
        src = self.cmb_raster.currentData()
        if src and os.path.exists(src):
            self.txt_dem.setText(src)

    def browse_dem(self):
        f, _ = QFileDialog.getOpenFileName(self, "Select DEM Raster", "", "GeoTIFF (*.tif *.tiff);;All Files (*.*)")
        if f:
            self.txt_dem.setText(f)

    def activate_point_picker(self):
        if not self.iface or not self.iface.mapCanvas():
            return
        canvas = self.iface.mapCanvas()
        self.prev_map_tool = canvas.mapTool()
        self.map_tool = QgsMapToolEmitPoint(canvas)
        self.map_tool.canvasClicked.connect(self.on_map_clicked)
        canvas.setMapTool(self.map_tool)
        self.lbl_status.setText("Click anywhere on the QGIS map canvas to set the catchment outlet point...")
        self.btn_pick.setText("Waiting for click on QGIS Map...")

    def on_map_clicked(self, point, button):
        canvas = self.iface.mapCanvas()
        dem_path = self.txt_dem.text().strip()

        target_pt = point
        if dem_path and os.path.exists(dem_path):
            rlayer = QgsRasterLayer(dem_path, "_tmp_crs")
            if rlayer.isValid() and rlayer.crs() != canvas.mapSettings().destinationCrs():
                xform = QgsCoordinateTransform(
                    canvas.mapSettings().destinationCrs(),
                    rlayer.crs(),
                    QgsProject.instance()
                )
                target_pt = xform.transform(point)

        self.txt_x.setText(f"{target_pt.x():.6f}")
        self.txt_y.setText(f"{target_pt.y():.6f}")
        self.btn_pick.setText("Click Outlet Point on QGIS Map")

        if self.prev_map_tool:
            canvas.setMapTool(self.prev_map_tool)

        self.raise_()
        self.activateWindow()

        if self.chk_autorun.isChecked():
            self.run_delineation()

    def run_delineation(self):
        dem_path = self.txt_dem.text().strip()
        if not dem_path or not os.path.exists(dem_path):
            QMessageBox.warning(self, "Missing DEM", "Please select a valid DEM raster file first.")
            return

        try:
            x = float(self.txt_x.text().strip())
            y = float(self.txt_y.text().strip())
        except ValueError:
            QMessageBox.warning(self, "Invalid Point", "Please click an outlet point on the map or enter valid X/Y coordinates.")
            return

        out_dir = os.path.join(os.path.dirname(os.path.abspath(dem_path)), "catchment_output")
        os.makedirs(out_dir, exist_ok=True)
        self.out_catch = os.path.join(out_dir, "catchment_area.gpkg")
        self.out_bbox = os.path.join(out_dir, "catchment_bbox.gpkg")
        self.out_pt = os.path.join(out_dir, "pour_point.gpkg")
        self.last_dem_path = dem_path

        self.btn_delineate.setEnabled(False)
        self.btn_sim3d.setEnabled(False)
        self.progress.setValue(5)

        kwargs = {
            "dem_path": dem_path,
            "x_coord": x,
            "y_coord": y,
            "snap_radius_cells": self.spn_snap.value(),
            "bbox_padding_pct": self.spn_pad.value(),
            "out_catchment_gpkg": self.out_catch,
            "out_bbox_gpkg": self.out_bbox,
            "out_point_gpkg": self.out_pt
        }
        self.worker = DelineationWorker(kwargs)
        self.worker.progress.connect(self.on_progress)
        self.worker.finished.connect(self.on_delineation_done)
        self.worker.error.connect(self.on_delineation_err)
        self.worker.start()

    def on_progress(self, pct, msg):
        self.progress.setValue(pct)
        self.lbl_status.setText(msg)

    def on_delineation_err(self, err):
        self.btn_delineate.setEnabled(True)
        self.lbl_status.setText("Delineation failed.")
        QMessageBox.critical(self, "Catchment Error", err)

    def on_delineation_done(self, stats):
        self.btn_delineate.setEnabled(True)
        self.btn_sim3d.setEnabled(True)
        self.progress.setValue(100)
        self.last_stats = stats

        self.lbl_status.setText(f"Catchment delineated: {stats['area_ha']:.2f} ha ({stats['cell_count']:,} cells).")
        b = stats["bbox"]
        self.txt_summary.setText(
            f"=== CATCHMENT DELINEATION SUMMARY ===\n"
            f"Pour Point (Snapped):  {stats['pour_x']:.6f}, {stats['pour_y']:.6f}\n"
            f"Catchment Area:        {stats['area_ha']:.3f} ha  ({stats['area_km2']:.4f} km2 | {stats['area_m2']:,.0f} m2)\n"
            f"Outlet Elevation:      {stats['outlet_elev_m']:.1f} m\n"
            f"Max Ridge Elevation:   {stats['max_elev_m']:.1f} m  (Relief: {stats['relief_m']:.1f} m)\n"
            f"Bounding Box:          [{b[0]:.5f}, {b[1]:.5f}] to [{b[2]:.5f}, {b[3]:.5f}]\n"
            f"Saved Layers:          {os.path.dirname(self.out_catch)}\n\n"
            f"Click '2. Run 3D Rainfall & Flow in Bounding Box' to simulate rain over this catchment!"
        )
        self.add_layers_to_qgis(stats)

    def add_layers_to_qgis(self, stats):
        proj = QgsProject.instance()
        for name in ["Catchment Area", "Catchment Bounding Box", "Pour Point (Outlet)"]:
            for lyr in proj.mapLayersByName(name):
                proj.removeMapLayer(lyr.id())

        v_catch = QgsVectorLayer(self.out_catch, "Catchment Area", "ogr")
        if v_catch.isValid():
            sym = QgsFillSymbol.createSimple({
                "color": "6,182,212,95",
                "outline_color": "2,132,199,255",
                "outline_width": "0.8"
            })
            v_catch.setRenderer(QgsSingleSymbolRenderer(sym))
            proj.addMapLayer(v_catch)

        v_bbox = QgsVectorLayer(self.out_bbox, "Catchment Bounding Box", "ogr")
        if v_bbox.isValid():
            sym_b = QgsFillSymbol.createSimple({
                "color": "0,0,0,0",
                "outline_color": "245,158,11,255",
                "outline_width": "1.0",
                "outline_style": "dash"
            })
            v_bbox.setRenderer(QgsSingleSymbolRenderer(sym_b))
            proj.addMapLayer(v_bbox)

            if self.iface and self.iface.mapCanvas():
                canvas = self.iface.mapCanvas()
                ext = v_bbox.extent()
                if v_bbox.crs() != canvas.mapSettings().destinationCrs():
                    xf = QgsCoordinateTransform(v_bbox.crs(), canvas.mapSettings().destinationCrs(), proj)
                    ext = xf.transformBoundingBox(ext)
                canvas.setExtent(ext)
                canvas.refresh()

        v_pt = QgsVectorLayer(self.out_pt, "Pour Point (Outlet)", "ogr")
        if v_pt.isValid():
            sym_p = QgsMarkerSymbol.createSimple({
                "name": "circle",
                "color": "239,68,68,255",
                "outline_color": "255,255,255,255",
                "outline_width": "0.6",
                "size": "4.2"
            })
            v_pt.setRenderer(QgsSingleSymbolRenderer(sym_p))
            proj.addMapLayer(v_pt)

    def render_bbox_texture(self, bbox_tuple, crs_wkt, w_px, h_px):
        try:
            layers = self.iface.mapCanvas().layers() if self.iface else list(QgsProject.instance().mapLayers().values())
            if not layers:
                return None
            settings = QgsMapSettings()
            settings.setLayers(layers)
            settings.setDestinationCrs(QgsCoordinateReferenceSystem(crs_wkt) if crs_wkt else QgsProject.instance().crs())
            settings.setExtent(QgsRectangle(*bbox_tuple))
            settings.setOutputSize(QSize(w_px, h_px))
            job = QgsMapRendererSequentialJob(settings)
            job.start()
            job.waitForFinished()
            tmp_png = os.path.join(self.flow_dir, "_bbox_tex.png")
            job.renderedImage().save(tmp_png, "PNG")
            with open(tmp_png, "rb") as f:
                return "data:image/png;base64," + base64.b64encode(f.read()).decode("ascii")
        except Exception:
            return None

    def _prepare_3d_files(self):
        max_dim = self.cmb_q.currentData() or 220
        crop = extract_bbox_dem_for_3d(
            self.last_dem_path,
            self.last_stats["bbox"],
            catch_mask_full=self.last_stats["catch_mask"],
            max_dim=max_dim
        )

        photo_url = None
        if self.chk_drape.isChecked():
            photo_url = self.render_bbox_texture(
                crop["crop_bounds"],
                self.last_stats["crs_wkt"],
                min(1024, crop["W"] * 4),
                min(1024, crop["H"] * 4)
            )

        payload = {
            "W": crop["W"],
            "H": crop["H"],
            "cell": crop["cell"],
            "ex": crop["ex"],
            "sec": crop["sec"],
            "photoDataUrl": photo_url
        }

        sim_js = os.path.join(self.flow_dir, "sim_data.js")
        with open(sim_js, "w", encoding="utf-8") as f:
            f.write("window.QGIS_DEM_DATA = ")
            json.dump(payload, f)
            f.write(";\n")
        return os.path.join(self.flow_dir, "flow_3d.html")

    def launch_3d_in_bbox(self):
        if not self.last_stats or not self.last_dem_path:
            QMessageBox.warning(self, "No Catchment", "Please delineate a catchment first.")
            return

        html_path = self._prepare_3d_files()
        self.tabs.setCurrentIndex(1)
        if self.webview is not None:
            self.webview.load(QUrl.fromLocalFile(html_path))
        else:
            webbrowser.open(QUrl.fromLocalFile(html_path).toString())

    def open_3d_in_browser(self):
        if not self.last_stats or not self.last_dem_path:
            html_path = os.path.join(self.flow_dir, "flow_3d.html")
        else:
            html_path = self._prepare_3d_files()
        webbrowser.open(QUrl.fromLocalFile(html_path).toString())
