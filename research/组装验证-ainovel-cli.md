# 组装验证：ainovel-cli 当底座（第四本《都市种田·县城夜市》）

按 research/组装计划-2026-12-09.md 执行。本文件今晚做到哪写到哪，≥10章后补门禁对比和结论。

## 已装好的零件（12-09 晚）
| # | 零件 | 位置 | 状态 |
|---|---|---|---|
| 1 | 装引擎 | factory-ainovel.yml「装引擎」：v0.7.10 Linux_x86_64 + ainovel-cli_checksums.txt 校验 | 完成 |
| 2 | 接免费模型 | factory/ainovel/make_config.py → ~/.ainovel/config.json（不进仓库） | 完成 |
| 3 | 6小时上限 | timeout-minutes 340；run.sh 每20分钟提交 output/；315分钟或到目标章数停；同目录自动续写；rounds_left 自动再触发 | 完成 |
| 4 | 429/额度 | 先靠引擎自带重试+roles fallbacks；75分钟没新章判“卡住”显性失败，记最后一次429时间（runs/<run_id>.md） | 观察 |
| 5 | 番茄硬规矩 | factory/ainovel/.ainovel/rules/番茄.md | 完成 |
| 6 | 文风 | factory/ainovel/style/voice.md（workflow 复制到 ~/.ainovel/style/voice.md） | 完成 |
| 7 | 门禁 | tools/gate_ainovel.py | 完成 |
| 8 | 对比报告 | 本文件 | 进行中 |
| 9 | 监工接入 | 跑通后加进 supervisor 决策表 | 后做 |

## 模型分工（写评异族；第5轮起）
- 第5轮起：architect/writer = glm-4.7-flash → Groq gpt-oss-120b；editor = Groq → GLM；顶层（Arbiter）= Gemini gemini-3.5-flash-lite（key2）。下面是第3轮的旧分工：
- 顶层（Arbiter）与 architect：Gemini gemini-3.5-flash-lite（key2）→ 后备 key1 Flash-Lite、glm-4.7-flash、Groq gpt-oss-120b
- writer：gemini-3.5-flash-lite（key1）→ 后备 key2、glm、Groq（第3轮起不用 Flash）
- editor：Z.ai glm-4.7-flash → 后备 Groq、Gemini Flash-Lite
- 踩坑：12-09 本地试跑发现按“最新 flash”自动挑模型会挑到 gemini-omni-1.2-flash，它的免费档 limit: 0（每日/每分钟都是0），引擎会对同一模型反复重试而不是马上切后备。所以 make_config.py 只用仓库验证过的名字。

## 门禁口径（tools/gate_ainovel.py，每章硬项任一不过=不过）
漏引号｜“瞬间”0次｜字数2800–4300（去空白）｜长段超限（relayout 后>120字段≥3或任一>200）｜杂符号（##、**、---、项目符号、4个以上连续英文字母）｜原创性（竞品连续≥20字/合计≥40字、句级Dice≥0.75、本书跨章连续≥30字/合计≥250字）｜套路章末句。软项：人味分（tools/deai_metrics）。

## 基线：我们现有两本同口径（前30章，12-09 本地实测）
| 书 | 硬项通过 | 人味分均值 | 章均字数 | 主要不过 |
|---|---|---|---|---|
| 大唐前30 | 29/30（97%） | 96.7 | 3372 | 长段超限1 |
| 诡异小区前30 | 26/30（87%） | 97.9 | 3304 | 跨章重复2、杂符号1（**）、瞬间1 |
注：这两本前30章已经过多轮修稿，新底座比的是初稿，结论要打折看；另记我们初稿的速度与通过率（见后）。

## 试跑记录
（每轮的 runs/<run_id>.md 在 factory/ainovel/runs/，这里汇总）
- 第1轮 run 48285298782（12-09 18:50，目标3章）：装引擎、生成配置都过；开书 1 分钟后“僵局熔断”退出，0章。原因：内置 gemini 原生适配器发出的工具 schema 里有 "type": [列表]，Gemini 回 HTTP 400（Proto field is not repeating），400 不算可重试错误、也不切 fallbacks，Arbiter 连续5次裁定无进展后暂停。我们的 run.sh 正确判为“本轮没有新章”显性失败。修：Gemini 改走 OpenAI 兼容端点（type openai），清掉半成品 output/ 重开。
- 第2轮 run 48285690503（18:53）：规则归一化、启动裁定都通（Gemini OpenAI 兼容端点能用）；architect 第一次调用就报“thinking is only supported for reasoning chat models”——配置里 reasoning_effort=low，type openai 的适配器在本地拦下。修：配置不写 reasoning_effort。
- 第3轮 run 48286058340（18:57，手动取消于 19:18）：20分钟0章。headless.log 34 次 429，全是 gemini-3-flash 免费档“每天 20 次”用完（key1 白天被大唐 plan 用光）；而且 Arbiter（调度裁定）用顶层模型，对 429 原地重试 23 次不切 roles 后备 → 实际卡死。修：全程不用 Flash（每天才20次，扛不住 agent 式多次调用）；顶层/architect = key2 Flash-Lite，writer = key1 Flash-Lite，editor = GLM；卡住判定 75→45 分钟（下一轮起生效）。
- 第4轮 run 48289923873（19:17，续写第3轮存档）：断点续写本身正常（从存档接着派 architect）；但 Gemini 3 Flash-Lite 走 OpenAI 兼容端点做多轮工具调用时报 HTTP 400“Function call is missing a thought_signature”——Gemini 3 要求回传思维签名，ainovel-cli v0.7.10（最新版，main 分支到 11-28 也没修）不回传；原生适配器又有第1轮的 schema 400。**结论：Gemini 3 当不了 ainovel-cli 带工具的角色。** 1分钟后僵局熔断，0章。
- 第5轮（19:45 触发）：architect/writer = Z.ai glm-4.7-flash（后备 Groq gpt-oss-120b），editor = Groq（后备 GLM），Gemini Flash-Lite 只留给 Arbiter/规则归一化；清空 output 重开。
- 第5轮 run 48293454706（19:38–19:46）：Gemini 做 Arbiter 正常；GLM 真的开始干活了（architect 调到 novel_context 工具，用了 1.5 万 token），但 Z.ai 429（别的书也在用 GLM）→ 切 Groq → Groq 也限流 → 切回来时 Groq 拒收会话里 GLM 留下的 reasoning_content 字段（HTTP 400）→ 僵局熔断，0章。**同一个 agent 会话里不能跨厂商切换。**
- 第6轮（20:00 触发）：带工具的角色只用同厂商后备 glm-4.7-flash → glm-4.5-flash；editor 独立会话 Groq → glm-4.5-flash。target=3、next_target=30：3章验证过了工作流自动开 30 章阶段（每轮≤315分钟，最多再续3轮，跑完门禁打分）。
  - 20:21 第一次进度提交：**设定已落盘**（book.md 书名简介、characters、outline、layered_outline），说明 GLM 能驱动它的 architect 工具链；正文还没出。headless.log 29 次 429，全是 Z.ai 1302“请求频率超限”——游乐园 20:00 起也开了正文、同样优先用 Z.ai，两边抢同一个 key。
- 第7轮（12-09 20:40，用户：“测试的话就用配额多的模型就可以了”）：**不再用 Z.ai**（留给游乐园，两边不抢限流）。先搜现成方案：Google 文档 FAQ 给了跳过校验的占位签名 "skip_thought_signature_validator"，coder、siyuan、CopilotKit 等项目都这么补；Gemini 3 起即便 thinking minimal 也强制签名，2.5 Flash/Flash-Lite 可关思考不强制。做法：factory/ainovel/gproxy.py（本地中转，127.0.0.1:8787）——响应里的真签名按 tool_call id 缓存、下次回补，缺的补占位值；删掉跨厂商的 reasoning_content；429 时在“两个 key × Flash-Lite 候选（3.5-lite → 3.1-lite → 2.5-lite → 2.5-flash，按模型列表过滤）”之间同格式轮换，引擎只看见一个模型 auto-lite。architect/writer/顶层 = 中转，editor = Groq gpt-oss-120b（异族），后备回中转。本地用假上游测过：429 换 key、真签名回补、占位补齐、reasoning 删除都对。续写第6轮 GLM 落盘的设定，target=3。
  - 第7轮修1 run 48303581999（20:38，1分钟退出，0章）：**中转生效**——writer 已经能用 Gemini 3.5 Flash-Lite 做工具调用（没再出 thought_signature 400）；退出原因是候选里的 gemini-2.5-flash-lite 对新用户已下线（404），3.5-lite 两个 key 429、3.1-lite 503，最后把 404 交回引擎 → 失败裁定暂停。修：候选只留 3 系（3.5-lite → 3.1-lite → 3-flash 垫底）；404 整轮跳过、交回引擎时改成 429；每日额度 429 冷却1小时、每分钟 429 冷却60秒；全部冷却时最多等 8 轮再交回；中转日志存 runs/<run_id>-gproxy.log。
  - 20:40 起被 GitHub 账号拦住：git push 报 “You must verify your email address”（403），之后两次触发 factory-ainovel（48304094429、48304473498）都是 startup_failure，没进作业。不是模型问题，等用户在 github.com/settings/emails 验证邮箱后直接重触发 target=3（中转修1 已在 main，4439c94）。未回退 Z.ai。
- 当前判断（20:25）：ainovel-cli 的工程（确定性调度、步级存档、断点续写、Arbiter 裁定）确实成熟，五个坑全是“免费模型兼容性”而不是它的流程：Gemini 3 工具调用两种接法都 400、Gemini Flash 每天20次、跨厂商切换带坏会话、Z.ai 并发小。它默认用户有一个付费的稳定 API；我们的长处“多免费源轮换”恰好在它的会话模型里做不到（一个会话只能锁一家）。是否“优于我们”要等 ≥10 章门禁数据。
- 教训（给“直接拿来用”打折）：ainovel-cli 的调度 agent 很费调用，默认假设是付费 API；免费档的每日次数是它的第一瓶颈。

- 第8轮 run 48309731523（12-09 21:12–21:15，target=3，中转 Gemini 3.5 Flash-Lite 两 key 轮换 + editor Groq）：**机器跑通**，3 分钟出 4 章（超目标 1 章，第4章是停机前写完的），工作流 success。中转期间 key1/key2 各一次每分钟 429、两次 503，都被轮换接住；没有再出 thought_signature 400。
  - 门禁（12-09 21:55，不计空白字数 / 引号不配对段 / “瞬间”）：第1章 1883 / 0 / 0；第2章 1986 / 0 / 2；第3章 2210 / 0 / 0；第4章 1456 / 0 / 1。**4 章全部不到 2800 字，0 章过门禁**；引号全配对；2 章含“瞬间”。
  - 判断：问题在写作质量约束而非机器——rules/番茄.md 与 prompt 都写了 2800–4300 字，Flash-Lite 不照做，ainovel-cli 的 draft/commit 也不校验字数。开 30 章前要先补：提交前字数与“瞬间”硬校验（不足退回续写/扩写，可借 tools/beat_extend.py 思路），或 writer 换更能写长的免费模型。补好后再过剧情闸门，再开 30 章；不擅自开。
- 顺查 supervisor：21:01（48307813685）、21:19、21:36 三次失败**不是邮箱 403**，是 supervisor/alt_done.json 被提交了 autostash 冲突标记 → JSONDecodeError；21:50 提交 7146db5d 已修（合并两边、safe_push 拒推带冲突标记的提交），21:50 那次监工已正常提交。

## 结论
（≥10章后补：速度章/小时、通过率、主要问题、调用次数、能否直接替换、要补哪些我们的长处；优于→小说工厂 v3 迁移方案，不如→只抄决策表、步级存档、卷弧滚动、/sync）
  - 21:13 用户已验证邮箱，推送恢复，重触发 target=3。

- 12-10 02:00 补硬闸门：查过引擎提示——rules/番茄.md 已写“2800–4300、低于2800不许提交、禁‘瞬间’”，prompt.txt 也写了字数；Flash-Lite 不照做，引擎 commit 不校验。真因＝模型不守规则+引擎无硬闸门，不是配置漏写。新增 factory/ainovel/postgate.py（run.sh 在引擎停机后、中转还活着时调用）：逐章查不计空白字数、“瞬间”、引号配对；不过则带细纲让 Gemini 扩写/压缩/重写，最多3次；仍不过的章移到 output/novel/待精修/，不留正文；结果 runs/postgate.json。限制：闸门在引擎停机后批处理，引擎写后续章时看不到被扩写的前章（target=3 够用，30章阶段再评估是否改成引擎内钩子）。已清空旧 4 章（备份在 runs/trial8-chapters）重开 target=3，run 48368743345 02:01 起，待结果。

## 12-10 04:30 新底座以“状态先行”为核心（用户 03:59 同意）
- 定调：小说工厂 v3 的核心不是哪个写章引擎，而是**状态先行**这一圈——结构化状态账（故事内时间、人物存亡/位置/伤势/知情边界、设施等级与资源、物品、一次性事件、未回收伏笔原句）＋写前状态切片进提示＋写后异族模型抽“状态变更”JSON、脚本校验合法才落章落账。游乐园先落地，设计见 research/状态先行设计.md，代码 qiusheng/work/state_ledger.py、state_eval.py，工作流 qiusheng-state.yml。
- ainovel-cli 降为可替换的“写章执行器”：它的确定性引擎、步级存档、卷弧滚动规划照借；但每章提交前必须过我们的状态闸门＋原门禁（字数、“瞬间”、引号），postgate.py 后续改成调同一套 state_ledger 校验。第四本验证照常跑，结论只回答“当执行器够不够用”。
- 开闸条件统一：埋错测召回 ≥80% 才放开正文，不达标改规则最多 2 轮。
