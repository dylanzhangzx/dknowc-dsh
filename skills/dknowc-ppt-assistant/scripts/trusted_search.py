#!/usr/bin/env python3
"""深知可信搜索可信搜索调用脚本。

调用可信搜索 V2 接口 /open-api/maas/dependable/v2/search，返回权威材料召回结果。
V2 要点（2026-10-23 起，沿用同源规范 定档）：searchType 必填且每次调用
单值（多类来源并行调用后合并，混传会稀释结果名额）；segmentCount=4 /
MaterialLength=18000 为受控实测定档；成功判定 ret==0 且 content.code==200；
返回顶层带 tid 便于平台排查。
"""

import argparse
import json
import os
import re
import socket
import sys
import textwrap
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional


DEFAULT_ENDPOINT = "https://open.dknowc.cn/open-api/maas/dependable/v2/search"

# 端点域名白名单：默认仅官方 HTTPS 域名，防止 --endpoint 把 API Key 发往任意主机。
# 本地测试（mock 服务）可用 DKNOWC_ALLOW_ANY_ENDPOINT=1 显式放开。
ALLOWED_ENDPOINT_HOSTS = {"open.dknowc.cn", "platform.dknowc.cn"}


def assert_endpoint_allowed(raw_url: str, flag_name: str = "--endpoint") -> str:
    raw = str(raw_url or "").strip()
    if os.environ.get("DKNOWC_ALLOW_ANY_ENDPOINT") == "1":
        return raw
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_ENDPOINT_HOSTS:
        raise ValueError(
            f"{flag_name} 指向非官方主机（{parsed.scheme}://{parsed.hostname}）：仅允许 HTTPS 的 "
            "open.dknowc.cn / platform.dknowc.cn。如确需自定义端点，请设置 DKNOWC_ALLOW_ANY_ENDPOINT=1。"
        )
    return raw
# V2 必填：每次调用只传一个 searchType（默认 policy）；多值直接报错——
# 混传会共用结果名额、显著稀释政策文件与文号覆盖（同源规范 实测）。
SEARCH_TYPES = ("policy", "govSite", "affair", "qa", "private")
DEFAULT_SEARCH_TYPE = "policy"
# 参数定档（第一轮受控实测，沿用同源规范）：4 段/篇 + 18000 字上限，
# 双主题相关率最高、边际新增质量最好；可经 --segment-count / --material-length 调整。
DEFAULT_SEGMENT_COUNT = 4
DEFAULT_MATERIAL_LENGTH = 18000
SKILL_ROOT = Path(__file__).resolve().parent.parent
SEARCH_RESULTS_DIR = SKILL_ROOT / "official-docs" / "search-results"

def _resolve_key():
    """环境变量优先，缺失时读本机专用配置文件 ~/.config/dknowc/api_key（不读写 shell 配置文件）。"""
    try:
        from api_key import resolve_api_key
        key, _ = resolve_api_key()
        return key
    except ImportError:
        return os.environ.get("DKNOWC_API_KEY")


class OutputPathError(ValueError):
    """输出路径非法（写入 Skill 安装目录 / 路径不可用）：调用方转成中文提示并 exit 2。"""


def resolve_output_json(output_path: str, run_dir: Optional[str] = None) -> Path:
    """解析搜索结果 JSON 的落盘位置（2026-12-15 反馈修正）。

    口径（1.7.6 起）：
    - **默认落在会话工作区**：`--run <会话 run 目录>` 优先；未传 `--run` 时用当前工作目录（CWD），
      **不再默认写进 Skill 安装目录**（此前会把检索产物写进安装目录，违反 run 目录约定）；
    - **接受绝对路径**（此前传绝对路径会抛 traceback），但仍拒绝写入 Skill 安装目录；
    - 非法路径抛 `OutputPathError`（中文消息），由 CLI 转成 exit 2，**不暴露 Python 栈**。
    """
    # 1.0.8（S9 输出路径收敛）：允许根＝`--run` 目录（缺省＝当前工作目录）。
    # 相对/绝对/软链一律 resolve() 后校验；越界 → OutputPathError（中文提示，exit 2）。
    raw_path = Path(output_path).expanduser()
    allowed_root = Path(run_dir).expanduser().resolve() if run_dir else Path.cwd().resolve()
    resolved = raw_path.resolve() if raw_path.is_absolute() else (allowed_root / raw_path).resolve()

    if resolved.suffix.lower() != ".json":
        resolved = resolved.with_suffix(".json")

    try:
        resolved.relative_to(SKILL_ROOT.resolve())
    except ValueError:
        pass
    else:
        raise OutputPathError(
            f"输出路径不能位于 Skill 安装目录内：{resolved}\n"
            f"       请改用会话工作区路径，例如 `--run <会话run目录> -o official-docs/search-results/01.json`")
    try:
        resolved.relative_to(allowed_root)
    except ValueError:
        raise OutputPathError(
            f"--output 必须落在运行目录内（{allowed_root}），不能写到 run 目录之外：{resolved}\n"
            f"       请改用 `--run <run目录> -o official-docs/search-results/01.json`（相对名）") from None
    return resolved


def _pick(*values: Optional[str]) -> str:
    for value in values:
        if value:
            return value.strip()
    return ""


def _list_arg(value: Optional[str]) -> List[str]:
    if not value:
        return []
    return [value.strip()]


def _validate_eff_time(value: str) -> str:
    value = value.strip()
    pattern = r"^\d{4}年(\d{2}月(\d{2}日)?)?$"
    if re.fullmatch(pattern, value):
        return value
    print(
        "错误：eff_time 只能传一个查询所属的生效日期，格式为 YYYY年、YYYY年MM月或 YYYY年MM月DD日；"
        "不要传 2024-2025年、2024至2025年、2024 2025 这类时间范围。",
        file=sys.stderr,
    )
    sys.exit(2)


# ── 地域参数统一规范（2026-12-14 全产品线统一口径；词表拷自法律线 region_gate.py，不自写）──
# 1) 行政区划码（如 110000）→ exit 2「请传地名」；2) 全国类 token → 省略字段；
# 3) 短名归一（北京 → 北京市）；4) 多值 → exit 2；5) 空 → 省略（None）。
NATIONAL_REGION_VALUES = {
    "中国", "全国", "中华人民共和国", "国家", "国家层面", "中国大陆", "全国各地",
    "nationwide", "Nationwide", "NATIONWIDE", "大陆", "内地", "不限地区", "国家统一",
}
# 简称 → 规范中文地名（接口只认规范地名；与法律线 36 项表一致）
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


def _validate_service_area(value: str) -> str:
    """规范化一个地域参数；返回规范中文地名，或 ""（表示「全国口径」→ 调用方省略该字段）。

    非法输入一律 exit 2（不得原样透传给接口：接口对行政区划码/乱写地名会 200 但不识别）。
    """
    value = (value or "").strip()
    if not value:
        return ""                                        # 5) 空 → 省略
    if re.fullmatch(r"\d{2,12}", value):                  # 1) 行政区划码
        print('错误：请传地名，如"北京市"；不接受行政区划码（如 110000）。', file=sys.stderr)
        sys.exit(2)
    multi_area_markers = [",", "，", "、", ";", "；", "/", "|", " 和 ", " 与 ", "及"]
    if any(marker in value for marker in multi_area_markers) or re.search(r"\s+", value):
        print(
            "错误：service_area 只能传一个地域名，例如 北京市、北京市朝阳区；"
            "不要传 北京市,上海市、北京市 上海市、北京和上海 这类多个地域。多地域请拆成多次搜索（每地一次）。",
            file=sys.stderr,
        )
        sys.exit(2)                                       # 4) 多值
    if value in NATIONAL_REGION_VALUES:
        return ""                                         # 2) 全国类 token → 省略
    if not re.search(r"[\u4e00-\u9fff]", value):          # 3) 格式可识别性（必须含中文）
        print(
            f'错误：地域格式不可识别（{value}）；请传中文地名，如"北京市"、"新疆维吾尔自治区"。',
            file=sys.stderr,
        )
        sys.exit(2)
    return REGION_SHORT_TO_FULL.get(value, value)         # 3) 短名归一；表外地名照传


def _build_payload(args: argparse.Namespace) -> Dict[str, Any]:
    # V2：searchType 必填单值（多值报错；需要多类来源就分路调用后合并）
    search_type = (args.search_type or DEFAULT_SEARCH_TYPE).strip()
    for part in re.split(r"[,，\s]+", search_type):
        if part and part not in SEARCH_TYPES:
            raise SystemExit(f"错误：searchType 仅允许单值（{' / '.join(SEARCH_TYPES)}），收到：{search_type}")
    if len([p for p in re.split(r"[,，\s]+", search_type) if p]) > 1:
        raise SystemExit(f"错误：V2 每次调用只传一个 searchType（混传会稀释结果名额）；"
                         f"需要多类来源请分路调用后合并。收到：{search_type}")
    material_length = args.material_length if args.material_length else DEFAULT_MATERIAL_LENGTH
    if int(material_length) <= 0:
        raise SystemExit("错误：--material-length 必须为正整数")
    payload: Dict[str, Any] = {
        "query": args.query,
        # 联网搜索模式：searchChannel 单值传 webSearch，
        # 返回真实互联网内容（网页正文段落+源网址，可溯源到原段）；dataAuthority 随联网路自动开——
        # 返回文章级 数据权威性 标注（联网结果为"非权威"），供渲染层打"非官方来源"徽标。
        "dataAuthority": bool(getattr(args, "data_authority", False) or getattr(args, "search_channel", "") == "webSearch"),
        "searchType": [search_type],
        "policy": False if args.no_policy else True,
        "item": False if args.no_item else True,
        "knowBase": False if args.no_know_base else True,
        "return_full_content": args.return_full_content,
        # simplified 默认 False：True 会丢每篇材料的存档快照 screenShotPath（接口 2026-10-20 实测），
        # 快照是报告的附加回看入口；需要精炼输出时显式传 --simplified。
        "simplified": True if args.simplified else False,
        "MaterialLength": int(material_length),
    }

    segment_count = args.segment_count if args.segment_count is not None else DEFAULT_SEGMENT_COUNT
    if segment_count not in (None, ""):
        payload["segmentCount"] = int(segment_count)

    service_area = _validate_service_area(args.service_area or "")
    if service_area:                      # 全国口径 / 空 → 省略字段（不传空数组）
        payload["service_area"] = _list_arg(service_area)

    eff_time = args.eff_time
    if eff_time:
        payload["eff_time"] = _list_arg(_validate_eff_time(eff_time))

    search_channel = getattr(args, "search_channel", "") or ""
    if search_channel:
        # 单值（与 searchType 同理）：govSearch/webSearch/wxSearch 一次只传一个
        payload["searchChannel"] = [search_channel]
    return payload


MAAS_PLATFORM_URL = "https://platform.dknowc.cn/auth/#/login"

# 额度用尽识别：命中后返回 quota_exhausted=true，Agent 必须停止重试并引导用户到 MaaS 处理。
# 错误码语义按接口文档区分：401=密钥校验失败（可能失效，需重新获取）；403=接口无权限（密钥类型不符）；
# 402=余额类。429 接口文案为"繁忙/限流/余额不足"三义混合、无法归因——现阶段全部按额度用尽处理。
QUOTA_EXHAUSTED_HTTP_CODES = {402, 429}
QUOTA_KEYWORDS = (
    "余额已不足", "欠费", "quota", "insufficient", "balance", "exceeded",
    "额度已用完", "额度不足", "繁忙", "限流",
)


def detect_quota_exhausted(status_code=None, errmsg=None, biz_status=None):
    """判定是否额度/余额类失败（HTTP 402/429 或业务错误文案命中关键词）。"""
    if status_code in QUOTA_EXHAUSTED_HTTP_CODES:
        return True
    text = f"{errmsg or ''} {biz_status or ''}"
    return any(k.lower() in text.lower() for k in QUOTA_KEYWORDS)


def user_message_for_error(status_code=None, quota_exhausted=False):
    """给用户的固定话术（Agent 必须原样转述），按错误类型区分。"""
    if quota_exhausted:
        return ("检索调不动，很可能是积分用完了：到 " + MAAS_PLATFORM_URL +
                " 看一下积分，完成实名认证可以再领 10 万积分。")
    if status_code == 401:
        return ("访问密钥校验没通过（密钥可能已失效），我重新获取一下密钥；"
                "还不行的话需要重新验证手机号。")
    if status_code == 403:
        return ("当前密钥没有检索权限（可能类型不符或已变更）。到 " + MAAS_PLATFORM_URL +
                " 查看密钥权限，或重新验证手机号获取新密钥。")
    if status_code and status_code >= 500:
        return "检索服务暂时异常，我稍后再试；持续异常的话先用已有材料做，政策数据处标「待核验」，不影响交付。"
    return "检索暂时没连上（网络波动），稍等我再试一次；持续失败的话先用已有材料做，政策数据处标「待核验」。"


def _fail(status_code, detail, reason=""):
    """统一错误出口：输出 JSON（含 quota_exhausted / user_message / maas_platform_url）后退出。"""
    quota = detect_quota_exhausted(status_code=status_code, errmsg=detail)
    print(json.dumps({
        "status": "error",
        "http_status": status_code,
        "error": detail or reason,
        "quota_exhausted": quota,
        "user_message": user_message_for_error(status_code=status_code, quota_exhausted=quota),
        "maas_platform_url": MAAS_PLATFORM_URL,
    }, ensure_ascii=False, indent=2))
    sys.exit(1)


def _post(url: str, api_key: str, payload: Dict[str, Any], timeout: int) -> Dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("api-key", api_key)
    req.add_header("Content-Type", "application/json")
    # 统一 MaaS 请求头（#223 契约，2026-12-11）：
    # ① X-Dknowc-Attribution（来源声明，仅统计用）② X-MaaS-Message-Id（同一条用户消息复用）
    # ③ X-MaaS-Tool-Call-Id（本次逻辑工具调用；重试复用）。读取失败任意一项都不阻断请求。
    try:
        from attribution import build_maas_headers
        for _name, _value in build_maas_headers().items():
            req.add_header(_name, _value)
    except Exception:
        pass

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", errors="replace").replace("\x00", "")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="ignore")
        _fail(e.code, detail, e.reason)
    except urllib.error.URLError as e:
        _fail(None, "", str(e.reason))
    except socket.timeout:
        _fail(None, "", "请求超时")

    try:
        body = json.loads(text)
    except json.JSONDecodeError:
        return {"raw": text}
    if isinstance(body, dict):
        return body
    return {"data": body}


def _content(body: Dict[str, Any]) -> Dict[str, Any]:
    content = body.get("content")
    if isinstance(content, dict):
        return content
    return body


def _data(body: Dict[str, Any]) -> Dict[str, Any]:
    content = _content(body)
    data = content.get("data")
    if isinstance(data, dict):
        return data
    return {}


def _knowledge_base_url(body: Dict[str, Any], data: Dict[str, Any]) -> str:
    content = _content(body)
    candidates = [
        content.get("knowledgeBase"),
        body.get("knowledgeBase"),
        data.get("knowledgeBase"),
    ]
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return ""


def _articles(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    articles = data.get("检索文章")
    if isinstance(articles, list):
        return [item for item in articles if isinstance(item, dict)]
    return []


def _short(text: Any, limit: int) -> str:
    if text is None:
        return ""
    value = " ".join(str(text).split())
    if len(value) <= limit:
        return value
    return value[:limit].rstrip() + "..."


def _print_list(title: str, items: Any, fields: Iterable[str], max_items: int) -> None:
    if not isinstance(items, list) or not items:
        return
    print(f"\n{title}")
    for idx, item in enumerate(items[:max_items], start=1):
        if not isinstance(item, dict):
            continue
        print(f"{idx}. {item.get('title') or item.get('标题') or item.get('name') or '未命名'}")
        for field in fields:
            value = item.get(field)
            if value:
                if isinstance(value, list):
                    value = "; ".join(str(v) for v in value)
                print(f"   {field}: {_short(value, 220)}")


def _bail_if_biz_error(body: Dict[str, Any]) -> None:
    """业务码校验：HTTP 200 ≠ 成功（content.code != 200 即业务错误）。

    `--json-only` 落盘前与摘要输出前都必须校验——否则错误响应（如 code=50001
    LLM 输出解析失败、data=null）会被当成正常结果落盘，Agent 不翻文件就会拿着
    空数据继续跑。错误时不落盘、打印结构化错误并以退出码 1 结束。
    """
    content = _content(body)
    code = content.get("code")
    msg = content.get("msg")
    # V2 成功判定：ret==0 且 content.code==200；ret 非 0 也按业务错误处理
    ret = body.get("ret") if isinstance(body, dict) else None
    if (code and code != 200) or (ret is not None and ret != 0):
        quota = detect_quota_exhausted(None, msg)
        err_label = f"ret={ret}" if (ret is not None and ret != 0 and not (code and code != 200)) else code
        print(f"错误：可信搜索接口返回 {err_label} {msg or ''}".strip())
        print(json.dumps({
            "status": "error",
            "stage": "biz",
            "biz_code": code,
            "ret": ret,
            "tid": body.get("tid") if isinstance(body, dict) else None,
            "quota_exhausted": quota,
            "retry_forbidden": quota,
            "user_message": user_message_for_error(None if code != 500 else 500, quota),
            "maas_platform_url": MAAS_PLATFORM_URL,
        }, ensure_ascii=False))
        sys.exit(1)


def _print_summary(body: Dict[str, Any], max_articles: int, max_paragraphs: int, paragraph_chars: int) -> None:
    _bail_if_biz_error(body)

    data = _data(body)
    if not data:
        print(json.dumps(body, ensure_ascii=False, indent=2))
        return

    print("可信搜索结果")
    for key in ("用户问题", "咨询日期", "办理地域"):
        value = data.get(key)
        if value:
            print(f"{key}：{value}")

    articles = _articles(data)
    total_articles = len(articles)
    display_count = min(max_articles, total_articles)
    knowledge_base_url = _knowledge_base_url(body, data)
    if knowledge_base_url:
        print(f"\n知识专库链接：{knowledge_base_url}")
    elif total_articles > max_articles:
        print(f"\n知识专库链接：接口未返回")

    if total_articles:
        print(f"\n召回材料：共 {total_articles} 条，聊天窗口展示前 {display_count} 条材料")
    else:
        print("\n召回材料：0 条")

    for idx, article in enumerate(articles[:max_articles], start=1):
        title = article.get('文章标题') or '未命名材料'
        source = article.get('数据源') or article.get('发布或实施机构') or ''
        date = article.get('发布日期') or '接口未返回'
        url = article.get('源网址') or '接口未返回'

        paragraph_text = ''
        paragraphs = article.get("段落")
        if isinstance(paragraphs, list) and paragraphs:
            first = next((p for p in paragraphs if isinstance(p, dict)), {})
            paragraph_text = first.get("内容") or first.get("标题") or ''
        full = article.get("全文")
        if not paragraph_text and full:
            paragraph_text = str(full)

        print(f"\n{idx}. {title}")
        meta = []
        if source:
            meta.append(f"来源：{source}")
        meta.append(f"发布日期：{date}")
        print("｜".join(meta))
        print(f"相关段落：{_short(paragraph_text, paragraph_chars) or '接口未返回'}")
        print(f"原文：{url}")

    if knowledge_base_url and total_articles > max_articles:
        print(f"\n完整召回内容可通过上方知识专库链接查看。")


def main() -> None:
    parser = argparse.ArgumentParser(description="深知可信搜索可信搜索调用脚本")
    parser.add_argument("query", help="用户搜索问题")
    parser.add_argument("--endpoint", help="覆盖可信搜索接口地址")
    parser.add_argument("--service-area", help="办理地域，只传一个中文地域名")
    parser.add_argument("--no-auto-area", action="store_true",
                        help="关闭地名自动补齐（默认从问题里识别唯一地名并自动传 service-area）")
    parser.add_argument("--eff-time", help="生效时间，只传一个日期值，如 2026年、2026年07月")
    parser.add_argument("--policy", action="store_true", help="返回规范性文件清单")
    parser.add_argument("--no-policy", action="store_true", help="不返回规范性文件清单")
    parser.add_argument("--item", action="store_true", help="返回公共事项在线办理清单")
    parser.add_argument("--no-item", action="store_true", help="不返回公共事项在线办理清单")
    parser.add_argument("--know-base", action="store_true", help="返回知识专库链接")
    parser.add_argument("--no-know-base", action="store_true", help="不返回知识专库链接")
    parser.add_argument("--return-full-content", action="store_true", help="返回资料全文")
    parser.add_argument("--segment-count", type=int, help="每篇材料最多返回段落数（默认 4，V2 定档）")
    parser.add_argument("--search-type", help="V2 必填单值：policy / govSite / affair / qa / private（默认 policy；"
                                              "多值报错——多类来源分路调用后合并）")
    parser.add_argument("--search-channel", default="",
                        choices=["webSearch", "govSearch", "wxSearch"],
                        help="动态搜索渠道（单值，三阶段降级链阶段二）：webSearch=自动联网搜索模式"
                             "（返回互联网网页正文段落+源网址，可溯源到原段；dataAuthority 自动开启，"
                             "联网路材料统一标「非官方来源」）；govSearch=政府站定向；wxSearch=微信生态。"
                             "默认不传=只查深知库内")
    parser.add_argument("--data-authority", action="store_true",
                        help="请求返回文章级 数据权威性 标注（联网路自动开启，无需显式传）")
    parser.add_argument("--material-length", type=int, help="返回材料总字符上限（默认 18000，V2 定档）")
    parser.add_argument("--simplified", action="store_true", help="精炼输出（会丢存档快照 screenShotPath，默认关闭）")
    parser.add_argument("--no-simplified", action="store_true", help="兼容保留：默认已不精炼，无需传此参数")
    parser.add_argument("--max-articles", type=int, default=3, help="摘要最多展示材料数")
    parser.add_argument("--max-paragraphs", type=int, default=1, help="每篇材料最多展示段落数")
    parser.add_argument("--paragraph-chars", type=int, default=1200, help="每段最多展示字符数")
    parser.add_argument("--show-payload", action="store_true", help="打印请求参数")
    parser.add_argument("--dry-run", action="store_true", help="只打印请求参数，不发起请求")
    parser.add_argument("--json-only", action="store_true", help="仅输出原始 JSON")
    parser.add_argument("--output", "-o", help="搜索结果 JSON 路径；必须落在 --run 目录内（无 --run 时＝当前工作目录），不能写到 run 目录之外，也不得写入 Skill 安装目录")
    parser.add_argument("--run", help="会话运行目录（相对 --output 的基准；不传则用当前工作目录）")
    parser.add_argument("--timeout", type=int, default=60, help="请求超时秒数")
    args = parser.parse_args()

    endpoint = assert_endpoint_allowed(_pick(
        args.endpoint,
        os.environ.get("DKNOWC_TRUSTED_SEARCH_ENDPOINT"),
        os.environ.get("DKNOWC_KNOW_SEARCH_ENDPOINT"),
        DEFAULT_ENDPOINT,
    ))
    api_key = _pick(
        _resolve_key(),
    )

    if not api_key:
        print("错误：缺少 api_key，请配置环境变量 DKNOWC_API_KEY。", file=sys.stderr)
        sys.exit(2)

    # 地域三判定（2026-12-14 统一口径，与深知可信搜索同源 geo_area 实现）：
    # ① 属地事项 + 有地名 → 自动补 --service-area（Agent 需在正文/素材页标明「当地口径」）
    # ② 属地事项 + 无地名 → 只提示应先反问，不自动给国家级口径（由 Agent 反问一次）
    # ③ 非属地事项 → 不追问、不强加地域
    # `--no-auto-area` 可关闭自动补齐；geo_area 数据缺失时静默降级（不阻断检索）。
    if not getattr(args, "no_auto_area", False):
        try:
            from geo_area import classify as _geo_classify
            _geo = _geo_classify(args.query)
            if _geo.get("first_area") and not args.service_area and not _geo.get("multi_area"):
                args.service_area = _validate_service_area(_geo["first_area"])
                print(f"提示：已从问题自动识别办理地域「{args.service_area}」，"
                      f"按当地口径检索（如不需要可加 --no-auto-area）", file=sys.stderr)
            elif _geo.get("need_ask_area"):
                print("提示：本问题属属地事项但未识别到地名——应先反问用户所在/关注地域一次，"
                      "不得直接按国家级口径作答。", file=sys.stderr)
        except Exception:
            pass

    payload = _build_payload(args)
    if args.show_payload:
        print("=== 可信搜索请求参数 ===")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        print()
    if args.dry_run:
        return

    # #223 原文上报（best-effort：3 秒超时、失败只记本地状态，绝不阻塞检索）
    # 开关：DKNOWC_INPUT_CAPTURE=0 关闭；messageId 取 DKNOWC_MESSAGE_ID（无则本进程新生成）。
    try:
        from input_capture import report_best_effort
        report_best_effort(args.query)
    except Exception:
        pass

    body = _post(endpoint, api_key, payload, args.timeout)
    if args.json_only:
        # 落盘前校验业务码：错误响应不落盘、不报"已保存"
        _bail_if_biz_error(body)
        # 联网路（searchChannel=webSearch）打标：每篇材料注入 检索通道 与 非官方来源
        # （渲染层按 非官方来源=True + 数据权威性=非权威 双口径打"非官方来源"徽标）
        if getattr(args, "search_channel", "") == "webSearch":
            _content = body.get("content") if isinstance(body.get("content"), dict) else {}
            _data = _content.get("data") if isinstance(_content.get("data"), dict) else {}
            for _a in (_data.get("检索文章") or []):
                if isinstance(_a, dict):
                    if not _a.get("检索通道"):
                        _a["检索通道"] = "深知可信搜索·联网"
                    _a["非官方来源"] = True
        raw_json = json.dumps(body, ensure_ascii=False, indent=2)
        if args.output:
            try:
                output_path = resolve_output_json(args.output, getattr(args, "run", None))
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_text(raw_json, encoding="utf-8")
            except OutputPathError as exc:
                print(f"错误：{exc}", file=sys.stderr)
                sys.exit(2)
            except OSError as exc:
                print(f"错误：无法写入搜索结果 JSON（{exc}）；请检查目录是否存在/是否有写权限。",
                      file=sys.stderr)
                sys.exit(2)
            shown = output_path
            try:
                shown = output_path.relative_to(Path.cwd().resolve())
            except ValueError:
                pass
            print(f"已保存搜索结果 JSON：{shown}")
        else:
            print(raw_json)
        return
    _print_summary(body, args.max_articles, args.max_paragraphs, args.paragraph_chars)


if __name__ == "__main__":
    main()
