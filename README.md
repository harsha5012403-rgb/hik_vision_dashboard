# HikCentral Student Enrollment Dashboard

A lightweight, secure web dashboard and Flask backend for managing student enrollment, door access credentials, and face photo registration via the **HikCentral OpenAPI Gateway (Artemis)**.

---

## Architecture Overview

```
[ Web Browser ]
      │  (HTML5 Form / Webcam Capture / Real-time Directory)
      ▼
[ Local Backend • Flask ]  (Holds AppKey/AppSecret, Signs HMAC-SHA256, Validates SSL)
      │  HTTPS (Port 443) with certs/hikcentral.crt
      ▼
[ HikCentral Server (192.168.20.240) • /artemis/* ]
```

- **Credential Security:** `AppSecret` is kept strictly on the backend and never exposed to the client browser.
- **SSL Trust:** Configured to trust HikCentral's self-signed certificate (`certs/hikcentral.crt`) rather than disabling certificate verification.
- **Request Signing:** Implements Hikvision Artemis standard HMAC-SHA256 signature generation (`X-Ca-Key`, `X-Ca-Signature`, `X-Ca-Timestamp`, `X-Ca-Nonce`).
- **Face Optimization:** Automatically downscales and compresses uploaded or webcam-captured photos to high-quality JPEG `< 200 KB` as required by HikCentral.

---

## Quick Start

### 1. Environment & Dependencies

Virtual environment and dependencies are installed in `.venv`:

```bash
cd /Users/harsha/hik_dashboard
source .venv/bin/activate
```

If setting up on a new machine:
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Verify Connection (Part B)

Run the automated pre-flight diagnostics:

```bash
python3 verify_connection.py
```

This verifies:
1. Version check: `POST /artemis/api/common/v1/version`
2. Organization check: `POST /artemis/api/resource/v1/org/orgList` (retrieves `orgIndexCode` for **Test Students**)
3. Add single person check: `POST /artemis/api/resource/v1/person/single/add`

---

## 3. HikCentral Admin Setup (Part A)

If `verify_connection.py` reports `502 Bad Gateway`, log into the HikCentral Web Client (`https://192.168.20.240`) and complete these 4 steps:

1. **Create Test Organization:**
   - Go to: **Person** → **Organization** → **Add**
   - Name: `Test Students`
   - *Why:* Keeps test enrollments isolated from production users.
2. **Create Test Access Level (Optional for Door Access):**
   - Go to: **Access Control** → **Access Level** → **Add**
   - Select your test door/terminal.
3. **Import OpenAPI Definitions:**
   - Go to: **System** → **OpenAPI Gateway** → **API Management** → **Import**
   - *Why:* Loads the API routes into the Artemis gateway service.
4. **Authorize Partner:**
   - Under **Basic Configuration**, click `gopalan_sport_center`
   - Check API groups:
     - **Person** (add, edit, delete, list)
     - **Organization** (list)
     - **Face** (add or update)
     - **Access Level** (add persons)
   - Click **Save**.

*(Note: On the Windows server hosting HikCentral, verify that the **HikCentral OpenAPI Gateway** service is in the **Running** state).*

---

## 4. Run the Dashboard

```bash
python3 app.py
```

Open your browser at:
👉 **[http://localhost:5001](http://localhost:5001)**

---

## Backend API Specification

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/status` | Reports Artemis connection status & target organization code |
| `GET` | `/students` | Retrieves enrolled students filtered to `Test Students` organization |
| `POST` | `/students` | Enrolls a student (`personCode`, `personGivenName`, `personFamilyName`, `gender`, `phoneNo`, `email`, `beginTime`, `endTime`, `photo`) |
| `POST` | `/students/<person_id>/face` | Enrolls/updates student face photo (base64 JPEG `< 200 KB`) |
| `DELETE` | `/students/<person_id>` | Removes student from HikCentral |
| `GET` | `/orgs` | Lists all organizations registered in HikCentral |
