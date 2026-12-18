# -*- coding: utf-8 -*-
"""服务下单、派单和改派的持久层。

路由层只负责 HTTP、登录和权限；本模块负责订单业务规则和 SQL，便于单元测试、复用和事务调用。
"""
import datetime as dt


class OrderError(Exception):
    """订单业务规则错误。"""


def normalize_channel(role, channel):
    """家属只能使用家属端渠道，社区管理员默认使用社区代下单。"""
    channel = channel or "社区代下单"
    if role == "家属" and channel != "家属端":
        return "家属端"
    return channel


def parse_appoint_time(value):
    try:
        return dt.datetime.strptime(value, "%Y-%m-%d %H:%M")
    except (TypeError, ValueError) as exc:
        raise OrderError("预约时间格式应为 YYYY-MM-DD HH:MM") from exc


def create_order(cur, elder_id, item_id, appoint_time, channel, role):
    """校验老人档案和评估有效期，按服务项目计算金额并创建订单。"""
    parse_appoint_time(appoint_time)
    channel = normalize_channel(role, channel)
    cur.execute("SELECT status, address FROM elder WHERE elder_id=%s", elder_id)
    elder = cur.fetchone()
    if not elder:
        raise OrderError("老人档案不存在")
    if elder["status"] != "正常":
        raise OrderError(f"档案状态为「{elder['status']}」，不允许下单")
    cur.execute("SELECT MAX(expire_date) AS exp FROM assessment WHERE elder_id=%s", elder_id)
    assessment = cur.fetchone()
    if not assessment or not assessment["exp"]:
        raise OrderError("该老人尚未做能力评估，请先安排评估")
    if assessment["exp"] < dt.date.today():
        raise OrderError(f"能力评估已于 {assessment['exp'].strftime('%Y-%m-%d')} 过期，须复评后才可下单")
    cur.execute("SELECT guide_price, std_hours, unit FROM service_item WHERE item_id=%s", item_id)
    item = cur.fetchone()
    if not item:
        raise OrderError("服务项目不存在")
    amount = round(float(item["guide_price"]) * (float(item["std_hours"]) if item["unit"] == "小时" else 1), 2)
    cur.execute(
        """INSERT INTO service_order
           (elder_id, item_id, appoint_time, address, channel, amount)
           VALUES (%s,%s,%s,%s,%s,%s)""",
        (elder_id, item_id, appoint_time, elder["address"], channel, amount),
    )
    return {"order_id": cur.lastrowid, "amount": amount}


def list_orders(cur, role, elder_id=None, caregiver_id=None, scope=None):
    """scope=(sql, args)：管理角色的数据范围条件，对 o.elder_id 生效。"""
    sql = """SELECT o.order_id, o.elder_id, e.name AS elder_name, c.name AS community,
                     si.name AS item_name, si.type AS item_type, si.subsidizable,
                     o.appoint_time, o.channel, o.amount, o.status, o.created_at,
                     d.dispatch_id, d.caregiver_id, d.confirmed, cg.name AS caregiver_name,
                     d.arrive_time, d.leave_time, d.service_note
              FROM service_order o
              JOIN elder e ON e.elder_id=o.elder_id
              JOIN community c ON c.community_id=e.community_id
              JOIN service_item si ON si.item_id=o.item_id
              LEFT JOIN dispatch d ON d.order_id=o.order_id AND d.is_current=1
              LEFT JOIN caregiver cg ON cg.caregiver_id=d.caregiver_id"""
    args = ()
    if role == "家属":
        sql += " WHERE o.elder_id=%s"
        args = (elder_id,)
    elif role == "护工":
        sql += " WHERE d.caregiver_id=%s"
        args = (caregiver_id,)
    elif scope is not None:
        sql += " WHERE " + scope[0]
        args = scope[1]
    cur.execute(sql + " ORDER BY o.order_id DESC", args)
    return cur.fetchall()


# 排班与订单的班次匹配条件（要求 schedule 别名为 s、订单别名为 o）。
# 全天排班的 capacity 是上午+下午的合计容量：上午订单匹配上午或全天，下午订单匹配下午或全天。
# 推荐护工、派单校验、容量占用的增减必须使用同一规则（与 04_procs_triggers.sql 中的触发器一致）。
SHIFT_MATCH_SQL = """s.work_date = DATE(o.appoint_time)
                     AND (s.shift = '全天'
                          OR s.shift = (CASE WHEN TIME(o.appoint_time) < '12:00:00'
                                             THEN '上午' ELSE '下午' END))"""


def recommend_caregivers(cur, order_id):
    cur.execute(f"""SELECT cg.caregiver_id, cg.name, cg.agency, cg.cert_type, cg.rating,
                         s.schedule_id, s.shift, s.booked, s.capacity
                    FROM service_order o
                    JOIN elder e ON e.elder_id=o.elder_id
                    JOIN schedule s ON {SHIFT_MATCH_SQL}
                     AND s.status='开放' AND s.booked<s.capacity
                    JOIN caregiver cg ON cg.caregiver_id=s.caregiver_id
                    JOIN caregiver_region cr ON cr.caregiver_id=cg.caregiver_id AND cr.community_id=e.community_id
                   WHERE o.order_id=%s AND cg.on_duty='在岗'
                     AND cg.cert_expire>=DATE(o.appoint_time)
                     AND EXISTS (
                       SELECT 1 FROM caregiver_item ci
                        WHERE ci.caregiver_id=cg.caregiver_id
                          AND ci.item_id=o.item_id
                          AND ci.cert_verified=1
                     )
                     AND NOT EXISTS (
                       SELECT 1 FROM quality_inspection qi
                        WHERE qi.caregiver_id=cg.caregiver_id
                          AND qi.rectification_status IN ('待整改','整改中')
                     )
                   ORDER BY cg.rating DESC,s.booked ASC LIMIT 6""", (order_id,))
    return cur.fetchall()


def lock_matching_schedule(cur, order_id, caregiver_id):
    """锁定并返回该护工在订单预约时段对应的排班行。

    只锁订单不能防止多个订单竞争同一份排班容量：排班行是共享资源，
    必须在这里（以及触发器内的 FOR UPDATE）串行化，后到的事务会看到先到者提交后的 booked。
    """
    cur.execute(f"""SELECT s.schedule_id, s.shift, s.booked, s.capacity, s.status
                      FROM schedule s
                      JOIN service_order o ON o.order_id=%s
                     WHERE s.caregiver_id=%s AND {SHIFT_MATCH_SQL}
                     FOR UPDATE""", (order_id, caregiver_id))
    return cur.fetchone()


def dispatch_order(cur, order_id, caregiver_id):
    # 加锁顺序固定为 订单 → 排班，不同订单争用同一排班时不会形成环路
    cur.execute("SELECT status FROM service_order WHERE order_id=%s FOR UPDATE", (order_id,))
    order = cur.fetchone()
    if not order:
        raise OrderError("订单不存在")
    if order["status"] != "待派单":
        raise OrderError(f"订单当前状态为「{order['status']}」，只有待派单订单可以派单")
    schedule = lock_matching_schedule(cur, order_id, caregiver_id)
    if not schedule:
        raise OrderError("派单失败：该护工在订单预约时段没有对应班次（上午/下午/全天）的排班")
    if schedule["status"] != "开放":
        raise OrderError("派单失败：该护工对应班次的排班已关闭")
    if schedule["booked"] >= schedule["capacity"]:
        raise OrderError("派单失败：该护工当班已接满（已接单量=可接单量）")
    cur.execute("INSERT INTO dispatch (order_id, caregiver_id) VALUES (%s,%s)", (order_id, caregiver_id))
    dispatch_id = cur.lastrowid
    cur.execute("UPDATE service_order SET status='已派单' WHERE order_id=%s", (order_id,))
    return {"dispatch_id": dispatch_id, "schedule_id": schedule["schedule_id"], "shift": schedule["shift"]}


def complete_dispatch(cur, dispatch_id, note, role, caregiver_id):
    cur.execute("SELECT caregiver_id FROM dispatch WHERE dispatch_id=%s", dispatch_id)
    dispatch = cur.fetchone()
    if not dispatch:
        raise OrderError("派单不存在")
    if role == "护工" and dispatch["caregiver_id"] != caregiver_id:
        raise OrderError("无权限：该派单不属于当前护工")
    cur.execute("""UPDATE dispatch SET arrive_time=COALESCE(arrive_time,NOW()-INTERVAL 90 MINUTE),
                         leave_time=NOW(), service_note=%s, confirmed=1
                         WHERE dispatch_id=%s AND confirmed=0""", (note, dispatch_id))
    if cur.rowcount == 0:
        raise OrderError("派单不存在或此前已确认完成")
    return {"dispatch_id": dispatch_id}


def reassign_dispatch(cur, dispatch_id, reason):
    cur.execute("""SELECT d.order_id, d.caregiver_id, o.status
                    FROM dispatch d
                    JOIN service_order o ON o.order_id = d.order_id
                   WHERE d.dispatch_id=%s AND d.is_current=1
                   FOR UPDATE""", dispatch_id)
    dispatch = cur.fetchone()
    if not dispatch:
        raise OrderError("派单不存在或已不是当前派单")
    if dispatch["status"] not in ("待派单", "已派单", "服务中"):
        raise OrderError(f"订单当前状态为「{dispatch['status']}」，不允许改派")
    cur.execute("UPDATE dispatch SET is_current=0,reassign_reason=%s WHERE dispatch_id=%s",
                (reason or "未注明原因", dispatch_id))
    cur.execute("""UPDATE service_order
                      SET status='待派单'
                    WHERE order_id=%s
                      AND status IN ('待派单','已派单','服务中')""",
                dispatch["order_id"])
    return {"order_id": dispatch["order_id"]}
