# 歌姬 / P 主 / 联动补充合并

> 这一段是 `~/.dsh/skills/maimai-tag-maintenance/SKILL.md` 的追加内容：
> 插在「写入 / 合并 tag.json」之后、任何「推送到生产」步骤之前。仓库里的副本以本文件为准。

区域 tag 和联动 tag 处理完后，**必须**在仓库根目录（`KarenBot-runtime/`）依次执行：

```bash
python3 tools/maimai-vocal-tags.py merge --dry-run   # 看报告：补充了哪些 tag、新建哪些、达阈值未登记的候选、别名撞车
python3 tools/maimai-vocal-tags.py merge             # 只增不减写入 data/maimai/tag.json，输出 tools/reports/tag-changes.json
```

merge 是幂等的，可以重复跑；每次重生成 tag.json 后都要跑，否则歌姬 / P 主 / 别名补充会被区域生成的基准覆盖掉。

## 文件分工（都在 `tools/`）

- `maimai-vocal-tags.py`：解析、VocaDB 查询、合并（子命令 `resolve` / `fetch` / `todo` / `set` / `merge`）
- `vocal-tags.json`：事实库——声库别名、rights 点名/公司线索、唱见名单、双身份名单、逐曲结论缓存（`songs`，按 `归一化曲名::归一化artist` 存，ST/DX 共用一条）
- `tag-meta.json`：现有 tag 的匹配规则（`tags`）+ 新 tag 的 key / 中文名 / 别名（`new_tags`，索引是归一化 artist 名）
- `artist-registry.json`：别名判定（`aliases` 采纳、`rejected` 留档）、社团归属（`member_of`，只登记用户点名的）、待建 tag 的显示名（`display`）

## 新版本有新歌时

```bash
python3 tools/maimai-vocal-tags.py fetch --proxy http://127.0.0.1:2080 --max-seconds 100   # VocaDB 定点查询，0 token，可分多次续跑
python3 tools/maimai-vocal-tags.py todo                                                    # 需人工复核的歌
python3 tools/maimai-vocal-tags.py set --name <曲名> --artist <artist> --vocals <id或空串> --humans <人名> --kind <vocal_synth|human|sekai_collab|unknown> --note "<依据>"
python3 tools/maimai-vocal-tags.py merge
```

## 改别名 / 建 tag 的规矩

- 只改 `tag-meta.json`，不要直接改 `tag.json`：现有 tag 在 `tags.<key>.aliases` 里追加；新 tag 写进 `new_tags`（索引 = 归一化 artist 名，带 `key` / `name` / `aliases`），阈值：歌姬 ≥2 首、P 主 ≥3 首，宴会場默认排除。
- merge 会把 key 自动加进 aliases（`flower` 例外，避免撞曲名 FLOWER）。
- 同人不同名义默认分开（ハチ ≠ 米津玄師、バルーン ≠ 須田景凪、NAOKI underground ≠ NAOKI）；只有 artist 里明写 `a.k.a.` / 括号署名 / 玩梗署名的才登记进 `aliases`；包含关系、编辑距离只做候选，不当自动合并依据。
- 社团归属只认 artist 里明写的（`COOL&CREATE`、`(IOSYS)`），其余不隐式关联。

审阅辅助：`python3 tools/maimai-alias-review.py`（别名审阅表）、`python3 tools/maimai-artist-stats.py`（artist 形态统计 + 清单），输出在 `tools/reports/`。
