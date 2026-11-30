"""吸附预览浮层（F3，跨平台）。

用一个置顶、半透明、无边框的高亮窗口标出"窗口将落入的区域"。
关键点：浮层必须**忽略鼠标事件**（点击穿透），否则拖拽经过浮层时会被浮层
截获，导致拖拽中断。macOS 下通过 objc 运行时给 Tk 的 NSWindow 设置
`ignoresMouseEvents = YES`；Windows 下给 HWND 加上
`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`
（半透明 + 鼠标穿透 + 不抢焦点 + 不进任务栏）。
"""
import sys
import tkinter as tk

_WIN_USER32 = None
if sys.platform.startswith("win"):
    try:
        import ctypes
        _u = ctypes.windll.user32
        # 64 位下指针参数必须显式声明，否则 GetWindowLongPtrW 的返回值会被
        # 当 32 位截断（hotkeys.py 同教训）
        _u.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        _u.GetWindowLongPtrW.restype = ctypes.c_void_p
        _u.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                         ctypes.c_void_p]
        _u.SetWindowLongPtrW.restype = ctypes.c_void_p
        _WIN_USER32 = _u
    except Exception:  # noqa: BLE001  拿不到 user32 就不做穿透
        _WIN_USER32 = None

_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000

_HL_COLOR = "#2f7cf6"
_ALPHA = 0.30

# macOS 点击穿透靠「标题匹配 NSApp 的活窗口」来定位浮层的 NSWindow，而不是
# 拿 winfo_id() 当 ObjC 对象发消息（见 _enable_click_through）。标题用一个
# 几乎不会撞车的内部 token；overrideredirect 无边框，标题不会显示出来。
_SNAP_TITLE = "__mmm_snap_preview__"

# 浮层首次显示那一帧，它的 NSWindow 可能还没进 [NSApp windows]（Tk 映射是异步的），
# 拖拽期间逐帧重试的上限。按 ~20fps 节流，24 次约 1.2s，足够 realize。
_CLICK_THROUGH_MAX_TRIES = 24


class SnapPreview:
    """懒创建的半透明高亮浮层；不进入任务栏、不接受交互。"""

    def __init__(self, root):
        self.root = root
        self.win = None
        self._visible = False
        self._click_through_bound = False
        # 点击穿透设置失败后不再反复重试：避免每次 show 都调用原生 objc API
        self._click_through_failed = False
        # macOS 浮层要等真正映射后才进 NSApp 窗口列表，没找到时按帧重试的次数
        self._ct_tries = 0

    def _ensure(self):
        if self.win is not None:
            return self.win
        w = tk.Toplevel(self.root)
        w.withdraw()
        # macOS 点击穿透靠标题定位 NSWindow，必须先给这个浮层一个唯一标题
        try:
            w.title(_SNAP_TITLE)
        except Exception:  # noqa: BLE001
            pass
        try:
            w.overrideredirect(True)
        except Exception:  # noqa: BLE001
            pass
        try:
            w.attributes("-topmost", True)
        except Exception:  # noqa: BLE001
            pass
        try:
            w.attributes("-alpha", _ALPHA)
        except Exception:  # noqa: BLE001
            pass
        try:
            w.configure(bg=_HL_COLOR)
        except Exception:  # noqa: BLE001
            pass
        self.win = w
        return w

    def _bind_click_through(self):
        """令浮层忽略鼠标事件。

        平台做法不同，目的相同：拖拽经过浮层时不被它截获。

        macOS 从 `[NSApp windows]` 里按标题找到这个浮层的**活 NSWindow**再设
        `setIgnoresMouseEvents:`（见 _enable_click_through）。旧实现是拿
        `winfo_id()` 当 ObjC 对象直接发 `window` 消息，而 `winfo_id()` 在
        Python 3.14 + Tcl 9.1 上并不保证是合法对象指针——窗口尚未 realize /
        已失效时那个值是非零野指针，`objc_msgSend` 读它的 isa 直接段错误
        （真机概率性崩溃，栈为 AfterProc→PythonCmd→ctypes→objc_msgSend）。

        浮层可能要到第一次真正映射后才进 NSApp 列表，所以没找到时不永久放弃，
        拖拽期间逐帧重试，最多 _CLICK_THROUGH_MAX_TRIES 次再收手。
        """
        if self._click_through_bound or self._click_through_failed:
            return
        try:
            self.root.update_idletasks()
            if sys.platform == "darwin":
                ok = _enable_click_through(_SNAP_TITLE)
            elif _WIN_USER32 is not None and self.win is not None:
                # Windows 的 winfo_id() 是真 HWND，Get/SetWindowLongPtrW 对无效
                # 句柄只是返回错误、不会崩，可保持原样。
                ok = _set_win_click_through(_WIN_USER32, self.win.winfo_id())
            else:
                ok = False
            if ok:
                self._click_through_bound = True
                return
            if sys.platform != "darwin":
                # 非 macOS 走一次性判定，失败即放弃（避免每次 show 打原生 API）
                self._click_through_failed = True
                return
            self._ct_tries += 1
            if self._ct_tries >= _CLICK_THROUGH_MAX_TRIES:
                self._click_through_failed = True
        except Exception:  # noqa: BLE001
            self._click_through_failed = True

    def show(self, x, y, width, height):
        """把浮层显示在 (x, y, width, height)（屏幕坐标，左上原点）。"""
        w = self._ensure()
        try:
            w.geometry(f"{int(width)}x{int(height)}+{int(x)}+{int(y)}")
            if not self._visible:
                w.deiconify()
                self._visible = True
            w.lift()
        except Exception:  # noqa: BLE001
            return
        self._bind_click_through()

    def hide(self):
        if self.win is not None and self._visible:
            try:
                self.win.withdraw()
            except Exception:  # noqa: BLE001
                pass
            self._visible = False

    def destroy(self):
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:  # noqa: BLE001
                pass
            self.win = None
            self._visible = False


def _enable_click_through(title):
    """从 [NSApp windows] 里按标题找到浮层的 NSWindow，设忽略鼠标事件。

    成功设上返回 True；没找到对应窗口（浮层还没 realize）返回 False，调用方
    会在后续 show 里重试。

    为什么不用 winfo_id()：Tk 在 macOS 上 winfo_id() 返回的是 NSView 指针，
    但它**不保证是一个合法的 ObjC 对象**——窗口未 realize/已失效时是个非零野
    指针，直接 `[view window]` 会让 objc_msgSend 读它的 isa → 段错误。这里只
    对 AppKit 亲自交回来的指针（sharedApplication / windows 数组 / 每个
    NSWindow）发消息，每次发消息前判空，从源头消除野指针。
    """
    import ctypes
    import ctypes.util

    if not title:
        return False
    path = ctypes.util.find_library("objc")
    if not path:
        return False
    try:
        objc = ctypes.CDLL(path)
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
    except Exception:  # noqa: BLE001
        return False

    ptr = ctypes.c_void_p

    def sel(name):
        return objc.sel_registerName(name.encode())

    def msg(rettype, target, sel_name, *args):
        if not target:
            return None
        atypes = [ptr, ptr] + [type(a) for a in args]
        objc.objc_msgSend.restype = rettype
        objc.objc_msgSend.argtypes = atypes
        return objc.objc_msgSend(ptr(target), sel(sel_name), *args)

    app = msg(ptr, objc.objc_getClass(b"NSApplication"), "sharedApplication")
    windows = msg(ptr, app, "windows")
    n = msg(ctypes.c_uint64, windows, "count") or 0
    if n > 256:                 # 异常值保护，绝不用它构造超大 range
        n = 256
    want = title.encode("utf-8")
    for i in range(int(n)):
        win = msg(ptr, windows, "objectAtIndex:", ctypes.c_uint64(i))
        if not win:
            continue
        title_ns = msg(ptr, win, "title")
        raw = msg(ctypes.c_char_p, title_ns, "UTF8String")
        if raw == want:
            # setIgnoresMouseEvents: 带 BOOL 参数
            objc.objc_msgSend.restype = None
            objc.objc_msgSend.argtypes = [ptr, ptr, ctypes.c_bool]
            objc.objc_msgSend(ptr(win), sel("setIgnoresMouseEvents:"), True)
            return True
    return False


def _set_win_click_through(user32, hwnd):
    """给 Windows 浮层加「半透明 + 鼠标穿透 + 不抢焦点 + 不进任务栏」。

    Tk 的 winfo_id() 在 Windows 上返回的是 HWND。只改扩展样式里我们关心的
    那几位，其它位原样保留——overrideredirect/alpha 已经设过的位不能丢。
    """
    import ctypes
    hwnd = int(hwnd)
    if not hwnd:
        return False
    ex = user32.GetWindowLongPtrW(hwnd, _GWL_EXSTYLE) or 0
    ex |= (_WS_EX_LAYERED | _WS_EX_TRANSPARENT | _WS_EX_NOACTIVATE
           | _WS_EX_TOOLWINDOW)
    return bool(user32.SetWindowLongPtrW(hwnd, _GWL_EXSTYLE, ex))
