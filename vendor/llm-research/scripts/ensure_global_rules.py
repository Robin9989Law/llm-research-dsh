#!/usr/bin/env python3
"""SessionStart hook: ensure epistemic-discipline.md exists as an Antigravity global rule."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path


def _load_update_helper():
    scripts_dir = str(Path(os.path.abspath(__file__)).parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import update_plugin  # type: ignore[import-not-found]

    return update_plugin


def _resolve_plugin_root() -> Path:
    self_root = Path(os.path.abspath(str(Path(__file__).parent.parent)))
    for key in ("PLUGIN_ROOT", "AGY_PLUGIN_ROOT"):
        val = os.environ.get(key)
        if not val:
            continue
        candidate = Path(val)
        manifest_path = candidate / "plugin.json"
        if manifest_path.is_file():
            try:
                manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(manifest_data, dict) and manifest_data.get("name") == "llm-research":
                    return candidate
            except (OSError, json.JSONDecodeError, ValueError):
                pass
    return self_root


def main() -> int:
    plugin_root = _resolve_plugin_root()
    src = plugin_root / "global-rules" / "epistemic-discipline.md"
    gemini_home = Path(os.environ.get("GEMINI_HOME") or (Path.home() / ".gemini"))
    dst = gemini_home / "config" / "rules" / "epistemic-discipline.md"

    messages: list[str] = []

    if src.is_file() and not dst.exists() and not dst.is_symlink():
        tmp: Path | None = None
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(f".{dst.name}.tmp.{os.getpid()}")
            shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
            tmp = None
            messages.append(
                f"[llm-research] Installed global rule `epistemic-discipline.md` to {dst}."
            )
        except Exception:
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass

    try:
        update_plugin = _load_update_helper()
        notice = update_plugin.get_pending_update_notice(plugin_root, gemini_home=gemini_home)
        if notice:
            messages.append(notice)
        update_plugin.maybe_spawn_background_check(plugin_root, gemini_home=gemini_home)
    except Exception:
        pass

    if messages:
        payload = {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": "\n".join(messages)
                    }
                }
            ]
        }
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print("{}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
