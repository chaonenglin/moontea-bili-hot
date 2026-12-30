from __future__ import annotations

import argparse
import asyncio
import html
import io
import json
import logging
import random
import re
import time
from typing import Any

import aiohttp
from aiohttp import web
from PIL import Image, ImageDraw, ImageFont, ImageOps


LOG = logging.getLogger("bili_hot")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)
HOME_URL = "https://www.bilibili.com/"
HOT_REFERER = "https://www.bilibili.com/v/popular/all"
POPULAR_API = "https://api.bilibili.com/x/web-interface/popular"
SPI_API = "https://api.bilibili.com/x/frontend/finger/spi"
RISK_HTTP_STATUS = {412, 429, 503}
RISK_BIZ_CODES = {-352, -412, -509, -799}
TAG_RE = re.compile(r"<[^>]+>")


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _clean_text(value: Any, limit: int) -> str:
    text = html.unescape(TAG_RE.sub("", str(value or "")))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _https_image(url: str) -> str:
    url = str(url or "").strip()
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("http://"):
        return "https://" + url[len("http://") :]
    return url


class BiliHotGateway:
    """Keeps one anonymous browser-like Bilibili session and serves a compact hot feed.

    The VRChat world never talks to Bilibili. It only polls this gateway's fixed URL.
    """

    def __init__(
        self,
        refresh_interval: float = 15.0,
        timeout: float = 15.0,
        sheet_cols: int = 4,
        sheet_rows: int = 3,
        tile_width: int = 384,
        tile_height: int = 216,
    ) -> None:
        self.refresh_interval = max(5.0, float(refresh_interval))
        self.timeout = timeout
        self.sheet_cols = sheet_cols
        self.sheet_rows = sheet_rows
        self.tile_width = tile_width
        self.tile_height = tile_height

        self._session: aiohttp.ClientSession | None = None
        self._cookies: dict[str, str] = {}
        self._cookie_lock = asyncio.Lock()
        self._fetch_lock = asyncio.Lock()
        self._cache: dict[str, Any] | None = None
        self._cache_updated = 0.0
        self._last_error = ""
        self._last_attempt = 0.0
        self._sheet_bytes: bytes | None = None
        self._sheet_key: tuple[str, ...] = ()
        self._sheet_lock = asyncio.Lock()
        self._closed = False

    # ---------- lifecycle ----------

    async def start(self) -> None:
        self._session = aiohttp.ClientSession(
            trust_env=True,
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=self.timeout, connect=8.0, sock_read=12.0),
            headers={
                "User-Agent": USER_AGENT,
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                "Connection": "keep-alive",
            },
        )
        await self.refresh_session()
        try:
            await self.refresh_hot()
        except Exception as exc:
            LOG.warning("initial hot fetch failed: %s", exc)

    async def close(self) -> None:
        self._closed = True
        if self._session is not None:
            await self._session.close()
            self._session = None

    # ---------- Bilibili browser-like session ----------

    def _cookie_header(self) -> str:
        return "; ".join(f"{key}={value}" for key, value in self._cookies.items())

    async def refresh_session(self) -> None:
        """Obtain anonymous device cookies the same way a normal web visit does."""
        assert self._session is not None
        async with self._cookie_lock:
            fresh: dict[str, str] = {}
            try:
                async with self._session.get(
                    HOME_URL,
                    headers={
                        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                        "Referer": "https://www.bilibili.com/",
                    },
                ) as response:
                    for name, cookie in response.cookies.items():
                        fresh[name] = cookie.value
            except Exception as exc:
                LOG.warning("homepage cookie bootstrap failed: %s", exc)

            try:
                async with self._session.get(
                    SPI_API,
                    headers={
                        "Accept": "application/json, text/plain, */*",
                        "Origin": "https://www.bilibili.com",
                        "Referer": HOME_URL,
                    },
                ) as response:
                    payload = await response.json(content_type=None)
                    data = payload.get("data") or {}
                    if payload.get("code") == 0 and data.get("b_3") and data.get("b_4"):
                        fresh["buvid3"] = str(data["b_3"])
                        fresh["buvid4"] = str(data["b_4"])
            except Exception as exc:
                LOG.warning("finger/spi cookie bootstrap failed: %s", exc)

            if not fresh.get("buvid3"):
                raise RuntimeError("could not obtain buvid3 from Bilibili")
            fresh.setdefault("b_nut", str(int(time.time())))
            fresh.setdefault("b_lsid", f"{random.randrange(16**8):08X}_{int(time.time() * 1000):X}")
            self._cookies = fresh
            LOG.info("Bilibili anonymous session refreshed (cookies: %s)", ", ".join(fresh))

    def _api_headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json, text/plain, */*",
            "Origin": "https://www.bilibili.com",
            "Referer": HOT_REFERER,
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-site",
            "Sec-CH-UA": '"Chromium";v="131", "Microsoft Edge";v="131", "Not_A Brand";v="24"',
            "Sec-CH-UA-Mobile": "?0",
            "Sec-CH-UA-Platform": '"Windows"',
            "Cookie": self._cookie_header(),
        }

    async def _fetch_popular_page(self, page: int = 1) -> list[dict[str, Any]]:
        assert self._session is not None
        if not self._cookies.get("buvid3"):
            await self.refresh_session()

        last_error = "unknown error"
        for attempt in range(2):
            try:
                async with self._session.get(
                    POPULAR_API,
                    params={"pn": str(page), "ps": "20"},
                    headers=self._api_headers(),
                ) as response:
                    status = response.status
                    text = await response.text()
            except Exception as exc:
                last_error = f"network: {exc}"
                if attempt == 0:
                    await asyncio.sleep(0.6)
                    continue
                break

            if status in RISK_HTTP_STATUS:
                last_error = f"HTTP {status} risk-control response"
                LOG.warning("hot API returned %s (attempt %d); renewing session", status, attempt + 1)
                if attempt == 0:
                    await self.refresh_session()
                    await asyncio.sleep(1.0 + random.random())
                    continue
                break
            if status != 200:
                last_error = f"HTTP {status}"
                break

            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                last_error = "response was not JSON (possibly an HTML risk page)"
                if attempt == 0:
                    await self.refresh_session()
                    await asyncio.sleep(1.0 + random.random())
                    continue
                break

            code = _int(payload.get("code"))
            if code in RISK_BIZ_CODES:
                last_error = f"Bilibili error code {code}: {payload.get('message', '')}"
                LOG.warning("%s (attempt %d); renewing session", last_error, attempt + 1)
                if attempt == 0:
                    await self.refresh_session()
                    await asyncio.sleep(1.0 + random.random())
                    continue
                break
            if code != 0:
                last_error = f"Bilibili error code {code}: {payload.get('message', '')}"
                break

            raw_list = (payload.get("data") or {}).get("list") or []
            if not isinstance(raw_list, list) or not raw_list:
                last_error = "popular list was empty"
                break
            return raw_list
        raise RuntimeError(last_error)

    # ---------- normalized feed ----------

    def _normalize(self, raw_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for rank, raw in enumerate(raw_list, start=1):
            owner = raw.get("owner") or {}
            stat = raw.get("stat") or {}
            items.append(
                {
                    "rank": rank,
                    "bvid": str(raw.get("bvid") or ""),
                    "title": _clean_text(raw.get("title"), 90),
                    "up": _clean_text(owner.get("name"), 30),
                    "tname": _clean_text(raw.get("tname"), 16),
                    "views": _int(stat.get("view")),
                    "likes": _int(stat.get("like")),
                    "danmaku": _int(stat.get("danmaku")),
                    "duration": _int(raw.get("duration")),
                    "pubdate": _int(raw.get("pubdate")),
                    "pic": _https_image(raw.get("pic") or raw.get("first_frame") or ""),
                }
            )
        return items

    async def refresh_hot(self) -> dict[str, Any]:
        async with self._fetch_lock:
            self._last_attempt = time.time()
            try:
                raw_list = await self._fetch_popular_page()
                items = self._normalize(raw_list)
                now = time.time()
                self._cache = {
                    "ok": True,
                    "updated_at": int(now),
                    "updated_at_ms": int(now * 1000),
                    "source": "bilibili/popular",
                    "items": items,
                }
                self._cache_updated = now
                self._last_error = ""
                self._sheet_bytes = None
                self._sheet_key = ()
                LOG.info("hot feed refreshed: %d items", len(items))
                return self._cache
            except Exception as exc:
                self._last_error = str(exc)
                LOG.error("hot refresh failed: %s", exc)
                raise

    async def get_hot(self, limit: int = 12) -> dict[str, Any]:
        now = time.time()
        if self._cache is None or now - self._cache_updated >= self.refresh_interval:
            try:
                await self.refresh_hot()
            except Exception:
                if self._cache is None:
                    return {
                        "ok": False,
                        "error": self._last_error or "hot feed unavailable",
                        "updated_at": 0,
                        "items": [],
                    }
        assert self._cache is not None
        items = self._cache["items"]
        limit = max(1, min(len(items), int(limit)))
        public_items = [
            {key: value for key, value in item.items() if key != "pic"}
            for item in items[:limit]
        ]
        return {
            "ok": True,
            "updated_at": self._cache["updated_at"],
            "updated_at_ms": self._cache["updated_at_ms"],
            "age": max(0.0, round(time.time() - self._cache_updated, 2)),
            "stale": bool(self._last_error),
            "ttl": self.refresh_interval,
            "count": len(public_items),
            "items": public_items,
        }

    async def snapshot_page(self, page: int) -> list[dict[str, Any]]:
        """Return normalized rows for a static export, including cover sources."""
        if page == 1:
            # start() already loaded the first page. Never fetch it twice.
            if self._cache is None:
                raise RuntimeError(self._last_error or "Popular feed unavailable")
            return self._cache["items"]
        return self._normalize(await self._fetch_popular_page(page))

    # ---------- poster contact sheet ----------

    async def _download_poster(self, url: str, sem: asyncio.Semaphore) -> bytes | None:
        if not url or self._session is None:
            return None
        async with sem:
            try:
                async with self._session.get(
                    url,
                    headers={
                        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                        "Referer": "https://www.bilibili.com/",
                    },
                ) as response:
                    if response.status != 200:
                        return None
                    # read() drains the whole body; StreamReader.read(n) may return a
                    # partial chunk and produce truncated JPEGs.
                    data = await response.read()
                    if len(data) > 8 * 1024 * 1024:
                        return None
                    return data
            except Exception as exc:
                LOG.debug("poster download failed for %s: %s", url, exc)
                return None

    def _build_sheet(self, poster_bytes: list[bytes | None]) -> bytes:
        cols, rows = self.sheet_cols, self.sheet_rows
        tw, th = self.tile_width, self.tile_height
        sheet = Image.new("RGB", (cols * tw, rows * th), (12, 16, 26))
        draw = ImageDraw.Draw(sheet)
        try:
            font = ImageFont.load_default(size=18)
        except TypeError:
            font = ImageFont.load_default()
        for index, data in enumerate(poster_bytes):
            if index >= cols * rows:
                break
            col, row = index % cols, index // cols
            x, y = col * tw, row * th
            if data:
                try:
                    with Image.open(io.BytesIO(data)) as image:
                        image = image.convert("RGB")
                        fitted = ImageOps.fit(
                            image,
                            (tw, th),
                            method=Image.Resampling.LANCZOS,
                            centering=(0.5, 0.42),
                        )
                        sheet.paste(fitted, (x, y))
                except Exception:
                    pass
            draw.text(
                (x + 8, y + 7),
                f"#{index + 1}",
                font=font,
                fill=(255, 255, 255),
                stroke_width=2,
                stroke_fill=(0, 0, 0),
            )
        output = io.BytesIO()
        sheet.save(output, format="JPEG", quality=80, optimize=True)
        return output.getvalue()

    async def get_sheet(self, count: int | None = None) -> bytes | None:
        max_count = self.sheet_cols * self.sheet_rows
        count = max(1, min(max_count, count or max_count))
        if self._cache is None or time.time() - self._cache_updated >= self.refresh_interval:
            try:
                await self.refresh_hot()
            except Exception:
                if self._cache is None:
                    return None
        async with self._sheet_lock:
            assert self._cache is not None
            items = self._cache["items"][:count]
            key = tuple(item["bvid"] for item in items)
            if self._sheet_bytes is not None and self._sheet_key == key:
                return self._sheet_bytes
            sem = asyncio.Semaphore(4)
            results = await asyncio.gather(
                *(self._download_poster(item["pic"], sem) for item in items)
            )
            if not any(results):
                return None
            sheet = await asyncio.to_thread(self._build_sheet, list(results))
            self._sheet_bytes = sheet
            self._sheet_key = key
            LOG.info("poster sheet rebuilt: %d/%d images", sum(1 for x in results if x), count)
            return sheet


def _gateway_from_request(request: web.Request) -> BiliHotGateway:
    return request.app["gateway"]


async def handle_hot(request: web.Request) -> web.Response:
    gateway = _gateway_from_request(request)
    try:
        limit = int(request.query.get("limit", "12"))
    except ValueError:
        limit = 12
    data = await gateway.get_hot(limit)
    return web.json_response(
        data,
        status=200 if data.get("ok", True) else 503,
        headers={"Cache-Control": "no-store", "Access-Control-Allow-Origin": "*"},
    )


async def handle_sheet(request: web.Request) -> web.Response:
    gateway = _gateway_from_request(request)
    try:
        count = int(request.query.get("count", "12"))
    except ValueError:
        count = 12
    image = await gateway.get_sheet(count)
    if image is None:
        return web.Response(status=503, text="poster sheet not ready", headers={"Retry-After": "2"})
    return web.Response(
        body=image,
        content_type="image/jpeg",
        headers={
            "Cache-Control": "no-store",
            "Access-Control-Allow-Origin": "*",
            "Content-Length": str(len(image)),
        },
    )


async def handle_health(request: web.Request) -> web.Response:
    gateway = _gateway_from_request(request)
    return web.json_response(
        {
            "ok": gateway._cache is not None and not gateway._last_error,
            "has_cache": gateway._cache is not None,
            "cache_age": round(time.time() - gateway._cache_updated, 2) if gateway._cache else None,
            "last_error": gateway._last_error,
            "last_attempt": gateway._last_attempt,
        },
        headers={"Cache-Control": "no-store"},
    )


async def handle_index(request: web.Request) -> web.Response:
    gateway = _gateway_from_request(request)
    text = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Bili Hot Gateway</title>
<body style="font:16px/1.7 system-ui;background:#0b1020;color:#e7ecf5;padding:32px;max-width:760px;margin:auto">
<h1>Bili Hot Gateway</h1>
<p>VRChat 世界不直接访问 B 站；它只轮询这里的固定地址。</p>
<ul>
<li><a style="color:#8fc2ff" href="/api/hot?limit=12">/api/hot?limit=12</a>：给 Udon 的紧凑 JSON</li>
<li><a style="color:#8fc2ff" href="/hot/sheet.jpg">/hot/sheet.jpg</a>：4×3 封面拼图，给 VRCImageDownloader</li>
<li><a style="color:#8fc2ff" href="/healthz">/healthz</a>：会话/缓存/最近错误</li>
</ul>
<p>刷新间隔：{gateway.refresh_interval:g} 秒；当前缓存：{"有" if gateway._cache else "无"}。</p>
</body></html>"""
    return web.Response(text=text, content_type="text/html")


def make_app(gateway: BiliHotGateway) -> web.Application:
    app = web.Application(client_max_size=64 * 1024)
    app["gateway"] = gateway
    app.router.add_get("/", handle_index)
    app.router.add_get("/api/hot", handle_hot)
    app.router.add_get("/hot", handle_hot)
    app.router.add_get("/hot/sheet.jpg", handle_sheet)
    app.router.add_get("/healthz", handle_health)
    return app


async def background_refresh(gateway: BiliHotGateway) -> None:
    while not gateway._closed:
        await asyncio.sleep(gateway.refresh_interval)
        try:
            await gateway.get_hot(20)
        except Exception as exc:
            LOG.warning("background refresh failed: %s", exc)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Bilibili hot feed gateway for VRChat worlds")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--refresh", type=float, default=15.0, help="seconds between upstream refreshes (minimum 5)")
    parser.add_argument("--public-base", default="", help="public URL for display, e.g. https://hot.example.com")
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args(argv)


async def amain(args: argparse.Namespace) -> None:
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    gateway = BiliHotGateway(refresh_interval=args.refresh)
    await gateway.start()
    app = make_app(gateway)
    runner = web.AppRunner(app, access_log=LOG)
    await runner.setup()
    site = web.TCPSite(runner, args.host, args.port)
    await site.start()
    public_base = args.public_base.rstrip("/") if args.public_base else f"http://127.0.0.1:{args.port}"
    print("", flush=True)
    print("Bili Hot Gateway is running", flush=True)
    print(f"  Udon state URL : {public_base}/api/hot?limit=12", flush=True)
    print(f"  Poster sheet   : {public_base}/hot/sheet.jpg", flush=True)
    print(f"  Health         : {public_base}/healthz", flush=True)
    print(f"  Refresh every  : {gateway.refresh_interval:g}s", flush=True)
    print("", flush=True)
    refresher = asyncio.create_task(background_refresh(gateway), name="hot-refresher")
    try:
        await asyncio.Event().wait()
    finally:
        refresher.cancel()
        await asyncio.gather(refresher, return_exceptions=True)
        await runner.cleanup()
        await gateway.close()


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    try:
        asyncio.run(amain(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
