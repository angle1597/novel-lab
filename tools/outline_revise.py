#!/usr/bin/env python3
"""细纲修订（2026-12-08，依据 research/设定与剧情手册-2026-12-08.md 二C/二E、三C/三E）。
只改“尚未写成正文”的章的细纲；已写章不动，问题记入 research/精修清单.d/（collect 合并成 research/精修清单.md）。
Hark 只写提示与校验；细纲内容由免费模型（各书 work/llm.py 的免费链）改写。

用法（仓库根目录运行）：
  python3 tools/outline_revise.py --book wuye --setting          # 诡异小区：先把管辖/分级/撕章盖章裁定写进设定集（幂等）
  python3 tools/outline_revise.py --book datang --vol 5          # 逐卷：卷修订计划 → 精修清单 → 分批改写未写章 → 校验 → 逐批提交
  python3 tools/outline_revise.py --collect                      # 合并各卷精修清单
失败显性：同一批 3 次校验不过 / 模型不可用 / push 失败 → 非零退出。已通过的批次已提交，重跑从断点续。
"""
import os, re, sys, json, time, argparse, subprocess, datetime, shutil

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HANDBOOK = "research/设定与剧情手册-2026-12-08.md"
JXDIR = "research/精修清单.d"
JXFILE = "research/精修清单.md"
BATCH = 5
TRIES = 3
BATCH_TRIES = 4

def P(*a): return os.path.join(REPO, *a)
def rd(p, d=""):
    try: return open(P(p), encoding="utf-8").read()
    except FileNotFoundError: return d
def wr(p, s):
    os.makedirs(os.path.dirname(P(p)), exist_ok=True); open(P(p), "w", encoding="utf-8").write(s)
def now(): return f"{datetime.datetime.utcnow() + datetime.timedelta(hours=8):%m-%d %H:%M}"
def log(m):
    print(f"[{now()}] {m}", flush=True)
def summary(md):
    p = os.getenv("GITHUB_STEP_SUMMARY")
    if p: open(p, "a", encoding="utf-8").write(md.rstrip() + "\n")
def die(msg, code=2):
    log("失败：" + msg); summary(f"### 细纲修订失败\n{msg}"); sys.exit(code)

# ---------------- git ----------------
def git(*a): return subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True)
def pull():
    for i in range(6):
        r = git("pull", "-q", "--rebase", "--autostash")
        if r.returncode == 0: return
        git("rebase", "--abort"); time.sleep(5 + 5 * i)
    die("git pull 六次失败：" + r.stderr[-300:], 4)
def commit(msg, paths):
    git("add", "-A", "--", *paths)
    if git("diff", "--cached", "--quiet").returncode == 0: return False
    r = git("commit", "-qm", msg)
    if r.returncode: die("commit 失败：" + r.stderr[-300:], 4)
    if os.getenv("NO_PUSH") == "1": return True
    # 2026-12-08 改走共用 tools/safe_push.sh（冲突按文件归属自动解，5 次失败显性报错）
    args = ["bash", os.path.join(REPO, "tools", "safe_push.sh")]
    for p in paths: args += ["-o", p]
    r = subprocess.run(args, cwd=REPO, capture_output=True, text=True)
    if r.stderr: print(r.stderr.rstrip(), file=sys.stderr, flush=True)
    if r.returncode: die("push 失败：" + r.stderr[-300:], 4)
    return True

# ---------------- 书配置 ----------------
class Book: pass

def load_book(name):
    b = Book(); b.name = name
    sys.path.insert(0, P(name, "work"))
    import llm as L
    b.llm = L
    if name == "datang":
        import cfg
        b.title = cfg.BOOK; b.vols = cfg.VOLS
        b.banned_words = list(cfg.BANNED_TEXT)
        b.deadline_env = "DATANG_DEADLINE"
        b.src = lambda n: f"datang/novel/outline/vol{vol_of(b, n)}.md"
        b.cn = "大唐"
    else:
        c = json.load(open(P("wuye/book.json"), encoding="utf-8"))
        b.title = c["title"]; b.vols = [tuple(v) for v in c["vols"]]
        b.banned_words = list(c.get("bad_words", []))
        b.deadline_env = "WUYE_DEADLINE"
        b.src = lambda n: "wuye/novel/03-细纲.md" if n <= 20 else f"wuye/novel/outline/vol{vol_of(b, n)}.md"
        b.cn = "诡异小区"
    return b

def vol_of(b, n):
    for k, (x, y) in enumerate(b.vols, 1):
        if x <= n <= y: return k
    return 0

def written(b, n): return os.path.exists(P(b.name, "novel/chapters", f"第{n:03d}章.md"))

BLK = r"^### 第 ?{n} ?章[：:].*?(?=^### 第 ?\d+ ?章|^## |\Z)"
def block_re(n): return re.compile(BLK.format(n=n), re.S | re.M)
def get_block(b, n):
    m = block_re(n).search(rd(b.src(n)))
    return m.group(0).strip() if m else None

FIELD = re.compile(r"^- ([^：:\n]+?)[：:]", re.M)
def field_names(blk): return FIELD.findall(blk)
def norm(x): return re.sub(r"[\s*]", "", x)
def field_val(blk, name_core):
    m = re.search(rf"^- \**{re.escape(name_core)}[^：:\n]*\**[：:](.*?)(?=^- |\Z)", blk, re.S | re.M)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""

def brief(blk, n):
    t = re.search(r"### 第 ?\d+ ?章[：:]\s*(.*)", blk); t = t.group(1).strip() if t else ""
    ce = field_val(blk, "核心事件")[:160]; tail = field_val(blk, "章尾钩子")[:70]
    return f"第{n}章《{t}》：{ce}｜章尾：{tail}"

def call(b, prompt, tag, json_mode=False):
    try:
        r = b.llm.generate(prompt, role="plan", json_mode=json_mode, deadline=DEADLINE, tag=tag)
    except b.llm.LLMUnavailable as e:
        die(f"免费模型全部不可用（{tag}）：{e}", 3)
    log(f"模型 {tag} → {r['model']} finish={r['finish']} {len(r['text'] or '')}字")
    if r["finish"] == "MAX_TOKENS": return None
    return re.sub(r"```(?:markdown|md|json)?", "", r["text"] or "")

def parse_json(s):
    if not s: return None
    i = s.find("{")
    while i >= 0:
        try:
            o, _ = json.JSONDecoder().raw_decode(s[i:]); return o
        except Exception:
            try:
                o, _ = json.JSONDecoder().raw_decode(re.sub(r",\s*([}\]])", r"\1", s[i:])); return o
            except Exception: pass
        i = s.find("{", i + 1)
    return None

# ---------------- 规则（提示用）与禁区（校验用） ----------------
def handbook_part(b):
    s = rd(HANDBOOK)
    if b.name == "datang": return s.split("## 二、")[1].split("## 三、")[0]
    return s.split("## 三、")[1].split("## 四、")[0]

DT_VOL = {
 3: "卷三《鸭绿》81–120（贞观二十年三月–八月）。取胜机制：降将高延寿、高惠真作向导＋水陆调度；乌骨城一带不得再用“火药炸城门”收尾，火药至多当配角；卷末官升游击将军（按总纲v3；第40章提前封官的问题记精修清单，未写章照总纲写）；与陆承业和解若已写过就不重复；卷高潮放在第118–120章，第120章收在一个硬事件和新钩子上，不写城头远眺、开拔、递茶。本卷还没写到郑景隆就不要硬塞他。",
 4: "卷四《平壤》121–160（贞观二十年九月–二十一年正月）。取胜机制：内应倒戈＋离间，火药只作配角、不炸城门；平壤城破、渊盖苏文之死若已写过不重复；陆兴汉定亲（裴蘅）；太宗风疾回京要有咳嗽/风疾铺垫；卷末官升镇东大都护府长史；郑景隆在长安开始串联弹劾，这一回合他要赢一小局（例如抢走一份功劳、卡下一批赏赐、安插一个人），不倒台；卷高潮在第158–160章。",
 5: "卷五《泗沘》161–200（贞观二十一年正月–二十二年三月）。取胜机制：联军利益博弈，在与新罗（金春秋、金庾信）的谈判桌上赢，攻泗沘/周留城不靠火药炸门；升行军副总管；郑景隆在长安卡扣粮饷，并且赢一局（陆兴汉吃亏或让步），不倒台；【郑氏亏空伏笔】本卷至少一章让陆兴汉在蓝皮账本上记下一笔具体的亏空：哪年、哪个仓、短了多少石，只记不发作；老秦头“传死讯→归来”安排在本卷；高延寿、高惠真给一句交代；卷高潮在第198–200章。",
 6: "卷六《白江》201–240（贞观二十二年四月–十月）。取胜机制：改硬帆与水密隔舱的造船＋白江口海战调度，刘仁轨是主帅、陆兴汉不抢主帅功；太宗看穿陆兴汉秘密（不说破）那一章必须让太宗原样回扣李勣当年那句“你怎么知道是九月中”；郑景隆弹劾陆兴汉，最多被罚俸或降一级、同时他自己赢走一样东西（不罢官、不下狱、不倒台，倒台只在卷八）；本卷账本再记一笔郑氏亏空的具体仓名和石数，和卷五那笔对得上；卷高潮在第238–240章，不写递茶远眺式收尾。",
 7: "卷七《扶桑》241–285（贞观二十二年十一月–二十三年四月）。取胜机制：分化倭廷豪族＋通商条款，难波受降以通商互市收场；要有一个能压住陆兴汉的倭方或朝中对手回合（对手聪明、陆兴汉真吃亏），对手不降智（不写喝毒酒硬吞、老弱病残敢死队一类）；陆承业、裴蘅本卷都要出场并有自己的戏（裴蘅的感情线不断）；郑景隆在长安再赢一小局，不清算；账本记第三笔亏空；卷高潮在第283–285章。",
 8: "卷八《镇东》286–320（贞观二十三年五月–永徽元年三月）。取胜机制：朝堂查账——郑景隆在本卷倒台下狱，靠陆兴汉账本里卷五、卷六、卷七记下的仓名与石数逐笔对上，并对照账本最后一页七个兄弟的名字收束；太宗驾崩前要有2–3次风疾铺垫；莫贺本卷要出场并有自己的诉求（他的突厥部众）；删去“美洲”“未知大陆”地图和怪船，远洋伏笔只能是扶桑以东或流求方向商船带回的消息这类可信的事；结局人在洛阳新宅成婚。卷高潮就是朝堂查账收网：郑景隆当庭被拿下、下狱放在第318或319章（之前的章只能步步逼近、郑景隆还在反扑并赢回一手），第320章是全书最后一章：在洛阳新宅与裴蘅成婚（全书只成婚这一次，之前的章最多写赐婚、筹备），结尾不在难波、不远航；不写“诡异”海流、奇异岛屿。",
}
DT_COMMON = """全书锁表（每卷都适用）：
- 郑景隆只在卷八倒台下狱；卷八之前他每次与陆兴汉交锋至少赢一小局，不降智。
- 升迁只按总纲v3：卷一末果毅都尉、卷二折冲都尉、卷三游击将军、卷四镇东大都护府长史、卷五行军副总管。
- 同一种取胜手段不跨卷重复，“火药炸城门”全书只算一次（卷一安市已用），本卷不得再写炸城门。
- 卷高潮落在本卷最后3章；卷末不写远眺、开拔、递茶式过渡。
- 本卷至少1次技术失败或事故（有人受伤或物资损失），至少1次因“知道得太多”招来猜疑、查验或弹劾，陆兴汉必须付出功劳、银钱、人情或一部分秘密才摆平。
- 爽点要有收获（官、粮、人、信任），并在后文用掉；本卷至少一次当众评价逆转。
- 牛黑子、崔砚、莫贺、老秦头、薛仁贵本卷各有一场自己的诉求推动或顶撞主线（牛黑子想回并州娶亲、崔砚考吏与清河崔氏身份、莫贺的突厥部众、老秦头的隋辽旧账、薛仁贵的军功之争）；裴蘅、陆承业不整卷消失。
- “万春”木牌不得有任何异象，不得回收；账本最后一页七个兄弟的名字在本卷末回看一次。
- 写实：没有超时代物件和现代地名；唐人用算筹不用算盘。"""

WY_VOL = {
 1: "卷一《欠费停寿》1–40。地盘只有1号楼：本卷通知只在1号楼内生效，越权贴到楼外只生效到1号楼边界；公章来历暗线在本卷埋下（公章盒上的旧痕、前任物业经理留下的东西之类，只露一角）；涂改者（匿名喷子小赵）在第15–20章前后起头；李姐要有一个由她自己私心（孙女养老钱）触发的单元。",
 2: "卷二《违建强拆》41–80。管辖从1号楼扩到全小区，扩张的动机就是“通知越权张贴只生效到管辖边界”吃了亏；黑太阳物业本卷露面并赢沈一一次（夺走一栋楼的管理或让一张通知失效），不在本卷被打倒；贯穿型执笔人对手露面（卷六是主对手、卷八站队）；公章来历、涂改者两条线各推进一次；林梦、陈建国至少各一个单元由他们自己的私心触发。",
 3: "卷三《业委会改选》81–120。主角的武器改为印章与文书真伪：鬼业委会伪造公章、沈一用“公章唯一性”破局；改选只是背景事件，不写投票、选票，不注销任何人的户籍、身份；小赵这条涂改者线与内鬼线合并成一条；鬼业委会在本卷落幕；卷高潮放在本卷最后3章里还没写的章（若最后3章都已写，就在没写的章里为它做足铺垫）。",
 4: "卷四《青岩插旗》121–160。通知改用物业行政手段（临时占道许可、施工许可、公共部位使用费之类），不写登记令、暂住登记、核验；卷高潮是街头追逃（通行管理），不是开会、会审；陈建国本卷要有一次反水或求助的单元戏；不写“秩序值抵扣阳寿”。",
 5: "卷五《收购黑太阳》161–200。黑太阳在卷二已先赢过沈一，本卷才败；卷高潮是商战清算（账目做空、资产清算），不是开会、会审、当众宣读压人；买办与影子管家不降智。",
 6: "卷六《执笔人公约》201–240。卷高潮是广播大厦攻防（媒介优先级之争），不是全城会审、开会宣读；贯穿型执笔人对手第三次交锋；他人公章/媒介与物业通知冲突时按设定集写好的裁定规则办，不临场新编。",
 7: "卷七《全市总联盟》241–280。卷高潮是暴雨夜闸口守城（工程抢修），没有会议；不写“生命本源与城市秩序绑定”后不再扣寿；涂改者线、公章来历线继续推进，为卷八收束做准备；林梦、李姐、陈建国不缺席。",
 8: "卷八《最终业主大会》281–320。终局是辩论与算账；通知名不叫“守则”；账本“做平”是收支相抵、不是清零，终局沈一用一次他自己算得出的巨额扣寿换胜利；涂改者组织与公章来历两条暗线在本卷收束；林梦感情线、李姐、陈建国在前面各卷已有铺垫，本卷不突然暴增。",
}
WY_COMMON = """全书锁表（每卷都适用）：
- 通知只在沈一已管辖的范围内生效；违反后果分级（罚没、禁行、驱逐、抹除），抹除只用于小区级以上通知；对手撕通知或另盖章，按设定集“管辖范围、违规分级与对手反制”一节裁定，不临场新编规则。
- 单元结构：每3–5章一个单元：业主或诡异的请求/投诉开局（答应和拒绝都要付代价的两难）→起草盖章张贴→对方钻字面漏洞反扑→沈一补条款或改写通知反杀（单元约60%处）→当众打脸并拿到实际收获（地盘、人手、物资、情报），收获下一单元用上。
- 禁区：投票、选票、登记、核验不得出现；通知不叫“守则”；不写秩序值、权限值等数值，不写系统面板。
- 阳寿口径：扣寿数字照原细纲不动（账本另有专人管）；若写阳寿收入，只能是“罚没”（单次不超过该通知的成本）或本卷最后一章的“卷末结算”一次，不写其他收入，不写阳寿买卖或拿阳寿收买诡异，不写清零。
- 公章来历、涂改者两条暗线本卷各推进至少一次；李姐、林梦、陈建国本卷都要出场，至少一个单元由其中一人的私心触发，不长期失踪。
- 反派先赢沈一一次再败，不降智；卷高潮手段不与其他卷重复“开会用通知压人”。
- 不写英文；不用真实地名；不血腥；不宣扬封建迷信。"""

def bad_hits(b, k, text):
    hits = []
    for w in b.banned_words:
        if w and w in text: hits.append(f"禁用词“{w}”")
    if b.name == "datang":
        pats = [r"美洲|新大陆|未知大陆|怪船", r"复式记账|【", r"现代|心理学|穿越前|前世", r"木牌[^。\n]{0,20}(渗|树脂|发光|发热|清香)", r"算盘"]
        if k >= 3: pats.append(r"炸(开|塌|毁|破|飞)?(了)?城门|炸门")
        if k <= 7: pats += [r"郑(氏|家|党)?余孽",r"郑景隆[^。；\n]{0,30}(罢官|下狱|入狱|革职|削职|倒台|伏法|问斩|抄家|流放|罢免|身败名裂|锒铛)",
                            r"(罢免|收押|下狱|革职|拿下|锁拿)[^。；\n]{0,6}郑景隆"]
    else:
        pats = [r"守则", r"投票|选票|票数", r"登记", r"核验", r"秩序值|权限值|数值|系统面板|积分|宿主",
                r"清零", r"(本源|阳寿)[^。\n]{0,15}绑定", r"(?<![A-Za-z])[A-QS-Za-z][A-Za-z]+|R[A-Za-z]+"]
    for p in pats:
        m = re.search(p, text)
        if m: hits.append(f"出现“{m.group(0)}”（规则：{p}）")
    return hits

# ---------------- 设定集补节（诡异小区） ----------------
SET_MARK = "（2026-12-08 补）"
def do_setting(b):
    pull()
    s = rd("wuye/novel/01-设定集.md")
    if SET_MARK in s: log("设定集已有补节，跳过"); return
    rules = s.split("## 三、规则体系")[1].split("## 四、")[0]
    p = f"""你是番茄男频规则怪谈《诡异小区升级版》的设定主笔。下面是设定集“三、规则体系”现有内容和总编的诊断。
请写一个新小节，标题固定为：### 3. 管辖范围、违规分级与对手反制{SET_MARK}
内容只写规则，用条目（“- ”开头），每条一句到三句，共8–14条，必须覆盖：
1) 覆盖范围≠管辖权：通知只在沈一已掌控的范围生效，越权张贴只生效到管辖边界；管辖如何扩大（拿下一片地方的实际管理，不靠投票、不靠登记）。
2) 违反后果分级：罚没、禁行、驱逐、抹除四级各自是什么、什么级别的通知才能用；抹除只用于小区级以上通知且成本最高。
3) 撕毁、遮挡、涂改通知的人同样受罚（写清罚到哪一级），沈一补贴或复印件是否有效、有什么限制。
4) 对手也有公章或其他媒介（鬼物业、其他执笔人）时的裁定：“最新盖章优先”在什么条件下成立、什么条件下不成立（例如只在盖章者自己的管辖范围内成立），沈一和对手都能钻的漏洞各一个。
5) 漏洞对双方都存在：举一个反派能钻沈一通知漏洞的通用方式。
硬性：不写投票、选票、登记、核验、守则、积分、数值、系统、英文；不改阳寿价目和阳寿入账规则（那是另一份文件的事，本节不写阳寿数字）。只输出这一小节，不要任何说明。
【现有规则体系】{rules[:5000]}
【总编诊断】{handbook_part(b).split('### B.')[0][:3000]}"""
    for i in range(TRIES):
        t = call(b, p, f"wy_setting_{i}")
        if not t: p += "\n【上次输出被截断，写短一些】"; continue
        t = t.strip(); m = re.search(r"### 3\. 管辖范围.*", t, re.S)
        errs = []
        if not m: errs.append("缺固定标题")
        else:
            t = m.group(0).strip()
            for w in ("管辖", "罚没", "禁行", "驱逐", "抹除", "撕", "盖章"):
                if w not in t: errs.append(f"没写到“{w}”")
            if len(re.findall(r"^- ", t, re.M)) < 8: errs.append("条目少于8条")
            errs += bad_hits(b, 0, t.replace(SET_MARK, ""))
            if re.search(r"阳寿[^。\n]{0,10}\d", t): errs.append("写了阳寿数字")
        if errs:
            log(f"设定补节第{i+1}次不合格：{errs}"); p += f"\n【上次不合格原因，必须改掉】{errs}"; continue
        s2 = s.replace("## 四、代价机制", t + "\n\n## 四、代价机制", 1)
        if s2 == s: die("设定集里找不到“## 四、代价机制”，无法插入")
        bk = "wuye/work/state/outline_revise/backup/01-设定集.before.md"
        if not os.path.exists(P(bk)): wr(bk, s)
        wr("wuye/novel/01-设定集.md", s2)
        commit("wuye 设定集补“管辖范围、违规分级与对手反制”（细纲修订前置，免费模型起草+校验）", ["wuye/novel/01-设定集.md", bk])
        log("设定补节已提交"); summary("- 诡异小区设定集补节：已提交"); return
    die("设定补节三次校验不过")

# ---------------- 卷修订 ----------------
def state_path(b, k): return f"{b.name}/work/state/outline_revise/vol{k}.json"

def dt_ledger():
    out = []
    for j in range(3, 8):
        st = json.loads(rd(f"datang/work/state/outline_revise/vol{j}.json", "{}") or "{}")
        for x in (st.get("plan") or {}).get("郑氏亏空账目", []) or []:
            if x.get("仓名与石数"): out.append(f"第{x.get('章')}章记下：{x['仓名与石数']}")
    return out

def dt_cang():
    return sorted({re.sub(r"^(并州|河南|登州|河北|关中|贞观二十一?年)", "", m) for x in dt_ledger() for m in re.findall(r"([\u4e00-\u9fa5]{1,6}仓)", x.split("：", 1)[-1]) if m not in ("粮仓", "私仓")})

def context_docs(b, k):
    a, z = b.vols[k - 1]
    if b.name == "datang":
        zg = "\n".join(l for l in rd("datang/novel/02-总纲.md").split(f"### 卷{'一二三四五六七八'[k-1]}")[1].split("### 卷")[0].splitlines()[:12])
        extra = f"【上一卷结尾状态卡】\n{rd(f'datang/novel/outline/vol{k}.start.md')[:3500]}\n【本卷骨架（旧，仅供参考，和下面要求冲突时以要求为准）】\n{rd(f'datang/novel/outline/vol{k}.skeleton.md')[:7000]}"
        rules = DT_COMMON + "\n本卷要求：" + DT_VOL[k]
        if k == 8:
            rules += "\n已在前几卷细纲里埋下的郑氏亏空账目（卷八查账必须逐笔对上这些仓名、年份和石数，不得另编数字或仓名；正文里不说“卷几”）：\n" + "\n".join(f"- {x}" for x in dt_ledger())
        fx = rd("datang/work/prompts/fixes.md")
        fx = fx[fx.find("13. 剧情与设定硬要求"):][:2500] if "13. 剧情与设定硬要求" in fx else ""
        return f"【总纲本卷】{zg}\n{extra}\n【修正清单第13条】{fx}", rules
    zg = "\n".join(l for l in rd("wuye/novel/02-总纲.md").splitlines() if f"**卷{'一二三四五六七八'[k-1]}《" in l)
    st = rd("wuye/novel/01-设定集.md"); sec = st[st.find("### 3. 管辖范围"):st.find("## 四、")] if "### 3. 管辖范围" in st else ""
    skel = rd(f"wuye/novel/outline/vol{k}.skeleton.md")[:6000]
    rules = WY_COMMON + "\n本卷要求：" + WY_VOL[k]
    return f"【总纲本卷（旧，和要求冲突时以要求为准）】{zg}\n【设定集：管辖范围、违规分级与对手反制】{sec}\n【本卷骨架（旧，仅供参考）】{skel}\n【剧情与设定硬要求】{rd('wuye/work/prompts/plot_rules.md')[:2500]}", rules

def make_plan(b, k, todo, done_ch, docs, rules):
    a, z = b.vols[k - 1]
    locked = "\n".join(brief(get_block(b, n), n) for n in done_ch if get_block(b, n))
    old = "\n".join(brief(get_block(b, n), n) for n in todo if get_block(b, n))
    if b.name == "datang":
        schema = '{"取胜机制":"一句","卷高潮":{"章":整数,"内容":"一句"},"技术失败":{"章":整数,"内容":"","代价":""},"猜疑":{"章":整数,"内容":"","付出":""},"当众逆转":{"章":整数,"内容":"","收获":""},"郑景隆":[{"章":整数,"他赢了什么":""}],"郑氏亏空账目":[{"章":整数,"仓名与石数":""}],"配角诉求":{"牛黑子":整数,"崔砚":整数,"莫贺":整数,"老秦头":整数,"薛仁贵":整数},"裴蘅陆承业":[整数],"账本最后一页回看":整数,"要删改的旧安排":["一句"]}'
        note = "“郑景隆”“郑氏亏空账目”在本卷不该出现时填空数组；卷五卷六卷七“郑氏亏空账目”至少一条；“技术失败”“猜疑”若已写章里已有，也要在未写章再安排一次。"
    else:
        schema = '{"单元":[{"章":[起,止],"开局请求或投诉":"","两难":"","通知":"","对方钻的漏洞":"","反杀":"","打脸与收获":""}],"卷高潮":{"章":整数,"手段":""},"公章来历":整数,"涂改者":整数,"私心单元":{"李姐":整数,"林梦":整数,"陈建国":整数},"反派先赢":{"章":整数,"内容":""},"阳寿收入":[{"章":整数,"类型":"罚没或卷末结算","说明":""}],"要删改的旧安排":["一句"]}'
        note = "单元可以跨过已写章，但单元里要改的环节必须落在未写章；“阳寿收入”没有就填空数组，卷末结算只能在本卷最后一章" + ("（本卷最后一章已写，不要安排卷末结算）" if z not in todo else "") + "。“要删改的旧安排”可以点名要删的禁区内容，其余字段不得出现投票、选票、登记、核验、守则、清零、秩序值等词。"
    p = f"""你是番茄男频小说{b.title}的总编。本卷（第{a}–{z}章）已写正文的章不能改，只能改下面“未写章”的细纲。
先给出本卷未写章的修订计划，满足【修订要求】里每一条。计划里所有“章”必须是未写章之一：{todo}。
{note}
只输出一个 JSON 对象，格式：{schema}
【修订要求】
{rules}
【总编诊断（节选）】
{handbook_part(b)[:6000]}
{docs}
【已写章（锁定，只能衔接）】
{locked}
【未写章旧细纲摘要（待改）】
{old}"""
    for i in range(BATCH_TRIES):
        o = parse_json(call(b, p, f"or_{b.name}_v{k}_plan_{i}", json_mode=True))
        errs = check_plan(b, k, o, todo)
        if not errs: return o
        log(f"卷{k}计划第{i+1}次不合格：{errs}"); p += f"\n【上次不合格原因，必须改掉】{errs}"
    die(f"{b.cn}卷{k}修订计划{BATCH_TRIES}次校验不过：{errs}")

def check_plan(b, k, o, todo):
    if not isinstance(o, dict): return ["不是 JSON 对象"]
    errs = []; a, z = b.vols[k - 1]; T = set(todo)
    def ch(x, what):
        if not isinstance(x, int) or x not in T: errs.append(f"{what} 的章号 {x} 不是未写章")
    try:
        if b.name == "datang":
            for key in ("取胜机制", "卷高潮", "技术失败", "猜疑", "当众逆转", "配角诉求", "账本最后一页回看"):
                if key not in o: errs.append(f"缺 {key}")
            if errs: return errs
            c = o["卷高潮"]["章"]; ch(c, "卷高潮")
            if isinstance(c, int) and c < z - 2: errs.append(f"卷高潮第{c}章不在最后3章（{z-2}–{z}）")
            if re.search(r"成婚|大婚|婚礼|合卺|迎娶|洞房", str(o["卷高潮"].get("内容", ""))): errs.append("卷高潮不能是成婚，必须是本卷主冲突的硬兑现")
            if k == 8 and c not in (z - 2, z - 1): errs.append(f"卷八高潮（郑景隆当庭被拿下）必须在第{z-2}或{z-1}章")
            ch(o["技术失败"]["章"], "技术失败"); ch(o["猜疑"]["章"], "猜疑"); ch(o["当众逆转"]["章"], "当众逆转")
            ch(o["账本最后一页回看"], "账本最后一页回看")
            for nm, x in o["配角诉求"].items(): ch(x, f"配角诉求-{nm}")
            for x in o.get("郑景隆", []): ch(x.get("章"), "郑景隆回合")
            if 5 <= k <= 7 and not o.get("郑氏亏空账目"): errs.append("卷五–七必须安排郑氏亏空账目")
            for x in o.get("郑氏亏空账目", []):
                ch(x.get("章"), "郑氏亏空账目")
                if not re.search(r"\d|[一二三四五六七八九十百千万]+石", x.get("仓名与石数", "")): errs.append("亏空账目没写石数")
        else:
            for key in ("单元", "卷高潮", "公章来历", "涂改者", "私心单元"):
                if key not in o: errs.append(f"缺 {key}")
            if errs: return errs
            ch(o["公章来历"], "公章来历"); ch(o["涂改者"], "涂改者")
            for nm, x in o["私心单元"].items(): ch(x, f"私心单元-{nm}")
            if not o["单元"]: errs.append("没有单元")
            for u in o["单元"]:
                r = u.get("章", [])
                if isinstance(r, list) and r and all(isinstance(x, int) for x in r): r = u["章"] = [min(r), max(r)]   # 模型常写成章号列表：取首尾
                if not (isinstance(r, list) and len(r) == 2 and a <= r[0] <= r[1] <= z): errs.append(f"单元章范围不对：{r}"); continue
                if not any(x in T for x in range(r[0], r[1] + 1)): errs.append(f"单元 {r} 没有未写章")   # 未写章零散分布，单元跨度不再卡
            for x in o.get("阳寿收入", []):
                ch(x.get("章"), "阳寿收入")
                if "结算" in x.get("类型", "") and x.get("章") != z: errs.append("卷末结算只能在本卷最后一章")
                if x.get("类型", "") not in ("罚没", "卷末结算"): errs.append(f"阳寿收入类型只能是罚没或卷末结算：{x.get('类型')}")
            errs += bad_hits(b, k, json.dumps({x: y for x, y in o.items() if x != "要删改的旧安排"}, ensure_ascii=False).replace("\\n", ""))
            if k >= 4:
                hc = o["卷高潮"].get("手段", "")
                if re.search(r"会审|开会|大会|会议|宣读", hc) and k != 8: errs.append(f"卷高潮手段不得是开会/会审：{hc}")
    except Exception as e:
        errs.append(f"结构不对：{e}")
    return errs

def make_jx(b, k, done_ch, rules):
    """精修清单：已写章与要求冲突处（只记录，不改）。"""
    if not done_ch: return []
    locked = "\n".join(brief(get_block(b, n), n) + "｜" + field_val(get_block(b, n), "转折")[:80] for n in done_ch if get_block(b, n))
    p = f"""你是{b.title}的总编。下面是本卷已写正文各章的细纲摘要（正文按细纲写成），以及修订要求和总编诊断。
找出已写章里与要求冲突、留给完本后精修的问题：设定矛盾、一次性事件重复、升迁提前、取胜手段与别卷重复、反派降智、配角工具人、伏笔被提前回收或违规、禁区词。
每条一行，格式固定：第N章｜问题｜精修时怎么改（各一句）。最多15条，只列真问题，没有就输出“无”。只能引用这些章号：{done_ch}。
【修订要求】{rules}
【总编诊断（节选）】{handbook_part(b)[:6000]}
【已写章摘要】
{locked}"""
    for i in range(TRIES):
        t = call(b, p, f"or_{b.name}_v{k}_jx_{i}")
        if t is None: p += "\n【上次被截断，少列几条】"; continue
        rows = []
        for l in t.splitlines():
            m = re.match(r"\s*[-*\d.、]*\s*第\s*(\d+)\s*章\s*[｜|]\s*(.+?)\s*[｜|]\s*(.+)$", l)
            if m and int(m[1]) in done_ch: rows.append((int(m[1]), m[2].strip(), m[3].strip()))
        if rows or re.fullmatch(r"\s*无\s*", t.strip()): return rows[:15]
        p += f"\n【上次没有按“第N章｜问题｜改法”格式输出，或引用了不在 {done_ch} 里的章号】"
    log(f"{b.cn}卷{k}精修核对三次格式不对，记为失败、继续改细纲"); summary(f"- ⚠️ {b.cn}卷{k}：模型核对已写章三次格式不对，精修清单本卷缺模型核对")
    return None

def rewrite_batch(b, k, nums, plan, docs, rules, revised):
    a, z = b.vols[k - 1]
    olds = {n: get_block(b, n) for n in nums}
    for n, ob in olds.items():
        if not ob: die(f"{b.cn}第{n}章找不到原细纲（{b.src(n)}）")
    ctx_lo = max(a, nums[0] - 3); ctx_hi = min(z, nums[-1] + 2)
    neigh = []
    for n in list(range(ctx_lo, nums[0])) + list(range(nums[-1] + 1, ctx_hi + 1)):
        if n in nums: continue
        blk = revised.get(str(n)) or get_block(b, n)
        if blk: neigh.append(("（已写正文，锁定）" if written(b, n) else "（未写，修订后）" if str(n) in revised else "（未写，待后续批次修订）") + "\n" + blk)
    allb = "\n".join(brief(revised.get(str(n)) or get_block(b, n) or f"### 第{n}章：", n) for n in range(a, z + 1) if (revised.get(str(n)) or get_block(b, n)))
    def req(n):
        if b.name != "wuye": return ""
        r = sorted(set(re.findall(r"R\d+", olds[n])), key=lambda x: int(x[1:]))
        m = sorted(set(re.findall(r"(\d+)\s*个?月", field_val(olds[n], "代价"))), key=int)
        return ("；本章通知编号必须且只能是：" + "、".join(r) + "（措辞可改，编号不变，不得出现别的编号）" if r else "；本章不出现任何R编号") + ("；代价字段必须保留扣寿月数：" + "、".join(x + "个月" for x in m) if m else "")
    fmt = "\n".join(f"第{n}章字段（逐字照抄、顺序不变，不多不少）：" + "｜".join(field_names(olds[n])) + req(n) for n in nums)
    p = f"""你是番茄男频小说{b.title}的主笔。按【卷修订计划】和【修订要求】重写下面这几章的细纲：{nums}。
硬性：
- 只输出这几章，每章以“### 第 N 章：章名”开头，下面逐行“- 字段：内容”；字段名和顺序必须与该章原细纲完全一致（见【字段表】），多行字段（如分场）照原样缩进。
- 和前后已写章（锁定）严丝合缝：时间、地点、人物状态、谁知道什么都要接得上；不要改已写章发生过的事。
- 计划里落在这几章的安排必须写进对应章的核心事件/转折/爽点等字段，写具体（谁、做了什么、付出什么、得到什么）。
- 原细纲里不违反要求的好东西保留；违反要求的改掉。章名可以改。
- 不写任何说明、自检或代码块。
【修订要求】
{rules}
【卷修订计划】{json.dumps(plan, ensure_ascii=False)}
【字段表】
{fmt}
{docs}
【本卷全卷摘要（含已修订）】
{allb}
【前后相邻章细纲】
{chr(10).join(neigh)}
【这几章的原细纲（待改）】
{chr(10).join(olds[n] for n in nums)}"""
    errs = []
    for i in range(BATCH_TRIES):
        t = call(b, p, f"or_{b.name}_v{k}_{nums[0]}_{i}")
        if t is None: errs = ["输出被截断"]; p += "\n【上次输出被截断：每章写紧凑些】"; continue
        out, errs = {}, []
        for n in nums:
            m = block_re(n).search(t)
            if not m: errs.append(f"缺第{n}章"); continue
            nb = re.sub(r"\n{3,}", "\n\n", m.group(0).strip())
            nb, e = check_block(b, k, n, nb, olds[n]); errs += e; out[n] = nb
        if not errs: return out
        log(f"{b.cn}第{nums[0]}–{nums[-1]}章第{i+1}次不合格：{errs[:8]}")
        p += f"\n【上次不合格原因，必须改掉】{errs[:12]}"
    die(f"{b.cn}第{nums[0]}–{nums[-1]}章细纲{BATCH_TRIES}次校验不过：{errs[:8]}")

def earlier_rule(b, n, rid):
    for k2 in range(1, vol_of(b, n) + 1):
        for src in {b.src(x) for x in range(b.vols[k2 - 1][0], b.vols[k2 - 1][1] + 1)}:
            for m in re.finditer(r"^### 第 ?(\d+) ?章[：:].*?(?=^### 第 ?\d+ ?章|^## |\Z)", rd(src), re.S | re.M):
                if int(m.group(1)) < n and re.search(rf"{rid}(?!\d)", m.group(0)): return True
    return False

def check_block(b, k, n, nb, ob):
    errs = []
    if not re.match(rf"### 第 ?{n} ?章[：:]\s*\S", nb): errs.append(f"第{n}章章头格式不对")
    # 章头统一成原格式（“### 第 N 章：”或“### 第N章：”）
    sp = " " if re.match(r"### 第 \d", ob) else ""
    nb = re.sub(rf"^### 第 ?{n} ?章[：:]\s*", f"### 第{sp}{n}{sp}章：", nb, count=1)
    of, nf = field_names(ob), field_names(nb)
    if [norm(x) for x in of] == [norm(x) for x in nf] and of != nf:   # 只差星号/空白：按原字段名还原
        it = iter(of); nb = FIELD.sub(lambda m: f"- {next(it)}：", nb); nf = field_names(nb)
    if of != nf and len(nf) > len(of):
        it = iter([norm(x) for x in nf]); 
        if all(norm(x) in it for x in of):   # 原字段按序都在，只多了字段：删掉多出来的字段行
            parts = re.split(r"(?=^- [^：:\n]+?[：:])", nb, flags=re.M)
            keep = [parts[0]]; want = [norm(x) for x in of]; j = 0
            for seg in parts[1:]:
                nm = norm(FIELD.match(seg).group(1)) if FIELD.match(seg) else ""
                if j < len(want) and nm == want[j]: keep.append(seg); j += 1
            nb = "".join(keep).rstrip(); nf = field_names(nb)
            if [norm(x) for x in nf] == [norm(x) for x in of] and of != nf:
                it2 = iter(of); nb = FIELD.sub(lambda m: f"- {next(it2)}：", nb); nf = field_names(nb)
    if of != nf: errs.append(f"第{n}章字段不一致：应为{'｜'.join(of)}；实为{'｜'.join(nf)}")
    for f in nf:
        if len(field_val(nb, norm(f).split("（")[0])) < 1: errs.append(f"第{n}章字段“{norm(f)}”为空")
    if len(nb) < 0.55 * len(ob): errs.append(f"第{n}章太短（{len(nb)}字，原{len(ob)}字）")
    if len(nb) > 2.6 * len(ob) + 800: errs.append(f"第{n}章太长")
    nb = re.sub(r"\$?\\(?:rightarrow|to|Rightarrow)\$?", "→", nb)
    errs += [f"第{n}章{h}" for h in bad_hits(b, k, nb)]
    if b.name == "datang" and k == 8:
        z = b.vols[k - 1][1]
        if n < z and re.search(r"合卺|洞房|新房|拜堂|大婚之", nb): errs.append(f"第{n}章：成婚只能在第{z}章（之前最多赐婚、筹备）")
        if n == z and ("洛阳" not in nb or re.search(r"难波[^。\n]{0,6}(新宅|府邸)|远航|启程", nb)): errs.append(f"第{z}章必须落在洛阳新宅成婚，不在难波、不远航")
        if n < z - 2 and re.search(r"郑景隆[^。；\n]{0,30}(下狱|入狱|拿下|伏法|问斩|抄家|革职)|(拿下|收押|下狱|革职|锁拿)[^。；\n]{0,6}郑景隆", nb): errs.append(f"第{n}章：郑景隆当庭被拿下只能在第{z-2}或{z-1}章")
        if re.search(r"诡异|奇异", nb): errs.append(f"第{n}章：不写诡异、奇异的海流或岛屿")
        if re.search(r"郑景隆[^。；\n]{0,30}(下狱|入狱|拿下|死狱|革职)|(拿下|收押|下狱|革职|锁拿)[^。；\n]{0,6}郑景隆", nb):
            cs = dt_cang(); hit = [c for c in cs if c in nb]
            if cs and len(hit) < min(3, len(cs)): errs.append(f"第{n}章：查账收网要逐笔对上前卷埋下的仓名（{'、'.join(cs)}），现在只对上{hit or '无'}")
    if b.name == "datang" and re.search(r"卷[一二三四五六七八](?![轴宗帙])", nb): errs.append(f"第{n}章：细纲里不要写“卷几”这种元信息，用年份和仓名")
    if b.name == "wuye":
        orr, nrr = set(re.findall(r"R\d+", ob)), set(re.findall(r"R\d+", nb))
        extra = {r for r in nrr - orr if not earlier_rule(b, n, r)}   # 提到前面章节已贴过的通知算引用，可以
        if not orr <= nrr or extra: errs.append(f"第{n}章通知编号要与原细纲一致（账本按编号记账）：应为{sorted(orr) or '无'}，实为{sorted(nrr) or '无'}（只可额外引用前面章节已贴出的编号）")
        om = set(re.findall(r"(\d+)\s*个?月", field_val(ob, "代价"))); nm = set(re.findall(r"(\d+)\s*个?月", field_val(nb, "代价")))
        if not om <= nm: errs.append(f"第{n}章代价字段的扣寿月数要照原细纲保留：{sorted(om)}")
    return nb, errs

def splice(b, nums, out):
    """按文件分组写回（只替换仍未写正文的章），返回 (已替换, 竞争中已写成的)。"""
    done, raced = [], []
    by = {}
    for n in nums: by.setdefault(b.src(n), []).append(n)
    for src, ns in by.items():
        s = rd(src)
        bk = backup_of(b, src)
        if not os.path.exists(P(bk)): wr(bk, s)
        for n in ns:
            if written(b, n): raced.append(n); continue
            m = block_re(n).search(s)
            if not m: die(f"写回时找不到第{n}章（{src}）")
            s = s[:m.start()] + out[n].strip() + "\n\n" + s[m.end():]
            done.append(n)
        wr(src, s)
    return done, raced, sorted({b.src(n) for n in nums}), sorted({backup_of(b, b.src(n)) for n in nums})

def backup_of(b, src):
    return f"{b.name}/work/state/outline_revise/backup/" + os.path.basename(src).replace(".md", ".before.md")

SELF = open(os.path.abspath(__file__), encoding="utf-8").read()
def reexec_if_changed():
    if os.getenv("OR_REEXEC") != "1" and open(os.path.abspath(__file__), encoding="utf-8").read() != SELF:
        log("拉到新版脚本，重启自身"); os.environ["OR_REEXEC"] = "1"
        os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)] + sys.argv[1:])

def do_vol(b, k, fresh=False, redo=()):
    pull(); reexec_if_changed()
    if b.name == "wuye" and SET_MARK not in rd("wuye/novel/01-设定集.md"):
        die("设定集还没有“管辖范围、违规分级与对手反制”补节（wuye_setting 未成功），细纲不能先用这些规则")
    a, z = b.vols[k - 1]
    sp = state_path(b, k)
    st = {} if fresh else json.loads(rd(sp, "{}") or "{}")
    todo = [n for n in range(a, z + 1) if not written(b, n) and get_block(b, n)]
    if not todo: log(f"{b.cn}卷{k}没有未写章"); return
    done_ch = [n for n in range(a, z + 1) if written(b, n)]
    docs, rules = context_docs(b, k)
    if not st.get("plan"):
        st = {"plan": make_plan(b, k, todo, done_ch, docs, rules), "revised": {}, "raced": [], "todo_at_start": todo, "started": now()}
        rows = make_jx(b, k, done_ch, rules)
        wr(f"{JXDIR}/{b.name}-vol{k}.md", f"### {b.cn} 卷{k}（第{a}–{z}章，模型对已写章的核对，{now()}）\n" +
           ("- ⚠️ 模型核对三次格式不对，本卷待人工补核\n" if rows is None else "\n".join(f"- [ ] 第{n}章｜{q}｜{f}" for n, q, f in rows) + "\n" if rows else "- 无\n"))
        wr(sp, json.dumps(st, ensure_ascii=False, indent=1))
        commit(f"{b.name} 卷{k}细纲修订：修订计划＋精修清单", [sp, f"{JXDIR}/{b.name}-vol{k}.md"])
    plan = st["plan"]
    for n in redo: st["revised"].pop(str(n), None)
    rest = [n for n in todo if str(n) not in st["revised"] and n not in st["raced"]]
    bs = 3 if b.name == "wuye" else BATCH
    for i in range(0, len(rest), bs):
        pull()
        nums = [n for n in rest[i:i + bs] if not written(b, n)]
        st["raced"] += [n for n in rest[i:i + bs] if written(b, n)]
        if not nums: continue
        old_blocks = {n: get_block(b, n) for n in nums}
        out = rewrite_batch(b, k, nums, plan, docs, rules, st["revised"])
        pull()
        done, raced, files, bks = splice(b, nums, out)
        for n in done:
            st["revised"][str(n)] = out[n]
            if b.name == "wuye":
                ov, nv = field_val(old_blocks[n], "本章通知"), field_val(out[n], "本章通知")
                if re.search(r"R\d+", ov) and norm(ov) != norm(nv):
                    st.setdefault("notice_changed", {})[str(n)] = {"旧": ov[:200], "新": nv[:200]}
        st["raced"] += raced
        wr(sp, json.dumps(st, ensure_ascii=False, indent=1))
        commit(f"{b.name} 卷{k}细纲修订：第{nums[0]}–{nums[-1]}章（免费模型改写，校验通过）", files + bks + [sp])
        log(f"{b.cn}卷{k}：已修订 {done}，竞争中已写成 {raced}")
    if st["raced"]:
        jx = rd(f"{JXDIR}/{b.name}-vol{k}.md").rstrip() + "\n" + "\n".join(
            f"- [ ] 第{n}章｜修订细纲期间已按旧细纲写成正文｜精修时对照修订计划（{sp}）补齐本卷要求" for n in sorted(set(st["raced"])) if f"第{n}章｜修订细纲期间" not in rd(f"{JXDIR}/{b.name}-vol{k}.md")) + "\n"
        wr(f"{JXDIR}/{b.name}-vol{k}.md", jx)
    if st.get("notice_changed"):
        jx = rd(f"{JXDIR}/{b.name}-vol{k}.md")
        add = [f"- [ ] 第{n}章｜细纲改写了本章通知措辞（编号不变）：旧“{v['旧']}”→新“{v['新']}”｜账本（facts.md）里该编号原文由账本负责方同步，正文按新细纲" for n, v in sorted(st["notice_changed"].items(), key=lambda x: int(x[0])) if f"第{n}章｜细纲改写了本章通知" not in jx]
        if add: wr(f"{JXDIR}/{b.name}-vol{k}.md", jx.rstrip() + "\n" + "\n".join(add) + "\n")
    st["finished"] = now(); wr(sp, json.dumps(st, ensure_ascii=False, indent=1))
    commit(f"{b.name} 卷{k}细纲修订完成：{len(st['revised'])}章", [sp, f"{JXDIR}/{b.name}-vol{k}.md"])
    summary(f"- {b.cn}卷{k}：修订 {len(st['revised'])} 章（{min(map(int, st['revised']), default='-')}–{max(map(int, st['revised']), default='-')}），竞争中已写成 {sorted(set(st['raced']))}")

def collect():
    pull()
    s = rd(JXFILE)
    parts = sorted(f for f in os.listdir(P(JXDIR)) if f.endswith(".md")) if os.path.isdir(P(JXDIR)) else []
    body = "\n\n".join(rd(f"{JXDIR}/{f}").strip() for f in parts)
    A, B = "<!-- 模型核对 开始 -->", "<!-- 模型核对 结束 -->"
    if A not in s: die("research/精修清单.md 缺少合并标记")
    s = s.split(A)[0] + A + "\n" + body + "\n" + B + s.split(B)[1]
    wr(JXFILE, s)
    n = len(re.findall(r"^- \[ \]", s, re.M))
    commit(f"精修清单合并（{n} 条）", [JXFILE])
    summary(f"- 精修清单共 {n} 条"); log(f"精修清单 {n} 条")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--book"); ap.add_argument("--vol", type=int); ap.add_argument("--setting", action="store_true")
    ap.add_argument("--collect", action="store_true"); ap.add_argument("--fresh", action="store_true"); ap.add_argument("--redo", default="")
    ap.add_argument("--minutes", type=int, default=150)
    a = ap.parse_args()
    DEADLINE = time.time() + a.minutes * 60
    if a.collect: collect(); sys.exit(0)
    b = load_book(a.book)
    os.environ[b.deadline_env] = str(DEADLINE)
    if a.setting: do_setting(b)
    elif a.vol: do_vol(b, a.vol, a.fresh, [int(x) for x in a.redo.split(",") if x.strip()])
    else: die("缺 --vol / --setting / --collect")
