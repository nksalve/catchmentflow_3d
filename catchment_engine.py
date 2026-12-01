# -*- coding: utf-8 -*-
"""
catchment_engine.py
Universal QGIS hydrology engine using ONLY built-in osgeo (GDAL/OGR/OSR) and NumPy.
Zero third-party dependencies (no rasterio, no shapely) — works across all QGIS 3.x and 4.x versions.
"""

import os
import json
import heapq
import math
import numpy as np
from osgeo import gdal, ogr, osr

gdal.UseExceptions()
gdal.AllRegister()
ogr.RegisterAll()

# 8-neighbor offsets: E, SE, S, SW, W, NW, N, NE
DR = np.array([0, 1, 1, 1, 0, -1, -1, -1], dtype=np.int32)
DC = np.array([1, 1, 0, -1, -1, -1, 0, 1], dtype=np.int32)
DIST = np.array([1.0, 1.41421356, 1.0, 1.41421356, 1.0, 1.41421356, 1.0, 1.41421356], dtype=np.float64)
OPPOSITE = np.array([4, 5, 6, 7, 0, 1, 2, 3], dtype=np.int8)

_DEM_CACHE = {}


def _is_projected_srs(proj_wkt):
    if not proj_wkt:
        return False
    srs = osr.SpatialReference(wkt=proj_wkt)
    return bool(srs.IsProjected())


def _cell_meters(gt, proj_wkt, H, W):
    if _is_projected_srs(proj_wkt):
        return abs(gt[1]), abs(gt[5])
    lat_center = gt[3] + (H / 2.0) * gt[5]
    lat_rad = math.radians(lat_center)
    cw = abs(gt[1]) * 111320.0 * max(0.1, math.cos(lat_rad))
    ch = abs(gt[5]) * 110540.0
    return cw, ch


def prepare_dem_hydrology(dem_path, progress_callback=None):
    """
    Loads DEM via GDAL, runs Priority-Flood sink filling, computes cycle-free D8 flow directions
    and flow accumulation. Caches to memory and <dem_path>.hydro_cache.npz.
    """
    def upd(pct, msg):
        if progress_callback:
            progress_callback(pct, msg)

    mtime = os.path.getmtime(dem_path)
    cache_key = (os.path.abspath(dem_path), mtime)
    if cache_key in _DEM_CACHE:
        upd(50, "Using cached DEM hydrology...")
        return _DEM_CACHE[cache_key]

    upd(10, f"Reading DEM: {os.path.basename(dem_path)}")
    ds = gdal.Open(dem_path, gdal.GA_ReadOnly)
    if ds is None:
        raise RuntimeError(f"Could not open DEM with GDAL: {dem_path}")

    W = ds.RasterXSize
    H = ds.RasterYSize
    gt = ds.GetGeoTransform()
    proj_wkt = ds.GetProjection() or ""
    band = ds.GetRasterBand(1)
    nodata = band.GetNoDataValue()
    dem = band.ReadAsArray().astype(np.float64)
    ds = None

    valid = np.isfinite(dem)
    if nodata is not None:
        valid &= (dem != nodata)

    cell_w_m, cell_h_m = _cell_meters(gt, proj_wkt, H, W)
    cell_area_m2 = cell_w_m * cell_h_m
    bounds = (
        min(gt[0], gt[0] + W * gt[1]),
        min(gt[3], gt[3] + H * gt[5]),
        max(gt[0], gt[0] + W * gt[1]),
        max(gt[3], gt[3] + H * gt[5]),
    )

    disk_cache = dem_path + ".hydro_cache.npz"
    if os.path.exists(disk_cache):
        try:
            npz = np.load(disk_cache)
            if float(npz["mtime"][0]) == float(mtime) and npz["flow_dir"].shape == (H, W):
                upd(65, "Loaded precomputed DEM hydrology cache...")
                info = {
                    "dem": dem,
                    "valid": valid,
                    "flow_dir": npz["flow_dir"],
                    "acc": npz["acc"],
                    "gt": gt,
                    "proj_wkt": proj_wkt,
                    "bounds": bounds,
                    "H": H,
                    "W": W,
                    "cell_w_m": cell_w_m,
                    "cell_h_m": cell_h_m,
                    "cell_area_m2": cell_area_m2,
                }
                _DEM_CACHE[cache_key] = info
                return info
        except Exception:
            pass

    upd(20, f"Filling depressions & computing D8 drainage ({W}x{H})...")
    filled = np.full((H, W), np.inf, dtype=np.float64)
    visited = np.zeros((H, W), dtype=bool)
    flow_dir = np.full((H, W), -1, dtype=np.int8)
    pq = []

    for r in range(H):
        for c in range(W):
            if not valid[r, c]:
                continue
            is_edge = (r == 0 or r == H - 1 or c == 0 or c == W - 1)
            if not is_edge:
                for k in range(8):
                    if not valid[r + int(DR[k]), c + int(DC[k])]:
                        is_edge = True
                        break
            if is_edge:
                heapq.heappush(pq, (float(dem[r, c]), 0, r, c))
                visited[r, c] = True
                filled[r, c] = dem[r, c]

    step = 0
    while pq:
        elev, _, r, c = heapq.heappop(pq)
        for k in range(8):
            nr, nc = r + int(DR[k]), c + int(DC[k])
            if 0 <= nr < H and 0 <= nc < W and valid[nr, nc] and not visited[nr, nc]:
                visited[nr, nc] = True
                step += 1
                if dem[nr, nc] <= elev:
                    filled[nr, nc] = elev
                    flow_dir[nr, nc] = OPPOSITE[k]
                    heapq.heappush(pq, (elev, step, nr, nc))
                else:
                    filled[nr, nc] = dem[nr, nc]
                    flow_dir[nr, nc] = OPPOSITE[k]
                    heapq.heappush(pq, (float(dem[nr, nc]), step, nr, nc))

    upd(45, "Refining steepest-descent D8 flow directions...")
    best_slope = np.zeros((H, W), dtype=np.float64)
    for k in range(8):
        dr, dc, d = int(DR[k]), int(DC[k]), DIST[k]
        r0, r1 = max(0, -dr), min(H, H - dr)
        c0, c1 = max(0, -dc), min(W, W - dc)
        nr0, nr1 = max(0, dr), min(H, H + dr)
        nc0, nc1 = max(0, dc), min(W, W + dc)

        sub_z = filled[r0:r1, c0:c1]
        nbr_z = filled[nr0:nr1, nc0:nc1]
        sub_v = valid[r0:r1, c0:c1] & valid[nr0:nr1, nc0:nc1]
        slope = np.where(sub_v, (sub_z - nbr_z) / d, -1.0)

        better = slope > best_slope[r0:r1, c0:c1]
        best_slope[r0:r1, c0:c1] = np.where(better, slope, best_slope[r0:r1, c0:c1])
        flow_dir[r0:r1, c0:c1] = np.where(better, k, flow_dir[r0:r1, c0:c1])

    upd(60, "Computing flow accumulation...")
    indeg = np.zeros((H, W), dtype=np.int32)
    for k in range(8):
        dr, dc = int(DR[k]), int(DC[k])
        r0, r1 = max(0, -dr), min(H, H - dr)
        c0, c1 = max(0, -dc), min(W, W - dc)
        nr0, nr1 = max(0, dr), min(H, H + dr)
        nc0, nc1 = max(0, dc), min(W, W + dc)
        mask_k = (flow_dir[r0:r1, c0:c1] == k)
        np.add.at(indeg[nr0:nr1, nc0:nc1], mask_k, 1)

    acc = np.where(valid, 1, 0).astype(np.int32)
    q_r, q_c = np.where((indeg == 0) & valid)
    queue = list(zip(q_r.tolist(), q_c.tolist()))
    head = 0
    while head < len(queue):
        r, c = queue[head]
        head += 1
        k = int(flow_dir[r, c])
        if k >= 0:
            nr, nc = r + int(DR[k]), c + int(DC[k])
            if 0 <= nr < H and 0 <= nc < W and valid[nr, nc]:
                acc[nr, nc] += acc[r, c]
                indeg[nr, nc] -= 1
                if indeg[nr, nc] == 0:
                    queue.append((nr, nc))

    try:
        np.savez(disk_cache, mtime=np.array([mtime], dtype=np.float64), flow_dir=flow_dir, acc=acc)
    except Exception:
        pass

    info = {
        "dem": dem,
        "valid": valid,
        "flow_dir": flow_dir,
        "acc": acc,
        "gt": gt,
        "proj_wkt": proj_wkt,
        "bounds": bounds,
        "H": H,
        "W": W,
        "cell_w_m": cell_w_m,
        "cell_h_m": cell_h_m,
        "cell_area_m2": cell_area_m2,
    }
    _DEM_CACHE[cache_key] = info
    return info


def _polygonize_mask(catch_mask, gt, proj_wkt):
    """Polygonizes binary uint8 mask using pure GDAL/OGR and returns unioned OGR Geometry."""
    H, W = catch_mask.shape
    mem_drv = gdal.GetDriverByName("MEM")
    m_ds = mem_drv.Create("", W, H, 1, gdal.GDT_Byte)
    m_ds.SetGeoTransform(gt)
    if proj_wkt:
        m_ds.SetProjection(proj_wkt)
    m_band = m_ds.GetRasterBand(1)
    m_band.WriteArray(catch_mask)

    srs = osr.SpatialReference()
    if proj_wkt:
        srs.ImportFromWkt(proj_wkt)

    ogr_mem = ogr.GetDriverByName("Memory")
    v_ds = ogr_mem.CreateDataSource("mem_poly")
    v_lyr = v_ds.CreateLayer("catch", srs, ogr.wkbPolygon)
    v_lyr.CreateField(ogr.FieldDefn("val", ogr.OFTInteger))
    gdal.Polygonize(m_band, m_band, v_lyr, 0)

    union_geom = None
    for feat in v_lyr:
        g = feat.GetGeometryRef()
        if g is not None:
            g_clone = g.Clone()
            union_geom = g_clone if union_geom is None else union_geom.Union(g_clone)

    v_ds = None
    m_ds = None
    return union_geom


def _make_rect_ogr(minx, miny, maxx, maxy):
    ring = ogr.Geometry(ogr.wkbLinearRing)
    ring.AddPoint(minx, miny)
    ring.AddPoint(maxx, miny)
    ring.AddPoint(maxx, maxy)
    ring.AddPoint(minx, maxy)
    ring.AddPoint(minx, miny)
    poly = ogr.Geometry(ogr.wkbPolygon)
    poly.AddGeometry(ring)
    return poly


def delineate_catchment_at_point(
    dem_path,
    x_coord,
    y_coord,
    snap_radius_cells=2,
    bbox_padding_pct=10.0,
    out_catchment_gpkg=None,
    out_bbox_gpkg=None,
    out_point_gpkg=None,
    progress_callback=None
):
    """
    Delineates the catchment draining to (x_coord, y_coord) in DEM CRS,
    builds its bounding box, and optionally exports GPKG layers.
    """
    def upd(pct, msg):
        if progress_callback:
            progress_callback(pct, msg)

    info = prepare_dem_hydrology(dem_path, progress_callback=progress_callback)
    dem = info["dem"]
    valid = info["valid"]
    flow_dir = info["flow_dir"]
    acc = info["acc"]
    gt = info["gt"]
    proj_wkt = info["proj_wkt"]
    bounds = info["bounds"]
    H, W = info["H"], info["W"]
    cell_area_m2 = info["cell_area_m2"]

    col_f = (x_coord - gt[0]) / gt[1]
    row_f = (y_coord - gt[3]) / gt[5]
    r0 = int(math.floor(row_f))
    c0 = int(math.floor(col_f))

    if not (0 <= r0 < H and 0 <= c0 < W) or not valid[r0, c0]:
        raise ValueError("Clicked point is outside the valid DEM area.")

    best_r, best_c = r0, c0
    if snap_radius_cells > 0:
        best_acc = acc[r0, c0]
        for dr in range(-snap_radius_cells, snap_radius_cells + 1):
            for dc in range(-snap_radius_cells, snap_radius_cells + 1):
                nr, nc = r0 + dr, c0 + dc
                if 0 <= nr < H and 0 <= nc < W and valid[nr, nc]:
                    if acc[nr, nc] > best_acc:
                        best_acc = acc[nr, nc]
                        best_r, best_c = nr, nc

    pour_x = gt[0] + (best_c + 0.5) * gt[1]
    pour_y = gt[3] + (best_r + 0.5) * gt[5]

    upd(75, f"Tracing upslope catchment from ({best_r}, {best_c})...")
    catch_mask = np.zeros((H, W), dtype=np.uint8)
    catch_mask[best_r, best_c] = 1
    stack = [(best_r, best_c)]

    while stack:
        r, c = stack.pop()
        for k in range(8):
            nr, nc = r + int(DR[k]), c + int(DC[k])
            if 0 <= nr < H and 0 <= nc < W and valid[nr, nc] and not catch_mask[nr, nc]:
                if flow_dir[nr, nc] == OPPOSITE[k]:
                    catch_mask[nr, nc] = 1
                    stack.append((nr, nc))

    upd(85, "Vectorizing catchment polygon & bounding box...")
    catch_geom = _polygonize_mask(catch_mask, gt, proj_wkt)
    if catch_geom is None:
        raise ValueError("No catchment polygon could be extracted at this point.")

    minx, maxx, miny, maxy = catch_geom.GetEnvelope()
    pad_x = max(abs(gt[1]) * 2.0, (maxx - minx) * (bbox_padding_pct / 100.0))
    pad_y = max(abs(gt[5]) * 2.0, (maxy - miny) * (bbox_padding_pct / 100.0))

    b_minx = max(bounds[0], minx - pad_x)
    b_miny = max(bounds[1], miny - pad_y)
    b_maxx = min(bounds[2], maxx + pad_x)
    b_maxy = min(bounds[3], maxy + pad_y)
    bbox_geom = _make_rect_ogr(b_minx, b_miny, b_maxx, b_maxy)

    cell_count = int(np.sum(catch_mask))
    area_m2 = cell_count * cell_area_m2
    area_ha = area_m2 / 10000.0
    area_km2 = area_m2 / 1_000_000.0
    catch_elevs = dem[catch_mask == 1]
    outlet_elev = float(dem[best_r, best_c])
    min_elev = float(np.min(catch_elevs))
    max_elev = float(np.max(catch_elevs))
    mean_elev = float(np.mean(catch_elevs))
    relief = max_elev - outlet_elev

    stats = {
        "cell_count": cell_count,
        "area_m2": round(area_m2, 1),
        "area_ha": round(area_ha, 3),
        "area_km2": round(area_km2, 4),
        "outlet_elev_m": round(outlet_elev, 2),
        "min_elev_m": round(min_elev, 2),
        "max_elev_m": round(max_elev, 2),
        "mean_elev_m": round(mean_elev, 2),
        "relief_m": round(relief, 2),
        "pour_x": pour_x,
        "pour_y": pour_y,
        "bbox": (b_minx, b_miny, b_maxx, b_maxy),
        "catch_mask": catch_mask,
        "crs_wkt": proj_wkt
    }

    srs = osr.SpatialReference()
    if proj_wkt:
        srs.ImportFromWkt(proj_wkt)

    if out_catchment_gpkg:
        _write_gpkg_feature(
            out_catchment_gpkg, "catchment_area", srs, ogr.wkbMultiPolygon,
            catch_geom, force_multi=True,
            attrs=[
                ("Area_km2", ogr.OFTReal, stats["area_km2"]),
                ("Area_Ha", ogr.OFTReal, stats["area_ha"]),
                ("Area_m2", ogr.OFTReal, stats["area_m2"]),
                ("OutletElev", ogr.OFTReal, stats["outlet_elev_m"]),
                ("MaxElev_m", ogr.OFTReal, stats["max_elev_m"]),
                ("MeanElev_m", ogr.OFTReal, stats["mean_elev_m"]),
                ("Relief_m", ogr.OFTReal, stats["relief_m"]),
                ("Cells", ogr.OFTInteger, stats["cell_count"]),
            ]
        )

    if out_bbox_gpkg:
        _write_gpkg_feature(
            out_bbox_gpkg, "catchment_bbox", srs, ogr.wkbPolygon,
            bbox_geom, force_multi=False,
            attrs=[
                ("MinX", ogr.OFTReal, round(b_minx, 6)),
                ("MinY", ogr.OFTReal, round(b_miny, 6)),
                ("MaxX", ogr.OFTReal, round(b_maxx, 6)),
                ("MaxY", ogr.OFTReal, round(b_maxy, 6)),
                ("Area_Ha", ogr.OFTReal, stats["area_ha"]),
            ]
        )

    if out_point_gpkg:
        pt_geom = ogr.Geometry(ogr.wkbPoint)
        pt_geom.AddPoint(pour_x, pour_y)
        _write_gpkg_feature(
            out_point_gpkg, "pour_point", srs, ogr.wkbPoint,
            pt_geom, force_multi=False,
            attrs=[
                ("Elev_m", ogr.OFTReal, stats["outlet_elev_m"]),
                ("Area_Ha", ogr.OFTReal, stats["area_ha"]),
                ("FlowCells", ogr.OFTInteger, int(acc[best_r, best_c])),
            ]
        )

    upd(100, f"Catchment delineated: {area_ha:.2f} ha ({cell_count:,} cells)")
    return stats


def extract_bbox_dem_for_3d(dem_path, bbox_tuple, catch_mask_full=None, max_dim=220):
    """
    Crops DEM to bbox_tuple (minx, miny, maxx, maxy) using GDAL bilinear resampling
    and marks cells inside catch_mask_full as sec=0 and outside as sec=-1.
    """
    b_minx, b_miny, b_maxx, b_maxy = bbox_tuple
    ds = gdal.Open(dem_path, gdal.GA_ReadOnly)
    W0, H0 = ds.RasterXSize, ds.RasterYSize
    gt = ds.GetGeoTransform()
    proj_wkt = ds.GetProjection() or ""
    band = ds.GetRasterBand(1)
    nodata = band.GetNoDataValue()

    c0 = max(0, int(math.floor((b_minx - gt[0]) / gt[1])))
    c1 = min(W0, int(math.ceil((b_maxx - gt[0]) / gt[1])))
    r0 = max(0, int(math.floor((b_maxy - gt[3]) / gt[5])))
    r1 = min(H0, int(math.ceil((b_miny - gt[3]) / gt[5])))
    win_w = max(1, c1 - c0)
    win_h = max(1, r1 - r0)

    max_side = float(max(win_h, win_w))
    if max_side > max_dim:
        scale = max_dim / max_side
    elif max_side < 96.0:
        scale = min(4.0, 96.0 / max_side)
    else:
        scale = 1.0
    H = max(16, int(round(win_h * scale)))
    W = max(16, int(round(win_w * scale)))

    dem_crop = band.ReadAsArray(
        c0, r0, win_w, win_h,
        buf_xsize=W, buf_ysize=H,
        resample_alg=gdal.GRIORA_Bilinear
    ).astype(np.float32)
    ds = None

    cb_l = gt[0] + c0 * gt[1]
    cb_r = gt[0] + (c0 + win_w) * gt[1]
    cb_t = gt[3] + r0 * gt[5]
    cb_b = gt[3] + (r0 + win_h) * gt[5]

    if _is_projected_srs(proj_wkt):
        cell_w_m = abs(cb_r - cb_l) / float(W)
        cell_h_m = abs(cb_t - cb_b) / float(H)
    else:
        lat_c = (cb_b + cb_t) / 2.0
        cell_w_m = abs(cb_r - cb_l) / float(W) * 111320.0 * max(0.1, math.cos(math.radians(lat_c)))
        cell_h_m = abs(cb_t - cb_b) / float(H) * 110540.0
    cell_m = (cell_w_m + cell_h_m) / 2.0

    valid = np.isfinite(dem_crop)
    if nodata is not None:
        valid &= (dem_crop != nodata)

    if catch_mask_full is not None:
        sub_mask = catch_mask_full[r0:r0 + win_h, c0:c0 + win_w]
        rr = np.clip((np.arange(H) * (win_h / float(H))).astype(int), 0, win_h - 1)
        cc = np.clip((np.arange(W) * (win_w / float(W))).astype(int), 0, win_w - 1)
        mask_resampled = sub_mask[np.ix_(rr, cc)] > 0
        sec = np.where(valid & mask_resampled, 0, -1).astype(np.int8)
    else:
        sec = np.where(valid, 0, -1).astype(np.int8)

    min_z = float(np.nanmin(dem_crop[valid])) if np.any(valid) else 0.0
    ex_list = [round(float(v), 2) if np.isfinite(v) else round(min_z, 2) for v in dem_crop.ravel()]
    sec_list = [int(v) for v in sec.ravel()]

    return {
        "W": W,
        "H": H,
        "cell": round(cell_m, 2),
        "ex": ex_list,
        "sec": sec_list,
        "crop_bounds": (cb_l, cb_b, cb_r, cb_t)
    }


def _write_gpkg_feature(gpkg_path, layer_name, srs, geom_type, ogr_geom, force_multi=False, attrs=None):
    os.makedirs(os.path.dirname(os.path.abspath(gpkg_path)), exist_ok=True)
    drv = ogr.GetDriverByName("GPKG")
    if os.path.exists(gpkg_path):
        drv.DeleteDataSource(gpkg_path)
    ds = drv.CreateDataSource(gpkg_path)
    lyr = ds.CreateLayer(layer_name, srs, geom_type)
    if attrs:
        for name, ftype, _ in attrs:
            lyr.CreateField(ogr.FieldDefn(name, ftype))
    feat = ogr.Feature(lyr.GetLayerDefn())
    if attrs:
        for name, _, val in attrs:
            feat.SetField(name, val)
    g = ogr_geom.Clone()
    if force_multi:
        g = ogr.ForceToMultiPolygon(g)
    feat.SetGeometry(g)
    lyr.CreateFeature(feat)
    ds = None
