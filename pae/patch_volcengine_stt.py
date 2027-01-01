#!/usr/bin/env python3
"""给已安装的 livekit-plugins-volcengine 的 STT 增加新版控制台 API Key 鉴权。

livekit-plugins-volcengine 1.9.5.post1 的 STT 只支持旧版控制台鉴权
（X-Api-App-Key = VOLCENGINE_STT_APP_ID，X-Api-Access-Key = VOLCENGINE_STT_ACCESS_TOKEN），
在新版控制台只提供 API Key 时会返回 401。新版控制台的流式语音识别握手只需要：

    X-Api-Key: <API Key>
    X-Api-Resource-Id: <资源ID，默认保持原有取值，可用 VOLCENGINE_STT_RESOURCE_ID 覆盖>
    X-Api-Connect-Id / X-Api-Request-Id

本脚本把 STTOptions.get_ws_header 改成：
  1. 若设置了 VOLCENGINE_STT_API_KEY（未设置时回退到 VOLCENGINE_TTS_API_KEY，同一把新版控制台 API Key 通常也可用于 TTS），
     发送 X-Api-Key，不再要求 APP_ID / ACCESS_TOKEN；
  2. 否则保持旧版 X-Api-App-Key + X-Api-Access-Key 行为；
  3. X-Api-Resource-Id 优先取 STT(resource_id=...)，其次 VOLCENGINE_STT_RESOURCE_ID，再按原逻辑取默认值。

用法：python3 patch_volcengine_stt.py
"""
from __future__ import annotations

import pathlib
import sys


OLD_FUNC = '''    def get_ws_header(self, reqid: str | None = None) -> dict[str, str]:
        header = {}
        if reqid is None:
            reqid = utils.shortuuid()
        if self.resource_id is not None:
            header["X-Api-Resource-Id"] = self.resource_id
        elif self.source_type == "duration":
            header["X-Api-Resource-Id"] = "volc.bigasr.sauc.duration"
        else:
            header["X-Api-Resource-Id"] = "volc.bigasr.sauc.concurrent"
        if self.app_id is None:
            self.app_id = os.environ.get("VOLCENGINE_STT_APP_ID", None)
            if self.app_id is None:
                raise ValueError("VOLCENGINE_STT_APP_ID is not set")
        if self.access_token is None:
            self.access_token = os.environ.get("VOLCENGINE_STT_ACCESS_TOKEN", None)
            if self.access_token is None:
                raise ValueError("VOLCENGINE_STT_ACCESS_TOKEN is not set")
        header["X-Api-Access-Key"] = self.access_token
        header["X-Api-App-Key"] = self.app_id
        header["X-Api-Connect-Id"] = reqid
        header["X-Api-Request-Id"] = reqid
        return header
'''

NEW_FUNC = '''    def get_ws_header(self, reqid: str | None = None) -> dict[str, str]:
        header = {}
        if reqid is None:
            reqid = utils.shortuuid()
        resource_id = self.resource_id or os.environ.get("VOLCENGINE_STT_RESOURCE_ID")
        if resource_id:
            header["X-Api-Resource-Id"] = resource_id
        elif self.source_type == "duration":
            header["X-Api-Resource-Id"] = "volc.bigasr.sauc.duration"
        else:
            header["X-Api-Resource-Id"] = "volc.bigasr.sauc.concurrent"
        # 新版控制台：只需 X-Api-Key（优先 VOLCENGINE_STT_API_KEY，回退 VOLCENGINE_TTS_API_KEY）
        api_key = (
            os.environ.get("VOLCENGINE_STT_API_KEY")
            or os.environ.get("VOLCENGINE_TTS_API_KEY")
            or ""
        ).strip()
        if api_key:
            header["X-Api-Key"] = api_key
        else:
            # 旧版控制台：X-Api-App-Key + X-Api-Access-Key
            if self.app_id is None:
                self.app_id = os.environ.get("VOLCENGINE_STT_APP_ID", None)
                if self.app_id is None:
                    raise ValueError(
                        "VOLCENGINE_STT_API_KEY is not set (and VOLCENGINE_STT_APP_ID is not set)"
                    )
            if self.access_token is None:
                self.access_token = os.environ.get("VOLCENGINE_STT_ACCESS_TOKEN", None)
                if self.access_token is None:
                    raise ValueError(
                        "VOLCENGINE_STT_API_KEY is not set (and VOLCENGINE_STT_ACCESS_TOKEN is not set)"
                    )
            header["X-Api-Access-Key"] = self.access_token
            header["X-Api-App-Key"] = self.app_id
        header["X-Api-Connect-Id"] = reqid
        header["X-Api-Request-Id"] = reqid
        return header
'''


def _find_stt_file() -> pathlib.Path | None:
    """定位已安装的 livekit/plugins/volcengine/stt.py（不导入模块，避免拉起 livekit.agents 依赖）。"""
    import site

    candidates: list[str] = []
    try:
        candidates.extend(site.getsitepackages())
    except Exception:
        pass
    try:
        candidates.append(site.getusersitepackages())
    except Exception:
        pass
    for base in candidates:
        p = pathlib.Path(base) / "livekit" / "plugins" / "volcengine" / "stt.py"
        if p.is_file():
            return p
    for base in sys.path:
        if not base:
            continue
        p = pathlib.Path(base) / "livekit" / "plugins" / "volcengine" / "stt.py"
        if p.is_file():
            return p
    return None


def main() -> int:
    path = _find_stt_file()
    if path is None:
        print(
            "patch_volcengine_stt: livekit/plugins/volcengine/stt.py not found "
            "(is livekit-plugins-volcengine installed?)",
            file=sys.stderr,
        )
        return 1
    text = path.read_text(encoding="utf-8")
    if "X-Api-Key" in text and "VOLCENGINE_STT_API_KEY" in text:
        print(f"patch_volcengine_stt: already patched ({path})")
        return 0
    if OLD_FUNC not in text:
        print(
            f"patch_volcengine_stt: expected get_ws_header source not found in {path}; "
            "plugin version may have changed",
            file=sys.stderr,
        )
        return 1
    path.write_text(text.replace(OLD_FUNC, NEW_FUNC, 1), encoding="utf-8")
    print(f"patch_volcengine_stt: patched {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
