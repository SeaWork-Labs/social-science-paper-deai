#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
runtime.py — 跨平台运行时路径适配（零第三方依赖）

统一解决两件事：
1. 可写工作目录：本地默认跟随输入文件，保持旧行为；扣子 / 云端等沙箱可通过
   --workspace 参数或环境变量 DEAI_WORKSPACE 显式指向可写工作目录。
2. 随包资源定位：scan_rules.json 等在脚本目录、当前目录、工作目录之间回退查找，
   防止云端把脚本与资源文件分离导致找不到规则。

约定：不设置 workspace 时，所有路径与本地版完全一致，向后兼容。
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_ENV = "DEAI_WORKSPACE"
STATE_DIRNAME = ".deai"

if HERE not in sys.path:
    sys.path.insert(0, HERE)


def workspace(explicit=None):
    """解析可写工作目录；未配置时返回 None（调用方维持「跟随输入文件」的默认）。"""
    ws = explicit if explicit is not None else os.environ.get(WORKSPACE_ENV)
    if ws:
        ws = str(ws).strip()
        return os.path.abspath(os.path.expanduser(ws)) if ws else None
    return None


def state_dir(input_path, explicit=None):
    """解析 .deai 状态目录。

    有工作目录 → <workspace>/.deai；否则维持 <输入文件同目录>/.deai。
    """
    ws = workspace(explicit)
    if ws:
        return os.path.join(ws, STATE_DIRNAME)
    return os.path.join(os.path.dirname(os.path.abspath(input_path)) or ".", STATE_DIRNAME)


def output_dir_for(anchor_file, explicit=None, dirname=None):
    """产物落点目录：有工作目录用工作目录，否则跟随锚点文件（如修订稿）同目录。"""
    ws = workspace(explicit)
    if ws:
        base = ws
    else:
        base = os.path.dirname(os.path.abspath(anchor_file)) or "."
    return os.path.join(base, dirname) if dirname else base


def find_resource(filename):
    """随包资源多路径回退查找：脚本目录 → 当前目录 → 工作目录。找不到返回 None。"""
    candidates = [
        os.path.join(HERE, filename),
        os.path.join(os.getcwd(), filename),
    ]
    ws = workspace()
    if ws:
        candidates.append(os.path.join(ws, filename))
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return None


def ensure_dir(path):
    """创建目录（含中间层）并返回路径。"""
    os.makedirs(path, exist_ok=True)
    return path


def is_writable(path):
    """目录可写性探测：写一个临时文件再删除。"""
    ensure_dir(path)
    probe = os.path.join(path, ".write-probe.tmp")
    with open(probe, "w") as f:
        f.write("")
    try:
        os.remove(probe)
    except OSError:
        pass
    return True
