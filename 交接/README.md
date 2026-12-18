# 交接说明（2026-12-19 02:00 北京时间，Hark 停工）

## 一、现在的状态
- 所有工作流已停用（Actions 页面里每个工作流右上角 “Enable workflow” 可重新打开）；Hark 的巡检、每日学习定时任务已暂停。
- 《大唐：李二别撤军，我能打到扶桑》：320 章已全部写完，datang/novel/chapters/。
  - 已做完：删重复稿 13 处全部清完；第320章重写收尾；生死/地理硬伤一批；“九郎”称呼统一；卷三卷四账目、时间线定版。
  - 待修队列 datang/work/state/repair/ 剩约 2 章（看 STATUS.md）。
  - 还没做的（清单 ops/大唐结构手术.md 里未勾的 6 项）：总账表定版、正文搬私有仓库、亲读前五章和各卷末章、写简介、配角群像精修、“算账说服皇帝”同构场景合并。
  - 第320章结尾还留着“扶桑那边出事了”的钩子，完本前建议删掉。
  - 第200章仍有“市舶司”“纵纵交错”“釜山港”、与199章重复的台词待改。
- 导出整本 txt：python3 tools/export_book.py --book datang
- 《诡异小区》wuye/、《游乐园》qiusheng/ 已停（STOP 文件）。

## 二、密钥放在哪
仓库是公开的，密钥不能明文放进来，放进来几分钟就会被扫走、被服务商自动作废。现在的位置：
1. GitHub 仓库 Settings → Secrets and variables → Actions，名字如下（值谁都看不到，只能覆盖）：
   GEMINI_API_KEY、GEMINI_API_KEY_2、GROQ_API_KEY、MODELSCOPE_API_KEY、NVIDIA_API_KEY、OPENROUTER_API_KEY、ZAI_API_KEY、QQ_SMTP_USER、QQ_SMTP_PASS
2. 要拿明文，去各家后台重新查看或新建：
   - Gemini：aistudio.google.com → Get API key
   - Groq：console.groq.com → API Keys
   - Z.ai：z.ai → API Keys
   - 魔搭：modelscope.cn → 访问令牌
   - OpenRouter：openrouter.ai → Keys
   - Hugging Face：huggingface.co → Settings → Access Tokens
   - QQ 邮箱 SMTP 授权码：QQ 邮箱 → 设置 → 账号 → POP3/SMTP 服务 → 生成授权码
   - GitHub PAT：github.com → Settings → Developer settings → Personal access tokens
3. 能用的模型：Gemini（gemini-3.5-flash-lite、gemma-4）、Groq（429 要等60秒）、Z.ai glm-4.5-flash 最稳；魔搭要控量。OpenRouter、NVIDIA、mrouter 已不可用。

## 三、关键文件
- STATUS.md：全厂进度总表
- ops/大唐结构手术.md：结构修改清单（已勾=做完）
- datang/novel/00-定位.md：书名、简介规则；01-设定集；02-总纲；04-伏笔与时间线
- datang/bible/总账表.md、datang/bible/时间线表.md：账目和时间线
- datang/work/core.py：core.qc(text, n) 单章检查，字数 2800–4300
- tools/story_walk.py：全书走查，报告 datang/continuity/walk_report.md
- datang/eval/2026-12-14-prepublish-audit.md：外部核查（只当线索）
- .github/workflows/datang-main.yml：修稿主流程（stage=review）

## 四、发布前要做
1. 正文搬到私有仓库，公开仓库清掉正文和历史。
2. 简介 2–3 版，首行写原名《大唐：陛下别撤军，臣能打到扶桑》。
3. 番茄申请完本签约时勾选“使用AI”（Lv0 整书只有 3 次审核机会）。
