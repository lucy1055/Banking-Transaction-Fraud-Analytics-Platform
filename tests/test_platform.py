import os
from pathlib import Path
import py_compile
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

import requests

REPO_ROOT = Path(__file__).resolve().parent.parent


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class StaticAndImportTests(unittest.TestCase):
    def test_python_files_compile(self):
        py_files = [
            REPO_ROOT / "setup_db.py",
            REPO_ROOT / "backend" / "database.py",
            REPO_ROOT / "backend" / "models.py",
            REPO_ROOT / "backend" / "ml_service.py",
            REPO_ROOT / "backend" / "crud.py",
            REPO_ROOT / "backend" / "main.py",
            REPO_ROOT / "frontend" / "app.py",
            REPO_ROOT / "ML_pipeline" / "train_fraud.py",
            REPO_ROOT / "ML_pipeline" / "train_churn.py",
        ]
        for path in py_files:
            with self.subTest(path=str(path)):
                py_compile.compile(str(path), doraise=True)

    def test_import_backend_without_db_connection(self):
        proc = subprocess.run(
            [sys.executable, "-c", "import backend.main; print('OK')"],
            cwd=str(REPO_ROOT),
            env={**os.environ, "DATABASE_URL": "postgresql://postgres:bad@127.0.0.1:59999/none"},
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("OK", proc.stdout)

    def test_import_main_from_backend_dir(self):
        proc = subprocess.run(
            [sys.executable, "-c", "import main; print('OK')"],
            cwd=str(REPO_ROOT / "backend"),
            env={**os.environ, "DATABASE_URL": "postgresql://postgres:bad@127.0.0.1:59999/none"},
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("OK", proc.stdout)

    def test_sql_files_valid(self):
        schema_sql = (REPO_ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")
        for col in ("full_name", "is_active", "transaction_status", "fraud_log_id", "risk_score"):
            self.assertIn(col, schema_sql)
        analytics_sql = (REPO_ROOT / "sql" / "analytics_queries.sql").read_text(encoding="utf-8")
        self.assertNotIn("ha complete", analytics_sql)

    def test_setup_db_cli_help(self):
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "setup_db.py"), "--help"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--reset", proc.stdout)


class LiveApiIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmpdir.name) / "test_banking.db"
        cls.port = _free_port()
        cls.base_url = f"http://127.0.0.1:{cls.port}"

        env = {
            **os.environ,
            "DATABASE_URL": f"sqlite:///{cls.db_path.as_posix()}",
        }
        cls.server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "backend.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(cls.port),
            ],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        deadline = time.time() + 30
        while time.time() < deadline:
            if cls.server.poll() is not None:
                stderr_out = cls.server.stderr.read() if cls.server.stderr else ""
                cls.tearDownClass()
                raise RuntimeError(f"FastAPI test server exited early: {stderr_out}")
            try:
                res = requests.get(f"{cls.base_url}/health", timeout=1)
                if res.status_code == 200:
                    return
            except requests.exceptions.RequestException:
                pass
            time.sleep(0.2)

        cls.tearDownClass()
        raise RuntimeError("FastAPI test server failed to start in time.")

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "server"):
            if cls.server.poll() is None:
                cls.server.terminate()
                try:
                    cls.server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    cls.server.kill()
                    cls.server.wait(timeout=5)
            for stream in (cls.server.stdout, cls.server.stderr):
                if stream is not None:
                    stream.close()
        if hasattr(cls, "tmpdir"):
            for _ in range(10):
                try:
                    cls.tmpdir.cleanup()
                    break
                except PermissionError:
                    time.sleep(0.1)

    def test_end_to_end_banking_and_ml_flow(self):
        # 1. Health & ML models loaded
        health = requests.get(f"{self.base_url}/health", timeout=5)
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.json()["models"]["fraud_model_loaded"])
        self.assertTrue(health.json()["models"]["churn_model_loaded"])

        # 2. User validation & creation
        bad_user = requests.post(
            f"{self.base_url}/users/",
            json={"full_name": "   ", "email": "not-an-email", "phone_number": "123"},
            timeout=5,
        )
        self.assertEqual(bad_user.status_code, 422)

        u1 = requests.post(
            f"{self.base_url}/users/",
            json={"full_name": "Alice Smith", "email": "alice@example.com", "phone_number": "9999999999"},
            timeout=5,
        )
        self.assertEqual(u1.status_code, 200, u1.text)
        u1_id = u1.json()["user_id"]

        dup = requests.post(
            f"{self.base_url}/users/",
            json={"full_name": "Alice Clone", "email": "ALICE@example.com", "phone_number": "111"},
            timeout=5,
        )
        self.assertEqual(dup.status_code, 409)

        u2 = requests.post(
            f"{self.base_url}/users/",
            json={"full_name": "Bob Jones", "email": "bob@example.com", "phone_number": "8888888888"},
            timeout=5,
        )
        self.assertEqual(u2.status_code, 200)
        u2_id = u2.json()["user_id"]

        # 3. Account validation & creation
        bad_acc_user = requests.post(
            f"{self.base_url}/accounts/",
            json={"user_id": 9999, "account_type": "Savings", "initial_balance": 100},
            timeout=5,
        )
        self.assertEqual(bad_acc_user.status_code, 404)

        bad_acc_type = requests.post(
            f"{self.base_url}/accounts/",
            json={"user_id": u1_id, "account_type": "Crypto", "initial_balance": 100},
            timeout=5,
        )
        self.assertEqual(bad_acc_type.status_code, 422)

        bad_acc_bal = requests.post(
            f"{self.base_url}/accounts/",
            json={"user_id": u1_id, "account_type": "Savings", "initial_balance": -50},
            timeout=5,
        )
        self.assertEqual(bad_acc_bal.status_code, 422)

        a1 = requests.post(
            f"{self.base_url}/accounts/",
            json={"user_id": u1_id, "account_type": "Savings", "initial_balance": 10000},
            timeout=5,
        )
        self.assertEqual(a1.status_code, 200)
        a1_id = a1.json()["account_id"]

        a2 = requests.post(
            f"{self.base_url}/accounts/",
            json={"user_id": u2_id, "account_type": "Current", "initial_balance": 1000},
            timeout=5,
        )
        self.assertEqual(a2.status_code, 200)
        a2_id = a2.json()["account_id"]

        # 4. Transfer validation (negative, zero, self-transfer, insufficient, missing)
        for payload, expected in [
            ({"sender_id": a1_id, "receiver_id": a2_id, "amount": -100}, 422),
            ({"sender_id": a1_id, "receiver_id": a2_id, "amount": 0}, 422),
            ({"sender_id": a1_id, "receiver_id": a1_id, "amount": 50}, 422),
            ({"sender_id": a1_id, "receiver_id": a2_id, "amount": 999999}, 400),
            ({"sender_id": a1_id, "receiver_id": 99999, "amount": 50}, 404),
        ]:
            res = requests.post(f"{self.base_url}/transfer/", json=payload, timeout=5)
            self.assertEqual(res.status_code, expected, f"Payload {payload} returned {res.status_code}: {res.text}")

        # 5. Valid normal transfer + fraud log recorded
        t1 = requests.post(
            f"{self.base_url}/transfer/",
            json={"sender_id": a1_id, "receiver_id": a2_id, "amount": 250, "is_foreign": 0},
            timeout=5,
        )
        self.assertEqual(t1.status_code, 200, t1.text)
        self.assertIn("risk_score", t1.json())

        # Check updated balances
        a1_after = requests.get(f"{self.base_url}/accounts/{a1_id}", timeout=5).json()
        a2_after = requests.get(f"{self.base_url}/accounts/{a2_id}", timeout=5).json()
        self.assertAlmostEqual(float(a1_after["balance"]), 9750.0, places=2)
        self.assertAlmostEqual(float(a2_after["balance"]), 1250.0, places=2)

        # 6. High-risk foreign large transfer triggers FLAGGED status
        t2 = requests.post(
            f"{self.base_url}/transfer/",
            json={"sender_id": a1_id, "receiver_id": a2_id, "amount": 3000, "is_foreign": 1},
            timeout=5,
        )
        self.assertEqual(t2.status_code, 200, t2.text)
        self.assertEqual(t2.json()["status"], "FLAGGED")
        self.assertTrue(t2.json()["is_fraudulent"])

        # 7. Concurrent opposing transfers conserve total money (zero-sum)
        errors = []

        def transfer_worker(src: int, dst: int, amt: float):
            for _ in range(5):
                r = requests.post(
                    f"{self.base_url}/transfer/",
                    json={"sender_id": src, "receiver_id": dst, "amount": amt},
                    timeout=5,
                )
                if r.status_code != 200:
                    errors.append((r.status_code, r.text))

        th1 = threading.Thread(target=transfer_worker, args=(a1_id, a2_id, 10))
        th2 = threading.Thread(target=transfer_worker, args=(a2_id, a1_id, 10))
        th1.start()
        th2.start()
        th1.join()
        th2.join()
        self.assertEqual(errors, [])

        b1 = float(requests.get(f"{self.base_url}/accounts/{a1_id}", timeout=5).json()["balance"])
        b2 = float(requests.get(f"{self.base_url}/accounts/{a2_id}", timeout=5).json()["balance"])
        self.assertAlmostEqual(b1 + b2, 11000.0, places=2)

        # 8. Inactive account rejection and reactivation
        deact = requests.patch(
            f"{self.base_url}/accounts/{a2_id}/status",
            json={"is_active": False},
            timeout=5,
        )
        self.assertEqual(deact.status_code, 200)
        self.assertFalse(deact.json()["is_active"])

        blocked = requests.post(
            f"{self.base_url}/transfer/",
            json={"sender_id": a1_id, "receiver_id": a2_id, "amount": 25},
            timeout=5,
        )
        self.assertEqual(blocked.status_code, 400)

        react = requests.patch(
            f"{self.base_url}/accounts/{a2_id}/status",
            json={"is_active": True},
            timeout=5,
        )
        self.assertEqual(react.status_code, 200)
        self.assertTrue(react.json()["is_active"])

        # 9. Users, Accounts, Transactions, Analytics, Fraud Logs & Churn endpoints
        self.assertEqual(len(requests.get(f"{self.base_url}/users/", timeout=5).json()), 2)
        self.assertEqual(requests.get(f"{self.base_url}/users/{u1_id}", timeout=5).status_code, 200)
        self.assertEqual(requests.get(f"{self.base_url}/users/9999", timeout=5).status_code, 404)
        self.assertEqual(len(requests.get(f"{self.base_url}/accounts/?user_id={u1_id}", timeout=5).json()), 1)
        self.assertGreaterEqual(len(requests.get(f"{self.base_url}/transactions/", timeout=5).json()), 12)

        logs = requests.get(f"{self.base_url}/fraud-logs/", timeout=5)
        self.assertEqual(logs.status_code, 200)
        self.assertGreaterEqual(len(logs.json()), 12)

        summary = requests.get(f"{self.base_url}/analytics/summary", timeout=5)
        self.assertEqual(summary.status_code, 200)
        self.assertEqual(summary.json()["total_users"], 2)
        self.assertEqual(summary.json()["total_accounts"], 2)

        churn_user = requests.get(
            f"{self.base_url}/analytics/churn/{u1_id}?support_tickets=4", timeout=5
        )
        self.assertEqual(churn_user.status_code, 200)
        self.assertIn("churn_probability", churn_user.json())

        churn_custom = requests.post(
            f"{self.base_url}/analytics/churn",
            json={
                "account_age_months": 4,
                "monthly_transactions": 1,
                "avg_balance": 200.0,
                "support_tickets": 5,
            },
            timeout=5,
        )
        self.assertEqual(churn_custom.status_code, 200)
        self.assertTrue(churn_custom.json()["will_churn"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
