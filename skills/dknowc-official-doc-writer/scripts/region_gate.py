#!/usr/bin/env python3
"""地域参数闸门（全公司统一口径，2026-12-14）。

**为什么要有**：地域参数各线行为不一致（有的原样传行政区划码、有的传"全国"、有的允许多值），
导致"传了地域但没生效"这类静默错误。本模块把统一规范做成**唯一入口**，所有脚本都必须经它。

统一规范（lead 2026-12-14 定，与法律线 `region_gate.py` 同一张表——**本文件表项拷自法律线，不自行重写**）：

| 输入 | 行为 |
|---|---|
| 空 | 返回 `""`（调用方**省略** service_area，按国家口径） |
| `110000` 之类纯数字行政区划码 | **抛 RegionInputError**（调用方 exit 2：「请传地名，如「北京市」；不接受行政区划码」） |
| `全国` / `中国` / `中华人民共和国` / `国家` / `国家层面` / `中国大陆` / `全国各地` / `nationwide` | 返回 `""`（省略字段） |
| `北京` / `广东` … 短名 | 归一为规范全名（北京市 / 广东省…，34 项表） |
| `北京,上海` / `北京、上海` / `北京/上海` 等多值 | **抛 RegionInputError**（客户端单值，多地域由上层逐次请求） |
| 其他地名（词表外） | 原样返回（不猜） |

用法：

    from region_gate import normalize_region, service_area_payload, RegionInputError
    try:
        payload.update(service_area_payload(args.service_area))   # 有地域 → {"service_area": ["北京市"]}；无 → {}
    except RegionInputError as exc:
        print(f"[地域参数错误] {exc}", file=sys.stderr)
        raise SystemExit(2)

命令行自检（打印六种输入的判定结果，供审核/联验取证）：

    python3 scripts/region_gate.py --self-test
"""

from __future__ import annotations

import re
import sys

# ── 以下常量与函数体取自法律线 `legal-assistant/scripts/region_gate.py`（同一张表，不自行重写）──
API_REGION_PARAM = "service_area"

# 简称 → 规范中文地名（接口只认规范地名；用户常答「北京」「广东」）
REGION_SHORT_TO_FULL = {
    "北京": "北京市", "上海": "上海市", "天津": "天津市", "重庆": "重庆市",
    "河北": "河北省", "山西": "山西省", "内蒙古": "内蒙古自治区", "辽宁": "辽宁省",
    "吉林": "吉林省", "黑龙江": "黑龙江省", "江苏": "江苏省", "浙江": "浙江省",
    "安徽": "安徽省", "福建": "福建省", "江西": "江西省", "山东": "山东省",
    "河南": "河南省", "湖北": "湖北省", "湖南": "湖南省", "广东": "广东省",
    "广西": "广西壮族自治区", "海南": "海南省", "四川": "四川省", "贵州": "贵州省",
    "云南": "云南省", "西藏": "西藏自治区", "陕西": "陕西省", "甘肃": "甘肃省",
    "青海": "青海省", "宁夏": "宁夏回族自治区", "新疆": "新疆维吾尔自治区",
    "香港": "香港特别行政区", "澳门": "澳门特别行政区", "台湾": "台湾省",
}
# 全国类 token（2026-12-14 与税务线 `tax_client.py: NATIONWIDE_AREA_TOKENS` **逐项对齐**，共 10 项）
NATIONAL_REGION_VALUES = {
    "全国", "中国", "中华人民共和国", "国家", "国家层面", "中国大陆", "全国各地",
    "大陆", "内地", "nationwide",
}


class RegionInputError(ValueError):
    """地域参数非法（行政区划码/多值等）：调用方应 exit 2 并提示改传地名。"""


def normalize_region(value: str) -> str:
    """把用户回答的地域规范成接口可用中文地名。

    统一方案（2026-12-14，与可信搜索/办公 Skill 一致）：
    - 空／全国类 token（全国、中国、中华人民共和国…）→ 返回 ""（调用方**省略** service_area）；
    - **纯数字行政区划码 → 拒绝**（接口会 200 但无效，用户会误以为已过滤）；
    - 多值分隔串 → 拒绝（多地域须调用方逐地各发一次）；
    - 短名 → 规范全名；词表外地名照传（不猜）。
    """
    text = (value or "").strip()
    if not text:
        return ""
    if re.fullmatch(r"\d{2,12}", text):
        raise RegionInputError("请传地名，如「北京市」；不接受行政区划码（如 110000）")
    if any(sep in text for sep in (",", "，", "/", "、", "|")):
        raise RegionInputError("多地域请逐地各发一次（如 --region \"北京市,上海市\"），不要传数组/多值")
    if text in NATIONAL_REGION_VALUES:
        return ""
    if text in REGION_SHORT_TO_FULL:
        return REGION_SHORT_TO_FULL[text]
    # 本线按 lead 2026-12-14 六项规范**加严**：词表外必须"看起来像中文地名"，否则 exit 2。
    # （法律线此处是"原样透传"；本线按统一表格要求「abc → exit 2 格式不可识别」。）
    if not _looks_like_place_name(text):
        raise RegionInputError("地域格式不可识别：请传中文地名，如「北京市」「广东省」")
    return text


def _looks_like_place_name(text: str) -> bool:
    """粗校验：只允许汉字/间隔号，长度 2–20；用于挡掉 ``abc``/``xxx市``/带符号的乱写。"""
    if not re.fullmatch(r"[\u4e00-\u9fff·]{2,20}", text):
        return False
    return True


def service_area_payload(region: str) -> dict:
    """按实测契约组装地域参数：有地域 → `{"service_area": [规范地名]}`；全国 → `{}`（省略）。"""
    normalized = normalize_region(region)
    return {API_REGION_PARAM: [normalized]} if normalized else {}




def main(argv=None) -> int:
    """自检：逐条打印统一规范要求的行为，供审核取证。"""
    import argparse

    ap = argparse.ArgumentParser(description="地域参数闸门自检")
    ap.add_argument("--self-test", action="store_true", help="打印六类输入的判定结果")
    ap.add_argument("--region", default="", help="单个地域输入，打印归一结果")
    args = ap.parse_args(argv)

    if args.region or not args.self_test:
        try:
            normalized = normalize_region(args.region)
            print(f"输入={args.region!r} → 归一={normalized!r} | payload={service_area_payload(args.region)}")
        except RegionInputError as exc:
            print(f"输入={args.region!r} → 拒绝（exit 2）：{exc}", file=sys.stderr)
            return 2
        return 0

    cases = [
        ("110000", "行政区划码 → 拒绝"),
        ("全国", "全国类 token → 省略字段"),
        ("", "空 → 省略字段"),
        ("abc", "非中文地名 → 拒绝（格式不可识别）"),
        ("北京,上海", "多值 → 拒绝"),
        ("北京", "短名 → 北京市"),
    ]
    print(f"短名表项数：{len(REGION_SHORT_TO_FULL)}｜全国类 token：{len(NATIONAL_REGION_VALUES)}")
    for value, expect in cases:
        try:
            normalized = normalize_region(value)
            print(f"  {value!r:12s} → 归一={normalized!r:14s} payload={service_area_payload(value)}  〔{expect}〕")
        except RegionInputError as exc:
            print(f"  {value!r:12s} → 拒绝 exit 2：{exc}  〔{expect}〕")
    return 0


if __name__ == "__main__":
    sys.exit(main())
