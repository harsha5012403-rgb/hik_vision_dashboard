#!/usr/bin/env python3
"""
HikCentral Student Enrollment Dashboard Backend.
Built with Flask. Manages student enrollment, face images, and access to HikCentral OpenAPI.
"""

import datetime
import json
import os
import threading
import requests
from flask import Flask, jsonify, render_template, request
from dotenv import load_dotenv
from hikcentral_client import HikCentralClient

# Load environment variables
load_dotenv()

app = Flask(__name__, static_folder="static", template_folder="templates")

# Cloud Database URL on Google Cloud VM (hik-vm)
CLOUD_DB_URL = os.getenv("CLOUD_DB_URL", "http://35.244.58.7").rstrip("/")

# Initialize HikCentral Client
client = HikCentralClient()

# Cached test orgIndexCode
CACHED_ORG_CODE = os.getenv("HIK_TEST_ORG_CODE", "")
TEST_ORG_NAME = os.getenv("HIK_TEST_ORG_NAME", "Test Students")


def get_target_org_code() -> str:
    """Returns the target orgIndexCode from env, cache, or auto-discovery."""
    global CACHED_ORG_CODE
    if CACHED_ORG_CODE:
        return CACHED_ORG_CODE

    # Auto-discover from orgList
    org_info = client.find_org_by_name(TEST_ORG_NAME)
    if org_info and "orgIndexCode" in org_info:
        CACHED_ORG_CODE = org_info["orgIndexCode"]
        return CACHED_ORG_CODE

    # Fallback to root or default if not discovered yet
    return "root000000"


# ============================================================================
# Gates (door devices) and the access levels that reach them
# ============================================================================

# Gates chosen per student, kept on this machine because the cloud DB has no column for them.
# Format: {"STU-2026-1000": ["192.168.20.241_Door_1", ...]}
GATE_STORE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gate_assignments.json")
_gate_store_lock = threading.Lock()


def load_gate_store() -> dict:
    try:
        with open(GATE_STORE_PATH) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except Exception as e:
        print(f"Could not read {GATE_STORE_PATH}: {e}")
        return {}


def set_student_gates(student_id: str, gates) -> None:
    with _gate_store_lock:
        store = load_gate_store()
        if gates is None:
            store.pop(student_id, None)
        else:
            store[student_id] = list(gates)
        tmp = GATE_STORE_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(store, f, indent=2)
        os.replace(tmp, GATE_STORE_PATH)


def build_gate_map() -> dict:
    """
    Builds {gateId: {...}} from HikCentral access levels + device list.
    HikCentral's API can only grant access through access levels, so each gate (door) is mapped
    to the access level covering it with the fewest doors (first one wins a tie, e.g. 241 -> 'test door').
    Gates that share that level are 'linked': granting one grants the others.
    Raises RuntimeError if HikCentral can't be read.
    """
    lv_res = client.get_access_levels()
    if lv_res.get("code") != "0":
        raise RuntimeError(f"Could not read access levels: {_hik_error(lv_res)}")
    levels = (lv_res.get("data") or {}).get("list", [])

    dev_res = client.get_acs_devices()
    online_by_ip = {}
    if dev_res.get("code") == "0":
        for d in (dev_res.get("data") or {}).get("list", []):
            online_by_ip[d.get("acsDevIp") or d.get("acsDevName")] = str(d.get("status")) == "1"

    # door -> candidate levels
    candidates = {}
    for lv in levels:
        doors = [e.get("Element", {}).get("BaseInfo", {}) for e in lv.get("ElementList", [])]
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


def _strip_data_uri(photo_b64: str) -> str:
    if photo_b64 and "," in photo_b64:
        return photo_b64.split(",", 1)[1]
    return photo_b64 or ""


def _hik_error(res: dict) -> str:
    return f"[{res.get('code')}] {res.get('msg')}"


def sync_student_to_hik(student: dict, gates=None) -> dict:
    """
    Pushes one cloud-format student record (student_id, first_name, ...) to HikCentral:
      1. create the person in the target org (or update them if the ID already exists there)
      2. upload the face photo
      3. add them to the access level of each selected gate (gateIds from build_gate_map)
    Returns {"status": "synced" | "partial" | "sync_failed", "hikPersonCode", "personId", "accessLevels", "errors", "msg"}.
    """
    gates = list(gates or [])
    errors = []
    hik_code = client.to_hik_person_code(student.get("student_id", ""))
    result = {"status": "sync_failed", "hikPersonCode": hik_code, "personId": None,
              "accessLevels": [], "gates": gates, "errors": errors}

    if not hik_code:
        errors.append("Student ID has no letters or digits, HikCentral cannot store it.")
        result["msg"] = errors[0]
        return result

    org_code = get_target_org_code()
    gender = str(student.get("gender") or "0")
    person = {
        "personCode": hik_code,
        "personGivenName": student.get("first_name") or "",
        "personFamilyName": student.get("last_name") or "",
        "gender": int(gender) if gender.isdigit() else 0,
        "orgIndexCode": org_code,
        "beginTime": student.get("begin_time"),
        "endTime": student.get("end_time"),
    }
    if student.get("phone"):
        person["phoneNo"] = student["phone"]
    if student.get("email"):
        person["email"] = student["email"]
    photo = _strip_data_uri(student.get("photo_base64") or "")

    # 1. Create or update the person
    try:
        existing = client.find_person_by_code(hik_code)
    except RuntimeError as e:
        errors.append(str(e))
        result["msg"] = f"HikCentral unreachable or lookup failed: {e}"
        return result

    if existing:
        if str(existing.get("orgIndexCode")) != str(org_code):
            errors.append(
                f"ID {hik_code} already belongs to '{existing.get('personName')}' in another HikCentral "
                f"organization ({existing.get('orgIndexCode')}). Not overwriting. Use a different Student ID."
            )
            result["msg"] = errors[0]
            return result
        person_id = existing["personId"]
        res = client.update_student({**person, "personId": person_id})
        if res.get("code") != "0":
            errors.append(f"Update person failed: {_hik_error(res)}")
            result["msg"] = errors[0]
            return result
        if photo:
            face_res = client.add_face(person_id, photo)
            if face_res.get("code") != "0":
                errors.append(f"Face upload failed: {_hik_error(face_res)}")
    else:
        body = {**person, "faces": [{"faceData": photo}]} if photo else person
        res = client.add_student(body)
        if res.get("code") != "0" and photo:
            # Find out whether the face was the problem: retry without it
            res_no_face = client.add_student(person)
            if res_no_face.get("code") == "0":
                errors.append(f"Face rejected by HikCentral: {_hik_error(res)}")
                res = res_no_face
        if res.get("code") != "0":
            errors.append(f"Add person failed: {_hik_error(res)}")
            result["msg"] = errors[-1]
            return result
        person_id = res.get("data")

    result["personId"] = person_id

    # 3. Door access: add the person to the access level of each selected gate
    granted = []
    if gates:
        try:
            gate_map = build_gate_map()
        except RuntimeError as e:
            gate_map = {}
            errors.append(f"Gate access not set: {e}")
        level_to_gates = {}
        for gate_id in gates:
            g = gate_map.get(gate_id)
            if g:
                level_to_gates.setdefault(g["accessLevelId"], (g["accessLevelName"], []))[1].append(g["device"])
            elif gate_map:
                errors.append(f"Gate {gate_id} no longer exists in HikCentral.")
        for level_id, (level_name, devices) in level_to_gates.items():
            acc_res = client.assign_person_to_access_level(person_id, level_id)
            if acc_res.get("code") == "0":
                granted.append(level_name)
            else:
                errors.append(f"Gate {', '.join(devices)} (access level '{level_name}') failed: {_hik_error(acc_res)}")
    result["accessLevels"] = granted

    result["status"] = "partial" if errors else "synced"
    result["msg"] = (
        f"Synced to HikCentral as {hik_code} (personId {person_id})"
        + (f", gate access via: {', '.join(granted)}" if granted else ", no gate access")
        + ("" if not errors else ". Problems: " + "; ".join(errors))
    )
    return result


def save_cloud_sync_status(cloud_record: dict, status: str) -> bool:
    """Re-saves the full cloud record (the cloud API upserts by student_id) with a new hik_sync_status."""
    keys = ["student_id", "first_name", "last_name", "gender", "phone", "email",
            "begin_time", "end_time", "photo_base64", "has_access"]
    payload = {k: cloud_record.get(k) for k in keys}
    payload["has_access"] = bool(payload.get("has_access"))
    payload["hik_sync_status"] = status
    try:
        r = requests.post(f"{CLOUD_DB_URL}/api/students", json=payload, timeout=6)
        return r.status_code in (200, 201)
    except Exception as e:
        print(f"Could not update cloud sync status: {e}")
        return False


# ============================================================================
# API Routes (Part C Specification)
# ============================================================================

@app.route("/")
def index():
    """Renders the main dashboard."""
    return render_template("index.html")


@app.route("/api/status", methods=["GET"])
@app.route("/status", methods=["GET"])
def get_status():
    """Checks Cloud Database and Artemis OpenAPI Gateway connection status."""
    # Check Cloud Database (hik-vm)
    cloud_healthy = False
    cloud_info = {}
    try:
        c_res = requests.get(f"{CLOUD_DB_URL}/health", timeout=3)
        if c_res.status_code == 200:
            cloud_healthy = True
            cloud_info = c_res.json()
    except Exception as e:
        cloud_info = {"error": str(e)}

    # Check HikCentral
    version_res = client.get_version()
    is_connected = version_res.get("code") == "0"
    target_org = get_target_org_code()

    return jsonify({
        "connected": is_connected,
        "cloud_db_connected": cloud_healthy,
        "cloud_db_url": CLOUD_DB_URL,
        "cloud_info": cloud_info,
        "host": client.host,
        "app_key": client.app_key,
        "target_org_name": TEST_ORG_NAME,
        "target_org_code": target_org,
        "ssl_verify": bool(client.verify_ssl),
        "artemis_response": version_res,
    })


@app.route("/api/orgs", methods=["GET"])
@app.route("/orgs", methods=["GET"])
def list_orgs():
    """Fetches organization list from HikCentral."""
    res = client.get_org_list(page_no=1, page_size=100)
    return jsonify(res), (200 if res.get("code") == "0" else 500)


@app.route("/api/access-levels", methods=["GET"])
@app.route("/access-levels", methods=["GET"])
def list_access_levels():
    """Fetches access levels / privilege groups."""
    res = client.get_access_levels()
    return jsonify(res), (200 if res.get("code") == "0" else 400)


@app.route("/api/gates", methods=["GET"])
@app.route("/gates", methods=["GET"])
def list_gates():
    """Lists door devices (gates) a student can be granted, with the access level used for each."""
    try:
        gates = sorted(build_gate_map().values(), key=lambda g: g["gateId"])
    except RuntimeError as e:
        return jsonify({"code": "HIK_ERROR", "msg": str(e), "gates": []}), 502
    return jsonify({"code": "0", "gates": gates})


@app.route("/api/doors", methods=["GET"])
@app.route("/doors", methods=["GET"])
def list_doors():
    """Fetches physical doors configured in HikCentral."""
    res = client.get_doors()
    return jsonify(res), (200 if res.get("code") == "0" else 400)


@app.route("/api/doors/<door_code>/open", methods=["POST"])
@app.route("/doors/<door_code>/open", methods=["POST"])
def open_door(door_code: str):
    """Sends remote door open command to test physical door relay."""
    res = client.remote_open_door(door_code)
    return jsonify(res), (200 if res.get("code") == "0" else 400)


EVENT_TYPE_LABELS = {
    196893: "Face recognized – access granted",
}


@app.route("/api/logs", methods=["GET"])
@app.route("/logs", methods=["GET"])
def list_test_student_logs():
    """
    GET /api/logs?days=7[&studentId=...]
    Door access records for the students registered through this dashboard, limited to people that
    HikCentral holds in the test organization. Unrecognized faces have no person attached, so they
    can't be attributed to a student and aren't included.
    """
    try:
        days = min(max(int(request.args.get("days", 7)), 1), 90)
    except ValueError:
        days = 7
    only_id = (request.args.get("studentId") or "").strip()

    # 1. Students registered through this dashboard (Cloud DB)
    try:
        c_res = requests.get(f"{CLOUD_DB_URL}/api/students", timeout=5)
        c_res.raise_for_status()
        student_ids = [s.get("student_id") for s in c_res.json().get("students", []) if s.get("student_id")]
    except Exception as e:
        return jsonify({"code": "CLOUD_UNREACHABLE", "msg": f"Could not read Cloud Database: {e}", "logs": []}), 502
    if only_id:
        student_ids = [s for s in student_ids if s == only_id]

    # 2. Their HikCentral persons, kept only if they sit in the test org
    target_org = get_target_org_code()
    people = {}  # personId -> student info
    for sid in student_ids:
        try:
            person = client.find_person_by_code(client.to_hik_person_code(sid))
        except RuntimeError as e:
            return jsonify({"code": "HIK_ERROR", "msg": str(e), "logs": []}), 502
        if person and str(person.get("orgIndexCode")) == str(target_org):
            people[str(person["personId"])] = {
                "studentId": sid,
                "name": person.get("personName") or f"{person.get('personGivenName', '')} {person.get('personFamilyName', '')}".strip(),
            }

    # 3. Door IDs (the door-list API isn't supported on V3.1; access levels carry the door IDs)
    lv_res = client.get_access_levels()
    if lv_res.get("code") != "0":
        return jsonify({"code": "HIK_ERROR", "msg": f"Could not read doors: {_hik_error(lv_res)}", "logs": []}), 502
    door_codes = sorted({
        str(e.get("Element", {}).get("ID"))
        for lv in (lv_res.get("data") or {}).get("list", [])
        for e in lv.get("ElementList", [])
        if e.get("Element", {}).get("ID") is not None
    })

    # 4. Events per person
    now = datetime.datetime.now().astimezone().replace(microsecond=0)
    start_time = (now - datetime.timedelta(days=days)).isoformat()
    end_time = now.isoformat()
    logs, errors = [], []
    if door_codes:
        for person_id, info in people.items():
            for page in range(1, 11):  # at most 1000 events per student
                res = client.get_door_events(door_codes, start_time, end_time, person_id, page_no=page)
                if res.get("code") != "0":
                    errors.append(f"{info['studentId']}: {_hik_error(res)}")
                    break
                data = res.get("data") or {}
                batch = data.get("list") or []
                for ev in batch:
                    door = ev.get("doorName") or ""
                    logs.append({
                        "eventId": ev.get("eventId"),
                        "time": ev.get("eventTime"),
                        "studentId": info["studentId"],
                        "name": info["name"],
                        "personId": person_id,
                        "door": door,
                        "device": door.partition("_Door")[0],
                        "reader": ev.get("readerName"),
                        "eventType": ev.get("eventType"),
                        "event": EVENT_TYPE_LABELS.get(ev.get("eventType"), f"Event {ev.get('eventType')}"),
                    })
                if len(batch) < 100 or page * 100 >= int(data.get("total") or 0):
                    break
    logs.sort(key=lambda l: l["time"] or "", reverse=True)

    return jsonify({
        "code": "0" if not errors else "PARTIAL",
        "msg": "; ".join(errors) if errors else "Success",
        "days": days,
        "students": [{"personId": k, **v} for k, v in people.items()],
        "total": len(logs),
        "logs": logs,
    }), 200


@app.route("/students", methods=["GET"])
@app.route("/api/students", methods=["GET"])
def list_students():
    """
    GET /students
    Fetches students from the Cloud Database on hik-vm (35.244.58.7).
    """
    try:
        c_res = requests.get(f"{CLOUD_DB_URL}/api/students", timeout=5)
        if c_res.status_code == 200:
            c_data = c_res.json()
            raw_students = c_data.get("students", [])
            gate_store = load_gate_store()
            formatted = [
                {
                    "personId": s.get("student_id"),
                    "personCode": s.get("student_id"),
                    "personGivenName": s.get("first_name"),
                    "personFamilyName": s.get("last_name"),
                    "gender": s.get("gender"),
                    "phoneNo": s.get("phone"),
                    "email": s.get("email"),
                    "beginTime": s.get("begin_time"),
                    "endTime": s.get("end_time"),
                    "photo": s.get("photo_base64"),
                    "hasAccess": bool(s.get("has_access")),
                    "gates": gate_store.get(s.get("student_id"), []),
                    "hikSyncStatus": s.get("hik_sync_status", "pending"),
                    "createdAt": s.get("created_at"),
                }
                for s in raw_students
            ]
            return jsonify({"code": "0", "data": {"list": formatted}, "total": len(formatted)})
    except Exception as e:
        print(f"Error fetching from cloud DB: {e}")

    # Fallback to HikCentral if cloud is unreachable
    org_code = request.args.get("orgIndexCode") or get_target_org_code()
    res = client.get_students(org_index_code=org_code, page_no=1, page_size=50)
    return jsonify(res), (200 if res.get("code") == "0" else 400)


@app.route("/students", methods=["POST"])
@app.route("/api/students", methods=["POST"])
def add_student():
    """
    POST /students
    1. Saves student directly into Cloud Database on hik-vm (http://35.244.58.7).
    2. Syncs to HikCentral if online.
    """
    data = request.get_json(silent=True) or {}

    person_code = data.get("personCode", "").strip()
    given_name = data.get("personGivenName", "").strip()
    family_name = data.get("personFamilyName", "").strip()
    gender = str(data.get("gender", "1"))
    phone_no = data.get("phoneNo", "").strip()
    email = data.get("email", "").strip()
    photo_b64 = data.get("photo", "")
    gates = [str(g) for g in (data.get("gates") or []) if g]

    if not person_code or not given_name:
        return jsonify({"code": "INVALID_INPUT", "msg": "Student ID and First Name are required."}), 400

    now = datetime.datetime.now()
    begin_time = data.get("beginTime") or now.strftime("%Y-%m-%dT00:00:00+05:30")
    if len(begin_time) == 10:
        begin_time = f"{begin_time}T00:00:00+05:30"

    end_time = data.get("endTime") or (now + datetime.timedelta(days=365 * 3)).strftime("%Y-%m-%dT23:59:59+05:30")
    if len(end_time) == 10:
        end_time = f"{end_time}T23:59:59+05:30"

    # -----------------------------------------------------------------
    # 1. SAVE TO CLOUD DATABASE ON HIK-VM (35.244.58.7)
    # -----------------------------------------------------------------
    cloud_payload = {
        "student_id": person_code,
        "first_name": given_name,
        "last_name": family_name,
        "gender": gender,
        "phone": phone_no,
        "email": email,
        "begin_time": begin_time,
        "end_time": end_time,
        "photo_base64": photo_b64,
        "has_access": bool(gates),
        "hik_sync_status": "saved_in_cloud",
    }

    cloud_saved = False
    cloud_error = None
    try:
        c_res = requests.post(f"{CLOUD_DB_URL}/api/students", json=cloud_payload, timeout=6)
        if c_res.status_code in (200, 201):
            cloud_saved = True
        else:
            cloud_error = c_res.text
    except Exception as e:
        cloud_error = str(e)

    if not cloud_saved:
        return jsonify({
            "code": "CLOUD_SAVE_FAILED",
            "msg": f"Could not save to Cloud Database at {CLOUD_DB_URL}: {cloud_error}",
        }), 500

    # -----------------------------------------------------------------
    # 2. SYNC TO HIKCENTRAL, then record the outcome in the cloud
    # -----------------------------------------------------------------
    set_student_gates(person_code, gates)
    hik_sync = sync_student_to_hik(cloud_payload, gates)
    save_cloud_sync_status(cloud_payload, hik_sync["status"])

    return jsonify({
        "code": "0",
        "msg": f"Student {given_name} ({person_code}) saved to Cloud Database. HikCentral: {hik_sync['msg']}",
        "cloud_db_url": CLOUD_DB_URL,
        "data": person_code,
        "hikSync": hik_sync,
    }), 200


@app.route("/students/<student_id>/sync", methods=["POST"])
@app.route("/api/students/<student_id>/sync", methods=["POST"])
def resync_student(student_id: str):
    """
    POST /students/:id/sync
    Re-sends a student already in the Cloud Database to HikCentral (retry after a failure).
    """
    try:
        c_res = requests.get(f"{CLOUD_DB_URL}/api/students", timeout=5)
        c_res.raise_for_status()
        students = c_res.json().get("students", [])
    except Exception as e:
        return jsonify({"code": "CLOUD_UNREACHABLE", "msg": f"Could not read Cloud Database: {e}"}), 502

    record = next((s for s in students if s.get("student_id") == student_id), None)
    if not record:
        return jsonify({"code": "NOT_FOUND", "msg": f"Student {student_id} not found in Cloud Database."}), 404

    # Re-apply the gates chosen at registration (stored on this machine)
    hik_sync = sync_student_to_hik(record, load_gate_store().get(student_id, []))
    save_cloud_sync_status(record, hik_sync["status"])
    ok = hik_sync["status"] != "sync_failed"
    return jsonify({
        "code": "0" if ok else "HIK_SYNC_FAILED",
        "msg": hik_sync["msg"],
        "hikSync": hik_sync,
    }), (200 if ok else 502)


@app.route("/students/<person_id>", methods=["DELETE"])
@app.route("/api/students/<person_id>", methods=["DELETE"])
def delete_student(person_id: str):
    """
    DELETE /students/:id
    Deletes a student from the Cloud Database on hik-vm AND from HikCentral
    (looked up by the HikCentral form of the ID, e.g. STU-2026-1000 -> STU20261000).
    Only deletes HikCentral persons in the target org, never people in other organizations.
    """
    errors = []
    done = []

    # 1. Cloud
    try:
        d_res = requests.delete(f"{CLOUD_DB_URL}/api/students/{person_id}", timeout=5)
        if d_res.status_code == 200:
            done.append("Cloud Database")
        elif d_res.status_code != 404:
            errors.append(f"Cloud delete failed: HTTP {d_res.status_code} {d_res.text[:200]}")
    except Exception as e:
        errors.append(f"Cloud delete failed: {e}")

    # 2. HikCentral
    hik_code = client.to_hik_person_code(person_id)
    try:
        existing = client.find_person_by_code(hik_code) if hik_code else None
        if existing:
            if str(existing.get("orgIndexCode")) != str(get_target_org_code()):
                errors.append(
                    f"HikCentral person {hik_code} ('{existing.get('personName')}') is in another organization, not deleted."
                )
            else:
                res = client.delete_student(existing["personId"])
                if res.get("code") == "0":
                    done.append(f"HikCentral ({hik_code})")
                else:
                    errors.append(f"HikCentral delete failed: {_hik_error(res)}")
    except RuntimeError as e:
        errors.append(f"HikCentral delete failed: {e}")

    if errors:
        msg = "; ".join(errors) + (f". Deleted from: {', '.join(done)}." if done else "")
        return jsonify({"code": "DELETE_INCOMPLETE", "msg": msg, "deletedFrom": done}), 502
    if not done:
        return jsonify({"code": "NOT_FOUND", "msg": f"Student {person_id} not found in Cloud Database or HikCentral."}), 404
    set_student_gates(person_id, None)
    return jsonify({"code": "0", "msg": f"Student {person_id} deleted from {', '.join(done)}.", "deletedFrom": done})


# ============================================================================
# Main Entrypoint
# ============================================================================

if __name__ == "__main__":
    port = int(os.getenv("FLASK_PORT", 5001))
    debug = os.getenv("FLASK_DEBUG", "True").lower() in ("true", "1", "yes")

    print("=" * 60)
    print(f"HikCentral Student Dashboard starting on http://localhost:{port}")
    print(f"HikCentral Artemis Gateway: {client.host}")
    print(f"Target Org: {TEST_ORG_NAME} (orgIndexCode: {get_target_org_code()})")
    print("=" * 60)

    app.run(host="0.0.0.0", port=port, debug=debug)
