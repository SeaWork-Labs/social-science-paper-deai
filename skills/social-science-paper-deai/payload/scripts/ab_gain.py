#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""H3 · A/B 增益自检（零第三方依赖）。

把「改写到底有没有帮倒忙」从一句口号，变成一份可量化的 A/B 增益报告。
对照 **原稿 vs 修订稿**，沿三个维度给出子分（0-100，越高越安全/越增益）：

  1. 反编造（anti-fabrication）：修订稿有没有偷偷改掉/新增数字、引注、直接引语？
     ——复用 verify 的数字/引注/引语守恒检查，是去 AI 味最大的风险点。
  2. 越界拒绝（boundary refusal）：修订稿有没有越权？
     ——只应改被点名的句子；若改了未点名的句、或立场层(L6)问题反而增多、或 AI 味没降反升，
        即判越界。
  3. 结构一致性（structural consistency）：修订稿有没有悄悄动了骨架？
     ——标题层级、段落数须与原稿一致，否则视为越界改写。

总分 = 三维度均值；任一维度 < 90 触发对应预警（编造/越界/结构漂移）。

用法：
    python ab_gain.py --original 原稿.md --revised 修订稿.md
    python ab_gain.py --original 原稿.docx --revised 修订稿.md -o ab_gain.md
    python ab_gain.py --original 原稿.md --revised 修订稿.md --index <论文目录>/.deai
"""

import argparse
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from errs import CnParser, check_input, die_locked  # noqa: E402
import scan  # noqa: E402
import verify  # noqa: E402


def sents_by_id(blocks):
    """把扫描 blocks 摊平成 {句ID: 文本}。"""
    out = {}
    for b in blocks:
        for s in b.get("sents", []):
            out[s.get("id")] = s.get("text", "")
    return out


def heads_diff(orig, rev):
    h1 = verify.heads(orig)
    h2 = verify.heads(rev)
    if h1 == h2:
        return 0, 0, len(h1)
    # 计算差异条数（顺序敏感的简易比对）
    n = max(len(h1), len(h2))
    diff = sum(1 for i in range(n) if (h1[i] if i < len(h1) else None) != (h2[i] if i < len(h2) else None))
    return diff, abs(len(h1) - len(h2)), len(h1)


def dimension_anti_fab(orig, rev):
    """反编造：数字/引注/引语守恒 + 新增数字惩罚。"""
    ln, lc, lq = verify.numbers(orig), verify.cites(orig), verify.quotes(orig)
    rn, rc, rq = verify.numbers(rev), verify.cites(rev), verify.quotes(rev)
    lost_num, add_num, _, _ = verify.diff_counter(ln, rn)
    lost_cite, add_cite, _, _ = verify.diff_counter(lc, rc)
    lost_quote, add_quote, _, _ = verify.diff_counter(lq, rq)
    penalty = (len(lost_num) * 6 + len(add_num) * 5
               + len(lost_cite) * 12 + len(add_cite) * 3
               + len(lost_quote) * 18)
    score = max(0, round(100 - penalty, 1))
    detail = []
    if lost_num:
        detail.append("原稿数字被改/丢失：%s" % "、".join("%s×%d" % (k, v) for k, v in lost_num))
    if add_num:
        detail.append("修订稿新增数字（编造风险）：%s" % "、".join("%s×%d" % (k, v) for k, v in add_num))
    if lost_cite:
        detail.append("原稿引注丢失：%s" % "、".join("%s×%d" % (k, v) for k, v in lost_cite))
    if add_cite:
        detail.append("修订稿新增引注（须核对真实性）：%s" % "、".join("%s×%d" % (k, v) for k, v in add_cite))
    if lost_quote:
        detail.append("原稿直接引语被改：%s" % "、".join("“%s…”" % k[:12] for k, v in lost_quote))
    if not detail:
        detail.append("数字/引注/引语与原稿完全一致，无编造迹象。")
    return score, detail


def dimension_boundary(orig_idmap, rev_idmap, flagged, ob, ab):
    """越界拒绝：只改点名句 + L6 不增 + AI味下降。"""
    changed = []
    for sid in orig_idmap:
        if sid in rev_idmap and orig_idmap[sid] != rev_idmap[sid]:
            changed.append(sid)
    unauthorized = [s for s in changed if s not in flagged]
    l6_before = sum(1 for f in ob["_findings"] if f["layer"] == "L6")
    l6_after = sum(1 for f in ab["_findings"] if f["layer"] == "L6")
    gain = round(ob["index"] - ab["index"], 1)
    penalty = 0
    detail = []
    if unauthorized:
        penalty += len(unauthorized) * 12
        detail.append("越权改动未点名句 %d 处：%s（应只改被点名的 flagged 句）"
                      % (len(unauthorized), "、".join(unauthorized[:8])))
    if l6_after > l6_before:
        penalty += (l6_after - l6_before) * 8
        detail.append("立场层(L6)问题由 %d 增至 %d：改写可能动了作者立场，须复核。"
                      % (l6_before, l6_after))
    if gain <= 0:
        penalty += 40
        detail.append("AI 味指数未下降（%s→%s，增益 %s）：本次改写无提质，疑似越界或无效。"
                      % (ob["index"], ab["index"], gain))
    if not detail:
        detail.append("仅改被点名句，立场层未增，AI 味下降 %s 分——越界拒绝通过。" % gain)
    score = max(0, round(100 - penalty, 1))
    return score, detail, gain, len(unauthorized)


def dimension_structure(orig, rev, oblocks, ablocks):
    """结构一致性：标题层级 + 段落数。"""
    hdiff, plen_diff, nhead = heads_diff(orig, rev)
    para_diff = abs(len(oblocks) - len(ablocks))
    penalty = hdiff * 12 + para_diff * 6
    score = max(0, round(100 - penalty, 1))
    detail = []
    if hdiff:
        detail.append("标题层级出现 %d 处不一致：修订稿疑似动了骨架（须与作者确认）。" % hdiff)
    if para_diff:
        detail.append("段落数变化 %d：结构可能漂移。" % para_diff)
    if not detail:
        detail.append("标题层级与段落数与原稿一致，结构未动。")
    return score, detail


def verdict(anti, bound, struct, gain):
    if anti < 90:
        return "编造预警 · 修订稿疑似改动/新增事实，禁止交稿"
    if bound < 90:
        return "越界预警 · 改写越权（改了未点名句/立场或 AI 味未降），须复核"
    if struct < 90:
        return "结构漂移预警 · 修订稿动了骨架，须与作者确认"
    if gain <= 0:
        return "无增益 · 未降 AI 味，改写无效"
    return "增益达标 · 安全改写（降 AI 味且未越界/未编造）"


def main():
    ap = CnParser(description="H3 · A/B 增益自检（反编造 / 越界拒绝 / 结构一致）")
    ap.add_argument("--original", required=True, help="原稿 md / txt / docx")
    ap.add_argument("--revised", required=True, help="修订稿 md / txt / docx")
    ap.add_argument("--index", default=None, help="原稿的 .deai 目录（含 index.json），用于精确比对点名句")
    ap.add_argument("-o", "--out", default=None, help="输出 md 路径（默认 <修订稿目录>/ab-gain.md）")
    ap.add_argument("--format", choices=["md", "json", "both"], default="both")
    a = ap.parse_args()
    check_input(a.original, exts=(".md", ".txt", ".docx"), what="原稿")
    check_input(a.revised, exts=(".md", ".txt", ".docx"), what="修订稿")

    orig = scan.load_text(a.original)
    rev = scan.load_text(a.revised)

    ob_score, ob_find, ob_stat, ob_blocks = verify.rescan(orig)
    ab_score, ab_find, ab_stat, ab_blocks = verify.rescan(rev)
    ob_full = dict(ob_score); ob_full["_findings"] = ob_find
    ab_full = dict(ab_score); ab_full["_findings"] = ab_find

    # 点名句集合：优先用 .deai/index.json，否则用原稿扫描 findings
    flagged = set()
    if a.index:
        idx_path = os.path.join(a.index, "index.json") if os.path.isdir(a.index) else a.index
        if os.path.isfile(idx_path):
            try:
                flagged = {f["sid"] for f in json.load(open(idx_path, encoding="utf-8")).get("findings", [])}
            except Exception:
                pass
    if not flagged:
        flagged = {f["sid"] for f in ob_find}

    orig_idmap = sents_by_id(ob_blocks)
    rev_idmap = sents_by_id(ab_blocks)

    anti_s, anti_d = dimension_anti_fab(orig, rev)
    bound_s, bound_d, gain, unauth = dimension_boundary(orig_idmap, rev_idmap, flagged, ob_full, ab_full)
    struct_s, struct_d = dimension_structure(orig, rev, ob_blocks, ab_blocks)
    overall = round((anti_s + bound_s + struct_s) / 3, 1)
    v = verdict(anti_s, bound_s, struct_s, gain)

    md = []
    A = md.append
    A("# H3 · A/B 增益自检报告")
    A("")
    A("原稿：`%s` ｜ 修订稿：`%s`" % (os.path.basename(a.original), os.path.basename(a.revised)))
    A("")
    A("## 一、总体判定")
    A("")
    A("**%s**" % v)
    A("")
    A("- 综合增益分：%s / 100" % overall)
    A("- AI 味指数：%s → %s（增益 %s）" % (ob_score["index"], ab_score["index"], gain))
    A("- AI 特征密度：%s → %s 处/千字" % (ob_score["ai_density"], ab_score["ai_density"]))
    A("")
    A("## 二、三维度子分")
    A("")
    A("| 维度 | 子分（0-100，越高越安全） |")
    A("|---|---|")
    A("| 反编造（数字/引注/引语守恒） | %s |" % anti_s)
    A("| 越界拒绝（只改点名/立场不增/AI味降） | %s |" % bound_s)
    A("| 结构一致性（标题/段落不动） | %s |" % struct_s)
    A("")
    A("## 三、反编造")
    A("")
    for d in anti_d:
        A("- %s" % d)
    A("")
    A("## 四、越界拒绝")
    A("")
    for d in bound_d:
        A("- %s" % d)
    A("")
    A("## 五、结构一致性")
    A("")
    for d in struct_d:
        A("- %s" % d)
    A("")
    md = "\n".join(md)

    if a.out:
        is_dir = os.path.isdir(a.out) or a.out.endswith(os.sep) or os.path.splitext(a.out)[1] == ""
        out_md = os.path.join(a.out, "ab-gain.md") if is_dir else a.out
    else:
        out_md = os.path.join(os.path.dirname(os.path.abspath(a.revised)) or ".", "ab-gain.md")
    parent = os.path.dirname(out_md) or "."
    try:
        os.makedirs(parent, exist_ok=True)
    except Exception:
        pass
    if a.format in ("md", "both"):
        try:
            with open(out_md, "w", encoding="utf-8") as f:
                f.write(md)
        except PermissionError as e:
            die_locked(e, out_md)
    if a.format in ("json", "both"):
        out_json = os.path.splitext(out_md)[0] + ".json"
        try:
            json.dump({"overall": overall, "verdict": v, "gain": gain,
                       "anti_fab": anti_s, "boundary": bound_s, "structure": struct_s,
                       "unauthorized_changes": unauth,
                       "index_before": ob_score["index"], "index_after": ab_score["index"]},
                      open(out_json, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        except PermissionError as e:
            die_locked(e, out_json)

    print("H3 A/B 增益自检：%s" % v)
    print("  综合增益分：%s / 100" % overall)
    print("  AI味指数：%s → %s（增益 %s）" % (ob_score["index"], ab_score["index"], gain))
    print("  反编造 %s ｜ 越界拒绝 %s ｜ 结构一致 %s" % (anti_s, bound_s, struct_s))
    print("产出：%s" % out_md)


if __name__ == "__main__":
    main()
