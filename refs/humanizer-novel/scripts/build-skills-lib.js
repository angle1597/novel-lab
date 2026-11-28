// skill 双形态生成（tasks 8.1-8.3，design D6）
// 规则库（唯一事实源）→ 渲染 SKILL.md + 打包自包含引擎（vendor 化 js-yaml，纯拷贝零安装）
import fs from 'node:fs';
import path from 'node:path';
import { loadRules } from '../engine/src/rules.js';

function cp(src, dest) {
  fs.mkdirSync(path.dirname(dest), { recursive: true });
  fs.copyFileSync(src, dest);
}

function cpRecursive(src, dest) {
  fs.mkdirSync(dest, { recursive: true });
  for (const e of fs.readdirSync(src, { withFileTypes: true })) {
    const s = path.join(src, e.name);
    const d = path.join(dest, e.name);
    if (e.isDirectory()) cpRecursive(s, d);
    else fs.copyFileSync(s, d);
  }
}

function copyEngine(skillDir, root) {
  const engineDir = path.join(skillDir, 'engine');
  cpRecursive(path.join(root, 'engine/src'), path.join(engineDir, 'src'));
  cp(path.join(root, 'engine/cli.js'), path.join(engineDir, 'cli.js'));
  cp(path.join(root, 'engine/config/weights.json'), path.join(engineDir, 'config/weights.json'));
  cp(path.join(root, 'engine/hard-filter.js'), path.join(engineDir, 'hard-filter.js'));
  // 钉死 ESM 模块类型（skill 目录独立于仓库，无继承的 package.json）
  fs.writeFileSync(path.join(engineDir, 'package.json'), JSON.stringify({ type: 'module', private: true }), 'utf8');
  return engineDir;
}

function firstLine(text) {
  return String(text).trim().split('\n')[0];
}

export function renderScoreSkillMd({ rulesVersion, generatedAt, ruleCount }) {
  return `---
name: novel-deai-score
description: 网文AI味检测评分。输入中文网文文本，输出去味指数（0-100）、三项硬指标与可对账扣分明细（breakdown）。用于润色前后对比、定点重写依据、质量门判定。纯本地计算，不调用任何 LLM。
---

# novel-deai-score：网文 AI 味检测评分

对中文网文文本做确定性 AI 味评分。同一段文本永远得到同一个分数（可复现），
每个扣分点都能指认规则、位置与原文片段（可对账）。

## 用法

\`\`\`bash
node engine/cli.js <文本文件路径> [--model deepseek|gpt|claude|qwen]
\`\`\`

- \`--model\` 可选：传入源模型时按该模型特征加权（其他规则低权重兜底），不传则全规则均权。
- 输出 JSON，字段：
  - \`index\`：去味指数 0-100（越高越干净）
  - \`hard_metrics\`：p_ai_density（特征命中密度）/ modifier_density（修饰词密度）/ sentence_length_cv（句长变异系数）
  - \`breakdown\`：扣分明细数组（rule_id、category、sentence_index、snippet、points）
  - \`rules_version\`：规则库版本戳

## 工作方式

1. 把待评分文本存为临时文件（UTF-8）。
2. 执行上方 CLI 命令（在 skill 目录内，或使用绝对路径）。
3. 读取 JSON：向用户报告指数与 top 扣分点；若用于润色质量门，按 index 与阈值比较。

规则库版本：\`${rulesVersion}\`（${ruleCount} 条规则，生成于 ${generatedAt}）。
版本变化会导致分数口径变化，跨版本对比需说明。

## 长文本模式（> 20000 字自动启用）

超过 20000 字（去空白）的文本不再报错，自动切换为分块评分：

- 按句边界切成 ~15000 字的块（不重叠），每块独立跑短文本管线，逐块得分在
  \`longtext.chunks\` 里形成热力图（可用于定位"第几章开始 AI 味陡增"）。
- \`index\` 为全量聚合后的表层指数（与短文本同一公式）；
  \`index_overall\` 在其上叠加结构罚分（上限 20 分）。
- 三个长文本专属结构特征（罚分明细在 \`longtext.structure.penalties\`）：
  - \`uniformity\`：块间得分过于均匀且均值偏低 → 模板化节奏嫌疑；
  - \`motif\`：数字/数字词母题高频复现（如同一数字出现 ≥4 次）→ AI 数字韵脚嫌疑；
  - \`isomorphism\`：章节（第X章/---分隔）长度过于均匀且收尾句式雷同 → 章节模板嫌疑。
- 报告时建议把 \`index\`（表层）与 \`index_overall\`（含结构）分开展示，
  两层信号可能背离（词面干净但骨架模板化）。
- 结构特征常数为初值，未经长文本标注语料校准，跨样本比较需谨慎。

## LLM 结构评审（可选，\`--llm-judge\`）

在确定性评分之上叠加 LLM 对宏观结构的评审（叙事框架工整度/主题口播度/对话说明书度/节奏同构度）：

\`\`\`bash
DEAI_LLM_API_KEY=sk-xxx node engine/cli.js <file> [--llm-judge]
\`\`\`

- 配置走环境变量：\`DEAI_LLM_API_KEY\`（必需）、\`DEAI_LLM_BASEURL\`、\`DEAI_LLM_MODEL\`（默认 deepseek-chat）。
- 未设 key 时自动降级为纯确定性评分（stderr 提示，输出 \`llm_judge.skipped\`），管线不中断。
- **可审计承诺**：每个维度必须给逐字证据，引擎做包含校验，编造证据的维度作废（\`rejected_dimensions\`），
  罚分只计已验证维度；无任何已验证维度时不罚。
- 长文本为两级评审：级1 对抽样块（确定性等距，最多 4 块）评证据，级2 综合全局。调用次数 = 抽样块数 + 1。
- 输出 \`llm_judge\`：dimensions（含 evidence/note/evidence_verified）、avg_score、penalty（gate=8 分、封顶 15）、
  \`prompt_version\`、model、degraded 状态。\`index_overall\` = 表层分 − 确定性结构罚分 − LLM 罚分。
- LLM 层是概率判断（温度 0，但模型非确定性），与规则层的可复现承诺不同层级，报告时分开陈述。

## 校准工具

\`\`\`bash
node engine/eval/calibrate.mjs <语料目录> [--feature index|index_overall]
\`\`\`

- 语料目录：\`<dir>/ai/*.txt\`（已知 AI 生成）、\`<dir>/human/*.txt\`（已知人写）。
- 输出两组分数分布、Cohen's d、rank-AUC 与解读（≥0.8 可分 / 0.65-0.8 弱可分 / <0.65 不可分）。
- 权重调整流程：改 \`engine/config/weights.json\` 的 \`longtext\` 段 → 重跑校准 → 看 AUC 变化。
`;
}

export function renderPolishSkillMd({ rules, rulesVersion, generatedAt, ruleCount }) {
  const summaryRows = rules
    .map((r) => `| ${r.id} | ${r.category} | ${r.severity} | ${firstLine(r.boundary)} |`)
    .join('\n');

  const details = rules
    .map(
      (r) => `### ${r.id}（${r.category}，${r.severity}）

- 识别线索：${r.patterns.map((p) => `\`${p.source}\``).join(' 或 ')}
- **保留边界（这些情况不要动）**：${String(r.boundary).trim()}
- 改写动作：${String(r.rewrite).trim()}${r.examples[0] ? `\n- 示例：改前「${r.examples[0].before}」→ 改后「${r.examples[0].after}」` : ''}`,
    )
    .join('\n\n');

  return `---
name: novel-deai-polish
description: 网文去AI味润色。按保留边界清洗AI机械痕迹（说教升华/量化比喻/华丽堆砌/成语套话/对话念稿腔），保留剧情事实与作者声音，输出Diff与修改理由。Agent 即 judge：由你按本说明自查边界并执行质量门。
---

# novel-deai-polish：网文去 AI 味润色（Agent 即 judge 形态）

> **形态差异声明**：本 skill 由你（Agent）执行改写与质量门判断——你就是 judge。
> 评分与硬过滤仍由打包引擎完成（确定性代码）。后端 API 形态的 judge 是独立 LLM 调用，
> 判定口径以本说明为准，两种形态语义一致。

## 编辑约束（约束优先级，冲突时按序处理）

1. **剧情事实、人设、时间线、因果完整**：禁止增删情节事件、改变事件结果、引入原文没有的人物/道具/设定；「可能」不得改成「确定」，「计划」不得改成「已经完成」。
2. **题材文风匹配**：改写方向符合题材节奏与语言习惯。
3. **去AI味处理**：在不违反前两条的前提下清洗机械痕迹。

对话专项：命中对话念稿腔时删除公式语、还原说话感（语气词/停顿/半截话），
但角色身份需要的公腔语吻（官员/HR 等人设）保持一致，不为去味而改人设。
反同质化纪律：示例只示范方向与粒度，**禁止复用示例的具体措辞与意象**，
细节必须从当前剧情上下文中长出来。

## 工作流程

1. **评分**：执行 \`node engine/cli.js <文本文件> [--model <源模型>]\`，读取 \`index\` 与 \`breakdown\`。
2. **逐条改写**：对照下方规则明细，只处理实际命中的规则；每条先读「保留边界」，
   边界情形（对话内/真实事实纠正/角色口吻）一律不动。没有问题的句子原样保留。
3. **复评**：再次执行评分 CLI。指数未提升或语义被改坏时，回退你的改写。
4. **输出**：交付改写稿 + Diff 对照（删除的套路句 vs 替换细节），每处修改附 rule_id 与理由。
5. **质量门**：改后指数仍低于 60（basic 档）时，仅对低分段落做第二轮定点改写；单轮提升不足 5 分即停。

## 规则摘要表（${ruleCount} 条，版本 ${rulesVersion}，生成于 ${generatedAt}）

| 规则 | 类别 | 严重度 | 保留边界（首行） |
|---|---|---|---|
${summaryRows}

## 规则明细

${details}
`;
}

export function buildSkills({ root = process.cwd(), outDir } = {}) {
  outDir = outDir ?? path.join(root, 'skills');
  const { rules, version: rulesVersion } = loadRules(path.join(root, 'rules', 'patterns'));
  const generatedAt = new Date().toISOString();

  // score skill：引擎 + patterns + models + wordlist
  const scoreDir = path.join(outDir, 'novel-deai-score');
  fs.mkdirSync(scoreDir, { recursive: true });
  copyEngine(scoreDir, root);
  cpRecursive(path.join(root, 'rules/patterns'), path.join(scoreDir, 'rules/patterns'));
  cpRecursive(path.join(root, 'rules/models'), path.join(scoreDir, 'rules/models'));
  cpRecursive(path.join(root, 'rules/wordlists'), path.join(scoreDir, 'rules/wordlists'));
  fs.writeFileSync(
    path.join(scoreDir, 'SKILL.md'),
    renderScoreSkillMd({ rulesVersion, generatedAt, ruleCount: rules.length }),
    'utf8',
  );

  // polish skill：引擎 + 全量规则 + 模型策略 prompt
  const polishDir = path.join(outDir, 'novel-deai-polish');
  fs.mkdirSync(polishDir, { recursive: true });
  copyEngine(polishDir, root);
  cpRecursive(path.join(root, 'rules'), path.join(polishDir, 'rules'));
  cpRecursive(path.join(root, 'prompts/rewrite'), path.join(polishDir, 'prompts/rewrite'));
  fs.writeFileSync(
    path.join(polishDir, 'SKILL.md'),
    renderPolishSkillMd({ rules, rulesVersion, generatedAt, ruleCount: rules.length }),
    'utf8',
  );

  return {
    score: { skillDir: scoreDir, rulesVersion },
    polish: { skillDir: polishDir, rulesVersion },
  };
}
