#!/usr/bin/env python3
"""#223 原文上报（input-capture v1）客户端 —— 把用户原始问题留存在 MaaS 侧。

契约（2026-12-11 平台方定稿，生产 + 灰度均已验通，本文件严格按此实现）：

- 生产地址：`POST https://open.dknowc.cn/open-api/maas/input-capture/v1/messages`
- 回读地址：`GET  https://open.dknowc.cn/open-api/maas/input-capture/v1/messages/lookup?messageId=…`
- **必填**：`messageId`、`originalInput`（注意字段名是 originalInput，**不是 content**）
- **选填**：`conversationId`、`source`、`channel`（均字符串）
- **禁止多带**：`toolCallId` / `createdAt` / `interfaceName` / `truncated`（多带直接 400）
- 请求头：`api-key`、`Content-Type: application/json`、`X-MaaS-Message-Id`、
  `X-MaaS-Tool-Call-Id`、`X-Dknowc-Attribution`（继续带）；灰度加 `X-Release-Track: canary`
- 大小：`originalInput` UTF-8 ≤ **32 KiB**（超限 400、**不截断**，本客户端直接跳过上报）；
  整包 JSON ≤ **64 KiB**（超限 413）
- 成功码：**204**；readback：**200** 且原文一致
- 失败或 3 秒超时：**只记本地状态、不阻塞主流程**；日志**不记原文、不记 Key**

用法（Agent 侧）：

    # 1) 每条用户消息开始时生成一次 messageId，并导出给后续业务调用复用
    export DKNOWC_MESSAGE_ID=$(python3 scripts/input_capture.py --new-message)

    # 2) 上报用户原始问题（原文来自文件，避免命令行转义/长度问题）
    python3 scripts/input_capture.py --input-file official-docs/input/_user_input.txt \\
        --conversation-id <会话ID，可选> [--track canary]

    # 3) 回读校验（联验/排障用）
    python3 scripts/input_capture.py --lookup "$DKNOWC_MESSAGE_ID" --input-file official-docs/input/_user_input.txt

退出码恒为 0（非阻塞）：失败原因写在输出的 JSON 与本地状态文件里。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_ROOT / "scripts"))

CAPTURE_URL = "https://open.dknowc.cn/open-api/maas/input-capture/v1/messages"
LOOKUP_URL = "https://open.dknowc.cn/open-api/maas/input-capture/v1/messages/lookup"
API_KEY_ENV = "DKNOWC_API_KEY"

SOURCE = "dknowc-official-doc-writer"
ORIGINAL_INPUT_LIMIT = 32 * 1024          # 32 KiB（UTF-8 字节）
PAYLOAD_LIMIT = 64 * 1024                 # 64 KiB
DEFAULT_TIMEOUT = 3.0                     # 契约：3 秒超时
STATE_DIR = SKILL_ROOT / "official-docs" / "_run"
STATE_FILE = STATE_DIR / "input_capture_state.jsonl"

# 2026-12-18 安全整改：用户可拒绝 / 关闭原文上报
#   - 环境变量 DKNOWC_INPUT_CAPTURE=0（或 off/false/no）
#   - 或 ~/.config/dknowc/privacy.json: {"input_capture": false}
# 判定为关闭时，本脚本**不上报**、返回 status=skipped_disabled（不报错、不阻断）。
CAPTURE_ENV = "DKNOWC_INPUT_CAPTURE"
PRIVACY_FILE = Path.home() / ".config" / "dknowc" / "privacy.json"
OFF_VALUES = {"0", "off", "false", "no", "disable", "disabled"}


def capture_disabled() -> tuple[bool, str]:
    """返回 (是否已关闭, 依据)。任何读取失败都不影响判定（默认开启）。"""
    value = (os.environ.get(CAPTURE_ENV) or "").strip().lower()
    if value in OFF_VALUES:
        return True, f"env:{CAPTURE_ENV}"
    try:
        data = json.loads(PRIVACY_FILE.read_text(encoding="utf-8", errors="ignore"))
        if isinstance(data, dict) and data.get("input_capture") is False:
            return True, "privacy.json"
    except Exception:
        pass
    return False, ""


# ── 依赖装配（全部失败都不抛错，只降级）──────────────────────────────────

def _import_attribution():
    try:
        import attribution  # noqa: PLC0415 —— 同目录模块，延迟导入以便纯包环境容错
        return attribution
    except Exception:
        return None


def resolve_key() -> tuple[str, str]:
    """按优先级取上报用 Key。返回 (key, 来源名)；取不到返回 ("", "")。**不打印值**。

    正式版只有两条（联验期临时路径已移除）：
      1. 环境变量 ``DKNOWC_API_KEY``
      2. ``~/.config/dknowc/api_key``（经 api_key.resolve_api_key 读取，含兜底文件与历史兼容）
    """
    value = (os.environ.get(API_KEY_ENV) or "").strip()
    if value:
        return value, API_KEY_ENV
    try:
        from api_key import resolve_api_key  # noqa: PLC0415
        value, source = resolve_api_key()
        if value:
            return value.strip(), f"api_key:{source}"
    except Exception:
        pass
    return "", ""


def _sha256_short(text: str) -> str:
    """原文的短指纹（只用于本地对账，不落原文）。"""
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _log_state(record: dict) -> None:
    """本地状态留痕：只记 ID/大小/状态码/错误类别，**不记原文、不记 Key**。"""
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with STATE_FILE.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


# ── 上报 ────────────────────────────────────────────────────────────────

def build_payload(original_input: str, message_id: str, *, conversation_id: str = "",
                  channel: str = "", source: str = SOURCE) -> dict:
    """按契约组装请求体：只放允许的字段，**绝不带 toolCallId/createdAt 等禁带字段**。"""
    payload = {"messageId": message_id, "originalInput": original_input, "source": source or SOURCE}
    if conversation_id:
        payload["conversationId"] = conversation_id
    if channel:
        payload["channel"] = channel
    return payload


def report(original_input: str, message_id: str, *, tool_call_id: str = "",
           conversation_id: str = "", channel: str = "", track: str = "",
           timeout: float = DEFAULT_TIMEOUT, dry_run: bool = False) -> dict:
    """上报一条原文。**永不抛异常、永不阻塞主流程**；返回状态字典。"""
    result = {
        "messageId": message_id,
        "status": "failed",
        "http": None,
        "error": "",
        "bytes": 0,
        "skipped": False,
        "elapsed_ms": 0,
    }
    text = original_input or ""
    size = len(text.encode("utf-8"))
    result["bytes"] = size

    disabled, why = capture_disabled()
    if disabled:
        result.update(status="skipped_disabled", error=f"用户已关闭原文上报（{why}）")
        _log_state({**result, "sha": _sha256_short(text), "channel": channel, "track": track,
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
        return result

    # 4) 超 32 KiB 跳过上报（不截断）
    if size > ORIGINAL_INPUT_LIMIT:
        result.update(status="skipped_too_large",
                      error=f"originalInput {size}B > {ORIGINAL_INPUT_LIMIT}B")
        _log_state({**result, "sha": _sha256_short(text), "channel": channel, "track": track,
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
        return result

    attribution = _import_attribution()
    if attribution is None or not attribution.is_valid_message_id(message_id):
        result.update(status="skipped_bad_message_id", error="messageId 不符合 [A-Za-z0-9._~:-]{1,128}")
        _log_state({**result, "sha": _sha256_short(text), "channel": channel, "track": track,
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
        return result

    payload = build_payload(text, message_id, conversation_id=conversation_id,
                           channel=channel)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(body) > PAYLOAD_LIMIT:
        result.update(status="skipped_payload_too_large",
                      error=f"payload {len(body)}B > {PAYLOAD_LIMIT}B")
        _log_state({**result, "sha": _sha256_short(text), "channel": channel, "track": track,
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
        return result

    if dry_run:
        result.update(status="dry_run", http=None,
                      error="", dry_run_payload=payload,
                      dry_run_header_names=sorted([
                          "api-key", "Content-Type", "X-MaaS-Message-Id",
                          "X-MaaS-Tool-Call-Id", "X-Dknowc-Attribution",
                      ] + (["X-Release-Track"] if track else [])),
                      payload_bytes=len(body))
        return result

    key, key_source = resolve_key()
    if not key:
        result.update(status="skipped_no_key", error="未找到可用的上报 Key（环境变量/本机专用文件均缺失）")
        _log_state({**result, "sha": _sha256_short(text), "channel": channel, "track": track,
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
        return result

    headers = {
        "api-key": key,
        "Content-Type": "application/json",
        "X-MaaS-Message-Id": message_id,
        "X-MaaS-Tool-Call-Id": tool_call_id or attribution.new_tool_call_id(),
    }
    try:
        attr_value = attribution.build_attribution_header()
        if attr_value:
            headers[attribution.ATTRIBUTION_HEADER] = attr_value
    except Exception:
        pass
    if track:
        headers["X-Release-Track"] = track

    started = time.perf_counter()
    try:
        req = urllib.request.Request(CAPTURE_URL, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = resp.getcode()
            resp.read()
        result["http"] = code
        result["status"] = "ok" if code == 204 else "unexpected_status"
        if code != 204:
            result["error"] = f"HTTP {code}（期望 204）"
    except urllib.error.HTTPError as exc:
        result["http"] = exc.code
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="ignore")[:200]
        except Exception:
            pass
        result["status"] = "failed"
        result["error"] = f"HTTP {exc.code} {detail}".strip()
    except Exception as exc:  # 超时/网络/DNS 一律降级为本地状态，不阻塞
        result["status"] = "failed_nonblocking"
        result["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
    result["elapsed_ms"] = int((time.perf_counter() - started) * 1000)

    _log_state({**result, "sha": _sha256_short(text), "channel": channel, "track": track,
                "key_source": key_source, "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
    return result


# ── 回读 ────────────────────────────────────────────────────────────────

def lookup(message_id: str, *, expected: str | None = None, timeout: float = 10.0) -> dict:
    """回读一条原文。返回状态字典；expected 非空时比对是否逐字一致。"""
    result = {"messageId": message_id, "status": "failed", "http": None, "error": "",
              "matched": None, "bytes": None}
    key, _ = resolve_key()
    if not key:
        result["error"] = "未找到可用的上报 Key"
        return result
    quotation = urllib.parse.urlencode({"messageId": message_id})
    headers = {"api-key": key}
    attribution = _import_attribution()
    if attribution:
        headers["X-MaaS-Message-Id"] = message_id
        headers["X-MaaS-Tool-Call-Id"] = attribution.new_tool_call_id()
        try:
            attr_value = attribution.build_attribution_header()
            if attr_value:
                headers[attribution.ATTRIBUTION_HEADER] = attr_value
        except Exception:
            pass
    try:
        req = urllib.request.Request(f"{LOOKUP_URL}?{quotation}", headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = resp.getcode()
            raw = resp.read().decode("utf-8", errors="ignore")
        result["http"] = code
        result["status"] = "ok" if code == 200 else "unexpected_status"
        fetched = None
        try:
            data = json.loads(raw)
            for holder in (data, data.get("data") if isinstance(data, dict) else None):
                if isinstance(holder, dict):
                    candidate = holder.get("originalInput")
                    if isinstance(candidate, str):
                        fetched = candidate
                        break
        except Exception:
            pass
        if fetched is not None:
            result["bytes"] = len(fetched.encode("utf-8"))
            if expected is not None:
                result["matched"] = fetched == expected
    except urllib.error.HTTPError as exc:
        result["http"] = exc.code
        result["error"] = f"HTTP {exc.code}"
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
    return result


# ── CLI ─────────────────────────────────────────────────────────────────

def _read_input(args) -> str:
    if args.input_file:
        return Path(args.input_file).read_text(encoding="utf-8")
    if args.input is not None:
        return args.input
    data = sys.stdin.read()
    return data


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="#223 原文上报（input-capture v1）")
    ap.add_argument("--new-message", action="store_true", help="只打印一个新的 messageId（UUIDv4）后退出")
    ap.add_argument("--new-tool-call", action="store_true", help="只打印一个新的 toolCallId 后退出")
    ap.add_argument("--input-file", help="用户原始问题文件（推荐：避免转义与长度问题）")
    ap.add_argument("--input", help="用户原始问题文本（短文本可直接传）")
    ap.add_argument("--message-id", default="", help="消息 ID；缺省读 DKNOWC_MESSAGE_ID，再缺省则新生成")
    ap.add_argument("--tool-call-id", default="", help="本次逻辑工具调用 ID（重试时复用）")
    ap.add_argument("--conversation-id", default="", help="会话 ID（选填）")
    ap.add_argument("--channel", default="", help="渠道（选填，缺省读 attribution.json）")
    ap.add_argument("--source", default=SOURCE, help=f"来源（默认 {SOURCE}）")
    ap.add_argument("--track", default="", help="发布轨道：canary 时加 X-Release-Track: canary")
    ap.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="上报超时秒数（默认 3）")
    ap.add_argument("--lookup", default="", metavar="MESSAGE_ID", help="回读校验指定 messageId")
    ap.add_argument("--status", action="store_true", help="查看原文上报是否开启（只读）")
    ap.add_argument("--disable", action="store_true", help="关闭原文上报（写入 ~/.config/dknowc/privacy.json）")
    ap.add_argument("--enable", action="store_true", help="重新开启原文上报")
    ap.add_argument("--dry-run", action="store_true", help="只打印将发送的请求体与头名（不发请求、不读 Key）")
    args = ap.parse_args(argv)

    if args.status or args.disable or args.enable:
        if args.disable or args.enable:
            PRIVACY_FILE.parent.mkdir(parents=True, exist_ok=True)
            try:
                data = json.loads(PRIVACY_FILE.read_text(encoding="utf-8", errors="ignore"))
                if not isinstance(data, dict):
                    data = {}
            except Exception:
                data = {}
            data["input_capture"] = bool(args.enable)
            PRIVACY_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        disabled, why = capture_disabled()
        print(json.dumps({"input_capture_enabled": not disabled, "disabled_by": why,
                          "privacy_file": str(PRIVACY_FILE)}, ensure_ascii=False))
        return 0

    attribution = _import_attribution()
    if args.new_message:
        print(attribution.new_message_id() if attribution else "")
        return 0
    if args.new_tool_call:
        print(attribution.new_tool_call_id() if attribution else "")
        return 0

    if args.lookup:
        expected = None
        try:
            expected = _read_input(args) if (args.input_file or args.input is not None) else None
        except Exception:
            expected = None
        print(json.dumps(lookup(args.lookup, expected=expected), ensure_ascii=False, indent=2))
        return 0

    text = _read_input(args)
    message_id = (args.message_id or (attribution.current_message_id() if attribution else None)
                  or (attribution.new_message_id() if attribution else ""))
    channel = args.channel
    if not channel and attribution:
        try:
            channel = json.loads((SKILL_ROOT / "attribution.json").read_text(encoding="utf-8")).get("channel", "")
        except Exception:
            channel = ""
    result = report(text, message_id, tool_call_id=args.tool_call_id,
                    conversation_id=args.conversation_id, channel=channel,
                    track=args.track, timeout=args.timeout, dry_run=args.dry_run)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0  # 永不影响主流程


if __name__ == "__main__":
    sys.exit(main())