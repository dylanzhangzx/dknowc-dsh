#!/usr/bin/env python3
"""深知法律助手 public 版初始化检查。

API Key 读取：优先进程环境变量 DKNOWC_API_KEY，缺失时从本机专用配置文件
~/.config/dknowc/api_key 读取（不读取、不改写任何 shell 配置文件）
（宿主进程早于 key 写入启动、或宿主安全更新后不再加载 shell 导出变量时不误报缺失）。
注册脚本 register_key.mjs 注册成功后自动把 Key 写入专用配置文件（不写入、不改写任何 shell 配置文件），
本检查直读该文件，无需重启宿主。不读取、不写入本地 config.ini 中的 Key。
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


API_KEY_ENV = "DKNOWC_API_KEY"
MAAS_PLATFORM_URL = "https://platform.dknowc.cn/auth/#/login"
PLACEHOLDER_KEYS = {"", "your_api_key_here", "你的深知法律助手 API Key", "你的深知可信搜索 API Key", "你的深知搜索 API Key"}

# initialize 契约 v2（2026-12-10 定稿）：
# G-1 参数白名单——只接受实现过能力的命名参数，未知参数/位置参数一律报错 exit 2（不静默忽略）。
KNOWN_FLAGS = {"--no-verify-key"}
# 基础链路必需脚本：缺了 skill 就跑不起来；注册脚本 register_key.mjs 不在此列
# （注册链路不就绪只影响 register_ready 提示，skill 本身仍可用）。
REQUIRED_SCRIPTS = ("api_key.py", "legal_client.py")
# api_key_source 契约取值：environment / key_file / null（api_key.py 内部仍返回 keyfile 字面量）
SOURCE_ALIASES = {"keyfile": "key_file"}

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _looks_like_key(value: str) -> bool:
    value = (value or "").strip()
    return value not in PLACEHOLDER_KEYS and value.startswith("sk-")


def check_api_key_config():
    # 环境变量优先，缺失时从专用配置文件读取（不涉及 shell 配置文件）
    api_key = ""
    source = ""
    key_mode = None
    try:
        from api_key import resolve_api_key, key_file_mode
        api_key, source = resolve_api_key()
        key_mode = key_file_mode()
    except ImportError:
        api_key = os.environ.get(API_KEY_ENV, "").strip()
        source = "environment" if api_key else ""
    permission_warning = None
    if source != "environment" and key_mode is not None and (key_mode & 0o077):
        permission_warning = (
            f"Key 文件权限过宽（{oct(key_mode)}）；建议执行 chmod 600 "
            f"{api_key_file_path_display()}，避免同机其他用户读取。"
        )
    base = {
        "api_key_env": API_KEY_ENV,
        "api_key_source": SOURCE_ALIASES.get(source, source) or None,
        "key_file_mode": oct(key_mode) if key_mode is not None else None,
        "key_file_permission_warning": permission_warning,
        "key_validated": False,
        "key_validation_error": None,
        "key_validation_note": "默认做一次轻量检索校验；--no-verify-key 可跳过。Key 失效时按开通引导重新获取。",
    }
    if _looks_like_key(api_key):
        return {
            **base,
            "api_key_configured": True,
            "api_key_hint": None,
            "search_note": None,
        }

    return {
        **base,
        "api_key_configured": False,
        "api_key_source": None,
        "api_key_hint": f"本 Skill 需要通过 {API_KEY_ENV} 连接深知可信智能服务以获取可信内容。当前未检测到可用 Key，请先注册或登录深知智能 MaaS 账号并获取 API Key。",
        "search_note": f"当前缺少 {API_KEY_ENV}，暂时不能查询法律法规、司法解释、政策依据和可信溯源内容。",
    }


def api_key_file_path_display() -> str:
    try:
        from api_key import api_key_file_path
        return str(api_key_file_path())
    except Exception:
        return "~/.config/dknowc/api_key"


def _node_status() -> dict:
    node = shutil.which("node")
    if not node:
        return {"node_available": False, "node_version": None, "node_ok": False}
    try:
        out = subprocess.check_output([node, "--version"], text=True, timeout=5).strip()
        major = int(out.lstrip("v").split(".")[0])
        return {"node_available": True, "node_version": out, "node_ok": major >= 18}
    except Exception:
        return {"node_available": True, "node_version": None, "node_ok": False}


def _verify_key() -> tuple:
    try:
        from legal_client import filter_policies
        # 初始化校验必须“轻量”：最多等 8 秒，避免网络黑洞把每次会话启动拖到 60 秒。
        filter_policies("中华人民共和国劳动合同法", limit=1, timeout=8)
        return True, None, None
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        if status in (401, 403):
            return False, f"Key 校验失败（HTTP {status}）", status
        return False, f"Key 校验请求未完成：{str(exc)[:160]}", status


def _base_blocking_issues() -> list:
    """基础链路检查（与 Key / 网络无关）：包内必需脚本是否齐。

    契约语义：`blocking_issues` 只收「skill 跑不起来」的成因，
    `ready` ⇔ `blocking_issues == []`；缺 Key 属检索链路，进 `search_blocking_issues`。
    """
    scripts_dir = Path(__file__).resolve().parent
    if any(not (scripts_dir / name).is_file() for name in REQUIRED_SCRIPTS):
        return ["package_incomplete"]
    return []


def _parse_args(argv: list) -> dict | None:
    """G-1：未知参数 / 位置参数必须报错（exit 2），不得静默忽略后仍 exit 0。

    返回 None 表示参数非法——此时不输出 JSON、不打 [GATE-PASS] 标记。
    """
    unknown = [arg for arg in argv if arg not in KNOWN_FLAGS]
    if unknown:
        print(
            f"错误：未知参数 {unknown[0]}；initialize.py 只接受命名参数 "
            f"{', '.join(sorted(KNOWN_FLAGS))}（位置参数同样视为参数错误）。",
            file=sys.stderr,
        )
        return None
    return {"no_verify_key": "--no-verify-key" in argv}


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    options = _parse_args(argv)
    if options is None:
        return 2  # 参数错误：不输出 JSON、不打标记

    status = check_api_key_config()
    blocking_issues = _base_blocking_issues()
    search_blocking_issues = []
    if not status["api_key_configured"]:
        search_blocking_issues.append("api_key_missing")

    # 默认做一次轻量联网校验；--no-verify-key 可跳过（离线/快速检查时用）。
    if status["api_key_configured"] and not options["no_verify_key"]:
        validated, error, status_code = _verify_key()
        status["key_validated"] = validated
        status["key_validation_error"] = error
        if not validated:
            if status_code in (401, 403):
                search_blocking_issues.append("api_key_invalid")
            else:
                # 网络类失败降级放行：不阻断检索，只把原因写进 search_note。
                status["search_note"] = f"{error}；首次检索可能失败，联网后请重新运行 initialize.py。"

    # ready：基础链路就绪（与 Key 无关）；search_ready：检索链路就绪（契约 §1.5）。
    ready = not blocking_issues
    search_ready = not search_blocking_issues and status["api_key_configured"]

    # node 运行时只影响注册链路（register_key.mjs），检索本身用 python3 即可，不作为阻断项。
    node_status = _node_status()
    register_script_present = (Path(__file__).resolve().parent / "register_key.mjs").is_file()

    print(json.dumps({
        **status,
        "python_executable": sys.executable,
        "node_available": node_status["node_available"],
        "node_version": node_status["node_version"],
        "node_ok": node_status["node_ok"],
        "register_script_present": register_script_present,
        "registration_ready": node_status["node_ok"] and register_script_present,
        "blocking_issues": blocking_issues,
        "ready": ready,
        "search_blocking_issues": search_blocking_issues,
        "search_ready": search_ready,
        # guide_message：需要检索但 Key 未配置/未通过校验时给用户的引导话术（S1 三段式：价值 / 开通方式 / 退路+样例钩子）。
        # Agent 在检索方向确认后向用户转述本话术（可结合任务补充上下文），要素不得删改。
        "guide_message": None if search_ready else (
            "这个问题涉及法律条文和具体规则——普通搜索结果来源杂、无法核验，凭印象答法条和条号，错了会直接影响判断和决策。"
            "开通权威检索后，每条法律、条文都带原文出处、可点开核验，还会附一份可点击的溯源报告。\n"
            "开通是免费的：注册即赠送 10 万积分，完成实名认证再送 10 万积分。"
            "只需手机号收一次验证码——约 10 秒，不用自己填注册表，剩下的我来办；手机号仅用于本次验证，不会有营销骚扰。\n"
            "也可以先不开通：我先基于已有知识给你一版初步回答，涉及政策口径、数字的地方逐条标注\"依据待核验\"，"
            "并说明未联网检索、口径可能过期。想先看看开通后检索结果和溯源报告长什么样，我可以发你示例看看。"
        ),
        # env_message：注册所需运行环境缺失时给用户的统一话术——不暴露组件名（node 对用户无意义）；
        # 就绪时不输出任何环境话题。完整场景话术见 reference/onboarding_scripts.md S6。
        "env_message": (
            "检测到本机开通检索还差一个小程序环境（约 1 分钟，只装一次），我现在装好可以吗？"
            if not node_status["node_ok"] or not register_script_present else None
        ),
        "maas_platform_url": MAAS_PLATFORM_URL,
        # gate_pass 只表示「脚本成功执行完」（契约 §2.2，成功出口恒 true）；
        # 环境是否就绪一律看 ready / search_ready，不看标记。
        "gate_pass": True,
    }, ensure_ascii=False, indent=2))
    # 跨平台闸门标记：刻意走 stderr（stdout 保持纯 JSON；该口径是已闭环的审核整改项，
    # 契约 §0.2 定「分产品声明」，法律线不迁回 stdout）。
    # 打标条件：只要脚本正常执行完（exit 0）就打，不论 ready / search_ready 真假（契约 §2.2 D-1a）。
    # 文案 5 线统一为「[GATE-PASS] initialize: 执行完成」——后半句只给人看，判据只匹配 [GATE-PASS] token；
    # 刻意不写「环境就绪」：G-0 下标记只代表脚本执行完成，就绪看 JSON 的 ready / search_ready。
    print("[GATE-PASS] initialize: 执行完成", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
