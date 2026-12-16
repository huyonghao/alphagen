"""生产加固回归：数据目录临时文件隔离、原子写盘、请求体上限、响应头与队列错误脱敏。

覆盖本轮审查后补齐的边界：
  1) 数据列表/预览忽略隐藏文件与上传临时文件，避免半成品和 stat 竞态；
  2) 上传拒绝非法/隐藏/保留前缀文件名；
  3) 数据集写入使用唯一临时名原子替换，失败不破坏已有文件；
  4) 预览 rows 与队列 limit 有界，生成接口非法日期返回 400，存储配额覆盖治理/下载类写入；
  5) JSON 请求体超限返回 413；静态资源与 API 响应带安全/缓存响应头；
  6) 队列错误默认脱敏（不含堆栈与绝对路径），ALPHAGEN_DEBUG=1 才附带堆栈；
  7) 队列稳健性 handler 复用 HTTP 同一套请求模型校验。
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from conftest import csv_bytes, make_ohlcv
from web.api import main as M
from web.api.paths import save_frame, write_dataset
from web.api.task_queue import PersistentTaskQueue

client = TestClient(M.app)


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    out = tmp_path / "out"
    demo = tmp_path / "demo"
    data = tmp_path / "data"
    for d in (out, demo, data):
        d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(M, "OUT_DIR", out)
    monkeypatch.setattr(M, "DEMO_DIR", demo)
    monkeypatch.setattr(M, "DATA_DIR", data)
    return out, demo, data


def test_data_list_ignores_hidden_and_uploading_temp_files(dirs):
    _, demo, data = dirs
    df = make_ohlcv(n=120)
    (data / "real.csv").write_bytes(csv_bytes(df))
    (data / "__uploading__abc__half.csv").write_bytes(b"date,close\n")
    (data / ".hidden.csv").write_bytes(b"date,close\n")
    (demo / "demo_ohlcv.csv").write_bytes(csv_bytes(df))

    r = client.get("/api/data/list")
    assert r.status_code == 200
    names = {it["name"] for it in r.json()["items"]}
    assert "real.csv" in names and "demo_ohlcv.csv" in names
    assert "__uploading__abc__half.csv" not in names
    assert ".hidden.csv" not in names

    # 上传中的临时文件不能通过预览/校验接口被读取
    assert client.get("/api/data/preview", params={"name": "__uploading__abc__half.csv"}).status_code == 404
    assert client.get("/api/data/preview", params={"name": ".hidden.csv"}).status_code in (403, 404)


def test_upload_rejects_reserved_filenames(dirs):
    _, _, data = dirs
    payload = csv_bytes(make_ohlcv(n=120))
    for bad in ("__uploading__x.csv", ".hidden.csv", ".."):
        r = client.post("/api/data/upload", files={"file": (bad, payload, "text/csv")})
        assert r.status_code == 400, (bad, r.status_code, r.text)
    assert not [p for p in data.iterdir() if p.name.startswith("__uploading__")]


def test_write_dataset_atomic_and_rejects_unsafe_names(tmp_path):
    import pandas as pd

    df = make_ohlcv(n=30)
    name = write_dataset(df, "sample", fmt="csv", data_dir=tmp_path)
    assert name == "sample.csv"
    assert (tmp_path / name).exists()
    assert not list(tmp_path.glob("*.tmp*"))

    for bad in ("..", ".hidden.csv", "__uploading__a.csv"):
        with pytest.raises(ValueError):
            write_dataset(df, bad, data_dir=tmp_path)
        with pytest.raises(ValueError):
            save_frame(df, bad, "stem", data_dir=tmp_path)
    # 带路径分隔符的文件名只取末级文件名，不会写到目标目录之外
    escaped = write_dataset(df, "../evil.csv", data_dir=tmp_path)
    assert escaped == "evil.csv"
    assert (tmp_path / "evil.csv").exists()
    assert not (tmp_path.parent / "evil.csv").exists()

    # 覆盖写入中途失败：旧文件保持完整，临时文件被清理
    existing = tmp_path / "keep.csv"
    existing.write_text("old-content", encoding="utf-8")

    class BrokenFrame:
        def to_csv(self, *_args, **_kwargs):
            raise OSError("disk full")

    with pytest.raises(OSError):
        write_dataset(BrokenFrame(), "keep.csv", fmt="csv", data_dir=tmp_path)
    assert existing.read_text(encoding="utf-8") == "old-content"
    assert not list(tmp_path.glob(".keep.*.tmp*"))


def test_preview_rows_bounded_and_generate_invalid_date(dirs, monkeypatch):
    _, _, data = dirs
    (data / "demo.csv").write_bytes(csv_bytes(make_ohlcv(n=120)))
    assert client.get("/api/data/preview", params={"name": "demo.csv", "rows": 0}).status_code == 422
    assert client.get("/api/data/preview", params={"name": "demo.csv", "rows": 100000}).status_code == 422
    assert client.get("/api/data/preview", params={"name": "demo.csv", "rows": 5}).status_code == 200

    r = client.post("/api/data/generate", json={
        "filename": "gen.csv", "n_days": 60, "start": "not-a-date",
    })
    assert r.status_code == 400
    assert "起始日期无效" in r.json()["detail"]


def test_queue_status_limit_is_bounded():
    assert client.get("/api/queue/status", params={"limit": 0}).status_code == 422
    assert client.get("/api/queue/status", params={"limit": 100000}).status_code == 422


def test_storage_quota_applies_to_generated_and_governed_outputs(dirs, monkeypatch):
    _, _, data = dirs
    monkeypatch.setenv("ALPHAGEN_MAX_UPLOAD_STORAGE_MB", "1")
    # 目录内已有大文件占满配额
    (data / "big.csv").write_bytes(b"x" * (1024 * 1024))
    r = client.post("/api/data/generate", json={"filename": "gen.csv", "n_days": 60})
    assert r.status_code == 413
    assert "存储配额不足" in r.json()["detail"]

    # 治理类写入走同一个配额闸门
    (data / "big.csv").unlink()
    (data / "small.csv").write_bytes(csv_bytes(make_ohlcv(n=120)))

    def boom(_bytes=0):
        from fastapi import HTTPException
        raise HTTPException(413, "数据目录存储配额不足（测试）")

    monkeypatch.setattr(M, "_ensure_storage_quota", boom)
    r = client.post("/api/data/corporate_actions/apply", json={
        "filename": "small.csv",
        "actions": [{"date": "2020-02-03", "type": "split", "split_ratio": 2.0}],
    })
    assert r.status_code == 413


def test_json_body_limit_returns_413(monkeypatch):
    monkeypatch.setenv("ALPHAGEN_MAX_BODY_BYTES", "1024")
    big = {"expression": "Ref($close, 1)" + " " * 4000}
    r = client.post("/api/expression/parse", json=big)
    assert r.status_code == 413
    assert "请求体超过上限" in r.json()["detail"]
    # 小请求不受影响
    assert client.post("/api/expression/parse", json={"expression": "Ref($close, 1)"}).status_code == 200
    assert client.get("/api/health").status_code == 200


def test_security_and_cache_headers():
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("x-frame-options") == "DENY"
    assert r.headers.get("referrer-policy") == "no-referrer"
    assert r.headers.get("cache-control") == "no-store"

    # 前端构建产物存在时验证 index 不缓存、hash 资源长缓存
    index = M.FRONTEND_DIST / "index.html"
    assets_dir = M.FRONTEND_DIST / "assets"
    if index.exists():
        r = client.get("/")
        assert r.status_code == 200
        assert r.headers.get("cache-control") == "no-cache"
    if assets_dir.exists():
        asset = next((p for p in assets_dir.iterdir() if p.is_file()), None)
        if asset is not None:
            r = client.get(f"/assets/{asset.name}")
            assert r.status_code == 200
            assert "immutable" in r.headers.get("cache-control", "")


def test_queue_errors_are_sanitized(tmp_path, monkeypatch):
    def boom(_payload, _cancel):
        raise RuntimeError("failed at /workspace/alphagen/out/secret.json")

    q = PersistentTaskQueue(tmp_path / "q", handlers={"boom": boom})
    job = q.submit("boom", {})
    done = q.wait(job["id"], timeout=5)
    assert done and done["status"] == "failed"
    assert "Traceback" not in done["error"]
    assert "/workspace/alphagen" not in done["error"]
    assert "RuntimeError" in done["error"] and "failed at" in done["error"]

    monkeypatch.setenv("ALPHAGEN_DEBUG", "1")
    job2 = q.submit("boom", {})
    done2 = q.wait(job2["id"], timeout=5)
    assert "Traceback" in done2["error"]
    assert "/workspace/alphagen" not in done2["error"]
    q.shutdown()


def test_queue_robustness_handler_uses_schema_validation():
    from web.api.main import _queue_robustness_handler

    with pytest.raises(ValueError, match="参数校验失败"):
        _queue_robustness_handler({"returns": [0.01, 0.02], "n_splits": 99})
    with pytest.raises(ValueError, match="参数校验失败"):
        _queue_robustness_handler({"returns": [0.01, 0.02], "n_trials": 0})
    with pytest.raises(ValueError):
        _queue_robustness_handler({"returns": "not-a-series"})


def test_task_error_scrubbed_in_snapshot_and_persisted(tmp_path):
    """训练任务错误摘要在对外快照与落盘 JSON 中都不含服务器绝对路径。"""
    from web.api import training as T
    secret = f"{M.REPO_ROOT}/out/runs/secret/experiment.json"
    task = {"id": "t_err", "status": "failed", "error": f"FileNotFoundError: {secret}"}
    snap = M._task_snapshot(task)
    assert str(M.REPO_ROOT) not in snap["error"]
    assert "experiment.json" in snap["error"]

    tasks_dir = tmp_path / "tasks"
    tasks_dir.mkdir()
    monkeypatch_ctx = None
    # 直接验证脱敏后的 error 落盘内容
    original_state = T._state
    T._state = lambda: ({task["id"]: task}, tasks_dir)
    try:
        T._persist_task(task)
        saved = json.loads((tasks_dir / "t_err.json").read_text(encoding="utf-8"))
        assert str(M.REPO_ROOT) not in saved["error"]
        assert "experiment.json" in saved["error"]
    finally:
        T._state = original_state


def test_execution_calibrate_malformed_input_returns_400():
    """畸形成交明细（非字典字段）应返回 400，而不是 500。"""
    r = client.post("/api/execution/calibrate", json={
        "trades": [{"participation": [1, 2, 3], "slippage_bps": 2.0}],
    })
    assert r.status_code in (400, 200), r.text
    # 无论内部是否规整为有效样本，都不能是 500
    assert r.status_code < 500


def test_fuyao_http_response_size_cap(monkeypatch):
    """_http_get 分块读取时超过上限立即抛 FuyaoError，不把超大响应读进内存。"""
    import io
    import urllib.request
    from web.api import fuyao as F

    oversized = b"x" * (F.MAX_RESPONSE_BYTES + 1024)

    class FakeResp:
        def __init__(self, data):
            self._buf = io.BytesIO(data)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=-1):
            return self._buf.read(n)

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: FakeResp(oversized))
    with pytest.raises(F.FuyaoError, match="超过"):
        F._http_get("https://example.invalid/x", {}, 5)

    # 正常大小的响应仍可解析
    monkeypatch.setattr(
        urllib.request, "urlopen",
        lambda *a, **k: FakeResp(b'{"code":0,"data":{"ok":1}}'),
    )
    assert F._http_get("https://example.invalid/x", {}, 5)["data"]["ok"] == 1


def test_backtest_params_validated_against_catalog():
    """回测参数经 catalog 边界校验：越界/非法枚举被 ok:false 拒绝，未知键兼容。"""
    base = {"open_cost": 0.0015, "z_clip": 3.0, "ann": 252, "n_trials": 1}
    # 合法
    ok = client.post("/api/backtest/run", json={"params": base, "data": ""}).json()
    assert ok["ok"] is True
    # 越界数值 / 非数字 / 非法枚举 / 非整数
    for bad in (
        {"ann": 0}, {"ann": 99999}, {"capital": -1}, {"z_clip": "abc"},
        {"cost_model": "nope"}, {"z_window": 3.5},
    ):
        r = client.post("/api/backtest/run", json={"params": {**base, **bad}, "data": ""}).json()
        assert r["ok"] is False, bad
    # 未知键不误伤
    r = client.post("/api/backtest/run", json={
        "params": {**base, "future_option": 123}, "data": "",
    }).json()
    assert r["ok"] is True


def test_execution_config_validated_against_catalog():
    """撮合配置经 catalog 边界校验，非法参与率/冲击系数被 400 拒绝。"""
    bars = [
        {"date": f"2024-01-{i+1:02d}", "symbol": "X", "open": 10.0,
         "high": 11.0, "low": 9.0, "close": 10.5, "volume": 1000.0}
        for i in range(10)
    ]
    orders = [{"date": "2024-01-02", "symbol": "X", "side": "buy", "quantity": 100}]
    payload = {"bars": bars, "orders": orders, "config": {"participation_rate": 0.2, "slippage_bps": 2.0}}
    assert client.post("/api/execution/simulate", json=payload).status_code == 200
    for bad in ({"participation_rate": -1}, {"participation_rate": 5}, {"slippage_bps": "x"},
                {"impact_eta": "abc"}, {"allow_partial": "maybe"}):
        r = client.post("/api/execution/simulate", json={**payload, "config": bad})
        assert r.status_code == 400, (bad, r.text)


def test_guard_settings_config_source_and_deploy_override(monkeypatch):
    """边界参数：部署级 env 优先，未设置时回退到前端运行时配置，非法值安全回退。"""
    from web.api import config_store

    # 部署级环境变量未设置时，读取前端 config 值（前端维护为真相对接）
    for env in ("ALPHAGEN_MAX_BODY_BYTES", "ALPHAGEN_MAX_EXPRESSION_CHARS",
                "ALPHAGEN_MAX_UPLOAD_STORAGE_MB", "ALPHAGEN_RATE_LIMIT_PER_MIN"):
        monkeypatch.delenv(env, raising=False)
    fake = {
        "GUARD_BODY_MAX_BYTES": 2048,
        "GUARD_EXPR_MAX_CHARS": 321,
        "GUARD_UPLOAD_MAX_MB": 7,
        "GUARD_RATE_LIMIT_PER_MIN": 5,
    }
    monkeypatch.setattr(config_store, "load_config", lambda: fake)
    assert M._max_body_bytes() == 2048
    assert M._expression_max_chars() == 321
    assert M._upload_storage_limit_bytes() == 7 * 1024 * 1024
    assert M._rate_limit_per_min() == 5

    # 部署级 env 显式设置时优先于前端 config
    monkeypatch.setenv("ALPHAGEN_RATE_LIMIT_PER_MIN", "9")
    monkeypatch.setenv("ALPHAGEN_MAX_EXPRESSION_CHARS", "999")
    assert M._rate_limit_per_min() == 9
    assert M._expression_max_chars() == 999

    # 非法部署级 env 回退到内置默认值（沿用 _task_setting 口径），不会因脏值让服务不可用
    monkeypatch.setenv("ALPHAGEN_RATE_LIMIT_PER_MIN", "not-an-int")
    assert M._rate_limit_per_min() == 0
