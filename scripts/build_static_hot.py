"""Generate static files for GitHub Pages (no always-on server required).

Outputs:
  public/api/hot.json    - compact hot feed for Udon
  public/hot/sheet.jpg   - 4x3 poster wall for VRCImageDownloader
  public/index.html      - tiny status page
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bili_world.hot_server import BiliHotGateway  # noqa: E402


async def build(out_dir: Path, limit: int) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "api").mkdir(parents=True, exist_ok=True)
    (out_dir / "hot").mkdir(parents=True, exist_ok=True)

    gateway = BiliHotGateway(refresh_interval=15.0)
    await gateway.start()
    try:
        state = await gateway.get_hot(limit)
        if not state.get("ok"):
            raise RuntimeError(state.get("error") or "hot feed unavailable")
        payload = {
            "ok": True,
            "updated_at": state["updated_at"],
            "updated_at_ms": state["updated_at_ms"],
            "source": "bilibili/popular",
            "count": state["count"],
            "items": state["items"],
        }
        hot_path = out_dir / "api" / "hot.json"
        hot_path.write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        print(f"wrote {hot_path} ({hot_path.stat().st_size} bytes, {len(payload['items'])} items)")

        sheet = await gateway.get_sheet(limit)
        if sheet is None:
            print("warning: poster sheet unavailable this run; keeping old file if present")
        else:
            sheet_path = out_dir / "hot" / "sheet.jpg"
            sheet_path.write_bytes(sheet)
            print(f"wrote {sheet_path} ({len(sheet)} bytes)")

        index = f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VRC Bili Hot</title>
<body style="font:16px/1.7 system-ui;background:#0b1020;color:#e7ecf5;padding:32px;max-width:760px;margin:auto">
<h1>VRC Bili Hot（静态快照）</h1>
<p>本页由 GitHub Actions 定时生成，不需要常驻服务器。世界内固定地址：</p>
<ul>
<li><a style="color:#8fc2ff" href="api/hot.json">api/hot.json</a>（updated_at: {state["updated_at"]}）</li>
<li><a style="color:#8fc2ff" href="hot/sheet.jpg">hot/sheet.jpg</a></li>
</ul>
<img src="hot/sheet.jpg" alt="poster sheet" style="max-width:100%;border-radius:10px">
</body></html>
"""
        (out_dir / "index.html").write_text(index, encoding="utf-8")
        (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    finally:
        await gateway.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="public")
    parser.add_argument("--limit", type=int, default=12)
    args = parser.parse_args()
    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    asyncio.run(build(out_dir, args.limit))


if __name__ == "__main__":
    main()
