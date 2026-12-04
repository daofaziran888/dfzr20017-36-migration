# 非遗文化传承保护平台

非遗传承人、保护单位和专家协作管理非遗项目申报、传承人认定、技艺记录、文化活动组织和濒危等级评估，确保每项非遗技艺得到系统性记录与活态传承。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 非遗项目 | `heritage_item` | 项目档案 | 项目名称、所属类别、申报地区 |
| 传承人名录 | `inheritor` | 传承人 | 姓名、代表技艺、传承谱系 |
| 技艺实录 | `skill_record` | 记录影像 | 关联项目、记录日期、记录形式 |
| 传习所 | `workshop` | 传习场所 | 场所名称、依托单位、学员容量 |
| 授徒记录 | `training` | 授徒台账 | 师傅姓名、徒弟姓名、传授技艺 |
| 展演活动 | `exhibition` | 活动方案 | 活动名称、展演形式、举办时间 |
| 田野调查 | `survey` | 调查报告 | 调查地点、调查对象、发现内容 |
| 濒危评估 | `endangerment` | 评估档案 | 评估项目、濒危等级、评估依据 |
| 专项经费 | `funding` | 经费拨付 | 拨款项目、拨付金额、用途说明 |
| 专家评审 | `audit` | 评审意见 | 评审项目、评审专家、评审结论 |
| 文献档案 | `documentation` | 文献条目 | 文献标题、文献类型、索引编号 |
| 修复保护 | `restoration` | 修复记录 | 修复对象、病害描述、修复方案 |
| 文创开发 | `product_dev` | 产品档案 | 产品名称、融入技艺、设计稿号 |
| 民俗节庆 | `festival` | 节庆安排 | 节庆名称、举办地点、时间安排 |
| 数字档案 | `digital_archive` | 数字化 | 源文件、格式转换、分辨率 |
| 合作交流 | `cooperation` | 合作协议 | 合作方、合作内容、签署日期 |
| 知识产权 | `rights` | 产权登记 | 权利类型、登记号、权利人 |
| 年度报告 | `annual_report` | 年报档案 | 报告年度、完成事项、资金使用 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 节庆时间迁移与活动时段换版单

民俗节庆的「时间安排」是自由文本，跨地展演无法直接核对开始/结束。本平台在通用工作台之外
新增了**节庆时段换版单**工作台（前端导航「节庆时段换版单」，路由 `/festival-time`；
后端领域代码在 `app/timekit.py`、`app/schedule_store.py`、`app/services/festival_migration.py`，
接口在 `app/routers/festival_time.py`）。

### 数据格式

可辨认的旧时间按**举办地时区**解释，原文始终保留（`raw_text` / 节庆行的「时间安排」不动），
新格式时段同时给出场地本地偏移与 UTC 起止：

```json
{
  "format": "festival-session/v2",
  "venue": "新疆喀什古城东门广场",
  "venue_tz": "Asia/Urumqi",
  "utc_offset": "+06:00",
  "start_local": "2026-10-03T20:00:00+06:00",
  "end_local": "2026-10-04T00:30:00+06:00",
  "start_utc": "2026-10-03T14:00:00Z",
  "end_utc": "2026-10-03T18:30:00Z",
  "crosses_midnight": true,
  "occupied_dates": ["2026-10-03", "2026-10-04"]
}
```

- 场地由「举办地点」关键词辨别（国内城市/场馆与港澳台、常用境外城市）；辨别不出时区、
  缺少具体日期（如只写「周末」）或缺少结束时刻的记录进入**待补**，只出回执与待补换版单，
  **不会猜测时段**。
- 跨午夜区间结束日顺延一天，`occupied_dates` 同时覆盖首尾日期；档期按日查询
  `GET /api/festival-time/schedule?date=YYYY-MM-DD` 会在次日查到该时段。
- 同一原记录重复迁移幂等：返回同一 `RCV-` 回执与同一 `SES-` 时段，不重复占用档期。
- 状态进入「已确认」时写不可变**办结回执**（`CJ-`），保留确认当时从旧文本采用的日期；
  之后的迁移/回滚都不会改写它。
- 旧工作台与新版部署并行提交的每次申请都落 `APP-` 记录（含 channel），同一节庆键下
  按「新版结构化时段 > 迁移解析时段 > 旧文本解析时段」消解，相同 UTC 指纹合并为同一个时段，
  因此**两次申请可追溯、实际生效时段只有一个**；时间确实冲突时换版单标记 conflict 并保留候选。
- 回滚展示（`POST /api/festival-time/rollback` 或 `GET /api/festival-time/rollback-view`）
  只是切换/返回旧版自由文本视图与新版时段的并排投影，**不删除任何新办时段、换版单或申请**。

### 展演核对闸门

展演活动登记时可在「换版单号」字段关联 `HBB-` 换版单（待补也可登记为草稿/排演草案）。
把活动推进到「已确认」（`策划活动`）前，`ExhibitionService` 强制校验换版单已被本活动
**消费核对**：

1. `POST /api/exhibition/{id}/consume-sheet`，body `{"sheet_no": "HBB-0001"}`
   （或 `POST /api/festival-time/sheets/HBB-0001/consume`，可带 `exhibition_id`）；
   服务端生成跨地日期核对表（场地日期 vs `Asia/Shanghai` 日期 vs UTC）并登记消费。
2. 之后 `POST /api/exhibition/{id}/actions {"action":"策划活动"}` 才会成功；
   换版单待补或未消费时返回 `ok:false` 且活动保持「草稿」，不能据猜测档期发送确认。

前端展演工作台每行有「核对换版单」按钮，弹窗录入换版单号即可完成消费。

### 主要接口

| 方法与路径 | 说明 |
| --- | --- |
| `POST /api/festival-time/migrate` | 迁移全部节庆；body 带 `source_id` 迁移单条（别名 `/api/festival/migrate`、`/api/festival-time/festival/{id}/migrate`、`/api/festival/{id}/migrate`） |
| `POST /api/festival/{id}/actions` `{"action":"迁移时段"}` | 旧工作台动作入口，幂等迁移并在响应行上带回执/换版单号（动作别名：迁移时间/执行迁移/时段迁移/迁移） |
| `GET /api/festival-time/receipts` | 迁移回执（可按 status/source_module 过滤） |
| `GET /api/festival-time/sessions`、`/sessions/{id}` | 新格式时段（可按 festival_key/date/venue_tz 过滤） |
| `GET /api/festival-time/schedule?date=` | 某场地本地日期的档期占用（跨午夜含次日） |
| `GET /api/festival-time/sheets`、`/sheets/{no}` | 换版单列表/详情（含跨地核对、申请、消费记录） |
| `GET /api/festival-time/sheets/{no}/cross-check` | 只做跨地日期预核对 |
| `POST /api/festival-time/sheets/{no}/consume` | 消费换版单（别名 version-sheets/change-sheets/verify/check） |
| `POST /api/exhibition/{id}/consume-sheet` | 展演活动绑定并消费换版单 |
| `POST /api/festival-time/applications` | 登记并行申请（`channel`: old_workbench/new_deployment/manual；可给 `raw_text` 或结构化 `slot`），返回申请、消解后的换版单与唯一生效时段 |
| `GET /api/festival-time/applications?festival_key=` | 申请追溯 |
| `GET /api/festival-time/completion-receipts` | 办结回执（保留原采用日期） |
| `GET /api/festival-time/overview` | 迁移/待补/换版单/申请/回执汇总 |
| `GET /api/festival-time/rollback-view`、`POST /api/festival-time/rollback`、`POST /api/festival-time/display-mode` | 回滚展示与视图模式（new/legacy/parallel），只读保留新数据 |

测试：`cd backend && .venv/bin/python -m pytest tests/ -q`（含
`tests/test_festival_time.py`，覆盖解析、迁移幂等、待补、跨午夜、办结回执、并行申请、
消费闸门、回滚与全部 HTTP 别名）。

