# hani/work · 写作流水线

- 书名唯一来源：`book.json` 的 `title`（改书名只改这一处）。
- 工作流：`.github/workflows/hani-write.yml`（手动触发，参数 chapters / minutes；concurrency 组 hani-write，只占 1 路）。
- 单车道：`write.py` 每次只写“下一章”。写前读 `state/ledger_current.json`、04 时间线、人物生死/登场表、上一章末 500 字、本章细纲。
- 闸门：`gates.py`（排版硬指标、禁用词/套话、红线词、本章与跨章重复句、章末套路、oh-story 句式/退化扫描）→ `audit.py`（模型抽 JSON，代码比对账本/细纲数字/生死/时间/城与地/红线）。
- 不过就带问题清单改稿，最多 3 次；仍不过写 `state/BLOCKED.md`、存废稿到 `state/rejected/`，run 失败，不跳章。BLOCKED.md 存在时不再开写。
- 通过：正文 `hani/chapters/第NNN章.md`，更新 `state/ledger_current.json`、`state/progress.md`、`hani/novel/tracking/账本流水.md`、`写前卡.md`，每章一提交。
- 规划：`plan.py` 在“剩 5 章细纲”时生成后 10 章细纲（`hani/novel/outlines/*.json` + `09-细纲-生成.md`），同样代码校验节点/卷末值、简纲数字、生死、时间。
- 模型：`llm.py`，Z.ai glm-4.5-flash → Gemini Flash-Lite → Gemma 4 → Groq → 魔搭（每 job ≤10 次）；校账抽取优先 Gemini（与写手不同族）。
