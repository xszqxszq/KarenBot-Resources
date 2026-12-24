# -*- coding: utf-8 -*-
"""生成 artist 别名审阅表：token | 曲数 | 简体显示名 | 别名 | 来源 | 备注

用法：python maimai-alias-review.py   （输出 reports/artist-aliases-review.tsv；提案表 P 在文件内维护）
"""
import json, os, sys, collections, importlib.util
TOOLS = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("m", TOOLS + "/maimai-vocal-tags.py"); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
kb = m.load_json(m.KB_PATH); musics = m.load_json(m.DATA_DIR + "/music.json"); am = m.load_alias_map(); mm = m.load_member_map()
meta = m.load_json(m.META_PATH)
recs = m.resolve_all(musics, kb, False)
cnt = collections.defaultdict(set)
for x in musics:
    if x["genre"] == "宴会場": continue
    r = recs.get(m.song_key(x["name"], x["artist"]))
    if not r or r["source"] == "pending" or r.get("needs_review"): continue
    for n in m.canon_producers((r.get("producers") or []) + (r.get("humans") or []), am, mm):
        cnt[n].add(x["id"])

# 别名提案：显示名, [别名...], 来源, 备注
P = {
 # —— 用户给的
 "ビートまりお": ("ビートまりお", ["beat mario", "马里奥"], "用户", "与 COOL&CREATE 等价，已 member_of"),
 "t+pazolite": ("t+pazolite", ["tpz"], "用户", ""),
 "hiro": ("Hiro", ["师匠"], "用户", "SEGA 内部作曲家"),
 "sasakure.uk": ("sasakure.UK", ["飒飒酷热", "sskr"], "用户", "已登记 tag sasakure"),
 "イロドリミドリ": ("彩绿", ["イロドリミドリ", "irodori"], "用户", "CHUNITHM 企划名，社区称彩绿"),
 "blacky": ("BlackY", ["黑Y"], "用户", ""),
 "redalice": ("REDALiCE", ["小红"], "用户", ""),
 "kobaryo": ("Kobaryo", ["口爸"], "用户", ""),
 "幽閉サテライト": ("幽闭星光", ["幽闭卫星", "幽閉サテライト"], "用户", "社区用幽闭星光，直译幽闭卫星"),
 "laur": ("Laur", ["老二"], "用户", ""),
 "samplingmastersmega": ("Sampling Masters MEGA", ["采样大师"], "用户", ""),
 "cosmo@暴走p": ("cosMo@暴走P", ["暴走P"], "用户", "已登记 tag cosmo"),
 "発熱巫女~ず": ("发热巫女", ["發熱巫女"], "用户", "简体转写"),
 "黒魔": ("黑魔", ["黒魔"], "用户", "简体转写"),
 "かねこちはる": ("金子千春", ["かねこちはる"], "用户", "汉字转写"),
 "tj.hangneil": ("TJ.hangneil", ["吴奇隆"], "用户", "已登记 tag hangneil"),
 "tatsh": ("Tatsh", ["清水", "清水大爷", "清水达也"], "用户", ""),
 "hardcoretano*c": ("Hardcore Tano*C", ["塔诺西", "tanoc", "塔诺C"], "用户", ""),
 "モリモリあつし": ("モリモリあつし", ["morimori", "森森"], "用户", ""),
 "まらしぃ": ("まらしぃ", ["触手猴"], "用户", "已登记 new_tags marasy"),
 "ナユタン星人": ("ナユタン星人", ["奶油糖星人"], "用户", "已登记 new_tags nayutan"),
 "かめりあ": ("かめりあ", ["山茶花"], "用户", ""),
 "rintarosoma": ("rintarosoma", ["铃太郎"], "用户", ""),
 "ebimayo": ("EBIMAYO", ["麻油"], "用户", ""),
 # —— 社区常见（我的知识，需你确认）
 "usao": ("USAO", ["兔子头", "山奥"], "萌娘百科/社区", "粉兔头是常用外号"),
 "hitechninja": ("HiTECH NINJA", ["高科技忍者"], "社区直译", ""),
 "ヒゲドライバー": ("ヒゲドライバー", ["胡子司机"], "社区直译", ""),
 "silverforest": ("Silver Forest", ["银森", "银色森林"], "社区", ""),
 "岸田教団": ("岸田教团", ["岸田教団"], "简体转写", ""),
 "暁records": ("晓Records", ["暁Records"], "简体转写", ""),
 "伊東歌詞太郎": ("伊东歌词太郎", ["伊東歌詞太郎"], "简体转写", ""),
 "削除": ("削除", ["删除"], "简体转写", ""),
 "月鈴那知": ("月铃那知", ["月鈴那知"], "简体转写", ""),
 "山本真央樹": ("山本真央树", ["山本真央樹"], "简体转写", ""),
 "小仏凪": ("小佛凪", ["小仏凪"], "简体转写", ""),
 "佐倉薫": ("佐仓薰", ["佐倉薫"], "简体转写", ""),
 "原口沙輔": ("原口沙辅", ["原口沙輔"], "简体转写", ""),
 "葉月ゆら": ("叶月ゆら", ["葉月ゆら"], "简体转写", ""),
 "長縄まりあ": ("长绳まりあ", ["长绳玛丽亚"], "简体转写", ""),
 "小宮真央": ("小宫真央", ["小宮真央"], "简体转写", ""),
 "the明星ロケッツ": ("THE明星火箭", ["THE明星ロケッツ"], "简体转写", ""),
 "ナナホシ管弦楽団": ("七星管弦乐团", ["ナナホシ管弦楽団"], "简体直译", ""),
 "オンゲキシューターズ": ("音击Shooters", ["オンゲキシューターズ"], "简体直译", ""),
 "打打だいず": ("打打大豆", ["打打だいず"], "社区直译", ""),
 "ああああ": ("啊啊啊啊", ["ああああ"], "社区直译", ""),
 "massivenewkrew": ("Massive New Krew", ["MNK"], "社区缩写", ""),
 "siromaru": ("siromaru", ["白丸"], "社区直译", ""),
 "駄々子": ("駄々子", ["哒哒子"], "社区直译", "不确定"),
 "iosys": ("IOSYS", ["IOSYS"], "", "夕野ヨシミ/miko 等带 (IOSYS) 署名的曲已计入"),
 "cool&create": ("COOL&CREATE", ["cool&create"], "用户", "与ビートまりお等价"),
 "森羅万象": ("森罗万象", ["森羅万象", "shinrabansho"], "用户", "已登记 new_tags；成员 あやぽんず＊/あよ 的曲计入"),
 # —— 无别名（显示名即简体转写）
 "光吉猛修": ("光吉猛修", [], "", ""), "arm": ("ARM", [], "", "IOSYS 成员"), "豚乙女": ("豚乙女", [], "", ""),
 "a-one": ("A-One", [], "", ""), "cranky": ("Cranky", [], "", ""), "soundholic": ("SOUND HOLIC", [], "", ""),
 "夕野ヨシミ": ("夕野ヨシミ", [], "", "IOSYS 歌手；带 (IOSYS) 的曲计入 IOSYS"), "kai": ("Kai", [], "", ""),
 "nanatakahashi": ("Nana Takahashi", [], "", ""), "xi": ("xi", [], "", ""), "owl*tree": ("owl*tree", [], "", ""),
 "大谷智哉": ("大谷智哉", [], "", ""), "ろん": ("ろん", [], "", "唱见"), "shoichirohirata": ("Shoichiro Hirata", [], "", ""),
 "魂音泉": ("魂音泉", [], "", ""), "tanchiky": ("Tanchiky", [], "", ""), "zuntata": ("ZUNTATA", [], "", "TAITO 音源团队"),
 "masayoshiminoshima": ("Masayoshi Minoshima", [], "", ""), "miko": ("miko", [], "", "IOSYS 歌手；带 (IOSYS) 的曲计入 IOSYS"),
 "大国奏音": ("大国奏音", [], "", ""), "arterefact": ("Arterefact", [], "", ""), "sta": ("Sta", [], "", ""),
 "nora2r": ("nora2r", [], "", ""), "void": ("void", [], "", ""), "kanone": ("kanone", [], "", ""), "sana": ("Sana", [], "", ""),
 "lime": ("Lime", [], "", ""), "ちょこ": ("ちょこ", [], "", "IOSYS 歌手"), "yooh": ("Yooh", [], "", ""), "osterproject": ("OSTER project", [], "", ""),
 "segasoundunit[h.]": ("SEGA Sound Unit [H.]", [], "", ""), "cosio": ("COSIO", [], "", ""), "あまね": ("あまね", [], "", "COOL&CREATE 歌手，已 member_of"),
 "shiki": ("SHIKI", [], "", ""), "mournfinale": ("Mournfinale", [], "", ""), "chronoize": ("Chronoize", [], "", ""), "ino": ("ino", [], "", ""),
 "じーざすp": ("じーざすP", [], "", "ワンダフル☆オポチュニティ！"), "leaf": ("leaf", [], "", ""), "3l": ("3L", [], "", ""),
 "立秋": ("立秋", [], "", ""), "aran": ("aran", [], "", ""), "水野健治": ("水野健治", [], "", ""), "litmus*": ("litmus*", [], "", ""),
 "zekk": ("zekk", [], "", ""), "やま△": ("やま△", [], "", ""), "taito": ("TAITO", [], "", "COSIO(ZUNTATA/TAITO) 所属"), "d.watt": ("D.watt", [], "", "IOSYS 成员"),
 "taishi": ("Taishi", [], "", ""), "tsukasa": ("tsukasa", [], "", ""), "loos": ("loos", [], "", ""), "山根ミチル": ("山根ミチル", [], "", ""),
 "jimmyweckl": ("JimmyWeckl", [], "", ""), "sync.art's": ("sync.art's", [], "", ""), "ゆうゆ": ("ゆうゆ", [], "", ""), "yujimasubuchi": ("Yuji Masubuchi", [], "", ""),
 "halozy": ("Halozy", [], "", "社团"), "un:c": ("un:c", [], "", "唱见"), "大空直美": ("大空直美", [], "", "声优"), "ras": ("RAS", [], "", ""),
 "feryquitous": ("Feryquitous", [], "", ""), "箱部なる": ("箱部なる", [], "", "角色"), "street": ("street", [], "", ""),
 "まふまふ": ("まふまふ", [], "", "唱见"), "niki": ("niki", [], "", ""), "frums": ("Frums", [], "", ""), "maretu": ("MARETU", [], "", ""),
 "teamgrimoire": ("Team Grimoire", [], "", "社团"), "divela": ("DIVELA", [], "", ""), "omoi": ("Omoi", [], "", "社团"),
 "silentroom": ("Silentroom", [], "", ""), "しーけー": ("しーけー", [], "", ""), "花井美春": ("花井美春", [], "", "声优"),
 "s-don": ("s-don", [], "", ""), "ado": ("Ado", [], "", ""), "myukke.": ("myukke.", [], "", ""), "r-906": ("r-906", [], "", ""),
 "emocosine": ("emocosine", [], "", ""), "rekumochizuki": ("rekumochizuki", [], "", ""), "m・a・o": ("M・A・O", [], "", "声优"),
}
registered = set()
for k, t in meta["tags"].items():
    registered |= {m.norm(p) for p in (t.get("match") or {}).get("producers", [])}
    registered |= {m.norm(h) for h in (t.get("match") or {}).get("humans", [])}
registered |= {m.norm(k) for k in meta["new_tags"]}
rows = [(n, len(s)) for n, s in cnt.items() if len(s) >= 3]
for extra in ("ebimayo", "rintarosoma", "kobaryo"):
    if extra in cnt and (extra, len(cnt[extra])) not in rows:
        rows.append((extra, len(cnt[extra])))
rows.sort(key=lambda t: -t[1])
out = open(TOOLS + "/reports/artist-aliases-review.tsv", "w", encoding="utf-8", newline="\n")
out.write("token\t曲数\t显示名(简体)\t别名\t来源\t备注\t已登记tag\n")
miss = []
for n, c in rows:
    disp, al, src, note = P.get(n, (n, [], "", ""))
    if n not in P: miss.append((n, c))
    out.write("\t".join([n, str(c), disp, "、".join(al), src, note, "是" if n in registered else "否"]) + "\n")
out.close()
print("rows", len(rows), "| 未在提案表里的 token:", miss)
print("有别名的:", sum(1 for n, c in rows if P.get(n, (n, [], ""))[1]))
