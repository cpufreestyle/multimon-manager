#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""程序图标必须真的显示出来（Windows 窗口 + 托盘 + 构建打包）。

回归背景：用户反馈「软件图标没显示」，截图里标题栏左边是 Python 的羽毛
图标。根因有两处叠加：

1. main.py 里把设置窗口图标的整段代码套在 `if not sys.frozen` 里。源码运行
   正常，打包成 exe 后整段被跳过——而用户日常用的就是 exe。
2. build.py 的 PyInstaller 命令只有 `--icon`。它只设置 exe **文件本身**的
   图标（资源管理器里看到的那个），不会把 app.ico 放进 _MEIPASS，于是运行时
   `resources.asset_path("app.ico")` 找不到文件，想让窗口用上图标也没有源。

这里锁定三件事：
- asset_path 在源码运行 / 冻结运行 / 资源缺失三种情况下都给出正确结果；
- 构建命令必须带 --add-data（否则 exe 里永远没有 app.ico）；
- 冻结运行时也必须调用 iconbitmap，不能因为 frozen 就跳过。
"""
import os
import inspect
import struct
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import build  # noqa: E402
import resources  # noqa: E402

# 用例里的资源路径都是 C:\ 风格（PyInstaller 单文件解包目录），
# 只在 Windows 上有意义；macOS/Linux 的资源布局不同，按平台跳过。
IS_WIN = sys.platform == "win32"


def _ico_entries(path):
    """解析 .ico 的目录项：[(宽, 高, 偏移, 字节数), ...]。"""
    with open(path, "rb") as fh:
        data = fh.read()
    count = struct.unpack("<H", data[4:6])[0]
    out = []
    for i in range(count):
        off = 6 + i * 16
        width = data[off] or 256
        height = data[off + 1] or 256
        size = struct.unpack("<I", data[off + 8:off + 12])[0]
        start = struct.unpack("<I", data[off + 12:off + 16])[0]
        out.append((width, height, start, size))
    return data, out


@unittest.skipUnless(IS_WIN, "Windows 专属：PyInstaller 图标资源")
class IconFormatTest(unittest.TestCase):
    """ICO 的每个条目必须是 BMP（DIB），不能是 PNG 压缩格式。

    回归背景：用户反馈任务栏/资源管理器里程序的图标显示成一条竖缝。
    根因是 Pillow 生成 .ico 时默认把每个尺寸写成 **PNG 压缩**条目
    （.ico 文件格式允许，资源管理器也认这个 .ico 文件），但 PyInstaller
    嵌图标时是把各条目的**原始字节**写进 exe 的 RT_ICON 资源
    （PyInstaller/utils/win32/icon.py:CopyIcons_FromIco）。而 Windows 的
    图标加载器读 RT_ICON 时按 **BITMAPINFOHEADER** 解析——喂给它 PNG 字节，
    解析出的宽高/位深全是垃圾，画出来就是那条竖缝。

    所以这里锁住：build.py 产出的 app.ico 必须是纯 DIB 条目。
    """

    def test_generated_ico_has_only_dib_entries(self):
        ico = os.path.join(build.HERE, "app.ico")
        if not os.path.exists(ico):
            self.skipTest("app.ico 尚未生成")
        data, entries = _ico_entries(ico)
        self.assertTrue(entries, "app.ico 里没有任何图像")
        for width, height, start, size in entries:
            head = data[start:start + 8]
            self.assertFalse(
                head[:8] == b"\x89PNG\r\n\x1a\n",
                "%dx%d 的条目是 PNG 压缩格式：PyInstaller 把它原样写进 exe 的 "
                "RT_ICON，Windows 按 BITMAPINFOHEADER 解析会得到垃圾宽高，"
                "任务栏/资源管理器里就显示成乱码（_make_ico 必须传 "
                "bitmap_format='bmp'）" % (width, height))
            self.assertEqual(
                head[:4], b"\x28\x00\x00\x00",
                "%dx%d 的条目不是标准 DIB（biSize 应为 40）" % (width, height))

    def test_make_ico_requests_bmp_bitmap_format(self):
        """_make_ico 必须显式要 bitmap_format='bmp'——Pillow 默认给 PNG。"""
        src = inspect.getsource(build._make_ico)
        self.assertIn("bitmap_format", src,
                      "_make_ico 没有指定 bitmap_format，Pillow 会写 PNG 条目")


@unittest.skipUnless(IS_WIN, "Windows 专属：PyInstaller 资源布局")
class AssetPathTest(unittest.TestCase):
    def test_finds_resource_next_to_module_when_not_frozen(self):
        with mock.patch.object(sys, "frozen", False, create=True), \
                mock.patch.object(sys, "_MEIPASS", None, create=True):
            self.assertTrue(resources.asset_path("app.ico"))

    def test_prefers_meipass_when_frozen(self):
        """冻结运行时先找 _MEIPASS——那是 PyInstaller 解包资源的唯一位置。"""
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "_MEIPASS", r"C:\Temp\_MEI123", create=True), \
                mock.patch.object(os.path, "exists", return_value=True):
            got = resources.asset_path("app.ico")
        self.assertEqual(got, os.path.join(r"C:\Temp\_MEI123", "app.ico"))

    def test_falls_back_to_exe_dir(self):
        """_MEIPASS 里没有（构建漏带资源）时，退到 exe 同目录找。"""
        meipass = r"C:\Temp\_MEI999"
        exe = r"C:\Apps\MultiMonManager\MultiMonManager.exe"
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "_MEIPASS", meipass, create=True), \
                mock.patch.object(sys, "executable", exe, create=True), \
                mock.patch.object(
                    os.path, "exists",
                    side_effect=lambda p: p == os.path.join(
                        os.path.dirname(exe), "app.ico")):
            got = resources.asset_path("app.ico")
        self.assertEqual(got, os.path.join(os.path.dirname(exe), "app.ico"))

    def test_returns_none_when_absent(self):
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "_MEIPASS", r"C:\Temp\_MEI1", create=True), \
                mock.patch.object(sys, "executable", r"C:\x\a.exe", create=True), \
                mock.patch.object(os.path, "exists", return_value=False):
            self.assertIsNone(resources.asset_path("nope.ico"))


@unittest.skipUnless(IS_WIN, "Windows 专属：PyInstaller 资源布局")
class BuildCommandTest(unittest.TestCase):
    """构建命令必须把 app.ico 打进包里。"""

    def _capture(self):
        seen = []

        class _Done:
            returncode = 0

        def fake_run(cmd, **kw):
            seen.append(list(cmd))
            return _Done()

        ico = os.path.join(build.HERE, "app.ico")
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.object(build.sys, "platform", "win32"), \
                mock.patch.object(build, "_make_ico", return_value=ico), \
                mock.patch.object(build.subprocess, "run", side_effect=fake_run):
            build.build_windows(os.path.join(build.HERE, "app.png"))
        return seen[0] if seen else []

    def test_add_data_includes_ico(self):
        cmd = self._capture()
        joined = " ".join(cmd)
        self.assertIn("--add-data", joined,
                      "构建命令没带 --add-data，exe 里不会有 app.ico")
        marker = [c for c in cmd if c.startswith("--add-data")]
        self.assertTrue(marker, "找不到 --add-data 参数")
        self.assertIn("app.ico", marker[0])
        self.assertIn(os.pathsep, marker[0],
                      "--add-data 的分隔符必须是 os.pathsep（Windows 上为 ;）")

    def test_icon_flag_still_sets_exe_icon(self):
        cmd = self._capture()
        self.assertTrue(any(c.startswith("--icon=") for c in cmd),
                        "exe 文件本身的图标不能丢")


class IcoValidatorTest(unittest.TestCase):
    """_ico_entries_are_dib 必须能把「PNG 条目」的坏 .ico 判出来。"""

    def _write_png_entry_ico(self, path):
        """手工造一个 PNG 压缩条目的 .ico（.ico 格式允许，Windows 读不了）。"""
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40
        data = struct.pack("<HHH", 0, 1, 1)
        data += struct.pack("<BBBBHHII", 32, 32, 0, 0, 1, 32, len(png), 22)
        data += png
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def test_rejects_png_entry_ico(self):
        import tempfile
        p = os.path.join(tempfile.mkdtemp(), "bad.ico")
        self._write_png_entry_ico(p)
        self.assertFalse(resources._ico_entries_are_dib(p),
                         "PNG 条目的 .ico 被判成了可用的 DIB")

    def test_accepts_generated_dib_ico(self):
        import tempfile
        p = os.path.join(tempfile.mkdtemp(), "ok.ico")
        resources.create_design_ico(p, sizes=(32,))
        self.assertTrue(resources._ico_entries_are_dib(p),
                        "自己生成的标准 DIB .ico 被误判成不可用")

    @unittest.skipUnless(IS_WIN, "Windows 专属：图标加载")
    def test_generated_ico_loads_in_windows(self):
        """生成的 .ico 必须能被 Windows 自己的 LoadImage 读出来。

        这是「图标到底能不能显示」的终极判据：Tk / 资源管理器 / 任务栏
        走的都是这条路。之前坏掉的 .ico（PNG 条目）在这里就直接读不出来，
        窗口只能退回解释器的羽毛图标。
        """
        import ctypes
        import tempfile
        p = os.path.join(tempfile.mkdtemp(), "load.ico")
        resources.create_design_ico(p, sizes=(16, 32, 48, 64))
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                                      ctypes.c_uint, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_uint]
        user32.LoadImageW.restype = ctypes.c_void_p
        LR_LOADFROMFILE = 0x00000010
        IMAGE_ICON = 1
        for size in (16, 32, 48):
            hico = user32.LoadImageW(None, ctypes.c_wchar_p(p), IMAGE_ICON,
                                     size, size, LR_LOADFROMFILE)
            self.assertTrue(hico,
                            "Windows 读不了 %dx%d 的图标（LoadImage 失败）" % (size, size))


class ResolveAppIcoTest(unittest.TestCase):
    """resolve_app_ico 必须「永远给得出一个能用的 .ico」。"""

    def test_uses_packaged_ico_when_valid(self):
        ico = os.path.join(build.HERE, "app.ico")
        if not os.path.exists(ico):
            self.skipTest("app.ico 尚未生成")
        with mock.patch.object(resources, "asset_path", return_value=ico):
            self.assertEqual(resources.resolve_app_ico(), ico)

    def test_falls_back_when_packaged_ico_missing(self):
        """包里的 app.ico 丢了（构建漏 --add-data）也不能让窗口没图标。"""
        import tempfile
        with mock.patch.object(resources, "asset_path", return_value=None):
            got = resources.resolve_app_ico(
                cache_dir=os.path.join(tempfile.mkdtemp(), "ico"))
        self.assertIsNotNone(got, "没有 app.ico 时 resolve_app_ico 返回了 None")
        self.assertTrue(os.path.exists(got))
        self.assertTrue(resources._ico_entries_are_dib(got),
                        "兜底生成的 .ico 不是标准 DIB")

    def test_rejects_broken_packaged_ico(self):
        """包里的 app.ico 是坏的（PNG 条目）时必须跳过它另找一份。"""
        import tempfile
        d = tempfile.mkdtemp()
        bad = os.path.join(d, "bad.ico")
        with open(bad, "wb") as fh:
            fh.write(struct.pack("<HHH", 0, 1, 1)
                     + struct.pack("<BBBBHHII", 32, 32, 0, 0, 1, 32, 44, 22)
                     + b"\x89PNG\r\n\x1a\n" + b"\x00" * 36)
        with mock.patch.object(resources, "asset_path", return_value=bad):
            got = resources.resolve_app_ico(cache_dir=os.path.join(d, "out"))
        self.assertNotEqual(got, bad, "坏掉的 app.ico 被原样返回了")
        self.assertIsNotNone(got)
        self.assertTrue(resources._ico_entries_are_dib(got))


class MainIconWiringTest(unittest.TestCase):
    """main.py 必须走 resolve_app_ico，且设置完要校验生效。"""

    def _main_source(self):
        import main
        return inspect.getsource(main)

    def test_main_uses_resolve_app_ico(self):
        src = self._main_source()
        self.assertIn("resolve_app_ico", src,
                      "main.py 没走 resources.resolve_app_ico，图标缺失时会没图标")

    def test_main_verifies_icon_took_effect(self):
        src = self._main_source()
        self.assertIn("_apply_window_icon", src,
                      "main.py 没有校验图标是否真的设上")
        self.assertIn("WM_GETICON", src,
                      "没读 WM_GETICON 校验，图标设不上也没人知道")

    def test_icon_reapplied_after_window_shown(self):
        src = self._main_source()
        self.assertIn("root.after(", src,
                      "窗口显示后没有再设一次图标，任务栏可能缓存住默认图标")


class InstallIconRefreshTest(unittest.TestCase):
    """安装器换完 exe 要通知 shell 刷新图标缓存。"""

    def test_install_refreshes_shell_icons(self):
        import install
        src = inspect.getsource(install)
        self.assertIn("_refresh_shell_icons", src,
                      "安装器没有刷新 shell 图标缓存，换完 exe 任务栏可能还画旧图")
        self.assertIn("SHChangeNotifyW", src)


if __name__ == "__main__":
    unittest.main()
