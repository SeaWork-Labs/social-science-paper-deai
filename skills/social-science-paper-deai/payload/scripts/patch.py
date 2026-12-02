#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
patch.py — 按句/段 ID 精准回填改写结果（零依赖）

为什么需要它：长论文让模型"输出全文"既烧 token 又会顺手改坏没让它改的地方。
本脚本让模型只输出被点名句子的新版本，其余字符按偏移原样保留，做到"零附带修改"。

用法：
    python patch.py --index .deai/index.json --edits edits.json --out revised.md
    python patch.py --index .deai/index.json --edits edits.json --dry-run

edits.json 格式（值为空字符串＝删除该句；推荐用对象形式附改写原因，会显示在网页对照表里）：
    {
      "P12S3": {"text": "改写后的句子。", "reason": "L1空转：删「至关重要」，补文献锚点"},
      "P18S1": "",
      "P7":    "整段替换时用段落ID。"
    }
"""

import argparse
import json
import os
import re
import sys

# 友好错误提示共用模块（与本脚本同目录）
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from errs import CnParser, check_input, die, die_json, die_locked  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def hesc(t):
    return (str(t).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def build_revisions_html(rows, out_name):
    """rows: [(sid, old, new, reason)] → 自包含网页对照表"""
    trs = []
    for sid, old, new, reason in rows:
        style = ' class="del"' if not str(new).strip() else ""
        new_html = hesc(new) if str(new).strip() else "<i>（删除该句）</i>"
        reason_html = hesc(reason) if reason else "<span class='dim'>—</span>"
        trs.append(
            "<tr%s><td class='sid'>%s</td><td class='old'>%s</td>"
            "<td class='new'>%s</td><td class='why'>%s</td></tr>"
            % (style, hesc(sid), hesc(old), new_html, reason_html))
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>修订对照表</title><style>
body{font-family:"Microsoft YaHei","PingFang SC",sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;color:#1f2937;background:#f8fafc}
h1{font-size:20px} p{color:#6b7280;font-size:13px}
table{border-collapse:collapse;width:100%%;background:#fff;font-size:14px}
th,td{border:1px solid #e5e7eb;padding:8px 10px;vertical-align:top;text-align:left}
th{background:#f1f5f9;font-size:13px}
td.sid{white-space:nowrap;font-family:Consolas,monospace;color:#7c3aed;font-size:12px}
td.old{color:#9ca3af} td.new{color:#166534} td.why{color:#b45309;font-size:13px}
tr.del td{background:#fef2f2} .dim{color:#d1d5db}
</style></head><body>
<h1>修订对照表 · %s</h1>
<p>共 %d 处修改。左：原文（灰）；中：改后（绿）；右：为什么这样改。删除的句子以红底标出。数字、引注、直接引语已经保真闸门校验。</p>
<table><tr><th>句ID</th><th>原文</th><th>改后</th><th>为什么改</th></tr>%s</table>
</body></html>""" % (hesc(out_name), len(rows), "".join(trs))


def main():
    ap = CnParser(description="按 ID 精准回填改写结果")
    ap.add_argument("--index", required=True, help="scan.py 产出的 index.json")
    ap.add_argument("--edits", required=True, help="改写结果 JSON")
    ap.add_argument("--out", default=None, help="输出文件；--dry-run 时可省略")
    ap.add_argument("--source", default=None, help="原文快照，默认取 index.json 同目录 source.txt")
    ap.add_argument("--dry-run", action="store_true", help="只校验不落盘")
    ap.add_argument("--indent", action="store_true",
                    help="正文段首加两个全角空格（中文论文首行缩进；转 docx 时建议改用 Word 样式缩进）")
    a = ap.parse_args()

    try:
        with open(a.index, "r", encoding="utf-8") as f:
            index = json.load(f)
    except FileNotFoundError:
        die("找不到 index.json：%s" % a.index,
            ("还没跑过 scan.py（第一步扫描），或 .deai 诊断目录被删除 / 挪动",
             "--index 参数的路径写错了"),
            ("先运行 scan.py 完成扫描，再回来回填",
             "index.json 在论文同目录的 .deai 文件夹里"))
    except json.JSONDecodeError as e:
        die_json(e, a.index, "index.json")
    try:
        with open(a.edits, "r", encoding="utf-8") as f:
            edits = json.load(f)
    except FileNotFoundError:
        die("找不到 edits.json：%s" % a.edits,
            ("改写结果文件还没生成（它由 AI 按诊断报告产出，不是手写的）",
             "--edits 参数的路径写错了"),
            ("让 AI 按 report.md 工单完成改写并生成 edits.json，再执行本步",))
    except json.JSONDecodeError as e:
        die_json(e, a.edits, "edits.json")
    if not isinstance(edits, dict):
        sys.exit('edits.json 必须是 {"句ID": "新文本"} 或 {"句ID": {"text":…, "reason":…}} 形式的对象')
    # 兼容两种值：字符串 / {text, reason}
    reasons, norm = {}, {}
    for sid, v in edits.items():
        if isinstance(v, dict):
            norm[sid] = v.get("text", "")
            reasons[sid] = str(v.get("reason", ""))
        else:
            norm[sid] = v
            reasons[sid] = ""
    edits = norm

    src_path = a.source or os.path.join(os.path.dirname(os.path.abspath(a.index)), "source.txt")
    if not os.path.isfile(src_path):
        die("找不到原文快照 %s" % src_path,
            (".deai 目录不完整：source.txt 是 scan.py 生成的原文备份，被删掉或挪走了"),
            ("重新运行 scan.py（会重建整个 .deai 目录），再执行回填",))
    with open(src_path, "r", encoding="utf-8", newline="") as f:
        text = f.read()

    spans = {}
    for b in index["blocks"]:
        spans[b["id"]] = (b["start"], b["end"], b["text"], "block")
        for s in b["sents"]:
            spans[s["id"]] = (s["start"], s["end"], s["text"], "sent")

    ops, unknown, noop = [], [], []
    for sid, new in edits.items():
        if sid == "DOC":
            continue
        if sid not in spans:
            unknown.append(sid)
            continue
        st, en, old, kind = spans[sid]
        if text[st:en] != old:
            sys.exit("偏移校验失败：%s 的原文与 index 不一致，说明源文件已被改动。请重跑 scan.py。\n"
                     "（提示：向导 wizard.py 选 1 重新扫描，或用 --source 指向改动后的新原文）" % sid)
        if new is None:
            continue
        new = str(new)
        if new.strip() == old.strip():
            noop.append(sid)
            continue
        ops.append((st, en, old, new, sid, kind))

    # 段落级替换与其内部句级替换冲突时，段落优先，丢弃被覆盖的句级操作
    blocks_taken = [(st, en) for st, en, _, _, _, k in ops if k == "block"]
    filtered = []
    dropped = []
    for st, en, old, new, sid, kind in ops:
        if kind == "sent" and any(bs <= st and en <= be for bs, be in blocks_taken):
            dropped.append(sid)
            continue
        filtered.append((st, en, old, new, sid, kind))

    filtered.sort(key=lambda x: -x[0])
    for i in range(len(filtered) - 1):
        if filtered[i][0] < filtered[i + 1][1]:
            sys.exit("区间重叠：%s 与 %s 冲突，请检查 edits.json" % (filtered[i][4], filtered[i + 1][4]))

    out = text
    deleted = 0
    for st, en, old, new, sid, kind in filtered:
        if new.strip() == "":
            deleted += 1
            out = out[:st] + out[en:]
        else:
            out = out[:st] + new + out[en:]
    # 删句后可能留下多余空格 / 连续空行
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\n{3,}", "\n\n", out)

    if a.indent:
        lines = out.split("\n")
        for i, ln in enumerate(lines):
            s = ln.strip()
            if (s and not s.startswith(("#", "|", "!", "-", "*", ">", "表", "图"))
                    and re.search(r"[。！？；：]$", s)):
                lines[i] = "\u3000\u3000" + s
        out = "\n".join(lines)

    print("待改 %d ｜ 生效 %d ｜ 删除 %d ｜ 与原文相同已跳过 %d" % (len(edits), len(filtered), deleted, len(noop)))
    if unknown:
        print("⚠ 未知 ID（已忽略）：%s" % ", ".join(unknown[:12]))
    if dropped:
        print("ℹ 被段落级替换覆盖的句级改写：%s" % ", ".join(dropped[:12]))
    print("字数：%d → %d（%+d）" % (
        len(re.sub(r"\s", "", text)), len(re.sub(r"\s", "", out)),
        len(re.sub(r"\s", "", out)) - len(re.sub(r"\s", "", text))))

    if a.dry_run:
        print("dry-run：未写文件")
        return
    if not a.out:
        sys.exit("需要 --out 指定输出文件（例如 --out revised.md）")
    try:
        with open(a.out, "w", encoding="utf-8", newline="") as f:
            f.write(out)
    except PermissionError as e:
        die_locked(e, a.out)
    print("已写出：%s" % os.path.abspath(a.out))
    # 网页版修订对照表（给作者浏览器打开看，零 token 成本）
    try:
        rows = [(sid, old, new, reasons.get(sid, ""))
                for st, en, old, new, sid, kind in filtered]
        rev_path = os.path.join(os.path.dirname(os.path.abspath(a.out)) or ".", "revisions.html")
        with open(rev_path, "w", encoding="utf-8") as f:
            f.write(build_revisions_html(rows, os.path.basename(a.out)))
        print("修订对照表（浏览器打开）：%s" % rev_path)
    except Exception as e:
        print("（对照表生成失败，不影响修订稿：%s）" % e)
    print("下一步：python verify.py --original %s --revised %s" % (src_path, a.out))


if __name__ == "__main__":
    main()
