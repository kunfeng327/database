# -*- coding: utf-8 -*-
"""社区居家养老智慧服务平台 · 演示后端（Flask + PyMySQL）

安全机制（对应任务书 3.4）：
  - 密码加盐哈希存储（SHA256(盐+密码)，生产环境应换 bcrypt）
  - 连续失败 5 次锁定 10 分钟
  - 会话 30 分钟超时（服务端 session）
  - RBAC：每个接口声明允许的角色，数据按角色过滤（家属只见自家、护工只见自己派单）

启动：python app.py  →  http://127.0.0.1:5000
演示账号（密码均为 123456）：shequ=社区管理员  jiashu/jiashu2=家属
                            hugong=护工  jigou=机构负责人  jianguan=监管人员
"""
import datetime as dt
import decimal
import hashlib
import hmac
import logging
import os
import secrets
import sys
import threading
from functools import wraps
from pathlib import Path

import pymysql
from flask import Flask, jsonify, request, send_file, send_from_directory, session

from access import (
    PermissionDenied,
    load_user,
    mask_elder_detail,
    require_elder_access,
    visible_elder_condition_for,
)
from db import DB_CONFIG, local_config_value
from jobs import EscalationJob, escalate_overdue_emergencies
from care_plan_dao import (
    CarePlanError,
    PACKAGE_NAMES,
    create_care_plan,
    get_care_plan,
    list_care_plans,
    update_care_plan,
)
from elder_dao import (
    ElderError,
    create_elder as dao_create_elder,
    list_community_distribution,
    list_unassessed_solitary,
    record_assessment as dao_record_assessment,
    update_elder as dao_update_elder,
)
from line5_dao import (
    Line5Error,
    calculate_amount,
    claim_quantity,
    claim_orders_for,
    complete_inspection,
    create_manual_inspection,
    parse_claim_period,
    policy_covers_period,
    sample_completed_orders,
    split_claimable_orders,
    submit_rectification,
    transition_claim,
)
from order_dao import (
    OrderError,
    complete_dispatch as dao_complete_dispatch,
    create_order as dao_create_order,
    dispatch_order as dao_dispatch_order,
    list_orders as dao_list_orders,
    recommend_caregivers,
    reassign_dispatch,
)
from line3_dao import (
    Line3DAO,
    Line3Error,
    Line3PermissionDenied,
    checkin_work_hour,
    checkout_work_hour,
)

# ------------------------------------------------------------------ Session 与 Cookie 安全
MAX_FAILED_ATTEMPTS = 5     # 连续失败次数阈值
LOCK_MINUTES = 10           # 达到阈值后的锁定时长
MIN_SECRET_KEY_LEN = 32
SESSION_MINUTES = 30


def load_session_config():
    """Session 配置。密钥只允许来自环境变量 APP_SECRET_KEY 或本机 config_local.py（不提交仓库）。

    Flask 默认 Session 是客户端签名 Cookie：密钥一旦可预测就可伪造会话，
    所以不再提供内置默认密钥，缺失或过短时直接拒绝启动。
    例外：在 pytest 下导入时使用进程内随机密钥，仅为让测试能导入应用。
    """
    app_env = os.environ.get("APP_ENV", "development")
    secret = (os.environ.get("APP_SECRET_KEY")
              or local_config_value("APP_SECRET_KEY") or "")
    if not secret:
        if "pytest" in sys.modules:
            secret = secrets.token_hex(32)
        else:
            raise RuntimeError(
                "未配置 APP_SECRET_KEY：请设置环境变量（不少于 32 个字符的随机串，"
                "可用 python -c \"import secrets; print(secrets.token_hex(32))\" 生成），"
                "或在 src/backend/config_local.py 中写入 APP_SECRET_KEY = \"...\"")
    if len(secret) < MIN_SECRET_KEY_LEN:
        raise RuntimeError(f"APP_SECRET_KEY 强度不足：长度须不少于 {MIN_SECRET_KEY_LEN} 个字符")
    return {
        "SECRET_KEY": secret,
        "PERMANENT_SESSION_LIFETIME": dt.timedelta(minutes=SESSION_MINUTES),  # 会话超时
        "SESSION_COOKIE_HTTPONLY": True,        # 脚本不可读
        "SESSION_COOKIE_SAMESITE": "Lax",       # 跨站不携带会话 Cookie
        "SESSION_COOKIE_SECURE": app_env == "production",  # 生产仅 HTTPS 传输；本机 http 演示关闭
    }


app = Flask(__name__)
app.config.update(load_session_config())

CSRF_EXEMPT = {"/api/login", "/api/logout"}   # 登录前无会话；登出最多被强制下线


@app.before_request
def enforce_csrf():
    """Cookie 会话的写接口必须带 X-CSRF-Token（与会话中的令牌比对），防跨站伪造请求。"""
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return None
    if not request.path.startswith("/api/") or request.path in CSRF_EXEMPT:
        return None
    if not session.get("uid"):          # 未登录交给 login_required 返回 401
        return None
    token = request.headers.get("X-CSRF-Token", "")
    if not token or not hmac.compare_digest(token, session.get("csrf_token", "")):
        return jsonify({"ok": False, "msg": "请求校验失败（CSRF Token 缺失或不匹配），请刷新页面后重试"}), 403
    return None


FRONTEND = Path(__file__).resolve().parent.parent / "frontend" / "index.html"
FRONTEND_DIR = FRONTEND.parent          # 前端资源根目录（css / js 与 index.html 同级）
_expired_plans_checked_on = None
_expired_plans_check_lock = threading.Lock()


# ------------------------------------------------------------------ 工具
def get_conn():
    return pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)


def _pause_expired_plans_once_per_day():
    global _expired_plans_checked_on
    today = dt.date.today()
    if _expired_plans_checked_on == today:
        return
    with _expired_plans_check_lock:
        if _expired_plans_checked_on == today:
            return
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("CALL sp_pause_expired_plans()")
                cur.fetchone()
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        _expired_plans_checked_on = today


@app.before_request
def pause_expired_plans_for_authenticated_api():
    if request.path.startswith("/api/") and session.get("uid"):
        _pause_expired_plans_once_per_day()


def jsonable(row):
    """把 MySQL 返回的 datetime/Decimal 转成前端友好的字符串/数字。"""
    out = {}
    for k, v in row.items():
        if isinstance(v, dt.datetime):
            out[k] = v.strftime("%Y-%m-%d %H:%M")
        elif isinstance(v, dt.date):
            out[k] = v.strftime("%Y-%m-%d")
        elif isinstance(v, dt.timedelta):
            out[k] = int(v.total_seconds())
        elif isinstance(v, decimal.Decimal):
            out[k] = float(v)
        else:
            out[k] = v
    return out


def query_all(sql, args=None):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args or ())
            return [jsonable(r) for r in cur.fetchall()]
    finally:
        conn.close()


class BizError(Exception):
    """业务规则不满足（由本文件或数据库触发器 SIGNAL 抛出）。"""


def run_in_transaction(fn):
    """在单个事务里执行 fn(cursor)，返回其结果；BizError/触发器错误都会回滚。"""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            result = fn(cur)
        conn.commit()
        return result
    except pymysql.err.OperationalError as e:
        conn.rollback()
        if e.args and e.args[0] == 1644:  # 触发器 SIGNAL
            raise BizError(e.args[1])
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.errorhandler(BizError)
def handle_biz(e):
    return jsonify({"ok": False, "msg": str(e)}), 400


@app.errorhandler(PermissionDenied)
def handle_permission_denied(e):
    return jsonify({"ok": False, "msg": str(e)}), 403


def current_user(cur):
    """按会话 uid 读取用户与授权范围（范围以数据库为准，改动即时生效）。"""
    user = load_user(cur, session.get("uid"))
    if not user:
        raise PermissionDenied("账号不存在或已停用，请重新登录")
    return user


@app.errorhandler(Line5Error)
def handle_line5(e):
    return jsonify({"ok": False, "msg": str(e)}), 400


@app.errorhandler(OrderError)
def handle_order_error(e):
    return jsonify({"ok": False, "msg": str(e)}), 400


@app.errorhandler(ElderError)
def handle_elder_error(e):
    return jsonify({"ok": False, "msg": str(e)}), 400


@app.errorhandler(CarePlanError)
def handle_care_plan_error(e):
    return jsonify({"ok": False, "msg": str(e)}), 400


@app.errorhandler(Line3PermissionDenied)
def handle_line3_forbidden(e):
    return jsonify({"ok": False, "msg": str(e)}), 403


@app.errorhandler(Line3Error)
def handle_line3_error(e):
    return jsonify({"ok": False, "msg": str(e)}), 400


@app.errorhandler(Exception)
def handle_500(e):
    if isinstance(e, pymysql.err.IntegrityError) and e.args[0] == 1062:
        return jsonify({"ok": False, "msg": "违反唯一性约束（可能是重复申报/重复排班）"}), 409
    return jsonify({"ok": False, "msg": f"服务器错误：{e}"}), 500


# ------------------------------------------------------------------ 认证与 RBAC
def hash_password(salt, password):
    return hashlib.sha256((salt + password).encode("utf-8")).hexdigest()


def login_required(roles=None):
    """接口级权限控制：必须已登录；声明 roles 时校验角色。"""
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if not session.get("uid"):
                return jsonify({"ok": False, "msg": "请先登录"}), 401
            if roles and session.get("role") not in roles:
                return jsonify({"ok": False, "msg":
                                f"无权限：该操作需要「{'、'.join(roles)}」，当前角色为「{session.get('role')}」"}), 403
            return fn(*a, **kw)
        return wrapper
    return deco


@app.post("/api/login")
def login():
    body = request.get_json(force=True)
    username, password = body.get("username", ""), body.get("password", "")

    def fn(cur):
        """错误密码/锁定是需要提交的业务结果，因此用返回值表达，不能抛异常（会被事务回滚）。
        FOR UPDATE 串行化同一账号的并发登录，避免多个失败请求读到旧计数而丢失更新。"""
        cur.execute("SELECT * FROM sys_user WHERE username=%s FOR UPDATE", (username,))
        u = cur.fetchone()
        if not u or u["status"] != "启用":
            return {"ok": False, "message": "账号或密码错误"}
        if u["locked_until"] and u["locked_until"] > dt.datetime.now():
            remain = int((u["locked_until"] - dt.datetime.now()).total_seconds() // 60) + 1
            return {"ok": False, "message": f"连续失败次数过多，账号已锁定，请约 {remain} 分钟后再试"}
        if hash_password(u["salt"], password) != u["password_hash"]:
            fails = (u["failed_attempts"] or 0) + 1
            if fails >= MAX_FAILED_ATTEMPTS:
                cur.execute("""UPDATE sys_user SET failed_attempts=%s,
                               locked_until=NOW()+INTERVAL %s MINUTE WHERE user_id=%s""",
                            (fails, LOCK_MINUTES, u["user_id"]))
                return {"ok": False, "message": f"密码连续错误 {MAX_FAILED_ATTEMPTS} 次，账号锁定 {LOCK_MINUTES} 分钟"}
            cur.execute("UPDATE sys_user SET failed_attempts=%s WHERE user_id=%s", (fails, u["user_id"]))
            return {"ok": False, "message": "账号或密码错误"}
        cur.execute("""UPDATE sys_user SET failed_attempts=0, locked_until=NULL,
                       last_login=NOW() WHERE user_id=%s""", (u["user_id"],))
        # 只把最小身份信息放进会话
        return {"ok": True, "user": {
            "uid": u["user_id"], "role": u["role"], "name": u["real_name"],
            "elder_id": u["elder_id"], "caregiver_id": u["caregiver_id"]}}

    result = run_in_transaction(fn)   # 失败计数与锁定状态随事务提交
    if not result["ok"]:
        return jsonify({"ok": False, "msg": result["message"]}), 401
    session.clear()                   # 登录成功先清旧会话，防会话固定
    session.permanent = True
    session.update(result["user"])
    csrf_token = secrets.token_hex(32)   # 写接口需通过 X-CSRF-Token 回传
    session["csrf_token"] = csrf_token
    return jsonify({"ok": True, "data": {"real_name": result["user"]["name"],
                                         "role": result["user"]["role"],
                                         "csrf_token": csrf_token}})


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify({"ok": True, "data": "已退出"})


@app.get("/api/me")
def me():
    if not session.get("uid"):
        return jsonify({"ok": False, "msg": "未登录"}), 401
    return jsonify({"ok": True, "data": {
        "name": session["name"], "role": session["role"],
        "elder_id": session.get("elder_id"), "caregiver_id": session.get("caregiver_id"),
        "csrf_token": session.get("csrf_token")}})   # 前端写请求放在 X-CSRF-Token 请求头


# ------------------------------------------------------------------ 页面
@app.get("/")
def index():
    return send_file(FRONTEND)


@app.get("/assets/<path:filename>")
def frontend_assets(filename):
    """前端静态资源：/assets/css/*.css、/assets/js/*.js（与 index.html 同目录）。"""
    return send_from_directory(FRONTEND_DIR, filename)


# ------------------------------------------------------------------ 基础数据
@app.get("/api/items")
@login_required()
def items():
    return jsonify({"ok": True, "data": query_all(
        "SELECT * FROM service_item ORDER BY item_id")})


@app.get("/api/schedules")
@login_required(roles=("社区管理员", "机构负责人", "护工", "监管人员"))
def schedules():
    """护工只能看自己的排班；社区/机构/监管看全部。"""
    sql = "SELECT * FROM v_schedule_capacity"
    args = ()
    if session["role"] == "护工":
        sql += " WHERE caregiver_id=%s"
        args = (session["caregiver_id"],)
    return jsonify({"ok": True, "data": query_all(sql + " ORDER BY work_date, shift, caregiver_name", args)})


@app.get("/api/pending-orders")
@login_required(roles=("社区管理员",))
def pending_orders():
    return jsonify({"ok": True, "data": query_all(
        "SELECT * FROM v_pending_dispatch_orders ORDER BY waited_min DESC")})


# ------------------------------------------------------------------ 总览
@app.get("/api/stats")
@login_required(roles=("社区管理员", "监管人员", "机构负责人"))
def stats():
    rows = query_all("""
        SELECT
          (SELECT COUNT(*) FROM elder WHERE status='正常') AS elders_normal,
          (SELECT COUNT(*) FROM service_order WHERE status IN ('待派单','已派单','服务中')) AS orders_active,
          (SELECT COUNT(*) FROM v_pending_dispatch_orders WHERE timeout_flag='超时') AS orders_timeout,
          (SELECT COUNT(*) FROM care_plan p WHERE p.status='生效' AND
             (SELECT MAX(a.expire_date) FROM assessment a WHERE a.elder_id=p.elder_id) < CURDATE()
          ) AS plans_to_pause,
          (SELECT COUNT(*) FROM subsidy_claim
            WHERE audit_status IN ('待审核','街道已审')) AS claims_in_progress,
          (SELECT COUNT(*) FROM quality_inspection
            WHERE rectification_status IN ('待整改','整改中')) AS open_rectifications
    """)
    return jsonify({"ok": True, "data": rows[0]})


# ------------------------------------------------------------------ 老人档案（家属只见自家）
@app.get("/api/elders")
@login_required()
def elders():
    def fn(cur):
        user = current_user(cur)
        cond, args = visible_elder_condition_for(user, "e.elder_id")
        cur.execute(
            f"SELECT e.* FROM v_elder_assessment_plan e WHERE {cond} ORDER BY e.elder_id", args)
        return cur.fetchall()

    return jsonify({"ok": True, "data": [jsonable(r) for r in run_in_transaction(fn)]})


@app.get("/api/elder-reports/unassessed-solitary")
@login_required(roles=("社区管理员",))
def unassessed_solitary_report():
    def fn(cur):
        rows = list_unassessed_solitary(cur)
        cond, args = visible_elder_condition_for(current_user(cur), "v.elder_id")
        if cond != "1=1":     # 仅绑定了管辖社区的账号需要过滤
            cur.execute(
                f"SELECT v.* FROM v_unassessed_solitary v WHERE {cond} ORDER BY v.community, v.elder_id",
                args)
            rows = cur.fetchall()
        return rows

    rows = run_in_transaction(fn)
    return jsonify({"ok": True, "data": [jsonable(row) for row in rows]})


@app.get("/api/elder-reports/community-distribution")
@login_required(roles=("社区管理员", "监管人员"))
def community_distribution_report():
    rows = run_in_transaction(
        lambda cur: [jsonable(row) for row in list_community_distribution(cur)]
    )
    return jsonify({"ok": True, "data": rows})


@app.get("/api/communities")
@login_required()
def communities():
    return jsonify({"ok": True, "data": query_all(
        """SELECT community_id, name, district, service_radius_km, longitude, latitude
           FROM community ORDER BY community_id""")})


@app.get("/api/elders/<int:elder_id>/detail")
@login_required()
def elder_detail(elder_id):
    def fn(cur):
        user = current_user(cur)
        cur.execute(
            """SELECT elder_id, name, id_card, birth_date, gender, address, community_id,
                      guardian_name, guardian_phone, special_tag, status
               FROM elder WHERE elder_id=%s""",
            (elder_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        # 先判存在（404）再判授权（403）；敏感字段按角色脱敏
        require_elder_access(cur, user, elder_id)
        return jsonable(mask_elder_detail(row, user["role"]))

    row = run_in_transaction(fn)
    if row is None:
        return jsonify({"ok": False, "msg": "老人档案不存在"}), 404
    return jsonify({"ok": True, "data": row})


@app.post("/api/elders")
@login_required(roles=("社区管理员",))
def elder_create():
    body = request.get_json(force=True)

    def fn(cur):
        return dao_create_elder(cur, body)

    return jsonify({"ok": True, "data": run_in_transaction(fn)})


@app.patch("/api/elders/<int:elder_id>")
@login_required(roles=("社区管理员",))
def elder_update(elder_id):
    body = request.get_json(force=True)

    def fn(cur):
        require_elder_access(cur, current_user(cur), elder_id)
        return dao_update_elder(cur, elder_id, body)

    return jsonify({"ok": True, "data": run_in_transaction(fn)})


# ------------------------------------------------------------------ 照护计划
@app.get("/api/care-plans")
@login_required()
def care_plans():
    def fn(cur):
        cond, args = visible_elder_condition_for(current_user(cur), "p.elder_id")
        return list_care_plans(cur, scope=(cond, args))

    return jsonify({"ok": True, "data": [jsonable(r) for r in run_in_transaction(fn)]})


@app.get("/api/care-plans/caregivers")
@login_required(roles=("社区管理员",))
def care_plan_caregivers():
    return jsonify({"ok": True, "data": query_all(
        """SELECT caregiver_id, name, agency
           FROM caregiver WHERE on_duty='在岗'
           ORDER BY name"""
    )})


@app.get("/api/care-plans/packages")
@login_required(roles=("社区管理员",))
def care_plan_packages():
    return jsonify({"ok": True, "data": list(PACKAGE_NAMES)})


@app.post("/api/care-plans")
@login_required(roles=("社区管理员",))
def care_plan_create():
    body = request.get_json(force=True)
    def fn(cur):
        user = current_user(cur)
        require_elder_access(cur, user, int(body.get("elder_id", 0) or 0))
        return create_care_plan(cur, body)

    return jsonify({"ok": True, "data": run_in_transaction(fn)})


@app.patch("/api/care-plans/<int:plan_id>")
@login_required(roles=("社区管理员",))
def care_plan_update(plan_id):
    body = request.get_json(force=True)

    def fn(cur):
        user = current_user(cur)
        require_elder_access(cur, user, get_care_plan(cur, plan_id)["elder_id"])
        if "elder_id" in body:
            require_elder_access(cur, user, int(body["elder_id"]))
        return update_care_plan(cur, plan_id, body)

    return jsonify({"ok": True, "data": run_in_transaction(fn)})


# ------------------------------------------------------------------ 能力评估
@app.get("/api/elders/<int:elder_id>/assessments")
@login_required()
def elder_assessments(elder_id):
    """评估历史：只能查授权范围内老人的记录；含过期标志与剩余天数（复评提醒）。"""
    def fn(cur):
        require_elder_access(cur, current_user(cur), elder_id)
        cur.execute("""
            SELECT a.scale, a.score, a.ability_level, a.assessor, a.assess_date, a.expire_date,
                   (a.expire_date < CURDATE()) AS expired,
                   DATEDIFF(a.expire_date, CURDATE()) AS days_left
            FROM assessment a WHERE a.elder_id=%s ORDER BY a.assessment_id DESC""", (elder_id,))
        return cur.fetchall()

    return jsonify({"ok": True, "data": [jsonable(r) for r in run_in_transaction(fn)]})


@app.post("/api/elders/<int:elder_id>/assessments")
@login_required(roles=("社区管理员",))
def create_assessment(elder_id):
    """社区录入能力评估：等级按得分自动核定（演示口径，与种子数据一致：
    ≥85 能力完好 / 75-84 轻度 / 50-74 中度 / <50 重度），结果一年有效；
    无其他生效计划时，复评最多恢复一条暂停计划。"""
    body = request.get_json(force=True)
    scale, score = body.get("scale", "ADL"), body["score"]

    def fn(cur):
        user = current_user(cur)
        require_elder_access(cur, user, elder_id)
        return dao_record_assessment(
            cur, elder_id, {"scale": scale, "score": score}, user["name"])

    return jsonify({"ok": True, "data": run_in_transaction(fn)})


# ------------------------------------------------------------------ 订单
@app.get("/api/orders")
@login_required()
def orders():
    """家属只见自家老人订单；护工只见派给自己的订单；管理角色按授权范围（未绑定范围则全部）。"""
    def fn(cur):
        user = current_user(cur)
        cond, args = visible_elder_condition_for(user, "o.elder_id")
        scope = None if cond == "1=1" else (cond, args)
        return dao_list_orders(cur, user["role"], user.get("elder_id"),
                               user.get("caregiver_id"), scope)

    rows = run_in_transaction(fn)
    return jsonify({"ok": True, "data": [jsonable(r) for r in rows]})


@app.post("/api/orders")
@login_required(roles=("家属", "社区管理员"))
def create_order():
    """下单：校验档案状态 + 评估有效期（评估过期不允许下单），金额按项目计价。
    家属只能为绑定的老人下单。"""
    body = request.get_json(force=True)
    if session["role"] == "家属":
        elder_id = session["elder_id"]
    else:
        elder_id = body["elder_id"]
    item_id = body["item_id"]
    appoint_time, channel = body["appoint_time"], body.get("channel", "社区代下单")
    if session["role"] == "家属" and channel not in ("家属端",):
        channel = "家属端"
    def fn(cur):
        if session["role"] == "社区管理员":      # 社区代下单也要在授权范围内
            require_elder_access(cur, current_user(cur), int(elder_id))
        return dao_create_order(cur, elder_id, item_id, appoint_time, channel, session["role"])

    return jsonify({"ok": True, "data": run_in_transaction(fn)})


# ------------------------------------------------------------------ 派单
@app.get("/api/orders/<int:order_id>/recommend")
@login_required(roles=("社区管理员",))
def recommend(order_id):
    """推荐护工：在岗 + 证书有效 + 服务区域覆盖老人社区 + 当天该班次有余量。"""
    rows = run_in_transaction(lambda cur: recommend_caregivers(cur, order_id))
    return jsonify({"ok": True, "data": [jsonable(r) for r in rows]})


@app.post("/api/orders/<int:order_id>/dispatch")
@login_required(roles=("社区管理员",))
def dispatch_order(order_id):
    """派单：事务内锁定订单 → 插入派单记录（触发器做容量/资质兜底校验）→ 回写订单状态。"""
    caregiver_id = request.get_json(force=True)["caregiver_id"]
    return jsonify({"ok": True, "data": run_in_transaction(
        lambda cur: dao_dispatch_order(cur, order_id, caregiver_id))})


@app.post("/api/dispatches/<int:dispatch_id>/complete")
@login_required(roles=("护工", "社区管理员"))
def complete_dispatch(dispatch_id):
    """服务完成：回填时间与服务记录、家属确认 → 触发器自动把订单置为已完成。"""
    note = request.get_json(force=True).get("service_note", "")
    return jsonify({"ok": True, "data": run_in_transaction(lambda cur: dao_complete_dispatch(
        cur, dispatch_id, note, session["role"], session.get("caregiver_id")))})


@app.post("/api/dispatches/<int:dispatch_id>/reassign")
@login_required(roles=("社区管理员",))
def reassign(dispatch_id):
    """改派：保留原派单记录与原因，订单回到待派单，排班余量释放。"""
    reason = request.get_json(force=True).get("reason", "")
    return jsonify({"ok": True, "data": run_in_transaction(
        lambda cur: reassign_dispatch(cur, dispatch_id, reason))})


# ------------------------------------------------------------------ 补贴
def load_claim_elder(cur, elder_id):
    cur.execute("""SELECT e.elder_id, e.name, e.status, e.special_tag,
                          c.name AS community, c.district
                     FROM elder e
                     JOIN community c ON c.community_id = e.community_id
                    WHERE e.elder_id=%s""", (elder_id,))
    elder = cur.fetchone()
    if not elder:
        raise BizError("老人档案不存在")
    elder["tags"] = [t.strip() for t in (elder["special_tag"] or "").split(",") if t.strip()]
    return elder


def evaluate_policy_for_claim(cur, elder, policy, period, already_claimed):
    """可申报政策列表与创建申报共用：政策有效期（按账期）、订单工时、防重、金额。

    返回 block_reason=None 表示可申报，此时 amount 为按计价单位算出的 Decimal 金额。
    """
    start, next_start = parse_claim_period(period)
    if not policy_covers_period(policy, start, next_start):
        reason = f"该账期不在政策有效期内（{policy['effective_from']} 至 {policy['effective_to']}）"
    elif already_claimed:
        reason = "该老人在本账期已申报这项补贴"
    else:
        rows = claim_orders_for(cur, elder["elder_id"], policy["item_id"], period)
        orders, invalid_orders = split_claimable_orders(rows)
        if not rows:
            reason = "该账期内没有符合条件的已完成订单，缺少记录不予申报"
        elif invalid_orders:
            reason = "以下订单缺少有效工时记录，暂不能申报：" + "、".join(invalid_orders)
        else:
            return {"orders": orders, "block_reason": None,
                    "amount": calculate_amount(policy["item_unit"], policy["standard"], rows),
                    "quantity": claim_quantity(policy["item_unit"], rows)}
    return {"orders": [], "block_reason": reason, "amount": None, "quantity": decimal.Decimal("0")}


@app.get("/api/subsidy/policies")
@login_required(roles=("家属", "社区管理员", "监管人员"))
def policies():
    return jsonify({"ok": True, "data": query_all("""
        SELECT p.policy_id, p.district, p.target_type, si.name AS item_name,
               p.standard, p.period, p.effective_from, p.effective_to
        FROM subsidy_policy p JOIN service_item si ON si.item_id=p.item_id
        WHERE CURDATE() BETWEEN p.effective_from AND p.effective_to
        ORDER BY p.policy_id""")})


@app.get("/api/subsidy/eligible-policies")
@login_required(roles=("社区管理员",))
def eligible_policies():
    """按「老人 + 账期」筛选当前真正可以申报的补贴政策。

    依次校验：区县一致 → 对象类别匹配 → 账期内存在已完成订单 → 订单工时有效 → 本账期未重复申报。
    返回的 policies 只包含区县和类别都符合的政策，并用 claimable/block_reason 标出暂不可申报的原因，
    前端只把 claimable=True 的项放进下拉框。
    """
    elder_id = request.args.get("elder_id", type=int)
    period = (request.args.get("period") or "").strip()
    if not elder_id:
        return jsonify({"ok": False, "msg": "请先选择老人"}), 400
    try:
        parse_claim_period(period)
    except Line5Error as exc:
        return jsonify({"ok": False, "msg": str(exc)}), 400

    def fn(cur):
        elder = load_claim_elder(cur, elder_id)

        # 列表与创建申报共用同一套校验；政策是否适用按「账期」判断，而不是按今天判断
        cur.execute("""SELECT p.policy_id, p.district, p.target_type, p.item_id,
                              p.standard, p.effective_from, p.effective_to, si.name AS item_name,
                              si.unit AS item_unit
                         FROM subsidy_policy p JOIN service_item si ON si.item_id=p.item_id
                        ORDER BY p.policy_id""")
        policies = cur.fetchall()

        cur.execute("""SELECT policy_id FROM subsidy_claim
                        WHERE elder_id=%s AND claim_period=%s""", (elder_id, period))
        claimed_policy_ids = {row["policy_id"] for row in cur.fetchall()}

        candidates, excluded_count = [], 0
        for policy in policies:
            if policy["district"] != elder["district"] or policy["target_type"] not in elder["tags"]:
                excluded_count += 1
                continue
            verdict = evaluate_policy_for_claim(cur, elder, policy, period, policy["policy_id"] in claimed_policy_ids)
            candidates.append({
                "policy_id": policy["policy_id"],
                "district": policy["district"],
                "target_type": policy["target_type"],
                "item_name": policy["item_name"],
                "standard": float(policy["standard"]),
                "unit": policy["item_unit"],                       # 计价单位：次 / 小时
                "quantity": float(verdict["quantity"]),            # 按单位汇总的数量
                "amount": None if verdict["amount"] is None else float(verdict["amount"]),
                "claimable": verdict["block_reason"] is None,
                "block_reason": verdict["block_reason"],
                "order_count": len(verdict["orders"]),
                "order_ids": verdict["orders"],
            })

        return {
            "elder": {
                "elder_id": elder["elder_id"],
                "name": elder["name"],
                "community": elder["community"],
                "district": elder["district"],
                "special_tag": elder["special_tag"],
                "status": elder["status"],
            },
            "period": period,
            "policies": candidates,
            "claimable_count": sum(1 for p in candidates if p["claimable"]),
            "excluded_count": excluded_count,
        }

    return jsonify({"ok": True, "data": run_in_transaction(fn)})


@app.get("/api/subsidy/claims")
@login_required(roles=("家属", "社区管理员", "监管人员"))
def claims():
    sql = "SELECT * FROM v_claim_progress"
    args = ()
    if session["role"] == "家属":
        sql += " WHERE elder_id=%s"
        args = (session["elder_id"],)
    return jsonify({"ok": True, "data": query_all(sql + " ORDER BY claim_id DESC", args)})


@app.post("/api/subsidy/claims")
@login_required(roles=("社区管理员",))
def create_claim():
    """补贴申报：后端重新校验对象类别、政策有效期（按账期）与订单工时，金额按计价单位计算。"""
    body = request.get_json(force=True)
    elder_id, policy_id = int(body["elder_id"]), int(body["policy_id"])
    period = str(body.get("claim_period") or "").strip()

    def fn(cur):
        elder = load_claim_elder(cur, elder_id)
        start, next_start = parse_claim_period(period)
        cur.execute("""SELECT p.policy_id, p.target_type, p.item_id, p.standard, p.district,
                              p.effective_from, p.effective_to, si.unit AS item_unit
                         FROM subsidy_policy p JOIN service_item si ON si.item_id=p.item_id
                        WHERE p.policy_id=%s""", (policy_id,))
        policy = cur.fetchone()
        if not policy:
            raise BizError("政策不存在")
        if policy["district"] != elder["district"]:
            raise BizError(f"政策适用区县为「{policy['district']}」，该老人所属区县为「{elder['district']}」")
        if policy["target_type"] not in elder["tags"]:
            raise BizError(f"该老人标签（{elder['special_tag'] or '无'}）不符合政策的对象类别「{policy['target_type']}」")
        if not policy_covers_period(policy, start, next_start):
            raise BizError(
                f"该账期不在政策有效期内（{policy['effective_from']} 至 {policy['effective_to']}），不能申报")

        verdict = evaluate_policy_for_claim(cur, elder, policy, period, already_claimed=False)
        if verdict["block_reason"]:
            raise BizError(verdict["block_reason"])
        orders, amount = verdict["orders"], verdict["amount"]

        try:
            cur.execute("""INSERT INTO subsidy_claim (elder_id, policy_id, claim_period, amount)
                           VALUES (%s,%s,%s,%s)""",
                        (elder_id, policy_id, period, amount))
        except pymysql.err.IntegrityError:
            raise BizError("该老人在本账期已申报这项补贴，不能重复申报") from None
        claim_id = cur.lastrowid
        cur.executemany(
            "INSERT INTO subsidy_claim_order (claim_id, order_id) VALUES (%s, %s)",
            [(claim_id, oid) for oid in orders],
        )
        return {"claim_id": claim_id, "amount": float(amount), "order_ids": orders}

    return jsonify({"ok": True, "data": run_in_transaction(fn)})


@app.post("/api/subsidy/claims/<int:claim_id>/audit")
@login_required(roles=("监管人员",))
def audit_claim(claim_id):
    """审核与拨付分离：待审核→街道已审→通过；通过后方可拨付。"""
    action = request.get_json(force=True)["action"]
    return jsonify({"ok": True, "data": run_in_transaction(
        lambda cur: transition_claim(cur, claim_id, action, session["name"])
    )})


# ------------------------------------------------------------------ 质量监管
@app.get("/api/quality/inspections")
@login_required(roles=("社区管理员", "机构负责人", "监管人员", "护工"))
def quality_inspections():
    """质量抽查列表；护工只能查看与本人相关的抽查和整改任务。"""
    sql = "SELECT * FROM v_quality_inspection_summary"
    args = ()
    if session["role"] == "护工":
        sql += " WHERE caregiver_id=%s"
        args = (session["caregiver_id"],)
    return jsonify({"ok": True, "data": query_all(
        sql + " ORDER BY inspection_id DESC", args
    )})


@app.get("/api/quality/caregivers")
@login_required(roles=("社区管理员", "监管人员"))
def quality_caregivers():
    """Provide caregiver-level targets for manual inspections."""
    return jsonify({"ok": True, "data": query_all(
        """SELECT caregiver_id, caregiver_name, agency, official_rating,
                  inspected_count, inspection_avg_score, open_rectifications
             FROM v_caregiver_quality_score
            ORDER BY open_rectifications DESC, caregiver_name"""
    )})


@app.post("/api/quality/inspections")
@login_required(roles=("监管人员",))
def create_quality_inspection():
    body = request.get_json(force=True)
    return jsonify({"ok": True, "data": run_in_transaction(
        lambda cur: create_manual_inspection(cur, body, session["name"])
    )})


@app.post("/api/quality/inspections/random")
@login_required(roles=("监管人员",))
def random_quality_inspections():
    body = request.get_json(force=True)
    return jsonify({"ok": True, "data": run_in_transaction(
        lambda cur: sample_completed_orders(cur, body, session["name"])
    )})


@app.post("/api/quality/inspections/<int:inspection_id>/result")
@login_required(roles=("监管人员",))
def record_quality_result(inspection_id):
    body = request.get_json(force=True)
    return jsonify({"ok": True, "data": run_in_transaction(
        lambda cur: complete_inspection(cur, inspection_id, body)
    )})


@app.post("/api/quality/inspections/<int:inspection_id>/rectification")
@login_required(roles=("社区管理员", "机构负责人", "护工"))
def record_rectification(inspection_id):
    body = request.get_json(force=True)
    return jsonify({"ok": True, "data": run_in_transaction(
        lambda cur: submit_rectification(
            cur,
            inspection_id,
            body.get("rectification_result", ""),
            session["role"],
            session.get("caregiver_id"),
        )
    )})

# ------------------------------------------------------------------ 线3：护工档案、批量排班与工时签到签退
@app.get("/api/line3/caregivers")
@login_required(roles=("社区管理员", "机构负责人", "监管人员"))
def line3_caregivers():
    """查询护工档案及持有专项资质列表"""
    rows = query_all("""
        SELECT cg.*,
               GROUP_CONCAT(si.name ORDER BY si.item_id SEPARATOR '、') AS qualified_items
          FROM caregiver cg
          LEFT JOIN caregiver_item ci ON ci.caregiver_id = cg.caregiver_id AND ci.cert_verified = 1
          LEFT JOIN service_item si ON si.item_id = ci.item_id
         GROUP BY cg.caregiver_id
         ORDER BY cg.caregiver_id
    """)
    return jsonify({"ok": True, "data": rows})


@app.get("/api/line3/cert-warnings")
@login_required(roles=("社区管理员", "机构负责人", "监管人员"))
def line3_cert_warnings():
    """查询证书已过期或30天内临期预警（视图 v_caregiver_cert_warning）"""
    rows = [jsonable(r) for r in Line3DAO.list_cert_warnings()]
    return jsonify({"ok": True, "data": rows})


@app.post("/api/line3/schedules")
@login_required(roles=("社区管理员", "机构负责人"))
def line3_create_schedule():
    """单条新增排班（触发器拦截同日全天/半天冲突，唯一索引防重复）"""
    body = request.get_json(force=True)
    try:
        new_id = Line3DAO.create_schedule(
            int(body["caregiver_id"]),
            body["work_date"],
            body["shift"],
            int(body.get("capacity", 4)),
        )
        return jsonify({"ok": True, "data": {"schedule_id": new_id}})
    except pymysql.err.OperationalError as e:
        if e.args and e.args[0] == 1644:
            raise BizError(e.args[1])
        raise


@app.post("/api/line3/schedules/batch")
@login_required(roles=("社区管理员", "机构负责人"))
def line3_batch_schedule():
    """调用存储过程 sp_batch_create_schedule 按日期范围批量排班"""
    body = request.get_json(force=True)
    try:
        cnt = Line3DAO.batch_create_schedule(
            int(body["caregiver_id"]),
            body["start_date"],
            body["end_date"],
            body.get("shift", "全天"),
            int(body.get("capacity", 4)),
        )
        return jsonify({"ok": True, "data": {"created_count": cnt}})
    except pymysql.err.OperationalError as e:
        if e.args and e.args[0] == 1644:
            raise BizError(e.args[1])
        raise


@app.get("/api/line3/work-hours")
@login_required(roles=("社区管理员", "机构负责人", "护工", "监管人员"))
def line3_work_hours():
    """查询工时签到签退记录；护工仅看本人记录"""
    sql = """
        SELECT wh.work_hour_id, wh.caregiver_id, cg.name AS caregiver_name, cg.agency,
               wh.dispatch_id, d.order_id, e.name AS elder_name, si.name AS item_name,
               wh.checkin_time, wh.checkout_time, wh.checkin_location,
               wh.checkin_lng, wh.checkin_lat, wh.checkout_lng, wh.checkout_lat,
               wh.fence_result, wh.fence_distance_m, wh.valid_hours, wh.review_status,
               c.longitude AS fence_lng, c.latitude AS fence_lat,
               c.service_radius_km AS fence_radius_km
          FROM work_hour wh
          JOIN community c ON c.community_id = e.community_id
          JOIN caregiver cg ON cg.caregiver_id = wh.caregiver_id
          JOIN dispatch d ON d.dispatch_id = wh.dispatch_id
          JOIN service_order o ON o.order_id = d.order_id
          JOIN elder e ON e.elder_id = o.elder_id
          JOIN service_item si ON si.item_id = o.item_id
    """
    args = ()
    if session["role"] == "护工":
        sql += " WHERE wh.caregiver_id = %s"
        args = (session["caregiver_id"],)
    return jsonify({"ok": True, "data": query_all(sql + " ORDER BY wh.work_hour_id DESC", args)})


@app.get("/api/line3/pending-checkin")
@login_required(roles=("护工", "社区管理员"))
def line3_pending_checkin():
    """查询当前处于已派单/服务中且尚未签到的派单记录，供前端一键签到"""
    sql = """
        SELECT d.dispatch_id, d.order_id, d.caregiver_id, cg.name AS caregiver_name,
               e.name AS elder_name, e.address, si.name AS item_name, o.appoint_time,
               c.longitude AS fence_lng, c.latitude AS fence_lat,
               c.service_radius_km AS fence_radius_km
          FROM dispatch d
          JOIN community c ON c.community_id = e.community_id
          JOIN caregiver cg ON cg.caregiver_id = d.caregiver_id
          JOIN service_order o ON o.order_id = d.order_id
          JOIN elder e ON e.elder_id = o.elder_id
          JOIN service_item si ON si.item_id = o.item_id
          LEFT JOIN work_hour wh ON wh.dispatch_id = d.dispatch_id
         WHERE d.is_current = 1
           AND o.status IN ('已派单', '服务中')
           AND wh.work_hour_id IS NULL
    """
    args = ()
    if session["role"] == "护工":
        sql += " AND d.caregiver_id = %s"
        args = (session["caregiver_id"],)
    return jsonify({"ok": True, "data": query_all(sql + " ORDER BY d.dispatch_id DESC", args)})


@app.post("/api/line3/work-hours/checkin")
@login_required(roles=("护工", "社区管理员"))
def line3_checkin():
    """护工上门签到。客户端只上报定位坐标，围栏结论由后端按距社区服务点的距离计算。"""
    body = request.get_json(force=True)
    result = run_in_transaction(lambda cur: checkin_work_hour(
        cur,
        operator_role=session["role"],
        operator_caregiver_id=session.get("caregiver_id"),
        dispatch_id=int(body["dispatch_id"]),
        checkin_time=body.get("checkin_time"),
        checkin_location=body.get("checkin_location", ""),
        longitude=body.get("longitude"),
        latitude=body.get("latitude"),
    ))
    return jsonify({"ok": True, "data": result})


@app.post("/api/line3/work-hours/<int:wh_id>/checkout")
@login_required(roles=("护工", "社区管理员"))
def line3_checkout(wh_id):
    """护工离场签退。校验记录归属；body 里的 fence_result 一律忽略，由后端计算。"""
    body = request.get_json(force=True)
    result = run_in_transaction(lambda cur: checkout_work_hour(
        cur,
        work_hour_id=wh_id,
        operator_role=session["role"],
        operator_caregiver_id=session.get("caregiver_id"),
        checkout_time=body.get("checkout_time"),
        longitude=body.get("longitude"),
        latitude=body.get("latitude"),
    ))
    return jsonify({"ok": True, "data": jsonable(result)})


@app.post("/api/line3/work-hours/<int:wh_id>/review")
@login_required(roles=("社区管理员", "机构负责人", "监管人员"))
def line3_review_work_hour(wh_id):
    """管理员/机构对围栏外异常工时进行人工复核"""
    body = request.get_json(force=True)
    decision = body.get("decision")  # '复核通过' 或 '复核驳回'
    if decision not in ("复核通过", "复核驳回"):
        raise BizError("复核结论非法")

    def fn(cur):
        cur.execute("SELECT * FROM work_hour WHERE work_hour_id=%s", (wh_id,))
        wh = cur.fetchone()
        if not wh:
            raise BizError("工时记录不存在")
        if not wh["checkout_time"]:
            raise BizError("该记录尚未签退，无法复核")
        if decision == "复核通过":
            cur.execute("""
                UPDATE work_hour
                   SET review_status = '复核通过',
                       valid_hours = ROUND(TIMESTAMPDIFF(MINUTE, checkin_time, checkout_time) / 60.0, 2)
                 WHERE work_hour_id = %s
            """, (wh_id,))
        else:
            cur.execute("UPDATE work_hour SET review_status = '复核驳回', valid_hours = 0.00 WHERE work_hour_id = %s", (wh_id,))
        return {"work_hour_id": wh_id, "review_status": decision}

    return jsonify({"ok": True, "data": run_in_transaction(fn)})


@app.get("/api/line3/summary")
@login_required(roles=("社区管理员", "机构负责人", "护工", "监管人员"))
def line3_summary():
    """护工月度有效工时与服务单量综合汇总"""
    rows = [jsonable(r) for r in Line3DAO.get_monthly_work_summary()]
    return jsonify({"ok": True, "data": rows})

# ------------------------------------------------------------------ 运维（存储过程）
@app.get("/api/maintenance/expired-preview")
@login_required(roles=("社区管理员",))
def expired_preview():
    return jsonify({"ok": True, "data": query_all("""
        SELECT p.plan_id, e.name AS elder_name, p.package_name, p.status, a.expire_date
        FROM care_plan p
        JOIN elder e ON e.elder_id = p.elder_id
        JOIN (SELECT elder_id, MAX(assessment_id) aid FROM assessment GROUP BY elder_id) x
             ON x.elder_id = p.elder_id
        JOIN assessment a ON a.assessment_id = x.aid
        WHERE p.status='生效' AND a.expire_date < CURDATE()""")})


@app.post("/api/maintenance/pause-expired-plans")
@login_required(roles=("社区管理员",))
def pause_expired_plans():
    """调用存储过程 sp_pause_expired_plans：评估到期的照护计划自动暂停。"""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("CALL sp_pause_expired_plans()")
            row = cur.fetchone()
        conn.commit()
        return jsonify({"ok": True, "data": jsonable(row)})
    finally:
        conn.close()


@app.post("/api/maintenance/escalate-emergencies")
@login_required(roles=("社区管理员",))
def escalate_emergencies_now():
    """手动触发一次「应急事件超时升级」（与定时任务 jobs.run_once 同一逻辑），返回本次升级明细。"""
    return jsonify({"ok": True, "data": run_in_transaction(escalate_overdue_emergencies)})


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    EscalationJob(interval_seconds=60).start()      # 应急事件超时自动升级，每分钟扫描
    print("养老服务平台演示后端已启动 → http://127.0.0.1:5000")
    print("演示账号（密码均为 123456）：shequ / jiashu / jiashu2 / hugong / jigou / jianguan")
    app.run(host="127.0.0.1", port=5000, debug=False)
