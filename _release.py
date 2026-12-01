#!/usr/bin/env python3
"""发布脚本：打 tag + 创建 GitHub Release + 上传附件。

用法（仓库根目录）：
    set GITHUB_TOKEN=<token>      # Windows
    export GITHUB_TOKEN=<token>   # macOS / Linux
    python _release.py

说明：
- tag 通过 GitHub API 在远端创建（绕开本机 git 凭证/keychain），本地也会打一份；
- Release body 沿用线上既有风格（`## vX.Y.Z 更新内容` + `### 小节`）；
- 附件按存在性上传：dist/MultiMonManager.exe、dist/MultiMonManager-Setup.exe、
  dist/多屏管理器.app.zip；同名附件会先删除再上传，脚本可重复执行（幂等）。
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import subprocess

TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
TAG = "v0.3.4"
TITLE = "v0.3.4 — 显示器下拉不再截断 / 竖屏横屏自动对应"
REPO = "cpufreestyle/multimon-manager"
BRANCH = "master"
API = f"https://api.github.com/repos/{REPO}"

# 代理：沙箱/墙内直连 GitHub 常不可达，按顺序探测本地端口
PROXY_CANDIDATES = [os.environ.get("HTTPS_PROXY"), os.environ.get("https_proxy"),
                    "http://127.0.0.1:7897", "http://127.0.0.1:10809", None]

RELEASE_BODY = """## v0.3.4 更新内容

> v0.3.3 的 tag 早已推上，但**没有真正发布 release**（附件也没上传），
> 所以这个版本一次带齐 v0.3.2 之后的全部改动：v0.3.3 的 Windows 功能合流与
> macOS 界面重做，加上 v0.3.4 的显示器下拉修复。

### v0.3.4 显示器下拉截断 + 竖/横默认对应屏

- **下拉里的设备路径去掉了**：Windows 上 `EnumDisplayMonitors` 给的默认设备名是
  `\\.\DISPLAY2` 这种设备路径，对用户毫无意义，却要吃掉十几个字符，把下拉框
  挤到只有 91px（width=13）——连「自动（按窗口所在屏）」这 120px 都显示不全。
  更坑的是 **Tk 的下拉弹层宽度跟控件宽度走**，控件一窄，弹出的列表里每一项
  都缺字，不只是当前值。
  现在条目是「显示器N（主屏） 别名 WxH 竖/横」：用户设过别名（F6）才显示别名，
  没设就不显示设备名，靠编号 + 分辨率 + 竖/横 区分；下拉宽度按最长条目实算。
- **竖屏/横屏自动对应**：竖排上中下适合竖屏、2×2 四宫格与并排左右适合横屏，
  这个对应关系现在由程序默认挑好——竖排默认落竖屏，并排与四宫格默认落横屏；
  「移到指定屏」与方向无关，保持「自动（按窗口所在屏）」。
  用户手动选过的下拉会被记住，之后刷新显示器列表不再被方向默认值覆盖回去。

真机复验：并排 → 显示器2（主屏）1920x1080 横；竖排 → 显示器1 1080x1920 竖；
列表里不再出现 `\\.\DISPLAYn`。

### v0.3.3（tag 已推、release 未发，本次一并发布）

#### 新增（Windows 上游合流）
- **Windows 侧功能整体合入上游 master**：分屏无缝贴合、窗口列表过滤、最大化跨屏保持、
  跨屏尺寸自适应等，与 macOS 侧共用同一套几何
- **跨屏缩放比自适应**：窗口跨屏移动时，若目标屏缩放比不同且窗口是 per-monitor DPI aware，
  按 DPI 比例缩放，保持肉眼大小一致；装不下时等比缩到留 4% 边距

#### 新增（macOS）
- **原生毛玻璃界面**：窗口用系统 NSVisualEffectView 做底层模糊，配合紧凑控件布局
- **极简 / 高级双模式**：首屏只留最常用的功能，其余收进「高级」页
- **虚拟网格批排**：把勾选的多块屏当成一块大桌面，按 m×n 或加权比例切格子，一个格子一个窗口
- **插拔归位**：拔插显示器后把窗口送回原来的位置
- **合盖防休眠**：合上盖子时阻止系统休眠
- **Dock 自动隐藏开关**：吸附时避开 Dock 面板
- **窗口「释放」按钮**：排完后可放心手动拖动，清除程序对该窗口的位置记忆
- **释放窗口 / 暂存窗口**：把窗口收到屏顶只露一条，或取回到原位

#### 修复
- **「程序打不开」根治**：二次启动改为唤醒已有实例；旧实例僵死时自动接管并清掉全部残留进程
- **关窗不再弹模态框**：模态框会阻塞 Tk 事件循环，导致唤醒命令收不到、程序像打不开
- **macOS 原生崩溃根治**：跨线程共享的 ctypes 函数对象被就地改写签名，
  导致 `objc_msgSend` 拿到野指针直接段错误（真机连续三次崩溃）。改为每种签名预编译
  独立函数指针，签名固定不再被改写
- **四宫格「排完就废」的三处缺陷**：装载复检后减载、兜底按钮让位、比例细扫到 1% 绝对格点
- **排列按钮点了没反应**：`_refresh_targets()` 曾在 `__init__` 里丢失
- **容量提示改可操作文案**：不再把「自动四窗」按钮挤出可视区
- **竖排三栏差几十像素**：三栏现在会学习 App 的最小尺寸**与最大尺寸**并据此让位，
  末段不再压出工作区底边（真机复验三段偏差 0px）
- **竖屏分区方位自动旋转**：竖屏上「左半」映射为「上半」，左右切分在竖屏上本就不可用
- **极简模式下的辅助功能授权失效可见化**、**顶边下压高度补偿**
- **重新打包不再清空用户设置**：构建前后快照并恢复运行时数据

#### 实现要点
- `fill_plan.py`（新增）：跨屏铺满的分配决策抽成纯逻辑，Windows 与 macOS 共用同一套几何
- `quad_plan.py` / `grid_plan.py`：单屏四宫格与跨屏网格的纯函数几何
- `monitors_mac.py`：NSScreen 工作区取自 AppKit，下限/上限缓存与实测校准

### 附件
- MultiMonManager.exe：主程序（单文件，可直接运行）
- MultiMonManager-Setup.exe：安装包（安装到 `%LOCALAPPDATA%\\MultiMonManager`，含开始菜单 / 桌面快捷方式与卸载项）

> macOS 需在「系统设置 → 隐私与安全性 → 辅助功能」中授权，否则窗口控制与全局快捷键不可用。
"""


def _opener(proxy):
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def _pick_proxy():
    """返回第一个能访问 GitHub API 的代理（None 表示直连可用）。"""
    for cand in PROXY_CANDIDATES:
        try:
            req = urllib.request.Request(f"{API}/releases?per_page=1")
            req.add_header("Accept", "application/vnd.github+json")
            req.add_header("User-Agent", "mmm-release")
            with _opener(cand).open(req, timeout=15) as r:
                if r.status == 200:
                    print(f"[proxy] 使用 {cand or '直连'}")
                    return cand
        except Exception as e:  # noqa: BLE001
            print(f"[proxy] {cand or '直连'} 不可用: {str(e)[:80]}")
    return None


def gh(method, url, data=None, proxy=None):
    """统一 GitHub API 调用，出错也返回 (status, json)。"""
    req = urllib.request.Request(url, method=method)
    req.add_header("Authorization", f"Bearer {TOKEN}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "mmm-release")
    if data is not None:
        req.add_header("Content-Type", "application/json")
        req.data = json.dumps(data).encode()
    try:
        with _opener(proxy).open(req, timeout=60) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except Exception:  # noqa: BLE001
            return e.code, {"message": raw}


def upload_asset(upload_base, data, path, label, proxy):
    name = os.path.basename(path)
    for a in data.get("assets", []):
        if a.get("name") == name:
            gh("DELETE", f"{API}/releases/assets/{a['id']}", proxy=proxy)
            print(f"[asset] 已删除同名旧附件 {name}")
            break
    url = upload_base + "?" + urllib.parse.urlencode({"name": name, "label": label})
    with open(path, "rb") as f:
        blob = f.read()
    req = urllib.request.Request(url, method="POST", data=blob)
    req.add_header("Authorization", f"Bearer {TOKEN}")
    req.add_header("User-Agent", "mmm-release")
    req.add_header("Content-Type", "application/octet-stream")
    try:
        with _opener(proxy).open(req, timeout=600) as resp:
            ad = json.loads(resp.read().decode())
        print(f"[asset] OK {name} ({len(blob)/1048576:.2f} MB) -> {ad.get('browser_download_url')}")
        return True
    except urllib.error.HTTPError as e:
        print(f"[asset] ERROR {name} {e.code}: {e.read().decode()[:200]}", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"[asset] ERROR {name}: {e}", file=sys.stderr)
    return False


def zip_app():
    """把 macOS .app 目录压成 zip（GitHub 不支持上传目录）。返回路径或 None。"""
    app_dir = "dist/多屏管理器.app"
    if not os.path.isdir(app_dir):
        return None
    zip_path = "dist/多屏管理器.app.zip"
    if os.path.exists(zip_path):
        os.remove(zip_path)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, _, files in os.walk(app_dir):
            for f in files:
                fp = os.path.join(root, f)
                zf.write(fp, os.path.relpath(fp, "dist"))
    print(f"[asset] 已打包 {zip_path} ({os.path.getsize(zip_path)//1024} KB)")
    return zip_path


def main():
    if not TOKEN:
        print("缺少 GITHUB_TOKEN 环境变量", file=sys.stderr)
        return 1
    proxy = _pick_proxy()

    # 幂等检查：已存在则停下，不重复创建
    st, existing = gh("GET", f"{API}/releases/tags/{TAG}", proxy=proxy)
    if st == 200:
        print(f"[release] {TAG} 已存在：{existing.get('html_url')}")
        print("如需更新正文，请用 PATCH /releases/<id>；本脚本不覆盖已发布内容。")
        return 0

    sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                         text=True).stdout.strip()
    print(f"[git] HEAD = {sha}")
    t = subprocess.run(["git", "tag", TAG], capture_output=True, text=True)
    if t.stderr and "already exists" not in t.stderr:
        print(t.stderr.strip(), file=sys.stderr)

    st, data = gh("POST", f"{API}/releases", {
        "tag_name": TAG,
        "target_commitish": BRANCH,
        "name": TITLE,
        "body": RELEASE_BODY,
        "draft": False,
        "prerelease": False,
    }, proxy=proxy)
    if st != 201:
        print(f"[release] ERROR {st}: {data.get('message')}", file=sys.stderr)
        return 1
    print(f"[release] OK: {data.get('html_url')}")

    upload_base = data["upload_url"].split("{")[0]
    uploads = [
        ("dist/MultiMonManager.exe", "Windows 主程序（单文件）"),
        ("dist/MultiMonManager-Setup.exe", "Windows 安装包"),
    ]
    mac_zip = zip_app()
    if mac_zip:
        uploads.append((mac_zip, "macOS 应用 (.app.zip)"))
    for path, label in uploads:
        if os.path.exists(path):
            upload_asset(upload_base, data, path, label, proxy)
        else:
            print(f"[asset] 跳过（不存在）: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
