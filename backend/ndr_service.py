import base64
import hashlib
import hmac
import json
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from uuid import uuid4
from zoneinfo import ZoneInfo
from werkzeug.security import check_password_hash, generate_password_hash


IST = ZoneInfo("Asia/Kolkata")
DELIVERY_SLOTS = {"morning", "afternoon", "evening"}
LANGUAGE_MESSAGES = {
    "en": (
        "Hi {name}, we couldn't complete your delivery. Reply with "
        "'reschedule', 'address', or 'prepaid' and I'll help. Reply STOP "
        "at any time to opt out."
    ),
    "hi": (
        "नमस्ते {name}, आपकी डिलीवरी पूरी नहीं हो सकी। नई तारीख के लिए "
        "'reschedule', पता बदलने के लिए 'address', या ऑनलाइन भुगतान के लिए "
        "'prepaid' लिखें। संदेश बंद करने के लिए STOP लिखें।"
    ),
    "ta": (
        "வணக்கம் {name}, உங்கள் விநியோகத்தை முடிக்க முடியவில்லை. புதிய "
        "நேரத்திற்கு 'reschedule', முகவரி மாற்ற 'address', அல்லது ஆன்லைன் "
        "கட்டணத்திற்கு 'prepaid' என்று பதிலளிக்கவும். நிறுத்த STOP என அனுப்பவும்."
    ),
}


class ServiceError(Exception):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.status_code = status_code


class NDRService:
    def __init__(self, config):
        self.database = config["DATABASE"]
        self.seed_file = config["SEED_FILE"]
        self.tms_mode = config["TMS_MODE"]
        self.tms_base_url = config["TMS_BASE_URL"].rstrip("/")
        self.tms_api_key = config.get("TMS_API_KEY", "")
        self.messaging_mode = config.get("MESSAGING_MODE", "simulation")
        self.twilio_account_sid = config.get("TWILIO_ACCOUNT_SID", "")
        self.twilio_auth_token = config.get("TWILIO_AUTH_TOKEN", "")
        self.twilio_from_number = config.get("TWILIO_FROM_NUMBER", "")
        self.twilio_channel = config.get("TWILIO_CHANNEL", "sms")
        self.twilio_whatsapp_content_sid = config.get(
            "TWILIO_WHATSAPP_CONTENT_SID", ""
        )
        self.twilio_messaging_service_sid = config.get(
            "TWILIO_MESSAGING_SERVICE_SID", ""
        )
        self.public_base_url = config.get("PUBLIC_BASE_URL", "").rstrip("/")
        self.admin_email = config.get("ADMIN_EMAIL", "")
        self.admin_password = config.get("ADMIN_PASSWORD", "")
        self.today_override = config.get("TODAY")
        self.initialize()

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.database, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self):
        database_path = Path(self.database)
        if str(database_path) != ":memory:":
            database_path.parent.mkdir(parents=True, exist_ok=True)

        with self.connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS ndr_events (
                    ndr_id TEXT PRIMARY KEY,
                    awb TEXT NOT NULL UNIQUE,
                    payload TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open'
                );
                CREATE TABLE IF NOT EXISTS conversations (
                    conversation_id TEXT PRIMARY KEY,
                    ndr_id TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    opted_out INTEGER NOT NULL DEFAULT 0,
                    human_takeover INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (ndr_id) REFERENCES ndr_events(ndr_id)
                );
                CREATE TABLE IF NOT EXISTS messages (
                    message_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (conversation_id) REFERENCES conversations(conversation_id)
                );
                CREATE TABLE IF NOT EXISTS reattempts (
                    ndr_id TEXT PRIMARY KEY,
                    delivery_date TEXT NOT NULL,
                    slot TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    FOREIGN KEY (ndr_id) REFERENCES ndr_events(ndr_id)
                );
                CREATE TABLE IF NOT EXISTS actions (
                    idempotency_key TEXT PRIMARY KEY,
                    ndr_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    status TEXT NOT NULL,
                    FOREIGN KEY (ndr_id) REFERENCES ndr_events(ndr_id)
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('admin', 'operator')),
                    active INTEGER NOT NULL DEFAULT 1,
                    session_version INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS login_attempts (
                    email TEXT PRIMARY KEY COLLATE NOCASE,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    window_started TEXT NOT NULL,
                    locked_until TEXT
                );
                CREATE TABLE IF NOT EXISTS messaging_consents (
                    ndr_id TEXT PRIMARY KEY,
                    opted_in INTEGER NOT NULL DEFAULT 0,
                    source TEXT NOT NULL,
                    recorded_by INTEGER,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (ndr_id) REFERENCES ndr_events(ndr_id)
                );
                """
            )
            message_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(messages)")
            }
            if "provider_sid" not in message_columns:
                connection.execute(
                    "ALTER TABLE messages ADD COLUMN provider_sid TEXT"
                )
            if "delivery_status" not in message_columns:
                connection.execute(
                    "ALTER TABLE messages ADD COLUMN delivery_status TEXT"
                )
            user_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(users)")
            }
            if "session_version" not in user_columns:
                connection.execute(
                    "ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 0"
                )
            consent_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(messaging_consents)"
                )
            }
            if "recorded_by" not in consent_columns:
                connection.execute(
                    "ALTER TABLE messaging_consents ADD COLUMN recorded_by INTEGER"
                )
            connection.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_provider_sid
                ON messages(provider_sid) WHERE provider_sid IS NOT NULL
                """
            )
            if self.tms_mode == "demo":
                self._seed_events(connection)
            admin_email = self.admin_email
            admin_password = self.admin_password
            if admin_email and admin_password:
                if len(admin_password) < 12:
                    raise RuntimeError(
                        "SHIPSAARTHI_ADMIN_PASSWORD must be at least 12 characters."
                    )
                connection.execute(
                    """
                    INSERT OR IGNORE INTO users
                        (email, password_hash, role, created_at)
                    VALUES (?, ?, 'admin', ?)
                    """,
                    (
                        admin_email.strip().lower(),
                        generate_password_hash(admin_password),
                        datetime.now(IST).isoformat(),
                    ),
                )


    def _seed_events(self, connection):
        seed_path = Path(self.seed_file)
        if not seed_path.exists():
            raise RuntimeError(f"NDR seed file not found: {seed_path}")

        contents = seed_path.read_text(encoding="utf-8")
        try:
            records = json.loads(contents)
        except json.JSONDecodeError:
            records = [
                json.loads(line)
                for line in contents.splitlines()
                if line.strip()
            ]

        if not isinstance(records, list):
            raise RuntimeError("NDR seed file must contain a JSON array or JSONL records.")

        for record in records:
            if not isinstance(record, dict):
                raise RuntimeError("Every NDR seed record must be a JSON object.")
            ndr_id = record.get("ndr_id")
            awb = record.get("awb")
            if not isinstance(ndr_id, str) or not isinstance(awb, str):
                raise RuntimeError("Every NDR seed record needs ndr_id and awb.")
            connection.execute(
                """
                INSERT OR IGNORE INTO ndr_events (ndr_id, awb, payload)
                VALUES (?, ?, ?)
                """,
                (ndr_id, awb, json.dumps(record, ensure_ascii=False)),
            )

    def _today(self):
        if self.today_override:
            if isinstance(self.today_override, date):
                return self.today_override
            return date.fromisoformat(self.today_override)
        return datetime.now(IST).date()

    @staticmethod
    def _stable_key(ndr_id, action, details):
        canonical = json.dumps(details, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(
            f"{ndr_id}:{action}:{canonical}".encode("utf-8")
        ).hexdigest()
        return f"shipsaarthi-{digest}"

    def _tms_request(self, method, path, payload=None, idempotency_key=None, api_key=None):
        key = api_key or self.tms_api_key
        if not key:
            raise ServiceError("TMS sandbox credentials are not configured.", 503)

        body = None
        headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        request = Request(
            f"{self.tms_base_url}{path}",
            data=body,
            headers=headers,
            method=method,
        )

        for attempt in range(3):
            try:
                with urlopen(request, timeout=15) as response:
                    response_body = response.read()
                    return json.loads(response_body) if response_body else {}
            except HTTPError as error:
                retry_after = error.headers.get("Retry-After", "1")
                if error.code == 429 and attempt < 2:
                    try:
                        delay = min(30, max(1, int(retry_after)))
                    except ValueError:
                        delay = 1
                    time.sleep(delay)
                    continue
                if 500 <= error.code < 600 and attempt < 2:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                raise ServiceError("The TMS sandbox rejected the request.", 502) from error
            except (URLError, TimeoutError) as error:
                if attempt < 2:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                raise ServiceError(
                    "The TMS sandbox is temporarily unavailable. Retry the same action.",
                    502,
                ) from error
            except json.JSONDecodeError as error:
                raise ServiceError("The TMS sandbox returned an invalid response.", 502) from error

        raise ServiceError("The TMS sandbox is temporarily unavailable.", 502)

    @staticmethod
    def _extract_records(response):
        if isinstance(response, list):
            return response
        if isinstance(response, dict):
            for key in ("items", "events", "ndrs", "results", "data"):
                records = response.get(key)
                if isinstance(records, list):
                    return records
            if isinstance(response.get("ndr"), dict):
                return [response["ndr"]]
            if response.get("ndr_id") and response.get("awb"):
                return [response]
        raise ServiceError("The TMS sandbox returned an unexpected NDR response.", 502)

    def _store_remote_records(self, records):
        with self.connect() as connection:
            for record in records:
                if not isinstance(record, dict):
                    continue
                ndr_id = record.get("ndr_id")
                awb = record.get("awb")
                if not isinstance(ndr_id, str) or not isinstance(awb, str):
                    continue
                connection.execute(
                    """
                    INSERT INTO ndr_events (ndr_id, awb, payload)
                    VALUES (?, ?, ?)
                    ON CONFLICT(ndr_id) DO UPDATE SET
                        awb = excluded.awb,
                        payload = excluded.payload
                    """,
                    (ndr_id, awb, json.dumps(record, ensure_ascii=False)),
                )

    @staticmethod
    def _safe_event(record, status, include_contact=False):
        customer = record.get("customer") or {}
        address = record.get("address") or {}
        result = {
            "ndr_id": record.get("ndr_id"),
            "awb": record.get("awb"),
            "brand": record.get("brand"),
            "reason_code": record.get("reason_code"),
            "courier_remark": record.get("courier_remark"),
            "attempt_no": record.get("attempt_no"),
            "attempted_at": record.get("attempted_at"),
            "payment_mode": record.get("payment_mode"),
            "cod_amount": record.get("cod_amount"),
            "customer": {
                "name": customer.get("name"),
                "preferred_language": customer.get("preferred_language") or "en",
                "phone_masked": (
                    f"••••{str(customer.get('phone'))[-4:]}"
                    if customer.get("phone")
                    else None
                ),
            },
            "address": {"city": address.get("city")},
            "status": status,
        }
        if include_contact:
            result["customer"]["phone"] = customer.get("phone")
            result["address"] = {
                "line1": address.get("line1"),
                "city": address.get("city"),
                "pincode": address.get("pincode"),
            }
        return result

    def _attach_messaging_consent(self, events):
        if not events:
            return events
        event_ids = [event["ndr_id"] for event in events]
        placeholders = ",".join("?" for _ in event_ids)
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT ndr_id FROM messaging_consents
                WHERE opted_in = 1 AND ndr_id IN ({placeholders})
                """,
                event_ids,
            ).fetchall()
        opted_in_ids = {row["ndr_id"] for row in rows}
        for event in events:
            event["messaging_opt_in"] = event["ndr_id"] in opted_in_ids
        return events

    def _all_local_events(self):
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT payload, status FROM ndr_events ORDER BY rowid"
            ).fetchall()
        return [(json.loads(row["payload"]), row["status"]) for row in rows]

    def list_events(self, status, page, per_page, search=""):
        if self.tms_mode == "sandbox":
            query = urlencode(
                {
                    "status": "closed" if status == "closed" else "open",
                    "page": page,
                    "per_page": per_page,
                }
            )
            response = self._tms_request("GET", f"/v1/ndr?{query}")
            records = self._extract_records(response)
            self._store_remote_records(records)
            next_page = response.get("next_page") if isinstance(response, dict) else None
            safe_records = [
                self._safe_event(record, "open" if status != "closed" else "closed")
                for record in records
                if isinstance(record, dict)
            ]
            self._attach_messaging_consent(safe_records)
            if search:
                needle = search.casefold()
                safe_records = [
                    record
                    for record in safe_records
                    if needle in " ".join(
                        str(record.get(key) or "")
                        for key in ("ndr_id", "awb", "brand", "reason_code")
                    ).casefold()
                ]
            return {
                "events": safe_records,
                "page": page,
                "per_page": per_page,
                "next_page": next_page,
                "mode": "sandbox",
            }

        all_events = self._all_local_events()
        if status != "all":
            all_events = [(record, state) for record, state in all_events if state == status]
        if search:
            needle = search.casefold()
            all_events = [
                (record, state)
                for record, state in all_events
                if needle
                in " ".join(
                    str(record.get(key) or "")
                    for key in ("ndr_id", "awb", "brand", "reason_code", "courier_remark")
                ).casefold()
            ]
        start = (page - 1) * per_page
        events = [
            self._safe_event(record, state)
            for record, state in all_events[start : start + per_page]
        ]
        self._attach_messaging_consent(events)
        total = len(all_events)
        return {
            "events": events,
            "page": page,
            "per_page": per_page,
            "total": total,
            "next_page": page + 1 if start + per_page < total else None,
            "mode": "demo",
        }

    def get_event(self, ndr_id, include_contact=False):
        with self.connect() as connection:
            row = connection.execute(
                "SELECT payload, status FROM ndr_events WHERE ndr_id = ?",
                (ndr_id,),
            ).fetchone()
        if not row:
            raise ServiceError("NDR event not found.", 404)
        event = self._safe_event(
            json.loads(row["payload"]), row["status"], include_contact
        )
        event["messaging_opt_in"] = self.messaging_consent(ndr_id)
        return event


    def _raw_event(self, ndr_id):
        with self.connect() as connection:
            row = connection.execute(
                "SELECT payload, status FROM ndr_events WHERE ndr_id = ?",
                (ndr_id,),
            ).fetchone()
        if not row:
            raise ServiceError("NDR event not found.", 404)
        return json.loads(row["payload"]), row["status"]

    def _language(self, event):
        language = ((event.get("customer") or {}).get("preferred_language") or "en").lower()
        return language if language in LANGUAGE_MESSAGES else "en"

    def _initial_message(self, event):
        customer_name = ((event.get("customer") or {}).get("name") or "there").strip()
        return LANGUAGE_MESSAGES[self._language(event)].format(name=customer_name)

    def start_conversation(self, ndr_id):
        event, event_status = self._raw_event(ndr_id)
        if event_status == "opted_out":
            raise ServiceError("This customer has opted out; do not start a conversation.", 409)
        if self.messaging_mode == "twilio" and not self.messaging_consent(ndr_id):
            raise ServiceError(
                "Record the customer's explicit messaging consent before contacting them.",
                409,
            )

        created_message_id = None
        conversation_id = None
        with self.connect() as connection:
            row = connection.execute(
                "SELECT conversation_id FROM conversations WHERE ndr_id = ?",
                (ndr_id,),
            ).fetchone()
            if row:
                conversation_id = row["conversation_id"]
                if self.messaging_mode != "twilio":
                    return self.get_conversation(conversation_id)
                pending_message = connection.execute(
                    """
                    SELECT message_id FROM messages
                    WHERE conversation_id = ? AND role = 'assistant'
                        AND provider_sid IS NULL AND delivery_status IS NULL
                    ORDER BY message_id LIMIT 1
                    """,
                    (conversation_id,),
                ).fetchone()
                if pending_message:
                    created_message_id = pending_message["message_id"]
            else:
                now = datetime.now(IST).isoformat()
                conversation_id = str(uuid4())
                connection.execute(
                    """
                    INSERT INTO conversations
                        (conversation_id, ndr_id, status, created_at, updated_at)
                    VALUES (?, ?, 'awaiting_customer', ?, ?)
                    """,
                    (conversation_id, ndr_id, now, now),
                )
                cursor = connection.execute(
                    """
                    INSERT INTO messages (conversation_id, role, text, created_at)
                    VALUES (?, 'assistant', ?, ?)
                    """,
                    (conversation_id, self._initial_message(event), now),
                )
                created_message_id = cursor.lastrowid
        if self.messaging_mode == "twilio" and created_message_id is not None:
            self._send_twilio_message(
                conversation_id,
                created_message_id,
                event["customer"]["phone"],
            )
        return self.get_conversation(conversation_id)

    def _send_twilio_message(self, conversation_id, message_id, phone):
        if not self.messaging_consent(
            self.get_conversation(conversation_id)["ndr_id"]
        ):
            raise ServiceError("Messaging consent is required before sending.", 409)
        with self.connect() as connection:
            row = connection.execute(
                "SELECT text FROM messages WHERE message_id = ?",
                (message_id,),
            ).fetchone()
        if row is None:
            raise ServiceError("Message not found.", 404)
        try:
            result = self._twilio_request(phone, row["text"])
        except ServiceError:
            with self.connect() as connection:
                connection.execute(
                    "UPDATE messages SET delivery_status = 'failed' WHERE message_id = ?",
                    (message_id,),
                )
            raise
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE messages
                SET provider_sid = ?, delivery_status = ?
                WHERE message_id = ?
                """,
                (result.get("sid"), result["status"], message_id),
            )

    def get_conversation(self, conversation_id):
        with self.connect() as connection:
            conversation = connection.execute(
                "SELECT * FROM conversations WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            if not conversation:
                raise ServiceError("Conversation not found.", 404)
            messages = connection.execute(
                """
                SELECT role, text, created_at, delivery_status, provider_sid
                FROM messages
                WHERE conversation_id = ?
                ORDER BY message_id
                """,
                (conversation_id,),
            ).fetchall()
        event = self.get_event(conversation["ndr_id"])
        return {
            "conversation_id": conversation["conversation_id"],
            "ndr_id": conversation["ndr_id"],
            "status": conversation["status"],
            "opted_out": bool(conversation["opted_out"]),
            "human_takeover": bool(conversation["human_takeover"]),
            "created_at": conversation["created_at"],
            "updated_at": conversation["updated_at"],
            "event": event,
            "messages": [dict(message) for message in messages],
            "mode": self.messaging_mode,
        }

    def list_conversations(self):
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT conversation_id
                FROM conversations
                ORDER BY updated_at DESC
                """
            ).fetchall()
        return [self.get_conversation(row["conversation_id"]) for row in rows]

    @staticmethod
    def _is_stop_message(text):
        return bool(
            re.search(r"\b(stop|unsubscribe|opt\s*out)\b", text, re.IGNORECASE)
            or any(token in text for token in ("बंद करें", "रोकें", "நிறுத்து", "நிறுத்துங்கள்"))
        )

    @staticmethod
    def _message_language_reply(language, english, hindi, tamil):
        return {"hi": hindi, "ta": tamil}.get(language, english)

    def add_customer_message(
        self, conversation_id, text, provider_sid=None, send_response=False
    ):
        clean_text = text.strip()
        if not clean_text:
            raise ServiceError("Message text is required.")
        if len(clean_text) > 4000:
            raise ServiceError("Messages must be 4,000 characters or fewer.")

        confirmed_payment_ndr_id = None
        customer_message_id = None
        with self.connect() as connection:
            if provider_sid:
                duplicate = connection.execute(
                    "SELECT conversation_id FROM messages WHERE provider_sid = ?",
                    (provider_sid,),
                ).fetchone()
                if duplicate:
                    return self.get_conversation(duplicate["conversation_id"])
            conversation = connection.execute(
                "SELECT * FROM conversations WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            if not conversation:
                raise ServiceError("Conversation not found.", 404)
            now = datetime.now(IST).isoformat()
            cursor = connection.execute(
                """
                INSERT INTO messages
                    (conversation_id, role, text, created_at, provider_sid, delivery_status)
                VALUES (?, 'customer', ?, ?, ?, 'received')
                """,
                (conversation_id, clean_text, now, provider_sid),
            )
            customer_message_id = cursor.lastrowid

            if conversation["opted_out"]:
                connection.execute(
                    "UPDATE conversations SET updated_at = ? WHERE conversation_id = ?",
                    (now, conversation_id),
                )
            elif self._is_stop_message(clean_text):
                connection.execute(
                    """
                    UPDATE conversations
                    SET status = 'opted_out', opted_out = 1, updated_at = ?
                    WHERE conversation_id = ?
                    """,
                    (now, conversation_id),
                )
                connection.execute(
                    "UPDATE ndr_events SET status = 'opted_out' WHERE ndr_id = ?",
                    (conversation["ndr_id"],),
                )
                connection.execute(
                    """
                    UPDATE messaging_consents
                    SET opted_in = 0, source = 'customer-opted-out', updated_at = ?
                    WHERE ndr_id = ?
                    """,
                    (now, conversation["ndr_id"]),
                )
            elif conversation["human_takeover"]:
                connection.execute(
                    "UPDATE conversations SET updated_at = ? WHERE conversation_id = ?",
                    (now, conversation_id),
                )
            else:
                event, _ = self._raw_event(conversation["ndr_id"])
                language = self._language(event)
                lowered = clean_text.casefold()
                if any(word in lowered for word in ("agent", "human", "person", "representative")):
                    connection.execute(
                        """
                        UPDATE conversations
                        SET status = 'agent_takeover', human_takeover = 1, updated_at = ?
                        WHERE conversation_id = ?
                        """,
                        (now, conversation_id),
                    )
                elif any(word in lowered for word in ("reschedule", "tomorrow", "later", "slot", "நாளை", "कल")):
                    reply = self._message_language_reply(
                        language,
                        "I can request a new delivery. Choose a date from today through the next 3 days (not Sunday) and a morning, afternoon, or evening slot.",
                        "मैं नई डिलीवरी का अनुरोध कर सकता हूँ। आज से अगले 3 दिनों के बीच (रविवार नहीं) तारीख और सुबह, दोपहर या शाम का समय चुनें।",
                        "புதிய விநியோகத்தைக் கோரலாம். இன்று முதல் அடுத்த 3 நாட்களுக்குள் (ஞாயிறு தவிர) தேதியையும் காலை, மதியம் அல்லது மாலை நேரத்தையும் தேர்வு செய்யவும்.",
                    )
                    connection.execute(
                        "UPDATE conversations SET status = 'collecting_new_slot', updated_at = ? WHERE conversation_id = ?",
                        (now, conversation_id),
                    )
                    connection.execute(
                        "INSERT INTO messages (conversation_id, role, text, created_at) VALUES (?, 'assistant', ?, ?)",
                        (conversation_id, reply, now),
                    )
                elif any(word in lowered for word in ("address", "wrong", "change", "पता", "முகவரி")):
                    reply = self._message_language_reply(
                        language,
                        "I can help request an address correction. Please share the corrected street, city, and 6-digit PIN code.",
                        "मैं पता सुधारने का अनुरोध कर सकता हूँ। कृपया सही सड़क, शहर और 6 अंकों का पिन कोड साझा करें।",
                        "முகவரி திருத்தத்தைக் கோரலாம். சரியான தெரு, நகரம் மற்றும் 6 இலக்க அஞ்சல் குறியீட்டைப் பகிரவும்.",
                    )
                    connection.execute(
                        "UPDATE conversations SET status = 'collecting_address', updated_at = ? WHERE conversation_id = ?",
                        (now, conversation_id),
                    )
                    connection.execute(
                        "INSERT INTO messages (conversation_id, role, text, created_at) VALUES (?, 'assistant', ?, ?)",
                        (conversation_id, reply, now),
                    )
                elif any(word in lowered for word in ("prepaid", "online", "pay", "cash", "பணம்", "भुगतान")):
                    reply = self._message_language_reply(
                        language,
                        "I can request a switch to online payment. No extra charge or discount is being offered. Reply CONFIRM to proceed, or ask for an agent.",
                        "मैं ऑनलाइन भुगतान का अनुरोध कर सकता हूँ। कोई अतिरिक्त शुल्क या छूट नहीं दी जा रही है। आगे बढ़ने के लिए CONFIRM लिखें या एजेंट से बात करें।",
                        "ஆன்லைன் கட்டணத்திற்கு மாற்றக் கோரலாம். கூடுதல் கட்டணம் அல்லது தள்ளுபடி வழங்கப்படாது. தொடர CONFIRM என பதிலளிக்கவும் அல்லது முகவரைக் கேட்கவும்.",
                    )
                    connection.execute(
                        "UPDATE conversations SET status = 'confirming_payment', updated_at = ? WHERE conversation_id = ?",
                        (now, conversation_id),
                    )
                    connection.execute(
                        "INSERT INTO messages (conversation_id, role, text, created_at) VALUES (?, 'assistant', ?, ?)",
                        (conversation_id, reply, now),
                    )
                elif "confirm" in lowered and conversation["status"] == "confirming_payment":
                    self._record_action(
                        connection,
                        conversation["ndr_id"],
                        "payment-mode",
                        {"mode": "prepaid"},
                    )
                    confirmed_payment_ndr_id = conversation["ndr_id"]
                    reply = self._message_language_reply(
                        language,
                        "Online payment has been requested for your shipment. The courier's next update will confirm the change.",
                        "आपकी शिपमेंट के लिए ऑनलाइन भुगतान का अनुरोध किया गया है। कूरियर का अगला अपडेट बदलाव की पुष्टि करेगा।",
                        "உங்கள் பார்சலுக்கு ஆன்லைன் கட்டணம் கோரப்பட்டது. அடுத்த கூரியர் புதுப்பிப்பு மாற்றத்தை உறுதிப்படுத்தும்.",
                    )
                    connection.execute(
                        "UPDATE conversations SET status = 'payment_update_requested', updated_at = ? WHERE conversation_id = ?",
                        (now, conversation_id),
                    )
                    connection.execute(
                        "INSERT INTO messages (conversation_id, role, text, created_at) VALUES (?, 'assistant', ?, ?)",
                        (conversation_id, reply, now),
                    )
                else:
                    reply = self._message_language_reply(
                        language,
                        "I can help with a new delivery slot or an address correction. Reply 'agent' if you'd like a person to take over.",
                        "मैं नई डिलीवरी का समय या पता सुधारने में मदद कर सकता हूँ। किसी व्यक्ति से बात करने के लिए 'agent' लिखें।",
                        "புதிய விநியோக நேரம் அல்லது முகவரி திருத்தத்தில் உதவலாம். ஒருவரிடம் பேச 'agent' என பதிலளிக்கவும்.",
                    )
                    connection.execute(
                        "UPDATE conversations SET status = 'awaiting_customer', updated_at = ? WHERE conversation_id = ?",
                        (now, conversation_id),
                    )
                    connection.execute(
                        "INSERT INTO messages (conversation_id, role, text, created_at) VALUES (?, 'assistant', ?, ?)",
                        (conversation_id, reply, now),
                    )

        if confirmed_payment_ndr_id and self.tms_mode == "sandbox":
            try:
                self._write_tms_action(
                    confirmed_payment_ndr_id,
                    "payment-mode",
                    {"mode": "prepaid"},
                )
            except ServiceError:
                now = datetime.now(IST).isoformat()
                with self.connect() as connection:
                    connection.execute(
                        "UPDATE conversations SET status = 'confirming_payment', updated_at = ? WHERE conversation_id = ?",
                        (now, conversation_id),
                    )
                    connection.execute(
                        """
                        INSERT INTO messages
                            (conversation_id, role, text, created_at)
                        VALUES (?, 'assistant', ?, ?)
                        """,
                        (
                            conversation_id,
                            "I couldn't confirm the payment update with the courier system. Nothing is confirmed yet; please try again or ask for an agent.",
                            now,
                        ),
                    )
                raise
            with self.connect() as connection:
                connection.execute(
                    "UPDATE actions SET status = 'confirmed' WHERE idempotency_key = ?",
                    (
                        self._stable_key(
                            confirmed_payment_ndr_id,
                            "payment-mode",
                            {"mode": "prepaid"},
                        ),
                    ),
                )

        if self._is_stop_message(clean_text) and self.tms_mode == "sandbox":
            self._write_tms_action(conversation["ndr_id"], "opt-out", {})
        result = self.get_conversation(conversation_id)
        if send_response and self.messaging_mode == "twilio" and not result["opted_out"]:
            with self.connect() as connection:
                row = connection.execute(
                    """
                    SELECT message_id FROM messages
                    WHERE conversation_id = ? AND role = 'assistant'
                        AND message_id > ?
                    ORDER BY message_id DESC LIMIT 1
                    """,
                    (conversation_id, customer_message_id),
                ).fetchone()
            if row:
                event, _ = self._raw_event(conversation["ndr_id"])
                self._send_twilio_message(
                    conversation_id,
                    row["message_id"],
                    (event.get("customer") or {}).get("phone"),
                )
                result = self.get_conversation(conversation_id)
        return result

    def take_over(self, conversation_id):
        with self.connect() as connection:
            conversation = connection.execute(
                "SELECT opted_out FROM conversations WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            if not conversation:
                raise ServiceError("Conversation not found.", 404)
            if conversation["opted_out"]:
                raise ServiceError("This customer opted out; messaging is disabled.", 409)
            connection.execute(
                """
                UPDATE conversations
                SET status = 'agent_takeover', human_takeover = 1,
                    updated_at = ?
                WHERE conversation_id = ?
                """,
                (datetime.now(IST).isoformat(), conversation_id),
            )
        return self.get_conversation(conversation_id)

    def add_agent_message(self, conversation_id, text):
        clean_text = text.strip()
        if not clean_text:
            raise ServiceError("Message text is required.")
        if self.messaging_mode == "twilio":
            with self.connect() as connection:
                conversation_row = connection.execute(
                    "SELECT ndr_id FROM conversations WHERE conversation_id = ?",
                    (conversation_id,),
                ).fetchone()
            if not conversation_row:
                raise ServiceError("Conversation not found.", 404)
            if not self.messaging_consent(conversation_row["ndr_id"]):
                raise ServiceError(
                    "Customer messaging consent is required before replying.",
                    409,
                )
        with self.connect() as connection:
            conversation = connection.execute(
                "SELECT opted_out, human_takeover FROM conversations WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            if not conversation:
                raise ServiceError("Conversation not found.", 404)
            if conversation["opted_out"]:
                raise ServiceError("This customer opted out; messaging is disabled.", 409)
            if not conversation["human_takeover"]:
                raise ServiceError("Take over the conversation before replying.", 409)
            now = datetime.now(IST).isoformat()
            cursor = connection.execute(
                "INSERT INTO messages (conversation_id, role, text, created_at) VALUES (?, 'agent', ?, ?)",
                (conversation_id, clean_text, now),
            )
            message_id = cursor.lastrowid
            connection.execute(
                "UPDATE conversations SET updated_at = ? WHERE conversation_id = ?",
                (now, conversation_id),
            )
            row = connection.execute(
                """
                SELECT e.payload FROM ndr_events e
                JOIN conversations c ON c.ndr_id = e.ndr_id
                WHERE c.conversation_id = ?
                """,
                (conversation_id,),
            ).fetchone()
        if self.messaging_mode == "twilio":
            customer = (json.loads(row["payload"]).get("customer") or {})
            self._send_twilio_message(
                conversation_id, message_id, customer.get("phone")
            )
        return self.get_conversation(conversation_id)

    def validate_reattempt(self, delivery_date, slot):
        if not isinstance(slot, str) or slot not in DELIVERY_SLOTS:
            raise ServiceError("Slot must be morning, afternoon, or evening.")
        try:
            requested_date = date.fromisoformat(delivery_date)
        except (TypeError, ValueError) as error:
            raise ServiceError("Date must use YYYY-MM-DD format.") from error
        today = self._today()
        if requested_date < today or requested_date > today + timedelta(days=3):
            raise ServiceError("Choose a date from today through 3 days ahead.")
        if requested_date.weekday() == 6:
            raise ServiceError("Re-attempts cannot be scheduled on Sunday.")
        return requested_date

    def schedule_reattempt(self, ndr_id, delivery_date, slot):
        self.validate_reattempt(delivery_date, slot)
        event, event_status = self._raw_event(ndr_id)
        if event_status == "opted_out":
            raise ServiceError("This customer opted out; do not schedule contact.", 409)

        details = {"date": delivery_date, "slot": slot}
        idempotency_key = self._stable_key(ndr_id, "reattempt", details)
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM reattempts WHERE ndr_id = ?",
                (ndr_id,),
            ).fetchone()
            if existing:
                if existing["delivery_date"] != delivery_date or existing["slot"] != slot:
                    raise ServiceError("A re-attempt is already booked for this NDR.", 409)
                if existing["status"] in ("demo", "confirmed"):
                    return {
                        "ndr_id": ndr_id,
                        "date": delivery_date,
                        "slot": slot,
                        "status": existing["status"],
                        "already_booked": True,
                        "mode": self.tms_mode,
                    }
                connection.execute(
                    "UPDATE reattempts SET status = 'pending' WHERE ndr_id = ?",
                    (ndr_id,),
                )
            else:
                connection.execute(
                    """
                    INSERT INTO reattempts
                        (ndr_id, delivery_date, slot, idempotency_key, status)
                    VALUES (?, ?, ?, ?, 'pending')
                    """,
                    (ndr_id, delivery_date, slot, idempotency_key),
                )
            connection.execute(
                "UPDATE ndr_events SET status = 'scheduled' WHERE ndr_id = ?",
                (ndr_id,),
            )

        status = "demo"
        if self.tms_mode == "sandbox":
            payload = {
                "date": delivery_date,
                "slot": slot,
                "note": "Customer-confirmed delivery re-attempt",
            }
            self._tms_request(
                "POST",
                f"/v1/shipments/{quote(event['awb'], safe='')}/reattempt",
                payload,
                idempotency_key=idempotency_key,
            )
            status = "confirmed"

        with self.connect() as connection:
            connection.execute(
                "UPDATE reattempts SET status = ? WHERE ndr_id = ?",
                (status, ndr_id),
            )
        return {
            "ndr_id": ndr_id,
            "date": delivery_date,
            "slot": slot,
            "status": status,
            "already_booked": False,
            "mode": self.tms_mode,
        }

    def _record_action(self, connection, ndr_id, action, payload):
        details = dict(payload)
        idempotency_key = self._stable_key(ndr_id, action, details)
        encoded = json.dumps(details, ensure_ascii=False, sort_keys=True)
        existing = connection.execute(
            "SELECT status FROM actions WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if existing:
            return idempotency_key
        connection.execute(
            """
            INSERT INTO actions (idempotency_key, ndr_id, action, payload, status)
            VALUES (?, ?, ?, ?, 'pending')
            """,
            (idempotency_key, ndr_id, action, encoded),
        )
        if self.tms_mode == "demo":
            connection.execute(
                "UPDATE actions SET status = 'demo' WHERE idempotency_key = ?",
                (idempotency_key,),
            )
        return idempotency_key

    def _write_tms_action(self, ndr_id, action, payload):
        event, _ = self._raw_event(ndr_id)
        idempotency_key = self._stable_key(ndr_id, action, payload)
        endpoint = {
            "address": f"/v1/shipments/{quote(event['awb'], safe='')}/address",
            "payment-mode": f"/v1/shipments/{quote(event['awb'], safe='')}/payment-mode",
            "opt-out": f"/v1/shipments/{quote(event['awb'], safe='')}/opt-out",
        }[action]
        return self._tms_request(
            "POST",
            endpoint,
            payload,
            idempotency_key=idempotency_key,
        )

    def request_action(self, ndr_id, action, payload):
        if action not in {"address", "payment-mode", "opt-out"}:
            raise ServiceError("Unsupported shipment action.")
        _, event_status = self._raw_event(ndr_id)
        if action != "opt-out" and event_status == "opted_out":
            raise ServiceError("This customer opted out; do not contact them.", 409)

        if action == "address":
            line1 = str(payload.get("line1") or "").strip()
            city = str(payload.get("city") or "").strip()
            pincode = str(payload.get("pincode") or "").strip()
            if not line1 or not city or not re.fullmatch(r"\d{6}", pincode):
                raise ServiceError("Provide a street, city, and 6-digit PIN code.")
            landmark = str(payload.get("landmark") or "").strip()
            payload = {"line1": line1, "city": city, "pincode": pincode}
            if landmark:
                payload["landmark"] = landmark
            if self.tms_mode == "sandbox":
                serviceability = self._tms_request(
                    "GET", f"/v1/pincodes/{quote(pincode, safe='')}"
                )
                if (
                    not isinstance(serviceability, dict)
                    or not isinstance(serviceability.get("serviceable"), bool)
                ):
                    raise ServiceError(
                        "The TMS sandbox returned an invalid PIN serviceability response.",
                        502,
                    )
                if not serviceability["serviceable"]:
                    raise ServiceError(
                        "The TMS sandbox does not service that PIN code.",
                        422,
                    )
        elif action == "payment-mode":
            payload = {"mode": "prepaid"}
        else:
            payload = {}

        idempotency_key = self._stable_key(ndr_id, action, payload)
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._record_action(connection, ndr_id, action, payload)
            if action == "opt-out":
                connection.execute(
                    "UPDATE ndr_events SET status = 'opted_out' WHERE ndr_id = ?",
                    (ndr_id,),
                )
                connection.execute(
                    """
                    UPDATE messaging_consents
                    SET opted_in = 0, source = 'customer-opted-out',
                        updated_at = ?
                    WHERE ndr_id = ?
                    """,
                    (datetime.now(IST).isoformat(), ndr_id),
                )
                connection.execute(
                    """
                    UPDATE conversations
                    SET status = 'opted_out', opted_out = 1,
                        updated_at = ?
                    WHERE ndr_id = ?
                    """,
                    (datetime.now(IST).isoformat(), ndr_id),
                )

        if self.tms_mode == "sandbox":
            self._write_tms_action(ndr_id, action, payload)
            status = "confirmed"
        else:
            status = "demo"

        with self.connect() as connection:
            connection.execute(
                "UPDATE actions SET status = ? WHERE idempotency_key = ?",
                (status, idempotency_key),
            )
        return {"ndr_id": ndr_id, "action": action, "status": status, "mode": self.tms_mode}

    def get_settings(self):
        defaults = {
            "workspace_name": "ShipSaarthi Operations",
            "timezone": "Asia/Kolkata",
            "notifications": True,
            "daily_summary": True,
        }
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT key, value FROM settings"
            ).fetchall()
        stored = {row["key"]: row["value"] for row in rows}
        settings = defaults.copy()
        for key, value in stored.items():
            if value.lower() in {"true", "false"}:
                settings[key] = value.lower() == "true"
            else:
                settings[key] = value
        return settings

    def update_settings(self, payload):
        allowed = {
            "workspace_name",
            "timezone",
            "notifications",
            "daily_summary",
        }
        if not isinstance(payload, dict):
            raise ServiceError("Settings must be a JSON object.")

        updates = {
            key: value
            for key, value in payload.items()
            if key in allowed
        }
        if not updates:
            raise ServiceError("No valid settings were provided.")

        with self.connect() as connection:
            for key, value in updates.items():
                connection.execute(
                    """
                    INSERT INTO settings (key, value)
                    VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (key, str(value).lower() if isinstance(value, bool) else str(value)),
                )
        return self.get_settings()

    @staticmethod
    def public_user(row):
        if row is None:
            return None
        return {
            "id": row["id"],
            "email": row["email"],
            "role": row["role"],
            "active": bool(row["active"]),
        }

    def user_count(self):
        with self.connect() as connection:
            return connection.execute(
                "SELECT COUNT(*) FROM users"
            ).fetchone()[0]

    def create_first_admin(self, email, password):
        email = str(email or "").strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ServiceError("Enter a valid email address.")
        if not isinstance(password, str) or len(password) < 12:
            raise ServiceError("Password must be at least 12 characters.")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
                raise ServiceError("Initial admin setup is already complete.", 409)
            cursor = connection.execute(
                """
                INSERT INTO users (email, password_hash, role, created_at)
                VALUES (?, ?, 'admin', ?)
                """,
                (email, generate_password_hash(password), datetime.now(IST).isoformat()),
            )
            row = connection.execute(
                "SELECT * FROM users WHERE id = ?", (cursor.lastrowid,)
            ).fetchone()
        user = self.public_user(row)
        if user is None:
            raise RuntimeError("The initial administrator account was not created.")
        return user

    def authenticate_user(self, email, password):
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM users WHERE email = ? COLLATE NOCASE",
                (str(email or "").strip(),),
            ).fetchone()
        if (
            row is None
            or not row["active"]
            or not isinstance(password, str)
            or not check_password_hash(row["password_hash"], password)
        ):
            return None
        user = self.public_user(row)
        if user is None:
            raise RuntimeError("Authenticated account could not be loaded.")
        user["session_version"] = row["session_version"]
        return user

    def login_lock_remaining(self, email):
        normalized_email = str(email or "").strip().lower()
        with self.connect() as connection:
            row = connection.execute(
                "SELECT locked_until FROM login_attempts WHERE email = ?",
                (normalized_email,),
            ).fetchone()
            if row is None or not row["locked_until"]:
                return 0
            remaining = (
                datetime.fromisoformat(row["locked_until"]) - datetime.now(IST)
            ).total_seconds()
            if remaining <= 0:
                connection.execute(
                    "DELETE FROM login_attempts WHERE email = ?",
                    (normalized_email,),
                )
                return 0
            return int(remaining) + 1

    def record_login_failure(self, email):
        normalized_email = str(email or "").strip().lower()
        if not normalized_email:
            return
        now = datetime.now(IST)
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM login_attempts WHERE email = ?",
                (normalized_email,),
            ).fetchone()
            if row and (
                now - datetime.fromisoformat(row["window_started"])
            ).total_seconds() < 900:
                attempts = row["attempts"] + 1
                locked_until = (
                    (now + timedelta(minutes=15)).isoformat()
                    if attempts >= 5 else None
                )
                connection.execute(
                    """
                    UPDATE login_attempts
                    SET attempts = ?, locked_until = ?
                    WHERE email = ?
                    """,
                    (attempts, locked_until, normalized_email),
                )
            else:
                connection.execute(
                    """
                    INSERT INTO login_attempts
                        (email, attempts, window_started, locked_until)
                    VALUES (?, 1, ?, NULL)
                    ON CONFLICT(email) DO UPDATE SET
                        attempts = 1,
                        window_started = excluded.window_started,
                        locked_until = NULL
                    """,
                    (normalized_email, now.isoformat()),
                )

    def clear_login_failures(self, email):
        with self.connect() as connection:
            connection.execute(
                "DELETE FROM login_attempts WHERE email = ?",
                (str(email or "").strip().lower(),),
            )

    def get_user(self, user_id):
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM users WHERE id = ?", (user_id,)
            ).fetchone()
        user = self.public_user(row)
        if user is not None:
            user["session_version"] = row["session_version"]
        return user

    def list_users(self):
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM users ORDER BY created_at, id"
            ).fetchall()
        return [self.public_user(row) for row in rows]

    def add_user(self, email, password, role):
        email = str(email or "").strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ServiceError("Enter a valid email address.")
        if role not in {"admin", "operator"}:
            raise ServiceError("Role must be admin or operator.")
        if not isinstance(password, str) or len(password) < 12:
            raise ServiceError("Password must be at least 12 characters.")
        try:
            with self.connect() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO users (email, password_hash, role, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        email,
                        generate_password_hash(password),
                        role,
                        datetime.now(IST).isoformat(),
                    ),
                )
                row = connection.execute(
                    "SELECT * FROM users WHERE id = ?", (cursor.lastrowid,)
                ).fetchone()
        except sqlite3.IntegrityError as error:
            raise ServiceError("A user with this email already exists.", 409) from error
        return self.public_user(row)

    def update_user(self, user_id, payload):
        allowed = {"role", "active", "password"}
        if not isinstance(payload, dict) or not payload or set(payload) - allowed:
            raise ServiceError("Provide a valid role, active flag, or password.")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM users WHERE id = ?", (user_id,)
            ).fetchone()
            if row is None:
                raise ServiceError("User not found.", 404)
            role = payload.get("role", row["role"])
            active = payload.get("active", bool(row["active"]))
            password = payload.get("password")
            if role not in {"admin", "operator"} or not isinstance(active, bool):
                raise ServiceError("Role or active flag is invalid.")
            if password is not None and (
                not isinstance(password, str) or len(password) < 12
            ):
                raise ServiceError("Password must be at least 12 characters.")
            if row["role"] == "admin" and (role != "admin" or not active):
                other_admins = connection.execute(
                    """
                    SELECT COUNT(*) FROM users
                    WHERE role = 'admin' AND active = 1 AND id != ?
                    """,
                    (user_id,),
                ).fetchone()[0]
                if not other_admins:
                    raise ServiceError("Keep at least one active admin.", 409)
            connection.execute(
                """
                UPDATE users
                SET role = ?, active = ?,
                    password_hash = COALESCE(?, password_hash),
                    session_version = session_version + 1
                WHERE id = ?
                """,
                (
                    role,
                    int(active),
                    generate_password_hash(password) if password else None,
                    user_id,
                ),
            )
            updated = connection.execute(
                "SELECT * FROM users WHERE id = ?", (user_id,)
            ).fetchone()
        user = self.public_user(updated)
        if user is None:
            raise RuntimeError("Updated account could not be loaded.")
        return user

    def update_own_account(self, user_id, payload):
        allowed = {"current_password", "email", "new_password"}
        if (
            not isinstance(payload, dict)
            or set(payload) - allowed
            or not payload.get("current_password")
        ):
            raise ServiceError("Enter your current password and valid account changes.")
        new_email = payload.get("email")
        new_password = payload.get("new_password")
        if new_email is None and new_password is None:
            raise ServiceError("Provide a new email address or password.")
        if new_email is not None:
            if not isinstance(new_email, str):
                raise ServiceError("Email address must be text.")
            new_email = new_email.strip().lower()
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", new_email):
                raise ServiceError("Enter a valid email address.")
        if new_password is not None and (
            not isinstance(new_password, str) or len(new_password) < 12
        ):
            raise ServiceError("New password must be at least 12 characters.")

        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM users WHERE id = ?", (user_id,)
            ).fetchone()
            if row is None or not row["active"]:
                raise ServiceError("Active account not found.", 404)
            if not check_password_hash(
                row["password_hash"], payload["current_password"]
            ):
                raise ServiceError("Current password is incorrect.", 401)
            try:
                connection.execute(
                    """
                    UPDATE users
                    SET email = COALESCE(?, email),
                        password_hash = COALESCE(?, password_hash),
                        session_version = session_version + 1
                    WHERE id = ?
                    """,
                    (
                        new_email,
                        generate_password_hash(new_password)
                        if new_password is not None
                        else None,
                        user_id,
                    ),
                )
            except sqlite3.IntegrityError as error:
                raise ServiceError(
                    "An account with that email already exists.", 409
                ) from error
            connection.execute(
                "DELETE FROM login_attempts WHERE email = ?",
                (row["email"].lower(),),
            )
            updated = connection.execute(
                "SELECT * FROM users WHERE id = ?", (user_id,)
            ).fetchone()
        user = self.public_user(updated)
        if user is None:
            raise RuntimeError("Updated account could not be loaded.")
        user["session_version"] = updated["session_version"]
        return user

    def reset_admin_password(self, email, password):
        normalized_email = str(email or "").strip().lower()
        if not isinstance(password, str) or len(password) < 12:
            raise ServiceError("Password must be at least 12 characters.")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT * FROM users
                WHERE email = ? COLLATE NOCASE AND role = 'admin'
                """,
                (normalized_email,),
            ).fetchone()
            if row is None:
                raise ServiceError("Administrator account not found.", 404)
            connection.execute(
                """
                UPDATE users
                SET password_hash = ?, session_version = session_version + 1
                WHERE id = ?
                """,
                (generate_password_hash(password), row["id"]),
            )
            connection.execute(
                "DELETE FROM login_attempts WHERE email = ?",
                (normalized_email,),
            )
        return self.public_user(row)

    def delete_user(self, user_id):
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT role, active FROM users WHERE id = ?", (user_id,)
            ).fetchone()
            if row is None:
                raise ServiceError("User not found.", 404)
            if row["role"] == "admin" and row["active"]:
                admins = connection.execute(
                    "SELECT COUNT(*) FROM users WHERE role = 'admin' AND active = 1"
                ).fetchone()[0]
                if admins <= 1:
                    raise ServiceError("Keep at least one active admin.", 409)
            connection.execute("DELETE FROM users WHERE id = ?", (user_id,))

    def validate_tms_connection(self):
        if not self.tms_api_key:
            raise ServiceError("Set TMS_API_KEY in the backend environment.", 503)
        response = self._tms_request("GET", "/v1/ndr?page=1&per_page=1")
        return {
            "connected": True,
            "mode": self.tms_mode,
            "sample_count": len(self._extract_records(response)),
        }

    def track_tms_shipment(self, awb):
        if self.tms_mode != "sandbox":
            raise ServiceError("Live shipment tracking requires TMS sandbox mode.", 409)
        response = self._tms_request(
            "GET", f"/v1/shipments/{quote(str(awb), safe='')}"
        )
        return {"source": "tms", "shipment": response}

    @staticmethod
    def normalize_phone(phone):
        digits = re.sub(r"\D", "", str(phone or ""))
        return digits[-10:] if len(digits) >= 10 else digits

    def set_messaging_consent(self, ndr_id, opted_in, source, recorded_by=None):
        _, event_status = self._raw_event(ndr_id)
        if not isinstance(opted_in, bool):
            raise ServiceError("opted_in must be a boolean.")
        if opted_in and source != "customer-confirmed":
            raise ServiceError(
                "Consent must be explicitly confirmed by the customer."
            )
        if opted_in and event_status == "opted_out":
            raise ServiceError(
                "A customer opt-out cannot be reversed without new customer consent.",
                409,
            )
        if not opted_in:
            source = (
                "customer-opted-out"
                if source == "customer-opted-out"
                else "operator-revoked"
            )
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO messaging_consents
                    (ndr_id, opted_in, source, recorded_by, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(ndr_id) DO UPDATE SET
                    opted_in = excluded.opted_in,
                    source = excluded.source,
                    recorded_by = excluded.recorded_by,
                    updated_at = excluded.updated_at
                """,
                (
                    ndr_id,
                    int(opted_in),
                    source,
                    recorded_by,
                    datetime.now(IST).isoformat(),
                ),
            )
        return {
            "ndr_id": ndr_id,
            "messaging_opt_in": opted_in,
            "recorded_by": recorded_by,
        }

    def messaging_consent(self, ndr_id):
        with self.connect() as connection:
            row = connection.execute(
                "SELECT opted_in FROM messaging_consents WHERE ndr_id = ?",
                (ndr_id,),
            ).fetchone()
        return bool(row and row["opted_in"])

    def _twilio_request(self, phone, text):
        if self.messaging_mode != "twilio":
            return {"status": "simulation"}
        if not (
            self.twilio_account_sid
            and self.twilio_auth_token
            and (self.twilio_from_number or self.twilio_messaging_service_sid)
        ):
            raise ServiceError("Twilio messaging credentials are not configured.", 503)
        phone_digits = re.sub(r"\D", "", str(phone or ""))
        to_number = (
            f"+{phone_digits}"
            if str(phone).startswith("+")
            else f"+91{phone_digits}"
            if len(phone_digits) == 10
            else f"+{phone_digits}"
            if len(phone_digits) == 12 and phone_digits.startswith("91")
            else ""
        )
        if not to_number:
            raise ServiceError(
                "Customer phone must include a country code or be a 10-digit Indian number."
            )
        fields = {"To": to_number, "Body": text}
        if self.twilio_channel == "whatsapp":
            if not self.twilio_whatsapp_content_sid:
                raise ServiceError(
                    "Configure an approved WhatsApp template Content SID before sending.",
                    503,
                )
            fields.pop("Body")
            fields["To"] = f"whatsapp:{to_number}"
            fields["ContentSid"] = self.twilio_whatsapp_content_sid
            fields["ContentVariables"] = json.dumps({"1": text})
        if self.twilio_messaging_service_sid:
            fields["MessagingServiceSid"] = self.twilio_messaging_service_sid
        else:
            from_number = self.twilio_from_number
            if self.twilio_channel == "whatsapp" and not from_number.startswith(
                "whatsapp:"
            ):
                from_number = f"whatsapp:{from_number}"
            fields["From"] = from_number
        if self.public_base_url:
            fields["StatusCallback"] = f"{self.public_base_url}/api/twilio/status"
        url = (
            "https://api.twilio.com/2010-04-01/Accounts/"
            f"{quote(self.twilio_account_sid, safe='')}/Messages.json"
        )
        auth = base64.b64encode(
            f"{self.twilio_account_sid}:{self.twilio_auth_token}".encode()
        ).decode()
        outbound = Request(
            url,
            data=urlencode(fields).encode(),
            headers={
                "Authorization": f"Basic {auth}",
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(outbound, timeout=15) as response:
                result = json.loads(response.read())
        except HTTPError as error:
            raise ServiceError(
                "Twilio rejected the message. Check provider credentials and recipient.",
                502,
            ) from error
        except (URLError, TimeoutError) as error:
            raise ServiceError("Twilio is temporarily unavailable.", 502) from error
        sid = result.get("sid") if isinstance(result, dict) else None
        if not sid:
            raise ServiceError("Twilio returned an invalid message response.", 502)
        return {"status": result.get("status", "queued"), "sid": sid}

    @staticmethod
    def verify_twilio_signature(auth_token, url, params, signature):
        if not auth_token or not signature:
            return False
        canonical = url + "".join(
            f"{key}{value}"
            for key in sorted(params)
            for value in sorted(params.getlist(key))
        )
        expected = base64.b64encode(
            hmac.new(
                auth_token.encode(), canonical.encode(), hashlib.sha1
            ).digest()
        ).decode()
        return hmac.compare_digest(expected, signature)

    def receive_twilio_message(self, phone, text, provider_sid):
        incoming_phone = self.normalize_phone(phone)
        matches = []
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT c.conversation_id, c.ndr_id, e.payload
                FROM conversations c
                JOIN ndr_events e ON e.ndr_id = c.ndr_id
                JOIN messaging_consents mc ON mc.ndr_id = c.ndr_id
                WHERE mc.opted_in = 1 AND c.opted_out = 0
                """
            ).fetchall()
            duplicate = connection.execute(
                "SELECT conversation_id FROM messages WHERE provider_sid = ?",
                (provider_sid,),
            ).fetchone()
        if duplicate:
            return self.get_conversation(duplicate["conversation_id"])
        for row in rows:
            customer = (json.loads(row["payload"]).get("customer") or {})
            if self.normalize_phone(customer.get("phone")) == incoming_phone:
                matches.append(row["conversation_id"])
        if not matches:
            raise ServiceError("No opted-in conversation matches this number.", 404)
        if len(matches) != 1:
            raise ServiceError("The sender matches multiple active conversations.", 409)
        return self.add_customer_message(
            matches[0],
            text,
            provider_sid=provider_sid,
            send_response=True,
        )

    def update_twilio_status(self, provider_sid, status):
        allowed_statuses = {
            "accepted",
            "queued",
            "sending",
            "sent",
            "delivered",
            "undelivered",
            "failed",
            "read",
            "canceled",
        }
        if status not in allowed_statuses:
            raise ServiceError("Unsupported Twilio message status.")
        with self.connect() as connection:
            result = connection.execute(
                """
                UPDATE messages SET delivery_status = ?
                WHERE provider_sid = ?
                """,
                (status, provider_sid),
            )
            if result.rowcount == 0:
                raise ServiceError("Twilio message not found.", 404)

    def retry_twilio_message(self, conversation_id, message_id):
        if self.messaging_mode != "twilio":
            raise ServiceError("Message retries require Twilio mode.", 409)
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT m.text, m.role, m.delivery_status, c.ndr_id,
                    c.opted_out, e.payload
                FROM messages m
                JOIN conversations c ON c.conversation_id = m.conversation_id
                JOIN ndr_events e ON e.ndr_id = c.ndr_id
                WHERE m.message_id = ? AND c.conversation_id = ?
                """,
                (message_id, conversation_id),
            ).fetchone()
        if row is None:
            raise ServiceError("Message not found.", 404)
        if row["role"] not in {"assistant", "agent"}:
            raise ServiceError("Only outbound messages can be retried.", 400)
        if row["opted_out"] or not self.messaging_consent(row["ndr_id"]):
            raise ServiceError(
                "Customer messaging consent is required before retrying.",
                409,
            )
        if row["delivery_status"] not in {"failed", "undelivered"}:
            raise ServiceError("Only failed or undelivered messages can be retried.", 409)
        customer = (json.loads(row["payload"]).get("customer") or {})
        result = self._twilio_request(customer.get("phone"), row["text"])
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE messages SET provider_sid = ?, delivery_status = ?
                WHERE message_id = ?
                """,
                (result.get("sid"), result["status"], message_id),
            )
        return {
            "message_id": message_id,
            "delivery_status": result["status"],
        }

    def get_metrics(self):
        with self.connect() as connection:
            conversation_counts = {
                row["status"]: row["total"]
                for row in connection.execute(
                    "SELECT status, COUNT(*) AS total FROM conversations GROUP BY status"
                ).fetchall()
            }
            reattempt_counts = {
                row["status"]: row["total"]
                for row in connection.execute(
                    "SELECT status, COUNT(*) AS total FROM reattempts GROUP BY status"
                ).fetchall()
            }
            if self.tms_mode == "demo":
                event_counts = {
                    row["status"]: row["total"]
                    for row in connection.execute(
                        "SELECT status, COUNT(*) AS total FROM ndr_events GROUP BY status"
                    ).fetchall()
                }
                event_total = connection.execute(
                    "SELECT COUNT(*) FROM ndr_events"
                ).fetchone()[0]
                open_events = event_counts.get("open", 0)
                opted_out = event_counts.get("opted_out", 0)
            else:
                event_total = None
                open_events = None
                opted_out = None
        recovered = reattempt_counts.get("confirmed", 0) + reattempt_counts.get("demo", 0)
        return {
            "total_events": event_total,
            "open_events": open_events,
            "scheduled": recovered,
            "pending_reattempts": reattempt_counts.get("pending", 0),
            "opted_out": opted_out,
            "awaiting_customer": conversation_counts.get("awaiting_customer", 0),
            "agent_takeover": conversation_counts.get("agent_takeover", 0),
            "recovery_rate": round(recovered / event_total * 100, 1) if event_total else 0,
            "mode": self.tms_mode,
        }

    def get_tms_event_by_awb(self, awb, api_key):
        response = self._tms_request(
            "GET",
            f"/v1/ndr?{urlencode({'awb': awb})}",
            api_key=api_key,
        )
        records = self._extract_records(response)
        record = next((item for item in records if item.get("awb") == awb), None)
        if record is None:
            raise ServiceError("No NDR event was found for that AWB.", 404)
        self._store_remote_records([record])
        return record

    def create_eval_conversation(self, awb, api_key):
        record = self.get_tms_event_by_awb(awb, api_key)
        return self.start_conversation(record["ndr_id"])
