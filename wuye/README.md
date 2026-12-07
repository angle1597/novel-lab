# wuye：新书免费模型写作流水线

书名、章数、分卷、字数、红线、模型顺序都只在 `book.json` 配置（改书名只改 `title` 一处）。与 `datang/` 完全独立。

- `novel/种子简报.md`：作者定的开书简报（书名用占位符）。
- `work/bible.py`：生成 00-定位、01-设定集、02-总纲、05-反AI味手册（以大唐手册为底改写）。
- `novel/facts.md`：事实账本（阳寿账、已生效通知、已退场角色、一次性事件），由 `work/ledger.py` 维护和校验。
- `work/autowrite.py --outline-all`：按卷串行、每次10章补细纲（带上一段结尾+账本，脚本校验+模型对照总纲复核，不合格重生），并写各卷开卷卡。`--reoutline-from N` 删掉第N章起细纲和账目重生。
- `work/autowrite.py --vol K`：写第K卷；输出门（截掉章标题前内容、元文字/英文思考稿重写）+ 体检 `work/check_chapter.sh`（字数 3000–3800，硬区间 2800–4300，均读 book.json）+ 章间查重 `work/dupcheck.py`。
- `work/llm.py`：大唐同款，加 `LLM_PREFER`（默认 gemma,groq,zai,lite,flash）、User-Agent、finishReason 检查、按分钟/按天分别冷却。
- `work/review.py`：复核。
- 工作流：`.github/workflows/wuye.yml`（stage=all 自动 bible→细纲∥写作→续轮），`wuye-review.yml`。
- 停止：在 wuye/ 下建 `STOP` 文件。
