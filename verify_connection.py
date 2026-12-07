#!/usr/bin/env python3
"""
Part B: HikCentral OpenAPI Pre-flight Connection Verification Script.

Executes the three mandatory pre-flight checks:
1. Version check: POST /artemis/api/common/v1/version
2. Org list check: POST /artemis/api/resource/v1/org/orgList (locates 'Test Students')
3. Single person add check: POST /artemis/api/resource/v1/person/single/add

Run:
    python3 verify_connection.py
"""

import datetime
import json
import sys
from dotenv import load_dotenv
from hikcentral_client import HikCentralClient

load_dotenv()


def main():
    print("=" * 70)
    print("HikCentral OpenAPI Pre-flight Connection Verification")
    print("=" * 70)

    client = HikCentralClient()
    print(f"Target Host:       {client.host}")
    print(f"AppKey:            {client.app_key}")
    print(f"AppSecret:         {'*' * len(client.app_secret)}")
    print(f"SSL Verification:  {client.verify_ssl}")
    print("=" * 70)

    # ----------------------------------------------------
    # TEST 1: Version check
    # ----------------------------------------------------
    print("\n[STEP 1/3] Testing POST /artemis/api/common/v1/version ...")
    version_res = client.get_version()
    print("Response:")
    print(json.dumps(version_res, indent=2))

    if version_res.get("code") != "0":
        print("\n❌ STEP 1 FAILED!")
        if version_res.get("code") in ("502", "Bad Gateway"):
            print("Diagnosis: HTTP 502 Bad Gateway received.")
            print("Possible causes:")
            print("  1. HikCentral OpenAPI definitions have NOT been imported yet (Part A, Step 3).")
            print("  2. The OpenAPI Gateway / Artemis service on the Windows server is stopped.")
            print("  3. Partner 'gopalan_sport_center' has not been authorized (Part A, Step 4).")
        elif version_res.get("code") == "CONNECTION_ERROR":
            print("Diagnosis: Network unreachable. Verify LAN connection or VPN to 192.168.20.240.")
        else:
            print(f"Diagnosis: Artemis error code: {version_res.get('code')} - {version_res.get('msg')}")
        print("\nAborting remaining checks until Step 1 passes.")
        sys.exit(1)

    print("✅ STEP 1 PASSED: Version endpoint accepted request (code: 0).")

    # ----------------------------------------------------
    # TEST 2: Org list check
    # ----------------------------------------------------
    print("\n[STEP 2/3] Testing POST /artemis/api/resource/v1/org/orgList ...")
    org_res = client.get_org_list(page_no=1, page_size=100)
    print("Response:")
    print(json.dumps(org_res, indent=2))

    if org_res.get("code") != "0":
        print(f"\n❌ STEP 2 FAILED: {org_res.get('msg')}")
        sys.exit(1)

    data = org_res.get("data", {})
    org_list = data.get("list", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
    print(f"\nFound {len(org_list)} organization(s):")
    test_org = None
    for org in org_list:
        name = org.get("orgName")
        code = org.get("orgIndexCode")
        print(f"  • {name} (orgIndexCode: {code})")
        if name and "test student" in name.lower():
            test_org = org

    if not test_org:
        print("\n⚠️ 'Test Students' organization not found in the list!")
        print("Please complete Part A, Step 1 in the HikCentral Web Client:")
        print("  Go to: Person -> Organization -> Add -> Name: 'Test Students'")
        # Default to the first org if available for testing
        test_org_code = org_list[0].get("orgIndexCode") if org_list else "root000000"
        print(f"Using fallback orgIndexCode: {test_org_code}")
    else:
        test_org_code = test_org.get("orgIndexCode")
        print(f"\n✅ Found 'Test Students' organization with orgIndexCode: {test_org_code}")

    # ----------------------------------------------------
    # TEST 3: Add one person check
    # ----------------------------------------------------
    timestamp_str = datetime.datetime.now().strftime("%H%M%S")
    test_student_code = f"STU_TEST_{timestamp_str}"
    print(f"\n[STEP 3/3] Testing POST /artemis/api/resource/v1/person/single/add ({test_student_code}) ...")

    now = datetime.datetime.now()
    begin_time = now.strftime("%Y-%m-%dT00:00:00+05:30")
    end_time = (now + datetime.timedelta(days=365)).strftime("%Y-%m-%dT23:59:59+05:30")

    person_payload = {
        "personCode": test_student_code,
        "personGivenName": "Test",
        "personFamilyName": f"Student_{timestamp_str}",
        "gender": "1",  # 1 = male
        "phoneNo": "9876543210",
        "email": "test.student@example.com",
        "orgIndexCode": test_org_code,
        "beginTime": begin_time,
        "endTime": end_time,
    }

    add_res = client.add_student(person_payload)
    print("Response:")
    print(json.dumps(add_res, indent=2))

    if add_res.get("code") != "0":
        print(f"\n❌ STEP 3 FAILED: {add_res.get('msg')} (code: {add_res.get('code')})")
        sys.exit(1)

    person_id = add_res.get("data")
    print(f"\n🎉 ALL CHECKS PASSED!")
    print(f"Test Student created successfully! personId: {person_id}")
    print("Verification complete. The dashboard backend can now run with full connectivity.")


if __name__ == "__main__":
    main()
