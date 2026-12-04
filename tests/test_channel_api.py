"""换信道演练的 Flask 路由与页面契约测试（Flask test client，无需端口）。"""
import json

import pytest

from app import create_app
import channelengine as CE
import simengine as E


@pytest.fixture()
def client():
    app = create_app()
    app.testing = True
    with app.test_client() as c:
        yield c


def test_index_page_contains_channel_mode_controls(client):
    html = client.get("/").get_data(as_text=True)
    for marker in [
        'id="tabChannel"', 'id="channelForm"', 'id="channelConfigPanel"',
        'id="channelResultPanel"', 'id="chWinStart"', 'id="chWinEnd"',
        'id="chRadarOn"', 'id="chRadarChannel"', 'id="chRadarAt"',
        'id="channelPlanBtn"', 'id="chExampleFeasibleBtn"', 'id="chExampleConflictBtn"',
        'class="ch-cur"', 'class="ch-tgt"', 'class="ch-listen"',
        'id="channel-default-config"', 'id="channel-conflict-config"',
        'static/js/channel.js', "/api/channel-plan",
        # 原有扫码模式的关键控件仍然存在
        'id="configForm"', 'id="timelineList"', 'id="gantt"', "/api/plan",
    ]:
        assert marker in html, f"首页缺少标记：{marker}"
    # 两种演练共用同一组 AP 卡片（各两张）
    assert html.count('class="ap-card"') == 2
    # 标题保留原扫码演练叙事
    assert "冷库门 Wi-Fi 换接入点" in html


def test_channel_defaults_endpoint(client):
    data = client.get("/api/channel-defaults").get_json()
    assert data["ok"] is True
    assert len(data["config"]["aps"]) == 2
    assert data["config"]["radar"] == {"channel": 6, "at": 20}
    assert data["conflict"]["radar"]["at"] == 5
    # 嵌套别名
    assert client.get("/api/channel/defaults").status_code == 200


def test_channel_deep_link_page(client):
    resp = client.get("/channel")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'id="tabChannel"' in html and "channel.js" in html


def test_channel_plan_feasible_endpoint(client):
    resp = client.post("/api/channel-plan", json=CE.DEFAULT_CHANNEL_CONFIG)
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True and data["feasible"] is True
    assert data["plan"]["listen_order"] == ["ap1", "ap2"]
    a1 = data["plan"]["aps"][0]
    assert (a1["listen_start"], a1["switch_at"]) == (4, 7)
    assert data["tx_windows"]["ap1"] == [[0, 3], [7, 19]]
    assert data["tx_windows"]["ap2"] == [[0, 6], [11, 60]]
    assert len(data["plan"]["timeline"]) == 61
    assert all(c["ok"] for c in data["checks"])
    # 归一化后的配置回显
    assert data["config"]["window"] == {"start": 4, "end": 18}


def test_channel_plan_conflict_returns_reasons_not_4xx(client):
    """无解是合法计算结果：HTTP 200 + feasible=false + 中文原因，前端保留原配置。"""
    resp = client.post("/api/channel-plan", json=CE.CHANNEL_CONFLICT_CONFIG)
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True and data["feasible"] is False
    assert data["plan"] is None
    assert "雷达" in data["reason"] and "ch6" in data["reason"]
    assert len(data["reasons"]) >= 2
    assert data["search"]["feasible_pairs"] == 0


def test_channel_plan_validation_error_400(client):
    bad = json.loads(json.dumps(CE.DEFAULT_CHANNEL_CONFIG))
    bad["window"]["end"] = 99
    resp = client.post("/api/channel-plan", json=bad)
    assert resp.status_code == 400
    data = resp.get_json()
    assert data["ok"] is False and "60" in data["error"]

    bad2 = json.loads(json.dumps(CE.DEFAULT_CHANNEL_CONFIG))
    bad2["aps"][0]["listen_sec"] = 0
    assert client.post("/api/channel-plan", json=bad2).status_code == 400


def test_channel_plan_alias_route(client):
    resp = client.post("/api/channel/plan", json=CE.DEFAULT_CHANNEL_CONFIG)
    assert resp.status_code == 200
    assert resp.get_json()["feasible"] is True


def test_tx_windows_can_rerun_scan_plan(client):
    """换信道产出的实际发射时段作为 AP windows 提交 /api/plan，链路通畅。"""
    ch = client.post("/api/channel-plan", json=CE.DEFAULT_CHANNEL_CONFIG).get_json()
    scan_cfg = json.loads(json.dumps(E.DEFAULT_CONFIG))
    scan_cfg["aps"] = [
        {**ap, "windows": ch["tx_windows"][ap["id"]]} for ap in scan_cfg["aps"]
    ]
    resp = client.post("/api/plan", json=scan_cfg)
    assert resp.status_code == 200
    plan = resp.get_json()
    assert plan["ok"] is True
    assert plan["config"]["aps"][0]["windows"] == [[0, 3], [7, 19]]
    assert plan["config"]["aps"][1]["windows"] == [[0, 6], [11, 60]]
    assert plan["stats"]["total_records"] == 10
    # 该组发射时段下 10 笔均可在期限内送达（DP 全局最优）
    assert plan["stats"]["on_time"] == 10
