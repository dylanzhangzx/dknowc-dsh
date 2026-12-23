# 深知可信PPT（dsh 版）

深知可信PPT由北京彩智科技有限公司旗下“深知可信智能”提供，是“原生 PPT 生成 + 可信内容层”的演示文稿 Skill：生成侧采用约束 SVG → 原生 DrawingML 编译架构，内容侧完全使用深知可信搜索获取权威、可溯源的素材。

## 核心特性

- **原生可编辑**：主 Agent 逐页手写约束 SVG，确定性编译器导出真实的 PowerPoint 原生对象（形状/文本/图表/表格），可在 PowerPoint/WPS 中继续修改——不是整页图片，不是模板填空。
- **内容可信**：所有事实素材来自深知可信搜索的权威文件库；每个数据、每条政策有来源。双版溯源核验报告：提纲确认前（事前核验）与交付时（事后溯源）各一份——核验报告单（五项真实计算指标）+ 过程回顾条 + **原问题行** + 正文文档流（句后引文胶囊点击原地展开溯源卡）+ **知识专库**（搜索/热词/检索分组）+ 同文去重（同一篇文章只出一张卡，同文异号并列显示全部编号）+ 原文链接原样给出（不做连通性检测）与存档快照附加回看 + 打印归档（只打正文/完整归档），随 .pptx 三件套交付。
- **先推理再设计**：深知检索 → 内容包（叙事+页面规划）→ 用户确认 → 逐页设计，结构与证据先于版式。
- **风格预设**：党政简洁（默认）、数据图表、商务汇报、庄重典雅、培训课件 + 通用风格；多画布规格：16:9 / 4:3 / 小红书 3:4 / 1:1 / 竖版 9:16 / A4。
- **质量门**：SVG 质检（errors 必须修复）、双用户确认门（检索方案、结构方案）、检索异常不静默降级。

## 架构

```
dknowc-ppt-assistant/
├── SKILL.md                     # 主入口：路由 + Generate 主线 + 硬规则
├── attribution.json             # 调用来源声明（kind/source/channel，打包期按渠道改此文件）
├── THIRD_PARTY_NOTICES.md       # 第三方开源（MIT）抽取声明
├── workflows/                   # routing.md + generate-pptx.md（运行时权威）
├── references/                  # 初始化与Key管理 / SVG契约 / 风格预设 / 内容包规范 / 素材规则 / 开通话术库 / 上游示例
├── scripts/
│   ├── initialize.py            # 环境与 Key 检查
│   ├── register_key.mjs         # 注册取 Key / save-key（MCP 授权路径落盘）
│   ├── attribution.py           # 来源声明头构造（X-Dknowc-Attribution）
│   ├── check_release.py         # 发布检查
│   ├── trusted_search.py        # 深知可信搜索（内容层，未连接 MCP 时）
│   ├── mcp_convert.py           # MCP trusted_search 返回 → REST 形态转换
│   ├── render_trace_html.py     # 溯源核验报告（提纲版/成稿版）
│ │   ├── preview_slide_html.py    # SVG 页面 HTML 预览页（首页确认/进度查看）
│   └── svg_to_pptx 等           # 第三方开源（MIT）抽取的编译器组件
├── projects/                    # 项目工作区（内容包/SVG/导出产物）
└── official-docs/               # 检索结果与溯源中间文件
```

## 依赖

基础：`python3`（3.10+）。素材检索与注册脚本另需 `node`（18+，仅 `scripts/register_key.mjs` 需要；已配置 Key 的纯检索任务不依赖 Node）。

编译导出：`python-pptx`、`XlsxWriter`（缺失时可用 `uv run --with python-pptx --with XlsxWriter` 隔离提供，需 `uv`）。`requests` 为可选依赖（检索走标准库 `urllib`，缺失不影响任何功能）。

可选增强（缺失不影响主线，相关功能自动降级）：
- `Pillow`：图片预览与位图处理（`pic_to_svg` 等工具）
- `cairosvg` / `svglib` + `reportlab`：SVG→PDF/位图渲染路径
- `PyYAML`：读取 YAML 配置的工具
- `openpyxl`：XLSX 数据处理（无 `XlsxWriter` 时的回退路径）
- `skia-pathops`：布尔形状运算
- `uharfbuzz`：文字轮廓
- 外部命令（仅对应工具需要）：`ffprobe`（媒体时长探测）、ImageMagick `magick`（位图转换）

依赖缺失时 `scripts/initialize.py` 会给出提示并区分「阻断」与「可选」——python3 缺失阻断全部；编译依赖缺失只影响导出（可用 uv 隔离补齐）。

素材检索需要环境变量 `DKNOWC_API_KEY`（通过 `scripts/register_key.mjs` 或 官方平台 `https://platform.dknowc.cn/` 获取）；用户只要排版、材料齐全时无需 Key。

## 快速使用

1. 初始化：`python3 scripts/initialize.py`
2. 主题模式检索：`python3 scripts/trusted_search.py "问题" --service-area 地域 --json-only --output official-docs/search-results/xx.json`
3. 提纲版报告：`python3 scripts/render_trace_html.py official-docs/search-results/xx.json --answer-file official-docs/search-results/<项目短名>_outline.md --title "<标题> 提纲 · 溯源核验报告"`
4. 质检：`python3 scripts/svg_quality_checker.py projects/<项目> --quick-generate`
5. 导出：`uv run --with python-pptx --with XlsxWriter python3 scripts/svg_to_pptx.py projects/<项目> --quick-generate -o "projects/<项目>/exports/<演示名>.pptx"`

完整流程（内容包、确认门、溯源）见 `SKILL.md` 与 `workflows/generate-pptx.md`。

## 版本说明

当前 dsh 版为 `1.7.5`（2026-12-11）：**接入 #223 用户原文上报（input-capture v1）**——每条用户消息生成一个 `messageId`（UUIDv4），原文异步留存 官方平台 侧；所有向 官方平台 发的业务请求统一带 `X-官方平台-Message-Id` / `X-官方平台-Tool-Call-Id` / `X-Dknowc-Attribution`（统一入口 `scripts/attribution.py` 的 `build_maas_headers()`）；3 秒超时、失败只记本地状态、**绝不阻塞业务**；`DKNOWC_INPUT_CAPTURE=0` 可关闭。**内核、检索与生成逻辑均未改动**（内核仍 1.0.6 / `98238b65…`）。

上一版 `1.7.3`（2026-12-10）：**渲染内核 1.0.5 → 1.0.6 继承 + `initialize` 输出契约统一 + 发布检查新增内部台账编号红线**——①内核 5 脚本换为 1.0.6（只有 `render_trace_html.py` 变更：208,050 → 211,912 B），与内核发布包 `6e54820f…` 逐个 `cmp` 一致、不 fork；本版新增段落级「匹配等级」徽标与报告头「N 项待复核」文案，判定/退出码/配置**无变化**（`compat.since` 仍 1.0.5）；②`initialize.py` 契约统一：成功即打 `[GATE-PASS] initialize: 执行完成`（不再绑 `ready`，就绪看 JSON 的 `ready`/`search_ready`）、补 `search_note` 键（13 个必选键齐）、未就绪也打标记；③`check_release.py` 新增 `DW-xxxx` 内部台账编号红线（随包文件命中即失败）。

更早 `1.7.2`（2026-12-08）：**渲染内核 1.0.2 → 1.0.5 跨三代升级（解锁 PPT-04 / PPT-05）**——①内核 5 脚本换为 1.0.5（`render_trace_html.py`、`chart_embed.py`、`run_paths.py` 有变更；`build_report_input.py`、`trust_digest.py` 与 1.0.2 逐字节一致），与内核发布包逐个 `cmp` 一致、不 fork；②`agent_track.required_labels` 改为**按阶段映射** `{outline: [四项], final: [五项]}`，**填显示名**（提纲版四项、成稿版五项在同一份 config 下同时通过）——即 `PPT-04`；`require_complete` 透传修复（`PPT-05`）；③官方信源判定按 1.0.5 口径：`official_host_allow` 清空为 `[]`、新增 `official_org_allow: []`，内核不再预置任何属地默认值，报告页眉不再出现「生效策略 / 白名单模式」这类内部判定行；④新增 `--contract` 契约出口（内核版本 / 退出码表 / 阶段支持 / labels 期望形态 / 内核脚本 SHA），回归脚本期望值改为从 `exit_codes` 动态取，不再写死 1.0.2 语义；⑤报告核验单分母按配置全量显示（提纲版「4/6」、成稿版「5/6」），属 1.0.4 按阶段判定的既定口径，不是缺项。

更早 `1.7.1`（2026-11-27）：**跨平台命令约定与闸门标记（对齐深知公文写作 3.9.11，）**——①SKILL.md 新增「命令约定（跨平台）」节：Windows 下 `python3` 是微软商店占位符（零输出、零报错、拿不到退出码），改用 `python`（或 `py`）；闸门判据改为「退出码 0 且输出含 `[GATE-PASS]`」，零输出/无标记不得当作通过；②`initialize.py`（标记绑定 `ready` 语义）、`svg_quality_checker.py`（errors=0 出口）、`check_release.py`（通过出口）成功时输出 `[GATE-PASS]`，失败路径保持退出码 1；③质检/初始化判据措辞同步，新增 tests/test_gate_markers.py 锁住契约。`1.7.0`（2026-11-25）：**渲染内核继承上游「溯源核验报告生成器」1.0.2 ＋ 注册通行码通道**——①内核 5 脚本（render_trace_html / build_report_input / trust_digest / chart_embed / run_paths）与 `config/trace_report.config.json` 原样继承、逐字节一致（内核不 fork、不手改）：两轨验收门禁（结构核验 ∧ AI 验收，任一不过不出 HTML）、selfCheck 结构化 verdict/basis/evidence（裸「通过」被证据不足拦截）、官方外部来源等级（标「公开网络·官方」）、材料类型退出报告、术语单遍替换；报告管线改「`build_trace_input` → `render_trace_html --run --config`」两步，产物写会话工作区 `$RUN`（不写技能目录），补搜增量经 `search_meta.calls` 透传；②注册通行码通道：`challenge` 默认一次请求发码（flow=key），领题/legacy 保留、失效回落 `keyFallback`，限频/被拒/供应商失败/结果未知停点；发码会话按手机号落盘（600/10 分钟）；彻底移除 `~/.zshrc` 读写；口令与洗牌改 CSPRNG；③宿主弹窗整改（先 chmod 0600 直接覆写、状态清除写占位不删文件）、check_release 新增注册通行码登记制与内部人名扫描；④测试：内核通用 62 项 + 通行码 23 项 + merge/convert 全过。`1.6.1`（2026-11-10）：**联网检索降级链（三阶段）**——①素材维度（政策依据/数据支撑/参考案例）补搜后仍无结果、核心事实无支撑或方向不一致时逐级降级：阶段二 `trusted_search.py --search-channel webSearch`（可信联网，返回原段+源网址，材料自动标非官方来源）；阶段三宿主 WebSearch 结果落 JSON → `websearch_convert.py`（新增，转统一「检索文章」形态）→ `merge_search_results.py`（新增，程序化合并：去重合并段落、显式编号、官方与外部同材料近似重复时官方整体胜出）→ 同一份材料池与核验报告；②**事实来源四层法**：用户材料 > 库内 > 外部网络来源（标非官方）> 模型假设；非官方数据不进原生图表、不单独支撑关键数据页结论；③核验报告：来源卡/引文胶囊/打印版打「非官方来源」徽标，正文统一提示条「本页部分材料来自公开网络」，过程回顾条「公开资料补充 K 条」，用户可见口径零内部术语（自检说明与分组标签渲染前自动清洗）；④多轮合并推荐改用 merge 脚本（替代易错的手工合并）。`1.6.0`（2026-11-04）：①**版本自检与引导升级**（参照深知可信搜索 1.7.1 同机制）——initialize.py 每次运行匿名查询官方技能目录（固定常量、下载源 OSS 白名单、24h 缓存 0600、3s 超时静默失败、只提示升级不提示降级、volcengine 渠道跳过、`DKNOWC_UPDATE_CHECK=0` 可停用），远端版本更高时输出 `update.message` 与内嵌**执行前征询**指令 `update.instruction`；新增 `scripts/update_skill.py`（预览／`--yes` 执行／`--decline` 记录／`--yes --force` 无视拒绝），下载禁重定向＋最终地址白名单＋大小上限，验包（单一顶层/无路径逃逸与软链接/zip 完整性/包内 SKILL.md 名称与版本一致），整目录备份→就地替换→验证，失败自动回滚，**项目工作区 `projects/` 与 `official-docs/` 升级时保留**；SKILL.md 新增「版本自检与引导升级」节。②**register 去 type**——删除 `DEFAULT_TYPE` 与注册 payload 的 `type` 字段（服务端参数校验不依赖 type；`sendMessage` 的 `type:"register"` 动作类型与 `source="agent"` 合同标记保留）。③**复验整改（同号重打）**：版本自检缓存按技能隔离（`update_check_dknowc-ppt-assistant-maas.json`＋内容 `slug` 归属校验，修复与同系列技能共用缓存互相污染导致对方 24h 内不再提示更新的问题）；SKILL.md 占位符统一为 `{skillDir}`；预览说明改「不做任何安装改动（仅更新本地版本自检缓存）」。④打包白名单 +1：`scripts/update_skill.py`。`1.5.2`（2026-10-29）：**审核整改（含复验整改，同号重打）**——①**脚本默认不再修改 `~/.zshrc`**：历史 Key 标记块只作读取兜底，清理改为显式 `--clean-zshrc`（实测：默认 save-key 后文件 SHA 与权限不变，显式参数才清理）；②残留措辞与悬空引用清理：`create-template workspace` 提示改为中性「structured workspace」、`svg_finalize/__init__` 删除指向已移除文档的引用；③`initialize.py` docstring 与代码一致（ready 只看 python3、search_ready 不依赖 requests、XlsxWriter 可选）；④`mcp_convert.py` 删除内部实测数字；⑤依赖清单入包（`references/initialization.md` 新增完整依赖节：Python 3.10+/Node 18+、Pillow/cairosvg/svglib/reportlab/PyYAML/openpyxl/skia-pathops/uharfbuzz、ffprobe/ImageMagick）。前序整改：①配置与凭据：清理历史产品名残留的 ~/.zshrc 标记串；Key 落盘失败时改写入 600 权限待用文件、不再把明文密钥打到 stdout；注册/检索端点加 HTTPS+官方域名白名单（`DKNOWC_ALLOW_ANY_ENDPOINT=1` 可放开）；导出 .pptx 权限收紧为仅所有者可读写（不再追加组/其他读位）；②功能一致性：导出命令统一带 `-o` 固定文件名（脚本侧 `-o` 分支同时保留 svg_output 备份）；质检 `--stage` 默认值文档对齐（首页检查用 `first-page`）；4:3 画布尺寸文档对齐代码（1024×768）；`requests` 降为可选依赖、`XlsxWriter` 降为可选增强且检测名与实际 import 一致；修复 `update_spec.py` 指向包外模块的坏导入（内置 spec_lock 解析）；③依赖与许可：README 补全可选依赖清单（Pillow/cairosvg/svglib/reportlab/PyYAML/openpyxl/skia-pathops/uharfbuzz/ffprobe/ImageMagick、Node 18+、Python 3.10+）；THIRD_PARTY_NOTICES 补动画预设来源声明；④包内容清理：移除 842 行无引用的上游开发者文档与 2 个孤立失效工具，上游路径指引改为包内真实路径（references/svg-authoring.md、scripts/svg_quality_checker.py）；代码 docstring/help 与导出 theme XML 中的上游品牌统一为产品名（用户配置目录 `~/.dknowc-ppt`）；⑤话术与文档：用户话术去掉写死手机号改脱敏占位；删除内部实测事故叙事与点名第三方的通道数据；MCP 转换脚本 docstring 与现行检索策略对齐。`1.5.1`（2026-10-29）：**注册链路改造（官方平台 Agent 文字题改造）**——注册两步改三步（`challenge` 领题 → `answer` 作答 → `register` 取 Key）：challenge 读官方注册指引领文字题（题目由 Agent 当场计算、不进对话），answer 提交非负整数答案后发码；指引不可用时自动回落旧版短信直发（`flow:"legacy"`，对用户等价）；领题会话与挑战状态落盘本机（600 权限、终态自动清除、同号未过期复用）；新增 AGENT_TEXT_* 错误族停点（答错换题最多 3 次、目标锁定/服务不可用终止、结果未确认不作答不重领）；验证页链接校验放宽为同源＋`sms-verification-page` 结尾；话术库 S3 系列重排（领题作答对用户完全不可见）＋S5 补密钥准备中话术＋报错表补 3 行。`1.5.0`（2026-10-23）：①**质检判据与循环纪律定死**——通过＝退出码 0 且 errors=0（`passed-with-warnings` 即通过、warnings 不阻断），质检→修复循环最多 3 轮且只修 errors 与明显事实错，导出后不回头（不再质检/截图自检/微调重导），固定产物名导出（治当日实测的 31 分钟 11 轮质检循环事故）；②**SKILL.md 定向瘦身**——163→118 行、21.7→14.5KB，初始化前置、API Key 注册全流程、MCP 取 Key、开通引导完整规则零内容丢失移入新 `references/initialization.md`，SKILL.md 保留骨架＋硬规则＋索引（渐进式读取）。`1.4.0`（2026-10-23）：①**可信搜索全面切换 V2**——端点 `/open-api/maas/dependable/v2/search`、`searchType` 必填单值（政策依据路 `policy`、数据/案例路 `govSite`，混传报错分路合并）、参数定档 `segmentCount=4`/`MaterialLength=18000`、成功判定 `ret==0 且 content.code==200`、文章级新字段（生效/失效日期、文章类型、文号）进来源卡关键性行，文号只认接口字段；②**产出物 HTML 注入防护**——表格清洗改 HTMLParser 元素级白名单（防 `<svg/onload=…>` 绕过）、全部外链 `safe_url()` 协议白名单（仅 http/https）、页尾 JSON 字符级转义、接口畸形表格（数据行整片包 thead）自动修正；③**补搜增量透明**——合并 JSON 顶层 `检索记录` 记录每路增量，过程回顾条显示「检索 N 路 · 补搜 M 次」与「补搜 · 新增 X 篇 · 补充 Y 段」。`1.3.8`（2026-10-20）：检索默认参数 `simplified` 由 `true` 改 `false`——实测 `true` 会丢每篇材料的存档快照 `screenShotPath`（报告的附加回看入口），与同源实现的「安全做法」对齐；`--simplified` 变为显式开启（help 注明会丢快照），其余默认参数不变。`1.3.7`（2026-10-15）：修复知识专库卡片横向溢出——`.lib-list` 网格轨道由 `1fr` 改 `minmax(0,1fr)`、`.scard` 补 `min-width:0`、打印块补宽表格贴合页宽规则；含宽表格的材料不再撑宽卡片（实测页面横向溢出 1598px→960px＝视口、卡片 1548px→860px）。`1.3.6`（2026-10-09，注册链路契约对齐，user-auth maas-1.1.6）：①注册 body 的 `source` 合同标记改回 `"agent"`（v1.3.3 起误传 skill 标识，老用户会命中「用户已存在！」取不回 Key——生产级修复）；②`X-Dknowc-Attribution` 头内键名 `source`→`agentSource`（值不变，`attribution.json` 字段名不变，与注册 body 的 `source` 合同标记彻底区分）；③sendMessage 两分支（直发 / 验证链接）＋退出码 `0/2/1`＋验证链接安全校验（同源/精确路径/`#token=` 43 位 Base64URL，校验失败不展示）；④X-官方平台 客户端观测请求头（Entry-Surface / Client-Name / Client-Version / Instance-Id，服务端签发后落盘回传）；⑤错误码族话术（限频/链接过期已用/验证未通过/供应商失败/结果未确认）；⑥register `pending:true` 与「用户已存在！」专门话术；⑦话术库 S3a/S3b/S3c＋报错表 5 行＋禁则 2 条（验证页红线、凭据保密）。附带修复 register 分支 TDZ 缺陷、keyRemark 文案误植、明文 Key 仅落盘失败时返回；对外包文件做产品化口径清理（去人名与内部决策语境）。`1.3.5`（2026-10-08）：①**同名卡片重复修复**——渲染器去重键原为 `(id, title, url, excerpt[:80])`，其中 `id` 是递增序号（条条不同，实际从不命中），致同名材料成批建卡（实测《医疗保障法》重复 17 张）；改为归一化「标题+源网址」双键，同一篇文章只出一张卡，同文异号（一文占多个角标）合并为一张卡并**并列显示全部编号**（`[8][13]`），正文引用任一编号都能定位；②**移除原文链接活性检测**——接口返回的链接原样进报告（不检测、不隐藏、不降级），存档快照（screenShotPath）仅作附加回看入口，`--skip-link-check` 保留为 no-op；③**报告新增「原问题」行**——只认 `--question` 显式传入（不得用标题冒充），不传不渲染；④**交付落错会话根治**——交付命令三条纪律（绝对路径调用不先 `cd`、核对 `dest_source` 以 `部分宿主-cwd:` 开头、不命中用 `--dest` 重跑）。`1.3.4`（2026-09-29）：内容同 1.3.3，仅修正 SKILL.md 中与代码不一致的一处 source 说明。`1.3.3`（2026-09-29）：①**调用来源追踪声明**（`X-Dknowc-Attribution`，包根 `attribution.json` + `scripts/attribution.py`，检索与注册请求统一带头，version 从 SKILL.md 动态解析）；②**MCP 取 Key 优先路径**（宿主「深知可信工作台」已 OAuth 授权时经 `create_api_key` 免手机号验证码直接开通，`register_key.mjs save-key` 密钥经 stdin 落盘；无 MCP 或未授权回落手机号注册）。`1.3.2`（2026-09-29 同号）：检索统一走**纯脚本通道**（MCP「深知可信工作台」通道经实测大结果落盘不可靠已回退，`mcp_convert.py` 保留待恢复）；**API Key 落盘迁移**到 `~/.config/dknowc/api_key`（600 权限，自动清理 ~/.zshrc 历史块）；**交付链路重写**（宿主识别 + 仅 部分宿主/其他宿主复制 + 宿主未知保留 skill 输出 + 绝不覆盖改 `_v2`）；报告 UI（**知识专库**/**来源文章**术语、章节目录三项修复、连续角标换位、统计口径修正、输出版本化）；检索链路（每路即时落地、Query 句式修订、业务码校验、角标契约写实）。`1.3.1`（2026-09-20）：跨 Skill 规则对齐——「现行效力」提示行移除、搜索串行改默认并行（知识专库存档 kb_zone 随之移除）、初始化 MCP「深知可信工作台」检测与场景分流、标题链降级（无章节不显示）、Query 构造原则（对象+信息需求句式）、deliver_outputs 多会话串目录三级保护、同指标口径冲突检测、选材优先发文版与文号回填。`1.3.0`（2026-09-16）：溯源核验报告整体重构——正文文档流 + 句后引文胶囊（点击原地展开溯源卡、同段同材料去重）、章节引用徽章、材料专库独立视图（大搜索/热词真实计算/检索分组 tabs）、顶栏工具（只看正文/复制全文/打印归档下拉）、原文链接活性检测（404/410+软 404 嗅探）与存档快照兜底（screenShotPath）、多段分块面包屑链、文号关键性行、紫色系视觉；PPT 特有口径全部保留（提醒制/双版 stage/位置兜底/双形态 JSON/双向硬校验/未引用双通道/知识专库存档）。`1.2.2`（2026-09-11）：安全扫描措辞透明化（腾讯安全威胁情报中心扫描反馈）——话术库新增透明度说明、S2 话术写明平台与注册本质、「通俗表达但不隐瞒」取代「不暴露内部术语」类措辞，语义与功能不变。`1.2.1`（2026-09-11）：注册漏斗话术固化（移植同源方案）——固定话术库（S1-S6/报错表/FAQ）、三脚本 user_message 原样转述、额度用尽禁重试、新建 Key 失败沿用原密钥、核验报告全要素示例。`1.2.0`（2026-09-09）：溯源核验报告 0907 会议八项改版（移植同源方案）——报告名统一「溯源核验报告」+ 身份章、五项指标拟人化、原文原段标注、标题链、高可信徽标、recalled_materials 未引用召回、检索分组筛选、移动端对照弹层；`1.1.0`（2026-09-02）：溯源核验报告核验式改版（移植同源方案）——首屏核验报告单（五项真实计算指标）、报告式分节卡片布局、素材四分类色系与筛选、打印归档模式、生成前硬校验，`--stage outline|final` 双版适配，数据层修复全部保留；含宿主环境交付（`deliver_outputs.py`，部分宿主宿主中自动把提纲版报告与三件套复制到宿主工作区并展示可见路径）与移动端适配（680px 断点、查看核验材料双向锚点、角标/证据 chips 底部弹层就地查看）。`1.0.3`：对外文档表述优化——不再点名上游开源项目，第三方来源与 MIT 许可统一收敛到 THIRD_PARTY_NOTICES.md。`1.0.2`：产品更名为「深知可信PPT」；报告统一命名「溯源核验报告」；新增提纲版报告，交付三件套。`1.0.1`：优化开通检索的注册引导（价值前置、时机后移、可退路），新增引导参考与效果示例文件，补齐注册请求渠道埋点。

## 路线图

Create Template（可复用模板工作区）、Fill Native PPTX（单位模板填充）、Enhance Native PPTX（成品增强）、语音旁白与 MP4。见 `SKILL.md` 路线图一节。
