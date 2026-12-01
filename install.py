r"""MultiMonManager 安装器（纯 Python，自解压 exe）。

运行时从 PyInstaller 单文件包（sys._MEIPASS）或当前目录提取：
- MultiMonManager.exe
- app.ico

安装到 %LOCALAPPDATA%\MultiMonManager，并创建开始菜单/桌面快捷方式。
"""
import os
import shutil
import subprocess
import sys
import tempfile

APP_NAME = "MultiMonManager"
try:
    from app_version import VERSION
except Exception:  # noqa: BLE001  # 单独分发安装器时不带 app_version.py
    VERSION = "0.0.0"


def _meipass_or_here(name):
    """PyInstaller 单文件运行时资源在 _MEIPASS；开发测试时在脚本同目录。"""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def _install_dir():
    return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), APP_NAME)


def _make_shortcut(lnk_path, target, icon=None, working_dir=None):
    """通过 Windows Script Host 创建 .lnk 快捷方式。"""
    vbs = tempfile.NamedTemporaryFile("w", suffix=".vbs", delete=False, encoding="mbcs")
    try:
        vbs.write('Set WshShell = WScript.CreateObject("WScript.Shell")\n')
        vbs.write('Set oLink = WshShell.CreateShortcut("%s")\n' % lnk_path)
        vbs.write('oLink.TargetPath = "%s"\n' % target)
        if working_dir:
            vbs.write('oLink.WorkingDirectory = "%s"\n' % working_dir)
        if icon:
            vbs.write('oLink.IconLocation = "%s"\n' % icon)
        vbs.write('oLink.Save\n')
        vbs.close()
        subprocess.run(["cscript", "//NOLOGO", vbs.name], check=True, shell=False)
    finally:
        try:
            os.remove(vbs.name)
        except OSError:
            pass


def _desktop_dir():
    r"""取用户真实的桌面目录。

    中文 Windows 上 `%USERPROFILE%\Desktop` 常常只是个没人看的遗留空目录，
    真正的桌面被重定向到了别处（例如 `D:\michael\桌面`）。硬拼路径会把快捷
    方式建到那里，而用户要的就是「快捷方式放桌面」。所以先读资源管理器自己
    记录的位置 `User Shell Folders!Desktop`，读不到或目录不存在时才退回
    硬拼。
    """
    import winreg

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _kind = winreg.QueryValueEx(key, "Desktop")
    except OSError:
        value = ""
    path = os.path.expandvars((value or "").strip().strip('"'))
    if path and os.path.isdir(path):
        return path
    return os.path.join(os.path.expanduser("~"), "Desktop")


def _desktop_lnk_candidates():
    r"""卸载时要清掉的桌面快捷方式，去重且保序。

    只删「安装时实际建的那个」不够：桌面后来被重定向过的话，旧的遗留快捷
    方式还躺在 `%USERPROFILE%\Desktop` 里，一并删掉才干净。
    """
    bases = [_desktop_dir(), os.path.join(os.path.expanduser("~"), "Desktop")]
    out, seen = [], set()
    for base in bases:
        if not base:
            continue
        lnk = os.path.join(base, APP_NAME + ".lnk")
        key = os.path.normcase(os.path.normpath(lnk))
        if key not in seen:
            seen.add(key)
            out.append(lnk)
    return out


def _write_uninstall_bat(install_dir):
    """生成卸载批处理，删除目录、快捷方式和注册表项。"""
    bat = os.path.join(install_dir, "uninstall.bat")
    lines = [
        "@echo off",
        f'rmdir /s /q "{install_dir}"',
        f'del "%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\{APP_NAME}.lnk"',
    ]
    for lnk in _desktop_lnk_candidates():
        lines.append(f'del "{lnk}" 2>nul')
    lines.append(
        r'reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\MultiMonManager" /f'
    )
    lines.append("echo 卸载完成。")
    # 用 mbcs（Windows ANSI 代码页）而不是 ascii：最后一行 echo 是中文，
    # ascii 编码直接 UnicodeEncodeError，安装器在中文 Windows 上必然崩。
    # cmd 的 OEM 页在中文系统上同为 936，echo 出来不会乱码。
    with open(bat, "w", encoding="mbcs") as f:
        f.write("\n".join(lines))
    return bat


def _register_uninstall(install_dir, exe_path):
    """在 HKCU 注册卸载信息（程序和功能）。"""
    import winreg

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\MultiMonManager"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as k:
        # 「程序和功能」里显示的名字跟 exe 的 ProductName 保持一致
        winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, f"多屏管理器 {VERSION}")
        winreg.SetValueEx(k, "DisplayIcon", 0, winreg.REG_SZ, exe_path)
        winreg.SetValueEx(
            k, "UninstallString", 0, winreg.REG_SZ,
            f'"{os.path.join(install_dir, "uninstall.bat")}"',
        )
        winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, VERSION)
        winreg.SetValueEx(k, "Publisher", 0, winreg.REG_SZ, "cpufreestyle")
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)


def _refresh_shell_icons(*paths):
    """装完通知 Explorer 刷新图标缓存。

    直接覆盖 exe 时，shell 缓存里那条旧图标的**路径没变、只有 mtime 变了**，
    资源管理器/任务栏可能继续画旧图标（历史上画成过一条竖缝）。这里发一次
    SHChangeNotify 让它重读，再让 ie4uinit 立刻重画一遍。
    """
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        # 注意：shell32 只导出无后缀的 SHChangeNotify（它是 Unicode-only 的
        # API），没有 SHChangeNotifyW / SHChangeNotifyA。
        shell32.SHChangeNotify.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                           ctypes.c_void_p, ctypes.c_void_p]
        shell32.SHChangeNotify.restype = None
        SHCNE_UPDATEITEM = 0x00002000
        SHCNE_ASSOCCHANGED = 0x08000000
        SHCNF_PATHW = 0x0005
        SHCNF_IDLIST = 0x0000
        for p in paths:
            if p and os.path.exists(p):
                shell32.SHChangeNotify(SHCNE_UPDATEITEM, SHCNF_PATHW,
                                       ctypes.c_wchar_p(p), None)
        shell32.SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, None, None)
    except Exception as e:  # noqa: BLE001
        print(f"[warn] 刷新图标缓存失败: {e}")
    # ie4uinit -show 让 Explorer 立刻重画图标（系统自带，最稳）
    try:
        subprocess.run(["ie4uinit.exe", "-show"], check=False, timeout=15)
    except Exception:  # noqa: BLE001
        pass


def main():
    print(f"MultiMonManager v{VERSION} 安装程序")
    install_dir = _install_dir()
    print(f"安装目录: {install_dir}")
    ans = input("按回车开始安装，输入 N 取消: ").strip().lower()
    if ans == "n":
        return

    exe_src = _meipass_or_here("MultiMonManager.exe")
    ico_src = _meipass_or_here("app.ico")
    if not os.path.exists(exe_src):
        print("错误：未找到 MultiMonManager.exe", file=sys.stderr)
        sys.exit(1)

    os.makedirs(install_dir, exist_ok=True)
    exe_dst = os.path.join(install_dir, "MultiMonManager.exe")
    ico_dst = os.path.join(install_dir, "app.ico")
    shutil.copy2(exe_src, exe_dst)
    if os.path.exists(ico_src):
        shutil.copy2(ico_src, ico_dst)

    _write_uninstall_bat(install_dir)

    # 快捷方式的图标指向 **exe 自身**，不指向单独拷过来的 app.ico。
    # 理由：exe 里已经嵌好了图标资源（RT_ICON，build.py 强制写成标准 DIB
    # 条目——PNG 压缩条目会让 Windows 按 BITMAPINFOHEADER 解析出垃圾宽高，
    # 任务栏/桌面显示成一条竖缝），所以 exe 自己就是可靠的图标来源。
    # 而单独拷一份 app.ico 出来，只要哪次部署/更新漏拷（升级覆盖 exe、
    # 用户清目录、手动部署只换 exe），快捷方式的 IconLocation 就指向一个
    # 不存在的文件——资源管理器画不出图标，只剩一个空白底图加箭头。
    # 指向 exe 则永远跟着 exe 走，不会缺。
    shortcut_icon = exe_dst

    start_menu = os.path.join(
        os.environ.get("APPDATA", os.path.expanduser("~")),
        "Microsoft", "Windows", "Start Menu", "Programs",
    )
    os.makedirs(start_menu, exist_ok=True)
    _make_shortcut(
        os.path.join(start_menu, f"{APP_NAME}.lnk"),
        exe_dst, icon=shortcut_icon, working_dir=install_dir,
    )

    desktop = _desktop_dir()
    try:
        os.makedirs(desktop, exist_ok=True)
    except OSError as e:
        print(f"[warn] 桌面目录不可写，退回用户目录: {e}")
        desktop = os.path.join(os.path.expanduser("~"), "Desktop")
        os.makedirs(desktop, exist_ok=True)
    _make_shortcut(
        os.path.join(desktop, f"{APP_NAME}.lnk"),
        exe_dst, icon=shortcut_icon, working_dir=install_dir,
    )

    try:
        _register_uninstall(install_dir, exe_dst)
    except Exception as e:  # noqa: BLE001
        print(f"[warn] 注册卸载信息失败: {e}")

    # 换过 exe / 快捷方式后让 shell 重新读图标，否则任务栏可能还画着旧图
    _refresh_shell_icons(exe_dst, ico_dst)

    print("安装完成。可在开始菜单或桌面启动。")
    input("按回车退出...")


if __name__ == "__main__":
    main()
