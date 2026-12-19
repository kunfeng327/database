---
version: 1
slug: "src-frontend-index-html"
primary_target: "src/frontend/index.html"
related_targets: []
---

# Surface brief: src/frontend/index.html（全站单页壳与各角色业务页）

Scope: 演示前端整体重写（登录页、应用外壳、8 个业务分区）。Visitor mode: **Operate**。
Audience: 答辩现场的评委/队友 + 六个演示角色的操作者。Job: 顺利完成各角色核心操作，并让观看者几秒内看懂角色能做什么。
Task: 登录 → 按角色导航 → 完成 建档/评估/下单/派单/签到签退/补贴申报审核/质量抽查整改/运维。
Proof/content: 全部来自现有 REST API 与种子数据；不编造数据或宣传文案。
Constraints: 原生 HTML/CSS/ES Modules，无框架/CDN；API 契约不变；分区 ID（tab-*）不变；少文字、无浮动特效、圆角、表格行分页 + 页内区块按钮切换；侧栏浅色。

## Direction contract

THESIS: 一个"看得清、点得准"的养老业务工作台：浅色鼠尾草侧栏 + 青绿主色的克制系统，每个角色每次只面对一个区块和一张可翻页的表。拒绝的默认排法：深色侧栏 + emoji 图标卡 + 把五个卡片纵向堆满一页。

OWN-WORLD: 青绿主色 #0b7a64（按钮/选中/focus），品牌亮青 #1ABB9C 只用于标识与图标；底色 #f3f5f3、侧栏 #e8efe9、卡片纯白；语义色 琥珀/蓝/紫/绿/红/灰 统一映射状态；圆角 8/12/18、徽标为胶囊；按钮与输入框同为 10px 圆角；单一系统无衬线字体，数字等宽；自绘 1.75 描边圆头 SVG 图标。

STORY: 登录即见本角色导航；顶部页标题说明在哪；分区里的区块按钮把长页切成几屏；表格底部搜索与翻页按钮；操作后 toast 说明结果，被后端拒绝时直接显示拒绝理由。

FIRST VIEWPORT: 左侧 248px 浅色侧栏（标识、图标+文字导航）；主区顶栏为页标题 + 角色胶囊 + 退出；其下内容区首屏是一个区块切换条（胶囊按钮）和一张最多 8 行的圆角表格，右下角是上一页/下一页按钮。总览页首屏是一条整体式指标条（非独立图标卡）+ 待派单表。

FORM: Operate 工作台，结构为「侧栏 + 顶栏 + 区块切换 + 表格」，在候选列表中排第 1（用户与重构方案直接指定，未走候选评审）。seed: none (unavailable)

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance

Unresolved: 无图片素材，全部用自绘 SVG；第 17 节业务流程未实施，前端不预设。
