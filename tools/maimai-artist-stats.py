"""非 nico、非宴会場 曲目的 artist 形态统计与别名变体聚类。

用法：python maimai-artist-stats.py   （输出 reports/artist-inventory.tsv 等）
"""
import collections, json, os, re, sys, unicodedata, importlib.util

TOOLS = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("m", TOOLS + "/maimai-vocal-tags.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
kb = m.load_json(m.KB_PATH)
musics = m.load_json(m.DATA_DIR + "/music.json")
songs = [x for x in musics if x["genre"] not in ("niconicoボーカロイド", "宴会場")]

FORMS = collections.OrderedDict([
    ("feat./ft./featuring", re.compile(r"\b(feat\.?|ft\.?|featuring)\s*", re.I)),
    ("歌:/song by/作詞作曲 roles", re.compile(r"歌\s*[：:]|song\s*by|作詞|作曲|編曲|作詞作曲|調声")),
    ("(CV 声優)", re.compile(r"\(\s*CV\s*[.：:]?\s*[^)]+\)", re.I)),
    ("「作品名」", re.compile(r"「[^」]+」")),
    ("×/x 合作", re.compile(r"\s[×x]\s")),
    ("+ 合作", re.compile(r"\s\+\s")),
    ("&/and 合作", re.compile(r"\s[&＆]\s|\s+and\s+", re.I)),
    ("/ 合作", re.compile(r"\s/\s")),
    ("、/・ 并列", re.compile(r"[、・]")),
    ("cover/歌唱/Remix/Ver.", re.compile(r"cover|カバー|歌唱|リミックス|remix|\bver\.?|version|edit\b", re.I)),
    ("括号备注", re.compile(r"[（(][^)）]+[)）]")),
    ("with/VS", re.compile(r"\bwith\b|\bvs\.?\b", re.I)),
])
form_count = collections.Counter()
decorated = 0
tokens = collections.defaultdict(lambda: {"count": 0, "raw": collections.Counter(), "genres": collections.Counter(), "songs": []})
alias_map = m.load_alias_map()
member_map = m.load_member_map()
rejected = {tuple(sorted(k.split("|"))) for k in m.load_json(m.REGISTRY_PATH, {}).get("rejected", {}) if "|" in k}
plain = []
for x in songs:
    a = unicodedata.normalize("NFKC", x["artist"])
    hits = [name for name, rx in FORMS.items() if rx.search(a)]
    for h in hits:
        form_count[h] += 1
    if hits:
        decorated += 1
    else:
        plain.append(x)
    producers, vocals, humans, sekai, cover = m.parse_artist(x["artist"], kb)
    for p in sorted(set(producers) | set(humans)):
        for pn in m.canon_producers([p], alias_map, member_map):
            t = tokens[pn]
            t["count"] += 1
            t["raw"][p] += 1
            t["genres"][x["genre"]] += 1
            t["songs"].append(f"{x['id']}:{x['name']}")

print(f"曲目 {len(songs)}；artist 字符串去重 {len({x['artist'] for x in songs})}；有装饰形态 {decorated}，纯名字 {len(plain)}")
print("形态命中（一首可多类）：")
for k, v in form_count.most_common():
    print(f"  {k:28} {v}")
print(f"\n解析出的 artist/human token：{len(tokens)} 个（归一化后）；≥2 首 {sum(1 for t in tokens.values() if t['count']>=2)}；=1 首 {sum(1 for t in tokens.values() if t['count']==1)}")
print("token 原文形态数 >1 的（同名多写法）：", sum(1 for t in tokens.values() if len(t['raw'])>1))

# 变体聚类：包含关系（短 token ≥4 字符且是长 token 的子串）+ 拉丁编辑距离 ≤2
def levenshtein(a, b):
    if abs(len(a)-len(b)) > 2: return 9
    prev = list(range(len(b)+1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j]+1, cur[j-1]+1, prev[j-1]+(ca != cb)))
        prev = cur
    return prev[-1]
lat = [t for t in tokens if re.fullmatch(r"[a-z0-9.+*@_\-&'!]+", t)]
clusters = []
keys = sorted(tokens)
for i, a in enumerate(keys):
    for b in keys[i+1:]:
        if a == b: continue
        if len(a) >= 4 and len(b) >= 4 and (a in b or b in a):
            clusters.append(("contain", a, b)); continue
        if a in lat and b in lat and len(a) >= 5 and len(b) >= 5 and levenshtein(a, b) <= 2 and a[0] == b[0]:
            clusters.append(("edit", a, b))
print(f"\n疑似同体变体对：{len(clusters)}")
for kind, a, b in clusters:
    tag = "  [已判定不同人]" if tuple(sorted((a, b))) in rejected else ""
    print(f"  [{kind}] {a} ({tokens[a]['count']})  <->  {b} ({tokens[b]['count']})  raw: {list(tokens[a]['raw'])[:2]} | {list(tokens[b]['raw'])[:2]}{tag}")

# 落盘清单
with open(TOOLS + "/reports/artist-inventory.tsv", "w", encoding="utf-8", newline="\n") as f:
    f.write('count\tgenres\ttoken\traw_forms\tsongs\n')
    for t, v in sorted(tokens.items(), key=lambda kv: -kv[1]["count"]):
        song_list = " | ".join(v["songs"])
        song_list = " | ".join(v["songs"])
        f.write(str(v["count"]) + chr(9) + ",".join(f"{g}:{n}" for g,n in v["genres"].most_common()) + chr(9) + t + chr(9) + " | ".join(f"{r}×{n}" for r,n in v["raw"].most_common()) + chr(9) + song_list + chr(10))
with open(TOOLS + "/reports/artist-decorated-examples.txt", "w", encoding="utf-8", newline="\n") as f:
    for name, rx in FORMS.items():
        f.write(f"== {name} ==\n")
        ex = [x for x in songs if rx.search(unicodedata.normalize("NFKC", x["artist"]))]
        for x in ex[:12]:
            f.write(f"  {x['id']} {x['name']} | {x['artist']} | {x['genre']}\n")
print("\nwritten: reports/artist-inventory.tsv, reports/artist-decorated-examples.txt")
