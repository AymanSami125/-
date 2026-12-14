#!/usr/bin/env python3
"""يضيف إلى tadakhul_dailymed.json نصوص التداخلات من نشرات DailyMed للأدوية التي ليس لها نشرة في الملف.
لكل دواء: يسحب قسم "Drug Interactions" من أحدث نشرة له، ويستخرج الجمل التي تذكر أدوية أخرى،
ويضيفها كأدلة للأزواج (نفس صيغة الملف الحالي، والترجمات القديمة تبقى كما هي).
يعمل على GitHub Actions (fetch-labels.yml) بدون أي شيء على جهازك.
    python3 build_dailymed_pairs.py                 # كل الأدوية الناقصة
    python3 build_dailymed_pairs.py --test mebendazole   # تجربة دواء واحد (يطبع ما وجده)
"""
import json, re, sys, time, os, datetime, urllib.request, urllib.parse, urllib.error
import xml.etree.ElementTree as ET

DM = 'https://dailymed.nlm.nih.gov/dailymed/services/v2/'
HEAD = {'User-Agent': 'tadakhul-app-builder/1.0'}
CACHE = 'dm_cache'
SS = set('hydrochloride hcl sodium potassium calcium sulfate sulphate phosphate acetate maleate tartrate citrate mesylate besylate succinate fumarate bromide chloride nitrate hydrobromide dihydrate monohydrate anhydrous disodium magnesium bitartrate gluconate lactate hydrate sesquihydrate dimesylate dipropionate propionate valerate hemihydrate trihydrate tosylate edisylate pamoate stearate oxalate carbonate'.split())
METALS = {'calcium', 'sodium', 'potassium', 'magnesium', 'disodium'}
STOP = {'sodium', 'potassium', 'calcium', 'magnesium', 'iron', 'zinc', 'water', 'salt', 'sugar', 'oil', 'milk', 'acid', 'glucose', 'insulin human', 'vitamin', 'lead', 'copper', 'gold', 'silver', 'carbon', 'oxygen', 'nitrogen', 'iodine', 'lithium carbonate'}

def norm(n):
    n = n.lower(); n = re.sub(r'\[[^\]]*\]|\([^)]*\)', '', n); n = n.replace(',', ' ')
    w = [x for x in re.split(r'\s+', n.strip()) if x]
    w2 = [x for i, x in enumerate(w) if i == 0 or x not in SS]
    if len(w2) == 1 and w2[0] in METALS: w2 = w
    return ' '.join(w2)

def get(url):
    for k in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEAD), timeout=60) as r: return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404: return None
            time.sleep(2 * (k + 1))
        except Exception: time.sleep(2 * (k + 1))
    return None

ln = lambda e: e.tag.split('}')[-1]
def interactions_from_spl(xml_bytes):
    try: root = ET.fromstring(xml_bytes)
    except ET.ParseError: return ''
    by_title = ''
    for sec in root.iter():
        if ln(sec) != 'section': continue
        code = next((c.get('code') for c in sec if ln(c) == 'code'), None)
        title = ' '.join(' '.join(c.itertext()) for c in sec if ln(c) == 'title')
        txt = None
        if code == '34073-7':
            txt = re.sub(r'\s+', ' ', ' '.join(sec.itertext())).strip()
            if len(txt) >= 40: return txt[:40000]
        elif not by_title and re.search(r'drug\s+interactions?|interactions? with', title, re.I):
            txt = re.sub(r'\s+', ' ', ' '.join(sec.itertext())).strip()   # نشرات قديمة بلا رمز LOINC
            if len(txt) >= 40: by_title = txt[:40000]
    return by_title

def variants(name):
    base = re.sub(r'\(.*?\)', '', name).strip()
    stripped = ' '.join(w for i, w in enumerate(base.split()) if i == 0 or w.lower() not in SS)
    return list(dict.fromkeys([base, stripped]))

def fetch_interactions(name):
    for v in variants(name):
        raw = get(f"{DM}spls.json?drug_name={urllib.parse.quote(v)}&name_type=g&pagesize=25"); time.sleep(0.25)
        if not raw: continue
        try: data = json.loads(raw).get('data', [])
        except Exception: continue
        data.sort(key=lambda d: d.get('published_date', ''), reverse=True)
        for d in data[:6]:
            sid = d['setid']; path = os.path.join(CACHE, sid + '.txt')
            if os.path.exists(path): t = open(path, encoding='utf-8').read()
            else:
                xml = get(f"{DM}spls/{sid}.xml"); time.sleep(0.25)
                t = interactions_from_spl(xml) if xml else ''
                open(path, 'w', encoding='utf-8').write(t)
            if t: return {'setid': sid, 'title': d.get('title', ''), 'text': t}
    for v in variants(name):                                # بديل: openFDA (يجمّع أقسام النشرات القديمة أيضاً)
        raw = get(f"https://api.fda.gov/drug/label.json?search=openfda.generic_name:%22{urllib.parse.quote(v)}%22&limit=3"); time.sleep(0.4)
        if not raw: continue
        try: results = json.loads(raw).get('results', [])
        except Exception: continue
        for r in results:
            t = re.sub(r'\s+', ' ', ' '.join(r.get('drug_interactions', []))).strip()
            if len(t) >= 40: return {'setid': r.get('set_id', ''), 'title': 'openFDA', 'text': t[:40000]}
    return None

# ---------- استخراج الأزواج ----------
class Ctx:
    def __init__(self, m, ddnames):
        self.m = m
        self.names = {}                                    # اسم مطبّع -> رقم الدواء
        for i, n in enumerate(m['drugs']): self.names.setdefault(norm(n), i)
        for a, i in m.get('alias', []): self.names.setdefault(norm(a), i)
        for n in ddnames:
            k = norm(n)
            if k not in self.names:
                m['drugs'].append(n); self.names[k] = len(m['drugs']) - 1
        self.sidx = {s: i for i, s in enumerate(m['sents'])}
    def mentions(self, sent):
        toks = re.findall(r"[a-z0-9][a-z0-9\-']*", sent.lower()); found = set(); i = 0
        while i < len(toks):
            hit = 0
            for n in (3, 2, 1):
                ph = ' '.join(toks[i:i + n])
                if len(ph) >= 4 and ph not in STOP:
                    k = norm(ph)
                    if k in self.names and k not in STOP: found.add(self.names[k]); hit = n; break
            i += hit or 1
        return found
    def sent_id(self, s):
        if s not in self.sidx: self.m['sents'].append(s); self.sidx[s] = len(self.m['sents']) - 1
        return self.sidx[s]

def split_sentences(text):
    parts = re.split(r'(?<!e\.g)(?<!i\.e)(?<!vs)(?<=[.;])\s+(?=[A-Z(\d•\u2022])', text)
    out = []
    for p in parts:
        p = p.strip()
        while len(p) > 700:                                # جمل طويلة جداً: نقطعها عند فاصلة منقوطة/فاصلة
            cut = max(p.rfind('; ', 0, 700), p.rfind(', ', 0, 700))
            if cut < 200: cut = 700
            out.append(p[:cut + 1].strip()); p = p[cut + 1:].strip()
        if len(p) >= 25: out.append(p)
    return out

def add_label(ctx, lidx, text):
    """يضيف أدلة الأزواج من نص قسم التداخلات لدواء رقمه lidx. يرجع (جمل جديدة، أزواج جديدة)."""
    ev = ctx.m['ev']; n_s = n_p = 0; lname = norm(ctx.m['drugs'][lidx]); seen_pair = set()
    for s in split_sentences(text):
        men = ctx.mentions(s)
        others = [x for x in men if x != lidx]
        if not others or len(others) > 15: continue
        both = 1 if lidx in men else 0
        sid = ctx.sent_id(s); n_s += 1
        for o in others:
            lo, hi = min(lidx, o), max(lidx, o); key = f'{lo},{hi}'
            row = [sid, 0 if lidx == lo else 1, 1, [], both]
            if key not in ev: ev[key] = [1, [row]]; n_p += 1
            else:
                if key not in seen_pair: ev[key][0] += 1
                ev[key][1].append(row)
            seen_pair.add(key)
    return n_s, n_p

def main():
    os.makedirs(CACHE, exist_ok=True)
    m = json.load(open('tadakhul_dailymed.json', encoding='utf-8'))
    dd = json.load(open('ddinter.json', encoding='utf-8'))['drugs']
    ctx = Ctx(m, dd)
    if len(sys.argv) > 2 and sys.argv[1] == '--test':
        n = sys.argv[2]; r = fetch_interactions(n)
        if not r: print('لم تُوجد نشرة'); return
        print(r['title'], '|', r['setid'], '|', len(r['text']), 'حرف'); print(r['text'][:400])
        lidx = ctx.names.get(norm(n)); print('أدوية مذكورة:', sorted({m['drugs'][x] for s in split_sentences(r['text']) for x in ctx.mentions(s) if x != lidx})[:30]); return
    src = set()
    for k, (v, rows) in m['ev'].items():
        lo, hi = map(int, k.split(','))
        for r in rows: src.add(hi if r[1] else lo)
    n_before = len(m['sents']); p_before = len(m['ev'])
    targets = [i for i in range(len(m['drugs'])) if i not in src]
    res_path = os.path.join(CACHE, 'results.json')
    res = json.load(open(res_path, encoding='utf-8')) if os.path.exists(res_path) else {}
    t0 = time.time(); none = []
    for k, i in enumerate(targets, 1):
        name = m['drugs'][i]
        if name not in res: res[name] = fetch_interactions(name)
        if k % 20 == 0:
            json.dump(res, open(res_path, 'w', encoding='utf-8'), ensure_ascii=False)
            print(f'{k}/{len(targets)}  ({int(time.time() - t0)} ث)', flush=True)
    json.dump(res, open(res_path, 'w', encoding='utf-8'), ensure_ascii=False)
    got = 0
    for i in targets:
        r = res.get(m['drugs'][i])
        if not r: none.append(m['drugs'][i]); continue
        add_label(ctx, i, r['text']); got += 1
    m['source'] = (m.get('source', '') + ' + DailyMed SPL (إضافة ' + datetime.date.today().isoformat() + ')')[:200]
    m['built'] = datetime.date.today().isoformat()
    json.dump(m, open('tadakhul_dailymed.json', 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    rep = (f'أدوية بلا نشرة سابقاً: {len(targets)} | وُجد لها قسم تداخلات: {got} | لم يوجد: {len(none)}\n'
           f'جمل جديدة: {len(m["sents"]) - n_before} | أزواج جديدة: {len(m["ev"]) - p_before} | مجموع الجمل: {len(m["sents"])} (المترجم منها: {len(m.get("ar", {}))})\n\nلم توجد لها نشرة/قسم:\n' + '\n'.join(none))
    open('coverage_report.txt', 'w', encoding='utf-8').write(rep); print(rep[:700])

if __name__ == '__main__':
    main()
