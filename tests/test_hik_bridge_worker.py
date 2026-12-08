"""
Tests for hik_bridge_worker. No network: HikCentralClient and BridgeClient are mocks and the face
download (requests.get) is patched.

Run:  python3 -m pytest tests/
"""

import base64
import datetime
import json
import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hik_bridge_worker as w  # noqa: E402

ORG = "ORG1"
OK = {"code": "0", "msg": "Success"}
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 1000
REG1 = "11111111-1111-1111-1111-111111111111"
REG2 = "22222222-2222-2222-2222-222222222222"

GATE_MAP = {
    "192.168.20.241_Door_1": {"gateId": "192.168.20.241_Door_1", "device": "192.168.20.241", "door": "Door_1",
                              "area": "A", "online": True, "accessLevelId": "10", "accessLevelName": "Front"},
    "192.168.20.242_Door_1": {"gateId": "192.168.20.242_Door_1", "device": "192.168.20.242", "door": "Door_1",
                              "area": "A", "online": True, "accessLevelId": "20", "accessLevelName": "Court"},
    "192.168.20.243_Door_1": {"gateId": "192.168.20.243_Door_1", "device": "192.168.20.243", "door": "Door_1",
                              "area": "B", "online": False, "accessLevelId": "30", "accessLevelName": "Gym"},
}


def make_job(**over):
    job = {
        "student_id": "stu-1",
        "version": 3,
        "person_code": "GPAB12CD34",
        "full_name": "Aarav Kumar",
        "valid_from": "2026-12-01",
        "valid_until": "2027-03-31",
        "active": True,
        "face": {"registration_id": REG1, "url": "https://example.invalid/face.jpg"},
        "gate_ids": ["192.168.20.241_Door_1"],
        "synced": {"hik_person_id": None, "face_registration_id": None, "gate_ids": []},
    }
    job.update(over)
    return job


def make_hik(existing=None):
    hik = MagicMock()
    hik.find_person_by_code.return_value = existing
    hik.add_student.return_value = {"code": "0", "data": "555"}
    hik.update_student.return_value = OK
    hik.add_face.return_value = OK
    hik.delete_face.return_value = OK
    hik.assign_person_to_access_level.return_value = OK
    hik.remove_person_from_access_level.return_value = OK
    return hik


@pytest.fixture
def face_http(monkeypatch):
    """Patches the face download; set .content / .status_code on the returned response."""
    resp = MagicMock(status_code=200, content=JPEG)
    get = MagicMock(return_value=resp)
    monkeypatch.setattr(w.requests, "get", get)
    return resp


def completed(bridge):
    assert bridge.complete.call_count == 1
    return bridge.complete.call_args.kwargs


def test_new_person_with_face(face_http):
    hik, bridge = make_hik(existing=None), MagicMock()
    w.sync_job(make_job(), hik, bridge, GATE_MAP, ORG)

    body = hik.add_student.call_args.args[0]
    assert body["personCode"] == "GPAB12CD34"
    assert body["personGivenName"] == "Aarav" and body["personFamilyName"] == "Kumar"
    assert body["gender"] == 0 and body["orgIndexCode"] == ORG
    assert body["beginTime"] == "2026-12-01T00:00:00+05:30"
    assert body["endTime"] == "2027-03-31T23:59:59+05:30"
    assert "phoneNo" not in body and "email" not in body
    assert body["faces"] == [{"faceData": base64.b64encode(JPEG).decode()}]
    hik.assign_person_to_access_level.assert_called_once_with("555", "10")
    hik.remove_person_from_access_level.assert_not_called()

    c = completed(bridge)
    assert c == {"student_id": "stu-1", "version": 3, "ok": True, "hik_person_id": "555",
                 "face_registration_id": REG1, "gate_ids": ["192.168.20.241_Door_1"],
                 "valid_from": "2026-12-01", "valid_until": "2027-03-31"}


def test_new_person_face_rejected_retries_without_face(face_http):
    hik, bridge = make_hik(existing=None), MagicMock()
    hik.add_student.side_effect = [{"code": "999", "msg": "bad face"}, {"code": "0", "data": "555"}]
    w.sync_job(make_job(), hik, bridge, GATE_MAP, ORG)
    assert "faces" not in hik.add_student.call_args_list[1].args[0]
    c = completed(bridge)
    assert c["ok"] is False and c["hik_person_id"] == "555"
    assert "Face rejected by HikCentral: [999] bad face" in c["error"]


def test_existing_person_dates_only_no_face_reupload(face_http):
    hik = make_hik(existing={"personId": "555", "orgIndexCode": ORG})
    bridge = MagicMock()
    job = make_job(valid_until=None,
                   synced={"hik_person_id": "555", "face_registration_id": REG1,
                           "gate_ids": ["192.168.20.241_Door_1"]})
    w.sync_job(job, hik, bridge, GATE_MAP, ORG)

    body = hik.update_student.call_args.args[0]
    assert body["personId"] == "555"
    assert body["endTime"] == "2037-12-31T23:59:59+05:30"
    hik.add_student.assert_not_called()
    hik.add_face.assert_not_called()
    hik.delete_face.assert_not_called()
    w.requests.get.assert_not_called()
    hik.assign_person_to_access_level.assert_not_called()
    hik.remove_person_from_access_level.assert_not_called()
    c = completed(bridge)
    assert c["ok"] is True and c["face_registration_id"] == REG1 and c["valid_until"] is None


def test_existing_person_new_face_registration_uploads(face_http):
    hik = make_hik(existing={"personId": "555", "orgIndexCode": ORG})
    bridge = MagicMock()
    job = make_job(face={"registration_id": REG2, "url": "https://example.invalid/2.jpg"},
                   synced={"hik_person_id": "555", "face_registration_id": REG1,
                           "gate_ids": ["192.168.20.241_Door_1"]})
    w.sync_job(job, hik, bridge, GATE_MAP, ORG)
    hik.add_face.assert_called_once_with("555", base64.b64encode(JPEG).decode())
    assert completed(bridge)["face_registration_id"] == REG2


def test_face_removed_deletes_face_keeps_person(face_http):
    hik = make_hik(existing={"personId": "555", "orgIndexCode": ORG})
    bridge = MagicMock()
    job = make_job(face=None, synced={"hik_person_id": "555", "face_registration_id": REG1,
                                      "gate_ids": ["192.168.20.241_Door_1"]})
    w.sync_job(job, hik, bridge, GATE_MAP, ORG)
    hik.delete_face.assert_called_once_with("555")
    hik.delete_student.assert_not_called()
    hik.update_student.assert_called_once()
    c = completed(bridge)
    assert c["ok"] is True and c["face_registration_id"] is None


def test_face_delete_failure_surfaces_hik_error(face_http):
    hik = make_hik(existing={"personId": "555", "orgIndexCode": ORG})
    hik.delete_face.return_value = {"code": "404", "msg": "API not found"}
    bridge = MagicMock()
    job = make_job(face=None, synced={"hik_person_id": "555", "face_registration_id": REG1,
                                      "gate_ids": ["192.168.20.241_Door_1"]})
    w.sync_job(job, hik, bridge, GATE_MAP, ORG)
    c = completed(bridge)
    assert c["ok"] is False and c["hik_person_id"] == "555"
    assert "Face delete failed: [404] API not found" in c["error"]


def test_gates_added_and_removed(face_http):
    hik = make_hik(existing={"personId": "555", "orgIndexCode": ORG})
    bridge = MagicMock()
    job = make_job(gate_ids=["192.168.20.241_Door_1", "192.168.20.243_Door_1"],
                   synced={"hik_person_id": "555", "face_registration_id": REG1,
                           "gate_ids": ["192.168.20.241_Door_1", "192.168.20.242_Door_1"]})
    w.sync_job(job, hik, bridge, GATE_MAP, ORG)
    hik.assign_person_to_access_level.assert_called_once_with("555", "30")
    hik.remove_person_from_access_level.assert_called_once_with("555", "20")
    c = completed(bridge)
    assert c["ok"] is True and c["gate_ids"] == ["192.168.20.241_Door_1", "192.168.20.243_Door_1"]


def test_unknown_gate_fails(face_http):
    hik, bridge = make_hik(existing=None), MagicMock()
    w.sync_job(make_job(gate_ids=["192.168.20.241_Door_1", "nope_Door_9"]), hik, bridge, GATE_MAP, ORG)
    c = completed(bridge)
    assert c["ok"] is False and "nope_Door_9" in c["error"] and c["hik_person_id"] == "555"
    hik.assign_person_to_access_level.assert_called_once_with("555", "10")


def test_person_in_other_org_fails_without_overwrite(face_http):
    hik = make_hik(existing={"personId": "999", "orgIndexCode": "OTHER", "personName": "Someone"})
    bridge = MagicMock()
    w.sync_job(make_job(), hik, bridge, GATE_MAP, ORG)
    hik.update_student.assert_not_called()
    hik.add_student.assert_not_called()
    hik.add_face.assert_not_called()
    hik.assign_person_to_access_level.assert_not_called()
    c = completed(bridge)
    assert c["ok"] is False and "another HikCentral organization" in c["error"]
    assert c["hik_person_id"] is None


def test_face_too_large_fails(face_http):
    face_http.content = b"\xff\xd8\xff" + b"\x00" * (200 * 1024)
    hik, bridge = make_hik(existing=None), MagicMock()
    w.sync_job(make_job(), hik, bridge, GATE_MAP, ORG)
    assert "faces" not in hik.add_student.call_args.args[0]  # person created without the face
    c = completed(bridge)
    assert c["ok"] is False and "too large" in c["error"] and c["hik_person_id"] == "555"


def test_face_not_jpeg_fails(face_http):
    face_http.content = b"\x89PNG\r\n" + b"\x00" * 100
    hik = make_hik(existing={"personId": "555", "orgIndexCode": ORG})
    bridge = MagicMock()
    w.sync_job(make_job(synced={"hik_person_id": "555", "face_registration_id": None, "gate_ids": []}),
               hik, bridge, GATE_MAP, ORG)
    hik.add_face.assert_not_called()
    c = completed(bridge)
    assert c["ok"] is False and "not a JPEG" in c["error"]


def test_unexpected_exception_reports_failure(face_http):
    hik = make_hik(existing={"personId": "555", "orgIndexCode": ORG})
    hik.assign_person_to_access_level.side_effect = KeyError("boom")
    bridge = MagicMock()
    w.sync_job(make_job(synced={"hik_person_id": "555", "face_registration_id": REG1, "gate_ids": []}),
               hik, bridge, GATE_MAP, ORG)
    c = completed(bridge)
    assert c["ok"] is False and "Worker error" in c["error"] and c["hik_person_id"] == "555"


def test_split_name():
    assert w.split_name("Aarav Kumar Rao") == ("Aarav Kumar", "Rao")
    assert w.split_name("Aarav") == ("Aarav", "")
    assert w.split_name("  ") == ("", "")


def test_gates_to_doors():
    doors = w.gates_to_doors(GATE_MAP)
    assert doors[0] == {"gate_id": "192.168.20.241_Door_1", "device": "192.168.20.241", "door": "Door_1",
                        "area": "A", "access_level_id": "10", "access_level_name": "Front", "online": True}


# ---- events ----

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def test_poll_events_first_start_posts_and_advances(tmp_path):
    state = tmp_path / "state.json"
    now = datetime.datetime(2026, 12, 7, 12, 0, 0, tzinfo=IST)
    hik, bridge = MagicMock(), MagicMock()
    page1 = [{"eventId": f"e{i}", "personId": "555", "doorName": "192.168.20.241_Door_1",
              "eventTime": "2026-12-07T11:55:00+05:30"} for i in range(100)]
    page2 = [
        {"eventId": "e100", "personId": "556", "personCode": "GPXY", "doorName": "192.168.20.242_Door_1",
         "eventTime": "2026-12-07T11:56:00+05:30"},
        {"eventId": "e101", "personId": "", "doorName": "x", "eventTime": "2026-12-07T11:57:00+05:30"},
    ]
    hik.get_door_events_by_type.side_effect = [
        {"code": "0", "data": {"total": 102, "list": page1}},
        {"code": "0", "data": {"total": 102, "list": page2}},
    ]
    n = w.poll_events(hik, bridge, ["1", "2"], str(state), now=now)

    assert n == 101
    first = hik.get_door_events_by_type.call_args_list[0]
    assert first.args[0] == ["1", "2"]
    assert first.args[1] == "2026-12-07T11:48:00+05:30"  # now - 10 min - 2 min overlap
    assert first.args[2] == "2026-12-07T12:00:00+05:30"
    assert first.args[3] == 196893
    posted = [e for call in bridge.record_events.call_args_list for e in call.args[0]]
    assert len(posted) == 101
    assert posted[-1] == {"event_id": "e100", "person_id": "556", "person_code": "GPXY",
                          "door_name": "192.168.20.242_Door_1", "event_time": "2026-12-07T11:56:00+05:30"}
    assert posted[0]["person_code"] is None
    assert json.loads(state.read_text())["events_cursor"] == "2026-12-07T12:00:00+05:30"


def test_poll_events_batches_of_200_and_overlap(tmp_path):
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"events_cursor": "2026-12-07T12:00:00+05:30"}))
    now = datetime.datetime(2026, 12, 7, 12, 0, 10, tzinfo=IST)
    hik, bridge = MagicMock(), MagicMock()
    pages = [[{"eventId": f"p{p}e{i}", "personId": "1", "doorName": "d", "eventTime": "2026-12-07T11:59:00+05:30"}
              for i in range(100)] for p in range(3)]
    hik.get_door_events_by_type.side_effect = [
        {"code": "0", "data": {"total": 250, "list": pages[0]}},
        {"code": "0", "data": {"total": 250, "list": pages[1]}},
        {"code": "0", "data": {"total": 250, "list": pages[2][:50]}},
    ]
    assert w.poll_events(hik, bridge, ["1"], str(state), now=now) == 250
    assert hik.get_door_events_by_type.call_args_list[0].args[1] == "2026-12-07T11:58:00+05:30"
    assert [len(c.args[0]) for c in bridge.record_events.call_args_list] == [200, 50]
    assert json.loads(state.read_text())["events_cursor"] == "2026-12-07T12:00:10+05:30"


def test_poll_events_failure_keeps_cursor(tmp_path):
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"events_cursor": "2026-12-07T12:00:00+05:30"}))
    now = datetime.datetime(2026, 12, 7, 12, 0, 10, tzinfo=IST)
    hik, bridge = MagicMock(), MagicMock()
    hik.get_door_events_by_type.return_value = {"code": "0", "data": {"total": 1, "list": [
        {"eventId": "e1", "personId": "1", "doorName": "d", "eventTime": "2026-12-07T12:00:05+05:30"}]}}
    bridge.record_events.side_effect = w.BridgeError("down", transient=True)
    with pytest.raises(w.BridgeError):
        w.poll_events(hik, bridge, ["1"], str(state), now=now)
    assert json.loads(state.read_text())["events_cursor"] == "2026-12-07T12:00:00+05:30"


# ---- bridge client ----

def test_bridge_client_headers_and_errors(monkeypatch):
    b = w.BridgeClient("https://proj.supabase.co/", "anon", "bridgekey")
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"jobs": [{"student_id": "x"}]}
    post = MagicMock(return_value=resp)
    monkeypatch.setattr(b.session, "post", post)
    assert b.claim(20) == [{"student_id": "x"}]
    assert post.call_args.args[0] == "https://proj.supabase.co/functions/v1/hik-bridge"
    assert json.loads(post.call_args.kwargs["data"]) == {"action": "claim", "limit": 20}
    assert b.session.headers["x-hik-bridge-key"] == "bridgekey"
    assert b.session.headers["Authorization"] == "Bearer anon"
    assert b.session.headers["apikey"] == "anon"

    bad = MagicMock(status_code=401, reason="Unauthorized")
    bad.json.return_value = {"error": "bad bridge key"}
    post.return_value = bad
    with pytest.raises(w.BridgeError) as ei:
        b.ping()
    assert "bad bridge key" in str(ei.value) and ei.value.transient is False
