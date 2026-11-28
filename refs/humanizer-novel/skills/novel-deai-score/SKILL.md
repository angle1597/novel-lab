---
name: novel-deai-score
description: 网文AI味检测评分。输入中文网文文本，输出去味指数（0-100）、三项硬指标与可对账扣分明细（breakdown）。用于润色前后对比、定点重写依据、质量门判定。纯本地计算，不调用任何 LLM。
---

# novel-deai-score：网文 AI 味检测评分

对中文网文文本做确定性 AI 味评分。同一段文本永远得到同一个分数（可复现），
每个扣分点都能指认规则、位置与原文片段（可对账）。

## 用法

```bash
node engine/cli.js <文本文件路径> [--model deepseek|gpt|claude|qwen]
```

- `--model` 可选：传入源模型时按该模型特征加权（其他规则低权重兜底），不传则全规则均权。
- 输出 JSON，字段：
  - `index`：去味指数 0-100（越高越干净）
  - `hard_metrics`：p_ai_density（特征命中密度）/ modifier_density（修饰词密度）/ sentence_length_cv（句长变异系数）
  - `breakdown`：扣分明细数组（rule_id、category、sentence_index、snippet、points）
  - `rules_version`：规则库版本戳

## 工作方式

1. 把待评分文本存为临时文件（UTF-8）。
2. 执行上方 CLI 命令（在 skill 目录内，或使用绝对路径）。
3. 读取 JSON：向用户报告指数与 top 扣分点；若用于润色质量门，按 index 与阈值比较。

规则库版本：`ec18265c`（34 条规则，生成于 2026-10-12T03:08:41.905Z）。
版本变化会导致分数口径变化，跨版本对比需说明。

## 长文本模式（> 20000 字自动启用）

超过 20000 字（去空白）的文本不再报错，自动切换为分块评分：

- 按句边界切成 ~15000 字的块（不重叠），每块独立跑短文本管线，逐块得分在
  `longtext.chunks` 里形成热力图（可用于定位"第几章开始 AI 味陡增"）。
- `index` 为全量聚合后的表层指数（与短文本同一公式）；
  `index_overall` 在其上叠加结构罚分（上限 20 分）。
- 三个长文本专属结构特征（罚分明细在 `longtext.structure.penalties`）：
  - `uniformity`：块间得分过于均匀且均值偏低 → 模板化节奏嫌疑；
  - `motif`：数字/数字词母题高频复现（如同一数字出现 ≥4 次）→ AI 数字韵脚嫌疑；
  - `isomorphism`：章节（第X章/---分隔）长度过于均匀且收尾句式雷同 → 章节模板嫌疑。
- 报告时建议把 `index`（表层）与 `index_overall`（含结构）分开展示，
  两层信号可能背离（词面干净但骨架模板化）。
- 结构特征常数为初值，未经长文本标注语料校准，跨样本比较需谨慎。

## LLM 结构评审（可选，`--llm-judge`）

在确定性评分之上叠加 LLM 对宏观结构的评审（叙事框架工整度/主题口播度/对话说明书度/节奏同构度）：

```bash
DEAI_LLM_API_KEY=sk-xxx node engine/cli.js <file> [--llm-judge]
```

- 配置走环境变量：`DEAI_LLM_API_KEY`（必需）、`DEAI_LLM_BASEURL`、`DEAI_LLM_MODEL`（默认 deepseek-chat）。
- 未设 key 时自动降级为纯确定性评分（stderr 提示，输出 `llm_judge.skipped`），管线不中断。
- **可审计承诺**：每个维度必须给逐字证据，引擎做包含校验，编造证据的维度作废（`rejected_dimensions`），
  罚分只计已验证维度；无任何已验证维度时不罚。
- 长文本为两级评审：级1 对抽样块（确定性等距，最多 4 块）评证据，级2 综合全局。调用次数 = 抽样块数 + 1。
- 输出 `llm_judge`：dimensions（含 evidence/note/evidence_verified）、avg_score、penalty（gate=8 分、封顶 15）、
  `prompt_version`、model、degraded 状态。`index_overall` = 表层分 − 确定性结构罚分 − LLM 罚分。
- LLM 层是概率判断（温度 0，但模型非确定性），与规则层的可复现承诺不同层级，报告时分开陈述。

## 校准工具

```bash
node engine/eval/calibrate.mjs <语料目录> [--feature index|index_overall]
```

- 语料目录：`<dir>/ai/*.txt`（已知 AI 生成）、`<dir>/human/*.txt`（已知人写）。
- 输出两组分数分布、Cohen's d、rank-AUC 与解读（≥0.8 可分 / 0.65-0.8 弱可分 / <0.65 不可分）。
- 权重调整流程：改 `engine/config/weights.json` 的 `longtext` 段 → 重跑校准 → 看 AUC 变化。
