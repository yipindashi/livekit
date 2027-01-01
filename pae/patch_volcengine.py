#!/usr/bin/env python3
"""把上游 python-agents-examples 的 LLM / STT / TTS 统一换成火山方舟的 volcengine 插件。

构建阶段在 /app/repo 上做确定性替换：
  LLM:  openai.LLM(...) / openai.LLM.with_xxx(...) / inference.LLM(...) / google.LLM(...)
            -> volcengine.LLM()            （默认 doubao-seed-2-0-lite-260428，可用 VOLCENGINE_LLM_MODEL 覆盖）
        langchain_openai.ChatOpenAI(...)
            -> ChatOpenAI(model=os.environ.get("VOLCENGINE_LLM_MODEL", "doubao-seed-2-0-lite-260428"),
                          base_url="https://ark.cn-beijing.volces.com/api/v3",
                          api_key=os.environ.get("VOLCENGINE_LLM_API_KEY"))
  STT:  deepgram.STT / inference.STT / gladia.STT / speechmatics.STT -> volcengine.STT()
  TTS:  cartesia.TTS / elevenlabs.TTS / inworld.TTS / openai.TTS / rime.TTS /
        playai.TTS / inference.TTS -> volcengine.TTS()
只保留 LLM 的 temperature / top_p / parallel_tool_calls，其余参数（model、voice、client、
provider、extra_kwargs 等）丢弃。凭据经环境变量提供：
  VOLCENGINE_LLM_API_KEY / VOLCENGINE_STT_APP_ID + VOLCENGINE_STT_ACCESS_TOKEN /
  VOLCENGINE_TTS_API_KEY
  Realtime（端到端）:
        openai.realtime.RealtimeModel(...) / aws.realtime.RealtimeModel(...)
            -> volcengine.SeedDuplex()   （豆包端到端实时语音模型 3.0，模型编号 1.2.6.1）
        google.beta.realtime.RealtimeModel(...)
            -> volcengine.SeedRealtime()  （豆包端到端实时音视频模型 1.0，支持摄像头画面输入）
  凭据：SeedDuplex/SeedRealtime 都用 VOLCENGINE_REALTIME_API_KEY（或旧版
  VOLCENGINE_REALTIME_APP_ID + VOLCENGINE_REALTIME_ACCESS_TOKEN）。

用法：python3 patch_volcengine.py /app/repo
"""

from __future__ import annotations

import pathlib
import re
import sys

ARK_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
ARK_MODEL = "doubao-seed-2-0-lite-260428"  # 火山方舟控制台已开通模型；可用环境变量 VOLCENGINE_LLM_MODEL 覆盖
KEEP = {"temperature", "top_p", "parallel_tool_calls"}

LLM_PATTERNS = [
    re.compile(r"\bopenai\.LLM(?:\.[A-Za-z_0-9]+)?\s*\("),
    re.compile(r"\binference\.LLM\s*\("),
    re.compile(r"\bgoogle\.LLM\s*\("),
]
STT_PATTERNS = [
    re.compile(r"\bdeepgram\.STT(?:\.[A-Za-z_0-9]+)?\s*\("),
    re.compile(r"\binference\.STT\s*\("),
    re.compile(r"\bgladia\.STT\s*\("),
    re.compile(r"\bspeechmatics\.STT\s*\("),
]
TTS_PATTERNS = [
    re.compile(r"\bcartesia\.TTS\s*\("),
    re.compile(r"\belevenlabs\.TTS\s*\("),
    re.compile(r"\binworld\.TTS\s*\("),
    re.compile(r"\bopenai\.TTS\s*\("),
    re.compile(r"\brime\.TTS\s*\("),
    re.compile(r"\bplayai\.TTS\s*\("),
    re.compile(r"\binference\.TTS\s*\("),
]
CHATOPENAI = re.compile(r"\bChatOpenAI\s*\(")
REALTIME_DUPLEX_PATTERNS = [
    re.compile(r"\bopenai\.realtime\.RealtimeModel\s*\("),
    re.compile(r"\baws\.realtime\.RealtimeModel\s*\("),
]
REALTIME_VISION_PATTERNS = [
    re.compile(r"\bgoogle\.beta\.realtime\.RealtimeModel\s*\("),
]


def scan_call(text: str, i: int) -> int:
    """从 '(' 开始找到配对的 ')' 下标（跳过字符串/注释）；失败返回 -1。"""
    depth, quote, triple = 0, "", False
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if triple:
                if text.startswith(quote * 3, i):
                    i += 3
                    quote, triple = "", False
                    continue
                i += 1
                continue
            if c == quote or c == "\n":
                quote = ""
            i += 1
            continue
        if c == "#":
            nl = text.find("\n", i)
            i = len(text) if nl < 0 else nl + 1
            continue
        if c in "\"'":
            if text.startswith(c * 3, i):
                quote, triple, i = c, True, i + 3
            else:
                quote, i = c, i + 1
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def split_args(args: str) -> list[str]:
    """按顶层逗号切分参数。"""
    parts, cur, depth, quote, triple, i = [], [], 0, "", False, 0
    while i < len(args):
        c = args[i]
        if quote:
            if c == "\\":
                cur.append(args[i : i + 2])
                i += 2
                continue
            if triple and args.startswith(quote * 3, i):
                cur.append(quote * 3)
                quote, triple, i = "", False, i + 3
                continue
            if not triple and c == quote:
                quote = ""
            cur.append(c)
            i += 1
            continue
        if c in "\"'":
            if args.startswith(c * 3, i):
                quote, triple = c, True
                cur.append(c * 3)
                i += 3
            else:
                quote, cur, i = c, cur + [c], i + 1
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c == "," and depth == 0:
            parts.append("".join(cur))
            cur, i = [], i + 1
            continue
        cur.append(c)
        i += 1
    if "".join(cur).strip():
        parts.append("".join(cur))
    return parts


def kept_kwargs(args: str) -> str:
    out = []
    for part in split_args(args):
        m = re.match(r"^\s*([A-Za-z_][A-Za-z_0-9]*)\s*=", part)
        if m and m.group(1) in KEEP:
            out.append(part.strip())
    return "".join(", " + k for k in out)


def has_volcengine_import(src: str) -> bool:
    for m in re.finditer(
        r"^[ \t]*from[ \t]+livekit\.plugins[ \t]+import[ \t]+(?:\([^)]*\)|[^\n]*)",
        src,
        re.M | re.S,
    ):
        if re.search(r"\bvolcengine\b", m.group(0)):
            return True
    return bool(
        re.search(r"^[ \t]*from[ \t]+livekit\.plugins\.volcengine[ \t]+import", src, re.M)
        or re.search(r"^[ \t]*import[ \t]+livekit\.plugins\.volcengine\b", src, re.M)
    )


def insert_line(src: str, line: str) -> str:
    """把 import 插到模块 docstring 与 __future__ import 之后。"""
    lines = src.splitlines(keepends=True)
    i = 0
    while i < len(lines) and (lines[i].lstrip().startswith("#") or not lines[i].strip()):
        i += 1
    if i < len(lines):
        for q in ('"""', "'''", '"', "'"):
            s = lines[i].lstrip()
            if s.startswith(q):
                rest = s[len(q) :]
                i += 1
                if q not in rest:
                    while i < len(lines) and q not in lines[i]:
                        i += 1
                    i += 1
                break
    while i < len(lines):
        if not lines[i].strip() or lines[i].lstrip().startswith("#"):
            i += 1
            continue
        if re.match(r"^[ \t]*from[ \t]+__future__[ \t]+import", lines[i]):
            if lines[i].count("(") > lines[i].count(")"):
                while i < len(lines) and ")" not in lines[i]:
                    i += 1
            i += 1
            continue
        break
    lines.insert(i, line + "\n")
    return "".join(lines)


def patch_source(src: str) -> tuple[str, dict[str, int]]:
    edits: list[tuple[int, int, str]] = []
    counts = {"llm": 0, "stt": 0, "tts": 0, "realtime": 0}
    for pat in LLM_PATTERNS:
        for m in pat.finditer(src):
            close_idx = scan_call(src, m.end() - 1)
            if close_idx < 0:
                continue
            args = src[m.end() : close_idx]
            repl = f'volcengine.LLM(model=os.environ.get("VOLCENGINE_LLM_MODEL", "{ARK_MODEL}")' + kept_kwargs(args) + ")"
            edits.append((m.start(), close_idx + 1, repl))
            counts["llm"] += 1
    for pat in STT_PATTERNS:
        for m in pat.finditer(src):
            close_idx = scan_call(src, m.end() - 1)
            if close_idx < 0:
                continue
            edits.append((m.start(), close_idx + 1, "volcengine.STT()"))
            counts["stt"] += 1
    for pat in TTS_PATTERNS:
        for m in pat.finditer(src):
            close_idx = scan_call(src, m.end() - 1)
            if close_idx < 0:
                continue
            edits.append((m.start(), close_idx + 1, "volcengine.TTS()"))
            counts["tts"] += 1
    for m in CHATOPENAI.finditer(src):
        close_idx = scan_call(src, m.end() - 1)
        if close_idx < 0:
            continue
        repl = (
            f'ChatOpenAI(model=os.environ.get("VOLCENGINE_LLM_MODEL", "{ARK_MODEL}"), base_url="{ARK_BASE_URL}", '
            'api_key=os.environ.get("VOLCENGINE_LLM_API_KEY")'
            + kept_kwargs(src[m.end() : close_idx])
            + ")"
        )
        edits.append((m.start(), close_idx + 1, repl))
        counts["llm"] += 1
    for pat in REALTIME_DUPLEX_PATTERNS:
        for m in pat.finditer(src):
            close_idx = scan_call(src, m.end() - 1)
            if close_idx < 0:
                continue
            edits.append((m.start(), close_idx + 1, "volcengine.SeedDuplex()"))
            counts["realtime"] += 1
    for pat in REALTIME_VISION_PATTERNS:
        for m in pat.finditer(src):
            close_idx = scan_call(src, m.end() - 1)
            if close_idx < 0:
                continue
            edits.append((m.start(), close_idx + 1, "volcengine.SeedRealtime()"))
            counts["realtime"] += 1
    if not edits:
        return src, counts
    edits.sort(key=lambda e: e[0])
    merged: list[tuple[int, int, str]] = []
    for start, end, repl in edits:
        if merged and start < merged[-1][1]:
            continue
        merged.append((start, end, repl))
    out = src
    for start, end, repl in reversed(merged):
        out = out[:start] + repl + out[end:]
    if "volcengine." in out and not has_volcengine_import(out):
        out = insert_line(out, "from livekit.plugins import volcengine  # pae: volcengine plugin")
    if ("VOLCENGINE_LLM_MODEL" in out or "ChatOpenAI(" in out) and not re.search(
        r"^[ \t]*(import[ \t]+os\b|from[ \t]+os[ \t]+import)", out, re.M
    ):
        out = insert_line(out, "import os  # pae: VOLCENGINE_LLM_API_KEY")
    return out, counts


def main() -> int:
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/app/repo")
    changed = 0
    total = {"llm": 0, "stt": 0, "tts": 0, "realtime": 0}
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if rel.parts and rel.parts[0] == "pae":
            continue
        if any(p in (".venv", "venv", "node_modules", ".git") for p in rel.parts):
            continue
        try:
            src = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        new, counts = patch_source(src)
        if any(counts.values()):
            path.write_text(new, encoding="utf-8")
            changed += 1
            for k in total:
                total[k] += counts[k]
    print(
        f"patch_volcengine: llm={total['llm']} stt={total['stt']} tts={total['tts']} realtime={total['realtime']} "
        f"in {changed} files -> volcengine (ark {ARK_MODEL}, override VOLCENGINE_LLM_MODEL)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
