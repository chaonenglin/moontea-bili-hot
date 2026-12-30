"""Build the existing two-page feed and a ten-page feed from one snapshot."""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bili_world.hot_server import BiliHotGateway  # noqa: E402

MAX_ITEMS = 60
PAGE_SIZE = 20
LEGACY = (4, 3, 384, 216)
LARGE = (6, 10, 320, 180)


async def popular(get_page, count: int) -> list[dict]:
    if not 1 <= count <= MAX_ITEMS:
        raise ValueError("Expected 1 to 60 items")
    rows = []
    seen = set()
    # Bound the work even if upstream pages overlap or repeat.
    for page in range(1, (count + PAGE_SIZE - 1) // PAGE_SIZE + 3):
        batch = await get_page(page)
        previous = len(rows)
        for item in batch:
            key = item.get("bvid", "")
            if not isinstance(key, str) or not re.fullmatch(r"BV1[A-Za-z0-9]{9}", key):
                continue
            if key in seen or not str(item.get("title") or "").strip():
                continue
            seen.add(key)
            rows.append({**item, "rank": len(rows) + 1})
            if len(rows) == count:
                return rows
        if len(rows) == previous:
            break
    raise RuntimeError(f"Found only {len(rows)} of {count} distinct videos. Keeping previous snapshot.")


async def poster(gateway, url: str, sem: asyncio.Semaphore) -> bytes | None:
    uri = urlsplit(url)
    if (uri.scheme != "https" or uri.username or uri.password or uri.port is not None
            or not (uri.hostname or "").endswith((".hdslb.com", ".biliimg.com"))):
        return None
    data = await gateway._download_poster(url, sem)
    if not data:
        return None
    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.width * im.height > 16777216:
                return None
            im.verify()
        return data
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None


def render(rows, posters, layout, timestamp):
    cols, lines, width, height = layout
    count = min(cols * lines, len(rows))
    if not count or len(rows) != len(posters):
        raise ValueError("Posters and rows must be aligned")
    tiles = BiliHotGateway(sheet_cols=cols, sheet_rows=lines, tile_width=width, tile_height=height)
    sheet = tiles._build_sheet(posters[:count])
    public = [{k: v for k, v in item.items() if k != "pic"} for item in rows[:count]]
    doc = {
        "ok": True, "updated_at": timestamp // 1000, "updated_at_ms": timestamp,
        "source": "bilibili/popular", "count": count, "items": public,
        "columns": cols, "rows": lines, "tile_width": width, "tile_height": height,
    }
    payload = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(payload) > 100000 or len(sheet) > 4 * 1024 * 1024:
        raise ValueError("Oversize hot payload")
    return payload, sheet


async def build(out_dir: Path, limit: int) -> None:
    gateway = BiliHotGateway(refresh_interval=300)
    try:
        await gateway.start()
        rows = await popular(gateway.snapshot_page, limit)
        timestamp = int(time.time() * 1000)
        sem = asyncio.Semaphore(4)
        graphics = await asyncio.gather(*(poster(gateway, row["pic"], sem) for row in rows))
    finally:
        await gateway.close()
    coverage = sum(bool(x) for x in graphics)
    print(f"Fetched {len(rows)} unique videos and {coverage} valid covers")
    if coverage < len(rows) * 0.9:
        raise RuntimeError("Cover service unavailable. Keeping previous snapshot.")
    # Both boards use the same ordered list. Preserve the old 4x3 UV layout.
    outputs = {}
    for suffix, layout in [("", LEGACY), ("60", LARGE)]:
        data, image = render(rows, graphics, layout, timestamp)
        outputs[f"api/hot{suffix}.json"] = data
        outputs[f"hot/sheet{suffix}.jpg"] = image
    outputs[".nojekyll"] = b""
    outputs["index.html"] = f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>月洄茶屋 · B 站综合热门</title>
<style>body{{margin:0 auto;padding:24px;max-width:960px;font:16px/1.65 system-ui;color:#edf1fa;background:#111829}}a{{color:#9ecdfc}} img{{width:100%;border-radius:14px}} h1{{font-size:24px}}</style>
<h1>月洄茶屋 · B 站综合热门</h1>
<p>{len(rows)} 条 · 每页 6 条 · 更新于 <time>{time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(timestamp/1000))}</time></p>
<p><a href="api/hot60.json">完整榜单</a> · <a href="hot/sheet60.jpg">完整封面图</a> · <a href="api/hot.json">旧版榜单</a> · <a href="hot/sheet.jpg">旧版封面图</a></p>
<img src="hot/sheet60.jpg" width="1920" alt="按热门榜单顺序排列的视频封面"></html>
""".encode("utf-8")
    for name, contents in outputs.items():
        path = out_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
        print(f"Wrote {path} ({len(contents)} bytes)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="public")
    parser.add_argument("--limit", type=int, default=MAX_ITEMS)
    args = parser.parse_args()
    asyncio.run(build(ROOT / args.out, args.limit))
