# Flask 后端业务架构与文件伪代码设计

> 适用仓库：`kunfeng327/database`  
> 目标分支：`develop`  
> 技术约束：Flask + PyMySQL + MySQL + 原生 HTML/CSS/JavaScript  
> 文档性质：目标架构与伪代码设计，不代表代码已经完成拆分或功能已经全部接入。  
> 设计原则：以业务流程划分模块，以 Routes / Services / Repositories 分层；保留现有接口语义，分阶段迁移，不一次性重写。

---

## 1. 设计目标与边界

系统围绕社区居家养老服务闭环组织：

1. 用户登录、身份识别与权限控制；
2. 老人建档、能力评估与评估到期管理；
3. 照护计划制定、调整和暂停；
4. 服务项目查询、家属/社区下单、护工推荐、派单和改派；
5. 护工资质、排班、签到签退、工时统计；
6. 健康设备、体征数据、异常确认；
7. 应急事件创建、响应、升级和完成；
8. 补贴政策、补贴申报、审核和拨付；
9. 服务质量抽查、整改和复核；
10. 首页总览、报表与定时维护任务。

采用**模块化单体**，而不是微服务。所有业务模块运行在同一个 Flask 应用和同一个部署单元中，但通过明确的模块边界组织代码。

### 1.1 本次设计不代表已经实现的功能

- 当前 `app.py` 已接入登录、老人档案/评估、照护计划、订单派单、护工排班与签到签退、补贴和质量监管等主要接口。
- 当前仓库存在 `line4_dao.py`，但现有 Flask 路由尚未形成健康监测与应急响应的完整 API 闭环。因此本文为线 4 设计目标接口和伪代码，不能将其描述为已经可从前端完整操作。
- 当前签到围栏结果不能等同于服务端真实 GPS 定位验证。若后续接入定位，应由服务端验证坐标、围栏范围和定位数据可信度，不能只信任前端提交的 `fence_result`。
- 定时任务目录是目标设计。当前按请求触发的每日检查不等同于独立、可靠的后台调度器。

## 2. 推荐目录结构

以下是目标结构。目录可以分阶段创建；没有实际代码前不必创建空文件。

```text
database/
├── README.md
├── requirements.txt
├── 启动演示.bat
│
├── docs/
│   ├── backend-fix-plan.md
│   ├── project-structure-improvement.md
│   └── flask-architecture-pseudocode.md
│
├── sql/
│   ├── 01_schema.sql
│   ├── 02_seed.sql
│   ├── 03_views.sql
│   ├── 04_procs_triggers.sql
│   └── 05_line5_queries.sql
│
├── src/
│   ├── backend/
│   │   ├── app.py                         # 应用创建、蓝图注册、启动
│   │   ├── config_example.py              # 可提交的配置模板
│   │   ├── config_local.py                # 本地私有配置，不提交 Git
│   │   ├── extensions.py                  # 可选：扩展初始化入口
│   │   │
│   │   ├── common/
│   │   │   ├── __init__.py
│   │   │   ├── db.py                      # 连接工厂、事务上下文
│   │   │   ├── auth.py                    # 当前用户身份读取
│   │   │   ├── decorators.py              # 登录和角色权限装饰器
│   │   │   ├── errors.py                  # 统一业务异常
│   │   │   ├── response.py                # 统一 JSON 响应
│   │   │   ├── serializers.py             # datetime/Decimal 序列化
│   │   │   └── validators.py              # 通用参数校验
│   │   │
│   │   ├── modules/
│   │   │   ├── auth/
│   │   │   │   ├── __init__.py
│   │   │   │   ├── routes.py
│   │   │   │   ├── service.py
│   │   │   │   └── repository.py
│   │   │   │
│   │   │   ├── dashboard/
│   │   │   │   ├── __init__.py
│   │   │   │   ├── routes.py
│   │   │   │   ├── service.py
│   │   │   │   └── repository.py
│   │   │   │
│   │   │   ├── elder/
│   │   │   │   ├── __init__.py
│   │   │   │   ├── routes.py
│   │   │   │   ├── service.py
│   │   │   │   └── repository.py
│   │   │   │
│   │   │   ├── care/
│   │   │   │   ├── __init__.py
│   │   │   │   ├── routes.py
│   │   │   │   ├── service.py
│   │   │   │   └── repository.py
│   │   │   │
│   │   │   ├── order/
│   │   │   │   ├── __init__.py
│   │   │   │   ├── routes.py
│   │   │   │   ├── service.py
│   │   │   │   └── repository.py
│   │   │   │
│   │   │   ├── caregiver/
│   │   │   │   ├── __init__.py
│   │   │   │   ├── routes.py
│   │   │   │   ├── service.py
│   │   │   │   └── repository.py
│   │   │   │
│   │   │   ├── health/
│   │   │   │   ├── __init__.py
│   │   │   │   ├── routes.py
│   │   │   │   ├── service.py
│   │   │   │   └── repository.py
│   │   │   │
│   │   │   ├── emergency/
│   │   │   │   ├── __init__.py
│   │   │   │   ├── routes.py
│   │   │   │   ├── service.py
│   │   │   │   └── repository.py
│   │   │   │
│   │   │   ├── subsidy/
│   │   │   │   ├── __init__.py
│   │   │   │   ├── routes.py
│   │   │   │   ├── service.py
│   │   │   │   └── repository.py
│   │   │   │
│   │   │   └── quality/
│   │   │       ├── __init__.py
│   │   │       ├── routes.py
│   │   │       ├── service.py
│   │   │       └── repository.py
│   │   │
│   │   ├── jobs/
│   │   │   ├── __init__.py
│   │   │   ├── assessment_expiry.py
│   │   │   ├── emergency_timeout.py
│   │   │   └── certificate_expiry.py
│   │   │
│   │   └── tests/
│   │       ├── conftest.py
│   │       ├── test_auth.py
│   │       ├── test_elder.py
│   │       ├── test_order.py
│   │       ├── test_caregiver.py
│   │       ├── test_health.py
│   │       ├── test_emergency.py
│   │       ├── test_subsidy.py
│   │       └── test_quality.py
│   │
│   └── frontend/
│       ├── index.html
│       ├── css/
│       └── js/
│
└── 文档/
    └── 课程设计与小组协作材料
```

### 2.1 模块划分依据

| 模块 | 业务职责 | 主要业务对象 |
|---|---|---|
| auth | 登录、登出、当前用户、角色权限 | sys_user、登录状态 |
| dashboard | 首页总览、统计报表、待处理事项 | 统计视图、业务汇总 |
| elder | 老人档案、家庭信息、能力评估 | elder、assessment、community |
| care | 照护计划、计划状态、服务套餐 | care_plan、服务套餐 |
| order | 服务项目、下单、推荐、派单、改派、完成 | service_order、dispatch、service_item |
| caregiver | 护工资质、排班、签到签退、工时 | caregiver、schedule、work_hour |
| health | 设备绑定、体征数据、异常标记和确认 | 设备、体征记录 |
| emergency | 应急事件、响应记录、升级和完成 | 应急事件、响应记录 |
| subsidy | 补贴政策、申报、审核、拨付 | subsidy_policy、subsidy_claim |
| quality | 随机抽查、评分、整改和复核 | quality_inspection、rectification |

模块按照业务职责划分，不要求一个数据库表对应一个 Python 模块。一个业务模块可以访问多张表；一个完整业务流程也可能调用其他模块公开的 Service。

## 3. 分层调用规则

```text
浏览器 / 前端
    │ HTTP 请求
    ▼
modules/<业务>/routes.py
    │ 解析参数、登录与角色校验、HTTP 响应
    ▼
modules/<业务>/service.py
    │ 业务规则、流程编排、事务边界
    ├──────────────► 其他模块公开的 Service
    ▼
modules/<业务>/repository.py
    │ SQL 查询、插入、更新、行锁
    ▼
common/db.py
    │ 连接与事务管理
    ▼
MySQL
```

### 3.1 各层职责

| 层 | 应该负责 | 不应该负责 |
|---|---|---|
| Routes | URL、请求参数、认证授权、状态码和响应 | 复杂 SQL、完整业务流程 |
| Service | 业务校验、状态流转、跨 Repository 协调、事务 | 读取 Flask request、拼接 HTTP 响应 |
| Repository | SQL、数据读写、必要的 `SELECT ... FOR UPDATE` | 角色判断、HTTP 状态码、复杂业务决策 |
| Common | 连接、事务、异常、序列化、通用校验 | 具体业务规则 |

### 3.2 必须遵守的依赖方向

- Routes 可以调用本模块 Service。
- Service 可以调用本模块 Repository，以及其他模块明确公开的 Service。
- Repository 只处理持久化，不反向调用 Service。
- Repository 不自行提交事务；事务由 Service 用例统一管理。
- 不允许模块 A 直接修改模块 B 的业务状态表来绕过模块 B 的规则。
- 简单只读接口可由 Service 调用 Repository；不要为了形式给每个简单查询增加无意义的层。

## 4. 公共基础文件伪代码

以下均为逻辑伪代码，不能直接复制运行。

### 4.1 `app.py` — 应用入口

职责：创建 Flask 应用、加载配置、注册蓝图、注册统一错误处理、挂载前端入口。

```python
function create_app():
    app = Flask(__name__)

    app.config.load(config_from_environment_or_local_file)

    initialize_extensions(app)
    register_error_handlers(app)

    app.register_blueprint(auth_bp, url_prefix="/api")
    app.register_blueprint(dashboard_bp, url_prefix="/api")
    app.register_blueprint(elder_bp, url_prefix="/api")
    app.register_blueprint(care_bp, url_prefix="/api")
    app.register_blueprint(order_bp, url_prefix="/api")
    app.register_blueprint(caregiver_bp, url_prefix="/api")
    app.register_blueprint(health_bp, url_prefix="/api")
    app.register_blueprint(emergency_bp, url_prefix="/api")
    app.register_blueprint(subsidy_bp, url_prefix="/api")
    app.register_blueprint(quality_bp, url_prefix="/api")

    register_frontend_routes(app)
    return app

if this_file_is_started_directly:
    app = create_app()
    app.run(debug=development_mode)
```

注意：应用入口不再直接定义每条业务 API，也不直接写业务 SQL。

### 4.2 `config_example.py` — 配置模板

```python
CONFIG:
    SECRET_KEY = read_from_environment()
    DB_HOST = read_from_environment()
    DB_PORT = read_from_environment()
    DB_NAME = read_from_environment()
    DB_USER = read_from_environment()
    DB_PASSWORD = read_from_environment()
    SESSION_TIMEOUT = configured_duration
    COOKIE_HTTPONLY = true
    COOKIE_SECURE = enabled_when_using_https
    COOKIE_SAMESITE = appropriate_same_site_policy

validate_required_secrets()
reject_demo_secret_in_production()
```

真实密码和生产密钥只能放在环境变量或本地私有配置中，不提交到 Git。

### 4.3 `common/db.py` — 数据库连接和事务

```python
function get_connection():
    return pymysql.connect(
        host=config.DB_HOST,
        database=config.DB_NAME,
        user=config.DB_USER,
        password=config.DB_PASSWORD,
        cursorclass=DictCursor
    )

function transaction():
    connection = get_connection()
    try:
        yield connection.cursor()
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

function query_all(sql, params):
    open connection
    execute parameterized sql
    fetch rows
    serialize rows
    close connection
    return rows
```

事务约定：

- 一个业务用例只有一个事务所有者。
- Repository 接收当前事务的 cursor，不自行 commit、rollback 或 close。
- 多表写入必须放在同一个事务内。
- 失败时整体回滚，不能只回滚部分 SQL。
- 只读查询可以使用公共查询方法管理连接生命周期。
- 所有 SQL 使用参数化查询，不拼接用户输入。

### 4.4 `common/auth.py` 与 `common/decorators.py`

```python
function get_current_user():
    read uid and role from trusted server-side session
    if uid does not exist:
        raise AuthenticationRequired
    return user_context

function login_required(allowed_roles=None):
    wrapper(request_handler):
        user = get_current_user()
        if allowed_roles exists and user.role not in allowed_roles:
            raise PermissionDenied
        return request_handler(user)
    return wrapper
```

权限校验不能只依赖前端隐藏按钮。每个涉及老人、订单、派单、健康记录的接口还必须校验数据归属范围。

### 4.5 `common/errors.py`、`response.py`、`serializers.py`

```python
class BusinessError(message, error_code):
    store safe business message and code

function success(data):
    return {"ok": true, "data": serialize(data)}

function failure(message, code):
    return {"ok": false, "msg": message, "code": code}

function serialize(value):
    datetime -> formatted datetime
    date -> formatted date
    Decimal -> safe numeric representation
    timedelta -> seconds
    nested dict/list -> recursively serialize
```

错误处理应区分参数错误、未登录、无权限、业务规则冲突、数据库约束冲突和未知服务器错误。未知异常不能把 SQL、密码、密钥或堆栈信息直接返回给浏览器。

## 5. 业务模块文件与伪代码

## 5.1 auth — 登录与身份管理

文件：
- `modules/auth/routes.py`
- `modules/auth/service.py`
- `modules/auth/repository.py`

业务流程：登录请求 → 查询用户 → 检查账号状态和锁定状态 → 校验密码 → 更新登录失败计数/登录时间 → 建立会话。

`routes.py`

```python
POST /login:
    body = parse_json()
    result = auth_service.login(body.username, body.password)
    establish_session(result.user)
    return success(public_user_info)

POST /logout:
    clear_session()
    return success("已退出")

GET /me:
    user = require_login()
    return success(public_user_info(user))
```

`service.py`

```python
function login(username, password):
    validate_required(username, password)

    with transaction() as cursor:
        user = repository.find_user_for_login(cursor, username)

        if user_not_found_or_disabled:
            return generic_login_failure

        if account_is_locked:
            return account_locked_failure

        if password_is_wrong:
            repository.increase_failed_attempts(cursor, user.id)
            if failure_limit_reached:
                repository.lock_account(cursor, user.id, lock_duration)
            commit failure counter and lock state
            return generic_login_failure

        repository.reset_failed_attempts(cursor, user.id)
        repository.update_last_login(cursor, user.id)

    return authenticated_user_context
```

关键点：失败次数和锁定状态必须在事务提交后再向外报告登录失败，不能先更新数据库、随后抛异常导致事务回滚。

`repository.py`

```python
find_user_for_login(cursor, username):
    SELECT user by username FOR UPDATE

increase_failed_attempts(cursor, user_id):
    UPDATE failed_attempts

lock_account(cursor, user_id, duration):
    UPDATE locked_until

reset_failed_attempts(cursor, user_id):
    reset counter and lock timestamp

update_last_login(cursor, user_id):
    UPDATE last_login
```

## 5.2 dashboard — 首页总览与报表

文件：`routes.py`、`service.py`、`repository.py`

`routes.py`

```python
GET /stats:
    require role in community_admin, regulator, agency_manager
    data = dashboard_service.get_overview(current_user)
    return success(data)
```

`service.py`

```python
function get_overview(user):
    validate user role
    return {
        normal_elder_count,
        active_order_count,
        overdue_pending_order_count,
        expired_assessment_plan_count,
        subsidy_claims_in_progress,
        rectifications_pending
    }
```

`repository.py`

```python
query overview counts from approved views and aggregate SQL
apply community/data scope when required
return aggregate result
```

统计接口只返回当前角色有权查看的汇总数据，不应顺便返回身份证号、家庭电话等明细。

## 5.3 elder — 老人档案与能力评估

文件：`routes.py`、`service.py`、`repository.py`

主要接口：
- `GET /elders`
- `POST /elders`
- `PATCH /elders/<elder_id>`
- `GET /elders/<elder_id>/detail`
- `GET /elders/<elder_id>/assessments`
- `POST /elders/<elder_id>/assessments`
- 老人未评估、社区分布等报表接口。

`routes.py`

```python
GET /elders:
    user = require_login()
    return success(elder_service.list_elders(user))

POST /elders:
    require_role(community_admin)
    body = parse_and_validate_json()
    return success(elder_service.create_elder(body, current_user))

GET /elders/<id>/detail:
    user = require_login()
    return success(elder_service.get_detail(id, user))

POST /elders/<id>/assessments:
    require_role(community_admin)
    body = parse_json()
    return success(elder_service.record_assessment(id, body, current_user))
```

`service.py`

```python
function list_elders(user):
    if user.role == family:
        return repository.list_by_bound_elder(user.elder_id)
    if user.role == caregiver:
        return only_elder_data_needed_for_assigned_work(user)
    return repository.list_by_authorized_scope(user)

function get_detail(elder_id, user):
    elder = repository.find_by_id(elder_id)
    if elder does not exist:
        raise NotFound
    assert_user_can_access_elder(user, elder)
    return filter_fields_by_role(elder, user.role)

function record_assessment(elder_id, input, operator):
    validate elder exists and is active
    validate scale and score range
    calculate ability level according to documented project rule
    calculate assessment expiry date
    with transaction:
        save assessment
        update or restore eligible care plan according to explicit pause reason
    return assessment result
```

`repository.py`

```python
find_elder(cursor, elder_id)
list_elders_for_scope(cursor, scope)
insert_elder(cursor, elder_data)
update_elder(cursor, elder_id, allowed_fields)
list_assessments(cursor, elder_id)
insert_assessment(cursor, assessment_data)
list_unassessed_solitary(cursor)
list_community_distribution(cursor)
```

数据权限要求：家属只能查看绑定老人；其他角色也必须按其业务职责限制字段和数据范围。不能因为接口要求登录，就默认可以查看所有老人的完整身份证号、住址和监护人电话。

## 5.4 care — 照护计划

文件：`routes.py`、`service.py`、`repository.py`

主要接口：
- `GET /care-plans`
- `POST /care-plans`
- `PATCH /care-plans/<plan_id>`
- 查询可选护工、服务套餐。

`routes.py`

```python
GET /care-plans:
    user = require_login()
    return success(care_service.list_plans(user))

POST /care-plans:
    require_role(community_admin)
    return success(care_service.create_plan(parse_json(), current_user))

PATCH /care-plans/<id>:
    require_role(community_admin)
    return success(care_service.update_plan(id, parse_json(), current_user))
```

`service.py`

```python
function create_plan(input, operator):
    validate elder and assessment eligibility
    validate selected package and caregiver if applicable
    validate plan dates and status
    save plan in transaction
    return created plan

function pause_expired_plans():
    find plans whose latest assessment has expired
    pause only plans that are eligible for automatic pause
    record pause_reason = assessment_expired
    do not overwrite manually paused or terminated plans

function restore_after_reassessment(elder_id):
    restore only a plan paused for assessment_expired
    do not restore manually paused plans
```

`repository.py`

```python
list_plans(cursor, data_scope)
insert_plan(cursor, plan)
update_plan(cursor, plan_id, allowed_changes)
find_expired_assessment_plans(cursor, today)
pause_plan(cursor, plan_id, pause_reason)
find_restorable_plan(cursor, elder_id, pause_reason)
restore_plan(cursor, plan_id)
```

自动暂停和人工暂停必须区分原因，避免老人完成复评后错误恢复人工暂停的计划。

## 5.5 order — 服务下单、推荐、派单、改派与完成

文件：`routes.py`、`service.py`、`repository.py`

主要接口：
- `GET /items`
- `GET /orders`
- `POST /orders`
- `GET /orders/<order_id>/recommend`
- `POST /orders/<order_id>/dispatch`
- `POST /dispatches/<dispatch_id>/complete`
- `POST /dispatches/<dispatch_id>/reassign`

`routes.py`

```python
POST /orders:
    user = require_role(family, community_admin)
    input = parse_json()
    return success(order_service.create_order(input, user))

GET /orders/<id>/recommend:
    require_role(community_admin)
    return success(order_service.recommend_caregivers(id))

POST /orders/<id>/dispatch:
    require_role(community_admin)
    caregiver_id = parse_json().caregiver_id
    return success(order_service.dispatch(id, caregiver_id, current_user))

POST /dispatches/<id>/complete:
    require_role(caregiver, community_admin)
    return success(order_service.complete(id, input, current_user))

POST /dispatches/<id>/reassign:
    require_role(community_admin)
    return success(order_service.reassign(id, reason, current_user))
```

`service.py`

```python
function create_order(input, user):
    elder_id = bound_elder_id_if_family(user, input.elder_id)
    validate elder belongs to user when user is family
    validate elder is active
    validate latest assessment is valid
    validate service item is available
    calculate amount using Decimal and pricing rule
    insert order in transaction
    return order

function recommend_caregivers(order_id):
    order = load order
    validate order is pending dispatch
    candidates = query caregivers who:
        are on duty
        have valid required certificate
        cover elder community/service area
        have matching shift and remaining capacity
        are not blocked by unresolved quality rectification
    return ranked candidates with explainable reasons

function dispatch(order_id, caregiver_id, operator):
    with one transaction:
        lock order row FOR UPDATE
        verify order still pending dispatch
        verify elder assessment remains valid
        verify caregiver qualification and service area
        verify schedule capacity and shift compatibility
        insert dispatch record
        update order state
    return dispatch result

function complete(dispatch_id, input, user):
    with transaction:
        load dispatch and lock relevant rows
        verify dispatch belongs to current caregiver unless authorized operator
        verify dispatch is in a completable state
        record service completion and note
        update dispatch/order state consistently
    return completion result

function reassign(dispatch_id, reason, operator):
    require non-empty reason
    with transaction:
        lock current dispatch and order
        verify dispatch is current and order can be reassigned
        preserve old dispatch history and reason
        release old schedule capacity according to data model
        return order to pending dispatch
    return reassignment result
```

`repository.py`

```python
list_orders(cursor, user_scope)
find_order(cursor, order_id, for_update=false)
insert_order(cursor, order_data)
find_recommended_caregivers(cursor, order_id)
lock_order(cursor, order_id)
insert_dispatch(cursor, order_id, caregiver_id)
update_order_status(cursor, order_id, status)
find_dispatch(cursor, dispatch_id, for_update=false)
complete_dispatch(cursor, dispatch_id, completion_data)
reassign_dispatch(cursor, dispatch_id, reason)
```

并发要求：派单时锁定订单行，保证同一订单不能被两个请求同时派出。数据库层还应增加能够表达“同一订单最多一个当前有效派单”的约束或等价机制，避免其他入口绕过应用层规则。

## 5.6 caregiver — 护工、排班、签到签退与工时

文件：`routes.py`、`service.py`、`repository.py`

主要接口：
- 护工列表、资格证书到期预警；
- 排班查询、单日排班、批量排班；
- 待签到任务；
- 签到、签退、异常工时复核；
- 月度工时与服务量汇总。

`routes.py`

```python
GET /caregivers:
    require_role(authorized_roles)
    return success(caregiver_service.list_caregivers(current_user))

GET /schedules:
    require_role(authorized_roles)
    return success(caregiver_service.list_schedules(current_user))

POST /schedules/batch:
    require_role(agency_manager, community_admin)
    return success(caregiver_service.create_batch_schedule(parse_json()))

POST /checkin:
    require_role(caregiver)
    return success(caregiver_service.checkin(parse_json(), current_user))

POST /checkout:
    require_role(caregiver)
    return success(caregiver_service.checkout(parse_json(), current_user))

POST /work-hours/<id>/review:
    require_role(authorized_reviewer)
    return success(caregiver_service.review_work_hours(id, parse_json()))
```

`service.py`

```python
function create_batch_schedule(input):
    validate caregiver and date range
    validate shift values and capacity
    reject duplicate/conflicting schedule
    save batch in transaction

function checkin(input, user):
    find dispatch and verify it belongs to user.caregiver_id
    verify dispatch status and allowed check-in window
    validate location evidence according to actual supported capability
    create check-in record
    return result

function checkout(input, user):
    find work record and verify ownership again
    verify check-in exists and checkout has not already happened
    calculate duration using server-side timestamps
    mark unusual duration for manual review
    save checkout and duration in transaction

function review_work_hours(record_id, decision, reviewer):
    verify reviewer permission
    verify record is pending review
    record decision, reviewer and reason
```

`repository.py`

```python
list_caregivers(cursor, filters)
find_caregiver(cursor, caregiver_id)
list_certificate_warnings(cursor, today)
list_schedules(cursor, scope, date_range)
insert_schedule(cursor, schedule)
find_dispatch_for_checkin(cursor, dispatch_id)
insert_checkin(cursor, dispatch_id, caregiver_id, timestamp, location_data)
find_work_record(cursor, record_id, for_update=true)
update_checkout(cursor, record_id, timestamp, duration)
list_pending_work_hour_reviews(cursor)
review_work_hour(cursor, record_id, decision, reviewer, reason)
get_monthly_work_summary(cursor, caregiver_id, month)
```

签退必须重新验证工时记录属于当前护工，不能仅凭前端传入的记录 ID 操作他人数据。

## 5.7 health — 健康设备与体征监测

说明：本模块是目标 API 设计；当前 DAO 已有部分数据操作，但需补齐 Flask 路由、Service、权限和前端调用后才算完整接入。

文件：`routes.py`、`service.py`、`repository.py`

建议接口：
- `GET /health/devices`
- `POST /health/devices/bind`
- `POST /health/readings`
- `GET /elders/<elder_id>/health-readings`
- `POST /health/readings/<reading_id>/confirm`

`routes.py`

```python
POST /health/readings:
    require_role(device_gateway_or_authorized_operator)
    input = parse_json()
    return success(health_service.record_reading(input, current_user))

GET /elders/<id>/health-readings:
    user = require_login()
    return success(health_service.list_readings(id, user))

POST /health/readings/<id>/confirm:
    require_role(community_admin_or_authorized_clinical_role)
    return success(health_service.confirm_abnormality(id, parse_json(), current_user))
```

`service.py`

```python
function record_reading(input, operator):
    verify device exists, is active and is bound to the elder
    validate measurement type, unit, value and timestamp
    save reading
    evaluate configured threshold/rule
    if abnormal:
        mark reading abnormal
        create review task or notify authorized role
    return saved reading and abnormal flag

function confirm_abnormality(reading_id, decision, operator):
    verify data scope and reviewer permission
    lock reading
    verify reading is awaiting confirmation
    save confirmation result, operator and timestamp
    if escalation criteria are met:
        call emergency_service.create_event(...)
    return confirmation result

function list_readings(elder_id, user):
    verify user can access this elder's health data
    return repository.list_readings(elder_id, filters)
```

`repository.py`

```python
find_device(cursor, device_id)
find_active_device_binding(cursor, device_id)
insert_reading(cursor, reading)
mark_reading_abnormal(cursor, reading_id, rule_code)
find_reading(cursor, reading_id, for_update=true)
confirm_reading(cursor, reading_id, decision, operator, timestamp)
list_readings(cursor, elder_id, filters)
```

体征异常阈值应由业务规则配置并注明单位和适用人群。系统提示属于辅助监测，不替代专业医疗判断。

## 5.8 emergency — 应急事件与响应

文件：`routes.py`、`service.py`、`repository.py`

建议接口：
- `GET /emergencies`
- `POST /emergencies`
- `POST /emergencies/<id>/acknowledge`
- `POST /emergencies/<id>/resolve`
- `POST /emergencies/<id>/escalate`

`routes.py`

```python
POST /emergencies:
    require_role(authorized_roles_or_health_service)
    return success(emergency_service.create_event(parse_json(), current_user))

POST /emergencies/<id>/acknowledge:
    require_role(authorized_responder)
    return success(emergency_service.acknowledge(id, current_user))

POST /emergencies/<id>/resolve:
    require_role(authorized_responder)
    return success(emergency_service.resolve(id, parse_json(), current_user))
```

`service.py`

```python
function create_event(input, operator):
    verify elder and event source
    validate severity and event description
    with transaction:
        create emergency event
        create initial response task
        set response deadline according to severity policy
    return event

function acknowledge(event_id, responder):
    with transaction:
        lock event
        verify event is open and responder is authorized
        record responder and acknowledgement time
        update event state

function resolve(event_id, resolution, responder):
    with transaction:
        lock event
        verify event has been acknowledged and is not already resolved
        record resolution and evidence
        mark event resolved

function escalate_overdue_events(now):
    find events past response deadline and not resolved
    escalate each event idempotently
    record escalation level and timestamp
```

`repository.py`

```python
insert_event(cursor, event_data)
find_event(cursor, event_id, for_update=true)
insert_response_task(cursor, event_id, deadline)
acknowledge_event(cursor, event_id, responder_id, timestamp)
resolve_event(cursor, event_id, resolution, timestamp)
find_overdue_events(cursor, now)
escalate_event_once(cursor, event_id, next_level)
```

超时升级不能只依赖 UPDATE 触发器“碰巧被更新”才发生。应由可靠的定时任务扫描超时事件，并保证重复执行不会重复升级。

## 5.9 subsidy — 补贴政策、申报、审核和拨付

文件：`routes.py`、`service.py`、`repository.py`

主要接口：
- `GET /subsidy/policies`
- `GET /subsidy/eligible-policies`
- `POST /subsidy/claims`
- `POST /subsidy/claims/<id>/audit`

`routes.py`

```python
GET /subsidy/policies:
    require_role(authorized_roles)
    return success(subsidy_service.list_policies(current_user))

POST /subsidy/claims:
    require_role(community_admin)
    return success(subsidy_service.create_claim(parse_json(), current_user))

POST /subsidy/claims/<id>/audit:
    require_role(regulator)
    return success(subsidy_service.audit_claim(id, parse_json(), current_user))
```

`service.py`

```python
function create_claim(input, operator):
    validate district, elder/group, policy and claim period
    query completed eligible orders in the period
    calculate amount according to policy and billing unit
    use Decimal for all money calculations
    reject duplicate or overlapping claims
    save claim and claim-order details in one transaction
    return claim

function audit_claim(claim_id, decision, auditor):
    with transaction:
        lock claim
        validate current audit state and auditor role
        validate audit transition is allowed
        record audit result, reason, auditor and timestamp
        if final approval:
            create or update payment status according to workflow
    return latest claim state
```

`repository.py`

```python
list_active_policies(cursor, filters)
find_eligible_completed_orders(cursor, claim_scope, period)
find_existing_claim(cursor, duplicate_key)
insert_claim(cursor, claim_data)
insert_claim_order_details(cursor, claim_id, order_ids)
find_claim(cursor, claim_id, for_update=true)
insert_audit_record(cursor, claim_id, decision, reason, auditor)
update_claim_status(cursor, claim_id, status)
record_payment(cursor, claim_id, payment_data)
```

金额必须按政策规定的计价单位计算，不能简单地把订单数量乘以标准而忽略按小时计价等情况。金额使用 `Decimal`，并在数据库层设置合理精度。

## 5.10 quality — 质量抽查、评分与整改

文件：`routes.py`、`service.py`、`repository.py`

主要接口：
- `GET /quality/inspections`
- `POST /quality/inspections/sample`
- `POST /quality/inspections/<id>/result`
- `POST /quality/inspections/<id>/rectification`
- 整改复核接口。

`routes.py`

```python
POST /quality/inspections/sample:
    require_role(regulator)
    return success(quality_service.sample_orders(parse_json(), current_user))

POST /quality/inspections/<id>/result:
    require_role(regulator)
    return success(quality_service.record_result(id, parse_json(), current_user))

POST /quality/inspections/<id>/rectification:
    require_role(caregiver_or_agency_manager)
    return success(quality_service.submit_rectification(id, parse_json(), current_user))
```

`service.py`

```python
function sample_orders(input, operator):
    validate sampling ratio and eligible period
    query completed orders not previously sampled
    select sample using documented random method
    create inspection records in transaction
    return created inspections

function record_result(inspection_id, input, inspector):
    validate score range and issue tags
    verify inspection is pending result
    save score, issue tags and rectification requirements
    set rectification state according to result

function submit_rectification(inspection_id, input, submitter):
    verify submitter is responsible caregiver or agency
    verify inspection requires rectification
    save explanation and evidence
    set state to awaiting review

function review_rectification(inspection_id, decision, reviewer):
    verify reviewer permission
    verify state is awaiting review
    record review decision and reason
    if accepted:
        close rectification
    else:
        return to rectification required
```

`repository.py`

```python
find_sample_eligible_orders(cursor, period)
insert_inspections(cursor, order_ids, inspector_id)
find_inspection(cursor, inspection_id, for_update=true)
save_inspection_result(cursor, inspection_id, result)
save_rectification(cursor, inspection_id, submission)
review_rectification(cursor, inspection_id, decision, reviewer, reason)
get_unresolved_rectification_for_caregiver(cursor, caregiver_id)
```

整改未完成是否限制后续接单，应由明确的业务规则决定，并由服务层与数据库约束共同兜底。评分发生 UPDATE/DELETE 时，汇总数据也必须保持一致。

## 6. jobs — 定时任务

定时任务与 HTTP 请求分离。任务可以由系统计划任务、独立调度进程或受控调度组件启动；不要在每次普通 API 请求中执行完整扫描。

### 6.1 `assessment_expiry.py`

```python
function run_assessment_expiry_job():
    with transaction:
        expired_plans = find plans whose latest valid assessment expired
        for each plan:
            pause only if current state permits automatic pause
            record pause_reason and operation timestamp
    write job execution result to log
```

### 6.2 `emergency_timeout.py`

```python
function run_emergency_timeout_job():
    with transaction:
        events = find overdue unresolved emergency events
        for each event:
            lock event
            recheck deadline and current status
            escalate only if not already escalated for this stage
            record escalation history
    log success/failure
```

### 6.3 `certificate_expiry.py`

```python
function run_certificate_expiry_job():
    find certificates nearing expiry or already expired
    create/update warning records idempotently
    notify authorized agency manager
    log execution result
```

任务必须支持重复执行，不应因重试产生重复记录。对关键任务记录开始时间、结束时间、执行结果和错误原因。

## 7. 模块之间的业务调用关系

```text
auth
 └── 为所有业务模块提供当前用户身份和角色

elder
 ├── care：创建照护计划前读取老人和评估状态
 ├── order：下单前校验老人档案和评估有效期
 └── health：健康记录归属老人

care
 └── order：下单/服务安排时读取有效照护计划（若业务规则要求）

order
 ├── elder：检查老人和评估有效性
 ├── caregiver：检查护工资格、服务区域和排班余量
 ├── subsidy：提供已完成订单作为补贴计算依据
 └── quality：提供已完成订单作为抽查候选

caregiver
 ├── order：提供护工资格、排班容量和服务执行信息
 └── quality：读取护工待整改限制状态

health
 └── emergency：满足升级规则时创建应急事件

emergency
 └── jobs：由定时任务检查响应超时并升级

subsidy
 └── order：读取符合条件的已完成订单

quality
 ├── order/caregiver：读取服务与护工信息
 └── caregiver/order：向后续接单规则提供未完成整改限制
```

跨模块调用时，优先调用目标模块公开的 Service 方法；不要直接 import 对方 Repository 并随意更新对方的数据。

## 8. 现有文件到目标结构的迁移映射

| 当前文件/代码区域 | 目标位置 | 迁移说明 |
|---|---|---|
| `src/backend/app.py` 登录、登出、当前用户路由 | `modules/auth/routes.py` | 路由迁移；登录规则放入 auth Service |
| `app.py` 的 session/RBAC 装饰器 | `common/auth.py`、`common/decorators.py` | 统一身份和权限处理 |
| `app.py` 的 JSON 序列化和响应 | `common/serializers.py`、`common/response.py` | 统一响应格式 |
| `app.py` 的老人档案和评估路由 | `modules/elder/routes.py` | 业务校验迁入 Service |
| `elder_dao.py` | `modules/elder/repository.py` | 逐步统一 cursor/事务约定 |
| `care_plan_dao.py` | `modules/care/repository.py` | 计划规则放入 Service |
| `app.py` 的订单、派单、改派路由 | `modules/order/routes.py` | 派单事务编排放入 Service |
| `order_dao.py` | `modules/order/repository.py` | 保留 SQL 和行锁操作 |
| `line3_dao.py` | `modules/caregiver/repository.py` | 重点统一自行开连接与外部 cursor 两种模式 |
| `line4_dao.py` | `modules/health/repository.py`、`modules/emergency/repository.py` | 先盘点 DAO 方法职责，再按健康/应急拆分 |
| `line5_dao.py` | `modules/subsidy/repository.py`、`modules/quality/repository.py` | 按补贴和质检职责拆分 |
| `app.py` 的总览统计 | `modules/dashboard/` | 报表 SQL 与权限范围分离 |
| `app.py` 的评估过期检查 | `jobs/assessment_expiry.py` | 从请求钩子迁为可独立执行任务 |
| 现有集成测试 | `tests/` | 先保持测试语义，再调整目录 |

迁移时先保持 URL、参数、响应结构和业务规则不变。不要同时进行大规模目录移动、SQL 重写和前端改版。

## 9. 角色与数据范围检查清单

| 角色 | 主要权限范围 |
|---|---|
| 家属 | 只查看绑定老人及其订单、评估和照护计划；只能为绑定老人下单 |
| 社区管理员 | 管理授权社区的老人档案、评估、计划、订单、派单和相关申报 |
| 护工 | 只查看分配给自己的服务任务、排班和工时；只能操作自己的签到签退 |
| 机构负责人 | 查看所属机构护工、排班、服务和整改事项 |
| 监管人员 | 按监管范围查看数据，审核补贴、抽查质量；不应默认拥有业务数据修改权 |
| 系统维护角色 | 仅在确实存在独立账号和管理需求时配置，不应仅在文档中虚构一个角色 |

每个接口都要同时检查：
1. 是否登录；
2. 当前角色是否允许操作；
3. 目标数据是否属于该用户可访问的社区、机构、老人或护工范围；
4. 当前业务状态是否允许执行该动作；
5. 写操作是否需要事务、行锁或幂等控制。

## 10. 测试文件设计

### `tests/conftest.py`

```python
create test app with test config
connect only to dedicated test database
provide test client and transaction fixtures
prepare test users for each role
rollback or clean test data after each test
never point tests at demo/production database
```

### 关键测试用例

| 测试文件 | 必测场景 |
|---|---|
| `test_auth.py` | 正确/错误密码、失败计数提交、锁定、登出、未登录访问 |
| `test_elder.py` | 家属越权查看、老人建档、评估分数范围、评估过期 |
| `test_order.py` | 评估过期禁止下单、家属绑定老人校验、派单并发、重复派单、改派历史 |
| `test_caregiver.py` | 排班冲突、容量上限、证书过期、他人派单签退、异常工时复核 |
| `test_health.py` | 设备绑定校验、读数范围、异常标记、读取数据权限 |
| `test_emergency.py` | 创建、响应、完成、超时升级幂等 |
| `test_subsidy.py` | 重复申报、按正确计价单位计算、审核状态流转、金额精度 |
| `test_quality.py` | 抽查比例、重复抽查、评分修改后的汇总、整改复核、接单限制 |

## 11. 推荐实施顺序与验收标准

### 阶段 0：建立基线
- 记录现有启动方式、演示账号和主要业务流程。
- 运行当前已有测试。
- 确认私有配置、密码和密钥不进入版本控制。

验收：当前版本能启动，核心演示流程可复现。

### 阶段 1：统一数据库访问
- 建立统一连接工厂和事务上下文。
- Repository 统一接收 cursor。
- 取消 Repository 内部自行 commit/rollback/close 的混合模式。
- 检查登录失败计数等“需要提交后再返回业务失败”的事务场景。

验收：异常时正确回滚、连接正确关闭；原业务结果不变。

### 阶段 2：拆分公共能力和认证蓝图
- 抽取 errors、response、serializers、auth。
- 将登录、登出、当前用户接口迁入 auth Blueprint。
- 其他接口继续使用原 URL。

验收：登录和权限行为与迁移前一致。

### 阶段 3：先拆订单模块
- 迁移订单、推荐、派单、完成、改派接口。
- 将业务规则放入 Service，SQL 放入 Repository。
- 保留派单行锁和事务边界。

验收：下单、推荐、派单、完成、改派完整回归；并发派单测试通过。

### 阶段 4：拆老人、照护计划和护工模块
- 分别迁移档案评估、照护计划、排班签到签退。
- 补齐数据范围和归属校验。

验收：家属、社区管理员、护工、机构负责人不同角色测试通过。

### 阶段 5：补齐健康与应急 API
- 先确认 line4 DAO 的表结构和函数语义。
- 再实现 routes、service、repository 和前端请求。
- 增加健康记录权限、异常确认、应急响应与超时任务。

验收：从设备/录入端到异常确认、应急事件、响应完成的流程可测试；未接入的能力明确标注。

### 阶段 6：拆补贴与质量模块
- 迁移现有 line5 逻辑。
- 检查金额精度、审核流转、抽查和整改状态。
- 补充评分 UPDATE/DELETE 后的汇总一致性测试。

验收：申报、审核、拨付、抽查、整改和复核流程通过。

### 阶段 7：整理总览、定时任务和文档
- 将总览统计迁入 dashboard。
- 将到期暂停、应急升级、证书预警迁入 jobs。
- 更新 README 的真实目录、接口和运行说明。

验收：任务可独立运行且幂等；文档与真实代码一致。

## 12. 最终约束

1. 本文是目标设计，不表示所有列出的文件已经存在。
2. 不为追求目录整齐而创建大量空壳文件；按迁移阶段逐步建立。
3. 不改变现有 API 契约，除非另有接口变更说明。
4. 一个业务用例只有一个事务所有者。
5. 所有数据范围校验在后端完成。
6. 关键状态变化要记录操作者、时间、原因和历史。
7. 定时任务必须可重复执行且避免重复副作用。
8. 线 4 在 API 和前端未接通前，不能标记为完整业务闭环。
9. 每个阶段独立提交、运行测试，再继续下一阶段。
10. 本次文档提交不包含 Python 代码重构，也不包含合并到 `main`。
