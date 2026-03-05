"""Ballistics and damage probability calculation engine."""
import math
from typing import Dict, Any


def compute_pk(pk_single: float, rounds: int) -> float:
    """Compute cumulative kill probability: Pk = 1 - (1 - pk_single)^n."""
    if pk_single <= 0:
        return 0.0
    if pk_single >= 1:
        return 1.0
    return round(1.0 - math.pow(1.0 - pk_single, rounds), 4)


def compute_ammo_required(desired_pk: float, pk_single: float) -> int:
    """Compute rounds needed to achieve desired Pk.

    n = log(1 - Pk_desired) / log(1 - pk_single)
    """
    if pk_single <= 0 or pk_single >= 1:
        return 1
    if desired_pk <= 0:
        return 0
    if desired_pk >= 1:
        desired_pk = 0.999
    n = math.log(1.0 - desired_pk) / math.log(1.0 - pk_single)
    return math.ceil(n)


def compute_sortie_requirements(targets: list, ammo_per_sortie: int = 4) -> Dict[str, Any]:
    """Compute sortie requirements for a list of targets.

    Each target should have 'required_rounds'.
    """
    total_rounds = sum(t.get("required_rounds", 1) for t in targets)
    sorties = math.ceil(total_rounds / ammo_per_sortie)
    return {
        "total_rounds": total_rounds,
        "ammo_per_sortie": ammo_per_sortie,
        "sorties_required": sorties,
        "targets_count": len(targets),
    }
