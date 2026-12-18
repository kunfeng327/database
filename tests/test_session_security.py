# -*- coding: utf-8 -*-
"""Session 密钥、Cookie 安全与 CSRF 校验（backend-fix-plan §3）。

验收：缺少或过短的 APP_SECRET_KEY 时应用拒绝启动；生产 Cookie 含 Secure；
HttpOnly + SameSite=Lax；无效 CSRF Token 的写请求被拒绝。
需要可用的 MySQL（默认 elder_care，可用 MYSQL_DB 指向独立测试库）。
"""
import datetime as dt
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "src" / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("MYSQL_DB", "elder_care")

from app import app  # noqa: E402

STRONG_KEY = "f" * 64
COOKIE_KEYS = ("SESSION_COOKIE_HTTPONLY", "SESSION_COOKIE_SAMESITE", "SESSION_COOKIE_SECURE")


def start_app_in_subprocess(extra_env):
    """在独立进程里导入 app，返回 (退出码, stdout 最后一段 JSON 或 stderr)。"""
    code = ("import json, app; "
            "print(json.dumps({k: str(app.app.config[k]) for k in %s}))" % (COOKIE_KEYS,))
    env = {k: v for k, v in os.environ.items() if k != "APP_SECRET_KEY"}
    env.update(extra_env)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    result = subprocess.run([sys.executable, "-c", code], cwd=str(BACKEND), env=env,
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
    return result.returncode, result.stdout.strip(), result.stderr


class SecretKeyStartupTest(unittest.TestCase):
    def test_missing_key_refuses_to_start(self):
        code, _, err = start_app_in_subprocess({"APP_SECRET_KEY": ""})
        self.assertNotEqual(code, 0)
        self.assertIn("APP_SECRET_KEY", err)

    def test_short_key_refuses_to_start(self):
        code, _, err = start_app_in_subprocess({"APP_SECRET_KEY": "elder-care-demo-key-2026"})
        self.assertNotEqual(code, 0)
        self.assertIn("强度不足", err)

    def test_development_cookie_flags(self):
        code, out, err = start_app_in_subprocess({"APP_SECRET_KEY": STRONG_KEY, "APP_ENV": "development"})
        self.assertEqual(code, 0, err)
        flags = json.loads(out)
        self.assertEqual(flags["SESSION_COOKIE_HTTPONLY"], "True")
        self.assertEqual(flags["SESSION_COOKIE_SAMESITE"], "Lax")
        self.assertEqual(flags["SESSION_COOKIE_SECURE"], "False")   # 本机 http 演示不能强制 Secure

    def test_production_cookie_is_secure(self):
        code, out, err = start_app_in_subprocess({"APP_SECRET_KEY": STRONG_KEY, "APP_ENV": "production"})
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["SESSION_COOKIE_SECURE"], "True")


class CsrfTest(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def login(self):
        response = self.client.post("/api/login", json={"username": "shequ", "password": "123456"})
        self.assertEqual(response.status_code, 200, response.get_json())
        return response.get_json()["data"]["csrf_token"]

    def test_session_only_keeps_minimal_identity_and_token(self):
        token = self.login()
        with self.client.session_transaction() as sess:
            self.assertEqual(set(sess.keys()), {"uid", "role", "name", "elder_id", "caregiver_id",
                                                "csrf_token", "_permanent"})
            self.assertEqual(sess["csrf_token"], token)
        self.assertEqual(self.client.get("/api/me").get_json()["data"]["csrf_token"], token)

    def test_write_without_token_is_rejected(self):
        self.login()
        response = self.client.post("/api/line3/work-hours/1/checkout", json={"checkout_time": "2026-01-01 10:00"})
        self.assertEqual(response.status_code, 403)
        self.assertIn("CSRF", response.get_json()["msg"])

    def test_write_with_wrong_token_is_rejected(self):
        self.login()
        response = self.client.post("/api/line3/work-hours/1/checkout", json={},
                                    headers={"X-CSRF-Token": "0" * 64})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.get("/api/me").status_code, 200)   # 会话仍然有效

    def test_write_with_valid_token_passes_csrf(self):
        """带正确令牌时请求进入业务层（这里因缺坐标被业务校验拒绝，而不是 403）。"""
        token = self.login()
        response = self.client.post("/api/line3/work-hours/1/checkout", json={},
                                    headers={"X-CSRF-Token": token})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.get_json()["ok"])   # 业务校验拒绝，而非 CSRF 拦截

    def test_login_and_logout_are_exempt(self):
        self.assertEqual(self.client.post("/api/logout").status_code, 200)

    def test_session_cookie_flags_and_lifetime(self):
        response = self.client.post("/api/login", json={"username": "shequ", "password": "123456"})
        self.assertEqual(response.status_code, 200, response.get_json())
        cookie = response.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertIn("Expires=", cookie)   # permanent 会话：带过期时间（30 分钟）
        self.assertEqual(app.config["PERMANENT_SESSION_LIFETIME"], dt.timedelta(minutes=30))
        self.assertGreaterEqual(len(app.secret_key), 32)
        self.assertNotEqual(app.secret_key, "elder-care-demo-key-2026")

    def test_read_requests_do_not_need_token(self):
        self.login()
        self.assertEqual(self.client.get("/api/me").status_code, 200)


if __name__ == "__main__":
    unittest.main()
