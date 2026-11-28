# CHANGELOG — novel-deai 引擎

## v1.1.1（2026-10-11）· 测试补齐 + polish 长文本

**测试补齐（新增 43 个用例，全量 129→175）**
- longtext：packChunks 覆盖性/末块合并/单句硬切、motif 数字母题、splitSections 章节切分、
  scoreLongText 集成（uniformity/motif 罚分触发、确定性）
- structure judge：证据校验（逐字/空白压缩/编造）、rejected 链路、score 钳制、降级路径
- score-llm：等距抽样、编造证据不罚、低分罚分封顶、gate 达标不罚、降级路径、长文本两级评审
- calibrate.mjs：meanStd/cohensD/rank-AUC 纯函数化并测试
- **修 bug ×3**：packChunks 块边界丢句间分隔符（覆盖率 23999/24000、密度虚高 17%）；
  scoreLongText 未走 mergeDefaults（partial opts 崩溃）；structureJudge 供应商抛错不降级
  （网关 504 时 --llm-judge 会崩而非降级）

**polish 跟进长文本**
- >20000 字自动分块润色：复用 packChunks，逐块走完整短文本管线（硬过滤+软改写+质量门+护栏），
  块间分隔原样保留拼接；**干净块预评分后直接保留**（"没病不改"省 LLM 调用）；
  单块回滚不影响其他块；输出 `longtext` 汇总（块数/逐块处置明细）
- 长文本响应中 diff 暂为空数组（调用方按需对全文生成，句子级 LCS 2 万字成本可控）

## v1.1.0（2026-10-10）· 长文本与结构评审

**新能力**
- **长文本模式**：>20000 字自动分块评分（句边界 ~15000 字块），`longtext.chunks` 热力图定位
  AI 味陡增段落；`index_overall` 在表层分上叠加结构罚分（uniformity/motif/isomorphism，上限 20 分）
- **LLM 结构评审**（`--llm-judge`，可选）：四维宏观结构评审（叙事框架工整度/主题口播度/
  对话说明书度/节奏同构度）；**可审计承诺**——每个维度须给逐字证据、引擎包含校验、编造作废；
  未设 key 自动降级纯确定性评分，管线不中断
- **校准工具** `engine/eval/calibrate.mjs`：AI/人写语料分布对比，Cohen's d + rank-AUC 判读
- 架构：score 拆分为 core / longtext / score-llm 三模块

**工程**
- 升级曾仅落在安装实例，已全量回迁工作区（回迁即事实源恢复）；测试契约更新
  （超长文本从报错改为自动分块），129/129 通过
- build 模板同步升级内容，重建产物已重装至 ZCode（~/.agents/skills）与 Claude Code（~/.claude/skills）

## v1.0.0（2026-09-30）· 首个冻结版本

**规则库**（rules_version `ec18265c`，34 条）
- 六大类网文 AI 味规则：sweep-transition(8) / quant-metaphor(5) / hedge-modifier(6) /
  idiom-pileup(5) / preach-ending(4) / summary-tell(5)，全部三段式（识别/改写/保留边界）+ 网文语境示例
- dialogue-stiff 类：对话念稿腔（P-DLGSTIFF-001），dialogue_only 语义——只扫对话、不受对话豁免约束
- 硬过滤准入收紧至 2 条（P-SWEEP-003/006）：仅"删除后句子语法完整"的零歧义模式
- 55 词修饰词表（评分 d2 指标源）；4 份源模型策略 + 3 份题材风格

**引擎**（零 npm 依赖，js-yaml 已 vendor 化；Node ≥20）
- score：三项硬指标（P_AI/修饰词密度/句长方差）扣分制合成去味指数；可复现、可对账；
  三段版本戳（规则库+模型策略+词表）+ weights 哈希
- polish：extract → 硬过滤 → 软改写 → score+judge 质量门（judge 标尺锚定 + 规则命中兜底选段）→
  实体/忠实性/字数守恒三重护栏回滚 → 句级 LCS Diff 归因
- LLM 层：OpenAI 兼容 adapter（显式 `stream:false`——kso codeplan 网关默认 SSE）；
  judge/extract 解析失败或供应商报错自动重试一次后降级；mock provider 全测试不触网
- Agent Skill 双形态：novel-deai-score / novel-deai-polish（Agent 即 judge），构建即装即用

**校准结论（2026-09-30，修正版；首轮数据因采样 bug 作废，见 eval/calibration-2026-09-30.INVALID-*.json）**
- 数据：6 模型族（deepseek-v4-pro / qwen3.8-max / glm-5.2 / kimi-k3 / Doubao-Seed / gemini-3.5-flash）× 2 场景，
  12 样本全链路；改前中位 85.5 → 改后中位 91；回滚率 8.3%（judge 忠实性护栏，行为符合设计）
- **族间差异真实存在但不符合四家先验**：本轮最脏是 google（61.5 分，唯一命中成语堆砌的族），
  最干净是 moonshot/kimi（94 分零命中）；qwen 未表现出先验中的"成语堆砌"。
  先验四分类（GPT 说教/DeepSeek 量化等）在自然写作 prompt 下不显著——每族 n=2 仅为提示性数据，
  emphasis 加权维持但"按模型定向"的产品卖点需扩量验证后再强化宣传
- **场景效应复现**：战斗场景（56-91）普遍低于都市场景（65-97），跨模型族成立
- **hedge-modifier 仍是最高频类别**（上轮+本轮一致），修饰词密度指标的权重维持
- **E3 同题对比**（56 分样本 × 3 改写模型）：qwen3.8-max 一轮 56→72 达标；
  deepseek-v4-pro 与 glm-5.2 的定点重写均被忠实性护栏回滚（保留原文）。
  初步选型信号：**改写引擎首选 qwen3.8-max**（更强、更快、一次过）；
  忠实性护栏在多个改写模型上验证有效
- 多样性检查修正：回滚保留的原文不计入输出多样性（原文 vs 原文 similarity=1.0 属假报警）
- 网关 504：推理模型千字重写超 120s → timeout 提至 240s；qwen3.8-max 偶发 504 靠幂等重试补齐

**配置基线（v1 冻结值）**
- quality_profile：basic = 阈值 60 / 重写 1 轮 / 提前停 5 分；deep = 75 / 2 / 5
- weights：w=0.55/0.25/0.20，K=10/10/100，caps=60/25/25，cv_ref=0.9，模型加权 1.0/0.4
- 已知待办：样本量小（n=12），阈值与权重的统计校准需扩到 100+ 样本；朱雀人工基准待执行
  （流程见 eval/zhuque-protocol.md）；embedding 校准待网关确认 /embeddings 支持
