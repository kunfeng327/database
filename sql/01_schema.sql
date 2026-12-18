-- =====================================================================
-- 社区居家养老智慧服务平台 · 演示库建库建表脚本（MySQL 8.0+ / 9.x）
-- 库名：elder_care   注意：会先 DROP 旧库，重复执行=全部重置
-- =====================================================================
SET NAMES utf8mb4;
DROP DATABASE IF EXISTS elder_care;
CREATE DATABASE elder_care DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE elder_care;

-- ------------------------- 1 社区 -------------------------
CREATE TABLE community (
  community_id      INT PRIMARY KEY AUTO_INCREMENT COMMENT '社区编号',
  name              VARCHAR(50)  NOT NULL UNIQUE COMMENT '社区名称',
  district          VARCHAR(50)  NOT NULL COMMENT '所属区县',
  service_radius_km DECIMAL(4,1) NOT NULL DEFAULT 3.0 COMMENT '服务半径(公里)，同时作为定位围栏半径',
  longitude      DECIMAL(10,6) NULL COMMENT '社区服务点经度(围栏基准点,演示用近似坐标)',
  latitude       DECIMAL(10,6) NULL COMMENT '社区服务点纬度(为空则无法做围栏校验,签到签退会被拒绝)',
  CONSTRAINT chk_community_geo CHECK (
    (longitude IS NULL AND latitude IS NULL)
    OR (longitude BETWEEN -180 AND 180 AND latitude BETWEEN -90 AND 90)
  )
);

-- ------------------------- 2 护工档案 -------------------------
CREATE TABLE caregiver (
  caregiver_id   INT PRIMARY KEY AUTO_INCREMENT COMMENT '护工编号',
  name           VARCHAR(30) NOT NULL COMMENT '姓名',
  agency         VARCHAR(50) NOT NULL COMMENT '所属机构',
  cert_type      ENUM('养老护理员','康复师','护士','家政服务员') NOT NULL COMMENT '证书类型',
  cert_level     VARCHAR(10) NULL COMMENT '证书等级',
  cert_expire    DATE NOT NULL COMMENT '证书有效期截止',
  on_duty        ENUM('在岗','离职') NOT NULL DEFAULT '在岗',
  rating         DECIMAL(2,1) NOT NULL DEFAULT 5.0 COMMENT '评分(累计抽查均分,1:20折算)',
  rating_sum     INT NOT NULL DEFAULT 0 COMMENT '抽查评分累计(0-100分制)',
  rating_cnt     INT NOT NULL DEFAULT 0 COMMENT '抽查评分次数',
  total_hours    DECIMAL(8,2)  NOT NULL DEFAULT 0.00 COMMENT '累计有效服务时长(小时)',
  CONSTRAINT chk_rating CHECK (rating BETWEEN 0 AND 5),
  INDEX idx_caregiver_cert (cert_expire)
);

-- ------------------------- 2.1 护工可服务区域关联表（1NF→3NF规范化拆分） -------------------------
CREATE TABLE caregiver_region (
  caregiver_id INT NOT NULL COMMENT '护工编号',
  community_id INT NOT NULL COMMENT '社区编号',
  PRIMARY KEY (caregiver_id, community_id),
  CONSTRAINT fk_creg_caregiver FOREIGN KEY (caregiver_id) REFERENCES caregiver(caregiver_id) ON DELETE CASCADE,
  CONSTRAINT fk_creg_community FOREIGN KEY (community_id) REFERENCES community(community_id),
  INDEX idx_creg_community (community_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='护工可服务区域(关联表,替代原逗号串)';
-- ------------------------- 3 老人档案 -------------------------
CREATE TABLE elder (
  elder_id       INT PRIMARY KEY AUTO_INCREMENT COMMENT '档案编号',
  name           VARCHAR(30) NOT NULL COMMENT '姓名',
  id_card        CHAR(18) NOT NULL UNIQUE COMMENT '身份证号(唯一,展示时脱敏)',
  birth_date     DATE NOT NULL COMMENT '出生日期',
  gender         ENUM('男','女') NOT NULL,
  address        VARCHAR(100) NOT NULL COMMENT '居住地址',
  community_id   INT NOT NULL COMMENT '所属社区',
  guardian_name  VARCHAR(30) NOT NULL COMMENT '监护人姓名',
  guardian_phone CHAR(11) NOT NULL COMMENT '监护人电话',
  special_tag    SET('独居','失能','低保','高龄') NULL COMMENT '特殊标签',
  status         ENUM('正常','暂停服务','注销') NOT NULL DEFAULT '正常' COMMENT '档案状态',
  created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_elder_community FOREIGN KEY (community_id) REFERENCES community(community_id),
  CONSTRAINT chk_idcard CHECK (CHAR_LENGTH(id_card) = 18),
  INDEX idx_elder_community (community_id),
  INDEX idx_elder_status (status)
);

-- ------------------------- 4 能力评估 -------------------------
CREATE TABLE assessment (
  assessment_id  INT PRIMARY KEY AUTO_INCREMENT COMMENT '评估编号',
  elder_id       INT NOT NULL,
  scale          ENUM('ADL','简易智能状态') NOT NULL COMMENT '评估量表',
  score          INT NOT NULL COMMENT '得分',
  ability_level  ENUM('能力完好','轻度失能','中度失能','重度失能') NOT NULL COMMENT '能力等级',
  assessor       VARCHAR(30) NOT NULL COMMENT '评估员',
  assess_date    DATE NOT NULL COMMENT '评估日期',
  expire_date    DATE NOT NULL COMMENT '有效期截止',
  CONSTRAINT fk_assess_elder FOREIGN KEY (elder_id) REFERENCES elder(elder_id),
  CONSTRAINT chk_score CHECK (score BETWEEN 0 AND 100),
  CONSTRAINT chk_assess_date CHECK (expire_date > assess_date),
  INDEX idx_assess_elder (elder_id, expire_date)
);

-- ------------------------- 5 照护计划 -------------------------
CREATE TABLE care_plan (
  plan_id      INT PRIMARY KEY AUTO_INCREMENT COMMENT '计划编号',
  elder_id     INT NOT NULL,
  package_name VARCHAR(50) NOT NULL COMMENT '服务包名称',
  frequency    VARCHAR(50) NOT NULL COMMENT '服务频次',
  start_date   DATE NOT NULL,
  end_date     DATE NOT NULL,
  caregiver_id INT NULL COMMENT '责任护工',
  status       ENUM('生效','暂停','结束') NOT NULL DEFAULT '生效',
  pause_reason VARCHAR(30) NULL COMMENT '暂停原因：评估过期(系统自动暂停，复评后可恢复)/人工暂停/待确认；非暂停状态为空',
  active_elder_id INT GENERATED ALWAYS AS (
    CASE WHEN status='生效' THEN elder_id ELSE NULL END
  ) STORED,
  CONSTRAINT fk_plan_elder FOREIGN KEY (elder_id) REFERENCES elder(elder_id),
  CONSTRAINT fk_plan_caregiver FOREIGN KEY (caregiver_id) REFERENCES caregiver(caregiver_id),
  CONSTRAINT chk_plan_date CHECK (end_date >= start_date),
  UNIQUE KEY uk_care_plan_one_active_per_elder (active_elder_id),
  INDEX idx_plan_elder (elder_id, status)
);

-- 已有数据库不重建而升级时，手工执行：
--   ALTER TABLE care_plan ADD COLUMN pause_reason VARCHAR(30) NULL
--     COMMENT '暂停原因：评估过期(系统自动暂停，复评后可恢复)/人工暂停/待确认；非暂停状态为空';
--   UPDATE care_plan SET pause_reason='待确认' WHERE status='暂停' AND pause_reason IS NULL;
--   -- 旧数据不能一概当作评估过期：先标「待确认」，人工核对后再改为 评估过期 / 人工暂停。

-- ------------------------- 6 服务项目 -------------------------
CREATE TABLE service_item (
  item_id     INT PRIMARY KEY AUTO_INCREMENT COMMENT '项目编号',
  name        VARCHAR(50) NOT NULL UNIQUE COMMENT '项目名称',
  type        ENUM('助餐','助浴','陪诊','家政','康复护理') NOT NULL COMMENT '服务类型',
  unit        ENUM('次','小时') NOT NULL COMMENT '计价单位',
  guide_price DECIMAL(8,2) NOT NULL COMMENT '指导价',
  std_hours   DECIMAL(3,1) NOT NULL COMMENT '标准时长(小时)',
  subsidizable TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否可补贴'
);

-- ------------------------- 7 服务订单 -------------------------
CREATE TABLE service_order (
  order_id     INT PRIMARY KEY AUTO_INCREMENT COMMENT '订单编号',
  elder_id     INT NOT NULL,
  item_id      INT NOT NULL,
  appoint_time DATETIME NOT NULL COMMENT '预约时间',
  address      VARCHAR(100) NOT NULL COMMENT '服务地址',
  channel      ENUM('电话','家属端','社区代下单') NOT NULL COMMENT '下单渠道',
  amount       DECIMAL(8,2) NOT NULL DEFAULT 0 COMMENT '订单金额',
  status       ENUM('待派单','已派单','服务中','已完成','已取消') NOT NULL DEFAULT '待派单',
  created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_order_elder FOREIGN KEY (elder_id) REFERENCES elder(elder_id),
  CONSTRAINT fk_order_item  FOREIGN KEY (item_id)  REFERENCES service_item(item_id),
  INDEX idx_order_status (status),
  INDEX idx_order_elder (elder_id),
  INDEX idx_order_time (appoint_time)
);

-- ------------------------- 8 派单记录 -------------------------
CREATE TABLE dispatch (
  dispatch_id    INT PRIMARY KEY AUTO_INCREMENT COMMENT '派单编号',
  order_id       INT NOT NULL,
  caregiver_id   INT NOT NULL,
  dispatch_time  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '接单/派单时间',
  arrive_time    DATETIME NULL COMMENT '上门时间',
  leave_time     DATETIME NULL COMMENT '离场时间',
  service_note   VARCHAR(200) NULL COMMENT '服务记录',
  confirmed      TINYINT(1) NOT NULL DEFAULT 0 COMMENT '家属确认(双方签字)',
  is_current     TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否当前派单(改派后置0)',
  reassign_reason VARCHAR(100) NULL COMMENT '改派原因',
  -- 同一订单最多一条「当前派单」：is_current=1 时生成列取 order_id，唯一索引即保证唯一；
  -- is_current=0 的历史记录生成列为 NULL，不受唯一约束影响
  current_order_id INT GENERATED ALWAYS AS (
    CASE WHEN is_current = 1 THEN order_id ELSE NULL END
  ) STORED,
  CONSTRAINT fk_disp_order FOREIGN KEY (order_id) REFERENCES service_order(order_id),
  CONSTRAINT fk_disp_caregiver FOREIGN KEY (caregiver_id) REFERENCES caregiver(caregiver_id),
  UNIQUE KEY uk_dispatch_one_current (current_order_id),
  UNIQUE KEY uk_dispatch_id_caregiver (dispatch_id, caregiver_id),   -- 供 work_hour 的复合外键使用
  INDEX idx_disp_order (order_id, is_current),
  INDEX idx_disp_caregiver (caregiver_id)
);

-- ------------------------- 9 排班 -------------------------
CREATE TABLE schedule (
  schedule_id  INT PRIMARY KEY AUTO_INCREMENT COMMENT '排班编号',
  caregiver_id INT NOT NULL,
  work_date    DATE NOT NULL COMMENT '排班日期',
  shift        ENUM('上午','下午','全天') NOT NULL COMMENT '班次时段',
  capacity     INT NOT NULL DEFAULT 4 COMMENT '可接单量',
  booked       INT NOT NULL DEFAULT 0 COMMENT '已接单量',
  status       ENUM('开放','关闭') NOT NULL DEFAULT '开放',
  CONSTRAINT fk_sched_caregiver FOREIGN KEY (caregiver_id) REFERENCES caregiver(caregiver_id),
  CONSTRAINT uk_sched UNIQUE (caregiver_id, work_date, shift) COMMENT '排班不重复',
  CONSTRAINT chk_capacity CHECK (booked >= 0 AND booked <= capacity), -- 已接单量不得超过可接单量
  INDEX idx_sched_date (work_date, status)
);

-- ------------------------- 9.1 工时记录（线3补充） -------------------------
CREATE TABLE work_hour (
  work_hour_id     INT PRIMARY KEY AUTO_INCREMENT COMMENT '工时编号',
  caregiver_id     INT NOT NULL COMMENT '护工编号',
  dispatch_id      INT NOT NULL UNIQUE COMMENT '派单编号(一笔派单对应一条工时)',
  checkin_time     DATETIME NOT NULL COMMENT '签到时间',
  checkout_time    DATETIME NULL COMMENT '签退时间',
  checkin_location VARCHAR(100) NOT NULL COMMENT '签到位置(地址描述)',
  checkin_lng      DECIMAL(10,6) NULL COMMENT '签到定位经度(客户端上报,后端校验范围)',
  checkin_lat      DECIMAL(10,6) NULL COMMENT '签到定位纬度',
  checkout_lng     DECIMAL(10,6) NULL COMMENT '签退定位经度',
  checkout_lat     DECIMAL(10,6) NULL COMMENT '签退定位纬度',
  fence_distance_m DECIMAL(8,1) NULL COMMENT '签退定位距社区服务点距离(米),围栏判定依据',
  fence_result     ENUM('通过','围栏外异常') NOT NULL DEFAULT '通过' COMMENT '围栏校验结果(后端按定位距离计算,客户端不可自报)',
  valid_hours      DECIMAL(4,2) NOT NULL DEFAULT 0.00 COMMENT '有效工时(小时)',
  review_status    ENUM('自动认定','待人工复核','复核通过','复核驳回') NOT NULL DEFAULT '自动认定' COMMENT '工时认定状态',
  CONSTRAINT fk_wh_caregiver FOREIGN KEY (caregiver_id) REFERENCES caregiver(caregiver_id),
  -- 复合外键：工时记录的护工必须与所属派单的护工一致（两个独立外键保证不了这一点）
  CONSTRAINT fk_wh_dispatch  FOREIGN KEY (dispatch_id)  REFERENCES dispatch(dispatch_id),
  CONSTRAINT fk_wh_dispatch_caregiver FOREIGN KEY (dispatch_id, caregiver_id)
      REFERENCES dispatch(dispatch_id, caregiver_id),
  CONSTRAINT chk_wh_time     CHECK (checkout_time IS NULL OR checkout_time >= checkin_time),
  CONSTRAINT chk_wh_hours    CHECK (valid_hours >= 0),
  INDEX idx_wh_caregiver_time (caregiver_id, checkin_time),
  INDEX idx_wh_review (review_status, fence_result)
);

-- 护工可承接服务项目关联表 (M:N 中间表)
DROP TABLE IF EXISTS caregiver_item;
CREATE TABLE caregiver_item (
    caregiver_id  INT         NOT NULL COMMENT '护工编号',
    item_id       INT         NOT NULL COMMENT '服务项目编号',
    cert_verified TINYINT(1)  NOT NULL DEFAULT 1 COMMENT '专项资质是否核验通过(1是/0否)',
    PRIMARY KEY (caregiver_id, item_id),
    CONSTRAINT fk_ci_caregiver FOREIGN KEY (caregiver_id) REFERENCES caregiver(caregiver_id) ON DELETE CASCADE,
    CONSTRAINT fk_ci_item      FOREIGN KEY (item_id)      REFERENCES service_item(item_id)   ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='护工可服务项目承接关系表';

-- ------------------------- 10 补贴政策 -------------------------
CREATE TABLE subsidy_policy (
  policy_id      INT PRIMARY KEY AUTO_INCREMENT COMMENT '政策编号',
  district       VARCHAR(50) NOT NULL COMMENT '适用区县',
  target_type    ENUM('低保','失能','高龄','独居') NOT NULL COMMENT '对象类别',
  item_id        INT NOT NULL COMMENT '补贴项目',
  standard       DECIMAL(8,2) NOT NULL COMMENT '补贴标准(元/单位)',
  period         VARCHAR(20) NOT NULL DEFAULT '月' COMMENT '结算周期',
  effective_from DATE NOT NULL,
  effective_to   DATE NOT NULL,
  CONSTRAINT fk_policy_item FOREIGN KEY (item_id) REFERENCES service_item(item_id),
  CONSTRAINT chk_policy_date CHECK (effective_to >= effective_from),
  INDEX idx_policy_item (item_id)
);

-- ------------------------- 11 补贴申报 -------------------------
CREATE TABLE subsidy_claim (
  claim_id     INT PRIMARY KEY AUTO_INCREMENT COMMENT '申报编号',
  elder_id     INT NOT NULL,
  policy_id    INT NOT NULL,
  claim_period CHAR(7) NOT NULL COMMENT '所属账期 YYYY-MM',
  amount       DECIMAL(8,2) NOT NULL COMMENT '申报金额',
  audit_status ENUM('待审核','街道已审','通过','驳回') NOT NULL DEFAULT '待审核' COMMENT '审核状态',
  pay_status   ENUM('未拨付','已拨付') NOT NULL DEFAULT '未拨付' COMMENT '拨付状态',
  reviewer     VARCHAR(30) NULL COMMENT '审核人',
  audited_at   DATETIME NULL COMMENT '最近审核时间',
  paid_at      DATETIME NULL COMMENT '拨付时间',
  created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_claim_elder  FOREIGN KEY (elder_id)  REFERENCES elder(elder_id),
  CONSTRAINT fk_claim_policy FOREIGN KEY (policy_id) REFERENCES subsidy_policy(policy_id),
  CONSTRAINT uk_claim_no_dup UNIQUE (elder_id, policy_id, claim_period) COMMENT '同一老人同期同项目不得重复申报',
  CONSTRAINT chk_claim_period CHECK (claim_period REGEXP '^[0-9]{4}-(0[1-9]|1[0-2])$'),
  INDEX idx_claim_audit_pay (audit_status, pay_status),
  INDEX idx_claim_period (claim_period)
);

-- ------------------------- 11.1 补贴申报-订单关联表（多对多中间表，满足3NF） -------------------------
CREATE TABLE subsidy_claim_order (
  claim_id INT NOT NULL COMMENT '申报编号',
  order_id INT NOT NULL COMMENT '订单编号',
  PRIMARY KEY (claim_id, order_id),
  CONSTRAINT fk_sco_claim FOREIGN KEY (claim_id) REFERENCES subsidy_claim(claim_id) ON DELETE CASCADE,
  CONSTRAINT fk_sco_order FOREIGN KEY (order_id) REFERENCES service_order(order_id),
  INDEX idx_sco_order (order_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='补贴申报-订单关联表';

-- ------------------------- 11.2 补贴申报审核日志表（审计轨迹） -------------------------
CREATE TABLE subsidy_claim_log (
  log_id      BIGINT PRIMARY KEY AUTO_INCREMENT COMMENT '日志编号',
  claim_id    INT NOT NULL COMMENT '申报编号',
  from_status VARCHAR(10) NULL COMMENT '变更前状态(审核或拨付)',
  to_status   VARCHAR(10) NOT NULL COMMENT '变更后状态',
  operator    VARCHAR(30) NOT NULL COMMENT '操作人',
  op_time     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '操作时间',
  CONSTRAINT fk_clog_claim FOREIGN KEY (claim_id) REFERENCES subsidy_claim(claim_id) ON DELETE CASCADE,
  INDEX idx_clog_claim (claim_id, op_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='补贴申报审核日志表';

-- ------------------------- 12 质量抽查 -------------------------
CREATE TABLE quality_inspection (
  inspection_id INT PRIMARY KEY AUTO_INCREMENT COMMENT '抽查编号',
  order_id      INT NULL COMMENT '关联服务订单(抽查到具体订单时填写)',
  caregiver_id  INT NULL COMMENT '关联护工(抽查对象)',
  inspection_method ENUM('电话回访','上门核查') NOT NULL COMMENT '抽查方式',
  score         TINYINT UNSIGNED NULL COMMENT '抽查评分(0-100，待抽查时为空)',
  issue_tags    VARCHAR(200) NULL COMMENT '问题标签(逗号分隔)',
  rectification_requirement VARCHAR(300) NULL COMMENT '整改要求',
  rectification_result VARCHAR(300) NULL COMMENT '整改结果',
  inspection_status ENUM('待抽查','已抽查') NOT NULL DEFAULT '待抽查' COMMENT '抽查完成状态',
  rectification_status ENUM('无需整改','待整改','整改中','已完成') NULL COMMENT '整改状态',
  inspector     VARCHAR(30) NOT NULL COMMENT '抽查人',
  inspected_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '抽查发起/完成时间',
  rectified_at  DATETIME NULL COMMENT '整改完成时间',
  CONSTRAINT fk_quality_order FOREIGN KEY (order_id) REFERENCES service_order(order_id),
  CONSTRAINT fk_quality_caregiver FOREIGN KEY (caregiver_id) REFERENCES caregiver(caregiver_id),
  CONSTRAINT chk_quality_target CHECK (order_id IS NOT NULL OR caregiver_id IS NOT NULL),
  CONSTRAINT chk_quality_score CHECK (score IS NULL OR score BETWEEN 0 AND 100),
  CONSTRAINT chk_quality_state CHECK (
    (inspection_status = '待抽查' AND score IS NULL AND rectification_status IS NULL)
    OR (inspection_status = '已抽查' AND score IS NOT NULL AND rectification_status IS NOT NULL)
  ),
  INDEX idx_quality_caregiver_status (caregiver_id, rectification_status),
  INDEX idx_quality_order (order_id),
  INDEX idx_quality_inspected (inspected_at)
);

-- ------------------------- 13 监测设备 -------------------------
-- 一台设备同一时段只绑定一位老人（elder_id 单值）；解绑后保留原归属（unbind_time 记录，历史数据见 vital_sign/emergency 的快照字段）
CREATE TABLE device (
  device_id        INT PRIMARY KEY AUTO_INCREMENT COMMENT '设备编号',
  elder_id         INT NOT NULL COMMENT '绑定/最近绑定老人(解绑后保留原归属)',
  device_type      ENUM('血压计','心电贴','跌倒雷达','一键呼叫') NOT NULL COMMENT '设备类型',
  install_location VARCHAR(100) NOT NULL COMMENT '安装位置',
  bind_time        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '绑定时间',
  unbind_time      DATETIME NULL COMMENT '解绑时间',
  status           ENUM('绑定','解绑') NOT NULL DEFAULT '绑定' COMMENT '设备状态',
  CONSTRAINT fk_device_elder FOREIGN KEY (elder_id) REFERENCES elder(elder_id),
  CONSTRAINT chk_device_state CHECK (
    (status = '绑定' AND unbind_time IS NULL) OR (status = '解绑' AND unbind_time IS NOT NULL)
  ),
  INDEX idx_device_elder (elder_id, status),
  INDEX idx_device_type (device_type)
);

-- ------------------------- 14 体征数据 -------------------------
-- 按指标类型分别校验阈值（见 tr_vital_sign_before_insert），超阈值自动标记为「待确认」
CREATE TABLE vital_sign (
  vital_id      INT PRIMARY KEY AUTO_INCREMENT COMMENT '数据编号',
  device_id     INT NOT NULL COMMENT '设备编号',
  elder_id      INT NOT NULL COMMENT '档案编号(采集时归属快照，解绑后仍保留)',
  collect_time  DATETIME NOT NULL COMMENT '采集时间',
  metric_type   ENUM('收缩压','舒张压','心率','血氧','体温','血糖') NOT NULL COMMENT '指标类型',
  metric_value  DECIMAL(6,2) NOT NULL COMMENT '指标值',
  abnormal_flag ENUM('正常','待确认','异常') NOT NULL DEFAULT '正常' COMMENT '异常标记(待确认=超阈值自动标记)',
  data_source   ENUM('自动采集','人工录入') NOT NULL DEFAULT '自动采集' COMMENT '数据来源',
  CONSTRAINT fk_vital_device FOREIGN KEY (device_id) REFERENCES device(device_id),
  CONSTRAINT fk_vital_elder   FOREIGN KEY (elder_id)  REFERENCES elder(elder_id),
  INDEX idx_vital_elder_time (elder_id, collect_time),
  INDEX idx_vital_abnormal   (abnormal_flag, collect_time),
  INDEX idx_vital_device     (device_id)
);

-- ------------------------- 15 应急事件 -------------------------
-- 事件等级对应响应时限（分钟）：一般=60 / 紧急=30 / 危急=15（当前 Demo 规则，非行业规范）
-- 待响应事件超过「当前等级」的时限由定时任务（src/backend/jobs.py）自动升级；
-- 时限从进入当前等级的时刻起算（escalated_at，未升级过则为 occur_time）
CREATE TABLE emergency (
  event_id       INT PRIMARY KEY AUTO_INCREMENT COMMENT '事件编号',
  elder_id       INT NOT NULL COMMENT '档案编号',
  trigger_source ENUM('设备告警','家属呼叫','主动上报') NOT NULL COMMENT '触发来源',
  event_level    ENUM('一般','紧急','危急') NOT NULL DEFAULT '一般' COMMENT '事件等级',
  occur_time     DATETIME NOT NULL COMMENT '发生时间',
  responder      VARCHAR(30) NULL COMMENT '响应人',
  arrive_time    DATETIME NULL COMMENT '到场时间',
  result         VARCHAR(200) NULL COMMENT '处置结果',
  status         ENUM('待响应','已响应','已处置') NOT NULL DEFAULT '待响应' COMMENT '处置状态',
  escalated      TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否已自动升级(超时未响应)',
  escalated_at   DATETIME NULL COMMENT '最近一次自动升级时间(下一等级的时限从此刻起算)',
  escalated_from ENUM('一般','紧急') NULL COMMENT '最近一次升级前的等级',
  created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_emergency_elder FOREIGN KEY (elder_id) REFERENCES elder(elder_id),
  INDEX idx_emergency_status (status, event_level),
  INDEX idx_emergency_elder  (elder_id, occur_time),
  INDEX idx_emergency_occur  (occur_time)
);

-- ------------------------- 16 系统用户（登录与RBAC） -------------------------
CREATE TABLE sys_user (
  user_id        INT PRIMARY KEY AUTO_INCREMENT,
  username       VARCHAR(30) NOT NULL UNIQUE COMMENT '登录名',
  password_hash  CHAR(64) NOT NULL COMMENT 'SHA256(盐+密码) 十六进制',
  salt           CHAR(16) NOT NULL COMMENT '随机盐',
  real_name      VARCHAR(30) NOT NULL COMMENT '姓名',
  role           ENUM('家属','护工','社区管理员','机构负责人','监管人员') NOT NULL,
  elder_id       INT NULL COMMENT '家属绑定的老人档案',
  caregiver_id   INT NULL COMMENT '护工账号绑定的护工档案',
  community_id   INT NULL COMMENT '社区管理员管辖社区(空=不限,平台级账号)',
  district       VARCHAR(50) NULL COMMENT '监管人员辖区(区县,空=不限)',
  agency         VARCHAR(50) NULL COMMENT '机构负责人所属机构(空=不限)',
  failed_attempts INT NOT NULL DEFAULT 0 COMMENT '连续登录失败次数',
  locked_until   DATETIME NULL COMMENT '锁定截止时间(失败5次锁10分钟)',
  status         ENUM('启用','停用') NOT NULL DEFAULT '启用',
  last_login     DATETIME NULL,
  created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_user_elder FOREIGN KEY (elder_id) REFERENCES elder(elder_id),
  CONSTRAINT fk_user_caregiver FOREIGN KEY (caregiver_id) REFERENCES caregiver(caregiver_id),
  CONSTRAINT fk_user_community FOREIGN KEY (community_id) REFERENCES community(community_id),
  CONSTRAINT chk_role_bind CHECK (
    (role = '家属' AND elder_id IS NOT NULL)
    OR (role = '护工' AND caregiver_id IS NOT NULL)
    OR role IN ('社区管理员','机构负责人','监管人员')
  ),
  INDEX idx_user_role (role, status)
);
