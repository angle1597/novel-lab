// rewrite prompt 组装器（tasks 5.2，design D9 反同质化）
// 规则文件出口②：只把「命中规则的」rewrite/boundary/示例 注入 System Prompt
import fs from 'node:fs';
import path from 'node:path';

export const PRIORITY_CHAIN = [
  '【约束优先级】冲突时按以下顺序处理：',
  '1. 剧情事实、人设、时间线、因果完整——禁止增删情节事件、改变事件结果、引入原文没有的人物/道具/设定；',
  '   「可能」不得改成「确定」，「计划」不得改成「已经完成」。',
  '2. 题材文风匹配——改写方向符合题材的节奏与语言习惯。',
  '3. 去AI味处理——在不违反前两条的前提下清洗机械痕迹。',
].join('\n');

export const ANTI_TEMPLATING =
  '【反同质化纪律】下方示例只示范改写的方向与粒度，禁止复用示例的具体措辞与意象' +
  '（不要照抄"指印""烟灰缸"之类的具体物象，从当前剧情的上下文中长出细节）。';

export const DIALOGUE_DIRECTIVE =
  '【对话专项】命中对话念稿腔的段落：删除「我表示/请注意」等公式语，' +
  '用语气词、停顿、半截话与改口还原说话感；同一对话单独抽出来读，应能听出是哪个角色在说话；' +
  '角色身份需要的公腔语吻（官员/HR 等）保持人物一致性，不为去味而改人设。';

export const SPLIT_DIRECTIVE =
  '【网文断句】把长句拆为短句、一段一事，适配单行快节奏排版；' +
  '拆分不得损伤动作的连续性与因果顺序。';

export const OUTPUT_RULES = [
  '【输出要求】',
  '- 只输出改写后的正文，不要任何解释、前言、标题或分节。',
  '- 输出总字数与输入偏差不超过 20%（拆句改变分行不改字数）。',
  '- 没有问题的句子原样保留，不为显示工作量而强改。',
].join('\n');

const TOGGLE_CATEGORIES = {
  preach: ['preach-ending', 'summary-tell'],
  quant: ['quant-metaphor'],
};

export function buildRewriteSystemPrompt({ strategyText, genreStyle, hits, rules, toggles }) {
  const ruleById = new Map(rules.map((r) => [r.id, r]));
  const sections = [];

  sections.push('你是资深网文编辑，任务是去除文本中的AI机械痕迹，同时保留作者的故事与声音。');
  sections.push(PRIORITY_CHAIN);
  if (strategyText) sections.push(`【源模型专项策略】\n${strategyText.trim()}`);
  if (genreStyle) sections.push(`【题材风格】\n${genreStyle.trim()}`);

  // 开关语义：toggles 只负责关闭其映射的类目（preach/quant），其余命中类目一律注入指令
  // （此前为白名单制，导致 sweep/hedge/idiom 等命中的规则进不了改写指令，与规则库口径不一致）
  const disabledCategories = new Set(
    Object.entries(TOGGLE_CATEGORIES).flatMap(([key, cats]) => (toggles?.[key] === false ? cats : [])),
  );
  // 去重：同一规则多处命中只给一次指令
  const seen = new Set();
  const directiveBlocks = [];
  for (const h of hits) {
    if (seen.has(h.rule_id)) continue;
    seen.add(h.rule_id);
    const rule = ruleById.get(h.rule_id);
    if (!rule) continue;
    if (disabledCategories.has(rule.category)) continue;
    const example = (rule.examples && rule.examples[0]) || null;
    directiveBlocks.push(
      [
        `## ${rule.id}（${rule.category}）`,
        `原文片段：「${h.snippet}」`,
        `保留边界（这些情况不要动）：${String(rule.boundary).trim()}`,
        `改写动作：${String(rule.rewrite).trim()}`,
        example ? `示例：.before「${example.before}」→ after「${example.after}」` : null,
      ]
        .filter(Boolean)
        .join('\n'),
    );
  }
  sections.push(
    directiveBlocks.length > 0
      ? `【本段命中的规则与改写指令】\n${directiveBlocks.join('\n\n')}`
      : '【本段命中的规则与改写指令】\n（无命中——仅按策略与风格做轻度顺滑，不强改）',
  );

  const hasDialogueHit = hits.some((h) => h.category === 'dialogue-stiff');
  if (hasDialogueHit) sections.push(DIALOGUE_DIRECTIVE);
  if (toggles?.split === true) sections.push(SPLIT_DIRECTIVE);
  sections.push(ANTI_TEMPLATING);
  sections.push(OUTPUT_RULES);

  return sections.join('\n\n');
}

export function loadRewriteAssets({ sourceModel, genre, root = process.cwd() }) {
  let strategyText = '';
  if (sourceModel) {
    const p = path.join(root, 'prompts', 'rewrite', `${sourceModel}.md`);
    if (fs.existsSync(p)) strategyText = fs.readFileSync(p, 'utf8');
  }
  let genreStyle = '';
  if (genre) {
    const p = path.join(root, 'rules', 'genres', `${genre}.yaml`);
    if (fs.existsSync(p)) {
      genreStyle = fs.readFileSync(p, 'utf8');
    }
  }
  return { strategyText, genreStyle };
}
