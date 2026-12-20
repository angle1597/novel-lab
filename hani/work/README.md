# hani/work · 写作流水线

- 书名唯一来源：`book.json` 的 `title`（改书名只改这一处）。
- 工作流：`.github/workflows/hani-write.yml`（手动触发，参数 chapters / minutes；concurrency 组 hani-write，只占 1 路）。
- 单车道：`write.py` 每次只写“下一章”。写前读 `state/ledger_current.json`、04 时间线、人物生死/登场表、上一章末 500 字、本章细纲。
- 闸门：`gates.py`（排版硬指标、禁用词/套话、红线词、本章与跨章重复句、章末套路、oh-story 句式/退化扫描）→ `audit.py`（模型抽 JSON，代码比对账本/细纲数字/生死/时间/城与地/红线）。
- 不过就带问题清单改稿，最多 3 次；仍不过写 `state/BLOCKED.md`、存废稿到 `state/rejected/`，run 失败，不跳章。BLOCKED.md 存在时不再开写。
- 通过：正文 `hani/chapters/第NNN章.md`，更新 `state/ledger_current.json`、`state/progress.md`、`hani/novel/tracking/账本流水.md`、`写前卡.md`，每章一提交。
- 规划：`plan.py` 在“剩 5 章细纲”时生成后 10 章细纲（`hani/novel/outlines/*.json` + `09-细纲-生成.md`），同样代码校验节点/卷末值、简纲数字、生死、时间。
- 模型（2026-12-21 晚起）：写手=魔搭 `deepseek-ai/DeepSeek-V4-Pro-0813`（备用 `DeepSeek-V4.1-Flash-1017`，关思考），整章一次写；改稿先魔搭、本章额度用完转 Z.ai/Gemini；校账双票/交接卡/规划不用魔搭（Gemini→Gemma→Z.ai→Groq）。

## 2026-12-21 改动（Hark）
- 第1–3章由 Hark 手写重写作全书样板；免费模型旧稿归档在 `state/archive/old-free-ch1-3/`。精彩片段在 `hani/novel/09-文风样例.md`，整段进写作提示。
- **场景交接卡**（`continuity.py`）：每场写完由“场记”模型（audit 链，Gemini 优先）抽卡：故事第N天、时段、地点、在场人物及生死伤、离场人物、已发生事件、未完动作。卡传给下一场；同章已发生事件列成“禁止再写一遍”清单。代码判定：故事日倒退、死人出场、重演已发生事件（4 字片段重合 ≥70%）→ 带问题重写该场一次。
- **实体状态账** `state/entities.json`：故事日整数（第1章=第1天，只增不减）、人物生死伤与所在、关键物件、上章交接卡与未完动作。代码写入，进下一章提示和校账。
- **校账双票**（`audit.py`）：两个不同提供方的免费模型各抽一次（第二票 `avoid_prov` 排除第一票的提供方，找不到第二家就显性失败），代码判定后两票都报才算确认；单票只记提醒。确认的连续性冲突（生死、死人复活、年月/故事日倒退、同章前后矛盾、与前文状态矛盾、城与地）→ 整章重写一次，仍有即写 `state/BLOCKED.md` 停写。账本/细纲数字、红线、章末 → 逐段修（数值守恒：一章内同一标准名只许一个值）。

## 2026-12-21 晚：换写手（Hark）
- glm-4.5-flash 分场写第4章 4 连 BLOCKED（诊断见 state/诊断-第4章.md），改为魔搭整章一次写：写前卡+正文一次输出；不足字数只许“续写下一段情节”（拿掉末段，在末段前接新情节，禁止复述），不再插“补细节”段。
- 魔搭实测（03:05）：Qwen3.5-397B、GLM-5.2、Kimi、MiniMax、Step 都“无提供方”；可用 DeepSeek-V4-Pro-0813 / V4.1-Flash-1017 / Qwen3.8-27B。第4章试写：Pro 关思考 45 秒 2700 字、条理稳；Flash 33 秒 3900 字但物理逻辑乱、钩子后还写一大截。选 Pro 为主、Flash 备。
- 控量：单章 ≤5 次（MS_CHAPTER_CAP），每天 ≤50 次（MS_DAY_CAP，免费额度一半；计数 state/ms_usage.json 随提交跨 run 累计，失败 run 也由工作流最后一步提交），两次调用至少隔 20 秒，429 退避 60/180 秒后熔 30 分钟，403 全部魔搭熔 24 小时。单章到顶写 BLOCKED；当天到顶停写，次日再跑。
