import json, sys
from pathlib import Path
from typing import Literal

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import math
from langchain.tools import tool
from _common.data.loader import load_fixture, query_by_area
from _common.engines.geo import (
    make_point,
    make_polygon,
    make_linestring,
    make_feature_collection,
    units_to_geojson,
)


# ── symbology 样式表 ──────────────────────────────────────────
_SYMBOLOGY = {
    "friendly": {"color": "#0000FF", "icon": "military-friendly", "size": 24},
    "enemy":    {"color": "#FF0000", "icon": "military-hostile",  "size": 24},
    "key_terrain": {"color": "#008000", "icon": "terrain-feature", "size": 16},
    "movement_route": {"color": "#0000FF", "line_width": 3, "line_style": "dashed"},
    "supply_route":   {"color": "#00AA00", "line_width": 2, "line_style": "dotted"},
    "evacuation_route": {"color": "#FF6600", "line_width": 2, "line_style": "dashed"},
    "fire_coverage": {"fill_color": "#FF000033", "border_color": "#FF0000", "border_width": 2},
    "area_boundary": {"fill_color": "#0000FF11", "border_color": "#0000FF", "border_width": 2, "border_style": "solid"},
    "coordination_line": {"color": "#FF00FF", "line_width": 2, "line_style": "dash-dot"},
    "no_fire_area": {"fill_color": "#FF000044", "border_color": "#FF0000", "border_width": 3, "border_style": "solid"},
    "civilian_facility": {"color": "#FFA500", "icon": "civilian", "size": 14},
    "weather_overlay": {"fill_color": "#88888822"},
}


def _compute_bbox(features):
    """Compute bounding box from GeoJSON features."""
    lats, lons = [], []
    for feat in features:
        geom = feat.get("geometry", {})
        gtype = geom.get("type", "")
        coords = geom.get("coordinates", [])
        if gtype == "Point" and len(coords) >= 2:
            lons.append(coords[0]); lats.append(coords[1])
        elif gtype == "LineString":
            for c in coords:
                if len(c) >= 2: lons.append(c[0]); lats.append(c[1])
        elif gtype == "Polygon":
            for ring in coords:
                for c in ring:
                    if len(c) >= 2: lons.append(c[0]); lats.append(c[1])
    if lats and lons:
        return {
            "min_lat": round(min(lats), 4), "max_lat": round(max(lats), 4),
            "min_lon": round(min(lons), 4), "max_lon": round(max(lons), 4),
            "center_lat": round(sum(lats)/len(lats), 4),
            "center_lon": round(sum(lons)/len(lons), 4),
        }
    return {"min_lat": 0, "max_lat": 0, "min_lon": 0, "max_lon": 0, "center_lat": 0, "center_lon": 0}


def _wrap_layer(features, layer_name, symbology_key=None):
    """Wrap features into a standard GIS layer response."""
    fc = make_feature_collection(features, metadata={"layer": layer_name})
    bbox = _compute_bbox(features)
    return {
        "layer_name": layer_name,
        "geojson": fc,
        "feature_count": len(features),
        "bbox": bbox,
        "symbology": _SYMBOLOGY.get(symbology_key or layer_name, {}),
    }


def _haversine(lat1, lon1, lat2, lon2):
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat/2)**2 + math.cos(math.radians(lat1))*math.cos(math.radians(lat2))*math.sin(dlon/2)**2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))


# ── 工具函数 ──────────────────────────────────────────────────


@tool
async def render_unit_deployment_layer(side: Literal["friendly", "enemy", "both"], area: str) -> dict:
    """渲染部队部署GeoJSON图层。根据阵营和区域生成军标符号图层，包含位置、番号、兵力规模等属性。"""
    features = []

    if side in ("friendly", "both"):
        friendly = query_by_area("friendly_orbat", area)
        features.extend(units_to_geojson(friendly, side="friendly"))

    if side in ("enemy", "both"):
        enemy = query_by_area("enemy_orbat", area)
        features.extend(units_to_geojson(enemy, side="enemy"))

    layer = _wrap_layer(features, "unit_deployment", "friendly" if side == "friendly" else "enemy")
    layer["side_filter"] = side
    layer["area_filter"] = area
    return layer


@tool
async def render_terrain_layer(area: str) -> dict:
    """渲染地形分析GeoJSON图层。包含关键地形（制高点、隘口、渡口）标注、通行能力色块和地形网格。"""
    terrain_data = load_fixture("terrain_grid")
    cells = terrain_data.get("cells", []) if isinstance(terrain_data, dict) else terrain_data
    key_terrain = terrain_data.get("key_terrain", []) if isinstance(terrain_data, dict) else []

    features = []

    # Key terrain as Points
    area_lower = area.lower() if area and area != "*" else ""
    for kt in key_terrain:
        if area_lower and area_lower not in kt.get("name", "").lower() and area_lower not in kt.get("area", "").lower():
            continue
        pos = kt.get("position", {})
        features.append(make_point(pos.get("lat", 0), pos.get("lon", 0), {
            "feature_id": kt.get("feature_id", ""),
            "name": kt.get("name", ""),
            "type": kt.get("type", ""),
            "military_value": kt.get("military_value", ""),
            "control_status": kt.get("control_status", ""),
            "layer": "key_terrain",
        }))

    # Terrain cells as Polygons (approximate each cell as a small square)
    for cell in cells:
        center = cell.get("center", cell.get("position", {}))
        lat = center.get("lat", 0)
        lon = center.get("lon", 0)
        if not lat and not lon:
            continue
        half = 0.025  # ~2.5km half-side
        coords = [
            [lon - half, lat - half], [lon + half, lat - half],
            [lon + half, lat + half], [lon - half, lat + half],
        ]
        features.append(make_polygon(coords, {
            "cell_id": cell.get("cell_id", ""),
            "terrain_type": cell.get("terrain_type", ""),
            "elevation_m": cell.get("elevation_m", 0),
            "trafficability": cell.get("trafficability", ""),
            "concealment": cell.get("concealment", ""),
            "layer": "terrain_cell",
        }))

    layer = _wrap_layer(features, "terrain", "key_terrain")
    layer["key_terrain_count"] = sum(1 for f in features if f.get("properties", {}).get("layer") == "key_terrain")
    layer["terrain_cell_count"] = sum(1 for f in features if f.get("properties", {}).get("layer") == "terrain_cell")
    return layer


@tool
async def render_fire_coverage_layer(units_json: str) -> dict:
    """渲染火力覆盖GeoJSON图层。根据火力单元位置和射程生成射程覆盖圈（圆形近似多边形）和射击扇区。"""
    units_data = json.loads(units_json) if isinstance(units_json, str) else units_json
    unit_list = units_data if isinstance(units_data, list) else units_data.get("units", units_data.get("records", []))

    # Load equipment catalog for range info
    try:
        catalog = load_fixture("equipment_catalog")
        catalog_records = catalog.get("records", []) if isinstance(catalog, dict) else catalog
        catalog_lookup = {r.get("equipment_id", ""): r for r in catalog_records}
    except Exception:
        catalog_lookup = {}

    features = []
    for unit in unit_list:
        pos = unit.get("position", {})
        lat = pos.get("lat", 0)
        lon = pos.get("lon", 0)
        if not lat and not lon:
            continue

        range_km = unit.get("range_km", unit.get("fire_range_km", 0))
        # Try to get range from equipment catalog
        if not range_km:
            eq_id = unit.get("equipment_id", unit.get("weapon_type", ""))
            spec = catalog_lookup.get(eq_id, {})
            range_km = spec.get("range_km", spec.get("max_range_km", 15))

        # Generate circle approximation (32-sided polygon)
        n_points = 32
        circle_coords = []
        for i in range(n_points + 1):
            angle = 2 * math.pi * i / n_points
            d_lat = (range_km / 111.0) * math.cos(angle)
            d_lon = (range_km / (111.0 * math.cos(math.radians(lat)))) * math.sin(angle)
            circle_coords.append([round(lon + d_lon, 6), round(lat + d_lat, 6)])

        unit_id = unit.get("unit_id", unit.get("id", ""))
        features.append(make_polygon(circle_coords, {
            "unit_id": unit_id,
            "name": unit.get("name", ""),
            "range_km": range_km,
            "type": "fire_coverage_circle",
            "layer": "fire_coverage",
        }))

        # Also add the unit position as a point
        features.append(make_point(lat, lon, {
            "unit_id": unit_id,
            "name": unit.get("name", ""),
            "type": "fire_unit_position",
            "range_km": range_km,
            "layer": "fire_coverage",
        }))

    return _wrap_layer(features, "fire_coverage", "fire_coverage")


@tool
async def render_route_layer(routes_json: str) -> dict:
    """渲染路线GeoJSON图层。支持机动路线、补给路线、后送路线等多种路线类型的可视化。"""
    routes_data = json.loads(routes_json) if isinstance(routes_json, str) else routes_json
    route_list = routes_data if isinstance(routes_data, list) else routes_data.get("routes", routes_data.get("supply_routes", routes_data.get("evacuation_routes", [])))

    features = []
    for route in route_list:
        waypoints = route.get("waypoints", [])
        route_type = route.get("type", route.get("route_type", "movement"))

        # Build coordinate array from waypoints
        coords = []
        if waypoints:
            for wp in waypoints:
                if isinstance(wp, dict):
                    coords.append([wp.get("lon", 0), wp.get("lat", 0)])
                elif isinstance(wp, list) and len(wp) >= 2:
                    coords.append(wp)
        else:
            # Try from/to positions
            from_pos = route.get("from_position", route.get("unit_position", route.get("depot_position", {})))
            to_pos = route.get("to_position", route.get("destination", {}))
            if from_pos and to_pos:
                coords = [
                    [from_pos.get("lon", 0), from_pos.get("lat", 0)],
                    [to_pos.get("lon", 0), to_pos.get("lat", 0)],
                ]

        if len(coords) < 2:
            continue

        route_id = route.get("route_id", route.get("id", ""))
        props = {
            "route_id": route_id,
            "name": route.get("name", route.get("route_name", "")),
            "route_type": route_type,
            "distance_km": route.get("distance_km", route.get("total_distance_km", 0)),
            "layer": "route",
        }
        features.append(make_linestring(coords, props))

        # Add waypoint markers
        for i, wp in enumerate(waypoints):
            if isinstance(wp, dict) and wp.get("lat") and wp.get("lon"):
                features.append(make_point(wp["lat"], wp["lon"], {
                    "route_id": route_id,
                    "waypoint_index": i,
                    "name": wp.get("name", f"WP-{i}"),
                    "layer": "route_waypoint",
                }))

    sym_key = "movement_route"
    if route_list and isinstance(route_list[0], dict):
        rt = route_list[0].get("type", route_list[0].get("route_type", ""))
        if "supply" in rt or "ammo" in rt or "fuel" in rt:
            sym_key = "supply_route"
        elif "evac" in rt or "medical" in rt:
            sym_key = "evacuation_route"

    return _wrap_layer(features, "route", sym_key)


@tool
async def render_area_boundary_layer(areas_json: str) -> dict:
    """渲染区域划分GeoJSON图层。包含责任区、火力协调线(FCL)、前沿协调线(FSCL)、禁射区(NFA)等协调措施。"""
    areas_data = json.loads(areas_json) if isinstance(areas_json, str) else areas_json
    area_list = areas_data if isinstance(areas_data, list) else areas_data.get("areas", areas_data.get("boundaries", areas_data.get("coordination_measures", [])))

    features = []
    for area in area_list:
        area_type = area.get("type", area.get("area_type", "boundary"))
        coords = area.get("coordinates", area.get("boundary", area.get("polygon", [])))
        line_coords = area.get("line", area.get("line_coordinates", []))

        area_id = area.get("area_id", area.get("id", area.get("name", "")))
        base_props = {
            "area_id": area_id,
            "name": area.get("name", ""),
            "area_type": area_type,
            "layer": "area_boundary",
        }

        if area_type in ("NFA", "no_fire_area", "RFA", "restricted_fire_area"):
            # Polygon zone
            if coords and len(coords) >= 3:
                poly_coords = [[c.get("lon", 0) if isinstance(c, dict) else (c[1] if len(c) > 1 else 0),
                                 c.get("lat", 0) if isinstance(c, dict) else (c[0] if len(c) > 0 else 0)]
                                for c in coords]
                features.append(make_polygon(poly_coords, {**base_props, "symbology_key": "no_fire_area"}))
            elif area.get("position") and area.get("radius_km"):
                # Circle NFA
                pos = area["position"]
                r = area["radius_km"]
                lat, lon = pos.get("lat", 0), pos.get("lon", 0)
                n = 32
                circle = []
                for i in range(n + 1):
                    angle = 2 * math.pi * i / n
                    d_lat = (r / 111.0) * math.cos(angle)
                    d_lon = (r / (111.0 * math.cos(math.radians(lat)))) * math.sin(angle)
                    circle.append([round(lon + d_lon, 6), round(lat + d_lat, 6)])
                features.append(make_polygon(circle, {**base_props, "radius_km": r, "symbology_key": "no_fire_area"}))

        elif area_type in ("FCL", "FSCL", "coordination_line", "boundary_line"):
            # Line feature
            if line_coords and len(line_coords) >= 2:
                lc = [[c.get("lon", 0) if isinstance(c, dict) else (c[1] if len(c) > 1 else 0),
                        c.get("lat", 0) if isinstance(c, dict) else (c[0] if len(c) > 0 else 0)]
                       for c in line_coords]
                features.append(make_linestring(lc, {**base_props, "symbology_key": "coordination_line"}))

        else:
            # General area polygon
            if coords and len(coords) >= 3:
                poly_coords = [[c.get("lon", 0) if isinstance(c, dict) else (c[1] if len(c) > 1 else 0),
                                 c.get("lat", 0) if isinstance(c, dict) else (c[0] if len(c) > 0 else 0)]
                                for c in coords]
                features.append(make_polygon(poly_coords, {**base_props, "symbology_key": "area_boundary"}))

    return _wrap_layer(features, "area_boundary", "area_boundary")


@tool
async def render_composite_situation_map(layers_json: str) -> dict:
    """合成多图层综合态势图。将多个GIS图层叠加合并为一张完整的作战态势GeoJSON地图，附带样式和视口信息。"""
    layers_data = json.loads(layers_json) if isinstance(layers_json, str) else layers_json
    layer_list = layers_data if isinstance(layers_data, list) else layers_data.get("layers", [])

    all_features = []
    layer_summary = {}

    for layer in layer_list:
        if not isinstance(layer, dict):
            continue
        layer_name = layer.get("layer_name", "unknown")
        geojson = layer.get("geojson", {})
        if not isinstance(geojson, dict):
            continue
        feats = geojson.get("features", [])
        all_features.extend(feats)
        layer_summary[layer_name] = len(feats)

    bbox = _compute_bbox(all_features)

    composite = make_feature_collection(all_features, metadata={
        "composite": True,
        "layers_merged": list(layer_summary.keys()),
    })

    return {
        "situation_map": composite,
        "viewport": {
            "bbox": bbox,
            "zoom_level": 10,
            "projection": "EPSG:4326",
        },
        "symbology": _SYMBOLOGY,
        "grid_overlay": {
            "grid_type": "MGRS",
            "grid_interval_km": 10,
        },
        "layer_summary": layer_summary,
        "total_features": len(all_features),
        "render_config": {
            "base_map": "military_topographic",
            "coordinate_system": "WGS84",
            "scale": "1:100000",
        },
    }
