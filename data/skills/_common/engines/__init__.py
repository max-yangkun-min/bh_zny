from .combat_power import compute_combat_power
from .force_ratio import compute_force_ratio
from .ballistics import compute_pk, compute_ammo_required
from .movement import compute_movement_time, compute_route_time
from .logistics_calc import compute_fuel_consumption, compute_ammo_consumption
from .scoring import weighted_score, multi_criteria_rank
from .wargame import run_lanchester_simulation
from .geo import make_point, make_polygon, make_feature_collection, units_to_geojson
from .diff import detect_changes, detect_spacetime_conflicts
