#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""窗口标题不能太长——任务栏按钮宽度有限，标题一长就被裁成半个字。

真机复现
--------
标题是「多屏管理器 · michaelqiu 出品」时，Windows 11 任务栏上那个按钮只
显示得下「多屏管理」，尾巴「器」被切掉。品牌信息界面顶栏里本来就有一份
（ttk.Label「michaelqiu 出品」），标题不必再塞一遍。

顺带锁住一处耦合
----------------
macOS 上靠窗口标题认出主窗口（main.py 里判断「窗口在屏」）。标题一改，
这里必须跟着改，否则那个判断永远为假——而且它只影响 macOS，Windows 上
测不出来，只能靠断言钉住。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ui_harness as harness  # noqa: E402

try:
    import tkinter as tk
    import ui  # noqa: E402
except Exception:  # noqa: BLE001  无 tkinter / 无显示环境：整类跳过
    tk = None
    ui = None

if tk is None:
    raise unittest.SkipTest("tkinter 不可用，跳过界面单测")


class TestWindowTitle(unittest.TestCase):
    """主窗口标题的长度与内容。"""

    def setUp(self):
        self.root = tk.Tk()
        self.app = harness.build_app(ui, self.root)

    def tearDown(self):
        harness.close_app(self.root, self.app)

    def test_title_fits_taskbar_button(self):
        title = self.root.title()
        # 任务栏按钮约 140px：图标 24 + 余量，6 个汉字就到头了
        self.assertLessEqual(len(title), 8,
                             "窗口标题过长，任务栏按钮放不下会被裁：%r" % title)
        self.assertNotIn("\u00b7", title,
                         "标题里带了分隔后缀，任务栏上会被裁掉：%r" % title)

    def test_branding_still_visible_in_window(self):
        """标题收短了，品牌信息不能跟着丢——顶栏里得有一份。"""
        found = []

        def walk(w, depth=0):
            if depth > 3:
                return
            for child in w.winfo_children():
                try:
                    if str(child.cget("text")) == "michaelqiu 出品":
                        found.append(child)
                except Exception:  # noqa: BLE001  非 text 类控件没有 text 属性
                    pass
                walk(child, depth + 1)

        walk(self.root)
        self.assertTrue(found, "顶栏里找不到「michaelqiu 出品」")


class TestMacWindowLookup(unittest.TestCase):
    """macOS 靠标题认主窗口，标题改了这段判断必须跟着改。"""

    def test_lookup_matches_current_title(self):
        import inspect
        import main
        src = inspect.getsource(main)
        self.assertIn('name == "多屏管理器"', src,
                      "main.py 里认主窗口的标题判断没跟着改，"
                      "macOS 上「窗口在屏」会永远为假")


if __name__ == "__main__":
    unittest.main()
