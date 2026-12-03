"""End-to-end HTTP integration tests for FastAPI routes, API key guard, and HMAC webhooks."""

from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.core.security import compute_hmac_sha256
from app.main import create_app


class TestFastApiIntegration(unittest.TestCase):
    def test_full_http_api_auth_workflows_and_hmac_webhook(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = str(Path(tmpdir) / "http_test.db")
            test_settings = Settings(
                sqlite_db_path=db_path,
                admin_api_key="adm_secret_123",
                esp_webhook_secret="wh_secret_456",
            )
            app = create_app()
            app.dependency_overrides[get_settings] = lambda: test_settings

            with TestClient(app) as client:
                # 1. Health endpoint is public
                h = client.get("/health")
                self.assertEqual(h.status_code, 200)
                self.assertEqual(h.json()["status"], "ok")

                # 2. Admin routes reject unauthenticated calls
                unauth = client.post(
                    "/api/v1/domains",
                    json={"domain": "send1.factory.com", "pool_tier": "new_warmup"},
                )
                self.assertEqual(unauth.status_code, 401)

                headers = {"X-API-Key": "adm_secret_123"}

                # 3. Register factory DNA + sending domain + shipments
                f_resp = client.post(
                    "/api/v1/factories",
                    headers=headers,
                    json={
                        "factory_name": "Ningbo Precision Fasteners Co.",
                        "standards": ["DIN 933"],
                        "certifications": ["ISO 9001"],
                        "materials": ["SUS304"],
                        "standard_lead_time_days": 30,
                    },
                )
                self.assertEqual(f_resp.status_code, 200)

                d_resp = client.post(
                    "/api/v1/domains",
                    headers=headers,
                    json={"domain": "send1.factory.com", "pool_tier": "new_warmup", "daily_limit": 30},
                )
                self.assertEqual(d_resp.status_code, 200)
                self.assertEqual(len(client.get("/api/v1/domains", headers=headers).json()), 1)

                # 4. Semantic vector memory search
                mem_resp = client.get(
                    "/api/v1/memory/search",
                    headers=headers,
                    params={"q": "SUS304 DIN 933 fasteners"},
                )
                self.assertEqual(mem_resp.status_code, 200)
                self.assertEqual(len(mem_resp.json()), 1)

                # 5. Start RFQ workflow -> WAITING_HUMAN -> resume via signal -> COMPLETED
                rfq_resp = client.post(
                    "/api/v1/workflows/rfq/start",
                    headers=headers,
                    json={
                        "raw_text": "Quote 5000 pcs stainless steel bolt DIN 933 0.5 inch DDP within 15 days",
                        "factory_name": "Ningbo Precision Fasteners Co.",
                    },
                )
                self.assertEqual(rfq_resp.status_code, 200)
                run_id = rfq_resp.json()["run_id"]
                self.assertEqual(rfq_resp.json()["status"], "WAITING_HUMAN")

                sig_resp = client.post(
                    f"/api/v1/workflows/{run_id}/signal",
                    headers=headers,
                    json={
                        "signal_name": "CONFIRM_QUOTATION_TERMS",
                        "payload": {"unit_price_usd": 0.55, "confirmed_lead_time_days": 25},
                    },
                )
                self.assertEqual(sig_resp.status_code, 200)
                self.assertEqual(sig_resp.json()["status"], "COMPLETED")
                self.assertIn("USD 0.55/pc", sig_resp.json()["state"]["final_quotation_reply"])

                # 6. Webhook rejects missing/invalid HMAC signature and accepts valid HMAC
                wh_payload = (
                    b'{"provider":"instantly","event_id":"http-evt-1","event_type":"UNSUBSCRIBED",'
                    b'"recipient_email":"buyer@texas.com","sending_domain":"send1.factory.com"}'
                )
                bad_wh = client.post(
                    "/api/v1/webhooks/esp/instantly",
                    content=wh_payload,
                    headers={"Content-Type": "application/json", "X-Webhook-Signature": "sha256=bad"},
                )
                self.assertEqual(bad_wh.status_code, 401)

                valid_sig = compute_hmac_sha256(wh_payload, "wh_secret_456")
                ok_wh = client.post(
                    "/api/v1/webhooks/esp/instantly",
                    content=wh_payload,
                    headers={
                        "Content-Type": "application/json",
                        "X-Webhook-Signature": f"sha256={valid_sig}",
                    },
                )
                self.assertEqual(ok_wh.status_code, 200)
                self.assertEqual(ok_wh.json()["status"], "processed")

                # 7. Scheduler tick & eval signals endpoint
                self.assertEqual(client.post("/api/v1/scheduler/tick", headers=headers).status_code, 200)
                self.assertEqual(client.get("/api/v1/eval/signals", headers=headers).status_code, 200)


if __name__ == "__main__":
    unittest.main()
