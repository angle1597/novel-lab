# 手术刀修稿：借鉴编程自动修 bug（2026-12-10 04:30，用户 04:11 要求“不整章重写”）

代码：tools/surgical_fix.py（接进 datang/work/review.py 修稿车道）、tools/walk_adapter.py（接 story_walk 状态账）。补丁 diff 存 datang/work/review/patches/。
只借思路，代码全部自写；AGPL/非 MIT 的一行不拷。

## 借了什么

| 项目 | 许可证 | 借的思路 | 落在哪 |
|---|---|---|---|
| Agentless（OpenAutoCoder） | MIT | 三级定位 文件→函数→行，对应 卷→章→句；每个问题出多个候选补丁，先跑测试筛掉，再多数投票选一 | locate()/window() 只给模型原句前后 3 段；candidates() 出 2–3 个；vote() |
| SWE-agent / mini-swe-agent | MIT | 小步编辑、编辑后立刻检查（linter 不过的编辑直接拒绝） | 一个问题一个补丁，apply→gates→对账立即跑，不过就丢，不累积坏改动 |
| Aider | Apache-2.0（只借格式） | SEARCH/REPLACE 块，SEARCH 必须逐字匹配原文 | BLOCK 正则；SEARCH 找不到或不唯一直接淘汰 |
| SWE-bench | MIT | FAIL_TO_PASS（该修好的测试转绿）+ PASS_TO_PASS（原来好的不能坏） | test_issue()：点名原句不能原样留着；gates()+walk_local()：门禁项和局部冲突不增 |
| augment-swebench-agent | MIT | 多候选集成，由另一个模型当评委挑 | vote()：评委用与出补丁不同的模型族，评委全挂取改动最小的 |
| AutoCodeRover | 非 MIT，只借思路 | 先定位、排优先级再修 | priority()：矛盾/重复/死人/兵力/官职/时间 先于 冷读者体验类、去味 |

## 流程（每个问题）

1. 问题条目带原句（冷读者、通读读者、连贯对账、去味队列都带逐字原文；审稿模型的问题从 desc 里抽引号）。
2. 定位到句：去标点逐字找，找不到再模糊匹配（≥0.82）；给模型的只有原句前后 3 段（没原句的补钩子/补交代给章末 14 段）。
3. 三个候选：LLM_PREFER 依次把 gemini / groq / zai 提到链首，各出 SEARCH/REPLACE（可 1–3 块）。
4. 脚本应用：SEARCH 逐字不存在或出现多处 → 淘汰；改动字数（字符级 diff）> 本章 15% → 淘汰。
5. 门禁：硬字数区间、“瞬间”=0、半角引号/漏引号/长段排版不多于改前；原句已改掉（插入类只要求确有新增）。
6. story_walk 局部对账：本章及前后 2 章，改过的章重抽状态（指纹缓存），整书顺序记账，新增冲突键或本章冲突变多 → 淘汰。
7. 通过的候选 >1 个：异族评委投票选“最自然”的；只有 1 个直接用。
8. 全淘汰：把淘汰原因喂回去重来，最多 3 轮；还不过 → 这一条交整章重写（只带没修成的问题），记录 whole_rewrite=True。
9. 补交代（兵力为何减少、缺目标/阻碍/钩子）：插入段落块 = SEARCH 锚点原句，REPLACE 锚点+新段，同样受 15% 限量。
10. 整章累计改动 >30% 不收（防止手术刀攒成重写）。原创性待修仍整章换写法（那是要求换句子，不是改错）。

## 埋错样本当测试集（下一步）

tools/seed_errors.py 的 20 个埋错章已有答案（datang/eval/answers.json）。验收手术刀：对埋错副本跑 surgical_fix，看对应埋错是否被消掉（FAIL_TO_PASS）、走查全书冲突数不增（PASS_TO_PASS）。达标线：≥15/20 修掉且零新增冲突。

## 开关

环境变量 SURGICAL=0 回到旧的整章修稿（应急用）。
