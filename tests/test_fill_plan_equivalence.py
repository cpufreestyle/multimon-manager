#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fill_all_monitors 重构的**差分等价性**验证：新旧实现必须摆放完全一致。

背景：跨屏铺满的分配决策原在 windows.py / windows_mac.py 里各写一份
（235/238 行，几乎逐行重复），现抽到 fill_plan。重构必须**行为零变化**，
所以这里把旧实现（从 git 取出的原始文件）与新实现喂**完全相同的输入**，
比对「每个窗口被摆到哪个矩形」——只要有一个坐标不同就说明重构改了行为。

两版都跑在「假显示器 + 假摆窗口」上：
- mac 版：set_window_rect
- win 版：_place_window（会先退出最大化再激活）

只用**纯决策**相关的输入维度：屏的形状/顺序、窗口池、mode、竖屏避让开关、
手动 assignments。窗口的宽高比会影响「是否适合竖屏」，所以也要造不同形状。

macOS 上跑不了 Windows 版（ctypes.windll 不存在），故用桩把 Windows API
补齐，只为导入与摆放路径；摆放动作被替换成记录，不碰真实系统。
"""
import os
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


class _Mon:
    """最小显示器替身。"""

    def __init__(self, name, x, y, w, h, primary=False):
        self.device_name = name
        self.left, self.top, self.width, self.height = x, y, w, h
        self.work_left, self.work_top = x, y
        self.work_width, self.work_height = w, h
        self.is_primary = primary

    def __repr__(self):
        return "<%s %dx%d>" % (self.device_name, self.width, self.height)


class _Win:
    """假窗口：宽高比决定「是否适合竖屏」。"""

    def __init__(self, hwnd, w, h):
        self.hwnd = hwnd
        self.w = w
        self.h = h


def _install_windows_stub():
    """让 windows.py 能在 macOS 上被导入（ctypes.windll 等）。"""
    import ctypes

    if hasattr(ctypes, "windll"):
        return

    class _Stub:
        def __init__(self, name=""):
            self.name = name

        def __call__(self, *a, **k):
            return 0

        def __getattr__(self, n):
            if n in ("restype", "argtypes"):
                return None
            return _Stub(n)

    class _WinDLL:
        def __init__(self, name=None, **kw):
            pass

        def __getattr__(self, name):
            return _Stub(name)

    ctypes.windll = _WinDLL()
    ctypes.oledll = _WinDLL()
    ctypes.WINFUNCTYPE = lambda *a: ctypes.CFUNCTYPE(*a)
    ctypes.WinDLL = _WinDLL


def _load_old_mac():
    """从 git 取出的原始 windows_mac.py（带独立模块名导入）。

    用 `git show HEAD:windows_mac.py` 现场导出到临时目录——不把旧版副本
    提交进仓库（那是几百行重复代码，只为跑一次差分测试，不值得）。
    git 不可用时跳过该用例。
    """
    import importlib.util
    import subprocess
    import tempfile
    try:
        src = subprocess.run(
            ["git", "show", "HEAD:windows_mac.py"],
            cwd=_ROOT, capture_output=True, timeout=30)
    except Exception:  # noqa: BLE001
        return None
    if src.returncode != 0:
        return None
    fd, path = tempfile.mkstemp(suffix="_old_windows_mac.py")
    with os.fdopen(fd, "wb") as f:
        f.write(src.stdout)
    try:
        spec = importlib.util.spec_from_file_location("old_windows_mac_ref", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["old_windows_mac_ref"] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        os.unlink(path)


class TestFillPlanEquivalence(unittest.TestCase):
    """新旧实现的摆放结果必须逐条相同。"""

    @classmethod
    def setUpClass(cls):
        _install_windows_stub()

    def _scenarios(self):
        """(名称, 屏列表, 窗口列表, kwargs)。"""
        mons_main = [_Mon("Main", 0, 0, 1512, 982, primary=True)]
        mons_port = [_Mon("Main", 0, 0, 1512, 982, primary=True),
                     _Mon("Mi", 1512, 0, 1152, 2048)]
        mons_two = [_Mon("A", 0, 0, 1512, 982), _Mon("B", 1512, 0, 1512, 982)]

        wide = [_Win("w1", 1200, 700), _Win("w2", 1000, 600)]
        tall = [_Win("t1", 500, 1400), _Win("t2", 480, 1200)]
        mixed = [_Win("w1", 1200, 700), _Win("t1", 500, 1400),
                 _Win("w2", 900, 500), _Win("t2", 450, 1000)]

        return [
            ("单屏整屏", mons_main, wide, {"mode": "max"}),
            ("单屏四宫格", mons_main, wide + tall, {"mode": "four_quad"}),
            ("单屏左上四分之一", mons_main, wide, {"mode": "quad"}),
            ("竖屏整屏-全宽窗", mons_port, wide, {"mode": "max"}),
            ("竖屏整屏-混合", mons_port, mixed, {"mode": "max"}),
            ("竖屏四宫格-混合", mons_port, mixed, {"mode": "four_quad"}),
            ("竖屏不避让", mons_port, wide, {"mode": "max",
                                            "filter_portrait": False}),
            ("两块横屏", mons_two, mixed, {"mode": "max"}),
            ("指定屏下标", mons_two, mixed, {"mode": "max",
                                            "monitor_indices": [1]}),
            ("指定屏下标-四宫格", mons_two, mixed, {"mode": "four_quad",
                                                  "monitor_indices": [0, 1]}),
            ("手动分配-单窗", mons_two, mixed,
             {"mode": "max", "assignments": {0: "w1", 1: "t1"}}),
            ("手动分配-auto", mons_two, mixed,
             {"mode": "max", "assignments": {0: "auto", 1: "auto"}}),
            ("手动分配-四宫格列表", mons_two, mixed,
             {"mode": "four_quad",
              "assignments": {0: ["w1", "t1", "w2", "t2"]}}),
            ("手动分配-none", mons_two, mixed,
             {"mode": "max", "assignments": {0: "none", 1: "auto"}}),
            ("手动分配-竖屏避让", mons_port, mixed,
             {"mode": "max", "assignments": {0: "auto", 1: "w1"}}),
        ]

    def _run_new(self, mons, wins, kwargs):
        """跑新实现（mac 版），返回摆放记录 [(hwnd, rect), ...]。"""
        import windows_mac as wm
        placed = []
        real_set = wm.set_window_rect
        real_mons = wm.monitors.enum_monitors
        real_list = wm.list_target_windows
        real_suitable = wm.is_window_portrait_suitable

        def fake_set(hwnd, x, y, w, h, activate=True, **_k):
            placed.append((hwnd, (int(x), int(y), int(w), int(h))))
            return True

        wm.set_window_rect = fake_set
        wm.monitors.enum_monitors = lambda force=False: list(mons)
        wm.list_target_windows = lambda use_pinned=True: [
            {"hwnd": x.hwnd, "owner": "App", "name": x.hwnd,
             "pid": 1, "x": 0, "y": 0, "w": x.w, "h": x.h} for x in wins]
        wm.is_window_portrait_suitable = _suitable_for(mons)
        try:
            wm.fill_all_monitors(**kwargs)
        finally:
            wm.set_window_rect = real_set
            wm.monitors.enum_monitors = real_mons
            wm.list_target_windows = real_list
            wm.is_window_portrait_suitable = real_suitable
        return placed

    def _run_old(self, mons, wins, kwargs):
        """跑旧实现（git 取出的原始 mac 版），返回摆放记录。"""
        old = _load_old_mac()
        if old is None:
            self.skipTest("找不到 old_windows_mac_ref.py（需先导出旧版）")
        placed = []
        real_set = old.set_window_rect
        real_mons = old.monitors.enum_monitors
        real_list = old.list_target_windows
        real_suitable = old.is_window_portrait_suitable

        def fake_set(hwnd, x, y, w, h, activate=True, **_k):
            placed.append((hwnd, (int(x), int(y), int(w), int(h))))
            return True

        old.set_window_rect = fake_set
        old.monitors.enum_monitors = lambda force=False: list(mons)
        old.list_target_windows = lambda use_pinned=True: [
            {"hwnd": x.hwnd, "owner": "App", "name": x.hwnd,
             "pid": 1, "x": 0, "y": 0, "w": x.w, "h": x.h} for x in wins]
        old.is_window_portrait_suitable = _suitable_for(mons)
        try:
            old.fill_all_monitors(**kwargs)
        finally:
            old.set_window_rect = real_set
            old.monitors.enum_monitors = real_mons
            old.list_target_windows = real_list
            old.is_window_portrait_suitable = real_suitable
        return placed

    def test_new_matches_old_for_all_scenarios(self):
        """15 个场景，新旧实现的摆放结果必须逐条一致。"""
        for name, mons, wins, kwargs in self._scenarios():
            with self.subTest(scenario=name):
                old = self._run_old(mons, wins, kwargs)
                new = self._run_new(mons, wins, kwargs)
                self.assertEqual(new, old,
                                 "重构改变了行为：%s\n旧=%s\n新=%s"
                                 % (name, old, new))

    def _run_win(self, mod, mons, wins, kwargs, old=False):
        """跑 Windows 版（导入给定模块），返回摆放记录。"""
        placed = []
        real_place = mod._place_window
        real_mons = mod.monitors.enum_monitors
        real_list = mod.list_target_windows
        real_suitable = mod.is_window_portrait_suitable

        def fake_place(hwnd, x, y, w, h):
            placed.append((hwnd, (int(x), int(y), int(w), int(h))))
            return True

        mod._place_window = fake_place
        mod.monitors.enum_monitors = lambda force=False: list(mons)
        mod.list_target_windows = lambda use_pinned=True: [
            {"hwnd": x.hwnd, "owner": "App", "name": x.hwnd,
             "pid": 1, "x": 0, "y": 0, "w": x.w, "h": x.h} for x in wins]
        mod.is_window_portrait_suitable = _suitable_for(mons)
        try:
            mod.fill_all_monitors(**kwargs)
        finally:
            mod._place_window = real_place
            mod.monitors.enum_monitors = real_mons
            mod.list_target_windows = real_list
            mod.is_window_portrait_suitable = real_suitable
        return placed

    def test_windows_new_matches_old(self):
        """Windows 版同样必须零行为变化（macOS 上用 windll 桩跑）。"""
        _install_windows_stub()
        import importlib.util
        import subprocess
        import tempfile
        try:
            src = subprocess.run(
                ["git", "show", "HEAD:windows.py"],
                cwd=_ROOT, capture_output=True, timeout=30)
        except Exception:  # noqa: BLE001
            self.skipTest("git 不可用，无法取旧版 Windows 实现")
        if src.returncode != 0:
            self.skipTest("git 不可用，无法取旧版 Windows 实现")
        fd, old_path = tempfile.mkstemp(suffix="_old_windows.py")
        with os.fdopen(fd, "wb") as f:
            f.write(src.stdout)

        def _load(path, name):
            spec = importlib.util.spec_from_file_location(name, path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[name] = mod
            spec.loader.exec_module(mod)
            return mod

        try:
            old_mod = _load(old_path, "old_windows_ref")
            import windows as new_mod
            for name, mons, wins, kwargs in self._scenarios():
                with self.subTest(scenario=name):
                    old = self._run_win(old_mod, mons, wins, kwargs, old=True)
                    new = self._run_win(new_mod, mons, wins, kwargs)
                    self.assertEqual(new, old,
                                     "Windows 版重构改变了行为：%s\n旧=%s\n新=%s"
                                     % (name, old, new))
        finally:
            os.unlink(old_path)


def _suitable_for(mons):
    """造一个 is_window_portrait_suitable 替身。

    规则：窗口宽高比明显偏纵向（高>宽）才算适合竖屏——与真实实现同语义。
    """
    def suitable(hwnd, mon):
        if mon is None:
            return False
        w = getattr(hwnd, "w", 0)
        h = getattr(hwnd, "h", 0)
        if not (w and h):
            return False
        portrait = (mon.height > mon.width) or (mon.work_height > mon.work_width)
        if portrait:
            return h > w          # 纵向窗适合竖屏
        return True                # 横屏不挑
    return suitable


if __name__ == "__main__":
    unittest.main(verbosity=2)
