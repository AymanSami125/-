#!/usr/bin/env python3
"""يضيف إلى ملف التداخلات نصوص التداخلات من نشرات DailyMed للأدوية التي ليس لها نشرة في الملف.
يعمل على النسخة الكاملة دون حذف أو اختصار، ويحفظ في ملف جديد بشكل آمن دون الكتابة فوق الأصل.
الاستخدام:
    python3 build_dailymed_pairs.py
    python3 build_dailymed_pairs.py --test mebendazole
"""
import argparse
import datetime
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

DM = "https://dailymed.nlm.nih.gov/dailymed/services/v2/"
HEAD = {"User-Agent": "tadakhul-app-builder/1.0"}
CACHE = "dm_cache"
SS = set(
    "hydrochloride hcl sodium potassium calcium sulfate sulphate phosphate acetate maleate "
    "tartrate citrate mesylate besylate succinate fumarate bromide chloride nitrate "
    "hydrobromide dihydrate monohydrate anhydrous disodium magnesium bitartrate gluconate "
    "lactate hydrate sesquihydrate dimesylate dipropionate propionate valerate hemihydrate "
    "trihydrate tosylate edisylate pamoate stearate oxalate carbonate".split()
)
METALS = {"calcium", "sodium", "potassium", "magnesium", "disodium"}
STOP = {
    "sodium", "potassium", "calcium", "magnesium", "iron", "zinc", "water", "salt",
    "sugar", "oil", "milk", "acid", "glucose", "insulin human", "vitamin", "lead",
    "copper", "gold", "silver", "carbon", "oxygen", "nitrogen", "iodine", "lithium carbonate"
}

INPUT_CANDIDATES = [
    "tadakhul_dailymed_complete.json",
    "tadakhul_dailymed 3.json",
    "tadakhul_dailymed.json",
]
DEFAULT_OUTPUT = "tadakhul_dailymed_complete.json"
MAX_OTHERS_PER_SENT = 120
MAX_SECTION_CHARS = 120000
MAX_SENT_CHARS = 1500


def norm(n: str) -> str:
    n = (n or "").lower()
    n = re.sub(r"\[[^\]]*\]|\([^)]*\)", "", n)
    n = n.replace(",", " ")
    w = [x for x in re.split(r"\s+", n.strip()) if x]
    w2 = [x for i, x in enumerate(w) if i == 0 or x not in SS]
    if len(w2) == 1 and w2[0] in METALS:
        w2 = w
    return " ".join(w2)


def get(url: str):
    for k in range(4):
        try:
            req = urllib.request.Request(url, headers=HEAD)
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(2 * (k + 1))
        except Exception:
            time.sleep(2 * (k + 1))
    return None


def ln(elem) -> str:
    return elem.tag.split("}")[-1]


def interactions_from_spl(xml_bytes: bytes) -> str:
    if not xml_bytes:
        return ""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return ""
    by_title = ""
    for sec in root.iter():
        if ln(sec) != "section":
            continue
        code = next((c.get("code") for c in sec if ln(c) == "code"), None)
        title = " ".join(" ".join(c.itertext()) for c in sec if ln(c) == "title")
        if code == "34073-7":
            txt = re.sub(r"\s+", " ", " ".join(sec.itertext())).strip()
            if len(txt) >= 25:
                return txt[:MAX_SECTION_CHARS]
        elif not by_title and re.search(r"drug\s+interactions?|interactions?\s+with", title, re.I):
            txt = re.sub(r"\s+", " ", " ".join(sec.itertext())).strip()
            if len(txt) >= 25:
                by_title = txt[:MAX_SECTION_CHARS]
    return by_title


def variants(name: str):
    base = re.sub(r"\(.*?\)", "", name or "").strip()
    stripped = " ".join(w for i, w in enumerate(base.split()) if i == 0 or w.lower() not in SS)
    out = []
    for item in (base, stripped):
        item = item.strip()
        if item and item not in out:
            out.append(item)
    return out


def fetch_interactions(name: str):
    for v in variants(name):
        raw = get(f"{DM}spls.json?drug_name={urllib.parse.quote(v)}&name_type=g&pagesize=25")
        time.sleep(0.25)
        if not raw:
            continue
        try:
            data = json.loads(raw.decode("utf-8", errors="replace")).get("data", [])
        except Exception:
            continue
        data.sort(key=lambda d: d.get("published_date", ""), reverse=True)
        for d in data[:6]:
            sid = d.get("setid")
            if not sid:
                continue
            path = os.path.join(CACHE, f"{sid}.txt")
            if os.path.exists(path):
                with open(path, encoding="utf-8") as fp:
                    t = fp.read()
            else:
                xml = get(f"{DM}spls/{sid}.xml")
                time.sleep(0.25)
                t = interactions_from_spl(xml) if xml else ""
                with open(path, "w", encoding="utf-8") as fp:
                    fp.write(t)
            if t:
                return {"setid": sid, "title": d.get("title", ""), "text": t}

    for v in variants(name):
        raw = get(
            f"https://api.fda.gov/drug/label.json?search=openfda.generic_name:%22{urllib.parse.quote(v)}%22&limit=3"
        )
        time.sleep(0.4)
        if not raw:
            continue
        try:
            results = json.loads(raw.decode("utf-8", errors="replace")).get("results", [])
        except Exception:
            continue
        for r in results:
            t = re.sub(r"\s+", " ", " ".join(r.get("drug_interactions", []))).strip()
            if len(t) >= 25:
                return {"setid": r.get("set_id", ""), "title": "openFDA", "text": t[:MAX_SECTION_CHARS]}
    return None


class Ctx:
    def __init__(self, m: dict, ddnames):
        self.m = m
        self.m.setdefault("drugs", [])
        self.m.setdefault("alias", [])
        self.m.setdefault("sents", [])
        self.m.setdefault("ev", {})
        self.names = {}
        for i, n in enumerate(self.m["drugs"]):
            if isinstance(n, str) and n.strip():
                self.names.setdefault(norm(n), i)
        for pair in self.m.get("alias", []):
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                a, i = pair
                if isinstance(a, str) and isinstance(i, int) and 0 <= i < len(self.m["drugs"]):
                    self.names.setdefault(norm(a), i)
        for n in ddnames:
            if isinstance(n, str) and n.strip():
                k = norm(n)
                if k and k not in self.names:
                    self.m["drugs"].append(n)
                    self.names[k] = len(self.m["drugs"]) - 1
        self.sidx = {s: i for i, s in enumerate(self.m["sents"]) if isinstance(s, str)}

    def mentions(self, sent: str):
        toks = re.findall(r"[a-z0-9][a-z0-9\-']*", (sent or "").lower())
        found = set()
        i = 0
        while i < len(toks):
            hit = 0
            for n in (3, 2, 1):
                if i + n > len(toks):
                    continue
                ph = " ".join(toks[i : i + n])
                if len(ph) >= 4 and ph not in STOP:
                    k = norm(ph)
                    if k in self.names and k not in STOP:
                        found.add(self.names[k])
                        hit = n
                        break
            i += hit or 1
        return found

    def sent_id(self, s: str) -> int:
        if s not in self.sidx:
            self.m["sents"].append(s)
            self.sidx[s] = len(self.m["sents"]) - 1
        return self.sidx[s]


def split_sentences(text: str):
    parts = re.split(r"(?<!e\.g)(?<!i\.e)(?<!vs)(?<=[.;])\s+(?=[A-Z(\d•\u2022])", text or "")
    out = []
    for p in parts:
        p = p.strip()
        while len(p) > MAX_SENT_CHARS:
            cut = max(p.rfind("; ", 0, MAX_SENT_CHARS), p.rfind(", ", 0, MAX_SENT_CHARS))
            if cut < 250:
                cut = MAX_SENT_CHARS
            chunk = p[: cut + 1].strip()
            if chunk:
                out.append(chunk)
            p = p[cut + 1 :].strip()
        if len(p) >= 20:
            out.append(p)
    return out


def add_label(ctx: Ctx, lidx: int, text: str):
    ev = ctx.m["ev"]
    n_s = n_p = 0
    seen_pair = set()
    for s in split_sentences(text):
        men = ctx.mentions(s)
        others = [x for x in men if x != lidx]
        if not others or len(others) > MAX_OTHERS_PER_SENT:
            continue
        both = 1 if lidx in men else 0
        sid = ctx.sent_id(s)
        n_s += 1
        for o in others:
            lo, hi = min(lidx, o), max(lidx, o)
            key = f"{lo},{hi}"
            row = [sid, 0 if lidx == lo else 1, 1, [], both]
            if key not in ev:
                ev[key] = [1, [row]]
                n_p += 1
            else:
                if key not in seen_pair:
                    ev[key][0] += 1
                ev[key][1].append(row)
            seen_pair.add(key)
    return n_s, n_p


def pick_input_file(explicit_input: str | None) -> str:
    if explicit_input and os.path.exists(explicit_input):
        return explicit_input
    best_path = None
    best_score = (-1, -1)
    for cand in INPUT_CANDIDATES:
        if os.path.exists(cand):
            try:
                with open(cand, encoding="utf-8") as fp:
                    data = json.load(fp)
                sents_count = len(data.get("sents", [])) if isinstance(data, dict) else 0
                ar_count = len(data.get("ar", {})) if isinstance(data, dict) else 0
                score = (sents_count, ar_count)
                if score > best_score:
                    best_score = score
                    best_path = cand
            except Exception:
                continue
    if best_path:
        return best_path
    raise FileNotFoundError("لم يتم العثور على أي ملف إدخال صالح لقاعدة التداخلات.")


def main():
    parser = argparse.ArgumentParser(description="تحديث نصوص التداخلات من DailyMed بأمان.")
    parser.add_argument("--test", help="تجربة دواء واحد فقط دون تعديل قاعدة البيانات")
    parser.add_argument("--input", help="مسار ملف الإدخال الأساسي")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="مسار ملف الإخراج الجديد")
    args = parser.parse_args()

    os.makedirs(CACHE, exist_ok=True)
    input_path = pick_input_file(args.input)
    with open(input_path, encoding="utf-8") as fp:
        m = json.load(fp)

    dd = []
    if os.path.exists("ddinter.json"):
        try:
            with open("ddinter.json", encoding="utf-8") as fp:
                dd = json.load(fp).get("drugs", [])
        except Exception:
            dd = []

    ctx = Ctx(m, dd)

    if args.test:
        r = fetch_interactions(args.test)
        if not r:
            print("لم تُوجد نشرة")
            return
        print(r["title"], "|", r["setid"], "|", len(r["text"]), "حرف")
        print(r["text"][:500])
        lidx = ctx.names.get(norm(args.test))
        mentioned = sorted(
            {
                m["drugs"][x]
                for s in split_sentences(r["text"])
                for x in ctx.mentions(s)
                if x != lidx
            }
        )[:30]
        print("أدوية مذكورة:", mentioned)
        return

    backup_name = f"{os.path.splitext(args.output)[0]}.bak_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    if os.path.exists(args.output):
        shutil.copy2(args.output, backup_name)

    src = set()
    for k, (_, rows) in m.get("ev", {}).items():
        lo, hi = map(int, k.split(","))
        for r in rows:
            src.add(hi if r[1] else lo)

    n_before = len(m["sents"])
    p_before = len(m["ev"])
    targets = [i for i in range(len(m["drugs"])) if i not in src]

    res_path = os.path.join(CACHE, "results.json")
    res = {}
    if os.path.exists(res_path):
        try:
            with open(res_path, encoding="utf-8") as fp:
                res = json.load(fp)
        except Exception:
            res = {}

    t0 = time.time()
    none = []
    for k, i in enumerate(targets, 1):
        name = m["drugs"][i]
        if name not in res:
            res[name] = fetch_interactions(name)
        if k % 20 == 0:
            with open(res_path, "w", encoding="utf-8") as fp:
                json.dump(res, fp, ensure_ascii=False)
            print(f"{k}/{len(targets)}  ({int(time.time() - t0)} ث)", flush=True)

    with open(res_path, "w", encoding="utf-8") as fp:
        json.dump(res, fp, ensure_ascii=False)

    got = 0
    for i in targets:
        r = res.get(m["drugs"][i])
        if not r or not r.get("text"):
            none.append(m["drugs"][i])
            continue
        add_label(ctx, i, r["text"])
        got += 1

    m["source"] = (
        m.get("source", "") + f" + DailyMed SPL (إضافة {datetime.date.today().isoformat()})"
    )[:200]
    m["built"] = datetime.date.today().isoformat()

    tmp_out = f"{args.output}.tmp"
    with open(tmp_out, "w", encoding="utf-8") as fp:
        json.dump(m, fp, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp_out, args.output)

    rep = (
        f"ملف الإدخال المعتمد: {input_path} | ملف الإخراج: {args.output}\n"
        f"أدوية بلا نشرة سابقاً: {len(targets)} | وُجد لها قسم تداخلات: {got} | لم يوجد: {len(none)}\n"
        f"جمل جديدة: {len(m['sents']) - n_before} | أزواج جديدة: {len(m['ev']) - p_before} | "
        f"مجموع الجمل: {len(m['sents'])} (المترجم منها: {len(m.get('ar', {}))})\n\n"
        f"لم توجد لها نشرة/قسم:\n" + "\n".join(none)
    )
    with open("coverage_report.txt", "w", encoding="utf-8") as fp:
        fp.write(rep)
    print(rep[:1200])


if __name__ == "__main__":
    main()
