# 交付说明：冷库门 Wi-Fi 演练台（扫码逾期 + 两台 AP 换信道协调）

> 本次任务：冷库两台 AP 换信道前，值班员要确认「一台停发监听时，另一台还能发射」。
> 演练页沿用 AP 可用时段，填写每台当前信道、目标信道、监听时长，设置共同变更窗口，
> 录入雷达告警信道与发生秒；告警信道自该秒起禁止监听和发射至演练结束；监听和切换
> 都须在窗口内完成；每台 AP 设备可用时停发、连续监听目标信道，另一台在此期间须
> 一直发射；监听结束即切换，窗口末两台都须能在目标信道发射。网页给出一套合规安排，
> 列出监听时段、切换时刻和实际发射时段，可用这些发射时段重跑扫码初排；无解时说明
> 原因并保留原配置；沿用 Docker Compose 启动；交付前核对改动，实测「能切换」与
> 「因告警排不出」两类情况，写清实现内容、实测结果与未完成项。

本次交付在第一阶段「扫码逾期演练台」（`simengine.py` + 扫码页）基础上**新增第二个
演练模式「两台 AP 换信道协调」**，原有扫码功能、接口与自测全部保留并复跑通过。

## 一、实现内容

### 1. 新调度引擎 `channelengine.py`（纯 Python，仅复用 `simengine.ConfigError/HORIZON`）

- **配置归一化与校验** `normalize_channel_config()`：两个 AP；信道号整数 `1..200`
  （覆盖 2.4G/5G 常见信道的演练编号口径）；监听时长 `1..60s`；共同窗口起止
  `0..60` 且起≤止；雷达 `{channel, at}`（信道 1..200、发生秒 0..60），
  `radar=null`/`{enabled:false}`/空对象视为无告警；AP 可用时段兼容
  `windows` 多区间与 `start/end` 闭区间（与扫码页两张卡片同源）。
  字段命名做了别名兼容（`current_channel/cur_channel/cur`、
  `target_channel/tgt_channel/target`、`listen_sec/listen_duration/listen`、
  `window/change_window/common_window`、扁平 `radar_channel/radar_at` 等），
  非法输入抛 `ConfigError` → API 400 中文错误。
- **时间语义（与 `simengine` 同一套整数秒口径）**：演练 `t∈[0,60]`、时间线 61 行；
  AP 从 `s` 起连续监听 `L` 秒，占用行 `s..s+L-1`；**监听结束即切换，切换时刻
  `c=s+L`**，`c` 秒起在目标信道发射。窗口几何条件 `s≥w0` 且 `c≤w1`
  （即 `L≤w1-w0`）；窗口末 `t=w1` 两台均须已切换、设备可用、目标信道未被雷达封禁。
- **逐秒评估** `evaluate()`：产出 61 行双 AP 状态（`listen/tx`、信道、是否可用、
  是否被雷达封禁、`tx` 实际发射布尔）；把连续实际发射秒合并为**实际发射时段**
  闭区间（标注 `current/target/same/other` 阶段，已扣除不可用与雷达封禁秒）与
  `tx_windows {ap_id: [[start,end],...]}`；逐条记录违规（窗口越界、监听不可用、
  监听撞雷达、监听块重叠、兜底 AP 不可用/撞雷达/未发射、窗口末未就绪）。
- **穷举求解** `solve_channel()`：两台候选开始秒各自只来自窗口几何范围
  （每台至多 61 个），枚举全部 `(s_ap1,s_ap2)` 组合（自动包含 A 先/B 先两种
  顺序，最多 61×61=3721 组），逐秒校验全部硬约束——**穷举即完备搜索，不漏解**。
  合规组合按确定性键选一套：
  `(max(cA,cB) 切换完成最早, max(sA,sB) 最晚开始最早, 监听先后偏好 AP-A 先, sA, sB)`。
- **无解诊断**：`static_diagnostics()` 给出与组合无关的确定性阻断
  （窗口容量不足、可用时段内放不下完整监听块、雷达目标信道的最早监听必撞封禁、
  窗口末 AP 不可用/目标信道仍封禁）；`_aggregate_pair_causes()` 对全部组合的
  违规按「原因类型」统计被否决组合数并附实例（重叠、兜底不可用、兜底撞雷达等）；
  响应含首要原因 `reason` 与 `reasons[]`、候选/可行组合数。无解是合法计算结果，
  API 返回 **HTTP 200 + `feasible:false`**（仅输入非法才 400）。
- **核对清单** `_build_checks()`：对所选安排生成 5 项页面核对（窗口内完成、
  设备可用时监听、互相兜底全程发射、雷达禁令遵守、窗口末目标信道就绪）。
- 内置两套示例：`DEFAULT_CHANNEL_CONFIG`（可行，含 20s 雷达塑造的截断）与
  `CHANNEL_CONFLICT_CONFIG`（雷达 ch6@5 + 10s 监听，预期无解）。

### 2. Flask 服务 `app.py`

- `GET /` 渲染演练页，向模板注入 `default_config`（扫码示例）、
  `channel_default`（可行示例）、`channel_conflict`（无解示例）三份 JSON。
- 新增 `GET /channel`：换信道模式直达页（同一模板，前端按路径自动切页签）。
- 新增 `GET /api/channel-defaults`（及别名 `/api/channel/defaults`）。
- 新增 `POST /api/channel-plan`（及别名 `POST /api/channel/plan`）：
  配置 → `plan_channel()`；`ConfigError` → 400，未预期异常 → 500 并记日志；
  沿用 `app.json.ensure_ascii=False`。
- 既有 `/api/plan`、`/api/reschedule`、`/api/defaults`、`/api/health` 行为不变。

### 3. 前端（原生 HTML/CSS/JS，无构建、无 CDN）

- `templates/index.html` 重构为**双页签单页**：顶部「① 扫码初排 · 关联失败续排 /
  ② 两台 AP 换信道协调」页签；左列为**共用 AP 面板**（两张 AP 卡片在原名称、
  可用起止、初始 AP 单选基础上，每张新增「当前信道 → 目标信道 / 监听时长」三输入），
  其下是扫码表单与换信道表单；右列为扫码结果区（原全部元素与 id 原样保留）与
  新增换信道结果区。所有旧控件 id（`configForm/scanSec/assocSec/recordRows/
  planBtn/errorBox/modeBadge/stat*/gantt/timelineList/overdueBody/deliveredBody` 等）
  与注入脚本 `default-config` 均保留。
- `static/js/channel.js`（新增，约 600 行）：页签切换（首次进入换信道页自动载入
  可行示例并求解；`/channel` 与 `?mode=channel/?tab=channel` 深链自动进入）；
  表单收集与前后端双重校验（标红 + 中文错误，雷达开关联动输入禁用）；
  结果渲染——4 张摘要卡、5 项 ✓/✕ 核对清单、换信道 60s 协同甘特
  （共同窗口蓝框、雷达红斜纹封禁区与「雷达」竖线、AP 可用虚线带、紫色斜纹监听块、
  青=原信道/绿=目标信道实际发射块、黑色 ⇄ 切换标记、泳道标签与 5s 刻度/图例）、
  两张 AP 安排卡（信道流向、监听时段、切换时刻、可用时段、实际发射时段表含秒数与阶段）、
  61 行逐秒协同表（双 AP 状态芯片 + 中文协同说明）、底部「用这套实际发射时段重跑
  扫码初排」按钮；无解时渲染红色原因卡（首要原因 + 编号原因列表 + 调整建议 +
  「重新载入冲突示例」），**不触碰表单输入**。所有用户/服务端文本经 `escapeHtml`。
- `static/js/app.js` 增量新增 `runPlanWithConfig(config, note)` 与扫码结果区
  `#applyInfoBanner` 信息条；`runPlan()` 手动提交时清除该信息条。回填按钮流程：
  `channel.js` 读取扫码表单（耗时/10 笔记录/初始 AP）→ 用响应 `tx_windows`
  替换两台 AP 的 `aps[].windows`（多区间）→ 切回扫码页签 → 调 `/api/plan` →
  复用既有 `renderAll` 渲染并显示来源区间说明；此后点关联失败续排使用的
  `lastConfig` 就是带发射时段的配置。
- `static/css/styles.css` 追加约 400 行：页签、左右列 sticky 布局、信道行、
  雷达开关、信息条、换信道摘要/清单/甘特/卡片/表格/无解卡/按钮，以及
  900px/720px 响应式规则；原有样式与响应式断点保留。
- 新增 `scripts/web_channel_click_selftest.mjs`（jsdom 真实点击，42 项断言）。

### 4. 容器化（沿用 Docker Compose）

- `docker-compose.yml` 未改：服务 `coldstore-wifi-drill`、`5000:5000`、
  gunicorn + healthcheck、`restart: unless-stopped`、`TZ=Asia/Shanghai`。
- `Dockerfile` 仅把拷贝行改为 `COPY simengine.py channelengine.py app.py ./`
  （新模块为纯标准库，`requirements.txt` 不变：Flask、gunicorn）。
  `.dockerignore` 已忽略 `tests/ scripts/ *.md` 等，不影响镜像。

### 5. 测试与自测

- `tests/test_channel.py`（新增 23 个收集项）：可行示例确定签名、独立逐秒校验器
  复核所选安排、冲突示例雷达无解签名、无雷达紧凑打包、**调整监听顺序化解雷达
  卡兜底信道**、雷达早告警使监听不可能、窗口短于监听、双长监听重叠、
  可用时段错开迫使监听进入重叠区、窗口末超出 AP 可用导致无解、9 类非法输入、
  字段别名、确定性、**200 组随机小配置上引擎可行判定与独立无记忆暴力 oracle
  完全一致**。
- `tests/test_channel_api.py`（新增 8 项）：首页新控件/旧控件共存与共用 AP
  卡片数量、`/api/channel-defaults` 与别名、可行端点契约、冲突端点 200+
  `feasible:false`、400 校验、`/api/channel/plan` 别名、`/channel` 直达页、
  **`tx_windows` 回填 `/api/plan` 链路（10 笔全按时）**。
- `scripts/selftest_web.py` 在原 34 项扫码断言后新增 33 项换信道断言
  （首页标记、默认示例、可行签名与逐秒兜底复核、132/72 搜索数、回填重跑、
  冲突原因关键词与稳定性、400、别名），进程内与 HTTP 黑盒两种模式均跑通，
  现共 **67/67**。
- `scripts/web_channel_click_selftest.mjs`（新增，**42/42**）：真实 jsdom 加载
  最终页面与两份 JS，覆盖页签切换、自动求解、DOM 签名（含甘特块定位百分比、
  t=7 协同行）、回填请求体多区间与 on_time=10、信息条、返回页签结果保留、
  冲突示例无解卡与表单值保留、非法监听时长校验、无未捕获脚本异常。
- 第一阶段测试全部保留：`tests/test_engine.py` 16 项（含 250 组 DP↔暴力对拍、
  默认叙事/续排签名）、`tests/test_api.py` 8 项、`scripts/web_click_selftest.mjs`
  24 项，本次复跑均通过。

## 二、两个规定场景的实际推演结论（页面开箱可复现）

### 场景 A：能切换 —— 「载入可行示例」/ 首次进入换信道页自动计算

配置：两 AP 可用 `[0,60]`；A（ap1）ch1→**ch6**、监听 3s；B（ap2）ch11→**ch36**、
监听 4s；共同窗口 `[4,18]`；雷达 ch6 第 **20s** 告警。

求解器枚举 **132** 个窗口内组合（A 起点 4..15 共 12 × B 起点 4..14 共 11），
其中 **72** 套合规；按选优键选定：

| AP | 监听时段 | 切换时刻 | 期间兜底关系 | 实际发射时段 |
| --- | --- | --- | --- | --- |
| AP-A | **4–6s**（连续 3s，停发监听 ch6） | **7s** | 监听的 4–6s 由 AP-B 在 ch11 每秒发射兜底 | `ch1 [0–3s]`（原信道）；`ch6 [7–19s]`（目标信道，第 20s 雷达封禁截断） |
| AP-B | **7–10s**（连续 4s，停发监听 ch36） | **11s** | 监听的 7–10s 由 AP-A 在 ch6 每秒发射兜底 | `ch11 [0–6s]`（原信道）；`ch36 [11–60s]`（目标信道） |

窗口末 `t=18`：A 在 ch6（18<雷达发生 20，未封禁、设备可用）、B 在 ch36，
两台均能在目标信道发射 ✓；5 项核对全 ✓；61 行协同表逐秒可查。
点「用实际发射时段重跑扫码初排」后，扫码 DP 采用
`ap1=[[0,3],[7,19]]、ap2=[[0,6],[11,60]]`，对内置 10 笔记录求得 **10/10 按时**
（原默认单时段配置下为 9/10；发射时段改变了可用结构，DP 给出当前输入最优）。

### 场景 B：因告警排不出 —— 「载入告警冲突示例（预期无解）」

配置：A 目标 ch6、监听 **10s**；B ch11→ch36、监听 10s；窗口 `[0,60]`；
雷达 ch6 第 **5s** 起封禁。

穷举 **2601** 组合，**0** 套可行。页面与 API 返回的原因（节选）：

1. 首要原因：雷达 ch6 自第 5s 起封禁至演练结束；A 的目标信道正是 ch6，
   其监听最早第 0s 开始、连续 10s（最早监听块 `0–9s`、切换最早 10s），
   **必然有监听秒落入封禁区间**；
2. 窗口末第 60s 要求 A 在目标 ch6 发射，但该信道 `60≥5` 仍在封禁期；
3. 组合级归因：2601 组合中 1275 个存在兜底发射撞雷达、879 个存在两台监听重叠
   （计数为「被该原因否决的不同组合数」，附实例）。

页面显示红色无解卡与全部原因，表单中 A 监听时长=10、窗口 0–60、雷达 ch6@5
原样保留（jsdom 断言逐项核对），调整参数即可重算。

## 三、实测结果（本环境实际执行）

环境：Linux 容器（uid 1001，无 root/sudo，无 Docker）；系统 Python 3.11.2
（无 pip/ensurepip，本次经 `get-pip.py` 引导 pip 26.3 到 `/tmp/home`，
以 `HOME=/tmp/home --break-system-packages` 安装 Flask 3.1.3、pytest 9.2.0、
gunicorn 23.0.0）；Node v22.23.4 + npm 10.9.9；jsdom 24 装于 `/tmp/jsdomtest`
（以可写 `HOME=/tmp/home` 安装）。所有命令在 `/workspace` 下执行。

| 验证 | 命令 | 结果 |
| --- | --- | --- |
| 全量单元/API 测试 | `HOME=/tmp/home python3 -m pytest tests/ -q` | **55 passed**（test_engine 16 含 250 组 DP↔暴力；test_api 8；test_channel 23 含 200 组换信道 oracle 对拍；test_channel_api 8） |
| Python 字节码编译 | `python3 -m py_compile app.py channelengine.py simengine.py scripts/selftest_web.py` | 通过 |
| JS 语法检查 | `node --check static/js/app.js static/js/channel.js scripts/web_channel_click_selftest.mjs` | 通过 |
| 网页自测（进程内） | `python scripts/selftest_web.py --inproc` | **67/67 PASS**，退出码 0 |
| 真实 Flask 服务 HTTP 黑盒 | 后台 `python app.py`（:5000，最终代码）后 `python scripts/selftest_web.py --base http://127.0.0.1:5000` | **67/67 PASS**，退出码 0 |
| 扫码真实 DOM 点击（回归） | `node scripts/web_click_selftest.mjs --base http://127.0.0.1:5000` | **24/24 PASS**，覆盖自动初排 9 笔、点 J1 续排 8 笔、重置、表单校验、无脚本异常 |
| 换信道真实 DOM 点击 | `node scripts/web_channel_click_selftest.mjs --base http://127.0.0.1:5000` | **42/42 PASS**，含两规定场景与回填链路 |
| 容器同款 WSGI 入口 | `gunicorn --bind 127.0.0.1:5002 --workers 2 --timeout 30 app:app`（gunicorn 23.0.0，与 Dockerfile CMD 同构） | `/api/health` 200；`/channel` 200；对其跑 `selftest_web.py --base ...:5002` **67/67**；`web_channel_click_selftest.mjs --base ...:5002` **42/42**；`POST /api/channel-plan` 可行/冲突均正确 |
| 静态契约 | HTTP 自测与 mjs 加载 | `/`、`/static/js/app.js`、`/static/js/channel.js`（200，约 25KB）、`/static/css/styles.css` 均 200；首页含全部新控件与接口标记 |
| 改动核对 | `git status`/文件清单/`wc -l`/grep 结构核对 | 新增 `channelengine.py`、`static/js/channel.js`、`tests/test_channel.py`、`tests/test_channel_api.py`、`scripts/web_channel_click_selftest.mjs`；修改 `app.py`、`templates/index.html`、`static/js/app.js`、`static/css/styles.css`、`Dockerfile`、`scripts/selftest_web.py`、`README.md`、`DELIVERY.md`；`simengine.py`、`docker-compose.yml`、`requirements.txt` 未改 |

实测中发现并修正的问题：① 无解诊断最初把违规记录条数误报为「组合数」，已改为
按候选组合去重计数；② 新 DOM 自测首跑暴露扫码结果区缺少 `id="scanResultPanel"`
（页签 `aria-controls` 引用），已补；③ 三个测试期望与最终语义对齐
（紧凑 B 先安排下 B 在 t=0 即监听、无 ch11 发射秒；窗口容量文案；
把「窗口末超出 AP 可用」的错误示例改为正确的重叠区编排断言）。

## 四、Docker Compose 情况（如实说明）

- `docker-compose.yml` 与 `Dockerfile` 按既有生产习惯保留（gunicorn 2 worker、
  健康检查、`5000:5000`、`restart: unless-stopped`、`TZ=Asia/Shanghai`），
  并已把新模块加入镜像拷贝清单；在装有 Docker 的机器上执行
  `docker compose up --build` 即可在 <http://localhost:5000> 使用，
  换信道页签或 <http://localhost:5000/channel> 可见新功能。
- **本沙箱仍无 Docker**：`docker`/`docker compose` 命令不存在，
  无 `/var/run/docker.sock`、无 dockerd（本次再次确认），因此**未实际执行
  `docker compose up --build` 与镜像构建**。等价验证：Dockerfile 的启动命令
  `gunicorn ... app:app` 已用 `requirements.txt` 版本范围内的 gunicorn 23.0.0
  实际启动（2 worker），并在该进程上跑完全部 67 项 HTTP 自测与 42 项换信道
  DOM 自测；应用仅依赖 Flask（实测 3.1.3）与标准库，新引擎不引入任何第三方
  包，镜像内 `pip install` 走 PyPI。唯一未端到端执行的是 `python:3.12-slim`
  内的镜像构建本身（本地验证用系统 Python 3.11），建议目标机器首次
  `docker compose up --build` 时观察一次构建日志。

## 五、未完成项 / 已知边界

1. **未实际跑 Docker Compose 构建/启动**（环境无 Docker 守护进程）；
   compose/Dockerfile 未经真实镜像构建验证，gunicorn 同构入口已完整验证。
2. **未做真实浏览器截图走查**：本环境无 Chromium/Playwright（上一阶段临时
   安装的浏览器随 `/tmp` 清理已不存在）；改用 jsdom 真实加载页面与脚本的
   66 项 DOM 断言（扫码 24 + 换信道 42）覆盖交互与渲染，CSS 经语法检查与
   结构核对，但未做像素级视觉回归；无头环境中文字体问题不影响真实浏览器。
3. 模型为教学/演练口径的离散秒抽象：信道号是 1–200 的演练编号，未建模真实
   Wi-Fi 信道/DFS 雷达检测的物理细节、信道切换耗时（按需求「监听结束即切换」
   视为时刻 `c=s+L` 瞬时完成）、亚秒边界与重传；雷达封禁按整数秒「含发生秒」
   生效至 `t=60`。
4. 页面上每个 AP 仍只提供**一个**可用时段表单输入（引擎与 API 已支持每 AP
   多区间）。回填链路直接把实际发射多区间写入 `/api/plan` 请求并在扫码甘特/
   结果配置中生效（实测 10/10）；但共享 AP 卡片的起止输入显示的是换信道
   示例载入时的单区间值，若随后手动点「生成最优初排」，会以表单单区间重新
   计算（蓝色信息条仅描述上一次回填运行）。如需多区间表单 UI 可再加动态区间行。
5. 换信道求解的目标是「一套合规安排 + 确定性紧凑选优」（完成最早/靠前/A 先），
   不像扫码 DP 那样带送达笔数多目标；它回答的是「是否存在合规协同」并给出
   可执行排程，不优化信道吞吐或监听质量。
6. 按协作约定**未执行 git commit**；工作区保持交付状态（任务开始时即存在
   索引中基线文件标记为删除、同名文件为未跟踪的归档状态，本次未改动 git
   索引），等待确认后再提交。

## 六、复现命令（在 /workspace 下）

```bash
# 测试（55 项，含两组随机对拍）
HOME=/tmp/home python3 -m pytest tests/ -q

# 网页自测（进程内 67 项；或先启动服务再 --base）
HOME=/tmp/home python3 scripts/selftest_web.py --inproc
HOME=/tmp/home python3 app.py &
HOME=/tmp/home python3 scripts/selftest_web.py --base http://127.0.0.1:5000

# 真实 DOM 自测（jsdom 装在 /tmp/jsdomtest 时自动回退）
node scripts/web_click_selftest.mjs --base http://127.0.0.1:5000
node scripts/web_channel_click_selftest.mjs --base http://127.0.0.1:5000

# 容器交付（在有 Docker 的机器上）
docker compose up --build        # http://localhost:5000 ，换信道页签或 /channel
```

## 附录：第一阶段扫码演练功能的保留情况

第一阶段交付的「扫码逾期演练台」本次**零删除、零语义改动**：`simengine.py`
未修改；`app.py` 仅新增路由与模板上下文；`index.html` 保留全部原控件与结果
结构（AP 卡片从扫码表单移入共用面板，id/类与取值逻辑不变）；`app.js` 仅新增
两个函数与信息条。原默认示例叙事（初排 9/10、R8 逾期、J1=12s 开始/14–16
关联/17 接通；点 J1@14 续排后 8/10、逾期 R8/R9、RS1 14→19）由
`tests/test_engine.py`、`tests/test_api.py`、`selftest_web.py` 前 34 项与
`web_click_selftest.mjs` 24 项持续锁定，本次复跑全部通过。扫码模式的完整
使用说明、调度语义与 API 见 `README.md` 前半部分。
