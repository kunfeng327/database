# -*- coding: utf-8 -*-
"""数据范围授权：当前登录用户能看到哪些老人，以及能看到哪些字段。

授权关系存放在 sys_user：
  - 家属       → elder_id（绑定的老人）
  - 护工       → caregiver_id（有当前派单，或生效照护计划的责任护工）
  - 社区管理员 → community_id（管辖社区；NULL = 不限，平台级账号）
  - 机构负责人 → agency（所属机构；NULL = 不限）
  - 监管人员   → district（辖区；NULL = 不限）

默认策略是「没有明确授权规则就拒绝」，而不是「不是家属就全部可看」。
本模块只接收游标执行 SQL，不自行管理连接和事务。
"""
import re


class PermissionDenied(Exception):
    """当前用户无权访问该数据（403）。"""


ADMIN_ROLES = ("社区管理员", "机构负责人", "监管人员")
ALL_ROLES = ("家属", "护工") + ADMIN_ROLES


def load_user(cur, uid):
    """按会话 uid 读取用户及授权范围；账号不存在或已停用时返回 None。"""
    cur.execute(
        """SELECT user_id AS uid, real_name AS name, role, elder_id, caregiver_id,
                  community_id, district, agency
             FROM sys_user WHERE user_id=%s AND status='启用'""",
        (uid,),
    )
    return cur.fetchone()


def _scope(user, role, column):
    """管理员角色的范围条件：未绑定范围时不限制，否则限定到对应范围。"""
    value = user.get(column)
    if user["role"] != role or value in (None, ""):
        return None
    if role == "监管人员":
        return ("EXISTS (SELECT 1 FROM community sc WHERE sc.community_id=se.community_id AND sc.district=%s)",
                (value,))
    return (f"se.{column}=%s", (value,))


def visible_elder_condition(user, elder_expr="se.elder_id"):
    """生成「老人对当前用户可见」的 SQL 条件。

    条件写在内层表别名 se（elder）上，elder_expr 指向外层查询中的老人编号；
    配合 wrap_scope() 可套在任意以老人为维度的查询上。返回 (sql, args)。
    """
    if not user or user.get("role") not in ALL_ROLES:
        return "1=0", ()
    role = user["role"]
    if role == "家属":
        if not user.get("elder_id"):
            return "1=0", ()
        return "se.elder_id=%s", (user["elder_id"],)
    if role == "护工":
        if not user.get("caregiver_id"):
            return "1=0", ()
        caregiver_id = user["caregiver_id"]
        return (
            """(EXISTS (SELECT 1 FROM service_order so JOIN dispatch sd
                         ON sd.order_id=so.order_id AND sd.is_current=1
                       WHERE so.elder_id=se.elder_id AND sd.caregiver_id=%s)
               OR EXISTS (SELECT 1 FROM care_plan sp
                       WHERE sp.elder_id=se.elder_id AND sp.caregiver_id=%s AND sp.status='生效'))""",
            (caregiver_id, caregiver_id),
        )
    if role == "社区管理员":
        return _scope(user, role, "community_id") or ("1=1", ())
    if role == "机构负责人":
        scoped = _scope(user, role, "agency")
        if scoped is None:
            return "1=1", ()
        return (
            """(EXISTS (SELECT 1 FROM service_order so JOIN dispatch sd ON sd.order_id=so.order_id AND sd.is_current=1
                         JOIN caregiver scg ON scg.caregiver_id=sd.caregiver_id
                       WHERE so.elder_id=se.elder_id AND scg.agency=%s)
               OR EXISTS (SELECT 1 FROM care_plan sp JOIN caregiver scg ON scg.caregiver_id=sp.caregiver_id
                       WHERE sp.elder_id=se.elder_id AND scg.agency=%s AND sp.status='生效'))""",
            (scoped[1][0], scoped[1][0]),
        )
    if role == "监管人员":
        return _scope(user, role, "district") or ("1=1", ())
    return "1=0", ()


def visible_elder_condition_for(user, outer_elder_expr):
    """把可见性条件套到外层查询上（外层用任意表达式表示老人编号）。返回 (sql, args)。

    未绑定范围的管理角色直接得到恒真条件 "1=1"，调用方可据此跳过过滤。
    """
    inner_sql, args = visible_elder_condition(user)
    if inner_sql == "1=1":
        return inner_sql, args
    return (f"EXISTS (SELECT 1 FROM elder se WHERE se.elder_id={outer_elder_expr} AND {inner_sql})",
            args)


def can_view_elder(cur, user, elder_id):
    cond, args = visible_elder_condition(user)
    cur.execute(f"SELECT 1 FROM elder se WHERE se.elder_id=%s AND {cond} LIMIT 1", (elder_id,) + args)
    return cur.fetchone() is not None


def require_elder_access(cur, user, elder_id):
    """访问老人数据前的统一入口：无权访问时抛 PermissionDenied。"""
    if not can_view_elder(cur, user, elder_id):
        raise PermissionDenied("无权限：该老人不在您的授权范围内")


# ---------------------------------------------------------------- 敏感字段脱敏
FULL_DETAIL_ROLES = ("社区管理员", "家属")       # 范围内可看完整档案
ADDRESS_ROLES = ("护工",)                       # 上门服务需要完整住址，其余敏感字段脱敏


def mask_id_card(value):
    value = str(value or "")
    if len(value) < 11 or "*" in value:
        return value
    return value[:6] + "*" * (len(value) - 10) + value[-4:]


def mask_phone(value):
    value = str(value or "")
    return value[:3] + "****" + value[-4:] if re.fullmatch(r"\d{7,}", value) else value


def mask_address(value):
    """只保留门牌号之前的社区/小区名。"""
    text = str(value or "")
    head = re.match(r"^\D*", text).group(0)
    return (head + "****") if head else "****"


SENSITIVE_FIELDS = ("id_card", "guardian_phone", "address")


def mask_elder_detail(row, role):
    """按角色裁剪档案详情：普通详情只返回业务必要字段。"""
    out = {k: v for k, v in row.items() if k not in SENSITIVE_FIELDS}
    if role in FULL_DETAIL_ROLES:
        out.update({k: row.get(k) for k in SENSITIVE_FIELDS})
    elif role in ADDRESS_ROLES:
        out["address"] = row.get("address")
        out["id_card"] = mask_id_card(row.get("id_card"))
        out["guardian_phone"] = mask_phone(row.get("guardian_phone"))
    else:
        out["id_card"] = mask_id_card(row.get("id_card"))
        out["guardian_phone"] = mask_phone(row.get("guardian_phone"))
        out["address"] = mask_address(row.get("address"))
    return out
