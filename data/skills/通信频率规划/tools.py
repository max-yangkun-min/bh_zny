import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
import hashlib
from _common.data.loader import load_fixture


@tool
async def allocate_frequencies(networks: str, spectrum: str) -> dict:
    """分配通信频率。根据各通信网络需求和可用频谱资源进行频率规划和分配，避免相互干扰。

    Args:
        networks: 通信网络需求列表 JSON，结构: [{"network_id": "...", "name": "...", "type": "tactical", "frequency_band": "HF|VHF|UHF|SHF", "frequency_mhz": 0, "backup_freq_mhz": 0, "bandwidth_mhz": 0.025, "encryption": "AES-256"}] 或 {"networks": [...]}。frequency_mhz/backup_freq_mhz 为 0 表示由系统自动分配。
        spectrum: 可用频谱资源 JSON，结构: [{"band": "VHF", "military_allocated": [[30, 88]], "available_channels": 100}] 或 {"bands": [...]}。留空则自动加载 frequency_spectrum fixture。
    """
    networks_data = json.loads(networks) if isinstance(networks, str) else networks
    spectrum_data = json.loads(spectrum) if isinstance(spectrum, str) else spectrum

    # Load frequency spectrum fixture for available channels
    try:
        freq_fixture = load_fixture("frequency_spectrum")
        bands_info = freq_fixture.get("bands", []) if isinstance(freq_fixture, dict) else []
        existing_hopping_sets = freq_fixture.get("hopping_sets", []) if isinstance(freq_fixture, dict) else []
    except Exception:
        bands_info = []
        existing_hopping_sets = []

    # Also load comm_networks for existing assignments
    try:
        comm_networks = load_fixture("comm_networks")
        existing_networks = comm_networks.get("records", []) if isinstance(comm_networks, dict) else comm_networks
    except Exception:
        existing_networks = []

    network_list = networks_data if isinstance(networks_data, list) else networks_data.get("networks", [])
    spectrum_bands = spectrum_data if isinstance(spectrum_data, list) else spectrum_data.get("bands", bands_info)

    # Build available frequency pools per band
    freq_pools = {}
    for band in spectrum_bands:
        band_name = band.get("band", "")
        mil_ranges = band.get("military_allocated", [])
        available = band.get("available_channels", 100)
        freq_pools[band_name] = {
            "ranges": mil_ranges,
            "total_channels": available,
            "allocated_count": 0,
        }

    # Track already-used frequencies to avoid interference
    used_frequencies = set()
    for net in existing_networks:
        freq = net.get("frequency_mhz", 0)
        backup = net.get("backup_freq_mhz", 0)
        if freq:
            used_frequencies.add(freq)
        if backup:
            used_frequencies.add(backup)

    # Minimum frequency separation (MHz) by band to avoid interference
    min_separation = {
        "HF": 0.5,
        "VHF": 2.5,
        "UHF": 5.0,
        "SHF": 50.0,
    }

    allocations = []
    conflicts = []

    for net in network_list:
        net_id = net.get("network_id", net.get("id", f"NET-{len(allocations) + 1:03d}"))
        net_name = net.get("name", net_id)
        net_type = net.get("type", "tactical")
        requested_band = net.get("frequency_band", net.get("band", "VHF"))
        requested_freq = net.get("frequency_mhz", 0)
        requested_backup = net.get("backup_freq_mhz", 0)
        bandwidth_required = net.get("bandwidth_mhz", 0.025)

        pool = freq_pools.get(requested_band, {})
        mil_ranges = pool.get("ranges", [])
        sep = min_separation.get(requested_band, 2.5)

        # If specific frequency is requested, check for conflicts
        primary_freq = requested_freq
        backup_freq = requested_backup

        def is_freq_clear(freq):
            if freq <= 0:
                return False
            for used in used_frequencies:
                if abs(freq - used) < sep:
                    return False
            return True

        def find_available_freq(band_ranges, start_offset=0):
            """Find next available frequency in band ranges."""
            for r in band_ranges:
                low, high = r[0], r[1]
                candidate = low + start_offset
                while candidate < high:
                    if is_freq_clear(candidate):
                        return round(candidate, 2)
                    candidate += sep
            return 0

        # Allocate primary frequency
        if primary_freq and is_freq_clear(primary_freq):
            pass  # Use requested frequency
        elif primary_freq and not is_freq_clear(primary_freq):
            conflicts.append({
                "network_id": net_id,
                "type": "frequency_conflict",
                "requested_freq": primary_freq,
                "description": f"请求频率 {primary_freq} MHz 与已分配频率间隔不足",
            })
            primary_freq = find_available_freq(mil_ranges)
        else:
            primary_freq = find_available_freq(mil_ranges)

        # Allocate backup frequency
        if backup_freq and is_freq_clear(backup_freq):
            pass
        else:
            backup_freq = find_available_freq(mil_ranges, start_offset=sep * 5)

        # Record allocation
        if primary_freq:
            used_frequencies.add(primary_freq)
        if backup_freq:
            used_frequencies.add(backup_freq)

        if requested_band in freq_pools:
            freq_pools[requested_band]["allocated_count"] += 1

        allocations.append({
            "network_id": net_id,
            "network_name": net_name,
            "network_type": net_type,
            "band": requested_band,
            "primary_frequency_mhz": primary_freq,
            "backup_frequency_mhz": backup_freq,
            "bandwidth_mhz": bandwidth_required,
            "encryption": net.get("encryption", "AES-256"),
            "min_separation_mhz": sep,
            "status": "allocated" if primary_freq else "unallocated",
        })

    # Spectrum utilization summary
    band_summary = {}
    for band_name, pool in freq_pools.items():
        total = pool["total_channels"]
        allocated = pool["allocated_count"]
        band_summary[band_name] = {
            "total_channels": total,
            "allocated": allocated,
            "utilization_pct": round(allocated / max(total, 1) * 100, 1),
        }

    return {
        "allocations": allocations,
        "total_networks": len(allocations),
        "allocated_count": sum(1 for a in allocations if a["status"] == "allocated"),
        "unallocated_count": sum(1 for a in allocations if a["status"] == "unallocated"),
        "conflicts": conflicts,
        "band_utilization": band_summary,
    }


@tool
async def generate_hopping_plan(frequencies: str) -> dict:
    """生成跳频方案。基于分配的频率集合生成跳频序列、跳速和同步参数，提升抗干扰能力。

    Args:
        frequencies: 频率分配结果 JSON，可直接使用 allocate_frequencies 的输出。结构: [{"network_id": "...", "band": "VHF", "primary_frequency_mhz": 45.0, ...}] 或 {"allocations": [...]}。
    """
    freq_data = json.loads(frequencies) if isinstance(frequencies, str) else frequencies

    allocations = freq_data if isinstance(freq_data, list) else freq_data.get("allocations", freq_data.get("frequencies", []))

    # Load existing hopping sets for reference
    try:
        freq_fixture = load_fixture("frequency_spectrum")
        existing_sets = freq_fixture.get("hopping_sets", []) if isinstance(freq_fixture, dict) else []
    except Exception:
        existing_sets = []

    # Hopping parameters by band
    _HOP_PARAMS = {
        "HF": {"hop_rate_per_sec": 25, "channels": 10, "dwell_time_ms": 40, "channel_spacing_mhz": 0.5},
        "VHF": {"hop_rate_per_sec": 100, "channels": 13, "dwell_time_ms": 10, "channel_spacing_mhz": 2.5},
        "UHF": {"hop_rate_per_sec": 200, "channels": 12, "dwell_time_ms": 5, "channel_spacing_mhz": 5.0},
        "SHF": {"hop_rate_per_sec": 500, "channels": 8, "dwell_time_ms": 2, "channel_spacing_mhz": 50.0},
    }

    hopping_plans = []

    for alloc in allocations:
        net_id = alloc.get("network_id", alloc.get("id", ""))
        band = alloc.get("band", alloc.get("frequency_band", "VHF"))
        primary_freq = alloc.get("primary_frequency_mhz", alloc.get("frequency_mhz", 0))

        if not primary_freq:
            continue

        params = _HOP_PARAMS.get(band, _HOP_PARAMS["VHF"])
        num_channels = params["channels"]
        spacing = params["channel_spacing_mhz"]

        # Check if there's an existing hopping set for this network
        existing_set = next((s for s in existing_sets if s.get("assigned_to") == net_id), None)

        if existing_set:
            channels = existing_set.get("channels", [])
            hop_rate = existing_set.get("hop_rate_per_sec", params["hop_rate_per_sec"])
        else:
            # Generate channel set centered around primary frequency
            channels = []
            start_freq = primary_freq - (num_channels // 2) * spacing
            for i in range(num_channels):
                ch = round(start_freq + i * spacing, 2)
                if ch > 0:
                    channels.append(ch)
            hop_rate = params["hop_rate_per_sec"]

        # Generate pseudo-random hopping sequence (deterministic based on network ID)
        seed = int(hashlib.md5(net_id.encode()).hexdigest()[:8], 16)
        hop_sequence = []
        n = len(channels)
        if n > 0:
            for i in range(min(20, n * 3)):
                idx = (seed + i * 7 + i * i * 3) % n
                hop_sequence.append(channels[idx])

        # Generate sync parameters
        sync_word = hashlib.sha256(f"{net_id}-sync".encode()).hexdigest()[:16]

        hopping_plans.append({
            "network_id": net_id,
            "network_name": alloc.get("network_name", alloc.get("name", net_id)),
            "band": band,
            "channels": channels,
            "channel_count": len(channels),
            "hop_rate_per_sec": hop_rate,
            "dwell_time_ms": params["dwell_time_ms"],
            "channel_spacing_mhz": spacing,
            "hop_sequence_sample": hop_sequence[:20],
            "sync_parameters": {
                "sync_word": sync_word,
                "sync_interval_sec": 10,
                "time_slot_ms": params["dwell_time_ms"],
                "guard_time_ms": round(params["dwell_time_ms"] * 0.1, 1),
            },
            "anti_jam_rating": _rate_anti_jam(hop_rate, len(channels)),
        })

    return {
        "hopping_plans": hopping_plans,
        "total_plans": len(hopping_plans),
        "existing_sets_used": sum(1 for p in hopping_plans if any(s.get("assigned_to") == p["network_id"] for s in existing_sets)),
    }


def _rate_anti_jam(hop_rate, num_channels):
    """Rate anti-jamming capability."""
    score = min(100, hop_rate * 0.2 + num_channels * 5)
    if score >= 80:
        return {"score": round(score, 1), "rating": "excellent", "description": "高跳速和充足频道，抗干扰能力强"}
    elif score >= 60:
        return {"score": round(score, 1), "rating": "good", "description": "较好的抗干扰能力"}
    elif score >= 40:
        return {"score": round(score, 1), "rating": "moderate", "description": "中等抗干扰能力，建议增加频道数"}
    else:
        return {"score": round(score, 1), "rating": "low", "description": "抗干扰能力较弱，建议提高跳速"}
