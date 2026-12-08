#!/usr/bin/env python3
"""
On-site sync worker: Supabase (single source of truth) <-> HikCentral.

Runs on the PC at the sports centre that can reach HikCentral. It talks to the cloud only through
the Supabase Edge Function `hik-bridge`:
  - claims member sync jobs and applies them to HikCentral (person, face, door access levels),
    then reports back what is actually applied;
  - publishes the gate/door list so the app can offer gates;
  - forwards "face recognised, access granted" door events.

Run:  python3 hik_bridge_worker.py
"""

import base64
import datetime
import json
import logging
import os
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

import requests
from dotenv import load_dotenv

import hik_common
from hikcentral_client import HikCentralClient

log = logging.getLogger("hik_bridge_worker")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

FACE_RECOGNISED_EVENT = 196893     # HikCentral eventType: face recognised, access granted
MAX_FACE_BYTES = 200 * 1024         # HikCentral rejects face photos of 200 KB or more
FACE_DOWNLOAD_TIMEOUT = 20
DOOR_REFRESH_SECONDS = 300
EVENT_OVERLAP = datetime.timedelta(minutes=2)
FIRST_START_LOOKBACK = datetime.timedelta(minutes=10)
EVENT_PAGE_SIZE = 100
EVENT_MAX_PAGES = 50
EVENT_BATCH = 200
CLAIM_LIMIT = 20
DEFAULT_END_DATE = "2037-12-31"
IST = "+05:30"


# ============================================================================
# Supabase hik-bridge client
# ============================================================================

class BridgeError(Exception):
    """Error from the hik-bridge function. transient=True for network/5xx problems (back off and retry)."""

    def __init__(self, msg: str, transient: bool = False):
        super().__init__(msg)
        self.transient = transient


class BridgeClient:
    def __init__(self, supabase_url: str, anon_key: str, bridge_key: str, timeout: int = 30):
        if not (supabase_url and anon_key and bridge_key):
            raise ValueError("SUPABASE_URL, SUPABASE_ANON_KEY and HIK_BRIDGE_KEY must be set.")
        self.url = supabase_url.rstrip("/") + "/functions/v1/hik-bridge"
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({
            "Content-Type": "application/json",
            "x-hik-bridge-key": bridge_key,
            "apikey": anon_key,
            "Authorization": f"Bearer {anon_key}",
        })

    def call(self, action: str, **payload) -> Dict[str, Any]:
        body = {"action": action, **payload}
        try:
            r = self.session.post(self.url, data=json.dumps(body), timeout=self.timeout)
        except requests.exceptions.RequestException as e:
            raise BridgeError(f"hik-bridge {action}: network error: {type(e).__name__}", transient=True)
        try:
            data = r.json()
        except ValueError:
            data = {"error": (r.text or "")[:200]}
        if not 200 <= r.status_code < 300:
            msg = data.get("error") if isinstance(data, dict) else None
            raise BridgeError(f"hik-bridge {action}: HTTP {r.status_code}: {msg or r.reason}",
                              transient=r.status_code >= 500 or r.status_code == 429)
        return data if isinstance(data, dict) else {}

    def ping(self) -> Dict[str, Any]:
        return self.call("ping")

    def set_doors(self, doors: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self.call("set_doors", doors=doors)

    def claim(self, limit: int = CLAIM_LIMIT) -> List[Dict[str, Any]]:
        return self.call("claim", limit=limit).get("jobs") or []

    def complete(self, **payload) -> Dict[str, Any]:
        return self.call("complete", **payload)

    def record_events(self, events: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self.call("record_events", events=events)


# ============================================================================
# Helpers
# ============================================================================

def split_name(full_name: str) -> Tuple[str, str]:
    """'Aarav Kumar Rao' -> ('Aarav Kumar', 'Rao'); 'Aarav' -> ('Aarav', '')."""
    parts = (full_name or "").split()
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return " ".join(parts[:-1]), parts[-1]


def gates_to_doors(gate_map: dict) -> List[Dict[str, Any]]:
    """build_gate_map() output -> set_doors payload."""
    return [
        {
            "gate_id": g["gateId"],
            "device": g["device"],
            "door": g["door"],
            "area": g["area"],
            "access_level_id": g["accessLevelId"],
            "access_level_name": g["accessLevelName"],
            "online": g["online"],
        }
        for g in sorted(gate_map.values(), key=lambda g: g["gateId"])
    ]


def download_face(url: str) -> bytes:
    """Downloads the signed face JPEG. Raises ValueError with a readable reason."""
    try:
        r = requests.get(url, timeout=FACE_DOWNLOAD_TIMEOUT)
    except requests.exceptions.RequestException as e:
        raise ValueError(f"Face download failed: {type(e).__name__}")
    if r.status_code != 200:
        raise ValueError(f"Face download failed: HTTP {r.status_code}")
    data = r.content or b""
    if not data.startswith(b"\xff\xd8\xff"):
        raise ValueError("Face photo is not a JPEG.")
    if len(data) >= MAX_FACE_BYTES:
        raise ValueError(f"Face photo too large ({len(data) // 1024} KB, limit 200 KB).")
    return data


def resolve_org_code(hik: HikCentralClient) -> str:
    """
    Target org for members: HIK_TEST_ORG_CODE, else the org named HIK_TEST_ORG_NAME.
    Unlike the dashboard, never falls back to the root org: the worker refuses to start instead.
    """
    code = os.getenv("HIK_TEST_ORG_CODE", "").strip()
    if code:
        return code
    name = os.getenv("HIK_TEST_ORG_NAME", "Test Students")
    org = hik.find_org_by_name(name)
    if org and org.get("orgIndexCode"):
        return str(org["orgIndexCode"])
    raise RuntimeError(f"HikCentral organization '{name}' not found; set HIK_TEST_ORG_CODE or HIK_TEST_ORG_NAME.")


def _levels_for(gate_ids, gate_map) -> Tuple[Dict[str, str], List[str]]:
    """gate ids -> ({access_level_id: name}, [unknown gate ids])."""
    levels, unknown = {}, []
    for gid in gate_ids or []:
        g = gate_map.get(gid)
        if g:
            levels[g["accessLevelId"]] = g["accessLevelName"]
        else:
            unknown.append(gid)
    return levels, unknown


# ============================================================================
# Job sync
# ============================================================================

def apply_job(job: dict, hik: HikCentralClient, gate_map: dict, org_code: str, ctx: dict) -> dict:
    """
    Applies one member job to HikCentral. Records the HikCentral personId in ctx["person_id"] as soon
    as it is known. Returns the `complete` payload fields (without student_id/version).
    """
    errors: List[str] = []
    person_code = job.get("person_code") or ""
    if not person_code or not person_code.isalnum():
        return {"ok": False, "error": f"Invalid person_code '{person_code}' (letters and digits only)."}

    synced = job.get("synced") or {}
    face = job.get("face") or None
    gate_ids = list(job.get("gate_ids") or [])
    valid_from = job.get("valid_from")
    if not valid_from:
        return {"ok": False, "error": "Job has no valid_from date."}
    valid_until = job.get("valid_until")

    given, family = split_name(job.get("full_name") or "")
    person = {
        "personCode": person_code,
        "personGivenName": given or person_code,
        "personFamilyName": family,
        "gender": 0,
        "orgIndexCode": org_code,
        "beginTime": f"{valid_from}T00:00:00{IST}",
        "endTime": f"{valid_until or DEFAULT_END_DATE}T23:59:59{IST}",
    }
    # Data minimisation: no phone, no email.

    # 1. Person
    try:
        existing = hik.find_person_by_code(person_code)
    except RuntimeError as e:
        return {"ok": False, "error": f"HikCentral lookup failed: {e}"}

    face_jpeg: Optional[bytes] = None
    face_error: Optional[str] = None
    want_face_id = face.get("registration_id") if face else None

    if existing:
        if str(existing.get("orgIndexCode")) != str(org_code):
            return {"ok": False, "error": (
                f"Person code {person_code} already exists in another HikCentral organization "
                f"({existing.get('orgIndexCode')}). Not overwriting.")}
        person_id = str(existing["personId"])
        ctx["person_id"] = person_id
        res = hik.update_student({**person, "personId": person_id})
        if res.get("code") != "0":
            return {"ok": False, "error": f"Update person failed: {hik_common.hik_error(res)}",
                    "hik_person_id": person_id}
        # If HikCentral holds a different person than we last synced (re-created by hand, etc.),
        # nothing in `synced` can be trusted: re-upload the face and re-grant every level.
        same_person = synced.get("hik_person_id") is not None and str(synced.get("hik_person_id")) == person_id
        applied_face = synced.get("face_registration_id") if same_person else None
        prev_gates = list(synced.get("gate_ids") or []) if same_person else []

        # 2. Face
        if face and want_face_id != applied_face:
            try:
                face_jpeg = download_face(face.get("url") or "")
                fres = hik.add_face(person_id, _b64(face_jpeg))
                if fres.get("code") == "0":
                    applied_face = want_face_id
                else:
                    errors.append(f"Face upload failed: {hik_common.hik_error(fres)}")
            except ValueError as e:
                errors.append(str(e))
        elif not face and applied_face:
            dres = hik.delete_face(person_id)
            if dres.get("code") == "0":
                applied_face = None
            else:
                errors.append(f"Face delete failed: {hik_common.hik_error(dres)}")
    else:
        if face:
            try:
                face_jpeg = download_face(face.get("url") or "")
            except ValueError as e:
                face_error = str(e)
        applied_face = None
        if face_jpeg is not None:
            res = hik.add_student({**person, "faces": [{"faceData": _b64(face_jpeg)}]})
            if res.get("code") == "0":
                applied_face = want_face_id
            else:
                # Find out whether the face was the problem: retry without it
                res_no_face = hik.add_student(person)
                if res_no_face.get("code") == "0":
                    face_error = f"Face rejected by HikCentral: {hik_common.hik_error(res)}"
                    res = res_no_face
        else:
            res = hik.add_student(person)
        if res.get("code") != "0":
            return {"ok": False, "error": f"Add person failed: {hik_common.hik_error(res)}"}
        person_id = str(res.get("data"))
        ctx["person_id"] = person_id
        if face_error:
            errors.append(face_error)
        prev_gates = []

    # 3. Doors (access levels)
    if not gate_map:
        errors.append("Gate list unavailable from HikCentral; door access not updated.")
        applied_gates = prev_gates
    else:
        want_levels, unknown = _levels_for(gate_ids, gate_map)
        prev_levels, _ = _levels_for(prev_gates, gate_map)  # gates since removed from HikCentral can't be mapped
        if unknown:
            errors.append(f"Unknown gate id(s): {', '.join(unknown)}")
        for level_id, name in want_levels.items():
            if level_id in prev_levels:
                continue
            ares = hik.assign_person_to_access_level(person_id, level_id)
            if ares.get("code") != "0":
                errors.append(f"Grant access level '{name}' failed: {hik_common.hik_error(ares)}")
        for level_id, name in prev_levels.items():
            if level_id in want_levels:
                continue
            rres = hik.remove_person_from_access_level(person_id, level_id)
            if rres.get("code") != "0":
                errors.append(f"Remove access level '{name}' failed: {hik_common.hik_error(rres)}")
        applied_gates = gate_ids

    if errors:
        return {"ok": False, "error": "; ".join(errors), "hik_person_id": person_id}
    return {
        "ok": True,
        "hik_person_id": person_id,
        "face_registration_id": applied_face,
        "gate_ids": applied_gates,
        "valid_from": valid_from,
        "valid_until": valid_until,
    }


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def sync_job(job: dict, hik: HikCentralClient, bridge: BridgeClient, gate_map: dict,
             org_code: Optional[str] = None) -> dict:
    """Applies one claimed job and reports the outcome with `complete`. Never raises for job errors."""
    sid = job.get("student_id")
    version = job.get("version")
    ctx: Dict[str, Any] = {"person_id": None}
    try:
        if org_code is None:
            org_code = resolve_org_code(hik)
        result = apply_job(job, hik, gate_map, org_code, ctx)
    except Exception as e:  # unexpected bug or HikCentral oddity: report and let the server retry
        log.exception("job %s v%s crashed", sid, version)
        result = {"ok": False, "error": f"Worker error: {type(e).__name__}: {e}"}
    if not result.get("ok"):
        result.setdefault("hik_person_id", ctx.get("person_id"))
        result["error"] = (result.get("error") or "Unknown error")[:1000]
    payload = {"student_id": sid, "version": version, **result}
    bridge.complete(**payload)
    if result.get("ok"):
        log.info("synced %s v%s -> person %s, %d gate(s)", job.get("person_code"), version,
                 result.get("hik_person_id"), len(result.get("gate_ids") or []))
    else:
        log.warning("sync failed %s v%s: %s", job.get("person_code"), version, result["error"])
    return payload


# ============================================================================
# Door events
# ============================================================================

def _now() -> datetime.datetime:
    return datetime.datetime.now().astimezone().replace(microsecond=0)


def _parse_time(s: str) -> Optional[datetime.datetime]:
    try:
        dt = datetime.datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.astimezone()


def load_state(path: str) -> dict:
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:
        log.warning("could not read state file %s: %s", path, e)
        return {}


def save_state(path: str, state: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, path)


def _map_event(ev: dict) -> Optional[dict]:
    if ev.get("eventId") is None or not ev.get("personId"):
        return None  # unrecognised faces have no person: can't be attributed to a member
    t = _parse_time(ev.get("eventTime") or "")
    return {
        "event_id": str(ev["eventId"]),
        "person_id": str(ev["personId"]),
        "person_code": ev.get("personCode") or None,
        "door_name": ev.get("doorName") or "",
        "event_time": t.isoformat() if t else ev.get("eventTime"),
    }


def poll_events(hik: HikCentralClient, bridge: BridgeClient, door_codes: List[str], state_path: str,
                now: Optional[datetime.datetime] = None) -> int:
    """
    Fetches face-recognised access events since the stored cursor (minus a 2-minute overlap; the server
    dedupes by event_id), posts them to record_events and advances the cursor. Returns events posted.
    The cursor only moves after everything was read and posted, so failures are retried next time.
    """
    now = now or _now()
    state = load_state(state_path)
    cursor = _parse_time(state.get("events_cursor") or "")
    if cursor is None:
        cursor = now - FIRST_START_LOOKBACK  # first start: no history backfill
        state["events_cursor"] = cursor.isoformat()
        save_state(state_path, state)
    if not door_codes:
        log.warning("no door index codes; skipping event poll")
        return 0

    start = (cursor - EVENT_OVERLAP).isoformat()
    end = now.isoformat()
    events: List[dict] = []
    for page in range(1, EVENT_MAX_PAGES + 1):
        res = hik.get_door_events_by_type(door_codes, start, end, FACE_RECOGNISED_EVENT,
                                          page_no=page, page_size=EVENT_PAGE_SIZE)
        if res.get("code") != "0":
            raise RuntimeError(f"Door events query failed: {hik_common.hik_error(res)}")
        data = res.get("data") or {}
        batch = data.get("list") or []
        for ev in batch:
            mapped = _map_event(ev)
            if mapped:
                events.append(mapped)
        if len(batch) < EVENT_PAGE_SIZE or page * EVENT_PAGE_SIZE >= int(data.get("total") or 0):
            break
    else:
        log.warning("event poll hit the %d-page cap; some events in %s..%s may be skipped",
                    EVENT_MAX_PAGES, start, end)

    for i in range(0, len(events), EVENT_BATCH):
        bridge.record_events(events[i:i + EVENT_BATCH])

    state["events_cursor"] = now.isoformat()
    save_state(state_path, state)
    if events:
        log.info("posted %d door event(s)", len(events))
    return len(events)


# ============================================================================
# Main loop
# ============================================================================

def refresh_doors(hik: HikCentralClient, bridge: BridgeClient) -> Tuple[dict, List[str]]:
    """Reads gates + door ids from HikCentral and publishes the gate list. Raises on failure."""
    levels = hik_common.access_level_list(hik.get_access_levels())
    gate_map = hik_common.build_gate_map(hik, levels=levels)
    codes = hik_common.door_index_codes(levels)
    res = bridge.set_doors(gates_to_doors(gate_map))
    log.info("published %s gate(s)", res.get("count", len(gate_map)))
    return gate_map, codes


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, default)))
    except ValueError:
        return default


def main() -> int:
    load_dotenv()
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(message)s")
    # Keep request URLs (signed face URLs) out of the logs.
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    sync_every = _env_int("SYNC_POLL_SECONDS", 5)
    event_every = _env_int("EVENT_POLL_SECONDS", 10)
    state_path = os.getenv("HIK_WORKER_STATE", "worker_state.json")
    if not os.path.isabs(state_path):
        state_path = os.path.join(BASE_DIR, state_path)

    try:
        bridge = BridgeClient(os.getenv("SUPABASE_URL", ""), os.getenv("SUPABASE_ANON_KEY", ""),
                              os.getenv("HIK_BRIDGE_KEY", ""))
    except ValueError as e:
        log.error("%s", e)
        return 2
    hik = HikCentralClient()

    backoff = 0
    org_code: Optional[str] = None
    gate_map: Optional[dict] = None
    door_codes: List[str] = []
    doors_at = events_at = 0.0
    pinged = False

    log.info("worker starting: HikCentral %s, sync every %ss, events every %ss", hik.host, sync_every, event_every)
    while True:
        try:
            if not pinged:
                info = bridge.ping()
                log.info("hik-bridge reachable (tenant %s)", info.get("tenant_id"))
                pinged = True
            if org_code is None:
                org_code = resolve_org_code(hik)
                log.info("target HikCentral org: %s", org_code)
            if gate_map is None or time.monotonic() - doors_at >= DOOR_REFRESH_SECONDS:
                gate_map, door_codes = refresh_doors(hik, bridge)
                doors_at = time.monotonic()

            # Claim and sync until the queue is empty (bounded so events still get polled).
            for _ in range(10):
                jobs = bridge.claim(CLAIM_LIMIT)
                if not jobs:
                    break
                for job in jobs:
                    sync_job(job, hik, bridge, gate_map, org_code)

            if time.monotonic() - events_at >= event_every:
                poll_events(hik, bridge, door_codes, state_path)
                events_at = time.monotonic()
            backoff = 0
        except KeyboardInterrupt:
            log.info("stopping")
            return 0
        except BridgeError as e:
            backoff = min(60, max(5, backoff * 2))
            log.warning("%s; retrying in %ss", e, backoff)
        except Exception as e:  # HikCentral unreachable, etc.
            backoff = min(60, max(5, backoff * 2))
            log.warning("%s: %s; retrying in %ss", type(e).__name__, e, backoff)
        try:
            time.sleep(backoff or sync_every)
        except KeyboardInterrupt:
            log.info("stopping")
            return 0


if __name__ == "__main__":
    sys.exit(main())
