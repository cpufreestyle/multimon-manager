#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拖拽吸附浮层点击穿透的崩溃回归测试。

真机概率性 SIGSEGV（KERN_PROTECTION_FAILURE at 0x7a…/0x75…），崩溃栈：

    objc_msgSend ← ffi_call ← _ctypes_callproc ← PythonCmd ← AfterProc

根因：旧 snap_preview._set_ignores_mouse_events 直接把 winfo_id() 当 ObjC 对象
发 `window` 消息。但 Tk 在 macOS(Python 3.14 + Tcl 9.1) 上的 winfo_id() 不保证
是合法对象指针——窗口未 realize / 已失效时是个非零野指针，objc_msgSend 读其
isa 即段错误。浮层 show() 在拖拽的 after 定时器里调用，所以栈顶是 AfterProc。

修复：改为从 [NSApp windows] 按标题定位浮层的**活** NSWindow 再设
setIgnoresMouseEvents，只操作 AppKit 亲自返回的指针。

注意测试顺序：`_enable_click_through` 会 `[NSApplication sharedApplication]`。
若在 `tk.Tk()` 之前调用，会抢先初始化 NSApp 单例、破坏后续 Tk 初始化
（`-[NSApplication macOSVersion]` unrecognized selector）。生产里 Tk 一定先建，
所以这里也先建根窗口再做断言。
"""
import os
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

try:
    import tkinter as tk
    import snap_preview as sp
    _HAVE = True
except Exception:  # noqa: BLE001
    tk = None
    sp = None
    _HAVE = False


@unittest.skipUnless(_HAVE and sys.platform == "darwin",
                     "点击穿透崩溃是 macOS(Tk) 专有路径")
class TestSnapPreviewClickThrough(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        # Tk 必须先于任何 objc 调用初始化（见模块 docstring 的顺序说明）
        cls.root = tk.Tk()
        cls.root.title("MMM_TEST_ROOT_%d" % os.getpid())
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.root.destroy()
        except Exception:  # noqa: BLE001
            pass

    def test_bogus_title_returns_false_no_crash(self):
        """匹配不到的标题：返回 False（稍后重试），绝不段错误。"""
        self.assertFalse(sp._enable_click_through("__no_such_window_xyz__"))

    def test_empty_title_safe(self):
        """空串也不崩。"""
        self.assertFalse(sp._enable_click_through(""))

    def test_real_overlay_gets_bound(self):
        """真实浮层：show() 后能设上点击穿透（旧实现在此段错误）。"""
        pv = sp.SnapPreview(self.root)
        try:
            for i in range(8):
                pv.show(80 + i, 80, 200, 120)
                self.root.update()
        finally:
            pv.destroy()
        # 不崩为核心断言；映射后应能设上点击穿透
        self.assertTrue(pv._click_through_bound,
                        "真实浮层应能经标题匹配设上点击穿透（bound=True）")

    def test_no_raw_winfo_id_message(self):
        """回归护栏：源码不得再把 winfo_id 直接当 ObjC 对象发消息。"""
        with open(os.path.join(_ROOT, "snap_preview.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("_set_ignores_mouse_events", src,
                         "旧的 _set_ignores_mouse_events 应已被移除")
        self.assertIn("_enable_click_through", src,
                      "应改用基于 NSApp 活窗口的 _enable_click_through")
        self.assertNotIn('sel("window")', src,
                         "不得再对裸 view 指针发 window 消息")


if __name__ == "__main__":
    unittest.main(verbosity=2)
