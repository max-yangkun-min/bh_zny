"""GeoJSON generation utilities."""
from typing import Dict, List, Any


def make_point(lat: float, lon: float, properties: Dict = None) -> Dict:
    """Create a GeoJSON Point feature."""
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": properties or {},
    }


def make_polygon(coords: List[List[float]], properties: Dict = None) -> Dict:
    """Create a GeoJSON Polygon feature. coords = [[lon, lat], ...]."""
    # Close the ring if not already closed
    if coords and coords[0] != coords[-1]:
        coords = coords + [coords[0]]
    return {
        "type": "Feature",
        "geometry": {"type": "Polygon", "coordinates": [coords]},
        "properties": properties or {},
    }


def make_linestring(coords: List[List[float]], properties: Dict = None) -> Dict:
    """Create a GeoJSON LineString feature."""
    return {
        "type": "Feature",
        "geometry": {"type": "LineString", "coordinates": coords},
        "properties": properties or {},
    }


def make_feature_collection(features: List[Dict], metadata: Dict = None) -> Dict:
    """Create a GeoJSON FeatureCollection."""
    return {
        "type": "FeatureCollection",
        "features": features,
        "metadata": metadata or {},
    }


def units_to_geojson(units: List[Dict], side: str = "unknown") -> List[Dict]:
    """Convert unit records with position to GeoJSON features."""
    features = []
    for u in units:
        pos = u.get("position", {})
        lat = pos.get("lat", 0)
        lon = pos.get("lon", 0)
        props = {
            "unit_id": u.get("unit_id", ""),
            "name": u.get("name", ""),
            "type": u.get("type", ""),
            "side": side,
            "strength": u.get("strength", 0),
            "status": u.get("status", ""),
        }
        features.append(make_point(lat, lon, props))
    return features
