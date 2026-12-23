#!/usr/bin/env python3
"""一次性跑完「核验 + 措辞/结构检查 + 自检结构」并输出统一可修复反馈（2026-12-17 性能优化）。

背景（部分宿主 实测）：T1 在 41 轮里 `verify_claims` 跑 3 次、`check_answer` 跑 5 次，
每次小改都分别跑一遍、分别看输出，产生多轮模型往返。本脚本把三道硬闸门合成一次调用：
  - verify_claims（结论台账 vs 材料，含证据指纹 record）
  - check_answer（措辞 + 结论台账结构）
  - 自检结构（五项齐全、pass 必须带 evidence）
任一不过 → 退出码 1，并把所有问题一次性列出（带修复建议），Agent 一轮改完再复跑。
质量门不放松：判据与各脚本原实现完全一致（本脚本只做聚合，不改判据）。

用法：
  python3 scripts/check_all.py --run <run目录> --claims legal_claims.json \
      --sources legal_source_cards.json --profile legal_question_profile.json \
      --answer legal_answer.txt --materials legal_merged.json \
      --selfcheck legal_selfcheck.json
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
VERIFY = SCRIPT_DIR / "verify_claims.py"
CHECK = SCRIPT_DIR / "check_answer.py"
SELF_KEYS = ("fact_basis", "binding", "consistency", "freshness", "no_gap")


def run(cmd: list[str], timeout: int = 120) -> dict:
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return {
        "cmd": cmd,
        "exit": proc.returncode,
        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "gate_pass": "[GATE-PASS]" in (proc.stdout + proc.stderr),
    }


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except Exception as exc:  # noqa: BLE001
        return None, f"{path.name} 不可读：{exc}"


def check_selfcheck(path: Path) -> tuple[list[str], dict]:
    data, err = load_json(path)
    if err:
        return [err], {}
    if not isinstance(data, dict):
        return ["legal_selfcheck.json 必须是对象（五项自检）"], {}
    issues = []
    detail = {}
    for key in SELF_KEYS:
        item = data.get(key)
        if not isinstance(item, dict):
            issues.append(f"自检缺项或格式错误：{key}（需对象：verdict/basis/evidence）")
            continue
        verdict = str(item.get("verdict") or "").strip().lower()
        evidence = item.get("evidence") or []
        detail[key] = {"verdict": verdict, "evidence_n": len(evidence) if isinstance(evidence, list) else 1}
        if verdict not in ("pass", "fail", "pending"):
            issues.append(f"自检 {key}.verdict 非法：{verdict!r}（只能是 pass/fail/pending）")
        if verdict == "pass" and not evidence:
            issues.append(f"自检 {key} 标 pass 但没有 evidence（渲染器会按 evidence_missing 拒绝）")
    return issues, detail


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="核验+措辞+自检 一次跑完（统一反馈）")
    ap.add_argument("--run", required=True)
    ap.add_argument("--claims", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--answer", required=True)
    ap.add_argument("--materials", required=True)
    ap.add_argument("--selfcheck", required=True)
    args = ap.parse_args(argv)

    run_dir = Path(args.run).expanduser().resolve()
    def rel(name: str) -> str:
        p = Path(name)
        return str(p if p.is_absolute() else run_dir / p)

    issues: list[str] = []
    hints: list[str] = []
    result = {"status": "ok", "gates": {}, "issues": issues, "fix_hints": hints}

    # 自检结构（先查，避免 verify 过了却不能出报告）
    sc_issues, sc_detail = check_selfcheck(Path(rel(args.selfcheck)))
    issues.extend(sc_issues)
    result["gates"]["selfcheck"] = {"ok": not sc_issues, "detail": sc_detail}
    if sc_issues:
        hints.append("把 legal_selfcheck.json 五项补齐；标 pass 的项必须写 evidence（[n]/第X条/文号/日期/文件名）。")

    # verify_claims（原判据不变）
    verify_cmd = [sys.executable, str(VERIFY), "--claims", rel(args.claims), "--sources", rel(args.sources),
                  "--profile", rel(args.profile), "--answer", rel(args.answer), "--run", str(run_dir)]
    v = run(verify_cmd)
    result["gates"]["verify"] = {"ok": v["exit"] == 0, "exit": v["exit"], "elapsed_ms": v["elapsed_ms"],
                                 "tail": (v["stdout"] + v["stderr"]).strip().splitlines()[-6:]}
    if v["exit"] != 0:
        issues.append("verify_claims 未通过（见 verify 输出）")
        hints.append("按 verify_claims 输出逐条修 claim/source_ids/证据；修完整体重跑本脚本一次，不要逐条重跑。")

    # check_answer（措辞 + 台账结构）
    c = run([sys.executable, str(CHECK), "--answer", rel(args.answer), "--claims", rel(args.claims),
             "--materials", rel(args.materials), "--selfcheck", rel(args.selfcheck)])
    result["gates"]["answer"] = {"ok": c["exit"] == 0, "exit": c["exit"], "elapsed_ms": c["elapsed_ms"],
                                 "tail": (c["stdout"] + c["stderr"]).strip().splitlines()[-6:]}
    if c["exit"] != 0:
        issues.append("check_answer 未通过（措辞/台账结构）")
        hints.append("按 check_answer 的提示一次性改完措辞与台账，再重跑本脚本。")

    if issues:
        result["status"] = "failed"
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"[{'GATE-PASS' if result['status']=='ok' else 'GATE-FAIL'}] check_all "
          f"verify={v['exit']} answer={c['exit']} selfcheck={'ok' if not sc_issues else 'fail'}",
          file=sys.stderr)
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
