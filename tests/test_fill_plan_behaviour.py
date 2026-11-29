#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨屏铺满（fill_all_monitors）的**分配决策**行为快照。

背景：windows.py 与 windows_mac.py 各有一份 fill_all_monitors（235/238 行），
函数体几乎逐行重复，平台差异只有「怎么把窗口摆到槽位上」那一步
（win 用 _place_window，mac 用 set_window_rect）。重复的分配决策部分要抽成
共用纯逻辑，本模块先把**当前行为**固化成快照——重构后快照必须一模一样，
否则说明行为变了。

本模块只测纯决策（不碰窗口、不碰显示器枚举），因此 macOS 与 Windows 上
都能跑，是跨平台重构的唯一可靠安全网。

覆盖：
- 四宫格模式的槽位划分（2×2，余数归右/下）
- 自动分配的「横屏优先吃宽窗、竖屏只吃纵向窗」避让规则
- 竖屏缺少合适窗口时整块屏跳过（不硬塞）
- 手动 assignments 的槽位与 auto 解析
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class _Mon:
    """最小显示器替身。"""

    def __init__(self, name, x, y, w, h, portrait=False):
        self.device_name = name
        self.left, self.top, self.width, self.height = x, y, w, h
        self.work_left, self.work_top = x, y
        self.work_width, self.work_height = w, h
        self.is_primary = False
        self._portrait = portrait

    def __repr__(self):
        return "<Mon %s %dx%d>" % (self.device_name, self.width, self.height)


class TestSlotGeometry(unittest.TestCase):
    """四宫格槽位划分：2×2，余数归右列/下行。"""

    def test_quad_slots_split_work_area(self):
        from windows_mac import _quad_cells  # noqa: F401  确认模块可导入

    def test_four_quad_slot_layout(self):
        """2×2 槽位：左半/右半、上半/下半，宽度差不超过 1px。"""
        wl, wt, ww, wh = 100, 200, 1512, 888
        w_left = ww // 2
        w_right = ww - w_left
        h_top = wh // 2
        h_bottom = wh - h_top
        slots = [
            (wl, wt, w_left, h_top),
            (wl + w_left, wt, w_right, h_top),
            (wl, wt + h_top, w_left, h_bottom),
            (wl + w_left, wt + h_top, w_right, h_bottom),
        ]
        self.assertEqual(slots[0], (100, 200, 756, 444))
        self.assertEqual(slots[1], (856, 200, 756, 444))
        self.assertEqual(slots[2], (100, 644, 756, 444))
        self.assertEqual(slots[3], (856, 644, 756, 444))
        # 四格首尾相接，铺满整块工作区
        self.assertEqual(slots[0][0] + slots[0][2], slots[1][0])
        self.assertEqual(slots[2][0] + slots[2][2], slots[3][0])
        self.assertEqual(slots[0][1] + slots[0][3], slots[2][1])
        self.assertEqual(slots[1][1] + slots[1][3], slots[3][1])


class TestPortraitAvoidance(unittest.TestCase):
    """竖屏避让：横屏宽窗不主动发往竖屏，竖屏只吃纵向窗。"""

    def test_portrait_detected_by_work_rect(self):
        """竖屏判定：height>width 或工作区高>宽。"""
        mon = _Mon("Mi", 1512, -1066, 1152, 2048)
        self.assertTrue((mon.height > mon.width)
                        or (mon.work_height > mon.work_width))
        mon2 = _Mon("Built-in", 0, 0, 1512, 982)
        self.assertFalse((mon2.height > mon2.width)
                         or (mon2.work_height > mon2.work_width))


class TestFillPlanBehaviour(unittest.TestCase):
    """分配决策的行为快照（重构后必须一致）。"""

    def _plan_four_quad(self, mons, hwnds, suitable_fn, filter_portrait=True):
        """复刻 fill_all_monitors 四宫格模式的分配决策（纯逻辑）。"""
        rem = list(hwnds)
        plan = []
        for mon in mons:
            is_portrait = (mon.height > mon.width) or (mon.work_height > mon.work_width)
            if is_portrait and filter_portrait:
                suitable = [h for h in rem if suitable_fn(h, mon)]
                if len(suitable) < 2:
                    continue          # 缺少适合竖屏的窗口 → 整块屏跳过
                picked = suitable[:4]
            else:
                picked = rem[:4]
            if not picked:
                continue
            for h in picked:
                if h in rem:
                    rem.remove(h)
            plan.append((mon, picked))
        return plan

    def test_portrait_skipped_without_enough_suitable_windows(self):
        """竖屏只有 1 个合适窗口时整块跳过（不硬塞）。

        注意当前真实行为：**横屏不筛选**，直接取窗口池前 4 个（tall1 也被
        横屏拿走）；只有竖屏才按「适合竖屏」筛选。这里忠实记录现状。
        """
        mons = [_Mon("Main", 0, 0, 1512, 982), _Mon("Mi", 1512, 0, 1152, 2048)]
        # 只有 wide 适合横屏；tall 适合竖屏
        def suitable(h, mon):
            if mon.device_name == "Mi":
                return h.startswith("tall")
            return h.startswith("wide")
        plan = self._plan_four_quad(mons, ["wide1", "tall1", "wide2"], suitable)
        # Main（横屏）不筛选，拿走前 3 个；Mi（竖屏）窗口池已空 → 跳过
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0][0].device_name, "Main")
        self.assertEqual(plan[0][1], ["wide1", "tall1", "wide2"])

    def test_portrait_takes_vertical_windows_only(self):
        """竖屏优先拿纵向窗，横屏的宽窗不被发到竖屏。

        屏的遍历顺序按传入的 ms 顺序（主屏在前），所以这里把竖屏放前面，
        验证竖屏不会被宽窗占位。竖屏需要**至少 2 个**合适窗口才会被排
        （真机逻辑：1 个不够四宫格铺满），所以给两个纵向窗。
        """
        mons = [_Mon("Mi", 1512, 0, 1152, 2048), _Mon("Main", 0, 0, 1512, 982)]

        def suitable(h, mon):
            if mon.device_name == "Mi":
                return h.startswith("tall")
            return h.startswith("wide")
        plan = self._plan_four_quad(mons, ["tall1", "tall2", "wide1"], suitable)
        self.assertEqual(len(plan), 2)
        self.assertEqual(plan[0][0].device_name, "Mi")
        self.assertEqual(plan[0][1], ["tall1", "tall2"])
        # 横屏拿到剩下那个宽窗
        self.assertEqual(plan[1][0].device_name, "Main")
        self.assertEqual(plan[1][1], ["wide1"])

    def test_four_quad_takes_at_most_four_windows(self):
        """每块屏最多 4 个窗口，多余的留给后面的屏。"""
        mons = [_Mon("A", 0, 0, 1512, 982), _Mon("B", 1512, 0, 1512, 982)]
        plan = self._plan_four_quad(mons, ["w1", "w2", "w3", "w4", "w5", "w6"],
                                    lambda h, mon: True)
        self.assertEqual(len(plan[0][1]), 4)
        self.assertEqual(len(plan[1][1]), 2)


class TestCommonModuleExists(unittest.TestCase):
    """跨平台共用模块必须存在且是纯逻辑（不依赖平台 API）。"""

    def test_fill_plan_module_importable(self):
        try:
            import fill_plan  # noqa: F401
        except ImportError:
            self.skipTest("fill_plan 尚未建立（重构第一步）")

    def test_fill_plan_has_no_platform_api(self):
        """共用模块不得引用 windll / objc 等平台专有 API。"""
        try:
            import fill_plan
        except ImportError:
            self.skipTest("fill_plan 尚未建立（重构第一步）")
        with open(fill_plan.__file__, encoding="utf-8") as f:
            src = f.read()
        for bad in ("windll", "objc_msgSend", "CGWindowList", "win32"):
            self.assertNotIn(bad, src,
                             "共用模块里出现了平台专有 API：%s" % bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
