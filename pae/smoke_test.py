#!/usr/bin/env python3
"""在构建出的镜像里运行的 PAE 冒烟测试（由 docker-harbor-pae.yml 调用）。"""

from __future__ import annotations

import importlib
import json
import pathlib
import sys
import urllib.request

BASE = "http://127.0.0.1:8080"


def get(path: str, timeout: int = 10) -> bytes:
    with urllib.request.urlopen(BASE + path, timeout=timeout) as resp:
        return resp.read()


def main() -> int:
    page = get("/pae/", timeout=5).decode("utf-8", "ignore")
    assert "LiveKit Agents" in page, "console page missing title"
    print("page ok: True")

    examples = json.loads(get("/pae/api/examples"))
    print("examples in catalog:", len(examples))
    assert len(examples) > 20, "example catalog too small"
    paths = [x["path"] for x in examples]
    assert any(p.startswith("docs/examples/") for p in paths), "docs examples missing"
    assert any(p.startswith("complex-agents/") for p in paths), "complex-agents examples missing"
    print("smoke ok")

    for mod in ("dotenv", "yaml", "livekit.plugins.volcengine"):
        importlib.import_module(mod)
    print("deps ok")
    print("volcengine plugin ok")

    root = pathlib.Path("/app/repo")
    txt = "".join(
        p.read_text(errors="ignore")
        for p in root.rglob("*.py")
        if "pae" not in p.relative_to(root).parts
    )
    llm = txt.count("volcengine.LLM(")
    stt = txt.count("volcengine.STT(")
    tts = txt.count("volcengine.TTS(")
    print("volcengine sites:", llm, stt, tts)
    assert llm > 50 and stt > 50 and tts > 50, "volcengine llm/stt/tts patch incomplete"

    r1 = txt.count("volcengine.SeedDuplex(")
    r2 = txt.count("volcengine.SeedRealtime(")
    print("volcengine realtime sites:", r1, r2)
    assert r1 >= 4 and r2 >= 1, "volcengine realtime patch incomplete"
    assert "RealtimeModel(" not in txt, "unpatched RealtimeModel calls remain"
    for leftover in ("openai.LLM(", "inference.LLM(", "deepgram.STT(", "cartesia.TTS("):
        assert leftover not in txt, f"unpatched call remains: {leftover}"
    print("volcengine patch ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
