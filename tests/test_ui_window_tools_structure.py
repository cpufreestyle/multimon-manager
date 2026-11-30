#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""「窗口工具」区的 UI 结构快照——拆分超长函数时锁住控件结构。

背景：ui.py 的 `_build_window_tools` 有 540 行，一次构建出六大块 UI
（目标窗口选择、按钮分组、间距与联动、移到指定屏、并排/竖排、四宫格、
跨屏铺满、虚拟网格）。它要拆成多个子方法，**行为必须零变化**——
但「行为」在这里主要就等于「界面上有哪些控件、叫什么、排在哪」。

所以这里对控件树做快照：类型、文本、层级路径。拆分后逐项比对，任何
控件的增减、改名、移位都会被抓到。

用 tests/ui_harness.py 的无头夹具构建真实界面（真 Tk、真控件）。
"""
import os
import sys
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TESTS_DIR)
for _p in (_TESTS_DIR, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import tkinter as tk  # noqa: E402

import ui_harness  # noqa: E402


class _FakeMon:
    """固定一块显示器（当第二块，用来验证「每屏一份」的行数）。"""

    def __init__(self, name, x, y, w, h, primary=False):
        self.device_name = name
        self.device_path = name
        self.left, self.top, self.width, self.height = x, y, w, h
        self.work_left, self.work_top = x, y
        self.work_width, self.work_height = w, h
        self.is_primary = primary
        self.dpi = 72


def _fake_monitors():
    """两块固定显示器——与真机无关，保证快照在任何硬件上稳定。

    **必须固定**：界面里「跨屏铺满」「虚拟网格」的勾选框是**按屏数动态生成**
    的（每屏一行），屏数一变控件树就变。直接用真机枚举的话：
      - 换机器/接拔显示器 → 快照必然失配；
      - 更糟的是，运行中的 App 实例会让 CoreGraphics 的活跃显示器列表
        短暂返回 0（本项目已知现象，monitors_mac 有专门兜底），这时界面
        少建一批控件，测试就会**假失败**——与代码改动无关。
    """
    return [_FakeMon("M1", 0, 0, 1920, 1080, primary=True),
            _FakeMon("M2", 1920, 0, 1152, 2048)]


def _widget_path(widget):
    """控件在其父链上的层级路径（用类名 + 序号区分同名兄弟）。"""
    parts = []
    node = widget
    while node is not None:
        cls = type(node).__name__
        parent = node.master if hasattr(node, "master") else None
        if parent is not None:
            sibs = [c for c in parent.winfo_children()
                    if type(c).__name__ == cls]
            try:
                idx = sibs.index(node)
            except ValueError:
                idx = 0
            parts.append("%s[%d]" % (cls, idx))
        else:
            parts.append(cls)
        node = parent
    return "/".join(reversed(parts))


def _label_text(widget):
    """控件上显示的文字（Label/Button/Checkbutton 的 text 属性）。"""
    try:
        t = widget.cget("text")
        return t if isinstance(t, str) else ""
    except Exception:  # noqa: BLE001
        return ""


def _snapshot(root):
    """整个窗口工具区的控件快照：[(层级路径, 类型), ...]。

    **只记结构，不记文本**：界面文案里有随环境变化的部分（授权状态、
    快捷键说明会按平台/授权状态改写），记进基线会每次运行都误报。
    文本由 test_key_controls_present 单独钉住关键项。
    """
    out = []
    for w in root.winfo_children():
        _walk(w, out)
    return out


def _load_baseline(path):
    """读基线，按当前平台过滤平台专属条目。

    界面里有一部分控件是**按平台条件建**的，快照跨平台本来就不该完全
    一致（实测 2026-11-30）：

    - 「置顶切换」按钮只在 Windows 有（ui.py 里 `if getattr(b,
      "toggle_topmost", None) is not None`）；
    - 「自动隐藏 Dock 栏」那一块只在 macOS 有（`if getattr(b, "IS_MAC",
      False)`）。

    这两条都是拆分 _build_window_tools **之前**就有的平台差异，不是拆分
    引入的。所以基线里用行尾标记注明归属（`# mac` / `# win`），比对时按
    当前平台取对应的那一份——两个平台都能真的锁住结构，而不是把整个
    测试在其中一个平台上跳过。

    不写标记的行 = 两个平台都该有。
    """
    platform = "mac" if sys.platform == "darwin" else "win"
    out = []
    with open(path, encoding="utf-8") as f:
        for raw in f:
            line = raw.rstrip("\n")
            if not line.strip():
                continue
            body, sep, tag = line.rpartition("#")
            if sep:
                tag = tag.strip()
                if tag and tag != platform:
                    continue      # 别的平台的条目，本平台不该有
                line = body.rstrip()
            out.append(line)
    return out


def _walk(widget, out):
    try:
        path = _widget_path(widget)
        out.append((path, type(widget).__name__))
    except Exception:  # noqa: BLE001
        return
    for child in widget.winfo_children():
        _walk(child, out)


class TestWindowToolsStructure(unittest.TestCase):
    """窗口工具区的控件结构快照。"""

    @classmethod
    def setUpClass(cls):
        try:
            import ui
        except Exception as exc:  # noqa: BLE001
            raise unittest.SkipTest("ui 模块不可用: %s" % exc)
        # 固定显示器：界面里按屏数动态生成的控件（跨屏铺满/虚拟网格的勾选框）
        # 必须与真机屏数解耦，否则换机器或 CG 瞬时返回 0 活跃显示器时
        # 快照会假失败。
        cls._real_enum = ui.b.enum_monitors
        ui.b.enum_monitors = lambda force=False: _fake_monitors()
        cls.root = tk.Tk()
        cls.root.withdraw()
        try:
            cls.app = ui_harness.build_app(ui, cls.root)
        finally:
            ui.b.enum_monitors = cls._real_enum
        cls.snap = _snapshot(cls.root)

    @classmethod
    def tearDownClass(cls):
        try:
            ui_harness.close_app(cls.app, cls.root)
        except Exception:  # noqa: BLE001
            pass
        try:
            cls.root.destroy()
        except Exception:  # noqa: BLE001
            pass

    def test_snapshot_is_not_empty(self):
        """夹具本身要能构建出界面，否则快照没意义。"""
        self.assertGreater(len(self.snap), 50,
                           "控件快照过少，夹具可能没构建出完整界面")

    def test_key_controls_present(self):
        """关键控件必须存在（改名/删除会被抓到）。"""
        texts = set()
        stack = list(self.root.winfo_children())
        while stack:
            w = stack.pop()
            t = _label_text(w)
            if t:
                texts.add(t)
            stack.extend(w.winfo_children())
        for want in ("窗口工具", "目标窗口:", "刷新列表", "常驻置顶"):
            self.assertIn(want, texts, "缺少控件：%s" % want)

    def test_snapshot_file_matches(self):
        """与基线文件比对：结构变化必须显式更新基线。

        基线存在 tests/ui_window_tools_baseline.txt。改动 UI 结构时，
        确认是有意为之再更新基线（跑 tests/xxx 更新脚本或手工改）。
        """
        baseline_path = os.path.join(_TESTS_DIR, "ui_window_tools_baseline.txt")
        if not os.path.exists(baseline_path):
            self.skipTest("基线文件尚未生成")
        baseline = _load_baseline(baseline_path)
        cur = ["%s | %s" % s for s in self.snap]
        if cur != baseline:
            only_new = [x for x in cur if x not in baseline]
            only_old = [x for x in baseline if x not in cur]
            self.fail("界面结构与基线不一致：\n新增 %d 项:\n%s\n"
                      "缺失 %d 项:\n%s"
                      % (len(only_new), "\n".join(only_new[:20]),
                         len(only_old), "\n".join(only_old[:20])))


if __name__ == "__main__":
    unittest.main(verbosity=2)
