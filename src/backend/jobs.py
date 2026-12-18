# -*- coding: utf-8 -*-
"""后台定时任务：应急事件超时自动升级。

tr_emergency_before_update 只在事件被 UPDATE 时触发：没有后续更新的待响应事件永远不会升级。
本模块每分钟扫描一次「待响应且已超过当前等级响应时限」的事件并升一档。

时限规则沿用当前 Demo 口径（一般=60 / 紧急=30 / 危急=15 分钟），不代表行业规范。
时限从「进入当前等级的时刻」起算：从未升级过的事件用 occur_time，已升级过的用 escalated_at；
因此 一般 → 紧急（60 分钟后）→ 危急（再过 30 分钟）。

任务幂等：只处理 status='待响应' 且未到最高等级的事件，更新语句带原等级与状态条件，
重复执行不会重复升级。需要改用 APScheduler 或操作系统计划任务时，
把 escalate_overdue_emergencies / run_once 作为被调度的函数即可。
"""
import logging
import threading

import pymysql

from db import DB_CONFIG

RESPONSE_DEADLINE_MINUTES = {"一般": 60, "紧急": 30, "危急": 15}
NEXT_LEVEL = {"一般": "紧急", "紧急": "危急"}      # 危急为最高等级，不再升级

log = logging.getLogger(__name__)

OVERDUE_PENDING_SQL = """
    SELECT e.event_id, e.event_level
      FROM emergency e
     WHERE e.status = '待响应'
       AND e.event_level IN ('一般', '紧急')
       AND TIMESTAMPDIFF(
             MINUTE,
             COALESCE(e.escalated_at, e.occur_time),
             NOW()
           ) > CASE e.event_level WHEN '一般' THEN %s ELSE %s END
     ORDER BY e.event_id
       FOR UPDATE"""


def escalate_overdue_emergencies(cur):
    """锁定并升级所有超时的待响应事件（只接收游标，事务由调用方管理）。

    返回本次升级的 [{event_id, from_level, to_level}]。
    """
    cur.execute(OVERDUE_PENDING_SQL,
                (RESPONSE_DEADLINE_MINUTES["一般"], RESPONSE_DEADLINE_MINUTES["紧急"]))
    escalated = []
    for row in cur.fetchall():
        old_level = row["event_level"]
        new_level = NEXT_LEVEL.get(old_level)
        if not new_level:
            continue
        cur.execute(
            """UPDATE emergency
                  SET event_level = %s, escalated = 1, escalated_at = NOW(), escalated_from = %s
                WHERE event_id = %s AND status = '待响应' AND event_level = %s""",
            (new_level, old_level, row["event_id"], old_level),
        )
        if cur.rowcount:        # 并发下已被别人升级/响应的行不会命中
            escalated.append({"event_id": row["event_id"], "from_level": old_level, "to_level": new_level})
    return escalated


def run_once():
    """在自己的事务里执行一次升级，返回升级明细；异常记录日志后向上抛出。"""
    conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
    try:
        with conn.cursor() as cur:
            result = escalate_overdue_emergencies(cur)
        conn.commit()
        if result:
            log.info("应急事件超时升级 %s 条：%s", len(result),
                     ", ".join(f"#{r['event_id']} {r['from_level']}→{r['to_level']}" for r in result))
        return result
    except Exception:
        conn.rollback()
        log.exception("应急事件超时升级任务失败")
        raise
    finally:
        conn.close()


class EscalationJob:
    """后台线程：启动时立即执行一次，之后按 interval_seconds 周期执行。"""

    def __init__(self, interval_seconds=60, tick=run_once):
        if interval_seconds <= 0:
            raise ValueError("interval_seconds 必须大于 0")
        self.interval_seconds = interval_seconds
        self._tick = tick
        self._stop_event = threading.Event()
        self._thread = None

    def tick(self):
        """执行一次任务；单次失败不终止线程。返回是否成功。"""
        try:
            self._tick()
            return True
        except Exception:      # noqa: BLE001 - 定时任务不能因一次数据库故障而退出
            log.exception("应急事件超时升级任务本次执行失败，%s 秒后重试", self.interval_seconds)
            return False

    def _loop(self):
        while not self._stop_event.is_set():
            self.tick()
            self._stop_event.wait(self.interval_seconds)

    def start(self):
        if self._thread and self._thread.is_alive():
            return self
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="emergency-escalation", daemon=True)
        self._thread.start()
        log.info("应急事件超时升级任务已启动，每 %s 秒扫描一次", self.interval_seconds)
        return self

    def stop(self, timeout=5):
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=timeout)
            self._thread = None
