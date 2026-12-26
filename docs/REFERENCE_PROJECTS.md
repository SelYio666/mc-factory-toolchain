# 可复用项目与参考边界

本文件记录 MC-Factory Toolchain 可以借鉴的公开项目，以及当前决定采用的集成方式。这里只引用接口、目录组织和工作流做参考，没有把外部源码或素材复制进本仓库。

## 推荐顺序

| 项目 | 适合复用的部分 | 当前接入方式 | 许可证边界 |
| --- | --- | --- | --- |
| [NeoForgeMDKs/MDK-1.21.1-ModDevGradle](https://github.com/NeoForgeMDKs/MDK-1.21.1-ModDevGradle) | 1.21.1 模组工程布局、Gradle 运行任务、资源目录和 GitHub Actions | 作为 `templates/neoforge-1.21.1` 的结构参考。后续只生成用户自己的 `mod_id`、包名和资源 | 模板与 NeoForge 的许可和 Minecraft 映射条款需要随生成项目保留 |
| [neoforged/ModDevGradle](https://github.com/neoforged/ModDevGradle) | `client`、`server`、`data`、GameTest 运行配置和开发期依赖处理 | 作为模板构建脚本的上游参考，不复制 Gradle 插件源码 | LGPL-2.1。只使用插件和文档时，核心工具链继续保持 MIT |
| [NeoForge GameTest 文档](https://github.com/neoforged/Documentation/blob/main/docs/misc/gametest.md) | 结构模板、测试函数、批次运行和 CI 运行思路 | 用 `tools/gametest_report.py` 接收 JUnit、JSON 和日志结果，再写入发布回执 | 只实现本项目自己的测试代码和报告格式 |
| [NeoForge Test Framework](https://github.com/neoforged/NeoForge/blob/26.4.x/docs/TESTFRAMEWORK.md) | 测试状态、失败消息、客户端同步和手动确认测试的组织方式 | 作为后续实体技能、骑乘、多人同步验收的测试设计参考 | 不嵌入 NeoForge 测试框架源码 |
| [GeckoLib](https://github.com/bernie-g/geckolib) | Blockbench 骨骼动画、缓动、粒子和音效关键帧、动画事件 | 作为可选 NeoForge 运行时依赖和导出适配器的参考 | MIT。若用户项目选择依赖 GeckoLib，需要在生成项目中明确声明依赖 |
| [MMD-Blender/blender_mmd_tools](https://github.com/MMD-Blender/blender_mmd_tools) | PMX、PMD、VMD、VPD 导入导出，以及材质、刚体和相机编辑 | 保持为外部 Blender 适配器。工具链只读取适配器输出的标准化清单 | GPLv3。不能把插件源码或其派生代码直接放进 MIT 核心 |

## 已落地的复用点

- 发布回执已经预留 `gamecheck` 工件。`tools/gametest_report.py` 可以把 NeoForge 或 CI 的测试结果转换成带 SHA-256 的 `GAME_TEST_REPORT.json`，`tools/run_gametest.py` 负责执行外部 GameTest 任务并在命令失败后继续尝试生成报告。
- 角色、武器、技能和动画检查复用了仓库现有 JSON Schema 的字段约束，避免把外部项目的运行时代码引入内容检查器。
- PMX/VMD 素材审计保持独立。新增的 `tools/model_manifest.py` 复用审计结果，输出骨骼、材质、刚体、关节、IK 和 VMD 动作轨道数量，不把 MMD Tools 源码写入 MIT 核心。

## 暂不直接复用

- 崩坏三角色模型、贴图、动作和音效。它们通常有单独的作者授权和二次分发限制，不能因为原始压缩包可以下载就写入公开仓库。
- GPL 项目的源码。可以通过独立工具、文件格式和命令行协议连接，不能直接复制到 MIT 核心。
- 社区项目中的固定 Minecraft、NeoForge 或 JDK 版本。版本号需要以目标模组和上游 MDK 的匹配关系为准。

## 下一步实现顺序

1. 已添加 `tools/neoforge_template.py`，覆盖 Java 21、资源目录、数据生成和 GameTest 入口。
2. 让生成项目的 GameTest 任务自动调用 `tools/run_gametest.py`，并用 `--require-gamecheck-pass` 在报告不是 `PASS` 时阻断发布回执创建。
3. 已添加 `tools/model_manifest.py`，输出 PMX/VMD 标准化模型清单，并在严格模式下阻断未解析或有审计问题的素材。
4. 增加 GeckoLib 可选导出适配器，并用同一套动画检查 Schema 验收导出结果。
