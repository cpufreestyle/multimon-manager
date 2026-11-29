#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""snap_four_quad 重构的**差分等价性**验证：新旧实现必须完全一致。

背景：`snap_four_quad` 有 590 行，是本项目最长的函数之一，里面塞了几十段
精确的边界语义（最小尺寸只升不降、尺寸上限只收紧不放宽、角与窗口的对应
关系、装不下的窗口要放回原状、只排装得下的…）。拆分它是纯结构调整，
**行为必须一字不变**。

已有的 82 个单测（tests/test_snap_four_quad.py）覆盖了各个具体场景，但
它们断言的是「期望值」；这里补一层**直接对比**：把同一组输入分别喂给
git 里的旧实现和新实现，比对

  - 返回值（成功/失败）
  - 每个窗口被写到的矩形（顺序也一致）
  - 失败/降级时留在模块全局里的说明（_last_quad_notes）
  - 实测落位（_last_quad_written）

这样任何行为差异都会被抓到，而不必逐条推导期望值。

旧实现用 `git show HEAD:windows_mac.py` 现场导出到临时目录，不入库。
"""
import os
import sys
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TESTS_DIR)
for _p in (_TESTS_DIR, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import test_snap_four_quad as base  # noqa: E402


def _load_old():
    """从 git 取出 HEAD 版的 windows_mac.py，作为独立模块导入。"""
    import importlib.util
    import subprocess
    import tempfile
    try:
        src = subprocess.run(["git", "show", "HEAD:windows_mac.py"],
                             cwd=_ROOT, capture_output=True, timeout=30)
    except Exception:  # noqa: BLE001
        return None
    if src.returncode != 0:
        return None
    fd, path = tempfile.mkstemp(suffix="_old_windows_mac.py")
    with os.fdopen(fd, "wb") as f:
        f.write(src.stdout)
    try:
        spec = importlib.util.spec_from_file_location("old_windows_mac_quad", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["old_windows_mac_quad"] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        os.unlink(path)


class TestSnapFourQuadEquivalence(unittest.TestCase):
    """新旧实现的完整行为必须一致。"""

    @classmethod
    def setUpClass(cls):
        cls.old = _load_old()
        if cls.old is None:
            raise unittest.SkipTest("无法从 git 取到旧版 windows_mac.py")

    def _scenarios(self):
        """(名称, 窗口列表, 显示器列表, kwargs)。"""
        mons = [base._Mon(0, 0, 1920, 1080, "M1")]
        mons_2 = [base._Mon(0, 0, 1920, 1080, "M1"),
                  base._Mon(1920, 0, 1920, 1080, "M2")]
        wins4 = [base._win("A::1"), base._win("B::2"),
                 base._win("C::3"), base._win("D::4")]
        wins3 = wins4[:3]
        wins2 = wins4[:2]
        return [
            ("四窗全放得下", wins4, mons, {}),
            ("三窗", wins3, mons, {}),
            ("两窗", wins2, mons, {}),
            ("一窗", wins4[:1], mons, {}),
            ("两块屏", wins4, mons_2, {}),
            ("指定屏", wins4, mons_2, {"monitor": 1}),
            ("四窗-最小尺寸顶大", wins4, mons,
             {"min_sizes": {"C::3": (600, 700)}}),
            ("四窗-尺寸锁定", wins4, mons,
             {"size_locked": {"C::3"}}),
            ("四窗-全屏窗口", wins4, mons, {"fullscreen": {"A::1"}}),
            ("四窗-读回异常", wins4, mons,
             {"readback": {"D::4": (0, 0, 0, 0)}}),
            ("两窗-最小尺寸超大", wins2, mons,
             {"min_sizes": {"A::1": (2000, 400)}}),
            ("四窗-超大最小尺寸", wins4, mons,
             {"min_sizes": {"A::1": (2000, 400), "B::2": (2000, 400),
                           "C::3": (2000, 400), "D::4": (2000, 400)}}),
            ("自定义分割", wins4, mons, {"split_x": 0.7, "split_y": 0.5}),
            ("智能分配", wins4, mons, {"smart": True}),
            ("智能-两窗", wins2, mons, {"smart": True}),
            ("智能-三窗", wins3, mons, {"smart": True}),
            ("智能-最小尺寸", wins4, mons,
             {"smart": True, "min_sizes": {"A::1": (400, 600)}}),
            # 4 窗且**互相压住**：这条路径会同时用到「两两重叠」与「上下/左右
            # 重叠量」两个度量，抽函数时最容易在这里改出行为差异
            ("四窗-实测互相重叠", wins4, mons,
             {"readback": {"C::3": (0, 0, 1600, 900),
                           "D::4": (0, 0, 1600, 900)}}),
            ("四窗-部分重叠", wins4, mons,
             {"readback": {"D::4": (0, 500, 960, 534)}}),
            ("四窗-尺寸锁定-重叠", wins4, mons,
             {"size_locked": {"C::3", "D::4"}}),
        ]

    def _run(self, mod, wins, mons, kwargs):
        """跑一次，返回可比对的完整行为指纹。

        `_last_quad_written` 是模块级全局，会被**上一次**运行残留（别的用例
        排过的窗口也在里面）。跑之前先清空，否则会比出「新版多了几个别人
        排过的窗口」这种假差异。
        """
        try:
            mod._last_quad_written.clear()
        except Exception:  # noqa: BLE001
            pass
        ok, placed = base._run(wins, mons, _mod=mod, **kwargs)
        notes = list(getattr(mod, "_last_quad_notes", []) or [])
        written = dict(getattr(mod, "_last_quad_written", {}) or {})
        return ok, placed, notes, written

    def test_new_matches_old(self):
        """所有场景：新旧实现的行为指纹必须一致。"""
        import windows_mac as new_mod
        for name, wins, mons, kwargs in self._scenarios():
            with self.subTest(scenario=name):
                old = self._run(self.old, wins, mons, kwargs)
                new = self._run(new_mod, wins, mons, kwargs)
                self.assertEqual(new, old,
                                 "重构改变了行为：%s\n旧=%s\n新=%s"
                                 % (name, old, new))


if __name__ == "__main__":
    unittest.main(verbosity=2)
