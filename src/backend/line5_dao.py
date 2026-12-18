# -*- coding: utf-8 -*-
"""Line 5 persistence operations: subsidy audit and quality inspection."""
import datetime as dt
import math
import random
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


class Line5Error(Exception):
    """A line-5 business rule was not satisfied."""


PERIOD_RE = re.compile(r"(\d{4})-(0[1-9]|1[0-2])")


INSPECTION_METHODS = ("电话回访", "上门核查")
CLAIMABLE_REVIEW_STATUS = ("自动认定", "复核通过")


def parse_claim_period(period):
    """账期 YYYY-MM → (当月首日, 下月首日)。格式或月份非法、账期晚于当前月份时拒绝。"""
    match = PERIOD_RE.fullmatch(str(period or "").strip())
    if not match:
        raise Line5Error("账期格式应为 YYYY-MM，且月份在 01-12 之间")
    year, month = int(match.group(1)), int(match.group(2))
    start = dt.date(year, month, 1)
    next_start = dt.date(year + 1, 1, 1) if month == 12 else dt.date(year, month + 1, 1)
    if start > dt.date.today().replace(day=1):
        raise Line5Error("账期不能晚于当前月份")
    return start, next_start


def policy_covers_period(policy, period_start, next_start):
    """政策有效期规则：账期整月（首日到月末）必须落在政策有效期内。"""
    return policy["effective_from"] <= period_start and policy["effective_to"] >= next_start - dt.timedelta(days=1)


def claim_orders_for(cur, elder_id, item_id, period):
    """列出某老人在指定账期内、属于某服务项目的已完成订单及其工时记录。

    账期用范围条件 [当月首日, 下月首日) 表达，避免在索引列 appoint_time 上套函数。
    """
    start, next_start = parse_claim_period(period)
    cur.execute(
        """SELECT o.order_id, wh.work_hour_id, wh.review_status, wh.valid_hours
             FROM service_order o
             LEFT JOIN dispatch d
               ON d.order_id = o.order_id AND d.is_current = 1
             LEFT JOIN work_hour wh
               ON wh.dispatch_id = d.dispatch_id
            WHERE o.elder_id=%s AND o.item_id=%s AND o.status='已完成'
              AND o.appoint_time >= %s
              AND o.appoint_time < %s
            ORDER BY o.order_id""",
        (elder_id, item_id, start, next_start),
    )
    return cur.fetchall()


def claim_quantity(unit, rows):
    """补贴数量：次 = 订单数；小时 = 有效工时合计（Decimal）。"""
    if unit == "小时":
        return sum((Decimal(str(row["valid_hours"])) for row in rows), Decimal("0"))
    if unit == "次":
        return Decimal(len(rows))
    raise Line5Error(f"不支持的补贴计价单位「{unit}」")


def calculate_amount(unit, standard, rows):
    """补贴金额 = 数量 × 标准，全程 Decimal 并四舍五入到分。

    例：2 小时 + 3 小时按 20 元/小时 = 100.00；3 次按 10 元/次 = 30.00。
    """
    try:
        rate = Decimal(str(standard))
    except (InvalidOperation, ValueError):
        raise Line5Error("补贴标准不是合法金额") from None
    return (claim_quantity(unit, rows) * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def split_claimable_orders(rows):
    """把订单分成「可申报」与「缺有效工时」两类，返回 (可申报订单号, 不可申报订单号)。"""
    orders, invalid = [], []
    for row in rows:
        if (
            not row["work_hour_id"]
            or row["review_status"] not in CLAIMABLE_REVIEW_STATUS
            or not row["valid_hours"]
            or float(row["valid_hours"]) <= 0
        ):
            invalid.append(str(row["order_id"]))
        else:
            orders.append(row["order_id"])
    return orders, invalid


def _require_score(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise Line5Error("抽查评分应为 0-100 的整数")
    return value


def _clean_text(value, field_name, required=False):
    text = str(value or "").strip()
    if required and not text:
        raise Line5Error(f"{field_name}不能为空")
    return text or None


def _target_from_order(cur, order_id):
    cur.execute(
        """SELECT o.status, d.caregiver_id
             FROM service_order o
             LEFT JOIN dispatch d
               ON d.order_id = o.order_id AND d.is_current = 1
            WHERE o.order_id = %s""",
        (order_id,),
    )
    row = cur.fetchone()
    if not row:
        raise Line5Error("服务订单不存在")
    if row["status"] != "已完成":
        raise Line5Error("只有已完成订单可以进入质量抽查")
    if not row["caregiver_id"]:
        raise Line5Error("该订单没有当前派单护工，无法关联抽查对象")
    return row["caregiver_id"]


def _ensure_caregiver(cur, caregiver_id):
    cur.execute(
        "SELECT caregiver_id FROM caregiver WHERE caregiver_id=%s",
        (caregiver_id,),
    )
    if not cur.fetchone():
        raise Line5Error("护工档案不存在")


def _rectification_state(score, issue_tags):
    return "待整改" if score < 80 or issue_tags else "无需整改"


def create_manual_inspection(cur, payload, inspector):
    """Create a completed inspection for one order or one caregiver."""
    order_id = payload.get("order_id")
    caregiver_id = payload.get("caregiver_id")
    method = payload.get("inspection_method", "电话回访")
    if method not in INSPECTION_METHODS:
        raise Line5Error("抽查方式只能是「电话回访」或「上门核查」")

    if order_id:
        order_id = int(order_id)
        derived_caregiver_id = _target_from_order(cur, order_id)
        if caregiver_id and int(caregiver_id) != derived_caregiver_id:
            raise Line5Error("抽查护工与订单当前派单护工不一致")
        caregiver_id = derived_caregiver_id
    elif caregiver_id:
        caregiver_id = int(caregiver_id)
        _ensure_caregiver(cur, caregiver_id)
    else:
        raise Line5Error("订单编号和护工编号至少填写一项")

    score = _require_score(payload.get("score"))
    issue_tags = _clean_text(payload.get("issue_tags"), "问题标签")
    requirement = _clean_text(
        payload.get("rectification_requirement"), "整改要求"
    )
    state = _rectification_state(score, issue_tags)
    if state == "待整改" and not requirement:
        raise Line5Error("存在质量问题时必须填写整改要求")

    cur.execute(
        """INSERT INTO quality_inspection
           (order_id, caregiver_id, inspection_method, score, issue_tags,
            rectification_requirement, inspection_status, rectification_status,
            inspector, inspected_at)
           VALUES (%s,%s,%s,%s,%s,%s,'已抽查',%s,%s,NOW())""",
        (
            order_id or None,
            caregiver_id,
            method,
            score,
            issue_tags,
            requirement,
            state,
            inspector,
        ),
    )
    return {
        "inspection_id": cur.lastrowid,
        "score": score,
        "rectification_status": state,
    }


def sample_completed_orders(cur, payload, inspector):
    """Randomly create pending inspections for a percentage of completed orders."""
    rate = payload.get("sample_rate", 10)
    try:
        rate = float(rate)
    except (TypeError, ValueError):
        raise Line5Error("抽查比例必须是 1-100 的数字")
    if not 1 <= rate <= 100:
        raise Line5Error("抽查比例必须在 1-100 之间")
    method = payload.get("inspection_method", "电话回访")
    if method not in INSPECTION_METHODS:
        raise Line5Error("抽查方式只能是「电话回访」或「上门核查」")

    cur.execute(
        """SELECT o.order_id, d.caregiver_id
             FROM service_order o
             JOIN dispatch d
               ON d.order_id = o.order_id AND d.is_current = 1
            WHERE o.status = '已完成'
              AND NOT EXISTS (
                    SELECT 1 FROM quality_inspection qi
                     WHERE qi.order_id = o.order_id
                       AND qi.inspection_status = '待抽查'
                  )
            ORDER BY o.order_id"""
    )
    candidates = cur.fetchall()
    if not candidates:
        raise Line5Error("没有可抽查的已完成订单")

    count = max(1, math.ceil(len(candidates) * rate / 100))
    selected = random.sample(candidates, min(count, len(candidates)))
    for row in selected:
        cur.execute(
            """INSERT INTO quality_inspection
               (order_id, caregiver_id, inspection_method, inspection_status,
                inspector, inspected_at)
               VALUES (%s,%s,%s,'待抽查',%s,NOW())""",
            (row["order_id"], row["caregiver_id"], method, inspector),
        )
    return {
        "sample_rate": rate,
        "candidate_count": len(candidates),
        "created_count": len(selected),
        "order_ids": [row["order_id"] for row in selected],
    }


def complete_inspection(cur, inspection_id, payload):
    """Record the result of a pending inspection and open rectification if needed."""
    cur.execute(
        """SELECT inspection_id, inspection_status
             FROM quality_inspection WHERE inspection_id=%s FOR UPDATE""",
        (inspection_id,),
    )
    row = cur.fetchone()
    if not row:
        raise Line5Error("抽查记录不存在")
    if row["inspection_status"] != "待抽查":
        raise Line5Error("该抽查记录已录入结果")

    method = payload.get("inspection_method", "电话回访")
    if method not in INSPECTION_METHODS:
        raise Line5Error("抽查方式只能是「电话回访」或「上门核查」")
    score = _require_score(payload.get("score"))
    issue_tags = _clean_text(payload.get("issue_tags"), "问题标签")
    requirement = _clean_text(
        payload.get("rectification_requirement"), "整改要求"
    )
    state = _rectification_state(score, issue_tags)
    if state == "待整改" and not requirement:
        raise Line5Error("存在质量问题时必须填写整改要求")

    cur.execute(
        """UPDATE quality_inspection
              SET inspection_method=%s, score=%s, issue_tags=%s,
                  rectification_requirement=%s, inspection_status='已抽查',
                  rectification_status=%s, inspected_at=NOW()
            WHERE inspection_id=%s""",
        (method, score, issue_tags, requirement, state, inspection_id),
    )
    return {
        "inspection_id": inspection_id,
        "score": score,
        "rectification_status": state,
    }


def submit_rectification(cur, inspection_id, result, role, caregiver_id):
    """Complete an open rectification after the responsible party submits evidence."""
    cur.execute(
        """SELECT caregiver_id, rectification_status
             FROM quality_inspection WHERE inspection_id=%s FOR UPDATE""",
        (inspection_id,),
    )
    row = cur.fetchone()
    if not row:
        raise Line5Error("抽查记录不存在")
    if role == "护工" and row["caregiver_id"] != caregiver_id:
        raise Line5Error("无权限：该整改任务不属于当前护工")
    if row["rectification_status"] not in ("待整改", "整改中"):
        raise Line5Error("该抽查记录当前不需要提交整改")

    result = _clean_text(result, "整改结果", required=True)
    cur.execute(
        """UPDATE quality_inspection
              SET rectification_result=%s, rectification_status='已完成',
                  rectified_at=NOW()
            WHERE inspection_id=%s""",
        (result, inspection_id),
    )
    return {"inspection_id": inspection_id, "rectification_status": "已完成"}


def transition_claim(cur, claim_id, action, reviewer):
    """Advance audit and payment as two independent state machines."""
    cur.execute(
        """SELECT audit_status, pay_status
             FROM subsidy_claim WHERE claim_id=%s FOR UPDATE""",
        (claim_id,),
    )
    row = cur.fetchone()
    if not row:
        raise Line5Error("补贴申报不存在")

    audit_status, pay_status = row["audit_status"], row["pay_status"]
    if action == "approve":
        if audit_status != "待审核":
            raise Line5Error(f"当前审核状态为「{audit_status}」，不能执行街道审核")
        cur.execute(
            """UPDATE subsidy_claim
                  SET audit_status='街道已审', reviewer=%s, audited_at=NOW()
                WHERE claim_id=%s""",
            (reviewer, claim_id),
        )
        cur.execute(
            """INSERT INTO subsidy_claim_log (claim_id, from_status, to_status, operator)
               VALUES (%s,%s,%s,%s)""",
            (claim_id, "待审核", "街道已审", reviewer),
        )
    elif action == "pass":
        if audit_status != "街道已审":
            raise Line5Error(f"当前审核状态为「{audit_status}」，不能执行终审通过")
        cur.execute(
            """UPDATE subsidy_claim
                  SET audit_status='通过', reviewer=%s, audited_at=NOW()
                WHERE claim_id=%s""",
            (reviewer, claim_id),
        )
        cur.execute(
            """INSERT INTO subsidy_claim_log (claim_id, from_status, to_status, operator)
               VALUES (%s,%s,%s,%s)""",
            (claim_id, "街道已审", "通过", reviewer),
        )
    elif action == "pay":
        if audit_status != "通过":
            raise Line5Error("只有终审通过的申报才能拨付")
        if pay_status == "已拨付":
            raise Line5Error("该申报已经拨付")
        cur.execute(
            """UPDATE subsidy_claim
                  SET pay_status='已拨付', paid_at=NOW()
                WHERE claim_id=%s""",
            (claim_id,),
        )
        cur.execute(
            """INSERT INTO subsidy_claim_log (claim_id, from_status, to_status, operator)
               VALUES (%s,%s,%s,%s)""",
            (claim_id, "未拨付", "已拨付", reviewer),
        )
    elif action == "reject":
        if pay_status == "已拨付":
            raise Line5Error("已拨付申报不能驳回")
        if audit_status in ("通过", "驳回"):
            raise Line5Error(f"当前审核状态为「{audit_status}」，不能驳回")
        cur.execute(
            """UPDATE subsidy_claim
                  SET audit_status='驳回', reviewer=%s, audited_at=NOW()
                WHERE claim_id=%s""",
            (reviewer, claim_id),
        )
        cur.execute(
            """INSERT INTO subsidy_claim_log (claim_id, from_status, to_status, operator)
               VALUES (%s,%s,%s,%s)""",
            (claim_id, audit_status, "驳回", reviewer),
        )
    else:
        raise Line5Error("action 只能是 approve / pass / pay / reject")

    cur.execute(
        "SELECT audit_status, pay_status FROM subsidy_claim WHERE claim_id=%s",
        (claim_id,),
    )
    state = cur.fetchone()
    return {
        "claim_id": claim_id,
        "audit_status": state["audit_status"],
        "pay_status": state["pay_status"],
    }
