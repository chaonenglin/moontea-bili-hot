# VRChat 世界内 B 站工具 · 热门刷新后端

这是给 **VRChat 世界内原生 Udon 工具** 用的 B 站数据网关，不是外部浏览器投屏。
世界只访问你自己的固定 HTTPS 地址；网关用正常的浏览器会话去 B 站取数据，再把结果压成 Udon 能解析的小 JSON 和固定封面图。

## 已实现

- `GET /api/hot?limit=12`：综合热门，返回紧凑 JSON
- `GET /hot/sheet.jpg`：把前 12 个封面拼成 4×3 的联系表（1536×648 JPEG），世界只需一次 `VRCImageDownloader`
- `GET /healthz`：缓存时间、上次错误
- 匿名浏览器会话：先访问首页拿 `buvid3` / `b_nut`，再请求 `finger/spi` 拿 `buvid4`，并带上 Edge 风格 UA、`Referer: https://www.bilibili.com/v/popular/all`、`Origin`、`Sec-Fetch-*`、`Accept-Language: zh-CN`
- 遇到 HTTP 412/429/503 或业务码 `-352/-412/-509/-799`：重建匿名会话并退避重试一次
- 后台定时刷新 + 请求合并 + 短缓存；B 站偶发失败时尽量返回上一次成功的缓存（`stale: true`）

热门接口是公开匿名接口，不需要登录 Cookie，也不需要 WBI 签名。不要把账号 Cookie 写进世界资产；以后若要做搜索、1080P 或个性化推荐，Cookie 也只能留在后端。

## 运行

```powershell
python -m pip install -r requirements.txt
python -m bili_world.hot_server --host 0.0.0.0 --port 8790 --refresh 15
```

本地验证：

```powershell
curl.exe http://127.0.0.1:8790/api/hot?limit=12
curl.exe http://127.0.0.1:8790/hot/sheet.jpg -o sheet.jpg
curl.exe http://127.0.0.1:8790/healthz
```

公网部署时放到 HTTPS 反代后面（Caddy 示例）：

```caddy
hot.example.com {
    reverse_proxy 127.0.0.1:8790
}
```

```powershell
python -m bili_world.hot_server --host 127.0.0.1 --port 8790 --refresh 15 --public-base https://hot.example.com
```

如果服务器需要代理才能访问 B 站，直接设置进程环境变量 `HTTPS_PROXY` / `HTTP_PROXY` 即可（aiohttp 开启了 `trust_env`）。

## 世界内接线

把 [BiliHotPanel.cs](unity/BiliHotPanel.cs) 作为 UdonBehaviour 放进 Unity 世界，在 Inspector 里填两个**打包时固定好的** `VRCUrl`：

```text
https://hot.example.com/api/hot?limit=12
https://hot.example.com/hot/sheet.jpg
```

把 12 个 `Text` 拖到 `hotTexts`，可选把 `RawImage` 拖到 `posterSheet`。

组件行为：

1. 启动时调用 `VRCStringDownloader.LoadUrl(hotJsonUrl, this)`。
2. `OnStringLoadSuccess` 里用 `VRCJson` 解析 `items`，更新标题/UP 主/播放量。
3. `updated_at` 变化时，才用 `VRCImageDownloader` 重新下载封面墙（避免无意义地占用 5 秒一次的图片额度）。
4. 之后每隔 `refreshSeconds`（默认 5.6 秒）再次轮询。

为什么这样能实时刷新又不违反 Udon 限制：

- 世界里的两个 URL 都是固定的，不依赖运行时拼 `VRCUrl`；
- 字符串加载和图片加载都是 VRChat 允许的 Udon API；
- 刷新间隔由 VRChat 的 1 次/5 秒限速决定，服务端默认 15 秒更新一次上游缓存，所以世界看到的热门最多滞后约 15 秒；
- 观看者需要在 VRChat 设置里开启 `Allow Untrusted URLs`，因为你的自建域名不在 String/Image Loading 的固定白名单里。

## 注意

- 这是**匿名热门**，不是个性化推荐；匿名请求不能保证 1080P 或登录内容。
- `refresh` 不要调到 5 秒以下去猛刷 B 站；热门榜本身也不会每秒变化，10–15 秒足够，且更不容易触发风控。
- 当前环境没有 Unity/VRC SDK，`BiliHotPanel.cs` 没有在这里经过 UdonSharp 编译器验证；后端已在 Python 3.12 上实测通过 20 条热门、12 格封面墙和后台刷新。

## 方案 B · GitHub Pages 综合热门

[月洄茶屋在线榜单](https://chaonenglin.github.io/moontea-bili-hot/) 由现有的 [更新工作流](.github/workflows/update-hot.yml) 生成。每次更新按上游顺序抓取多页，按 BV 号去重并重新编号。同一份结果生成两组文件。

| 使用方 | 榜单 | 封面 | 布局 |
| --- | --- | --- | --- |
| 10 页版，每页 6 条 | [api/hot60.json](https://chaonenglin.github.io/moontea-bili-hot/api/hot60.json) | [hot/sheet60.jpg](https://chaonenglin.github.io/moontea-bili-hot/hot/sheet60.jpg) | 6 列 × 10 行，每格 320 × 180 |
| 第 28 版兼容地址 | [api/hot.json](https://chaonenglin.github.io/moontea-bili-hot/api/hot.json) | [hot/sheet.jpg](https://chaonenglin.github.io/moontea-bili-hot/hot/sheet.jpg) | 4 列 × 3 行，每格 384 × 216 |

世界使用 Pages 上的在线文件。新面板按行翻页，从左到右、从上到下，Unity UV 原点在左下角。一次取齐标题和封面，切换页码无需再次下载。视频播放地址仍由播放器单独处理。

### 本地验证

```sh
python -m pip install -r requirements.txt
python -B tests/test_static_hot.py
python -B scripts/build_static_hot.py --out site --limit 60
python -B tests/test_static_hot.py site
```

### 发布

Pages 的来源选择 GitHub Actions。更新工作流保留原有的手动触发和每 10 分钟调度，实际时间取决于任务排队及上游响应。两组文件验证通过后一起部署。取数失败时上次成功部署的站点保持可用，客户端刷新可能仍显示旧榜单。检查更新时间请读取线上 JSON 的 `updated_at`。仓库内的静态样例只用于参考。

[完整生成脚本](scripts/build_static_hot.py) · [验证脚本](tests/test_static_hot.py) · [VRChat 图片下载限制](https://creators.vrchat.com/worlds/udon/image-loading/)
