"""Simplified wargame simulation engine using Lanchester attrition model."""
import math
import uuid
from typing import Dict, List, Any


def run_lanchester_simulation(
    red_strength: float,
    blue_strength: float,
    red_attrition_rate: float = 0.05,
    blue_attrition_rate: float = 0.04,
    rounds: int = 10,
    terrain_modifier: float = 1.0,
    weather_modifier: float = 1.0,
) -> Dict[str, Any]:
    """Run a simplified Lanchester square-law attrition model.

    Each round:
      red_losses = blue_attrition_rate * blue_strength * terrain_modifier * weather_modifier
      blue_losses = red_attrition_rate * red_strength * terrain_modifier * weather_modifier
    """
    sim_id = str(uuid.uuid4())[:8]
    timeline = []
    key_events = []

    r = red_strength
    b = blue_strength
    initial_r = red_strength
    initial_b = blue_strength

    for rnd in range(1, rounds + 1):
        r_loss = blue_attrition_rate * b * terrain_modifier * weather_modifier
        b_loss = red_attrition_rate * r * terrain_modifier * weather_modifier

        r = max(0, r - r_loss)
        b = max(0, b - b_loss)

        entry = {
            "round": rnd,
            "red_remaining": round(r, 1),
            "blue_remaining": round(b, 1),
            "red_loss_this_round": round(r_loss, 1),
            "blue_loss_this_round": round(b_loss, 1),
        }
        timeline.append(entry)

        # Detect key events
        if r / initial_r < 0.5 and (rnd == 1 or timeline[rnd - 2]["red_remaining"] / initial_r >= 0.5):
            key_events.append({"round": rnd, "event": "红方战斗力降至50%以下"})
        if b / initial_b < 0.5 and (rnd == 1 or timeline[rnd - 2]["blue_remaining"] / initial_b >= 0.5):
            key_events.append({"round": rnd, "event": "蓝方战斗力降至50%以下"})

        if r <= 0 or b <= 0:
            break

    red_loss_pct = round((1 - r / initial_r) * 100, 1)
    blue_loss_pct = round((1 - b / initial_b) * 100, 1)

    if r <= 0:
        outcome = "蓝方胜利"
    elif b <= 0:
        outcome = "红方胜利"
    elif red_loss_pct < blue_loss_pct:
        outcome = "红方优势"
    elif blue_loss_pct < red_loss_pct:
        outcome = "蓝方优势"
    else:
        outcome = "僵持"

    territory_change = round((blue_loss_pct - red_loss_pct) * 0.5, 1)

    return {
        "simulation_id": sim_id,
        "red_plan": "red_default",
        "blue_coa": "blue_default",
        "rounds": len(timeline),
        "red_losses_pct": red_loss_pct,
        "blue_losses_pct": blue_loss_pct,
        "territory_change_pct": territory_change,
        "outcome": outcome,
        "timeline": timeline,
        "key_events": key_events,
    }
