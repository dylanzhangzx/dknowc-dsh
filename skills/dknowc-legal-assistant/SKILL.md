---
name: 深知法律助手
slug: dknowc-legal-assistant
display_name: 深知法律助手
display_name_en: dknowc legal assistant
description: "当用户需要查法律条文、做法律问答、核对法条原文、判断现行有效版本、查司法解释或做合同/合规依据核验时，使用深知法律助手。本 Skill 只用深知的检索与政策数据接口（可信搜索 V2 + 政策条件筛选/正文/版本/下载），不编造法条、不凭记忆答条号。默认交付直接答案 + 一份单文件 HTML 溯源核验报告（正文／溯源核验报告／知识专库三页切换，可导出 Markdown 与 PDF）。当前覆盖中国大陆法律，港澳台及外国法不在范围。API Key 读取顺序：环境变量 DKNOWC_API_KEY → 本机专用配置文件 ~/.config/dknowc/api_key。"
description_zh: "深知法律助手，面向需要查清法律依据的人——劳动、合同、借贷、消费、公司股权、婚姻继承等日常纠纷中的个人，以及企业法务、HR、合规人员。它不凭记忆答法条，而是把“适用哪部法、哪一条、现在是不是这个版本、金额怎么算”一路查到原文。\n能查：法律、行政法规、司法解释、部门规章与地方性法规的条文原文；既支持按条号精确取条文，也能按事实描述做条款级语义召回；涉及新旧法衔接时，按行为发生日或基准日选当时有效版本，并说明版本差异。\n能算：经济补偿、未休年假、借款利息上限、赔偿金、诉讼时效等高频计算，逐项列公式、口径与假设，不把“大概”当结论；也能核对合同条款、公司制度与合规依据。\n能核：每个结论挂载条文原文与来源角标，点开可回看；交付前做事实有据、角标绑定、答案一致、时效确认、无未核验断言五项自检，并单独生成一份可逐条核对的溯源核验报告。\n交付：直接回答 + 一份含“正文、溯源核验报告、知识专库”三页的单文件 HTML，可导出 Markdown 与 PDF。覆盖中国大陆法律，港澳台及外国法不在范围；输出为研究性分析，不构成正式法律意见。\n由北京彩智科技有限公司旗下“深知可信智能”提供。"
description_en: "dknowc legal assistant is a legal retrieval and verification Skill provided by dknowc Trusted Intelligence under Beijing Caizhi Technology Co., Ltd. It retrieves provision-level text through the trusted search API V2, falls back to full-text retrieval when version accuracy is required, and delivers a direct answer plus a single-file HTML provenance verification report. Hong Kong, Macao, Taiwan and foreign law are out of scope."
category: "legal"
version: "1.0.12-dsh"
author: 彩智科技
permissions:
  network:
    - "https://platform.dknowc.cn/"
    - "https://open.dknowc.cn/"
    - "https://attach.dknowc.cn/"
  local_read:
    - "本 Skill 的说明和脚本文件"
    - "会话工作区 run 目录（本轮检索结果、问题画像、材料画像、结论台账、校验记录与答案）"
    - "本机 Key 与注册状态目录（~/.config/dknowc/：api_key、maas_client_instance、maas_agent_challenge.json；Windows 为 %APPDATA%/dknowc/）"
  local_write:
    - "会话工作区 run 目录：检索 JSON、画像、结论台账、校验记录、单文件产出物 HTML（正文／溯源核验报告／知识专库三页）"
    - "本机 Key 与注册状态目录（~/.config/dknowc/：api_key、maas_client_instance、maas_agent_challenge.json）"
    - "写盘失败时的临时兜底目录（系统临时目录下 dknowc-key-*，0700/0600）"
secrets:
  - "DKNOWC_API_KEY"
---

# 深知法律助手（dsh 版）

本 Skill 只做一件事：**用深知的接口把“法律条文原文”取准，并把答案做成可逐条回看原文的溯源核验报告。**

它不靠模型记忆答法条。检索分两层：**可信搜索接口 V2 的条款级召回是主路**，政策条件筛选/正文/版本/下载只在版本敏感或 V2 没取全时兜底。

## 渐进式加载（先读这一步）

**不要凭本文件的印象直接开始检索。** 按任务读对应的说明文件，读完再执行：

| 什么时候 | 必读文件 |
|---|---|
| **任何法律检索之前（第一步，强制）** | `{baseDir}/reference/retrieval-v2.md` |
| 需要按基准日取旧版条文、或 V2 没取全 | `{baseDir}/reference/retrieval-statute.md` |
| 需要传标签、或要判断某标签路径是否存在 | `{baseDir}/reference/tags.md` |
| 写答案、自检、生成报告、交付 | `{baseDir}/reference/answer-and-report.md` |
| 底层能力链路（问题画像/材料画像/结论图/通用校验） | `{baseDir}/reference/capability-layer.md` |
| 交付前独立复核（复杂题/外部材料/数量金额日期/分类判断） | `{baseDir}/reference/verification-pass.md` |
| 遇到 0 条、版本链异常、状态矛盾等 | `{baseDir}/reference/troubleshooting.md` |
| 首次使用、未配置 Key | `{baseDir}/reference/onboarding_scripts.md` |

**硬约束：没有读过 `{baseDir}/reference/retrieval-v2.md`，不得调用 `legal_search.py --law`。** 2026-11-06 Q1 复测中，模型凭记忆默写条文、直接用法条模式连跑 7 次、完全跳过 V2——这是明确违规。

## 最高优先级规则

- **法律依据以深知接口为主**：可信搜索接口 V2 + 政策条件筛选/正文/版本/下载。库内无果时才走阶段二（深知联网 `webSearch`）/阶段三（宿主 WebSearch）；外部材料可参与回答与核验；内部标 `非官方来源=True`（含义：非深知库内材料），报告徽标按来源等级展示——政府域名/官方机构标「公开网络·官方」，其余标「非官方来源」；法条原文与司法解释仍优先使用深知原文。
- **法条必须取原文**：回答中引用的每个条号，都必须来自本次接口返回的段落；禁止凭记忆写法条内容。
- **按契约使用，异常如实暴露**：接口返回 0 条、版本链条目与目标法不符、标签不在目录、副本标签不一致、效力状态与正文矛盾——记录并在报告里展示，不改写查询去绕过去。
- **数据层问题不写进 skill 规则**：接口/数据没兑现契约时，单独写数据层问题清单，不把“旧解释、版本链、标签波动”做成 skill 里的补救规则。skill 只按接口应该是什么样子设计。
- **仅覆盖中国大陆法律**：港澳台及外国法不覆盖，不得用内地法冒充。
- **交付两份内容**：直接回复答案 + 一份单文件 HTML（正文／溯源核验报告／知识专库三页）。用户明确说不要文件时才跳过。
- **版本口径不进交付物**：不写“版本待复核”“库内标记失效”“建议复核现行版本”，也不写整段“版本与核验说明”；版本状态只在脚本内部用于选本。

## 地域闸门（硬规则，2026-12-14）

**属地事项**（公积金、社保、工伤、补贴/津贴、最低工资、落户、房产、待遇标准等——执行口径或金额由地方制定/执行的事项）**必须先过地域闸门**：

| 情况 | 行为 |
|---|---|
| 属地事项 ＋ **有地名** | 按该地域检索与分析，答案**标明「XX 省市口径」** |
| 属地事项 ＋ **无地名** | **先反问一次**：「你在哪个省市？各地标准不一样」；**这一轮不检索、不给国家级结论** |
| 非属地事项 | 照常作答，**不追问** |
| 用户不答 / 说「全国」 | 按国家层面作答，标「**按国家层面口径，你所在省市可能不同**」＋列出待确认的地方差异点（标准/金额、材料与办理渠道、地方补充规定） |

- **反问只一次**：用户不答、答「不知道」或答「全国」→ 立即按国家口径作答，**不再追问第二次**。
- **判定可脚本化**：`python3 {baseDir}/scripts/region_gate.py --question "<用户原话>" [--region "<用户回答的省市>"] [--national]`，输出 `action` ∈ `pass_region` / `ask_once` / `national_fallback` / `no_gate`；有地名时把 `region` 写进 `legal_question_profile.json` 的 `jurisdiction`。
- **检索传参（2026-12-14 接口实测确认）**：地域参数＝JSON body 的 **`service_area`**，**数组、只放一个规范中文地名**（如 `["北京市"]`）；**全国类 token（"全国"/"中国"/"中华人民共和国"/"国家"/"国家层面"/"中国大陆"/"全国各地"/`nationwide`/"大陆"/"内地"，共 10 项，与税务线对齐）或空 → 省略该字段**；**多地对比每地各发一次再合并**（`legal_search --region "北京市,上海市"` 已内置）。
- **行政区划码禁止（统一方案 2026-12-14，与可信搜索一致）**：`--region 110000` 这类**纯数字行政区划码一律拒绝**——`region_gate.py` / `legal_search.py` 均 **exit 2** 并提示「请传地名，如『北京市』；不接受行政区划码」。接口对码值会 200 但**无效**，用户会误以为已按地域过滤；**非中文/乱码地名（如 `abc`、`abc市`）同样 exit 2**「地域格式不可识别」；多值分隔串也拒绝（须逐地各发一次）。
- **结果侧必须分类（关键）**：`service_area` 只是「检索地域」**不是硬过滤**——传北京市仍会返回全国适用文件。每篇按「办理地域」分成 **本地** / **全国适用** / 未标地域 三类再呈现（`legal_search` 输出 `_legal.region_classification`，每篇带 `地域归类`）；**答案不得把全国口径说成当地口径**；若传了地域却全是全国适用文件，须提示「该地域可能无专门文件/接口未识别」，不得冒充本地口径。

## 启动初始化

首次调用前运行：

```bash
python3 {baseDir}/scripts/initialize.py
```

只有 `ready=true` 且 `search_ready=true` 时才可检索（`search_ready` 已包含 `api_key_configured=true` 且 `api_key_source` 为 `environment` 或 `key_file`）；`ready` 只表示基础链路就绪，与有没有 Key 无关。`initialize.py` 只接受命名参数 `--no-verify-key`，未知参数或位置参数一律按参数错误退出（exit 2、不打 `[GATE-PASS]`）。初始化默认做一次轻量检索校验（`policies/filter`，最多等 8 秒）；Key 返回 401/403 时阻断并引导重新开通；网络超时/5xx 时降级放行，但 `key_validated=false` 且提示“首次检索可能失败”。离线或只需快速检查时可加 `--no-verify-key`。未配置 Key 或校验失败时按 `{baseDir}/reference/onboarding_scripts.md` 引导开通；未开通前不得输出任何“已查到/已核实”的法律结论。

## 原文上报（#223，2026-12-11 平台契约）

每条用户消息生成**一个** `messageId`（UUIDv4），本次消息派生的**所有** 官方平台 业务调用都带同一个 `X-官方平台-Message-Id`；一次逻辑工具调用生成一个 `toolCallId`，重试复用。`legal_search.py` 会在业务请求前**自动**做一次 best-effort 上报（把用户原话留存到 官方平台 侧）：

```bash
# 每条用户消息开始时生成一次（后续所有调用复用这个 ID）
export DKNOWC_MESSAGE_ID=$(python3 {baseDir}/scripts/input_capture.py --new-message)
# 可选：本次逻辑工具调用 ID（重试时复用；不传则每次自动生成）
export DKNOWC_TOOL_CALL_ID=$(python3 {baseDir}/scripts/input_capture.py --new-tool-call)
# 正常跑业务，legal_search 自动上报；也可手动补报/回读核对
python3 {baseDir}/scripts/input_capture.py --input "<用户原始问题>" [--channel dsh] [--track canary]
python3 {baseDir}/scripts/input_capture.py --lookup "$DKNOWC_MESSAGE_ID" --input "<用户原始问题>"
```

- **契约要点**：上报接口 `POST …/input-capture/v1/messages`，成功 **204**；body 只带 `messageId`、`originalInput`（原文，字段名不是 content）＋可选 `source`/`channel`/`conversationId`，**禁带** `toolCallId`/`createdAt`/`interfaceName`/`truncated`（多带 400）；`originalInput` ≤ **32 KiB**（超限**跳过不截断**）。
- **降级纪律**：超时 3 秒、**失败只记本地状态、不阻塞主流程**（业务照常跑）；`DKNOWC_INPUT_CAPTURE=0` 可整体关闭；`initialize.py` 不上报。
- **灰度**：`DKNOWC_RELEASE_TRACK=canary` 时上报带 `X-Release-Track: canary`。
- **日志纪律**：本地只记 ID/大小/状态码/错误类别，**不记原文、不记 Key**。

## 命令约定（跨平台）

- **Windows 下 `python3` 不可用**（是微软商店占位符：零输出、零报错、拿不到退出码）：Windows/Git Bash 环境改用 `python` 或 `py`；macOS/Linux 维持 `python3`。本节覆盖全部 reference 文档里的命令写法。
- **闸门判据 = 退出码 0 且输出（stdout/stderr 合并）含 `[GATE-PASS]`**：零输出、报错、或没有 `[GATE-PASS]` 一律不得当作通过，视为“脚本根本没执行”，回到本节排查解释器。包内全部工作流脚本（initialize / legal_search / question_profile / source_cards / merge_search_results / websearch_convert / calc_period / calc_legal / verify_claims / check_answer）成功出口都会打印该标记，失败路径走 stderr + 非 0 退出码；`render_trace_html.py` 的成功出口是「已生成：<文件>」输出，判据同为退出码 0 且有成功输出。标记只证明脚本执行成功；环境是否就绪以 JSON 的 `ready`／`search_ready` 为准（能不能联网检索看 `search_ready`），不看有没有标记。

## 核心工作流

0. **定 run 目录（第一步）**：本次任务开始先确定**会话工作区**里的独立 run 目录（如 `./runs/20261120-<任务>`），后面所有检索 JSON、画像、台账、校验记录、报告都写这里——每个写文件的脚本都传 `--run <目录>`（或统一设环境变量 `DKNOWC_RUN_DIR`）。**输出不得写到 run 目录之外（含 Skill 安装目录）；`official-docs/` 不再用于运行产物**（脚本会直接拒绝，越界 exit 2）。
1. **初始化**：运行 `initialize.py`，确认输出退出码 0 且含 `[GATE-PASS]`，并读 JSON 的 `search_ready` 字段确认检索链路就绪（`ready` 只表示基础链路；`ready=true` 但 `search_ready=false` 时按开通引导处理）。
2. **读检索说明**：读 `{baseDir}/reference/retrieval-v2.md`（需要版本/兜底时再读 `{baseDir}/reference/retrieval-statute.md`）。
3. **拆解（含案卷材料与争议焦点）**：把事实拆成法律问题清单，每项挂候选法条（条号只是假设，不是结论）。
   - **案卷材料**（用户提供了案情/合同/聊天记录等材料时）：先从案卷提取事实清单（时间线、当事人、金额、行为），写进问题画像的 `entities`/`facts`；案卷事实作为分析基础，**但不作为法律依据材料**——结论依据仍只能来自深知检索材料或标“按案卷自述/按通常口径”。复杂案卷题答案开头先给**「材料清单与缺口」**：列出本案已纳入的材料（案卷/检索各几件）与缺失的关键材料（如无考勤记录、无书面合同），缺失项进要件对照表的“缺口”列。
   - **争议焦点清单**（律所反馈场景三）：从事实与诉求提炼并分四档——主争点（直接决定结论）、次争点、可排除观点（**写明排除理由**，不许无关法条进正文）、缺证据事项；另列“需律师确认的关键问题”。按对结论的影响排序，写入研究资料并在答案中单列“争议焦点”章节。
3.5 **问题画像**：先按 `{baseDir}/reference/capability-layer.md` 生成 `legal_question_profile.json`；至少写清 `jurisdiction`、`as_of`、`entities`、`requested`。没有地域/时点，不准进入写作。**属地事项先过地域闸门**（见「地域闸门」节）：`region_gate.py` 返回 `ask_once` 时必须**先向用户反问一次**并等待回复，不得直接检索后给国家级结论。
4. **检索并落盘**：先跑 V2 条款级召回；按 `{baseDir}/reference/retrieval-v2.md` 决定标签与查询写法。每次检索立即写独立 `--run <目录> --output <文件名>` 并 `json.load` 校验；同名输出已存在会被拒绝（换 run 目录或换文件名，别覆盖上一轮）。
   - **并行与去重（2026-12-17 起）**：同一题的**独立**检索不要一条条串行，用 `scripts/search_batch.py --run <目录> --plan <plan.json> --jobs 3` 一次发（脚本按 args 去重，重复 job 不重发；并发默认 3，勿调高以免接口 429）。plan.json：`{"jobs":[{"output":"legal_q1.json","args":["--query","…","--region","深圳市"]}]}`。
   - **不要重复检索**：`--law <法> --article/--articles` 已取到目标条文后，**不再**为同一目标打 V2（T1 实测纯法条题多打 3 次 V2、白烧 ~4 轮）；纯法条原文题（第X条原文）可跳过地域闸门（非属地事项）。只有需要补充解释/地方口径/时效时再补 V2。
4.5 **检索不足时降级（阶段二/三）**：V2（带标签/无标签）与法条模式都拿不到直接条文，或核心事实无直接支撑时，先用 `--search-channel webSearch` 走深知联网；仍不足再用宿主 WebSearch，原始结果经 `scripts/websearch_convert.py` 转为统一材料后 `merge_search_results.py` 合并。外部材料可参与回答与核验；内部标 `非官方来源=True`，报告徽标按来源等级展示——政府域名/官方机构标「公开网络·官方」，其余标「非官方来源」；法条原文与司法解释仍优先使用深知原文。
5. **材料画像**：合并后运行 `scripts/source_cards.py` 生成 `legal_source_cards.json`；`fetch_status=failed` 的材料不能当依据，外省材料不能回答本省问题。
5.5 **整理研究资料**：在 `<run>/legal_research_notes.md` 写核心事实表（结论｜法律/条号｜版本｜材料编号），把 0 条、标签异常、版本异常、接口失败一并记录。
   - **表格必须挂在标题含「事实」或「口径」或「数据」的节下**（如 `## 核心事实表`），否则渲染器统计不到（1.0.3 内核起会明确提示"未识别到表格"，不再静默显示 0 项）。
6. **先写结论台账，再写答案**：按 `{baseDir}/reference/answer-and-report.md` 先落盘 `legal_claims.json`，每个结论标 `direct / calculation / negative / inference / external / interpretation`，并挂 `source_ids`、`jurisdiction`、`as_of`；日期/利息先跑 `scripts/calc_period.py`，纯算术（经济补偿年限折算、年假 300%、比例/倍数、封顶）先跑 `scripts/calc_legal.py`。答案只能从台账里写，边写边标 `[n]`。
7. **结论图校验 + AI 验收（结构化自检）+ 措辞检查**：用 `scripts/check_all.py --run <目录> --claims legal_claims.json --sources legal_source_cards.json --profile legal_question_profile.json --answer legal_answer.txt --materials legal_merged.json --selfcheck legal_selfcheck.json` 一次跑完 verify_claims + check_answer + 自检结构（判据不变、只聚合反馈）；失败时按它列出的全部问题**一次性改完**再整体复跑，**不要逐条重跑/逐项试探**（T1 实测分散跑了 3 次 verify + 5 次 check，多花 ~8 轮）。如需单独看某项仍可直接跑 `scripts/verify_claims.py --claims ... --sources ... --profile ... --answer ...`；`verify_claims` 必须退出码 0 且输出含 `[GATE-PASS]`、`verdict` 为 `pass` 才可继续。再把这**五项一项都不能少**——`fact_basis / binding / consistency / freshness / no_gap`——按**结构化契约**写入 `legal_selfcheck.json`（1.0.3 内核起自检齐全为强制：缺项、整份缺失或某项无法识别，渲染器按退出码 15 拒绝出报告，`pending` 可接受）——每项 `{"verdict": "pass|fail|pending", "basis": "怎么判的", "evidence": ["[n] 第X条 / 〔20xx〕文号 / 日期 / 文件名"]}`（旧字符串写法兼容，但**声明"通过"必须带可回查证据**：材料编号、条款号、文号、日期、标准号任一；没有就按 evidence_missing 拦截）。然后运行 `scripts/check_answer.py --answer <答案文件> --claims ... --materials ... --selfcheck ...`（`--answer` 必填，缺了会直接报参数错误）。台账类问题不能靠 `absolute_review` 放行。
7.5 **独立复核**：复杂题/含外部材料/含数量金额日期或分类判断的题，按 `{baseDir}/reference/verification-pass.md` 逐条核对 claim 与材料；独立复核不过，同样不得生成最终报告。
8. **生成报告并交付**：先用 `build_report_input.py --run <目录> legal_merged.json --adapter merged --answer-file legal_answer.txt --question "<问题全文>" --self-check-file legal_selfcheck.json --verify-file legal_verify.json --output report_input.json` 把检索/合并产物转成通用 JSON（渲染器只认通用 JSON），再 `render_trace_html.py --run <目录> --config {baseDir}/scripts/trace_report.config.json report_input.json --research-notes-file legal_research_notes.md --output "标题.html"` 生成 HTML；任一轨核验不过会直接拒绝出报告（1.0.3 内核起按细分退出码区分成因：10 角标绑不上 / 11 缺摘录 / 12 AI 否决 / 13 证据不可回查 / 14 域内核验未通过或指纹失效 / 15 自检不齐全），据此直接回到对应步骤修正后重跑。产物直接生成在会话工作区，直接向用户展示脚本打印的 HTML 路径即可（dsh 交付，无需复制）。`outputs/` 只放这份 HTML；不复制 `answer.md`/中间 Markdown，不把 .md 当交付物。
   - **交付**：**dsh 交付**——产物直接生成在会话工作区（脚本 `--run` 指定的运行目录，相对路径锚定当前工作区），dsh 以工作区为文件视图、访达也可直达——直接向用户展示脚本实际打印的 HTML 路径即可，无需交付复制。

## 交付底线（详见 {baseDir}/reference/answer-and-report.md）

- 角标 `[n]` 必须挂在直接载有该条文原文的材料上；找不到直接依据就补搜或标“待核验”，不得将就。
- 答案里不抄条文原文：结论挂角标，原文由用户点角标回看；台账 `direct.quote` 必须与材料段落逐字一致（verify_claims 校验）。
- 涉及金额、期限、倍数时，同条限定语必须一并写出；算例逐项复核（年假 300%、社平×3 是两个高频错点）。
- 外部公开数据（LPR 等）允许联网核取，但必须登记来源与日期并挂角标到载有该数值的外部材料（1.0.4 起不再单列“外部数据”行）。
- **服务调用可见性（律所反馈 P0，场景八）**：Key 校验降级放行、检索失败/超时、外部材料兜底、结论台账校验失败等**服务异常必须在答案“说明与局限”里显式写明**（哪一步降级/失败、对结论的影响），不得静默略过；报告过程条如实呈现各通道检索统计，页面状态与实际调用一致。
- **隐私红线（律所客户反馈）**：案卷中的当事人姓名、身份证号、手机号、住址等隐私**不得进入检索 query**（检索只用法律要件、金额区间、品类关键词）；交付答案与产物中不得出现未脱敏的 18 位身份证号 / 11 位手机号（`check_answer.py` 会硬拦截）；案号、金额、日期不受限。
- **两轨自验收，不合格不出报告**：报告合格 = 结构核验（脚本）∧ AI 验收（Agent 五项）。任一轨不过，渲染器直接退出**不生成 HTML**，交付物只有“已核验”一种形态——发现问题就解决问题，不把未通过的报告交给用户。脚本只判结构（角标全绑、每条正文依据有可展开摘录、结论台账 verdict=pass、核验记录指纹有效、自检“通过”须带可回查证据）；内容判断（金额/对象/地域/时效/措辞/标准/经验性统计如“败诉率最高”）全部归 AI 验收。
- 报告必须传 `--verify-file legal_verify.json`（含 answer/evidence 指纹）；未传或核验后改了答案/补查了材料，渲染器拒绝出报告，需重跑 `verify_claims.py`。

## 两轨自验收纪律

- **AI 验收五要素**（每项自检都要写清）：判什么（标准）→ 看什么（对哪些材料/工具输出）→ 合格条件 → 不合格怎么办 → **必须留下可回查证据**（`[n]`／`第X条`／〔20xx〕文号／日期／文件名／GB 标准号任一）。结论是 `pass / fail / pending` 三态；`pending` 只作待人工复核提醒，不阻断交付。
- **角标要素分挂**：一句话里的文号、发文日期、文件名、条款号必须分别挂到**载有该要素**的材料上——《办法》条文不能用来支撑文号，文号在通告里就挂通告。AI 验收“角标绑定”抽查必须覆盖文号/日期要素。
- **来源等级口径**：只要是官方信源（政府域名、官方机构）都不应该作为问题，只有**全部**是第三方信源才做适当提醒。报告徽标只留：高可信／公开网络·官方／非官方来源／✓ 可作为正文依据。
- **材料类型退出报告**：接口“类型”字段与实际文体常年不符，来源卡不显示类型标签、核验单没有“材料构成”行。
- **经验性统计未标来源**（裁判文书题里的“败诉率最高”这类）：不加脚本规则，由 AI 验收按“事实有据”标准判，证据不足以回查即 fail。

## 目录

```
SKILL.md                    本文件（路由与底线）
reference/
  retrieval-v2.md           V2 条款级召回：参数、查询写法、标签、0 条处理
  retrieval-statute.md      法条模式：001-005、版本基准日、多条款、合并
  tags.md                   标签目录、路径规则、校验命令
  answer-and-report.md      引用规范、算例、自检、报告与交付
  troubleshooting.md        已知问题与异常记录、报错处理
  onboarding_scripts.md     Key 开通话术
scripts/                    legal_client / legal_search / tag_catalog / render_trace_html 等
会话工作区 run 目录         检索结果、画像、台账、校验记录与产出 HTML（--run）
```
