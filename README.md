# CatchmentFlow 3D: Point Catchment & Rain Simulator

![QGIS](https://img.shields.io/badge/QGIS-3.0%20--%204.99-green.svg)
![Qt6](https://img.shields.io/badge/Qt6-Supported-blue.svg)
![License](https://img.shields.io/badge/License-GPLv3-blue.svg)

A **QGIS 3 / Qt6** plugin that lets you click any pour point on a Digital Elevation Model (DEM), automatically delineates its upslope catchment/watershed polygon and bounding box, and launches an interactive **WebGL2 3D rainfall and overland shallow-water flow simulator** over that catchment.

---

## Features

- **Interactive Pour-Point Selection**: Click anywhere on the QGIS map canvas over a loaded DEM to select an outlet/pour point.
- **Upslope Catchment Delineation**: Automatically delineates the upslope watershed boundary polygon and generates its bounding box directly as QGIS vector layers.
- **WebGL2 3D Rainfall & Overland Flow Simulator**: Launches a 3D shallow-water rainfall simulation over the delineated catchment bounding box (embedded or in your system browser).
- **QGIS 3 & Qt6 Ready**: Compatible with QGIS `3.0` through `4.99` (`supportsQt6=True`).

---

## Installation

### Requirements
- **QGIS 3.0 – 4.99** (Qt5 and Qt6 supported).

### Method 1: Install from ZIP (Recommended)
1. Download `catchmentflow_3d.zip` from the repository Releases (or compress the `catchment_rain_simulator/` folder into a `.zip` file).
2. Open **QGIS**.
3. Go to **Plugins → Manage and Install Plugins...**
4. Select the **Install from ZIP** tab on the left.
5. Browse to `catchmentflow_3d.zip` and click **Install Plugin**.
6. Go to the **Installed** tab and ensure **CatchmentFlow 3D: Point Catchment & Rain Simulator** is checked.

### Method 2: Manual Installation
1. Clone or download this repository.
2. Copy the `catchment_rain_simulator/` folder into your QGIS plugins directory:
   - **Windows**: `%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\`
   - **Linux**: `~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/`
   - **macOS**: `~/Library/Application Support/QGIS/QGIS3/profiles/default/python/plugins/`
3. Restart QGIS, then open **Plugins → Manage and Install Plugins... → Installed** and enable **CatchmentFlow 3D: Point Catchment & Rain Simulator**.

---

## How to Use

### Step 1: Open CatchmentFlow 3D
1. Load any DEM raster layer into QGIS (or keep a `.tif` DEM ready on disk).
2. Click the **CatchmentFlow 3D** icon on the QGIS toolbar (or open it from **Plugins**).

### Step 2: Select DEM & Pick an Outlet Point
1. Choose your DEM from the raster dropdown (click **Refresh** if newly added), or click **Browse...** to select a DEM file.
2. Click **Click Outlet Point on QGIS Map**.
3. Click any point on your DEM in the QGIS map canvas to set the pour point/outlet.

### Step 3: Delineate Catchment & Bounding Box
1. Click **1. Delineate Catchment & Bounding Box**.
2. The plugin computes the upslope catchment boundary and bounding box and adds them to your QGIS project.

### Step 4: Run 3D Rainfall & Overland Flow Simulation
1. Click **2. Run 3D Rainfall & Flow in Bounding Box** to launch the WebGL2 3D rainfall and shallow-water flow simulator.
2. Use **Reload 3D Bounding Box** to refresh after picking a new point, or **Open in System Browser** to view the 3D simulation full-screen in your web browser.

---

## Repository Structure

```text
catchmentflow-3d/
├── catchment_rain_simulator/
│   ├── __init__.py
│   ├── metadata.txt
│   ├── catchment_rain_plugin.py
│   ├── catchment_dialog.py
│   ├── catchment_engine.py
│   ├── icon.png
│   └── flow_3d/
├── LICENSE
├── .gitignore
└── README.md
```

---

## License & Author

- **Author**: Nikunj Salve (<nksalve.work@gmail.com>)
- **License**: GNU General Public License v3.0 or later (`GPL-3.0-or-later`) — see [LICENSE](LICENSE).
