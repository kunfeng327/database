# 后端修复实施文档

> 仓库：`kunfeng327/database`  
> 分支：`develop`（从 `main` 创建）  
> 性质：实施方案与关键伪代码，不是可直接覆盖运行的完整补丁。字段名、枚举值和角色授权范围需在落地前对照实际 schema 核实。

## 1. 修复顺序

| 优先级 | 文件 | 修复内容 |
|---|---|---|
| P0 | `src/backend/app.py` | 登录失败计数事务、Session 密钥、老人详情授权、签退接口身份传递 |
| P0 | `src/backend/line3_dao.py` | 签退归属校验、事务统一、后端围栏判定 |
| P1 | `src/backend/order_dao.py`、`sql/04_procs_triggers.sql` | 全天排班匹配、排班容量并发控制 |
| P1 | `src/backend/line5_dao.py` | 补贴按计价单位计算、Decimal、账期范围查询 |
| P1 | `src/backend/elder_dao.py`、`src/backend/care_plan_dao.py` | 区分评估过期暂停和人工暂停 |
| P1 | 新增 `src/backend/jobs.py` | 应急事件定时升级 |
| P1 | `sql/01_schema.sql`、`sql/04_procs_triggers.sql` | 体征更新、评分汇总、数据约束 |
| P2 | `README.md` | 修正项目规模、安全描述和启动说明 |

---

## 2. `src/backend/app.py)：登录失败计数不能随异常回滚

### 问题
错误密码分支先更新 `failed_attempts`，达到阈值时更新 `locked_until`，随后抛出业务异常。事务包装器捕获异常并 rollback，导致失败计数和锁定状态一起回滚。

### 改法
错误密码是一个需要提交的业务结果，不要在事务中抛出导致回滚的异常。事务函数返回结果对象，事务正常提交后再由路由返回 401。

```python
def login():
    username, password = parse_login_request()

    def tx(cur):
        user = select_user_for_update(cur, username)  # SELECT ... FOR UPDATE
        if not user or user["status"] != "启用":
            return {"ok": False, "message": "账号或密码错误"}

        if user["locked_until"] and user["locked_until"] > now():
            return {"ok": False, "message": "账号已锁定"}

        if not verify_password(user, password):
            count = user["failed_attempts"] + 1
            if count >= MAX_FAILED_ATTEMPTS:
                update_lock(cur, user["user_id"], lock_minutes=10)
                return {"ok": False, "message": "连续失败次数过多，账号锁定"}
            update_failed_count(cur, user["user_id"], count)
            return {"ok": False, "message": "账号或密码错误"}

        reset_failed_count_and_lock(cur, user["user_id"])
        return {"ok": True, "user": safe_identity(user)}

    result = run_in_transaction(tx)  # 失败次数也会提交
    if not result["ok"]:
        return jsonify(error=result["message"]), 401

    session.clear()
    session.permanent = True
    session.update(result["user"])
    return jsonify(success=True)
```

并发登录时，读取用户记录必须使用 `SELECT ... FOR UPDATE`，防止多个失败请求同时读取旧计数而丢失更新。

**验收：** 错误 1–4 次后计数依次增加；第 5 次锁定；锁定期间正确密码也不能登录；锁定期结束后成功登录会清零。

---

## 3. `src/backend/app.py`：Session 密钥与 Cookie 安全

### 问题
固定默认密钥 `elder-care-demo-key-2026` 可预测；Flask 默认 Session 是客户端签名 Cookie，并非服务端 Session。密钥泄漏可能导致会话伪造。

### 改法

```python
secret = os.environ.get("APP_SECRET_KEY")
if not secret or len(secret) < 32:
    raise RuntimeError("必须配置强随机 APP_SECRET_KEY")

app.config.update(
    SECRET_KEY=secret,
    PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=(APP_ENV == "production"),
    SESSION_COOKIE_SAMESITE="Lax",
)
```

- 密钥只放环境变量或密钥管理服务，不提交仓库。
- 登录成功先 `session.clear()`，再写入最小身份信息。
- Cookie Session 的写接口应增加 CSRF Token 校验，并让前端通过请求头提交 Token。
- 密码存储建议迁移至 Argon2id 或 bcrypt。若旧种子账号仍用 SHA256，应在旧密码验证成功后升级哈希，避免账号无法登录。

**验收：** 缺少密钥时应用启动失败；生产 Cookie 含 HttpOnly、Secure、SameSite；无效 CSRF Token 的写请求被拒绝。

---

## 4. `src/backend/app.py` + `src/backend/line3_dao.py`：签退必须验证记录归属

### 问题
`line3_checkout(wh_id)` 接收任意工时记录 ID，当前路由/DAO 未充分校验护工是否拥有该记录。

### 路由层伪代码

```python
@app.post("/api/line3/work-hours/<int:wh_id>/checkout")
@login_required(roles=("护工", "社区管理员"))
def line3_checkout(wh_id):
    body = request.get_json()
    result = run_in_transaction(lambda cur:
        Line3DAO.checkout_work_hour(
            cur=cur,
            work_hour_id=wh_id,
            caregiver_id=session.get("caregiver_id"),
            role=session["role"],
            checkout_time=parse_datetime(body.get("checkout_time")),
            longitude=body.get("longitude"),
            latitude=body.get("latitude"),
        )
    )
    return jsonify(data=result)
```

### DAO 伪代码

```python
def checkout_work_hour(cur, work_hour_id, caregiver_id, role,
                       checkout_time, longitude, latitude):
    row = select_work_hour_and_dispatch_for_update(cur, work_hour_id)
    if row is None:
        raise Line3Error("工时记录不存在")
    if role == "护工" and row["caregiver_id"] != caregiver_id:
        raise PermissionDenied("不能签退其他护工的工时记录")
    if row["checkout_time"] is not None:
        raise Line3Error("该记录已签退")

    fence = calculate_fence_from_server(
        longitude, latitude, row["service_longitude"],
        row["service_latitude"], configured_radius
    )
    update_checkout(cur, work_hour_id, checkout_time, fence)
    return load_work_hour(cur, work_hour_id)
```

查询和更新应在同一事务中，记录使用 `FOR UPDATE` 锁定；更新语句再加 `checkout_time IS NULL` 条件。建议 DAO 只接收游标并执行 SQL，不自行 connect/commit/rollback，由路由事务统一管理。

**字段提醒：** `service_longitude/service_latitude` 是逻辑占位。先核对项目实际服务地址坐标存放位置，不能假定 elder 表已有经纬度。

**验收：** 护工 A 不能签退 B 的记录；重复签退失败；不存在的 ID 返回明确错误。

---

## 5. `src/backend/line3_dao.py`：围栏结果必须由后端计算

### 问题
签到写入时默认 `fence_result='通过'`，签退又接受客户端提交的 `fence_result`。客户端可以自行声明通过，这不是真正的后端围栏校验。

### 改法

客户端只提交定位坐标，不能提交最终围栏状态。后端验证经纬度范围和数值有效性，再计算与服务地址的距离：

```python
def verify_fence(user_lng, user_lat, target_lng, target_lat, radius_m):
    validate_finite_number(user_lng, user_lat)
    validate_lon_lat_range(user_lng, user_lat)
    distance = haversine_meters(
        user_lng, user_lat, target_lng, target_lat
    )
    return "通过" if distance <= radius_m else "围栏外异常"
```

- 经度范围 `[-180, 180]`，纬度范围 `[-90, 90]`。
- 缺失定位不能默认通过，应标记待人工复核或拒绝签到。
- 客户端传入的 `fence_result` 一律忽略。
- 仅凭客户端 GPS 仍不能证明定位不可伪造；课程 Demo 应准确称为“基于定位坐标的距离校验模拟”。

**验收：** 围栏内外坐标结果正确；非法坐标被拒绝；篡改 fence_result 不影响结果。

---

## 6. `src/backend/app.py`：老人详情按角色做数据范围授权

### 问题
当前详情接口对家属做了绑定检查，但其他角色可能按任意 elder_id 查询；响应中还包含身份证、地址、监护人电话等敏感字段。

### 改法
在 DAO 查询前校验“当前用户是否有权访问这位老人”，不能采用“不是家属就全部可看”的默认策略。

```python
def can_view_elder(cur, user, elder_id):
    role = user["role"]
    if role == "家属":
        return elder_id == user["elder_id"]
    if role == "护工":
        return has_current_assignment(
            cur, caregiver_id=user["caregiver_id"], elder_id=elder_id
        )
    if role == "社区管理员":
        return elder_in_community_scope(cur, elder_id, user)
    if role == "监管人员":
        return elder_in_supervision_scope(cur, elder_id, user)
    if role == "机构负责人":
        return elder_in_agency_scope(cur, elder_id, user)
    return False
```

```python
def elder_detail(elder_id):
    user = current_user_from_session()
    def tx(cur):
        if not can_view_elder(cur, user, elder_id):
            raise PermissionDenied()
        return select_elder_minimal_fields(cur, elder_id)
    return jsonify(data=run_in_transaction(tx))
```

普通详情只返回业务必要字段。身份证号、完整住址、监护人电话按角色单独授权并脱敏。同步检查老人列表、评估、照护计划、订单、体征和应急事件接口。

**待确认：** 社区/辖区/机构授权字段或关联表是否存在；若不存在，先补授权关系，不能直接使用伪代码中的字段名。

---

## 7. `src/backend/order_dao.py` + `sql/04_procs_triggers.sql`：全天排班匹配

### 问题
推荐和派单逻辑只匹配上午/下午，但排班数据可能为“全天”，导致全天排班无法参与派单。

### 改法
上午订单匹配上午或全天；下午订单匹配下午或全天：

```sql
AND (
    s.shift = '全天'
    OR s.shift = CASE
        WHEN TIME(o.appoint_time) < '12:00:00' THEN '上午'
        ELSE '下午'
    END
)
```

同一规则必须同步修改：
- `order_dao.py` 的护工推荐 SQL；
- 派单 BEFORE INSERT/UPDATE 校验触发器；
- AFTER INSERT/UPDATE 中 booked 的增加、释放逻辑。

派单时锁定匹配的 schedule 行（`SELECT ... FOR UPDATE`），因为不同订单可能竞争同一个排班容量。仅锁订单不能防止共享排班超额。

**必须先确定全天容量语义：** 一条全天排班的 capacity 是上午+下午合计，还是两个时段各自容量？当前单行 booked/capacity 更适合定义为全天合计容量。

**验收：** 上午订单匹配上午/全天；下午订单匹配下午/全天；不同班次不串用；并发不超容量；改派正确释放旧容量并占用新容量。

---

## 8. `src/backend/line5_dao.py`：补贴金额按单位计算

### 问题
若统一按订单数量乘标准计算，小时计价项目会算错。例如 2 小时 + 3 小时，20 元/小时，应为 100 元而非 40 元。

### 改法

```python
from decimal import Decimal, ROUND_HALF_UP

def calculate_amount(policy, rows):
    standard = Decimal(str(policy["standard"]))
    if policy["unit"] == "小时":
        quantity = sum(
            (Decimal(str(r["valid_hours"])) for r in rows),
            Decimal("0")
        )
    elif policy["unit"] == "次":
        quantity = Decimal(len(rows))
    else:
        raise Line5Error("不支持的补贴计价单位")
    return (quantity * standard).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
```

创建申报时后端必须重新校验政策有效期和账期，不能只依赖 eligible-policies 列表过滤。根据 claim_period 算出当月首日和下月首日，并用范围查询订单：

```sql
WHERE o.appoint_time >= %s
  AND o.appoint_time < %s
```

替换 `DATE_FORMAT(o.appoint_time, '%Y-%m') = %s`，避免在索引列上套函数。

**待确认：** `service_item.unit` 实际枚举值、小时数取自哪个有效工时字段，以及政策有效期规则（整月覆盖还是账期内任一有效日）。

**验收：** 2+3 小时按 20 元/小时计算为 100.00；3 次按 10 元/次计算为 30.00；金额无浮点误差。

---

## 9. 新增 `src/backend/jobs.py`：应急事件超时升级

### 问题
`tr_emergency_before_update` 仅在记录 UPDATE 时触发。没有后续更新时，超时事件不会自动升级。

### 改法
新增定时任务每分钟扫描待响应且超过当前等级时限的事件，在事务中锁定记录并升级。示意：

```python
def escalate_overdue_emergencies():
    with transaction() as cur:
        rows = select_overdue_pending_emergencies_for_update(cur)
        for row in rows:
            next_level = {
                "一般": "紧急",
                "紧急": "危急",
            }.get(row["event_level"])
            if next_level:
                update_level_if_unchanged(
                    cur, row["emergency_id"],
                    old_level=row["event_level"],
                    new_level=next_level
                )
```

通过 APScheduler 或操作系统计划任务运行。任务必须幂等：已响应/已处置/已达最高级别的不再升级；更新时带原等级条件；记录升级时间和升级前后等级。

**验收：** 超时事件按规则升级；已响应事件不升级；重复执行不会重复升级。

---

## 10. `src/backend/elder_dao.py` + `src/backend/care_plan_dao.py` + `sql/01_schema.sql`：暂停原因

### 问题
复评逻辑恢复最新的暂停计划，但表中没有暂停原因，可能把管理员人工暂停的计划错误恢复。

### 改法
增加暂停原因：

```sql
ALTER TABLE care_plan
ADD COLUMN pause_reason VARCHAR(30) NULL
COMMENT '评估过期/人工暂停/其他/待确认';
```

- 自动暂停存储过程将 `pause_reason` 写为“评估过期”。
- 管理员手动暂停时写“人工暂停”。
- 旧数据不能全部假定为评估过期，先标为“待确认”并人工核对。
- `record_assessment()` 只恢复 `status='暂停' AND pause_reason='评估过期'` 的计划，恢复后清空原因。
- 恢复时锁定计划并检查同一老人不存在其他生效计划。

**验收：** 评估过期计划可在复评后恢复；人工暂停计划保持暂停；已结束计划不恢复。

---

## 11. `sql/04_procs_triggers.sql`：体征 UPDATE 后重算异常标记

### 问题
现有 BEFORE INSERT 触发器在插入时计算 abnormal_flag，但更新 metric_type/metric_value 后可能不同步。

### 改法
新增 BEFORE UPDATE 触发器，复用 INSERT 的同一阈值 CASE 规则：

```sql
CREATE TRIGGER tr_vital_sign_before_update
BEFORE UPDATE ON vital_sign
FOR EACH ROW
BEGIN
  SET NEW.abnormal_flag = CASE NEW.metric_type
    WHEN '心率' THEN IF(NEW.metric_value BETWEEN 60 AND 100, '正常', '待确认')
    WHEN '血氧' THEN IF(NEW.metric_value BETWEEN 95 AND 100, '正常', '待确认')
    -- 其他指标复用现有 INSERT 触发器中的规则
    ELSE '正常'
  END;
END;
```

阈值仅代表当前 Demo 规则，不是适用于所有老人的临床诊断标准；真实业务需专业规则和人工复核。

**验收：** 插入和更新体征后，异常标记均与新指标值一致。

---

## 12. `sql/04_procs_triggers.sql`：护工评分汇总覆盖 INSERT/UPDATE/DELETE

### 问题
仅对新增评分或部分 UPDATE 累加，修改既有评分、删除记录、修改关联护工后可能造成 rating_sum/rating_cnt 失真。

### 改法
优先采用“按质检明细重新聚合”，不要在多个分支里做容易漏减的增量计算：

```sql
SELECT COUNT(score), COALESCE(SUM(score), 0)
FROM quality_inspection
WHERE caregiver_id = ? AND score IS NOT NULL;
```

然后更新 caregiver 的 rating_cnt、rating_sum 和 rating。明确无评分时 rating 是 NULL 还是固定默认值；不要让种子初始 rating 与 sum/count=0 相互矛盾。

触发规则：
- INSERT：重算 NEW.caregiver_id；
- UPDATE：重算 OLD.caregiver_id；若归属变化，再重算 NEW.caregiver_id；
- DELETE：重算 OLD.caregiver_id。

若由触发器维护，注意避免递归和重复累计；若由 DAO 维护，确保所有写入口统一经过该事务逻辑。

**验收：** 新增、修改、删除评分及更换护工后，两名护工的汇总值均正确。

---

## 13. `sql/01_schema.sql`：关键约束建议

1. **当前派单唯一：** 同一订单最多一条 `is_current=1`。可评估 MySQL 函数索引/生成列 + 唯一索引；创建前先清理历史重复数据。
2. **工时护工与派单护工一致：** 两个独立外键不足以保证二者匹配。可去掉 work_hour 冗余 caregiver_id，或用复合唯一键/外键。
3. **质检订单与护工一致：** 插入/更新时验证订单当前派单护工。
4. **账期格式：** `claim_period CHAR(7)` 应验证 YYYY-MM 和月份范围；更稳妥可用 DATE 保存账期首日。

---

## 14. 回归测试清单

### 登录与权限
- [ ] 错误密码计数逐次增加，第 5 次锁定。
- [ ] 锁定期间正确密码不能登录；锁定期后可恢复。
- [ ] 缺少 APP_SECRET_KEY 时启动失败。
- [ ] 写接口 CSRF 校验有效。
- [ ] 家属、护工、管理员只能访问各自授权范围内老人。
- [ ] 普通老人详情不返回完整身份证、地址和无关电话。

### 签到签退
- [ ] 护工不能签退其他护工的工时。
- [ ] 同一工时不能重复签退。
- [ ] 客户端不能自报 fence_result 通过。
- [ ] 坐标内外、缺失、越界等场景均有预期结果。

### 派单和补贴
- [ ] 上午/下午订单正确匹配对应班次或全天班次。
- [ ] 并发派单不超过 schedule.capacity。
- [ ] 改派正确释放旧容量并占用新容量。
- [ ] 小时和次数补贴分别按对应单位计算。
- [ ] 历史账期按账期有效期校验，金额精确到分。

### 评估、应急、质量
- [ ] 复评只恢复评估过期暂停计划。
- [ ] 人工暂停计划不被自动恢复。
- [ ] 定时任务升级超时待响应事件，已响应事件不升级。
- [ ] 体征 UPDATE 后 abnormal_flag 同步。
- [ ] 评分 INSERT/UPDATE/DELETE 后汇总正确。

## 15. 实施顺序

1. 登录失败计数事务回滚。
2. 签退记录归属校验。
3. Session 密钥、Cookie、CSRF 和密码哈希迁移。
4. 老人详情数据范围授权。
5. 全天排班匹配及并发容量控制。
6. 补贴金额和账期校验。
7. 暂停原因、应急定时任务、体征和评分触发器。
8. 数据库约束、README 更新和全量回归。

## 16. 落地前必须核实

- 服务地址经纬度实际存储位置；本文中的 service_longitude/latitude 是占位。
- sys_user 是否保存社区、辖区、机构授权关系；缺少时需新增关联模型。
- service_item.unit 的实际枚举值和 valid_hours 的来源。
- 全天排班 capacity 是全天总量还是分时段容量。
- 应急升级时限沿用当前 Demo 规则，不代表行业规范。
- MySQL 版本对函数索引、CHECK 约束的支持情况。

> 完成标准：每条规则都有明确数据来源、权限边界、事务边界和回归测试。本文是伪代码方案，未经字段核对和测试，不应直接复制上线。
