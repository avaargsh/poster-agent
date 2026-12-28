# 历史阶段记录（只作为工程决策及教学材料）

这里归档 M1–M3b 开发阶段留下的设计解释、样本协议和练习。历史文档的“下一步”“尚未实现”“CI 只模拟”等说法是**写作当时的状态**，并不保证反映当前 `main` 的能力。

**先读：** [当前 README](../../README.md) 和 [文档索引](../README.md)。

| 归档文件 | 记录内容 |
| --- | --- |
| [learning-checklist.md](learning-checklist.md) | 最初的 M1 动手技能练习 |
| [m2a-brief-to-spec.md](m2a-brief-to-spec.md) | Brief 结构化编译初版，彼时尚无持久化 |
| [m2b-checkpoint.md](m2b-checkpoint.md) | 初次接入 LangGraph SQLite Checkpointer 与人工审批 |
| [m2c-reliability.md](m2c-reliability.md) | 单机幂等、UNKNOWN 与事件记录初版 |
| [m3a-acceptance.md](m3a-acceptance.md) | 首版 OCR/规则 Acceptance Gate |
| [m3b-evaluation.md](m3b-evaluation.md) | 手工 OCR 文本集与混淆矩阵设计 |
| [m3b-image-replay.md](m3b-image-replay.md) | 程序合成 PNG 的初次回放方案 |

历史文档保留是为了复盘架构取舍，并非继续按原步骤开发的建议。真实 OCR Linux 验证、CI 手动触发规则和价格空间检查，见当前文档。

## 已取代的画布实施草案

A2a、A2b 和 2026-11 的五份一次性派发计划不再保留在当前工作树。需要复盘时，可查看[原提交的实施计划](https://github.com/avaargsh/poster-agent/tree/04fbb0e0ac42a0b7554a540da1417e7accbf8459/docs/superpowers/plans)。保留了独立验收、设计规格与历史证据；当前行为以[产品文档](../README.md)为准。
