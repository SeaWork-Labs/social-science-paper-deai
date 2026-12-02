#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""投稿就绪分（Submission Readiness，零第三方依赖）。

把「能不能投」从一句模糊判断，变成一份结构化、可打分的就绪报告：
围绕六个维度给出分维度子分 + 总体「投稿就绪分（0-100）」+ 就绪等级 + 可勾选清单。

六个维度：
  1. 语言质量（残余 AI 味）   —— 来自 AI 味指数
  2. 投稿格式合规（S0）      —— 来自 S0 投稿合规层
  3. 学术结构完整（Q）       —— 来自 Q 学术质量体检
  4. 引注规范                —— L5 引证层 + S0 文献对应/体例类
  5. 双盲匿名（待作者确认）  —— 检测到基金/致谢时提示，由作者按刊社政策处理
  6. AIGC 声明（待作者确认） —— 给出模板，由作者据实填写

总分 = (维度1+2+3+4) 平均；维度5/6 作为「待确认项」单列，不计入总分但影响等级判定。

用法：
    python submission_readiness.py 论文.md
    python submission_readiness.py 论文.docx --deai <已生成的.deai目录>
    python submission_readiness.py 论文.md -o readiness.md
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
import runtime  # noqa: E402
import scan  # noqa: E402


def analyze(path, deai_dir=None):
    """复用 scan 引擎跑全文检测，返回 (text, findings, sc, lang, genre)。"""
    text = scan.load_text(path)
    lang = scan.detect_lang(text)
    blocks = scan.segment(text)
    findings = scan.scan(text, blocks, [], lang=lang)
    is_review, _ = scan.detect_review(text, blocks, lang=lang)
    if not is_review:
        findings.extend(scan.scan_quality(text, blocks, is_review=False, lang=lang))
    else:
        findings.extend(scan.scan_review(text, blocks))
    chars = len(re.sub(r"\s", "", text))
    # 体裁：优先用 .deai 里已存的，否则自动猜
    genre = "journal"
    if deai_dir:
        idx_path = os.path.join(deai_dir, "index.json")
        if os.path.isfile(idx_path):
            try:
                sc0 = json.load(open(idx_path, encoding="utf-8")).get("score", {})
                genre = sc0.get("genre", "journal")
            except Exception:
                pass
    sc = scan.score(findings, chars, genre=genre)
    return text, findings, sc, lang, genre


def dimension_scores(findings, sc):
    """计算四个计分维度的子分（0-100，越高越就绪）。"""
    index = sc["index"]
    s0 = sc["s0"]
    q = sc["q"]
    # 引注规范：L5 引证层（不含 S0）+ S0 文献对应/体例类
    cite_pen = 0
    for f in findings:
        r = f.get("rule", "")
        if f["layer"] == "L5":
            cite_pen += f["weight"]
        elif r.startswith("S0-ref") or r in ("S0-ref-nocite",):
            cite_pen += f["weight"]
    lang_score = max(0, round(100 - index, 1))
    fmt_score = max(0, round(100 - s0, 1))
    q_score = max(0, round(100 - q, 1))
    cite_score = max(0, round(100 - cite_pen * 6, 1))
    return {
        "语言质量（残余AI味）": lang_score,
        "投稿格式合规（S0）": fmt_score,
        "学术结构完整（Q）": q_score,
        "引注规范": cite_score,
    }


def pending_flags(text, findings):
    """双盲匿名 / AIGC 声明 两项待作者确认项。"""
    flags = []
    has_fund = bool(re.search(r"(基金项目|基金资助|Funded\s*by|致谢|鸣谢|ACKNOWLEDG)", text))
    if has_fund:
        flags.append(("双盲匿名", "检测到基金/致谢信息；若目标刊为双盲评审，须按刊社要求匿名化（常移标题页单独提交）。"))
    flags.append(("AIGC 声明", "按目标刊政策据实填写 AI 使用声明（见投稿冲刺包模板）；隐瞒一旦被检测后果更严重。"))
    # 重大红区提示
    hard = [f for f in findings if f["rule"] in (
        "S0-ref-web", "L4-fakeprec", "L0-typo", "S0-ref-cite-mismatch", "S0-ref-style-mix")]
    if any(f["rule"] == "S0-ref-web" for f in findings):
        flags.append(("文献真实性", "参考文献含自媒体/网络来源（S0-ref-web）：核心刊零容忍，必须替换为正式期刊文献。"))
    if any(f["rule"] == "L4-fakeprec" for f in findings):
        flags.append(("数据真实性", "存在无出处的异常精度数据（疑似编造）：审稿人抓到一处即全文信用清零，必须补源或删除。"))
    return flags


def overall(dims):
    vals = list(dims.values())
    return round(sum(vals) / len(vals), 1)


def level(total):
    if total >= 85:
        return "就绪（可直接投稿前终审）"
    if total >= 70:
        return "基本就绪（少量瑕疵待修）"
    if total >= 50:
        return "需补强（多处硬伤）"
    return "高风险（不建议投，先提质）"


def build_report(path, text, findings, sc, dims, flags, lang, genre):
    total = overall(dims)
    L = []
    A = L.append
    A("# 投稿就绪分 · Submission Readiness")
    A("")
    A("文件：`%s`" % os.path.basename(path))
    A("体裁模式：%s ｜ AI味指数 %s（%s）｜ AI特征密度 %s 处/千字" % (
        sc["genre_label"], sc["index"], sc["grade"], sc["ai_density"]))
    A("")
    A("## 一、总体投稿就绪分")
    A("")
    A("**%s / 100 → %s**" % (total, level(total)))
    A("")
    A("> 评分口径：总分 =（语言质量 + 投稿格式 + 学术结构 + 引注规范）四项均值；双盲匿名与 AIGC 声明为「待作者确认项」，不计入总分但影响最终判定。最终以目标刊物《投稿须知》为准。")
    A("")
    A("## 二、分维度子分")
    A("")
    A("| 维度 | 子分（0-100，越高越就绪） |")
    A("|---|---|")
    for k, v in dims.items():
        A("| %s | %s |" % (k, v))
    A("")
    A("## 三、待作者确认项（不计入总分）")
    A("")
    if flags:
        for name, desc in flags:
            A("- **%s**：%s" % (name, desc))
    else:
        A("- 未检出需特别确认的事项。")
    A("")
    # 各维度对应的具体工单
    A("## 四、各维度关联的具体问题")
    A("")
    by_layer = {}
    for f in findings:
        by_layer.setdefault(f["layer"], []).append(f)
    for dim, layers in (("语言质量（残余AI味）", ["L0", "L1", "L2", "L3", "L4", "L5", "L6"]),
                        ("投稿格式合规（S0）", ["S0"]),
                        ("学术结构完整（Q）", ["Q"]),
                        ("引注规范", ["L5"])):
        items = []
        for Lk in layers:
            items.extend(by_layer.get(Lk, []))
        A("### %s" % dim)
        A("")
        if items:
            for f in items[:12]:
                A("- **%s**：%s" % (f["label"], f["action"]))
        else:
            A("- 未检出明显问题。")
        A("")
    A("## 五、投稿前 24 小时自检清单")
    A("")
    A("- [ ] 投稿就绪分 ≥ 70（或主要短板已修复）")
    A("- [ ] 参考文献逐条真实可检索，无自媒体来源，无列而未引")
    A("- [ ] 正文引注与文献表一一对应，体例统一（[n] 或（作者,年）二选一）")
    A("- [ ] 摘要含「方法—问题—贡献」句，≤300 字")
    A("- [ ] 关键词 3–8 个，与题名/摘要呼应")
    A("- [ ] 英文题目+摘要+关键词（该刊要求时）已补且与中文对应")
    A("- [ ] 图表均有编号与题注，正文已引用并解读，题注承载核心结果")
    A("- [ ] 政治/思政表述已核最新权威版本（一票否决项）")
    A("- [ ] 查重率自查达标（核心刊常 ≤10–15%）")
    A("- [ ] AIGC 使用声明已据实填写")
    A("- [ ] 双盲刊：基金/致谢/文件属性已匿名化")
    A("- [ ] 投稿信已写，含原创/未一稿多投/无利益冲突声明")
    A("- [ ] 按目标刊《投稿须知》套好字体、字号、行距、注释体例")
    return "\n".join(L)


def build_html(path, text, findings, sc, dims, flags, total):
    rows = "".join(
        '<div class="lrow"><span class="lname">%s</span>'
        '<div class="lbar"><i style="width:%d%%;background:%s"></i></div>'
        '<span class="lval">%s</span></div>'
        % (hesc(k), min(int(v), 100), bar_color(v), v) for k, v in dims.items())
    flag_lis = "".join('<li><b>%s</b>：%s</li>' % (hesc(n), hesc(d)) for n, d in flags) or "<li>未检出需特别确认的事项。</li>"
    col = bar_color(total)
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>投稿就绪分</title>
<style>
body{font-family:"Microsoft YaHei","PingFang SC",sans-serif;max-width:880px;margin:0 auto;padding:24px 16px;color:#1f2937;background:#f8fafc}
h1{font-size:22px;margin:0 0 4px}.meta{color:#6b7280;font-size:13px;margin-bottom:16px}
.gauge{display:flex;align-items:center;gap:16px;background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:16px 20px;margin-bottom:16px}
.score{font-size:44px;font-weight:700;color:%s}.grade{font-size:15px;padding:2px 12px;border-radius:99px;color:#fff;background:%s}
.gdesc{color:#6b7280;font-size:13px}
.panel{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:16px 20px;margin-bottom:16px}
h2{font-size:16px;margin:0 0 12px}
.lrow{display:flex;align-items:center;gap:10px;margin:6px 0}
.lname{width:200px;font-size:13px;color:#374151;flex-shrink:0}
.lbar{flex:1;height:10px;background:#f1f5f9;border-radius:6px;overflow:hidden}
.lbar i{display:block;height:100%%}.lval{width:48px;text-align:right;font-size:13px;font-weight:600}
.note{color:#6b7280;font-size:13px;line-height:1.7}
ol,ul{padding-left:20px;font-size:14px;line-height:1.8}
</style></head><body>
<h1>投稿就绪分 · Submission Readiness</h1>
<div class="meta">文件：%s ｜ 体裁：%s ｜ AI味指数 %s（%s）｜ AI特征密度 %s 处/千字</div>
<div class="gauge"><div class="score">%s</div>
<div><span class="grade">%s</span><div class="gdesc">总分 0–100，越高越接近可投稿状态</div></div></div>
<div class="panel"><h2>分维度子分</h2>%s</div>
<div class="panel"><h2>待作者确认项（不计入总分）</h2><ul>%s</ul></div>
<div class="panel"><h2>说明</h2><div class="note">评分口径：总分 =（语言质量 + 投稿格式 + 学术结构 + 引注规范）四项均值；双盲匿名与 AIGC 声明为「待作者确认项」，不计入总分。最终以目标刊物《投稿须知》为准。</div></div>
</body></html>""" % (
        col, col, hesc(os.path.basename(path)), sc["genre_label"], sc["index"], sc["grade"],
        sc["ai_density"], total, level(total), rows, flag_lis)


def hesc(t):
    return (str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def bar_color(v):
    return "#16a34a" if v >= 85 else "#d97706" if v >= 70 else "#ea580c" if v >= 50 else "#dc2626"


def main():
    ap = CnParser(description="投稿就绪分（Submission Readiness）评分器")
    ap.add_argument("input", help="论文 md / txt / docx")
    ap.add_argument("-o", "--out", default=None, help="输出路径（默认 <输入目录>/submission-readiness.md）")
    ap.add_argument("--deai", default=None, help="已生成的 .deai 目录（含 index.json），可复用扫描结果加速")
    ap.add_argument("--format", choices=["md", "json", "both"], default="both")
    a = ap.parse_args()
    check_input(a.input, exts=(".md", ".txt", ".docx"), what="论文文件")

    deai_dir = a.deai
    if deai_dir is None:
        guess = os.path.join(os.path.dirname(os.path.abspath(a.input)), ".deai")
        if os.path.isdir(guess):
            deai_dir = guess

    text, findings, sc, lang, genre = analyze(a.input, deai_dir)
    dims = dimension_scores(findings, sc)
    flags = pending_flags(text, findings)
    total = overall(dims)

    md = build_report(a.input, text, findings, sc, dims, flags, lang, genre)
    if a.out:
        is_dir = os.path.isdir(a.out) or a.out.endswith(os.sep) or os.path.splitext(a.out)[1] == ""
        out_md = os.path.join(a.out, "submission-readiness.md") if is_dir else a.out
    else:
        out_md = os.path.join(os.path.dirname(os.path.abspath(a.input)) or ".", "submission-readiness.md")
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
            with open(out_json, "w", encoding="utf-8") as f:
                json.dump({"readiness": total, "level": level(total), "dimensions": dims}, f, ensure_ascii=False, indent=2)
        except PermissionError as e:
            die_locked(e, out_json)
    if a.format in ("md", "both"):
        out_html = os.path.splitext(out_md)[0] + ".html"
        try:
            with open(out_html, "w", encoding="utf-8") as f:
                f.write(build_html(a.input, text, findings, sc, dims, flags, total))
        except Exception:
            pass

    print("投稿就绪分 %s / 100 → %s" % (total, level(total)))
    for k, v in dims.items():
        print("  %s：%s" % (k, v))
    print("产出：%s" % out_md)


if __name__ == "__main__":
    main()
