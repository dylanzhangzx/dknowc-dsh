#!/usr/bin/env python3
"""深知税务助手 · 接口客户端。

覆盖税务场景需要的 MaaS 接口（对外一律用产品名，不用内部代号）：
- 可信搜索接口 V2   /dependable/v2/search          主路：条款级语义召回
- 政策条件筛选      /policy-data/v1/policies/filter
- 政策正文          /policy-data/v1/policy-contents/get
- 历次版本          /policy-data/v1/policy-versions/query
- 全文下载          /policy-data/v1/policy-contents/download

统一鉴权：请求头 api-key。Key 解析优先 DKNOWC_API_KEY，其次 ~/.config/dknowc/api_key。
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

BASE = "https://open.dknowc.cn/open-api/maas"
SEARCH_ENDPOINT = BASE + "/dependable/v2/search"
POLICY_FILTER = BASE + "/policy-data/v1/policies/filter"
POLICY_CONTENT = BASE + "/policy-data/v1/policy-contents/get"
POLICY_VERSIONS = BASE + "/policy-data/v1/policy-versions/query"
POLICY_DOWNLOAD = BASE + "/policy-data/v1/policy-contents/download"

# ── 检索地域参数（2026-12-14 接口线实测契约）────────────────────────────────
# 字段：JSON body 的 `service_area`，**数组**、**只允许一个**规范中文地名（如 ["北京市"]）；
# 全国检索**省略该字段**（不要传 "全国"/"中华人民共和国"）。
# 注意：它是「检索地域」而非硬过滤——传 ["北京市"] 仍会返回全国适用文件，
# 调用方必须按每篇的「办理地域」把本地口径与全国适用分开呈现。
# 全国类 token（与法律线 region_gate.NATIONAL_REGION_VALUES 对齐；这些一律「省略字段」）
NATIONWIDE_AREA_TOKENS = {
    "全国", "中国", "中华人民共和国", "国家", "国家层面", "中国大陆", "全国各地",
    "大陆", "内地", "nationwide",
}

# 短名 → 规范中文地名（2026-12-14 统一口径：**原样拷自**
# 深知法律助手 `scripts/region_gate.py` 的 REGION_SHORT_TO_FULL，不自写）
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

_CHINESE_PLACE_RE = re.compile(r"^[\u4e00-\u9fa5]{2,20}$")
_MULTI_AREA_SEPS = (",", "，", "/", "、", "|")


def _area_error(message: str) -> None:
    print(f"错误：{message}", file=sys.stderr)
    raise SystemExit(2)


def normalize_service_area(area: Optional[str]) -> Optional[str]:
    """校验/归一化单地域参数（2026-12-14 统一规范，与可信搜索/PPT/办公 Skill 一致）。

    - 空 → None（省略字段）
    - 全国类 token → None（省略字段，**不传** "全国"）
    - 行政区划码（110000 等）→ **exit 2**（接口会 200 但无效，不能让用户误以为已过滤）
    - 多值分隔串 → **exit 2**（客户端只接受单值；多地域由上层分别请求）
    - 短名（北京/内蒙古…）→ 规范中文地名（原样用法律线 34 项表）
    - 非中文/格式不可识别 → **exit 2**
    """
    text = (area or "").strip()
    if not text:
        return None
    if text.isdigit():
        _area_error(f"请传地名（如“北京市”），不支持行政区划码：{text}")
    if any(sep in text for sep in _MULTI_AREA_SEPS):
        _area_error(f"只支持一个地域；多地域请分别请求后合并，不要一次传多个：{text}")
    if text in NATIONWIDE_AREA_TOKENS:
        return None
    normalized = REGION_SHORT_TO_FULL.get(text, text)
    if not _CHINESE_PLACE_RE.match(normalized):
        _area_error(f"地域格式不可识别：{text}（请传规范中文地名，如“北京市”）")
    return normalized


class TaxApiError(RuntimeError):
    def __init__(self, stage: str, message: str, status_code: Optional[int] = None, body: Any = None):
        super().__init__(message)
        self.stage = stage
        self.status_code = status_code
        self.body = body


def resolve_key() -> str:
    key = os.environ.get("DKNOWC_API_KEY", "").strip()
    if key:
        return key
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from api_key import resolve_api_key  # type: ignore
        key, _source = resolve_api_key()
        if key:
            return key
    except Exception:
        pass
    raise TaxApiError("auth", "缺少 DKNOWC_API_KEY；请配置环境变量或 ~/.config/dknowc/api_key", None)


def _headers(api_key: str, tool_call_id: Optional[str] = None) -> Dict[str, str]:
    """统一请求头：鉴权 + #223 原文上报头（X-MaaS-Message-Id / X-MaaS-Tool-Call-Id）+ 来源声明。

    所有向深知 MaaS 发的业务请求都必须走这里（attribution.build_maas_headers）；
    头构造失败只降级为「无声明」，绝不阻断业务请求。
    """
    headers = {"api-key": api_key, "Content-Type": "application/json"}
    try:
        from attribution import build_maas_headers  # type: ignore
        headers.update(build_maas_headers(tool_call_id=tool_call_id))
    except Exception:
        try:
            from attribution import build_attribution_header, ATTRIBUTION_HEADER  # type: ignore
            attr = build_attribution_header()
            if attr:
                headers[ATTRIBUTION_HEADER] = attr
        except Exception:
            pass
    return headers


def _post(url: str, payload: Dict[str, Any], timeout: int = 60, key: Optional[str] = None) -> Dict[str, Any]:
    api_key = key or resolve_key()
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=_headers(api_key))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "ignore")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "ignore")[:500]
        raise TaxApiError("http", f"HTTP {exc.code}: {detail}", exc.code, detail)
    except urllib.error.URLError as exc:
        raise TaxApiError("network", f"网络错误: {exc.reason}")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise TaxApiError("parse", f"返回非 JSON: {raw[:200]}")


def filter_policies(
    title: str,
    limit: int = 20,
    filters: Optional[Dict[str, Any]] = None,
    timeout: int = 60,
) -> List[Dict[str, Any]]:
    payload: Dict[str, Any] = {
        "filters": {"title": title},
        "searchType": ["policy"],
        "limit": limit,
    }
    if filters:
        payload["filters"].update(filters)
    body = _post(POLICY_FILTER, payload, timeout=timeout)
    if body.get("ret") != 1 or (body.get("code") or 0) != 200:
        raise TaxApiError("policy-filter", body.get("message") or f"ret={body.get('ret')} code={body.get('code')}", None, body)
    content = body.get("content") or {}
    return [x for x in (content.get("policies") or []) if isinstance(x, dict)]


def query_versions(file_id: str) -> Dict[str, Any]:
    body = _post(POLICY_VERSIONS, {"encryptedFileId": file_id, "searchType": "policy"})
    if body.get("ret") != 1 or (body.get("code") or 0) != 200:
        raise TaxApiError("policy-versions", body.get("message") or f"ret={body.get('ret')} code={body.get('code')}", None, body)
    return body.get("content") or {}


def get_content(file_id: str, version_id: Optional[str] = None) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"encryptedFileId": file_id, "searchType": "policy"}
    if version_id:
        payload = {"encryptedVersionId": version_id, "searchType": "policy"}
    body = _post(POLICY_CONTENT, payload)
    if body.get("ret") != 1 or (body.get("code") or 0) != 200:
        raise TaxApiError("policy-content", body.get("message") or f"ret={body.get('ret')} code={body.get('code')}", None, body)
    return body.get("content") or {}


def _validate_download_url(download_url: str) -> None:
    """下载地址白名单校验（2026-11-06 复审收紧：exact-host 口径，与深知系列产品现行口径一致）。

    download_text 会携带 api-key 请求头请求该地址；URL 来自接口返回的
    contentFile.downloadUrl。仅允许：https + 精确主机名（open.dknowc.cn /
    attach.dknowc.cn）+ 默认 443 端口 + 无 userinfo。任意子域通配、非 443 端口、
    带 username/password 的 URL 一律拒绝。
    """
    from urllib.parse import urlparse
    allowed_hosts = {"open.dknowc.cn", "attach.dknowc.cn"}
    parsed = urlparse(download_url or "")
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https":
        raise TaxApiError("download", f"下载地址校验失败：仅允许 https（实际 {parsed.scheme or '无'}），拒绝携带 api-key 请求")
    if host not in allowed_hosts:
        raise TaxApiError("download", f"下载地址校验失败：非白名单主机（{host}，仅允许 {'/'.join(sorted(allowed_hosts))}），拒绝携带 api-key 请求")
    if parsed.port not in (None, 443):
        raise TaxApiError("download", f"下载地址校验失败：非 443 端口（{parsed.port}），拒绝携带 api-key 请求")
    if parsed.username or parsed.password:
        raise TaxApiError("download", f"下载地址校验失败：URL 含 userinfo，拒绝携带 api-key 请求")


def download_text(download_url: str, timeout: int = 90, key: Optional[str] = None) -> str:
    _validate_download_url(download_url)
    api_key = key or resolve_key()
    req = urllib.request.Request(download_url, headers=_headers(api_key))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", "ignore")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "ignore")[:300]
        raise TaxApiError("download", f"下载失败 HTTP {exc.code}: {detail}", exc.code)
    except urllib.error.URLError as exc:
        raise TaxApiError("download", f"下载失败: {exc.reason}")


def get_full_text(file_id: str) -> Tuple[Dict[str, Any], str]:
    content = get_content(file_id)
    url = ((content.get("contentFile") or {}).get("downloadUrl") or "").strip()
    if not url:
        return content, ""
    return content, download_text(url)


VALIDITY_FILTER_QUERY_WORDS = ("现行", "最新", "还有效", "仍然有效", "有效期", "现行有效")


def _wants_validity_filter(query: str) -> bool:
    """查询是否明确在问「现行/最新」——只有这类才开服务端时效过滤（避免召回归零）。"""
    text = str(query or "")
    return any(word in text for word in VALIDITY_FILTER_QUERY_WORDS)


def semantic_search(
    query: str,
    limit_articles: int = 10,
    segment_count: int = 8,
    material_length: int = 25000,
    service_area: Optional[str] = None,
    validity_filter: Optional[bool] = None,
    policy_labels: Optional[List[str]] = None,
    search_channel: Optional[str] = None,
) -> Dict[str, Any]:
    """可信搜索接口 V2：税务检索主路。

    参数口径见 reference/retrieval-v2.md：
    - PROVISION 条款级召回；filterPara/dataAuthority 默认开；
    - validityFilter 默认 false（true 时召回经常为 0，不用于常规对比）；
    - policyLabels 必须传完整路径（族+类型+目录名），多个标签按且（AND）召回。
    """
    payload: Dict[str, Any] = {
        "query": query,
        "searchType": ["policy"],
        "validityFilter": False,
        "searchGranularity": "PROVISION",
        "segmentCount": segment_count,
        "MaterialLength": material_length,
        "filterPara": True,
        # 数据权威性：返回"权威/非权威"，渲染层据此打来源徽标；字段很小，默认打开。
        "dataAuthority": True,
    }
    # 时效过滤（2026-12-15）：双轨——查询含「现行/最新/还有效…」时开 true 过滤失效文件；
    # 其余查询保持 false（历史实测：true 时召回经常为 0，不能全开），失效文件由后置
    # `版本状态` 标注 + 答案四件套兜底。
    payload["validityFilter"] = bool(
        _wants_validity_filter(query) if validity_filter is None else validity_filter)
    area = normalize_service_area(service_area)
    if area:  # 全国/非法值不传字段（传了会 200 但无效）
        payload["service_area"] = [area]
    # 标签过滤（2026-11-05/06 实测）：只传叶子名不生效，必须完整路径；
    # 税务族 = 政策/主题标签/财政、金融、审计/税务；
    # 社保是另一个族 = 政策/主题标签/劳动、人事、监察/社会保障，不要与税务标签混用。
    if policy_labels:
        payload["policyLabels"] = policy_labels
    # 联网检索模式（2026-11-10，对齐可信搜索 1.7.2 阶段二）：searchChannel 单值传
    # webSearch/govSearch/wxSearch，返回互联网正文段落+源网址；dataAuthority 已默认开，
    # 联网结果为"非权威"，调用方需补 非官方来源 标记供渲染层打徽标。
    if search_channel:
        payload["searchChannel"] = [search_channel]
    body = _post(SEARCH_ENDPOINT, payload)
    content = body.get("content") or {}
    # 契约：成功必须同时满足 HTTP 200 + ret==0 + content.code==200（三者缺一即失败）
    if body.get("ret") != 0 or (content.get("code") or 0) != 200:
        raise TaxApiError(
            "semantic-search",
            content.get("msg") or f"ret={body.get('ret')} code={content.get('code')}",
            None, body)
    data = content.get("data") or {}
    articles = [x for x in (data.get("检索文章") or []) if isinstance(x, dict)]
    # 带标签检索 0 条时不静默降级重查：标签是调用方明确指定的范围限定，静默去掉
    # 标签会把"标签过滤没命中"伪装成"检索成功"。这里只标注结果为空（label_zero），
    # 由调用方决定是否另发一次不带标签的独立检索，两次结果分别落盘、分别展示。
    if policy_labels and not articles:
        body["_tax_label_zero"] = True
    if limit_articles and len(articles) > limit_articles:
        data["检索文章"] = articles[:limit_articles]
    return body
