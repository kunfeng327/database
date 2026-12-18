# -*- coding: utf-8 -*-
"""体征修改后重算异常标记（§11）与护工评分汇总覆盖增删改（§12）。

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

from db import DB_CONFIG  # noqa: E402


def execute(sql, args=()):
    """执行一条写语句，返回 lastrowid。"""
    def run_sql(cur):
        cur.execute(sql, args)
        return cur.lastrowid
    return _run(run_sql)


def one(sql, args=()):
    """执行查询，返回第一行（dict）。"""
    return _run(lambda cur: _fetch_one(cur, sql, args))


def all_rows(sql, args=()):
    def fetch(cur):
        cur.execute(sql, args)
        return list(cur.fetchall())
    return _run(fetch)


def _fetch_one(cur, sql, args):
    cur.execute(sql, args)
    return cur.fetchone()


def _run(fn):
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


class VitalSignRecalcTest(unittest.TestCase):
    """设备 1 / 老人 1：插入体征，再修改指标值或指标类型。"""
    def setUp(self):
        self.vital_id = execute(
            "INSERT INTO vital_sign (device_id, elder_id, collect_time, metric_type, metric_value,"
            " data_source) VALUES (1, 1, NOW(), '心率', 80, '自动采集')")

    def tearDown(self):
        execute("DELETE FROM vital_sign WHERE vital_id=%s", (self.vital_id,))

    def flag(self):
        return one("SELECT abnormal_flag FROM vital_sign WHERE vital_id=%s",
                   (self.vital_id,))["abnormal_flag"]

    def update(self, **fields):
        assignments = ",".join(f"{field}=%s" for field in fields)
        execute(f"UPDATE vital_sign SET {assignments} WHERE vital_id=%s",
                tuple(fields.values()) + (self.vital_id,))

    def test_insert_flags_by_threshold(self):
        self.assertEqual(self.flag(), "正常")

    def test_value_change_recomputes_flag(self):
        self.update(metric_value=120)
        self.assertEqual(self.flag(), "待确认")
        self.update(metric_value=75)
        self.assertEqual(self.flag(), "正常")

    def test_type_change_recomputes_with_new_threshold(self):
        self.update(metric_type="血氧", metric_value=96)
        self.assertEqual(self.flag(), "正常")
        self.update(metric_value=90)
        self.assertEqual(self.flag(), "待确认")

    def test_unrelated_update_keeps_flag(self):
        """只改数据来源时不重算：种子 3 号记录带「异常」标记（168 超出待确认口径），应保持不变。"""
        self.update(data_source="人工录入")
        self.assertEqual(self.flag(), "正常")

        sql = "SELECT abnormal_flag FROM vital_sign WHERE vital_id=3"
        self.assertEqual(one(sql)["abnormal_flag"], "异常")
        execute("UPDATE vital_sign SET data_source='人工录入' WHERE vital_id=3")
        try:
            self.assertEqual(one(sql)["abnormal_flag"], "异常")
        finally:
            execute("UPDATE vital_sign SET data_source='自动采集' WHERE vital_id=3")


class CaregiverRatingRecalcTest(unittest.TestCase):
    """21 号（马桂兰）与 30 号（曹建华）在种子中都没有抽查记录，评分均为初始值 4.8。"""
    FIRST, SECOND = 21, 30
    INSPECTOR = "触发器测试"

    def setUp(self):
        self.cleanup()

    def tearDown(self):
        self.cleanup()

    def cleanup(self):
        execute("DELETE FROM quality_inspection WHERE inspector=%s", (self.INSPECTOR,))
        for caregiver_id in (self.FIRST, self.SECOND):
            execute("UPDATE caregiver SET rating=4.8, rating_sum=0, rating_cnt=0 WHERE caregiver_id=%s",
                    (caregiver_id,))

    def summary(self, caregiver_id):
        row = one("SELECT rating, rating_sum, rating_cnt FROM caregiver WHERE caregiver_id=%s",
                  (caregiver_id,))
        return float(row["rating"]), int(row["rating_sum"]), int(row["rating_cnt"])

    def add(self, score, caregiver_id):
        return execute(
            """INSERT INTO quality_inspection
                 (order_id, caregiver_id, inspection_method, score, inspection_status,
                  rectification_status, inspector, inspected_at)
               VALUES (NULL, %s, '电话回访', %s, '已抽查', '无需整改', %s, NOW())""",
            (caregiver_id, score, self.INSPECTOR))

    def test_insert_accumulates(self):
        self.add(80, self.FIRST)
        self.assertEqual(self.summary(self.FIRST), (4.0, 80, 1))
        self.add(90, self.FIRST)
        self.assertEqual(self.summary(self.FIRST), (4.3, 170, 2))      # 85 / 20 = 4.25 → 4.3

    def test_update_of_existing_score_is_not_double_counted(self):
        second = self.add(80, self.FIRST)
        self.add(90, self.FIRST)
        execute("UPDATE quality_inspection SET score=100 WHERE inspection_id=%s", (second,))
        self.assertEqual(self.summary(self.FIRST), (4.8, 190, 2))       # (100+90)/2=95→4.8；不是把新分数再累加成 270

    def test_changing_caregiver_recalculates_both(self):
        moved = self.add(100, self.FIRST)
        execute("UPDATE quality_inspection SET caregiver_id=%s WHERE inspection_id=%s",
                (self.SECOND, moved))
        self.assertEqual(self.summary(self.FIRST), (5.0, 0, 0))         # 无评分：次数与累计清零，评分保留
        self.assertEqual(self.summary(self.SECOND), (5.0, 100, 1))

    def test_delete_recalculates(self):
        low = self.add(60, self.FIRST)
        high = self.add(100, self.FIRST)
        self.assertEqual(self.summary(self.FIRST), (4.0, 160, 2))
        execute("DELETE FROM quality_inspection WHERE inspection_id=%s", (low,))
        self.assertEqual(self.summary(self.FIRST), (5.0, 100, 1))
        execute("DELETE FROM quality_inspection WHERE inspection_id=%s", (high,))
        self.assertEqual(self.summary(self.FIRST), (5.0, 0, 0))

    def test_pending_inspection_without_score_does_not_affect_rating(self):
        pending = execute(
            """INSERT INTO quality_inspection
                 (order_id, caregiver_id, inspection_method, inspection_status, inspector, inspected_at)
               VALUES (NULL, %s, '电话回访', '待抽查', %s, NOW())""", (self.FIRST, self.INSPECTOR))
        self.assertEqual(self.summary(self.FIRST), (4.8, 0, 0))
        execute(
            """UPDATE quality_inspection SET inspection_status='已抽查', score=95,
                   rectification_status='无需整改' WHERE inspection_id=%s""", (pending,))
        self.assertEqual(self.summary(self.FIRST), (4.8, 95, 1))        # 95/20 = 4.75 → 4.8

    def test_seed_ratings_match_inspection_details(self):
        mismatched = all_rows(
            """SELECT cg.caregiver_id
                 FROM caregiver cg
                 LEFT JOIN quality_inspection qi
                   ON qi.caregiver_id = cg.caregiver_id AND qi.score IS NOT NULL
                GROUP BY cg.caregiver_id, cg.rating, cg.rating_sum, cg.rating_cnt
               HAVING cg.rating_cnt <> COUNT(qi.score)
                   OR cg.rating_sum <> COALESCE(SUM(qi.score), 0)
                   OR (COUNT(qi.score) > 0
                       AND cg.rating <> ROUND(SUM(qi.score) / COUNT(qi.score) / 20, 1))""")
        self.assertEqual(mismatched, [])


if __name__ == "__main__":
    unittest.main()
