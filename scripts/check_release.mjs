#!/usr/bin/env node
/**
 * check_release.mjs —— 发布前敏感信息闸门（对外发布用）
 *
 * 目的：在 npm publish / GitHub Release 之前拦住"内部痕迹"，避免内部流程、本机路径、
 * 内部人名、渠道标识、其它渠道名、内部平台术语进入公开产物。
 *
 * 用法：
 *   node scripts/check_release.mjs            # 扫描"随包发布面"（src/ skills/ cordis.patch.yml README.md LICENSE）
 *   node scripts/check_release.mjs --repo     # 扫描整个仓库面（含内部文档、示例、测试产物）
 *   node scripts/check_release.mjs --json     # 机器可读输出（CI 用）
 *   node scripts/check_release.mjs --dir <p>  # 扫描指定目录（自证 / 预演用）
 *
 * 退出码：0 = 通过（可能有警告）；1 = 存在错误级问题，**不得发布**。
 *
 * 口径（D1=A，2026-12-10 决策）：保留「深知 / 北京彩智科技」署名，清除内部痕迹。
 * 因此 "深知""彩智""北京彩智科技" **不是**违规项；被拦的是内部流程与本机信息。
 */

import { readFileSync, readdirSync, statSync, existsSync } from 'node:fs'
import { join, relative, extname, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = fileURLToPath(new URL('..', import.meta.url))

/** 随 npm 包发布的面（与 package.json files 白名单保持一致）。 */
const SHIPPED_PATHS = ['src', 'skills', 'cordis.patch.yml', 'README.md', 'LICENSE']

/** 只扫文本文件；超大文件与压缩产物跳过（避免误报与拖慢）。 */
const TEXT_EXT = new Set(['.md', '.js', '.mjs', '.cjs', '.ts', '.py', '.json', '.yml', '.yaml', '.html', '.htm', '.txt', '.example'])
const SKIP_FILE = [/scripts\/check_release\.mjs$/, /(^|\/)node_modules\//, /\.min\.js$/, /(^|\/)\.git\//, /(^|\/)__pycache__\//, /\.(pyc|zip|tgz|png|jpg|jpeg|gif|webp|svg|pptx|docx|xlsx|pdf|woff2?|ttf|so|dylib)$/i]
const MAX_BYTES = 2 * 1024 * 1024

/**
 * 错误级规则：命中即失败。
 * `allowLine` 用于放过"看起来像但其实是产品自身标识"的行（例如接口路径里的 maas）。
 */
const ERROR_RULES = [
  {
    id: 'local-path',
    re: /\/Users\/[^/\s"'`]+|~\/\.zshrc|[A-Z]:\\\\Users\\\\/g,
    why: '本机绝对路径 / shell 配置文件路径',
    allowLine: /(不读|不写|不改|禁止|不会|不触碰|不修改|不再)[^\n]{0,20}(zshrc|shell)|安全声明/i,
  },
  {
    id: 'upstream-wording',
    re: /母版|skillhub|SkillHub|上游母版/g,
    why: '内部内容源术语（对外统一用「上游 Skill 更新」）',
  },
  {
    id: 'review-process',
    re: /审核驳回|驳回\s*\d+\s*项|must-?fix|MF-\d|B\s*组残留|A\s*组契约|残留扫描零命中|观察项顺手修/g,
    why: '内部审核流程术语',
  },
  {
    id: 'person-name',
    re: /徐总|张子玄|李楠|Dylan\s+Zhang|dylan\.zhang/gi,
    why: '内部人名',
    allowLine: /github\.com\/dylanzhangzx\/|github:dylanzhangzx\//i,
  },
  {
    id: 'channel-code',
    re: /[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}/g,
    why: '渠道标识（UUID 形态，疑似内部渠道码）',
    allowLine: /shapes|DrawingML|chartex|uniqueId|layoutId|BUILTIN_|\"id\":\s*\"\{?(00000000|5C22544A|96DAC541|DAA4B4D4)|DEFAULT_CHANNEL/, 
    allowPath: /pptx_shapes\/|pptx_to_svg\/|svg_to_pptx\/|slide_xml/, 
  },
  {
    id: 'internal-id',
    re: /\bDW-\d{2,}|\bDMW-?\d+/g,
    why: '内部台账编号',
  },
  {
    id: 'internal-host',
    re: /czkj1010\.com|git\.czkj|(^|[^\d])(192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})([^\d]|$)/g,
    why: '内部域名 / 内网地址',
  },
  {
    id: 'other-channel',
    re: /WorkBuddy|workbuddy|豆包用户|豆包\s*等/g,
    why: '其它分发渠道专属名称（本包对外不应提及）',
  },
  {
    id: 'internal-platform-term',
    re: /\bMaaS\b/g,
    why: '内部平台术语（对外统一用「深知可信智能平台」/「官方平台」）',
    onlyExt: ['.md', '.html', '.htm', '.txt'],
    allowPath: /reference\/sample_trace_report\.html/, 
    allowLine: /\/open-api\/maas\/|maas_registration_session|api\/maas|X-MaaS/i,
  },
  {
    id: 'secret',
    re: /\bsk-[A-Za-z0-9]{16,}|\bBearer\s+[A-Za-z0-9._-]{20,}/g,
    why: '疑似明文凭据',
  },
]

/** 警告级规则：不阻断发布，但需要人工确认。 */
const WARN_RULES = [
  { id: 'channel-wording', re: /渠道码|渠道标识/g, why: '提到了渠道概念，确认没有暴露具体标识' },
  { id: 'internal-leadger', re: /积分制权益|实名赠金|额度数字/g, why: '内部运营术语，确认对外可读' },
  { id: 'profile-hardcoded', re: /--profile\s+(web|headless)\b/g, why: 'README 写死了非默认 profile' },
  { id: 'other-channel-soft', re: /volcengine|modelscope|clawhub|scnet|xiaohongshu|xiaping|skills-sh|百度智能云|联想/g, why: '其它渠道名（软提示）' },
  { id: 'gen-tool-signature', re: /Generated with \[?Claude Code|Generated with Claude/g, why: '生成工具署名，对外产品建议去掉' },
]

// ---------------------------------------------------------------- 文件遍历

function* walk(target) {
  const st = statSync(target)
  if (st.isFile()) {
    yield target
    return
  }
  for (const entry of readdirSync(target)) {
    const p = join(target, entry)
    yield* walk(p)
  }
}

function collect(scanRoot, repoMode) {
  const bases = repoMode ? ['src', 'skills', 'scripts', 'docs', 'cordis.patch.yml', 'README.md', 'LICENSE', 'CHANGELOG.md', 'MAINTENANCE.md', '.github'] : SHIPPED_PATHS
  const files = []
  for (const rel of bases) {
    const abs = join(scanRoot, rel)
    if (!existsSync(abs)) continue
    for (const f of walk(abs)) {
      const relPath = relative(scanRoot, f).split(sep).join('/')
      if (SKIP_FILE.some((re) => re.test(relPath))) continue
      if (!TEXT_EXT.has(extname(f).toLowerCase())) continue
      try {
        if (statSync(f).size > MAX_BYTES) continue
      } catch {
        continue
      }
      files.push({ abs: f, rel: relPath })
    }
  }
  return files
}

// ---------------------------------------------------------------- 扫描

function scanFile({ abs, rel }, rules, out) {
  let text
  try {
    text = readFileSync(abs, 'utf8')
  } catch {
    return
  }
  const lines = text.split(/\r?\n/)
  for (const rule of rules) {
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i]
      if (!line) continue
      rule.re.lastIndex = 0
      const m = rule.re.exec(line)
      if (!m) continue
      if (rule.allowLine && rule.allowLine.test(line)) continue
      if (rule.allowPath && rule.allowPath.test(rel)) continue
      let level = rules === ERROR_RULES ? 'error' : 'warn'
      if (level === 'error' && rule.onlyExt && !rule.onlyExt.includes(extname(rel).toLowerCase())) level = 'warn'
      out.push({
        level,
        rule: rule.id,
        why: rule.why,
        file: rel,
        line: i + 1,
        hit: m[0],
        excerpt: line.trim().slice(0, 160),
      })
    }
  }
}

/** 校验 skill frontmatter 可解析且 name 为 kebab-case（0.2.x 技能名规范）。 */
function checkSkillFrontmatter(scanRoot) {
  const problems = []
  const skillsDir = join(scanRoot, 'skills')
  if (!existsSync(skillsDir)) return problems
  const KEBAB = /^[a-z0-9]+(?:-[a-z0-9]+)*$/
  for (const name of readdirSync(skillsDir)) {
    const md = join(skillsDir, name, 'SKILL.md')
    if (!existsSync(md)) {
      problems.push({ level: 'warn', rule: 'frontmatter-missing', why: 'skill 目录缺少 SKILL.md', file: `skills/${name}/SKILL.md`, line: 0, hit: '', excerpt: '' })
      continue
    }
    const text = readFileSync(md, 'utf8')
    const m = text.match(/^---\n([\s\S]*?)\n---/)
    if (!m) {
      problems.push({ level: 'error', rule: 'frontmatter-unparsable', why: 'frontmatter 缺失或无法解析', file: `skills/${name}/SKILL.md`, line: 1, hit: '', excerpt: '' })
      continue
    }
    const fm = m[1]
    const nameMatch = fm.match(/^name:\s*(.+)$/m)
    const descMatch = fm.match(/^description:\s*(.+)$/m)
    if (!nameMatch || !descMatch) {
      problems.push({ level: 'error', rule: 'frontmatter-fields', why: 'frontmatter 缺少 name 或 description', file: `skills/${name}/SKILL.md`, line: 1, hit: '', excerpt: '' })
    } else {
      const skillName = nameMatch[1].trim().replace(/^["']|["']$/g, '')
      if (!KEBAB.test(skillName)) {
        problems.push({ level: 'warn', rule: 'frontmatter-kebab', why: `skill name 非 kebab-case（宿主会忽略该 skill）：${skillName}`, file: `skills/${name}/SKILL.md`, line: 1, hit: skillName, excerpt: '' })
      }
    }
  }
  return problems
}

// ---------------------------------------------------------------- main

function main() {
  const argv = process.argv.slice(2)
  const repoMode = argv.includes('--repo')
  const jsonMode = argv.includes('--json')
  const dirIdx = argv.indexOf('--dir')
  const scanRoot = dirIdx >= 0 ? argv[dirIdx + 1] : ROOT

  const findings = []
  const files = collect(scanRoot, repoMode)
  for (const f of files) {
    scanFile(f, ERROR_RULES, findings)
    scanFile(f, WARN_RULES, findings)
  }
  findings.push(...checkSkillFrontmatter(scanRoot))

  const errors = findings.filter((f) => f.level === 'error')
  const warns = findings.filter((f) => f.level === 'warn')

  if (jsonMode) {
    console.log(JSON.stringify({ ok: errors.length === 0, scannedFiles: files.length, errors, warnings: warns }, null, 2))
  } else {
    console.log(`check_release: 扫描 ${files.length} 个文件（${repoMode ? '仓库面' : '发布面'}${dirIdx >= 0 ? `，目录 ${scanRoot}` : ''}）`)
    for (const [label, list] of [['ERROR', errors], ['WARN', warns]]) {
      if (!list.length) continue
      console.log(`\n${label}（${list.length}）`)
      for (const f of list) {
        const loc = f.line ? `${f.file}:${f.line}` : f.file
        console.log(`  [${f.rule}] ${loc}  →  ${f.why}`)
        if (f.hit) console.log(`      命中: ${f.hit}`)
        if (f.excerpt) console.log(`      原文: ${f.excerpt}`)
      }
    }
    console.log('')
    if (errors.length) {
      console.log(`❌ 不通过：${errors.length} 个错误级问题，${warns.length} 个警告。修复后重跑；错误级未清零不得发布。`)
    } else {
      console.log(`✅ 通过：0 个错误级问题，${warns.length} 个警告（警告需人工确认，不阻断）。`)
    }
  }

  process.exit(errors.length ? 1 : 0)
}

main()
