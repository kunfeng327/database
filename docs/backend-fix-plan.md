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


## 17. 五条业务线端到端流程审查（新增）

> 本节根据当前 `feature/pengkunfeng-backend-remediation` 分支的代码与表结构进行审查，记录的是待改进项，不代表这些流程已经完成。修改前应再次核对最新代码、触发器和前端实际调用。

### 17.1 服务订单状态流转：签到后缺少“服务中”推进

**当前观察：**
- 创建订单后进入“待派单”。
- 派单后进入“已派单”。
- `checkin_work_hour()` 创建工时记录并回填 `dispatch.arrive_time`，但当前逻辑没有同步将订单推进为“服务中”。
- `complete_dispatch()` 将 `dispatch.confirmed` 置为 1，完成状态再由数据库触发器回写。

**风险：** “已派单”和“服务中”在业务上无法可靠区分，依赖订单状态的看板、统计和后续校验可能失真。

**建议状态机：**

```text
待派单 → 已派单 → 服务中 → 待家属确认 → 已完成
   └──────────────→ 已取消
```

- 护工首次有效签到后，将订单从“已派单”推进为“服务中”。
- 护工签退并提交服务记录后，进入“待家属确认”。
- 家属确认后，订单才进入“已完成”。
- 对每次状态变化记录操作人、操作时间和必要原因。
- 若项目不准备实现家属确认，应删除“家属确认”的业务承诺和相关界面文案，明确由谁确认服务完成，不能让字段名代替真实流程。

**验收：** 每个状态都有明确触发动作、允许角色、前置状态和失败条件；签到、签退、重复提交及并发请求不会跳过状态。

### 17.2 护工完成服务与家属确认必须分离

**当前观察：** `complete_dispatch()` 将 `confirmed=1`，而该函数可由护工或社区管理员调用。该字段因此更接近“服务记录已提交/管理端确认”，不能直接解释为“家属已确认”。

此外，当前完成逻辑会在缺少 `arrive_time` 时写入 `NOW()-INTERVAL 90 MINUTE`。这会制造一个并非来自真实签到的到达时间，影响服务时长和审计可信度。

**建议：**
1. 将护工提交服务记录与家属确认拆成两个独立操作。
2. 增加明确的待确认状态或独立确认字段，记录确认人、确认时间和确认结果。
3. 护工签退时必须使用已有的真实签到记录；缺少签到时应拒绝完成，或进入有原因、有审计记录的异常补录流程。
4. 不应通过固定回填“90 分钟前”来补造到达时间。
5. 家属只能确认自己绑定老人对应的当前订单；管理员代办必须记录代办原因和操作人。

**验收：** 护工提交后订单仍待家属确认；非绑定家属不能确认；重复确认被拒绝；无签到记录不能伪造正常服务时长。

### 17.3 老人档案状态必须约束已有订单的后续操作

**当前观察：** `create_order()` 会检查老人档案状态，但 `dispatch_order()` 当前主要检查订单状态、排班和护工资格，没有重新检查老人当前档案状态。

**风险场景：** 老人下单后被管理员暂停服务，待派单订单仍可能继续派单；已经暂停服务的老人也可能继续进入签到流程。

**建议明确规则：**

| 老人档案状态 | 新下单 | 未派单订单 | 已派单未开始 | 已开始服务 |
|---|---|---|---|---|
| 正常 | 允许 | 正常处理 | 正常处理 | 正常处理 |
| 暂停服务 | 禁止 | 暂停派单/由管理员处理 | 原则上暂停，需记录处理决定 | 按安全和服务连续性规则处理，不自动粗暴取消 |
| 注销 | 禁止 | 禁止继续派单并按规则结案 | 进入人工处理 | 保留历史记录并按规则结案 |

- 在派单、签到等关键节点重新检查老人状态，避免只在创建订单时校验一次。
- 暂停或注销时，对未完成订单生成明确的待处理清单。
- 不物理删除历史订单、工时、补贴和应急记录。
- “暂停服务”和“注销”应采用不同规则，注销不应被简单视为普通暂停。

**验收：** 档案状态变化后，既有订单按规则进入对应处理流程；历史记录仍可追溯。

### 17.4 应急事件不能无审计地跳过响应环节

**当前观察：** `complete_emergency()` 在尚无到场时间时会自动补写当前时间，再填写处置结果。这可能使事件从“待响应”直接进入“已处置”，但没有真实响应人的记录。

**建议状态机：**

```text
待响应 → 已响应 → 已处置
    └── 特殊情况处置（必须记录原因、操作人和时间）
```

- 正常处置必须先记录响应人和真实响应时间。
- 已响应后才能正常提交处置结果。
- 如允许特殊情况下直接处置，增加明确的特殊处置原因和授权角色，不得自动伪造响应时间。
- 事件升级只改变事件等级，不应替代响应、到场和处置状态。
- 定时任务与触发器必须使用同一“当前等级起算时间”；升级后从进入新等级的时间重新计算下一阶段时限。

**验收：** 无响应记录不能走正常完成流程；特殊处置有完整审计；每次升级只按当前等级时限计算。

### 17.5 补贴审核、终审与拨付的职责边界

**当前观察：** 补贴状态设计包含“待审核、街道已审、通过、驳回”和拨付状态，但当前角色模型需要进一步明确街道初审、监管终审和财务拨付是否由不同职责承担。

**建议：**
- 明确每个审核状态对应的角色和组织范围。
- 如果业务要求职责分离，初审人与终审人不能是同一操作人；拨付权限也应独立配置。
- 每一步记录操作者、时间、意见和状态变化；驳回必须有原因。
- 终审通过不等于已拨付，拨付必须是单独操作。
- 对已拨付申报的金额、订单关联和账期建立不可随意修改的约束；确需冲正时走有审计记录的更正流程。

**验收：** 未经初审不能终审；未终审通过不能拨付；无权限角色不能越级操作；每次状态变更均可追溯。

### 17.6 照护计划与服务订单的关系需要明确

**待确认的业务规则：** 老人是否必须先有生效照护计划才能下单？订单是否必须属于某个计划？照护计划中的服务频次、项目和责任护工是否参与订单校验？

建议二选一并在需求、接口和数据库中保持一致：

- **计划驱动型：** 只有生效照护计划中的服务项目和频次可以下单，订单关联 `plan_id`，系统检查计划有效期和剩余服务额度。
- **计划指导型：** 照护计划只是服务建议，家属仍可自主选择服务项目；订单不强制关联计划，但应记录是否符合计划建议。

不能一边把照护计划作为核心业务模块，一边让订单完全绕过计划，却没有说明这是有意设计。

**验收：** 选定规则后，前端提示、下单校验、数据关联和统计口径一致。

### 17.7 健康异常与应急响应之间建立明确衔接

**待确认的业务规则：** 体征异常目前有异常标记和人工确认思路，但需要明确异常是否会创建应急事件，以及谁负责判断和升级。

建议流程：

```text
体征采集 → 异常标记 → 人工复核
                         ├─ 排除异常 → 记录复核结果
                         └─ 确认需处置 → 创建应急事件 → 响应 → 处置
```

- 不要把所有异常指标自动等同于应急事件。
- 异常阈值应标明为 Demo 规则，不作为临床诊断结论。
- 创建应急事件时关联来源体征记录，避免重复创建和丢失上下文。
- 复核人、复核时间、结论和后续事件 ID 应可追溯。

**验收：** 异常记录可追溯到复核结果；需要应急处置时能关联应急事件；排除异常时不会错误触发应急流程。

### 17.8 订单取消、改派与排班容量形成一致闭环

- 增加订单取消操作，明确家属、社区管理员等角色各自可取消的状态范围。
- 取消必须记录原因、操作人和时间；已经开始或已完成的订单不能走普通取消流程。
- 取消待派单订单不应占用排班容量；取消已派单订单必须释放当前派单的容量。
- 改派时必须先正确关闭旧派单并释放容量，再创建新派单并占用新容量；整个过程放在同一事务内。
- 已完成订单如需纠错，应走撤销/冲正等可审计流程，不能直接改回待派单。

**验收：** 取消、改派、并发派单后，`schedule.booked` 与当前有效派单数一致。

### 17.9 业务流程整改优先级

| 优先级 | 整改项 | 原因 |
|---|---|---|
| P0 | 护工服务完成与家属确认分离；禁止补造签到时间 | 影响订单真实性和服务审计 |
| P0 | 签到后推进“服务中”，补齐订单状态机 | 影响核心服务闭环和统计 |
| P0 | 老人暂停/注销状态约束派单与签到 | 防止已停止服务的档案继续产生服务 |
| P0 | 应急事件响应、处置状态不可无审计跳过 | 影响应急记录可信度 |
| P1 | 补贴初审、终审、拨付职责分离 | 影响资金流程和权限边界 |
| P1 | 明确照护计划与订单关系 | 避免模块孤立、业务规则不一致 |
| P1 | 健康异常与应急事件衔接 | 避免异常记录缺少后续处理 |
| P1 | 订单取消与改派容量闭环 | 保证订单、派单、排班数据一致 |

### 17.10 端到端回归场景

- [ ] 正常订单：建档 → 评估 → 下单 → 派单 → 签到 → 服务中 → 签退 → 家属确认 → 已完成 → 补贴申报。
- [ ] 老人暂停：下单后暂停档案，验证未派单订单、已派单订单和已开始服务分别按规则处理。
- [ ] 护工异常：无签到、重复签到、无签退、重复签退、护工代替家属确认等场景均被正确拦截。
- [ ] 改派取消：派单后取消、派单后改派、并发争抢容量，验证 booked 不多计、不少计。
- [ ] 应急闭环：待响应超时升级、响应后不再升级、特殊处置有原因、已处置不可重复完成。
- [ ] 健康异常：异常复核排除、确认需处置并创建关联应急事件。
- [ ] 补贴闭环：初审驳回、重新申报/复核、终审通过、拨付，以及已拨付记录的更正审计。
- [ ] 照护计划：分别验证“计划驱动型”或“计划指导型”选定规则，不允许实现与文档口径冲突。

---

## 18. 实施记录（2026-12-19）

实施分支：`feature/pengkunfeng-backend-remediation`，已合入 `develop`。下表逐条对应**第 1–16 节**；第 17 节「五条业务线端到端流程审查」是实施期间追加的另一轮待办，**尚未实施**，见下方「未完成」。回归测试在 `tests/`，共 139 项，需连接重新导入种子的 MySQL。

### 已完成

| 章节 | 落地位置 | 回归测试 |
|---|---|---|
| §2 登录失败计数 | `app.py` 登录路由 | `test_auth_login.py` |
| §3 密钥 / Cookie / CSRF | `app.py` `load_session_config`、`enforce_csrf`；`db.py` | `test_session_security.py` |
| §4 签退归属校验 | `line3_dao.py` `checkin_work_hour` / `checkout_work_hour`（游标版） | `test_line3_fence_security.py` |
| §5 后端围栏判定 | `line3_dao.py` `verify_fence` | 同上 |
| §6 老人数据范围授权 | 新增 `access.py`；`app.py` 各老人相关路由 | `test_elder_access.py` |
| §7 全天排班匹配与并发 | `order_dao.py`；`04_procs_triggers.sql` 派单触发器 | `test_schedule_all_day.py` |
| §8 补贴按单位计算 | `line5_dao.py`；`app.py` `evaluate_policy_for_claim` | `test_subsidy_amount.py` |
| §9 应急定时升级 | 新增 `jobs.py` | `test_emergency_escalation.py` |
| §10 暂停原因 | `01_schema.sql`；`elder_dao.py`；`care_plan_dao.py`；存储过程 | `test_care_plan_pause_reason.py` |
| §11 体征 UPDATE 重算 | `04_procs_triggers.sql` `tr_vital_sign_before_update` | `test_trigger_recalc.py` |
| §12 评分汇总增删改 | `sp_recalc_caregiver_rating` + 3 个触发器 | `test_trigger_recalc.py` |
| §13 数据约束 | `01_schema.sql`；质检一致性触发器 | `test_schema_constraints.py` |
| P2 README | `README.md` | — |

### §16 待确认项的实际结论

| 待确认项 | 结论 |
|---|---|
| 服务地址经纬度存放位置 | 库里原本没有坐标字段。在 `community` 上新增 `longitude` / `latitude`（社区服务点），围栏半径沿用已有的 `service_radius_km`。种子坐标是演示用近似值，1–4 号社区取自原签到位置样例。社区坐标为空时签到签退被拒绝，不默认通过。 |
| 社区 / 辖区 / 机构授权关系 | `sys_user` 原本没有。新增 `community_id`（社区管理员）、`district`（监管人员）、`agency`（机构负责人）。**未绑定表示不限范围**，种子里的三个管理账号都没有绑定，演示行为与之前一致。 |
| `service_item.unit` 枚举与工时来源 | 枚举是 `次` / `小时`；小时数取 `work_hour.valid_hours`。 |
| 全天排班 capacity 语义 | 定义为上午+下午的合计容量，单行 `booked` / `capacity`。 |
| 政策有效期规则 | 账期整月（当月首日到月末）必须落在政策有效期内。 |
| 应急升级时限的起算点 | 从进入当前等级的时刻起算：从未升级过用 `occur_time`，升级过用 `escalated_at`。因此 一般 → 60 分钟后 紧急 → 再 30 分钟 危急。触发器原先按 `occur_time` 起算，升级到紧急后会立刻再升危急，紧急档形同虚设，这里做了改动。 |
| 无评分时的护工 `rating` | `rating_sum` 与 `rating_cnt` 置 0，`rating` 保留档案当前值（列是 NOT NULL）。种子中从未被抽查的护工，其初始评分与「次数 0」并存，属于已知的数据口径，没有改种子。 |
| MySQL 版本 | 开发环境 9.7，函数式生成列 + 唯一索引、`REGEXP` 的 CHECK 约束均可直接使用。 |

### 文档之外顺手修掉的问题

- **删除派单不释放容量**：原先没有 DELETE 触发器，直接删除派单行会让 `schedule.booked` 永久虚增。新增 `tr_dispatch_after_delete`。
- **种子 `booked` 同步不分班次**：原同步语句只按日期计数，上午、下午两行都被记成当天总数。这就是 `test_line2_integration.py::test_schedule_booked_matches_current_dispatches` 一直失败的原因。
- **同一订单可有多条当前派单**、**工时护工可与派单护工不一致**、**质检护工可与订单派单护工不一致**：均已由数据库约束兜底。

### 未完成

- **§3 密码哈希迁移到 Argon2id / bcrypt**：没有做。需要三处联动改动——`sys_user.password_hash` 从 `CHAR(64)` 扩到 `VARCHAR(255)`、新增依赖（`启动演示.bat` 目前只装 flask 和 pymysql）、种子账号哈希生成方式。属于独立的 schema 迁移，建议单独一批处理。当前仍是 SHA256(盐+密码)。
- **第 17 节 全部条目**（订单状态机与家属确认分离、老人暂停/注销约束派单与签到、应急事件不可跳过响应、补贴初审/终审/拨付职责分离、照护计划与订单的关系、健康异常与应急事件衔接、订单取消）均未实施。其中多项是需要先定业务规则的设计决策（如是否引入「待家属确认」状态、计划驱动型还是计划指导型），改动会涉及订单状态枚举、接口语义和前端流程，建议确认规则后另开一轮。
- **前端**：旧页面尚未适配新接口（CSRF 请求头、签到签退坐标、脱敏字段等），对接要点见 README「前端对接要点」。

### 升级注意

本轮改了表结构并新增触发器、存储过程，`01_schema.sql` 是整库重建。已有数据库请重新导入；不重建时的 `ALTER` 语句写在 `01_schema.sql` 对应表的注释里。
