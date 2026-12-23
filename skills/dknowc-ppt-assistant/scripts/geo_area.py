#!/usr/bin/env python3
"""地名识别 + 属地事项判定（2026-12-14，与深知可信搜索同源实现）。

数据来源：`scripts/geo_areas.json.gz`（国家统计局行政区划，省级 34 / 地级 365）与
`scripts/local_topics.json.gz`（属地事项关键词表）；两份都是 **gzip 数据**（非代码压缩，
平台判安全），随包分发以便离线判定。列表不在代码里手工维护。

用法（脚本侧）：
    from geo_area import detect_areas, first_area, is_multi_area, classify

用法（Agent 侧，判三判定时直接跑）：
    python3 {baseDir}/scripts/geo_area.py "北京市住房公积金租房提取条件是什么"
    # → {"is_local": true, "topics": ["公积金"], "areas": ["北京市"], "first_area": "北京市", ...}

三判定（产品口径，2026-12-14 统一）：
- **属地事项 + 有地名** → `first_area` 非空：调用方自动带 `--service-area`，并在正文/素材页**标明当地口径**；
- **属地事项 + 无地名** → `first_area` 为空、`need_ask_area=True`：**先反问一次地域**，不得先给国家级口径；
- **非属地事项** → 照常检索、不追问、不强加地域。

数据缺失/损坏时**一律降级为「无地名、非属地」**（不抛异常、不阻断检索）。
"""
from __future__ import annotations

import gzip
import json
import re
from functools import lru_cache
from pathlib import Path

_HERE = Path(__file__).resolve().parent
GEO_GZ = _HERE / "geo_areas.json.gz"
GEO_JSON = _HERE / "geo_areas.json"
TOPIC_GZ = _HERE / "local_topics.json.gz"
TOPIC_JSON = _HERE / "local_topics.json"

# 常见行政后缀（匹配时按长度从长到短剥离，规范名保留原样）
_SUFFIXES = ("特别行政区", "维吾尔自治区", "壮族自治区", "回族自治区", "自治区", "自治州",
             "自治县", "地区", "林区", "新区", "省", "市", "盟", "县", "区")
_NEGATIVE = {"中国", "全国", "国家", "国内", "内地", "全国范围"}


def _read_json_any(gz_path: Path, plain_path: Path) -> dict:
    """先读 .gz，再退回同名 .json；都读不到/解析失败返回空 dict（降级，不抛）。"""
    for path, opener in ((gz_path, gzip.open), (plain_path, open)):
        try:
            if not path.exists():
                continue
            with opener(path, "rt", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                return data
        except Exception:
            continue
    return {}


def _short(name: str) -> str:
    """去掉行政后缀，得到用户最常见写法（北京/内蒙古/伊犁…）。"""
    out = name
    for suffix in _SUFFIXES:
        if out.endswith(suffix) and len(out) > len(suffix):
            out = out[: -len(suffix)]
            break
    return out


@lru_cache(maxsize=1)
def load_geo() -> dict:
    data = _read_json_any(GEO_GZ, GEO_JSON)
    names: dict[str, str] = {}
    provinces = data.get("省级") or []
    for province in provinces:
        names[province] = province
        short = _short(province)
        if len(short) >= 2 and short not in names:
            names[short] = province
    for province, cities in (data.get("地级") or {}).items():
        for city in cities:
            names[city] = city
            short = _short(city)
            if len(short) >= 2 and short not in names:
                names[short] = city
    # 长度降序：保证「北京市」优先于「北京」、「阿拉善盟」优先于「阿拉善」
    ordered = sorted(names.items(), key=lambda kv: len(kv[0]), reverse=True)
    return {"names": names, "ordered": ordered}


@lru_cache(maxsize=1)
def load_topics() -> dict:
    return _read_json_any(TOPIC_GZ, TOPIC_JSON).get("topics") or {}


def detect_areas(text: str) -> list:
    """返回文本中出现的地名（规范名，去重、按出现顺序）。数据缺失时返回 []。"""
    if not text:
        return []
    geo = load_geo()
    hits = []
    consumed = []

    def overlaps(start: int, end: int) -> bool:
        return any(start < e and end > s for s, e in consumed)

    for key, canonical in geo["ordered"]:
        if key in _NEGATIVE or len(key) < 2:
            continue
        start = 0
        while True:
            idx = text.find(key, start)
            if idx < 0:
                break
            end = idx + len(key)
            if not overlaps(idx, end):
                hits.append((idx, canonical))
                consumed.append((idx, end))
            start = end
    hits.sort()
    seen, out = set(), []
    for _, name in hits:
        base = _short(name)
        if base not in seen:
            seen.add(base)
            out.append(name)
    return out


def first_area(text: str) -> str:
    areas = detect_areas(text)
    return areas[0] if areas else ""


def is_multi_area(text: str) -> bool:
    """多对象/跨地域：≥2 个地名，或含对比类词。"""
    if any(w in (text or "") for w in ("对比", "比较", "区别", "差异", "哪个更", "哪个高", "怎么选", "vs", "VS")):
        return True
    return len(detect_areas(text)) >= 2


def detect_topics(text: str) -> list:
    """命中的属地事项类别（可多个）。"""
    found = []
    for topic, keywords in load_topics().items():
        if any(k in (text or "") for k in keywords):
            found.append(topic)
    return found


def is_local_topic(text: str) -> bool:
    return bool(detect_topics(text))


def classify(text: str) -> dict:
    """综合判定：属地事项？地名？是否需要反问？"""
    areas = detect_areas(text)
    topics = detect_topics(text)
    multi = is_multi_area(text)
    return {
        "is_local": bool(topics),
        "topics": topics,
        "areas": areas,
        "first_area": areas[0] if areas else "",
        "multi_area": multi,
        "need_ask_area": bool(topics) and not areas and not multi,
    }


if __name__ == "__main__":
    import sys
    query = " ".join(sys.argv[1:]) or ""
    print(json.dumps(classify(query), ensure_ascii=False))
