#!/usr/bin/env python3
"""统一来源声明：构造 `X-Dknowc-Attribution` 请求头值。

依据与 MaaS 平台方约定的调用来源统计方案：

- 声明格式（单行纯 ASCII）：`kind=skill;agentSource=dknowc-ppt-assistant;version=<SKILL.md 版本>;channel=<渠道>`
  （头内键名为 agentSource——2026-10-09 平台方改名，区别于注册 body 的 `source="agent"` 合同标记）
- kind/source/channel 读自**包根 `attribution.json`**；
- **version 运行时从 SKILL.md frontmatter 解析**（单一事实源，不硬编码）；
- 声明为调用方自报，**仅用于统计、不参与鉴权、不作安全凭证**；
  读取失败时返回 None，调用方不加该头、**不阻断请求**（服务端归"未声明"桶）。

使用方（本包内所有向深知 MaaS 发请求的脚本）——推荐直接用 `build_maas_headers()`
（#223 起它同时带上 `X-MaaS-Message-Id` / `X-MaaS-Tool-Call-Id`）：
    from attribution import build_attribution_header, ATTRIBUTION_HEADER
    attr = build_attribution_header()
    if attr:
        headers[ATTRIBUTION_HEADER] = attr
"""

from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
ATTRIBUTION_HEADER = "X-Dknowc-Attribution"


def _read_skill_version() -> str:
    """从 SKILL.md frontmatter 解析 version（单一事实源）。失败返回空串（头值省略 version 字段）。"""
    try:
        text = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
        m = re.search(r'^version:\s*"?([^"\n]+)"?', text, re.M)
        return m.group(1).strip() if m else ""
    except Exception:
        return ""


def build_attribution_header() -> str | None:
    """构造声明头值。attribution.json 缺失或 source 为空时返回 None（不加头，不阻断）。"""
    try:
        meta = json.loads((SKILL_ROOT / "attribution.json").read_text(encoding="utf-8"))
    except Exception:
        return None
    kind = str(meta.get("kind") or "skill").strip() or "skill"
    source = str(meta.get("source") or "").strip()
    if not source:
        return None
    channel = str(meta.get("channel") or "").strip()
    parts = [f"kind={kind}", f"agentSource={source}"]
    version = _read_skill_version()
    if version:
        parts.append(f"version={version}")
    if channel:
        parts.append(f"channel={channel}")
    return ";".join(parts)


if __name__ == "__main__":
    print(build_attribution_header() or "(无声明：attribution.json 缺失或 source 为空)")


# ── #223 原文上报相关头（2026-12-11 平台方契约）────────────────────────
# 一条用户消息对应一个 messageId，该消息派生的**所有**业务调用都要带 X-MaaS-Message-Id；
# 一次逻辑工具调用对应一个 toolCallId，重试复用同一个 ID。
MESSAGE_ID_HEADER = "X-MaaS-Message-Id"
TOOL_CALL_ID_HEADER = "X-MaaS-Tool-Call-Id"
MESSAGE_ID_ENV = "DKNOWC_MESSAGE_ID"
TOOL_CALL_ID_ENV = "DKNOWC_TOOL_CALL_ID"

# messageId 允许字符（与契约一致）：[A-Za-z0-9._~:-]，1–128 位（区分大小写）
_MESSAGE_ID_RE = re.compile(r"^[A-Za-z0-9._~:-]{1,128}$")


def new_message_id() -> str:
    """生成一条用户消息的 messageId（UUIDv4 字符串）。"""
    return str(uuid.uuid4())


def new_tool_call_id() -> str:
    """生成一次逻辑工具调用的 toolCallId（UUIDv4 字符串）。"""
    return str(uuid.uuid4())


def is_valid_message_id(value: str) -> bool:
    return bool(value) and bool(_MESSAGE_ID_RE.match(value))


def current_message_id() -> str | None:
    """当前用户消息的 messageId：优先环境变量（Agent 每条用户消息生成一次并复用）。"""
    value = (os.environ.get(MESSAGE_ID_ENV) or "").strip()
    return value if is_valid_message_id(value) else None


def build_maas_headers(tool_call_id: str | None = None) -> dict:
    """向深知 MaaS 发请求时统一要带的头集合（缺省不阻断请求）。

    - X-Dknowc-Attribution：来源声明（原有）
    - X-MaaS-Message-Id：当前用户消息 ID（没有则不带）
    - X-MaaS-Tool-Call-Id：本次逻辑工具调用 ID（显式传入则复用，用于重试）
    """
    headers: dict[str, str] = {}
    try:
        attr = build_attribution_header()
        if attr:
            headers[ATTRIBUTION_HEADER] = attr
    except Exception:
        pass
    mid = current_message_id()
    if mid:
        headers[MESSAGE_ID_HEADER] = mid
    headers[TOOL_CALL_ID_HEADER] = (tool_call_id or (os.environ.get(TOOL_CALL_ID_ENV) or "").strip()
                                    or new_tool_call_id())
    return headers
