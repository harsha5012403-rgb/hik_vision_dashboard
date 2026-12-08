"""
HikCentral OpenAPI Artemis Client.
Handles HMAC-SHA256 request signing, custom SSL verification, and high-level Artemis endpoints.
"""

import base64
import hashlib
import hmac
import json
import os
import time
import uuid
from typing import Any, Dict, Optional, Tuple
import requests
import urllib3


class HikCentralClient:
    def __init__(
        self,
        host: Optional[str] = None,
        app_key: Optional[str] = None,
        app_secret: Optional[str] = None,
        cert_path: Optional[str] = None,
    ):
        self.host = (host or os.getenv("HIK_HOST", "https://192.168.20.240")).rstrip("/")
        self.app_key = app_key or os.getenv("HIK_APP_KEY", "")
        self.app_secret = app_secret or os.getenv("HIK_APP_SECRET", "")
        self.cert_path = cert_path or os.getenv("HIK_CERT_PATH", "certs/hikcentral.crt")

        # Resolve certificate path
        if self.cert_path and not os.path.isabs(self.cert_path):
            base_dir = os.path.dirname(os.path.abspath(__file__))
            candidate = os.path.join(base_dir, self.cert_path)
            if os.path.exists(candidate):
                self.cert_path = candidate

        if self.cert_path and os.path.exists(self.cert_path):
            self.verify_ssl = self.cert_path
        else:
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
            self.verify_ssl = False

    def sign_and_request(
        self,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        method: str = "POST",
        timeout: int = 15,
    ) -> Tuple[int, Dict[str, Any]]:
        """
        Signs the request using HikCentral Artemis HMAC-SHA256 specification and sends it.
        """
        accept = "application/json"
        content_type = "application/json"
        body_json = json.dumps(body) if body is not None else ""

        timestamp = str(int(time.time() * 1000))
        nonce = str(uuid.uuid4())

        # String to sign: Method\nAccept\nContent-Type\nPath
        to_sign = f"{method}\n{accept}\n{content_type}\n{path}"
        signature = base64.b64encode(
            hmac.new(
                self.app_secret.encode("utf-8"),
                to_sign.encode("utf-8"),
                hashlib.sha256,
            ).digest()
        ).decode("utf-8")

        headers = {
            "Accept": accept,
            "Content-Type": content_type,
            "X-Ca-Key": self.app_key,
            "X-Ca-Signature": signature,
            "X-Ca-Timestamp": timestamp,
            "X-Ca-Nonce": nonce,
        }

        url = f"{self.host}{path}"

        try:
            response = requests.request(
                method=method,
                url=url,
                headers=headers,
                data=body_json if method in ("POST", "PUT") else None,
                verify=self.verify_ssl,
                timeout=timeout,
            )

            status_code = response.status_code
            try:
                parsed_json = response.json()
            except Exception:
                parsed_json = {
                    "code": str(status_code),
                    "msg": response.text or f"HTTP {status_code} {response.reason}",
                    "raw": response.text,
                }
            return status_code, parsed_json

        except requests.exceptions.SSLError as exc:
            return 0, {"code": "SSL_ERROR", "msg": f"SSL Certificate Error: {exc}"}
        except requests.exceptions.ConnectionError as exc:
            return 0, {
                "code": "CONNECTION_ERROR",
                "msg": f"Cannot connect to HikCentral at {self.host}. Check network / VPN. Details: {exc}",
            }
        except requests.exceptions.Timeout as exc:
            return 0, {
                "code": "TIMEOUT",
                "msg": f"Request to {path} timed out after {timeout} seconds.",
            }
        except Exception as exc:
            return 0, {"code": "REQUEST_ERROR", "msg": str(exc)}

    # ---- High Level API Methods ----

    def get_version(self) -> Dict[str, Any]:
        """POST /artemis/api/common/v1/version"""
        status, res = self.sign_and_request("/artemis/api/common/v1/version", body=None)
        return res

    def get_org_list(self, page_no: int = 1, page_size: int = 100) -> Dict[str, Any]:
        """POST /artemis/api/resource/v1/org/orgList"""
        status, res = self.sign_and_request(
            "/artemis/api/resource/v1/org/orgList",
            body={"pageNo": page_no, "pageSize": page_size},
        )
        return res

    def find_org_by_name(self, org_name: str) -> Optional[Dict[str, Any]]:
        """Finds organization matching org_name (case-insensitive)"""
        res = self.get_org_list(page_no=1, page_size=100)
        if res.get("code") == "0":
            data = res.get("data", {})
            org_list = data.get("list", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
            for org in org_list:
                if org.get("orgName", "").strip().lower() == org_name.strip().lower():
                    return org
        return None

    def get_students(
        self,
        org_index_code: Optional[str] = None,
        page_no: int = 1,
        page_size: int = 100,
    ) -> Dict[str, Any]:
        """
        Fetches person list. Tries v2 personList first, then falls back to v1.
        """
        payload = {"pageNo": page_no, "pageSize": page_size}
        if org_index_code:
            payload["orgIndexCodes"] = [org_index_code]

        # Try v2 endpoint
        status, res = self.sign_and_request("/artemis/api/resource/v2/person/personList", body=payload)
        if status == 200 and res.get("code") == "0":
            return res

        # Fallback to v1 endpoint
        payload_v1 = {"pageNo": page_no, "pageSize": page_size}
        if org_index_code:
            payload_v1["orgIndexCodes"] = org_index_code
        status_v1, res_v1 = self.sign_and_request("/artemis/api/resource/v1/person/personList", body=payload_v1)
        if status_v1 == 200 and res_v1.get("code") == "0":
            return res_v1

        # Fallback to advance search if standard fails
        payload_adv = {"pageNo": page_no, "pageSize": page_size}
        if org_index_code:
            payload_adv["orgIndexCodes"] = [org_index_code]
        status_adv, res_adv = self.sign_and_request(
            "/artemis/api/resource/v1/person/advance/personList", body=payload_adv
        )
        return res_adv if status_adv == 200 else res

    def add_student(self, student_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        POST /artemis/api/resource/v1/person/single/add
        student_data keys:
          - personCode (Student ID)
          - personGivenName
          - personFamilyName
          - gender ('1' = male, '2' = female, '0' = unknown)
          - phoneNo
          - email
          - orgIndexCode
          - beginTime (e.g. '2026-11-17T00:00:00+08:00')
          - endTime (e.g. '2030-12-31T23:59:59+08:00')
          - faces (optional list of dicts: [{'faceData': '...'}])
        """
        status, res = self.sign_and_request(
            "/artemis/api/resource/v1/person/single/add",
            body=student_data,
        )
        return res

    @staticmethod
    def to_hik_person_code(student_id: str) -> str:
        """
        HikCentral V3.1 only accepts letters and digits in personCode
        ('STU-2026-1000' is rejected). Strips everything else: 'STU-2026-1000' -> 'STU20261000'.
        """
        return "".join(ch for ch in (student_id or "") if ch.isalnum())

    def find_person_by_code(self, person_code: str) -> Optional[Dict[str, Any]]:
        """
        POST /artemis/api/resource/v1/person/personCode/personInfo
        Returns the person dict, or None if not found (HikCentral code '128').
        Raises RuntimeError on any other error so callers don't mistake an outage for "not found".
        """
        status, res = self.sign_and_request(
            "/artemis/api/resource/v1/person/personCode/personInfo",
            body={"personCode": person_code},
        )
        if res.get("code") == "0" and isinstance(res.get("data"), dict):
            return res["data"]
        if res.get("code") == "128":
            return None
        raise RuntimeError(f"Person lookup failed: [{res.get('code')}] {res.get('msg')}")

    def update_student(self, student_data: Dict[str, Any]) -> Dict[str, Any]:
        """POST /artemis/api/resource/v1/person/single/update (student_data must include personId)."""
        status, res = self.sign_and_request(
            "/artemis/api/resource/v1/person/single/update",
            body=student_data,
        )
        return res

    def add_face(self, person_id: str, face_base64: str) -> Dict[str, Any]:
        """
        Adds or replaces a person's face photo.
        HikCentral V3.1 supports POST /artemis/api/resource/v1/person/face/update;
        falls back to /artemis/api/resource/v1/face/single/add for other versions.
        """
        # Clean data URI prefix if present (e.g. data:image/jpeg;base64,...)
        if "," in face_base64:
            face_base64 = face_base64.split(",", 1)[1]

        payload = {
            "personId": person_id,
            "faceData": face_base64,
        }
        status, res = self.sign_and_request(
            "/artemis/api/resource/v1/person/face/update",
            body=payload,
        )
        if res.get("code") == "0":
            return res
        status_b, res_b = self.sign_and_request(
            "/artemis/api/resource/v1/face/single/add",
            body=payload,
        )
        return res_b if res_b.get("code") == "0" else res

    def delete_face(self, person_id: str) -> Dict[str, Any]:
        """
        Removes a person's face photo but keeps the person (e.g. parent withdrew photo consent).
        POST /artemis/api/resource/v1/person/face/delete {"personId"}

        UNVERIFIED on this HikCentral version (V3.1): the endpoint name/body follow the Artemis
        naming of person/face/update but have not been tested against the site server. Callers must
        surface the returned HikCentral error text if code != "0".
        """
        status, res = self.sign_and_request(
            "/artemis/api/resource/v1/person/face/delete",
            body={"personId": str(person_id)},
        )
        return res

    def delete_student(self, person_id: str) -> Dict[str, Any]:
        """
        Tries POST /artemis/api/resource/v1/person/single/delete,
        falls back to /artemis/api/resource/v1/person/batch/delete.
        """
        status, res = self.sign_and_request(
            "/artemis/api/resource/v1/person/single/delete",
            body={"personId": person_id},
        )
        if res.get("code") == "0":
            return res

        # Batch delete fallback
        status_b, res_b = self.sign_and_request(
            "/artemis/api/resource/v1/person/batch/delete",
            body={"personIds": person_id},
        )
        return res_b if res_b.get("code") == "0" else res

    # ---- Access Control & Door Permissions ----

    def get_access_levels(self, page_no: int = 1, page_size: int = 100) -> Dict[str, Any]:
        """
        Fetches configured access levels / privilege groups.
        Tries /acs/v1/privilege/group (supported on V3.1) first, then older endpoints.
        """
        payload = {"pageNo": page_no, "pageSize": page_size}
        status, res = self.sign_and_request(
            "/artemis/api/acs/v1/privilege/group", body={**payload, "type": 1}
        )
        if status == 200 and res.get("code") == "0":
            return res

        status, res = self.sign_and_request("/artemis/api/acs/v1/privilege/group/list", body=payload)
        if status == 200 and res.get("code") == "0":
            return res

        status_b, res_b = self.sign_and_request("/artemis/api/acps/v1/auth_config/search", body=payload)
        return res_b if status_b == 200 and res_b.get("code") == "0" else res

    def assign_person_to_access_level(
        self,
        person_id: str,
        privilege_group_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Assigns person to an access level so physical devices download their credentials and permit entry.
        """
        if privilege_group_id:
            # Supported on V3.1
            status, res = self.sign_and_request(
                "/artemis/api/acs/v1/privilege/group/single/addPersons",
                body={"privilegeGroupId": str(privilege_group_id), "type": 1, "list": [{"id": str(person_id)}]},
            )
            if status == 200 and res.get("code") == "0":
                return res

            # Older endpoints
            payload = {
                "privilegeGroupId": privilege_group_id,
                "personIds": [person_id],
            }
            status, res = self.sign_and_request("/artemis/api/acs/v1/privilege/group/person/add", body=payload)
            if status == 200 and res.get("code") == "0":
                return res

            # Try auth_config/add
            auth_payload = {
                "personDatas": [{"indexCodes": [person_id], "personDataType": "person"}],
                "resourceInfos": [{"resourceIndexCode": privilege_group_id, "resourceType": "privilegeGroup"}],
            }
            status_auth, res_auth = self.sign_and_request("/artemis/api/acps/v1/auth_config/add", body=auth_payload)
            return res_auth if status_auth == 200 else res

        return {"code": "-1", "msg": "No privilege_group_id provided."}

    def remove_person_from_access_level(self, person_id: str, privilege_group_id: str) -> Dict[str, Any]:
        """
        Removes a person from an access level (privilege group) so the doors refuse them.
        POST /artemis/api/acs/v1/privilege/group/single/deletePersons
        {"privilegeGroupId", "type": 1, "list": [{"id": personId}]}

        UNVERIFIED on this HikCentral version (V3.1): mirrors the verified single/addPersons call but
        has not been tested against the site server.
        """
        status, res = self.sign_and_request(
            "/artemis/api/acs/v1/privilege/group/single/deletePersons",
            body={"privilegeGroupId": str(privilege_group_id), "type": 1, "list": [{"id": str(person_id)}]},
        )
        return res

    def get_acs_devices(self, page_no: int = 1, page_size: int = 100) -> Dict[str, Any]:
        """POST /artemis/api/resource/v1/acsDevice/acsDeviceList (status '1' = online)."""
        status, res = self.sign_and_request(
            "/artemis/api/resource/v1/acsDevice/acsDeviceList",
            body={"pageNo": page_no, "pageSize": page_size},
        )
        return res

    def get_doors(self, page_no: int = 1, page_size: int = 100) -> Dict[str, Any]:
        """Fetches list of physical doors configured in HikCentral."""
        payload = {"pageNo": page_no, "pageSize": page_size}
        status, res = self.sign_and_request("/artemis/api/resource/v1/acsDoor/advance/acsDoorList", body=payload)
        if status == 200 and res.get("code") == "0":
            return res
        status_d, res_d = self.sign_and_request("/artemis/api/resource/v1/door/doorList", body=payload)
        return res_d if status_d == 200 else res

    def get_door_events(
        self,
        door_index_codes: list,
        start_time: str,
        end_time: str,
        person_id: str,
        page_no: int = 1,
        page_size: int = 100,
    ) -> Dict[str, Any]:
        """
        POST /artemis/api/acs/v1/door/events — access records for one person.
        On V3.1 doorIndexCodes is mandatory (door IDs come from access-level ElementList), and one of
        eventType/personName/personId/personCode must be set. personId is exact; personName is fuzzy
        and matches other people with similar names, so it isn't used.
        """
        status, res = self.sign_and_request(
            "/artemis/api/acs/v1/door/events",
            body={
                "pageNo": page_no,
                "pageSize": page_size,
                "startTime": start_time,
                "endTime": end_time,
                "doorIndexCodes": door_index_codes,
                "personId": person_id,
            },
        )
        return res

    def get_door_events_by_type(
        self,
        door_index_codes: list,
        start_time: str,
        end_time: str,
        event_type: int,
        page_no: int = 1,
        page_size: int = 100,
    ) -> Dict[str, Any]:
        """
        POST /artemis/api/acs/v1/door/events — access records of every person for one event type
        (e.g. 196893 = face recognised, access granted). On V3.1 doorIndexCodes is mandatory and one of
        eventType/personName/personId/personCode must be set; this variant sets eventType.
        """
        status, res = self.sign_and_request(
            "/artemis/api/acs/v1/door/events",
            body={
                "pageNo": page_no,
                "pageSize": page_size,
                "startTime": start_time,
                "endTime": end_time,
                "doorIndexCodes": door_index_codes,
                "eventType": event_type,
            },
        )
        return res

    def remote_open_door(self, door_index_code: str) -> Dict[str, Any]:
        """
        Sends remote door open command (controlType: 2 = open door).
        Useful for live testing door relay outputs.
        """
        payload = {
            "doorIndexCodes": [door_index_code],
            "controlType": 2,  # 2: open door, 1: close, 0: always open, 3: always closed
        }
        status, res = self.sign_and_request("/artemis/api/acs/v1/door/doControl", body=payload)
        return res

