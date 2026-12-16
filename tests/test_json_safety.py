"""API 响应 JSON 合规守护：非有限浮点不得导致 500，统一净化为 None。

背景：starlette JSONResponse 用 json.dumps(allow_nan=False)，NaN/±Inf 会抛
ValueError 使整个请求 500。计算型端点（回测/稳健性/撮合）在极端数据下可能产生
非有限值。本测试守护两道防线：源头 _fmt_num 与全局 SafeJSONResponse。
"""
from __future__ import annotations

import json
import math

import numpy as np

from web.api.main import SafeJSONResponse, _fmt_num


def test_fmt_num_returns_none_for_nonfinite():
    """源头净化：_fmt_num 遇到 NaN/±Inf 返回 None，前端按「—」展示。"""
    for bad in (float("nan"), float("inf"), float("-inf"), np.float64("nan")):
        assert _fmt_num(bad) is None
    assert _fmt_num(None) is None
    assert _fmt_num("not-a-number") is None


def test_fmt_num_keeps_finite_values():
    assert _fmt_num(0.123456, 4) == 0.1235
    assert _fmt_num(-0.05, 4) == -0.05
    assert _fmt_num(0) == 0


def test_safe_json_response_scrubs_nested_nonfinite():
    """兜底净化：嵌套 dict/list 中的 NaN/±Inf 与 numpy 标量都被转为 None。"""
    payload = {
        "metrics": {"sharpe": float("nan"), "ret": 0.12, "dd": float("-inf")},
        "series": [1.0, np.float64("inf"), None],
        "nested": [{"v": float("nan")}],
        "text": "keep me",
    }
    body = SafeJSONResponse(content=payload).body
    parsed = json.loads(body)  # 标准解析器：若含 NaN 会失败
    assert parsed["metrics"]["sharpe"] is None
    assert parsed["metrics"]["ret"] == 0.12
    assert parsed["metrics"]["dd"] is None
    assert parsed["series"] == [1.0, None, None]
    assert parsed["nested"][0]["v"] is None
    assert parsed["text"] == "keep me"


def test_safe_json_response_numpy_integer_becomes_python_int():
    """numpy 整数标量经 .item() 归一，避免 json 无法序列化 np.int64。"""
    body = SafeJSONResponse(content={"n": np.int64(7), "flag": np.bool_(True)}).body
    parsed = json.loads(body)
    assert parsed["n"] == 7
    assert parsed["flag"] is True
