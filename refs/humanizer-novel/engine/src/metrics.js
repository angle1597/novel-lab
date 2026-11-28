// 统计指标（tasks 3.5）：句长变异系数、修饰词密度计数
import { inDialogue } from './dialogue.js';

export function sentenceCv(sentences) {
  if (!sentences || sentences.length === 0) return 0;
  const lengths = sentences.map((s) => s.length);
  const mean = lengths.reduce((a, b) => a + b, 0) / lengths.length;
  if (mean === 0) return 0;
  const variance = lengths.reduce((acc, l) => acc + (l - mean) ** 2, 0) / lengths.length;
  return Math.sqrt(variance) / mean;
}

// 修饰词命中计数：对话内不计（与通用规则同一豁免口径，spec 冻结条款）
export function countModifierHits(text, words, dialogueSpans) {
  let count = 0;
  for (const word of words) {
    let idx = text.indexOf(word);
    while (idx !== -1) {
      if (!inDialogue(idx, dialogueSpans)) count++;
      idx = text.indexOf(word, idx + word.length);
    }
  }
  return count;
}
