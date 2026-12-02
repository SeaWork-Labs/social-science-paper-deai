#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
docx_out.py — 把改写后的 .md/.txt 包装成 .docx（零依赖，仅标准库）

为什么需要它：改写闭环产出的是 revised.md，而绝大多数社科作者在 Word/WPS 里工作。
本脚本把 md 转成最简合法 docx（标题分级、正文首行缩进2字符、行内加粗），作者打开即可继续排版。

用法：
    python docx_out.py revised.md              # 产出 revised.docx（同目录）
    python docx_out.py revised.md -o 定稿.docx

边界（如实告知）：
- 只做「文字与基本层级」的搬运，不还原期刊模板（字号字体行距请按目标刊物要求在 Word 里套样式）。
- Markdown 表格行以制表符分隔保留为普通段落；建议作者在 Word 里重设为规范三线表。
- 图片/脚注/批注不支持。
"""

import argparse
import os
import re
import sys
import zipfile

# 友好错误提示共用模块（与本脚本同目录）
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from errs import CnParser, check_input, die, die_locked  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '</Types>'
)

RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
    '</Relationships>'
)


def esc(t):
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def runs(text, bold_all=False, sz=21):
    """把行内 **加粗** 切成多个 run。"""
    parts = []
    for seg in re.split(r"(\*\*[^*\n]{1,60}\*\*)", text):
        if not seg:
            continue
        b = bold_all or (seg.startswith("**") and seg.endswith("**"))
        t = seg.strip("*") if b and seg.startswith("**") else seg
        parts.append(
            '<w:r><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="宋体"/>'
            '%s<w:sz w:val="%d"/><w:szCs w:val="%d"/></w:rPr><w:t xml:space="preserve">%s</w:t></w:r>'
            % ("<w:b/>" if b else "", sz, sz, esc(t))
        )
    return "".join(parts) or (
        '<w:r><w:rPr><w:sz w:val="%d"/></w:rPr><w:t xml:space="preserve"> </w:t></w:r>' % sz
    )


def para(text, *, kind="body"):
    """kind: body / h1 / h2 / h3 / h4+ / table"""
    if kind == "body":
        ppr = ('<w:pPr><w:ind w:firstLineChars="200" w:firstLine="420"/>'
               '<w:jc w:val="both"/><w:lineRule w:val="auto" w:line="360"/></w:pPr>')
        return "<w:p>%s%s</w:p>" % (ppr, runs(text))
    if kind == "table":
        ppr = ('<w:pPr><w:jc w:val="center"/>'
               '<w:rPr><w:rFonts w:eastAsia="宋体"/></w:rPr></w:pPr>')
        cells = [c.strip() for c in text.strip("|").split("|")]
        return "<w:p>%s%s</w:p>" % (ppr, runs("　".join(cells), sz=18))
    conf = {"h1": (32, "center", "0"), "h2": (28, "left", "0"),
            "h3": (24, "left", "1"), "h4": (21, "left", "1")}.get(kind, (21, "left", "1"))
    sz, jc, outline = conf
    ppr = ('<w:pPr><w:outlineLvl w:val="%s"/><w:jc w:val="%s"/>'
           '<w:spacing w:before="240" w:after="120"/>'
           '<w:rPr><w:b/><w:sz w:val="%d"/></w:rPr></w:pPr>' % (outline, jc, sz))
    return "<w:p>%s%s</w:p>" % (ppr, runs(text, bold_all=True, sz=sz))


def classify(line):
    m = re.match(r"^(#{1,6})\s*(.+)$", line)
    if m:
        lvl = min(len(m.group(1)), 4)
        return "h%d" % lvl, m.group(2).strip()
    # 中文式标题：一、 二、 / 1.1 / 第一章 —— 短行且以编号开头
    if re.match(r"^(第[一二三四五六七八九十百]+[章节部分][^\n]{0,30})$", line):
        return "h1", line
    if re.match(r"^[一二三四五六七八九十]+、\S{1,28}$", line):
        return "h2", line
    if re.match(r"^\d+(\.\d+){0,2}[、.．\s]\S{1,30}$", line) and len(line) <= 32:
        return "h3", line
    if line.startswith("|"):
        return "table", line
    return "body", line


def md_to_docx_xml(md_text):
    paras = []
    lines = md_text.splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        if not ln or ln.startswith("```") or re.match(r"^[-*+]{3,}$", ln):
            i += 1
            continue
        kind, text = classify(ln)
        if kind == "table" and re.match(r"^\|[\s:\-|]+\|$", ln):  # 表格分隔行
            i += 1
            continue
        paras.append(para(text, kind=kind))
        i += 1
    body = "".join(paras)
    sect = ('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="1440" w:right="1800" w:bottom="1440" w:left="1800" '
            'w:header="851" w:footer="992" w:gutter="0"/></w:sectPr>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document %s><w:body>%s%s</w:body></w:document>' % (W, body, sect))


def main():
    ap = CnParser(description="md/txt → 最简 docx（标准库实现）")
    ap.add_argument("input")
    ap.add_argument("-o", "--output", default=None, help="输出路径，默认同名 .docx")
    a = ap.parse_args()
    check_input(a.input, exts=(".md", ".txt"), what="要转换的 md/txt 文件")
    for enc in ("utf-8", "utf-8-sig", "gbk", "gb18030"):
        try:
            with open(a.input, "r", encoding=enc) as f:
                text = f.read()
            break
        except (UnicodeDecodeError, LookupError):
            continue
    else:
        die("无法识别文件编码（试过 UTF-8 / GBK / GB18030 都失败）",
            ("文件可能是 Word 专有格式（.doc/.docx）或其他二进制格式，不是纯文本",
             "文件损坏"),
            ("docx 请先用本工具支持的 md/txt；WPS 里可「另存为 .txt（UTF-8）」",
             "用记事本打开文件，「另存为」时编码选 UTF-8"))
    out = a.output or os.path.splitext(a.input)[0] + ".docx"
    try:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", CONTENT_TYPES)
            z.writestr("_rels/.rels", RELS)
            z.writestr("word/document.xml", md_to_docx_xml(text))
    except PermissionError as e:
        die_locked(e, out)
    print("已产出：%s（%d 段）" % (os.path.abspath(out), text.count("\n\n") + 1))


if __name__ == "__main__":
    main()
