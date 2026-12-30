# 部署说明

这个包有两种用法。只想尽快看效果，优先用方案 A（不买服务器）。

## 方案 A：GitHub Pages 静态快照（不用服务器）

前提：一个公开 GitHub 仓库。热门大约 10～20 分钟更新一次。

1. 新建公开仓库，把本目录所有文件推上去（包括隐藏目录 `.github`）。
2. 打开仓库 **Settings → Pages → Build and deployment**，Source 选 **GitHub Actions**。
3. 打开 **Actions**，选择 `Update Bilibili hot snapshot`，点 **Run workflow**。
4. 等 workflow 变绿后，打开：

```text
https://<你的用户名>.github.io/<仓库名>/
```

应能看到封面墙；JSON 在：

```text
https://<你的用户名>.github.io/<仓库名>/api/hot.json
https://<你的用户名>.github.io/<仓库名>/hot/sheet.jpg
```

这两个地址属于 `*.github.io`，在 VRChat 的 String Loading / Image Loading 信任列表里。热门面板本身不需要 `Allow Untrusted URLs`。

如果 Actions 报错：

- 确认 Pages 的 Source 已经设为 **GitHub Actions**。
- 确认仓库是公开的、默认分支叫 `main`。
- 海外 runner 请求 B 站若被风控，改为在自己的电脑运行 `python scripts/build_static_hot.py --out public`，然后 commit/push 生成的 `public/` 目录，让 Pages 重新部署。

## 方案 B：自己跑网关（15 秒级刷新）

本机试跑：

```powershell
python -m pip install -r requirements.txt
python -m bili_world.hot_server --host 0.0.0.0 --port 8790 --refresh 15
```

浏览器打开：

```text
http://127.0.0.1:8790/api/hot?limit=12
http://127.0.0.1:8790/hot/sheet.jpg
```

Docker / VPS：

```bash
docker build -t vrc-bili-hot .
docker run -d --restart unless-stopped --name vrc-bili-hot -p 127.0.0.1:8790:8790 vrc-bili-hot
```

用 Caddy 提供公网 HTTPS（把域名解析到 VPS）：

```caddy
hot.example.com {
    reverse_proxy 127.0.0.1:8790
}
```

验证：

```text
https://hot.example.com/api/hot?limit=12
https://hot.example.com/hot/sheet.jpg
https://hot.example.com/healthz
```

世界内使用自己的域名时，观看者必须开启 **Allow Untrusted URLs**（字符串和图片加载都受此限制）。如果以后接 B 站视频播放，还需要在 VRChat 网站的世界设置里把同一个域名加到 **Video Player Allowed Domains**。

## 世界内工具怎么接

文件在 `unity/BiliHotPanel.cs`，把这个脚本放进 VRChat World 工程并挂到 UdonBehaviour。

Inspector 填两个固定 `VRCUrl`：

```text
方案 A：
  hotJsonUrl     = https://<用户名>.github.io/<仓库名>/api/hot.json
  posterSheetUrl = https://<用户名>.github.io/<仓库名>/hot/sheet.jpg

方案 B：
  hotJsonUrl     = https://hot.example.com/api/hot?limit=12
  posterSheetUrl = https://hot.example.com/hot/sheet.jpg
```

绑定 12 个 `UnityEngine.UI.Text` 到 `hotTexts`，可选绑定一个 `RawImage` 到 `posterSheet`。Build & Test 通过后上传世界。

之后热门刷新只更新托管上的文件，**不需要重新上传世界**。

当前包不包含编译好的 Unity 场景/Prefab；`BiliHotPanel.cs` 需要你在安装了 VRChat SDK / UdonSharp 的 Unity 工程里编译一次。
