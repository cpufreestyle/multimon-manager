#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""显示器下拉：条目看得全 + 竖屏/横屏默认对应。

回归背景（用户实机反馈「截断看不清楚 竖屏和横屏 就默认对应屏幕」）：

1. 下拉里显示的是 `\\.\DISPLAY2` 这种**设备路径**——对用户毫无意义，却要吃掉
   十几个字符。下拉框宽度只有 91px（width=13），于是连「自动（按窗口所在
   屏）」这 120px 都显示不全，弹出的列表每一项都缺字（Tk 的下拉弹层宽度跟
   控件宽度走，控件窄、弹层也跟着窄）。
2. 竖排上中下适合竖屏、2×2 四宫格与并排左右适合横屏，这个对应关系本该由
   程序默认挑好，却要用户从（截断的）下拉里逐条认「哪块是竖的」。

这里锁定两件事：
- 条目文案不含设备路径，且带「竖/横」标记；下拉宽度足以显示最长的一条；
- 竖排默认落在竖屏、四格/并排默认落在横屏；用户手动选过就不再被改回去。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ui_harness  # noqa: E402 - 抑制构造期真机热键/轮询

try:
    import tkinter as tk
    import ui  # noqa: E402
except Exception:  # noqa: BLE001  无 tkinter / 无显示环境：整类跳过
    tk = None
    ui = None

if tk is None:
    raise unittest.SkipTest("tkinter 不可用，跳过界面单测")

os.environ.setdefault("MMM_ADVANCED_UI", "1")


class _Mon:
    """最小显示器替身：一块竖屏 + 两块横屏。"""

    def __init__(self, name, left, top, width, height, primary=False):
        self.device_name = self.device_path = name
        self.left, self.top, self.width, self.height = left, top, width, height
        self.is_primary = primary
        self.work_rect = (left, top, width, height)
        self.work_left, self.work_top = left, top
        self.work_width, self.work_height = width, height
        self.dpi = 72


def _mons():
    return [_Mon("\\\\.\\DISPLAY1", 0, 0, 1080, 1920),
            _Mon("\\\\.\\DISPLAY2", 1080, 0, 1920, 1080, primary=True),
            _Mon("\\\\.\\DISPLAY3", 3000, 0, 1920, 1080)]


class MonitorPickerTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = ui_harness.build_app(ui, self.root)
        self.addCleanup(lambda: ui_harness.close_app(self.root, self.app))
        self.app.monitors = _mons()
        self.app._last_monitors = list(self.app.monitors)
        self.app._refresh_monitor_choices()
        self.root.update_idletasks()

    # ---------- 条目文案 ----------

    def test_labels_have_no_device_path_and_mark_orientation(self):
        """条目里不能出现 `\\.\DISPLAYn` 这种设备路径；要有竖/横标记。"""
        labels = list(self.app.stack_mon_cb["values"])
        self.assertNotIn(ui.AUTO_MON, labels[:0] or [])  # 占位，避免误判
        for label in labels:
            self.assertNotIn("DISPLAY", label,
                             "条目里仍有设备路径：%r" % label)
            self.assertNotIn("\\", label,
                             "条目里仍有设备路径：%r" % label)
        body = [x for x in labels if x != ui.AUTO_MON]
        self.assertEqual(len(body), 3)
        self.assertIn("竖", body[0], "第一块是竖屏，条目里要有「竖」")
        self.assertIn("横", body[1], "第二块是横屏，条目里要有「横」")

    def test_alias_is_shown_when_user_named_the_screen(self):
        """用户设过别名（F6）→ 显示别名；别名的长度要算进下拉宽度。"""
        self.app.aliases["\\\\.\\DISPLAY1"] = "竖屏工作区"
        self.app._refresh_monitor_choices()
        labels = list(self.app.stack_mon_cb["values"])
        self.assertTrue(any("竖屏工作区" in x for x in labels),
                        "别名没显示出来：%r" % labels)

    def test_combo_is_wide_enough_for_longest_entry(self):
        """下拉宽度必须能显示最长的一条（含「自动（按窗口所在屏）」）。"""
        import tkinter.font as tkfont
        font = tkfont.nametofont("TkDefaultFont")
        for cb in (self.app.move_mon_cb, self.app.sbs_mon_cb,
                   self.app.stack_mon_cb, self.app.quad_mon_cb):
            labels = list(cb["values"])
            need = max(font.measure(t) for t in labels)
            self.assertGreaterEqual(
                cb.winfo_reqwidth(), need,
                "下拉框太窄（%dpx），最长的条目要 %dpx：%r"
                % (cb.winfo_reqwidth(), need, max(labels, key=font.measure)))

    # ---------- 竖屏/横屏默认对应 ----------

    def test_stack_defaults_to_portrait_and_quad_to_landscape(self):
        """竖排默认竖屏；四格、并排默认横屏；移到指定屏与方向无关，留在自动。"""
        self.assertIn("竖", self.app.stack_mon_var.get(),
                      "竖排没默认落到竖屏：%r" % self.app.stack_mon_var.get())
        self.assertIn("横", self.app.quad_mon_var.get(),
                      "四格没默认落到横屏：%r" % self.app.quad_mon_var.get())
        self.assertIn("横", self.app.sbs_mon_var.get(),
                      "并排没默认落到横屏：%r" % self.app.sbs_mon_var.get())
        self.assertEqual(self.app.move_mon_var.get(), ui.AUTO_MON,
                         "移到指定屏与方向无关，应保持「自动」")

    def test_user_choice_is_not_overwritten(self):
        """用户手动选过屏，之后刷新显示器不能把默认值改回去。"""
        cb = self.app.quad_mon_cb
        cb.set(list(cb["values"])[1])
        self.app._mark_monitor_pinned(cb)
        chosen = cb.get()
        self.app._refresh_monitor_choices()
        self.assertEqual(cb.get(), chosen,
                         "用户选好的屏被方向默认覆盖了")

    def test_no_orientation_match_falls_back_to_auto(self):
        """全是横屏时，竖排没有可匹配的屏 → 退回「自动」，不能选错。"""
        self.app.monitors = [_Mon("\\\\.\\DISPLAY2", 0, 0, 1920, 1080, True)]
        self.app._last_monitors = list(self.app.monitors)
        self.app._refresh_monitor_choices()
        self.assertEqual(self.app.stack_mon_var.get(), ui.AUTO_MON,
                         "没有竖屏可匹配时应退回「自动」")


if __name__ == "__main__":
    unittest.main()
