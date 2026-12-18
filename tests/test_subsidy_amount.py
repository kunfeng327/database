# -*- coding: utf-8 -*-
"""补贴金额按计价单位计算、账期校验与范围查询（backend-fix-plan §8）。

验收：2+3 小时按 20 元/小时 = 100.00；3 次按 10 元/次 = 30.00；金额无浮点误差；
创建申报时后端重新校验政策有效期与账期格式，不依赖列表过滤。
需要可用的 MySQL（默认 elder_care，可用 MYSQL_DB 指向独立测试库）。
"""
import datetime as dt
import os
import sys
import unittest
from decimal import Decimal
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "src" / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("MYSQL_DB", "elder_care")

import pymysql  # noqa: E402

from app import app  # noqa: E402
from db import DB_CONFIG  # noqa: E402
from line5_dao import (  # noqa: E402
    Line5Error,
    calculate_amount,
    claim_quantity,
    parse_claim_period,
    policy_covers_period,
)

HOUR_POLICY, HOUR_ELDER, HOUR_ITEM = 6, 16, 4     # 海淀·高龄·居家保洁（小时）100 元/小时（16 号钱守诚无种子申报）
COUNT_POLICY, COUNT_ELDER, COUNT_ITEM = 1, 4, 1   # 海淀·低保·上门助餐配餐（次）15 元/次


def db_exec(sql, args=()):
    conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            rows = cur.fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def month_offset(back):
    """back 个月前的账期 YYYY-MM（1 = 上个月）。"""
    today = dt.date.today()
    year, month = today.year, today.month - back
    while month < 1:
        year, month = year - 1, month + 12
    return f"{year:04d}-{month:02d}"


def hours(*values):
    return [{"order_id": i + 1, "valid_hours": Decimal(str(v))} for i, v in enumerate(values)]


class AmountUnitTest(unittest.TestCase):
    def test_hourly_policy_multiplies_valid_hours(self):
        self.assertEqual(calculate_amount("小时", 20, hours(2, 3)), Decimal("100.00"))
        self.assertEqual(calculate_amount("小时", 100, hours(2.5)), Decimal("250.00"))

    def test_per_visit_policy_counts_orders(self):
        self.assertEqual(calculate_amount("次", 10, hours(1, 1, 1)), Decimal("30.00"))

    def test_no_floating_point_error_and_half_up_rounding(self):
        self.assertEqual(calculate_amount("次", "0.10", hours(1, 1, 1)), Decimal("0.30"))
        self.assertEqual(calculate_amount("小时", "35.00", hours(0.10, 0.20)), Decimal("10.50"))
        self.assertEqual(calculate_amount("小时", "12.50", hours(0.33, 0.33, 0.33)), Decimal("12.38"))

    def test_unsupported_unit_is_rejected(self):
        with self.assertRaises(Line5Error):
            calculate_amount("月", 20, hours(1))
        with self.assertRaises(Line5Error):
            claim_quantity("月", hours(1))

    def test_parse_claim_period(self):
        self.assertEqual(parse_claim_period("2026-02"), (dt.date(2026, 2, 1), dt.date(2026, 3, 1)))
        self.assertEqual(parse_claim_period("2026-12"), (dt.date(2026, 12, 1), dt.date(2027, 1, 1)))
        self.assertEqual(parse_claim_period(" 2024-01 "), (dt.date(2024, 1, 1), dt.date(2024, 2, 1)))
        for bad in ("2026-13", "2026-00", "2026-1", "2026/01", "abc", "", None, "2026-1a"):
            with self.assertRaises(Line5Error, msg=repr(bad)):
                parse_claim_period(bad)
        with self.assertRaises(Line5Error):
            parse_claim_period("2999-01")

    def test_policy_must_cover_whole_period(self):
        policy = {"effective_from": dt.date(2026, 1, 15), "effective_to": dt.date(2026, 12, 31)}
        self.assertFalse(policy_covers_period(policy, dt.date(2026, 1, 1), dt.date(2026, 2, 1)))  # 首月不完整
        self.assertTrue(policy_covers_period(policy, dt.date(2026, 2, 1), dt.date(2026, 3, 1)))
        ending = {"effective_from": dt.date(2026, 1, 1), "effective_to": dt.date(2026, 11, 29)}
        self.assertFalse(policy_covers_period(ending, dt.date(2026, 11, 1), dt.date(2026, 12, 1)))  # 月末未覆盖


class ClaimApiTest(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.period = month_offset(1)
        self.start = dt.datetime.strptime(self.period, "%Y-%m")
        self.created = []

    def tearDown(self):
        if self.created:
            marks = ",".join(["%s"] * len(self.created))
            db_exec(f"DELETE FROM subsidy_claim_order WHERE claim_id IN ({marks})", self.created)
            db_exec(f"DELETE FROM subsidy_claim WHERE claim_id IN ({marks})", self.created)
        db_exec("DELETE FROM work_hour WHERE checkin_location = '补贴测试'")
        db_exec("DELETE d FROM dispatch d JOIN service_order o ON o.order_id=d.order_id WHERE o.address='补贴测试'")
        db_exec("DELETE FROM service_order WHERE address = '补贴测试'")
        db_exec("DELETE FROM schedule WHERE caregiver_id IN (6, 4) AND work_date BETWEEN %s AND %s",
                (self.start.date(), self.start.date() + dt.timedelta(days=20)))
        db_exec("UPDATE subsidy_policy SET effective_from=DATE_SUB(CURDATE(), INTERVAL 1 YEAR) WHERE policy_id=%s",
                (HOUR_POLICY,))

    def act_as_admin(self):
        token = "t" * 64
        with self.client.session_transaction() as sess:
            sess.update(uid=1, role="社区管理员", name="社区李干事", csrf_token=token)
        return {"X-CSRF-Token": token}

    def add_completed_order(self, elder_id, item_id, day, valid_hours, caregiver_id):
        """造一笔账期内的已完成订单：排班 + 派单（走触发器校验）+ 有效工时记录；测试后清理。"""
        appoint = self.start + dt.timedelta(days=day, hours=9)
        conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO schedule (caregiver_id, work_date, shift, capacity, booked, status)"
                    " VALUES (%s, %s, '上午', 5, 0, '开放')", (caregiver_id, appoint.date()))
                cur.execute(
                    """INSERT INTO service_order
                         (elder_id, item_id, appoint_time, address, channel, amount, status)
                       VALUES (%s, %s, %s, '补贴测试', '社区代下单', 80.00, '已派单')""",
                    (elder_id, item_id, appoint))
                order_id = cur.lastrowid
                cur.execute(
                    "INSERT INTO dispatch (order_id, caregiver_id, dispatch_time, confirmed, is_current)"
                    " VALUES (%s, %s, %s, 1, 1)", (order_id, caregiver_id, appoint))
                cur.execute(
                    """INSERT INTO work_hour (caregiver_id, dispatch_id, checkin_time, checkout_time,
                                              checkin_location, fence_result, valid_hours, review_status)
                       VALUES (%s, %s, %s, %s, '补贴测试', '通过', %s, '自动认定')""",
                    (caregiver_id, cur.lastrowid, appoint, appoint + dt.timedelta(hours=1), valid_hours))
                cur.execute("UPDATE service_order SET status='已完成' WHERE order_id=%s", (order_id,))
            conn.commit()
        finally:
            conn.close()

    def claim(self, headers, elder_id, policy_id, period=None):
        return self.client.post("/api/subsidy/claims", headers=headers, json={
            "elder_id": elder_id, "policy_id": policy_id, "claim_period": period or self.period})

    def test_hourly_policy_amount_is_hours_times_rate(self):
        headers = self.act_as_admin()
        self.add_completed_order(HOUR_ELDER, HOUR_ITEM, 2, 2.00, 6)
        self.add_completed_order(HOUR_ELDER, HOUR_ITEM, 5, 3.00, 6)

        eligible = self.client.get(
            f"/api/subsidy/eligible-policies?elder_id={HOUR_ELDER}&period={self.period}").get_json()["data"]
        hourly = next(p for p in eligible["policies"] if p["policy_id"] == HOUR_POLICY)
        self.assertEqual((hourly["unit"], hourly["quantity"], hourly["amount"]), ("小时", 5.0, 500.0))

        response = self.claim(headers, HOUR_ELDER, HOUR_POLICY)
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["data"]["amount"], 500.0)    # 2 + 3 小时 × 100 元/小时
        self.created.append(response.get_json()["data"]["claim_id"])
        stored = db_exec("SELECT amount FROM subsidy_claim WHERE claim_id=%s", self.created)[0]["amount"]
        self.assertEqual(stored, Decimal("500.00"))

    def test_per_visit_policy_amount_is_order_count_times_rate(self):
        headers = self.act_as_admin()
        self.period, self.start = month_offset(4), dt.datetime.strptime(month_offset(4), "%Y-%m")
        for day in (1, 2, 3):                     # 种子未覆盖 4 个月前的账期
            self.add_completed_order(COUNT_ELDER, COUNT_ITEM, day, 1.00, 6)

        response = self.claim(headers, COUNT_ELDER, COUNT_POLICY)
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["data"]["amount"], 45.0)     # 3 次 × 15 元
        self.created.append(response.get_json()["data"]["claim_id"])

    def test_orders_outside_period_are_not_counted(self):
        headers = self.act_as_admin()
        self.add_completed_order(HOUR_ELDER, HOUR_ITEM, 2, 2.00, 6)
        last_month = (self.start - dt.timedelta(days=1)).strftime("%Y-%m")
        response = self.claim(headers, HOUR_ELDER, HOUR_POLICY, period=last_month)
        self.assertEqual(response.status_code, 400)
        self.assertIn("没有符合条件的已完成订单", response.get_json()["msg"])

    def test_policy_validity_is_rechecked_for_the_period(self):
        headers = self.act_as_admin()
        self.add_completed_order(HOUR_ELDER, HOUR_ITEM, 2, 2.00, 6)
        db_exec("UPDATE subsidy_policy SET effective_from=DATE_FORMAT(CURDATE(), '%%Y-%%m-01') WHERE policy_id=%s",
                (HOUR_POLICY,))       # 政策本月才生效，不能用于上月账期

        response = self.claim(headers, HOUR_ELDER, HOUR_POLICY)
        self.assertEqual(response.status_code, 400)
        self.assertIn("不在政策有效期内", response.get_json()["msg"])
        raw = self.client.get(
            f"/api/subsidy/eligible-policies?elder_id={HOUR_ELDER}&period={self.period}").get_json()
        self.assertTrue(raw["ok"], raw)
        hourly = next(p for p in raw["data"]["policies"] if p["policy_id"] == HOUR_POLICY)
        self.assertFalse(hourly["claimable"])
        self.assertIn("不在政策有效期内", hourly["block_reason"])

    def test_bad_or_future_period_is_rejected(self):
        headers = self.act_as_admin()
        for bad in ("2026-13", "2026-1", "abc", ""):
            response = self.claim(headers, HOUR_ELDER, HOUR_POLICY, period=bad)
            self.assertEqual(response.status_code, 400, bad)
            self.assertIn("账期", response.get_json()["msg"])
        response = self.claim(headers, HOUR_ELDER, HOUR_POLICY, period="2999-01")
        self.assertEqual(response.status_code, 400)
        self.assertIn("晚于当前月份", response.get_json()["msg"])

    def test_duplicate_claim_returns_business_error(self):
        headers = self.act_as_admin()
        self.add_completed_order(HOUR_ELDER, HOUR_ITEM, 2, 2.00, 6)
        first = self.claim(headers, HOUR_ELDER, HOUR_POLICY)
        self.assertEqual(first.status_code, 200, first.get_json())
        self.created.append(first.get_json()["data"]["claim_id"])
        second = self.claim(headers, HOUR_ELDER, HOUR_POLICY)
        self.assertEqual(second.status_code, 400, second.get_json())
        self.assertIn("已申报", second.get_json()["msg"])


if __name__ == "__main__":
    unittest.main()
