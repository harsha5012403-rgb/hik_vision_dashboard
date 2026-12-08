"""
Helpers shared by the Flask dashboard (app.py) and the Supabase sync worker (hik_bridge_worker.py).
Kept free of Flask so the worker can import it without starting/creating a web app.
"""

from typing import Any, Dict, List, Optional


def hik_error(res: dict) -> str:
    return f"[{res.get('code')}] {res.get('msg')}"


def access_level_list(lv_res: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Access levels from a get_access_levels() response. Raises RuntimeError on a HikCentral error."""
    if lv_res.get("code") != "0":
        raise RuntimeError(f"Could not read access levels: {hik_error(lv_res)}")
    return (lv_res.get("data") or {}).get("list", []) or []


def door_index_codes(levels: List[Dict[str, Any]]) -> List[str]:
    """
    Door IDs for /acs/v1/door/events. The door-list API isn't supported on V3.1, so the IDs come
    from each access level's ElementList.
    """
    return sorted({
        str(e.get("Element", {}).get("ID"))
        for lv in levels
        for e in lv.get("ElementList", []) or []
        if e.get("Element", {}).get("ID") is not None
    })


def build_gate_map(client, levels: Optional[List[Dict[str, Any]]] = None) -> dict:
    """
    Builds {gateId: {...}} from HikCentral access levels + device list.
    HikCentral's API can only grant access through access levels, so each gate (door) is mapped
    to the access level covering it with the fewest doors (first one wins a tie, e.g. 241 -> 'test door').
    Gates that share that level are 'linked': granting one grants the others.
    Pass `levels` (from access_level_list) to avoid fetching them again.
    Raises RuntimeError if HikCentral can't be read.
    """
    if levels is None:
        levels = access_level_list(client.get_access_levels())

    dev_res = client.get_acs_devices()
    online_by_ip = {}
    if dev_res.get("code") == "0":
        for d in (dev_res.get("data") or {}).get("list", []):
            online_by_ip[d.get("acsDevIp") or d.get("acsDevName")] = str(d.get("status")) == "1"

    # door -> candidate levels
    candidates = {}
    for lv in levels:
        doors = [e.get("Element", {}).get("BaseInfo", {}) for e in lv.get("ElementList", []) or []]
        for info in doors:
            name = info.get("Name")
            if name:
                candidates.setdefault(name, []).append((len(doors), lv, info))

    gates = {}
    for door_name, opts in candidates.items():
        _, lv, info = min(opts, key=lambda o: o[0])  # min() keeps the first on ties
        # Door names look like "192.168.20.243_Door_1": the part before "_Door" is the device
        device, _, door = door_name.partition("_Door")
        gates[door_name] = {
            "gateId": door_name,
            "device": device,
            "door": f"Door{door}" if door else door_name,
            "area": info.get("AreaName") or "",
            "online": online_by_ip.get(device),
            "accessLevelId": str(lv.get("privilegeGroupId")),
            "accessLevelName": lv.get("privilegeGroupName"),
        }
    for g in gates.values():
        g["linkedWith"] = sorted(o["device"] for o in gates.values()
                                 if o["accessLevelId"] == g["accessLevelId"] and o["gateId"] != g["gateId"])
    return gates
