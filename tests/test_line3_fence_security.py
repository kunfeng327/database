# -*- coding: utf-8 -*-
"""签到签退的归属校验与后端围栏判定（backend-fix-plan §4、§5）。

验收：护工不能签退/代签他人记录；不能重复签退；不存在的 ID 有明确错误；
非法或缺失坐标被拒绝；客户端即使自报「通过」也不影响后端结论。
需要可用的 MySQL（默认 elder_care，可用 MYSQL_DB 指向独立测试库）。
"""
import datetime as dt
import os
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "src" / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("MYSQL_DB", "elder_care")

import pymysql  # noqa: E402

from db import DB_CONFIG  # noqa: E402
from line3_dao import (  # noqa: E402
    Line3Error,
    Line3PermissionDenied,
    checkin_work_hour,
    checkout_work_hour,
    haversine_meters,
    parse_longitude_latitude,
    verify_fence,
)

# 幸福社区（1 号）服务点 116.305,39.990，围栏半径 2.5km
AT_CENTER = {"longitude": 116.3050, "latitude": 39.9900}
INSIDE = {"longitude": 116.3150, "latitude": 39.9900}     # 约 850m
OUTSIDE = {"longitude": 116.3400, "latitude": 39.9900}    # 约 2.9km
FAR = {"longitude": 116.9000, "latitude": 39.9900}
ORDER_ID = 8            # 种子订单：陈桂香（幸福社区），明天 09:00，居家保洁
OWNER = 12              # 郑丽娟：有该时段排班与项目资质
OTHER = 10              # 马桂香：同样有排班与资质，用于验证归属校验


def run(fn):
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


@pytest.fixture
def signed_in():
    """为 12 号护工准备一条「订单 8 → 当前派单 → 已签到未签退」的工时记录。"""
    run(lambda cur: cur.execute("UPDATE service_order SET status='已派单' WHERE order_id=%s", (ORDER_ID,)))
    run(lambda cur: cur.execute(
        "INSERT INTO dispatch (dispatch_id, order_id, caregiver_id, dispatch_time, is_current)"
        " VALUES (9999, %s, %s, NOW(), 1)", (ORDER_ID, OWNER)))
    t_in = dt.datetime.now().replace(microsecond=0)
    work_hour_id = run(lambda cur: checkin_work_hour(
        cur, "护工", OWNER, 9999, t_in, "幸福社区3号楼", **AT_CENTER))["work_hour_id"]
    yield work_hour_id, t_in
    run(_cleanup)


def _cleanup(cur):
    cur.execute("DELETE FROM work_hour WHERE dispatch_id = 9999")
    cur.execute("DELETE FROM dispatch WHERE dispatch_id = 9999")
    cur.execute(
        """UPDATE schedule s JOIN service_order o ON o.order_id = %s
              SET s.booked = GREATEST(s.booked - 1, 0)
            WHERE s.caregiver_id = %s AND s.work_date = DATE(o.appoint_time)
              AND (s.shift = '全天' OR s.shift =
                   (CASE WHEN TIME(o.appoint_time) < '12:00:00' THEN '上午' ELSE '下午' END))""",
        (ORDER_ID, OWNER),
    )
    cur.execute("UPDATE service_order SET status='待派单' WHERE order_id = %s", (ORDER_ID,))


def _checkout_time(work_hour_id):
    def fn(cur):
        cur.execute("SELECT checkout_time FROM work_hour WHERE work_hour_id=%s", (work_hour_id,))
        return cur.fetchone()["checkout_time"]
    return run(fn)


def checkout(work_hour_id, role="护工", caregiver_id=OWNER, coords=None, minutes=90, **extra):
    t_out = dt.datetime.now().replace(microsecond=0) + dt.timedelta(minutes=minutes)
    return run(lambda cur: checkout_work_hour(
        cur, work_hour_id, role, caregiver_id, t_out, **(coords or INSIDE)))


# ---------------------------------------------------------------- 归属与状态
def test_worker_cannot_check_in_for_another_caregiver(signed_in):
    with pytest.raises(Line3PermissionDenied):
        run(lambda cur: checkin_work_hour(
            cur, "护工", OTHER, 9999, dt.datetime.now(), "代签", **INSIDE))


def test_worker_cannot_check_out_another_caregivers_record(signed_in):
    work_hour_id, _ = signed_in
    with pytest.raises(Line3PermissionDenied):
        checkout(work_hour_id, caregiver_id=OTHER)
    assert _checkout_time(work_hour_id) is None


def test_community_admin_may_check_out_on_behalf(signed_in):
    work_hour_id, _ = signed_in
    result = checkout(work_hour_id, role="社区管理员", caregiver_id=None)
    assert result["review_status"] == "自动认定"


def test_double_checkout_is_rejected(signed_in):
    work_hour_id, _ = signed_in
    checkout(work_hour_id)
    with pytest.raises(Line3Error, match="已签退"):
        checkout(work_hour_id, minutes=120)


def test_unknown_work_hour_gives_clear_error():
    with pytest.raises(Line3Error, match="工时记录不存在"):
        checkout(987654)


def test_duplicate_checkin_is_rejected(signed_in):
    with pytest.raises(Line3Error, match="已签到"):
        run(lambda cur: checkin_work_hour(
            cur, "护工", OWNER, 9999, dt.datetime.now(), "重复签到", **INSIDE))


# ---------------------------------------------------------------- 围栏由后端判定
def test_inside_fence_is_auto_accepted(signed_in):
    work_hour_id, _ = signed_in
    result = checkout(work_hour_id, coords=INSIDE)
    assert result["fence_result"] == "通过"
    assert result["review_status"] == "自动认定"
    assert 800 < float(result["fence_distance_m"]) < 900


def test_outside_fence_goes_to_manual_review(signed_in):
    work_hour_id, _ = signed_in
    result = checkout(work_hour_id, coords=OUTSIDE)
    assert result["fence_result"] == "围栏外异常"
    assert result["review_status"] == "待人工复核"
    assert float(result["valid_hours"]) == 0


def test_checkin_outside_fence_keeps_exception_even_if_checkout_inside():
    run(lambda cur: cur.execute("UPDATE service_order SET status='已派单' WHERE order_id=%s", (ORDER_ID,)))
    run(lambda cur: cur.execute(
        "INSERT INTO dispatch (dispatch_id, order_id, caregiver_id, dispatch_time, is_current)"
        " VALUES (9999, %s, %s, NOW(), 1)", (ORDER_ID, OWNER)))
    try:
        checked = run(lambda cur: checkin_work_hour(
            cur, "护工", OWNER, 9999, dt.datetime.now(), "围栏外签到", **FAR))
        assert checked["fence_result"] == "围栏外异常"
        result = checkout(checked["work_hour_id"], coords=INSIDE)
        assert result["fence_result"] == "围栏外异常"
        assert result["review_status"] == "待人工复核"
    finally:
        run(_cleanup)


@pytest.mark.parametrize("coords", [
    {"longitude": None, "latitude": None},
    {"longitude": 116.305, "latitude": None},
    {"longitude": "abc", "latitude": 39.99},
    {"longitude": 200, "latitude": 39.99},
    {"longitude": 116.305, "latitude": 95},
    {"longitude": float("nan"), "latitude": 39.99},
    {"longitude": True, "latitude": 39.99},
])
def test_missing_or_invalid_coordinates_are_rejected(signed_in, coords):
    work_hour_id, _ = signed_in
    with pytest.raises(Line3Error):
        checkout(work_hour_id, coords=coords)
    assert _checkout_time(work_hour_id) is None


def test_community_without_coordinates_rejects_instead_of_passing():
    """社区服务点坐标缺失时拒绝签到，而不是默认通过。"""
    run(lambda cur: cur.execute("UPDATE service_order SET status='已派单' WHERE order_id=%s", (ORDER_ID,)))
    run(lambda cur: cur.execute(
        "INSERT INTO dispatch (dispatch_id, order_id, caregiver_id, dispatch_time, is_current)"
        " VALUES (9999, %s, %s, NOW(), 1)", (ORDER_ID, OWNER)))
    try:
        def fn(cur):
            cur.execute("UPDATE community SET longitude=NULL, latitude=NULL WHERE community_id=1")
            try:
                with pytest.raises(Line3Error, match="未配置服务点坐标"):
                    checkin_work_hour(cur, "护工", OWNER, 9999, dt.datetime.now(), "x", **AT_CENTER)
            finally:
                cur.execute(
                    "UPDATE community SET longitude=116.305, latitude=39.990 WHERE community_id=1")
        run(fn)
        def count(cur):
            cur.execute("SELECT COUNT(*) AS n FROM work_hour WHERE dispatch_id=9999")
            return cur.fetchone()["n"]
        assert run(count) == 0
    finally:
        run(_cleanup)


# ---------------------------------------------------------------- 纯函数（不依赖数据库）
def test_haversine_matches_known_distance():
    # 幸福社区服务点 -> 阳光社区服务点 约 1.3km
    distance = haversine_meters(116.305, 39.990, 116.312, 39.981)
    assert 1100 < distance < 1500


def test_verify_fence_boundary():
    assert verify_fence(116.305, 39.990, 116.305, 39.990, 2500)[0] == "通过"
    result, distance = verify_fence(116.340, 39.990, 116.305, 39.990, 2500)
    assert result == "围栏外异常" and distance > 2500


@pytest.mark.parametrize("lng,lat", [(180, 90), (-180, -90), (0, 0)])
def test_coordinate_range_accepts_bounds(lng, lat):
    assert parse_longitude_latitude(lng, lat) == (float(lng), float(lat))


@pytest.mark.parametrize("lng,lat", [(180.1, 0), (0, -90.1), ("x", 0), (None, 0), (float("inf"), 0)])
def test_coordinate_range_rejects_out_of_bounds(lng, lat):
    with pytest.raises(Line3Error):
        parse_longitude_latitude(lng, lat)


# ---------------------------------------------------------------- 前端依赖的查询接口
def _session(username):
    """用测试客户端登录，返回 (client, csrf_token)。"""
    import sys
    sys.path.insert(0, str(BACKEND))
    from app import app
    client = app.test_client()
    response = client.post("/api/login", json={"username": username, "password": "123456"})
    assert response.status_code == 200, response.get_json()
    return client, response.get_json()["data"]["csrf_token"]


@pytest.mark.parametrize("username", ["hugong", "shequ"])
def test_work_hour_and_pending_endpoints_return_fence_reference(username):
    """前端签退要用工时列表里的服务点坐标，签到要用待签到列表里的坐标；两者都必须能正常返回。"""
    client, token = _session(username)
    hours = client.get("/api/line3/work-hours").get_json()
    assert hours["ok"], hours
    for row in hours["data"]:
        assert {"fence_lng", "fence_lat", "fence_radius_km"} <= set(row), row

    pending = client.get("/api/line3/pending-checkin").get_json()
    assert pending["ok"], pending
    for row in pending["data"]:
        assert {"fence_lng", "fence_lat", "fence_radius_km"} <= set(row), row
        assert row["fence_radius_km"] is not None and row["fence_radius_km"] > 0


def test_communities_endpoint_returns_fence_reference():
    client, _token = _session("shequ")
    communities = client.get("/api/communities").get_json()
    assert communities["ok"], communities
    assert communities["data"][0]["longitude"] is not None
    assert communities["data"][0]["service_radius_km"] > 0
