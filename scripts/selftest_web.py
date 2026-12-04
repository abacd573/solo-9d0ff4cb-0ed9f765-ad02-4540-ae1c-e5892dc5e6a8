#!/usr/bin/env python3
"""网页自测脚本：按浏览器真实调用顺序验证扫码初排/失败续排与换信道协调。

两种运行方式：
  1) 对已启动的服务做黑盒 HTTP 自测（默认）：
       python scripts/selftest_web.py --base http://127.0.0.1:5000
     （服务可用 `python app.py` 或 `docker compose up --build` 启动）
  2) 进程内 Flask test client 自测（无需端口）：
       python scripts/selftest_web.py --inproc

脚本会：抓取首页与静态资源 → 取 /api/defaults → POST /api/plan 生成初排 →
取第一个关联 → POST /api/reschedule 模拟点击失败续排 → 核对关键语义与数据；
随后验证换信道模式：首页控件、/api/channel-defaults、可行示例签名、
雷达冲突无解原因、发射时段回填重跑 /api/plan、校验与别名路由。
退出码 0 表示全部断言通过。
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" —— {detail}" if detail else ""))


class HttpBrowser:
    def __init__(self, base: str):
        self.base = base.rstrip("/")

    def get(self, path: str) -> tuple[int, str]:
        with urllib.request.urlopen(f"{self.base}{path}", timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8")

    def post_json(self, path: str, payload: dict) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:  # type: ignore[attr-defined]
            return exc.code, json.loads(exc.read().decode("utf-8"))


class InprocBrowser:
    def __init__(self):
        from app import create_app

        self.client = create_app().test_client()

    def get(self, path: str) -> tuple[int, str]:
        resp = self.client.get(path)
        return resp.status_code, resp.get_data(as_text=True)

    def post_json(self, path: str, payload: dict) -> tuple[int, dict]:
        resp = self.client.post(path, json=payload)
        return resp.status_code, resp.get_json()


def run(browser) -> int:
    print("=" * 72)
    print("冷库门 Wi-Fi 演练页 · 网页自测（扫码初排 + 失败续排 + 换信道协调）")
    print("=" * 72)

    # 1. 首页与静态资源
    status, html = browser.get("/")
    check("GET / 返回 200", status == 200, f"status={status}")
    for marker in ['id="configForm"', 'id="recordRows"', 'id="timelineList"',
                   'id="gantt"', 'id="planBtn"', 'id="failureBanner"',
                   "/api/plan", "/api/reschedule"]:
        check(f"首页包含控件/接口标记 {marker!r}", marker in html)
    check("首页注入了示例配置 JSON", 'id="default-config"' in html and "冷库门外侧 AP-B" in html)

    for asset in ["/static/js/app.js", "/static/css/styles.css"]:
        st, body = browser.get(asset)
        check(f"静态资源 {asset} 可访问", st == 200 and len(body) > 500, f"{len(body)} bytes")
    st, js = browser.get("/static/js/app.js")
    check("前端包含关联点击委托与续排调用",
          "data-assoc-id" in js and "/api/reschedule" in js and "simulateFailure" in js)

    # 2. 默认配置
    st, body = browser.get("/api/defaults")
    defaults = json.loads(body) if isinstance(body, str) else body
    cfg = defaults["config"]
    check("GET /api/defaults 两个 AP + 10 笔记录",
          defaults["ok"] and len(cfg["aps"]) == 2 and len(cfg["records"]) == 10)

    # 3. 初排（等价于页面加载后自动点击“生成最优初排”）
    st, plan = browser.post_json("/api/plan", cfg)
    check("POST /api/plan 返回 200 且 ok", st == 200 and plan.get("ok") is True, f"status={st}")
    if not plan.get("ok"):
        print("初排失败：", plan)
        return _summary()

    s = plan["stats"]
    print("\n— 初排统计 —")
    print(json.dumps(s, ensure_ascii=False))
    check("初排按时 9 笔", s["on_time"] == 9, f"on_time={s['on_time']}")
    check("初排逾期 1 笔且为 R8",
          s["overdue_count"] == 1 and [o["id"] for o in plan["overdue"]] == ["R8"],
          str([o["id"] for o in plan["overdue"]]))
    check("初排时间线 61 行（0..60s）", len(plan["rows"]) == 61)
    check("初排含 1 个可点选关联 J1（assoc_start=14）",
          len(plan["associations"]) == 1 and plan["associations"][0]["assoc_id"] == "J1"
          and plan["associations"][0]["t"] == 14,
          str(plan["associations"]))
    j1 = plan["joins"][0]
    check("J1 为 12s 开始扫描、14s 开始关联、17s 接通 AP-B",
          (j1["start"], j1["assoc_start"], j1["end"], j1["target"]) == (12, 14, 17, "ap2"),
          str({k: j1[k] for k in ("start", "assoc_start", "end", "target")}))
    delivered_at = {d["id"]: d["delivered_at"] for d in plan["delivered"]}
    check("初排关键送达时刻符合预期",
          delivered_at == {"R1": 0, "R2": 1, "R3": 2, "R4": 4, "R5": 6, "R6": 9,
                           "R7": 11, "R9": 17, "R10": 18},
          str(delivered_at))

    # 时间线中确实存在可点击的关联行数据
    assoc_rows = [r for r in plan["rows"] if r.get("assoc_id") == "J1"]
    check("时间线有 3 行 J1 关联段（t=14,15,16）",
          [r["t"] for r in assoc_rows] == [14, 15, 16], str([r["t"] for r in assoc_rows]))

    # 4. 模拟在时间线上点选 J1 关联（浏览器点击 → POST /api/reschedule）
    assoc_id = plan["associations"][0]["assoc_id"]
    st, rs = browser.post_json("/api/reschedule", {
        "config": cfg,
        "joins": plan["joins"],
        "assoc_id": assoc_id,
    })
    check("POST /api/reschedule 返回 200 且 ok", st == 200 and rs.get("ok") is True, f"status={st}")
    if not rs.get("ok"):
        print("续排失败：", rs)
        return _summary()

    print("\n— 失败续排统计 —")
    print(json.dumps(rs["stats"], ensure_ascii=False))
    print("失败事件：", rs["failure"]["message"])
    print("保留送达：", [(d["id"], d["delivered_at"]) for d in rs["preserved"]])
    print("最终逾期：", [(o["id"], o["scan_time"], o["deadline"]) for o in rs["overdue"]])

    check("失败时刻为第 14s", rs["failure"]["t"] == 14)
    check("保留 7 笔已送达（R1..R7）",
          [d["id"] for d in rs["preserved"]] == ["R1", "R2", "R3", "R4", "R5", "R6", "R7"])
    initial_at = {d["id"]: d["delivered_at"] for d in plan["delivered"]}
    check("保留记录的送达时刻与初排一致",
          all(d["delivered_at"] == initial_at[d["id"]] for d in rs["preserved"]))
    check("续排后按时 8 笔", rs["stats"]["on_time"] == 8, f"on_time={rs['stats']['on_time']}")
    check("续排后逾期 2 笔（R8、R9）",
          [o["id"] for o in rs["overdue"]] == ["R8", "R9"],
          str([o["id"] for o in rs["overdue"]]))
    check("合并时间线仍为 61 行且 t=14 带失败标记",
          len(rs["rows"]) == 61 and any(r["t"] == 14 and r["failure"] for r in rs["rows"]))
    check("前缀 t<14 与初排完全一致",
          all(a["action"] == b["action"] and a["kind"] == b["kind"]
              for a, b in zip(plan["rows"][:14], rs["rows"][:14])))
    check("续排产生新接入序列 RS1（14s 开始，19s 完成）",
          any(j["id"] == "RS1" and (j["start"], j["end"]) == (14, 19) for j in rs["joins"]))
    final_at = {d["id"]: d["delivered_at"] for d in rs["delivered"]}
    check("续排阶段 R10 在 19s 送达", final_at.get("R10") == 19, str(final_at))

    # 5. 错误契约
    st, bad = browser.post_json("/api/plan", {**cfg, "aps": [dict(cfg["aps"][0], end=99), cfg["aps"][1]]})
    check("非法输入返回 400 + ok=false", st == 400 and bad.get("ok") is False, bad.get("error", ""))
    st, bad2 = browser.post_json("/api/reschedule",
                                 {"config": cfg, "joins": plan["joins"], "assoc_id": "GHOST"})
    check("未知关联返回 400", st == 400 and bad2.get("ok") is False)

    # ===================================================================
    # 6. 换信道协调演练：首页控件 + 默认可行示例 + 雷达冲突无解 + 回填重跑
    # ===================================================================
    print("\n" + "=" * 72)
    print("换信道协调演练（channel-plan）")
    print("=" * 72)

    for marker in ['id="tabChannel"', 'id="channelForm"', 'id="chWinStart"',
                    'id="chRadarChannel"', 'id="channelResultPanel"',
                    'static/js/channel.js', "/api/channel-plan",
                    "当前信道", "目标信道", "监听时长", "共同变更窗口",
                    "雷达告警", "实际发射时段", "切换时刻"]:
        check(f"首页包含换信道控件/文案 {marker!r}", marker in html)

    st, body = browser.get("/api/channel-defaults")
    ch_defaults = json.loads(body) if isinstance(body, str) else body
    check("GET /api/channel-defaults 返回 200 且含可行/冲突两套示例",
          st == 200 and ch_defaults.get("ok") is True
          and len(ch_defaults["config"]["aps"]) == 2
          and ch_defaults["conflict"]["radar"]["at"] == 5,
          f"status={st}")
    ch_cfg = ch_defaults["config"]
    ch_conflict = ch_defaults["conflict"]

    # 6a. 能切换：可行示例的确定签名
    st, ch = browser.post_json("/api/channel-plan", ch_cfg)
    check("POST /api/channel-plan（可行示例）200 且 feasible=true",
          st == 200 and ch.get("ok") is True and ch.get("feasible") is True, f"status={st}")
    if ch.get("feasible"):
        print("\n— 换信道合规安排 —")
        print(json.dumps(ch["plan"]["aps"], ensure_ascii=False)[:900])
        p = ch["plan"]
        check("监听顺序为 AP-A → AP-B", p["listen_order"] == ["ap1", "ap2"], str(p["listen_order"]))
        a1, a2 = p["aps"]
        check("AP-A 监听 4–6s、切换时刻 7s（ch1→ch6，L=3）",
              (a1["listen_start"], a1["listen_end"], a1["switch_at"]) == (4, 6, 7)
              and (a1["current_channel"], a1["target_channel"], a1["listen_sec"]) == (1, 6, 3),
              str({k: a1[k] for k in ("listen_start", "listen_end", "switch_at")}))
        check("AP-B 监听 7–10s、切换时刻 11s（ch11→ch36，L=4）",
              (a2["listen_start"], a2["listen_end"], a2["switch_at"]) == (7, 10, 11)
              and (a2["current_channel"], a2["target_channel"], a2["listen_sec"]) == (11, 36, 4))
        check("AP-A 实际发射时段 ch1[0-3] + ch6[7-19]（雷达 20s 截断）",
              ch["tx_windows"]["ap1"] == [[0, 3], [7, 19]], str(ch["tx_windows"]["ap1"]))
        check("AP-B 实际发射时段 ch11[0-6] + ch36[11-60]",
              ch["tx_windows"]["ap2"] == [[0, 6], [11, 60]], str(ch["tx_windows"]["ap2"]))
        check("协同时间线 61 行且五项核对全部通过",
              len(p["timeline"]) == 61 and all(c["ok"] for c in ch["checks"])
              and len(ch["checks"]) == 5)
        # 逐秒独立复核核心安全条件：一台监听期间另一台每秒实际发射
        safe = True
        for listener, helper_id in [("ap1", "ap2"), ("ap2", "ap1")]:
            la = next(a for a in p["aps"] if a["id"] == listener)
            for t in range(la["listen_start"], la["switch_at"]):
                stt = p["timeline"][t]["aps"][helper_id]
                if not stt["tx"]:
                    safe = False
        check("逐秒复核：两次监听期间另一台均实际发射（兜底成立）", safe)
        check("搜索统计给出候选/可行组合数",
              ch["search"]["candidate_pairs"] == 132 and ch["search"]["feasible_pairs"] == 72,
              str(ch["search"]))

        # 6b. 用实际发射时段重跑扫码初排（页面按钮的后端链路）
        feedback_cfg = json.loads(json.dumps(cfg))  # /api/defaults 的扫码示例
        feedback_cfg["aps"] = [
            {**ap, "windows": ch["tx_windows"][ap["id"]]} for ap in feedback_cfg["aps"]
        ]
        st, fb = browser.post_json("/api/plan", feedback_cfg)
        check("发射时段回填后 POST /api/plan 200", st == 200 and fb.get("ok") is True, f"status={st}")
        if fb.get("ok"):
            check("回填的多区间被引擎采用（AP-A [[0,3],[7,19]]）",
                  fb["config"]["aps"][0]["windows"] == [[0, 3], [7, 19]],
                  str(fb["config"]["aps"][0]["windows"]))
            check("用发射时段重跑扫码初排：10 笔全部按时",
                  fb["stats"]["total_records"] == 10 and fb["stats"]["on_time"] == 10,
                  str(fb["stats"]))

    # 6c. 因雷达告警排不出：200 + feasible=false + 可解释原因，且原配置可再提交
    st, no = browser.post_json("/api/channel-plan", ch_conflict)
    check("POST /api/channel-plan（告警冲突）200 且 feasible=false（不是 4xx）",
          st == 200 and no.get("ok") is True and no.get("feasible") is False, f"status={st}")
    if no.get("feasible") is False:
        print("\n— 雷达冲突无解诊断 —")
        print("首要原因：", no.get("reason"))
        for i, r in enumerate(no.get("reasons", []), 1):
            print(f"  {i}. {r}")
        joined = no.get("reason", "") + "\n".join(no.get("reasons", []))
        check("无解原因点名雷达/ch6/第5s",
              "雷达" in joined and "ch6" in joined and "第 5s" in joined, no.get("reason", ""))
        check("给出至少 2 条原因且搜索可行组合为 0",
              len(no.get("reasons", [])) >= 2 and no["search"]["feasible_pairs"] == 0)
        # 原配置保留：同一冲突配置再次提交结果稳定（无状态接口）
        st2, no2 = browser.post_json("/api/channel-plan", ch_conflict)
        check("原配置重复提交结果一致（配置不被服务端改写）",
              st2 == 200 and no2.get("feasible") is False and no2.get("reason") == no.get("reason"))

    # 6d. 换信道输入校验
    bad_ch = json.loads(json.dumps(ch_cfg))
    bad_ch["window"]["end"] = 99
    st, bad_ch_resp = browser.post_json("/api/channel-plan", bad_ch)
    check("换信道非法输入返回 400 + ok=false",
          st == 400 and bad_ch_resp.get("ok") is False and "60" in bad_ch_resp.get("error", ""),
          bad_ch_resp.get("error", ""))
    st, alias = browser.post_json("/api/channel/plan", ch_cfg)
    check("别名路由 POST /api/channel/plan 可用", st == 200 and alias.get("feasible") is True)

    return _summary()


def _summary() -> int:
    total = len(CHECKS)
    passed = sum(1 for _, ok, _ in CHECKS if ok)
    print("=" * 72)
    print(f"自测结果：{passed}/{total} 项通过")
    if passed != total:
        print("失败项：")
        for name, ok, detail in CHECKS:
            if not ok:
                print(f"  - {name} {detail}")
        return 1
    print("全部通过 ✅")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:5000")
    parser.add_argument("--inproc", action="store_true", help="使用 Flask test client 进程内自测")
    args = parser.parse_args()
    browser = InprocBrowser() if args.inproc else HttpBrowser(args.base)
    try:
        return run(browser)
    except urllib.error.URLError as exc:  # type: ignore[attr-defined]
        print(f"无法连接 {args.base}：{exc}\n请先启动服务：/tmp/venv/bin/python app.py 或 docker compose up --build")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
