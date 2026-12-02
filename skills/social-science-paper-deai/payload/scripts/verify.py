#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
verify.py — 事实保真闸门 + 改写效果复核（零依赖）

去AI味最大的风险不是改得不够，而是改的时候把数据、引注、术语、被访者原话动了。
本脚本在交付前做机械核对：只要有一项硬指标不过，就不许交稿。

硬闸门（FAIL）：
    1. 原文数字/百分比在改后消失或被改动
    2. 引注标记（[1]、（张三，2020））丢失
    3. 直接引语（“…”「…」）内容被改动
    4. 字数变化超出容差

软提示（WARN）：
    新增了原文没有的数字（编造风险）、保护术语计数下降、章节标题变动

用法：
    python verify.py --original 原文.docx --revised revised.md
    python verify.py --original .deai/source.txt --revised revised.md --protect 术语表.txt --tol 0.3
"""

import argparse
import importlib.util
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
# 优先标准模块导入（扣子 / 云端等可直接 import 的环境）；失败再回退按文件加载，兼容直接执行
try:
    import scan as S  # noqa: E402
except Exception:
    _spec = importlib.util.spec_from_file_location("deai_scan", os.path.join(HERE, "scan.py"))
    S = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(S)
import runtime  # noqa: E402
from errs import CnParser, check_input  # noqa: E402

NUM = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*(?:%|％|百分点|万元|亿元|万|亿|元|人|名|份|例|次|个|年|月|日|岁|篇|所|家)?")
HEAD = re.compile(r"^\s*(?:#{1,6}\s*)?((?:第[一二三四五六七八九十百]+[章节]|[一二三四五六七八九十]+[、.．]|\d+(?:\.\d+)*[、.．])\s*\S.{0,40})$", re.M)


def numbers(t):
    t = S.CITE_RE.sub(" ", t)
    return Counter(re.sub(r"[\s,]+", "", m.group(0)) for m in NUM.finditer(t))


def cites(t):
    return Counter(re.sub(r"\s+", "", m.group(0)) for m in S.CITE_RE.finditer(t))


def quotes(t):
    return Counter(m.group(0)[1:-1].strip() for m in S.QUOTE_RE.finditer(t) if len(m.group(0)) > 8)


def heads(t):
    return [re.sub(r"\s+", "", m.group(1)) for m in HEAD.finditer(t)]


def rescan(text):
    blocks = S.segment(text)
    f = S.scan(text, blocks, [])
    chars = len(re.sub(r"\s", "", text))
    return S.score(f, chars), f, S.sentence_stats(blocks), blocks


def diff_counter(a, b, limit=15):
    lost = [(k, a[k] - b.get(k, 0)) for k in a if a[k] > b.get(k, 0)]
    add = [(k, b[k] - a.get(k, 0)) for k in b if b[k] > a.get(k, 0)]
    return lost[:limit], add[:limit], len(lost), len(add)


# ============================================================ 效果追踪
def hesc(t):
    return (str(t).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def index_color(v):
    if v <= 20:
        return "#16a34a"
    if v <= 40:
        return "#ca8a04"
    if v <= 60:
        return "#ea580c"
    return "#dc2626"


def make_record(label, sc, stats, chars):
    return {"time": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "label": label, "index": sc["index"], "grade": sc["grade"],
            "chars": chars, "sents": stats.get("n", 0)}


def update_trend(path, base_rec, cur_rec, file_name):
    """第一次写入「原稿+第1批」，之后每次追加一批；趋势文件随论文落在 .deai 目录。"""
    data = {"file": file_name, "records": []}
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                loaded = json.load(f)
            if (isinstance(loaded, dict) and isinstance(loaded.get("records"), list)
                    and loaded.get("file") == file_name):
                # 仅当档案属于同一论文时沿用；切换文件则重新起一条趋势，避免跨文件混用
                data = loaded
        except Exception:
            pass
    records = data["records"]
    cur_rec = dict(cur_rec)
    if not records:
        cur_rec["label"] = "第1批改写"
        records = [base_rec, cur_rec]
    else:
        cur_rec["label"] = "第%d批改写" % len(records)
        records.append(cur_rec)
    data["file"] = file_name
    data["records"] = records
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return records


def trend_svg(records, width=720, height=260):
    """内联 SVG 折线：网格 + 指数点 + 批次标签，零依赖。"""
    pad_l, pad_r, pad_t, pad_b = 46, 18, 26, 48
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    n = len(records)

    def x(i):
        if n == 1:
            return pad_l + plot_w / 2
        return pad_l + plot_w * i / (n - 1)

    def y(v):
        return pad_t + plot_h * (1 - min(max(v, 0), 100) / 100.0)

    parts = []
    for gv in (0, 20, 40, 60, 80, 100):
        gy = y(gv)
        parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="#e5e7eb"/>'
                     % (pad_l, gy, width - pad_r, gy))
        parts.append('<text x="%d" y="%.1f" font-size="11" fill="#9ca3af" text-anchor="end">%d</text>'
                     % (pad_l - 8, gy + 4, gv))
    pts = " ".join("%.1f,%.1f" % (x(i), y(r["index"])) for i, r in enumerate(records))
    parts.append('<polyline points="%s" fill="none" stroke="#7c3aed" stroke-width="2.5"/>' % pts)
    for i, r in enumerate(records):
        cx, cy = x(i), y(r["index"])
        parts.append('<circle cx="%.1f" cy="%.1f" r="4" fill="#7c3aed"/>' % (cx, cy))
        parts.append('<text x="%.1f" y="%.1f" font-size="11" fill="#4338ca" text-anchor="middle">%s</text>'
                     % (cx, cy - 10, r["index"]))
        anchor = "start" if i == 0 else ("end" if i == n - 1 else "middle")
        parts.append('<text x="%.1f" y="%d" font-size="10" fill="#6b7280" text-anchor="%s">%s</text>'
                     % (cx, height - pad_b + 20, anchor, hesc(r["label"])))
    return '<svg viewBox="0 0 %d %d" width="100%%" role="img">%s</svg>' % (
        width, height, "".join(parts))


def build_effect_html(file_name, so, sr, sto, str_, oc, rc, bo, br, verdict, records):
    drop = round(so["index"] - sr["index"], 1)
    pct = round(drop / so["index"] * 100, 1) if so["index"] else 0.0
    good = drop >= 0
    drop_color = "#166534" if good else "#b45309"
    drop_sign = "↓" if good else "↑"

    # 等级迁移
    grades = [("轻微", 20), ("中等", 40), ("偏重", 60), ("严重", 100)]
    gnames = [g[0] for g in grades]
    g_before = gnames.index(so["grade"])
    g_after = gnames.index(sr["grade"])
    mig = []
    for i, (gn, gv) in enumerate(grades):
        classes, tags = [], []
        if i == g_before:
            classes.append("is-before")
            tags.append("前")
        if i == g_after:
            classes.append("is-after")
            tags.append("后")
        mig.append('<div class="mstep %s"><b>%s</b><span>≤%d</span><em>%s</em></div>'
                   % (" ".join(classes), gn, gv, "/".join(tags)))

    # 分层双条
    layer_rows = []
    for Lk in ["L0", "L1", "L2", "L3", "L4", "L5", "L6"]:
        bv = so["layers"].get(Lk, 0)
        av = sr["layers"].get(Lk, 0)
        d = round(bv - av, 1)
        dtxt = ("−%.1f" % abs(d)) if d > 0 else (("+%.1f" % abs(d)) if d < 0 else "0")
        dcol = "#166534" if d > 0 else ("#b45309" if d < 0 else "#9ca3af")
        layer_rows.append(
            '<div class="lrow"><span class="lname">%s %s</span><div class="lbars">'
            '<div class="lbar before"><i style="width:%d%%;background:#9ca3af"></i><em>前 %s</em></div>'
            '<div class="lbar after"><i style="width:%d%%;background:#7c3aed"></i><em>后 %s</em></div>'
            '</div><span class="ldelta" style="color:%s">%s</span></div>'
            % (Lk, hesc(S.LAYER_NAMES[Lk]), min(int(bv), 100), bv,
               min(int(av), 100), av, dcol, dtxt))

    # 统计卡
    para_o = sum(1 for b in bo if b["type"] == "para")
    para_r = sum(1 for b in br if b["type"] == "para")
    hits_o = sum(so.get("hits", {}).values())
    hits_r = sum(sr.get("hits", {}).values())
    vcol = "#166534" if verdict == "PASS" else ("#dc2626" if verdict == "FAIL" else "#b45309")
    stat_cards = [
        ("字数", "%d→%d（%+d）" % (oc, rc, rc - oc)),
        ("句子数", "%s→%s" % (sto.get("n", 0), str_.get("n", 0))),
        ("段落数", "%d→%d" % (para_o, para_r)),
        ("命中条目", "%d→%d" % (hits_o, hits_r)),
        ("均句长", "%s→%s" % (sto.get("mean", "-"), str_.get("mean", "-"))),
        ("保真结论", verdict, vcol),
    ]
    stat_html = []
    for item in stat_cards:
        name, val = item[0], item[1]
        col = item[2] if len(item) > 2 else "#1f2937"
        stat_html.append('<div class="scard"><span>%s</span><b style="color:%s">%s</b></div>'
                         % (name, col, hesc(val)))

    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>改写效果追踪报告</title><style>
body{font-family:"Microsoft YaHei","PingFang SC",sans-serif;max-width:960px;margin:0 auto;padding:24px 16px;color:#1f2937;background:#f8fafc}
h1{font-size:22px;margin:0 0 4px}.meta{color:#6b7280;font-size:13px;margin-bottom:18px}
.panel{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:18px 20px;margin-bottom:16px}
h2{font-size:16px;margin:0 0 14px}
.hero{display:flex;align-items:center;gap:14px;justify-content:center}
.idxcard{flex:1;text-align:center;border:1px solid #e5e7eb;border-radius:12px;padding:16px;background:#f9fafb}
.idxcard .tag{font-size:13px;color:#6b7280}
.idxcard .num{font-size:46px;font-weight:700;line-height:1.1}
.idxcard .grade{font-size:14px;color:#fff;border-radius:99px;padding:2px 12px;display:inline-block;margin-top:6px}
.arrow{font-size:30px;color:#7c3aed}
.dropbox{min-width:130px;text-align:center}
.dropbox .dn{font-size:30px;font-weight:700}.dropbox .dp{font-size:13px;color:#6b7280;margin-top:4px}
.mig{display:flex;gap:10px}
.mstep{flex:1;border:2px solid #e5e7eb;border-radius:10px;padding:10px;text-align:center;background:#fff}
.mstep b{display:block;font-size:15px;color:#9ca3af}.mstep span{font-size:11px;color:#9ca3af}
.mstep em{display:block;font-style:normal;font-size:12px;margin-top:4px;color:#9ca3af}
.mstep.is-before{border-color:#9ca3af}.mstep.is-before b{color:#4b5563}
.mstep.is-after{border-color:#7c3aed;background:#f5f3ff}.mstep.is-after b{color:#7c3aed}
.lrow{display:flex;align-items:center;gap:12px;margin:8px 0}
.lname{width:190px;font-size:12px;color:#374151;flex-shrink:0}
.lbars{flex:1}.lbar{position:relative;height:18px;background:#f1f5f9;border-radius:5px;margin:3px 0}
.lbar i{display:block;height:100%%;border-radius:5px}
.lbar em{position:absolute;left:8px;top:0;font-size:11px;line-height:18px;color:#fff;font-style:normal}
.ldelta{width:52px;text-align:right;font-weight:600;font-size:13px}
.sgrid{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}
.scard{border:1px solid #e5e7eb;border-radius:10px;padding:10px 12px;background:#f9fafb}
.scard span{font-size:12px;color:#6b7280;display:block}.scard b{font-size:15px;margin-top:2px;display:block}
.note{color:#6b7280;font-size:12px;line-height:1.7;margin-top:10px}
</style></head><body>
<h1>改写效果追踪报告</h1>
<div class="meta">文件：%s ｜ 生成时间：%s ｜ 由规则引擎自动生成，零联网、零第三方依赖</div>

<div class="panel"><h2>AI 味指数变化</h2><div class="hero">
<div class="idxcard"><div class="tag">改写前</div><div class="num" style="color:%s">%s</div>
<div class="grade" style="background:%s">%s</div></div>
<div class="arrow">→</div>
<div class="idxcard"><div class="tag">改写后</div><div class="num" style="color:%s">%s</div>
<div class="grade" style="background:%s">%s</div></div>
<div class="dropbox"><div class="dn" style="color:%s">%s%.1f</div>
<div class="dp">%s%.1f%%</div></div>
</div></div>

<div class="panel"><h2>等级迁移</h2><div class="mig">%s</div>
<div class="note">AI 味指数 0–100，越低越好；阈值：≤20 轻微 / ≤40 中等 / ≤60 偏重 / &gt;60 严重。</div></div>

<div class="panel"><h2>各层痕迹前后对比</h2>%s</div>

<div class="panel"><h2>跨批次下降趋势</h2>%s
<div class="note">每次校验自动向 .deai/effect-trend.json 追加一条记录，多批次改写形成完整下降曲线。</div></div>

<div class="panel"><h2>改写统计</h2><div class="sgrid">%s</div></div>
</body></html>""" % (
        hesc(file_name), datetime.now().strftime("%Y-%m-%d %H:%M"),
        index_color(so["index"]), so["index"], index_color(so["index"]), so["grade"],
        index_color(sr["index"]), sr["index"], index_color(sr["index"]), sr["grade"],
        drop_color, drop_sign, abs(drop), drop_sign, abs(pct),
        "".join(mig), "".join(layer_rows), trend_svg(records), "".join(stat_html))


def main():
    ap = CnParser(description="事实保真闸门 + 改写效果复核")
    ap.add_argument("--original", required=True)
    ap.add_argument("--revised", required=True)
    ap.add_argument("--protect", default=None, help="保护术语表，每行一个")
    ap.add_argument("--tol", type=float, default=0.25, help="字数变化容差，默认 0.25")
    ap.add_argument("--json", default=None, help="额外输出 JSON 结果到指定路径")
    ap.add_argument("--strict-quote", action="store_true", help="直接引语零容忍（默认已是 FAIL）")
    ap.add_argument("--effect-html", default=None,
                    help="效果报告 HTML 路径，默认自动生成到修订稿同目录 effect-report.html")
    ap.add_argument("--trend", default=None,
                    help="趋势档案路径，默认 .deai/effect-trend.json")
    ap.add_argument("--no-effect", action="store_true",
                    help="只做闸门校验，不生成效果报告与趋势档案")
    ap.add_argument("--workspace", default=None,
                    help="可写工作目录（云端/扣子沙箱用）；亦可用环境变量 DEAI_WORKSPACE，缺省跟随输入文件")
    a = ap.parse_args()

    check_input(a.original, exts=(".md", ".txt", ".docx"), what="原文")
    check_input(a.revised, exts=(".md", ".txt", ".docx"), what="修订稿")
    o, r = S.load_text(a.original), S.load_text(a.revised)
    oc, rc = len(re.sub(r"\s", "", o)), len(re.sub(r"\s", "", r))
    fails, warns, notes = [], [], []

    # 1 字数
    delta = (rc - oc) / oc if oc else 0
    if abs(delta) > a.tol:
        fails.append("字数变化 %+.1f%%（%d→%d）超出容差 ±%.0f%%：可能整段丢失或大幅注水"
                     % (delta * 100, oc, rc, a.tol * 100))
    else:
        notes.append("字数 %d→%d（%+.1f%%）" % (oc, rc, delta * 100))

    # 2 数字
    lost, add, nl, na = diff_counter(numbers(o), numbers(r))
    if lost:
        fails.append("数字丢失/被改 %d 项：%s" % (nl, "，".join("%s×%d" % (k, v) for k, v in lost)))
    if add:
        warns.append("出现原文没有的数字 %d 项（编造风险，逐个核对）：%s"
                     % (na, "，".join("%s×%d" % (k, v) for k, v in add)))
    if not lost and not add:
        notes.append("数字完全一致（%d 处）" % sum(numbers(o).values()))

    # 3 引注
    lost, add, nl, na = diff_counter(cites(o), cites(r))
    if lost:
        fails.append("引注标记丢失 %d 项：%s" % (nl, "，".join("%s×%d" % (k, v) for k, v in lost)))
    if add:
        warns.append("新增引注 %d 项（务必确认文献真实存在）：%s" % (na, "，".join(k for k, _ in add)))
    if not lost and not add and sum(cites(o).values()):
        notes.append("引注完全保留（%d 处）" % sum(cites(o).values()))
    if not sum(cites(o).values()) and oc > 2000:
        warns.append("原文通篇没有可识别的引注标记，社科论文需检查引用规范")

    # 4 直接引语
    lost, add, nl, na = diff_counter(quotes(o), quotes(r), limit=8)
    if lost:
        fails.append("直接引语被改动/删除 %d 处（他人原话与访谈材料不得改写）：%s"
                     % (nl, " ／ ".join(k[:40] for k, _ in lost)))
    elif sum(quotes(o).values()):
        notes.append("直接引语原样保留（%d 处）" % sum(quotes(o).values()))

    # 5 保护术语
    if a.protect and os.path.isfile(a.protect):
        terms = [t.strip() for t in S.load_text(a.protect).splitlines() if t.strip()]
        drop = [(t, o.count(t), r.count(t)) for t in terms if r.count(t) < o.count(t)]
        if drop:
            warns.append("保护术语出现次数下降：%s"
                         % "，".join("%s %d→%d" % (t, x, y) for t, x, y in drop[:12]))
        else:
            notes.append("保护术语全部保留（%d 个）" % len(terms))

    # 6 章节标题
    ho, hr = heads(o), heads(r)
    if ho and ho != hr:
        gone = [h for h in ho if h not in hr]
        if gone:
            warns.append("章节标题变动，缺失 %d 个：%s" % (len(gone), " ／ ".join(gone[:6])))

    # 7 效果复核
    so, fo, sto, bo = rescan(o)
    sr, fr, str_, br = rescan(r)
    drop_idx = so["index"] - sr["index"]

    print("# 保真与效果复核报告")
    print()
    print("原文：`%s`" % os.path.basename(a.original))
    print("改后：`%s`" % os.path.basename(a.revised))
    print()
    print("## 一、AI味指数变化")
    print()
    print("**%s（%s） → %s（%s），下降 %.1f 分**" % (so["index"], so["grade"], sr["index"], sr["grade"], drop_idx))
    print()
    print("| 层 | 改前 | 改后 | 变化 |")
    print("|---|---|---|---|")
    for L in ["L1", "L2", "L3", "L4", "L5", "L6"]:
        d = so["layers"][L] - sr["layers"][L]
        print("| %s %s | %s | %s | %s%.1f |" % (L, S.LAYER_NAMES[L], so["layers"][L], sr["layers"][L],
                                                "−" if d > 0 else "+", abs(d)))
    print()
    print("句长：均 %s→%s 字，离散度 CV %s→%s" % (sto.get("mean"), str_.get("mean"), sto.get("cv"), str_.get("cv")))
    if str_.get("cv", 1) < 0.38:
        print()
        print("> 句长仍然单调（CV<0.38），继续长短交错。")
    print()

    print("## 二、保真闸门")
    print()
    if fails:
        for x in fails:
            print("- ❌ **FAIL**：%s" % x)
    else:
        print("- ✅ 全部硬指标通过")
    print()
    if warns:
        print("### 需人工确认")
        for x in warns:
            print("- ⚠ %s" % x)
        print()
    if notes:
        print("### 核对明细")
        for x in notes:
            print("- %s" % x)
        print()

    left = [f for f in fr if f["weight"] >= 2.0]
    if left:
        print("## 三、改后仍残留的高危项（前 20）")
        print()
        for f in left[:20]:
            print("- `%s` %s｜%s → %s" % (f["sid"], f["label"], f["hit"], f["action"]))
        print()

    verdict = "FAIL" if fails else ("PASS-WITH-WARNINGS" if warns else "PASS")
    print("## 结论：**%s**" % verdict)
    if fails:
        print()
        print("修好上面 FAIL 项再交稿。不要用「大意保持一致」解释数字或引注的变动。")
    elif drop_idx < 10:
        print()
        print("指数下降不足 10 分，改写偏保守：优先处理 L4 论证层与 L6 立场层，那才是社科论文AI味的根源。")

    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({"verdict": verdict, "fails": fails, "warns": warns, "notes": notes,
                       "before": so, "after": sr, "residual": left[:40]}, f, ensure_ascii=False, indent=1)

    # 效果追踪：可视化报告 + 跨批次趋势（生成失败不阻断闸门主流程）
    if not a.no_effect:
        try:
            rev_dir = runtime.output_dir_for(a.revised, explicit=a.workspace)
            html_path = a.effect_html or os.path.join(rev_dir, "effect-report.html")
            trend_path = a.trend or os.path.join(
                runtime.state_dir(a.revised, explicit=a.workspace), "effect-trend.json")
            base_rec = make_record("原稿", so, sto, oc)
            cur_rec = make_record("", sr, str_, rc)
            records = update_trend(trend_path, base_rec, cur_rec,
                                   os.path.basename(a.revised))
            with open(html_path, "w", encoding="utf-8") as f:
                f.write(build_effect_html(
                    os.path.basename(a.revised), so, sr, sto, str_,
                    oc, rc, bo, br, verdict, records))
            print()
            print("效果追踪报告（浏览器打开）：%s" % html_path)
            print("趋势档案：%s" % trend_path)
        except Exception as e:
            print("（效果报告生成失败，不影响闸门结论：%s）" % e)

    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
