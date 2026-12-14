# 开源 AI 长篇项目里“终局审计/局部重修/回滚”的做法
- 来源：https://github.com/zilintea/long-novel-workflow （MIT，v2.1.0，2026-11-16 抓取页）；搜索结果摘录：dsh-novel-forge（novel_audit 零 token 确定性体检、五平台审稿表）、NovelCraft（审查分 must_fix/should_fix/minor，硬伤未修不确认；状态变更需显式确认才入账）、qew4476/AI-Novel-Writer（确定性预检：已死亡人物不得出现在后续蓝图）
- 抓取日期：2026-12-14（非全文；只取方法思路，AGPL 项目不拷代码）
- 为什么选：我们的走查/补丁闭环已接近收敛，需要参考别人“怎么判完成、怎么防修一条冒一条”。
- 对应难点：大唐理顺收尾（剩余少量真冲突）；AI 长篇直出的“修订+终局审计”环节。

## 要点
- long-novel-workflow：file-as-truth（bible/outline/state/chapters 全落文件，不靠对话记忆）；章节合同含 transition 交接字段；伏笔账有回收期限；每个角色一份 knows 清单（谁在第几章知道了什么）；每章有“钩子+欲望”阻断审计；只重写错的那一段，修订前先回滚该章已提交状态。
- 三个脚本思路：check_chapter / check_continuity / check_hooks，逐条 PASS/FAIL 带证据，任一阻断项失败就非零退出——“能不能交”有确定的判据。
- dsh-novel-forge：全书体检是零 token 的确定性规则（死人复活、账本矛盾、伏笔逾期、章号缺口一次列全），模型只负责写；“代码强制 > 提示词自觉”。
- NovelCraft：问题三级（must_fix/should_fix/minor），只有 must_fix 阻断；重写先定向、二审仍不过才停。
- 对我们：story_walk 的“真冲突”已是 must_fix；缺的是“伏笔逾期/knows 知情范围”类确定性终检，以及交稿判据文件（一份 JSON 写明哪几项必须为0）。
