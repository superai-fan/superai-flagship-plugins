<div align="center">

# SuperAI Flagship Plugins (40 Curated Clean-Room Plugins)

**SuperAI 旗舰精选 40 款洁净室重构插件合集（全量 MIT · 37,600+ 行纯净源码 · 390 项单元测试全绿）**

[![License: MIT](https://img.shields.io/badge/License-MIT-black.svg?style=flat-square)](./LICENSE)
[![Plugins: 40 Curated](https://img.shields.io/badge/Plugins-40%20Flagship%20Clean--Room-111111.svg?style=flat-square)](https://github.com/superai-fan/superai-plugin-registry)
[![Tests: 390 Passed](https://img.shields.io/badge/Unit%20Tests-390%2F390%20Passed-222222.svg?style=flat-square)](./)
[![Website](https://img.shields.io/badge/Website-superai.fan-000000.svg?style=flat-square)](https://superai.fan)

[SuperAI Official Portal](https://superai.fan) · [Download Desktop Clients](https://superai.fan/#clients) · [Official Plugin Registry (95 Plugins)](https://github.com/superai-fan/superai-plugin-registry) · [Desktop Plugin SDK](https://github.com/superai-fan/superai-desktop)

</div>

---

## Overview / 合集简介

**English**: 40 flagship, clean-room re-engineered plugins covering 22 of the 23 official SuperAI plugin categories—spanning AGI affective/memory architectures, omnichannel messaging codecs, multi-agent orchestration, local voice/vision studios, and Windows/WSL interop. Every plugin includes a standard `superai-plugin.json` manifest (SuperAI / MCP / DSH compatible), zero-dependency interactive UI where applicable, and automated pytest suites (**390/390 passing**), audited through SuperAI's 6-layer zero-trust privacy & poison gate.

**中文**：精选 40 款洁净室深度重构的旗舰级开源插件，横跨 23 大官方分类中的 22 个核心赛道（AGI 心智与多层记忆、全渠道通信协议、多智能体协同、本地音视频多模态、Windows/WSL 互操作等）。全部内置标准 `superai-plugin.json`（统一兼容 SuperAI / MCP / DSH）、独立测试套件（**390/390 全绿**），并已通过 6 重隐私安全与零信任投毒门禁。

---

## 40 Flagship Plugins Index / 40 款旗舰插件分类总表

| # | Category / 官方分类 | Plugin Directory | Name / 名称 | Mode | Highlights / 核心能力 |
|---:|:---|:---|:---|:---|:---|
| 1 | `agi-architecture` (AGI 架构探索) | [`superai-affective-mind`](./superai-affective-mind/) | SuperAI 情感心智引擎 / SuperAI Affective Mind | `hybrid` | 内置 33 种三层情感向量与零基线平静衰减、迟滞切换、混合心情视图、PBKDF2+SHA256-CTR+HMAC 加密日记金库、跨会话审 |
| 2 | `agi-architecture` (AGI 架构探索) | [`superai-agent-teams`](./superai-agent-teams/) | SuperAI 智能体团队协作 / SuperAI Agent Teams | `hybrid` | 纯 Python 标准库实现的队长制多智能体团队协作引擎，支持两阶段计划审批、DAG 任务依赖调度、Attempt 令牌防冲突认领、质量 |
| 3 | `agi-architecture` (AGI 架构探索) | [`superai-forge-orchestrator`](./superai-forge-orchestrator/) | SuperAI 编队调度器 / SuperAI Forge Orchestrator | `hybrid` | 主控/执行器多智能体编队调度引擎，提供最高 30 路并发限流、交接轮次日志、核验门禁任务板、上下文水位与自动压缩、会话回收规划、故障去重 |
| 4 | `browser-web` (浏览器与网页) | [`superai-link-parser`](./superai-link-parser/) | SuperAI 分享链接解析器 / SuperAI Link Parser | `cloud_mcp` | 离线多平台分享链接提取与解析引擎，支持追踪参数清洗、SSRF 安全校验、OpenGraph/JSON-LD 元数据提取、标准化媒体卡片输 |
| 5 | `dev-runtime` (开发与运行时) | [`superai-code-subagent`](./superai-code-subagent/) | SuperAI 一次性编程子智能体 / SuperAI Code Subagent | `local_bridge` | 一次性无人值守编程子智能体协议，支持任务封装、非交互权限策略、工具白名单、轮次与令牌预算守护、安全诊断信封及可模拟运行器。 |
| 6 | `dev-runtime` (开发与运行时) | [`superai-hot-reload`](./superai-hot-reload/) | SuperAI 无损热重载 / SuperAI Hot Reload | `local_bridge` | 零依赖无损热重载规划与保护引擎，提供活跃会话保护围栏、插件模块依赖拓扑排序、受信任来源校验、快照回滚、健康与延迟探测及可交互控制面板。 |
| 7 | `docs-rendering` (文档与渲染) | [`superai-sheet-office`](./superai-sheet-office/) | SuperAI 协同表格办公 / SuperAI Sheet Office | `hybrid` | 协同电子表格与文档工作簿引擎，内置零风险 A1 公式递归下降求值器、隔离草稿工作树快照、单元格级语义差异对比、审阅批注流与 CSV/JS |
| 8 | `entertainment` (娱乐) | [`superai-pet-companion`](./superai-pet-companion/) | SuperAI 桌面伴宠 / SuperAI Pet Companion | `local_bridge` | 原创极简悬浮桌面伴宠，配备纯内联动画 SVG 吉祥物、八态生命值与衰减模拟、零食玩具虚拟钱包账本、智能体工作态镜像、拖拽边界钳制与双语互 |
| 9 | `git-code-review` (Git 与代码评审) | [`superai-code-review`](./superai-code-review/) | SuperAI 代码评审引擎 / SuperAI Code Review | `hybrid` | 独立多视角代码评审引擎：支持 Unified Diff 解析、Hunk 行号映射、多范围评审选择（staged/branch/PR/co |
| 10 | `identity-comms` (身份与通信) | [`superai-assistant-profile`](./superai-assistant-profile/) | SuperAI 助理档案 / SuperAI Assistant Profile | `hybrid` | 全局助理人格档案管理器，支持预设切换与自定义、系统提示前缀分段编译、失败关闭的对话提炼与去重记忆库，以及受运行状态保护的安全会话清理。 |
| 11 | `identity-comms` (身份与通信) | [`superai-persona-switcher`](./superai-persona-switcher/) | SuperAI 角色与风格切换器 / SuperAI Persona Switcher | `hybrid` | 纯 Python 标准库实现的会话内角色与语言风格切换器，以独立提示词层按会话切换人设而不改动工具、技能与模型，支持显式无角色保护、能力 |
| 12 | `identity-comms` (身份与通信) | [`superai-qq-companion`](./superai-qq-companion/) | SuperAI QQ 伙伴桥接 / SuperAI QQ Companion | `local_bridge` | 离线 OneBot v11 协议编解码器、CQ 消息段解析、私聊与群白名单权限分档、群聊回复节奏与防刷屏策略、提示词泄露清洗及可模拟会话 |
| 13 | `identity-comms` (身份与通信) | [`superai-qq-pro-bot`](./superai-qq-pro-bot/) | SuperAI 模块化增强伴聊引擎 / SuperAI Pro Companion Bot | `local_bridge` | 模块化 OneBot v11 伴聊引擎，内置沙盒权限扩展钩子注册表、多人格加权融合器、群私聊限频与合规防护、主动调度器与审计控制台。 |
| 14 | `memory` (记忆) | [`superai-cognitive-memory`](./superai-cognitive-memory/) | SuperAI 认知记忆图谱 / SuperAI Cognitive Memory | `hybrid` | 基于确定性规则的长期认知记忆图谱引擎，支持分层写入闸门、六要素知识卡片、验证态流转与依赖传播、知识飞轮固化、递归反思与预算装包召回。 |
| 15 | `memory` (记忆) | [`superai-layered-memory`](./superai-layered-memory/) | SuperAI 分层记忆 / SuperAI Layered Memory | `hybrid` | 零依赖分层记忆与可组合上下文视图引擎，覆盖工作、情景、语义与程序四层记忆，支持确定性编排策略、字符预算控制、实体关联检索以及可回测的技能 |
| 16 | `memory` (记忆) | [`superai-memory-graph`](./superai-memory-graph/) | SuperAI 记忆星图 / SuperAI Memory Graph | `hybrid` | 将结构化 Markdown 记忆档案与日志转化为可交互的星图与时间线星带，支持章内连线、跨日引用、稀有词桥接、全文检索与只读原文回溯。 |
| 17 | `models-accounts` (模型与账号接入) | [`superai-model-quota-hub`](./superai-model-quota-hub/) | SuperAI 模型配额接入中心 / SuperAI Model Quota Hub | `hybrid` | 多模态模型配额接入中心：默认关闭的文本/图像/视频开关、视觉与思考等级自动补全、5 小时/周/日图/日视频四窗口滑动配额追踪、指数退避限 |
| 18 | `notifications-integrations` (通知与集成) | [`superai-omnichannel-im`](./superai-omnichannel-im/) | SuperAI 全渠道消息网关 / SuperAI Omnichannel IM | `hybrid` | 支持微信、飞书、企微、钉钉、QQ、Telegram、WhatsApp、Slack、Discord 与 Matrix 十平台的零依赖全渠道 |
| 19 | `plugin-marketplace` (插件市场与管理) | [`superai-plugin-market`](./superai-plugin-market/) | SuperAI 插件市场 / SuperAI Plugin Market | `hybrid` | 零信任可视化插件市场，覆盖全部 23 个官方中文分类，提供双语检索、SemVer 2.0.0 更新检测、宿主兼容性预检及支持演练预览的装 |
| 20 | `remote-mobile` (远程与移动端) | [`superai-mobile-sync-bridge`](./superai-mobile-sync-bridge/) | SuperAI 移动端实时同步桥接 / SuperAI Mobile Sync Bridge | `local_bridge` | 局域网与组网实时同步桥接引擎，支持配对令牌轮换、恒定时间校验、事件流帧编解码、游标回放缓存、来源白名单与设备心跳限流。 |
| 21 | `remote-mobile` (远程与移动端) | [`superai-ssh-workspace`](./superai-ssh-workspace/) | SuperAI 远程工作区 / SuperAI SSH Workspace | `local_bridge` | 零依赖多主机远程工作区管理器，支持按会话隔离主机绑定、防越界远程文件树与编辑器、递归搜索、终端命令队列、统一差异对比以及可交互控制台界面 |
| 22 | `sessions-messaging` (会话与消息) | [`superai-billion-context`](./superai-billion-context/) | SuperAI 分层增量上下文引擎 / SuperAI Hierarchical Context Engine | `hybrid` | 免训练分层增量上下文压缩引擎，支持多级滚动摘要、固定轮次保护、令牌预算强制约束、摘要块按需展开及压缩比与回放指标统计。 |
| 23 | `skill-packs` (技能包) | [`superai-article-pipeline`](./superai-article-pipeline/) | SuperAI 深度长文流水线 / SuperAI Article Pipeline | `skill_md` | 多角色 T0–T9 深度长文写作流水线技能与纯标准库引擎，内置 12 类文类档案、三角证据验证、M 系列机械闸门、F1–F9 失败模式防 |
| 24 | `skill-packs` (技能包) | [`superai-skills-manager`](./superai-skills-manager/) | SuperAI 技能包管理器 / SuperAI Skills Manager | `local_bridge` | 面向本地 Agent Skills 的零信任管理引擎：支持渐进式 Frontmatter 解析、清单校验、同名覆盖冲突检测、非破坏性启停 |
| 25 | `themes-appearance` (主题与外观) | [`superai-theme-aurora`](./superai-theme-aurora/) | SuperAI 极光霓虹主题 / SuperAI Aurora Theme | `local_bridge` | 原创极光翠绿主题引擎，提供 3 套配色预设、WCAG 2.1 对比度审计、主色相协调算法、开屏动画时间线校验、CSS/JSON 令牌导出 |
| 26 | `tools-capabilities` (工具与能力) | [`superai-media-ffmpeg`](./superai-media-ffmpeg/) | SuperAI 音视频流水线规划器 / SuperAI Media FFmpeg Planner | `local_bridge` | 纯标准库 FFmpeg 兼容音视频流水线规划器，提供防注入参数数组构建、滤镜图编译、时间码解析、总览图分格规划、源文件覆写保护与干跑安全 |
| 27 | `ui-enhancements` (UI 增强) | [`superai-pro-sidebar`](./superai-pro-sidebar/) | SuperAI 增强侧边栏工作台 / SuperAI Pro Sidebar | `local_bridge` | 按会话隔离的增强型侧边栏工作台，集成虚拟文件树、防穿越编辑缓冲、行级差异对比、任务清单、侧聊队列、可扩展标签/预览器注册表及极简黑白界面 |
| 28 | `usage-billing` (用量与计费) | [`superai-context-meter`](./superai-context-meter/) | SuperAI 上下文计量器 / SuperAI Context Meter | `hybrid` | 零依赖上下文计量引擎，提供多维度 Token 构成拆解、逐轮演化曲线、成本与缓存命中估算、膨胀检测与剪枝建议，以及独立可交互仪表盘界面。 |
| 29 | `vision-multimodal` (视觉与多模态) | [`superai-image-studio`](./superai-image-studio/) | SuperAI 多渠道图像工作台 / SuperAI Image Studio | `hybrid` | 多渠道图像工作台引擎，内置可插拔请求塑形适配器、无限节点画布、批注提示词卡片、模板库、电商套图规划器与画布技能流水线。 |
| 30 | `vision-multimodal` (视觉与多模态) | [`superai-live-screen`](./superai-live-screen/) | SuperAI 实时视屏分析 / SuperAI Live Screen | `local_bridge` | 零依赖实时画面帧差检测与拼图引擎，支持 HSV/SSIM/MAD 差异评分、暗场亮度归一、自适应关键帧门控、去重、阈值调优与拼图排布，并 |
| 31 | `vision-multimodal` (视觉与多模态) | [`superai-vision-router`](./superai-vision-router/) | SuperAI 视觉路由引擎 / SuperAI Vision Router | `hybrid` | 面向多模态视觉任务的零信任路由引擎：支持严格本地隐私开关、延迟加权与能力感知降级链、分后端熔断器、结构化故障分类及纯标准库像素裁剪、色板 |
| 32 | `voice-audio` (语音与音频) | [`superai-local-tts`](./superai-local-tts/) | SuperAI 本地语音合成桥 / SuperAI Local TTS | `local_bridge` | 面向本地语音合成引擎的零信任连接器与协议引擎：支持通用 HTTP/JSONL 报文构建、IndexTTS 2.5 与 GPT-SoVIT |
| 33 | `voice-audio` (语音与音频) | [`superai-voice-clone-tts`](./superai-voice-clone-tts/) | SuperAI 音色克隆与朗读工坊 / SuperAI Voice Clone TTS Studio | `hybrid` | 双模式音色克隆与云端兼容朗读规划器，内置 Markdown 清洗、缩写保护分句、参考音频质检、情感韵律标记、LRU 音频缓存索引及极简黑 |
| 34 | `voice-audio` (语音与音频) | [`superai-voice-suite`](./superai-voice-suite/) | SuperAI 语音套件 / SuperAI Voice Suite | `hybrid` | 统一 TTS 合成规划与 ASR 转写信封工具箱，提供 SRT/VTT 字幕导出、工作区路径防越界守卫以及线程安全的并发输出槽位队列。 |
| 35 | `workflow-automation` (工作流与自动化) | [`superai-aidrama-studio`](./superai-aidrama-studio/) | SuperAI 短剧工坊 / SuperAI Short-Drama Studio | `hybrid` | 结构化八阶段 AI 短剧制片工作台，覆盖构想、总纲、资产与造型锁、分集、分镜、多方言提示词编译、生产台账与确定性硬校验质检。 |
| 36 | `workflow-automation` (工作流与自动化) | [`superai-comic-theater`](./superai-comic-theater/) | SuperAI 漫剧剧场 / SuperAI Comic Theater | `hybrid` | 纯 Python 标准库实现的 ComfyUI 兼容漫剧与视频工作流剧场引擎，支持工作流 DAG 校验、语义槽位解析、提示词预设编译、确 |
| 37 | `workflow-automation` (工作流与自动化) | [`superai-task-driver`](./superai-task-driver/) | SuperAI 任务推进器 / SuperAI Task Driver | `hybrid` | 提供建设性任务推进教练角色、失败升级策略、验收循环状态机、四权分立防捷径门禁、交付证据核验以及实时角色状态卡片。 |
| 38 | `wsl-windows-interop` (WSL 与 Windows 互操作) | [`superai-win-computer-use`](./superai-win-computer-use/) | SuperAI 桌面自动化桥接 / SuperAI Windows Computer Use | `local_bridge` | 安全的 Windows 桌面自动化规划桥接引擎，支持界面元素树查询、运行时 ID 时效缓存、多屏 DPI 坐标缩放、OCR 框匹配、截图 |
| 39 | `wsl-windows-interop` (WSL 与 Windows 互操作) | [`superai-windows-mcp`](./superai-windows-mcp/) | SuperAI Windows MCP 桌面桥接 / SuperAI Windows MCP Bridge | `local_bridge` | 纯 Python 标准库实现的零信任 Windows 桌面自动化 MCP 桥接引擎，支持默认关闭硬开关、按会话懒加载暴露工具、风险分级权 |
| 40 | `wsl-windows-interop` (WSL 与 Windows 互操作) | [`superai-wsl-workspace`](./superai-wsl-workspace/) | SuperAI WSL 工作区引擎 / SuperAI WSL Workspace | `local_bridge` | 纯标准库 WSL 工作区互操作引擎，支持长驻发行版代理 RPC 帧编解码（JSONL/长度前缀）、POSIX/挂载盘/UNC 双向路径转 |

---

## Quick Start / 快速使用

```bash
git clone https://github.com/superai-fan/superai-flagship-plugins.git
cd superai-flagship-plugins/<plugin-slug>
python -m src.<module_name> --list-tools
pytest -q
```

## License / 许可证

All 40 plugins in this flagship collection are released under the [MIT License](./LICENSE).
