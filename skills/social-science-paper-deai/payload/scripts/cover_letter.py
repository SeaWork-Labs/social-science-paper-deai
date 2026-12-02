#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""投稿冲刺包生成器（零第三方依赖）。

从修订稿（md / docx / txt）抽取题名、摘要、关键词，生成一份可直接填写的
「投稿冲刺包」markdown：投稿信模板 + AIGC 使用声明 + 作者简介/基金声明 + 投稿前 24h 清单。

用法：
    python cover_letter.py revised.md -o submission-pack.md
    python cover_letter.py revised.docx          # 默认输出同目录 submission-pack.md

设计原则：只抽「机器能可靠抽的」，作者专属信息一律留 [占位] 由作者填，
绝不替作者编造单位/邮箱/基金项目等事实。
"""
import argparse
import os
import re
import sys
import zipfile
import xml.etree.ElementTree as ET

# 友好错误提示共用模块（与本脚本同目录）
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from errs import CnParser, check_input, die_locked  # noqa: E402


def load_text(path):
    if path.lower().endswith(".docx"):
        return _extract_docx(path)
    with open(path, encoding="utf-8", errors="ignore") as f:
        return f.read()


def _extract_docx(path):
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8")
    root = ET.fromstring(xml)
    parts = []
    for p in root.iter(ns + "p"):
        txt = "".join(t.text or "" for t in p.iter(ns + "t"))
        if txt.strip():
            parts.append(txt)
    return "\n".join(parts)


def _first(pattern, text):
    m = re.search(pattern, text, re.I | re.M)
    return m.group(1).strip() if m else ""


TEMPLATE = """# 投稿冲刺包 · 《__TITLE__》

> 本包由「社科论文去AI味」skill 自动抽取草稿生成。方括号 `[...]` 处需作者按目标刊物与实际情况填写。
> 一切以目标刊物《投稿须知》为准；本包不替代编辑部要求。

## 一、投稿信（Cover Letter，发给责任编辑）

尊敬的《[刊物名称]》编辑部：

贵刊[近一年相关文章线索，如「2025 年第 3 期《……》」]与本研究的主题高度契合，现将拙文投稿贵刊审正。

本文《__TITLE__》以 [研究对象 / 核心问题] 为切入点，采用 [研究方法]，主要发现包括：[一句话概括最大学术贡献 / 创新点]。研究结论对 [某领域 / 政策 / 实践] 具有 [具体] 参考意义。

兹声明：本文系原创，未一稿多投，无抄袭与数据造假，全体作者已阅并同意署名顺序，无利益冲突。如蒙采用，谨致谢忱。

此致
敬礼

作者：[姓名]　单位：[单位]　邮箱：[邮箱]
[日期]

---

## 二、AIGC 使用声明（按刊社政策如实填写 / 取舍）

> 模板（据实选用；不确定时咨询刊物，或留空由编辑部处理）：
- 本研究在 [文献检索 / 文字润色 / 图表初排] 环节使用了 AI 辅助工具（[工具名称，如 WorkBuddy / ChatGPT]）。所有学术观点、数据、引证均由作者独立确认与负责，AI 未生成研究结论与核心论证。
- 或：本研究未使用生成式人工智能工具辅助写作。

---

## 三、作者简介 / 基金声明（按刊社格式填）

- 作者简介：[姓名]（[出生年]—），[性别]，[民族]，[籍贯]人，[单位][职称 / 攻读学位]，研究方向：[方向]。Email：[邮箱]。
- 基金项目：[项目类别]（项目编号：[编号]）。　※双盲刊请按刊社要求移至标题页或删除。

---

## 四、投稿前 24 小时自检清单

- [ ] 题名 ≤25 字且含「对象 + 问题 + 视角 / 方法」
- [ ] 摘要 ≤300 字，含「方法—问题—贡献」句
- [ ] 关键词 3–8 个，与题名 / 摘要呼应
- [ ] 英文题目 + 摘要 + 关键词（该刊要求时）已补且与中文对应
- [ ] 参考文献：每条有 [类型标识] + 出版年；正文 [n] 与文献表一一对应；无自媒体来源；无重复文献；期刊条目含卷期页码
- [ ] 图表均有编号与题名，正文已引用并解读
- [ ] 政治 / 思政表述已核最新权威版本（一票否决项）
- [ ] 文献逐条真实可检索，[N] 条待作者复核（见核查结果）
- [ ] 查重率自查达标（核心刊常 ≤10–15%）
- [ ] AIGC 使用声明已据实填写
- [ ] 双盲刊：基金 / 致谢 / 文件属性已匿名化
- [ ] 投稿信已写，含原创 / 未一稿多投 / 无利益冲突声明
- [ ] 按目标刊《投稿须知》套好字体、字号、行距、注释体例

---

附：本文摘要与关键词（已抽取，供核对）
> 摘要：__ABSTRACT__
> 关键词：__KEYWORDS__
"""


def main():
    ap = CnParser(description="生成投稿冲刺包（投稿信 / AIGC 声明 / 清单）")
    ap.add_argument("input", help="修订稿 md / docx / txt")
    ap.add_argument("-o", "--out", default=None, help="输出路径，默认 <输入目录>/submission-pack.md")
    a = ap.parse_args()

    check_input(a.input, exts=(".md", ".txt", ".docx"), what="修订稿")

    text = load_text(a.input)
    title = _first(r"^#\s+(.+)$", text) or _first(r"^\s*标题[:：]\s*(.+)$", text) or "（请填写论文题名）"
    abstract = _first(r"(?:摘要|内容提要)\s*[:：]?\s*\n([\s\S]{0,600}?)(?:\n#|\n关键词|$)", text)
    if not abstract:
        abstract = _first(r"(?:摘要|内容提要)\s*[:：]\s*(.+)", text)
    keywords = _first(r"关键词\s*[:：]\s*(.+)", text)

    if a.out:
        # 与 scan.py 保持一致：-o 既可接受目录（写入 submission-pack.md），也可接受具体文件路径
        _is_dir = os.path.isdir(a.out) or a.out.endswith(os.sep) or os.path.splitext(a.out)[1] == ""
        out = os.path.join(a.out, "submission-pack.md") if _is_dir else a.out
    else:
        out = os.path.join(os.path.dirname(os.path.abspath(a.input)) or ".", "submission-pack.md")
    tpl = (TEMPLATE
           .replace("__TITLE__", title)
           .replace("__ABSTRACT__", abstract or "（请粘贴或填写摘要）")
           .replace("__KEYWORDS__", keywords if keywords else "（请填写关键词）"))
    try:
        with open(out, "w", encoding="utf-8") as f:
            f.write(tpl)
    except PermissionError as e:
        die_locked(e, out)
    print("已生成投稿冲刺包：%s" % out)


if __name__ == "__main__":
    main()
