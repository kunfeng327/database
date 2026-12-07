# -*- coding: utf-8 -*-
"""线2服务下单与派单真实 MySQL 集成测试。

默认连接本地 elder_care；可用 MYSQL_HOST/MYSQL_PORT/MYSQL_USER/MYSQL_PWD/MYSQL_DB 覆盖。
没有可用数据库时整组测试跳过，而不是误报为通过。
"""
import datetime as dt
import os
import sys
import threading
import unittest
from pathlib import Path

try:
    import pymysql
    PYMYSQL_AVAILABLE = True
except ModuleNotFoundError:  # pragma: no cover - dependency availability
    pymysql = None
    PYMYSQL_AVAILABLE = False

BACKEND = Path(__file__).resolve().parents[1] / "src" / "backend"
sys.path.insert(0, str(BACKEND))

if PYMYSQL_AVAILABLE:
    from db import DB_CONFIG  # noqa: E402
    from order_dao import (  # noqa: E402
        complete_dispatch,
        OrderError,
        create_order,
        dispatch_order,
        reassign_dispatch,
        recommend_caregivers,
    )
else:  # pragma: no cover - only used when the optional dependency is absent
    DB_CONFIG = {}


@unittest.skipUnless(PYMYSQL_AVAILABLE, "未安装 PyMySQL，跳过线2集成测试")
class Line2IntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
            cls.conn.close()
        except Exception as exc:  # pragma: no cover - depends on local environment
            raise unittest.SkipTest(f"未连接到 MySQL，跳过线2集成测试：{exc}")
        cls.created_orders = []

    @classmethod
    def tearDownClass(cls):
        if not cls.created_orders:
            return
        conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
        try:
            with conn.cursor() as cur:
                placeholders = ",".join(["%s"] * len(cls.created_orders))
                cur.execute(f"""UPDATE schedule s
                                JOIN (
                                  SELECT d.caregiver_id,
                                         DATE(o.appoint_time) AS work_date,
                                         CASE WHEN TIME(o.appoint_time)<'12:00:00'
                                              THEN '上午' ELSE '下午' END AS shift,
                                         COUNT(*) AS dispatch_count
                                    FROM dispatch d
                                    JOIN service_order o ON o.order_id=d.order_id
                                   WHERE d.order_id IN ({placeholders})
                                     AND d.is_current=1
                                   GROUP BY d.caregiver_id, DATE(o.appoint_time),
                                            CASE WHEN TIME(o.appoint_time)<'12:00:00'
                                                 THEN '上午' ELSE '下午' END
                                ) x ON x.caregiver_id=s.caregiver_id
                                   AND x.work_date=s.work_date
                                   AND x.shift=s.shift
                                   SET s.booked=GREATEST(s.booked-x.dispatch_count,0)""",
                            cls.created_orders)
                cur.execute(f"DELETE FROM dispatch WHERE order_id IN ({placeholders})", cls.created_orders)
                cur.execute(f"DELETE FROM service_order WHERE order_id IN ({placeholders})", cls.created_orders)
            conn.commit()
        finally:
            conn.close()

    def _new_order(self, channel="家属端"):
        conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
        try:
            with conn.cursor() as cur:
                appointment = (dt.datetime.now() + dt.timedelta(days=1)).replace(
                    hour=9, minute=30, second=0, microsecond=0
                )
                result = create_order(cur, 1, 1, appointment.strftime("%Y-%m-%d %H:%M"), channel, "社区管理员")
            conn.commit()
            self.created_orders.append(result["order_id"])
            return result["order_id"]
        finally:
            conn.close()

    def _dispatch(self, order_id, caregiver_id=6):
        conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
        try:
            with conn.cursor() as cur:
                result = dispatch_order(cur, order_id, caregiver_id)
            conn.commit()
            return result["dispatch_id"]
        finally:
            conn.close()

    def test_recommend_only_dispatchable_caregivers(self):
        order_id = self._new_order()
        conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
        try:
            with conn.cursor() as cur:
                candidates = recommend_caregivers(cur, order_id)
            caregiver_ids = {row["caregiver_id"] for row in candidates}
            self.assertIn(6, caregiver_ids)
            self.assertNotIn(1, caregiver_ids)
            self.assertNotIn(2, caregiver_ids)
        finally:
            conn.close()

    def test_order_dispatch_complete_flow(self):
        order_id = self._new_order()
        dispatch_id = self._dispatch(order_id)

        conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
        try:
            with conn.cursor() as cur:
                result = complete_dispatch(cur, dispatch_id, "集成测试完成服务", "社区管理员", None)
            conn.commit()
            self.assertEqual(result["dispatch_id"], dispatch_id)
            with conn.cursor() as cur:
                cur.execute("SELECT status FROM service_order WHERE order_id=%s", (order_id,))
                self.assertEqual(cur.fetchone()["status"], "已完成")
        finally:
            conn.close()

    def test_reassign_keeps_history_and_returns_order_to_pending(self):
        order_id = self._new_order("电话")
        dispatch_id = self._dispatch(order_id)

        conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
        try:
            with conn.cursor() as cur:
                result = reassign_dispatch(cur, dispatch_id, "集成测试改派")
            conn.commit()
            self.assertEqual(result["order_id"], order_id)
            with conn.cursor() as cur:
                cur.execute("SELECT status FROM service_order WHERE order_id=%s", (order_id,))
                self.assertEqual(cur.fetchone()["status"], "待派单")
                cur.execute("SELECT is_current, reassign_reason FROM dispatch WHERE dispatch_id=%s", (dispatch_id,))
                history = cur.fetchone()
                self.assertEqual(history["is_current"], 0)
                self.assertEqual(history["reassign_reason"], "集成测试改派")
        finally:
            conn.close()

    def test_reassign_rejects_completed_order(self):
        order_id = self._new_order()
        dispatch_id = self._dispatch(order_id)
        conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
        try:
            with conn.cursor() as cur:
                complete_dispatch(cur, dispatch_id, "先完成服务", "社区管理员", None)
                with self.assertRaises(OrderError):
                    reassign_dispatch(cur, dispatch_id, "不应允许改派")
            conn.rollback()
        finally:
            conn.close()

    def test_schedule_booked_matches_current_dispatches(self):
        conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
        try:
            with conn.cursor() as cur:
                cur.execute("""SELECT s.schedule_id, s.booked,
                                      COUNT(DISTINCT o.order_id) AS active_dispatch_count
                                 FROM schedule s
                                 LEFT JOIN dispatch d
                                   ON d.caregiver_id=s.caregiver_id
                                  AND d.is_current=1
                                 LEFT JOIN service_order o
                                   ON o.order_id=d.order_id
                                  AND DATE(o.appoint_time)=s.work_date
                                  AND s.shift=CASE WHEN TIME(o.appoint_time)<'12:00:00'
                                                   THEN '上午' ELSE '下午' END
                                GROUP BY s.schedule_id, s.booked
                               HAVING s.booked <> COUNT(DISTINCT o.order_id)""")
                self.assertEqual(cur.fetchall(), [])
        finally:
            conn.close()

    def test_concurrent_dispatch_last_slot_only_one_succeeds(self):
        order_ids = [self._new_order(), self._new_order()]
        schedule_id = None
        original = None
        setup_conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
        try:
            with setup_conn.cursor() as cur:
                cur.execute("""SELECT s.schedule_id, s.capacity, s.booked
                                 FROM schedule s
                                 JOIN service_order o
                                   ON s.work_date=DATE(o.appoint_time)
                                  AND s.shift=CASE WHEN TIME(o.appoint_time)<'12:00:00'
                                                   THEN '上午' ELSE '下午' END
                                WHERE o.order_id=%s AND s.caregiver_id=6
                                FOR UPDATE""", (order_ids[0],))
                original = cur.fetchone()
                self.assertIsNotNone(original)
                schedule_id = original["schedule_id"]
                cur.execute("UPDATE schedule SET capacity=booked+1 WHERE schedule_id=%s",
                            (schedule_id,))
            setup_conn.commit()
        finally:
            setup_conn.close()

        barrier = threading.Barrier(2)
        results = []
        result_lock = threading.Lock()

        def worker(order_id):
            conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
            outcome = None
            try:
                barrier.wait(timeout=5)
                with conn.cursor() as cur:
                    dispatch_order(cur, order_id, 6)
                conn.commit()
                outcome = ("ok", None)
            except Exception as exc:
                conn.rollback()
                outcome = ("error", getattr(exc, "args", [None])[0])
            finally:
                conn.close()
                with result_lock:
                    results.append(outcome)

        threads = [threading.Thread(target=worker, args=(oid,)) for oid in order_ids]
        try:
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
            self.assertEqual(sum(1 for status, _ in results if status == "ok"), 1)
            self.assertEqual(sum(1 for status, code in results
                                 if status == "error" and code == 1644), 1)
        finally:
            cleanup = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
            try:
                with cleanup.cursor() as cur:
                    placeholders = ",".join(["%s"] * len(order_ids))
                    cur.execute(f"DELETE FROM dispatch WHERE order_id IN ({placeholders})", order_ids)
                    cur.execute(f"DELETE FROM service_order WHERE order_id IN ({placeholders})", order_ids)
                    if schedule_id and original:
                        cur.execute("""UPDATE schedule SET capacity=%s, booked=%s
                                        WHERE schedule_id=%s""",
                                    (original["capacity"], original["booked"], schedule_id))
                cleanup.commit()
            finally:
                cleanup.close()
            for order_id in order_ids:
                if order_id in self.created_orders:
                    self.created_orders.remove(order_id)

    def test_historical_dispatch_cannot_complete(self):
        order_id = self._new_order()
        dispatch_id = self._dispatch(order_id)
        conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
        try:
            with conn.cursor() as cur:
                reassign_dispatch(cur, dispatch_id, "测试历史派单")
            conn.commit()
            with conn.cursor() as cur:
                with self.assertRaises(OrderError):
                    complete_dispatch(cur, dispatch_id, "不应完成", "社区管理员", None)
            conn.rollback()
        finally:
            conn.close()

    def test_schedule_update_rejects_overlapping_shift(self):
        conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
        try:
            with conn.cursor() as cur:
                cur.execute("""SELECT morning.schedule_id
                                 FROM schedule morning
                                 JOIN schedule afternoon
                                   ON afternoon.caregiver_id=morning.caregiver_id
                                  AND afternoon.work_date=morning.work_date
                                  AND afternoon.shift='下午'
                                WHERE morning.shift='上午'
                                LIMIT 1""")
                row = cur.fetchone()
                self.assertIsNotNone(row)
                with self.assertRaises(pymysql.err.OperationalError) as caught:
                    cur.execute("UPDATE schedule SET shift='全天' WHERE schedule_id=%s",
                                (row["schedule_id"],))
            conn.rollback()
            self.assertEqual(caught.exception.args[0], 1644)
        finally:
            conn.close()

    def test_expired_caregiver_is_rejected_by_trigger(self):
        order_id = self._new_order()
        conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
        try:
            with conn.cursor() as cur:
                with self.assertRaises(pymysql.err.OperationalError) as caught:
                    dispatch_order(cur, order_id, 8)
            conn.rollback()
            self.assertEqual(caught.exception.args[0], 1644)
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n FROM dispatch WHERE order_id=%s", (order_id,))
                self.assertEqual(cur.fetchone()["n"], 0)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()

