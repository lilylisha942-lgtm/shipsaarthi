# ShipSaarthi

ShipSaarthi is a shipment operations dashboard with shipment tracking, NDR workflows, delivery actions, analytics, and optional TMS/Twilio integrations.

Demo mode uses synthetic NDR records from `backend/ndr_events.example.json`. Customer exports, local databases, and environment files are not part of this repository; do not commit production data or credentials.

TMS sandbox: https://d2fx6o52qv8n2b.cloudfront.net (docs at /). Create a key with POST /v1/sandbox/tenants. Each key gets its own copy of these 2,000 NDR events, with its own AWB and NDR id prefix and fresh attempt times.

## Run the NDR recovery pilot

The app runs in local demo mode by default. Demo mode uses `backend/ndr_events.example.json`, stores conversations and action records in `backend/shipsaarthi.sqlite3`, and simulates TMS writes without contacting customers or the sandbox.

Start the backend in one PowerShell terminal:


```powershell
Set-Location .\backend
.\venv\Scripts\python.exe app.py
```

Start the frontend in a second terminal:

```powershell
Set-Location .\src\frontend
npm run dev
```

Open the local URL printed by Vite. Its `/api` requests are proxied to the backend on port `5002`.

To enable sandbox reads and writes, set `SHIPSAARTHI_TMS_MODE=sandbox` and `TMS_API_KEY` in the backend process environment before starting the backend. The API key must stay server-side; do not add it to frontend code or commit it. Sandbox writes use idempotency keys. Re-attempt dates are limited to today through three days ahead, excluding Sundays.

Run focused backend tests with:

```powershell
Set-Location .\backend
.\venv\Scripts\python.exe -m unittest test_ndr_service
.\venv\Scripts\python.exe smoke_test.py
```

The conversation inbox simulates customer replies in default mode. To send real messages, use the Twilio settings below; a customer must explicitly opt in on their case before the first outbound message. Never use sample phone numbers for real outreach.

## Authentication and access

On first launch, create the first administrator in the sign-in screen (passwords must be at least 12 characters). Optionally set `SHIPSAARTHI_ADMIN_EMAIL` and `SHIPSAARTHI_ADMIN_PASSWORD` before first startup to bootstrap the admin non-interactively; the password must be at least 12 characters. Administrators can change their own email/password, create operator/admin accounts, disable accounts, and reset other users' passwords from **Settings**. Passwords are hashed in SQLite; changing a password invalidates other active sessions. API sessions use signed, HTTP-only cookies, CSRF protection, and temporary lockout after repeated failed sign-in attempts.

If the only admin password is forgotten, reset it locally from PowerShell. Use the administrator's existing email address; the new password is prompted without being echoed or passed as a command-line argument:

```powershell
Set-Location .\backend
.\venv\Scripts\python.exe app.py reset-admin admin@example.com
```

For a container deployment, set `SHIPSAARTHI_SECRET_KEY` to a unique random value at least 32 characters long. Do not commit `.env` or send secrets to the frontend.

## TMS sandbox

Create a sandbox tenant key using the TMS API's `POST /v1/sandbox/tenants` endpoint (see the public API docs at the sandbox root). Set `SHIPSAARTHI_TMS_MODE=sandbox` and `TMS_API_KEY` in the backend environment, restart the backend, sign in as an administrator, then use **Settings → Validate TMS credentials**. The validation makes a read-only request to the sandbox. NDR actions and shipment tracking then use the sandbox API; re-attempt and action writes may change the sandbox tenant's data.

## Twilio SMS or WhatsApp

Twilio support is opt-in and disabled by default:

- Set `SHIPSAARTHI_MESSAGING_MODE=twilio`, the Twilio account credentials, and either `TWILIO_FROM_NUMBER` or `TWILIO_MESSAGING_SERVICE_SID`.
- Set `SHIPSAARTHI_PUBLIC_BASE_URL` to the public HTTPS origin. Configure the Twilio inbound message webhook as `https://your-host/api/twilio/webhook`. Delivery status callbacks are configured automatically.
- For SMS, set `TWILIO_CHANNEL=sms`.
- For WhatsApp, set `TWILIO_CHANNEL=whatsapp`, configure a WhatsApp-enabled sender, and set `TWILIO_WHATSAPP_CONTENT_SID` to an approved Twilio Content template with one body variable (`{{1}}`). WhatsApp business-initiated messages require an approved template.
- Record the customer's explicit consent in their NDR case before sending. Inbound webhooks are checked with Twilio's request signature; STOP revokes consent.

Twilio mode requires credentials and an HTTPS public URL at startup. Until configured, the app stays in local simulation and does not contact customers.

## Docker

Docker Compose runs the Flask API behind Nginx, serves the built frontend, and keeps the SQLite database and uploaded shipment file in a persistent volume:

```powershell
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"
# Put the generated value in .env as SHIPSAARTHI_SECRET_KEY.
docker compose up --build -d
```

Open `http://localhost:8080` and create the first admin account. Compose binds the web port to loopback only, and session cookies are Secure by default. For remote access, keep the app port private and terminate TLS at a reverse proxy; do not expose the HTTP port directly. Use a real HTTPS public URL for Twilio. Inspect service output with `docker compose logs -f`.

## Analytics and shipment tracking

Analytics includes monthly delivered/on-time/late counts based on `actual_delivery` and `expected_delivery`; CSV export downloads the active dataset. Shipment tracking is live only in sandbox mode and requires a shipment identifier accepted by the TMS. Demo mode shows a dataset snapshot and does not fabricate scan events.

## Tests

```powershell
Set-Location .\backend
.\venv\Scripts\python.exe -m unittest test_ndr_service
.\venv\Scripts\python.exe smoke_test.py
```