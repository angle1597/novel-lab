// diff 生成（tasks 6.4）：句子级 LCS 对齐，逐处修改对齐 rule_id 与人可读理由
// hits: matchRules 在原文上的命中（sentence_index 即原句序号），用于改动归因
import { splitSentences } from './segment.js';

function lcsTable(a, b) {
  const dp = Array.from({ length: a.length + 1 }, () => new Array(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      dp[i][j] = a[i].text === b[j].text ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }
  return dp;
}

export function buildDiff(originalText, finalText, hits) {
  const a = splitSentences(originalText);
  const b = splitSentences(finalText);
  const dp = lcsTable(a, b);

  const ops = [];
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i].text === b[j].text) {
      i++; j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      ops.push({ type: 'remove', sentences: [{ ...a[i], idx: i }] });
      i++;
    } else {
      ops.push({ type: 'add', added: [b[j]] });
      j++;
    }
  }
  while (i < a.length) { ops.push({ type: 'remove', sentences: [{ ...a[i], idx: i }] }); i++; }
  while (j < b.length) { ops.push({ type: 'add', added: [b[j]] }); j++; }

  // 合并相邻的 remove/add 为一个 replace 块
  const diffs = [];
  let k = 0;
  while (k < ops.length) {
    if (ops[k].type !== 'remove' && ops[k].type !== 'add') { k++; continue; }
    const removed = [];
    const added = [];
    while (k < ops.length && ops[k].type !== 'equal') {
      if (ops[k].type === 'remove') removed.push(...(ops[k].sentences || []));
      else added.push(...(ops[k].added || []));
      k++;
    }
    if (removed.length === 0 && added.length === 0) continue;
    const removedIdx = new Set(removed.map((s) => s.idx));
    const hit = hits.find((h) => removedIdx.has(h.sentence_index));
    diffs.push({
      before: removed.map((s) => s.text).join(''),
      after: added.map((s) => s.text).join(''),
      rule_id: hit ? hit.rule_id : null,
      reason: hit
        ? `${hit.rule_id} 命中（片段「${hit.snippet}」），按改写动作处理`
        : '软改写重述（源模型专项策略与题材风格）',
    });
  }
  return diffs;
}
