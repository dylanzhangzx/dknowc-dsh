#!/usr/bin/env python3
"""地域闸门：属地事项缺省市时先反问一次，不直接给国家级结论。

规则（lead 2026-12-14 统一口径，写进 SKILL.md 硬规则）：

1. **属地事项 + 有地名** → 自动带地域参数，答案标明「XX 省市口径」；
2. **属地事项 + 无地名** → **先反问一次**（「你在哪个省市？各地标准不一样」），这一轮**不给国家级结论**；
3. **非属地事项** → 照常作答，不追问；
4. 用户不答 / 明确说「全国」→ 按国家层面作答，并标
   「按国家层面口径，你所在省市可能不同」＋列出待确认差异点。

用法：
  python3 scripts/region_gate.py --question "公积金租房怎么提取？"
  python3 scripts/region_gate.py --question "…" --region 北京市     # 用户已回答/显式指定地域
  python3 scripts/region_gate.py --question "…" --national          # 用户明确要全国口径

输出 JSON：`action` ∈ `pass_region` / `ask_once` / `national_fallback` / `no_gate`。
本脚本只做「判断与反问」，**不替业务请求传参**。地域字段名与值域已于 2026-12-14 接口实测确认：
JSON body 的 `service_area`，**数组、单值规范中文地名**（如 `["北京市"]`）；全国口径省略该字段；
传区划码/「全国」/乱写地名会 200 但无效，传裸字符串或多地名会 500。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from question_profile import _extract_jurisdiction  # noqa: E402  复用既有地域识别

# 属地事项：判定标准＝该事项的「执行口径/金额/材料」由地方制定或地方执行
LOCAL_MATTERS = {
    "公积金": ("公积金", "住房公积金"),
    "社保": ("社保", "社会保险", "养老保险", "医疗保险", "医保", "失业保险", "生育保险", "缴费基数"),
    "工伤": ("工伤", "职业病", "伤残津贴", "一次性伤残补助"),
    "补贴补助": ("补贴", "补助", "津贴", "人才补贴", "稳岗返还"),
    "最低工资": ("最低工资",),
    "落户": ("落户", "户口", "积分入户", "居住证"),
    "房产": ("购房", "买房", "限购", "房产", "二手房", "新房", "契税", "房贷", "公租房", "保障房"),
    "待遇标准": ("退休金", "养老金", "抚恤金", "丧葬费", "高龄津贴"),
}

# 用户明确要「全国口径」的说法
NATIONAL_WORDS = ("全国", "国家层面", "国家统一", "不限地区", "全国各地")

ASK_TEXT = "你在哪个省市？各地标准不一样（同一条国家规则，地方执行口径、金额和材料可能不同）。"

NATIONAL_NOTE = (
    "按国家层面口径，你所在省市可能不同；待确认的地方差异点："
    "① 地方执行标准/金额；② 办理材料与渠道；③ 是否有地方性补充规定。"
)

# 接口线 2026-12-14 实测确认（可信搜索 V2）：地域参数放 JSON body 的 `service_area`，
# **数组、只放一个规范中文地名**；全国检索**省略该字段**（不要传 "全国"）。
# 传行政区划码/“全国”/乱写地名 → 200+ret=0 但**无效**（不报错也不识别）；
# 传裸字符串/多个地名 → 500。且它是「检索地域」不是硬过滤：传北京市仍会返回全国适用文件，
# 故调用方必须按每篇「办理地域」把结果分成「本地 / 全国适用」两类再呈现。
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
# 全国类 token：**逐项对齐税务线 `tax_client.py` 的 `NATIONWIDE_AREA_TOKENS`（2026-12-14 统一，10 项）**，
# 传这些值一律按全国口径处理（省略 service_area）；空串在 normalize_region 里单独视为全国。
NATIONAL_REGION_VALUES = {
    "全国", "中国", "中华人民共和国", "国家", "国家层面",
    "中国大陆", "全国各地", "nationwide", "大陆", "内地",
}


_CHINESE_PLACE_RE = re.compile(r"^[\u4e00-\u9fa5]{2,20}$")


class RegionInputError(ValueError):
    """地域参数非法（行政区划码/多值等）：调用方应 exit 2 并提示改传地名。"""


def normalize_region(value: str) -> str:
    """把用户回答的地域规范成接口可用中文地名。

    统一方案（2026-12-14，与可信搜索/办公 Skill 一致）：
    - 空／全国类 token（全国、中国、中华人民共和国…）→ 返回 ""（调用方**省略** service_area）；
    - **纯数字行政区划码 → 拒绝**（接口会 200 但无效，用户会误以为已过滤）；
    - 多值分隔串 → 拒绝（多地域须调用方逐地各发一次）；
    - **非中文/格式不可识别（如 abc）→ 拒绝**（与可信搜索/公文/税务一致，exit 2）；
    - 短名 → 规范全名；词表外地名照传（不猜）。
    """
    text = (value or "").strip()
    if not text:
        return ""
    if re.fullmatch(r"\d{2,12}", text):
        raise RegionInputError("请传地名，如「北京市」；不接受行政区划码（如 110000）")
    if any(sep in text for sep in (",", "，", "/", "、", "|")):
        raise RegionInputError("多地域请逐地各发一次（如 --region \"北京市,上海市\"），不要传数组/多值")
    if text in NATIONAL_REGION_VALUES or text.lower() == "nationwide":
        return ""
    canonical = REGION_SHORT_TO_FULL.get(text, text)
    # 非法地名（非中文/乱码/带数字等）→ 拒绝，与可信搜索/公文/税务一致（exit 2）
    if not _CHINESE_PLACE_RE.match(canonical):
        raise RegionInputError(f"地域格式不可识别：{text}（请传规范中文地名，如「北京市」）")
    return canonical


def service_area_payload(region: str) -> dict:
    """按实测契约组装地域参数：有地域 → `{"service_area": [规范地名]}`；全国 → `{}`（省略）。"""
    normalized = normalize_region(region)
    return {API_REGION_PARAM: [normalized]} if normalized else {}


def article_region(article: dict) -> str:
    """取单篇材料的「办理地域」（接口字段可能是 办理地域/地域/area）。"""
    for key in ("办理地域", "地域", "area"):
        value = article.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def classify_articles(articles: list, region: str) -> dict:
    """结果侧分类：把材料分成「本地」「全国适用」「未标地域」三类。

    背景（实测）：`service_area` 只是**检索地域**不是硬过滤——传北京市仍会返回全国适用文件，
    所以必须逐篇按「办理地域」分类，答案里不能把全国口径说成北京市口径。
    """
    normalized = normalize_region(region)
    local, national, unknown = [], [], []
    for article in articles or []:
        if not isinstance(article, dict):
            continue
        area = article_region(article)
        if not area:
            unknown.append(article)
        elif normalized and (normalized in area or area in normalized
                             or normalized.rstrip("省市自治区") in area):
            local.append(article)
        elif area in NATIONAL_REGION_VALUES or area in {"中国", "全国"}:
            national.append(article)
        else:
            # 其它地方（非本次请求地域）→ 归入「未标/其它地域」，不混进本地
            unknown.append(article)
    return {
        "region": normalized,
        "local": local,
        "national": national,
        "unknown": unknown,
        "counts": {"local": len(local), "national": len(national), "unknown": len(unknown)},
    }


def classify_local_matters(question: str) -> list:
    """命中哪些属地事项类别（空数组＝非属地事项）。"""
    text = question or ""
    return [name for name, terms in LOCAL_MATTERS.items() if any(t in text for t in terms)]


def decide(question: str, explicit_region: str = "", national: bool = False) -> dict:
    """返回地域闸门决策（不发起任何网络请求）。"""
    question = (question or "").strip()
    categories = classify_local_matters(question)
    is_local = bool(categories)
    # 2026-12-23 修复：非法 --region 不论是否属地都必须先被拒绝（此前校验在 is_local 早退之后，
    # 纯法条问句传 110000/abc市 会 exit 0 no_gate，与 SKILL 承诺不一致）。
    raw_explicit = (explicit_region or "").strip()
    explicit_national = bool(raw_explicit) and (raw_explicit in NATIONAL_REGION_VALUES
                                                or raw_explicit.lower() == "nationwide")
    explicit = normalize_region(raw_explicit) if raw_explicit else ""  # 行政区划码/乱码等抛 RegionInputError
    result = {
        "question": question,
        "is_local": is_local,
        "categories": categories,
        "region": "",
        "action": "no_gate",
        "ask": None,
        "note": None,
        "api_region_param": API_REGION_PARAM,  # 2026-12-14 接口实测确认：JSON body 的 service_area（数组单值；全国省略）
    }
    if not is_local:
        return result

    region = explicit or _extract_jurisdiction(question, "")
    wants_national = (national or explicit_national
                      or any(word in question for word in NATIONAL_WORDS))

    if wants_national:
        result.update(region=region or "全国", action="national_fallback", note=NATIONAL_NOTE)
        return result
    if region:
        result.update(region=region, action="pass_region", note=f"{region}口径")
        return result
    result.update(action="ask_once", ask=ASK_TEXT)
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="地域闸门：属地事项缺省市时先反问一次")
    parser.add_argument("--question", required=True, help="用户原始问题")
    parser.add_argument("--region", default="", help="用户已回答/显式指定的地域（如 北京市、广东省深圳市）")
    parser.add_argument("--national", action="store_true", help="用户明确要全国口径")
    args = parser.parse_args(argv)
    try:
        result = decide(args.question, args.region, args.national)
    except RegionInputError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        print(json.dumps({"status": "error", "stage": "region", "message": str(exc)},
                         ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
