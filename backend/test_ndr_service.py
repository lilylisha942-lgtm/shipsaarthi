import json
import tempfile
import unittest
from pathlib import Path

from app import create_app
from ndr_service import ServiceError
from werkzeug.datastructures import MultiDict


class NDRWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        temporary_path = Path(self.temporary_directory.name)
        seed_path = temporary_path / "events.json"
        seed_path.write_text(
            json.dumps(
                [
                    {
                        "ndr_id": "NDR-1",
                        "awb": "AWB-1",
                        "brand": "Example",
                        "reason_code": "CUSTOMER_NOT_REACHABLE",
                        "courier_remark": "No answer",
                        "attempt_no": 1,
                        "attempted_at": "2026-12-26T10:00:00+05:30",
                        "payment_mode": "COD",
                        "cod_amount": 500,
                        "customer": {
                            "name": "Test Customer",
                            "phone": "9876543210",
                            "preferred_language": "en",
                        },
                        "address": {
                            "line1": "123 Private Road",
                            "city": "Pune",
                            "pincode": "411001",
                        },
                    },
                    {
                        "ndr_id": "NDR-2",
                        "awb": "AWB-2",
                        "brand": "Example",
                        "reason_code": "COD_NOT_READY",
                        "customer": {
                            "name": "Second Customer",
                            "phone": "9000000000",
                            "preferred_language": "en",
                        },
                        "address": {
                            "line1": "Another Private Road",
                            "city": "Delhi",
                            "pincode": "110001",
                        },
                    },
                ]
            ),
            encoding="utf-8",
        )
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(temporary_path / "test.sqlite3"),
                "SEED_FILE": str(seed_path),
                "TMS_MODE": "demo",
                "TMS_BASE_URL": "https://example.invalid",
                "TMS_API_KEY": "",
                "TODAY": "2026-12-26",
            }
        )
        self.client = self.app.test_client()
        self.service = self.app.extensions["ndr_service"]

    def tearDown(self):
        self.temporary_directory.cleanup()

    def start_conversation(self, ndr_id="NDR-1"):
        response = self.client.post(f"/api/ndr/{ndr_id}/conversation", json={})
        self.assertEqual(response.status_code, 201)
        return response.get_json()

    def test_queue_masks_phone_and_full_address(self):
        response = self.client.get("/api/ndr")

        self.assertEqual(response.status_code, 200)
        serialized = response.get_data(as_text=True)
        self.assertNotIn("9876543210", serialized)
        self.assertNotIn("123 Private Road", serialized)
        self.assertNotIn("411001", serialized)
        record = response.get_json()["events"][0]
        self.assertEqual(record["customer"]["phone_masked"], "••••3210")
        self.assertEqual(record["address"], {"city": "Pune"})

    def test_stop_blocks_messages_and_restarting_contact(self):
        conversation = self.start_conversation()
        response = self.client.post(
            f"/api/conversations/{conversation['conversation_id']}/messages",
            json={"text": "STOP"},
        )

        self.assertEqual(response.status_code, 200)
        stopped = response.get_json()
        self.assertTrue(stopped["opted_out"])
        self.assertEqual(stopped["status"], "opted_out")
        self.assertEqual(
            len(stopped["messages"]),
            2,
            "STOP must not generate another assistant message.",
        )
        self.assertEqual(
            self.client.post("/api/ndr/NDR-1/conversation", json={}).status_code,
            409,
        )
        self.assertEqual(
            self.client.post(
                f"/api/conversations/{conversation['conversation_id']}/takeover",
                json={},
            ).status_code,
            409,
        )

    def test_human_takeover_disables_automated_replies(self):
        conversation = self.start_conversation()
        conversation_id = conversation["conversation_id"]
        takeover = self.client.post(
            f"/api/conversations/{conversation_id}/takeover",
            json={},
        )
        self.assertTrue(takeover.get_json()["human_takeover"])

        incoming = self.client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={"text": "Can you help me?"},
        ).get_json()
        self.assertEqual(len(incoming["messages"]), 2)

        reply = self.client.post(
            f"/api/conversations/{conversation_id}/agent-messages",
            json={"text": "A team member is helping you."},
        )
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.get_json()["messages"][-1]["role"], "agent")

    def test_reattempt_rules_and_idempotency(self):
        self.assertEqual(
            self.client.post(
                "/api/ndr/NDR-1/reattempt",
                json={"date": "2026-12-27", "slot": "morning"},
            ).status_code,
            400,
        )
        scheduled = self.client.post(
            "/api/ndr/NDR-1/reattempt",
            json={"date": "2026-12-28", "slot": "afternoon"},
        )
        self.assertEqual(scheduled.status_code, 200)
        self.assertEqual(scheduled.get_json()["status"], "demo")

        repeated = self.client.post(
            "/api/ndr/NDR-1/reattempt",
            json={"date": "2026-12-28", "slot": "afternoon"},
        )
        self.assertTrue(repeated.get_json()["already_booked"])

        conflict = self.client.post(
            "/api/ndr/NDR-1/reattempt",
            json={"date": "2026-12-29", "slot": "morning"},
        )
        self.assertEqual(conflict.status_code, 409)

    def test_address_update_validates_pin_and_preserves_landmark(self):
        invalid = self.client.post(
            "/api/ndr/NDR-1/address",
            json={
                "line1": "New Road",
                "landmark": "Near park",
                "city": "Pune",
                "pincode": "123",
            },
        )
        self.assertEqual(invalid.status_code, 400)

        response = self.client.post(
            "/api/ndr/NDR-1/address",
            json={
                "line1": "New Road",
                "landmark": "Near park",
                "city": "Pune",
                "pincode": "411002",
            },
        )
        self.assertEqual(response.status_code, 200)
        with self.service.connect() as connection:
            row = connection.execute(
                "SELECT payload FROM actions WHERE action = 'address'"
            ).fetchone()
        self.assertIn('"landmark": "Near park"', row["payload"])

    def test_optout_action_updates_existing_conversation(self):
        conversation = self.start_conversation()
        response = self.client.post("/api/ndr/NDR-1/opt-out", json={})

        self.assertEqual(response.status_code, 200)
        updated = self.client.get(
            f"/api/conversations/{conversation['conversation_id']}"
        ).get_json()
        self.assertTrue(updated["opted_out"])
        self.assertEqual(updated["status"], "opted_out")

    def test_prepaid_change_requires_explicit_customer_confirmation(self):
        conversation = self.start_conversation()
        conversation_id = conversation["conversation_id"]
        prompt = self.client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={"text": "I want to pay online"},
        ).get_json()
        self.assertEqual(prompt["status"], "confirming_payment")
        with self.service.connect() as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM actions WHERE action = 'payment-mode'"
            ).fetchone()[0]
        self.assertEqual(count, 0)

        confirmation = self.client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={"text": "CONFIRM"},
        ).get_json()
        self.assertEqual(confirmation["status"], "payment_update_requested")
        with self.service.connect() as connection:
            action = connection.execute(
                "SELECT status, payload FROM actions WHERE action = 'payment-mode'"
            ).fetchone()
        self.assertEqual(action["status"], "demo")
        self.assertEqual(json.loads(action["payload"]), {"mode": "prepaid"})

    def test_first_admin_setup_and_operator_account(self):
        incomplete = self.client.post(
            "/api/auth/setup",
            json={"email": "admin@example.com", "password": "short"},
        )
        self.assertEqual(incomplete.status_code, 400)

        response = self.client.post(
            "/api/auth/setup",
            json={
                "email": "admin@example.com",
                "password": "a-long-test-password",
            },
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["user"]["role"], "admin")
        self.assertEqual(self.service.user_count(), 1)
        self.assertEqual(
            self.service.authenticate_user(
                "admin@example.com", "a-long-test-password"
            )["role"],
            "admin",
        )

        operator = self.client.post(
            "/api/users",
            json={
                "email": "operator@example.com",
                "password": "another-long-password",
                "role": "operator",
            },
        )
        self.assertEqual(operator.status_code, 201)
        self.assertEqual(operator.get_json()["user"]["role"], "operator")

    def test_messaging_requires_explicit_consent(self):
        self.service.messaging_mode = "twilio"
        with self.assertRaisesRegex(ServiceError, "explicit messaging consent"):
            self.service.start_conversation("NDR-1")

        recorded = self.service.set_messaging_consent(
            "NDR-1", True, "customer-confirmed"
        )
        self.assertTrue(recorded["messaging_opt_in"])
        self.assertTrue(self.service.get_event("NDR-1")["messaging_opt_in"])

        with self.assertRaisesRegex(ServiceError, "explicitly confirmed"):
            self.service.set_messaging_consent("NDR-1", True, "operator")

    def test_inbound_provider_message_is_deduplicated(self):
        conversation = self.start_conversation()
        self.service.set_messaging_consent(
            "NDR-1", True, "customer-confirmed"
        )
        first = self.service.receive_twilio_message(
            "+919876543210", "Please reschedule", "SM-unique"
        )
        repeated = self.service.receive_twilio_message(
            "+919876543210", "duplicate body", "SM-unique"
        )
        self.assertEqual(first["conversation_id"], conversation["conversation_id"])
        self.assertEqual(len(first["messages"]), len(repeated["messages"]))
        self.assertEqual(
            [
                message["text"]
                for message in first["messages"]
                if message["role"] == "customer"
            ],
            ["Please reschedule"],
        )

    def test_twilio_signature_verification(self):
        import base64
        import hashlib
        import hmac
        url = "https://example.com/api/twilio/webhook"
        params = {"From": "+919000000000", "Body": "reschedule"}
        canonical = url + "".join(
            f"{key}{params[key]}" for key in sorted(params)
        )
        signature = base64.b64encode(
            hmac.new(b"test-token", canonical.encode(), hashlib.sha1).digest()
        ).decode()
        multi_params = MultiDict(params.items())
        self.assertTrue(
            self.service.verify_twilio_signature(
                "test-token", url, multi_params, signature
            )
        )
        self.assertFalse(
            self.service.verify_twilio_signature(
                "wrong-token", url, multi_params, signature
            )
        )

    def test_login_attempts_lock_and_reset(self):
        self.assertEqual(
            self.service.login_lock_remaining("admin@example.com"), 0
        )
        for _ in range(5):
            self.service.record_login_failure("admin@example.com")
        self.assertGreater(
            self.service.login_lock_remaining("admin@example.com"), 0
        )
        self.service.clear_login_failures("admin@example.com")
        self.assertEqual(
            self.service.login_lock_remaining("admin@example.com"), 0
        )

    def test_admin_password_reset_accepts_only_existing_admin(self):
        self.service.create_first_admin(
            "admin@example.com", "initial-long-password"
        )
        self.service.record_login_failure("admin@example.com")
        reset = self.service.reset_admin_password(
            "admin@example.com", "replacement-long-password"
        )
        self.assertEqual(reset["email"], "admin@example.com")
        self.assertIsNone(
            self.service.authenticate_user(
                "admin@example.com", "initial-long-password"
            )
        )
        self.assertEqual(
            self.service.authenticate_user(
                "admin@example.com", "replacement-long-password"
            )["role"],
            "admin",
        )
        self.assertEqual(
            self.service.login_lock_remaining("admin@example.com"), 0
        )


if __name__ == "__main__":
    unittest.main()
