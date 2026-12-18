# -*- coding: utf-8 -*-
"""照护计划暂停原因（backend-fix-plan §10）。

验收：评估过期的计划可在复评后恢复；人工暂停的计划保持暂停；已结束计划不恢复；
原因待确认的旧数据不自动恢复。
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

from care_plan_dao import create_care_plan, update_care_plan  # noqa: E402
from db import DB_CONFIG  # noqa: E402
from elder_dao import pause_expired_plans, record_assessment  # noqa: E402

# 种子：6 号计划（老人 7）人工暂停；9 号计划（老人 10）、11 号计划（老人 13）因评估过期暂停
MANUAL_PLAN, MANUAL_ELDER = 6, 7
EXPIRED_PLAN, EXPIRED_ELDER = 9, 10
ENDED_PLAN, ENDED_ELDER = 19, 2


def run(fn):
    conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
    try:
        with conn.cursor() as cur:
            result = fn(cur)
        conn.commit()
        return result
    finally:
        conn.close()


def plan(plan_id):
    def select(cur):
        cur.execute("SELECT status, pause_reason FROM care_plan WHERE plan_id=%s", (plan_id,))
        return cur.fetchone()
    return run(select)


class PauseReasonTest(unittest.TestCase):
    def setUp(self):
        run(lambda cur: cur.execute(
            "UPDATE care_plan SET status='暂停', pause_reason='评估过期' WHERE plan_id=%s", (EXPIRED_PLAN,)))
        run(lambda cur: cur.execute(
            "UPDATE care_plan SET status='暂停', pause_reason='人工暂停' WHERE plan_id=%s", (MANUAL_PLAN,)))
        run(lambda cur: cur.execute(
            "UPDATE care_plan SET status='结束', pause_reason=NULL WHERE plan_id=%s", (ENDED_PLAN,)))
        # 老人 10、13 的种子评估已过期；复评会新增评估记录，测试后删除
        run(lambda cur: cur.execute(
            "DELETE FROM assessment WHERE elder_id IN (%s, %s) AND assessor='暂停原因测试'",
            (EXPIRED_ELDER, 13)))

    def tearDown(self):
        self.setUp()

    def assess(self, elder_id):
        return run(lambda cur: record_assessment(
            cur, elder_id, {"scale": "ADL", "score": 90}, "暂停原因测试"))

    def test_manual_pause_is_not_resumed_by_reevaluation(self):
        result = self.assess(MANUAL_ELDER)
        self.assertEqual(result["resumed_plans"], 0)
        self.assertEqual(plan(MANUAL_PLAN), {"status": "暂停", "pause_reason": "人工暂停"})

    def test_expired_pause_is_resumed_and_reason_cleared(self):
        result = self.assess(EXPIRED_ELDER)
        self.assertEqual(result["resumed_plans"], 1)
        self.assertEqual(plan(EXPIRED_PLAN), {"status": "生效", "pause_reason": None})

    def test_ended_plan_is_not_resumed(self):
        run(lambda cur: cur.execute(
            "UPDATE care_plan SET end_date=DATE_SUB(CURDATE(), INTERVAL 1 DAY) WHERE plan_id=%s",
            (EXPIRED_PLAN,)))
        try:
            self.assertEqual(self.assess(EXPIRED_ELDER)["resumed_plans"], 0)
            self.assertEqual(plan(EXPIRED_PLAN), {"status": "暂停", "pause_reason": "评估过期"})
        finally:
            run(lambda cur: cur.execute(
                "UPDATE care_plan SET end_date=DATE_ADD(CURDATE(), INTERVAL 350 DAY) WHERE plan_id=%s",
                (EXPIRED_PLAN,)))

    def test_unconfirmed_legacy_reason_is_not_resumed(self):
        run(lambda cur: cur.execute(
            "UPDATE care_plan SET pause_reason='待确认' WHERE plan_id=%s", (EXPIRED_PLAN,)))
        self.assertEqual(self.assess(EXPIRED_ELDER)["resumed_plans"], 0)
        self.assertEqual(plan(EXPIRED_PLAN)["status"], "暂停")

    def test_system_pause_records_reason_and_restore(self):
        """评估有效时计划生效 → 评估过期 → 系统暂停（原因=评估过期）→ 复评恢复。"""
        SEED_EXPIRE = "DATE_SUB(CURDATE(), INTERVAL 55 DAY)"

        def set_assessment_expire(expr):
            run(lambda cur: cur.execute(
                f"UPDATE assessment SET expire_date={expr} WHERE assessment_id=11"))

        def set_plan_active(active):
            run(lambda cur: cur.execute(
                "UPDATE care_plan SET status=%s, pause_reason=NULL WHERE plan_id=%s",
                ("生效" if active else "暂停", EXPIRED_PLAN)))

        set_assessment_expire("DATE_ADD(CURDATE(), INTERVAL 100 DAY)")
        set_plan_active(True)
        try:
            set_assessment_expire("DATE_SUB(CURDATE(), INTERVAL 1 DAY)")
            self.assertGreaterEqual(run(pause_expired_plans)["paused_plans"], 1)
            self.assertEqual(plan(EXPIRED_PLAN), {"status": "暂停", "pause_reason": "评估过期"})
            set_assessment_expire(SEED_EXPIRE)
            self.assertEqual(self.assess(EXPIRED_ELDER)["resumed_plans"], 1)
            self.assertEqual(plan(EXPIRED_PLAN), {"status": "生效", "pause_reason": None})
        finally:
            set_assessment_expire(SEED_EXPIRE)
            set_plan_active(False)

    def test_manual_pause_through_dao_sets_reason_and_restore_clears_it(self):
        created = run(lambda cur: create_care_plan(cur, {
            "elder_id": MANUAL_ELDER, "package_name": "探访关爱包", "frequency": "每周1次",
            "start_date": "2026-01-01", "end_date": "2099-12-31", "status": "暂停"}))
        plan_id = created["plan_id"]
        try:
            self.assertEqual(plan(plan_id)["pause_reason"], "人工暂停")
            run(lambda cur: update_care_plan(cur, plan_id, {"status": "结束"}))
            self.assertEqual(plan(plan_id), {"status": "结束", "pause_reason": None})
        finally:
            run(lambda cur: cur.execute("DELETE FROM care_plan WHERE plan_id=%s", (plan_id,)))

    def test_existing_paused_plans_in_seed_carry_reason(self):
        self.assertEqual(plan(11), {"status": "暂停", "pause_reason": "评估过期"})
        self.assertEqual(plan(MANUAL_PLAN)["pause_reason"], "人工暂停")


if __name__ == "__main__":
    unittest.main()
