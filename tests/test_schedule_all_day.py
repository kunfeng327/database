# -*- coding: utf-8 -*-
"""全天排班匹配与排班容量并发控制（backend-fix-plan §7）。

规则：全天排班的 capacity 是上午+下午的合计容量；上午订单匹配上午或全天，
下午订单匹配下午或全天。推荐护工、派单校验（触发器）、容量增减使用同一规则。
需要可用的 MySQL（默认 elder_care，可用 MYSQL_DB 指向独立测试库）。
"""
import datetime as dt
import os
import sys
import threading
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "src" / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("MYSQL_DB", "elder_care")

import pymysql  # noqa: E402

from db import DB_CONFIG  # noqa: E402
from order_dao import OrderError, dispatch_order, reassign_dispatch, recommend_caregivers  # noqa: E402

CAREGIVER = 6          # 赵春梅：在岗、证书有效、承接居家保洁、服务区域含幸福社区
DAY = dt.date.today() + dt.timedelta(days=10)     # 种子只排到未来 6 天，第 10 天为空
ITEM = 4               # 居家保洁
ELDER = 1              # 陈桂香（幸福社区，评估有效）


def connect():
    return pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)


def run(fn):
    """单事务执行 fn(cursor)，异常时回滚并原样抛出。"""
    conn = connect()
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


def add_schedule(shift, capacity, booked=0):
    run(lambda cur: cur.execute(
        "INSERT INTO schedule (caregiver_id, work_date, shift, capacity, booked, status)"
        " VALUES (%s, %s, %s, %s, %s, '开放')", (CAREGIVER, DAY, shift, capacity, booked)))


def new_order(hour):
    appoint = dt.datetime.combine(DAY, dt.time(hour, 0)).strftime("%Y-%m-%d %H:%M")

    def insert(cur):
        cur.execute(
            "INSERT INTO service_order (elder_id, item_id, appoint_time, address, channel, amount, status)"
            " VALUES (%s, %s, %s, '测试地址', '社区代下单', 80.00, '待派单')",
            (ELDER, ITEM, appoint))
        return cur.lastrowid

    return run(insert)


def booked(shift):
    def select(cur):
        cur.execute(
            "SELECT booked FROM schedule WHERE caregiver_id=%s AND work_date=%s AND shift=%s",
            (CAREGIVER, DAY, shift))
        return cur.fetchone()["booked"]
    return run(select)


def order_status(order_id):
    def select(cur):
        cur.execute("SELECT status FROM service_order WHERE order_id=%s", (order_id,))
        return cur.fetchone()["status"]
    return run(select)


def recommended(order_id):
    return sorted(r["caregiver_id"] for r in run(lambda cur: recommend_caregivers(cur, order_id)))


@pytest.fixture(autouse=True)
def clean_slate():
    yield
    run(_cleanup)


def _cleanup(cur):
    cur.execute(
        """DELETE d FROM dispatch d JOIN service_order o ON o.order_id=d.order_id
          WHERE o.address='测试地址' AND o.item_id=%s AND DATE(o.appoint_time)=%s""",
        (ITEM, DAY))
    cur.execute(
        "DELETE FROM service_order WHERE address='测试地址' AND item_id=%s AND DATE(appoint_time)=%s",
        (ITEM, DAY))
    cur.execute("DELETE FROM schedule WHERE caregiver_id=%s AND work_date=%s", (CAREGIVER, DAY))


# ---------------------------------------------------------------- 全天排班匹配
def test_all_day_schedule_serves_both_morning_and_afternoon_orders():
    add_schedule("全天", capacity=2)
    morning, afternoon = new_order(9), new_order(15)

    assert recommended(morning) == [CAREGIVER]      # 上午订单匹配全天
    assert recommended(afternoon) == [CAREGIVER]    # 下午订单匹配全天
    assert run(lambda cur: dispatch_order(cur, morning, CAREGIVER))["shift"] == "全天"
    assert run(lambda cur: dispatch_order(cur, afternoon, CAREGIVER))["shift"] == "全天"
    assert booked("全天") == 2                       # 合计容量：上午+下午共用


def test_all_day_capacity_is_shared_and_not_overbooked():
    add_schedule("全天", capacity=1)
    morning, afternoon = new_order(9), new_order(15)
    run(lambda cur: dispatch_order(cur, morning, CAREGIVER))

    assert recommended(afternoon) == []              # 已接满，不再推荐
    with pytest.raises(OrderError, match="已接满"):
        run(lambda cur: dispatch_order(cur, afternoon, CAREGIVER))
    assert booked("全天") == 1


def test_half_day_schedule_does_not_serve_other_half():
    add_schedule("上午", capacity=3)
    morning, afternoon = new_order(9), new_order(15)

    assert recommended(morning) == [CAREGIVER]
    assert recommended(afternoon) == []
    with pytest.raises(OrderError, match="没有对应班次"):
        run(lambda cur: dispatch_order(cur, afternoon, CAREGIVER))


def test_reassign_releases_all_day_capacity():
    add_schedule("全天", capacity=1)
    order_id = new_order(9)
    dispatch_id = run(lambda cur: dispatch_order(cur, order_id, CAREGIVER))["dispatch_id"]
    assert booked("全天") == 1

    run(lambda cur: reassign_dispatch(cur, dispatch_id, "测试改派"))
    assert booked("全天") == 0
    # 释放后同一天的下午订单也能占用这份容量
    afternoon = new_order(15)
    assert run(lambda cur: dispatch_order(cur, afternoon, CAREGIVER))["shift"] == "全天"


def test_closed_schedule_is_rejected():
    add_schedule("全天", capacity=3)
    run(lambda cur: cur.execute(
        "UPDATE schedule SET status='关闭' WHERE caregiver_id=%s AND work_date=%s AND shift='全天'",
        (CAREGIVER, DAY)))
    order_id = new_order(9)
    assert recommended(order_id) == []
    with pytest.raises(OrderError, match="已关闭"):
        run(lambda cur: dispatch_order(cur, order_id, CAREGIVER))


def test_database_trigger_enforces_same_rule_on_direct_insert():
    """绕过应用层直接写 dispatch：全天排班接满后由触发器 SIGNAL 拒绝。"""
    add_schedule("全天", capacity=1)
    first, second = new_order(9), new_order(15)
    run(lambda cur: dispatch_order(cur, first, CAREGIVER))

    def insert(cur):
        cur.execute("INSERT INTO dispatch (order_id, caregiver_id) VALUES (%s, %s)", (second, CAREGIVER))

    with pytest.raises(pymysql.err.OperationalError) as caught:
        run(insert)
    assert caught.value.args[0] == 1644
    assert "已接满" in caught.value.args[1]
    assert booked("全天") == 1


# ---------------------------------------------------------------- 并发容量控制
def test_concurrent_dispatches_never_exceed_capacity():
    add_schedule("上午", capacity=1)
    orders = [new_order(9), new_order(10)]
    barrier = threading.Barrier(len(orders))
    results, errors = [], []

    def worker(order_id):
        conn = connect()
        try:
            with conn.cursor() as cur:
                barrier.wait(timeout=10)        # 尽量让两个事务同时开始
                dispatch_order(cur, order_id, CAREGIVER)
            conn.commit()
            results.append(order_id)
        except Exception as exc:                # noqa: BLE001 - 记录失败原因供断言
            conn.rollback()
            errors.append(str(exc))
        finally:
            conn.close()

    threads = [threading.Thread(target=worker, args=(order_id,)) for order_id in orders]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert len(results) == 1, (results, errors)
    assert len(errors) == 1
    assert booked("上午") == 1
    other = [o for o in orders if o != results[0]][0]
    assert order_status(results[0]) == "已派单"
    assert order_status(other) == "待派单"


def test_seed_booked_matches_current_dispatches_per_shift():
    """ booked 必须等于对应班次上的当前派单数（种子同步语句与运行期触发器同一口径）。"""
    def mismatched(cur):
        cur.execute(
            """SELECT s.schedule_id, s.booked, COUNT(DISTINCT o.order_id) AS active_dispatch_count
                 FROM schedule s
                 LEFT JOIN dispatch d ON d.caregiver_id=s.caregiver_id AND d.is_current=1
                 LEFT JOIN service_order o
                   ON o.order_id=d.order_id AND o.status IN ('已派单','服务中')
                  AND DATE(o.appoint_time)=s.work_date
                  AND (s.shift='全天' OR s.shift=
                       (CASE WHEN TIME(o.appoint_time)<'12:00:00' THEN '上午' ELSE '下午' END))
                GROUP BY s.schedule_id, s.booked
               HAVING s.booked <> COUNT(DISTINCT o.order_id)""")
        return cur.fetchall()

    assert list(run(mismatched)) == []
