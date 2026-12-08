#!/usr/bin/env python3
"""qiusheng 自制扫描（从 wuye 复制，人名换成宗铖）：禁用词、旁白破折号、半角引号、心理总结句、句号密度、短句连排、比喻密度。"""
import re, sys
p = sys.argv[1]
raw = open(p, encoding='utf-8').read()
lines = [l for l in raw.splitlines() if l.strip() and not l.startswith('#')]
text = '\n'.join(lines)
han = len(re.findall(r'[\u4e00-\u9fff]', text))
fails, warns = [], []
banned = ['瞬间','系统面板','宿主','叮！','重生','逆袭','霸总','仿佛','不禁','一丝','一抹','嘴角勾起','眼中闪过','空气仿佛凝固','心中一凛','倒吸一口凉气','难以言喻','不容置疑','深邃','微微一笑','缓缓开口','这一刻，','命运的齿轮','注定无人入眠','才刚刚开始','他不知道的是','她不知道的是','这意味着','由此可见','真正重要的是','不难看出','事实证明','不易察觉','指节泛白','指尖轻叩','眸光','如潮水般']
for w in banned:
    # “一抹”只禁量词用法（一抹笑意）；“胡乱一抹，”是动词，不算
    n = len(re.findall(r'一抹(?![了，。！？、；把着过”\s])', text)) if w == '一抹' else text.count(w)
    if n: fails.append(f'禁用词「{w}」×{n}')
# 对白外文本
narr = re.sub(r'“[^”]*”', '', text)
if '——' in narr: fails.append(f'旁白破折号 ×{narr.count("——")}')
if re.search(r'"', text): fails.append(f'半角引号 ×{text.count(chr(34))}')
m = re.findall(r'(他|她|宗铖)(知道|意识到|看出|明白了)[^，。]*(是|不是|在)', narr)
if m: fails.append(f'心理总结句（他知道/意识到…是）×{len(m)}')
m = re.findall(r'不是[^，。！？]{1,20}[，,]?(而是)', narr)
if m: fails.append(f'不是A而是B ×{len(m)}')
tier2 = ['脸色一变','深吸一口气','猛地','突然','似乎','微微']
t2 = sum(narr.count(w) for w in tier2)
if han and t2 / han * 1000 > 3: warns.append(f'Tier2 套词每千字 {t2/han*1000:.1f}（上限3）')
periods = narr.count('。')
if han:
    d = periods / han * 100
    if d < 4 or d > 9: warns.append(f'句号密度每百字 {d:.1f}（目标5–8）')
# 短句连排
sents = [s for s in re.split(r'[。！？\n]', narr) if s.strip()]
run = best = 0
for s in sents:
    run = run + 1 if len(s.strip()) <= 8 else 0
    best = max(best, run)
if best >= 4: warns.append(f'≤8字短句连排 {best} 句')
sim = len(re.findall(r'像|好像|如同|似的|一般', narr))
if han and sim / han * 1000 > 6: warns.append(f'比喻标记每千字 {sim/han*1000:.1f}（上限6）')
print(f'汉字 {han}')
for f in fails: print('[FAIL]', f)
for w in warns: print('[WARN]', w)
print('自制扫描：', '通过' if not fails else '未通过')
sys.exit(1 if fails else 0)
