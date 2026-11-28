"""monitors_mac._ns_screen_frames 的线程安全回归测试。

真机 2026-11-28 连续三次 EXC_BAD_ACCESS（SIGSEGV），崩溃栈都是：

    libobjcMsgSend.dylib objc_msgSend
    libffi.dylib ffi_call_SYSV
    _ctypes.cpython-314-darwin.so _ctypes_callproc
    ...
    _tkinter.cpython-314-darwin.so PythonCmd
    libtcl9.1.dylib TclNRRunCallbacks / AfterProc

即：Tcl 定时器（主线程 `after` 轮询）→ ctypes → objc_msgSend 打到野指针。

根因：旧实现用 `objc.objc_msgSend.restype = ...` / `.argtypes = ...`
**就地改写共享函数对象的签名**。ctypes 的 `CDLL.__getattr__` 会把函数
对象缓存到 CDLL 实例上，而 `monitors_mac._objc` 是模块级全局，因此这份
可变状态被所有线程共享：

- 主线程 `_poll_display` 定时器（1.5s 一次）→ enum_monitors(force=True)
  → _compute_work_areas → _ns_screen_frames
- 热键 worker 线程 → b.snap_active() → enum_monitors() → 同一路径

两边交错改写同一份 restype/argtypes，就会互相把对方的签名踩坏，
ctypes 按错误签名调用 objc_msgSend，指针被当成另一种类型解释 → 段错误。

修复：每种调用签名预编译一个独立的 CFUNCTYPE（签名固定、调用期间
不再被改写），并用锁串行化整个 objc 调用序列。

覆盖：
- 关键不变式：调用前后共享的 objc_msgSend 签名必须原样不变
- 并发调用不再产生签名错乱（异常数必须为 0，结果必须一致）
- 预编译的各签名函数指针行为正确
- count 被截断，异常原生值不会构造超大 range
"""
import logging
import os
import sys
import threading
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import monitors_mac as mm  # noqa: E402


class _FakeObjc:
    """可注入的 objc 替身：记录签名改写，便于断言「没被改」。"""

    def __init__(self):
        self.mutated = []

    def objc_getClass(self, name):
        return 0x1000

    def sel_registerName(self, name):
        return 0x2000

    def __setattr__(self, name, value):
        if name in ("restype", "argtypes"):
            self.mutated.append((name, value))
        object.__setattr__(self, name, value)


class TestSharedSignatureNotMutated(unittest.TestCase):
    """旧实现会改写共享 objc_msgSend 的签名，这里锁死该行为。"""

    def test_msg_send_signature_not_mutated_by_call(self):
        """调用后，共享 objc_msgSend 的 restype/argtypes 必须原样不变。

        断言前先把签名重置成一个已知基线，保证与用例执行顺序无关
        （否则前序用例留下的旧签名会让 before==after 而假通过）。
        """
        objc = mm._load_objc()
        if objc is None or not mm._objc_senders:
            self.skipTest("objc/AppKit 不可用（仅 macOS 真机）")

        baseline_restype = objc.objc_msgSend.restype
        baseline_argtypes = objc.objc_msgSend.argtypes
        # 重置成与实现无关的基线：任何"就地改写"都会立刻暴露成差异。
        objc.objc_msgSend.restype = mm.ctypes.c_int
        objc.objc_msgSend.argtypes = [mm.ctypes.c_void_p]
        try:
            mm._ns_screen_frames()
            self.assertIs(objc.objc_msgSend.restype, mm.ctypes.c_int,
                          "objc_msgSend.restype 被就地改写了——这是崩溃根因")
            self.assertEqual(objc.objc_msgSend.argtypes,
                             [mm.ctypes.c_void_p],
                             "objc_msgSend.argtypes 被就地改写了——这是崩溃根因")
        finally:
            objc.objc_msgSend.restype = baseline_restype
            objc.objc_msgSend.argtypes = baseline_argtypes

    def test_senders_have_fixed_distinct_signatures(self):
        """各签名必须是独立的函数对象，且各自携带正确的签名。"""
        senders = mm._objc_senders
        if not senders:
            self.skipTest("objc/AppKit 不可用（仅 macOS 真机）")

        ids = [id(f) for f in senders.values()]
        self.assertEqual(len(ids), len(set(ids)), "各签名函数对象必须互相独立")

        self.assertEqual(tuple(senders["ptr"].argtypes),
                         (mm.ctypes.c_void_p, mm.ctypes.c_void_p))
        self.assertIs(senders["ptr"].restype, mm.ctypes.c_void_p)
        self.assertEqual(tuple(senders["uint"].argtypes),
                         (mm.ctypes.c_void_p, mm.ctypes.c_void_p))
        self.assertIs(senders["uint"].restype, mm.ctypes.c_uint64)
        self.assertEqual(len(senders["at"].argtypes), 3)
        self.assertIs(senders["at"].restype, mm.ctypes.c_void_p)
        self.assertEqual(len(senders["rect"].argtypes), 2)
        self.assertIs(senders["rect"].restype, mm.NSRect)


class TestConcurrentNsScreenFrames(unittest.TestCase):
    """并发调用必须互不干扰（旧实现在这里成片报签名错乱）。"""

    def test_concurrent_calls_raise_no_exceptions(self):
        """多线程并发跑 _ns_screen_frames，不得出现签名错乱异常。

        旧实现的 try/except 会把签名错乱吞掉（只记 warning），但错误签名下
        的 objc_msgSend 调用会打到野指针直接段错误——所以这里除了看异常，
        还要断言日志里没有出现「读取 NSScreen 失败」。
        """
        objc = mm._load_objc()
        if objc is None or not mm._objc_senders:
            self.skipTest("objc/AppKit 不可用（仅 macOS 真机）")

        errors = []
        rounds = 40
        barrier = threading.Barrier(4)

        records = []

        class _Capture(logging.Handler):
            def emit(self, record):
                if "NSScreen" in record.getMessage():
                    records.append(record.getMessage())

        handler = _Capture()
        logger = logging.getLogger("monitors_mac")
        logger.addHandler(handler)
        old_level = logger.level
        logger.setLevel(logging.WARNING)
        try:
            def worker():
                try:
                    barrier.wait(timeout=10)
                    for _ in range(rounds):
                        mm._ns_screen_frames()
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [threading.Thread(target=worker) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=60)
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)

        self.assertEqual(errors, [],
                         "并发调用 _ns_screen_frames 出现异常（签名被踩坏）: %r"
                         % (errors[:3],))
        self.assertEqual(records, [],
                         "并发调用出现签名错乱（真机上会进一步变成段错误）: %r"
                         % (records[:3],))

    def test_concurrent_calls_return_consistent_results(self):
        """并发下每次返回的结构都必须是合法列表（不会半途崩在半空）。"""
        objc = mm._load_objc()
        if objc is None or not mm._objc_senders:
            self.skipTest("objc/AppKit 不可用（仅 macOS 真机）")

        results = []
        lock = threading.Lock()

        def worker():
            local = [mm._ns_screen_frames() for _ in range(20)]
            with lock:
                results.extend(local)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)

        self.assertTrue(results)
        for r in results:
            self.assertIsInstance(r, list)
            for item in r:
                self.assertEqual(len(item), 2)
                for rect in item:
                    self.assertEqual(len(rect), 4)
                    for v in rect:
                        self.assertIsInstance(v, float)


class TestCountClamp(unittest.TestCase):
    """count 是原生读回值，异常时不能把进程拖死。"""

    def test_count_is_clamped(self):
        """count 被截断到 <=16，异常原生值不会构造超大 range。"""
        import inspect
        src = inspect.getsource(mm._ns_screen_frames_locked)
        self.assertIn("min(int(count), 16)", src,
                      "count 必须被截断，避免异常原生值构造超大 range")

    def test_absurd_count_does_not_huge_loop(self):
        """注入一个荒谬的 count，循环次数必须被截断（用假 sender 计数）。"""
        calls = []

        class _Sender:
            def __init__(self, key):
                self.key = key

            def __call__(self, *args):
                calls.append((self.key, args))
                if self.key == "uint":
                    return 0xFFFFFFFFFFFFFFF0  # 荒谬的 count
                if self.key == "ptr":
                    return 0x3000
                if self.key == "at":
                    return 0x4000
                return mm.NSRect(0.0, 0.0, 100.0, 100.0)

        fake = _FakeObjc()
        senders = {k: _Sender(k) for k in ("ptr", "uint", "at", "rect")}
        real_senders = mm._objc_senders
        mm._objc_senders = senders
        try:
            out = mm._ns_screen_frames_locked(fake)
        finally:
            mm._objc_senders = real_senders

        at_calls = [c for c in calls if c[0] == "at"]
        self.assertLessEqual(len(at_calls), 16,
                             "count 未被截断，会构造超大 range")
        self.assertLessEqual(len(out), 16)


if __name__ == "__main__":
    unittest.main(verbosity=2)
