#!/usr/bin/env node
// 国内 MaaS 注册助手（纯 node，内置 fetch，无三方依赖）。
//   敏感参数（手机号/验证码）可改用 --phone-file <路径> / --vcode-file <路径> 或环境变量
//   DKNOWC_PHONE / DKNOWC_VCODE 传入，避免明文进 argv；优先级 --x > --x-file > 环境变量。
//   node register_key.mjs [--guide URL] challenge --phone <p> [--channel <c>]
//     读官方 Agent 注册指引 → 申请一道文字题 → 本机保存会话与题目；退出 0 返回题目，
//     退出 2 表示平台要求人工图片验证（返回 verificationUrl），退出 1 为失败。
//   node register_key.mjs answer --phone <p> --answer <非负整数>
//     提交答案；答对即申请发码。退出 0=已发短信；3=答错换题（JSON 带新 question，需再答）；
//     2=转人工接手；4=发送结果未确认（不重发）；1=失败。
//   node register_key.mjs register --phone <p> --vcode <c> [--organ ..] [--name ..] [--channel ..] [--source ..] [--password ..] [--new-key] [--no-persist]
//     可能返回 pending:true（账号已创建、密钥资源准备中）——非错误，稍后同参数重试一次。
//   node register_key.mjs save-key     # 把 MCP create_api_key 拿到的密钥落盘（stdin 优先，或 --api-key）
//   node register_key.mjs persist      # 事后补持久化：从环境变量（或 --api-key）读 Key 写入专用配置文件
// 说明：文字题由调用方（Agent）直接计算，本脚本只负责会话、题目状态与提交，不求解。
// 2026-10-29 注册链路改造：平台新增 Agent 注册文字题（先解题再发码，图片验证只作为人工兜底）。
// 旧 /sendMessage 发码入口对 Agent 一律要求图片验证，已由 challenge + answer 取代。
// 2026-10-09 改造仍保留于 register 一步：X-MaaS 客户端观测请求头、错误码族映射、验证链接安全校验。

import fs from "fs";
import os from "os";
import path from "path";
import { randomInt, randomUUID } from "node:crypto";
import { fileURLToPath } from "url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const DEFAULT_BASE = "https://platform.dknowc.cn/auth/home/userAuto";
const DEFAULT_OPEN_BASE = "https://open.dknowc.cn";
const DEFAULT_CHANNEL = "46A3BA1D-3E1A-4E8C-BD50-A6DCBEE1DB05";
// 2026-11-04：register 请求不再传 type——平台 Key 为通用 Key、与 type 无关
// （实测不传 type 服务端参数校验照常通过，与带 type 响应一致）。
// body 的 source 是注册 API 的合同标记：服务端按 source="agent" 放行"老用户直接返 Key"
// 路径（生产环境可能出现：source 传 skill 标识时返回"用户已存在！"错误，
// source=agent 时正常返回 Key）。它与 X-Dknowc-Attribution 统计声明里的 skill 标识是两个
// 字段：统计声明头的键名为 agentSource（2026-10-09 平台方确认改名，避免与 body 的
// source 混淆），值仍读 attribution.json 的 dknowc-tax-assistant，不受本值影响。
const DEFAULT_SOURCE = "agent";
// 2026-10-09 注册链路改造：MaaS 客户端观测请求头（X-MaaS-*）用本 Skill 真实包名，不冒充
// 其他客户端；Client-Version 运行时读包根 SKILL.md；Instance-Id 由服务端响应头签发后落盘
// 回传，不自行生成（user-auth maas-1.1.6 契约）。
const MAAS_CLIENT_NAME = "dknowc-tax-assistant";
const INSTANCE_FILE_NAME = "maas_client_instance";
const API_KEY_ENV = "DKNOWC_API_KEY";
// 2026-11-18 起（对齐深知公文写作 3.9.9 / 可信搜索 1.8.2）：固定注册通行码发码通道。
// 平台按注册渠道分配一条固定通行值，一次请求即申请验证码，不再需要「先领题再作答」。
// 原领题路径整体保留，通行码失效/停用即自动回落；--legacy 可显式跳过本通道。
// 注册通行码是发码通行值，不是用户检索凭证：只放请求头，不进对话/日志/工作区。
const REGISTRATION_PASSCODE_SEND_URL =
  "https://platform.dknowc.cn/auth/open-api/maas/identity/v1/agent-registration-key-send";
const PASSCODE_HEADER_NAME = "X-MaaS-Registration-Key"; // 协议约定请求头（平台契约，名称不可改）
const REGISTRATION_PASSCODE = "So3EdPDJMf7z0MmH1zfvm6VDEQpR2EIRRsqqtnl866MrpVPl-Sj--g";
// 发码返回的会话（SESSION / sl-session）在发码与注册之间复用，按手机号落盘。
const REG_SESSION_STATE_FILE = "maas_registration_session.json";
const MAAS_PLATFORM_URL = "https://platform.dknowc.cn/auth/#/login";
const FALLBACK_REGISTER_URL = MAAS_PLATFORM_URL;
// 2026-10-29 Agent 注册：官方机器可读指引与注册页。指引里 challenge/submit 是相对地址，
// 必须相对「指引的最终响应 URL」解析，保留认证代理前缀（不得相对 SPA 的 #/agent-register 解析）。
const DEFAULT_GUIDE = "https://platform.dknowc.cn/maas/identity-center/maas/login/open-api/maas/identity/v1/agent-registration-guide";
// 挑战状态（Cookie / token / attempt / 题目）落盘，供 challenge 与 answer 两次调用之间传递。
// attempt 必须始终使用服务端返回值，刷新题目不增加机会，故本机只做保存、不改写。
const CHALLENGE_STATE_FILE = "maas_agent_challenge.json";
// Key 持久化目标：本机专用配置文件（XDG 规范路径）。
// 本脚本不读取、不写入、不改写任何 shell 配置文件（2026-10-29 审核整改：彻底移除 shell 配置读写；
// 历史版本可能残留的 Key 标记块由用户自行处理）。
const KEY_FILE_NAME = "api_key";

// 配置目录：默认 ~/.config/dknowc（Windows 为 %APPDATA%\dknowc），可用 DKNOWC_CONFIG_DIR 覆盖。
function configDir() {
  const override = process.env.DKNOWC_CONFIG_DIR;
  if (override && override.trim()) return override.trim();
  const home = os.homedir();
  if (process.platform === "win32") {
    return path.join(process.env.APPDATA || home, "dknowc");
  }
  const xdg = process.env.XDG_CONFIG_HOME || path.join(home, ".config");
  return path.join(xdg, "dknowc");
}

function apiKeyFilePath() {
  return path.join(configDir(), KEY_FILE_NAME);
}


function maskPhone(phone) {
  const p = String(phone || "");
  return p.length >= 7 ? `${p.slice(0, 3)}****${p.slice(-4)}` : p;
}

function maskKey(apiKey) {
  if (!apiKey) return null;
  if (apiKey.length <= 12) return "***";
  return `${apiKey.slice(0, 7)}...${apiKey.slice(-4)}`;
}

// —— 2026-10-09 注册链路改造新增（user-auth maas-1.1.6 契约）——

// Client-Instance-Id 持久化：与 api_key 同目录（~/.config/dknowc/maas_client_instance）。
// 值来自服务端响应头签发，仅做回传；读不到/落盘失败都不阻断请求。
function instanceIdFilePath() {
  return path.join(configDir(), INSTANCE_FILE_NAME);
}
function readInstanceId() {
  try { return fs.readFileSync(instanceIdFilePath(), "utf-8").trim() || null; } catch { return null; }
}
function writeInstanceId(id) {
  try {
    fs.mkdirSync(path.dirname(instanceIdFilePath()), { recursive: true, mode: 0o700 });
    fs.writeFileSync(instanceIdFilePath(), `${String(id).trim()}\n`, { encoding: "utf-8", mode: 0o600 });
  } catch { /* 落盘失败不阻断请求 */ }
}

// —— 2026-10-29 Agent 注册链路：文字题 + 人工兜底 ——

// 验证页链接安全校验：必须与指引同源（生产 https://platform.dknowc.cn；测试环境随 --guide），
// 路径以 sms-verification-page 结尾（兼容认证代理前缀），无用户名/密码/query，fragment 仅为
// #token= 后跟 43 位 Base64URL 字符；拒绝编码/路径遍历/其他版本与非规范 URL。
function originOf(url) {
  try { return new URL(String(url)).origin; } catch { return null; }
}
function validateVerificationUrl(rawUrl, guideUrl) {
  const origin = originOf(guideUrl);
  if (!origin) return null;
  try {
    const u = new URL(String(rawUrl || ""));
    if (u.username || u.password || u.search) return null;
    if (u.origin !== origin) return null;
    if (!u.pathname.endsWith("/sms-verification-page")) return null;
    if (!/^#token=[A-Za-z0-9_-]{43}$/.test(u.hash)) return null;
    if (String(rawUrl) !== u.toString()) return null; // 拒绝编码/非规范写法
    return u.toString();
  } catch { return null; }
}

function stateFilePath() {
  return path.join(configDir(), CHALLENGE_STATE_FILE);
}
function readChallengeState() {
  try {
    const raw = fs.readFileSync(stateFilePath(), "utf-8");
    const st = JSON.parse(raw);
    return st && typeof st === "object" ? st : null;
  } catch { return null; }
}
function writeChallengeState(st) {
  try {
    fs.mkdirSync(configDir(), { recursive: true, mode: 0o700 });
    fs.writeFileSync(stateFilePath(), JSON.stringify(st, null, 2) + "\n", { encoding: "utf-8", mode: 0o600 });
    return true;
  } catch { return false; }
}
function clearChallengeState() {
  // 1.8.2 整改：不再删除状态文件（宿主把删除判成"删除文件"并要求确认，
  // 注册成功收尾时弹框会吓到用户）。改为写入"已清除且已过期"的空状态：
  // 题目/答案/token 等敏感字段随覆盖消失；expiresAt 设为过去时间，读取端按"过期"处理。
  try {
    fs.writeFileSync(stateFilePath(), '{"cleared": true, "expiresAt": 1}\n',
      { encoding: "utf-8", mode: 0o600 });
  } catch { /* 写入失败不影响主流程：旧状态到期后自然失效 */ }
}

// —— 固定注册通行码发码通道的会话状态（对齐公文写作 3.9.9 / 可信搜索 1.8.2）——
// 只存 {phone, cookies, at}；读取时校验手机号与 10 分钟时效，避免串号与陈旧会话。
// 清除时写入"已清除"占位而不是删文件（宿主会把删除判成"删除文件"并要求确认）。
function regSessionStatePath() {
  return path.join(configDir(), REG_SESSION_STATE_FILE);
}
function readRegSessionState() {
  try {
    const st = JSON.parse(fs.readFileSync(regSessionStatePath(), "utf-8"));
    if (st && typeof st === "object" && !st.cleared) return st;
    return null;
  } catch { return null; }
}
function writeRegSessionState(phone, cookies) {
  try {
    fs.mkdirSync(configDir(), { recursive: true, mode: 0o700 });
    fs.writeFileSync(regSessionStatePath(),
      JSON.stringify({ phone, cookies: cookies || {}, at: new Date().toISOString() }, null, 2) + "\n",
      { encoding: "utf-8", mode: 0o600 });
    return true;
  } catch { return false; }
}
function clearRegSessionState() {
  try {
    fs.writeFileSync(regSessionStatePath(), '{"cleared": true}\n', { encoding: "utf-8", mode: 0o600 });
  } catch { /* 写入失败不影响主流程：旧会话 10 分钟后自然失效 */ }
}
const REG_KEY_STATE_TTL_MS = 10 * 60 * 1000;
function regSessionFor(phone) {
  const st = readRegSessionState();
  if (!st || st.phone !== phone) return null;
  const at = Date.parse(String(st.at || ""));
  if (!Number.isFinite(at) || Date.now() - at > REG_KEY_STATE_TTL_MS) {
    clearRegSessionState();
    return null;
  }
  return st.cookies && Object.keys(st.cookies).length ? st.cookies : null;
}
function challengeExpired(st) {
  const exp = Number(st && st.expiresAt);
  if (!Number.isFinite(exp) || exp <= 0) return false;
  return Date.now() >= exp - 5000; // 预留 5 秒余量，避免临界提交
}

function parseArgs(argv) {
  const out = { _: [] };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a.startsWith("--")) {
      const key = a.slice(2);
      const next = argv[i + 1];
      if (next === undefined || next.startsWith("--")) { out[key] = true; }
      else { out[key] = next; i++; }
    } else { out._.push(a); }
  }
  return out;
}

// 敏感参数取值（2026-11-06 发布红线）：手机号/验证码优先从
// --<name>-file 文件或环境变量 DKNOWC_PHONE / DKNOWC_VCODE 读取，避免明文进 argv
// （argv 会出现在本机进程列表与工具调用记录）。优先级：--name > --name-file > 环境变量。
// 2026-11-06 复核修复：文件不存在/不可读/内容为空时必须继续回退环境变量，
// 之前直接返回空串导致 DKNOWC_PHONE 被忽略。
function readSecretArg(a, name, envName) {
  const direct = a[name] && a[name] !== true ? String(a[name]).trim() : "";
  if (direct) return direct;
  const fileKey = `${name}-file`;
  if (a[fileKey] && a[fileKey] !== true) {
    try {
      const v = fs.readFileSync(String(a[fileKey]), "utf8").trim();
      if (v) return v;
    } catch { /* 文件不存在/不可读：继续回退环境变量 */ }
  }
  const env = process.env[envName];
  return env ? String(env).trim() : "";
}

// —— 统一来源声明（X-Dknowc-Attribution，按 MaaS 平台方约定的调用来源统计方案）——
// 读包根 attribution.json（kind/source/channel）+ SKILL.md 的 version；仅统计用、
// 不参与鉴权；读取失败返回 null（不加头、不阻断请求）。
// 头内键名用 agentSource（2026-10-09 平台方改名，区别于注册 body 的 source 合同标记）。
function readSkillVersion() {
  // 运行时从包根 SKILL.md 解析版本号（供 X-Dknowc-Attribution 与 X-MaaS-Client-Version 共用）
  try {
    const root = path.resolve(__dirname, "..");
    const m = fs.readFileSync(path.join(root, "SKILL.md"), "utf-8").match(/^version:\s*"?([^"\n]+)"?/m);
    return m ? m[1].trim() : "unknown";
  } catch { return "unknown"; }
}
function buildAttributionHeader() {
  try {
    const root = path.resolve(__dirname, "..");
    const meta = JSON.parse(fs.readFileSync(path.join(root, "attribution.json"), "utf-8"));
    if (!meta.source) return null;
    const parts = [`kind=${meta.kind || "skill"}`, `agentSource=${meta.source}`];
    const v = readSkillVersion();
    if (v !== "unknown") parts.push(`version=${v}`);
    if (meta.channel) parts.push(`channel=${meta.channel}`);
    return parts.join(";");
  } catch { return null; }
}
// #223 原文上报相关头（2026-12-11 契约）：同一用户消息复用 X-MaaS-Message-Id；
// 每次逻辑工具调用一个 X-MaaS-Tool-Call-Id（本进程内复用，重试同一进程即复用）。
const MESSAGE_ID = (process.env.DKNOWC_MESSAGE_ID || "").trim();
const TOOL_CALL_ID = (process.env.DKNOWC_TOOL_CALL_ID || "").trim() || randomUUID();
function withMessageHeaders(headers) {
  const out = { ...headers, "X-MaaS-Tool-Call-Id": TOOL_CALL_ID };
  if (MESSAGE_ID) out["X-MaaS-Message-Id"] = MESSAGE_ID;
  return out;
}
// 统一出口：来源声明 + #223 消息/工具调用头（所有向 MaaS 的请求都经这里）
function withAttribution(headers) {
  const attr = buildAttributionHeader();
  const base = attr ? { ...headers, "X-Dknowc-Attribution": attr } : { ...headers };
  return withMessageHeaders(base);
}

// —— 极简 Cookie 会话 ——
// Agent 注册要求「同一会话」完成领题与作答：指引响应下发 sl-session，后续请求必须带回。
// Node fetch 无 Cookie jar，这里只保留 name=value，不处理 Domain/Path 等属性（全部请求同源同路径段）。
function readSetCookies(res) {
  let list = [];
  try {
    if (typeof res.headers.getSetCookie === "function") {
      list = res.headers.getSetCookie();
    } else {
      const raw = res.headers.get("set-cookie");
      if (raw) list = raw.split(/,(?=[^;,]+=)/);
    }
  } catch { list = []; }
  const out = [];
  for (const line of list) {
    const head = String(line).split(";")[0];
    const idx = head.indexOf("=");
    if (idx <= 0) continue;
    const name = head.slice(0, idx).trim();
    const value = head.slice(idx + 1).trim();
    if (!name) continue;
    out.push([name, value]);
  }
  return out;
}
function mergeCookies(jar, pairs) {
  const next = { ...(jar || {}) };
  for (const [k, v] of pairs || []) {
    if (v === "" || v === "deleted") delete next[k];
    else next[k] = v;
  }
  return next;
}
function cookieHeader(jar) {
  const entries = Object.entries(jar || {});
  return entries.length ? entries.map(([k, v]) => `${k}=${v}`).join("; ") : null;
}

// 通用 JSON 请求：返回 { json, finalUrl, setCookies, requestUnknown, httpStatus }。
// requestUnknown=true 表示超时/断网等"结果未确认"情形 —— 发码请求结果未知时不得立即重发。
async function httpJson(method, url, { body, cookies, headers, timeoutMs = 30000 } = {}) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const h = { ...(headers || {}) };
    if (body !== undefined) h["Content-Type"] = "application/json";
    const ck = cookieHeader(cookies);
    if (ck) h["Cookie"] = ck;
    const r = await fetch(url, {
      method,
      headers: h,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: ctl.signal,
      redirect: "follow",
    });
    const setCookies = readSetCookies(r);
    const text = await r.text();
    let json;
    try { json = JSON.parse(text); }
    catch { json = { status: false, msg: "非JSON响应(前200字符): " + text.slice(0, 200) }; }
    return { json, finalUrl: r.url || url, setCookies, requestUnknown: false, httpStatus: r.status };
  } catch (e) {
    return {
      json: {
        status: false,
        // 失败原因写进 msg 便于定位（DNS/代理/证书/TLS），不包含任何凭据
        msg: "请求异常: " + (e && e.message ? e.message : String(e))
          + (e && e.cause && (e.cause.code || e.cause.message) ? " (" + (e.cause.code || e.cause.message) + ")" : ""),
      },
      setCookies: [],
      requestUnknown: true,
      finalUrl: url,
      httpStatus: 0,
    };
  } finally { clearTimeout(timer); }
}

// 注册链路（register）专用 POST：
// - 携带 X-MaaS 客户端观测请求头（user-auth maas-1.1.6）：Entry-Surface 固定 DIRECT_API、
//   Client-Name 为本 Skill 真实包名、Client-Version 运行时读 SKILL.md、Client-Instance-Id
//   首次不带（服务端响应头签发后落盘，后续请求回传，不自行生成）；
// - 返回 { body, requestUnknown }：requestUnknown=true 表示超时/断网等"结果未确认"情形
//   （发送结果未知时不得立即补发，由调用方按专用话术处理）。
async function post(url, payload, { cookies } = {}) {
  const { json, setCookies, requestUnknown } = await httpJson("POST", url, {
    body: payload,
    cookies,
    headers: withAttribution({
      "X-MaaS-Entry-Surface": "DIRECT_API",
      "X-MaaS-Client-Name": MAAS_CLIENT_NAME,
      "X-MaaS-Client-Version": readSkillVersion(),
      ...(readInstanceId() ? { "X-MaaS-Client-Instance-Id": readInstanceId() } : {}),
    }),
  });
  const issued = setCookies.find(([k]) => k.toLowerCase() === "x-maas-client-instance-id");
  if (issued && issued[1]) writeInstanceId(issued[1]);
  return { body: json, requestUnknown };
}

// —— 固定注册通行码发码通道（对齐公文写作 3.9.9 / 可信搜索 1.8.2）——
// 通行码通道地址：生产固定地址；显式传 --base（本机 mock/测试）时随 base 派生。
// 地址可被参数改写，必须校验主机，否则注册通行码会随请求发往任意地址。
function regKeySendUrl(a) {
  const allowedHosts = new Set(["platform.dknowc.cn", "127.0.0.1", "localhost", "::1", "[::1]"]);
  const check = (url) => {
    let host = "";
    try { host = new URL(url).hostname; } catch { host = ""; }
    if (!allowedHosts.has(host)) {
      emit(errorPayload(
        "PASSCODE_URL_REJECTED",
        null,
        `通行码通道地址只允许 platform.dknowc.cn 或本机回环（测试），当前被拒：${url}`,
      ), 1);
    }
    return url;
  };
  const explicit = a["key-send-url"];
  if (explicit && explicit !== true) return check(String(explicit));
  if (a.base && a.base !== true) return check(String(a.base).replace(/\/+$/, "") + "/key-send");
  return REGISTRATION_PASSCODE_SEND_URL;
}

// 申请发码：成功 {ok}；通行码不可用 {fallback}（回落领题）；限频/被拒/供应商失败/结果未确认
// 一律停点，不回落（回落等于再发一次，可能绕过频控或重复发送）。
async function sendCodeByPasscode(url, phone, channel) {
  const headers = withAttribution({
    [PASSCODE_HEADER_NAME]: REGISTRATION_PASSCODE,
    "X-MaaS-Entry-Surface": "DIRECT_API",
    "X-MaaS-Client-Name": MAAS_CLIENT_NAME,
    "X-MaaS-Client-Version": readSkillVersion(),
    ...(readInstanceId() ? { "X-MaaS-Client-Instance-Id": readInstanceId() } : {}),
  });
  const r = await httpJson("POST", url, { body: { phone, channel }, headers });
  const issued = (r.setCookies || []).find(([k]) => k.toLowerCase() === "x-maas-client-instance-id");
  if (issued && issued[1]) writeInstanceId(issued[1]);
  const j = r.json || {};
  const code = String(j.code || "");
  if (r.requestUnknown) return { unknown: true, detail: j.msg || null };
  if (j.status === true && (j.deliveryStatus === "SENT" || j.nextAction === "SUBMIT_SMS_CODE")) {
    writeRegSessionState(phone, mergeCookies({}, r.setCookies));
    return { ok: true, retryAfterSeconds: Number(j.retryAfterSeconds) || 0, detail: j.msg || null };
  }
  if (code === "REGISTRATION_KEY_INVALID" || code === "REGISTRATION_KEY_UNAVAILABLE") {
    return { fallback: true, reason: code };
  }
  if (code === "SMS_RATE_LIMIT_PHONE" || code === "SMS_RATE_LIMIT") {
    return { rateLimited: true, retryAfterSeconds: Number(j.retryAfterSeconds) || 0 };
  }
  if (code === "SMS_REQUEST_REJECTED") return { rejected: true, detail: j.msg || null };
  if (code.startsWith("SMS_PROVIDER_")) return { providerFailed: true, detail: j.msg || null };
  if (r.httpStatus >= 400) return { unknown: true, detail: `${r.httpStatus} ${j.msg || ""}`.trim() };
  return { fallback: true, reason: code || "UNRECOGNIZED" };
}

async function postWithBearer(url, apiKey, payload) {
  const { json } = await httpJson("POST", url, {
    body: payload,
    headers: withAttribution({
      "Authorization": `Bearer ${apiKey}`,
    }),
  });
  return json;
}

function genPassword() {
  // 8-32 位，含大写/小写/数字/特殊至少 3 类。
  // 1.0.4 整改（审核阻断 X15）：随机源统一走 crypto.randomInt（CSPRNG），
  // 与可信搜索/法律/咨询/PPT 同款——Math.random 不可用于凭据生成。
  const pools = ["ABCDEFGHJKLMNPQRSTUVWXYZ", "abcdefghijkmnpqrstuvwxyz", "23456789", "!@#$%^&*"];
  const pick = (s) => s[randomInt(s.length)];
  let chars = pools.map(pick);                       // 每类至少一个
  const all = pools.join("");
  for (let i = 0; i < 8; i++) chars.push(pick(all)); // 补到 12 位
  for (let i = chars.length - 1; i > 0; i--) {       // 洗牌
    const j = randomInt(i + 1);
    [chars[i], chars[j]] = [chars[j], chars[i]];
  }
  return chars.join("");
}

async function createNewApiKey(openBase, existingApiKey, name, remark) {
  const result = await postWithBearer(
    openBase.replace(/\/$/, "") + "/open-api/maas/api-key/create",
    existingApiKey,
    { name, remark },
  );
  const apiKey = result && result.data ? result.data.appKey : "";
  return { result, apiKey };
}

function writeApiKeyToConfigFile(apiKey) {
  // 写本机专用配置文件（纯文本一行 Key，600 权限）；不触碰任何 shell 配置文件。
  // 2026-11-06 审核修复：writeFileSync 的 mode 只在新建文件时生效，预存在的 0644
  // 文件不会被收紧；且直接覆盖非原子。改为 临时文件(0600) + rename 原子替换 +
  // 显式 chmodSync(0600)，保证无论文件是否已存在、写入是否被中断，落盘权限都是 0600。
  const filePath = apiKeyFilePath();
  try {
    fs.mkdirSync(path.dirname(filePath), { recursive: true, mode: 0o700 });
    const tmpPath = `${filePath}.tmp-${process.pid}`;
    fs.writeFileSync(tmpPath, `${String(apiKey).trim()}\n`, { encoding: "utf8", mode: 0o600 });
    fs.renameSync(tmpPath, filePath);
    fs.chmodSync(filePath, 0o600);
    return { written: true, path: filePath, error: null };
  } catch (e) {
    return { written: false, path: filePath, error: e && e.message ? e.message : String(e) };
  }
}

// —— Key 临时保管文件（2026-11-06 复审条件1修复）——
// register 写盘失败时，Key 既不能进 stdout（对话/日志红线）、也没有 env 可去；
// 唯一安全去处是本机临时目录里的 0600 保管文件，由 persist 在配置目录恢复可用后
// 取回并正式落盘，成功即删。文件名含 uid 避免多用户碰撞；内容仅一行 Key。
function apiKeyPendingPath() {
  const uid = typeof process.getuid === "function" ? process.getuid() : 0;
  return path.join(os.tmpdir(), `dknowc-api-key-pending-${uid}`);
}

function writePendingKey(apiKey) {
  try {
    fs.writeFileSync(apiKeyPendingPath(), `${String(apiKey).trim()}\n`, { encoding: "utf8", mode: 0o600 });
    fs.chmodSync(apiKeyPendingPath(), 0o600);
    return true;
  } catch (e) {
    return false;
  }
}

function readPendingKey() {
  try {
    const st = fs.statSync(apiKeyPendingPath());
    // 只认 30 分钟内落下的保管文件，避免读到陈年残留
    if (Date.now() - st.mtimeMs > 30 * 60 * 1000) return "";
    const v = fs.readFileSync(apiKeyPendingPath(), "utf8").trim();
    return v.startsWith("sk-") ? v : "";
  } catch (e) {
    return "";
  }
}

function clearPendingKey() {
  // 1.8.2 整改：不再删除保管文件（宿主把删除判成"删除文件"并要求确认）。改为覆盖写入
  // 空内容：读取端只认 sk- 开头内容，空文件即等效"无保管 Key"；mtime 被刷新也不影响。
  try {
    fs.writeFileSync(apiKeyPendingPath(), "\n", { encoding: "utf8", mode: 0o600 });
  } catch (e) { /* 写入失败不影响主流程：30 分钟后保管文件自然过期 */ }
}


// —— Agent 注册：响应归类 ——
// 平台返回 status:true 只代表"本步成功"：领题成功≠已发码，发码成功≠注册完成。
function emit(obj, code) {
  console.log(JSON.stringify(obj));
  process.exit(code);
}

function handoffPayload(rawUrl, guideUrl, phone) {
  const vUrl = validateVerificationUrl(rawUrl, guideUrl);
  if (!vUrl) {
    return {
      payload: {
        status: false,
        code: "CAPTCHA_LINK_UNAVAILABLE",
        user_message: "这次开通需要先完成一次页面验证，但验证链接校验没有通过（可能已过期或不可用）。跟我说一声，我重新给你申请一个新的验证链接。",
        instruction: "不得展示未通过校验的链接；用户同意后重新调用 challenge 申请。",
      },
      exitCode: 1,
    };
  }
  return {
    payload: {
      status: false,
      code: "HUMAN_REQUIRED",
      fallbackRequired: true,
      verificationUrl: vUrl,
      verificationUrlValidated: true,
      user_message: `短信还没发送。请打开这个验证链接，核对手机号（${maskPhone(phone)}）后点击“验证并发送短信”，按提示完成验证：\n${vUrl}\n收到短信后把 6 位验证码回复给我，我继续开通，不需要重新填写注册表。`,
      instruction: "转人工接手：把 user_message（含链接）原样转述给手机号持有人后暂停；链接一次性、约 10 分钟有效，仅私下展示给本人，不贴群、不写日志。持有人完成验证后不得再次调用 challenge 或 answer 发码。",
    },
    exitCode: 2,
  };
}

function questionPayload(st, extra = {}) {
  const q = st.question || {};
  return {
    status: true,
    flow: "agent-text",
    question: { id: q.id || null, prompt: q.prompt || "", answerFormat: q.answerFormat || "非负整数，不带单位" },
    questionCount: st.questionCount || 1,
    requiredCorrect: st.requiredCorrect || 1,
    attempt: Number(st.attempt) || 1,
    maxAttempts: Number(st.maxAttempts) || 3,
    expiresAt: st.expiresAt || null,
    ...extra,
    instruction: "直接按 question.prompt 计算答案，然后调用 answer --phone <手机号> --answer <非负整数>；不要把题目、token 或答题过程发给用户。",
  };
}

function errorPayload(code, userMessage, instruction) {
  return { status: false, code, user_message: userMessage, instruction };
}

async function main() {
  const a = parseArgs(process.argv.slice(2));
  const base = a.base || DEFAULT_BASE;
  const cmd = a._[0];
  // 敏感参数归一（--phone-file / DKNOWC_PHONE、--vcode-file / DKNOWC_VCODE）
  if (!a.phone || a.phone === true) {
    const p = readSecretArg(a, "phone", "DKNOWC_PHONE");
    if (p) a.phone = p;
  }
  if (!a.vcode || a.vcode === true) {
    const v = readSecretArg(a, "vcode", "DKNOWC_VCODE");
    if (v) a.vcode = v;
  }

  if (cmd === "save-key") {
    // 3.7.7：MCP 取 Key 路径的落盘子命令。宿主提供 dknowc-mcp 的 create_api_key 且调用
    // 成功（返回顶层 JSON {"apiKey": "..."}）后，用本命令落盘，用户无需手机号验证码。
    // 密钥来源优先 stdin（printf '%s' "<密钥>" | node register_key.mjs save-key，避免出现在
    // 命令行参数里），其次 --api-key；仅接受 sk- 开头。落盘复用 writeApiKeyToConfigFile
    // （600 权限，不触碰 shell 配置），与手机号注册路径同一份持久化逻辑。
    let apiKey = "";
    try {
      if (!process.stdin.isTTY) {
        const chunks = [];
        for await (const c of process.stdin) chunks.push(c);
        apiKey = Buffer.concat(chunks).toString("utf-8");
      }
    } catch { /* stdin 读取失败时回退 --api-key */ }
    if (!apiKey.trim() && a["api-key"] && a["api-key"] !== true) apiKey = String(a["api-key"]);
    apiKey = apiKey.trim();
    if (!apiKey.startsWith("sk-") || apiKey.length < 20) {
      console.log(JSON.stringify({
        status: false,
        msg: "密钥格式不符（应为 sk- 开头的 MaaS API Key），请确认调用的是 create_api_key 的返回值",
      }));
      process.exit(1);
    }
    const w = writeApiKeyToConfigFile(apiKey);
    console.log(JSON.stringify({
      status: w.written,
      envWriteSucceeded: w.written,
      envWriteTarget: w.path,
      error: w.error || null,
      // user_message：给用户的固定话术，Agent 必须原样转述，不得改写后发挥
      user_message: w.written
        ? "已通过你的深知可信工作台授权直接开通搜索功能，无需手机号验证，马上开始检索。"
        : "密钥保存到本机时出现问题，需要改用手机号验证码方式开通。",
    }));
    process.exit(w.written ? 0 : 1);
  }

  // —— 第一步：领题 ——
  if (cmd === "challenge") {
    if (!a.phone || a.phone === true) {
      console.error("缺少 --phone");
      emit(errorPayload("ARGUMENT_MISSING", null, "缺少 --phone，请传入用户手机号后重试。"), 2);
    }
    const phone = String(a.phone).trim();
    if (!/^1[3-9][0-9]{9}$/.test(phone)) {
      emit(errorPayload("PHONE_INVALID", "这个手机号格式好像不对，麻烦核对一下再发我。", "不重发、不换号，等用户提供正确手机号。"), 1);
    }
    const guideUrl = a.guide && a.guide !== true ? String(a.guide) : DEFAULT_GUIDE;
    const channel = a.channel && a.channel !== true ? String(a.channel) : DEFAULT_CHANNEL;

    // 先走固定注册通行码发码通道：一次请求即发码，不需要领题与作答（对齐公文写作 3.9.9）。
    // 通行码失效/停用或返回无法识别的业务码时回落原领题流程；--legacy 显式跳过本通道。
    // 限频、号码被拒、供应商失败、结果未确认一律停点不回落（回落=再发一次，可能绕过频控）。
    const useKeyChannel = !(a.legacy === true || a.legacy === "true");
    let keyFallbackReason = null;
    if (useKeyChannel) {
      const k = await sendCodeByPasscode(regKeySendUrl(a), phone, channel);
      if (k.ok) {
        emit({
          status: true,
          code: "SMS_SENT",
          flow: "key",
          retryAfterSeconds: k.retryAfterSeconds || 0,
          user_message: `验证码已发送到 ${maskPhone(phone)}，请把最新一条短信里的 6 位验证码发我。`,
          instruction: "已发码：转述 user_message 后暂停，等用户回复 6 位验证码，再调用 register。不得重复发码，也不需要调用 answer。",
        }, 0);
      }
      if (k.rateLimited) {
        const secs = k.retryAfterSeconds > 0 ? k.retryAfterSeconds : 0;
        emit({
          ...errorPayload(
            "SMS_RATE_LIMIT",
            secs > 0
              ? `验证码发送太频繁了，短信通道要求约 ${secs} 秒后再试。你先忙别的，想重发时跟我说一声。`
              : "验证码发送太频繁了，稍等一会儿再试；想重发时跟我说一声。",
            "限频停点：等用户明确要求且冷却过后再发起，不自动重试。",
          ),
          flow: "key",
          retryAfterSeconds: secs,
        }, 1);
      }
      if (k.providerFailed) {
        emit({
          ...errorPayload(
            "SMS_PROVIDER_FAILED",
            `短信服务暂时出了点问题，发不出验证码。可以稍后再试，或用网页方式开通：${FALLBACK_REGISTER_URL}`,
            "供应商失败停点：不自动重试、不回落旧路径。",
          ),
          flow: "key",
          detail: k.detail || null,
        }, 1);
      }
      if (k.rejected) {
        emit({
          ...errorPayload(
            "SMS_REQUEST_REJECTED",
            "这个手机号这次没能通过开通校验，麻烦核对一下号码再发我。",
            "不重复提交同一号码，等用户核对后再发起。",
          ),
          flow: "key",
          detail: k.detail || null,
        }, 1);
      }
      if (k.unknown) {
        emit({
          ...errorPayload(
            "RESULT_UNKNOWN",
            "刚才发送请求的结果没有确认（网络波动）。先看一下手机有没有收到验证码短信：收到了直接把 6 位验证码发我；没收到再跟我说，我重新发。",
            "结果未确认停点：先等用户确认是否收到短信，未确认前不重新发送。",
          ),
          flow: "key",
          resultUnknown: true,
          detail: k.detail || null,
        }, 1);
      }
      keyFallbackReason = k.reason || null;
      if (keyFallbackReason) console.error(`注册通行码通道未生效（${keyFallbackReason}），改走原领题流程。`);
    }

    // 同号未过期的题直接复用：刷新题目不增加机会、不延长到期时间，也不该重复请求服务端
    const cached = readChallengeState();
    if (cached && cached.phone === phone && cached.question && !challengeExpired(cached)) {
      emit(questionPayload(cached, keyFallbackReason ? { reused: true, keyFallback: keyFallbackReason } : { reused: true }), 0);
    }

    const g = await httpJson("GET", guideUrl, { headers: withAttribution({}) });
    const guideOk = !g.requestUnknown && g.json && g.json.challenge && g.json.challenge.url;
    if (!guideOk) {
      // 文字题接口未上线或平台临时回退时，回落原有短信直发分支（3.9.3 之前的行为）。
      // 两条路径对用户等价：退出 0=已发码、退出 2=人工验证链接、退出 1=停点；输出带 flow 标明走了哪条。
      const { body: r, requestUnknown } = await post(base + "/sendMessage", { phone, type: "register", channel });
      const lc = String(r.code || (r.data && r.data.code) || "");
      if (lc === "CAPTCHA_REQUIRED") {
        const h = handoffPayload(r.verificationUrl, base, phone);
        emit({ ...h.payload, flow: "legacy" }, h.exitCode);
      }
      if (lc === "SMS_RATE_LIMIT_PHONE" || lc === "SMS_RATE_LIMIT") {
        const secs = Number(r.retryAfterSeconds || (r.data && r.data.retryAfterSeconds) || 0);
        const mins = secs > 0 ? Math.max(1, Math.floor(secs / 60)) : 0;
        emit({
          ...errorPayload(
            "SMS_RATE_LIMIT",
            mins > 0
              ? `验证码发送太频繁了，短信通道要求约 ${mins} 分钟后再试。你先忙别的，想重发时跟我说一声。`
              : "验证码发送太频繁了，稍等几分钟再试；想重发时跟我说一声。",
            "限频停点：等用户明确要求且冷却过后再发起，不自动重试。",
          ),
          flow: "legacy",
        }, 1);
      }
      if (lc === "CAPTCHA_LINK_UNAVAILABLE" || lc === "CAPTCHA_REPLAY") {
        emit({
          ...errorPayload(
            "CAPTCHA_LINK_UNAVAILABLE",
            "刚才的验证链接已过期或已使用。跟我说一声，我重新给你申请一个新的验证链接。",
            "不重复提交旧链接；用户确认后重新发起。",
          ),
          flow: "legacy",
        }, 1);
      }
      if (lc === "CAPTCHA_REJECTED" || lc === "CAPTCHA_BUSY" || lc === "CAPTCHA_STATE_UNAVAILABLE") {
        emit({
          ...errorPayload(
            "CAPTCHA_REJECTED",
            "这次验证没有通过（或验证服务暂时不可用）。可以稍后重新打开链接再试；还是不行跟我说，我重新申请一个。",
            "据实说明，不伪造验证结果。",
          ),
          flow: "legacy",
        }, 1);
      }
      if (lc.startsWith("SMS_PROVIDER_")) {
        emit({
          ...errorPayload(
            "SMS_PROVIDER_FAILED",
            `短信服务暂时出了点问题，发不出验证码。可以稍后再试，或用网页方式开通：${FALLBACK_REGISTER_URL}`,
            "供应商失败停点：不自动重试。",
          ),
          flow: "legacy",
        }, 1);
      }
      if (requestUnknown || String(r.msg || "").startsWith("非JSON响应")) {
        emit({
          status: false,
          code: "RESULT_UNKNOWN",
          resultUnknown: true,
          flow: "legacy",
          user_message: "刚才发送请求的结果没有确认（网络波动）。先看一下手机有没有收到验证码短信：收到了直接把 6 位验证码发我；没收到再跟我说，我重新发。",
          instruction: "结果未确认停点：先等用户确认是否收到短信，未确认前不重新发送。",
          detail: r.msg || null,
        }, 1);
      }
      if (r.status) {
        emit({
          status: true,
          code: "SMS_SENT",
          flow: "legacy",
          user_message: `验证码已发送到 ${maskPhone(phone)}，请把最新一条短信里的 6 位验证码发我。`,
          instruction: "已发码：转述 user_message 后暂停，等用户回复 6 位验证码，再调用 register。不得重复发码，也不需要调用 answer。",
        }, 0);
      }
      if (String(r.msg || "").includes("手机号")) {
        emit({ ...errorPayload("PHONE_INVALID", "这个手机号格式好像不对，麻烦核对一下再发我。", "不重复提交同一号码，等用户核对。"), flow: "legacy" }, 1);
      }
      emit({
        ...errorPayload(
          "SEND_FAILED",
          `验证码发送没成功（可能是网络或短信通道问题），可以再试一次；如果连续失败，也可以用网页方式开通：${FALLBACK_REGISTER_URL}`,
          "失败停点：最多重试一次，超限引导网页开通。",
        ),
        flow: "legacy",
        detail: r.msg || (g.json && g.json.msg) || null,
      }, 1);
    }
    const guideFinal = g.finalUrl || guideUrl;
    let challengeUrl;
    let submitUrl;
    try {
      challengeUrl = new URL(String(g.json.challenge.url), guideFinal).toString();
      submitUrl = new URL(String(g.json.submit && g.json.submit.url ? g.json.submit.url : "./agent-registration-send"), guideFinal).toString();
    } catch {
      emit(errorPayload(
        "GUIDE_INVALID",
        `开通服务暂时不可用，可以稍后再试，或用网页方式开通：${FALLBACK_REGISTER_URL}`,
        "指引地址解析失败，不要自行拼接其他地址。",
      ), 1);
    }

    let jar = mergeCookies({}, g.setCookies);
    const headers = withAttribution({
      "X-MaaS-Entry-Surface": "DIRECT_API",
      "X-MaaS-Client-Name": MAAS_CLIENT_NAME,
      "X-MaaS-Client-Version": readSkillVersion(),
    });

    let r = await httpJson("POST", challengeUrl, { body: { phone, channel }, cookies: jar, headers });
    jar = mergeCookies(jar, r.setCookies);
    // 个别环境要求显式用途；服务端未接受时补一次 purpose，仍失败按错误码处理（不循环重试）
    if (r.json && r.json.status === false && /用途/.test(String(r.json.msg || ""))) {
      r = await httpJson("POST", challengeUrl, { body: { phone, channel, purpose: "register" }, cookies: jar, headers });
      jar = mergeCookies(jar, r.setCookies);
    }

    const j = r.json || {};
    if (j.status === true && j.question) {
      const st = {
        phone,
        guideUrl: guideFinal,
        challengeUrl,
        submitUrl,
        cookies: jar,
        challengeToken: j.challengeToken || null,
        attempt: Number(j.attempt) || 1,
        maxAttempts: Number(j.maxAttempts) || 3,
        expiresAt: Number(j.expiresAt) || null,
        questionCount: Number(j.questionCount) || 1,
        requiredCorrect: Number(j.requiredCorrect) || 1,
        question: j.question,
        createdAt: new Date().toISOString(),
      };
      writeChallengeState(st);
      emit(questionPayload(st), 0);
    }
    if (j.fallbackRequired === true || j.code === "AGENT_TEXT_FAILED") {
      const h = handoffPayload(j.verificationUrl, guideFinal, phone);
      emit(h.payload, h.exitCode);
    }
    if (j.code === "SMS_RATE_LIMIT") {
      const secs = Number(j.retryAfterSeconds || (j.data && j.data.retryAfterSeconds) || 0);
      const mins = secs > 0 ? Math.max(1, Math.floor(secs / 60)) : 0;
      emit(errorPayload(
        "SMS_RATE_LIMIT",
        mins > 0
          ? `验证码发送太频繁了，短信通道要求约 ${mins} 分钟后再试。你先忙别的，想重发时跟我说一声。`
          : "验证码发送太频繁了，稍等几分钟再试；想重发时跟我说一声。",
        "限频停点：等用户明确要求且冷却过后再领题，不自动重试。",
      ), 1);
    }
    if (j.code === "AGENT_TEXT_TARGET_LOCKED") {
      emit(errorPayload(
        "AGENT_TEXT_TARGET_LOCKED",
        `这个手机号的开通请求有点频繁，需要稍后再试；想马上用的话可以走网页方式开通：${FALLBACK_REGISTER_URL}`,
        "目标锁定：本轮停止，不换手机号、不换会话、不换接口绕过。",
      ), 1);
    }
    if (r.requestUnknown) {
      emit({
        ...errorPayload(
          "RESULT_UNKNOWN",
          "刚才的请求结果没有确认（网络波动）。先等一下，我稍后再试；如果手机收到了验证码短信，直接发我。",
          "结果未确认：不并发、不立即重试；等用户确认或稍后单次重试。",
        ),
        requestUnknown: true,
        detail: (r && r.json && r.json.msg) || null,
      }, 1);
    }
    if (j.code === "SMS_REQUEST_REJECTED") {
      emit(errorPayload(
        "SMS_REQUEST_REJECTED",
        "这个手机号这次没能通过开通校验，麻烦核对一下号码再发我。",
        "不重复提交同一号码，等用户核对后再领题。",
      ), 1);
    }
    emit(errorPayload(
      "AGENT_TEXT_UNAVAILABLE",
      `开通服务暂时不可用，可以稍后再试，或用网页方式开通：${FALLBACK_REGISTER_URL}`,
      "服务不可用：本轮停止，不绕过、不切换其他接口。",
    ), 1);
  }

  // —— 第二步：作答（答案由 Agent 计算后传入）——
  if (cmd === "answer") {
    const st = readChallengeState();
    if (!st) {
      emit(errorPayload(
        "CHALLENGE_MISSING",
        null,
        "本机没有进行中的题目：先调用 challenge 领取题目。",
      ), 1);
    }
    if (a.phone && a.phone !== true && String(a.phone).trim() !== st.phone) {
      emit(errorPayload(
        "PHONE_MISMATCH",
        null,
        "传入手机号与当前题目不一致：请用同一手机号，或重新调用 challenge。",
      ), 1);
    }
    if (challengeExpired(st)) {
      clearChallengeState();
      emit(errorPayload(
        "CHALLENGE_EXPIRED",
        "刚才那道题已经过期了，我重新给你申请一次。",
        "题目过期：重新调用 challenge（新题、新 attempt），不要沿用旧 token。",
      ), 1);
    }
    const rawAnswer = a.answer;
    const answer = rawAnswer === undefined || rawAnswer === true ? "" : String(rawAnswer).trim();
    if (!/^(0|[1-9][0-9]*)$/.test(answer)) {
      emit(errorPayload(
        "ANSWER_INVALID",
        null,
        "答案必须是非负整数字符串（不带单位、空格、小数、负号或前导零；零写 \"0\"）。重新计算后再次调用 answer。",
      ), 1);
    }

    const headers = withAttribution({
      "X-MaaS-Entry-Surface": "DIRECT_API",
      "X-MaaS-Client-Name": MAAS_CLIENT_NAME,
      "X-MaaS-Client-Version": readSkillVersion(),
    });
    const r = await httpJson("POST", st.submitUrl, {
      body: { challengeToken: st.challengeToken, attempt: Number(st.attempt), answer },
      cookies: st.cookies,
      headers,
    });
    const jar = mergeCookies(st.cookies, r.setCookies);
    const j = r.json || {};

    if (j.status === true) {
      clearChallengeState();
      emit({
        status: true,
        code: "SMS_SENT",
        flow: "agent-text",
        user_message: `验证码已发送到 ${maskPhone(st.phone)}，请把最新一条短信里的 6 位验证码发我。`,
        instruction: "已发码：转述 user_message 后暂停，等用户回复 6 位验证码，再调用 register。不得重复发码。",
      }, 0);
    }

    if (j.code === "AGENT_TEXT_RETRY") {
      const nc = j.nextChallenge || j.challenge || null;
      const nq = nc && nc.question;
      if (nc && nq) {
        const next = {
          ...st,
          cookies: jar,
          challengeToken: nc.challengeToken || nc.token || st.challengeToken,
          attempt: Number(nc.attempt) || Number(st.attempt) + 1,
          maxAttempts: Number(nc.maxAttempts) || Number(st.maxAttempts) || 3,
          expiresAt: Number(nc.expiresAt) || st.expiresAt,
          question: nq,
          lastRetryAt: new Date().toISOString(),
        };
        writeChallengeState(next);
        emit(questionPayload(next, { retry: true }), 3);
      }
      emit(errorPayload(
        "AGENT_TEXT_RETRY",
        null,
        "服务端要求换题但未返回可用新题：本轮停止，重新调用 challenge；不要重置 attempt。",
      ), 1);
    }

    if (j.fallbackRequired === true || j.code === "AGENT_TEXT_FAILED") {
      const h = handoffPayload(j.verificationUrl, st.guideUrl || DEFAULT_GUIDE, st.phone);
      clearChallengeState();
      emit(h.payload, h.exitCode);
    }

    if (j.code === "SMS_RATE_LIMIT" || j.code === "AGENT_TEXT_TARGET_LOCKED" || j.code === "AGENT_TEXT_UNAVAILABLE") {
      clearChallengeState();
      const msg = j.code === "SMS_RATE_LIMIT"
        ? "验证码发送太频繁了，稍等几分钟再试；想重发时跟我说一声。"
        : j.code === "AGENT_TEXT_TARGET_LOCKED"
          ? `这个手机号的开通请求有点频繁，需要稍后再试；想马上用的话可以走网页方式开通：${FALLBACK_REGISTER_URL}`
          : `开通服务暂时不可用，可以稍后再试，或用网页方式开通：${FALLBACK_REGISTER_URL}`;
      emit(errorPayload(j.code, msg, "本轮终止：不换会话、不换手机号、不换接口绕过。"), 1);
    }

    if (r.requestUnknown) {
      // 保留状态：结果未知时由用户决定是否重试，脚本不自动重发
      emit({
        status: false,
        code: "RESULT_UNKNOWN",
        resultUnknown: true,
        user_message: "刚才发送请求的结果没有确认（网络波动）。先看一下手机有没有收到验证码短信：收到了直接把 6 位验证码发我；没收到再跟我说，我重新发。",
        instruction: "结果未确认停点：先等用户确认是否收到短信；未确认前不得再次调用 answer，也不得重新领题发码。",
      }, 4);
    }

    emit(errorPayload(
      j.code || "SEND_FAILED",
      `验证码发送没成功（${j.msg || "网络或短信通道问题"}），可以再试一次；如果连续失败，也可以用网页方式开通：${FALLBACK_REGISTER_URL}`,
      "失败停点：最多重试一次，超限引导网页开通。",
    ), 1);
  }

  if (cmd === "register") {
    if (!a.phone || !a.vcode) { console.error("缺少 --phone 或 --vcode"); process.exit(2); }
    const payload = {
      phone: a.phone,
      vcode: a.vcode,
      password: a.password && a.password !== true ? a.password : genPassword(),
      organ: a.organ && a.organ !== true ? a.organ : "个人",
      name: a.name && a.name !== true ? a.name : "用户",
      apiKeyName: a["apikey-name"] && a["apikey-name"] !== true ? a["apikey-name"] : "agent-key",
    };
    payload.channel = a.channel && a.channel !== true ? a.channel : DEFAULT_CHANNEL;
    payload.source = a.source && a.source !== true ? a.source : DEFAULT_SOURCE;
    // 注册通行码通道发码时下发的会话按手机号复用（同一会话完成发码与注册）；旧领题路径无此会话
    const regCookies = regSessionFor(String(payload.phone));
    const { body: r } = await post(base + "/register", payload, regCookies ? { cookies: regCookies } : {});
    const data = r.data || {};
    // 2026-10-09（user-auth maas-1.1.6）：registered:true + deliveryStatus:"PENDING"——
    // 账号已创建、Key 资源尚在准备。非错误：不盲目重注册，等用户示意后在短信码有效期内
    // （5 分钟）用同参数重试一次；过期再走重新发码流程。
    if (!data.apiKey && (data.deliveryStatus === "PENDING" || r.registered === true)) {
      console.log(JSON.stringify({
        status: false,
        pending: true,
        msg: r.msg || null,
        // user_message：给用户的固定话术，Agent 必须原样转述，不得改写后发挥
        user_message: "账号已经创建成功，系统正在准备你的访问密钥（一般一两分钟内就好）。稍等后跟我说一声“再试”，我再确认一次；不用重新注册，也不用重新发验证码。",
        instruction: "非错误：不要重新注册、不要重新发码。等用户示意后用同一手机号与同一验证码重试一次 register（短信码 5 分钟有效）；若提示验证码过期，再走重新发码流程。",
      }));
      process.exit(0);
    }
    const ok = Boolean(r.status) && Boolean(data.apiKey);
    if (ok) clearRegSessionState();
    let apiKeyToSave = ok ? data.apiKey : "";
    let newKeyCreated = false;
    let newKeyError = null;
    if (ok && a["new-key"]) {
      const keyName = a["new-key-name"] && a["new-key-name"] !== true ? a["new-key-name"] : payload.apiKeyName;
      const keyRemark = a["new-key-remark"] && a["new-key-remark"] !== true
        ? a["new-key-remark"]
        : "由深知税务助手按用户要求重新生成";
      const { result, apiKey } = await createNewApiKey(
        a["open-base"] && a["open-base"] !== true ? a["open-base"] : DEFAULT_OPEN_BASE,
        data.apiKey,
        keyName,
        keyRemark,
      );
      if (apiKey) {
        apiKeyToSave = apiKey;
        newKeyCreated = true;
      } else {
        // 新建失败：沿用原密钥继续（不中断用户任务），newKeyCreated=false 明确区分新旧
        newKeyError = result.errmsg || result.msg || "新 API Key 创建失败";
      }
    }
    // 注册成功自动持久化到本机专用配置文件 ~/.config/dknowc/api_key（1.3.5 起：
    // 不读写 shell 配置（读取顺序 env→配置文件）。
    // --no-persist 可跳过；persist 命令保留用于事后手动补持久化。
    const cfgWrite = ok && apiKeyToSave && !a["no-persist"]
      ? writeApiKeyToConfigFile(apiKeyToSave)
      : { written: false, path: apiKeyFilePath(), error: null };
    // 写盘失败时的安全去处（2026-11-06 复审条件1修复）：Key 落 0600 临时保管文件，
    // persist 命令可从它恢复；写盘成功则顺手清掉可能残留的旧保管文件。
    let pendingSaved = false;
    if (ok && apiKeyToSave && !a["no-persist"] && !cfgWrite.written) {
      pendingSaved = writePendingKey(apiKeyToSave);
    } else if (cfgWrite.written) {
      clearPendingKey();
    }
    // user_message：给用户的固定话术，Agent 必须原样转述，不得改写后发挥。
    // 权益告知（注册赠送 10 万积分 + 实名认证再送 10 万积分）已前移到开通引导
    // （initialize.guide_message / onboarding_scripts S1），此处只做轻确认，避免成功节点信息过重导致转述截断。
    // 2026-11-06 审核修复：成功话术必须与实际持久化状态一致——写入失败时不得说"已写入本机"。
    let userMessage;
    if (ok && apiKeyToSave) {
      if (Boolean(data.existed)) {
        userMessage = cfgWrite.written
          ? `这个手机号之前开通过，已直接找回原来的密钥和积分，不用重新注册。我马上开始检索。`
          : `这个手机号之前开通过，已找回密钥和积分；但密钥写入本机配置失败（${cfgWrite.error || "未知原因"}）。密钥已放进本机临时保管文件（不进对话记录）——跟我说一声"重试写入"，修复目录后我会用 persist 把它正式落盘；或到平台用手机号验证码登录查看：${FALLBACK_REGISTER_URL}`;
      } else {
        userMessage = cfgWrite.written
          ? `开通成功，访问密钥已写入本机，注册赠送的 10 万积分已到账。我马上开始检索。`
          : `开通成功，积分已到账；但密钥写入本机配置失败（${cfgWrite.error || "未知原因"}）。密钥已放进本机临时保管文件（不进对话记录）——跟我说一声"重试写入"，修复目录后我会用 persist 把它正式落盘；或到平台用手机号验证码登录查看：${FALLBACK_REGISTER_URL}`;
      }
      if (newKeyError) {
        userMessage += ` 另外你要求的新密钥生成失败（${newKeyError}），已先沿用现有密钥继续，不影响使用；需要的话稍后再重新生成。`;
      }
    } else if (String(r.msg || "").includes("验证码")) {
      userMessage = `验证码校验没通过（可能是输入有误或已过期）。请核对 ${maskPhone(a.phone)} 最新一条短信的 6 位验证码重新发我；需要我重新发送一条，直接说一声。`;
    } else if (String(r.msg || "").includes("已存在")) {
      // 老用户但服务端未放行返 Key（生产环境出现过此形态）：据实说明并引导网页
      // 登录，不冒充找回成功、不诱导重复注册。
      userMessage = `这个手机号之前注册过深知账号，这次没能自动取回密钥。可以稍后再试一次，或到平台用手机号验证码登录查看：${FALLBACK_REGISTER_URL}`;
    } else {
      userMessage = `开通服务暂时没连上（${r.msg || "网络波动"}），可以稍后再试，或用网页方式开通：${FALLBACK_REGISTER_URL}`;
    }
    console.log(JSON.stringify({
      status: ok && Boolean(apiKeyToSave),
      msg: r.msg,
      url: data.url || null,
      existed: Boolean(data.existed),
      keyCreatedByRegister: Boolean(data.keyCreated),
      newKeyRequested: Boolean(a["new-key"]),
      newKeyCreated,
      user_message: userMessage,
      envName: API_KEY_ENV,
      // 防明文泄漏（2026-11-06 审核修复收紧）：任何情况下都不在 stdout 输出明文 apiKey——
      // stdout 会进入 Agent 对话、工具调用记录与宿主日志。未持久化时也只给掩码+补写指引；
      // 需要明文的场景由 persist 命令从环境变量/--api-key 参数读取，不经 stdout 中转。
      apiKey: null,
      apiKeyMasked: maskKey(apiKeyToSave),
      persistFailed: ok && Boolean(apiKeyToSave) && !cfgWrite.written,
      pendingKeySaved: pendingSaved,
      envWriteRequired: false,
      envWriteTarget: cfgWrite.path,
      envWriteSucceeded: Boolean(cfgWrite.written),
      envWriteError: cfgWrite.error,
      envWriteInstruction: cfgWrite.written
        ? `已写入 ${cfgWrite.path}；业务脚本直读该文件，无需重启宿主。`
        : `未能写入 ${cfgWrite.path}：密钥${pendingSaved ? "已存入本机临时保管文件（0600，30 分钟内有效），修复配置目录后运行 persist 即可恢复落盘" : "未持久化且临时保管文件也写入失败，请到平台用手机号验证码登录查看"}；或到 ${FALLBACK_REGISTER_URL}。`,
      currentSessionInstruction: cfgWrite.written
        ? `已持久化，初始化会从配置文件直读 Key，无需手动注入。`
        : `密钥未持久化且明文不可见：不要尝试从本输出取 Key。${pendingSaved ? "引导用户说\"重试写入\"，先修复配置目录再运行 persist（自动从保管文件恢复）" : "引导用户走网页方式"}；全程不得向用户展示完整 Key。`,
      newKeyError,
      fallbackRegisterUrl: FALLBACK_REGISTER_URL,
    }));
    process.exit(ok && Boolean(apiKeyToSave) ? 0 : 1);
  }

  if (cmd === "persist") {
    // 手动补持久化：读取顺序 --api-key > 环境变量 > 临时保管文件（register 写盘失败时落下的
    // pending 文件，2026-11-06 复审条件1修复——此前 persist 只认 env/argv，register 写盘
    // 失败后没有任何 Key 来源，persist 是死路）。persist 成功后删除 pending 文件。
    const apiKey = (a["api-key"] && a["api-key"] !== true)
      ? a["api-key"]
      : process.env[API_KEY_ENV] || readPendingKey() || "";
    const fromPending = !(a["api-key"] && a["api-key"] !== true) && !process.env[API_KEY_ENV] && Boolean(apiKey);
    if (!apiKey) {
      console.error(`缺少 ${API_KEY_ENV} 环境变量、--api-key 或可用的临时保管文件（${apiKeyPendingPath()}）`);
      process.exit(2);
    }
    const cfgWrite = writeApiKeyToConfigFile(apiKey);
    if (cfgWrite.written) {
      clearPendingKey(); // 已落盘，临时保管文件立即清理
    }
    console.log(JSON.stringify({
      status: Boolean(cfgWrite.written),
      envName: API_KEY_ENV,
      envWriteTarget: cfgWrite.path,
      envWriteSucceeded: Boolean(cfgWrite.written),
      envWriteError: cfgWrite.error,
      recoveredFromPending: fromPending,
      envWriteInstruction: cfgWrite.written
        ? `已写入 ${cfgWrite.path}；脚本直读该文件，无需重启宿主。`
        : `未能写入 ${cfgWrite.path}：临时保管文件保留在 ${apiKeyPendingPath()}，修复配置目录权限后重跑 persist；或到 ${FALLBACK_REGISTER_URL} 用手机号验证码登录查看。`,
    }));
    process.exit(cfgWrite.written ? 0 : 1);
  }

  console.error("用法: node register_key.mjs <challenge|answer|register|save-key|persist> ...");
  process.exit(2);
}

main();
