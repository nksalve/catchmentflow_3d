# -*- coding: utf-8 -*-
"""
catchment_rain_plugin.py
Main plugin class for CatchmentFlow 3D: Point Catchment, Bounding Box & Rainfall Simulator.
"""

import os
from qgis.PyQt.QtCore import QObject
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction
from .catchment_dialog import CatchmentDialog


class CatchmentRainPlugin(QObject):
    def __init__(self, iface):
        super().__init__()
        self.iface = iface
        self.plugin_dir = os.path.dirname(os.path.abspath(__file__))
        self.action = None
        self.dialog = None

    def initGui(self):
        icon_path = os.path.join(self.plugin_dir, "icon.png")
        icon = QIcon(icon_path) if os.path.exists(icon_path) else QIcon()

        self.action = QAction(
            icon,
            "CatchmentFlow 3D — Point Catchment & Rain Simulator",
            self.iface.mainWindow()
        )
        self.action.setObjectName("CatchmentFlow3DAction")
        self.action.setToolTip("Pick a point to delineate catchment, bounding box, and run 3D rainfall flow")
        self.action.triggered.connect(self.run)

        self.iface.addPluginToRasterMenu("CatchmentFlow 3D", self.action)
        self.iface.addPluginToMenu("&CatchmentFlow 3D", self.action)
        self.iface.addToolBarIcon(self.action)

    def unload(self):
        if self.action:
            self.iface.removePluginRasterMenu("CatchmentFlow 3D", self.action)
            self.iface.removePluginMenu("&CatchmentFlow 3D", self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action = None

    def run(self):
        if self.dialog is None:
            self.dialog = CatchmentDialog(self.iface, parent=self.iface.mainWindow())
        self.dialog.populate_rasters()
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()
