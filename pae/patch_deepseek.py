#!/usr/bin/env python3
"""把上游 python-agents-examples 的对话 LLM 统一换成 DeepSeek（deepseek-flash）。

构建阶段在 /app/repo 上做确定性替换：
  openai.LLM(...) / openai.LLM.with_xxx(...) / inference.LLM(...) / google.LLM(...)
      -> openai.LLM.with_deepseek(model="deepseek-flash")
  langchain_openai.ChatOpenAI(...)
      -> ChatOpenAI(model="deepseek-flash", base_url="https://api.deepseek.com/v1",
                    api_key=os.environ.get("DEEPSEEK_API_KEY"))
只保留 temperature / top_p / parallel_tool_calls，其余参数（model、client、provider、
extra_kwargs 等）丢弃。DeepSeek key 走环境变量 DEEPSEEK_API_KEY。
不改 RealtimeModel（语音到语音）以及 STT/TTS 插件：DeepSeek 没有这类模型。
用法：python3 patch_deepseek.py /app/repo
"""

from __future__ import annotations

import pathlib
import re
import sys

MODEL = "deepseek-flash"
BASE_URL = "https://api.deepseek.com/v1"
KEEP = {"temperature", "top_p", "parallel_tool_calls"}

LLM_PATTERNS = [
    re.compile(r"\bopenai\.LLM(?:\.with_[A-Za-z_0-9]+)?\s*\("),
    re.compile(r"\binference\.LLM\s*\("),
    re.compile(r"\bgoogle\.LLM\s*\("),
]
CHATOPENAI = re.compile(r"\bChatOpenAI\s*\(")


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


def has_openai_import(src: str) -> bool:
    for m in re.finditer(
        r"^[ \t]*from[ \t]+livekit\.plugins[ \t]+import[ \t]+(?:\([^)]*\)|[^\n]*)",
        src,
        re.M | re.S,
    ):
        if re.search(r"\bopenai\b", m.group(0)):
            return True
    return bool(
        re.search(r"^[ \t]*from[ \t]+livekit\.plugins\.openai[ \t]+import", src, re.M)
        or re.search(r"^[ \t]*import[ \t]+livekit\.plugins\.openai\b", src, re.M)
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


def patch_source(src: str) -> tuple[str, int]:
    edits: list[tuple[int, int, str]] = []
    for pat in LLM_PATTERNS:
        for m in pat.finditer(src):
            open_idx = m.end() - 1
            close_idx = scan_call(src, open_idx)
            if close_idx < 0:
                continue
            repl = (
                f'openai.LLM.with_deepseek(model="{MODEL}"'
                + kept_kwargs(src[open_idx + 1 : close_idx])
                + ")"
            )
            edits.append((m.start(), close_idx + 1, repl))
    for m in CHATOPENAI.finditer(src):
        open_idx = m.end() - 1
        close_idx = scan_call(src, open_idx)
        if close_idx < 0:
            continue
        repl = (
            f'ChatOpenAI(model="{MODEL}", base_url="{BASE_URL}", '
            'api_key=os.environ.get("DEEPSEEK_API_KEY")'
            + kept_kwargs(src[open_idx + 1 : close_idx])
            + ")"
        )
        edits.append((m.start(), close_idx + 1, repl))
    if not edits:
        return src, 0
    edits.sort(key=lambda e: e[0])
    merged: list[tuple[int, int, str]] = []
    for start, end, repl in edits:
        if merged and start < merged[-1][1]:
            continue
        merged.append((start, end, repl))
    out = src
    for start, end, repl in reversed(merged):
        out = out[:start] + repl + out[end:]
    if "openai.LLM.with_deepseek" in out and not has_openai_import(out):
        out = insert_line(out, "from livekit.plugins import openai  # pae: DeepSeek LLM")
    if "ChatOpenAI(" in out and not re.search(
        r"^[ \t]*(import[ \t]+os\b|from[ \t]+os[ \t]+import)", out, re.M
    ):
        out = insert_line(out, "import os  # pae: DeepSeek API key")
    return out, len(merged)


def main() -> int:
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/app/repo")
    changed = replacements = 0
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
        new, n = patch_source(src)
        if n:
            path.write_text(new, encoding="utf-8")
            changed += 1
            replacements += n
    print(f"patch_deepseek: {replacements} call sites in {changed} files -> {MODEL}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
