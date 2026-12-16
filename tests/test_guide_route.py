"""说明书路由守护：/guide 必须返回自包含的新手完全指南 HTML。"""
from fastapi.testclient import TestClient

from web.api.main import app

client = TestClient(app)


def test_guide_route_returns_html():
    r = client.get("/guide")
    assert r.status_code == 200
    assert "text/html" in r.headers.get("content-type", "")
    body = r.text
    assert "AlphaGen 新手完全指南" in body
    # 说明书覆盖 9 个页面：抽查若干页面标题与关键交互
    for token in ["说明书① 总览页", "说明书⑨ 研究与稳健性页", "数据真实性铁律", "命令面板"]:
        assert token in body, f"说明书缺少关键章节：{token}"


def test_guide_route_not_under_api_key_gate():
    """说明书是公开文档，即便配置 API Key 也不应被 /api/* 鉴权拦截。"""
    # /guide 不以 /api/ 开头，鉴权中间件放行；这里仅断言路径可无鉴权访问
    r = client.get("/guide")
    assert r.status_code == 200
