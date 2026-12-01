# -*- coding: utf-8 -*-
"""
CatchmentFlow 3D: Point Catchment & Rain Simulator
QGIS Plugin initialization.
"""

def classFactory(iface):
    from .catchment_rain_plugin import CatchmentRainPlugin
    return CatchmentRainPlugin(iface)
