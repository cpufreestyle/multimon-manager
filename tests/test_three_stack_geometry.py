#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""竖屏三栏（snap_three_stack）理想几何的单测。

macOS 上系统会钳制写入：标题栏占住顶部约 30px，窗口永远贴不到 work_top。
闭环（读回实测再推下一段）只能把顶段的偏移压到 30 左右，若中/下段用
「上一段实测底部」作起点，这段偏移会被逐级传导、放大成肉眼可见的缝隙。
所以这里的断言对象是「理想几何」：三段等分、余数摊到前若干段，
且中/下段起点按上一段理想底部算，不读实测。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import windows_mac as wm  # noqa: E402


class Mon:
    """最小显示器替身。"""

    def __init__(self, name, x, y, w, h, wx, wy, ww, wh):
        self.device_name = name
        self.x, self.y, self.w, self.h = x, y, w, h
        self.width, self.height = w, h
        self.work_rect = (wx, wy, ww, wh)


def three_stack_rects(wl, wt, ww, wh):
    """三栏的理想矩形序列：等分 + 余数摊前，起点不读实测。"""
    base = wh // 3
    rem = wh - base * 3
    heights = [base + (1 if i < rem else 0) for i in range(3)]
    rects = []
    y = wt
    for h in heights:
        rects.append((wl, y, ww, h))
        y += h
    return rects


class TestThreeStackIdealGeometry(unittest.TestCase):
    """只测「应该写成什么样」，不打真窗口。"""

    def test_three_equal_when_divisible(self):
        """能被 3 整除时三段严格等高，且首尾相接无缝隙。"""
        rects = three_stack_rects(0, 0, 1152, 2046)  # 2046 % 3 == 0
        self.assertEqual([r[3] for r in rects], [682, 682, 682])
        self.assertEqual(rects[0][1] + rects[0][3], rects[1][1])
        self.assertEqual(rects[1][1] + rects[1][3], rects[2][1])
        self.assertEqual(rects[2][1] + rects[2][3], 2046)

    def test_remainder_goes_to_front_segments(self):
        """不能整除时余数摊到前若干段，而不是只补给末段。"""
        rects = three_stack_rects(0, 0, 1152, 2048)  # 2048 % 3 == 2
        heights = [r[3] for r in rects]
        self.assertEqual(sum(heights), 2048)
        self.assertEqual(heights, [683, 683, 682])
        self.assertEqual(max(heights) - min(heights), 1)

    def test_no_gap_between_segments(self):
        """任意 wh 下三段首尾相接，不出现缝隙或重叠。"""
        for wh in (2048, 2046, 2047, 2049, 1080, 1081, 900):
            rects = three_stack_rects(0, 0, 1152, wh)
            self.assertEqual(rects[0][1] + rects[0][3], rects[1][1])
            self.assertEqual(rects[1][1] + rects[1][3], rects[2][1])
            self.assertEqual(rects[2][1] + rects[2][3], wh)

    def test_work_rect_offset_preserved(self):
        """竖屏 work_rect 常带负 y（主屏左侧），起点必须用 work_top。"""
        rects = three_stack_rects(1512, -1066, 1152, 2048)
        self.assertEqual(rects[0][1], -1066)
        self.assertEqual(rects[2][1] + rects[2][3], -1066 + 2048)


class TestBandLengthHelpers(unittest.TestCase):
    """两段/三段分配的纯函数契约：有下限先满足下限，否则对半/三等分。"""

    def test_two_halves_without_mins(self):
        self.assertEqual(wm._two_band_lengths(1000, [0, 0]), [500, 500])
        self.assertEqual(wm._two_band_lengths(1001, [0, 0]), [500, 501])

    def test_two_respects_minimum(self):
        self.assertEqual(wm._two_band_lengths(1000, [700, 0]), [700, 300])

    def test_two_infeasible_falls_back_to_halves(self):
        self.assertEqual(wm._two_band_lengths(1000, [800, 800]), [500, 500])

    def test_three_ideal_split_with_remainder_first(self):
        self.assertEqual(wm._three_stack_heights(2048, [0, 0, 0]),
                         [683, 683, 682])

    def test_three_respects_all_minimums(self):
        # 真机 DELL 竖屏：工作区 1920，扣掉 31px 菜单栏条带后 1889
        self.assertEqual(wm._three_stack_heights(1889, [752, 520, 496]),
                         [753, 568, 568])

    def test_three_infeasible_falls_back_to_equal(self):
        self.assertEqual(wm._three_stack_heights(900, [600, 600, 600]),
                         [300, 300, 300])

    def test_partial_mins_still_honoured(self):
        """只探到部分窗口的最小尺寸时，也要先满足已知的那个。"""
        self.assertEqual(wm._three_stack_heights(1000, [600, 0, 0]),
                         [600, 200, 200])


@unittest.skipIf(sys.platform != "darwin",
                 "本类测的是 windows_mac.snap_three_stack：macOS 的标题栏"
                 "会钳制写入，理想几何才需要单独一套算法；Windows 侧没有"
                 "这个前提（对应实现见 windows.py:snap_three_stack）")
class TestThreeStackWrites(unittest.TestCase):
    """观测 snap_three_stack 实际写给 set_window_rect 的矩形。

    这是本次修的核心回归：中/下段起点必须由「上一段理想高度」推出，
    不能由上一段实测高度推出——macOS 会把顶段整体下压约 31px（标题栏），
    若用它作起点，偏移会逐段传导、放大成缝隙。
    """

    def setUp(self):
        self._prev_set = wm.set_window_rect
        self._prev_get = wm.get_window_rect
        self._prev_mons = wm.monitors.enum_monitors
        self.writes = []
        # 模拟系统钳制：顶段被下压 31px（标题栏），其余按写入生效
        self._drawn = {}

        def fake_set(hwnd, x, y, w, h, activate=True, **_k):
            self.writes.append((hwnd, (x, y, w, h)))
            self._drawn[hwnd] = (x, y + 31 if h == 682 and y == -1066 else y, w, h)
            return True

        def fake_get(hwnd):
            return self._drawn.get(hwnd, (0, 0, 0, 0))

        wm.set_window_rect = fake_set
        wm.get_window_rect = fake_get
        wm.monitors.enum_monitors = lambda force=False: [
            Mon("Mi", 1512, -1066, 1152, 2048, 1512, -1066, 1152, 2048)]

    def tearDown(self):
        wm.set_window_rect = self._prev_set
        wm.get_window_rect = self._prev_get
        wm.monitors.enum_monitors = self._prev_mons

    def test_mid_and_bottom_use_ideal_origins(self):
        """中/下段起点按理想高度累加，不吃上一段的 31px 偏移。"""
        wm._pinned_target = None
        ok = wm.snap_three_stack(top_hwnd="A::a", mid_hwnd="B::b",
                                 bot_hwnd="C::c", use_pinned=False, monitor=0)
        self.assertTrue(ok)
        self.assertEqual(len(self.writes), 3)
        rects = [r for _, r in self.writes]
        # 三段高度必须等分且只差 1px 以内（2048 % 3 == 2）
        heights = [r[3] for r in rects]
        self.assertEqual(sum(heights), 2048)
        self.assertLessEqual(max(heights) - min(heights), 1)
        # 关键：中段起点 = 顶段理想底部，而不是顶段实测底部(+31)
        self.assertEqual(rects[0][1], -1066)
        self.assertEqual(rects[1][1], -1066 + heights[0])
        self.assertEqual(rects[2][1], -1066 + heights[0] + heights[1])
        # 末段必须正好收在工作区底部
        self.assertEqual(rects[2][1] + rects[2][3], -1066 + 2048)


@unittest.skipIf(sys.platform != "darwin",
                 "本类驱动 windows_mac.snap_three_stack 的真实代码路径，"
                 "依赖 macOS 的标题栏钳制前提；Windows 侧另有实现。")
class TestThreeStackLearnsClamp(unittest.TestCase):
    """冷缓存下被 App 最小尺寸顶大时，snap_three_stack 必须自愈。

    真机日志（2026-11-28 21:18，Mi 竖屏 work 1512x2048）：底部 zenclean 请求
    h=672，被系统顶到 752，读回「已达可达边界 偏差=80」，于是末段压出工作区
    底边约 80px（用户看到的「竖排不准」）。根因不是几何算法错——_three_stack_heights
    拿到 752 这个下限就能排出 [633,632,752] 的无缝布局——而是 snap_three_stack
    从不把这次实测到的下限记回 _QUAD_MIN_CACHE，也不按新下限重排：四宫格排完会
    读回实测并自愈（_quad_min_remember + 二趟），三栏却不会。结果同样的 80px
    偏差每次竖排都会复现，直到用户手动点「测最小尺寸」。

    这里用假几何复刻「App 把 bot 顶到 752」，断言三栏排完应当：
      ① 实测到的 752 下限被记进缓存（下次含四格/容量提示直接有据）；
      ② 末段最终写进去的格子高度就是它的最小高（不再压出底边）；
      ③ 三段按实测几何首尾相接、不越过工作区底边。
    """

    def setUp(self):
        self._prev_set = wm.set_window_rect
        self._prev_fresh = wm._fresh_rect
        self._prev_cg = wm._cg_rect
        self._prev_list = wm.list_target_windows
        self._prev_mons = wm.monitors.enum_monitors
        self._prev_save = wm._quad_cache_save
        self._prev_pin = getattr(wm, "_pinned_target", None)
        self._saved_min = dict(wm._QUAD_MIN_CACHE)
        self._saved_strip = dict(wm._TOP_STRIP_CACHE)

        self.WORK = (1512, -1066, 1152, 2048)   # 竖屏 Mi：底边 = -1066+2048 = 982
        self.REAL_MIN_H = {"C::c": 752}          # 仅 bot 有最小高约束，复刻真机

        self.writes = []          # 每次写入：(hwnd, rect)
        self.rect = {}            # 系统「实测」几何（含 App 顶大）
        self.save_calls = []

        def fake_set(hwnd, x, y, w, h, activate=True, **_k):
            self.writes.append((hwnd, (x, y, w, h)))
            real_h = max(int(h), self.REAL_MIN_H.get(hwnd, 0))
            self.rect[hwnd] = (x, y, w, real_h)
            return True

        def fake_fresh(hwnd):
            return self.rect.get(hwnd, (0, 0, 0, 0))

        def fake_cg(hwnd):
            return self.rect.get(hwnd, (0, 0, 0, 0))

        def fake_list():
            return [
                {"hwnd": "A::a", "owner": "A", "name": "a", "pid": 41001,
                 "x": 0, "y": 0, "w": 600, "h": 400},
                {"hwnd": "B::b", "owner": "B", "name": "b", "pid": 41002,
                 "x": 0, "y": 0, "w": 600, "h": 400},
                {"hwnd": "C::c", "owner": "C", "name": "c", "pid": 41003,
                 "x": 0, "y": 0, "w": 600, "h": 400},
            ]

        wm.set_window_rect = fake_set
        wm._fresh_rect = fake_fresh
        wm._cg_rect = fake_cg
        wm.list_target_windows = fake_list
        wm.monitors.enum_monitors = lambda force=False: [
            Mon("Mi", *self.WORK[:2], self.WORK[2], self.WORK[3], *self.WORK)]
        wm._quad_cache_save = lambda: self.save_calls.append(1)
        wm._pinned_target = None
        wm._QUAD_MIN_CACHE.clear()
        wm._TOP_STRIP_CACHE.clear()

    def tearDown(self):
        wm.set_window_rect = self._prev_set
        wm._fresh_rect = self._prev_fresh
        wm._cg_rect = self._prev_cg
        wm.list_target_windows = self._prev_list
        wm.monitors.enum_monitors = self._prev_mons
        wm._quad_cache_save = self._prev_save
        wm._pinned_target = self._prev_pin
        wm._QUAD_MIN_CACHE.clear()
        wm._QUAD_MIN_CACHE.update(self._saved_min)
        wm._TOP_STRIP_CACHE.clear()
        wm._TOP_STRIP_CACHE.update(self._saved_strip)

    def _last_band(self, hwnd):
        for h, r in reversed(self.writes):
            if h == hwnd:
                return r
        return None

    def test_bot_clamp_is_learned_into_cache(self):
        """实测到的最小高必须记回 _QUAD_MIN_CACHE，供后续复用。"""
        wm.snap_three_stack(top_hwnd="A::a", mid_hwnd="B::b",
                            bot_hwnd="C::c", use_pinned=False, monitor=0)
        self.assertIn("C::c", wm._QUAD_MIN_CACHE,
                      "三栏应把被顶大的 752 记进缓存（与四宫格自愈一致）")
        self.assertGreaterEqual(wm._QUAD_MIN_CACHE["C::c"][1], self.REAL_MIN_H["C::c"])

    def test_bottom_band_honours_clamped_min(self):
        """末段最终写入的格子高度应等于它的最小高，而不是被理想等分的 672。"""
        wm.snap_three_stack(top_hwnd="A::a", mid_hwnd="B::b",
                            bot_hwnd="C::c", use_pinned=False, monitor=0)
        bot_band = self._last_band("C::c")
        self.assertIsNotNone(bot_band)
        self.assertEqual(bot_band[3], self.REAL_MIN_H["C::c"],
                         "末段应按实测最小高留位，避免被顶大后压出底边")

    def test_no_overflow_past_work_bottom(self):
        """按实测几何：三段首尾相接，末段不越过工作区底边（982）。"""
        wl, wt, ww, wh = self.WORK
        bottom = wt + wh
        wm.snap_three_stack(top_hwnd="A::a", mid_hwnd="B::b",
                            bot_hwnd="C::c", use_pinned=False, monitor=0)
        # 取每扇窗最终实测几何，按其在排列顺序（上/中/下）排
        seq = [self.rect[h] for h in ("A::a", "B::b", "C::c")]
        for r in seq:
            self.assertLessEqual(r[1] + r[3], bottom + 8,
                                 f"窗口 {r} 越过工作区底边 {bottom}")
        # 相邻段不重叠（下一段起点 >= 上一段底边，容 8px 取整误差）
        self.assertGreaterEqual(seq[1][1], seq[0][1] + seq[0][3] - 8)
        self.assertGreaterEqual(seq[2][1], seq[1][1] + seq[1][3] - 8)

    def test_learned_min_is_persisted(self):
        """学到最小尺寸后必须落盘，跨会话生效（quad_cache.json）。"""
        wm.snap_three_stack(top_hwnd="A::a", mid_hwnd="B::b",
                            bot_hwnd="C::c", use_pinned=False, monitor=0)
        self.assertGreaterEqual(len(self.save_calls), 1,
                                "学到新的最小尺寸后应调用 _quad_cache_save 落盘")

    def test_warm_cache_lands_in_one_pass_without_overflow(self):
        """缓存已含 752 时，一趟到位：bot=752、三段不越过底边。"""
        wm._quad_min_remember("C::c", (400, 752))
        self.writes.clear()
        self.rect.clear()
        wm.snap_three_stack(top_hwnd="A::a", mid_hwnd="B::b",
                            bot_hwnd="C::c", use_pinned=False, monitor=0)
        wl, wt, ww, wh = self.WORK
        bottom = wt + wh
        # 末段最终格子 = 752，且实测底边贴合工作区底
        bot_band = self._last_band("C::c")
        self.assertEqual(bot_band[3], 752)
        self.assertLessEqual(self.rect["C::c"][1] + self.rect["C::c"][3], bottom + 8)


@unittest.skipIf(sys.platform != "darwin",
                 "本类驱动 windows_mac.snap_three_stack 的真实代码路径；"
                 "Windows 侧另有实现。")
class TestThreeStackLearnsMaxCap(unittest.TestCase):
    """App 有**最大尺寸**时，格子必须让位，三栏不能硬塞。

    真机 2026-11-28 竖屏三栏实测（Mi 竖屏 work 1512x2048）：
      下=System Settings，请求 w=1152 实测只有 754（App 最大窗宽）；
      下=千问办公控制器，请求 h=672 实测只有 260（固定尺寸面板）。
    这类「写大了被顶回更小」与「写小了被顶大」方向相反，但同样会让三段
    接不上：格子按理想等分切，窗口却撑不满，末段底边离屏底差一大截
    （实测 560 vs 982）。

    四宫格早已处理这一类（_QUAD_MAX_CACHE + 只收紧不放宽 + 二趟重排），
    三栏只学了最小尺寸、没学尺寸上限。这里断言三栏排完应当：
      ① 实测到的上限被记进 _QUAD_MAX_CACHE；
      ② 末段格子不再要求超过 App 能给的尺寸（不会被顶回）；
      ③ 三段按实测几何首尾相接、不越过工作区底边。
    """

    def setUp(self):
        self._prev_set = wm.set_window_rect
        self._prev_fresh = wm._fresh_rect
        self._prev_cg = wm._cg_rect
        self._prev_list = wm.list_target_windows
        self._prev_mons = wm.monitors.enum_monitors
        self._prev_save = wm._quad_cache_save
        self._prev_pin = getattr(wm, "_pinned_target", None)
        self._saved_min = dict(wm._QUAD_MIN_CACHE)
        self._saved_max = dict(wm._QUAD_MAX_CACHE)
        self._saved_strip = dict(wm._TOP_STRIP_CACHE)

        self.WORK = (1512, -1066, 1152, 2048)
        # bot 是固定尺寸面板：无论请求多大，实测就是 480x260。
        self.REAL_CAP = {"C::c": (480, 260)}

        self.writes = []
        self.rect = {}
        self.save_calls = []

        def fake_set(hwnd, x, y, w, h, activate=True, **_k):
            self.writes.append((hwnd, (x, y, w, h)))
            cap = self.REAL_CAP.get(hwnd)
            if cap:
                self.rect[hwnd] = (x, y, cap[0], cap[1])
            else:
                self.rect[hwnd] = (x, y, w, h)
            return True

        wm.set_window_rect = fake_set
        wm._fresh_rect = lambda h: self.rect.get(h, (0, 0, 0, 0))
        wm._cg_rect = lambda h: self.rect.get(h, (0, 0, 0, 0))
        wm.list_target_windows = lambda: [
            {"hwnd": "A::a", "owner": "A", "name": "a", "pid": 42001,
             "x": 0, "y": 0, "w": 600, "h": 400},
            {"hwnd": "B::b", "owner": "B", "name": "b", "pid": 42002,
             "x": 0, "y": 0, "w": 600, "h": 400},
            {"hwnd": "C::c", "owner": "C", "name": "c", "pid": 42003,
             "x": 0, "y": 0, "w": 600, "h": 400},
        ]
        wm.monitors.enum_monitors = lambda force=False: [
            Mon("Mi", *self.WORK[:2], self.WORK[2], self.WORK[3], *self.WORK)]
        wm._quad_cache_save = lambda: self.save_calls.append(1)
        wm._pinned_target = None
        wm._QUAD_MIN_CACHE.clear()
        wm._QUAD_MAX_CACHE.clear()
        wm._TOP_STRIP_CACHE.clear()

    def tearDown(self):
        wm.set_window_rect = self._prev_set
        wm._fresh_rect = self._prev_fresh
        wm._cg_rect = self._prev_cg
        wm.list_target_windows = self._prev_list
        wm.monitors.enum_monitors = self._prev_mons
        wm._quad_cache_save = self._prev_save
        wm._pinned_target = self._prev_pin
        wm._QUAD_MIN_CACHE.clear()
        wm._QUAD_MIN_CACHE.update(self._saved_min)
        wm._QUAD_MAX_CACHE.clear()
        wm._QUAD_MAX_CACHE.update(self._saved_max)
        wm._TOP_STRIP_CACHE.clear()
        wm._TOP_STRIP_CACHE.update(self._saved_strip)

    def test_cap_is_learned_into_max_cache(self):
        """实测到的尺寸上限必须记进 _QUAD_MAX_CACHE（与四宫格同源）。"""
        wm.snap_three_stack(top_hwnd="A::a", mid_hwnd="B::b",
                            bot_hwnd="C::c", use_pinned=False, monitor=0)
        self.assertIn("C::c", wm._QUAD_MAX_CACHE,
                      "三栏应把实测到的尺寸上限记进缓存")
        cap = wm._QUAD_MAX_CACHE["C::c"]
        self.assertEqual(cap[0], self.REAL_CAP["C::c"][0])
        self.assertEqual(cap[1], self.REAL_CAP["C::c"][1])

    def test_bottom_band_does_not_exceed_app_cap(self):
        """末段请求的格子高度不得超过 App 能给的 260（否则会被顶回）。"""
        wm.snap_three_stack(top_hwnd="A::a", mid_hwnd="B::b",
                            bot_hwnd="C::c", use_pinned=False, monitor=0)
        bot_band = None
        for h, r in reversed(self.writes):
            if h == "C::c":
                bot_band = r
                break
        self.assertIsNotNone(bot_band)
        self.assertLessEqual(bot_band[3], self.REAL_CAP["C::c"][1],
                             "末段格子高度不应超过 App 的实测上限")

    def test_no_overflow_past_work_bottom(self):
        """按实测几何：三段首尾相接，末段不越过工作区底边（982）。"""
        wl, wt, ww, wh = self.WORK
        bottom = wt + wh
        wm.snap_three_stack(top_hwnd="A::a", mid_hwnd="B::b",
                            bot_hwnd="C::c", use_pinned=False, monitor=0)
        seq = [self.rect[h] for h in ("A::a", "B::b", "C::c")]
        for r in seq:
            self.assertLessEqual(r[1] + r[3], bottom + 8,
                                 f"窗口 {r} 越过工作区底边 {bottom}")
        self.assertGreaterEqual(seq[1][1], seq[0][1] + seq[0][3] - 8)
        self.assertGreaterEqual(seq[2][1], seq[1][1] + seq[1][3] - 8)

    def test_bottom_band_is_flush_with_work_bottom(self):
        """末段必须贴住工作区底边（982），不能浮在中间、底部空一大截。

        末段只有 260 高（App 固定尺寸）时，空出来的 422px 应补给上/中段，
        末段仍贴底——否则用户看到的是「三个窗口挤在上半屏、下面一大片空」。
        """
        wl, wt, ww, wh = self.WORK
        bottom = wt + wh
        wm.snap_three_stack(top_hwnd="A::a", mid_hwnd="B::b",
                            bot_hwnd="C::c", use_pinned=False, monitor=0)
        bot = self.rect["C::c"]
        self.assertAlmostEqual(bot[1] + bot[3], bottom, delta=8,
                               msg="末段底边应贴住工作区底边 %d，实测 %d"
                                   % (bottom, bot[1] + bot[3]))

    def test_learned_cap_is_persisted(self):
        """学到尺寸上限后必须落盘，跨会话生效。"""
        wm.snap_three_stack(top_hwnd="A::a", mid_hwnd="B::b",
                            bot_hwnd="C::c", use_pinned=False, monitor=0)
        self.assertGreaterEqual(len(self.save_calls), 1,
                                "学到新的尺寸上限后应调用 _quad_cache_save 落盘")

    def test_cap_logging_formats_without_error(self):
        """上限那条日志必须能成功格式化（%d 收到数字而不是列表）。"""
        import logging
        errors = []
        messages = []

        class _Err(logging.Handler):
            def emit(self, record):
                # %-格式化发生在 getMessage() 里；参数类型不对就在这里炸
                try:
                    messages.append(record.getMessage())
                except Exception:  # noqa: BLE001
                    errors.append(record)

            def handleError(self, record):
                errors.append(record)

        handler = _Err()
        logger = logging.getLogger("windows_mac")
        old_level = logger.level
        logger.setLevel(logging.INFO)   # 默认 root 是 WARNING，info 会被过滤
        logger.addHandler(handler)
        try:
            wm.snap_three_stack(top_hwnd="A::a", mid_hwnd="B::b",
                                bot_hwnd="C::c", use_pinned=False, monitor=0)
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)
        self.assertEqual(errors, [],
                         "上限学习日志格式化失败（logging 会吞掉异常并中断"
                         "学习循环的收尾）")
        cap_msgs = [m for m in messages if "最大尺寸" in m]
        self.assertTrue(cap_msgs, "应记录一条上限学习日志")


@unittest.skipIf(sys.platform != "darwin",
                 "本类驱动 windows_mac.snap_three_stack 的真实代码路径；"
                 "Windows 侧另有实现。")
class TestThreeStackTopPushNotMistakenForCap(unittest.TestCase):
    """顶边被菜单栏下压，不许被误判成 App 的尺寸上限。

    真机 2026-11-28 竖屏三栏实测：顶段 WorkBuddy 请求 h=684，macOS 把顶边
    下压 31px，place_tile 补偿后实际写入 653。旧的上限判定拿「请求高度」
    与「读回高度」比，653 < 684 就把 653 当成了 App 的尺寸上限并写进缓存——
    可它其实是菜单栏占位，把上限记进去会让这个窗口**永久**只能占 653 高。

    正确基准是「实际写入的高度」（place_tile 的返回值，含下压补偿）。
    """

    def setUp(self):
        self._prev_set = wm.set_window_rect
        self._prev_fresh = wm._fresh_rect
        self._prev_cg = wm._cg_rect
        self._prev_list = wm.list_target_windows
        self._prev_mons = wm.monitors.enum_monitors
        self._prev_pin = getattr(wm, "_pinned_target", None)
        self._saved_min = dict(wm._QUAD_MIN_CACHE)
        self._saved_max = dict(wm._QUAD_MAX_CACHE)
        self._saved_strip = dict(wm._TOP_STRIP_CACHE)

        self.WORK = (1512, -1066, 1152, 2048)
        self.PUSH = 31          # 菜单栏下压
        self.writes = []
        self.rect = {}

        def fake_set(hwnd, x, y, w, h, activate=True, **_k):
            self.writes.append((hwnd, (x, y, w, h)))
            # 贴工作区顶边（y == work_top）时，系统把顶边下压 PUSH；
            # 其它位置不动。补偿后 place_tile 会以 y=-1035 重写一次高度。
            eff_y = y + self.PUSH if y == self.WORK[1] else y
            self.rect[hwnd] = (x, eff_y, w, h)
            return True

        def fake_fresh(hwnd):
            return self.rect.get(hwnd, (0, 0, 0, 0))

        def fake_cg(hwnd):
            # 写入前后的 CG 几何必须不同，否则 place_tile 认为「写没生效」
            # 而放弃高度补偿（真机上写入生效时 CG 几何是变的）。
            r = self.rect.get(hwnd)
            if r is None:
                return (0, 0, 0, 0)
            return (r[0], r[1] - self.PUSH if r[1] != self.WORK[1] else r[1],
                    r[2], r[3])

        wm.set_window_rect = fake_set
        wm._fresh_rect = fake_fresh
        wm._cg_rect = fake_cg
        wm.list_target_windows = lambda: [
            {"hwnd": "A::a", "owner": "A", "name": "a", "pid": 43001,
             "x": 0, "y": 0, "w": 600, "h": 400},
            {"hwnd": "B::b", "owner": "B", "name": "b", "pid": 43002,
             "x": 0, "y": 0, "w": 600, "h": 400},
            {"hwnd": "C::c", "owner": "C", "name": "c", "pid": 43003,
             "x": 0, "y": 0, "w": 600, "h": 400},
        ]
        wm.monitors.enum_monitors = lambda force=False: [
            Mon("Mi", *self.WORK[:2], self.WORK[2], self.WORK[3], *self.WORK)]
        wm._pinned_target = None
        wm._QUAD_MIN_CACHE.clear()
        wm._QUAD_MAX_CACHE.clear()
        wm._TOP_STRIP_CACHE.clear()

    def tearDown(self):
        wm.set_window_rect = self._prev_set
        wm._fresh_rect = self._prev_fresh
        wm._cg_rect = self._prev_cg
        wm.list_target_windows = self._prev_list
        wm.monitors.enum_monitors = self._prev_mons
        wm._pinned_target = self._prev_pin
        wm._QUAD_MIN_CACHE.clear()
        wm._QUAD_MIN_CACHE.update(self._saved_min)
        wm._QUAD_MAX_CACHE.clear()
        wm._QUAD_MAX_CACHE.update(self._saved_max)
        wm._TOP_STRIP_CACHE.clear()
        wm._TOP_STRIP_CACHE.update(self._saved_strip)

    def test_top_push_is_not_recorded_as_size_cap(self):
        """顶边下压不得写进 _QUAD_MAX_CACHE（那会让它永久只能占矮格子）。"""
        wm.snap_three_stack(top_hwnd="A::a", mid_hwnd="B::b",
                            bot_hwnd="C::c", use_pinned=False, monitor=0)
        self.assertNotIn("A::a", wm._QUAD_MAX_CACHE,
                         "菜单栏下压不是 App 尺寸上限，不该记进 _QUAD_MAX_CACHE")


@unittest.skipIf(sys.platform != "darwin",
                 "本类驱动 windows_mac.snap_three_stack 的真实代码路径；"
                 "Windows 侧另有实现。")
class TestThreeStackStripLearnsWithClampedTop(unittest.TestCase):
    """顶段**同时**被顶大时，条带仍要学到——否则顶段压住中段。

    真机 2026-11-28 竖屏三栏实测：顶段 zenclean 最小高 752（> 格子 683），
    被 App 顶大；同时菜单栏把顶边下压 31px。旧实现的条带判据掺了高度条件
    （abs(读回高 - 写入高) <= 8），顶段一被顶大就不成立 → 条带永远学不到 →
    后续分高一直按整屏高 2048 算 → 顶段比工作区高出一个条带 → 压住中段
    （真机实测压住 23px，脚本报 FAIL）。

    这里断言：顶段被顶大 + 顶边下压同时发生时，条带仍被学到，且三段
    按实测几何首尾相接、互不重叠。
    """

    def setUp(self):
        self._prev_set = wm.set_window_rect
        self._prev_fresh = wm._fresh_rect
        self._prev_cg = wm._cg_rect
        self._prev_list = wm.list_target_windows
        self._prev_mons = wm.monitors.enum_monitors
        self._prev_pin = getattr(wm, "_pinned_target", None)
        self._saved_min = dict(wm._QUAD_MIN_CACHE)
        self._saved_max = dict(wm._QUAD_MAX_CACHE)
        self._saved_strip = dict(wm._TOP_STRIP_CACHE)

        self.WORK = (1512, -1066, 1152, 2048)
        self.PUSH = 31            # 菜单栏下压
        self.TOP_MIN_H = 752      # 顶段最小高（被 App 顶大）
        self.writes = []
        self.rect = {}

        def fake_set(hwnd, x, y, w, h, activate=True, **_k):
            self.writes.append((hwnd, (x, y, w, h)))
            eff_y = y + self.PUSH if y == self.WORK[1] else y
            # 顶段被 App 顶大到最小高
            eff_h = max(h, self.TOP_MIN_H) if hwnd == "A::a" else h
            self.rect[hwnd] = (x, eff_y, w, eff_h)
            return True

        def fake_fresh(hwnd):
            return self.rect.get(hwnd, (0, 0, 0, 0))

        def fake_cg(hwnd):
            r = self.rect.get(hwnd)
            if r is None:
                return (0, 0, 0, 0)
            return (r[0], r[1] - self.PUSH if r[1] != self.WORK[1] else r[1],
                    r[2], r[3])

        wm.set_window_rect = fake_set
        wm._fresh_rect = fake_fresh
        wm._cg_rect = fake_cg
        wm.list_target_windows = lambda: [
            {"hwnd": "A::a", "owner": "A", "name": "a", "pid": 44001,
             "x": 0, "y": 0, "w": 600, "h": 400},
            {"hwnd": "B::b", "owner": "B", "name": "b", "pid": 44002,
             "x": 0, "y": 0, "w": 600, "h": 400},
            {"hwnd": "C::c", "owner": "C", "name": "c", "pid": 44003,
             "x": 0, "y": 0, "w": 600, "h": 400},
        ]
        wm.monitors.enum_monitors = lambda force=False: [
            Mon("Mi", *self.WORK[:2], self.WORK[2], self.WORK[3], *self.WORK)]
        wm._pinned_target = None
        wm._QUAD_MIN_CACHE.clear()
        wm._QUAD_MAX_CACHE.clear()
        wm._TOP_STRIP_CACHE.clear()

    def tearDown(self):
        wm.set_window_rect = self._prev_set
        wm._fresh_rect = self._prev_fresh
        wm._cg_rect = self._prev_cg
        wm.list_target_windows = self._prev_list
        wm.monitors.enum_monitors = self._prev_mons
        wm._pinned_target = self._prev_pin
        wm._QUAD_MIN_CACHE.clear()
        wm._QUAD_MIN_CACHE.update(self._saved_min)
        wm._QUAD_MAX_CACHE.clear()
        wm._QUAD_MAX_CACHE.update(self._saved_max)
        wm._TOP_STRIP_CACHE.clear()
        wm._TOP_STRIP_CACHE.update(self._saved_strip)

    def test_strip_is_learned_even_when_top_is_clamped(self):
        """顶段被顶大时，菜单栏条带仍要被学到（否则顶段压住中段）。"""
        wm.snap_three_stack(top_hwnd="A::a", mid_hwnd="B::b",
                            bot_hwnd="C::c", use_pinned=False, monitor=0)
        self.assertIn(("Mi", 0), wm._TOP_STRIP_CACHE,
                      "顶段被顶大时菜单栏条带仍要学到")
        self.assertEqual(wm._TOP_STRIP_CACHE[("Mi", 0)], self.PUSH)

    def test_top_does_not_overlap_middle(self):
        """三段按实测几何首尾相接、互不重叠。"""
        wl, wt, ww, wh = self.WORK
        wm.snap_three_stack(top_hwnd="A::a", mid_hwnd="B::b",
                            bot_hwnd="C::c", use_pinned=False, monitor=0)
        top = self.rect["A::a"]
        mid = self.rect["B::b"]
        bot = self.rect["C::c"]
        self.assertLessEqual(top[1] + top[3], mid[1] + 1,
                             "顶段压住中段 %dpx" % (top[1] + top[3] - mid[1]))
        self.assertLessEqual(mid[1] + mid[3], bot[1] + 1,
                             "中段压住末段 %dpx" % (mid[1] + mid[3] - bot[1]))

    def test_bottom_is_flush_with_work_bottom(self):
        """末段底边贴住工作区底（982）。"""
        wl, wt, ww, wh = self.WORK
        wm.snap_three_stack(top_hwnd="A::a", mid_hwnd="B::b",
                            bot_hwnd="C::c", use_pinned=False, monitor=0)
        bot = self.rect["C::c"]
        self.assertAlmostEqual(bot[1] + bot[3], wt + wh, delta=8,
                               msg="末段底边应贴住工作区底边")


if __name__ == "__main__":
    unittest.main()
