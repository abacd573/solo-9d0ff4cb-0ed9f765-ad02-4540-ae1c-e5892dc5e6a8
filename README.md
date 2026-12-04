# 冷库门 Wi-Fi 换接入点 · 扫码逾期演练台（含两台 AP 换信道协调）

盘点枪经过冷库门时可能从一个 Wi-Fi 接入点（AP）切换到另一个。本项目用一个
Flask 演练页提供两个演练模式：

1. **扫码初排 / 关联失败续排**：把「按秒接入 / 发单 / 逾期」过程离散化，自动求出
   **按时送达笔数最多**的换点安排，列出逐秒时间线与逾期记录；并支持在时间线上
   **点选一次关联模拟失败**，系统从失败时刻断开重排，保留已送达记录与送达时刻。
2. **两台 AP 换信道协调**：换信道前确认「一台停发、连续监听目标信道时，另一台
   一直发射」。沿用两台 AP 的可用时段，录入每台的当前/目标信道与监听时长、共同
   变更窗口、雷达告警信道与发生秒；求解器穷举全部监听时刻组合，给出一套合规安排
   （监听时段、切换时刻、实际发射时段、逐秒协同表与核对清单）；无解时逐条说明
   原因并保留原配置；一键用实际发射时段重跑扫码初排。

- 后端：Flask + 纯 Python 调度引擎（扫码：记忆化动态规划；换信道：穷举校验，无外部服务依赖）
- 前端：原生 HTML/CSS/JS（无构建步骤、无 CDN 依赖，离线可用；两个模式页签切换，共用 AP 配置）
- 部署：Docker Compose 一键启动

## 快速开始（Docker Compose，推荐）

```bash
docker compose up --build
```

启动后浏览器打开 <http://localhost:5000> 。容器内由 gunicorn 提供服务，
`docker compose logs -f` 可看日志，`docker compose down` 停止。

> 端口映射为 `5000:5000`，如被占用可修改 `docker-compose.yml` 的 `ports`。

## 本地直接运行（不用 Docker）

需要 Python 3.10+：

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py                      # 监听 0.0.0.0:5000
# 或用与容器相同的入口：
gunicorn --bind 0.0.0.0:5000 --workers 2 app:app
```

打开 <http://127.0.0.1:5000> 。页面加载后会用内置示例自动生成初排。

## 页面怎么用

1. **填参数**（左侧表单）
   - 扫描目标耗时、关联耗时（整数秒，各 1–30s，合计 ≤ 60s）；
   - 两个 AP 的名称与可用时段（闭区间整数秒 `开始–结束`，0–60）；
   - 单选「初始接入点」（演练开始时盘点枪已挂在该 AP）；
   - 每笔扫码记录的**扫码时刻**与**送达期限**（0–60 整数秒），可增删行；
   - 「恢复示例」会载入内置的冷库门场景并立即重新计算。
2. **生成最优初排**：点击「生成最优初排」（页面打开时已自动执行一次）。
   右侧给出：按时/逾期/总数/接入次数/占用秒数统计、60 秒甘特总览、
   0–60s 逐秒时间线、逾期记录表、送达明细表。
3. **模拟关联失败**：在初排时间线中点击任意橙色「关联」行（或甘特图中的
   橙色关联块）。该关联在其**开始秒**被注入失败，扫码枪断开；页面显示失败横幅、
   红色失败标记，并给出从该秒重排后的完整时间线、统计与逾期清单；
   失败前已送达的记录及其送达时刻原样保留。
4. 点击「↺ 重新生成初排」可回到未注入失败的最优初排，再次演练。

### 内置示例的预期结果

| 阶段 | 结果 |
| --- | --- |
| 最优初排 | 10 笔中 **9 笔按时**，`R8`（13s 扫码、期限 16s）逾期；J1 在 12s 开始扫描、14–16s 关联 AP-B、17s 接通，`R9` 于 17s 压线送达（期限 18s） |
| 点击 J1 关联（第 14s 失败）后续排 | 保留 `R1–R7` 共 7 笔及原送达时刻；新序列 RS1 于 14s 开始、19s 接通；最终 **8 笔按时**，逾期 `R8、R9`（R9 因失败重启接入而错过 18s 期限） |

这组数据专门用来展示「换点/关联失败会让哪些扫码记录逾期」。把期限调松或把
AP 时段调重叠，初排可能全部按时；调紧则会出现更多逾期——优化器始终给出当前
输入下的最大按时笔数安排。

## 换信道协调演练（页签 ②）

点击页面顶部「**两台 AP 换信道协调**」页签（或直接打开 <http://localhost:5000/channel>）。
左侧上方的「两台 AP」卡片是两种演练**共用**的配置：名称、可用时段（闭区间整数秒），
以及每张卡片新增的**当前信道 / 目标信道 / 监听时长（秒）**。

1. **填换信道参数**（模式二左侧表单）
   - 共同变更窗口 `窗口开始–窗口结束`（整数秒，0–60）；
   - 雷达告警：勾选后填 `告警信道`（1–200 正整数）与 `发生秒`（0–60）；
     取消勾选表示本次无雷达告警；
   - 两个 AP 的当前/目标信道与监听时长在共用 AP 卡片上填写。
   - 「载入可行示例」「载入告警冲突示例（预期无解）」可一键复现两类规定场景；
     首次切入页签会自动载入可行示例并计算一次。
2. **生成合规安排**：点击「生成合规安排」（或表单回车）。右侧给出：
   - 摘要（监听先后、窗口、雷达、发射段数）与 **5 项合规核对清单**；
   - 60 秒协同甘特（AP 可用带、共同窗口框、雷达封禁红底、紫色监听块、
     青/绿实际发射块、黑色切换时刻标记）；
   - 每张 AP 卡片：信道流向、**监听时段**（如 `4–6s`，共 3s）、**切换时刻**
     （如 `7s`，监听结束即切换）、**实际发射时段表**（信道 + 闭区间 + 秒数 + 阶段，
     已扣除设备不可用与雷达封禁秒）；
   - 0–60s 共 61 行逐秒协同表（两台 AP 各自状态与「谁兜底谁」说明）。
3. **用发射时段重跑扫码初排**：点击结果底部「↩ 用这套实际发射时段重跑扫码初排」。
   页面把两台 AP 的实际发射区间（可能各含多段）作为扫码配置的 `aps[].windows`，
   携带当前扫码耗时与记录调用 `POST /api/plan`，自动切回扫码页签渲染最优初排，
   并在结果顶部蓝色信息条注明来源区间；之后仍可点关联模拟失败。
4. **无解**：结果区显示红色「排不出合规安排」卡片——首要原因 + 编号原因列表
   （窗口容量、可用时段放不下监听块、雷达静态冲突、窗口末目标信道不可发射、
   组合级互相兜底失败统计与实例）与调整建议；**左侧表单原配置原样保留**，
   修改后可直接重算。输入不合法（如窗口开始晚于结束、信道越界）返回字段级
   中文错误并标红输入框。

### 换信道内置示例的预期结果

| 示例 | 输入要点 | 求解结果 |
| --- | --- | --- |
| 可行示例（开箱即算） | 两 AP 全天可用；A：ch1→ch6 监听 3s；B：ch11→ch36 监听 4s；共同窗口 `[4,18]`；雷达 ch6 第 **20s** 告警 | 穷举 132 个开始组合、72 套可行；选定 **A 先**：A 监听 `4–6s`、**7s 切换**；B 监听 `7–10s`、**11s 切换**。实际发射：A `ch1[0–3]`、`ch6[7–19]`（20s 起被雷达截断）；B `ch11[0–6]`、`ch36[11–60]`。窗口末 18s 两台均在目标信道可发射 |
| 告警冲突示例（预期无解） | A 目标 ch6、监听 **10s**；雷达 ch6 第 **5s** 起封禁；窗口 `[0,60]` | 2601 组合 **0 可行**。首要原因：A 最早监听块 `0–9s` 必然在第 5s 后撞上 ch6 封禁；另有「窗口末 60s ch6 仍封禁」及组合级兜底/重叠统计 |

另外，测试与自测覆盖了「雷达卡在兜底 AP 原信道、靠调整监听顺序化解」
（`tests/test_channel.py::test_ordering_can_rescue_radar_on_channel_abandoned_before_alert`）
与「两 AP 可用时段互斥导致窗口末无法同时发射」等边界。

### 换信道调度语义（实现口径）

- 时间网格与扫码引擎一致：整数秒 `t∈[0,60]`，时间线 61 行；AP 可用时段为
  闭区间 `[start,end]`（支持每 AP 多区间，表单卡片目前每 AP 一个）。
- AP 从 `s` 起连续监听 `L` 秒，占用行 `s..s+L-1`；**切换时刻 `c=s+L`**，
  `c` 秒起在目标信道发射。共同窗口 `[w0,w1]` 内完成的几何条件为
  `s≥w0` 且 `c≤w1`（即 `L≤w1-w0`）；窗口末 `t=w1` 两台都须已切换、
  设备可用且目标信道未被雷达封禁。
- 硬约束：① 两监听块互不重叠；② 一台每个监听秒，另一台必须**实际发射**
  （发射态 + 该秒设备可用 + 发射信道未被雷达封禁）；③ 监听秒全部落在本 AP
  可用时段；④ 雷达信道 `rch` 自 `a`（含）至 60 禁止任何监听/发射；
  ⑤ 窗口末目标信道就绪。
- 求解器 `channelengine.solve_channel()` 穷举两台全部候选开始秒
  （每台至多 61 个、含两种顺序，最多 61×61=3721 组），逐秒校验；
  确定性选优键 `(max(cA,cB), max(sA,sB), 监听先后偏好 A 先, sA, sB)`，
  即切换完成最早、安排尽量靠前、并列时 A 先。穷举即完备搜索；
  `tests/test_channel.py` 用独立暴力 oracle 在 200 组随机小配置上对拍可行判定。

## 调度语义（实现口径）

- 演练时长固定 60 秒，时间为整数秒时刻 `t∈[0,60]`；时间线逐秒成行（61 行）。
- AP 可用时段为闭区间 `[start,end]`，支持每个 AP 多个区间（API/引擎支持，
  页面表单目前每 AP 一个时段）。
- 接入序列从 `s` 开始：扫描 `scan_sec` 秒 → 紧接着关联 `assoc_sec` 秒，
  完成时刻 `c=s+scan_sec+assoc_sec`；**仅当目标 AP 在 `c` 可用才接通**，
  最早 `c` 秒可发单；整个接入期间暂停发单。
- 已连接 AP 在 `t` 可用时，每秒至多发一笔；只发队列中按
  `(扫码时刻, 输入序号)` 最早、且 `deadline ≥ t` 的记录；逾期记录不补发。
- 优化目标向量按字典序最大化：
  `(按时送达数, −接入序列数, −接入总秒数, −送达时刻之和)`，
  即先最大化按时笔数，并列时少换点、少占用、早送达。
- 求解器是带记忆化的时间步 DP，状态为 `(当前秒 t, 连接 AP 或 None, 待发队列元组)`；
  测试中用独立的无记忆暴力 DFS 对 250 组随机小规模配置对拍，结果一致。

## HTTP API

所有请求/响应均为 JSON，错误返回 HTTP 400/500 与 `{"ok":false,"error":"..."}`。

### `GET /api/health`
健康检查。

### `GET /api/defaults`
返回内置示例配置 `{"ok":true,"config":{...}}`。

### `POST /api/plan`
请求体就是配置对象：

```json
{
  "scan_sec": 2,
  "assoc_sec": 3,
  "initial_ap": "ap1",
  "aps": [
    {"id": "ap1", "name": "冷库门内侧 AP-A", "start": 0, "end": 12},
    {"id": "ap2", "name": "冷库门外侧 AP-B", "start": 14, "end": 60}
  ],
  "records": [
    {"id": "R1", "scan_time": 0, "deadline": 4}
  ]
}
```

响应包含：`joins`（最优接入序列）、`rows`（61 行逐秒时间线）、
`delivered`、`overdue`、`associations`（可点选关联清单）、`stats`、`search`
（DP 状态数与最优目标值）以及归一化后的 `config`。

### `POST /api/reschedule`

```json
{
  "config": { "...": "与 /api/plan 相同的配置" },
  "joins": [ { "id": "J1", "start": 12, "target": "ap2" } ],
  "assoc_id": "J1"
}
```

服务端先对 `joins` 做确定性仿真，定位 `assoc_id` 对应关联块的开始秒 `f`
（失败时刻），保留所有 `delivered_at < f` 的记录，再从 `f`、断线状态用 DP
重排余下记录，返回合并后的 `rows/delivered/overdue/joins/stats` 与
`failure`、`preserved`。该接口无状态，可对任意当前 `joins` 调用。

### `GET /api/channel-defaults`

返回换信道演练的内置可行示例 `config` 与告警冲突（无解）示例 `conflict`
`{"ok":true,"config":{...},"conflict":{...}}`；`GET /api/channel/defaults` 为别名。

### `POST /api/channel-plan`

请求体为换信道配置（字段命名兼容 `current_channel/cur_channel/cur`、
`target_channel/tgt_channel/target`、`listen_sec/listen_duration/listen`、
`window/change_window/common_window`、`radar` 或扁平 `radar_channel/radar_at`）：

```json
{
  "window": {"start": 4, "end": 18},
  "radar": {"channel": 6, "at": 20},
  "aps": [
    {"id": "ap1", "name": "冷库门内侧 AP-A", "start": 0, "end": 60,
     "current_channel": 1, "target_channel": 6, "listen_sec": 3},
    {"id": "ap2", "name": "冷库门外侧 AP-B", "start": 0, "end": 60,
     "current_channel": 11, "target_channel": 36, "listen_sec": 4}
  ]
}
```

合法输入返回 HTTP 200：可行时 `{"ok":true,"feasible":true,"plan":{...},
"checks":[...],"tx_windows":{"ap1":[[0,3],[7,19]],...},"search":{...},"config":{...}}`，
其中 `plan.aps[]` 含 `listen_start/listen_end/switch_at/tx_periods`，
`plan.timeline` 为 61 行逐秒双 AP 状态；**无解不是错误**，返回
`{"ok":true,"feasible":false,"reason":"首要原因","reasons":[...],"plan":null,
"search":{"candidate_pairs":2601,"feasible_pairs":0}}`。
输入不合法返回 HTTP 400 与 `{"ok":false,"error":"..."}`。
别名路径 `POST /api/channel/plan` 行为相同。`tx_windows` 可直接作为
`POST /api/plan` 配置中对应 AP 的 `windows` 多区间重跑扫码初排（页面按钮即此链路）。

## 测试与自测

```bash
# 单元/API 测试（55 项，含 250 组扫码 DP↔暴力对拍、200 组换信道穷举↔独立 oracle 对拍）
pip install pytest
python -m pytest tests/ -q

# 网页全链路自测（进程内 test client，67 项断言：扫码 34 + 换信道 33）
python scripts/selftest_web.py --inproc

# 对正在运行的服务做 HTTP 黑盒自测（67 项断言）
python app.py &
python scripts/selftest_web.py --base http://127.0.0.1:5000

# 真实 DOM 点击自测（需要 jsdom；扫码流程 24 项断言，会点击时间线关联按钮）
npm install jsdom@24            # 或把 jsdom 装到 /tmp/jsdomtest（脚本有回退路径）
node scripts/web_click_selftest.mjs --base http://127.0.0.1:5000

# 换信道模式真实 DOM 点击自测（42 项断言：页签切换、可行安排渲染、
# 发射时段回填扫码、告警冲突无解、配置保留、表单校验、无脚本异常）
node scripts/web_channel_click_selftest.mjs --base http://127.0.0.1:5000
```

## 目录结构

```
.
├── app.py                     # Flask 路由与应用工厂（扫码 + 换信道 API、/channel 直达页）
├── simengine.py               # 扫码配置校验、DP 优化、逐秒仿真、失败续排
├── channelengine.py           # 换信道配置校验、穷举合规安排、逐秒评估、无解诊断
├── templates/index.html       # 演练页（Jinja + 注入两份示例配置；双模式页签）
├── static/css/styles.css      # 样式（响应式，含换信道甘特/卡片/无解样式）
├── static/js/app.js           # 扫码表单、渲染、点击失败续排、发射时段回填入口
├── static/js/channel.js       # 页签切换、换信道表单/求解/渲染、回填扫码交互
├── tests/                     # pytest：扫码引擎/API、换信道引擎（含 oracle 对拍）/API
├── scripts/selftest_web.py    # HTTP/进程内网页自测（67 项，含换信道全链路）
├── scripts/web_click_selftest.mjs        # jsdom 扫码真实点击自测（24 项）
├── scripts/web_channel_click_selftest.mjs # jsdom 换信道真实点击自测（42 项）
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
└── .dockerignore
```
