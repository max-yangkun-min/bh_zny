import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture
from _common.engines.ballistics import compute_pk, compute_ammo_required


@tool
async def allocate_ammunition(fire_plan: str, ammo_pool: str) -> dict:
    """根据火力计划分配弹药，计算各地域火力密度，确保弹药供应满足作战需求。

    Args:
        fire_plan: 火力计划 JSON，结构: {"targets": [{"target_id": "...", "name": "...", "desired_pk": 0.8, "ammo_type": "..."}]} 或 {"targets": [{"id": "...", "preferred_ammo": "..."}]}.
        ammo_pool: 弹药库存 JSON，结构: {"items": {"ammo_type": quantity}} 或 {"items": [{"ammo_type": "...", "quantity": N, "pk_single": 0.3}]} 或 {"ammo": [...]}.
    """
    plan = json.loads(fire_plan) if isinstance(fire_plan, str) else fire_plan
    pool = json.loads(ammo_pool) if isinstance(ammo_pool, str) else ammo_pool

    # Load ammo catalog for pk_single values
    try:
        ammo_catalog = load_fixture("ammo_catalog")
        if isinstance(ammo_catalog, dict) and "records" in ammo_catalog:
            catalog_records = ammo_catalog["records"]
        elif isinstance(ammo_catalog, list):
            catalog_records = ammo_catalog
        else:
            catalog_records = list(ammo_catalog.values()) if isinstance(ammo_catalog, dict) else []
    except Exception:
        catalog_records = []

    # Build a lookup from ammo type to catalog info (pk_single, etc.)
    catalog_lookup = {}
    for rec in catalog_records:
        ammo_type = rec.get("ammo_type") or rec.get("type") or rec.get("name", "")
        if ammo_type:
            catalog_lookup[ammo_type] = rec

    # Build available pool: {ammo_type: {"quantity": N, "pk_single": float, ...}}
    available = {}
    pool_items = pool.get("items", pool.get("ammo", []))
    if isinstance(pool_items, dict):
        for atype, qty in pool_items.items():
            pk_single = catalog_lookup.get(atype, {}).get("pk_single", 0.3)
            available[atype] = {"quantity": qty, "pk_single": pk_single}
    elif isinstance(pool_items, list):
        for item in pool_items:
            atype = item.get("ammo_type") or item.get("type") or item.get("name", "unknown")
            qty = item.get("quantity", 0)
            pk_single = item.get("pk_single", catalog_lookup.get(atype, {}).get("pk_single", 0.3))
            available[atype] = {"quantity": qty, "pk_single": pk_single}

    targets = plan.get("targets", [])
    allocations = []
    total_allocated = 0
    shortfalls = []

    for target in targets:
        target_id = target.get("target_id") or target.get("id", "unknown")
        target_name = target.get("name", target_id)
        desired_pk = target.get("desired_pk", 0.8)
        preferred_ammo = target.get("ammo_type") or target.get("preferred_ammo", None)

        # Find best ammo for this target: prefer specified, then highest pk_single with stock
        best_ammo = None
        best_pk_single = 0.0

        if preferred_ammo and preferred_ammo in available and available[preferred_ammo]["quantity"] > 0:
            best_ammo = preferred_ammo
            best_pk_single = available[preferred_ammo]["pk_single"]
        else:
            # Select ammo with the highest pk_single that still has stock
            for atype, info in available.items():
                if info["quantity"] > 0 and info["pk_single"] > best_pk_single:
                    best_ammo = atype
                    best_pk_single = info["pk_single"]

        if best_ammo is None or best_pk_single <= 0:
            shortfalls.append({
                "target_id": target_id,
                "target_name": target_name,
                "desired_pk": desired_pk,
                "reason": "无可用弹药或所有弹药毁伤概率为零",
            })
            allocations.append({
                "target_id": target_id,
                "target_name": target_name,
                "ammo_type": None,
                "rounds_required": 0,
                "rounds_allocated": 0,
                "achieved_pk": 0.0,
                "status": "unallocated",
            })
            continue

        # Compute required rounds
        rounds_required = compute_ammo_required(desired_pk, best_pk_single)
        rounds_available = available[best_ammo]["quantity"]
        rounds_allocated = min(rounds_required, rounds_available)

        # Deduct from pool
        available[best_ammo]["quantity"] -= rounds_allocated

        # Compute achieved pk with allocated rounds
        achieved_pk = compute_pk(best_pk_single, rounds_allocated)

        status = "fully_allocated" if rounds_allocated >= rounds_required else "partial"
        if rounds_allocated < rounds_required:
            shortfalls.append({
                "target_id": target_id,
                "target_name": target_name,
                "desired_pk": desired_pk,
                "achieved_pk": achieved_pk,
                "shortfall_rounds": rounds_required - rounds_allocated,
                "reason": f"弹药 {best_ammo} 库存不足",
            })

        total_allocated += rounds_allocated
        allocations.append({
            "target_id": target_id,
            "target_name": target_name,
            "ammo_type": best_ammo,
            "pk_single": best_pk_single,
            "rounds_required": rounds_required,
            "rounds_allocated": rounds_allocated,
            "achieved_pk": achieved_pk,
            "desired_pk": desired_pk,
            "status": status,
        })

    # Remaining pool
    remaining_pool = {atype: info["quantity"] for atype, info in available.items()}

    return {
        "allocations": allocations,
        "total_rounds_allocated": total_allocated,
        "targets_count": len(targets),
        "fully_allocated_count": sum(1 for a in allocations if a["status"] == "fully_allocated"),
        "partial_count": sum(1 for a in allocations if a["status"] == "partial"),
        "unallocated_count": sum(1 for a in allocations if a["status"] == "unallocated"),
        "shortfalls": shortfalls,
        "remaining_pool": remaining_pool,
    }
