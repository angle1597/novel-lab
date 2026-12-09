# qiusheng：第三本《全民求生：我的领地是座游乐园》免费模型流水线

书名、章数、分卷、字数、红线、设施表、台账规则只在 `book.json`（改书名只改 `title`）。与 `datang/`、`wuye/` 完全独立。

- `novel/种子简报.md`、`00-定位.md`、`01-设定集.md`、`02-总纲.md`（八卷+卷一节拍+各卷分卷节拍）、`05-反AI味手册.md`：开书时 Hark 手写定稿（2026-12-09）。`work/bible.py` 只做校验，缺/不合格才用免费模型补。
- `novel/facts.md`：事实账本 + 领地台账（机读 JSON 在末尾注释）；`novel/state.md`：逐章台账表（设施等级、升级、获得/支出、员工、威胁、用电、资源存量）。由 `work/ledger.py` 维护和校验：升级只能+1级、不超卷上限、成本自动扣、每人每天吃喝自动扣、资源不能为负、用电不超配电房容量、员工上限、威胁上限、天数不倒退、退场角色不复出、一次性事件不重复。
- `work/autowrite.py --skeleton-all`：每20章骨架（一章一行8栏）+ 逐章台账，脚本校验 + 模型对照总纲复核，最多4次，收最优稿，问题进 `novel/outline/review_queue.skeleton.md`。
- `work/autowrite.py --details-all --vol K`：按骨架给卷K补齐细纲（每章：设施/爽点及打断点/章尾钩子类型等16栏），写 `novel/outline/volK.md`。
- `work/autowrite.py --vol K`：正文（write 模式）。**须 `qiusheng/WRITE_ENABLED` 存在才会写**——要等《诡异小区》写完、Hark 确认后再建，避免抢免费额度。
- `work/llm.py`：只用 Z.ai glm flash → Gemma → Groq → 魔搭 → OpenRouter :free；不用 Gemini Flash/Flash-Lite。
- 原创禁区：`originality/禁区.qiusheng.md`（开书撞车检查结论）。
- 工作流：`.github/workflows/qiusheng.yml`，`mode=bible|outline|write`。
- 停止：在 qiusheng/ 下建 `STOP` 文件。

## 省心架构 v2（2026-12-09 起，详见项目 research/省心架构v2.md）
- 账：`work/ledger.py autofix` 代码修资源账（模型只写发生了什么，数字由脚本补；补的进项记 gain_fix，写章时提示交代来路）。修正记录 `novel/outline/ledger_fix.md`。
- 审：`work/outline_audit.py` 纯代码剧情审 → `novel/outline/hold.volK.json`；`audited.volK` 标记该卷审过。
- 修：`mode=repair` 逐章重做 hold 章，3轮（第3轮换模型族），不过放行记 `novel/outline/待精修细纲.txt`。
- 写：hold 章前停；单次初稿太短改分场逐场写；3轮修不过换模型族重来；再不过进待精修、继续往下写；修稿变差自动退回。
- 第121–320章旧骨架/细纲质量差（175章章名是钩子类型名、事件套话），已移到 `novel/outline/_old_v1/`，由 outline 模式按新提示重生。

## 状态先行（2026-12-10 起，新底座核心，详见项目 research/状态先行设计.md）
- `state/deltas/NNN.json` 每章状态变更（异族模型抽、引文脚本核对）是唯一源头；`state/ledger.json` 重放快照；`state/对账报告.md`、`repair_queue.json` 硬规则问题与修稿队列。
- 写章：写前 `slice_for` 状态切片进提示；原门禁全过后 `state_rounds` 抽变更校验，最多 3 次，合法才落章落账，不合法打回或标待精修。
- `work/state_eval.py` 埋 10 个错测召回（`eval/召回报告.md`），≥80% 才由 qiusheng-state 工作流重建 WRITE_ENABLED。
