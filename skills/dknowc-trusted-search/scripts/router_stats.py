#!/usr/bin/env python3
"""分级路由埋点（2026-12-15，P1：路由规则上线后零观测）。

**只记决策元数据，不记用户原文、不记地名具体值、不记 Key**：
- route：`trusted`（单路可信搜索）/ `deep`（深度搜索）
- action：`search` / `ask_once` / `multi_area` / `blocked`
- is_local（是否属地事项）、topics_count（命中类别数）、areas_count（识别到几个地名）
- area_source：`explicit`（用户显式传）/ `auto`（从问题自动识别）/ `national`（全国）/ `none`
- area_gap（仅结果侧自检会产生）：本地口径 0 篇
- query_len（字符数，仅长度，不含内容）

落盘：`~/.config/dknowc/router_stats.jsonl`（JSONL，一行一次决策）；`DKNOWC_ROUTER_STATS=0` 关闭。
写入失败一律静默（绝不影响检索）。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

ENV_TOGGLE = "DKNOWC_ROUTER_STATS"
DEFAULT_PATH = Path.home() / ".config" / "dknowc" / "router_stats.jsonl"


def _path() -> Path:
    override = (os.environ.get("DKNOWC_ROUTER_STATS_PATH") or "").strip()
    return Path(override) if override else DEFAULT_PATH


def log(*, route: str, action: str = "search", is_local: bool | None = None,
        topics_count: int | None = None, areas_count: int | None = None,
        area_source: str = "none", area_gap: bool | None = None,
        query_len: int | None = None, extra: dict | None = None) -> None:
    """记录一次路由决策；永不抛异常。"""
    if (os.environ.get(ENV_TOGGLE) or "").strip() == "0":
        return
    try:
        record = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "route": route,
            "action": action,
            "is_local": is_local,
            "topics_count": topics_count,
            "areas_count": areas_count,
            "area_source": area_source,
            "area_gap": area_gap,
            "query_len": query_len,
        }
        if extra:
            record.update({k: v for k, v in extra.items() if isinstance(v, (str, int, float, bool))})
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


if __name__ == "__main__":
    log(route="self_test", action="search", is_local=True, topics_count=1,
        areas_count=1, area_source="auto", query_len=20)
    print(f"已写入一条测试记录 → {_path()}")
