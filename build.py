"""跨平台打包脚本：生成可直接双击的 macOS .app / Windows exe，并自动准备图标。

用法（在项目根目录）：
    python3 build.py            # 为当前平台打包
    python3 build.py --clean    # 清理构建产物

说明：
- macOS：生成 dist/多屏管理器.app —— 纯系统工具（sips/iconutil）+ 系统自带
  python3，零第三方依赖。应用图标优先取 assets/ 下的 PNG，否则用 resources 生成。
- Windows：调用 PyInstaller 生成单文件 exe（需先 `pip install pyinstaller`），
  图标用 app.ico（若 assets 里有 PNG 且装了 Pillow，会自动转换）。
"""
import glob
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(HERE, "dist")
BUILD = os.path.join(HERE, "build")
APP_NAME = "多屏管理器"
EXE_NAME = "MultiMonManager"
BUNDLE_ID = "com.cpufreestyle.multimonmanager"


def _source_png():
    """优先返回 assets/ 里最新的 PNG（精美图标），没有则 None。"""
    files = sorted(glob.glob(os.path.join(HERE, "assets", "*.png")))
    return files[-1] if files else None


def _py_files():
    return sorted(glob.glob(os.path.join(HERE, "*.py")))


# 只存在于包内 Resources 的用户运行时数据（settings.data_dir() 在非 frozen
# 模式下就指向那里）。重新打包必须把它们带过去，否则升级等于清空设置。
# 清单按用途显式列出，而不是「所有 .json」——以后往目录里放内置模板文件时
# 不会被误当成用户数据搬来搬去。
USER_DATA_FILES = (
    "settings.json",       # 偏好：间距、快捷键开关、防休眠模式…
    "profiles.json",       # 情景方案
    "layouts.json",        # 布局方案
    "stash.json",          # 暂存窗口
    "quad_cache.json",     # 最小尺寸 / 尺寸上限学习缓存
    "rehome.json",         # 插拔归位记录
)


def _snapshot_user_data(res_dir):
    """把包内仍然有效的用户数据读进内存（构建前调用）。

    返回 {文件名: bytes}。读不到 / 读失败的一律跳过——构建不能因为某个
    缓存文件损坏而失败。
    """
    saved = {}
    for name in USER_DATA_FILES:
        p = os.path.join(res_dir, name)
        try:
            if os.path.isfile(p):
                with open(p, "rb") as f:
                    saved[name] = f.read()
        except OSError as e:
            print(f"[build] 跳过读不出的用户数据 {name}: {e}")
    return saved


def _restore_user_data(saved, res_dir):
    """把构建前快照下来的用户数据写回新包（构建后调用）。

    新包里没有同名文件就写入；有的话也覆盖——新包同名的只可能是代码仓库
    带进来的旧样例，用户的实测值优先。返回实际恢复的文件名列表。
    """
    restored = []
    for name, blob in saved.items():
        p = os.path.join(res_dir, name)
        try:
            with open(p, "wb") as f:
                f.write(blob)
            restored.append(name)
        except OSError as e:
            print(f"[build] 恢复用户数据失败 {name}: {e}")
    if restored:
        print(f"[build] 已保留用户数据: {'、'.join(restored)}")
    return restored


def prepare_icon():
    """准备统一的应用图标 PNG（app.png）并返回其路径。

    app.png 已存在时直接复用（与 resources.create_png 的"不覆盖"策略一致），
    但最终会确保四角透明，避免 AI 生成图标常带的圆角白底。
    """
    out = os.path.join(HERE, "app.png")
    src = _source_png()
    if src:
        shutil.copy2(src, out)      # assets 里的精美图标优先，始终覆盖派生产物
        print(f"[icon] 使用 assets 图标 -> {out}")
    elif not os.path.exists(out):
        import resources
        resources.create_png(out)
        print(f"[icon] 程序化生成 -> {out}")
    else:
        print(f"[icon] 复用已有 -> {out}")
    # 确保无论哪种来源，最终 app.png 圆角外无白底
    import resources
    resources.ensure_transparent_icon(out, size=1024)
    print(f"[icon] 已确保透明圆角 -> {out}")
    return out


def _make_icns(src_png, out_icns):
    """用系统 sips + iconutil 把 PNG 转成多尺寸 .icns。"""
    iconset = os.path.join(BUILD, "app.iconset")
    shutil.rmtree(iconset, ignore_errors=True)
    os.makedirs(iconset, exist_ok=True)
    specs = [(16, "16x16"), (32, "16x16@2x"), (32, "32x32"), (64, "32x32@2x"),
             (128, "128x128"), (256, "128x128@2x"), (256, "256x256"),
             (512, "256x256@2x"), (512, "512x512"), (1024, "512x512@2x")]
    for size, name in specs:
        dest = os.path.join(iconset, f"icon_{name}.png")
        subprocess.run(["sips", "-z", str(size), str(size), src_png, "--out", dest],
                       check=True, capture_output=True)
    subprocess.run(["iconutil", "-c", "icns", iconset, "-o", out_icns],
                   check=True, capture_output=True)
    return out_icns


_INFO_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>{name}</string>
    <key>CFBundleDisplayName</key><string>{name}</string>
    <key>CFBundleIdentifier</key><string>{bundle_id}</string>
    <key>CFBundleVersion</key><string>{version}</string>
    <key>CFBundleShortVersionString</key><string>{version}</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleExecutable</key><string>{exe}</string>
    <key>CFBundleIconFile</key><string>app.icns</string>
    <key>NSHighResolutionCapable</key><true/>
    <key>LSMinimumSystemVersion</key><string>10.13</string>
</dict>
</plist>
"""

_LAUNCHER = """#!/bin/bash
# 由 build.py 生成：启动本应用（零第三方依赖）。
# 选解释器的唯一判据是「真的能 import tkinter」——只判可执行不够：Homebrew
# 升级后 /opt/homebrew/bin/python3 可能指向没装 python-tk 的版本（实测
# python@3.15 就是），那时 App 起来第一行 import tkinter 就崩。
DIR="$(cd "$(dirname "$0")/../Resources" && pwd)"
cd "$DIR" || exit 1

# macOS 崩溃恢复对话框：「The last time you opened Python, it unexpectedly
# quit while reopening windows. Do you want to try to reopen its windows
# again?」——系统把崩溃记在 **python 二进制的 bundle**（org.python.python）
# 上。本应用跑的正是那个 Python.app/Contents/MacOS/Python，所以只要
# **任何** python 进程崩溃过（哪怕是别的脚本崩的），下次启动本应用就会被
# 这个弹窗**阻塞**：log 停在「缓存已读入」，界面要等有人点按钮才出现。
# 三条对策：
#   1) 显式禁用窗口状态保存/恢复——本应用不依赖系统窗口恢复（tkinter
#      不支持 NSWindowRestoration）；
#   2) 清掉遗留的 savedState 目录——恢复弹窗就是它触发的；
#   3) 每次拉起 python 前都清一遍：主进程 abort 后守护脚本会重启它，
#      若不重复清理，重启链上的每一次都会再弹一次（用户看到的「反复弹」）。
# 写失败不静默：失败原因记进应用日志，便于事后排查。
MMM_LOG="${TMPDIR:-/tmp}/multimon-manager.log"
DEFAULTS_BIN="${MMM_DEFAULTS_BIN:-defaults}"
mmm_clear_python_restore_state() {
  # 弹窗的触发源：<bundle>.savedState。只删这一条精确路径，不碰别的。
  SAVED="$HOME/Library/Saved Application State/org.python.python.savedState"
  if [ -d "$SAVED" ]; then
    rm -rf "$SAVED" 2>>"$MMM_LOG"
    echo "[launcher] 已清理遗留的 Python 窗口恢复状态" >>"$MMM_LOG"
  fi
  for kv in "NSQuitAlwaysKeepsWindows -bool false" \
            "NSDisableRelaunchOnReopen -bool true" \
            "ApplePersistenceIgnoreState -bool true"; do
    # shellcheck disable=SC2086
    if ! "$DEFAULTS_BIN" write org.python.python $kv >>"$MMM_LOG" 2>&1; then
      echo "[launcher] 警告：defaults write org.python.python $kv 失败" >>"$MMM_LOG"
    fi
  done
}

# MMM_PY_CANDIDATES 供测试注入假解释器。顺序按 Homebrew 各版本优先
# （自带 Tk 9.1；/usr/bin/python3 是 3.9 + Tcl 8.5，作兜底）。
# 注意：曾把 /usr/bin/python3 提到最前想绕开一次 abort，事后证明与
# Python/Tcl 版本无关——真正的根因是拖拽吸附的 CGEventTap 注册在 Tk 主线程
# runloop 上（见 dragsnap_mac.py 的说明），修那里就够了。
CANDIDATES="$MMM_PY_CANDIDATES"
if [ -z "$CANDIDATES" ]; then
  CANDIDATES="/opt/homebrew/bin/python3.14 /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.11 /opt/homebrew/bin/python3.10 /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3"
fi

# --print-python：只打印选中的解释器后退出，供单测与排障使用，不启动 App
PRINT_ONLY=0
if [ "$1" = "--print-python" ]; then
  PRINT_ONLY=1
  shift
fi

# --print-python 只做解释器探测，不碰系统偏好（单测跑它时不该改用户设置）。
if [ "$PRINT_ONLY" != "1" ]; then
  mmm_clear_python_restore_state
fi

pick_python() {
  # 用户显式指定的解释器优先；但它也得真有 tkinter，否则照旧崩
  if [ -f "$HOME/.multimon_python" ]; then
    p="$(cat "$HOME/.multimon_python")"
    if [ -n "$p" ] && [ -x "$p" ] && "$p" -c "import tkinter" >/dev/null 2>&1; then
      echo "$p"
      return
    fi
  fi
  for c in $CANDIDATES; do
    if [ -x "$c" ] && "$c" -c "import tkinter" >/dev/null 2>&1; then
      echo "$c"
      return
    fi
  done
  echo python3
}

PY="$(pick_python)"
if [ "$PRINT_ONLY" = "1" ]; then
  echo "$PY"
  exit 0
fi
# 主进程守护：macOS 上 tkinter + Tcl 有长期缺陷（cpython#59432），进程会在
# 事件循环里随机 abort（Fatal PyEval_RestoreThread: GIL is released），Python
# 层 try/except 抓不到。主进程一死托盘按钮就全部失效（用户看到「点了没效果」），
# 所以加一层外壳守护：退出就重启，带退避防崩溃风暴。
# 用户主动退出时 ui.quit() 会写 $DIR/.no_restart 标记文件，守护据此放行。
GUARD_FLAG="$DIR/.no_restart"
BACKOFF=1
while true; do
  if [ -f "$GUARD_FLAG" ]; then
    rm -f "$GUARD_FLAG"
    break
  fi
  # 重启前再清一次恢复状态：主进程 abort/crash 后系统又记了一次崩溃，
  # 不清的话这一轮启动又会弹出恢复框。
  mmm_clear_python_restore_state
  "$PY" main.py "$@"
  RC=$?
  # 0=用户主动退出（托盘「退出」会先写标记文件，这里只是兜底）。
  # 其它退出码一律重启：abort 类崩溃是 134、被 kill 是 137，用户看到的
  # 现象都是「托盘按钮没反应」，都该拉起来。关机时系统先结束守护脚本
  # 本身，不会出现反复重启。
  if [ "$RC" -eq 0 ]; then
    break
  fi
  sleep "$BACKOFF"
  if [ "$BACKOFF" -lt 8 ]; then
    BACKOFF=$((BACKOFF * 2))
  fi
done
"""

def _version():
    """返回应用版本号。

    以 `app_version.VERSION` 为唯一来源（build.py / install.py 共用）；
    兼容旧写法：若该模块缺失，再退回 `version_info.py` 里的 `VERSION` /
    `version` / `__version__` 属性。注意 `version_info.py` 本身是 PyInstaller
    的版本资源文件（单表达式，供 eval 解析），正常情况下不含这些属性。
    """
    try:
        import app_version
        v = getattr(app_version, "VERSION", None)
        if v:
            return str(v)
    except Exception:  # noqa: BLE001
        pass
    try:
        import version_info
        for attr in ("VERSION", "version", "__version__"):
            v = getattr(version_info, attr, None)
            if v:
                return str(v)
    except Exception:  # noqa: BLE001
        pass
    return "0.0.0"


def _check_version_consistency():
    """校验 version_info.py 里的版本号与 app_version.VERSION 一致。

    version_info.py 必须保持单表达式，无法 import 常量，版本号只能重复书写；
    这里在打包前提示，避免 exe 属性里的版本号和程序自身版本号对不上。
    """
    version = _version()
    path = os.path.join(HERE, "version_info.py")
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return True
    if version not in text:
        print(f"[warn] version_info.py 中的版本号与 app_version.VERSION={version} "
              f"不一致，请同步更新（否则 exe 属性里的版本号会错）")
        return False
    return True


def build_macos(icon_png):
    if sys.platform != "darwin":
        print("[macOS] 当前不是 macOS，跳过 .app 构建")
        return None
    app = os.path.join(DIST, APP_NAME + ".app")
    res_old = os.path.join(app, "Contents", "Resources")
    # 重建前先把用户的运行时数据捞出来：下面 rmtree 会把整包删掉，而
    # settings.json / layouts.json / quad_cache.json 这些**只存在包内**
    # （settings.data_dir() 在 frozen=False 时就是 Resources 目录）。
    # 不搬的话每次重新打包都会把用户的偏好、布局方案、最小尺寸学习缓存
    # 一起清空——真机上表现为「升级后设置全没了」。
    saved = _snapshot_user_data(res_old)
    shutil.rmtree(app, ignore_errors=True)
    contents = os.path.join(app, "Contents")
    res = os.path.join(contents, "Resources")
    macos = os.path.join(contents, "MacOS")
    os.makedirs(res, exist_ok=True)
    os.makedirs(macos, exist_ok=True)

    # 源码（全部 .py）+ 图标 PNG（供运行时再设置 Dock 图标用）
    for f in _py_files():
        shutil.copy2(f, res)
    shutil.copy2(icon_png, os.path.join(res, "app.png"))
    for extra in ("README.md",):
        p = os.path.join(HERE, extra)
        if os.path.exists(p):
            shutil.copy2(p, res)

    _make_icns(icon_png, os.path.join(res, "app.icns"))
    # 把刚捞出来的用户数据放回新包（新包里的默认模板只在没有旧值时保留）
    _restore_user_data(saved, res)

    exe = EXE_NAME
    with open(os.path.join(contents, "Info.plist"), "w", encoding="utf-8") as f:
        f.write(_INFO_PLIST.format(name=APP_NAME, bundle_id=BUNDLE_ID,
                                   version=_version(), exe=exe))
    launcher = os.path.join(macos, exe)
    with open(launcher, "w", encoding="utf-8") as f:
        f.write(_LAUNCHER)
    os.chmod(launcher, 0o755)
    print(f"[macOS] 已生成: {app}")
    return app


def build_macos_frozen(icon_png):
    """用 PyInstaller 打成**自带 Python 运行时**的独立 .app（需先安装 pyinstaller）。

    与默认的 shim 方案不同，这个 .app 不依赖系统 python3，可直接分发给别人。
    输出先落在本次唯一的临时目录，再用覆盖方式同步到 dist/，避免 PyInstaller
    删除上一次的大量输出（批量删除可能被环境的安全策略拦截）。
    """
    if sys.platform != "darwin":
        print("[macOS] 当前不是 macOS，跳过")
        return None
    os.makedirs(BUILD, exist_ok=True)
    icns = _make_icns(icon_png, os.path.join(BUILD, "app.icns"))
    tmp_dist = os.path.join(BUILD, f"pyinst-{os.getpid()}")     # 每次唯一，无需删除
    tmp_work = os.path.join(BUILD, f"work-{os.getpid()}")
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed",
           f"--icon={icns}", f"--name={APP_NAME}",
           f"--osx-bundle-identifier={BUNDLE_ID}",
           "--hidden-import=_tray_panel",
           f"--distpath={tmp_dist}", f"--workpath={tmp_work}",
           f"--specpath={BUILD}", "main.py"]
    print("[macOS-frozen]", " ".join(cmd))
    try:
        subprocess.run(cmd, check=True, cwd=HERE)
    except Exception as e:  # noqa: BLE001
        print("[macOS-frozen] 构建失败（请先 `pip install pyinstaller`）:", e)
        return None
    src_app = os.path.join(tmp_dist, APP_NAME + ".app")
    final = os.path.join(DIST, APP_NAME + ".app")
    os.makedirs(DIST, exist_ok=True)
    # 复制到全新暂存目录，再把旧包「移走」而非删除（批量删除会被安全策略拦截，
    # 且直接覆盖会因符号链接冲突失败）。
    staging = final + ".new"
    if os.path.exists(staging):
        shutil.rmtree(staging, ignore_errors=True)
    shutil.copytree(src_app, staging, symlinks=True)
    if os.path.exists(final):
        trash = os.path.join(BUILD, f"old-{os.getpid()}")
        os.replace(final, trash)
    os.replace(staging, final)
    print(f"[macOS-frozen] 已生成: {final}")
    return final


def _make_ico(icon_png, out_ico):
    """把 PNG 转成 .ico（优先 Pillow；否则回退 resources.create_ico）。"""
    try:
        from PIL import Image
        img = Image.open(icon_png).convert("RGBA")
        # bitmap_format="bmp" 不能省：Pillow 默认把每个尺寸写成 **PNG 压缩**
        # 条目，而 .ico 文件格式允许这么干、Windows 资源管理器也认——但
        # PyInstaller 嵌图标时是把各条目的**原始字节**写进 exe 的 RT_ICON
        # 资源（PyInstaller/utils/win32/icon.py:CopyIcons_FromIco），而
        # RT_ICON 里放 PNG 只有 Vista+ 的一部分接口认。经典图标 API
        # （ExtractIconEx / .NET Icon / 资源管理器的大图标绘制）拿到的就是
        # 一堆无法解析的 PNG 字节——用户看到的就是标题栏/资源管理器里
        # 那个糊成一团的图标（实测 .NET 直接报 "must be a picture that can
        # be used as an Icon"）。
        # 强制 BMP 条目后，各尺寸都是标准 DIB，exe 的图标资源任何接口都读得动。
        img.save(out_ico, format="ICO",
                 sizes=[(16, 16), (32, 32), (48, 48), (64, 64),
                        (128, 128), (256, 256)],
                 bitmap_format="bmp")
        print(f"[win] PNG -> ICO: {out_ico}")
        return out_ico
    except Exception:  # noqa: BLE001
        import resources
        p = resources.create_ico(out_ico, size=64)
        print(f"[win] 未装 Pillow，回退到内置 ICO: {p}")
        return p


def build_windows(icon_png):
    if not sys.platform.startswith("win"):
        print("[win] 当前不是 Windows，跳过 exe 构建（请在 Windows 上运行本脚本）")
        return None
    ico = _make_ico(icon_png, os.path.join(HERE, "app.ico"))
    cmd = [sys.executable, "-m", "PyInstaller", "--noconsole", "--onefile",
           f"--icon={ico}", f"--name={EXE_NAME}"]
    # --icon 只设置 exe 文件本身的图标（资源管理器里看到的那个），Tk 顶层窗口
    # 与托盘仍需要运行时读 app.ico。单文件包必须把 ico 打进 _MEIPASS，否则
    # resources.asset_path() 找不到文件，窗口就退回解释器的羽毛图标。
    # 分隔符必须用 os.pathsep（Windows 是 ';'），写死 ':' 会被当成路径一部分。
    cmd.append(f"--add-data={ico}{os.pathsep}.")
    # 版本信息文件（exe 属性里的版本号）；文件存在才加，避免老环境构建失败
    version_file = os.path.join(HERE, "version_info.py")
    if os.path.exists(version_file):
        cmd.append(f"--version-file={version_file}")
    # 排除运行时不需要的第三方大包：resources.py 对 PIL 是可选导入（未装时
    # 自动降级），numpy/psutil/charset_normalizer 由 PIL（或构建环境）连带
    # 引入。本程序零第三方运行时依赖；不排除会让 exe 从 ~12MB 涨到 ~29MB，
    # 也会拖慢每次启动的解包速度。
    for mod in ("numpy", "psutil", "charset_normalizer", "PIL"):
        cmd.append(f"--exclude-module={mod}")
    cmd.append("main.py")
    print("[win]", " ".join(cmd))
    try:
        subprocess.run(cmd, check=True, cwd=HERE)
    except Exception as e:  # noqa: BLE001
        print("[win] PyInstaller 构建失败（先执行 `pip install pyinstaller`）:", e)
        return None
    out = os.path.join(DIST, EXE_NAME + ".exe")
    print(f"[win] 已生成: {out}")
    return out


def clean():
    for p in (os.path.join(DIST, APP_NAME + ".app"), BUILD,
              os.path.join(HERE, EXE_NAME + ".spec")):
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
        elif os.path.exists(p):
            os.remove(p)
    print("[clean] 已清理构建产物")


def main():
    if "--clean" in sys.argv:
        clean()
        return
    os.makedirs(DIST, exist_ok=True)
    print(f"[build] 版本 {_version()}")
    _check_version_consistency()
    icon = prepare_icon()
    if sys.platform == "darwin":
        if "--frozen" in sys.argv:
            build_macos_frozen(icon)
        else:
            build_macos(icon)
    elif sys.platform.startswith("win"):
        build_windows(icon)
    else:
        print("未知平台，仅准备了图标")


if __name__ == "__main__":
    main()
