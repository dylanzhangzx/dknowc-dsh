#!/usr/bin/env python3
"""并行执行多条 legal_search.py 检索，并做重复查询去重（2026-12-17 性能优化）。

背景（部分宿主 实测）：T2 中链路 17 次检索串行 84.7s、T3 4 次法条检索串行 38.6s；
其中还有同一 query/region 的重复调用。本脚本把「同题独立检索」放进一个进程并行跑，
默认并发 3（避免 429），按 args 签名去重，输出每个任务的耗时/状态汇总。

用法：
  python3 scripts/search_batch.py --run <run目录> --plan plan.json [--jobs 3] [--dry-run]

plan.json 结构（每个 job 的 args 直接透传给 legal_search.py，可含 --output）：
  {"jobs": [
    {"output": "legal_q1.json", "args": ["--query", "…", "--region", "深圳市"]},
    {"output": "legal_q2.json", "args": ["--query", "…", "--region", "深圳市", "--search-channel", "webSearch"]},
    {"output": "legal_art38.json", "args": ["--law", "中华人民共和国劳动合同法", "--article", "38"]}
  ]}

约定：
  - 每个 job 必须有唯一 output（相对 --run），args 不写 --output/--run（由本脚本补）。
  - 去重键：args 规范化（忽略 output）后完全相同的 job 只跑一次，后续标记 duplicate。
  - 退出码：全部成功=0；任一失败=1（失败原因写进 summary，便于 Agent 一次看到全部问题）。
"""
from __future__ import annotations

import argparse
import concurrent.futures as futures
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
LEGAL_SEARCH = SCRIPT_DIR / "legal_search.py"
SAFE_NAME = re.compile(r"^[^/\\]+\.json$")


def norm_sig(args: list[str]) -> str:
    """规范化检索参数作为去重键：去掉 --output/--run；值统一空格。"""
    out: list[str] = []
    i = 0
    while i < len(args):
        a = str(args[i])
        if a in ("--output", "-o", "--run"):
            i += 2
            continue
        if a.startswith("--output=") or a.startswith("--run="):
            i += 1
            continue
        out.append(a)
        i += 1
    return " ".join(out)


def run_one(job: dict, run_dir: Path, timeout: int) -> dict:
    name = str(job.get("output") or "").strip()
    args = [str(x) for x in (job.get("args") or [])]
    started = time.perf_counter()
    cmd = [sys.executable, str(LEGAL_SEARCH), *args, "--run", str(run_dir), "--output", name]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        elapsed = int((time.perf_counter() - started) * 1000)
        ok = proc.returncode == 0
        out_path = run_dir / name
        size = out_path.stat().st_size if out_path.exists() else 0
        return {
            "output": name,
            "status": "ok" if ok else "failed",
            "exit": proc.returncode,
            "elapsed_ms": elapsed,
            "bytes": size,
            "stderr_tail": (proc.stderr or "").strip().splitlines()[-3:],
        }
    except subprocess.TimeoutExpired:
        return {"output": name, "status": "timeout", "exit": None,
                "elapsed_ms": int((time.perf_counter() - started) * 1000), "bytes": 0,
                "stderr_tail": [f"超过 {timeout}s"]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="并行执行多条 legal_search 检索（去重）")
    ap.add_argument("--run", required=True, help="会话 run 目录")
    ap.add_argument("--plan", required=True, help="检索计划 JSON 文件")
    ap.add_argument("--jobs", type=int, default=3, help="并发数（默认 3，避免接口 429）")
    ap.add_argument("--timeout", type=int, default=180, help="单条超时秒数")
    ap.add_argument("--dry-run", action="store_true", help="只校验计划与去重，不发请求")
    args = ap.parse_args(argv)

    run_dir = Path(args.run).expanduser().resolve()
    if not run_dir.is_dir():
        print(json.dumps({"status": "error", "message": f"run 目录不存在：{run_dir}"}, ensure_ascii=False))
        return 2

    try:
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"status": "error", "message": f"计划不可读：{exc}"}, ensure_ascii=False))
        return 2
    jobs = plan.get("jobs") if isinstance(plan, dict) else plan
    if not isinstance(jobs, list) or not jobs:
        print(json.dumps({"status": "error", "message": "plan.jobs 必须是非空数组"}, ensure_ascii=False))
        return 2

    seen: dict[str, str] = {}
    seen_out: set[str] = set()
    errors: list[str] = []
    unique: list[dict] = []
    duplicates: list[dict] = []
    for idx, job in enumerate(jobs, 1):
        if not isinstance(job, dict):
            errors.append(f"第 {idx} 个 job 必须是对象")
            continue
        name = str(job.get("output") or "").strip()
        if not SAFE_NAME.match(name):
            errors.append(f"第 {idx} 个 job 的 output 非法（须为不含路径的 *.json）：{name!r}")
            continue
        if name in seen_out:
            errors.append(f"output 重复：{name}")
            continue
        seen_out.add(name)
        sig = norm_sig([str(x) for x in (job.get("args") or [])])
        if sig in seen:
            duplicates.append({"output": name, "duplicate_of": seen[sig]})
            continue
        seen[sig] = name
        unique.append(job)

    summary = {"status": "ok", "run": str(run_dir), "jobs": len(jobs),
               "unique": len(unique), "duplicates": duplicates, "errors": errors,
               "results": []}
    if errors:
        summary["status"] = "error"
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 1
    if args.dry_run:
        summary["status"] = "dry-run"
        summary["plan"] = [{"output": j["output"], "args": j["args"]} for j in unique]
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    started = time.perf_counter()
    with futures.ThreadPoolExecutor(max_workers=max(1, min(args.jobs, len(unique)))) as pool:
        fut_map = {pool.submit(run_one, job, run_dir, args.timeout): job for job in unique}
        for fut in futures.as_completed(fut_map):
            summary["results"].append(fut.result())
    summary["results"].sort(key=lambda r: r["output"])
    summary["wall_ms"] = int((time.perf_counter() - started) * 1000)
    summary["sum_ms"] = sum(r["elapsed_ms"] for r in summary["results"])
    if any(r["status"] != "ok" for r in summary["results"]):
        summary["status"] = "partial_failed"
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"[{'GATE-PASS' if summary['status']=='ok' else 'GATE-FAIL'}] search_batch "
          f"{len(summary['results'])} 条，wall {summary['wall_ms']}ms / sum {summary['sum_ms']}ms",
          file=sys.stderr)
    return 0 if summary["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
