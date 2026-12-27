import csv
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from app import create_app


class PlatformFeatureTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary_directory.name)
        seed = self.path / "ndr_events.json"
        seed.write_text(
            json.dumps([
                {
                    "ndr_id": "NDR-1",
                    "awb": "AWB-1",
                    "customer": {"name": "Customer", "phone": "9000000000"},
                    "address": {"city": "Pune"},
                }
            ]),
            encoding="utf-8",
        )
        self.shipments_file = self.path / "shipments.csv"
        self.shipments_file.write_text(
            "shipment_id,origin,destination,status,expected_delivery,actual_delivery\n"
            "S-1,Delhi,Mumbai,Delivered,2026-12-01,2026-12-01\n"
            "S-2,Pune,Chennai,Delayed,2026-12-04,\n",
            encoding="utf-8",
        )
        self.app = create_app({
            "TESTING": False,
            "SECRET_KEY": "a" * 48,
            "DATABASE": str(self.path / "test.sqlite3"),
            "SEED_FILE": str(seed),
            "SHIPMENT_FILE": str(self.shipments_file),
            "TMS_MODE": "demo",
            "TMS_BASE_URL": "https://example.invalid",
            "TMS_API_KEY": "",
            "MESSAGING_MODE": "simulation",
        })
        self.client = self.app.test_client()

    def tearDown(self):
        self.temporary_directory.cleanup()

    def sign_in_as_admin(self):
        response = self.client.post(
            "/api/auth/setup",
            json={
                "email": "admin@example.com",
                "password": "a-long-test-password",
            },
        )
        self.assertEqual(response.status_code, 201)
        return response.get_json()["csrf_token"]

    def test_session_requires_csrf_and_enforces_admin_role(self):
        csrf_token = self.sign_in_as_admin()
        self.assertEqual(self.client.get("/api/metrics").status_code, 200)
        self.assertEqual(
            self.client.patch("/api/settings", json={"timezone": "UTC"}).status_code,
            403,
        )
        headers = {"X-CSRF-Token": csrf_token}
        updated = self.client.patch(
            "/api/settings",
            json={"timezone": "UTC"},
            headers=headers,
        )
        self.assertEqual(updated.status_code, 200)

        operator = self.client.post(
            "/api/users",
            json={
                "email": "operator@example.com",
                "password": "another-long-password",
                "role": "operator",
            },
            headers=headers,
        )
        self.assertEqual(operator.status_code, 201)

        operator_client = self.app.test_client()
        login = operator_client.post(
            "/api/auth/login",
            json={
                "email": "operator@example.com",
                "password": "another-long-password",
            },
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(operator_client.get("/api/users").status_code, 403)

    def test_shipment_filters_tracking_and_monthly_report_data(self):
        csrf_token = self.sign_in_as_admin()
        headers = {"X-CSRF-Token": csrf_token}

        all_shipments = self.client.get("/api/shipments")
        self.assertEqual(all_shipments.status_code, 200)
        self.assertNotIn("NaN", all_shipments.get_data(as_text=True))
        self.assertIsNone(
            all_shipments.get_json()["shipments"][1]["actual_delivery"]
        )

        filtered = self.client.get("/api/shipments?status=delayed")
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.get_json()["total"], 1)
        self.assertEqual(filtered.get_json()["shipments"][0]["shipment_id"], "S-2")

        tracking = self.client.get("/api/shipments/S-1/track")
        self.assertEqual(tracking.status_code, 200)
        self.assertEqual(tracking.get_json()["source"], "dataset")

        delayed_tracking = self.client.get("/api/shipments/S-2/track")
        self.assertEqual(delayed_tracking.status_code, 200)
        self.assertNotIn("NaN", delayed_tracking.get_data(as_text=True))
        self.assertIsNone(
            delayed_tracking.get_json()["shipment"]["actual_delivery"]
        )

        analytics = self.client.get("/api/analytics").get_json()
        self.assertEqual(
            analytics["monthly_delivery_trend"],
            [{"month": "2026-12", "delivered": 1, "on_time": 1, "late": 0}],
        )

        report = self.client.get("/api/reports/shipments.csv")
        self.assertEqual(report.status_code, 200)
        self.assertIn("shipment_id,origin", report.get_data(as_text=True))

    def test_shipment_csv_export_escapes_formula_cells(self):
        self.sign_in_as_admin()
        unsafe_shipments = self.path / "unsafe_shipments.csv"
        pd.DataFrame([
            {
                "shipment_id": "=1+1",
                "origin": " \t=1+1",
                "destination": "+1+1",
                "status": "@SUM(A1:A2)",
                "quantity": -10,
            }
        ]).to_csv(unsafe_shipments, index=False)
        self.app.config["SHIPMENT_FILE"] = str(unsafe_shipments)

        response = self.client.get("/api/reports/shipments.csv")
        self.assertEqual(response.status_code, 200)
        row = next(csv.DictReader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(row["shipment_id"], "'=1+1")
        self.assertEqual(row["origin"], "' \t=1+1")
        self.assertEqual(row["destination"], "'+1+1")
        self.assertEqual(row["status"], "'@SUM(A1:A2)")
        self.assertEqual(row["quantity"], "-10")

    def test_session_cookie_is_secure_by_default(self):
        config = {
            "TESTING": True,
            "SECRET_KEY": "a" * 48,
            "DATABASE": str(self.path / "secure-cookie.sqlite3"),
            "SEED_FILE": str(self.path / "ndr_events.json"),
            "SHIPMENT_FILE": str(self.shipments_file),
            "TMS_MODE": "demo",
            "TMS_BASE_URL": "https://example.invalid",
            "MESSAGING_MODE": "simulation",
        }
        with patch.dict(os.environ):
            os.environ.pop("SHIPSAARTHI_COOKIE_SECURE", None)
            secure_app = create_app(config)

        self.assertTrue(secure_app.config["SESSION_COOKIE_SECURE"])

    def test_admin_can_validate_tms_read_connection(self):
        csrf_token = self.sign_in_as_admin()
        service = self.app.extensions["ndr_service"]
        service.tms_api_key = "test-only-key"
        calls = []

        def fake_tms_request(method, path):
            calls.append((method, path))
            return {"events": [{"ndr_id": "NDR-REMOTE", "awb": "AWB-REMOTE"}]}

        service._tms_request = fake_tms_request
        response = self.client.post(
            "/api/tms/validate",
            json={},
            headers={"X-CSRF-Token": csrf_token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["connected"])
        self.assertEqual(calls, [("GET", "/v1/ndr?page=1&per_page=1")])

    def test_sandbox_address_update_checks_pin_serviceability(self):
        csrf_token = self.sign_in_as_admin()
        service = self.app.extensions["ndr_service"]
        service.tms_mode = "sandbox"
        pin_serviceable = False
        calls = []

        def fake_tms_request(method, path, payload=None, **kwargs):
            calls.append((method, path))
            if method == "GET":
                return {"valid": True, "serviceable": pin_serviceable}
            return {}

        service._tms_request = fake_tms_request
        request_data = {
            "line1": "New Road",
            "landmark": "Near park",
            "city": "Pune",
            "pincode": "411002",
        }
        headers = {"X-CSRF-Token": csrf_token}
        rejected = self.client.post(
            "/api/ndr/NDR-1/address",
            json=request_data,
            headers=headers,
        )
        self.assertEqual(rejected.status_code, 422)
        self.assertEqual(
            rejected.get_json()["error"],
            "The TMS sandbox does not service that PIN code.",
        )
        self.assertEqual(calls, [("GET", "/v1/pincodes/411002")])

        pin_serviceable = True
        accepted = self.client.post(
            "/api/ndr/NDR-1/address",
            json=request_data,
            headers=headers,
        )
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(
            calls,
            [
                ("GET", "/v1/pincodes/411002"),
                ("GET", "/v1/pincodes/411002"),
                ("POST", "/v1/shipments/AWB-1/address"),
            ],
        )

    def test_persisted_upload_remains_active_after_app_restart(self):
        upload_directory = self.path / "persistent-uploads"
        upload_directory.mkdir()
        uploaded = upload_directory / "uploaded_shipments.csv"
        uploaded.write_text(
            "shipment_id,origin,destination,status,expected_delivery,actual_delivery\n"
            "UPLOADED-1,Jaipur,Goa,In Transit,2027-01-10,\n",
            encoding="utf-8",
        )
        restarted_app = create_app({
            "TESTING": True,
            "SECRET_KEY": "a" * 48,
            "DATABASE": str(self.path / "restart.sqlite3"),
            "SEED_FILE": str(self.path / "ndr_events.json"),
            "UPLOAD_DIR": str(upload_directory),
            "TMS_MODE": "demo",
            "TMS_BASE_URL": "https://example.invalid",
            "TMS_API_KEY": "",
        })
        self.assertEqual(
            restarted_app.config["SHIPMENT_FILE"], str(uploaded)
        )
        response = restarted_app.test_client().get("/api/shipments")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json()["shipments"][0]["shipment_id"],
            "UPLOADED-1",
        )

    def test_admin_can_change_email_and_password_and_revoke_other_sessions(self):
        csrf_token = self.sign_in_as_admin()
        old_credentials = {
            "email": "admin@example.com",
            "password": "a-long-test-password",
        }
        second_session = self.app.test_client()
        second_login = second_session.post(
            "/api/auth/login", json=old_credentials
        )
        self.assertEqual(second_login.status_code, 200)

        changed = self.client.patch(
            "/api/auth/account",
            json={
                "current_password": old_credentials["password"],
                "email": "new-admin@example.com",
                "new_password": "a-replacement-password",
            },
            headers={"X-CSRF-Token": csrf_token},
        )
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(
            changed.get_json()["user"]["email"], "new-admin@example.com"
        )

        self.assertEqual(self.client.get("/api/metrics").status_code, 200)
        self.assertEqual(second_session.get("/api/metrics").status_code, 401)

        new_session = self.app.test_client()
        login = new_session.post(
            "/api/auth/login",
            json={
                "email": "new-admin@example.com",
                "password": "a-replacement-password",
            },
        )
        self.assertEqual(login.status_code, 200)
        self.assertNotIn("password", changed.get_data(as_text=True).lower())


if __name__ == "__main__":
    unittest.main()
