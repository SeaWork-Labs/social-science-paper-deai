#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wizard.py — 新手向导：不会命令行也能走完「扫描→改写→回填→验证→交付」全流程（零依赖）。

用法（只需记住这一条命令）：
    python wizard.py            # 进入菜单，跟着提示走
    python wizard.py 论文.docx  # 直接带上论文路径

向导只做两件事：帮你记住文件路径、帮你拼命令参数。
每一步实际执行的还是 scan/patch/verify/docx_out/cover_letter 五个脚本，
所以出错提示、产出文件与手动敲命令完全一致。
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable


def ask(prompt, default=""):
    """带默认值的输入：直接回车用默认值；输入 q 返回 None（取消）。"""
    tip = "（回车=%s）" % default if default else ""
    try:
        v = input("%s%s: " % (prompt, tip)).strip().strip('"').strip("'")
    except (EOFError, KeyboardInterrupt):
        print("\n（已取消输入）")
        return None
    if v.lower() == "q":
        return None
    return v or default


def run_step(title, args, next_hint):
    """执行一步子命令；结束后给「下一步」提示。"""
    print("\n" + "─" * 46)
    print("▶ " + title)
    print("  实际命令：%s" % " ".join(os.path.basename(a) if i == 1 else a for i, a in enumerate(args)))
    print("─" * 46 + "\n")
    try:
        subprocess.run(args)
    except FileNotFoundError as e:
        print("❌ 无法启动脚本：%s（脚本目录不完整，请重新安装本技能）" % e)
        return
    print("\n💡 下一步：%s" % next_hint)


def main():
    paper = sys.argv[1] if len(sys.argv) > 1 else ""
    revised = ""
    edits = ""

    print("=" * 46)
    print("  社科论文去AI味 · 新手向导")
    print("  （不知道做什么就按 1；随时输入 q 取消当前输入）")
    print("=" * 46)

    while True:
        deai = os.path.join(os.path.dirname(os.path.abspath(paper)) or ".", ".deai") if paper else ""
        print()
        print("当前论文：%s" % (paper or "（未设置）"))
        print("-" * 46)
        print(" 1. 扫描诊断      ★第一步：生成 report.html 诊断报告")
        print(" 2. 回填改写结果  （AI 按 report.md 改完、生成 edits.json 后用）")
        print(" 3. 保真验证      （改写后必须过闸门，防止数字/引注被改坏）")
        print(" 4. 转 Word 文档  （revised.md → revised.docx）")
        print(" 5. 投稿冲刺包    （投稿信 + AIGC 声明 + 投稿前清单）")
        print(" 6. 更换/设置论文文件")
        print(" 0. 退出")
        c = ask("请选择", "1")
        if c is None:
            continue

        if c == "0":
            print("再见！产出文件都在论文所在目录的 .deai 文件夹及同级位置。")
            return

        elif c == "6":
            v = ask("论文文件路径（可从文件管理器拖进来）")
            if v:
                if not os.path.isfile(v):
                    print("❌ 找不到这个文件，请检查路径（或换个方式：把文件拖进本窗口）")
                else:
                    paper = v
                    revised = ""
                    edits = ""
                    print("✅ 已设置：%s" % paper)

        elif c == "1":
            if not paper:
                v = ask("论文文件路径（支持 docx / md / txt，可拖进本窗口）")
                if not v:
                    continue
                paper = v
            run_step("扫描诊断（约几秒）",
                     [PY, os.path.join(HERE, "scan.py"), paper, "--flagged", "--top", "45"],
                     "打开 论文目录/.deai/report.html 看诊断报告；"
                     "然后把 report.md 发给 AI，说「按这份报告改写论文」，"
                     "AI 会产出 edits.json——拿到后再回来选 2")

        elif c == "2":
            if not paper:
                print("❌ 请先按 6 设置论文（或按 1 从扫描开始）")
                continue
            d = os.path.dirname(os.path.abspath(paper))
            edits = ask("edits.json 路径", edits or os.path.join(d, "edits.json"))
            if not edits:
                continue
            revised = ask("输出修订稿路径", revised or os.path.join(d, "revised.md"))
            if not revised:
                continue
            run_step("回填改写（精准替换被点名的句子）",
                     [PY, os.path.join(HERE, "patch.py"),
                      "--index", os.path.join(d, ".deai", "index.json"),
                      "--edits", edits, "--out", revised],
                     "浏览器打开 revisions.html 逐句核对改动；没问题就回来选 3 过闸门")

        elif c == "3":
            if not (paper and revised):
                print("❌ 请先完成 1（扫描）和 2（回填），或按 6 设置论文")
                continue
            d = os.path.dirname(os.path.abspath(paper))
            run_step("保真验证（数字/引注/直接引语改坏会判 FAIL）",
                     [PY, os.path.join(HERE, "verify.py"),
                      "--original", os.path.join(d, ".deai", "source.txt"),
                      "--revised", revised],
                     "结论为 PASS 才能交稿；FAIL 就把问题句重改，再回 2 重填、3 重验")

        elif c == "4":
            if not revised:
                revised = ask("要转换的 md/txt 文件路径", "")
                if not revised:
                    continue
            run_step("转 Word 文档",
                     [PY, os.path.join(HERE, "docx_out.py"), revised],
                     "用 Word/WPS 打开 docx，按目标刊物要求套字体字号；要投稿再回来选 5")

        elif c == "5":
            if not revised:
                revised = ask("修订稿路径", "")
                if not revised:
                    continue
            run_step("生成投稿冲刺包",
                     [PY, os.path.join(HERE, "cover_letter.py"), revised],
                     "填好投稿信/AIGC声明里的[占位]项，对照24h清单逐项勾选")

        else:
            print("没听懂「%s」——请输入菜单里的数字（0-6）。" % c)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n（已退出向导。进度都在 .deai 目录里，下次可接着来。）")
