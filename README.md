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

## 方案 B：不用自己运维服务器（GitHub Pages 静态快照）

如果不想租 VPS、不想一直开一台机器，可以用 GitHub Actions 定时跑同一个抓取器，把结果提交到 GitHub Pages：

- `public/api/hot.json`
- `public/hot/sheet.jpg`
- 工作流：[update-hot.yml](.github/workflows/update-hot.yml)
- 生成脚本：[build_static_hot.py](scripts/build_static_hot.py)

步骤：

1. 新建一个公开 GitHub 仓库，把本目录推上去（默认分支 `main`）。
2. 仓库 Settings → Pages → Build and deployment → Source 选 **GitHub Actions**。
3. Actions 里手动运行一次 `Update Bilibili hot snapshot`，或等定时任务。
4. 世界里的两个固定地址改为：

```text
https://<用户名>.github.io/<仓库名>/api/hot.json
https://<用户名>.github.io/<仓库名>/hot/sheet.jpg
```

这两个地址属于 `*.github.io`，在 VRChat 的 String Loading 与 Image Loading 信任列表内，因此这个热门面板**不需要观看者开启 Allow Untrusted URLs**（以后接 B 站视频播放时仍另说）。

限制：

- 这不是真正实时。GitHub Actions 的 `schedule` 是尽力而为，通常延迟 5–20 分钟；GitHub Pages CDN 还可能再缓存约 10 分钟。
- 热门榜变化没那么快，10 分钟级刷新通常够用；如果你必须 15 秒级刷新，就必须有某个常驻执行环境（VPS、家里电脑、Cloudflare Worker 定时任务都算），纯 Udon 做不到。
- GitHub 托管在海外，如果 Action 里请求 B 站被风控，可以改成本地电脑每 10 分钟运行 `python scripts/build_static_hot.py` 后 push 到 Pages/Gist。
- 使用 GitHub Pages 依然需要你有一个 GitHub 账号，并把世界工具编译上传一次；上传完成后，进入世界就不需要再开服务器。
