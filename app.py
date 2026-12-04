"""Flask 演练页应用：冷库门 Wi-Fi 换接入点扫码逾期推演 + 两台 AP 换信道协调。

路由
----
GET  /                        演练页面（扫码初排/失败续排 + 换信道协调两个模式）
GET  /api/health              健康检查
GET  /api/defaults            扫码内置示例配置
POST /api/plan                扫码配置 → 按时送达最多的初排（时间线/清单）
POST /api/reschedule          对当前计划中某次关联注入失败，从失败时刻续排
GET  /api/channel-defaults    换信道演练内置可行示例与告警冲突（无解）示例
POST /api/channel-plan        换信道配置 → 一套合规安排（监听/切换/实际发射时段）
                              或 feasible=false 的无解原因说明
"""

from __future__ import annotations

import logging
from typing import Any

from flask import Flask, jsonify, render_template, request

from channelengine import (
    CHANNEL_CONFLICT_CONFIG,
    DEFAULT_CHANNEL_CONFIG,
    plan_channel,
)
from simengine import (
    DEFAULT_CONFIG,
    ConfigError,
    normalize_config,
    plan_initial,
    reschedule_at,
)

logger = logging.getLogger("coldstore-drill")


def create_app() -> Flask:
    app = Flask(__name__)
    # 中文直接输出（Flask 3 的 JSON Provider 配置方式）
    app.json.ensure_ascii = False

    @app.get("/")
    def index() -> str:
        return render_template(
            "index.html",
            default_config=DEFAULT_CONFIG,
            channel_default=DEFAULT_CHANNEL_CONFIG,
            channel_conflict=CHANNEL_CONFLICT_CONFIG,
        )

    @app.get("/channel")
    def channel_page() -> str:
        """换信道模式的直达入口（渲染同一演练页，前端按路径自动切到换信道页签）。"""
        return render_template(
            "index.html",
            default_config=DEFAULT_CONFIG,
            channel_default=DEFAULT_CHANNEL_CONFIG,
            channel_conflict=CHANNEL_CONFLICT_CONFIG,
        )

    @app.get("/api/health")
    def health() -> tuple[Any, int]:
        return jsonify({"ok": True, "service": "coldstore-wifi-drill"}), 200

    @app.get("/api/defaults")
    def defaults() -> tuple[Any, int]:
        return jsonify({"ok": True, "config": DEFAULT_CONFIG}), 200

    @app.get("/api/channel-defaults")
    def channel_defaults() -> tuple[Any, int]:
        return jsonify(
            {
                "ok": True,
                "config": DEFAULT_CHANNEL_CONFIG,
                "conflict": CHANNEL_CONFLICT_CONFIG,
            }
        ), 200

    @app.get("/api/channel/defaults")
    def channel_defaults_alias() -> tuple[Any, int]:
        return channel_defaults()

    def _channel_plan_response() -> tuple[Any, int]:
        raw = request.get_json(silent=True)
        try:
            result = plan_channel(raw)
        except ConfigError as exc:  # channelengine 的配置错误复用 simengine.ConfigError
            return jsonify({"ok": False, "error": str(exc)}), 400
        except Exception:  # noqa: BLE001 - 演练工具需要把错误结构化返回页面
            logger.exception("换信道安排计算失败")
            return jsonify({"ok": False, "error": "换信道安排计算失败，请检查输入"}), 500
        return jsonify(result), 200

    @app.post("/api/channel-plan")
    def api_channel_plan() -> tuple[Any, int]:
        return _channel_plan_response()

    # 嵌套路径别名，方便按 REST 习惯对接
    @app.post("/api/channel/plan")
    def api_channel_plan_alias() -> tuple[Any, int]:
        return _channel_plan_response()

    @app.post("/api/plan")
    def api_plan() -> tuple[Any, int]:
        raw = request.get_json(silent=True)
        try:
            cfg = normalize_config(raw)
            result = plan_initial(cfg)
        except ConfigError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        except Exception:  # noqa: BLE001 - 演练工具需要把错误结构化返回页面
            logger.exception("初排计算失败")
            return jsonify({"ok": False, "error": "初排计算失败，请检查输入"}), 500
        return jsonify({"ok": True, "config": cfg, **result}), 200

    @app.post("/api/reschedule")
    def api_reschedule() -> tuple[Any, int]:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"ok": False, "error": "请求体必须是 JSON 对象"}), 400
        try:
            cfg = normalize_config(body.get("config"))
            joins = body.get("joins")
            assoc_id = body.get("assoc_id")
            if not isinstance(joins, list) or not joins:
                raise ConfigError("缺少当前计划的 joins 接入序列")
            result = reschedule_at(cfg, joins, assoc_id)
        except ConfigError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        except Exception:  # noqa: BLE001
            logger.exception("失败续排计算失败")
            return jsonify({"ok": False, "error": "失败续排计算失败，请检查输入"}), 500
        return jsonify({"ok": True, "config": cfg, **result}), 200

    return app


app = create_app()


if __name__ == "__main__":
    # 本地自测直接运行；容器内使用 gunicorn（见 Dockerfile / docker-compose.yml）
    app.run(host="0.0.0.0", port=5000, debug=False)
