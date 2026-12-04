"""channelengine 换信道协调语义、求解完备性与无解诊断测试。"""
import random

import pytest

import channelengine as CE


def feasible_default():
    return CE.plan_channel(CE.DEFAULT_CHANNEL_CONFIG)


def conflict_default():
    return CE.plan_channel(CE.CHANNEL_CONFLICT_CONFIG)


# ---------------------------------------------------------------------------
# 两个规定场景：能切换 / 因告警排不出
# ---------------------------------------------------------------------------

def test_feasible_example_signature():
    """内置可行示例给出确定的紧凑安排（与页面/jsdom 自测同一基准）。"""
    res = feasible_default()
    assert res["feasible"] is True
    assert res["search"]["candidate_pairs"] == 12 * 11  # ap1 12 个起点 × ap2 11 个
    assert res["search"]["feasible_pairs"] > 0

    plan = res["plan"]
    assert plan["listen_order"] == ["ap1", "ap2"]
    a, b = plan["aps"]
    assert (a["id"], a["current_channel"], a["target_channel"], a["listen_sec"]) == (
        "ap1", 1, 6, 3)
    assert (a["listen_start"], a["listen_end"], a["switch_at"]) == (4, 6, 7)
    assert (b["id"], b["current_channel"], b["target_channel"], b["listen_sec"]) == (
        "ap2", 11, 36, 4)
    assert (b["listen_start"], b["listen_end"], b["switch_at"]) == (7, 10, 11)

    # 实际发射时段：AP-A 切换后 ch6 被 20s 雷达截断到 19s
    assert a["tx_periods"] == [
        {"channel": 1, "start": 0, "end": 3, "phase": "current"},
        {"channel": 6, "start": 7, "end": 19, "phase": "target"},
    ]
    assert b["tx_periods"] == [
        {"channel": 11, "start": 0, "end": 6, "phase": "current"},
        {"channel": 36, "start": 11, "end": 60, "phase": "target"},
    ]
    assert res["tx_windows"] == {
        "ap1": [[0, 3], [7, 19]],
        "ap2": [[0, 6], [11, 60]],
    }
    # 61 行逐秒状态
    assert len(plan["timeline"]) == 61
    assert [r["t"] for r in plan["timeline"]] == list(range(61))
    # 五条核对项全部通过
    assert all(c["ok"] for c in res["checks"])
    assert {c["code"] for c in res["checks"]} == {
        "window_containment", "availability", "mutual_cover", "radar", "window_end_target"}


def test_chosen_plan_passes_independent_hard_constraints():
    """用独立编写的逐秒校验器复核引擎选出的安排（不信任引擎自身评估）。"""
    res = feasible_default()
    cfg = CE.normalize_channel_config(CE.DEFAULT_CHANNEL_CONFIG)
    plan = res["plan"]
    by_id = {a["id"]: a for a in plan["aps"]}
    radar = cfg["radar"]
    w0, w1 = cfg["window"]

    def avail(ap_id, t):
        return any(ws <= t <= we for ws, we in cfg["ap_by_id"][ap_id]["windows"])

    def blocked(ch, t):
        return radar is not None and ch == radar["channel"] and t >= radar["at"]

    starts = {aid: by_id[aid]["listen_start"] for aid in by_id}
    # 窗口内完成
    for aid, ap in cfg["ap_by_id"].items():
        s, L = starts[aid], ap["listen"]
        assert s >= w0 and s + L <= w1
        # 监听秒可用且未撞雷达
        for t in range(s, s + L):
            assert avail(aid, t)
            assert not blocked(ap["tgt"], t)
        # 窗口末目标信道可发射
        assert avail(aid, w1) and not blocked(ap["tgt"], w1)
    # 互相兜底：一台监听的每一秒，另一台都在实际发射
    for aid, ap in cfg["ap_by_id"].items():
        hid = next(x for x in cfg["ap_by_id"] if x != aid)
        hap = cfg["ap_by_id"][hid]
        s, L = starts[aid], ap["listen"]
        hs, hc = starts[hid], starts[hid] + hap["listen"]
        for t in range(s, s + L):
            assert not (hs <= t < hc), "监听块重叠"
            hch = hap["cur"] if t < hs else hap["tgt"]
            assert avail(hid, t) and not blocked(hch, t)


def test_conflict_example_infeasible_due_to_radar():
    res = conflict_default()
    assert res["feasible"] is False
    assert res["plan"] is None and res["tx_windows"] is None
    assert res["search"]["feasible_pairs"] == 0
    text = res["reason"] + "\n" + "\n".join(res["reasons"])
    # 原因必须点名雷达、信道 6 与发生秒 5
    assert "雷达" in text and "ch6" in text and "第 5s" in text
    assert any("雷达告警信道 ch6" in r for r in res["reasons"])
    # 静态原因至少包含“监听必然撞封禁”和“窗口末仍封禁”两条
    joined = "\n".join(res["reasons"])
    assert "必然有监听秒落入封禁区间" in joined
    assert "窗口末第 60s" in joined and "封禁" in joined


def test_no_radar_packs_back_to_back_at_window_start_ap1_first():
    raw = {
        "window": {"start": 0, "end": 60},
        "radar": None,
        "aps": [
            {"id": "ap1", "name": "A", "start": 0, "end": 60,
             "current_channel": 1, "target_channel": 6, "listen_sec": 2},
            {"id": "ap2", "name": "B", "start": 0, "end": 60,
             "current_channel": 11, "target_channel": 36, "listen_sec": 2},
        ],
    }
    res = CE.plan_channel(raw)
    assert res["feasible"]
    order = [(a["id"], a["listen_start"], a["switch_at"]) for a in res["plan"]["aps"]]
    assert order == [("ap1", 0, 2), ("ap2", 2, 4)]


def test_ordering_can_rescue_radar_on_channel_abandoned_before_alert():
    """雷达 ch11@1 卡在 AP-B 当前信道上：A 先听会让 B 在 t=1 兜底时撞封禁；
    改为 B 先监听（t=0–1）、A 再监听（t=2–3）即可合规——穷举必须找到该顺序。"""
    raw = {
        "window": {"start": 0, "end": 20},
        "radar": {"channel": 11, "at": 1},
        "aps": [
            {"id": "ap1", "name": "A", "start": 0, "end": 60,
             "current_channel": 1, "target_channel": 6, "listen_sec": 2},
            {"id": "ap2", "name": "B", "start": 0, "end": 60,
             "current_channel": 11, "target_channel": 36, "listen_sec": 2},
        ],
    }
    res = CE.plan_channel(raw)
    assert res["feasible"], res["reasons"]
    assert res["plan"]["listen_order"] == ["ap2", "ap1"]
    by_id = {a["id"]: a for a in res["plan"]["aps"]}
    assert (by_id["ap2"]["listen_start"], by_id["ap2"]["switch_at"]) == (0, 2)
    assert (by_id["ap1"]["listen_start"], by_id["ap1"]["switch_at"]) == (2, 4)
    # B 在 t=0 即开始监听，没有 ch11 原信道发射秒；切换后全程在目标 ch36 发射。
    # 雷达 ch11@1 因此与本安排完全无关（合规核对项已验证封禁区间无 ch11 使用）。
    b_periods = {(p["channel"], p["start"], p["end"]) for p in by_id["ap2"]["tx_periods"]}
    assert b_periods == {(36, 2, 60)}
    assert all(c["ok"] for c in res["checks"])


def test_radar_early_on_target_makes_listen_impossible():
    raw = {
        "window": {"start": 10, "end": 50},
        "radar": {"channel": 6, "at": 12},
        "aps": [
            {"id": "ap1", "name": "A", "start": 0, "end": 60,
             "current_channel": 1, "target_channel": 6, "listen_sec": 5},
            {"id": "ap2", "name": "B", "start": 0, "end": 60,
             "current_channel": 11, "target_channel": 36, "listen_sec": 2},
        ],
    }
    res = CE.plan_channel(raw)
    assert not res["feasible"]
    assert any("最早" in r and "封禁" in r for r in res["reasons"])


def test_window_shorter_than_listen_is_infeasible():
    raw = {
        "window": {"start": 10, "end": 12},  # 长度 2
        "radar": None,
        "aps": [
            {"id": "ap1", "name": "A", "start": 0, "end": 60,
             "current_channel": 1, "target_channel": 6, "listen_sec": 5},
            {"id": "ap2", "name": "B", "start": 0, "end": 60,
             "current_channel": 11, "target_channel": 36, "listen_sec": 1},
        ],
    }
    res = CE.plan_channel(raw)
    assert not res["feasible"]
    assert any("只有 2 秒可容纳监听块" in r and "监听时长为 5s" in r for r in res["reasons"])


def test_two_long_listens_cannot_fit_without_overlap():
    """两台各监听 8s、窗口只有 [0,10]：两个块不可能不重叠，组合级诊断须说明。"""
    raw = {
        "window": {"start": 0, "end": 10},
        "radar": None,
        "aps": [
            {"id": "ap1", "name": "A", "start": 0, "end": 60,
             "current_channel": 1, "target_channel": 6, "listen_sec": 8},
            {"id": "ap2", "name": "B", "start": 0, "end": 60,
             "current_channel": 11, "target_channel": 36, "listen_sec": 8},
        ],
    }
    res = CE.plan_channel(raw)
    assert not res["feasible"]
    assert res["search"]["candidate_pairs"] == 3 * 3  # 起点 0..2
    assert any("重叠" in r for r in res["reasons"])


def test_disjoint_ap_windows_fail_window_end_for_both():
    """沿用扫码默认示例的互斥可用时段 [0,12]/[14,60]：任何共同窗口末都不可能
    让两台同时可用，故无解且原因指向窗口末可用性。"""
    raw = {
        "window": {"start": 0, "end": 60},
        "radar": None,
        "aps": [
            {"id": "ap1", "name": "内侧 A", "start": 0, "end": 12,
             "current_channel": 1, "target_channel": 6, "listen_sec": 2},
            {"id": "ap2", "name": "外侧 B", "start": 14, "end": 60,
             "current_channel": 11, "target_channel": 36, "listen_sec": 2},
        ],
    }
    res = CE.plan_channel(raw)
    assert not res["feasible"]
    joined = "\n".join(res["reasons"])
    assert "窗口末第 60s" in joined and "不在其可用时段" in joined


def test_availability_stagger_forces_listens_into_overlap():
    """A 可用 [0,30]、B 可用 [20,60]，共同窗口 [0,30]：
    早期时段 B 不可用，A 不能在那里监听（无人兜底）；两台的紧凑安排必须
    落在重叠区 [20,30] 内——穷举把 A 的监听放在 20–21、B 放在 22–23。"""
    raw = {
        "window": {"start": 0, "end": 30},
        "radar": None,
        "aps": [
            {"id": "ap1", "name": "内侧 A", "start": 0, "end": 30,
             "current_channel": 1, "target_channel": 6, "listen_sec": 2},
            {"id": "ap2", "name": "外侧 B", "start": 20, "end": 60,
             "current_channel": 11, "target_channel": 36, "listen_sec": 2},
        ],
    }
    res = CE.plan_channel(raw)
    assert res["feasible"], res["reasons"]
    by_id = {a["id"]: a for a in res["plan"]["aps"]}
    assert (by_id["ap1"]["listen_start"], by_id["ap1"]["switch_at"]) == (20, 22)
    assert (by_id["ap2"]["listen_start"], by_id["ap2"]["switch_at"]) == (22, 24)
    assert all(c["ok"] for c in res["checks"])


def test_window_end_outside_ap_availability_is_infeasible_even_if_overlap_exists():
    """两 AP 时段有重叠，但共同窗口末 60 超出 A 的可用结束 30：
    窗口末 A 无法在目标信道发射 → 无解（沿用可用时段的硬约束）。"""
    raw = {
        "window": {"start": 0, "end": 60},
        "radar": None,
        "aps": [
            {"id": "ap1", "name": "内侧 A", "start": 0, "end": 30,
             "current_channel": 1, "target_channel": 6, "listen_sec": 2},
            {"id": "ap2", "name": "外侧 B", "start": 20, "end": 60,
             "current_channel": 11, "target_channel": 36, "listen_sec": 2},
        ],
    }
    res = CE.plan_channel(raw)
    assert not res["feasible"]
    assert any("窗口末第 60s" in r and "内侧 A" in r for r in res["reasons"])


# ---------------------------------------------------------------------------
# 输入校验
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,message", [
    (None, "JSON 对象"),
    ({"window": {"start": 0, "end": 60}, "aps": []}, "两个接入点"),
    ({"window": {"start": 0, "end": 60}, "aps": [
        {"id": "a", "start": 0, "end": 60, "current_channel": 1, "target_channel": 2, "listen_sec": 1},
        {"id": "b", "start": 0, "end": 60, "current_channel": 1, "target_channel": 2, "listen_sec": 1},
        {"id": "c", "start": 0, "end": 60, "current_channel": 1, "target_channel": 2, "listen_sec": 1}]},
     "两个接入点"),
    ({"window": {"start": 5, "end": 2}, "aps": [
        {"id": "a", "start": 0, "end": 60, "current_channel": 1, "target_channel": 2, "listen_sec": 1},
        {"id": "b", "start": 0, "end": 60, "current_channel": 1, "target_channel": 2, "listen_sec": 1}]},
     "晚于结束"),
    ({"window": {"start": 0, "end": 60}, "radar": {"channel": 300, "at": 1}, "aps": [
        {"id": "a", "start": 0, "end": 60, "current_channel": 1, "target_channel": 2, "listen_sec": 1},
        {"id": "b", "start": 0, "end": 60, "current_channel": 1, "target_channel": 2, "listen_sec": 1}]},
     "雷达告警信道"),
    ({"window": {"start": 0, "end": 60}, "radar": {"channel": 5, "at": 61}, "aps": [
        {"id": "a", "start": 0, "end": 60, "current_channel": 1, "target_channel": 2, "listen_sec": 1},
        {"id": "b", "start": 0, "end": 60, "current_channel": 1, "target_channel": 2, "listen_sec": 1}]},
     "雷达告警发生秒"),
    ({"window": {"start": 0, "end": 60}, "aps": [
        {"id": "a", "start": 0, "end": 60, "current_channel": 0, "target_channel": 2, "listen_sec": 1},
        {"id": "b", "start": 0, "end": 60, "current_channel": 1, "target_channel": 2, "listen_sec": 1}]},
     "当前信道"),
    ({"window": {"start": 0, "end": 60}, "aps": [
        {"id": "a", "start": 0, "end": 60, "current_channel": 1, "target_channel": 2, "listen_sec": 0},
        {"id": "b", "start": 0, "end": 60, "current_channel": 1, "target_channel": 2, "listen_sec": 1}]},
     "监听时长"),
    ({"window": {"start": 0, "end": 60}, "aps": [
        {"id": "a", "start": 5, "end": 2, "current_channel": 1, "target_channel": 2, "listen_sec": 1},
        {"id": "b", "start": 0, "end": 60, "current_channel": 1, "target_channel": 2, "listen_sec": 1}]},
     "可用开始"),
])
def test_invalid_channel_config(raw, message):
    with pytest.raises(CE.ConfigError, match=message):
        CE.normalize_channel_config(raw)


def test_field_aliases_accepted():
    """前端/API 可能使用的别名字段都能归一化。"""
    raw = {
        "change_window": [3, 30],
        "radar": {"ch": 7, "time": 25},
        "aps": [
            {"id": "ap1", "name": "A", "windows": [[0, 60]],
             "cur_channel": 1, "tgt_channel": 7, "listen_duration": 3},
            {"id": "ap2", "name": "B", "windows": [[0, 60]],
             "cur_channel": 11, "tgt_channel": 36, "listen_seconds": 2},
        ],
    }
    cfg = CE.normalize_channel_config(raw)
    assert cfg["window"] == [3, 30]
    assert cfg["radar"] == {"channel": 7, "at": 25}
    assert cfg["aps"][0]["cur"] == 1 and cfg["aps"][0]["tgt"] == 7 and cfg["aps"][0]["listen"] == 3
    assert cfg["aps"][1]["listen"] == 2


def test_solve_is_deterministic():
    r1 = CE.plan_channel(CE.DEFAULT_CHANNEL_CONFIG)
    r2 = CE.plan_channel(CE.DEFAULT_CHANNEL_CONFIG)
    assert r1["plan"]["aps"][0]["listen_start"] == r2["plan"]["aps"][0]["listen_start"]
    assert r1["plan"]["aps"][1]["switch_at"] == r2["plan"]["aps"][1]["switch_at"]


# ---------------------------------------------------------------------------
# 最优/完备性：与独立穷举 oracle 对拍随机小配置
# ---------------------------------------------------------------------------

def _oracle_exists(cfg):
    """独立 oracle：枚举全部开始秒，按自己的一套判定返回是否存在合规安排。"""
    H = cfg["horizon"]
    w0, w1 = cfg["window"]
    radar = cfg["radar"]
    aps = cfg["aps"]

    def avail(ap, t):
        return any(ws <= t <= we for ws, we in ap["windows"])

    def blocked(ch, t):
        return radar is not None and ch == radar["channel"] and t >= radar["at"]

    for s0 in range(H + 1):
        for s1 in range(H + 1):
            starts = [s0, s1]
            ok = True
            for i, ap in enumerate(aps):
                L = ap["listen"]
                s = starts[i]
                c = s + L
                if s < w0 or c > w1:
                    ok = False
                    break
                for t in range(s, c):
                    if not avail(ap, t) or blocked(ap["tgt"], t):
                        ok = False
                        break
                if not ok:
                    break
                if not avail(ap, w1) or blocked(ap["tgt"], w1):
                    ok = False
                    break
            if not ok:
                continue
            for i in range(2):
                j = 1 - i
                api, apj = aps[i], aps[j]
                si, Li = starts[i], api["listen"]
                sj, Lj = starts[j], apj["listen"]
                cj = sj + Lj
                for t in range(si, si + Li):
                    if sj <= t < cj:  # 兜底 AP 自己在监听 → 重叠
                        ok = False
                        break
                    chj = apj["cur"] if t < sj else apj["tgt"]
                    if not avail(apj, t) or blocked(chj, t):
                        ok = False
                        break
                if not ok:
                    break
            if ok:
                return True
    return False


def test_channel_solver_matches_independent_bruteforce_random():
    rng = random.Random(20261204)
    for case in range(200):
        H = rng.choice([8, 10, 12, 14])
        w0 = rng.randint(0, H)
        w1 = rng.randint(w0, H)
        aps = []
        for i in range(2):
            ws = rng.randint(0, H)
            we = rng.randint(ws, H)
            aps.append({
                "id": f"ap{i+1}", "name": f"AP{i+1}",
                "start": ws, "end": we,
                "current_channel": rng.randint(1, 5),
                "target_channel": rng.randint(1, 5),
                "listen_sec": rng.randint(1, 3),
            })
        radar = None
        if rng.random() < 0.7:
            radar = {"channel": rng.randint(1, 5), "at": rng.randint(0, H)}
        raw = {"window": {"start": w0, "end": w1}, "radar": radar, "aps": aps}

        cfg = CE.normalize_channel_config(raw)
        cfg["horizon"] = H  # 小规模对拍
        res = CE.solve_channel(cfg)
        oracle = _oracle_exists(cfg)
        assert res["feasible"] == oracle, (
            f"case {case}: engine={res['feasible']} oracle={oracle} raw={raw}")
        if res["feasible"]:
            # 引擎选出的安排必须确实被 oracle 规则接受（再用 oracle 的逐秒逻辑复核）
            plan = res["plan"]
            starts = {a["id"]: a["listen_start"] for a in plan["aps"]}
            assert _oracle_accepts_starts(cfg, starts)
            assert all(c["ok"] for c in res["checks"])


def _oracle_accepts_starts(cfg, starts):
    H = cfg["horizon"]
    w0, w1 = cfg["window"]
    radar = cfg["radar"]
    aps = cfg["aps"]

    def avail(ap, t):
        return any(ws <= t <= we for ws, we in ap["windows"])

    def blocked(ch, t):
        return radar is not None and ch == radar["channel"] and t >= radar["at"]

    for i, ap in enumerate(aps):
        L = ap["listen"]
        s = starts[ap["id"]]
        c = s + L
        if s < w0 or c > w1:
            return False
        for t in range(s, c):
            if not avail(ap, t) or blocked(ap["tgt"], t):
                return False
        if not avail(ap, w1) or blocked(ap["tgt"], w1):
            return False
    for i in range(2):
        api = aps[i]
        apj = aps[1 - i]
        si, Li = starts[api["id"]], api["listen"]
        sj, Lj = starts[apj["id"]], apj["listen"]
        cj = sj + Lj
        for t in range(si, si + Li):
            if sj <= t < cj:
                return False
            chj = apj["cur"] if t < sj else apj["tgt"]
            if not avail(apj, t) or blocked(chj, t):
                return False
    return True
