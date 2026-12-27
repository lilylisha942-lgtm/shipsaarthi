
import os
import io
import secrets
import sys
from getpass import getpass
from functools import wraps
from pathlib import Path

import pandas as pd
from flask import Flask, g, jsonify, request, session
from flask_cors import CORS

from ndr_service import NDRService, ServiceError
from shipment_intelligence import analyze_shipments


BASE_DIR = Path(__file__).resolve().parent


def _escape_spreadsheet_formula(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return f"'{value}"
    return value


def _write_spreadsheet_safe_csv(dataframe, output):
    safe_dataframe = dataframe.copy()
    for column in safe_dataframe.columns:
        safe_dataframe[column] = safe_dataframe[column].map(
            _escape_spreadsheet_formula
        )
    safe_dataframe.to_csv(output, index=False)


def create_app(test_config=None):
    app = Flask(__name__)

    app.config.from_mapping(
        DATABASE=os.environ.get(
            "SHIPSAARTHI_DATABASE",
            str(BASE_DIR / "shipsaarthi.sqlite3"),
        ),
        SEED_FILE=os.environ.get(
            "SHIPSAARTHI_NDR_SEED",
            str(BASE_DIR / "ndr_events.example.json"),
        ),
        TMS_MODE=os.environ.get(
            "SHIPSAARTHI_TMS_MODE", "demo"
        ).lower(),
        TMS_BASE_URL=os.environ.get(
            "SHIPSAARTHI_TMS_URL",
            "https://d2fx6o52qv8n2b.cloudfront.net",
        ),
        TMS_API_KEY=os.environ.get("TMS_API_KEY", ""),
        MESSAGING_MODE=os.environ.get(
            "SHIPSAARTHI_MESSAGING_MODE", "simulation"
        ).lower(),
        TWILIO_ACCOUNT_SID=os.environ.get("TWILIO_ACCOUNT_SID", ""),
        TWILIO_AUTH_TOKEN=os.environ.get("TWILIO_AUTH_TOKEN", ""),
        TWILIO_FROM_NUMBER=os.environ.get("TWILIO_FROM_NUMBER", ""),
        TWILIO_CHANNEL=os.environ.get("TWILIO_CHANNEL", "sms").lower(),
        TWILIO_WHATSAPP_CONTENT_SID=os.environ.get(
            "TWILIO_WHATSAPP_CONTENT_SID", ""
        ),
        TWILIO_MESSAGING_SERVICE_SID=os.environ.get(
            "TWILIO_MESSAGING_SERVICE_SID", ""
        ),
        PUBLIC_BASE_URL=os.environ.get("SHIPSAARTHI_PUBLIC_BASE_URL", ""),
        ADMIN_EMAIL=os.environ.get("SHIPSAARTHI_ADMIN_EMAIL", ""),
        ADMIN_PASSWORD=os.environ.get("SHIPSAARTHI_ADMIN_PASSWORD", ""),
        SECRET_KEY=os.environ.get(
            "SHIPSAARTHI_SECRET_KEY", secrets.token_urlsafe(48)
        ),
        SESSION_COOKIE_SECURE=os.environ.get(
            "SHIPSAARTHI_COOKIE_SECURE", "true"
        ).lower() == "true",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        REQUIRE_SECRET_KEY=os.environ.get(
            "SHIPSAARTHI_REQUIRE_SECRET_KEY", "false"
        ).lower() == "true",
        MAX_CONTENT_LENGTH=5 * 1024 * 1024,
        SHIPMENT_FILE=os.environ.get(
            "SHIPSAARTHI_SHIPMENT_FILE",
            str(BASE_DIR / "sample_shipments.csv"),
        ),
        UPLOAD_DIR=os.environ.get(
            "SHIPSAARTHI_UPLOAD_DIR", str(BASE_DIR)
        ),
    )

    if test_config:
        app.config.update(test_config)

    if (
        not os.environ.get("SHIPSAARTHI_SHIPMENT_FILE")
        and not (test_config and "SHIPMENT_FILE" in test_config)
    ):
        persisted_upload = (
            Path(app.config["UPLOAD_DIR"]) / "uploaded_shipments.csv"
        )
        if persisted_upload.is_file():
            app.config["SHIPMENT_FILE"] = str(persisted_upload)

    if app.config["REQUIRE_SECRET_KEY"] and (
        len(app.config["SECRET_KEY"]) < 32
        or app.config["SECRET_KEY"].startswith("replace-with-")
    ):
        raise RuntimeError(
            "Configure a random SHIPSAARTHI_SECRET_KEY of at least 32 characters."
        )

    if app.config["TMS_MODE"] not in {"demo", "sandbox"}:
        raise RuntimeError(
            "SHIPSAARTHI_TMS_MODE must be 'demo' or 'sandbox'."
        )
    if app.config["MESSAGING_MODE"] not in {"simulation", "twilio"}:
        raise RuntimeError(
            "SHIPSAARTHI_MESSAGING_MODE must be 'simulation' or 'twilio'."
        )
    if app.config["TWILIO_CHANNEL"] not in {"sms", "whatsapp"}:
        raise RuntimeError("TWILIO_CHANNEL must be 'sms' or 'whatsapp'.")
    if app.config["MESSAGING_MODE"] == "twilio" and not (
        app.config["TWILIO_ACCOUNT_SID"]
        and app.config["TWILIO_AUTH_TOKEN"]
        and (
            app.config["TWILIO_FROM_NUMBER"]
            or app.config["TWILIO_MESSAGING_SERVICE_SID"]
        )
        and app.config["PUBLIC_BASE_URL"].startswith("https://")
        and (
            app.config["TWILIO_CHANNEL"] != "whatsapp"
            or app.config["TWILIO_WHATSAPP_CONTENT_SID"]
        )
    ):
        raise RuntimeError(
            "Twilio mode requires account credentials, a sender, and an HTTPS public URL."
        )

    CORS(
        app,
        resources={
            r"/api/*": {
                "origins": [
                    "http://localhost:3000",
                    "http://127.0.0.1:3000",
                ]
            }
        },
    )

    service = NDRService(app.config)
    app.extensions["ndr_service"] = service

    def require_admin(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            if g.current_user["role"] != "admin":
                return jsonify({"error": "Administrator access required."}), 403
            return function(*args, **kwargs)
        return wrapped

    @app.before_request
    def authenticate_api_request():
        if not request.path.startswith("/api/"):
            return None
        public_endpoints = {
            "/api/health",
            "/api/auth/status",
            "/api/auth/setup",
            "/api/auth/login",
            "/api/auth/me",
            "/api/twilio/webhook",
            "/api/twilio/status",
        }
        if app.config.get("TESTING"):
            g.current_user = {"id": 1, "email": "test", "role": "admin"}
            return None
        if request.path not in public_endpoints:
            user_id = session.get("user_id")
            user = service.get_user(user_id) if user_id else None
            if (
                not user
                or not user["active"]
                or session.get("session_version") != user["session_version"]
            ):
                session.clear()
                return jsonify({"error": "Authentication required."}), 401
            g.current_user = user
            if request.method not in {"GET", "HEAD", "OPTIONS"}:
                expected = session.get("csrf_token")
                provided = request.headers.get("X-CSRF-Token", "")
                if not expected or not secrets.compare_digest(expected, provided):
                    return jsonify({"error": "Invalid or missing CSRF token."}), 403
        elif request.path == "/api/auth/me":
            user_id = session.get("user_id")
            user = service.get_user(user_id) if user_id else None
            if (
                user
                and user["active"]
                and session.get("session_version") == user["session_version"]
            ):
                g.current_user = user
            else:
                session.clear()
        return None

    @app.errorhandler(ServiceError)
    def handle_service_error(error):
        return jsonify({"error": str(error)}), error.status_code

    @app.errorhandler(413)
    def handle_request_too_large(error):
        app.logger.warning("Request exceeded the configured size limit: %s", error)
        return jsonify({
            "error": "Request body exceeds the 5 MB limit."
        }), 413

    @app.errorhandler(Exception)
    def handle_unexpected_error(error):
        app.logger.exception(
            "Unexpected API error: %s", error
        )
        return jsonify({
            "error": "Internal server error."
        }), 500

    def get_json_payload():
        payload = request.get_json(silent=True)

        if not isinstance(payload, dict):
            raise ServiceError(
                "Request body must be a JSON object."
            )

        return payload

    def positive_query_int(name, default, maximum):
        raw_value = request.args.get(name, str(default))

        try:
            value = int(raw_value)
        except (TypeError, ValueError) as error:
            raise ServiceError(
                f"{name} must be an integer."
            ) from error

        if value < 1:
            raise ServiceError(
                f"{name} must be positive."
            )

        return min(value, maximum)

    @app.get("/")
    def home():
        return jsonify({
            "project": "ShipSaarthi NDR Rescue",
            "status": "running",
        })

    @app.get("/api/health")
    def health():
        return jsonify({
            "status": "ok",
            "service": "ShipSaarthi AI API",
            "mode": service.tms_mode,
            "messaging_mode": service.messaging_mode,
        })

    @app.get("/api/auth/status")
    def auth_status():
        return jsonify({
            "setup_required": service.user_count() == 0,
            "authenticated": bool(session.get("user_id")),
        })

    @app.get("/api/auth/me")
    def auth_me():
        user = getattr(g, "current_user", None)
        if not user:
            return jsonify({"authenticated": False})
        return jsonify({
            "authenticated": True,
            "user": {
                "id": user["id"],
                "email": user["email"],
                "role": user["role"],
                "active": user["active"],
            },
            "csrf_token": session.get("csrf_token"),
        })

    @app.post("/api/auth/setup")
    def auth_setup():
        payload = get_json_payload()
        user = service.create_first_admin(
            payload.get("email"), payload.get("password")
        )
        authenticated_user = service.get_user(user["id"])
        if authenticated_user is None:
            raise RuntimeError("Created administrator account could not be loaded.")
        session.clear()
        session["user_id"] = user["id"]
        session["session_version"] = authenticated_user["session_version"]
        session["csrf_token"] = secrets.token_urlsafe(32)
        return jsonify({
            "authenticated": True,
            "user": user,
            "csrf_token": session["csrf_token"],
        }), 201

    @app.post("/api/auth/login")
    def auth_login():
        payload = get_json_payload()
        locked_for = service.login_lock_remaining(payload.get("email"))
        if locked_for:
            return jsonify({
                "error": "Too many failed sign-in attempts. Try again later."
            }), 429, {"Retry-After": str(locked_for)}
        user = service.authenticate_user(
            payload.get("email"), payload.get("password")
        )
        if not user:
            service.record_login_failure(payload.get("email"))
            return jsonify({"error": "Email or password is incorrect."}), 401
        service.clear_login_failures(payload.get("email"))
        session.clear()
        session["user_id"] = user["id"]
        session["session_version"] = user["session_version"]
        session["csrf_token"] = secrets.token_urlsafe(32)
        return jsonify({
            "authenticated": True,
            "user": user,
            "csrf_token": session["csrf_token"],
        })

    @app.post("/api/auth/logout")
    def auth_logout():
        session.clear()
        return jsonify({"authenticated": False})

    @app.patch("/api/auth/account")
    def update_own_account():
        user = service.update_own_account(
            g.current_user["id"], get_json_payload()
        )
        session.clear()
        session["user_id"] = user["id"]
        session["session_version"] = user["session_version"]
        session["csrf_token"] = secrets.token_urlsafe(32)
        return jsonify({
            "user": {
                "id": user["id"],
                "email": user["email"],
                "role": user["role"],
                "active": user["active"],
            },
            "csrf_token": session["csrf_token"],
        })

    @app.get("/api/users")
    @require_admin
    def list_users():
        return jsonify({"users": service.list_users()})

    @app.post("/api/users")
    @require_admin
    def create_user():
        payload = get_json_payload()
        user = service.add_user(
            payload.get("email"),
            payload.get("password"),
            payload.get("role"),
        )
        return jsonify({"user": user}), 201

    @app.patch("/api/users/<int:user_id>")
    @require_admin
    def update_user(user_id):
        payload = get_json_payload()
        if user_id == g.current_user["id"] and (
            "role" in payload or "active" in payload
        ):
            raise ServiceError(
                "You cannot change your own role or active status.",
                409,
            )
        return jsonify({"user": service.update_user(user_id, payload)})

    @app.delete("/api/users/<int:user_id>")
    @require_admin
    def delete_user(user_id):
        if user_id == g.current_user["id"]:
            raise ServiceError("You cannot delete your own account.", 409)
        service.delete_user(user_id)
        return jsonify({"deleted": True})

    @app.post("/api/tms/validate")
    @require_admin
    def validate_tms():
        return jsonify(service.validate_tms_connection())

    @app.post("/api/ndr/<ndr_id>/consent")
    def record_messaging_consent(ndr_id):
        payload = get_json_payload()
        return jsonify(service.set_messaging_consent(
            ndr_id,
            payload.get("opted_in"),
            payload.get("source"),
            g.current_user["id"],
        ))

    @app.post("/api/twilio/webhook")
    def twilio_webhook():
        signature = request.headers.get("X-Twilio-Signature", "")
        webhook_url = f"{app.config['PUBLIC_BASE_URL'].rstrip('/')}/api/twilio/webhook"
        if not service.verify_twilio_signature(
            app.config["TWILIO_AUTH_TOKEN"],
            webhook_url,
            request.form,
            signature,
        ):
            return jsonify({"error": "Invalid Twilio signature."}), 403
        service.receive_twilio_message(
            request.form.get("From", ""),
            request.form.get("Body", ""),
            request.form.get("MessageSid", ""),
        )
        return app.response_class(
            "<Response></Response>",
            status=200,
            mimetype="application/xml",
        )

    @app.post("/api/twilio/status")
    def twilio_status():
        signature = request.headers.get("X-Twilio-Signature", "")
        webhook_url = f"{app.config['PUBLIC_BASE_URL'].rstrip('/')}/api/twilio/status"
        if not service.verify_twilio_signature(
            app.config["TWILIO_AUTH_TOKEN"],
            webhook_url,
            request.form,
            signature,
        ):
            return jsonify({"error": "Invalid Twilio signature."}), 403
        service.update_twilio_status(
            request.form.get("MessageSid", ""),
            request.form.get("MessageStatus", ""),
        )
        return "", 204

    # Shipment Intelligence
    @app.get("/api/intelligence")
    def shipment_intelligence():
        shipment_file = app.config["SHIPMENT_FILE"]

        if not os.path.exists(shipment_file):
            return jsonify({
                "error": "Shipment dataset not found."
            }), 404

        try:
            if Path(shipment_file).suffix.lower() == ".xlsx":
                df = pd.read_excel(shipment_file)
            else:
                df = pd.read_csv(shipment_file)

            if df.empty:
                return jsonify({
                    "error": "Shipment dataset is empty."
                }), 400

            result = analyze_shipments(df)
            return jsonify(result)

        except Exception:
            app.logger.exception(
                "Shipment intelligence analysis failed"
            )
            return jsonify({
                "error": "Unable to analyze shipment data."
            }), 500

    # Upload CSV and Excel shipment files
    @app.post("/api/upload-shipments")
    def upload_shipments():
        if "file" not in request.files:
            return jsonify({
                "error": "Please select a shipment file."
            }), 400

        uploaded_file = request.files["file"]

        if not uploaded_file.filename:
            return jsonify({
                "error": "No file selected."
            }), 400

        extension = Path(
            uploaded_file.filename
        ).suffix.lower()

        if extension not in {".csv", ".xlsx"}:
            return jsonify({
                "error": "Only CSV and XLSX files are supported."
            }), 400

        try:
            # Read the uploaded file into a pandas-compatible buffer
            file_bytes = uploaded_file.read()
            file_buffer = io.BytesIO(file_bytes)

            if extension == ".csv":
                df = pd.read_csv(file_buffer)
            else:
                df = pd.read_excel(
                    file_buffer,
                    engine="openpyxl",
                )

            if df.empty:
                return jsonify({
                    "error": "The uploaded file contains no shipment data."
                }), 400

            # Analyze before replacing the active dataset
            result = analyze_shipments(df)

            # Save uploaded data
            upload_dir = Path(app.config["UPLOAD_DIR"])
            upload_dir.mkdir(parents=True, exist_ok=True)
            uploaded_path = upload_dir / "uploaded_shipments.csv"
            df.to_csv(uploaded_path, index=False)

            # Switch active intelligence dataset
            app.config["SHIPMENT_FILE"] = str(uploaded_path)

            return jsonify({
                "message": "Shipment file uploaded successfully.",
                **result,
            }), 200

        except Exception:
            app.logger.exception("Shipment upload failed")
            return jsonify({
                "error": (
                    "Unable to process this file. "
                    "Check its columns and format."
                )
            }), 400

    @app.get("/api/metrics")
    def metrics():
        return jsonify(service.get_metrics())

    @app.get("/api/shipments")
    def shipments():
        shipment_file = app.config["SHIPMENT_FILE"]
        if not os.path.exists(shipment_file):
            raise ServiceError("Shipment dataset not found.", 404)

        try:
            df = (
                pd.read_excel(shipment_file)
                if Path(shipment_file).suffix.lower() == ".xlsx"
                else pd.read_csv(shipment_file)
            )
        except Exception as error:
            raise ServiceError("Unable to read shipment data.", 400) from error

        search = request.args.get("search", "").strip().casefold()
        status_filter = request.args.get("status", "all").strip().casefold()
        page = positive_query_int("page", 1, 1000000)
        per_page = positive_query_int("per_page", 25, 100)

        records = (
            df.astype(object)
            .where(pd.notna(df), None)
            .to_dict(orient="records")
        )
        if search:
            records = [
                row for row in records
                if search in " ".join(str(value or "") for value in row.values()).casefold()
            ]
        if status_filter != "all":
            records = [
                row for row in records
                if str(row.get("status") or "").casefold() == status_filter
            ]

        start = (page - 1) * per_page
        return jsonify({
            "shipments": records[start:start + per_page],
            "page": page,
            "per_page": per_page,
            "total": len(records),
            "next_page": page + 1 if start + per_page < len(records) else None,
        })

    @app.get("/api/shipments/<path:shipment_id>/track")
    def track_shipment(shipment_id):
        if service.tms_mode == "sandbox":
            return jsonify(service.track_tms_shipment(shipment_id))

        shipment_file = app.config["SHIPMENT_FILE"]
        if not os.path.exists(shipment_file):
            raise ServiceError("Shipment dataset not found.", 404)
        df = (
            pd.read_excel(shipment_file)
            if Path(shipment_file).suffix.lower() == ".xlsx"
            else pd.read_csv(shipment_file)
        )
        if "shipment_id" not in df.columns:
            raise ServiceError("Shipment dataset has no shipment_id column.", 400)
        matches = df[
            df["shipment_id"].fillna("").astype(str) == str(shipment_id)
        ]
        if matches.empty:
            raise ServiceError("Shipment not found in the active dataset.", 404)
        shipment = matches.iloc[0].astype(object)
        record = shipment.where(pd.notna(shipment), None).to_dict()
        return jsonify({
            "source": "dataset",
            "shipment": record,
            "timeline": [],
        })

    @app.get("/api/analytics")
    def analytics():
        shipment_file = app.config["SHIPMENT_FILE"]
        if not os.path.exists(shipment_file):
            raise ServiceError("Shipment dataset not found.", 404)

        df = (
            pd.read_excel(shipment_file)
            if Path(shipment_file).suffix.lower() == ".xlsx"
            else pd.read_csv(shipment_file)
        )
        intelligence = analyze_shipments(df)
        ndr_metrics = service.get_metrics()

        statuses = {}
        if "status" in df.columns:
            statuses = (
                df["status"].fillna("Unknown").astype(str).str.title()
                .value_counts().to_dict()
            )

        monthly_trend = []
        if {"status", "actual_delivery", "expected_delivery"}.issubset(df.columns):
            delivered = df[
                df["status"].fillna("").astype(str).str.casefold() == "delivered"
            ].copy()
            delivered["actual_delivery"] = pd.to_datetime(
                delivered["actual_delivery"], errors="coerce"
            )
            delivered["expected_delivery"] = pd.to_datetime(
                delivered["expected_delivery"], errors="coerce"
            )
            delivered = delivered[delivered["actual_delivery"].notna()]
            delivered["month"] = delivered["actual_delivery"].dt.strftime("%Y-%m")
            delivered["on_time"] = (
                delivered["expected_delivery"].notna()
                & (delivered["actual_delivery"] <= delivered["expected_delivery"])
            )
            for month, group in delivered.groupby("month", sort=True):
                monthly_trend.append({
                    "month": month,
                    "delivered": int(len(group)),
                    "on_time": int(group["on_time"].sum()),
                    "late": int((~group["on_time"]).sum()),
                })

        return jsonify({
            "shipment": intelligence,
            "ndr": ndr_metrics,
            "status_breakdown": [
                {"status": name, "count": count}
                for name, count in statuses.items()
            ],
            "risk_breakdown": [
                {"level": level, "count": sum(
                    1 for item in intelligence.get("risk_predictions", [])
                    if item.get("risk_level") == level
                )}
                for level in ("High", "Medium", "Low")
            ],
            "monthly_delivery_trend": monthly_trend,
        })

    @app.get("/api/settings")
    def get_settings():
        return jsonify({"settings": service.get_settings()})

    @app.patch("/api/settings")
    def update_settings():
        return jsonify({
            "settings": service.update_settings(get_json_payload())
        })

    @app.get("/api/reports/shipments.csv")
    def shipment_report():
        shipment_file = app.config["SHIPMENT_FILE"]
        if not os.path.exists(shipment_file):
            raise ServiceError("Shipment dataset not found.", 404)
        df = (
            pd.read_excel(shipment_file)
            if Path(shipment_file).suffix.lower() == ".xlsx"
            else pd.read_csv(shipment_file)
        )
        output = io.StringIO()
        _write_spreadsheet_safe_csv(df, output)
        return app.response_class(
            output.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=shipments.csv"},
        )

    @app.get("/api/ndr")
    def list_ndr_events():
        status = request.args.get("status", "open")

        if status not in {"open", "closed", "all"}:
            raise ServiceError(
                "status must be open, closed, or all."
            )

        page = positive_query_int("page", 1, 1000000)
        per_page = positive_query_int("per_page", 25, 100)

        result = service.list_events(
            status,
            page,
            per_page,
            request.args.get("search", "").strip(),
        )

        return jsonify(result)

    @app.get("/api/ndr/<ndr_id>")
    def get_ndr_event(ndr_id):
        return jsonify({
            "event": service.get_event(ndr_id)
        })

    @app.post("/api/ndr/<ndr_id>/conversation")
    def create_conversation(ndr_id):
        return jsonify(
            service.start_conversation(ndr_id)
        ), 201


    @app.get("/api/conversations")
    def list_conversations():
        return jsonify({
            "conversations": service.list_conversations()
        })

    @app.get("/api/conversations/<conversation_id>")
    def get_conversation(conversation_id):
        return jsonify(
            service.get_conversation(conversation_id)
        )

    @app.post("/api/conversations/<conversation_id>/messages")
    def customer_message(conversation_id):
        payload = get_json_payload()
        text = payload.get("text")

        if not isinstance(text, str):
            raise ServiceError("text must be a string.")

        return jsonify(
            service.add_customer_message(
                conversation_id, text
            )
        )

    @app.post("/api/conversations/<conversation_id>/takeover")
    def takeover_conversation(conversation_id):
        return jsonify(
            service.take_over(conversation_id)
        )

    @app.post("/api/conversations/<conversation_id>/agent-messages")
    def agent_message(conversation_id):
        payload = get_json_payload()
        text = payload.get("text")

        if not isinstance(text, str):
            raise ServiceError("text must be a string.")

        return jsonify(
            service.add_agent_message(
                conversation_id, text
            )
        )

    @app.post(
        "/api/conversations/<conversation_id>/messages/<int:message_id>/retry"
    )
    def retry_outbound_message(conversation_id, message_id):
        return jsonify(
            service.retry_twilio_message(conversation_id, message_id)
        )

    @app.post("/api/ndr/<ndr_id>/reattempt")
    def schedule_reattempt(ndr_id):
        payload = get_json_payload()
        delivery_date = payload.get("date")
        slot = payload.get("slot")

        return jsonify(
            service.schedule_reattempt(
                ndr_id,
                delivery_date,
                slot,
            )
        )

    @app.post("/api/ndr/<ndr_id>/address")
    def request_address_update(ndr_id):
        return jsonify(
            service.request_action(
                ndr_id,
                "address",
                get_json_payload(),
            )
        )

    @app.post("/api/ndr/<ndr_id>/payment-mode")
    def request_payment_update(ndr_id):
        return jsonify(
            service.request_action(
                ndr_id,
                "payment-mode",
                get_json_payload(),
            )
        )

    @app.post("/api/ndr/<ndr_id>/opt-out")
    def opt_out(ndr_id):
        return jsonify(
            service.request_action(
                ndr_id,
                "opt-out",
                get_json_payload(),
            )
        )

    @app.post("/api/eval/conversations")
    def start_eval_conversation():
        payload = get_json_payload()
        awb = payload.get("awb")
        tms_api_key = payload.get("tms_api_key")

        if not isinstance(awb, str) or not awb.strip():
            raise ServiceError("awb is required.")

        if (
            not isinstance(tms_api_key, str)
            or not tms_api_key.strip()
        ):
            raise ServiceError(
                "awb and tms_api_key are required."
            )

        conversation = service.create_eval_conversation(
            awb.strip(),
            tms_api_key.strip(),
        )

        first_message = next(
            message["text"]
            for message in conversation["messages"]
            if message["role"] == "assistant"
        )

        return jsonify({
            "conversation_id": conversation["conversation_id"],
            "messages": [{"text": first_message}],
        })

    @app.post(
        "/api/eval/conversations/<conversation_id>/messages"
    )
    def eval_customer_message(conversation_id):
        payload = get_json_payload()
        text = payload.get("text")

        if not isinstance(text, str):
            raise ServiceError("text must be a string.")

        conversation = service.add_customer_message(
            conversation_id,
            text,
        )

        last_customer_index = max(
            (
                index
                for index, message in enumerate(
                    conversation["messages"]
                )
                if message["role"] == "customer"
            ),
            default=-1,
        )

        assistant_reply = next(
            (
                message["text"]
                for message in reversed(
                    conversation["messages"][
                        last_customer_index + 1:
                    ]
                )
                if message["role"] == "assistant"
            ),
            None,
        )

        return jsonify({
            "conversation_id": conversation_id,
            "messages": (
                [{"text": assistant_reply}]
                if assistant_reply else []
            ),
        })

    return app


app = create_app()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "reset-admin":
        email = sys.argv[2]
        password = getpass("New admin password (12+ characters): ")
        confirmation = getpass("Confirm new admin password: ")
        if password != confirmation:
            raise SystemExit("Passwords do not match; no changes were made.")
        try:
            user = app.extensions["ndr_service"].reset_admin_password(
                email, password
            )
        except ServiceError as error:
            raise SystemExit(str(error)) from error
        print(f"Password reset for {user['email']}.")
    else:
        app.run(
            host="127.0.0.1",
            port=5002,
            debug=False,
        )
