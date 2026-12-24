#!/usr/bin/env python3
"""用 THBWiki（thwiki.cc，MediaWiki API）给"artist 只署名社团"的东方曲找演唱者。

流程：对每首歌按曲名搜索 → 取前几页专辑页的 wikitext → 解析 {{同人曲目信息|名称=…|演唱=…|社团=…|原专辑=…}}
→ 名称（或原名称）匹配曲名、且社团与 maimai artist 一致的条目为高置信；多个不同演唱者的进复核。

用法：python maimai-thbwiki-vocals.py --proxy http://127.0.0.1:2080 [--apply]
输出：reports/thbwiki-vocals.json（逐曲结果）、reports/thbwiki-vocals.tsv（审阅表）
--apply 把高置信结果写回 vocal-tags.json（humans，source=wiki）。
"""
import argparse
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import importlib.util
spec = importlib.util.spec_from_file_location("mvt", os.path.join(HERE, "maimai-vocal-tags.py"))
mvt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mvt)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
API = "https://thwiki.cc/api.php"
BLOCK = re.compile(r"\{\{同人曲目信息\|(.*?)\}\}", re.S)
FIELD = re.compile(r"\|\s*(名称|原名称|演唱|编曲|再编曲|作词|社团|原专辑|时长)\s*=\s*([^\n|]*)")


def norm_title(t):
    t = unicodedata.normalize("NFKC", t or "")
    t = re.sub(r"\s*(feat\.?|ft\.?)\s.*$", "", t, flags=re.I)      # maimai 曲名里的 feat. 后缀
    t = re.sub(r"\s+-.*$", "", t)                                   # -maimai ... Edit- 之类
    t = re.sub(r"～.*$", "", t) if "～" in t[1:] else t
    return re.sub(r"[\s\u3000\-－~～・,，.。!！'’\"()（）\[\]【】「」『』:：/]", "", t).casefold()


class Thb:
    def __init__(self, proxy=None):
        handler = urllib.request.ProxyHandler({"https": proxy, "http": proxy}) if proxy \
            else urllib.request.ProxyHandler({})
        self.opener = urllib.request.build_opener(handler)

    def get(self, params):
        url = API + "?" + urllib.parse.urlencode(params)
        last = None
        for i in range(4):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
                with self.opener.open(req, timeout=40) as r:
                    return json.loads(r.read().decode("utf-8"))
            except Exception as e:
                last = e
                time.sleep(1.5 * (i + 1))
        raise last

    def search(self, title, limit=6):
        d = self.get({"action": "query", "list": "search", "srsearch": title, "srlimit": limit, "format": "json"})
        return [h["title"] for h in d.get("query", {}).get("search", [])]

    def wikitext(self, page):
        d = self.get({"action": "parse", "page": page, "prop": "wikitext", "format": "json", "redirects": 1})
        return d["parse"]["wikitext"]["*"] if "parse" in d else ""


def parse_blocks(wikitext):
    out = []
    for m in BLOCK.finditer(wikitext):
        fields = {k: v.strip() for k, v in FIELD.findall(m.group(1))}
        if fields.get("名称"):
            out.append(fields)
    return out


def circle_ok(block_circle, maimai_artist):
    if not block_circle or not maimai_artist:
        return None
    return mvt.norm(block_circle) in mvt.norm(maimai_artist) or mvt.norm(maimai_artist) in mvt.norm(block_circle)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--proxy", default=None)
    ap.add_argument("--pages", type=int, default=4, help="每首歌最多看几个专辑页")
    ap.add_argument("--delay", type=float, default=0.6)
    ap.add_argument("--apply", action="store_true", help="高置信结果写回 vocal-tags.json")
    ap.add_argument("--max-seconds", type=float, default=1500)
    args = ap.parse_args()

    kb = mvt.load_json(mvt.KB_PATH)
    musics = mvt.load_json(mvt.DATA_DIR + "/music.json")
    targets = []
    for x in musics:
        if x["genre"] != "東方Project":
            continue
        p, v, h, _, _ = mvt.parse_artist(x["artist"], kb)
        if not h and not v and len(p) == 1:
            targets.append(x)
    by_key = {}
    for x in targets:
        by_key.setdefault((norm_title(x["name"]), mvt.norm(x["artist"])), []).append(x)

    out_path = os.path.join(HERE, "reports", "thbwiki-vocals.json")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    results = mvt.load_json(out_path, {})
    thb = Thb(args.proxy)
    start = time.time()
    for i, ((tkey, circle), songs) in enumerate(sorted(by_key.items())):
        rk = f"{tkey}::{circle}"
        if rk in results and (results[rk].get("status") != "pending" or args.apply):
            continue
        if time.time() - start > args.max_seconds:
            print("时间预算用完，下次续跑"); break
        title = re.sub(r"\s*feat\.?\s.*$", "", songs[0]["name"], flags=re.I)
        res = {"title": songs[0]["name"], "artist": songs[0]["artist"], "ids": [s["id"] for s in songs], "hits": []}
        try:
            pages = thb.search(title)
            found = []
            for page in pages[:args.pages]:
                wt = thb.wikitext(page)
                time.sleep(args.delay)
                for b in parse_blocks(wt):
                    names = {norm_title(b.get("名称", "")), norm_title(b.get("原名称", ""))} - {""}
                    if tkey in names or any(tkey and (tkey in n or n in tkey) and min(len(tkey), len(n)) >= 6 for n in names):
                        found.append({"page": page, "vocals": b.get("演唱", ""), "arrange": b.get("编曲", "") or b.get("再编曲", ""),
                                      "circle": b.get("社团", ""), "album": b.get("原专辑", ""), "name": b.get("名称", "")})
                if found:
                    break
            res["hits"] = found
            vocal_sets = {f["vocals"] for f in found if f["vocals"]}
            circle_match = [f for f in found if circle_ok(f.get("circle"), songs[0]["artist"])]
            if not found:
                res["status"] = "not_found"
            elif not vocal_sets:
                res["status"] = "instrumental"
            elif len(vocal_sets) == 1:
                res["vocals"] = sorted(vocal_sets)[0].split("，")
                res["status"] = "ok"
            elif circle_match and len({f["vocals"] for f in circle_match}) == 1:
                res["vocals"] = circle_match[0]["vocals"].split("，")
                res["status"] = "ok_circle"
            else:
                res["status"] = "review"
        except Exception as e:
            res["status"] = "error"; res["error"] = str(e)
        results[rk] = res
        mvt.dump_json(out_path, results)
        print(f"[{res['status']:12}] {songs[0]['name']} | {songs[0]['artist']} -> {res.get('vocals')} "
              f"{[h['page'] for h in res['hits']][:3]} {res.get('error','')}")
    # 审阅表
    with open(os.path.join(HERE, "reports", "thbwiki-vocals.tsv"), "w", encoding="utf-8", newline="\n") as f:
        f.write("status\t曲名\tartist\tids\t演唱\tpage\thits\n")
        for rk, r in sorted(results.items(), key=lambda kv: (kv[1].get("status"), kv[1]["title"])):
            f.write("\t".join([r.get("status", ""), r["title"], r["artist"], ",".join(map(str, r["ids"])),
                               "、".join(r.get("vocals", [])), " | ".join(sorted({h["page"] for h in r["hits"]}))[:80],
                               " | ".join(f"{h['vocals']}({h['circle'] or '?'})" for h in r["hits"])[:120]]) + "\n")
    # 写回事实库
    applied = 0
    if args.apply:
        for r in results.values():
            if r.get("status") not in ("ok", "ok_circle"):
                continue
            for x in musics:
                if x["id"] in r["ids"]:
                    key = mvt.song_key(x["name"], x["artist"])
                    rec = kb["songs"].get(key) or {"name": x["name"], "artist": x["artist"]}
                    humans = sorted(set(rec.get("humans") or []) | set(r["vocals"]))
                    rec.update(humans=humans, producers=rec.get("producers") or [x["artist"]],
                               kind="human", source="wiki", needs_review=False,
                               note="THBWiki：" + "/".join(sorted({h["page"] for h in r["hits"]}))[:60],
                               reviewed_at=time.strftime("%Y-%m-%d"))
                    kb["songs"][key] = rec
                    applied += 1
        mvt.dump_json(mvt.KB_PATH, kb)
    print(f"共 {len(results)} 条；写回 {applied} 条")


if __name__ == "__main__":
    main()
