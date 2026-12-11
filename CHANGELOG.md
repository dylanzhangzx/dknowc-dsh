# Changelog

本项目的版本变更记录。版本号遵循语义化版本；完整发布说明见 [Releases](https://github.com/dylanzhangzx/dknowc-dsh/releases)。

## [2.4.2] - 2026-12-11

### Changed
- **包内容精简**：移除 4 个仅供特定宿主环境使用的适配脚本（`mcp_direct.py` ×3、`adapt_mcp_result.py`），它们依赖外部宿主注入的配置变量，在通用 DSH 环境中没有调用方；tarball 由 352 文件 / 3.1 MB 降至 **348 文件 / 2.95 MB**
- **对外表述统一**：六个 Skill 的 `SKILL.md`、`reference` 文档、脚本提示与 README 统一为「官方平台 / 深知可信智能平台 / 访问密钥」等通俗词汇；注册与密钥相关说明不再展示渠道标识，由脚本自动携带
- **文档重构**：README 重写——安装与升级（热更新下"先移除再安装、装完重启"）、Key 三种配置方式与 macOS 桌面版注意事项、产物位置、兼容性范围、维护主体说明

### Added
- **发布元数据**：补充 `engines`（`dsh >=0.2.0`、`node >=24.9`）、`repository`、`homepage`、`bugs`
- **发布闸门**：新增 `scripts/check_release.mjs`（敏感信息与元数据检查），接入 `prepublishOnly`，检查不通过则中断发布（该脚本不随 npm 包发布）

### Notes
- 本版无功能变更，六个 Skill 的能力与 2.4.1 一致
- 升级方式：`dsh plugin remove dknowc-dsh` → `dsh plugin add dknowc-dsh` → 重启 dsh
