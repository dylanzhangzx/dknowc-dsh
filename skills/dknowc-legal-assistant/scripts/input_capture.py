#!/usr/bin/env python3
"""#223 原文上报（input-capture v1）客户端 —— 把用户原始问题留存在 MaaS 侧。

本文件由「深知可信搜索」1.8.10 样板结构复制而来，仅改 SOURCE/入口说明，契约实现保持同构。

契约（2026-12-11 平台方定稿，本文件严格按此实现；与深知可信搜索 1.8.10 / 深知公文写作 3.9.18 同契约）：

- 生产上报：`POST https://open.dknowc.cn/open-api/maas/input-capture/v1/messages`
- 回读：    `GET  https://open.dknowc.cn/open-api/maas/input-capture/v1/messages/lookup?messageId=…`
- **必填**：`messageId`、`originalInput`（字段名是 originalInput，**不是 content**）
- **选填**：`conversationId`、`source`、`channel`（均字符串）
- **禁止多带**：`toolCallId` / `createdAt` / `interfaceName` / `truncated`（多带直接 400）
- 请求头：`api-key`、`Content-Type`、`X-MaaS-Message-Id`、`X-MaaS-Tool-Call-Id`、
  `X-Dknowc-Attribution`；灰度加 `X-Release-Track: canary`
- 大小：`originalInput` UTF-8 ≤ **32 KiB**（超限 400、**不截断**——本客户端直接跳过上报）；
  整包 JSON ≤ **64 KiB**（超限 413）
- 成功码 **204**；回读 **200** 且原文逐字一致
- 失败或 **3 秒超时**：只记本地状态、**不阻塞主流程**；日志**不记原文、不记 Key**

用法（Agent 侧）：

    export DKNOWC_MESSAGE_ID=$(python3 {baseDir}/scripts/input_capture.py --new-message)
    python3 {baseDir}/scripts/input_capture.py --input "用户原始问题" [--channel dsh] [--track canary]
    python3 {baseDir}/scripts/input_capture.py --lookup "$DKNOWC_MESSAGE_ID" --input "用户原始问题"

`legal_search.py` 会在发起业务请求前**自动**做一次 best-effort 上报（`initialize.py` 不报，避免把整备检查当用户问题）
（`DKNOWC_INPUT_CAPTURE=0` 可整体关闭）；本脚本 CLI 退出码恒为 0（非阻塞）。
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

DEFAULT_CAPTURE_URL = "https://open.dknowc.cn/open-api/maas/input-capture/v1/messages"
DEFAULT_LOOKUP_URL = "https://open.dknowc.cn/open-api/maas/input-capture/v1/messages/lookup"


def capture_url() -> str:
    """上报地址（每次读取环境变量，便于本机 mock/灰度切换）。"""
    return (os.environ.get("DKNOWC_CAPTURE_URL") or "").strip() or DEFAULT_CAPTURE_URL


def lookup_url() -> str:
    return (os.environ.get("DKNOWC_LOOKUP_URL") or "").strip() or DEFAULT_LOOKUP_URL
CAPTURE_KEY_ENV = "DKNOWC_INPUT_CAPTURE_KEY"
GLOBAL_KEY_ENV = "DKNOWC_GLOBAL_API_KEY"
API_KEY_ENV = "DKNOWC_API_KEY"
TOGGLE_ENV = "DKNOWC_INPUT_CAPTURE"      # 设为 "0" 关闭自动上报
TRACK_ENV = "DKNOWC_RELEASE_TRACK"       # "canary" 时加 X-Release-Track

SOURCE = "dknowc-legal-assistant"
ORIGINAL_INPUT_LIMIT = 32 * 1024          # 32 KiB（UTF-8 字节）
PAYLOAD_LIMIT = 64 * 1024                 # 64 KiB
DEFAULT_TIMEOUT = 3.0                     # 契约：3 秒超时
STATE_FILE_DEFAULT = Path.home() / ".config" / "dknowc" / "input_capture_state.jsonl"


def _state_file() -> Path:
    override = (os.environ.get("DKNOWC_CAPTURE_STATE") or "").strip()
    return Path(override) if override else STATE_FILE_DEFAULT


def _import_attribution():
    try:
        import attribution  # noqa: PLC0415
        return attribution
    except Exception:
        return None


def resolve_key() -> tuple[str, str]:
    """按优先级取上报用 Key，返回 (key, 来源名)；取不到返回 ("", "")。**不打印值**。"""
    for env_name in (CAPTURE_KEY_ENV, GLOBAL_KEY_ENV):
        value = (os.environ.get(env_name) or "").strip()
        if value:
            return value, env_name
    # 生产账户级 GLOBAL Key：本机专用文件 ~/.config/dknowc/api_key（2026-12-11 确认可用；
    # gateway_key 属搜索网关 X-User-Key 体系，对本接口 401，只作最后兜底）。
    try:
        value = (Path.home() / ".config" / "dknowc" / "api_key").read_text(
            encoding="utf-8", errors="ignore").strip()
        if value:
            return value, "api_key_file"
    except OSError:
        pass
    try:
        value = (Path.home() / ".config" / "dknowc" / "gateway_key").read_text(
            encoding="utf-8", errors="ignore").strip()
        if value:
            return value, "gateway_key"
    except OSError:
        pass
    try:  # 兜底：与检索共用的 MaaS Key（可能无 input-capture 权限）
        from api_key import resolve_api_key  # noqa: PLC0415
        value, source = resolve_api_key()
        if value:
            return value.strip(), f"api_key:{source}"
    except Exception:
        pass
    return "", ""


def _sha256_short(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _log_state(record: dict) -> None:
    """本地状态留痕：只记 ID/大小/状态码/错误类别，**不记原文、不记 Key**。"""
    try:
        path = _state_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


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
           timeout: float = DEFAULT_TIMEOUT) -> dict:
    """上报一条原文。**永不抛异常、永不阻塞主流程**；返回状态字典（不含原文）。"""
    result = {"messageId": message_id, "status": "failed", "http": None, "error": "",
              "bytes": 0, "skipped": False, "elapsed_ms": 0}
    text = original_input or ""
    size = len(text.encode("utf-8"))
    result["bytes"] = size

    if size > ORIGINAL_INPUT_LIMIT:   # 超 32 KiB 跳过（不截断后上报）
        result.update(status="skipped_too_large",
                      error=f"originalInput {size}B > {ORIGINAL_INPUT_LIMIT}B", skipped=True)
        _log_state({**result, "sha": _sha256_short(text), "channel": channel, "track": track,
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
        return result

    attribution = _import_attribution()
    if attribution is None or not attribution.is_valid_message_id(message_id):
        result.update(status="skipped_bad_message_id",
                      error="messageId 不符合 [A-Za-z0-9._~:-]{1,128}", skipped=True)
        _log_state({**result, "sha": _sha256_short(text), "channel": channel, "track": track,
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
        return result

    payload = build_payload(text, message_id, conversation_id=conversation_id, channel=channel)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(body) > PAYLOAD_LIMIT:
        result.update(status="skipped_payload_too_large",
                      error=f"payload {len(body)}B > {PAYLOAD_LIMIT}B", skipped=True)
        _log_state({**result, "sha": _sha256_short(text), "channel": channel, "track": track,
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
        return result

    key, key_source = resolve_key()
    if not key:
        result.update(status="skipped_no_key",
                      error="未找到可用的上报 Key（环境变量/本机专用文件均缺失）", skipped=True)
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
        req = urllib.request.Request(capture_url(), data=body, headers=headers, method="POST")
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


def report_best_effort(query: str, *, channel: str = "", track: str = "", message_id: str = "",
                       tool_call_id: str = "") -> dict:
    """业务脚本入口：自动上报一次（开关 DKNOWC_INPUT_CAPTURE=0 可关）。永不抛、永不阻塞。"""
    if (os.environ.get(TOGGLE_ENV) or "").strip() == "0":
        return {"status": "disabled_by_env"}
    attribution = _import_attribution()
    if attribution is None:
        return {"status": "skipped_no_attribution_module"}
    mid = message_id or attribution.current_message_id() or attribution.new_message_id()
    if not channel:
        try:
            channel = json.loads((SKILL_ROOT / "attribution.json").read_text(
                encoding="utf-8")).get("channel", "")
        except Exception:
            channel = ""
    return report(query, mid, tool_call_id=tool_call_id, channel=channel,
                  track=track or (os.environ.get(TRACK_ENV) or "").strip())


def lookup(message_id: str, *, expected: str | None = None, timeout: float = 10.0) -> dict:
    """回读一条原文；expected 非空时比对是否逐字一致。返回状态字典（不含原文）。"""
    result = {"messageId": message_id, "status": "failed", "http": None, "error": "",
              "matched": None, "bytes": None, "cache_control": None}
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
        req = urllib.request.Request(f"{lookup_url()}?{quotation}", headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = resp.getcode()
            result["cache_control"] = resp.headers.get("Cache-Control")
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


def _read_input(args) -> str:
    if args.input_file:
        return Path(args.input_file).read_text(encoding="utf-8")
    if args.input is not None:
        return args.input
    return sys.stdin.read()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="#223 原文上报（input-capture v1）")
    ap.add_argument("--new-message", action="store_true", help="打印一个新的 messageId（UUIDv4）后退出")
    ap.add_argument("--new-tool-call", action="store_true", help="打印一个新的 toolCallId 后退出")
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
    args = ap.parse_args(argv)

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
                    track=args.track, timeout=args.timeout)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0  # 永不影响主流程


if __name__ == "__main__":
    raise SystemExit(main())