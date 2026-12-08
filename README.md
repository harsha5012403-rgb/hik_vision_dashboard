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

The dashboard binds to `127.0.0.1` with Flask debug off by default (it has no login and holds the
HikCentral keys). Override with `FLASK_HOST` / `FLASK_DEBUG` in `.env` only if you understand the risk.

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

---

## Supabase sync worker

Supabase is now the single source of truth for members. `hik_bridge_worker.py` runs on the on-site PC
that can reach HikCentral and keeps HikCentral in step with Supabase. It only talks to the Supabase Edge
Function `hik-bridge` (authenticated with `HIK_BRIDGE_KEY`; the Supabase anon key is sent only because
the Functions gateway requires one).

What it does, in a loop:

1. `ping`, then publishes the gate list (`set_doors`) on start and every 5 minutes.
2. `claim`s member jobs and applies each one to HikCentral, then reports with `complete`:
   - person (code, name, valid-from/until dates; no phone or email) is created or updated in the
     target organization. A person code that already exists in another organization is never overwritten.
     Members are never deleted: an expired `endTime` makes the doors refuse them.
   - face photo is uploaded when its registration changed, and removed (person kept) when consent was withdrawn.
   - access levels are granted/revoked to match the member's gates.
   - if any step fails the job is reported `ok:false` with the error and is retried by the server.
3. Every `EVENT_POLL_SECONDS` reads "face recognised, access granted" door events (eventType 196893) for all
   doors and posts them with `record_events`. The time cursor is kept in `worker_state.json`; on first
   start it begins 10 minutes back (no history backfill). Windows overlap by 2 minutes; the server dedupes.

### Setup

```bash
cd /path/to/hik_dashboard
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then fill in the values
```

Environment variables (in `.env`):

| Variable | Purpose |
|---|---|
| `HIK_HOST`, `HIK_APP_KEY`, `HIK_APP_SECRET`, `HIK_CERT_PATH` | HikCentral OpenAPI access (same as the dashboard) |
| `HIK_TEST_ORG_CODE` / `HIK_TEST_ORG_NAME` | HikCentral organization members are created in. The worker refuses to start if it can't be found |
| `SUPABASE_URL` | e.g. `https://<project>.supabase.co` |
| `SUPABASE_ANON_KEY` | Supabase anon key. Never use the service-role key here |
| `HIK_BRIDGE_KEY` | Shared secret configured on the `hik-bridge` function |
| `SYNC_POLL_SECONDS` | Pause between job claims (default 5) |
| `EVENT_POLL_SECONDS` | Door event poll interval (default 10) |
| `HIK_WORKER_STATE` | Event cursor file (default `worker_state.json`, git-ignored) |
| `LOG_LEVEL` | Optional, default `INFO` |

### Run

```bash
python3 hik_bridge_worker.py
```

Logs are concise and never include photos, base64 data, signed URLs or keys. Network errors back off up
to 60 seconds and retry.

### Run as a service on the on-site PC

Windows (the HikCentral PC): use NSSM or Task Scheduler ("At startup", "Run whether user is logged on or
not", restart on failure) with program `<repo>\.venv\Scripts\python.exe`, argument `hik_bridge_worker.py`,
and start-in folder `<repo>`.

macOS/Linux (systemd example):

```ini
[Unit]
Description=HikCentral Supabase sync worker
After=network-online.target

[Service]
WorkingDirectory=/opt/hik_dashboard
ExecStart=/opt/hik_dashboard/.venv/bin/python hik_bridge_worker.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Run only one worker per site.

### HikCentral endpoints to verify on site

These calls are not yet confirmed on this HikCentral version (V3.1). Test each one against the site server
before relying on it:

- `POST /artemis/api/resource/v1/person/face/delete` `{"personId"}` (`HikCentralClient.delete_face`): used
  when a parent withdraws photo consent. If unsupported, the job fails with HikCentral's error text and is retried.
- `POST /artemis/api/acs/v1/privilege/group/single/deletePersons` `{"privilegeGroupId", "type": 1, "list": [{"id"}]}`
  (`HikCentralClient.remove_person_from_access_level`): used when gates are removed from a member.
- `POST /artemis/api/acs/v1/door/events` with `eventType` instead of `personId`
  (`HikCentralClient.get_door_events_by_type`): check it returns events for all people and includes
  `eventId`, `personId`, `doorName` and `eventTime`.
- Whether `single/addPersons` succeeds when the person is already in the access level (matters when a
  failed job is retried).

### Tests

Tests mock HikCentral and Supabase (no network). pytest is a dev-only dependency:

```bash
pip install pytest
python3 -m pytest tests/
```

### Retired / superseded

- `cloud_backend/` (the Google Cloud VM SQLite server at 35.244.58.7) is retired. It served student
  photos without authentication and should be shut down and its data deleted. The dashboard's student
  list/enrolment routes still point at it and are kept only for reference.
- The dashboard's own enrolment form is superseded by the app: enrol members in the app and let the
  worker push them to HikCentral. The dashboard remains useful for diagnostics (status, gates, doors, logs).
