#!/usr/bin/env python3
"""深知税务助手 Skill 初始化检查。

API Key 读取：优先进程环境变量 DKNOWC_API_KEY，缺失时从本机专用配置文件
~/.config/dknowc/api_key（或 DKNOWC_CONFIG_DIR 指定路径）读取
（不读取、不改写任何 shell 配置文件；宿主进程早于 key 写入启动、或宿主安全更新后
不再加载 shell 导出变量时不误报缺失）。注册脚本 register_key.mjs 注册成功后自动把
Key 写入专用配置文件，本检查直读该文件，无需重启宿主。

Key 校验口径：格式检查（非占位符 + sk- 前缀 + 长度）后，默认再做一次
轻量真实检索校验（policies/filter，limit=1，8 秒超时）：
- 401/403 → search_ready=false，search_blocking_issues=["api_key_invalid"]；
- 网络超时/5xx → 降级放行，key_validated=false，提示首次检索可能失败；
- --no-verify-key 可跳过真实校验（离线/快速检查）。

输出契约（2026-12-10 统一契约）：
- stdout 恒为一段 JSON；[GATE-PASS] 标记只走 stderr（stdout 保持纯 JSON）。
- 只要脚本正常执行完（exit 0）就打标记，与 ready/search_ready 真假无关；
  环境是否就绪只看 JSON 的 ready（基础链路）/ search_ready（检索链路）。
- 退出码：正常 0；未知参数或参数非法 2（打错误信息，不输出 JSON、不打标记）。
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path


API_KEY_ENV = "DKNOWC_API_KEY"
MAAS_PLATFORM_URL = "https://platform.dknowc.cn/auth/#/login"
PLACEHOLDER_KEYS = {"", "your_api_key_here", "你的深知税务助手 API Key", "你的深知可信搜索 API Key", "你的深知搜索 API Key"}
# register_key.mjs 使用全局 fetch，要求 Node 18+；低版本会在注册链路才失败，这里提前暴露
MIN_NODE_MAJOR = 18
GATE_MARKER = "[GATE-PASS] initialize: 执行完成"

sys.path.insert(0, str(Path(__file__).resolve().parent))


class _ArgumentParser(argparse.ArgumentParser):
    """未知参数/非法参数必须报错（契约 G-1）：中文提示 + exit 2。

    不输出 JSON、不打 [GATE-PASS]——参数写错不得被当成「初始化成功」。
    """

    def error(self, message):
        if message.startswith("unrecognized arguments:"):
            unknown = message.split(":", 1)[1].strip()
            print(f"错误：未知参数 {unknown}", file=sys.stderr)
        else:
            print(f"错误：参数非法：{message}", file=sys.stderr)
        raise SystemExit(2)


def parse_args(argv=None) -> argparse.Namespace:
    """参数白名单：本产品只实现 --no-verify-key（能力对应式，不造空转参数）。

    allow_abbrev=False：--no-verify 这类缩写按未知参数处理，不静默放行。
    --help 保留（argparse 默认）：可查看用法，exit 0；其余未登记参数一律 exit 2。
    """
    parser = _ArgumentParser(allow_abbrev=False, prog="initialize.py")
    parser.add_argument("--no-verify-key", action="store_true",
                        help="跳过 Key 联网校验（离线/快速检查）")
    return parser.parse_args(argv)


def _looks_like_key(value: str) -> bool:
    value = (value or "").strip()
    return value not in PLACEHOLDER_KEYS and value.startswith("sk-") and len(value) >= 20


def _node_runtime() -> dict:
    """node 可用性检查（2026-11-06 审核修复：查版本不只查存在）。"""
    if shutil.which("node") is None:
        return {"node_available": False, "node_version": None}
    try:
        out = subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=5)
        m = re.search(r"v(\d+)", out.stdout or "")
        major = int(m.group(1)) if m else None
    except (OSError, subprocess.SubprocessError):
        major = None
    return {
        "node_available": major is None or major >= MIN_NODE_MAJOR,
        "node_version": f"v{major}" if major is not None else "unknown",
        "node_version_ok": major is not None and major >= MIN_NODE_MAJOR,
    }


def _basic_blocking_issues() -> list:
    """基础链路阻断项（只收解释器/依赖/包内脚本类问题）。

    本产品的基础链路 = Python 解释器 + 标准库 + 包内脚本；脚本能执行到这里，
    说明解释器与包体可用，故默认无阻断项。Key 类问题一律进
    search_blocking_issues，不得把 ready 置 false（就绪与 Key 解耦）。
    """
    return []


def check_api_key_config():
    # 环境变量优先，缺失时从专用配置文件读取（不涉及 shell 配置文件）
    api_key = ""
    source = ""
    try:
        from api_key import resolve_api_key
        api_key, source = resolve_api_key()
    except ImportError:
        api_key = os.environ.get(API_KEY_ENV, "").strip()
        source = "environment" if api_key else ""
    base = {
        "key_validated": False,
        "key_validation_error": None,
        "key_validation_ms": None,
        "key_validation_note": "默认做一次轻量检索校验；--no-verify-key 可跳过。Key 失效时按开通引导重新获取。",
    }
    # 来源取值按契约枚举：environment / key_file / null（api_key.py 内部写作 keyfile）
    normalized_source = {"keyfile": "key_file"}.get(source, source) or "environment"
    if _looks_like_key(api_key):
        return {
            **base,
            "api_key_configured": True,
            "api_key_check": "format + 轻量真实检索校验（policies/filter，limit=1，8 秒超时）",
            "api_key_env": API_KEY_ENV,
            "api_key_source": normalized_source,
            "api_key_hint": None,
            "search_ready": True,
            "search_note": None,
        }

    return {
        **base,
        "api_key_configured": False,
        "api_key_check": "format-only（未配置 Key，未发起真实校验）",
        "api_key_env": API_KEY_ENV,
        "api_key_source": None,
        "api_key_hint": f"本 Skill 需要通过 {API_KEY_ENV} 连接深知可信智能服务以获取可信内容。当前未检测到可用 Key，请先注册或登录深知智能 MaaS 账号并获取 API Key。",
        "search_ready": False,
        "search_note": f"当前缺少 {API_KEY_ENV}，暂时不能查询税收政策、优惠条件、申报期限和可信溯源内容。",
    }


def _verify_key() -> tuple:
    """轻量真实校验：最多等 8 秒，避免网络黑洞把会话启动拖到 60 秒。"""
    try:
        from tax_client import filter_policies
        filter_policies("中华人民共和国个人所得税法", limit=1, timeout=8)
        return True, None, None
    except Exception as exc:  # noqa: BLE001
        status = getattr(exc, "status_code", None)
        body = getattr(exc, "body", None)
        code = body.get("code") if isinstance(body, dict) else None
        if status in (401, 403) or code in (401, 403):
            return False, f"Key 校验失败（鉴权 {status or code}）", status or code
        return False, f"Key 校验请求未完成：{str(exc)[:160]}", status


def apply_key_validation(status: dict, search_blocking_issues: list,
                         no_verify_key: bool = False) -> tuple:
    """执行轻量校验并落到状态：401/403 阻断检索（进 search_blocking_issues）；网络/5xx 降级放行。"""
    if not status.get("api_key_configured") or no_verify_key:
        return status, search_blocking_issues
    started = time.perf_counter()
    validated, error, status_code = _verify_key()
    status["key_validation_ms"] = int((time.perf_counter() - started) * 1000)
    status["key_validated"] = validated
    status["key_validation_error"] = error
    if not validated:
        if status_code in (401, 403):
            status["search_ready"] = False
            status["search_note"] = "当前 Key 未通过校验，已停止检索；请按开通引导重新获取。"
            if "api_key_invalid" not in search_blocking_issues:
                search_blocking_issues.append("api_key_invalid")
        else:
            status["search_note"] = (
                f"{error}；已降级放行，首次检索可能失败，联网后请重新运行 initialize.py。"
            )
    return status, search_blocking_issues


def main(argv=None) -> int:
    args = parse_args(argv)

    status = check_api_key_config()
    # ready：基础链路是否就绪（与 Key 无关）；search_ready：能否联网检索。两者按契约拆开。
    blocking_issues = _basic_blocking_issues()
    search_blocking_issues = []
    if not status["api_key_configured"]:
        search_blocking_issues.append("api_key_missing")

    # 默认做一次轻量联网校验；--no-verify-key 可跳过（离线/快速检查时用）。
    status, search_blocking_issues = apply_key_validation(
        status, search_blocking_issues, no_verify_key=args.no_verify_key)

    # node 运行时只影响注册链路（register_key.mjs，需 18+），检索本身用 python3 即可，不作为阻断项。
    node = _node_runtime()
    # 注册脚本存在性检查（2026-11-06 发布收口要求）：打包缺文件时提前暴露，而不是等用户开通才失败。
    register_script = Path(__file__).resolve().parent / "register_key.mjs"
    register_script_available = register_script.is_file()
    # 注册就绪键按契约定名 registration_ready（只作环境提示，不进 blocking_issues）。
    registration_ready = bool(node["node_available"] and register_script_available)

    ready = not blocking_issues
    search_ready = bool(status["api_key_configured"] and not search_blocking_issues)
    status["search_ready"] = search_ready

    # gate_pass：脚本成功执行出口恒 true（契约「成功即打」）；就绪与否，只看 ready/search_ready。
    gate_pass = True

    guide_message = None
    if not search_ready:
        # guide_message：需要检索但检索链路未就绪时给用户的引导话术（S1 三段式：价值 / 开通方式 / 退路+样例钩子）。
        # Agent 在检索方向确认后向用户转述本话术（可结合任务补充上下文），要素不得删改。
        guide_message = (
            "这个问题涉及税收政策和具体标准——税率、扣除标准、优惠条件按年度调整，凭印象答容易拿旧口径当现行政策，直接影响申报和缴税。"
            "开通权威检索后，每条结论都带政策原文出处、文号与日期，可点开核验，还会附一份可点击的溯源报告。\n"
            "开通是免费的：注册即赠送 10 万积分，完成实名认证再送 10 万积分。"
            "开通时，我会用你的手机号在 platform.dknowc.cn 上注册一个第三方账号（深知智能 MaaS 检索账号），"
            "并在本机生成一个访问密钥，保存在 ~/.config/dknowc/api_key（只存本机，不上传、不外传）；"
            "你只需收一次注册验证码并告诉我——约 10 秒，不用自己填注册表。手机号仅用于本次注册验证，不会有营销骚扰。"
            "不想继续时，可以在 platform.dknowc.cn 的账号设置中注销该账号，或删除本机密钥文件 ~/.config/dknowc/api_key 完成注销/解绑。\n"
            "也可以先不开通：我先基于已有知识给你一版初步回答，涉及税率、扣除标准、优惠期限的地方逐条标注\"依据待核验\"，"
            "并说明未联网检索、口径可能过期。想先看看开通后检索结果和溯源报告长什么样，我可以发你示例看看。"
        )

    print(json.dumps({
        **status,
        "gate_pass": gate_pass,
        "python_executable": sys.executable,
        "node_available": node["node_available"],
        "node_version": node["node_version"],
        "node_version_ok": node.get("node_version_ok", False),
        "register_script_available": register_script_available,
        "registration_ready": registration_ready,
        "blocking_issues": blocking_issues,
        "search_blocking_issues": search_blocking_issues,
        "ready": ready,
        "search_ready": search_ready,
        "guide_message": guide_message,
        # env_message：注册所需运行环境缺失时给用户的统一话术——不暴露组件名（node 对用户无意义）；
        # 就绪时不输出任何环境话题。完整场景话术见 reference/onboarding_scripts.md S6。
        "env_message": (
            "检测到本机开通检索还差一个小程序环境（约 1 分钟，只装一次），我现在装好可以吗？"
            if not node["node_available"] else None
        ),
        "maas_platform_url": MAAS_PLATFORM_URL,
    }, ensure_ascii=False, indent=2))
    # 标记走 stderr：stdout 保持纯 JSON（观察 2，对齐法律 1.0.5）；成功即打，不看 ready/search_ready。
    print(GATE_MARKER, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
