# -*- coding: utf-8 -*-
"""老人数据按角色做范围授权与敏感字段脱敏（backend-fix-plan §6）。

验收：家属、护工、管理员只能访问各自授权范围内的老人；
普通详情不返回完整身份证、无关电话；没有明确授权规则的角色一律拒绝。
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

from access import mask_address, mask_id_card, mask_elder_detail, mask_phone  # noqa: E402
from app import app  # noqa: E402
from db import DB_CONFIG  # noqa: E402

SCOPE_COLUMNS = "community_id=NULL, district=NULL, agency=NULL"


def db_exec(sql, args=()):
    conn = pymysql.connect(cursorclass=pymysql.cursors.DictCursor, **DB_CONFIG)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            rows = cur.fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def elder_ids(rows):
    return sorted({row["elder_id"] for row in rows})


class MaskUnitTest(unittest.TestCase):
    ROW = {"elder_id": 1, "id_card": "110108194503152245", "guardian_phone": "13800000001",
           "address": "幸福社区3号楼2单元101", "name": "陈桂香"}

    def test_admin_and_family_see_full_detail(self):
        for role in ("社区管理员", "家属"):
            self.assertEqual(mask_elder_detail(self.ROW, role), self.ROW)

    def test_caregiver_keeps_address_but_masked_id_and_phone(self):
        row = mask_elder_detail(self.ROW, "护工")
        self.assertEqual(row["address"], "幸福社区3号楼2单元101")
        self.assertEqual(row["id_card"], "110108********2245")
        self.assertEqual(row["guardian_phone"], "138****0001")

    def test_supervisor_and_agency_get_masked_address(self):
        for role in ("监管人员", "机构负责人"):
            row = mask_elder_detail(self.ROW, role)
            self.assertEqual(row["address"], "幸福社区****")
            self.assertEqual(row["id_card"], "110108********2245")
            self.assertEqual(row["guardian_phone"], "138****0001")

    def test_mask_helpers(self):
        self.assertEqual(mask_id_card("11010519550612661X"), "110105********661X")
        self.assertEqual(mask_id_card(None), "")
        self.assertEqual(mask_phone("13800000001"), "138****0001")
        self.assertEqual(mask_phone(""), "")
        self.assertEqual(mask_address("滨江社区东里11号楼"), "滨江社区东里****")
        self.assertEqual(mask_address("12号院"), "****")


class ElderScopeTest(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        db_exec(f"UPDATE sys_user SET {SCOPE_COLUMNS}")   # 种子默认：管理角色不限范围

    def tearDown(self):
        db_exec(f"UPDATE sys_user SET {SCOPE_COLUMNS}")

    def act_as(self, username, **scope):
        """直接写入会话（跳过登录），并按需给账号绑定授权范围。返回 CSRF 令牌。"""
        if scope:
            assignments = ",".join(f"{k}=%s" for k in scope)
            db_exec(f"UPDATE sys_user SET {assignments} WHERE username=%s", tuple(scope.values()) + (username,))
        user = db_exec("SELECT user_id, role, real_name FROM sys_user WHERE username=%s", (username,))[0]
        token = "t" * 64
        with self.client.session_transaction() as sess:
            sess.update(uid=user["user_id"], role=user["role"], name=user["real_name"],
                        csrf_token=token)
        return {"X-CSRF-Token": token}

    # ------------------------------------------------------------ 种子默认（未绑定范围）
    def test_unbound_admin_sees_all_elders(self):
        self.act_as("shequ")
        data = self.client.get("/api/elders").get_json()["data"]
        self.assertEqual(len(data), 20)
        self.assertNotIn("guardian_phone", data[0])     # 列表视图不带联系电话

    def test_family_only_sees_own_elder_with_full_detail(self):
        self.act_as("jiashu")   # 绑定老人 1
        self.assertEqual(elder_ids(self.client.get("/api/elders").get_json()["data"]), [1])
        detail = self.client.get("/api/elders/1/detail").get_json()["data"]
        self.assertEqual(detail["id_card"], "110108194503152245")
        self.assertEqual(self.client.get("/api/elders/3/detail").status_code, 403)

    def test_caregiver_only_sees_elders_currently_assigned(self):
        self.act_as("hugong")   # 护工 1：当前派单为订单 12（老人 2）、13（老人 4）、23（老人 1，已完成）
        self.assertEqual(elder_ids(self.client.get("/api/elders").get_json()["data"]), [1, 2, 4])
        detail = self.client.get("/api/elders/2/detail").get_json()["data"]
        self.assertEqual(detail["id_card"], "110108********0117")
        self.assertEqual(detail["guardian_phone"], "138****0002")
        self.assertTrue(detail["address"].endswith("302"))
        self.assertEqual(self.client.get("/api/elders/3/detail").status_code, 403)
        self.assertEqual(self.client.get("/api/elders/3/assessments").status_code, 403)
        plans = self.client.get("/api/care-plans").get_json()["data"]
        self.assertEqual(elder_ids(plans), [1, 2])     # 范围内老人（1/2）的全部计划；老人 4 无计划
        orders = self.client.get("/api/orders").get_json()["data"]
        self.assertEqual(sorted(o["order_id"] for o in orders), [7, 12, 13, 23])

    # ------------------------------------------------------------ 绑定范围后
    def test_community_admin_is_limited_to_bound_community(self):
        headers = self.act_as("shequ", community_id=1)   # 幸福社区：老人 1/2/8/12
        self.assertEqual(elder_ids(self.client.get("/api/elders").get_json()["data"]), [1, 2, 8, 12])
        detail = self.client.get("/api/elders/1/detail").get_json()["data"]
        self.assertEqual(detail["id_card"], "110108194503152245")      # 范围内完整
        self.assertEqual(self.client.get("/api/elders/3/detail").status_code, 403)
        self.assertEqual(self.client.get("/api/elders/3/assessments").status_code, 403)
        self.assertEqual(self.client.patch("/api/elders/3", json={"name": "x"}, headers=headers).status_code, 403)
        self.assertEqual(self.client.post("/api/elders/3/assessments", json={"score": 90}, headers=headers).status_code, 403)
        self.assertEqual(self.client.post("/api/orders", json={
            "elder_id": 3, "item_id": 1, "appoint_time": "2027-01-05 09:00"}, headers=headers).status_code, 403)
        self.assertEqual(self.client.post("/api/care-plans", json={
            "elder_id": 3, "package_name": "探访关爱包", "frequency": "每周1次",
            "start_date": "2027-01-01", "end_date": "2027-02-01"}, headers=headers).status_code, 403)
        self.assertTrue(set(elder_ids(self.client.get("/api/care-plans").get_json()["data"])) <= {1, 2, 8, 12})
        self.assertTrue(set(elder_ids(self.client.get("/api/orders").get_json()["data"])) <= {1, 2, 8, 12})
        solitary = self.client.get("/api/elder-reports/unassessed-solitary")
        self.assertEqual(solitary.status_code, 200)
        self.assertTrue(set(elder_ids(solitary.get_json()["data"])) <= {1, 2, 8, 12})

    def test_supervisor_is_limited_to_district_and_gets_masked_detail(self):
        self.act_as("jianguan", district="海淀区")
        rows = db_exec("SELECT DISTINCT e.elder_id FROM elder e JOIN community c ON c.community_id=e.community_id WHERE c.district='海淀区' ORDER BY 1")
        self.assertGreater(len(rows), 0)
        self.assertEqual(elder_ids(self.client.get("/api/elders").get_json()["data"]),
                         [r["elder_id"] for r in rows])
        detail = self.client.get("/api/elders/1/detail").get_json()["data"]
        self.assertEqual(detail["id_card"], "110108********2245")
        self.assertEqual(detail["guardian_phone"], "138****0001")
        self.assertEqual(detail["address"], "幸福社区****")

    def test_agency_head_only_sees_elders_served_by_own_agency(self):
        self.act_as("jigou", agency="安康护理服务有限公司")
        expected = sorted(r["elder_id"] for r in db_exec(
            """SELECT DISTINCT o.elder_id FROM service_order o JOIN dispatch d
                 ON d.order_id=o.order_id AND d.is_current=1
                 JOIN caregiver cg ON cg.caregiver_id=d.caregiver_id
                WHERE cg.agency='安康护理服务有限公司'
                UNION SELECT p.elder_id FROM care_plan p JOIN caregiver cg
                 ON cg.caregiver_id=p.caregiver_id
                WHERE p.status='生效' AND cg.agency='安康护理服务有限公司'"""))
        self.assertGreater(len(expected), 0)
        self.assertEqual(elder_ids(self.client.get("/api/elders").get_json()["data"]), expected)
        self.assertEqual(len(self.client.get("/api/elders/20/detail").get_json()), 2)   # 403 响应体仅 ok/msg

    def test_unknown_or_disabled_account_is_denied(self):
        self.act_as("shequ")
        with self.client.session_transaction() as sess:
            sess["uid"] = 987654
        response = self.client.get("/api/elders")
        self.assertEqual(response.status_code, 403)

    def test_missing_elder_is_404_before_permission_check(self):
        self.act_as("shequ", community_id=1)
        self.assertEqual(self.client.get("/api/elders/99999/detail").status_code, 404)


if __name__ == "__main__":
    unittest.main()
