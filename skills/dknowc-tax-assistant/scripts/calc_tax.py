#!/usr/bin/env python3
"""税务计算器（交付前唯一税额/滞纳金计算入口）。

不让模型心算金额；把口径写进输出，报告与 claim 台账直接引用。

支持五种模式：
1. late-fee（税款滞纳金）：本金 × 日万分之几 × 天数，必须显式选择
   include-end（含首尾）或 exclude-end（算头不算尾）。
2. tax-exclusive（不含税基数算税）：计税依据 × 税率。
3. tax-inclusive（含税金额价税分离）：含税金额 ÷ (1+税率) 得不含税销售额，
   税额 = 含税金额 − 不含税销售额。
4. reduction（减免额）：应纳税额 × 减免比例。
5. bonus（全年一次性奖金单独计税）：--bonus <金额>；奖金÷12 套月度税率表（7 档）
   → 税率/速算扣除/应纳税额；含 36000 等 6 个临界点预警（如 36000→1080，36001→3390.10）。

税率写法：`13%` 或 `0.13`；日滞纳金率默认 `0.05%`（万分之五）。
金额一律 Decimal 计算，四舍五入到分。

用法：
  python3 scripts/calc_tax.py --mode late-fee \
    --principal 200000 --daily-rate 0.05% \
    --start 2026-01-01 --end 2026-02-09 --day-count include-end

  python3 scripts/calc_tax.py --mode tax-exclusive --base 100000 --rate 1%
  python3 scripts/calc_tax.py --mode tax-inclusive --amount 103000 --rate 1%
  python3 scripts/calc_tax.py --mode reduction --tax 10000 --reduction 50%

输出 JSON（late-fee 示例）：
{
  "mode": "late-fee",
  "start": "2026-01-01", "end": "2026-02-09",
  "day_count": "include-end", "days": 40,
  "principal": "200000", "daily_rate": "0.0005",
  "amount": "4000.00",
  "formula": "200000 × 0.05% × 40"
}
"""

from __future__ import annotations

import argparse
import json
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, Optional

from calc_period import days_between, money, parse_date, parse_decimal, parse_rate

MODES = ("late-fee", "tax-exclusive", "tax-inclusive", "reduction", "bonus")

# 全年一次性奖金单独计税：按月换算后的综合所得税率表（月度税率表，7 档）
BONUS_BRACKETS = (
    (Decimal("3000"), Decimal("0.03"), Decimal("0"), "不超过 3000 元"),
    (Decimal("12000"), Decimal("0.10"), Decimal("210"), "3000–12000 元"),
    (Decimal("25000"), Decimal("0.20"), Decimal("1410"), "12000–25000 元"),
    (Decimal("35000"), Decimal("0.25"), Decimal("2660"), "25000–35000 元"),
    (Decimal("55000"), Decimal("0.30"), Decimal("4410"), "35000–55000 元"),
    (Decimal("80000"), Decimal("0.35"), Decimal("7160"), "55000–80000 元"),
    (None, Decimal("0.45"), Decimal("15160"), "超过 80000 元"),
)
BONUS_THRESHOLDS = (Decimal("36000"), Decimal("144000"), Decimal("300000"),
                    Decimal("420000"), Decimal("660000"), Decimal("960000"))


def _bonus_rate(amount: Decimal):
    """按 奖金÷12 的商数选月度税率档 → (rate, quick_deduction, label, monthly)。"""
    monthly = amount / Decimal("12")
    for cap, rate, quick, label in BONUS_BRACKETS:
        if cap is None or monthly <= cap:
            return rate, quick, label, monthly
    raise ValueError("无法匹配全年一次性奖金税率档")


def _bonus_tax(amount: Decimal) -> Decimal:
    rate, quick, _, _ = _bonus_rate(amount)
    return _round(amount * rate - quick)


def parse_ratio(value: str) -> Decimal:
    """比例解析：50% → 0.5；0.5 → 0.5；范围 0–1。"""
    text = (value or "").strip()
    if not text:
        raise argparse.ArgumentTypeError("比例不能为空")
    percent = text.endswith("%")
    if percent:
        text = text[:-1].strip()
    try:
        ratio = Decimal(text)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError(f"不是有效比例：{value}") from exc
    if percent:
        ratio = ratio / Decimal("100")
    if ratio < 0 or ratio > 1:
        raise argparse.ArgumentTypeError("比例必须在 0 到 1 之间（或写 50%）")
    return ratio


def _round(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _pct(rate: Decimal) -> str:
    return f"{(rate * 100).normalize():f}%"


def _infer_mode(args: argparse.Namespace) -> str:
    if args.mode:
        return args.mode
    if args.bonus is not None:
        return "bonus"
    if args.principal is not None and args.start and args.end:
        return "late-fee"
    if args.amount is not None:
        return "tax-inclusive"
    if args.base is not None:
        return "tax-exclusive"
    if args.tax is not None and args.reduction is not None:
        return "reduction"
    return ""


def build_result(args: argparse.Namespace) -> Dict[str, Any]:
    mode = _infer_mode(args)
    if mode not in MODES:
        raise ValueError("无法判断计算模式：请显式传 --mode")
    if mode == "late-fee":
        if not (args.start and args.end and args.day_count):
            raise ValueError("late-fee 模式必须同时传 --start/--end/--day-count（--day-count 为必填）")
        if args.principal is None:
            raise ValueError("late-fee 需要 --principal")
        daily_rate = args.daily_rate if args.daily_rate is not None else Decimal("0.0005")
        days = days_between(args.start, args.end, args.day_count)
        amount = _round(args.principal * daily_rate * Decimal(days))
        rate_text = _pct(daily_rate)
        return {
            "mode": "late-fee",
            "start": args.start.isoformat(),
            "end": args.end.isoformat(),
            "day_count": args.day_count,
            "days": days,
            "principal": str(args.principal),
            "daily_rate": str(daily_rate),
            "amount": money(amount),
            "formula": f"{args.principal} × {rate_text} × {days}",
        }
    if mode == "bonus":
        if args.bonus is None:
            raise ValueError("bonus 模式需要 --bonus（全年一次性奖金总额）")
        if args.bonus <= 0:
            raise ValueError("--bonus 必须大于 0")
        rate, quick, label, monthly = _bonus_rate(args.bonus)
        tax = _round(args.bonus * rate - quick)
        if tax < 0:
            tax = Decimal("0.00")
        critical = []
        warning = ""
        for threshold in BONUS_THRESHOLDS:
            t_tax = _bonus_tax(threshold)
            t1_tax = _bonus_tax(threshold + Decimal("1"))
            critical.append({
                "threshold": money(threshold),
                "tax_at_threshold": money(t_tax),
                "tax_at_threshold_plus_1": money(t1_tax),
                "extra_tax_for_1_yuan": money(t1_tax - t_tax),
            })
            if threshold < args.bonus <= threshold + Decimal("10000"):
                warning = (f"临界点预警：奖金 {money(args.bonus)} 元超过临界点 {money(threshold)} 元，"
                           f"适用 {_pct(rate)} 档，应纳税 {money(tax)} 元；"
                           f"{money(threshold)} 元仅需 {money(t_tax)} 元，"
                           f"多 {money(args.bonus - threshold)} 元多缴 {money(tax - t_tax)} 元。")
        return {
            "mode": "bonus",
            "bonus": money(args.bonus),
            "monthly_equivalent": money(monthly),
            "bracket": label,
            "rate": _pct(rate),
            "quick_deduction": money(quick),
            "tax": money(tax),
            "after_tax": money(args.bonus - tax),
            "formula": f"{money(args.bonus)} × {_pct(rate)} − {money(quick)}",
            "warning": warning,
            "critical_points": critical,
            "note": "全年一次性奖金单独计税（财政部 税务总局公告 2023 年第 30 号，执行至 2027-12-31）；"
                    "也可选择并入当年综合所得，本工具仅算单独计税口径。",
        }
    if mode == "tax-exclusive":
        if args.base is None or args.rate is None:
            raise ValueError("tax-exclusive 需要 --base 与 --rate")
        tax = _round(args.base * args.rate)
        return {
            "mode": "tax-exclusive",
            "base": str(args.base),
            "rate": str(args.rate),
            "tax": money(tax),
            "total": money(args.base + tax),
            "formula": f"{args.base} × {_pct(args.rate)}",
        }
    if mode == "tax-inclusive":
        if args.amount is None or args.rate is None:
            raise ValueError("tax-inclusive 需要 --amount 与 --rate")
        base = _round(args.amount / (Decimal("1") + args.rate))
        tax = args.amount - base
        return {
            "mode": "tax-inclusive",
            "amount": str(args.amount),
            "rate": str(args.rate),
            "base": money(base),
            "tax": money(tax),
            "formula": f"{args.amount} ÷ (1+{_pct(args.rate)}) × {_pct(args.rate)}",
        }
    # reduction
    if args.tax is None or args.reduction is None:
        raise ValueError("reduction 需要 --tax 与 --reduction")
    relief = _round(args.tax * args.reduction)
    return {
        "mode": "reduction",
        "tax": str(args.tax),
        "reduction_rate": str(args.reduction),
        "relief": money(relief),
        "payable": money(args.tax - relief),
        "formula": f"{args.tax} × {_pct(args.reduction)}",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="税务计算器（滞纳金/税额/价税分离/减免额/年终奖）")
    parser.add_argument("--mode", choices=MODES, help="计算模式；不传则按参数推断")
    parser.add_argument("--start", type=parse_date, help="起始日 YYYY-MM-DD（滞纳金）")
    parser.add_argument("--end", type=parse_date, help="截止日 YYYY-MM-DD（滞纳金）")
    parser.add_argument("--day-count", choices=("include-end", "exclude-end"),
                        help="include-end=含首尾；exclude-end=算头不算尾（**滞纳金 late-fee 模式必填**）")
    parser.add_argument("--principal", type=parse_decimal, help="欠缴税款本金")
    parser.add_argument("--daily-rate", type=parse_rate,
                        help="日滞纳金率，默认 0.05%%")
    parser.add_argument("--base", type=parse_decimal, help="不含税计税依据")
    parser.add_argument("--amount", type=parse_decimal, help="含税金额")
    parser.add_argument("--rate", type=parse_rate, help="税率/征收率，如 13%% 或 0.13")
    parser.add_argument("--tax", type=parse_decimal, help="应纳税额（减免额模式）")
    parser.add_argument("--bonus", type=parse_decimal, help="全年一次性奖金总额（bonus 模式）")
    parser.add_argument("--reduction", type=parse_ratio, help="减免比例，如 50%% 或 0.5")
    args = parser.parse_args()

    try:
        result = build_result(args)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
