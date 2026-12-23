#!/usr/bin/env python3
"""地名识别 + 属地事项判定 + 地域传参归一化（v3，2026-12-14 统一方案）。

**唯一源**（《Skill 地域识别统一方案 v1.1》§六）：本文件 + `resources/geo_areas.json`
+ `resources/local_topics.json` + 本文件内 36 项短名表；各线只同步、不修改。

对外接口：
- `detect_areas(text)` / `first_area(text)` / `is_multi_area(text)`：地名识别
- `detect_topics(text)` / `is_local_topic(text)` / `classify(text)`：属地事项判定
  + `need_ask_area`（属地 + 无地名 → **先反问一次，不发起检索**）
- `normalize_area(value)`：传参归一化（拒绝空数组/行政区划码/裸字符串/"中华人民共和国"等）
- `NATIONWIDE_TOKENS` / `is_nationwide(value)`：全国类 token（→ **省略 service_area**）
- `classify_regions(articles, requested_area)`：结果侧三分（本地口径 / 全国适用 / 其他地区 / 未标地域）
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

RESOURCE = Path(__file__).resolve().parent.parent / "resources"
GEO_FILE = RESOURCE / "geo_areas.json"
TOPIC_FILE = RESOURCE / "local_topics.json"

_SUFFIXES = ("特别行政区", "维吾尔自治区", "壮族自治区", "回族自治区", "自治区", "自治州", "自治县",
             "地区", "林区", "新区", "省", "市", "盟", "县", "区")
_NEGATIVE = {"中国", "全国", "国家", "国内", "内地", "全国范围"}
_MUNICIPALITIES = {"北京市", "天津市", "上海市", "重庆市", "香港", "香港特别行政区", "澳门", "澳门特别行政区"}

# 统一方案 §A4：全国类 token（出现即视为"用户要全国口径"，省略 service_area）
# 跨线统一为 10 项（2026-12-14 审核裁定，以税务为准）：
NATIONWIDE_TOKENS = ("全国", "中国", "中华人民共和国", "国家", "国家层面",
                     "中国大陆", "全国各地", "nationwide", "大陆", "内地")

# 统一方案 §A5：短名表（以法律线 36 项为底，各线共用；"京/魔都"等别名本期不做）
SHORT_NAME_MAP = {
    "北京": "北京市", "上海": "上海市", "天津": "天津市", "重庆": "重庆市",
    "河北": "河北省", "山西": "山西省", "辽宁": "辽宁省", "吉林": "吉林省", "黑龙江": "黑龙江省",
    "江苏": "江苏省", "浙江": "浙江省", "安徽": "安徽省", "福建": "福建省", "江西": "江西省",
    "山东": "山东省", "河南": "河南省", "湖北": "湖北省", "湖南": "湖南省", "广东": "广东省",
    "海南": "海南省", "四川": "四川省", "贵州": "贵州省", "云南": "云南省", "陕西": "陕西省",
    "甘肃": "甘肃省", "青海": "青海省", "台湾": "台湾省",
    "内蒙古": "内蒙古自治区", "广西": "广西壮族自治区", "西藏": "西藏自治区",
    "宁夏": "宁夏回族自治区", "新疆": "新疆维吾尔自治区",
    "香港": "香港特别行政区", "澳门": "澳门特别行政区",
    "深圳": "深圳市", "广州": "广州市",
}

# 验收判成功（统一方案 §A6）
SUCCESS_RULE = "HTTP 200 && ret == 0 && content.code == 200"

# 结果侧三分（§五 / §B2 / §B3）
NATIONAL_REGIONS = {"", "中国", "全国", "中华人民共和国", "国家", "国家层面", "全国适用"}


def _short(name: str) -> str:
    out = name
    for suffix in _SUFFIXES:
        if out.endswith(suffix) and len(out) > len(suffix):
            out = out[: -len(suffix)]
            break
    return out


@lru_cache(maxsize=1)
def load_geo() -> dict:
    data = json.loads(GEO_FILE.read_text(encoding="utf-8"))
    names: dict[str, str] = {}
    for province in data.get("省级") or []:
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
    for short, canonical in SHORT_NAME_MAP.items():
        names.setdefault(short, canonical)
    ordered = sorted(names.items(), key=lambda kv: len(kv[0]), reverse=True)
    return {"names": names, "ordered": ordered, "provinces": data.get("省级") or [],
            "cities": [c for v in (data.get("地级") or {}).values() for c in v]}


@lru_cache(maxsize=1)
def load_topics() -> dict:
    return json.loads(TOPIC_FILE.read_text(encoding="utf-8")).get("topics") or {}


def detect_areas(text: str) -> list[str]:
    if not text:
        return []
    geo = load_geo()
    hits: list[tuple[int, str]] = []
    consumed: list[tuple[int, int]] = []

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
    if any(w in (text or "") for w in ("对比", "比较", "区别", "差异", "哪个更", "哪个高", "怎么选", "vs", "VS")):
        return True
    return len(detect_areas(text)) >= 2


def detect_topics(text: str) -> list[str]:
    found: list[str] = []
    for topic, keywords in load_topics().items():
        if any(k in (text or "") for k in keywords):
            found.append(topic)
    return found


def is_local_topic(text: str) -> bool:
    return bool(detect_topics(text))


def is_nationwide(value: str) -> bool:
    """全国类 token 精确匹配（10 项；大小写不敏感，仅对 nationwide 有意义）。"""
    text = (value or "").strip()
    return text in NATIONWIDE_TOKENS or text.lower() in {t.lower() for t in NATIONWIDE_TOKENS}


def normalize_area(value: str) -> tuple[bool, str]:
    """传参归一化。返回 (ok, 规范地名或错误说明)。

    规则（统一方案 §四 / §A2 / §A3 / §A4）：
    - 空 → (False, "空")
    - 全国类 token → (False, "全国") —— 调用方应**省略** service_area，不是报错
    - 行政区划码（纯数字）→ (False, "行政区划码请改为地名，如「北京市」")
    - 含逗号/斜杠/多地名（数组多值）→ (False, "多地域请逐地各发一次")
    - "中华人民共和国" → (False, "全国") 语义
    - 短名（京外 36 项）→ 归一为规范全名
    """
    text = (value or "").strip()
    if not text:
        return False, "空"
    if re.fullmatch(r"\d{2,12}", text):
        return False, "请传地名，如「北京市」；不接受行政区划码"
    if any(sep in text for sep in (",", "，", "/", "、", "|")):
        return False, "多地域请逐地各发一次，不要传数组/多值"
    if is_nationwide(text):
        return False, "全国"
    canonical = SHORT_NAME_MAP.get(text, text)
    geo = load_geo()
    if canonical in geo["names"]:
        return True, geo["names"][canonical]
    # 词表外地名：照传不追问（统一方案 §二：词表外不等于不存在）
    if re.fullmatch(r"[\u4e00-\u9fa50-9]{2,20}市?", text):
        return True, text
    return False, "地名格式不可识别"


def classify(text: str) -> dict:
    areas = detect_areas(text)
    topics = detect_topics(text)
    need_ask = bool(topics) and not areas and not is_multi_area(text)
    return {
        "is_local": bool(topics),
        "topics": topics,
        "areas": areas,
        "first_area": areas[0] if areas else "",
        "multi_area": is_multi_area(text),
        "need_ask_area": need_ask,
        "action": "ask_once" if need_ask else ("search_multi_area" if is_multi_area(text) else "search"),
    }


def classify_regions(articles: list, requested_area: str = "") -> dict:
    """结果侧三分（§五）：本地口径 / 全国适用 / 其他地区 / 未标地域。"""
    req = (requested_area or "").strip()
    req_key = _short(req) if req else ""
    buckets = {"本地口径": 0, "全国适用": 0, "其他地区": 0, "未标地域": 0}
    for art in articles or []:
        region = str((art or {}).get("办理地域") or "").strip()
        if not region:
            buckets["未标地域"] += 1
        elif region in NATIONAL_REGIONS:
            buckets["全国适用"] += 1
        elif req_key and (req_key in region or region.startswith(req_key)):
            buckets["本地口径"] += 1
        else:
            buckets["其他地区"] += 1
    buckets["local_is_zero"] = bool(req_key) and buckets["本地口径"] == 0
    buckets["national_note"] = ("按国家层面口径回答，你所在省市可能不同，具体以当地规定为准"
                                if buckets["local_is_zero"] else "")
    return buckets


ASK_ONCE_TEXT = "你在哪个省市？各地标准不一样，我先按你所在地区查。"

if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:])
    print(json.dumps(classify(q), ensure_ascii=False))
