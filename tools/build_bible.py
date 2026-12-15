#!/usr/bin/env python3
"""大唐结构手术 P0-1：从正文抽取总账表、时间线表初稿（脚本抽取，Hark 定版）。
用法：python3 tools/build_bible.py  → datang/bible/时间线表.md、总账表.md
抽取结果只是对表线索，不是定论；定版值写在各表“定版”栏，脚本重跑不覆盖定版段（定版写在 *_定版.md）。"""
import re, glob, os, collections

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CH = os.path.join(ROOT, 'datang/novel/chapters')
OUT = os.path.join(ROOT, 'datang/bible')
os.makedirs(OUT, exist_ok=True)

NUM = {'零':0,'〇':0,'一':1,'二':2,'两':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9,'十':10,'廿':20,'百':100,'千':1000,'万':10000}
def cn2int(s):
    if s.isdigit(): return int(s)
    total, sec, cur = 0, 0, 0
    for ch in s:
        v = NUM.get(ch)
        if v is None: return None
        if v == 10000:
            total += (sec + cur) * 10000; sec = cur = 0
        elif v in (10, 100, 1000):
            sec += (cur or 1) * v; cur = 0
        elif v == 20:
            sec += 20; cur = 0
        else:
            cur = v
    return total + sec + cur

YEAR = {'十九':19,'二十':20,'二十一':21,'二十二':22,'二十三':23}
SEASONS = ['正月','腊月','开春','初春','暮春','盛夏','入夏','初夏','入秋','深秋','秋风','初冬','入冬','隆冬','寒冬','大雪','冰封','化冻']
PLACES = ['安市','驻跸山','辽东城','白岩','建安','乌骨','平壤','鸭绿水','辽水','营州','幽州','洛阳','长安','太极宫','新罗','金城','百济','泗沘','熊津','倭国','扶桑','飞鸟','难波','对马','筑紫','卑沙','海上','登州','莱州','泊汋','南苏','新城','国内城']
RANKS = ['队正','旅帅','校尉','果毅都尉','折冲都尉','游击将军','宣威将军','明威将军','定远将军','忠武将军','壮武将军','云麾将军','郎将','中郎将','将军','大将军','总管','都督','都护','刺史','县男','县子','县伯','县侯','县公','郡公','国公']
GRANT = re.compile(r'(授|封|擢|拜|加|迁|晋|升|任命|敕)[^。！？\n“”]{0,14}?(' + '|'.join(sorted(RANKS, key=len, reverse=True)) + ')')

def chapters():
    for p in sorted(glob.glob(os.path.join(CH, '第*章.md'))):
        n = int(re.search(r'第(\d+)章', p).group(1))
        t = open(p, encoding='utf-8').read()
        title = t.splitlines()[0].lstrip('# ').strip() if t else ''
        yield n, title, t

def timeline(rows):
    out = ['# 大唐时间线表（P0-1 初稿：脚本抽取，待 Hark 定版）', '',
           '> 生成：tools/build_bible.py。每章日期取正文首个“贞观X年X月”，无则沿用上一章（标“~”）。',
           '> “⚠倒退”= 本章明写日期早于上一章（回忆段也会误报，需人工判）。授官列只抽“授/封/擢/拜…+官名”句，同一官名授多次即重复授官嫌疑。', '',
           '| 章 | 章题 | 日期 | 季节词 | 主地点 | 授官/封赏线索 | 标记 |', '|---|---|---|---|---|---|---|']
    last = None
    grants = collections.defaultdict(list)
    for n, title, t in rows:
        dates = []
        for m in re.finditer(r'贞观(十九|二十一|二十二|二十三|二十)年(?:的)?([正一二三四五六七八九十腊冬]{1,3})月', t):
            mo = m.group(2); mo = {'正':'1','腊':'12','冬':'11'}.get(mo, mo)
            mi = cn2int(mo) if not mo.isdigit() else int(mo)
            if mi and 1 <= mi <= 12: dates.append((YEAR[m.group(1)], mi))
        mark = ''
        if dates:
            d = dates[0]
            if last and d < last and not re.search(r'回想|想起|那年|当年|记得', t[:max(0,t.find('贞观'))+200][-200:]):
                mark = '⚠倒退'
            last = d if (not last or d >= last or len(set(dates)) == 1) else last
            ds = f'{d[0]}年{d[1]}月'
        else:
            ds = f'~{last[0]}年{last[1]}月' if last else '~'
        seas = [s for s in SEASONS if s in t]
        sc = collections.Counter({p: t.count(p) for p in PLACES if p in t})
        place = '、'.join(p for p, _ in sc.most_common(2))
        g = []
        for m in GRANT.finditer(t):
            r = m.group(2)
            if r in ('将军', '大将军'): continue
            g.append(r); grants[r].append(n)
        g = '、'.join(dict.fromkeys(g))
        out.append(f'| {n} | {title.split(" ",1)[-1]} | {ds} | {"、".join(seas[:2])} | {place} | {g} | {mark} |')
    out += ['', '## 授官汇总（同一官名多章出现 = 重复授官嫌疑，定版只记一次）', '']
    for r in RANKS:
        if grants.get(r):
            ch = sorted(set(grants[r]))
            out.append(f'- {r}：第{"、".join(map(str, ch))}章' + ('　⚠多次' if len(ch) > 1 else ''))
    out += ['', '## 定版（Hark 审定后填，脚本不改此段以下）', '',
            '- 游击将军：授予章待定（线索 110/111/119 三授，结构手术清单 P0-2）',
            '- 折冲都尉：授予章待定（线索 75/77）', '']
    return '\n'.join(out)

QTY = r'(?<![数几余])([0-9零〇一二两三四五六七八九十百千万]{1,8})'
CATS = {
    '兵力': re.compile(QTY + r'(?:余|多)?(?:名|个)?(人马|兵马|精兵|骑兵|步卒|将士|弟兄|兵|骑|卒)'),
    '存粮': re.compile(QTY + r'(?:余|多)?(石|斛|车粮|袋粮|担)'),
    '银钱': re.compile(QTY + r'(?:余|多)?(贯|两银|两金|金饼|匹绢|缗)'),
}
PROPS = {'蓝皮账本': '蓝皮账本', '护身符': '护身符', '水晶': '水晶', '万春木牌': '万春', '印信': '印信'}

def ledger(rows):
    out = ['# 大唐总账表（P0-1 初稿：脚本抽取，待 Hark 定版）', '',
           '> 生成：tools/build_bible.py。每章列出带数字的兵力/存粮/银钱句（最多3条/类），供逐章对表；“定版”段由 Hark 审定后手填。',
           '> 已知病：数字账目失算（兵力前后对不上、粮食批次混用）。修稿时以定版为准，正文与定版冲突即改正文。', '']
    props = collections.defaultdict(list)
    body = []
    for n, title, t in rows:
        lines = []
        for cat, rx in CATS.items():
            hits = []
            for m in rx.finditer(t):
                v = cn2int(m.group(1))
                if v is None or v < 10: continue
                s = t.rfind('\n', 0, m.start()) + 1; e = t.find('\n', m.end())
                sent = t[s:e if e > 0 else None].strip()
                if len(sent) > 60:
                    a = max(0, m.start() - s - 25); sent = '…' + sent[a:a + 55] + '…'
                hits.append(f'{m.group(1)}{m.group(2)}「{sent}」')
                if len(hits) >= 3: break
            if hits: lines.append(f'- {cat}：' + '；'.join(hits))
        for k, w in PROPS.items():
            c = t.count(w)
            if c: props[k].append((n, c))
        if lines:
            body.append(f'### 第{n}章 {title.split(" ",1)[-1]}')
            body += lines; body.append('')
    out += ['## 关键道具出场（章:次数）', '']
    for k, v in props.items():
        out.append(f'- {k}：共{len(v)}章，首见第{v[0][0]}章，末见第{v[-1][0]}章')
    m = [n for n, _ in props.get('水晶', [])]
    out += ['', '## 定版（Hark 审定后填）', '',
            '- 兵力：陆兴汉所部各阶段编制（队/旅/团/府/军）、驻军、冬营分层——待定',
            '- 存粮：按批次编号（第1批…），每批来源、数量、去向——待定',
            '- 银钱：——待定',
            '- 护身符：定版一件（外形、来源、去向）——待定',
            f'- 水晶：数目与碎裂计数——待定（出场章：{"、".join(map(str, m[:30]))}{"…" if len(m) > 30 else ""}）',
            '- 伤情/身份链：老秦头（毒箭→左臂废→截肢一次，伙夫另名）、陆承业复职缘由——待定', '',
            '## 逐章数字线索', ''] + body
    return '\n'.join(out)

if __name__ == '__main__':
    rows = list(chapters())
    open(os.path.join(OUT, '时间线表.md'), 'w', encoding='utf-8').write(timeline(rows))
    open(os.path.join(OUT, '总账表.md'), 'w', encoding='utf-8').write(ledger(rows))
    print('chapters', len(rows))
