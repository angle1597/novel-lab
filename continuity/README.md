# continuity：两书连贯性审查

- `check.py`：抽取（免费模型逐章抽人物生死/伤残/官职/所在地、当下出场人物、重大事件、规则、阳寿节点，抽查 3 段打通顺分）→ 检查 → 报告与修稿队列。
- `state_<书>.json`：状态台账。`chapters` 逐章抽取缓存（按正文指纹，正文变了才重抽）；`ledger` 由缓存逐章累加的当前台账；`seed` 读自现有账本（大唐 `novel/facts.json`、`novel/tracking/ledger.md`、`work/cfg.py` 的 ONCE_EVENTS/HIST_DEAD/LATER_PLACES；wuye `novel/facts.md` 的 LEDGER_JSON）；`confirm` 模型确认结果缓存；`last_check` 上次检查。
- 检查项：死人复活（回忆/尸体/梦境/鬼魂残影除外，模型确认）、同一人死两次、重大事件/战役/攻城相隔≥3章重演、已攻克之地又“初次攻打”、规则作废后又生效、与细纲卷目标顺序冲突、通顺度（病句/不接/指代不清）。
- 规矩：每条问题必须有逐字原文，脚本去掉空白和标点后校验在章里才算。
- `report_<书>.md`：本次结果 + 累计未解决。`state/queue_<书>.json`：问题章（严重度≥中，或同章≥2条通顺问题）→ 修稿问题单。
- 接入：`hook.py`。大唐 `datang/work/cont.py` 同步进 `work/state/repair/NNN.json`（reason“连贯性审查”），`review.py` 把问题单放进修稿；wuye `work/queue_status.py: cont_pending` 让复核重修，`review.py` 带问题单。同一版问题单每章最多修 2 次。
- 工作流 `.github/workflows/continuity.yml`：每小时 :20 跑；手动可指定 `range`、`full`。
