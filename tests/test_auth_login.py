# -*- coding: utf-8 -*-
"""登录失败计数与锁定的回归测试（backend-fix-plan §2）。

错误密码是必须提交的业务结果：失败次数不能随事务回滚。
需要可用的 MySQL（默认 elder_care，可用 MYSQL_DB 指向独立测试库）。
"""
import os
import sys
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "src" / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("MYSQL_DB", "elder_care")

import pymysql  # noqa: E402

from app import app  # noqa: E402
from db import DB_CONFIG  # noqa: E402

USERNAME = "hugong2"   # 种子账号：护工李建国，密码 123456


class LoginLockTest(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.reset_account()

    def tearDown(self):
        self.reset_account()

    def reset_account(self):
        conn = pymysql.connect(**DB_CONFIG)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE sys_user SET failed_attempts=0, locked_until=NULL WHERE username=%s",
                    (USERNAME,),
                )
            conn.commit()
        finally:
            conn.close()

    def login(self, password):
        return self.client.post(
            "/api/login", json={"username": USERNAME, "password": password}
        )

    def account(self):
        conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT failed_attempts, locked_until FROM sys_user WHERE username=%s",
                    (USERNAME,),
                )
                return cur.fetchone()
        finally:
            conn.close()

    def test_failures_are_counted_and_fifth_failure_locks(self):
        for expected in range(1, 5):
            response = self.login("wrong")
            self.assertEqual(response.status_code, 401)
            self.assertEqual(self.account()["failed_attempts"], expected)

        response = self.login("wrong")
        self.assertEqual(response.status_code, 401)
        self.assertIn("锁定", response.get_json()["msg"])
        state = self.account()
        self.assertEqual(state["failed_attempts"], 5)
        self.assertIsNotNone(state["locked_until"])

    def test_correct_password_rejected_while_locked(self):
        for _ in range(5):
            self.login("wrong")
        response = self.login("123456")
        self.assertEqual(response.status_code, 401)
        self.assertIn("锁定", response.get_json()["msg"])

    def test_successful_login_after_lock_expiry_resets_counter(self):
        for _ in range(5):
            self.login("wrong")
        conn = pymysql.connect(**DB_CONFIG)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE sys_user SET locked_until=NOW()-INTERVAL 1 MINUTE WHERE username=%s",
                    (USERNAME,),
                )
            conn.commit()
        finally:
            conn.close()

        response = self.login("123456")
        self.assertEqual(response.status_code, 200, response.get_json())
        state = self.account()
        self.assertEqual(state["failed_attempts"], 0)
        self.assertIsNone(state["locked_until"])

    def test_success_resets_earlier_failures(self):
        for _ in range(3):
            self.login("wrong")
        self.assertEqual(self.login("123456").status_code, 200)
        self.assertEqual(self.account()["failed_attempts"], 0)


if __name__ == "__main__":
    unittest.main()
