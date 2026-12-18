# -*- coding: utf-8 -*-
"""应急事件超时定时升级（backend-fix-plan §9）。

验收：超时事件按规则升级；已响应事件不升级；重复执行不会重复升级。
需要可用的 MySQL（默认 elder_care，可用 MYSQL_DB 指向独立测试库）。
"""
import os
import sys
import threading
import time
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "src" / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("MYSQL_DB", "elder_care")

import pymysql  # noqa: E402

from app import app  # noqa: E402
from db import DB_CONFIG  # noqa: E402
from jobs import EscalationJob, escalate_overdue_emergencies, run_once  # noqa: E402

_next_event_id = 1001


def run(fn):
    conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
    try:
        with conn.cursor() as cur:
            result = fn(cur)
        conn.commit()
        return result
    finally:
        conn.close()


def clear_test_events():
    run(lambda cur: cur.execute("DELETE FROM emergency WHERE event_id >= 1000"))


def add_emergency(level, minutes_ago, status="待响应", escalated_ago=None):
    """造一条应急事件：发生 minutes_ago 分钟前；escalated_ago 表示最近一次升级在多少分钟前。"""
    global _next_event_id
    event_id = _next_event_id
    _next_event_id += 1

    def insert(cur):
        # 一次性 INSERT 写入全部字段：不能先插入再 UPDATE，否则会触发升级触发器
        cur.execute(
            """INSERT INTO emergency
                 (event_id, elder_id, trigger_source, event_level, occur_time, status,
                  escalated, escalated_at, escalated_from, responder)
               VALUES (%s, 1, '家属呼叫', %s, DATE_SUB(NOW(), INTERVAL %s MINUTE), %s, %s,
                       IF(%s IS NULL, NULL, DATE_SUB(NOW(), INTERVAL %s MINUTE)), %s, %s)""",
            (event_id, level, minutes_ago, status, 1 if escalated_ago is not None else 0,
             escalated_ago, escalated_ago,
             "一般" if escalated_ago is not None else None,
             "社区李干事" if status != "待响应" else None))

    run(insert)
    return event_id


def state(event_id):
    def select(cur):
        cur.execute(
            "SELECT event_level, status, escalated, escalated_from,"
            " escalated_at IS NOT NULL AS has_escalated_at"
            " FROM emergency WHERE event_id=%s", (event_id,))
        return cur.fetchone()
    return run(select)


def escalated_ids(result):
    """本次升级的测试事件（event_id >= 1000），不含种子事件。"""
    return sorted(r["event_id"] for r in result if r["event_id"] >= 1000)


class EscalationTest(unittest.TestCase):
    def setUp(self):
        clear_test_events()

    def tearDown(self):
        clear_test_events()

    def test_overdue_event_is_escalated_one_level(self):
        event_id = add_emergency("一般", 61)
        result = run(escalate_overdue_emergencies)
        self.assertEqual([r for r in result if r["event_id"] == event_id],
                         [{"event_id": event_id, "from_level": "一般", "to_level": "紧急"}])
        row = state(event_id)
        self.assertEqual((row["event_level"], row["status"], row["escalated"], row["escalated_from"]),
                         ("紧急", "待响应", 1, "一般"))
        self.assertTrue(row["has_escalated_at"])

    def test_event_within_deadline_is_untouched(self):
        event_id = add_emergency("一般", 30)
        run(escalate_overdue_emergencies)
        row = state(event_id)
        self.assertEqual((row["event_level"], row["escalated"]), ("一般", 0))

    def test_responded_and_top_level_events_are_not_escalated(self):
        responded = add_emergency("一般", 200, status="已响应")
        disposed = add_emergency("一般", 200, status="已处置")
        critical = add_emergency("危急", 300)
        result = run(escalate_overdue_emergencies)
        self.assertEqual([r["event_id"] for r in result if r["event_id"] >= 1000], [])
        self.assertEqual(state(responded)["event_level"], "一般")
        self.assertEqual(state(disposed)["event_level"], "一般")
        self.assertEqual(state(critical)["event_level"], "危急")

    def test_running_twice_does_not_escalate_twice(self):
        event_id = add_emergency("一般", 61)
        run(escalate_overdue_emergencies)
        self.assertEqual(escalated_ids(run(escalate_overdue_emergencies)), [])
        self.assertEqual(state(event_id)["event_level"], "紧急")     # 刚升级，新时限从此刻起算

    def test_deadline_is_measured_from_last_escalation(self):
        fresh = add_emergency("紧急", 100, escalated_ago=10)    # 升级才 10 分钟，未超 30 分钟
        stale = add_emergency("紧急", 100, escalated_ago=31)    # 升级已 31 分钟
        escalated = {r["event_id"] for r in run(escalate_overdue_emergencies)}
        self.assertIn(stale, escalated)
        self.assertNotIn(fresh, escalated)
        self.assertEqual(state(fresh)["event_level"], "紧急")
        self.assertEqual((state(stale)["event_level"], state(stale)["escalated_from"]), ("危急", "紧急"))

    def test_unescalated_urgent_event_uses_occur_time(self):
        event_id = add_emergency("紧急", 31)
        run(escalate_overdue_emergencies)
        self.assertEqual(state(event_id)["event_level"], "危急")

    def test_run_once_and_manual_endpoint(self):
        first = add_emergency("一般", 61)
        self.assertIn(first, escalated_ids(run_once()))

        second = add_emergency("一般", 70)
        client = app.test_client()
        token = "t" * 64
        with client.session_transaction() as sess:
            sess.update(uid=1, role="社区管理员", name="社区李干事", csrf_token=token)
        response = client.post("/api/maintenance/escalate-emergencies", headers={"X-CSRF-Token": token})
        self.assertEqual(response.status_code, 200, response.get_json())
        escalated = {r["event_id"] for r in response.get_json()["data"]}
        self.assertIn(second, escalated)
        self.assertNotIn(first, escalated)                       # 幂等：first 不会再升
        self.assertEqual(state(second)["event_level"], "紧急")

        with client.session_transaction() as sess:
            sess["role"] = "家属"
        self.assertEqual(client.post("/api/maintenance/escalate-emergencies",
                                     headers={"X-CSRF-Token": token}).status_code, 403)


class EscalationJobThreadTest(unittest.TestCase):
    def test_job_thread_runs_periodically_and_stops(self):
        calls = []

        def tick():
            calls.append(time.monotonic())

        job = EscalationJob(interval_seconds=0.02, tick=tick).start()
        deadline = time.monotonic() + 5
        while len(calls) < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
        job.stop()
        count_after_stop = len(calls)
        time.sleep(0.1)
        self.assertGreaterEqual(count_after_stop, 3)            # 周期执行，而非只跑一次
        self.assertEqual(len(calls), count_after_stop)          # stop 之后不再执行

    def test_job_survives_a_failing_tick(self):
        outcomes = []

        def flaky():
            if not outcomes:
                raise RuntimeError("数据库不可用")
            return "ok"

        job = EscalationJob(interval_seconds=0.01, tick=flaky)
        outcomes.append(job.tick())
        self.assertEqual(outcomes, [False])                     # 失败被吞掉并记日志
        outcomes.append(job.tick())
        self.assertEqual(outcomes, [False, True])

    def test_invalid_interval_is_rejected(self):
        with self.assertRaises(ValueError):
            EscalationJob(interval_seconds=0)


if __name__ == "__main__":
    unittest.main()
