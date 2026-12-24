#!/usr/bin/env python3
"""maimai 歌姬 / P 主 tag 补充工具。

配合 vocal-tags.json（事实库）和 tag-meta.json（tag 元数据）使用：

  resolve  离线解析全曲库 artist / rights / name，输出每首歌的 P 主、歌姬、是否人唱，
           并列出需要联网（VocaDB）或人工核验的残余清单。
  fetch    对残余曲目定点查询 VocaDB（可走代理），按规则交叉校验后写回事实库；可续跑。
  merge    把事实库合并进 tag.json（只增不减），可选为达阈值的新歌姬 / P 主建 tag。
  todo     列出事实库里待人工 / LLM 复核的条目。

事实库 songs 的 key 用 "归一化曲名::归一化 artist"，同一首歌的 ST / DX 复刻共享一条记录。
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
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
DATA_DIR = os.path.join(ROOT, "data", "maimai")
KB_PATH = os.path.join(HERE, "vocal-tags.json")
META_PATH = os.path.join(HERE, "tag-meta.json")
REGISTRY_PATH = os.path.join(HERE, "artist-registry.json")

NICO_GENRE = "niconicoボーカロイド"
UTAGE_GENRE = "宴会場"
VOCADB = "https://vocadb.net/api/songs"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
SYNTH_TYPES = {
    "Vocaloid", "UTAU", "SynthesizerV", "CeVIO", "VOICEVOX", "VoiSona",
    "NEUTRINO", "VOICEPEAK", "OtherVoiceSynthesizer", "OtherVocalist",
}
PRODUCER_CATS = {"Producer", "Circle", "Band"}
LATIN = re.compile(r"[a-z0-9.+*@_-]+")


# ---------------------------------------------------------------- 通用

def norm(s):
    return re.sub(r"[\s\u3000]", "", unicodedata.normalize("NFKC", s or "").casefold())


def song_key(name, artist):
    return f"{norm(name)}::{norm(artist)}"


def load_json(path, default=None):
    if not os.path.isfile(path):
        return {} if default is None else default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def dump_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def read_tag_raw():
    with open(os.path.join(DATA_DIR, "tag.json"), "rb") as f:
        return f.read().decode("utf-8")


def dump_tag_like(tags, raw):
    """按原 tag.json 的格式（CRLF/LF、缩进、末尾换行）序列化。"""
    text = json.dumps(tags, ensure_ascii=False, indent=4)
    if "\r\n" in raw:
        text = text.replace("\n", "\r\n")
    if raw.endswith(("\n", "\r\n")):
        text += "\r\n" if "\r\n" in raw else "\n"
    return text


def write_atomic(path, data):
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def word_match(alias_norm, token_norm):
    """拉丁别名要求整词，假名 / 汉字别名允许包含。"""
    if LATIN.fullmatch(alias_norm):
        return re.search(r"(?<![a-z0-9])" + re.escape(alias_norm) + r"(?![a-z0-9])", token_norm)
    return alias_norm in token_norm


# ---------------------------------------------------------------- 解析 artist

FEAT = re.compile(r"(?:^|[\s/／])(?:feat\.?|featuring|ft\.?|歌[：:])\s*", re.I)
SPLIT = re.compile(r"\s*[・×/&＆+＋]\s*|\s+x\s+|\s+and\s+", re.I)
COVER_CUE = re.compile(r"歌唱|歌ってみた|cover|セルフカバー", re.I)
PAREN = re.compile(r"[（(][^()（）]*[)）]")
PLACEHOLDER = "\u0001"


PROTECT = {"・": "", "&": "", "/": "", "×": "", "+": "",
           ",": "", "、": ""}
RESTORE = {v: k for k, v in PROTECT.items()}


def shield(text):
    return "".join(PROTECT.get(ch, ch) for ch in text)


def protect_parens(text, kb=None):
    """括号里的分隔符先保护起来，避免把 (天月・un:c・…) 这类整串拆碎；
    整体名（COOL&CREATE、ユリイ・カノン）内部的分隔符同样不拆。"""
    out, depth = [], 0
    protected = [unicodedata.normalize("NFKC", n) for n in (kb or {}).get("no_split_names", [])]
    i = 0
    while i < len(text):
        hit = next((n for n in protected if text.startswith(n, i)), None)
        if hit:
            out.append(shield(hit))
            i += len(hit)
            continue
        ch = text[i]
        if ch in "(（":
            depth += 1
        elif ch in ")）":
            depth = max(0, depth - 1)
        out.append(shield(ch) if depth and ch in PROTECT else ch)
        i += 1
    return "".join(out)


def split_tokens(seg, kb=None):
    out = []
    for part in SPLIT.split(protect_parens(seg, kb)):
        for ph, ch in RESTORE.items():
            part = part.replace(ph, ch)
        part = part.strip(" 　-")
        if part:
            out.append(part)
    return out


def strip_paren(tok):
    return PAREN.sub("", tok).strip(" 　-") or tok


def vocal_match(token, vocals, exact_latin=False):
    """exact_latin：P 主位置上的拉丁别名必须整词相等，避免 A-One 被当成声库 ONE。"""
    n = norm(token)
    for vid, v in vocals.items():
        for alias in v.get("aliases", []):
            a = norm(alias)
            if exact_latin and LATIN.fullmatch(a):
                if a == n:
                    return vid
                continue
            if word_match(a, n):
                return vid
    return None


def human_match(token, humans):
    n = norm(token)
    if len(n) < 2:
        return None
    for h in humans:
        hn = norm(h)
        if len(hn) <= 2:
            if hn == n:
                return h
            continue
        if word_match(hn, n):
            return h
    return None


SOURCE = re.compile(r"「[^」]*」(より)?|\[(アニメpv|anime\s*pv|アニメ|pv|ゲーム|game)\]", re.I)
INNER = re.compile(r"[\[（(]([^\[（()\]）)]*)[\]）)]")
# 角色标注：标注后面的名字归到对应角色，直到下一个标注 / 分隔符
ROLE_MARK = re.compile(
    r"(?P<role>feat\.?|ft\.?|featuring|cv[.：:]?|歌\s*[：:]|song\s+by|covered\s+by|remixed\s+by|"
    r"arranged\s+by|performed\s+by|曲\s*[：:]|伴奏\s*[：:]|作詞作曲\s*[：:]|作詞\s*[：:]|作曲\s*[：:]|編曲\s*[：:]|"
    r"調声\s*[：:]|vo[.：:]|vocal[.：:])\s*",
    re.I)
VOCAL_ROLES = ("feat", "ft", "featuring", "cv", "歌", "vo", "vocal")
# 合作 / 并列 / 别名标注分隔符
SEP = re.compile(r"\s*(?:×|\+|&|/|、|,|・|\bx\b|\bvs\b\.?|\band\b|\bwith\b|w/z|\bof\b|a\.k\.a\.|\bas\b|"
                 r"fused\s+with|\binclude\b)\s*", re.I)
TO_SEP = re.compile(r"(?<=[^\s\x03/×+&,、]{3})と(?=[^\s\x03])")      # とあ 不拆，Innocent KeyとX 拆
NOTE = re.compile(r"cover|remix|arrange|edit|ver\.?|version|pv|アニメ", re.I)
AFFIL = re.compile(r"[A-Z]{2,6}")          # SEGA / BNGI / IOSYS 这类所属缩写，括号里出现时丢弃
PLACEHOLDER = "\x02"
ROLE_SPLIT = "\x01"                        # 角色标注占位
SEP_SPLIT = "\x03"                         # 普通分隔占位（不改变角色）
STOP = {"作詞", "作曲", "編曲", "調声", "歌", "cv", "feat", "ft", "featuring", "with", "and", "vs",
        "cover", "remix", "performedby", "coveredby", "remixedby", "arrangedby"}
SEKAI = re.compile(r"^(?P<rest>.+?)「プロジェクトセカイ")
SEKAI_UNITS = {"leo/need", "moremorejump!", "vividbadsquad", "ワンダーランズ×ショウタイム", "25時、ナイトコードで。"}


def m_norm(s):
    return re.sub(r"[\s\u3000.:：]", "", unicodedata.normalize("NFKC", s or "").casefold())


def role_kind(role):
    r = m_norm(role)
    return "vocal" if r.startswith(VOCAL_ROLES) else "prod"


def split_any(piece):
    """按普通分隔符（\x03 和 SEP，含 と 的条件替换）切块。"""
    out = []
    for part in piece.split(SEP_SPLIT):
        for sub in TO_SEP.sub(SEP_SPLIT, part).split(SEP_SPLIT):
            out.extend(SEP.split(sub))
    return out


def segment_artist(artist, kb=None):
    """把 artist 切成 ([(名字, prod|vocal)], 来源作品名列表, 成员列表)。
    「」/[] 里的作品名先剥掉；括号由内向外处理：cover/remix 等标注保留为角色词、成员列表归人声、
    所属缩写（SEGA 等）丢弃、其余保留；角色标注之后的名字归到对应角色直到下一个标注；
    ×/+/&/vs/と/、/a.k.a./with 都算分隔；no_split_names 里的整体名永不拆开。"""
    text = unicodedata.normalize("NFKC", artist or "")
    sekai_m = SEKAI.match(text)
    if sekai_m:                                  # プロセカ合作：P主 / 歌姬・人名列表 / [Unit]「…」，Unit 整段丢弃
        segs = [t for t in sekai_m.group("rest").split("/") if t.strip()]
        out = [(t.strip(" 　.,、"), "prod") for t in split_any(segs[0]) if t.strip(" 　.,、")]
        mids = segs[1:]
        if len(segs) >= 3 and m_norm(segs[-1]) in SEKAI_UNITS:
            mids = segs[1:-1]
        for seg in mids:
            out += [(t.strip(" 　.,、"), "vocal") for t in split_any(SOURCE.sub(" ", seg)) if t.strip(" 　.,、")]
        return out, ["「プロジェクトセカイ」"], []
    protected = {}
    for name in (kb or {}).get("no_split_names", []):
        n = unicodedata.normalize("NFKC", name)
        if n in text:
            key = f"{PLACEHOLDER}{len(protected)}{PLACEHOLDER}"
            protected[key] = name
            text = text.replace(n, f" {SEP_SPLIT}{key}{SEP_SPLIT} ")
    sources = [m.group(0) for m in SOURCE.finditer(text)]
    text = SOURCE.sub(f" {SEP_SPLIT} ", text)
    members = []

    def bracket(mm):
        inner = mm.group(1).strip()
        if PLACEHOLDER in inner:
            return f" {SEP_SPLIT}{inner}{SEP_SPLIT} "
        if re.fullmatch(r"cv[.：:]?\s*.*", inner, re.I):
            return " CV: " + re.sub(r"^cv[.：:]?\s*", "", inner, flags=re.I) + " "
        if NOTE.search(inner):
            # [covered by X] 保留为角色词；纯 [cover]/[remix]/[アニメPV] 丢弃
            return " " + inner + " " if re.search(r"\bby\b", inner, re.I) else " "
        if AFFIL.fullmatch(inner):
            circles = {unicodedata.normalize("NFKC", c).casefold() for c in (kb or {}).get("circle_affiliations", {}).get("names", [])}
            if inner.casefold() in circles:
                return f" {SEP_SPLIT}{inner}{SEP_SPLIT} "   # (IOSYS) 是社团署名，保留为 token
            return " "                          # (SEGA)/(BNGI) 所属缩写丢弃
        if len(inner) <= 3:
            return "[" + inner + "]"            # [H.] 这类是名字的一部分
        parts = [t for t in re.split(r"\s*[、,，]\s*", inner) if t.strip()]
        if len(parts) > 1:
            for part in parts:                  # 成员列表：キャラ(CV:声優) 拆成 声優 + 角色
                if ROLE_MARK.search(part):              # 成员里带 feat. 的（Sobrem feat. vally.exe）
                    members.extend(t.strip() for t in ROLE_MARK.split(part) if t.strip() and m_norm(t) not in STOP)
                elif re.search(r"cv[.：:]", part, re.I):
                    ch, va = re.split(r"\s*cv[.：:]\s*", part, maxsplit=1, flags=re.I)
                    if va.strip():
                        members.append(va.strip())
                    if ch.strip():
                        members.append(ch.strip())
                else:
                    members.append(part)
            return f" {SEP_SPLIT} "
        return f" {SEP_SPLIT}{inner}{SEP_SPLIT} "     # (kemu) 这类括号别名独立成词

    for _ in range(4):                          # 由内向外剥括号
        new = INNER.sub(bracket, text)
        if new == text:
            break
        text = new
    marks = []

    def mark(mm):
        marks.append(role_kind(mm.group("role")))
        return f" {ROLE_SPLIT} "

    text = ROLE_MARK.sub(mark, text)
    pieces = text.split(ROLE_SPLIT)
    out, cur_role = [], "prod"
    for i, piece in enumerate(pieces):
        for tok in split_any(piece):
            tok = re.sub(r"\s+", " ", tok).strip(" 　.,、")
            if tok and not re.fullmatch(r"[\d\s\-]+", tok) and m_norm(tok) not in STOP:
                for key, name in protected.items():
                    tok = tok.replace(key, name)
                out.append((tok, cur_role))
        if i < len(marks):
            cur_role = marks[i]
    return out, sources, members


def parse_artist(artist, kb):
    """返回 producers, vocals, humans, sekai, cover。"""
    vocals, humans, producers = [], [], []
    vd, hl = kb["vocals"], kb["utaite"]
    raw = unicodedata.normalize("NFKC", artist or "")
    cover = bool(COVER_CUE.search(raw))
    sekai = bool(re.search(r"「プロジェクトセカイ", raw))
    toks, sources, members = segment_artist(artist, kb)
    for tok, role in toks:
        if role == "vocal":
            vid = vocal_match(tok, vd) or vocal_match(clean_vocal_name(tok), vd)
            if vid:
                vocals.append(vid)
            else:
                humans.append(human_match(tok, hl) or tok)
            continue
        # P 主位置：拉丁别名必须整词相等（A-One 不是声库 ONE），假名别名允许包含
        vid = vocal_match(tok, vd, exact_latin=True) or vocal_match(clean_vocal_name(tok), vd, exact_latin=True)
        if vid:
            vocals.append(vid)          # 歌姬写在 P 主位置（flower・てにをは / ONE (song by …)）
            continue
        h = human_match(tok, hl)
        if h:
            humans.append(h)
            continue
        producers.append(tok)
    humans.extend(m.strip() for m in members)
    return sorted(set(producers)), sorted(set(vocals)), sorted(set(humans)), sekai, cover


def rights_info(rights, kb):
    vids = [vid for vid, pat in kb["rights_vocals"].items() if re.search(pat, rights or "")]
    companies = [cid for cid, pat in kb["companies"].items() if re.search(pat, rights or "")]
    return vids, companies


def title_vocals(name, kb):
    found = []
    n = norm(name)
    for vid, v in kb["vocals"].items():
        if v.get("in_title") and any(norm(a) and word_match(norm(a), n) for a in v.get("aliases", [])):
            found.append(vid)
    return sorted(set(found))


# ---------------------------------------------------------------- resolve

def resolve_all(musics, kb, include_utage=False):
    dual = {norm(d) for d in kb["dual_identity_artists"]}
    records = {}
    for m in musics:
        if m["genre"] == UTAGE_GENRE and not include_utage:
            continue
        key = song_key(m["name"], m["artist"])
        producers, vocals, humans, sekai, cover = parse_artist(m["artist"], kb)
        rvids, companies = rights_info(m["rights"], kb)
        vocals = sorted(set(vocals) | set(rvids)) or title_vocals(m["name"], kb)
        is_dual = any(norm(p) in dual for p in producers)
        if sekai:
            kind = "sekai_collab"
        elif vocals:
            kind = "vocal_synth"
        elif humans or cover:
            kind = "human"
        else:
            kind = "unknown"
        known = kb["songs"].get(key)
        if known:
            records[key] = dict(known, genre=m["genre"], offline_kind=kind, offline_vocals=vocals,
                                offline_humans=humans, offline_producers=producers,
                                offline_needs_review=is_dual and not vocals)
            continue
        need_fetch, note = False, []
        if kind == "unknown":
            if m["genre"] == NICO_GENRE:
                need_fetch = True
        elif kind == "vocal_synth" and m["genre"] == NICO_GENRE:
            extra = [c for c in companies if c not in {kb["vocals"][v].get("company") for v in vocals}]
            if extra:
                need_fetch = True
                note.append("rights 另含 " + ",".join(extra))
        if is_dual and not vocals:
            note.append("双身份艺人，需逐曲核验")
            need_fetch = need_fetch or m["genre"] == NICO_GENRE
        records[key] = {
            "name": m["name"], "artist": m["artist"], "genre": m["genre"],
            "producers": producers, "vocals": vocals, "humans": humans,
            "kind": kind, "source": "pending" if need_fetch else "artist",
            "companies": companies, "needs_review": is_dual and not vocals,
            "offline_needs_review": is_dual and not vocals,
            "todo_fetch": need_fetch, "note": "；".join(note),
        }
    return records


def cmd_resolve(args, kb):
    musics = load_json(os.path.join(DATA_DIR, "music.json"))
    recs = resolve_all(musics, kb, args.include_utage)
    stats, todo = Counter(), []
    for r in recs.values():
        stats[(r["genre"] == NICO_GENRE, r["kind"], r["source"])] += 1
        if r.get("todo_fetch"):
            todo.append(r)
    print("离线解析（非宴会場）统计：")
    for (nico, kind, source), c in sorted(stats.items(), key=lambda kv: -kv[1]):
        print(f"  {'nico' if nico else '其它':3} kind={kind:14} source={source:8} {c}")
    print(f"\n需要 VocaDB 的残余：{len(todo)} 首")
    if args.list_todo:
        for r in todo:
            print(f"  {r['name']} | {r['artist']} | rights={r['companies']} | {r['note']}")
    if args.list_human:
        print("\nnico 分类里判定为人唱 / 唱见的歌：")
        for r in recs.values():
            if r["kind"] == "human" and r["genre"] == NICO_GENRE:
                print(f"  {r['name']} | {r['artist']} | humans={r['humans']}")
    if args.list_explicit:
        print("\n离线已定歌姬的歌（nico）：")
        for r in recs.values():
            if r["kind"] == "vocal_synth" and r["genre"] == NICO_GENRE and r["source"] != "pending":
                print(f"  {r['name']} | {r['artist']} -> {r['vocals']} {'(sekai)' if r['kind']=='sekai_collab' else ''}")


# ---------------------------------------------------------------- fetch

class VocaClient:
    def __init__(self, proxy=None):
        handler = urllib.request.ProxyHandler({"https": proxy, "http": proxy}) if proxy \
            else urllib.request.ProxyHandler({})
        self.opener = urllib.request.build_opener(handler)

    def get(self, params):
        url = VOCADB + "?" + urllib.parse.urlencode(params)
        last = None
        for i in range(4):
            try:
                req = urllib.request.Request(url, headers={
                    "User-Agent": UA, "Accept": "application/json",
                    "Referer": "https://vocadb.net/", "Accept-Language": "ja,en;q=0.8"})
                with self.opener.open(req, timeout=40) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except Exception as e:  # 网络抖动 / 限速，退避重试
                last = e
                time.sleep(1.5 * (i + 1))
        raise last


def producer_names(entry):
    entry = entry or {}
    names = {norm(entry.get("name"))}
    for extra in (entry.get("additionalNames") or "").split(","):
        if norm(extra):
            names.add(norm(extra))
    return {n for n in names if n}


def producer_match(maimai_producers, artists, kb=None):
    mp = [norm(p) for p in maimai_producers]
    for p in list(maimai_producers):
        for alias in (kb or {}).get("producer_aliases", {}).get(p, []):
            mp.append(norm(alias))
    if not mp:
        return False
    for a in artists:
        if not (set(a.get("categories", "").split(", ")) & PRODUCER_CATS):
            continue
        names = producer_names(a.get("artist")) | {norm(a.get("name") or "")}
        for n in names:
            for p in mp:
                if n == p or (len(n) >= 3 and n in p) or (len(p) >= 3 and p in n):
                    return True
    return False


VOICEBANK_NOISE = re.compile(r"(?<![a-z])(v\d+[a-z]*|sv\d?|nt|ai|append|native|english|japanese|original|"
                             r"sweet|power|soft|dark|bright|cold|adult|solid|light|vivid|unknown|beta)(?![a-z])", re.I)
HUMAN_TYPES = {"Utaite", "Producer", "OtherIndividual", "Vocalist", "Character", "OtherPerformer"}


def clean_vocal_name(name):
    """去掉声库版本噪声：V3 GUMI (English) -> gumi，重音テトSV -> 重音テト。"""
    n = norm(VOICEBANK_NOISE.sub(" ", unicodedata.normalize("NFKC", name)))
    return n


def extract_vocals(item, kb):
    """只认非 support 的 Vocalist；返回 (歌姬 id, 人类歌姬, 未登记声库)。"""
    synths, humans, unknown = [], [], []
    for a in item.get("artists", []):
        if "Vocalist" not in a.get("categories", "") or a.get("isSupport"):
            continue
        entry = a.get("artist") or {}
        atype = entry.get("artistType", "")
        name = a.get("name") or entry.get("name") or ""
        vid = vocal_match(clean_vocal_name(name), kb["vocals"]) or vocal_match(name, kb["vocals"])
        for extra in (entry.get("additionalNames") or "").split(","):
            vid = vid or vocal_match(clean_vocal_name(extra), kb["vocals"])
        if vid:
            synths.append(vid)
        elif atype in HUMAN_TYPES or human_match(name, kb["utaite"]):
            humans.append(name)
        elif atype in SYNTH_TYPES or atype == "Unknown":
            unknown.append(name)
        else:
            unknown.append(f"{name}({atype})")
    return sorted(set(synths)), sorted(set(humans)), unknown


def company_conflict(vocal_ids, companies, kb):
    if not companies or not vocal_ids:
        return False
    return not any(kb["vocals"].get(v, {}).get("company") in companies for v in vocal_ids)


def cmd_fetch(args, kb):
    musics = load_json(os.path.join(DATA_DIR, "music.json"))
    recs = resolve_all(musics, kb, args.include_utage)
    todo = [r for r in recs.values() if r.get("todo_fetch")]
    if args.refresh_review:
        todo = [r for r in recs.values() if r.get("needs_review") and r.get("source") == "vocadb"]
    else:
        todo = [r for r in todo if args.refresh or r["source"] == "pending"]
    print(f"待查询 {len(todo)} 首")
    client = VocaClient(args.proxy)
    start, done = time.time(), 0
    for r in todo:
        if time.time() - start > args.max_seconds:
            print("时间预算用完，下次续跑")
            break
        key = song_key(r["name"], r["artist"])
        try:
            data = client.get({"query": r["name"], "maxResults": 15, "fields": "Artists",
                               "sort": "RatingScore", "nameMatchMode": "Words"})
        except Exception as e:
            print(f"  !! {r['name']} 查询失败: {e}")
            continue

        def matched(items):
            return [it for it in items if producer_match(r["producers"], it.get("artists", []), kb)]

        items = matched(data.get("items", []))
        if not any(it.get("songType") in ("Original", "Remaster") for it in items):
            # 前几条被翻唱占满时，再只搜 Original / Remaster 兜底
            for extra in ({"songTypes": "Original", "nameMatchMode": "Words"},
                          {"songTypes": "Original", "nameMatchMode": "Exact"}):
                try:
                    data2 = client.get({"query": r["name"], "maxResults": 15, "fields": "Artists",
                                        "sort": "RatingScore", **extra})
                except Exception:
                    continue
                items = matched(data2.get("items", []))
                if items:
                    break
        # 同 P 主的 Remaster 视同 Original（同一首歌的母带重制）
        originals = [it for it in items if it.get("songType") in ("Original", "Remaster")]
        covers = [it for it in items if it.get("songType") == "Cover"]
        # 疑似自唱版：同 P 主的 Cover 条目，且署名里只有 P 主本人（没有别的唱见）
        prod_set = {norm(p) for p in r["producers"]}

        def self_cover_entry(it):
            names = {norm(t) for t in split_tokens(FEAT.sub(" ", it.get("artistString") or ""), kb) if norm(t)}
            return bool(names) and names <= prod_set

        self_cover = any(self_cover_entry(it) for it in covers) and not r["companies"]
        floor_vocals = r.get("offline_vocals", r["vocals"])      # 重查时以离线结论为底，不沿用旧 VocaDB 结果
        floor_humans = r.get("offline_humans", r["humans"])
        base = {"name": r["name"], "artist": r["artist"], "genre": r["genre"],
                "producers": r.get("offline_producers", r["producers"]), "companies": r["companies"],
                "checked_at": time.strftime("%Y-%m-%d")}
        note = [n for n in r["note"].split("；") if n and not n.startswith(("多歌姬", "未登记声库", "歌姬公司", "存在同 P 主", "VocaDB 无匹配"))]
        if not originals:
            rec = dict(base, vocals=floor_vocals, humans=floor_humans, kind=r["kind"],
                       source="vocadb", needs_review=True, vocadb_candidates=len(items),
                       note="；".join(note + ["VocaDB 无匹配 Original"]))
        else:
            it = max(originals, key=lambda x: x.get("ratingScore") or 0)
            synths, humans, unknown = extract_vocals(it, kb)
            vocals = sorted(set(floor_vocals) | set(synths))
            humans = sorted(set(floor_humans) | set(humans))
            kind = "vocal_synth" if vocals else ("human" if humans else "unknown")
            conflict = company_conflict(synths, r["companies"], kb)

            review = r.get("offline_needs_review", r["needs_review"]) or len(vocals) >= 2                 or bool(unknown) or conflict or self_cover
            if len(vocals) >= 2:
                note.append("多歌姬合唱或聚合条目，需确认")
            if unknown:
                note.append("未登记声库: " + ",".join(unknown))
            if conflict:
                note.append("歌姬公司与 rights 不符")
            if self_cover:
                note.append("存在同 P 主 Cover 条目且 rights 为空，疑自唱版")
            rec = dict(base, vocals=vocals, humans=humans, kind=kind, source="vocadb",
                       needs_review=review, vocadb_id=it["id"], vocadb_name=it.get("name"),
                       vocadb_candidates=len(items), note="；".join(note))
        kb["songs"][key] = rec
        done += 1
        flag = "REVIEW" if rec["needs_review"] else "ok"
        print(f"  [{flag}] {r['name']} | {r['artist']} -> vocals={rec['vocals']} "
              f"humans={rec['humans']} {rec['note']}")
        dump_json(KB_PATH, kb)
        time.sleep(args.delay)
    dump_json(KB_PATH, kb)
    print(f"完成 {done} 首，事实库现有 {len(kb['songs'])} 条")


# ---------------------------------------------------------------- merge

def load_alias_map():
    """注册表 aliases：归一化别名 -> [归一化正式名]；member_of：成员 -> 所属社团（歌曲同时计入社团）。"""
    reg = load_json(REGISTRY_PATH, {})
    return {norm(k): [norm(x) for x in v] for k, v in reg.get("aliases", {}).items()}


def load_member_map():
    reg = load_json(REGISTRY_PATH, {})
    return {norm(k): [norm(x) for x in v] for k, v in reg.get("member_of", {}).items()}


def canon_producers(producers, alias_map, member_map=None):
    """P 主 token 归一化并展开别名（WAiKURO -> BlackY，BlackYooh -> BlackY+Yooh）；
    member_of 里的成员同时带上所属社团（あやぽんず＊ -> 森羅万象）。"""
    out = set()
    for p in producers or []:
        n = norm(p).rstrip(".")          # "Last Note." / "myukke." 这类结尾点号不算名字的一部分
        names = alias_map.get(n, [n])
        out.update(names)
        for nm in names:
            out.update((member_map or {}).get(nm, []))
    return out


def record_matches(r, match, include_sekai, alias_map=None, member_map=None):
    vocals = set(r.get("vocals") or [])
    if r.get("kind") in (("vocal_synth", "sekai_collab") if include_sekai else ("vocal_synth",)) \
            and vocals & set(match.get("vocals", [])):
        return True
    want = {norm(p) for p in match.get("producers", [])} | {norm(h) for h in match.get("humans", [])}
    return bool(canon_producers((r.get("producers") or []) + (r.get("humans") or []), alias_map or {},
                                 member_map) & want)


def cmd_merge(args, kb, meta):
    musics = load_json(os.path.join(DATA_DIR, "music.json"))
    raw = read_tag_raw()
    tags = json.loads(raw)
    alias_map = load_alias_map()
    member_map = load_member_map()
    recs = resolve_all(musics, kb, args.include_utage)
    id_rec = {}
    for m in musics:
        r = recs.get(song_key(m["name"], m["artist"]))
        if r and r["source"] != "pending" and not r.get("needs_review"):
            id_rec[m["id"]] = r

    def songs_for(match):
        return {i for i, r in id_rec.items() if record_matches(r, match, args.include_sekai, alias_map, member_map)}

    report = {"added": {}, "new_tags": {}, "alias_removed": {}, "unregistered": [], "unmapped_tags": []}

    def ensure_tag(key, name, aliases, ids):
        tag = tags.get(key)
        # 现有 tag 的惯例是 key 本身也在 aliases 里；flower 例外（避免撞曲名 FLOWER）
        aliases = list(aliases) + ([] if key == "flower" or key in aliases else [key])
        tag = tags.get(key)
        if tag is None:
            tags[key] = {"name": name, "aliases": list(dict.fromkeys(aliases)), "musics": sorted(ids)}
            report["new_tags"][key] = len(ids)
            return
        add = sorted(set(ids) - set(tag["musics"]))
        if add:
            report["added"].setdefault(key, []).extend(add)
            tag["musics"] = sorted(set(tag["musics"]) | set(add))
        for al in aliases:
            if al not in tag["aliases"]:
                tag["aliases"].append(al)

    # 1. 现有 tag 按 tag-meta 补充（拆分模式下区域 tag 不补充，由 full_tag 承接）
    for key, tag in tags.items():
        mm = meta["tags"].get(key)
        if not mm or not mm.get("match"):
            if key not in meta["tags"] and key not in {v.get("key") for v in meta["new_tags"].values()}:
                report["unmapped_tags"].append(key)
            continue
        if args.region_alias == "split" and mm.get("region"):
            continue
        for al in mm.get("aliases", []):          # 现有 tag 追加手工别名（只增不删）
            if al not in tag["aliases"]:
                tag["aliases"].append(al)
        ids = sorted(songs_for(mm["match"]) - set(tag["musics"]))
        if ids:
            report["added"].setdefault(key, []).extend(ids)
            tag["musics"] = sorted(set(tag["musics"]) | set(ids))

    # 2. 统计歌姬 / P 主 / 人类歌手
    vocal_songs, prod_songs, human_songs = defaultdict(set), defaultdict(set), defaultdict(set)
    for i, r in id_rec.items():
        if r["kind"] in ("vocal_synth", "sekai_collab"):
            for v in r.get("vocals") or []:
                vocal_songs[v].add(i)
        for pn in canon_producers(r.get("producers"), alias_map, member_map):
            prod_songs[pn].add(i)
        for hn in canon_producers(r.get("humans"), alias_map, member_map):
            human_songs[hn].add(i)
    meta_vocal_keys = {vid: k for k, mm in meta["tags"].items() for vid in (mm.get("match") or {}).get("vocals", [])}
    meta_prod = {norm(p) for mm in meta["tags"].values() for p in (mm.get("match") or {}).get("producers", [])}
    meta_human = {norm(h) for mm in meta["tags"].values() for h in (mm.get("match") or {}).get("humans", [])}

    # 3. 歌姬 tag
    covered = set()
    if args.region_alias == "split":
        # 拆分模式：区域 tag 只留 xxx区域/ちほー 别名，名字别名和全部歌曲交给 full_tag
        for rkey, mm in meta["tags"].items():
            if not mm.get("region") or rkey not in tags:
                continue
            full = mm.get("full_tag")
            spec = meta["new_tags"].get(full) if full else None
            if not spec:
                report["unregistered"].append(f"区域 tag {rkey} 缺 full_tag 定义")
                continue
            region = tags[rkey]
            keep = [a for a in region["aliases"] if re.search(r"(区域|ちほー)$", a)]
            stripped = [a for a in region["aliases"] if a not in keep]
            if stripped:
                region["aliases"] = keep
                report["alias_removed"][rkey] = stripped
            ensure_tag(full, spec["name"], list(dict.fromkeys(spec["aliases"] + stripped)),
                       songs_for(mm["match"]) | set(region["musics"]))
            covered.update(mm["match"].get("vocals", []))
    for vid, ids in sorted(vocal_songs.items()):
        if vid.startswith("raw:") or len(ids) < args.min_vocal_songs or vid in covered:
            continue
        if any(vid in (mm.get("match") or {}).get("vocals", []) for mm in meta["tags"].values()):
            continue  # keep 模式下已并入现有 tag
        spec = meta["new_tags"].get(vid)
        if not spec:
            report["unregistered"].append(f"歌姬 {vid}: {len(ids)} 首")
            continue
        ensure_tag(spec.get("key", vid), spec["name"], spec["aliases"], ids)

    # 4. P 主 / 人类歌手 tag
    for pname, ids in sorted(prod_songs.items()):
        if len(ids) < args.min_producer_songs or pname in meta_prod:
            continue
        spec = meta["new_tags"].get(pname)
        if not spec:
            report["unregistered"].append(f"P主 {pname}: {len(ids)} 首")
            continue
        ensure_tag(spec.get("key", pname), spec["name"], spec["aliases"], ids)
    for hname, ids in sorted(human_songs.items()):
        if hname in meta_prod or len(ids) < args.min_vocal_songs or hname in meta_human:
            continue
        spec = meta["new_tags"].get(hname)
        if not spec:
            report["unregistered"].append(f"歌手 {hname}: {len(ids)} 首")
            continue
        ensure_tag(spec.get("key", hname), spec["name"], spec["aliases"], ids)

    # 5. 别名撞车检查
    titles = {norm(m["name"]) for m in musics}
    all_aliases = defaultdict(set)
    for k, t in tags.items():
        for a in t["aliases"]:
            all_aliases[norm(a)].add(k)
    collisions = {a: sorted(ks) for a, ks in all_aliases.items() if len(ks) > 1 or a in titles}

    print("合并报告：")
    for k, ids in report["added"].items():
        shown = ids if len(ids) <= 12 else ids[:12] + ["..."]
        print(f"  +{k} ({tags[k]['name']}): {len(ids)} 首 {shown}")
    for k, n in report["new_tags"].items():
        print(f"  新 tag {k} ({tags[k]['name']}): {n} 首 aliases={tags[k]['aliases']}")
    for k, al in report["alias_removed"].items():
        print(f"  区域 tag {k} 移除别名 {al}（转移给新 tag）")
    if report["unmapped_tags"]:
        print("  未映射的现有 tag（不处理）:", report["unmapped_tags"])
    if report["unregistered"]:
        print("  达到阈值但未登记 key/中文名/别名（补进 tag-meta.json new_tags）:")
        for u in report["unregistered"]:
            print("    ", u)
    if collisions:
        print("  别名撞车（与曲名或其它 tag 重复）:")
        for a, ks in sorted(collisions.items()):
            print(f"    {a}: {ks}")
    if args.dry_run:
        print("（dry-run，未写入）")
        return
    write_atomic(os.path.join(DATA_DIR, "tag.json"), dump_tag_like(tags, raw).encode("utf-8"))
    os.makedirs(args.report_dir, exist_ok=True)
    out = os.path.join(args.report_dir, "tag-changes.json")
    dump_json(out, {k: v for k, v in report.items()})
    print(f"已写入 tag.json，变更报告 {out}")


# ---------------------------------------------------------------- todo

def cmd_todo(args, kb):
    rows = [r for r in kb["songs"].values() if r.get("needs_review") and (args.all or r.get("source") != "manual")]
    rows.sort(key=lambda r: (r.get("source"), r["name"]))
    print(f"待复核 {len(rows)} 条：")
    for r in rows:
        print(f"  [{r.get('source')}] {r['name']} | {r['artist']} | kind={r.get('kind')} vocals={r.get('vocals')} "
              f"humans={r.get('humans')} rights={r.get('companies')} vocadb={r.get('vocadb_id')} "
              f"{r.get('vocadb_name')} | {r.get('note')}")


# ---------------------------------------------------------------- set

def cmd_set(args, kb):
    """人工 / LLM 复核结论写回事实库（source=manual 或 llm，needs_review=false）。"""
    key = song_key(args.name, args.artist)
    rec = kb["songs"].get(key)
    if rec is None:
        print("事实库里没有这首歌，请先 resolve/fetch 或用 --create 新建")
        if not args.create:
            return
        rec = {"name": args.name, "artist": args.artist}
    for field in ("vocals", "humans", "producers"):
        vals = getattr(args, field)
        if vals is not None:
            rec[field] = [v.strip() for v in vals.split(",") if v.strip()]
    if args.kind:
        rec["kind"] = args.kind
    rec["source"] = args.source
    rec["needs_review"] = False
    if args.note is not None:
        rec["note"] = args.note
    rec["reviewed_at"] = time.strftime("%Y-%m-%d")
    kb["songs"][key] = rec
    dump_json(KB_PATH, kb)
    print("已写回:", json.dumps(rec, ensure_ascii=False))


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("resolve")
    p.add_argument("--include-utage", action="store_true")
    p.add_argument("--list-todo", action="store_true")
    p.add_argument("--list-human", action="store_true")
    p.add_argument("--list-explicit", action="store_true")
    p.set_defaults(func=cmd_resolve)

    p = sub.add_parser("fetch")
    p.add_argument("--proxy", default=None, help="如 http://127.0.0.1:2080；默认不走代理")
    p.add_argument("--delay", type=float, default=0.8)
    p.add_argument("--max-seconds", type=float, default=100)
    p.add_argument("--refresh", action="store_true", help="重查已有 vocadb 记录")
    p.add_argument("--refresh-review", action="store_true", help="只重查 needs_review 的 vocadb 记录")
    p.add_argument("--include-utage", action="store_true")
    p.set_defaults(func=cmd_fetch)

    p = sub.add_parser("merge")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--region-alias", choices=["keep", "split"], default="keep",
                   help="keep: 补进现有区域 tag；split: 区域 tag 只留 xxx区域/ちほー 别名，另建 full_tag")
    p.add_argument("--no-sekai", dest="include_sekai", action="store_false", default=True,
                   help="プロセカ合作曲不进歌姬 tag")
    p.add_argument("--include-utage", action="store_true")
    p.add_argument("--min-vocal-songs", type=int, default=2)
    p.add_argument("--min-producer-songs", type=int, default=3)
    p.add_argument("--report-dir", default=os.path.join(HERE, "reports"))
    p.set_defaults(func=cmd_merge)

    p = sub.add_parser("set", help="写回复核结论")
    p.add_argument("--name", required=True)
    p.add_argument("--artist", required=True)
    p.add_argument("--vocals", help="逗号分隔的歌姬 id，留空字符表示清空")
    p.add_argument("--humans")
    p.add_argument("--producers")
    p.add_argument("--kind", choices=["vocal_synth", "sekai_collab", "human", "unknown"])
    p.add_argument("--source", choices=["manual", "llm", "vocadb"], default="manual")
    p.add_argument("--note", default=None)
    p.add_argument("--create", action="store_true")
    p.set_defaults(func=cmd_set)

    p = sub.add_parser("todo")
    p.add_argument("--all", action="store_true")
    p.set_defaults(func=cmd_todo)

    args = ap.parse_args()
    kb = load_json(KB_PATH)
    if args.cmd == "merge":
        cmd_merge(args, kb, load_json(META_PATH))
    else:
        args.func(args, kb)


if __name__ == "__main__":
    main()
