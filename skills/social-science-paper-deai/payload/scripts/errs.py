#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
errs.py — 友好错误提示共用小工具（零依赖）

设计目标：新手遇到「找不到文件 / 格式不对 / JSON 写错」时，
不用翻文档就知道原因和怎么办。
所有脚本 import 本模块时，本模块所在目录已在 sys.path（脚本运行目录即 scripts/）。
"""

import argparse
import os
import sys

PATH_CAUSES = (
    "路径写错了，或文件被移动 / 改名 / 删除",
    "路径里有空格或中文时，没有用英文双引号包住",
    "用的是相对路径，但当前目录不是文件所在的目录",
    "文件在 U 盘 / 网盘 / 微信里，还没有保存到本机磁盘",
)
PATH_FIXES = (
    "把文件从文件管理器直接拖进终端窗口，会自动填入完整路径",
    "或改用绝对路径，例如 \"C:\\论文\\初稿.docx\"（整条路径用英文双引号包住）",
    "确认文件真的存在：在文件管理器里找到它，右键看「属性」",
)


def die(msg, causes=(), fixes=()):
    """大白话报错并退出：出了什么事 → 可能原因 → 怎么解决。"""
    print()
    print("❌ " + msg)
    if causes:
        print("  可能原因：")
        for c in causes:
            print("   · " + c)
    if fixes:
        print("  怎么解决：")
        for f in fixes:
            print("   → " + f)
    sys.exit(1)


def check_input(path, exts=None, what="文件"):
    """入口文件三查：存在？是文件不是文件夹？格式支持？"""
    if not os.path.exists(path):
        die("找不到%s：%s" % (what, path), PATH_CAUSES, PATH_FIXES)
    if os.path.isdir(path):
        die("这里要的是具体文件，你给的是文件夹：%s" % path,
            ("命令需要指到具体文件，比如「初稿.docx」这一层",),
            ("打开文件夹，选中里面的具体文件；例如 D:\\论文\\ 文件夹应写成 D:\\论文\\初稿.docx",))
    if exts:
        ext = os.path.splitext(path)[1].lower()
        if ext not in exts:
            die("暂不支持的文件格式：%s（本工具只支持 %s）" % (ext or "（无扩展名）", " / ".join(exts)),
                ("PDF：请先在阅读器里另存 / 导出为 docx",
                 ".doc 老格式：请在 Word / WPS 里「另存为 .docx」",
                 "扫描图片件：需先用 OCR 识别成文字，再存成 docx / txt",
                 "caj / nh 等知网专有格式：请下载 PDF 版再转 docx"),
                ("md / txt / docx 三种格式任选其一",))


def die_json(e, path, what="JSON 文件"):
    """json.JSONDecodeError 的友好包装。"""
    die("%s 不是合法 JSON：%s（第 %d 行第 %d 列附近）" % (what, e.msg, e.lineno, e.colno),
        ("用了中文引号「」或“”，JSON 只认英文引号 \"",
         "多了或少了逗号 / 大括号（尤其最后一个条目后面多了逗号）",
         "在 JSON 里写了注释（// 或 #），JSON 不支持注释",
         "文件不是 UTF-8 编码保存的（用记事本/VSCode 另存为 UTF-8）"),
        ("把 JSON 内容粘到在线 JSON 校验器（搜「json lint」）定位报错行",
         "中文引号批量替换为英文引号后重试"))


def die_locked(e, path):
    """写文件时 PermissionError 的友好包装（Windows 最常见：文件正被 Word/WPS 打开）。"""
    die("无法写入文件：%s（%s）" % (path, e), ("文件正被 Word / WPS / 其他程序打开占用（Windows 最常见）",
                                              "目标文件夹只读，或没有写入权限",
                                              "杀毒软件 / 同步盘（如某盘、某云）正在锁定文件"),
        ("关闭正在打开这个文件的 Word / WPS 窗口，再重试",
         "或换个文件名输出（加 -o 参数指定新路径）"))


class CnParser(argparse.ArgumentParser):
    """参数写错时，用中文大白话提示，而不是甩一段英文 usage。"""

    def error(self, message):
        print()
        print("❌ 命令参数写错了：%s" % message)
        print("  怎么解决：对照下面的用法检查（尖括号 <> 是必填，方括号 [] 是可选）")
        print()
        self.print_help()
        sys.exit(1)
