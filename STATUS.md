# shop 当前进度

最后更新：2027-01-01（`667ec4f` 已推送并部署到 https://shop-stamp.com ：首次使用引导；请在每次工作结束时更新）

## 当前分支
`main`（线上运行 `667ec4f`，2027-01-01 部署；不要部署缺文件的 `9c04146`）

## 最近完成
- 2027-01-01 手机引导改为跟随底部按钮（已提交，部署结果见「部署状态」，前端加一处后端，无 migration）：
  - 手机上从左到右逐个亮底部 5 个按钮，同时打开对应页面并亮出重点；亮光在按钮之间滑动，说明卡固定在按钮上方。四种身份按各自实际的按钮走（`tourSteps.ts` 的 `phoneTourSteps`）；电脑版步骤不变
  - 底部栏有哪些按钮统一由 `useNavItems.ts` 的 `tabItems` 决定，底部栏和引导共用；以后加按钮要在 `TAB_STEPS` 补说明
  - 引导卡片打开时直接出现在中间，不再从左上角滑入；数据后到把内容挤动时会重新对准
  - 顺带修复（线上已有的问题）：税理士打开日报会报错且数字全空（`cash-register-defaults` 不允许税理士查看，现在可看不可改）；手机进货页给税理士显示了不能用的录入表单
  - 测试：后端 768 项、前端 60 项全过；临时演示库上实看四种身份、375×667/375×812/横屏/电脑宽度。未验证：真手机
- 2027-01-01 首次使用引导（已随 `667ec4f` 部署，只改前端，无 migration）：
  - 第一次进演示店自动弹出（每个浏览器、每种身份各一次），在真实页面上逐个高亮：总部/店长 5 处，员工 2 处，税理士 3 处；随时可跳过，顶部橙条「使用引导」可重看。真实店铺不自动弹，从「操作指南」里打开
  - 组件 `src/components/GuidedTour.vue`，步骤 `src/utils/tour/tourSteps.ts`，定位 `tourLayout.ts`；页面上被高亮的元素带 `data-tour`，改页面时不要删（`tests/guidedTour.test.ts` 会检查）。月报那一步固定打开上个月，因为月初几天本月数据不足
  - 演示店的语言改为跟随访客在登录页选的语言（之前共用账号默认中文，日语访客进去会变中文）
  - 顺带修复：员工账号打开页面误弹「页面发生了意外错误」；同一页面换账号后分店列表仍是上一个账号的
  - 测试：前端 55 项全过，类型、代码检查、打包通过；临时演示库上实看中日文、深浅色、1360/375 宽和横屏、四种身份；部署后在线上用手机宽度、日语走完总部版全程，并确认员工账号不再误弹错误。未验证：真手机
- 2027-01-01 演示店改为后台自动还原（已随 `0717ce1` 部署，无 migration）：
  - 原因：之前访客点「进入演示体验」时先整店重建（约 6000 次数据库操作，线上实测约 7 秒，用户反映 15～30 秒）再放行。现在登录不再触发重建
  - 新规则（`organizations/demo_session.py`）：后台每 5 分钟看一次；有人用过、现在没人在用、距上次还原满 1 小时（`RESTORE_INTERVAL`）才还原；过了零点没人时也还原一次；没人用过不还原；`--purge` 删掉的演示店不会自己回来
  - 还原途中有访客进来就放弃、等空了再做；演示账号被访客停用或改了角色时，登录时当场修复（唯一还需要等的情况）
  - 由 `store-admin-backend/gunicorn.conf.py` 在每个 worker 里启动后台线程；gunicorn 会自动读取此文件，不要删。`manage.py` 命令和测试不会启动它
  - 测试：后端 767 项全过（新增 `organizations/tests_demo_restore.py` 11 项）；另用 gunicorn 2×2 + 临时数据库实跑，登录 0.02～0.12 秒，离开后自动还原、途中有人进来会让路。线上实测四个角色登录 0.32～0.39 秒
- 12-29 部署 `baeaced`：无迁移，网站中断约 17 秒；部署前后日报 632、进货 8093 等数量和金额一致。切换前用线上真实数据对比新旧两版，228 项金额全部相同，最慢一次 558 → 136 毫秒。后端内存约 171 → 107 MB。演示店登录、主要接口、月度经营页（电脑/手机宽度）正常。未验证：真手机、实际打印
- 12-29 月度经营改版（已随 `baeaced` 部署，无 migration）：
  - 页面改成和经营看板同一风格（公共样式抽到 `src/assets/styles/bento.css`，看板外观不变）：上面是营业额、客数、客单价、进货率、目标与月底预计，旁边是「本月重点」；费用科目、税率、每日列表默认折叠；年度页、手机、PDF、Excel 同步
  - 支付方式按名称跨分店合并（接口新增 `paymentMethodGroups`），每项列出金额、占比、手续费；各店自己起的不同名字不会合并
  - 分析规则写在 `dashboard/highlights.py`（纯计算，不用 AI、不外发、不多查数据库）：同期比较 → 拆成客数/客单价/分店 → 和平时同一星期比 → 供应商与单价上涨 → 月底预计 → 按金额排前 5 条。门槛都在文件开头；数据不足 5 天只写「数据不足」。目标只有在所选分店都设了目标时才使用
  - 点一条重点可打开对应日报 / 进货 / 供应商（`PurchasingView`、`SuppliersView` 支持网址带 `month`、`branch`，进货另支持 `supplier`）；返回时保留月份和分店
  - PDF / Excel 带「本月重点」，但不带日报备注；修复月报每日金额在 Excel 里是文字、不能求和的旧问题
  - 演示数据实测：月度 42 → 28 毫秒、内存峰值 1.31 → 0.57 MB；年度 137 → 53 毫秒、11.27 → 3.06 MB
  - 测试：后端 757 项、前端 46 项全过（新增 `dashboard/tests_highlights.py` 32 项、`tests/paymentMix.test.ts` 6 项）；`vue-tsc`、`oxlint`、`eslint`、打包通过。未验证：真手机、实际打印
- 12-29 省内存参数（另一个窗口修改，已核对，保留；已随 `baeaced` 部署）：MySQL `--innodb-buffer-pool-size=128M --max-connections=40`；Gunicorn `--workers 2 --threads 2`。本机按新参数 12 路并发 392 个请求全部成功、数据一致
- 12-29 部署 `c8657c4`：15 个迁移成功，部署前后各表数量一致（日报 554、进货 7992、员工 25、京都 289、大饼 1226），税率全部保持空白；真实店铺各账号的主要接口都返回 200；演示店在线上还原并登录约 7 秒。未验证：真手机、实际打印、CSV 导入银行/会计软件
- 12-29 复核与补修（已随 `c8657c4` 部署）：
  - **`9c04146`（已推送）后端无法启动**：漏提交 `accounts/{models,serializers,urls,views}.py`、`accounts/migrations/0006_user_token_version_alter_user_role.py`、`src/api/accounts.ts`。已在 `c8657c4` 补齐
  - 供应商付款：部分分店已付时，转账一览、月末自检、经营雷达、税理士资料只算剩余未付（之前会把已付分店再列一次）；手动改过的应付额也计入；页面显示「剩 ¥… 未付」和各分店「已付」
  - 供应商「全部分店」视图：每家分店的「未付 / 已付」可直接点击切换；点总的「未付」只结清剩下的分店，先付的分店保留原付款日
  - 请求书：状态和收款日只能通过「发行 / 标记已收款 / 取消收款」修改（之前可直接改状态，绕过月结锁定，或改回草稿后删除）；换分店、取消或改动收款也检查月结锁定；新增「取消收款」按钮
  - 演示店：还原失败或正忙时访客仍可进入；旧版演示数据上重跑 `seed_customer_demo` 不再出现两套数据；gunicorn 超时改为 60 秒；过期时不再多弹一条红色「意外错误」
  - 供应商、请求书表格在 1360px 宽度下可完整显示操作列
  - 新增回归测试 7 项（`organizations/tests_review_2026_12_29.py` 的 `ReviewFollowUpTests`）
- 12-29 按 `docs/ai-handoff/12_REVIEW_2026-12-29.md` 完成全部修复与定稿需求（已随 `c8657c4` 部署，新增 2 个 migration：`organizations 0010_a2_default_switches`、`organizations 0011_demostate_demosession`，同步调整未提交的 `purchasing 0009`、`dashboard 0001`、`billing 0001` 默认税率为空 `''`）：
  - **阻断项 B1～B4**：
    - B1：转义 `zh.ts`/`ja.ts` 全部 6 处未转义 `@` 为 `{'@'}`，修复生产构建后 `/register` 白屏；新增 `tests/i18nCompile.test.ts` 用 `@intlify/message-compiler` 编译全量中/日文词条并校验键一致性
    - B2：补齐月次締め锁定的 4 处绕过口（日报改日期移出/移入已锁月、月度固定费改月份、供应商月度应付款手动覆盖、请求书新增/编辑/删除/发行/收款），统一返回 403 `month-closed`
    - B3：统一供应商付款状态单一数据源（按分店存储，全店视图按“全部有欠款分店均已付”实时推导），消除单店/全店/对账单/转账 CSV 分裂
    - B4：`docker-compose.yml` 健康检查改为读取 `ALLOWED_HOSTS` 首域名发 `Host` 头；`deploy.sh` 忽略未跟踪备份文件、支持 `SKIP_BUILD=1` 并在健康检查携带 `Host` 头
    - B5 提醒：线上执行 `migrate` 前需先在生产 MySQL 运行一次只读 SQL 检查是否存在重复非空 `jan_code`
  - **A1 公共演示店自动还原 + 清理修复**：
    - `seed_customer_demo.py` 修复 `purge()` 先按依赖顺序清理全部 `promotions` 表再删分店与企业（消除 `ProtectedError`），并将清理+重建合入单一 `transaction.atomic()` + MySQL `GET_LOCK` 并发锁，Web 触发时静默不打印账号密码
    - 新增 `DemoState` / `DemoSession` 模型与 `organizations/demo_session.py`、`POST /api/public/demo-leave/`：游客点击退出登录、关闭标签页（`pagehide` 60 秒宽限，正常刷新不误杀）、连续 30 分钟无操作都算离开（还原时机已在 2027-01-01 改为后台每小时，见上）；多人同时在线不互踢；失效会话返回 401 `demo-session-expired` 并提示「演示已还原，请重新进入」
  - **A2 模块化开关（库存 / 出勤 / 工资总额 / 税率）**：
    - `FEATURE_REGISTRY` 新增 `attendance`（与 `scheduling` 独立拆开，允许开排班关出勤）、`wages_total`（新建与现有非演示企业默认关闭，关闭时 API 与税理士 ZIP 均不返回工资总额）、`tax`（公司级税率与发票号总开关，取代单店 `enable_tax_invoice`）
    - 关闭 `inventory` 时商品管理同步隐藏低库存阈值；关闭 `attendance` 时排班页隐藏考勤规则与生成实绩按钮；设置页在「关出勤但开工资」时弹出提示
  - **A3 税率可不填、不猜测与税率开关**：
    - 供应商默认税率、进货、月度固定费、请求书明细、日报经费的税率均改为可选且默认空 `''`；请求书合计不再将空税率偷偷归入 10%；月报税率汇总新增 `unspecified`（未填写/未入力）；会计软件 CSV 遇到空税率或关闭 `tax` 开关时税区分列留空（不猜测 8%/10%）；全站表单、表格、PDF、CSV 模板、月末自检全面联动 `tax` 开关
  - **C1～C12 & D1～D7 全部修完**：
    - 转账 CSV 按钮改名为「转账一览 CSV / 振込一覧 CSV」，CP932 编码出现简体字替换时返回 `X-Encoding-Lossy: 1` 头并前端提示建议用 UTF-8
    - 请求书已入账不可编辑、仅草稿可删除、全操作写 `AuditLog`、唯一键/外键冲突转友好 400 错误
    - `EnforceReadOnlyRolesAndSubscription` 补齐至所有自定义 `permission_classes` 视图（`IsAdminRole`、`OrganizationView`、`scheduling`、`wages`、`promotions`）；`WagesView` 与 `wages/views.py` 补齐税理士全店只读与分店切换并隐藏写操作
    - 修复排班页与月报页 375px 手机横向溢出、供应商/请求书 1360px 操作列遮挡状态列、排班表主题 B PDF「出勤日数」列宽裁剪及进货/供应商 PDF 印鉴栏孤立翻页
    - `PublicRegistrationView` 改为先判 IP 限流再计全局额度并校验非字符串输入；`OrganizationScopedJWTAuthentication` 对无 `tv` 旧 token 视作版本 1，`VersionedTokenRefreshView` 刷新时同样校验 `token_version`/`demo_sid`；本人改密后自动签发新 token 避免立刻被踢；`AppShell.vue` 补齐 `billing` 顶栏标题；日报 PDF 费用表头改用正式列名
  - **全量验证**：后端 **718/718** 全绿（含新增 `organizations.tests_review_2026_12_29` 12 项与 `dashboard.tests_bookkeeping` 7 项）；前端 `vue-tsc`、`oxlint`、`eslint`、`vite build` + **43/43** Node 单测（含 `test:i18n` 与 `test:daily-report-dirty`）全绿；本地 MySQL 已完成迁移与大阪演示数据重建
- 12-30 修复日报页打开当日未改任何数字离开仍弹「有未保存的内容」误报：`DailyReportView.vue` 加载时先完成支付方式键同步与钱箱面额归一化，并用规范化快照 `dailyReportSnapshotKey` 判定脏状态，避免子组件异步补空键与初始化双加载触发误判；新增单测 `tests/dailyReportDirty.test.ts`（3/3 通过）
- 12-29 V3 商业级体验与专业单据大改版（未提交/未部署，新增 3 个 migration：`organizations 0009`、`billing 0001`、`staff 0005`）：
  - **统一曜石青绿 Bento 指挥舱 + 原地切换门店 + 月次締め收口到抽屉**：
    - 重写 `DashboardView.vue` 并扩展 `DashboardSummaryView` 支持 `?branch=<id>`：顶部新增「全店合计 / 各门店」胶囊切换条；上半区将主卡与右侧「实时经营雷达」统一为深曜石指挥舱视觉语言（配青绿发光环形月度目标进度盘），消除黑卡与白卡并排割裂感；下半区 14 日趋势折线与门店排名榜统一青绿数据色与圆角体系；点击门店榜不再意外跳转到日报，改为原地切换/取消该门店的看板聚焦视图（带「查看中」高亮与「返回全店」按钮）
    - 从 `MonthlyAnalysisView.vue` 页面中部移除厚重的 `MonthlyClosingPanel`，改为页头极简 `🔒` 状态标识，并将「1. 月末自检 → 2. 会计仕訳 CSV / 资料包 ZIP → 3. 锁定本月（月次締め）与税理士交接备注」统一收纳进右侧抽屉 `AccountingExportDialog.vue`
  - **开票方信息 + Eco-Print 双主题省墨商业级 PDF 体系**：
    - `Organization` 新增 13 个开票方抬头与收款账户字段（邮编、地址、电话、适格请求书发行番号 `T+13`、负责人、收款银行/支行/假名/账号/户名假名、电子角印 `stamp_url`），`SettingsV2Panels.vue` 新增编辑与电子角印 PNG 上传卡片
    - `pdfExport.ts` 升级为 **Eco-Print 省墨双主题引擎**（默认 2.5x 彩色无损 PNG、12mm 安全边距、纯白 `#FFFFFF` 底色零深色色块填充、全站日期与 `(曜日)` 强制 `white-space: nowrap` 彻底杜绝跨行、统一 `承認 / 確認 / 担当` 三联白底印鉴栏）
    - **主题 A（现代极简 SaaS 省墨风 · 青绿 `#0D9488`）**：覆盖《御 請 求 書》/《領 収 書》（`invoicePdf.ts`）、营业日报（`DailyReportView.vue`）、月报/年报（`analysisReport.ts`）、仕入先支払一覧表（`SuppliersView.vue`，顶置 3 汇总卡 + 4 行显式银行/支行/账号/户名假名）、仕入明細書（`PurchasingView.vue`，含 10%/8% 税率内译）
    - **主题 B（温暖餐饮实体店省墨风 · 暖棕 `#5C4033` + 橄榄绿 `#556B2F` + 砖红 `#C2410C`）**：专用于排班表 PDF（`SchedulingView.vue`，居中双横线 + 纯线条角饰 SVG + 双栏门店/负责人卡片 + 含出勤日数/合计时间与当日出勤人数底行 + 班次凡例与备考栏 + 三联印鉴框）
  - **挂账客户与日本适格请求书（`適格請求書`）/ 领收书（`領収書`）模块（`billing`）**：
    - 新增 `billing` 应用（`CreditCustomer`、`Invoice`、`InvoiceLine`）并纳入两层模块化自选（`'billing'`）；支持内税 10%/8% 税率明细自动拆算、自动编号（`INV-YYYYMM-NNN`）、草稿 → 已发行 → 已收款流转、与日报挂账额（`onCredit`）月度对账、逾期应收接入首页 Bento 雷达、已收款自动写入 freee/MF/弥生会计 CSV（`普通預金 / 売掛金`）
    - 新增 `BillingView.vue` 与 `invoicePdf.ts`：290 dpi A4 商业级《御 請 求 書》（含 T 番号、10%/8% 税率小计、4 行收款账户与假名、电子角印）与《領 収 書》（含 ¥50,000+ 収入印紙框与但书）
  - **适老化大团队排班矩阵 + 手机端我的班表 + 轻量化出勤核对（零打卡台冲突）**：
    - `SchedulingView.vue`：面向年长店长重新设计顶部大号操控台（`◀ 上月 / 2026年12月 / 下月 ▶`、`按周排班 / 上半月 / 下半月 / 整月总览` 高对比实心胶囊切换、按周时直显 `第N周：M/D(月)～M/D(日)` 与复制上周按钮、大号印章式选班条 + 实时文字指引）；矩阵转置为「员工为行（左侧冻结）× 日期为列」，表头清晰标出 `月/日` 与蓝/红彩色星期胶囊，第二行**固定置顶「当日出勤人数」醒目汇总行**（总人数胶囊 + 午/晚人数，点击直开当日 24 小时甘特时间轴抽屉），支持大厅/厨房人数标签筛选、鼠标横向拖拽连涂、一键采纳员工希望、员工周工时上限预警（`StaffMember.weekly_hours_limit`）与主题 B 排班表 PDF
    - `MyShiftsView.vue`：重做手机优先界面（下一班次主卡、月度出勤天数/总工时、周一至周日可视化月历 + 班次卡片、一键导出 `.ics` 到手机日历）
    - `AttendanceView.vue`：默认改为「按员工月度汇总」视图（1 人 1 行、点击展开逐日明细、按人一键批量确认），支持切换逐日明细表并内置「修正出勤记录」弹窗（兼容门店现有实体打卡机，不做冲突的固定打卡台）
  - **日报录入页面轻焕新（方案 2 · 单页零重新培训）**：重写 `DailyReportForm.vue` 排版布局，顶部新增 4 格实时总览条（总营业额与客单价 / 现金营业额 / 现金结余 / 钱箱实盘状态），保留原有单页顺序与键盘 Tab 录入流，将中段调整为等高「左：支付方式 × 右：钱箱盘点」双栏（完整保留默认备用枚数、实时备用金额、备用金合计、基准备用金编辑、前日差额结转与本日增减，放大字号并增加纸币/硬币分隔线），经费支出独立为全宽单行表格消除折行，底部升级为呼应首页看板的深曜石实时结算条
  - **大阪真实演示数据与多角色一键演示升级**：`seed_customer_demo.py` 改为以大阪为中心的「大阪味彩餐饮集团 / 大阪味彩ダイニング」（心斋桥本店 / 难波道顿堀店 / 梅田茶屋町店、18 名独立员工、黑门/木津/鹤桥等 5 家大阪市场供应商，去除所有出戏的 `DEMO` 前缀），并补齐大阪开票方抬头、3 家大阪法人挂账客户与 3 张示范请求书（已收/未收/逾期各 1 张）及临时工 28h 周上限；登录页一键演示与 `/api/public/demo-login/` 支持在「总店管理员 / 分店店长 / 员工视角 / 税理士」4 种演示身份间自由选择进入
  - **全量验证**：
    - 后端：全库 **706/706 项 Django 测试全绿**（含 `billing`、`organizations`、`dashboard`、`scheduling`、`staff`、`wages` 等全部模块）；`makemigrations --check --dry-run` 与 `manage.py check` 零告警；本地 MySQL 已完成 3 个新 migration 迁移并重建大阪演示数据
    - 前端：`vue-tsc --build`、`oxlint`（144 文件 0 警告 0 错误）、`eslint`、`vite build` + 6 组 Node 单测 **37/37 项全绿**；中/日文 i18n 全量扫描零缺失
- 12-28 V2 阶段 1～4：两层模块化 + 税理士协同闭环 + 经营雷达/安全加固 + 商业化增长/零成本运维（未提交/未部署，新增 6 个 migration：`accounts 0006`、`branches 0004`、`dailyreports 0005`、`dashboard 0002`、`inventory 0002`、`organizations 0008`）：
  - **阶段 1（两层模块化 + 手机端补齐 + 1.7G 运维基座）**：
    - 两层模块化：`/register` 申请页新增「纯记账精简版 / 餐饮标准版 / 零售商品版」预设与模块勾选（`RegistrationRequest.requested_features`，审批弹窗自动回填）；租户管理员在「设置」页可自主隐藏暂不需要的模块（`Organization.hidden_features`）并按门店开关日报区块（`enable_morning_split`、`enable_cash_register_count`、`enable_tax_invoice`、`enable_report_note`）
    - 手机端与 PWA：`DailyReportMobileForm` 补齐费用科目/税率/当日备注，`PurchaseEntryFields` 补齐退货与税率；新增 `public/manifest.webmanifest` 与 PWA meta
    - 零成本运维：`docker-compose.yml` 调优 MySQL（`innodb_buffer_pool_size=256M`、`performance_schema=OFF`、`max_connections=60`）、端口改为 `127.0.0.1:8082:80`、新增 `/api/health/` 健康检查；后端 Dockerfile 增 `--max-requests 500` 防内存慢泄漏；前端 Dockerfile 升 `node:22-slim`；重写安全版 `deploy.sh`（去掉 `git reset --hard`，改 `--ff-only` + 迁移前自动备份 + 健康检查）；新增 `scripts/backup_db.sh`
  - **阶段 2（税理士协同与月次締め闭环）**：
    - `User.Role.ACCOUNTANT` 税理士全店只读角色：可查全店日报/进货/供应商/月报、下载会计 CSV 与 ZIP，服务端统一权限 `EnforceReadOnlyRolesAndSubscription` 拦截全部业务写操作（403 `accountant-read-only`）；顶部常驻只读提示条
    - 月次締め（`dashboard.MonthlyClosing` + `/api/dashboard/monthly-closing/`）：支持锁定/带原因重开月份、填写税理士交接备注；锁定时服务端阻止该月日报/进货/固定费的增删改（403 `month-closed`），重开写入审计日志
    - 月结自动体检（`/api/dashboard/monthly-checklist/`）：自动扫描漏报日期、缺インボイス番号供应商、未分类经费、收银台差额日报与未付供应商
    - 一键税理士交付包 ZIP（`/api/dashboard/accountant-pack/`）与全量数据备份 ZIP（`/api/dashboard/tenant-export/`），全部内存打包零磁盘占用
  - **阶段 3（经营雷达 + 全银协振込 CSV + 安全与数据一致性加固）**：
    - 经营雷达（`/api/dashboard/radar/` + `DashboardRadarCard.vue`）：聚合昨日漏报门店、未付供应商、单价暴涨 ≥15%、低库存、待审考勤修正，以及按门店设置的月度营业额目标进度与进货率超标预警
    - 全银协振込 CSV（`/api/suppliers/zenginkyo/`）与供应商 PDF 合计行 + インボイス编号显示
    - 服务端原子写 `DailyReportHistory`（前端不再二次 POST）；新增 `AuditLog` 与 `/api/audit-logs/`（设置页可查看审计抽屉）；新增 `User.token_version` 实现改密/重置密码即刻吊销旧 JWT；修复 MySQL `Product.jan_code` 空字符串唯一约束（`'' -> NULL` 数据迁移 + 无条件唯一索引）；`common/features.py` 改进程内 15 秒 TTL 缓存（零额外 MySQL 缓存表查询）
  - **阶段 4（商业化增长与极速落地）**：
    - 登录页新增「一键体验演示店铺」（`/api/public/demo-login/`，仅在 `demo-showcase` 租户存在时可用）；升级 `seed_customer_demo` 修复每月 5/14/23 日全员缺勤导致的测试抖动并预置固定费、インボイス、手续费与月目标
    - 首页 5 步新手开店引导（`/api/dashboard/onboarding-status/`）；租户订阅模型（`plan`、`subscription_status`、`expires_at`）支持到期软降级为只读（`readonly_expired`，仍可查历史与全量导出）及平台管理页订阅配置弹窗
    - 供应商 & 商品 CSV 批量导入（`POST /api/suppliers/bulk_import/`、`POST /api/products/bulk_import/`，含模板下载、校验预览与重复跳过）；同步更新双语操作指南（含税理士角色可见章节）
  - **全量验证**：
    - 后端：`dashboard`（含新增 `tests_v2_features` 与 `tests_bookkeeping`）+ `purchasing` + `dailyreports` + `paymentmethods` + `inventory` + `organizations`（含 `tests_demo_seed` 39 项与 `tests_registration`）+ `accounts` + `branches` 共 **309/309 项全绿**；`makemigrations --check --dry-run` 与 `manage.py check` 零告警
    - 前端：`vue-tsc --build`、`oxlint`、`eslint`、`vite build` + 6 组 Node 单测共 **37/37 项全绿**
- 12-28 切片 2～5：日本店铺记账核心闭环 + 零成本性能优化（未提交/未部署，新增 3 个 migration：`dashboard 0001`、`purchasing 0009`、`paymentmethods 0004`）：
  - **切片 2（月度固定费用 + 简易损益 P&L）**：新增 `dashboard.MonthlyExpense` 模型与 `/api/monthly-expenses/`（含 `copy_previous` 一键复制上月固定项，幂等去重）；月报/年报新增固定费、无现金手续费、可选含/不含已确认工资的估算营业利润，并同步进入 PDF / 打印 / Excel；前端新增 `MonthlyExpensesDrawer.vue` 与 P&L 卡片
  - **切片 3（费用科目 + 10%/8% 税率 + インボイス + 进货退货）**：新增公共科目与税率词表 `common/accounting.py`（14 项日本标准勘定科目 + 10%/8% 軽減/非課税）；日报报销明细支持选科目与税率并随联想自动带入；供应商新增 `invoice_number`（校验 `T+13位`）与 `default_tax_rate`；进货新增 `record_type`（`purchase` / `return`，退货自动按负金额入账，禁止负数数量/单价）与 `tax_rate`（自动跟随供应商默认税率）；月报新增费用科目汇总与税率支出汇总
  - **切片 4（日本主流会计软件 CSV 导出）**：新增 `dashboard/accounting_export.py` 与 `GET /api/dashboard/accounting-export/?month=YYYY-MM&software=freee|mf|yayoi&encoding=utf8|sjis`，支持导出 **freee 会計**、**Money Forward クラウド**（UTF-8 BOM）及 **弥生会計 25 列**（Shift-JIS CP932）仕訳 CSV（涵盖日次売上、日报经费、进货/退货与インボイス编号、月度固定费）；前端新增 `AccountingExportDialog.vue`
  - **切片 5（应付付款核销 + 无现金手续费 + 零成本性能优化）**：新增 `SupplierMonthlyPayment` 与 `PATCH /api/suppliers/<id>/payment-status/`，供应商页支持一键标记已付/未付并记录付款日；`PaymentMethodDef` 新增 `fee_rate`（设置页可编辑，现金锁定 0%），月报/年报自动估算无现金手续费；性能优化：`DashboardSummaryView` 32+ 条循环 SQL 合并为单条 `GROUP BY`、`expense_suggestions` 限定 180 天且不再全表扫 `DailyReportHistory`、`DailyReportSerializer.get_cash_remaining` 消除 N+1、`_branch_comparison` 改数据库层聚合
  - 验证：后端 `dashboard`（含新增 7 项 `tests_bookkeeping`）+ `purchasing` + `dailyreports` + `paymentmethods` + `organizations` + `accounts` + `branches` 共 249 项测试全绿；前端 `type-check` / `oxlint` / `eslint` / `build-only` + 全部 6 组 Node 单测（37 项）全绿
- 12-28 切片 1：店铺自助注册 + 平台后台审批 + 去原店默认值（未提交/未部署，有 1 个 migration：`organizations 0007`）：
  - 公开自助申请页 `/register`（登录页下方增加入口），支持填写店铺名（单语自动同步双语）、行业类型（餐饮/零售/服务/其他）、首店名、联系人与联系方式、期望登录账号与强密码（服务端 `validate_new_password` 校验并立即哈希保存，不存明文）；接口 `POST /api/public/register/` 带 IP（10/h）和全局（100/h）双重限流
  - 登录页状态反馈：未审批/已驳回的申请人用自己填写的账号和正确密码尝试登录时，会明确提示「审核中」或「未通过」（密码不匹配时不泄露任何申请状态）
  - 平台后台审批：`/platform/overview` 顶部新增待审批提醒条；`/platform/manage` 新增「入驻审批」Tab（`PlatformRegistrationsPanel.vue`），支持按状态筛选、一键审批（可调整名称并勾选该店开通的功能模块，原子创建企业 + 首店 + 管理员 + 语言偏好）或填写备注驳回；接口 `/api/platform/registrations/`、`approve/`、`reject/`
  - 去原店默认值：`Organization` 新增 `business_type`，通过自助注册开通的新店铺及其后续新增分店自动使用通用日本支付方式（去掉大阪券、微信支付），`CashRegisterDefaults.expected_total` 默认 `0` 而非 `130000`；现有老企业与历史导入脚本完全保持兼容
  - 顺手新增 `store-admin-frontend/public/robots.txt` 禁止搜索引擎抓取 `/lottery`、`/platform`、`/admin`、`/api`
  - 验证：后端 `organizations.tests_registration` + `organizations.tests` + `tests_tenant_isolation` + `accounts` + `branches` + `paymentmethods` + `dailyreports` 共 173 项全绿；前端 `type-check` / `oxlint` / `eslint` / `build-only` 全绿
- 12-27 `/lottery` 京都爱电王改为批量操作（已提交、已部署），有 1 个 migration（`lottery 0005`）：
  - 「新抽选」：日期＋商品＋名单一次保存，名单默认按上一次全部勾好；「修改名单和商品」用同一页。京都不再有「记一条」
  - 「登记抽中的人」：先点商品再点人，点姓名选中他的全部号码；页面、Excel、PDF 都显示抽中的商品和各商品合计
  - 名单修正和 8/14、11/6、12/4 三次抽选的数据：`lottery_import_kyoto`，数据文件 `db_backups/kyoto_import_20261227.json`（未入仓库）；12-27 已导入线上，数据库里的人数和各商品中奖数已核对一致
- 12-26 `/lottery`（大饼／京都爱电王，个人工具）重新开发，已提交、已部署，有 2 个 migration（`lottery 0003`、`0004`）：
  - 独立全屏手机页，面向中老年：大字、大按钮、少输入（点人 → 保存），可撤销，可改日期／店铺／时间；手机返回键关闭当前窗口
  - 独立数字口令，不再用店铺账号登录；店铺账号访问 `/api/lottery/` 一律 401；平台后台的「抽奖导入」开关已移除
  - 每个画面都有「下载 Excel」「下载 PDF」：点一下就下载当前显示的内容（日期／月份／批次／店铺／搜索词），不再另选期间；PDF 是 290 dpi 的灰度图（`pdfExport.ts` 的 `sharpText`）；「全部记录」默认显示全部并写明日期范围
  - 京都可以登记谁抽中了（从该批次已登记的人里点选），「抽中」页显示姓名和完整手机号，也能单独下载；大饼没有这一项
  - 口令在服务器上设置：`python manage.py lottery_passcode <名字>`（`--remove` 删除）。说明见后端 README「Lottery module」
- 12-19 整体使用手册（Claude Docs，未入仓库）：https://claude.ai/artifact/9eWQhWEkaSFijGUcKri2nx ，分「管理用（平台运营）／客户用（总部）／客户分店用（店长与员工）」+ 常见情况与菜单对照；按 12-19 的代码核对
- 12-19 按审计第五节修复（已提交，无 migration）：通用数字输入 `NumberInput.vue` + `utils/numericInput.ts`
  （全角/逗号/小数/负数）、未保存提醒 `composables/useUnsavedChangesGuard.ts`（日报/排班/工资賞与/出勤希望）、
  表格固定列底色、S3～S11、H7、H8、错误码翻译 `apiErrors.*` + 后端 LocaleMiddleware（按界面语言返回校验消息）。
  明细见 `11_FRONTEND_AUDIT_2026-12.md` 第七节
- 12-19 第二批（已提交，无 migration）：H9 登录页语言/切换、页面标题、日文界面里的中文（月次分析结论改为前端按 `params` 翻译）、
  H10 顾客手机端、H12、H13（日报跨午夜锁、离线草稿、抽奖日期、活动空栏、排班表头）
- 12-19 第三批（已提交，无 migration）：审计第三、四节中、低级问题全部处理（对齐/断行、日报レジ表、買掛金、
  月次全店按日合并、仪表盘、确认框、退职员工名、电话搜索、活动表单、防双击、旧请求覆盖等），明细见审计文档第七节
- 12-19 前端易用性/输入审计（只审查，未改业务代码）：严重 11 条、高 13 组，按严重程度排序，见
  `docs/ai-handoff/11_FRONTEND_AUDIT_2026-12.md`（全角数字被吞、未保存数据丢失、仕入重复登记、出勤希望日期错一天等）
- 12-11 全量审计（已提交）：修复跨租户漏洞（请求体分店字段）、分店删除级联丢数据、admin 可被降级到零个、
  lottery 功能开关失效、前端会话过期/refresh 轮换/模块关闭处理等。详见 `docs/ai-handoff/10_AUDIT_2026-12.md`
- 12-11 第二批（已提交）：顾客只读登录不再返回券码、按手机号限制失败次数（与 PIN 找回共用计数）、补卡禁止自审
- 11-04 按时间排班（含 3 个 migration：scheduling 0010～0012）
- 11-02 出勤：打卡、补卡申请、演示租户、操作指南
- 11-01 六项批次：会计金额格式、月报/年报打印、出勤重构、手机端、演示租户、系统内指南

## 未提交的内容
- 无

## 部署状态
- 线上 = `667ec4f`（2027-01-01 部署，只换前端，无迁移，后端和数据库没有重启，切换期间外部每秒访问一次无失败）
- 之前的 `0717ce1`（2027-01-01 部署，只换后端，无迁移；切换约 3 秒，真实店铺的日报、营业额合计、进货、供应商、员工、账号、分店数前后一致）。`ab6ca9e` 已在 12-31 部署
- 服务器内存紧张（1.7G 内存，3G swap 几乎用满），改为在 Mac 上构建镜像再上传，步骤和回滚命令见
  `docs/ai-handoff/04_DEPLOYMENT_RUNBOOK.md`「最近一次生产部署」

## 下一步
- `/lottery`：抽奖数据已于 2026-12-26 从本地库复制到线上（大饼 1226、京都 114，逐表校验一致），以后以线上为准，两边不同步；线上口令已设（名字「我」）。再加人或改口令：
  `docker compose exec backend python manage.py lottery_passcode <名字>`
- 前端审计的问题已全部处理并提交
- `seed_customer_demo` 每月 5／14／23 日全员缺勤导致的测试抖动已在 12-28 V2 阶段 4 修复（改为排除当日，`tests_demo_seed` 39/39 全绿）
