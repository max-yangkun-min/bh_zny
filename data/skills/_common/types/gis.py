from typing import TypedDict, List, Optional, Any


class GeoJSONFeature(TypedDict):
    type: str
    geometry: dict
    properties: dict


class SituationMapData(TypedDict):
    type: str  # "FeatureCollection"
    features: List[GeoJSONFeature]
    metadata: dict
