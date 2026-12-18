# -*- coding: utf-8 -*-
"""关键数据约束（backend-fix-plan §13）。

同一订单最多一条当前派单；工时护工与派单护工一致；质检订单与护工一致；账期格式。
需要可用的 MySQL（默认 elder_care，可用 MYSQL_DB 指向独立测试库）。
"""
import datetime as dt
import os
import sys
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "src" / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("MYSQL_DB", "elder_care")

import pymysql  # noqa: E402

from db import DB_CONFIG  # noqa: E402
from order_dao import dispatch_order, reassign_dispatch  # noqa: E402

ORDER = 8            # 种子订单：老人 1，明天 09:00，待派单
CAREGIVER = 12       # 郑丽娟：该时段有排班、有项目资质


def in_transaction(fn):
    """在一个最终回滚的事务里执行 fn(cursor)：约束被触发时抛出数据库错误。"""
    conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
    try:
        with conn.cursor() as cur:
            return fn(cur)
    finally:
        conn.rollback()
        conn.close()


class DispatchConstraintTest(unittest.TestCase):
    def setUp(self):
        self.cleanup()
        tomorrow = dt.datetime.combine(dt.date.today() + dt.timedelta(days=1), dt.time(9, 0))
        appoint = tomorrow.strftime("%Y-%m-%d %H:%M")

        def insert_order(cur):
            cur.execute(
                """INSERT INTO service_order
                     (elder_id, item_id, appoint_time, address, channel, amount, status)
                   VALUES (1, 4, %s, '约束测试', '社区代下单', 80.00, '待派单')""", (appoint,))
            return cur.lastrowid

        self.order_id = self.commit(insert_order)

    def cleanup(self):
        conn = pymysql.connect(**DB_CONFIG)
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM work_hour WHERE dispatch_id IN (SELECT dispatch_id FROM dispatch WHERE reassign_reason='约束测试')")
                cur.execute("DELETE FROM dispatch WHERE reassign_reason='约束测试' OR order_id IN (SELECT order_id FROM service_order WHERE address='约束测试')")
                cur.execute("DELETE FROM service_order WHERE address='约束测试'")
            conn.commit()
        finally:
            conn.close()

    def tearDown(self):
        self.cleanup()

    def commit(self, fn):
        conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
        try:
            with conn.cursor() as cur:
                result = fn(cur)
            conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def test_second_current_dispatch_for_same_order_is_rejected(self):
        first = self.commit(lambda cur: dispatch_order(cur, self.order_id, CAREGIVER))["dispatch_id"]

        def second(cur):
            # 绕过应用层直接写：唯一索引兜底，订单已派单也挡不住第二条「当前派单」
            cur.execute("INSERT INTO dispatch (order_id, caregiver_id) VALUES (%s, %s)",
                        (self.order_id, CAREGIVER))

        with self.assertRaises(pymysql.err.IntegrityError) as caught:
            self.commit(second)
        self.assertEqual(caught.exception.args[0], 1062)

        # 改派后原记录变为历史（is_current=0），新派单不受唯一约束影响
        self.commit(lambda cur: reassign_dispatch(cur, first, "约束测试"))
        second_id = self.commit(lambda cur: dispatch_order(cur, self.order_id, CAREGIVER))["dispatch_id"]
        self.assertGreater(second_id, first)


class WorkHourConstraintTest(unittest.TestCase):
    def test_work_hour_caregiver_must_match_dispatch(self):
        def insert(cur):
            cur.execute("SELECT dispatch_id, caregiver_id FROM dispatch WHERE dispatch_id=21")
            row = cur.fetchone()
            cur.execute(
                """INSERT INTO work_hour (caregiver_id, dispatch_id, checkin_time, checkin_location)
                   VALUES (%s, %s, NOW(), '约束测试')""",
                (row["caregiver_id"] + 1000000, row["dispatch_id"]))

        with self.assertRaises(pymysql.err.IntegrityError):
            in_transaction(insert)


class InspectionConstraintTest(unittest.TestCase):
    """订单 1 的当前派单护工是 4 号。"""

    def test_inspection_caregiver_must_match_order(self):
        def insert(cur):
            cur.execute(
                """INSERT INTO quality_inspection
                     (order_id, caregiver_id, inspection_method, inspection_status, inspector)
                   VALUES (1, 6, '电话回访', '待抽查', '约束测试')""")

        with self.assertRaises(pymysql.err.OperationalError) as caught:
            in_transaction(insert)
        self.assertEqual(caught.exception.args[0], 1644)
        self.assertIn("不一致", caught.exception.args[1])

    def test_matching_and_caregiver_only_inspections_are_allowed(self):
        def insert(cur):
            cur.execute(
                """INSERT INTO quality_inspection
                     (order_id, caregiver_id, inspection_method, inspection_status, inspector)
                   VALUES (1, 4, '电话回访', '待抽查', '约束测试')""")
            cur.execute(
                """INSERT INTO quality_inspection
                     (order_id, caregiver_id, inspection_method, inspection_status, inspector)
                   VALUES (NULL, 6, '电话回访', '待抽查', '约束测试')""")
            cur.execute("SELECT COUNT(*) AS n FROM quality_inspection WHERE inspector='约束测试'")
            return cur.fetchone()["n"]

        self.assertEqual(in_transaction(insert), 2)

    def test_reassigning_order_breaks_consistency_on_update(self):
        def update(cur):
            cur.execute("UPDATE quality_inspection SET caregiver_id=6 WHERE inspection_id=1")

        with self.assertRaises(pymysql.err.OperationalError):
            in_transaction(update)


class ClaimPeriodConstraintTest(unittest.TestCase):
    def test_claim_period_must_be_yyyy_mm(self):
        for bad in ("2026-1", "2026-13", "2026/01", "abc", "202601"):
            def insert(cur, period=bad):
                cur.execute(
                    """INSERT INTO subsidy_claim (elder_id, policy_id, claim_period, amount)
                       VALUES (16, 6, %s, 1.00)""", (period,))

            with self.assertRaises(pymysql.err.OperationalError, msg=bad) as caught:
                in_transaction(insert)
            self.assertEqual(caught.exception.args[0], 3819, bad)    # CHECK 约束违规

    def test_valid_period_is_accepted(self):
        def insert(cur):
            cur.execute(
                """INSERT INTO subsidy_claim (elder_id, policy_id, claim_period, amount)
                   VALUES (16, 6, '2020-01', 1.00)""")
            return cur.rowcount

        self.assertEqual(in_transaction(insert), 1)


if __name__ == "__main__":
    unittest.main()
