# originality/ 原创性审查（防抄袭/防融梗）

只读正文，不改正文。调研与依据见 research/原创性审查-2026-12-08.md。

| 文件 | 作用 |
|---|---|
| competitors.json | 竞品清单（两书各自对标书）+ 人名、独有设定、通用设定、桥段（人工整理自公开简介/章名/前10章） |
| fetch_refs.py | 抓竞品番茄公开前N章 → 只生成哈希指纹 refs/fp_*.json；原文落 refs_raw/（.gitignore，不进仓库） |
| fingerprint.py | 归一化、13字片段哈希、句级3字片段哈希 |
| scan.py | 三层审查，输出 report_<book>.md、待修.<book>.md、state/<book>.json、state/queue_<book>.json |
| 禁区.<book>.md | 与竞品撞车的设定与桥段禁区（人工维护） |
| prompt_hook.py | 写作提示词注入：禁区 + 多章复用描写 + 本章待修句子（wuye/work/autowrite.py、wuye/work/review.py 修稿、datang/work/write.py、datang/work/ops.py 修稿/补写已接入） |
| outline_targets.json / outline_fix.py | 细纲里的撞车说法登记 → 免费模型改写那一行（校验通过才替换，状态 state/outline_fix.json），originality.yml 扫描后自动跑 |

运行：`python3 originality/scan.py --book all [--llm]`；工作流 `.github/workflows/originality.yml` 每天 04:30（北京）跑，也可手动触发（refetch=true 重抓竞品指纹）。
阈值在 scan.py 顶部。竞品加书：在 competitors.json 加条目 → `python3 originality/fetch_refs.py --only <key>`。

## 待修章怎么被消化（2026-12-08）
- 大唐：datang/work/orig.py 把 queue_datang.json 的章并入 datang/work/state/repair/NNN.json（原因“原创性审查…”，走完整复核不走轻修），aggregate 的 qvols 含这些章所在卷（卷没复核完也只修这几章）；review.py 对这些章强制整章修稿，每章最多 2 次（datang/work/state/originality.json）。
- 诡异小区：wuye/work/queue_status.py 的 orig_pending 让 wuye-review 把这些章所在卷排进复核，review.py 已复核过的章也再修一次，每章最多 2 次（记在 work/review/volK.json 的 orig_tries/orig_sig_done）。
- 修稿被采用后等下一次扫描；扫出的句子变了（指纹变）且次数没用完才再进队。
