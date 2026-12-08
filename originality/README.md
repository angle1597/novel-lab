# originality/ 原创性审查（防抄袭/防融梗）

只读正文，不改正文。调研与依据见 research/原创性审查-2026-12-08.md。

| 文件 | 作用 |
|---|---|
| competitors.json | 竞品清单（两书各自对标书）+ 人名、独有设定、通用设定、桥段（人工整理自公开简介/章名/前10章） |
| fetch_refs.py | 抓竞品番茄公开前N章 → 只生成哈希指纹 refs/fp_*.json；原文落 refs_raw/（.gitignore，不进仓库） |
| fingerprint.py | 归一化、13字片段哈希、句级3字片段哈希 |
| scan.py | 三层审查，输出 report_<book>.md、待修.<book>.md、state/<book>.json、state/queue_<book>.json |
| 禁区.<book>.md | 与竞品撞车的设定与桥段禁区（人工维护） |
| prompt_hook.py | 写作提示词注入：禁区 + 多章复用描写 + 本章待修句子（wuye/work/autowrite.py、datang/work/write.py 已接入） |

运行：`python3 originality/scan.py --book all [--llm]`；工作流 `.github/workflows/originality.yml` 每天 04:30（北京）跑，也可手动触发（refetch=true 重抓竞品指纹）。
阈值在 scan.py 顶部。竞品加书：在 competitors.json 加条目 → `python3 originality/fetch_refs.py --only <key>`。
