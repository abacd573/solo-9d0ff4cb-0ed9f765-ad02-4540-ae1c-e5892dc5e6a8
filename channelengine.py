"""冷库两台 AP 换信道协调演练 —— 离散秒级合规安排引擎（纯 Python，无 Web 依赖）。

任务语义（与前端页面、API 文档保持一致）
------------------------------------------
值班员在两台冷库 AP 换信道前，需要确认「一台停发、连续监听目标信道时，
另一台始终在发射」。本引擎在与扫码初排相同的 60 秒整数秒网格上，为两台 AP
求一套**可执行的合规安排**，并在无解时给出可解释的原因。

时间约定（与 ``simengine.py`` 同一套口径）
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
* 演练时长固定 ``HORIZON = 60`` 秒，时刻 ``t ∈ [0, 60]`` 为整数秒边界；
  时间线按 ``t = 0..60`` 逐秒成行。
* AP 可用时段是若干闭区间整数秒 ``[start, end]``：``t`` 可用 iff
  ``start <= t <= end``（沿用扫码演练页两张 AP 卡片的输入）。
* 某台 AP 从 ``s`` 秒开始连续监听 ``L`` 秒（``L`` 为该 AP 的「监听时长」）：
  监听占用行 ``t = s, s+1, ..., s+L-1``；监听结束时刻（即**切换时刻**）
  ``c = s + L``，``c`` 秒起该 AP 已在目标信道发射。
* 共同变更窗口为 ``[w0, w1]``（整数秒）。监听块与切换都必须在窗口内完成：
  ``s >= w0`` 且 ``c = s + L <= w1``（因此 ``L <= w1 - w0``）；
  窗口末 ``t = w1`` 两台都必须已切换到目标信道并能发射。

业务硬约束
^^^^^^^^^^
1. 两台 AP 的监听块互不重叠（重叠则两台同时停发监听，无人兜底发射）。
2. 对每台 AP ``i`` 的每一个监听秒 ``t``，另一台 AP ``j`` 在 ``t`` 必须
   **实际在发射**：处于发射状态、其设备在 ``t`` 可用、且其发射信道未被雷达
   封禁。
3. 每台 AP 的监听秒必须落在自身某个可用时段内（设备可用时才能停发监听）。
4. 雷达告警：信道 ``rch`` 自发生秒 ``a`` 起（含 ``a``）直到演练结束 ``60``，
   禁止任何 AP 在该信道**监听或发射**；``radar=None`` 表示未录入告警。
5. 窗口末 ``w1``：每台 AP 都满足 ``c_i <= w1``、在 ``w1`` 可用、且目标信道
   在 ``w1`` 未被雷达封禁（即两台都能在目标信道发射）。

求解方式：两台 AP 的监听开始秒各自只有至多 61 个候选，直接穷举全部
``(s_ap1, s_ap2)`` 组合（含两种先后顺序），逐秒校验上述约束；在全部合规
组合中按确定性目标选取一套（切换完成最早 → 最晚开始最早 → AP-A 先监听 →
开始秒字典序）。穷举即完整搜索，不存在漏解；无解时汇总静态阻断与组合级
违规原因。
"""

from __future__ import annotations

from typing import Any

from simengine import ConfigError, HORIZON  # 复用同一配置错误类型与 60s 上限

CHANNEL_MIN = 1
CHANNEL_MAX = 200
MAX_LISTEN_SEC = HORIZON

# ---------------------------------------------------------------------------
# 内置示例（页面“换信道示例”与 /api/channel-defaults 使用）
# ---------------------------------------------------------------------------

# 可行示例：两台 AP 全天可用；共同窗口 [4,18]；雷达在 20s 告警信道 6
# （恰为 AP-A 的目标信道）。合规安排把两次监听紧凑排在窗口开头、并在雷达
# 发生前完成 AP-A 的监听与切换；AP-A 切换后在 ch6 的发射到第 19s 被雷达
# 截断（实际发射时段如实列出），窗口末 18s 两台均在目标信道可发射。
DEFAULT_CHANNEL_CONFIG: dict[str, Any] = {
    "window": {"start": 4, "end": 18},
    "radar": {"channel": 6, "at": 20},
    "aps": [
        {
            "id": "ap1",
            "name": "冷库门内侧 AP-A",
            "start": 0,
            "end": 60,
            "current_channel": 1,
            "target_channel": 6,
            "listen_sec": 3,
        },
        {
            "id": "ap2",
            "name": "冷库门外侧 AP-B",
            "start": 0,
            "end": 60,
            "current_channel": 11,
            "target_channel": 36,
            "listen_sec": 4,
        },
    ],
}

# 无解示例（因雷达告警排不出）：AP-A 要在目标信道 6 连续监听 10s，
# 而雷达第 5s 起封禁 ch6；窗口 [0,60] 内最早的监听块 0–9s 也必然撞上封禁。
CHANNEL_CONFLICT_CONFIG: dict[str, Any] = {
    "window": {"start": 0, "end": 60},
    "radar": {"channel": 6, "at": 5},
    "aps": [
        {
            "id": "ap1",
            "name": "冷库门内侧 AP-A",
            "start": 0,
            "end": 60,
            "current_channel": 1,
            "target_channel": 6,
            "listen_sec": 10,
        },
        {
            "id": "ap2",
            "name": "冷库门外侧 AP-B",
            "start": 0,
            "end": 60,
            "current_channel": 11,
            "target_channel": 36,
            "listen_sec": 10,
        },
    ],
}


# ---------------------------------------------------------------------------
# 输入归一化与校验（兼容多种字段命名，方便 API 对接）
# ---------------------------------------------------------------------------

def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _as_int(value: Any, field: str, lo: int, hi: int) -> int:
    if _is_int(value):
        iv = value
    elif isinstance(value, float) and value.is_integer():
        iv = int(value)
    elif isinstance(value, str) and value.strip() != "":
        try:
            iv = int(value.strip())
        except ValueError as exc:
            raise ConfigError(f"字段 {field} 必须是整数") from exc
    else:
        raise ConfigError(f"字段 {field} 必须是整数")
    if not (lo <= iv <= hi):
        raise ConfigError(f"字段 {field} 取值需在 {lo}..{hi} 之间，当前为 {iv}")
    return iv


def _pick(d: dict[str, Any], keys: tuple[str, ...], default: Any = None) -> Any:
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def _normalize_window(raw: dict[str, Any]) -> tuple[int, int]:
    """从顶层配置解析共同变更窗口，支持对象 / 二元数组 / 扁平字段。"""
    win = _pick(raw, ("window", "change_window", "common_window", "changeWindow", "窗口"))
    if isinstance(win, dict):
        ws = _pick(win, ("start", "start_sec", "begin", "from", "开始"), raw.get("window_start"))
        we = _pick(win, ("end", "end_sec", "finish", "to", "结束"), raw.get("window_end"))
    elif isinstance(win, (list, tuple)) and len(win) == 2:
        ws, we = win[0], win[1]
    else:
        ws = _pick(raw, ("window_start", "win_start", "change_start", "windowStart"))
        we = _pick(raw, ("window_end", "win_end", "change_end", "windowEnd"))
    if ws is None or we is None:
        raise ConfigError("缺少共同变更窗口：需要 window.start 与 window.end（0..60 整数秒）")
    w0 = _as_int(ws, "共同窗口开始", 0, HORIZON)
    w1 = _as_int(we, "共同窗口结束", 0, HORIZON)
    if w0 > w1:
        raise ConfigError(f"共同变更窗口开始 {w0}s 晚于结束 {w1}s")
    return w0, w1


def _normalize_radar(raw: dict[str, Any]) -> dict[str, int] | None:
    """解析雷达告警；未录入 / 显式禁用返回 None。"""
    radar = _pick(raw, ("radar", "radar_alert", "alert", "雷达告警", "雷达"))
    if radar is None:
        ch = _pick(raw, ("radar_channel", "radar_ch", "alert_channel"))
        at = _pick(raw, ("radar_at", "radar_time", "radar_second", "alert_at"))
        if ch is None and at is None:
            return None
        radar = {"channel": ch, "at": at}
    if isinstance(radar, dict):
        if radar.get("enabled") is False or radar.get("active") is False:
            return None
        ch = _pick(radar, ("channel", "ch", "channel_no", "信道"))
        at = _pick(radar, ("at", "time", "second", "t", "occur_at", "alert_at", "发生秒"))
        if ch is None and at is None:
            return None  # 空告警对象视为未录入
        if ch is None or at is None:
            raise ConfigError("雷达告警需要同时给出告警信道 channel 与发生秒 at")
        rch = _as_int(ch, "雷达告警信道", CHANNEL_MIN, CHANNEL_MAX)
        rat = _as_int(at, "雷达告警发生秒", 0, HORIZON)
        return {"channel": rch, "at": rat}
    raise ConfigError("雷达告警 radar 必须是对象 {channel, at} 或 null")


def normalize_channel_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    """把换信道演练输入归一化为引擎内部结构；不合法抛 :class:`ConfigError`。"""
    if not isinstance(raw, dict):
        raise ConfigError("请求体必须是 JSON 对象")

    w0, w1 = _normalize_window(raw)
    radar = _normalize_radar(raw)

    raw_aps = raw.get("aps")
    if not isinstance(raw_aps, list) or len(raw_aps) != 2:
        raise ConfigError("换信道演练必须恰好填写两个接入点 aps（数组长度为 2）")

    aps: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, ap in enumerate(raw_aps):
        if not isinstance(ap, dict):
            raise ConfigError(f"第 {idx + 1} 个 AP 格式不正确")
        ap_id = str(_pick(ap, ("id",), f"ap{idx + 1}")).strip()
        if not ap_id:
            raise ConfigError(f"第 {idx + 1} 个 AP 缺少 id")
        if ap_id in seen_ids:
            raise ConfigError(f"AP id 重复：{ap_id}")
        seen_ids.add(ap_id)
        name = str(_pick(ap, ("name",), ap_id)).strip() or ap_id

        # 可用时段：优先多区间 windows，否则沿用 start/end 闭区间（与扫码页同源）
        windows: list[list[int]] = []
        raw_windows = ap.get("windows")
        if isinstance(raw_windows, list) and raw_windows:
            for w_idx, win in enumerate(raw_windows):
                if not isinstance(win, (list, tuple)) or len(win) != 2:
                    raise ConfigError(f"AP {ap_id} 的第 {w_idx + 1} 个可用时段应为 [开始, 结束]")
                ws = _as_int(win[0], f"AP {ap_id} 可用开始", 0, HORIZON)
                we = _as_int(win[1], f"AP {ap_id} 可用结束", 0, HORIZON)
                if ws > we:
                    raise ConfigError(f"AP {ap_id} 可用时段开始 {ws} 晚于结束 {we}")
                windows.append([ws, we])
        else:
            ws = _as_int(_pick(ap, ("start", "avail_start"), 0), f"AP {ap_id} 可用开始", 0, HORIZON)
            we = _as_int(_pick(ap, ("end", "avail_end"), HORIZON), f"AP {ap_id} 可用结束", 0, HORIZON)
            if ws > we:
                raise ConfigError(f"AP {ap_id} 可用开始 {ws} 晚于结束 {we}")
            windows.append([ws, we])
        windows.sort()

        cur = _as_int(
            _pick(ap, ("current_channel", "cur_channel", "channel_current", "ch_current",
                       "current", "cur", "当前信道")),
            f"AP {name} 当前信道", CHANNEL_MIN, CHANNEL_MAX,
        )
        tgt = _as_int(
            _pick(ap, ("target_channel", "tgt_channel", "channel_target", "ch_target",
                       "target", "tgt", "目标信道")),
            f"AP {name} 目标信道", CHANNEL_MIN, CHANNEL_MAX,
        )
        listen = _as_int(
            _pick(ap, ("listen_sec", "listen_duration", "listen_seconds", "listen_time",
                       "listen", "监听时长")),
            f"AP {name} 监听时长", 1, MAX_LISTEN_SEC,
        )
        aps.append(
            {
                "id": ap_id,
                "name": name,
                "windows": windows,
                "cur": cur,
                "tgt": tgt,
                "listen": listen,
            }
        )

    return {
        "horizon": HORIZON,
        "window": [w0, w1],
        "radar": radar,
        "aps": aps,
        "ap_by_id": {a["id"]: a for a in aps},
    }


# ---------------------------------------------------------------------------
# 基础判定
# ---------------------------------------------------------------------------

def ap_available(ap: dict[str, Any], t: int) -> bool:
    return any(ws <= t <= we for ws, we in ap["windows"])


def radar_blocks(radar: dict[str, int] | None, channel: int, t: int) -> bool:
    """雷达告警信道在 ``t`` 秒（含发生秒）起是否禁止该信道的监听/发射。"""
    return radar is not None and channel == radar["channel"] and t >= radar["at"]


def listen_start_range(cfg: dict[str, Any], ap: dict[str, Any]) -> list[int]:
    """该 AP 在共同窗口内容纳其监听块的全部候选开始秒（仅窗口几何约束）。"""
    w0, w1 = cfg["window"]
    lo = w0
    hi = w1 - ap["listen"]  # s + L <= w1
    if hi < lo:
        return []
    return list(range(lo, hi + 1))


# ---------------------------------------------------------------------------
# 给定开始秒组合的逐秒评估
# ---------------------------------------------------------------------------

def evaluate(cfg: dict[str, Any], starts: dict[str, int]) -> dict[str, Any]:
    """按给定监听开始秒评估整套安排，产出逐秒状态、实际发射时段与违规清单。"""
    H = cfg["horizon"]
    w0, w1 = cfg["window"]
    radar = cfg["radar"]
    aps = cfg["aps"]

    schedule: dict[str, dict[str, int]] = {}
    for ap in aps:
        s = int(starts[ap["id"]])
        L = ap["listen"]
        schedule[ap["id"]] = {"s": s, "c": s + L, "L": L}

    violations: list[dict[str, Any]] = []

    def add(code: str, message: str, *, ap_id: str | None = None, t: int | None = None) -> None:
        violations.append({"code": code, "message": message, "ap_id": ap_id, "t": t})

    # 1) 窗口几何 + 2) 监听自身的可用性/雷达
    for ap in aps:
        sid = ap["id"]
        s, c, L = schedule[sid]["s"], schedule[sid]["c"], schedule[sid]["L"]
        if s < w0:
            add("window_start", f"{ap['name']} 监听开始 {s}s 早于窗口起点 {w0}s", ap_id=sid, t=s)
        if c > w1:
            add("window_end", f"{ap['name']} 切换时刻 {c}s 晚于窗口末 {w1}s", ap_id=sid, t=c)
        for t in range(s, c):
            if not ap_available(ap, t):
                add(
                    "listen_unavailable",
                    f"{ap['name']} 在监听第 {t}s 时不在可用时段 {ap['windows']} 内",
                    ap_id=sid, t=t,
                )
            if radar_blocks(radar, ap["tgt"], t):
                add(
                    "listen_radar",
                    f"{ap['name']} 第 {t}s 在目标信道 {ap['tgt']} 监听，"
                    f"该信道自雷达告警第 {radar['at']}s 起封禁",
                    ap_id=sid, t=t,
                )
        # 5) 窗口末必须已在目标信道可发射
        if c > w1:
            pass  # 已记 window_end
        else:
            if not ap_available(ap, w1):
                add(
                    "window_end_availability",
                    f"窗口末第 {w1}s {ap['name']} 不在可用时段 {ap['windows']}，无法在目标信道发射",
                    ap_id=sid, t=w1,
                )
            if radar_blocks(radar, ap["tgt"], w1):
                add(
                    "window_end_radar",
                    f"窗口末第 {w1}s {ap['name']} 的目标信道 {ap['tgt']} 仍被雷达封禁"
                    f"（告警信道 {radar['channel']} 始于第 {radar['at']}s）",
                    ap_id=sid, t=w1,
                )

    # 逐秒状态表（t=0..60）
    rows: list[dict[str, Any]] = []
    for t in range(H + 1):
        row_aps: dict[str, Any] = {}
        for ap in aps:
            sid = ap["id"]
            s, c = schedule[sid]["s"], schedule[sid]["c"]
            if s <= t < c:
                state = "listen"
                channel = ap["tgt"]
            elif t < s:
                state = "tx"
                channel = ap["cur"]
            else:
                state = "tx"
                channel = ap["tgt"]
            available = ap_available(ap, t)
            blocked = radar_blocks(radar, channel, t)
            actual_tx = state == "tx" and available and not blocked
            row_aps[sid] = {
                "state": state,
                "channel": channel,
                "available": available,
                "radar_blocked": blocked,
                "tx": actual_tx,
            }
        rows.append({"t": t, "aps": row_aps})

    # 3) 一台监听期间，另一台必须每秒实际发射
    for ap in aps:
        lid = ap["id"]
        helper = next(a for a in aps if a["id"] != lid)
        hid = helper["id"]
        s, c = schedule[lid]["s"], schedule[lid]["c"]
        for t in range(s, c):
            st = rows[t]["aps"][hid]
            if not st["tx"]:
                if st["state"] == "listen":
                    cause = f"{helper['name']} 同时也在监听（两台监听重叠，无人发射）"
                    code = "mutual_overlap"
                elif not st["available"]:
                    cause = f"{helper['name']} 第 {t}s 不在可用时段 {helper['windows']}，无法发射"
                    code = "helper_unavailable"
                elif st["radar_blocked"]:
                    cause = (
                        f"{helper['name']} 第 {t}s 拟在信道 {st['channel']} 发射，"
                        f"但该信道处于雷达封禁（ch{radar['channel']} @{radar['at']}s）"
                    )
                    code = "helper_radar"
                else:
                    cause = f"{helper['name']} 第 {t}s 未处于发射状态"
                    code = "helper_not_tx"
                violations.append({"code": code, "message": cause, "ap_id": hid, "t": t})

    # 实际发射时段：把 rows 中 tx=True 的连续秒合并为闭区间
    tx_periods: dict[str, list[dict[str, Any]]] = {}
    tx_windows: dict[str, list[list[int]]] = {}
    for ap in aps:
        sid = ap["id"]
        periods: list[dict[str, Any]] = []
        run_start: int | None = None
        run_ch: int | None = None
        for t in range(H + 1):
            st = rows[t]["aps"][sid]
            if st["tx"]:
                if run_start is None:
                    run_start, run_ch = t, st["channel"]
                elif st["channel"] != run_ch:
                    periods.append({"channel": run_ch, "start": run_start, "end": t - 1,
                                   "phase": _phase_of(cfg, sid, run_ch)})
                    run_start, run_ch = t, st["channel"]
            else:
                if run_start is not None:
                    periods.append({"channel": run_ch, "start": run_start, "end": t - 1,
                                   "phase": _phase_of(cfg, sid, run_ch)})
                    run_start = run_ch = None
        if run_start is not None:
            periods.append({"channel": run_ch, "start": run_start, "end": H,
                            "phase": _phase_of(cfg, sid, run_ch)})
        tx_periods[sid] = periods
        tx_windows[sid] = [[p["start"], p["end"]] for p in periods]

    return {
        "ok": not violations,
        "starts": dict(starts),
        "schedule": schedule,
        "rows": rows,
        "tx_periods": tx_periods,
        "tx_windows": tx_windows,
        "violations": violations,
    }


def _phase_of(cfg: dict[str, Any], ap_id: str, channel: int) -> str:
    ap = cfg["ap_by_id"][ap_id]
    if channel == ap["cur"] and channel != ap["tgt"]:
        return "current"
    if channel == ap["tgt"] and channel != ap["cur"]:
        return "target"
    if channel == ap["cur"] == ap["tgt"]:
        return "same"
    return "other"


# ---------------------------------------------------------------------------
# 穷举求解 + 无解诊断
# ---------------------------------------------------------------------------

def _candidate_key(cfg: dict[str, Any], ev: dict[str, Any]) -> tuple[int, int, int, int, int]:
    aps = cfg["aps"]
    s0 = ev["starts"][aps[0]["id"]]
    s1 = ev["starts"][aps[1]["id"]]
    c0 = s0 + aps[0]["listen"]
    c1 = s1 + aps[1]["listen"]
    # 0 = AP-A 监听块整体在前（c0 <= s1）；1 = AP-B 在前
    order_rank = 0 if c0 <= s1 else 1
    return (max(c0, c1), max(s0, s1), order_rank, s0, s1)


def static_diagnostics(cfg: dict[str, Any]) -> list[str]:
    """与具体开始组合无关的确定性阻断原因（输入几何/可用性/雷达静态冲突）。"""
    w0, w1 = cfg["window"]
    radar = cfg["radar"]
    reasons: list[str] = []

    for ap in cfg["aps"]:
        name, L = ap["name"], ap["listen"]
        # 窗口容量
        if L > w1 - w0:
            reasons.append(
                f"共同窗口 [{w0},{w1}] 只有 {w1 - w0} 秒可容纳监听块"
                f"（开始≥{w0} 且切换时刻≤{w1}），但 {name} 的监听时长为 {L}s，"
                f"监听与切换无法全部在窗口内完成"
            )
            continue

        # 可用性内是否存在任意完整监听块
        starts = listen_start_range(cfg, ap)
        avail_starts = [
            s for s in starts
            if all(ap_available(ap, t) for t in range(s, s + L))
        ]
        if starts and not avail_starts:
            reasons.append(
                f"{name} 的可用时段 {ap['windows']} 与共同窗口 [{w0},{w1}] 的交集内，"
                f"找不到连续 {L}s 的监听区间（监听秒必须全部落在设备可用时段内）"
            )

        # 雷达：目标信道即告警信道，且最早监听块就会撞上封禁
        if radar is not None and ap["tgt"] == radar["channel"] and w0 + L > radar["at"]:
            reasons.append(
                f"雷达告警信道 ch{radar['channel']} 自第 {radar['at']}s 起禁止监听和发射至演练结束；"
                f"{name} 的目标信道正是 ch{ap['tgt']}，其监听最早第 {w0}s 开始、连续 {L}s"
                f"（最早监听块 {w0}–{w0 + L - 1}s，切换最早 {w0 + L}s），必然有监听秒落入封禁区间"
            )

        # 窗口末目标信道可发射
        if not ap_available(ap, w1):
            reasons.append(
                f"窗口末第 {w1}s 要求两台都在目标信道发射，但 {name} 在第 {w1}s "
                f"不在其可用时段 {ap['windows']} 内"
            )
        if radar is not None and ap["tgt"] == radar["channel"] and w1 >= radar["at"]:
            reasons.append(
                f"窗口末第 {w1}s 要求 {name} 在目标信道 ch{ap['tgt']} 发射，"
                f"但该信道自雷达告警第 {radar['at']}s 起封禁至演练结束（{w1}≥{radar['at']}）"
            )

    return reasons


def _aggregate_pair_causes(evaluated: list[dict[str, Any]]) -> list[str]:
    """从全部组合的违规记录中归纳组合级（互相兜底）原因。

    每个候选组合对同一类原因至多计一次，因此计数语义是「有多少个组合被该原因否决」。
    """
    tally: dict[str, int] = {}
    examples: dict[str, str] = {}
    for ev in evaluated:
        codes_in_candidate: set[str] = set()
        for v in ev["violations"]:
            code = v["code"]
            if code in ("listen_unavailable", "listen_radar", "window_end_availability",
                        "window_end_radar", "window_start", "window_end"):
                continue  # 静态类已在 static_diagnostics 中覆盖
            codes_in_candidate.add(code)
            examples.setdefault(code, v["message"])
        for code in codes_in_candidate:
            tally[code] = tally.get(code, 0) + 1
    if not tally:
        return []
    ordered = sorted(tally.items(), key=lambda kv: (-kv[1], kv[0]))
    labels = {
        "mutual_overlap": "两台监听时段重叠（同时停发，无人兜底）",
        "helper_unavailable": "兜底 AP 在对方监听期间存在设备不可用秒",
        "helper_radar": "兜底 AP 的发射信道在对方监听期间撞上雷达封禁",
        "helper_not_tx": "兜底 AP 在对方监听期间未能持续发射",
    }
    reasons: list[str] = []
    total_pairs = len(evaluated)
    for code, cnt in ordered[:3]:
        reasons.append(
            f"全部 {total_pairs} 种开始时刻组合中，{cnt} 个组合因「{labels.get(code, code)}」被否决；"
            f"例如：{examples.get(code, '')}"
        )
    return reasons


def solve_channel(cfg: dict[str, Any]) -> dict[str, Any]:
    """在已归一化配置上穷举求解，返回完整结果（可行含安排，不可行含原因）。"""
    aps = cfg["aps"]
    ranges = [listen_start_range(cfg, ap) for ap in aps]
    candidate_pairs = len(ranges[0]) * len(ranges[1])

    evaluated: list[dict[str, Any]] = []
    feasible: list[dict[str, Any]] = []
    for s0 in ranges[0]:
        for s1 in ranges[1]:
            ev = evaluate(cfg, {aps[0]["id"]: s0, aps[1]["id"]: s1})
            evaluated.append(ev)
            if ev["ok"]:
                feasible.append(ev)

    static_reasons = static_diagnostics(cfg)

    if not feasible:
        pair_reasons = _aggregate_pair_causes(evaluated)
        reasons = static_reasons + pair_reasons
        if not reasons:
            reasons = ["穷举了共同窗口内两台 AP 的全部监听开始时刻组合，均不满足全部合规约束"]
        primary = reasons[0]
        return {
            "ok": True,
            "feasible": False,
            "mode": "channel_plan",
            "reason": primary,
            "reasons": reasons,
            "plan": None,
            "tx_windows": None,
            "search": {"candidate_pairs": candidate_pairs, "feasible_pairs": 0},
        }

    best = min(feasible, key=lambda ev: _candidate_key(cfg, ev))
    plan = _shape_plan(cfg, best)
    checks = _build_checks(cfg, best)
    return {
        "ok": True,
        "feasible": True,
        "mode": "channel_plan",
        "reason": None,
        "reasons": [],
        "plan": plan,
        "checks": checks,
        "tx_windows": best["tx_windows"],
        "search": {
            "candidate_pairs": candidate_pairs,
            "feasible_pairs": len(feasible),
            "tie_break": "切换完成最早 → 最晚监听开始最早 → AP-A 先监听 → 开始秒字典序",
        },
    }


def plan_channel(raw: dict[str, Any] | None) -> dict[str, Any]:
    """归一化 + 求解的一站式入口（Flask 路由与测试使用）。"""
    cfg = normalize_channel_config(raw)
    result = solve_channel(cfg)
    result["config"] = _public_config(cfg)
    return result


def _public_config(cfg: dict[str, Any]) -> dict[str, Any]:
    return {
        "horizon": cfg["horizon"],
        "window": {"start": cfg["window"][0], "end": cfg["window"][1]},
        "radar": cfg["radar"],
        "aps": [
            {
                "id": a["id"],
                "name": a["name"],
                "windows": [list(w) for w in a["windows"]],
                "start": a["windows"][0][0],
                "end": a["windows"][-1][1],
                "current_channel": a["cur"],
                "target_channel": a["tgt"],
                "listen_sec": a["listen"],
            }
            for a in cfg["aps"]
        ],
    }


def _shape_plan(cfg: dict[str, Any], ev: dict[str, Any]) -> dict[str, Any]:
    w0, w1 = cfg["window"]
    aps_out: list[dict[str, Any]] = []
    order: list[str] = []
    for ap in cfg["aps"]:
        sid = ap["id"]
        s, c, L = ev["schedule"][sid]["s"], ev["schedule"][sid]["c"], ev["schedule"][sid]["L"]
        aps_out.append(
            {
                "id": sid,
                "name": ap["name"],
                "available_windows": [list(w) for w in ap["windows"]],
                "current_channel": ap["cur"],
                "target_channel": ap["tgt"],
                "listen_sec": L,
                "listen_start": s,
                "listen_end": c - 1,
                "switch_at": c,
                "listen_period": {"start": s, "end": c - 1, "duration": L},
                "switch_moment": c,
                "tx_periods": ev["tx_periods"][sid],
            }
        )
    # 监听先后顺序
    ordered = sorted(cfg["aps"], key=lambda a: ev["schedule"][a["id"]]["s"])
    order = [a["id"] for a in ordered]

    return {
        "window": {"start": w0, "end": w1},
        "radar": cfg["radar"],
        "listen_order": order,
        "aps": aps_out,
        "timeline": ev["rows"],
        "stats": {
            "listen_seconds_total": sum(a["listen"] for a in cfg["aps"]),
            "tx_seconds": {
                a["id"]: sum(p["end"] - p["start"] + 1 for p in ev["tx_periods"][a["id"]])
                for a in cfg["aps"]
            },
        },
    }


def _build_checks(cfg: dict[str, Any], ev: dict[str, Any]) -> list[dict[str, Any]]:
    """把所选安排的合规性整理成页面可展示的核对清单（全部 ok=true）。"""
    w0, w1 = cfg["window"]
    radar = cfg["radar"]
    checks: list[dict[str, Any]] = []

    geom_details = []
    for ap in cfg["aps"]:
        s, c = ev["schedule"][ap["id"]]["s"], ev["schedule"][ap["id"]]["c"]
        geom_details.append(
            f"{ap['name']}：监听 {s}–{c - 1}s（{ap['listen']}s），切换时刻 {c}s"
        )
    checks.append({
        "code": "window_containment",
        "label": "监听与切换均在共同变更窗口内完成",
        "ok": True,
        "detail": f"窗口 [{w0}, {w1}]；" + "；".join(geom_details),
    })

    avail_details = []
    for ap in cfg["aps"]:
        s, c = ev["schedule"][ap["id"]]["s"], ev["schedule"][ap["id"]]["c"]
        bad = [t for t in range(s, c) if not ap_available(ap, t)]
        avail_details.append(
            f"{ap['name']} 监听秒 {s}–{c - 1} 全部落在可用时段 {ap['windows']}"
            if not bad else f"{ap['name']} 有不可用监听秒 {bad}"
        )
    checks.append({
        "code": "availability",
        "label": "每台 AP 在设备可用时停发并连续监听",
        "ok": all(
            all(ap_available(ap, t) for t in range(
                ev["schedule"][ap["id"]]["s"], ev["schedule"][ap["id"]]["c"]))
            for ap in cfg["aps"]
        ),
        "detail": "；".join(avail_details),
    })

    cover_details = []
    for ap in cfg["aps"]:
        helper = next(a for a in cfg["aps"] if a["id"] != ap["id"])
        s, c = ev["schedule"][ap["id"]]["s"], ev["schedule"][ap["id"]]["c"]
        channels = sorted({ev["rows"][t]["aps"][helper["id"]]["channel"] for t in range(s, c)})
        cover_details.append(
            f"{ap['name']} 监听 {s}–{c - 1}s 期间，{helper['name']} 于每秒在信道 "
            f"{channels} 实际发射（共 {c - s}s 全程兜底）"
        )
    checks.append({
        "code": "mutual_cover",
        "label": "一台停发监听时，另一台全程一直发射",
        "ok": True,
        "detail": "；".join(cover_details),
    })

    if radar is not None:
        rch, rat = radar["channel"], radar["at"]
        # 直接核对：封禁区间内不存在任何在 rch 上的 listen 或实际 tx
        violations_radar = [
            (ap["id"], t, ev["rows"][t]["aps"][ap["id"]]["state"])
            for ap in cfg["aps"] for t in range(rat, cfg["horizon"] + 1)
            if ev["rows"][t]["aps"][ap["id"]]["channel"] == rch
            and (ev["rows"][t]["aps"][ap["id"]]["state"] == "listen"
                 or ev["rows"][t]["aps"][ap["id"]]["tx"])
        ]
        checks.append({
            "code": "radar",
            "label": f"雷达告警信道 ch{rch} 自第 {rat}s 起的监听/发射禁令得到遵守",
            "ok": not violations_radar,
            "detail": (
                f"第 {rat}–60s 内两台 AP 均未在 ch{rch} 监听或发射"
                if not violations_radar
                else f"仍有违禁使用：{violations_radar[:5]}"
            ),
        })
    else:
        checks.append({
            "code": "radar",
            "label": "未录入雷达告警，无信道封禁限制",
            "ok": True,
            "detail": "可按窗口与可用性自由安排",
        })

    end_details = []
    end_ok = True
    for ap in cfg["aps"]:
        st = ev["rows"][w1]["aps"][ap["id"]]
        ready = st["state"] == "tx" and st["channel"] == ap["tgt"] and st["tx"]
        end_ok = end_ok and ready
        end_details.append(
            f"{ap['name']} 第 {w1}s 在目标信道 ch{ap['tgt']} 发射"
            f"（{'可用且未封禁' if ready else '未就绪'}）"
        )
    checks.append({
        "code": "window_end_target",
        "label": f"窗口末第 {w1}s 两台都能在目标信道发射",
        "ok": end_ok,
        "detail": "；".join(end_details),
    })

    return checks
