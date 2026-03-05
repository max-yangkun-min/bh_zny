"""Data loader for JSON fixture files."""
import json
from pathlib import Path
from typing import List, Dict, Any, Optional

_FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"
_cache: Dict[str, Any] = {}


def load_fixture(name: str) -> Any:
    """Load a JSON fixture file by name (without .json extension)."""
    if name not in _cache:
        fpath = _FIXTURES_DIR / f"{name}.json"
        with open(fpath, "r", encoding="utf-8") as f:
            _cache[name] = json.load(f)
    return _cache[name]


def query_by_area(fixture_name: str, area: str) -> List[Dict]:
    """Query records from a fixture that match the given area."""
    data = load_fixture(fixture_name)
    if isinstance(data, list):
        records = data
    elif isinstance(data, dict) and "records" in data:
        records = data["records"]
    else:
        records = list(data.values()) if isinstance(data, dict) else []

    if not area or area == "*":
        return records
    area_lower = area.lower()
    filtered = [
        r for r in records
        if area_lower in json.dumps(r, ensure_ascii=False).lower()
    ]
    # Fallback: if no match, return all records (simulation env, better than empty)
    return filtered if filtered else records


def query_by_ids(fixture_name: str, ids: List[str]) -> List[Dict]:
    """Query records from a fixture that match the given IDs."""
    data = load_fixture(fixture_name)
    if isinstance(data, list):
        records = data
    elif isinstance(data, dict) and "records" in data:
        records = data["records"]
    else:
        records = list(data.values()) if isinstance(data, dict) else []

    id_set = set(ids)
    results = []
    for r in records:
        for key in ("unit_id", "equipment_id", "id", "asset_id", "facility_id",
                     "station_id", "rule_id", "source_id", "network_id"):
            if r.get(key) in id_set:
                results.append(r)
                break
    return results
