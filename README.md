# novel-lab
开源 AI 长篇小说引擎对比实验（私有）。只用免费模型，不绑卡。
- `lab/prompt.md`：两个引擎共用的创作合同
- `.github/workflows/lab.yml`：手动触发（workflow_dispatch），每个引擎一个 job
- `results/<engine>/`：章节、设定、metrics.json、consistency.json、ledger.jsonl（每次请求一行）
- `refs/`、`work/check_chapter.sh`：AI味体检（复制自 angle1597/hark engine-trial 分支，含各自许可证）
- `docs/`：结论报告
