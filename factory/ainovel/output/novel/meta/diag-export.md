# diag-export

> 生成时间 2026-12-09 12:38:29 · linux/amd64
> ⚠️ 已脱敏：小说正文 / prompt / 思考已移除，仅保留行为骨架。可直接贴到 issue。

## 1. 环境

- 阶段 `writing` / flow `writing` · 章节 0/72 · 字数 0
- 规划 `long`
- architect_long-002 → `openai` / `gemini-3.5-flash-lite`
- writer-ch01 → `openai` / `gemini-3.5-flash-lite`

## 2. 诊断发现（运行时）

未发现运行时异常。

## 3. 运行时信号

- 当前 step `chapter:1.consistency_check`
- 日志错误分类：rate_limit ×12
- 日志 error ×8 · warn ×29

## 4. 行为骨架尾巴（末 14 条）

```
[writer-ch01/user] text<sha=2c672edb>
[writer-ch01/assistant] novel_context{chapter: 1}
[writer-ch01/tool] text<sha=83cd3777>
[writer-ch01/assistant] plan_chapter{chapter: 1, conflict: <redacted len=79 sha=8d161f9a>, evaluation_focus: <redacted array len=336>, forbidden_moves: <redacted array len=163>, goal: <redacted len=43 sha=a2ac0695>, hook: <redacted len=40 sha=97fb1dfa>, required_beats: <redacted array len=361>, title: <redacted len=4 sha=8c59f41f>}
[writer-ch01/tool] text<sha=4abb0c5c>
[writer-ch01/assistant] draft_chapter{chapter: 1, content: [session_compact: 第1章正文 2020字 | 见 drafts/01.draft.md], mode: "write"}
[writer-ch01/tool] text<sha=dcbcea21>
[writer-ch01/assistant] read_chapter{source: "draft"}
[writer-ch01/tool] err: "chapter is required"
[writer-ch01/assistant] read_chapter{chapter: 1, source: "draft"}
[writer-ch01/tool] text<sha=dc215b69>
[writer-ch01/assistant] check_consistency{chapter: 1}
[writer-ch01/tool] text<sha=28e08d46>
[writer-ch01/user] text<sha=2c672edb>
```

## 5. 脱敏自检

- 打码文本块 14 处 · 正文出包 0 处
- 数据源：sessions/agents/writer-ch01.jsonl · sessions/agents/architect_long-002.jsonl · logs/headless.log (尾部)
