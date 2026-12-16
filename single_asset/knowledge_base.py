"""因子知识库：表达式、标签、来源与实测表现的持久化检索。

设计目标
--------
- 轻量：默认存 JSON（可配置路径），无外部服务依赖，写入使用临时文件 + 原子替换；
- 可用：支持新增/去重、按分类与标签过滤、全文检索、更新、删除、从因子池批量导入；
- 可解释：每条因子记录表达式、分类、标签、描述、来源、指标（IC/收益等）、
  创建/更新时间与使用次数；支持导出 Markdown 供研究沉淀。

因子知识库不是"自动生成因子"的替代品，而是把 RL/GP/LLM 挖出的候选与人工
经验统一沉淀下来，避免重复挖掘与知识流失。
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

CATEGORIES = [
    {"key": "momentum", "name": "动量趋势"},
    {"key": "reversal", "name": "反转"},
    {"key": "volatility", "name": "波动率"},
    {"key": "volume", "name": "量价关系"},
    {"key": "value", "name": "价值/基本面"},
    {"key": "quality", "name": "质量"},
    {"key": "other", "name": "其他"},
]

_ALLOWED_CATEGORY_KEYS = {c["key"] for c in CATEGORIES}


class KnowledgeBaseError(ValueError):
    """知识库条目或存储异常。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class FactorKnowledgeBase:
    """基于 JSON 文件的因子知识库（线程安全）。"""

    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._write({"version": 1, "entries": []})

    # ------------------------------------------------------------------ IO
    def _read(self) -> Dict[str, Any]:
        with self.path.open("r", encoding="utf-8") as stream:
            data = json.load(stream)
        if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
            raise KnowledgeBaseError("知识库文件格式损坏")
        return data

    def _write(self, data: Dict[str, Any]) -> None:
        # 唯一临时名 + 原子替换：并发写入不会共用同一 .tmp 文件互相截断/报错
        tmp = self.path.with_name(f".{self.path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with tmp.open("w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    # -------------------------------------------------------------- helpers
    @staticmethod
    def _validate_expression(expression: Any) -> str:
        expr = str(expression or "").strip()
        if not expr:
            raise KnowledgeBaseError("因子表达式不能为空")
        if len(expr) > 2000:
            raise KnowledgeBaseError("因子表达式过长（最多 2000 字符）")
        return expr

    @staticmethod
    def _normalize_tags(tags: Any) -> List[str]:
        if tags is None:
            return []
        if isinstance(tags, str):
            raw = [t.strip() for t in tags.replace("，", ",").split(",")]
        elif isinstance(tags, (list, tuple, set)):
            raw = [str(t).strip() for t in tags]
        else:
            raise KnowledgeBaseError("tags 必须为字符串或字符串列表")
        seen, out = set(), []
        for tag in raw:
            if tag and tag not in seen:
                seen.add(tag)
                out.append(tag)
        return out

    @staticmethod
    def _clean_category(category: Any) -> str:
        key = str(category or "other").strip().lower()
        return key if key in _ALLOWED_CATEGORY_KEYS else "other"

    # ------------------------------------------------------------------ CRUD
    def add(
        self,
        *,
        name: str,
        expression: str,
        category: str = "other",
        tags: Any = None,
        description: str = "",
        source: str = "manual",
        metrics: Optional[Dict[str, Any]] = None,
        entry_id: Optional[str] = None,
        dedup: bool = True,
    ) -> Dict[str, Any]:
        name = str(name or "").strip()
        if not name:
            raise KnowledgeBaseError("因子名称不能为空")
        expr = self._validate_expression(expression)
        with self._lock:
            data = self._read()
            entries = data["entries"]
            if dedup:
                normalized = " ".join(expr.split())
                for item in entries:
                    if " ".join(str(item.get("expression", "")).split()) == normalized:
                        raise KnowledgeBaseError(f"表达式已存在（id={item['id']}）")
            now = _now()
            item = {
                "id": entry_id or uuid.uuid4().hex[:12],
                "name": name,
                "expression": expr,
                "category": self._clean_category(category),
                "tags": self._normalize_tags(tags),
                "description": str(description or ""),
                "source": str(source or "manual"),
                "metrics": dict(metrics or {}),
                "usage_count": 0,
                "created_at": now,
                "updated_at": now,
            }
            entries.append(item)
            self._write(data)
            return item

    def list(
        self,
        *,
        category: Optional[str] = None,
        tag: Optional[str] = None,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        with self._lock:
            entries = self._read()["entries"]
        out = entries
        if category:
            out = [e for e in out if e.get("category") == category]
        if tag:
            out = [e for e in out if tag in (e.get("tags") or [])]
        return out[:max(1, int(limit))]

    def get(self, entry_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for item in self._read()["entries"]:
                if item.get("id") == entry_id:
                    return item
        return None

    def update(self, entry_id: str, **fields: Any) -> Dict[str, Any]:
        allowed = {"name", "expression", "category", "tags", "description", "metrics"}
        with self._lock:
            data = self._read()
            for item in data["entries"]:
                if item.get("id") != entry_id:
                    continue
                for key, value in fields.items():
                    if key not in allowed or value is None:
                        continue
                    if key == "expression":
                        item[key] = self._validate_expression(value)
                    elif key == "tags":
                        item[key] = self._normalize_tags(value)
                    elif key == "category":
                        item[key] = self._clean_category(value)
                    elif key == "metrics":
                        item[key] = dict(value)
                    else:
                        item[key] = str(value)
                item["updated_at"] = _now()
                self._write(data)
                return item
        raise KnowledgeBaseError(f"未找到条目: {entry_id}")

    def delete(self, entry_id: str) -> bool:
        with self._lock:
            data = self._read()
            before = len(data["entries"])
            data["entries"] = [e for e in data["entries"] if e.get("id") != entry_id]
            if len(data["entries"]) == before:
                return False
            self._write(data)
            return True

    def touch(self, entry_id: str) -> Optional[Dict[str, Any]]:
        """记录一次使用（usage_count +1）。"""
        with self._lock:
            data = self._read()
            for item in data["entries"]:
                if item.get("id") == entry_id:
                    item["usage_count"] = int(item.get("usage_count", 0)) + 1
                    item["updated_at"] = _now()
                    self._write(data)
                    return item
        return None

    # ---------------------------------------------------------------- search
    def search(self, query: str = "", *, limit: int = 50) -> List[Dict[str, Any]]:
        q = str(query or "").strip().lower()
        with self._lock:
            entries = self._read()["entries"]
        if not q:
            return entries[:limit]
        tokens = [t for t in q.replace("，", " ").replace(",", " ").split() if t]
        scored = []
        for item in entries:
            haystack = " ".join([
                str(item.get("name", "")),
                str(item.get("expression", "")),
                str(item.get("description", "")),
                " ".join(item.get("tags") or []),
                str(item.get("category", "")),
            ]).lower()
            score = sum(1 for tok in tokens if tok in haystack)
            if score:
                scored.append((score, item))
        scored.sort(key=lambda pair: (-pair[0], pair[1].get("name", "")))
        return [item for _, item in scored[:limit]]

    # ------------------------------------------------------------- imports
    def import_pool(self, pool: Dict[str, Any], *, source: str = "pool") -> List[Dict[str, Any]]:
        """把因子池 JSON 中的表达式批量导入知识库（已存在表达式自动跳过）。"""
        exprs = list(pool.get("exprs") or [])
        weights = list(pool.get("weights") or [])
        ics = list(pool.get("ics_ret") or [])
        added: List[Dict[str, Any]] = []
        for i, expr in enumerate(exprs):
            metrics: Dict[str, Any] = {}
            if i < len(weights):
                metrics["weight"] = round(float(weights[i]), 6)
            if i < len(ics):
                metrics["ic_ret"] = round(float(ics[i]), 6)
            try:
                added.append(self.add(
                    name=f"池因子 α{i + 1}",
                    expression=expr,
                    category="other",
                    tags=["pool", source],
                    description=f"从因子池导入（{source}）",
                    source=source,
                    metrics=metrics,
                ))
            except KnowledgeBaseError:
                continue
        return added

    # ---------------------------------------------------------------- stats
    def stats(self) -> Dict[str, Any]:
        with self._lock:
            entries = self._read()["entries"]
        by_category: Dict[str, int] = {}
        tag_counts: Dict[str, int] = {}
        for item in entries:
            cat = str(item.get("category", "other"))
            by_category[cat] = by_category.get(cat, 0) + 1
            for tag in item.get("tags") or []:
                tag_counts[tag] = tag_counts.get(tag, 0) + 1
        return {
            "total": len(entries),
            "by_category": by_category,
            "top_tags": sorted(tag_counts.items(), key=lambda kv: -kv[1])[:20],
            "total_usage": sum(int(e.get("usage_count", 0)) for e in entries),
        }

    def export_markdown(self) -> str:
        entries = self.list(limit=100000)
        lines = ["# AlphaGen 因子知识库导出", "", f"共 {len(entries)} 条因子。", ""]
        for item in entries:
            lines.append(f"## {item['name']}")
            lines.append("")
            lines.append(f"- 表达式：`{item['expression']}`")
            lines.append(f"- 分类：{item['category']}｜标签：{', '.join(item.get('tags') or []) or '无'}")
            lines.append(f"- 来源：{item.get('source', 'manual')}")
            if item.get("description"):
                lines.append(f"- 说明：{item['description']}")
            if item.get("metrics"):
                lines.append(f"- 指标：{json.dumps(item['metrics'], ensure_ascii=False)}")
            lines.append("")
        return "\n".join(lines)
