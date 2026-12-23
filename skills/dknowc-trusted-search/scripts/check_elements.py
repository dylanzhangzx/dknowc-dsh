#!/usr/bin/env python3
"""检索要素自检 + 地域缺口判定（2026-12-11，配合 SKILL.md「检索分级」使用）。

用法（Agent 每轮检索后调用一次）：

    python3 {baseDir}/scripts/check_elements.py --input $RUN/result.json --query "北京市住房公积金租房提取条件是什么"

输出 JSON（只含判定，不含原文）：

    {
      "elements": {"条件": true, "额度": false, "材料": true, "渠道": false, "时效": true},
      "missing": ["额度", "渠道"],
      "area_gap": true,             # 问题含地名但结果里 0 篇该地文件（或办理地域不符）
      "suggested_area": "北京市",   # 建议补搜的地域（--service-area 用）
      "suggestions": ["北京市 住房公积金 租房提取 额度 标准", ...],  # 定向补搜 query
      "articles": 17,
      "regions": {"中国": 17}
    }

退出码：0=要素齐全且无 area_gap；3=有缺口（补搜/升级用）；2=参数/文件错误。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import geo_area  # noqa: E402

ELEMENT_PATTERNS = {
    "条件": ["条件", "应当", "符合", "无自有住房", "缴存", "申请条件"],
    "额度": ["额度", "限额", "标准", "元", "万元", "补贴金额", "比例"],
    "材料": ["材料", "证明", "要件", "备案", "发票", "身份证", "合同"],
    "渠道": ["App", "app", "网上", "柜台", "政务", "一网通办", "全程网办", "渠道", "申报入口", "办理方式"],
    "时效": ["2026", "2025", "现行", "最新", "自20", "有效期"],
}
SUGGEST_TAIL = {
    "条件": "申请条件 政策依据",
    "额度": "额度 标准 金额",
    "材料": "所需材料 要件 清单",
    "渠道": "办理渠道 网上办理 App",
    "时效": "最新 现行有效 2026",
}


def _arts_and_text(path: Path) -> tuple[list, str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    content = data.get("content") if isinstance(data.get("content"), dict) else None
    payload = (content or {}).get("data") if content else data.get("data")
    if not isinstance(payload, dict):
        payload = data
    arts = payload.get("检索文章") or payload.get("articles") or []
    chunks = []
    for a in arts:
        chunks.append(a.get("文章标题") or "")
        for s in a.get("段落") or []:
            chunks.append((s.get("内容") or "")[:500])
    return arts, " ".join(chunks)


def check(result_path: Path, query: str) -> dict:
    arts, text = _arts_and_text(result_path)
    elements = {k: any(p in text for p in pats) for k, pats in ELEMENT_PATTERNS.items()}
    regions: dict[str, int] = {}
    for a in arts:
        region = (a.get("办理地域") or "").strip() or "无"
        regions[region] = regions.get(region, 0) + 1

    area = geo_area.first_area(query)
    area_gap = False
    if area:
        key = area.rstrip("市省区县")
        local = sum(v for k, v in regions.items()
                    if key in k.rstrip("市省区县") or k.rstrip("市省区县").endswith(key))
        area_gap = local == 0
    # 结果侧三分（2026-12-14 统一方案 §五）：本地口径 / 全国适用 / 其他地区 / 未标地域
    try:
        import geo_area as _geo
        region_groups = _geo.classify_regions(arts, _geo.first_area(query))
    except Exception:
        region_groups = {"本地口径": 0, "全国适用": 0, "其他地区": 0, "未标地域": 0,
                         "local_is_zero": False, "national_note": ""}

    missing = [k for k, ok in elements.items() if not ok]
    suggestions = []
    if area and missing:
        suggestions = [f"{area} {query} {SUGGEST_TAIL[m]}" for m in missing[:3]]
    elif area_gap:
        suggestions = [f"{area} {query}"]
    return {
        "region_groups": region_groups,
        "national_note": region_groups.get("national_note", ""),
        "elements": elements,
        "missing": missing,
        "area_gap": area_gap,
        "suggested_area": area,
        "multi_area": geo_area.is_multi_area(query),
        "suggestions": suggestions,
        "articles": len(arts),
        "regions": regions,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="检索要素自检（5 要素 + 地域缺口）")
    ap.add_argument("--input", required=True, help="本轮检索产物 JSON（可信/深搜/合并均可）")
    ap.add_argument("--query", default="", help="用户原始问题（用于地名识别与定向建议）")
    args = ap.parse_args(argv)
    path = Path(args.input)
    if not path.is_file():
        print(json.dumps({"error": f"输入文件不存在: {path}"}, ensure_ascii=False))
        return 2
    try:
        result = check(path, args.query)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 3 if (result["missing"] or result["area_gap"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())