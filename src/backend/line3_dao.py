# src/backend/line3_dao.py
# 线3（护工与排班）数据库持久层 DAO
import datetime as dt
import math

import pymysql
from db import DB_CONFIG

FENCE_PASS = "通过"
FENCE_FAIL = "围栏外异常"


def get_conn():
    return pymysql.connect(**DB_CONFIG)


class Line3Error(Exception):
    """线3 业务规则错误（400）。"""


class Line3PermissionDenied(Line3Error):
    """越权操作他人数据（403）。"""


# ---------------------------------------------------------------- 定位围栏（后端判定）
def parse_coordinate(value, name):
    """校验单个经纬度：必须是有限数值且在合法范围内，返回 float。"""
    if isinstance(value, bool) or value is None:
        raise Line3Error(f"{name}必须是数字")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise Line3Error(f"{name}必须是数字") from None
    if not math.isfinite(number):
        raise Line3Error(f"{name}必须是有效数字")
    return number


def parse_longitude_latitude(longitude, latitude):
    lng = parse_coordinate(longitude, "定位经度")
    lat = parse_coordinate(latitude, "定位纬度")
    if not -180 <= lng <= 180:
        raise Line3Error("定位经度应在 [-180, 180] 之间")
    if not -90 <= lat <= 90:
        raise Line3Error("定位纬度应在 [-90, 90] 之间")
    return lng, lat


def haversine_meters(lng1, lat1, lng2, lat2):
    """球面距离（米）。"""
    radius_m = 6371000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi, d_lambda = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = (math.sin(d_phi / 2) ** 2
         + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2)
    return 2 * radius_m * math.asin(math.sqrt(a))


def verify_fence(user_lng, user_lat, target_lng, target_lat, radius_m):
    """基于定位坐标的距离校验（课程 Demo 模拟，不等于定位不可伪造）。

    返回 (围栏结果, 距离米)。调用前必须已校验坐标范围。
    """
    distance = haversine_meters(user_lng, user_lat, target_lng, target_lat)
    return (FENCE_PASS if distance <= radius_m else FENCE_FAIL), round(distance, 1)


def _parse_time(value, name):
    if isinstance(value, dt.datetime):
        return value.replace(tzinfo=None)
    try:
        text = str(value).strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                return dt.datetime.strptime(text, fmt)
            except ValueError:
                continue
    except (TypeError, AttributeError):
        pass
    raise Line3Error(f"{name}格式应为 YYYY-MM-DD HH:MM")


def _fence_against_community(longitude, latitude, community, moment):
    """缺失定位不能默认通过；社区未配置服务点坐标时也拒绝，交由管理员补配置。"""
    lng, lat = parse_longitude_latitude(longitude, latitude)
    if community["longitude"] is None or community["latitude"] is None:
        raise Line3Error(
            f"「{community['name']}」未配置服务点坐标，无法进行{moment}围栏校验，请联系社区管理员")
    radius_m = float(community["service_radius_km"]) * 1000
    return lng, lat, verify_fence(
        lng, lat, float(community["longitude"]), float(community["latitude"]), radius_m)


# ---------------------------------------------------------------- 签到 / 签退（游标版，由路由统一管理事务）
def checkin_work_hour(cur, operator_role, operator_caregiver_id, dispatch_id,
                      checkin_time, checkin_location, longitude, latitude):
    """上门签到：校验派单归属 → 后端计算围栏 → 写入工时记录并同步到达时间。

    护工只能为自己名下的当前派单签到；社区管理员可代签。客户端不再提交围栏结论。
    """
    cur.execute(
        """SELECT d.caregiver_id, d.is_current, o.status,
                  c.name, c.longitude, c.latitude, c.service_radius_km,
                  (SELECT COUNT(*) FROM work_hour wh WHERE wh.dispatch_id = d.dispatch_id) AS checked_in
             FROM dispatch d
             JOIN service_order o ON o.order_id = d.order_id
             JOIN elder e ON e.elder_id = o.elder_id
             JOIN community c ON c.community_id = e.community_id
            WHERE d.dispatch_id = %s
            FOR UPDATE""",
        (dispatch_id,),
    )
    row = cur.fetchone()
    if not row or not row["is_current"]:
        raise Line3Error("有效派单记录不存在")
    if operator_role == "护工" and row["caregiver_id"] != operator_caregiver_id:
        raise Line3PermissionDenied("无权限为其他护工签到")
    if row["status"] not in ("已派单", "服务中"):
        raise Line3Error(f"订单当前状态为「{row['status']}」，不能签到")
    if row["checked_in"]:
        raise Line3Error("该派单已签到，不能重复签到")

    checkin_time = _parse_time(checkin_time, "签到时间")
    location = str(checkin_location or "").strip() or "现场定位签到"
    if len(location) > 100:
        raise Line3Error("签到位置描述不能超过 100 字")
    lng, lat, (fence, distance) = _fence_against_community(longitude, latitude, row, "签到")

    cur.execute(
        """INSERT INTO work_hour
           (caregiver_id, dispatch_id, checkin_time, checkin_location,
            checkin_lng, checkin_lat, fence_result, valid_hours, review_status)
           VALUES (%s, %s, %s, %s, %s, %s, %s, 0.00, '自动认定')""",
        (row["caregiver_id"], dispatch_id, checkin_time, location, lng, lat, fence),
    )
    work_hour_id = cur.lastrowid
    cur.execute(
        "UPDATE dispatch SET arrive_time = COALESCE(arrive_time, %s) WHERE dispatch_id = %s",
        (checkin_time, dispatch_id),
    )
    return {"work_hour_id": work_hour_id, "fence_result": fence,
            "fence_distance_m": distance}


def checkout_work_hour(cur, work_hour_id, operator_role, operator_caregiver_id,
                       checkout_time, longitude, latitude):
    """离场签退：锁定工时记录 → 校验归属与是否已签退 → 后端计算围栏 → 更新。

    签到或签退任一时刻在围栏外即记为「围栏外异常」，由触发器转人工复核并暂记 0 工时。
    """
    cur.execute(
        """SELECT wh.caregiver_id, wh.checkin_time, wh.checkout_time, wh.fence_result,
                  c.name, c.longitude, c.latitude, c.service_radius_km
             FROM work_hour wh
             JOIN dispatch d ON d.dispatch_id = wh.dispatch_id
             JOIN service_order o ON o.order_id = d.order_id
             JOIN elder e ON e.elder_id = o.elder_id
             JOIN community c ON c.community_id = e.community_id
            WHERE wh.work_hour_id = %s
            FOR UPDATE""",
        (work_hour_id,),
    )
    row = cur.fetchone()
    if not row:
        raise Line3Error("工时记录不存在")
    if operator_role == "护工" and row["caregiver_id"] != operator_caregiver_id:
        raise Line3PermissionDenied("不能签退其他护工的工时记录")
    if row["checkout_time"] is not None:
        raise Line3Error("该记录已签退，不能重复签退")

    checkout_time = _parse_time(checkout_time, "签退时间")
    if checkout_time < row["checkin_time"]:
        raise Line3Error("签退时间不能早于签到时间")
    lng, lat, (fence, distance) = _fence_against_community(longitude, latitude, row, "签退")
    if row["fence_result"] == FENCE_FAIL:
        fence = FENCE_FAIL

    # 再加 checkout_time IS NULL 条件，双重签退只会有一条成功
    cur.execute(
        """UPDATE work_hour
              SET checkout_time = %s, checkout_lng = %s, checkout_lat = %s,
                  fence_result = %s, fence_distance_m = %s
            WHERE work_hour_id = %s AND checkout_time IS NULL""",
        (checkout_time, lng, lat, fence, distance, work_hour_id),
    )
    if cur.rowcount == 0:
        raise Line3Error("该记录已签退，不能重复签退")
    cur.execute("SELECT * FROM work_hour WHERE work_hour_id = %s", (work_hour_id,))
    return cur.fetchone()


class Line3DAO:
    """护工档案、排班容量与工时签到签退持久层操作"""

    @staticmethod
    def list_schedule_capacity(work_date=None):
        """1. 查询护工未来7天开放排班及剩余接单量（调用视图 v_schedule_capacity）"""
        conn = get_conn()
        try:
            with conn.cursor(pymysql.cursors.DictCursor) as cur:
                if work_date:
                    sql = "SELECT * FROM v_schedule_capacity WHERE work_date = %s ORDER BY remaining DESC"
                    cur.execute(sql, (work_date,))
                else:
                    sql = "SELECT * FROM v_schedule_capacity ORDER BY work_date ASC, remaining DESC"
                    cur.execute(sql)
                return cur.fetchall()
        finally:
            conn.close()

    @staticmethod
    def list_cert_warnings():
        """2. 查询证书已过期或30天内即将到期的护工预警清单（调用视图 v_caregiver_cert_warning）"""
        conn = get_conn()
        try:
            with conn.cursor(pymysql.cursors.DictCursor) as cur:
                cur.execute("SELECT * FROM v_caregiver_cert_warning")
                return cur.fetchall()
        finally:
            conn.close()

    @staticmethod
    def create_schedule(caregiver_id, work_date, shift, capacity=4):
        """3. 机构负责人新增排班（受唯一约束 uk_sched 与跨班次触发器保护，事务提交）"""
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                sql = """
                    INSERT INTO schedule (caregiver_id, work_date, shift, capacity, booked, status)
                    VALUES (%s, %s, %s, %s, 0, '开放')
                """
                cur.execute(sql, (caregiver_id, work_date, shift, capacity))
                new_id = cur.lastrowid
            conn.commit()
            return new_id
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def get_monthly_work_summary():
        """6. 护工月度有效工时与质量综合汇总（多表聚合查询）"""
        conn = get_conn()
        try:
            with conn.cursor(pymysql.cursors.DictCursor) as cur:
                sql = """
                    SELECT cg.caregiver_id,
                           cg.name AS caregiver_name,
                           cg.agency,
                           cg.total_hours AS archive_total_hours,
                           COUNT(DISTINCT wh.work_hour_id) AS service_count,
                           COALESCE(SUM(wh.valid_hours), 0) AS total_valid_hours
                    FROM caregiver cg
                    LEFT JOIN work_hour wh
                           ON wh.caregiver_id = cg.caregiver_id
                          AND wh.review_status IN ('自动认定', '复核通过')
                    WHERE cg.on_duty = '在岗'
                    GROUP BY cg.caregiver_id, cg.name, cg.agency, cg.total_hours
                    ORDER BY total_valid_hours DESC
                """
                cur.execute(sql)
                return cur.fetchall()
        finally:
            conn.close()

    @staticmethod
    def batch_create_schedule(caregiver_id, start_date, end_date, shift='全天', capacity=4):
        """7. 机构端按日期范围批量排班（调用存储过程 sp_batch_create_schedule）"""
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SET @created_cnt = 0")
                cur.execute(
                    "CALL sp_batch_create_schedule(%s, %s, %s, %s, %s, @created_cnt)",
                    (caregiver_id, start_date, end_date, shift, capacity)
                )
                cur.execute("SELECT @created_cnt")
                created_cnt = cur.fetchone()[0]
            conn.commit()
            return int(created_cnt)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()