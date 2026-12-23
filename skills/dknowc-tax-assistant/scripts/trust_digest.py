#!/usr/bin/env python3
"""核验记录指纹（1.0.1）：把“核验结论”绑定到当时的答案与证据。

verify_claims.py 落盘时写入 record（answer_digest / evidence_digest / verdict）；
render_trace_html.py 渲染时按**当前**答案与证据重新计算并比对——

- 答案被改过（数字、措辞、角标映射变化）→ digest 不匹配；
- 补查/换材料后旧报告复用 → 证据集合（文章Id + 原文链接）不匹配。

任一不匹配即“核验记录已失效”，报告按硬错误判「核验未通过」，
必须重跑 verify_claims 后重新渲染，不得沿用旧绿标。
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Iterable

_CITE_RE = re.compile(r"\[(\d+)\]")


def canonical_answer(answer: str) -> str:
    """答案规范化：角标按首次出现重排为 1..N，其余原样。

    两侧（verify_claims 收到的原始答案 / render 收到的答案）各自规范化后比较，
    避免仅因角标重排产生假失效。
    """
    text = (answer or "").replace("\r\n", "\n")
    # 1.0.7（rev4，PPT 复测发现）：把渲染器的答案归一化吸收进来——全角【n】、`[^n]` 脚注、
    # 内联 HTML 标签在渲染前会被 `normalize_citations()` 改掉，若业务侧直接对**原始文本**算指纹，
    # 就会与内核口径不一致 → 恒 stale。两侧都用本文件时，下面三步保证同一输入得到同一文本。
    text = re.sub(r"【\s*(\d+)\s*】", r"[\1]", text)
    text = re.sub(r"\[\^?(\d+)\^?\]", r"[\1]", text)
    text = re.sub(r"<[^>\n]{1,60}>", "", text)
    # 首尾空白归一：业务侧常直接读答案文件（末尾带 \n），内核 extract_answer 会去掉——
    # 不归一就会出现「同一份答案、只因末尾换行判指纹不一致」（联验实测）。
    text = text.strip()
    mapping: dict[str, str] = {}

    def _sub(match: re.Match) -> str:
        key = match.group(1)
        if key not in mapping:
            mapping[key] = str(len(mapping) + 1)
        return f"[{mapping[key]}]"

    return _CITE_RE.sub(_sub, text)


def answer_digest(answer: str) -> str:
    return hashlib.sha256(canonical_answer(answer).encode("utf-8")).hexdigest()


def evidence_digest(items: Iterable[dict]) -> str:
    """证据指纹：**原文链接的有序集合**（1.0.7 起只取链接，不再混入编号）。

    1.0.7（#17 证据指纹误报）修复「指纹误报失效 → 报告生成不出来」：
    - 旧口径是「编号 + 链接」，而编号是**重排后的角标号**。内核 `renumber_citations()` 用严格
      口径（只认材料集合内的 `[n]`），业务侧 `verify_claims.py` 复刻重排时常用非严格口径
      （答案里所有 `[n]` 都算引用）。答案里只要出现一个集合外编号（如「依据[12]」这种文号），
      两侧编号就分叉 → 指纹必然不等 → `verify.required=true` 的产品报「核验记录已失效」，
      **报告生不出来**（实测复现：内核 ids `[(1,url2),(2,url1)]` vs 业务 ids `[(1,url2),(3,url1)]`）。
    - 链接是材料的稳定身份，不随重排/顺序变化，所以优先取链接（去尾斜杠、忽略 `接口未返回`）。
      两侧（业务侧落盘 / 渲染侧复算）用的是同一个本文件，算法自动同步。
    - **无有效链接时回落身份键** `article_id`（其次 `id`）：既保留区分度（无 URL 的不同证据不会
      全部撞成一个），又不使用会随重排漂移的「报告角标号」——内核侧传入的 `article_id` 是材料
      原始编号（见 `render_html()`），不随 `renumber_citations()` 变化。

    兼容性：算法变更后，**旧版本落盘的 record 一律视为失效**（需重跑核验再渲染）——这是有意为之，
    避免继续用「编号」这种会漂移的身份。
    """
    keys = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip().rstrip("/")
        if url == "接口未返回":
            url = ""
        if url:
            keys.add("url:" + url)
            continue
        # C-1（2026-12-15 审核条件）：无 URL 时**必须**回落身份键，否则「全都无 URL」的证据集合
        # 会长得一模一样 → 用 A 的 record 去核 B 也判有效（假阴性，比误报更危险）。
        # 兜底用 article_id（材料稳定身份，不随报告重排变化），再退到 id。
        ident = str(item.get("article_id") or item.get("id") or "").strip()
        keys.add("id:" + (ident if ident else "\u2205"))
    raw = json.dumps(sorted(keys), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def stale_reason(record: Any, answer: str, items: Iterable[dict]) -> str:
    """返回失效原因；不为空即核验记录已失效。"""
    if not isinstance(record, dict) or not record:
        return "缺少核验记录指纹（record），无法确认核验对应当前答案与证据"
    if record.get("answer_digest") and record.get("answer_digest") != answer_digest(answer):
        return "核验记录与当前答案不一致（答案在核验后被修改过），需重新核验"
    if record.get("evidence_digest") and record.get("evidence_digest") != evidence_digest(items):
        return "核验记录与当前证据不一致（材料在核验后发生补查/变更），需重新核验"
    if not record.get("answer_digest") or not record.get("evidence_digest"):
        return "核验记录指纹不完整，无法确认核验对应当前答案与证据"
    return ""
