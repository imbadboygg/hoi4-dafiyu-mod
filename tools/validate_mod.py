#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
大肥鱼（dfy）钢铁雄心4 mod 静态检查器
=====================================
只依赖 Python 标准库，中文输出。不修改任何被检查的文件，也不启动游戏。

检查内容
--------
 1. 脚本括号 / 引号平衡（.txt / .gfx / .gui）
 2. 真正的重复定义（按各数据库自身的定义位置判定，不把
    NOT / OR / ai_will_do / set_variable 这类可重复的脚本关键字误判为定义）
     - scripted_effects / scripted_triggers / dynamic_modifiers 的顶层定义
     - characters 的角色 token、ideas 的 idea token、decisions 的决策 token
     - country_leader trait、scripted_gui 名、事件 id
 3. 本地化文件 BOM 与重复 key
 4. GFX 纹理路径与资源缺失、资源定义了却未被引用
 5. DDS 头部尺寸与实际压缩数据长度是否一致
 6. 事件（country_event / news_event）定义与引用是否闭合（支持同一行内联写法）
 7. 需要预先定义的 DFY_ 引用是否闭合
    （自动跳过旗帜 flag、变量 variable、$参数$ 等本来就不需要定义的用法）
 8. descriptor 不得包含 replace_path；mod 不得覆盖原版同名文件
 9. 依据本机 HOI4 documentation 做"机制名疑似拼写错误"近似检查
10. 角色 / 顾问 / 科学家针对性规则
    - generate_character 的 token_base 命名与冲突
    - activate_advisor 是否误用角色 token（应为 advisor 的 idea_token）
    - promote_character 目标是否存在
      （CHARACTER 作用域写法 `var:X = { promote_character = yes }` 不报警，符合文档 :5165-5170）
    - character 字段使用 var: 变量时给出"待实测"提示
      （文档仅对 add_scientist_role / remove_scientist_role 明确声明支持变量）
    - has_dlc 名称是否合法（名称来自各 .dlc 文件，而非仅 dlc_info）
    - scripted_gui 的按钮 / 窗口名是否能在 .gui 里找到对应控件

用法
----
    python tools/validate_mod.py
    python tools/validate_mod.py --mod ./dfy
    python tools/validate_mod.py --game "../SteamLibrary/steamapps/common/Hearts of Iron IV"

未找到游戏时仍检查模组自身，跳过需要原版文件的比对。
退出码：存在错误返回 1，否则返回 0。
"""

import argparse
import os
import re
import struct
import sys
from collections import defaultdict, OrderedDict
from pathlib import Path

# ---------------------------------------------------------------------------
# 正则与常量
# ---------------------------------------------------------------------------

BLOCK_TOKEN_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_.\-]*)\s*=\s*\{")
KV_TOKEN_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_.\-]*)\s*=\s*([^\s{}]+)")
EVENT_TOKEN_RE = re.compile(
    r'#[^\n]*|"(?:\\.|[^"\\\n])*"'
    r"|(?<![\w.:-])(?:country_event|news_event|state_event)\s*=\s*(?:(?:#[^\n]*\r?\n|\s)*)(?P<event_open>\{)"
    r'|(?<![\w.:-])id\s*=\s*(?P<quote>"?)(?P<event_id>[A-Za-z_]\w*\.\d+)(?P=quote)(?=[\s{}#]|$)'
    r"|(?P<brace>[{}])"
)
GFX_NAME_RE = re.compile(r'name\s*=\s*"([^"]+)"')
# 先跳过注释和独立字符串，保留赋值右侧的真实名称。通用脚本解析器会遮蔽引号内的内容。
GUI_NAME_RE = re.compile(r'#[^\n]*|"(?:\\.|[^"\\])*"|\b(name|window_name)\s*=\s*("[^"]*"|[\w.-]+)')
TEXTURE_RE = re.compile(r'texturefile\s*=\s*"([^"]+)"')
STRING_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')
DFY_REF_RE = re.compile(r"\b(DFY_[A-Za-z0-9_]+)\b")
EVENT_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\.\d+$")
VAR_SYNTAX_RE = re.compile(r"(?:temp_)?var:\s*[A-Za-z0-9_.]+")
PARAM_RE = re.compile(r"\$[A-Za-z0-9_]*\$")

SCRIPT_EXT = (".txt", ".gfx", ".gui")

# 这些关键字后面的名字是旗帜 flag / 变量 variable，
# 本来就不需要预先定义，收集 DFY_ 引用时要整行跳过。
FLAG_VAR_KEYS = (
    "set_country_flag", "has_country_flag", "clr_country_flag",
    "set_global_flag", "has_global_flag", "clr_global_flag",
    "set_character_flag", "has_character_flag", "clr_character_flag",
    "set_state_flag", "has_state_flag", "clr_state_flag",
    "set_unit_leader_flag", "has_unit_leader_flag",
    "set_variable", "has_variable", "add_to_variable", "subtract_from_variable",
    "set_temp_variable", "has_temp_variable", "clear_variable", "clear_temp_variable",
    "check_variable", "clamp_variable", "round_variable", "set_variable_to_random",
    "print_variables", "log",
    "add_dynamic_modifier", "remove_dynamic_modifier", "has_dynamic_modifier",
    "set_dynamic_modifier", "set_cosmetic_tag", "load_focus_tree",
)

# 数据库容器名（不是可重复检测的目标定义）
CONTAINER_KEYS = {
    "characters", "ideas", "country", "army", "navy", "air", "hidden_ideas",
    "scripted_gui", "scripted_effects", "scripted_triggers", "events", "decisions",
    "focus_tree", "guiTypes", "spriteTypes", "bitmapfonts", "textcolors",
}

# GFX 名回退前缀：脚本里写的是简写，引擎会自动补前缀
GFX_PREFIX_FALLBACKS = ("GFX_", "GFX_idea_", "GFX_decision_", "GFX_focus_",
                        "GFX_leader_", "GFX_portrait_", "GFX_button_")

# documentation 中明确写了 "accepts variables" 的、带 character 字段的机制
VAR_SUPPORTED_CHARACTER_MECHANISMS = {"add_scientist_role", "remove_scientist_role"}

# scripted_gui 里按钮动作后缀（见 common/scripted_guis/_documentation.md:52-64）
GUI_ACTION_SUFFIXES = (
    "_click_enabled", "_click_visible",
    "_alt_click", "_right_click", "_control_click", "_shift_click",
    "_click", "_visible", "_enabled",
)

# 常见"子参数 / 结构键"，它们不是机制名，拼写近似检查要跳过，
# 否则会出现 id→if、remove_idea→remove_ideas 这类误报。
SUBKEY_WHITELIST = {
    "id", "name", "desc", "title", "icon", "picture", "value", "key", "type",
    "tag", "date", "days", "cost", "factor", "base", "text", "tooltip", "frame",
    "x", "y", "width", "height", "position", "size", "image", "array", "index",
    "character", "ideology", "traits", "slot", "idea_token", "token_base",
    "portraits", "civilian", "army", "navy", "large", "small", "gender",
    "specialization", "skills", "level", "experience", "scientist", "project",
    "state", "equipment", "target", "amount", "ratio", "count", "hours",
    "remove", "add", "remove_idea", "add_idea", "remove_ideas", "add_ideas",
    "context_type", "window_name", "parent_window_token", "parent_window_window",
    "parent_scripted_gui", "map_mode", "properties", "dynamic_lists", "dirty",
    "quadTextureSprite", "buttonText", "clicksound", "orientation", "spriteType",
    "corneredTileSpriteType", "texturefile", "noOfFrames", "effectFile",
    "fire_only_once", "days_remove", "days_re_enable", "remove_effect",
    "complete_effect", "custom_effect_tooltip", "hidden_effect", "complete",
    "available", "visible", "allowed", "modifier", "modifiers", "effects",
    "triggers", "effect", "trigger", "limit", "targets", "ai_will_do", "base",
    "option", "options", "custom_trigger_tooltip", "is_triggered_only", "major",
    "will_lead_to_war_with", "on_complete", "on_cancel", "on_remove",
    "select_effect", "highlight_states", "news", "picture_override",
    "on_map_mode", "on_daily", "on_weekly", "on_monthly", "ai_enabled",
    "ai_check", "ai_weights", "ai_test_interval", "ai_test_variance",
    "ai_test_scopes", "ai_check_scope", "entry_container", "change_scope",
    "country_scope_entry_container", "state_scope_entry_container",
}


class Finding(object):
    __slots__ = ("level", "path", "line", "msg")

    def __init__(self, level, path, line, msg):
        self.level = level      # 错误 / 警告 / 提示
        self.path = path
        self.line = line
        self.msg = msg

    def render(self, base):
        loc = self.path or ""
        if base and loc and os.path.isabs(loc):
            try:
                loc = os.path.relpath(loc, base)
            except ValueError:
                pass
        if self.line:
            return "[%s] %s:%s %s" % (self.level, loc, self.line, self.msg)
        return "[%s] %s %s" % (self.level, loc, self.msg)


class Reporter(object):
    def __init__(self):
        self.items = []

    def add(self, level, path, line, msg):
        self.items.append(Finding(level, path, line, msg))

    def error(self, path, line, msg):
        self.add("错误", path, line, msg)

    def warn(self, path, line, msg):
        self.add("警告", path, line, msg)

    def info(self, path, line, msg):
        self.add("提示", path, line, msg)

    def count(self, level):
        return sum(1 for f in self.items if f.level == level)


def read_text(path):
    """返回 (text, encoding, raw_bytes)。兼容 UTF-8/BOM/CP1252。"""
    with open(path, "rb") as fh:
        raw = fh.read()
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc), enc, raw
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", "replace"), "latin-1", raw


def mask_line(line):
    """
    去掉注释、丢弃字符串内容（保留引号），返回 (masked, 行尾是否仍在字符串内)。
    这样花括号计数与 key 提取不会被注释和文本干扰。
    """
    out = []
    in_str = False
    i = 0
    n = len(line)
    while i < n:
        c = line[i]
        if in_str:
            if c == "\\" and i + 1 < n:
                i += 2
                continue
            if c == '"':
                in_str = False
                out.append('"')
            i += 1
            continue
        if c == "#":
            break
        if c == '"':
            in_str = True
            out.append('"')
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out), in_str


def extract_strings(line):
    return STRING_RE.findall(line)


def unquote(text):
    return text.strip().strip('"')


def levenshtein(a, b):
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


# ---------------------------------------------------------------------------
# 脚本文件解析
# ---------------------------------------------------------------------------

class ScriptFile(object):
    """
    逐 token 解析，支持 `effects = { btn_click = { ... } }` 这类同一行多个块 /
    多个键值的紧凑写法（HOI4 大量使用）。
    """

    def __init__(self, rel, abspath, text, enc, raw):
        self.rel = rel
        self.abs = abspath
        self.text = text
        self.enc = enc
        self.raw = raw
        self.lines = text.splitlines()
        self.masked = []
        self.line_depth = []
        self.errors = []      # (行号, 消息)
        self.blocks = []      # (key, 行号, 该 key 所在深度)
        self.pairs = []       # (key, 值, 行号, 深度)
        self.strings = []     # (值, 行号)
        self._parse()

    def _parse(self):
        depth = 0
        stack = []
        for idx, raw_line in enumerate(self.lines, start=1):
            self.line_depth.append(depth)
            masked, in_str = mask_line(raw_line)
            self.masked.append(masked)
            if in_str:
                self.errors.append((idx, "字符串引号未闭合（HOI4 字符串不能跨行）"))

            # 逐字符求深度，供同行内多 token 定位
            depth_at = []
            cur = depth
            for ch in masked:
                depth_at.append(cur)
                if ch == "{":
                    cur += 1
                    stack.append(idx)
                elif ch == "}":
                    if cur > 0:
                        cur -= 1
                        if stack:
                            stack.pop()
                    else:
                        self.errors.append((idx, "出现多余的右花括号 '}'"))

            for m in BLOCK_TOKEN_RE.finditer(masked):
                self.blocks.append((m.group(1), idx, depth_at[m.start()]))
            for m in KV_TOKEN_RE.finditer(masked):
                self.pairs.append((m.group(1), m.group(2), idx, depth_at[m.start()]))
            for s in extract_strings(raw_line):
                self.strings.append((s, idx))
            depth = cur

        if stack:
            for line_no in stack:
                self.errors.append((line_no, "左花括号 '{' 没有对应的右花括号 '}'"))

    def block_span(self, start_line):
        """
        返回以 start_line 行开头的块的文本范围 [start_line, end]。
        行首深度为 d 的是块首行，内部行深度 > d，收尾 '}' 行行首深度仍为 d+1。
        """
        d = self.line_depth[start_line - 1]
        end = start_line
        for i in range(start_line, len(self.lines)):  # i 为 0-based 下标
            if i + 1 == start_line:
                continue
            if self.line_depth[i] <= d:
                break
            end = i + 1
        return start_line, end

    def enclosing_block(self, line_no):
        """返回包含该行的最内层块名（按块跨度与深度判断），没有则返回 None。"""
        best = None
        best_depth = -1
        for key, blk_line, blk_depth in self.blocks:
            start, end = self.block_span(blk_line)
            if start <= line_no <= end and blk_depth > best_depth:
                best = key
                best_depth = blk_depth
        return best


# ---------------------------------------------------------------------------
# 游戏目录与 documentation 探测
# ---------------------------------------------------------------------------

DEFAULT_GAME_CANDIDATES = [
    r"C:\Program Files (x86)\Steam\steamapps\common\Hearts of Iron IV",
    r"C:\Program Files\Steam\steamapps\common\Hearts of Iron IV",
    r"D:\Steam\steamapps\common\Hearts of Iron IV",
    r"D:\SteamLibrary\steamapps\common\Hearts of Iron IV",
    r"E:\Steam\steamapps\common\Hearts of Iron IV",
    r"E:\SteamLibrary\steamapps\common\Hearts of Iron IV",
    r"F:\SteamLibrary\steamapps\common\Hearts of Iron IV",
    r"C:\SteamLibrary\steamapps\common\Hearts of Iron IV",
]


def find_game_root(cli_value):
    """显式指定的目录可仅含游戏数据。路径不存在时不回退到其他安装。"""
    if cli_value is not None:
        return Path(cli_value).resolve() if os.path.isdir(cli_value) else None
    for cand in (os.getenv("HOI4_GAME"), os.getenv("HOI4_PATH"), *DEFAULT_GAME_CANDIDATES):
        if cand and (Path(cand) / "hoi4.exe").is_file():
            return Path(cand).resolve()
    for steam in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"):
        vdf = os.path.join(steam, "steamapps", "libraryfolders.vdf")
        if not os.path.isfile(vdf):
            continue
        try:
            content, _, _ = read_text(vdf)
        except OSError:
            continue
        for m in re.finditer(r'"path"\s*"([^"]+)"', content):
            lib = m.group(1).replace("\\\\", "\\")
            cand = os.path.join(lib, "steamapps", "common", "Hearts of Iron IV")
            if os.path.isfile(os.path.join(cand, "hoi4.exe")):
                return Path(cand).resolve()
    return None


def find_asset(rel, roots):
    """在若干根目录下查找资源，返回 (绝对路径, 大小写是否精确)。"""
    rel_norm = rel.replace("\\", "/").lstrip("/")
    if not rel_norm:
        return None, False
    parts = [p for p in rel_norm.split("/") if p not in ("", ".")]
    for root in roots:
        if not root:
            continue
        cur = root
        ok = True
        exact = True
        for part in parts:
            try:
                entries = os.listdir(cur)
            except OSError:
                ok = False
                break
            if part in entries:
                cur = os.path.join(cur, part)
                continue
            match = [e for e in entries if e.lower() == part.lower()]
            if not match:
                ok = False
                break
            exact = False
            cur = os.path.join(cur, match[0])
        if ok and os.path.isfile(cur):
            return cur, exact
    return None, False


def load_documented_mechanics(game_root):
    """从本机 documentation 读取已支持的效果与触发器名，避免凭记忆误判。"""
    effects, triggers = set(), set()
    if not game_root:
        return effects, triggers
    doc_dir = os.path.join(game_root, "documentation")
    for fname, target in (("effects_documentation.md", effects),
                          ("triggers_documentation.md", triggers)):
        path = os.path.join(doc_dir, fname)
        if not os.path.isfile(path):
            continue
        text, _, _ = read_text(path)
        lines = text.splitlines()
        for i, line in enumerate(lines):
            m = re.match(r"^##\s+([A-Za-z_][A-Za-z0-9_]*)\s*$", line)
            if not m:
                continue
            window = "\n".join(lines[i + 1:i + 6])
            if "Supported Scopes" in window or "Supported Targets" in window:
                target.add(m.group(1))
    return effects, triggers


def load_dlc_names(game_root):
    """
    收集 has_dlc 可用的合法名称。
    注意：dlc_metadata/dlc_info/00_dlc_info.txt 并不包含全部名称
    （例如原版 180 处使用的 "Waking the Tiger" 只出现在 integrated_dlc 的 .dlc 文件里），
    因此必须同时扫描各 .dlc 文件，否则会造成误报。
    """
    names = set()
    if not game_root:
        return names
    path = os.path.join(game_root, "dlc_metadata", "dlc_info", "00_dlc_info.txt")
    if os.path.isfile(path):
        text, _, _ = read_text(path)
        for m in re.finditer(r'name\s*=\s*"([^"]+)"', text):
            names.add(m.group(1))
    for top in ("dlc", "integrated_dlc"):
        root = os.path.join(game_root, top)
        if not os.path.isdir(root):
            continue
        for dirpath, _dirs, files in os.walk(root):
            for fn in files:
                if not fn.endswith(".dlc"):
                    continue
                try:
                    text, _, _ = read_text(os.path.join(dirpath, fn))
                except OSError:
                    continue
                for m in re.finditer(r'^\s*name\s*=\s*"([^"]+)"', text, re.M):
                    names.add(m.group(1))
    return names


def load_vanilla_event_ids(game_root):
    ids = set()
    if not game_root:
        return ids
    roots = [os.path.join(game_root, "events")]
    dlc_dir = os.path.join(game_root, "dlc")
    if os.path.isdir(dlc_dir):
        for sub in os.listdir(dlc_dir):
            ev = os.path.join(dlc_dir, sub, "events")
            if os.path.isdir(ev):
                roots.append(ev)
    id_re = re.compile(r"^\s*id\s*=\s*([A-Za-z_][A-Za-z0-9_]*\.\d+)\s*$")
    for root in roots:
        for dirpath, _dirs, files in os.walk(root):
            for fn in files:
                if not fn.endswith(".txt"):
                    continue
                try:
                    text, _, _ = read_text(os.path.join(dirpath, fn))
                except OSError:
                    continue
                for line in text.splitlines():
                    m = id_re.match(mask_line(line)[0])
                    if m:
                        ids.add(m.group(1))
    return ids


# ---------------------------------------------------------------------------
# DDS / PNG 检查
# ---------------------------------------------------------------------------

DDS_FOURCC_BLOCK = {
    b"DXT1": 8, b"DXT2": 16, b"DXT3": 16, b"DXT4": 16, b"DXT5": 16,
    b"ATI1": 8, b"BC4U": 8, b"BC5U": 16, b"ATI2": 16,
}

DXGI_BLOCK = {
    70: 8, 71: 8, 72: 8,
    74: 16, 75: 16, 76: 16, 77: 16, 78: 16,
    80: 8, 81: 8, 82: 8,
    83: 16, 84: 16,
    95: 16, 96: 16,
    98: 16, 99: 16,
}


def check_dds(path, rel, rep):
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        rep.error(rel, 0, "无法读取 DDS：%s" % exc)
        return None
    size = len(data)
    if size < 128:
        rep.error(rel, 0, "DDS 文件过小（%d 字节），连 128 字节头部都不完整" % size)
        return None
    if data[0:4] != b"DDS ":
        rep.error(rel, 0, "DDS magic 不是 'DDS '（实际 %r）" % data[0:4])
        return None
    hdr_size = struct.unpack_from("<I", data, 4)[0]
    height = struct.unpack_from("<I", data, 12)[0]
    width = struct.unpack_from("<I", data, 16)[0]
    mipmaps = struct.unpack_from("<I", data, 28)[0] or 1
    pf_flags = struct.unpack_from("<I", data, 80)[0]
    fourcc = data[84:88]
    if hdr_size != 124:
        rep.error(rel, 0, "DDS 头部长度应为 124，实际 %d" % hdr_size)
    if width == 0 or height == 0:
        rep.error(rel, 0, "DDS 尺寸非法：%dx%d" % (width, height))
        return None

    block = None
    extra = 0
    if pf_flags & 0x4 and fourcc in DDS_FOURCC_BLOCK:
        block = DDS_FOURCC_BLOCK[fourcc]
    elif pf_flags & 0x4 and fourcc == b"DX10":
        extra = 20
        if size >= 132:
            dxgi = struct.unpack_from("<I", data, 128)[0]
            block = DXGI_BLOCK.get(dxgi)
        if block is None:
            rep.warn(rel, 0, "DDS 使用 DX10 扩展头，但 DXGI 格式未在检查表内，跳过长度校验")
            return {"width": width, "height": height, "fourcc": "DX10"}
    else:
        bpp = struct.unpack_from("<I", data, 88)[0]
        if bpp in (8, 16, 24, 32):
            expected = 128 + width * height * (bpp // 8)
            if size != expected:
                rep.warn(rel, 0, "DDS 为未压缩格式（%d bpp），期望 %d 字节、实际 %d 字节"
                         % (bpp, expected, size))
            return {"width": width, "height": height, "fourcc": "RAW%d" % bpp}
        rep.warn(rel, 0, "DDS 像素格式无法识别（fourCC=%r, bpp=%d），跳过长度校验"
                 % (fourcc, bpp))
        return {"width": width, "height": height, "fourcc": fourcc.decode("latin-1", "replace")}

    if block is not None:
        expected = 128 + extra
        w, h = width, height
        for _ in range(max(1, mipmaps)):
            bw = max(1, (w + 3) // 4)
            bh = max(1, (h + 3) // 4)
            expected += bw * bh * block
            w = max(1, w // 2)
            h = max(1, h // 2)
        if size != expected:
            rep.error(rel, 0,
                      "DDS 压缩数据长度不符：%dx%d %s mip=%d 应为 %d 字节，实际 %d 字节（差 %+d）"
                      % (width, height, fourcc.decode("latin-1", "replace"), mipmaps,
                         expected, size, size - expected))
    if width % 4 != 0 or height % 4 != 0:
        rep.info(rel, 0,
                 "DDS 尺寸 %dx%d 不是 4 的倍数（DXT 按 4x4 块补边；原版领袖头像同为 156x210，"
                 "通常可接受）" % (width, height))
    if width > 4096 or height > 4096:
        rep.warn(rel, 0, "DDS 尺寸 %dx%d 超过常见上限 4096" % (width, height))
    return {"width": width, "height": height,
            "fourcc": fourcc.decode("latin-1", "replace")}


def check_png(path, rel, rep):
    try:
        with open(path, "rb") as fh:
            head = fh.read(26)
    except OSError as exc:
        rep.error(rel, 0, "无法读取 PNG：%s" % exc)
        return None
    if len(head) < 24 or head[0:8] != b"\x89PNG\r\n\x1a\n":
        rep.error(rel, 0, "不是合法 PNG 文件（签名不符）")
        return None
    try:
        width, height = struct.unpack(">II", head[16:24])
    except struct.error:
        rep.error(rel, 0, "PNG IHDR 解析失败")
        return None
    return {"width": width, "height": height}


# ---------------------------------------------------------------------------
# 主检查流程
# ---------------------------------------------------------------------------

class Validator(object):
    def __init__(self, mod_root, game_root, rep):
        self.mod = os.path.abspath(mod_root)
        self.game = game_root
        self.rep = rep
        self.scripts = []
        self.dds_files = []
        self.png_files = []
        self.dfy_defs = set()
        self.dfy_refs = []            # (name, rel, line)
        self.event_defs = {}          # id -> (rel, line)
        self.event_refs = []          # (id, rel, line)
        self.gfx_names = {}           # name -> (rel, line)
        self.idea_tokens = {}         # token -> (rel, line)
        self.char_tokens = {}         # token -> (rel, line)
        self.generated_tokens = {}    # token_base -> (rel, line)
        self.focus_ids = {}
        self.loc_keys = {}
        self.loc_dups = []
        self.gui_controls = set()
        self.dlc_names = set()

    def run(self):
        """两种命令行入口共用检查流程，仅原版资料比对依赖游戏安装。"""
        self.collect()
        if not self.scripts:
            self.rep.error(".", 0, "未找到模组脚本")
        self.check_scripts()
        self.check_gfx_textures()
        self.check_dds_files()
        self.check_descriptor()
        self.check_vanilla_overwrite()
        self.check_events()
        self.check_dfy_references()
        self.check_mechanics()
        self.check_character_rules()
        self.check_scripted_gui()
        for key, rel, idx, prev_rel, prev_line in self.loc_dups:
            self.rep.error(rel, idx, "本地化 key 重复 '%s'（首次在 %s:%d）" % (key, prev_rel, prev_line))

    # -- 收集 ---------------------------------------------------------------
    def collect(self):
        for dirpath, dirs, files in os.walk(self.mod):
            dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
            for fn in files:
                abspath = os.path.join(dirpath, fn)
                rel = os.path.relpath(abspath, self.mod).replace("\\", "/")
                low = fn.lower()
                if low.endswith(SCRIPT_EXT):
                    self._load_script(rel, abspath)
                elif low.endswith(".yml"):
                    self._load_loc(rel, abspath)
                elif low.endswith(".dds"):
                    self.dds_files.append((rel, abspath))
                elif low.endswith(".png"):
                    self.png_files.append((rel, abspath))

    def _load_script(self, rel, abspath):
        text, enc, raw = read_text(abspath)
        if not text.strip():
            self.rep.warn(rel, 0, "脚本文件为空")
        sf = ScriptFile(rel, abspath, text, enc, raw)
        self.scripts.append(sf)

    def _load_loc(self, rel, abspath):
        text, _enc, raw = read_text(abspath)
        if not raw.startswith(b"\xef\xbb\xbf"):
            self.rep.error(rel, 0, "本地化文件缺少 UTF-8 BOM（HOI4 要求 BOM，否则中文可能显示异常）")
        first = ""
        for line in text.splitlines():
            if line.strip():
                first = line.strip()
                break
        if not first.startswith("l_"):
            self.rep.warn(rel, 0, "本地化文件首行不是语言头（如 'l_simp_chinese:'），实际为 %r" % first)
        key_re = re.compile(r'^\s*([^\s:#][^:#]*):(\d*)\s*"(.*)"\s*$')
        for idx, line in enumerate(text.splitlines(), start=1):
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            if s.startswith("l_") and s.endswith(":"):
                continue
            m = key_re.match(line)
            if not m:
                if ":" in line and '"' in line:
                    self.rep.warn(rel, idx, "本地化行格式异常，应为 key:0 \"文本\"")
                continue
            key = m.group(1).strip()
            if key in self.loc_keys:
                prev_rel, prev_line = self.loc_keys[key]
                self.loc_dups.append((key, rel, idx, prev_rel, prev_line))
            else:
                self.loc_keys[key] = (rel, idx)

    # -- 定义位置判定 -------------------------------------------------------
    def _definition_sites(self, sf):
        """
        只返回该文件里真正的"定义"位置。
        这一步是避免误报的关键：HOI4 脚本里 NOT / OR / AND / ai_will_do /
        set_variable / if / else_if 等都可以在同一文件内反复出现，它们不是定义。
        """
        rel = sf.rel
        if rel.startswith("common/scripted_localisation/"):
            # 原版同一文件含多个 defined_text；标识是各块的 name。
            return [(unquote(v), l) for k, v, l, d in sf.pairs if k == "name" and d == 1]
        if rel.startswith(("common/scripted_effects/", "common/scripted_triggers/",
                           "common/dynamic_modifiers/")):
            return [(k, l) for k, l, d in sf.blocks if d == 0]
        if rel.startswith("common/scripted_guis/"):
            return [(k, l) for k, l, d in sf.blocks if d == 1]
        if rel.startswith("common/characters/"):
            return [(k, l) for k, l, d in sf.blocks if d == 1 and k != "characters"]
        if rel.startswith("common/ideas/"):
            return [(k, l) for k, l, d in sf.blocks if d == 2]
        if rel.startswith("common/decisions/"):
            if "/categories/" in rel:
                return [(k, l) for k, l, d in sf.blocks if d == 0]
            return [(k, l) for k, l, d in sf.blocks if d == 1]
        if rel.startswith("common/country_leader/"):
            # leader_traits 是可跨文件重复的容器，trait 名才是定义。
            return [(k, l) for k, l, d in sf.blocks if d == 1]
        return []

    # -- 检查 ---------------------------------------------------------------
    def check_scripts(self):
        for sf in self.scripts:
            for line_no, msg in sf.errors:
                self.rep.error(sf.rel, line_no, msg)
            if sf.enc not in ("utf-8-sig", "utf-8"):
                self.rep.warn(sf.rel, 0, "脚本文件编码为 %s，建议统一 UTF-8" % sf.enc)
            self._collect_definitions(sf)
        self._check_duplicates()

    def _check_duplicates(self):
        seen = {}
        for sf in self.scripts:
            local = {}
            for key, line_no in self._definition_sites(sf):
                if key in CONTAINER_KEYS:
                    continue
                if key in local:
                    self.rep.error(sf.rel, line_no,
                                   "同一文件内重复定义 '%s'（首次出现在第 %d 行）"
                                   % (key, local[key]))
                else:
                    local[key] = line_no
                if key in seen:
                    prev_rel, prev_line = seen[key]
                    if prev_rel != sf.rel:
                        self.rep.error(sf.rel, line_no,
                                       "定义 '%s' 与 %s:%d 跨文件重复" % (key, prev_rel, prev_line))
                else:
                    seen[key] = (sf.rel, line_no)

    def _collect_definitions(self, sf):
        rel = sf.rel
        # 角色 token / 生成角色的 token_base（用于后续引用校验）
        if rel.startswith("common/characters/"):
            for key, line_no in self._definition_sites(sf):
                self.char_tokens[key] = (rel, line_no)
                self.dfy_defs.add(key)
        # 所有块名只要是 DFY_ 开头就当作"标识定义"（便于后续引用闭合判断）
        for key, _line_no, _depth in sf.blocks:
            if key.startswith("DFY_"):
                self.dfy_defs.add(key)
        # 键值形式的定义
        for key, value, line_no, _depth in sf.pairs:
            v = unquote(value)
            if key == "idea_token" and v:
                self.dfy_defs.add(v)  # 后缀本身是定义字段，并非未闭合引用。
                # 官方 generate_character 文档：实际 idea token 带 token_base 前缀。
                # 同名后缀用于不同生成模板时，不是跨文件重复定义。
                if rel.startswith("history/general/"):
                    preceding = [(unquote(pv), pl) for pk, pv, pl, pd in sf.pairs
                                 if pk == "token_base" and pl <= line_no and pd < _depth]
                    if preceding:
                        v = max(preceding, key=lambda item: item[1])[0] + "_" + v
                if v in self.idea_tokens:
                    prev_rel, prev_line = self.idea_tokens[v]
                    if prev_rel != rel:
                        self.rep.error(rel, line_no,
                                       "idea_token '%s' 与 %s:%d 跨文件重复"
                                       % (v, prev_rel, prev_line))
                else:
                    self.idea_tokens[v] = (rel, line_no)
                self.dfy_defs.add(v)
            elif key == "add_namespace" and v:
                self.dfy_defs.add(v)
            elif key in ("id", "focus") and v.startswith("DFY_"):
                self.focus_ids[v] = (rel, line_no)
                self.dfy_defs.add(v)
            elif key == "token_base" and v:
                self.generated_tokens[v] = (rel, line_no)
                self.dfy_defs.add(v)
        # GFX sprite 名称（.gfx）
        if rel.startswith("interface/") and rel.endswith(".gfx"):
            for key, line_no, _depth in sf.blocks:
                if key in ("spriteType", "SpriteType", "corneredTileSpriteType",
                           "frameAnimatedSpriteType", "textSpriteType"):
                    start, end = sf.block_span(line_no)
                    body = "\n".join(sf.lines[start - 1:end])
                    for m in GFX_NAME_RE.finditer(body):
                        gname = m.group(1)
                        if gname in self.gfx_names:
                            prev_rel, prev_line = self.gfx_names[gname]
                            if prev_rel != rel:
                                self.rep.error(rel, line_no,
                                               "GFX 名称 '%s' 与 %s:%d 跨文件重复"
                                               % (gname, prev_rel, prev_line))
                        else:
                            self.gfx_names[gname] = (rel, line_no)
                        self.dfy_defs.add(gname)
        # .gui 控件名
        if rel.startswith("interface/") and rel.endswith(".gui"):
            for match in GUI_NAME_RE.finditer(sf.text):
                if match.group(1) == "name":
                    self.gui_controls.add(unquote(match.group(2)))
        # 字符串里出现的 DFY_ 名（window_name / 本地化 key / GFX 名等）
        for value, _line_no in sf.strings:
            for m in DFY_REF_RE.finditer(value):
                self.dfy_defs.add(m.group(1))
        # 事件定义与引用
        self._collect_events(sf)
        # 需要预先定义的 DFY_ 引用
        self._collect_dfy_refs(sf)

    def _collect_events(self, sf):
        rel = sf.rel
        stack = []
        line_no, last_pos = 1, 0
        for match in EVENT_TOKEN_RE.finditer(sf.text):
            if match.group("event_open"):
                line_no += sf.text.count("\n", last_pos, match.start())
                last_pos = match.start()
                stack.append(line_no)
            elif match.group("brace") == "{":
                stack.append(None)
            elif match.group("brace") == "}" and stack:
                stack.pop()
            eid = match.group("event_id")
            if not eid or not stack or stack[-1] is None:
                continue
            # id 必须直接属于当前事件块，同行的相邻块各自保有独立作用域。
            event_line = stack[-1]
            stack[-1] = None
            is_def = rel.startswith("events/") and len(stack) == 1
            if is_def:
                if eid in self.event_defs:
                    prev_rel, prev_line = self.event_defs[eid]
                    self.rep.error(rel, event_line,
                                   "事件 id '%s' 重复定义（首次在 %s:%d）" % (eid, prev_rel, prev_line))
                else:
                    self.event_defs[eid] = (rel, event_line)
            else:
                self.event_refs.append((eid, rel, event_line))

    def _collect_dfy_refs(self, sf):
        for idx, line in enumerate(sf.lines, start=1):
            masked, _ = mask_line(line)
            cleaned = VAR_SYNTAX_RE.sub("", masked)
            cleaned = PARAM_RE.sub("", cleaned)
            if any(k in cleaned for k in FLAG_VAR_KEYS):
                continue
            for m in DFY_REF_RE.finditer(cleaned):
                self.dfy_refs.append((m.group(1), sf.rel, idx))

    def check_gfx_textures(self):
        used = set()
        for sf in self.scripts:
            if not sf.rel.startswith("interface/"):
                continue
            for idx, line in enumerate(sf.lines, start=1):
                for m in TEXTURE_RE.finditer(line):
                    raw = m.group(1)
                    used.add(raw.replace("\\", "/").lower())
                    path, exact = find_asset(raw, [self.mod, self.game])
                    if not path:
                        if raw.lower().endswith(".tga"):
                            self.rep.warn(sf.rel, idx, "纹理 '%s' 未找到（原版 TGA 由引擎打包，可忽略）" % raw)
                        else:
                            self.rep.error(sf.rel, idx, "纹理文件缺失：%s" % raw)
                    elif not exact:
                        self.rep.warn(sf.rel, idx, "纹理路径大小写与磁盘不一致：%s" % raw)
        root = os.path.join(self.mod, "gfx")
        if os.path.isdir(root):
            for dirpath, _dirs, files in os.walk(root):
                for fn in files:
                    if not fn.lower().endswith((".dds", ".png", ".tga")):
                        continue
                    full = os.path.join(dirpath, fn)
                    rel = os.path.relpath(full, self.mod).replace("\\", "/")
                    if rel.lower() not in used:
                        self.rep.warn(rel, 0, "资源没有被任何 .gfx 引用")

    def check_dds_files(self):
        for rel, abspath in self.dds_files:
            info = check_dds(abspath, rel, self.rep)
            if info:
                self.rep.info(rel, 0, "DDS %dx%d %s" % (info["width"], info["height"], info["fourcc"]))
        for rel, abspath in self.png_files:
            check_png(abspath, rel, self.rep)

    def check_descriptor(self):
        targets = []
        d1 = os.path.join(self.mod, "descriptor.mod")
        if os.path.isfile(d1):
            targets.append(d1)
        parent = os.path.dirname(self.mod)
        if os.path.isdir(parent):
            for fn in os.listdir(parent):
                if fn.endswith(".mod"):
                    targets.append(os.path.join(parent, fn))
        if not targets:
            self.rep.error("descriptor.mod", 0, "找不到 descriptor.mod")
        for path in targets:
            text, _enc, _raw = read_text(path)
            rel = os.path.relpath(path, self.mod).replace("\\", "/")
            if "replace_path" in text:
                self.rep.error(rel, 0, "descriptor 含 replace_path，违反'不覆盖原版'要求")
            for field in ("name", "supported_version", "tags", "picture"):
                if not re.search(r"^\s*%s\s*=" % field, text, re.M):
                    if field == "picture":
                        self.rep.warn(rel, 0, "descriptor 缺少 picture 字段")
                    else:
                        self.rep.error(rel, 0, "descriptor 缺少 %s 字段" % field)
            m = re.search(r'picture\s*=\s*"([^"]+)"', text)
            if m:
                pic, _ = find_asset(m.group(1), [self.mod])
                if not pic:
                    self.rep.error(rel, 0, "descriptor 的 picture 文件不存在：%s" % m.group(1))

    def check_vanilla_overwrite(self):
        if not self.game:
            return
        for dirpath, _dirs, files in os.walk(self.mod):
            for fn in files:
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, self.mod).replace("\\", "/")
                if os.path.isfile(os.path.join(self.game, *rel.split("/"))):
                    self.rep.error(rel, 0, "与原版同名文件冲突，禁止覆盖原版文件")

    def check_events(self):
        vanilla = load_vanilla_event_ids(self.game)
        known = set(vanilla) | set(self.event_defs.keys())
        for eid, rel, line_no in self.event_refs:
            if eid not in known:
                self.rep.error(rel, line_no, "事件引用 '%s' 在 mod 与原版中都找不到定义" % eid)
        referenced = {r[0] for r in self.event_refs}
        for eid, (rel, line_no) in sorted(self.event_defs.items()):
            if eid not in referenced:
                self.rep.info(rel, line_no, "事件 '%s' 已定义但没有被 country_event 引用" % eid)

    def check_dfy_references(self):
        # Native decision cost accepts a country variable, as used by SOV.txt.
        # Only accept cost variables with a real set_variable initializer.
        initialized_vars = set()
        source_lines = {sf.rel: sf.lines for sf in self.scripts}
        for sf in self.scripts:
            initialized_vars.update(re.findall(r'\bset_variable\s*=\s*\{\s*(DFY_\w+)\s*=', '\n'.join(sf.lines)))
        undef = OrderedDict()
        for name, rel, line_no in self.dfy_refs:
            if name in initialized_vars and re.search(r'^\s*cost\s*=\s*'+re.escape(name)+r'\s*$',source_lines[rel][line_no-1]):
                continue
            if name in self.dfy_defs or name in self.loc_keys:
                continue
            if any((p + name) in self.dfy_defs for p in GFX_PREFIX_FALLBACKS):
                continue
            if name in self.gui_controls:
                continue
            undef.setdefault(name, (rel, line_no))
        for name, (rel, line_no) in undef.items():
            self.rep.error(rel, line_no,
                           "DFY_ 引用 '%s' 没有任何定义（脚本 / GFX / 本地化 key 中均未找到）" % name)

    def check_mechanics(self):
        if not self.game:
            return
        effects, triggers = load_documented_mechanics(self.game)
        if not effects and not triggers:
            self.rep.warn("documentation", 0,
                          "未能从本机 HOI4 documentation 读取机制清单，跳过拼写近似检查")
            return
        known = set(effects) | set(triggers)
        by_len = defaultdict(list)
        for k in known:
            by_len[len(k)].append(k)
        self.dlc_names = load_dlc_names(self.game)
        reported = set()
        for sf in self.scripts:
            for key, _value, line_no, _depth in sf.pairs:
                if key in reported or key in CONTAINER_KEYS or key in SUBKEY_WHITELIST:
                    continue
                if key.startswith(("DFY_", "GFX_")) or key.startswith("scientist_trait"):
                    continue
                if key in known or not re.match(r"^[a-z][a-z0-9_]*$", key):
                    continue
                cand = by_len.get(len(key) - 1, []) + by_len.get(len(key), []) \
                    + by_len.get(len(key) + 1, [])
                close = [k for k in cand if k != key and levenshtein(key, k) == 1]
                if close:
                    reported.add(key)
                    self.rep.warn(sf.rel, line_no,
                                  "机制名 '%s' 不在 documentation 中，疑似拼写错误（是否想写 %s？）"
                                  % (key, " / ".join(sorted(close)[:3])))
            if self.dlc_names:
                for idx, line in enumerate(sf.lines, start=1):
                    for m in re.finditer(r'has_dlc\s*=\s*"([^"]+)"', line):
                        if m.group(1) not in self.dlc_names:
                            self.rep.error(sf.rel, idx,
                                           "has_dlc 名称 '%s' 在 dlc 元数据中不存在" % m.group(1))

    def check_character_rules(self):
        """本轮风险点的定向规则。"""
        for sf in self.scripts:
            for key, line_no, _depth in sf.blocks:
                if key != "generate_character":
                    continue
                start, end = sf.block_span(line_no)
                body = "\n".join(sf.masked[start - 1:end])
                tb = re.search(r"token_base\s*=\s*([A-Za-z_][A-Za-z0-9_]*)", body)
                if not tb:
                    self.rep.error(sf.rel, line_no, "generate_character 缺少 mandatory 的 token_base")
                    continue
                token_base = tb.group(1)
                if not token_base.startswith("DFY_"):
                    self.rep.warn(sf.rel, line_no,
                                  "generate_character 的 token_base '%s' 未带 DFY_ 前缀；生成的 character "
                                  "token 就等于 token_base，容易与原版 token 冲突" % token_base)
                if token_base in self.char_tokens:
                    prev_rel, prev_line = self.char_tokens[token_base]
                    self.rep.error(sf.rel, line_no,
                                   "generate_character 的 token_base '%s' 与 %s:%d 的静态角色 token 冲突"
                                   % (token_base, prev_rel, prev_line))
                for m in re.finditer(r"slot\s*=\s*([A-Za-z_][A-Za-z0-9_]*)", body):
                    self.dfy_defs.add("%s_%s" % (token_base, m.group(1)))
            # activate_advisor 需要 advisor 的 idea_token，而不是角色 token
            for key, value, line_no, _depth in sf.pairs:
                if key == "activate_advisor":
                    target = unquote(value)
                    if target in self.char_tokens and target not in self.idea_tokens:
                        self.rep.warn(sf.rel, line_no,
                                      "activate_advisor 的参数 '%s' 是角色 token；该效果需要的是 advisor "
                                      "的 idea_token（generate_character 中为 token_base_idea_token）" % target)
                if key == "promote_character":
                    target = unquote(value)
                    if (target.startswith("DFY_") and target not in self.char_tokens
                            and target not in self.generated_tokens and target not in self.dfy_defs):
                        self.rep.warn(sf.rel, line_no,
                                      "promote_character 的目标 '%s' 在本 mod 中找不到角色定义" % target)
            # character 字段使用 var: 变量：保留真正的待测点。
            # 注意：documentation 明确写 "accepts variables" 的只有 add_scientist_role / remove_scientist_role
            # （effects_documentation.md:2126、:6237）；其余机制（set_portraits:7564、has_country_leader:3640、
            # add_corps_commander_role:964）文档示例只给字面 token，属待实测，不判为错误。
            # CHARACTER 作用域写法 `var:X = { promote_character = yes }`（文档 :5165-5170）
            # 不带 character 字段，因此不会被这条规则误伤。
            for key, value, line_no, _depth in sf.pairs:
                if key != "character":
                    continue
                target = unquote(value)
                if not target.startswith("var:"):
                    continue
                outer = sf.enclosing_block(line_no) or "未知块"
                if outer in VAR_SUPPORTED_CHARACTER_MECHANISMS:
                    continue
                self.rep.info(sf.rel, line_no,
                              "character 字段使用变量 %s（所属机制 '%s'）：documentation 仅对 %s "
                              "明确声明支持变量，此处待游戏实测"
                              % (target, outer, " / ".join(sorted(VAR_SUPPORTED_CHARACTER_MECHANISMS))))

    def check_scripted_gui(self):
        """scripted_gui 的按钮 / 窗口名必须能在 .gui 控件里找到。"""
        for sf in self.scripts:
            if not sf.rel.startswith("common/scripted_guis/"):
                continue
            for line_no, line in enumerate(sf.lines, 1):
                for match in GUI_NAME_RE.finditer(line):
                    if match.group(1) != "window_name":
                        continue
                    name = unquote(match.group(2))
                    if name not in self.gui_controls:
                        self.rep.error(sf.rel, line_no,
                                       "scripted_gui 的 window_name '%s' 在 .gui 文件中找不到同名控件" % name)
            for key, line_no, depth in sf.blocks:
                if key not in ("effects", "triggers"):
                    continue
                start, end = sf.block_span(line_no)
                for k2, l2, d2 in sf.blocks:
                    if k2 == key or not (start <= l2 <= end) or d2 != depth + 1:
                        continue
                    base = k2
                    for suf in GUI_ACTION_SUFFIXES:
                        if base.endswith(suf):
                            base = base[: -len(suf)]
                            break
                    if base not in self.gui_controls:
                        self.rep.error(sf.rel, l2,
                                       "scripted_gui 的按钮名 '%s' 去掉动作后缀后为 '%s'，"
                                       "在 .gui 文件中找不到该控件" % (k2, base))

    # -- 报告 ---------------------------------------------------------------
    def report_summary(self):
        rep = self.rep
        order = {"错误": 0, "警告": 1, "提示": 2}
        rep.items.sort(key=lambda f: (order.get(f.level, 9), f.path or "", f.line or 0))
        print("")
        print("=== 大肥鱼 mod 静态检查结果 ===")
        if self.game:
            print("原版比对   : 已启用")
        else:
            print("[提示] 未找到 HOI4，跳过原版同名文件、事件库、DLC 与文档比对。")
        print("脚本文件   : %d 个" % len(self.scripts))
        print("图像文件   : DDS %d 个 / PNG %d 个" % (len(self.dds_files), len(self.png_files)))
        print("本地化 key : %d 个" % len(self.loc_keys))
        print("事件定义   : %d 个 / 引用 %d 处" % (len(self.event_defs), len(self.event_refs)))
        print("GFX 名称   : %d 个 / GUI 控件 %d 个" % (len(self.gfx_names), len(self.gui_controls)))
        print("-" * 60)
        counts = {"错误": rep.count("错误"), "警告": rep.count("警告"), "提示": rep.count("提示")}
        if not rep.items:
            print("未发现问题。")
        else:
            shown_info = 0
            for f in rep.items:
                if f.level == "提示":
                    shown_info += 1
                    if shown_info > 5:
                        continue
                print(f.render(self.mod))
            if shown_info > 5:
                print("... 其余 %d 条提示已省略" % (shown_info - 5))
        print("-" * 60)
        print("汇总：错误 %d，警告 %d，提示 %d" % (counts["错误"], counts["警告"], counts["提示"]))
        if counts["错误"]:
            print("结论：存在错误，需要修复后才能进游戏验证。")
        elif counts["警告"]:
            print("结论：无致命错误，但有警告需要人工确认。")
        else:
            print("结论：静态检查通过（注意：静态检查不等于游戏内实测通过）。")
        return 1 if counts["错误"] else 0


def main(argv=None):
    # Windows 控制台/管道统一按 UTF-8 输出，避免中文乱码
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="大肥鱼 HOI4 mod 静态检查器（仅标准库）")
    here = os.path.dirname(os.path.abspath(__file__))
    default_mod = os.path.abspath(os.path.join(here, "..", "dfy"))
    parser.add_argument("--mod", default=default_mod, help="mod 根目录（默认 ../dfy）")
    parser.add_argument("--game", default=None, help="HOI4 安装目录（默认自动探测）")
    args = parser.parse_args(argv)

    if not os.path.isdir(args.mod):
        print("错误：mod 目录不存在：%s" % args.mod)
        return 2
    game = find_game_root(args.game)
    rep = Reporter()
    val = Validator(args.mod, game, rep)
    val.run()
    return val.report_summary()


if __name__ == "__main__":
    sys.exit(main())
