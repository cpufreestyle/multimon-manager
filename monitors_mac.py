"""显示器枚举（macOS 实现，零第三方依赖）。

通过 CoreGraphics (ctypes) 获取精确的显示器 bounds/位置，
通过 system_profiler 文本输出获取显示器名称。
macOS 坐标系原点在左上角（CGDisplayBounds 返回的即是左上坐标系）。
"""
import copy
import ctypes
import ctypes.util
import logging
import re
import subprocess
import threading
import time
from dataclasses import dataclass

try:
    import dock_autohide_mac as _dock
except Exception:  # noqa: BLE001  Dock 只影响工作区，模块异常不该拖垮显示器枚举
    _dock = None

try:
    import settings as _settings
except Exception:  # noqa: BLE001
    _settings = None

try:
    import taskbar as _taskbar
except Exception:  # noqa: BLE001
    _taskbar = None

logger = logging.getLogger(__name__)


# ── CoreGraphics ctypes 绑定 ──────────────────────────────────────────

class CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class CGRect(ctypes.Structure):
    _fields_ = [("origin", CGPoint), ("size", CGSize)]


def _load_cg():
    """加载 CoreGraphics 并绑定常用函数。"""
    path = ctypes.util.find_library("CoreGraphics")
    if not path:
        return None
    cg = ctypes.CDLL(path)
    # CGGetActiveDisplayList
    cg.CGGetActiveDisplayList.argtypes = [
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_uint32),
    ]
    cg.CGGetActiveDisplayList.restype = ctypes.c_int32
    # CGDisplayBounds
    cg.CGDisplayBounds.argtypes = [ctypes.c_uint32]
    cg.CGDisplayBounds.restype = CGRect
    # CGMainDisplayID
    cg.CGMainDisplayID.argtypes = []
    cg.CGMainDisplayID.restype = ctypes.c_uint32
    # CGDisplayIsBuiltin (10.14+)
    try:
        cg.CGDisplayIsBuiltin.argtypes = [ctypes.c_uint32]
        cg.CGDisplayIsBuiltin.restype = ctypes.c_int32
    except AttributeError:
        pass
    try:
        cg.CGEventCreate.argtypes = [ctypes.c_void_p]
        cg.CGEventCreate.restype = ctypes.c_void_p
        cg.CGEventGetLocation.argtypes = [ctypes.c_void_p]
        cg.CGEventGetLocation.restype = CGPoint
    except AttributeError:
        pass
    return cg


_cg = _load_cg()


def _load_cf():
    path = ctypes.util.find_library("CoreFoundation")
    if not path:
        return None
    try:
        cf = ctypes.CDLL(path)
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        return cf
    except Exception:
        return None


_cf = _load_cf()


# ── 显示器名称解析 ────────────────────────────────────────────────────

# C 债修复：system_profiler 偶发超时（曾用 15s）会拖住 UI，且超时后屏名退化为
# "Display N"。这里把超时收紧到 5s，并缓存"上次成功解析结果"，超时/解析失败时退回
# 缓存，保证屏名不退化（配合 F6 别名可进一步兜底）。
_names_cache = None


def _parse_display_names_text(text):
    """从 system_profiler 输出文本解析显示器条目列表（不触碰缓存）。"""
    # 定位 Displays: 段落（最后一段，即 GPU 下的显示器列表）
    sections = text.split("Displays:")
    if len(sections) < 2:
        return []

    display_lines = sections[-1].split("\n")
    results = []
    current = None

    for line in display_lines:
        stripped = line.rstrip()
        if not stripped:
            continue

        # 显示器名称行：8个空格缩进 + 名称 + 冒号
        # 属性行：10+个空格缩进 + key: value
        indent = len(line) - len(line.lstrip())
        has_colon = ":" in stripped

        if indent == 8 and has_colon and not stripped.startswith(" " * 10):
            # 新的显示器条目
            name = stripped.strip().rstrip(":")
            current = {"name": name, "resolution": "", "ui_looks_like": "", "is_main": False}
            results.append(current)
        elif indent > 8 and current is not None:
            # 属性行
            if ":" in stripped:
                key, _, val = stripped.partition(":")
                key = key.strip().lower()
                val = val.strip()
                if "resolution" in key:
                    current["resolution"] = val
                elif "ui looks like" in key:
                    current["ui_looks_like"] = val
                elif "main display" in key:
                    current["is_main"] = "yes" in val.lower()

    return results


def _parse_display_names():
    """从 system_profiler SPDisplaysDataType 文本输出解析显示器名称和属性。

    返回列表，每项: (name, resolution_str, ui_looks_like, is_main)
    超时或解析失败时退回上次成功结果（C 债），避免屏名退化为 "Display N"。
    始终返回深拷贝，避免调用方（匹配时给条目打标记）污染缓存。
    """
    global _names_cache
    try:
        r = subprocess.run(
            ["system_profiler", "SPDisplaysDataType"],
            capture_output=True, text=True, timeout=5,
        )
        text = r.stdout
    except Exception as e:  # noqa: BLE001
        logger.warning("调用 system_profiler 失败（退回上次结果）: %s", e)
        return copy.deepcopy(_names_cache) if _names_cache else []

    results = _parse_display_names_text(text)
    if results:
        _names_cache = results
        return copy.deepcopy(results)
    # 解析不到（输出异常）：同样退回上次成功结果
    return copy.deepcopy(_names_cache) if _names_cache else []


def _parse_resolution_to_wh(res_str):
    """从分辨率字符串（如 '3200 x 1800 (QHD+)' 或 '3024 x 1964 Retina'）提取宽高。"""
    if not res_str:
        return (0, 0)
    # 取第一个类似 "N x N" 的部分
    m = re.search(r"(\d+)\s*x\s*(\d+)", res_str, re.IGNORECASE)
    if m:
        return (int(m.group(1)), int(m.group(2)))
    return (0, 0)


# ── 主接口 ────────────────────────────────────────────────────────────

def display_edid(display_id):
    """取一块显示器的 EDID 硬件身份 (vendor, model, serial)（macOS）。

    与 LayoutKeeper 的 MonitorIdentity 同源：它用 CGDisplayVendorNumber /
    CGDisplayModelNumber / CGDisplaySerialNumber 拼出 monitor-vendor-model-serial
    当屏的 key，重启、重插、换接口都不变。本项目 rehome 模块在拿不到
    CGDisplayCreateUUIDFromDisplayID 时用它兜底。任一项取不到返回对应 0。
    """
    out = (0, 0, 0)
    if _cg is None:
        return out
    try:
        _cg.CGDisplayVendorNumber.restype = ctypes.c_uint32
        _cg.CGDisplayVendorNumber.argtypes = [ctypes.c_uint32]
        _cg.CGDisplayModelNumber.restype = ctypes.c_uint32
        _cg.CGDisplayModelNumber.argtypes = [ctypes.c_uint32]
        _cg.CGDisplaySerialNumber.restype = ctypes.c_uint32
        _cg.CGDisplaySerialNumber.argtypes = [ctypes.c_uint32]
        v = int(_cg.CGDisplayVendorNumber(display_id) or 0)
        m = int(_cg.CGDisplayModelNumber(display_id) or 0)
        sr = int(_cg.CGDisplaySerialNumber(display_id) or 0)
        return (v, m, sr)
    except Exception:  # noqa: BLE001
        return out


@dataclass
class MonitorInfo:
    index: int = 0
    device_name: str = ""
    device_path: str = ""
    is_primary: bool = False
    # 显示器硬件身份（EDID）：LayoutKeeper 的 MonitorIdentity(vendor, model,
    # serial) 同款思路。同为 1920x1080 的两块屏靠它区分；拿不到时留空，
    # 调用方退回 UUID 或分辨率指纹。
    vendor_id: int = 0
    model_id: int = 0
    serial: int = 0
    left: int = 0
    top: int = 0
    width: int = 0
    height: int = 0
    work_left: int = 0
    work_top: int = 0
    work_width: int = 0
    work_height: int = 0

    @property
    def rect(self):
        return (self.left, self.top, self.width, self.height)

    @property
    def work_rect(self):
        return (self.work_left, self.work_top, self.work_width, self.work_height)


# ── 每屏真实可见区域（扣除菜单栏 / Dock）──────────────────────────────
#
# CGDisplayBounds 只给屏幕完整矩形，不含菜单栏与 Dock 的避让。若直接用它当
# 工作区，分屏时窗口会被系统钳制（顶部被菜单栏挡、底部被 Dock 挡），表现为
# "分屏位置不准"。NSScreen.visibleFrame 是系统权威值，逐屏给出真正可用区域。

class NSRect(ctypes.Structure):
    """NSRect，与 CGRect 内存布局一致（4 个 double）。"""
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double),
                ("w", ctypes.c_double), ("h", ctypes.c_double)]


_objc = None
_objc_failed = False

# 预编译的定长 objc_msgSend 指针：每种调用签名一个独立函数对象。
#
# 为什么不能直接用 `objc.objc_msgSend` 并就地改 restype/argtypes：
# ctypes 的 CDLL.__getattr__ 会把取到的函数对象**缓存到 CDLL 实例上**，
# 于是 `objc_msgSend` 是跨线程共享的同一份可变状态。主线程的
# `_poll_display` 定时器（1.5s 一次）和热键 worker 线程都会走到
# `_ns_screen_frames()`，两边交错改写同一份 restype/argtypes，就会
# 互相把对方的签名踩坏——ctypes 按错误签名调用 objc_msgSend，
# 目标指针/返回值被当成另一种类型解释，直接段错误
# （真机 2026-11-28 三次崩溃均为 EXC_BAD_ACCESS + objc_msgSend 野指针）。
#
# 改成"一种签名一个 CFUNCTYPE"后，每个函数对象的签名在创建时就固定，
# 调用期间不再被改写，天然线程安全。
_objc_senders = None
# 串行化对 AppKit(NSScreen) 的访问：NSScreen 不是线程安全的，
# 且同一时刻只允许一个线程在 objc 调用序列中间。
_objc_lock = threading.Lock()
# 初始化用的一次性锁：_load_objc 可能被多个线程同时首次调用，
# 必须保证「CDLL + 全部预编译函数指针」整体可见，不出现半初始化状态。
_objc_init_lock = threading.Lock()


def _load_objc():
    """加载 AppKit + libobjc，用于调用 NSScreen。"""
    global _objc, _objc_failed, _objc_senders
    if _objc is not None or _objc_failed:
        return _objc
    with _objc_init_lock:
        if _objc is not None or _objc_failed:
            return _objc
        try:
            ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
            objc = ctypes.CDLL("/usr/lib/libobjc.dylib")
            objc.objc_getClass.restype = ctypes.c_void_p
            objc.objc_getClass.argtypes = [ctypes.c_char_p]
            objc.sel_registerName.restype = ctypes.c_void_p
            objc.sel_registerName.argtypes = [ctypes.c_char_p]
            # CFUNCTYPE 按「名字, 库」取地址，比 objc.objc_msgSend 更安全：
            # 它返回的是一个全新的函数对象，不受 CDLL 属性缓存影响。
            addr = ("objc_msgSend", objc)
            senders = {
                # (obj, sel) -> 指针
                "ptr": ctypes.CFUNCTYPE(
                    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(addr),
                # (obj, sel) -> 无符号整数（count）
                "uint": ctypes.CFUNCTYPE(
                    ctypes.c_uint64, ctypes.c_void_p, ctypes.c_void_p)(addr),
                # (obj, sel, index) -> 指针（objectAtIndex:）
                "at": ctypes.CFUNCTYPE(
                    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                    ctypes.c_uint64)(addr),
                # (obj, sel) -> NSRect（frame / visibleFrame）
                "rect": ctypes.CFUNCTYPE(
                    NSRect, ctypes.c_void_p, ctypes.c_void_p)(addr),
            }
            # 全部准备就绪后才发布，避免其它线程看到半初始化的状态。
            _objc = objc
            _objc_senders = senders
        except Exception as e:  # noqa: BLE001
            logger.warning("加载 AppKit/objc 失败，工作区退化为扣除菜单栏: %s", e)
            _objc_failed = True
    return _objc


def _ns_screen_frames():
    """返回 [(完整区域, 可见区域), ...]，Cocoa 坐标（原点主屏左下、y 向上）。"""
    objc = _load_objc()
    if not objc or not _objc_senders:
        return []
    try:
        with _objc_lock:
            return _ns_screen_frames_locked(objc)
    except Exception as e:  # noqa: BLE001
        logger.warning("读取 NSScreen 失败: %s", e)
        return []


def _ns_screen_frames_locked(objc):
    """真正取 NSScreen 的实现，调用方必须已持有 _objc_lock。"""
    cls = objc.objc_getClass(b"NSScreen")
    if not cls:
        return []

    send = _objc_senders
    arr = send["ptr"](cls, objc.sel_registerName(b"screens"))
    if not arr:
        return []

    count = send["uint"](arr, objc.sel_registerName(b"count"))
    # count 是从 ObjC 侧读回的原生值，理论上等于屏幕数；
    # 万一读回异常值，range() 会构造一个巨大的列表把进程拖死，
    # 这里按「最多 16 块屏」截断（真实环境远小于此）。
    count = min(int(count), 16)

    sel_at = objc.sel_registerName(b"objectAtIndex:")
    sel_frame = objc.sel_registerName(b"frame")
    sel_visible = objc.sel_registerName(b"visibleFrame")

    out = []
    for i in range(count):
        scr = send["at"](arr, sel_at, i)
        if not scr:
            continue
        f = send["rect"](scr, sel_frame)
        v = send["rect"](scr, sel_visible)
        out.append(((f.x, f.y, f.w, f.h), (v.x, v.y, v.w, v.h)))
    return out


def stage_manager_enabled():
    """台前调度（Stage Manager）是否开启。

    开启时，不同 App 的窗口只有处于同一个"台前组"才会同时显示在桌面上；
    macOS 没有公开 API 创建或修改分组，只能由用户手动把窗口拖到一起。
    因此并排前需要先手动分组，否则另一个窗口会被收进侧边。
    """
    try:
        r = subprocess.run(
            ["defaults", "read", "com.apple.WindowManager", "GloballyEnabled"],
            capture_output=True, text=True, timeout=5,
        )
        return r.stdout.strip() == "1"
    except Exception:  # noqa: BLE001
        return False


def _compute_work_areas(monitors):
    """填充各屏可用工作区，并避开固定显示的 Dock。

    NSScreen.visibleFrame 通常会扣掉 Dock，但真机 macOS 27.2 上它给出的底边
    仍比 Dock 面板顶边低 4pt（visibleFrame 底边 930、Dock 顶边 926），窗口
    贴到工作区底边就会压住 Dock。因此再用 Dock 的实际 AX 面板矩形收紧一次，
    并留安全距离；所有吸附/四格/网格/跨屏铺满都消费 work_rect，修在这里
    才能覆盖全部入口。
    """
    frames = _ns_screen_frames()
    main_h = None
    for full, _v in frames:
        if abs(full[0]) < 1 and abs(full[1]) < 1:  # Cocoa 下主屏 frame 原点为 (0,0)
            main_h = full[3]
            break

    if frames and main_h:
        def to_cg(r):
            """Cocoa(左下原点、y 向上) → CG(左上原点、y 向下)。"""
            x, y, w, h = r
            return (x, main_h - (y + h), w, h)

        applied = 0
        for m in monitors:
            best, best_d = None, None
            for full, vis in frames:
                fx, fy, fw, fh = to_cg(full)
                d = (abs(fx - m.left) + abs(fy - m.top)
                     + abs(fw - m.width) + abs(fh - m.height))
                if best_d is None or d < best_d:
                    best_d, best = d, to_cg(vis)
            if best and best_d is not None and best_d <= 4:
                vx, vy, vw, vh = best
                if vw > 0 and vh > 0:
                    m.work_left = int(round(vx))
                    m.work_top = int(round(vy))
                    m.work_width = int(round(vw))
                    m.work_height = int(round(vh))
                    applied += 1
        if applied:
            logger.debug("工作区取自 NSScreen.visibleFrame（%d/%d 屏）",
                         applied, len(monitors))
    else:
        # 退化：所有屏统一扣除菜单栏高度
        for m in monitors:
            m.work_left = m.left
            m.work_width = m.width
            m.work_top = m.top + _MENU_BAR_PT
            m.work_height = max(m.height - _MENU_BAR_PT, 0)

    _apply_dock_avoidance(monitors)
    _apply_taskbar_avoidance(monitors)


# Dock 面板与窗口之间额外留的像素。可见Frame 本身已经比面板顶边低 4pt，
# 只对齐到 926 仍会与 Dock 的阴影/圆角有一两像素交叠；6pt 能盖住实测偏差。
DOCK_SAFETY_PT = 6


# Dock 自动隐藏时，工作区里小于这个值的边距保留。macOS 会故意留一条
# 「鼠标触边唤出 Dock」的感应条（Rectangle 的 minimumReliableInset 同值、
# 同语义）；把它收回会让 Dock 再也唤不出来。
DOCK_SMALL_INSET_PT = 8

# Dock 不可能占掉屏幕某条边的三分之一以上。超过这个比例的「面板」多半是
# Dock 的右键菜单、图标预览或其它浮动面板，拿它裁工作区会把整块屏压掉一截。
DOCK_MAX_INSET_RATIO = 0.33


def _intersection_area(a, b):
    """两个 `(x, y, w, h)` 矩形的交集面积。"""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ow = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    oh = max(0, min(ay + ah, by + bh) - max(ay, by))
    return ow * oh


def _reclaim_dock_edges(m, small=DOCK_SMALL_INSET_PT):
    """把工作区里过期的 Dock 边距收回到屏幕边缘。返回是否发生变化。

    只在「Dock 自动隐藏」时调用。macOS 的 `NSScreen.visibleFrame` 在 Dock
    刚切到自动隐藏后可能仍是旧值（Rectangle 在 #467 里记过同款问题）：
    残留的 Dock 边距不会自己消失，窗口与屏幕边之间就永远留一条填不上的缝，
    用户看到的是「排完没铺满」。

    只收回左/右/底三条边，且小于 `small` 的边距保留——那是 macOS 留给
    「鼠标触边唤出 Dock」的感应条，收掉会盖住唤出区。顶部一律不动：
    菜单栏/刘海那条不属于 Dock。
    """
    if m is None or m.work_width <= 0 or m.work_height <= 0:
        return False
    sl, st = int(m.left), int(m.top)
    sr, sb = sl + int(m.width), st + int(m.height)
    wl, wt = int(m.work_left), int(m.work_top)
    wr, wb = wl + int(m.work_width), wt + int(m.work_height)

    left_inset = max(0, wl - sl)
    right_inset = max(0, sr - wr)
    bottom_inset = max(0, sb - wb)
    nl = sl + (left_inset if left_inset <= small else 0)
    nr = sr - (right_inset if right_inset <= small else 0)
    nb = sb - (bottom_inset if bottom_inset <= small else 0)
    # 顶边只做安全钳制，从不向上扩：菜单栏那条不在 Dock 的职责里
    nt = min(max(wt, st), nb - 1)
    if nr - nl < 1 or nb - nt < 1:
        return False
    if (nl, nt, nr - nl, nb - nt) == (wl, wt, wr - wl, wb - wt):
        return False
    m.work_left, m.work_top = nl, nt
    m.work_width, m.work_height = nr - nl, nb - nt
    return True


def _dock_side(mon_rect, panel):
    """判断 Dock 贴在哪条屏边。

    面板宽大于高说明是底部/顶部横向 Dock；否则是左/右竖向 Dock。不按面板
    距屏边的像素距离判——macOS 的底部 Dock 左右各有约 25pt 圆角留白，距
    左右边反而可能比距底边更近。
    """
    mx, my, mw, mh = mon_rect
    px, py, pw, ph = panel
    if pw >= ph:
        return "bottom" if py + ph / 2.0 >= my + mh / 2.0 else "top"
    return "right" if px + pw / 2.0 >= mx + mw / 2.0 else "left"


def _trim_work_for_dock(m, panel, safety=DOCK_SAFETY_PT):
    """按 Dock 实际面板收紧一块屏的工作区。返回是否发生了裁剪。"""
    full = (m.left, m.top, m.width, m.height)
    if _intersection_area(full, panel) <= 0:
        return False

    wl, wt = int(m.work_left), int(m.work_top)
    wr = wl + int(m.work_width)
    wb = wt + int(m.work_height)
    px, py, pw, ph = panel
    side = _dock_side(full, panel)

    if side == "bottom":
        # 窗口底边必须停在 Dock 面板顶边再往上 safety 像素处。
        limit = int(py) - safety
        if not _inset_plausible(wb - limit, m.height):
            return False
        if limit < wb:
            wb = max(wt + 1, limit)
    elif side == "top":
        limit = int(py) + int(ph) + safety
        if not _inset_plausible(limit - wt, m.height):
            return False
        if limit > wt:
            wt = min(wb - 1, limit)
    elif side == "left":
        limit = int(px) + int(pw) + safety
        if not _inset_plausible(limit - wl, m.width):
            return False
        if limit > wl:
            wl = min(wr - 1, limit)
    else:  # right
        limit = int(px) - safety
        if not _inset_plausible(wr - limit, m.width):
            return False
        if limit < wr:
            wr = max(wl + 1, limit)

    changed = (wl, wt, wr - wl, wb - wt) != m.work_rect
    if changed:
        m.work_left, m.work_top = wl, wt
        m.work_width, m.work_height = wr - wl, wb - wt
    return changed


def _inset_plausible(inset, dimension):
    """这条边距像不像 Dock 真占出来的？

    真 Dock 的厚度是几十到一百多 pt；超过屏幕该方向 1/3 的「边距」几乎
    一定是误判（Dock 右键菜单、图标预览、或某块浮动面板压在了屏边）。
    这类面板拿去做裁剪会把整块屏压掉一截，比不裁更糟。
    """
    try:
        inset = float(inset)
        dimension = float(dimension)
    except (TypeError, ValueError):
        return False
    if dimension <= 0:
        return False
    return 0.5 < inset <= dimension * DOCK_MAX_INSET_RATIO


def _trim_work_without_panel(m, safety=DOCK_SAFETY_PT):
    """读不到 Dock 面板时，从 visibleFrame 的较大侧边距再让出 safety。"""
    left_inset = int(m.work_left) - int(m.left)
    right_inset = int(m.left + m.width) - int(m.work_left + m.work_width)
    bottom_inset = int(m.top + m.height) - int(m.work_top + m.work_height)
    insets = [(max(0, bottom_inset), "bottom"),
              (max(0, left_inset), "left"),
              (max(0, right_inset), "right")]
    inset, side = max(insets)
    # 小于 10pt 的边距通常是窗口阴影/AX 取整噪声；再扣一次没有意义。
    if inset < 10:
        return False
    wl, wt = int(m.work_left), int(m.work_top)
    wr = wl + int(m.work_width)
    wb = wt + int(m.work_height)
    if side == "bottom":
        wb = max(wt + 1, wb - safety)
    elif side == "left":
        wl = min(wr - 1, wl + safety)
    else:
        wr = max(wl + 1, wr - safety)
    changed = (wl, wt, wr - wl, wb - wt) != m.work_rect
    if changed:
        m.work_left, m.work_top = wl, wt
        m.work_width, m.work_height = wr - wl, wb - wt
    return changed


def _apply_dock_avoidance(monitors, autohide=None, panel=None):
    """把固定显示的 Dock 从工作区里扣掉。

    Dock 自动隐藏时不额外预留，并把 visibleFrame 里可能过期的 Dock 边距
    收回到屏幕边缘（`_reclaim_dock_edges`）：用户明确选择让 Dock 只在鼠标
    触边时出现，窗口就该铺到屏幕边。只收大于 8pt 的残留边距，小于 8pt 的
    保留给「触边唤出」的感应条。

    autohide / panel 可显式传入，供单测固定输入；None 时读系统。panel 传
    一个 ``object()`` 以外的假矩形都按矩形处理，无法区分「未传」和「读不到」，
    所以单独的「面板读取失败」由当前系统路径负责。
    """
    if not monitors or _dock is None:
        return
    if autohide is None and panel is None:
        try:
            autohide = _dock.get_autohide()
            panel = None if autohide is True else _dock.get_panel_rect()
        except Exception as e:  # noqa: BLE001  Dock 查询失败不能阻断显示器枚举
            logger.debug("读取 Dock 面板失败，工作区保持 visibleFrame: %s", e)
            autohide, panel = None, None

    if autohide is True:
        for m in monitors:
            if _reclaim_dock_edges(m):
                logger.debug("Dock 自动隐藏：收回过期边距（%s）",
                             m.device_name)
        return
    if panel is None:
        for m in monitors:
            _trim_work_without_panel(m)
        return

    # 多屏时 Dock 只占一块屏：按面板与完整屏幕的交集归属，别的屏不动。
    # 三道保险（Rectangle DockUtil 同款），任何一条不过就整轮跳过：
    #   ① 面板必须真正落在一块屏上（覆盖自身面积的一半以上）；
    #   ② 不能有两块屏打平——那说明面板横跨了交界，归属不可靠；
    #   ③ 面板厚度必须在合理范围（见 _inset_plausible）。
    try:
        panel_area = max(1, int(panel[2]) * int(panel[3]))
    except (TypeError, ValueError, IndexError):
        return
    areas = sorted(
        ((_intersection_area((m.left, m.top, m.width, m.height), panel), i)
         for i, m in enumerate(monitors)),
        reverse=True,
    )
    if not areas:
        return
    best, owner_idx = areas[0]
    if best * 2 < panel_area:
        logger.debug("Dock 面板只有 %.0f%% 落在一块屏上，跳过裁剪",
                     best * 100.0 / panel_area)
        return
    if len(areas) > 1 and areas[1][0] == best:
        logger.debug("Dock 面板同时压住两块屏，归属不可靠，跳过裁剪")
        return
    owner = monitors[owner_idx]
    if owner is not None and _trim_work_for_dock(owner, panel):
        logger.debug("工作区避开 Dock 面板 %s（%s）",
                     panel, owner.device_name)


TASKBAR_SAFETY_PT = 4

def _apply_taskbar_avoidance(monitors, enabled=None, position=None,
                             safety=TASKBAR_SAFETY_PT):
    """若开启多屏任务栏，从工作区中扣除任务栏占用的垂直空间。

    避免窗口最大化、四宫格或平铺时排到任务栏下方；贴顶时避免压住窗口标题栏。
    enabled: bool 或 None（None 时从 settings.load() 读取）
    position: "bottom" / "top" / "底部" / "顶部" 或 None（None 时从 settings.load() 读取）
    safety: 任务栏与窗口之间的安全距离（像素）
    """
    if not monitors:
        return
    if enabled is None or position is None:
        try:
            s = _settings.load() if _settings is not None else {}
            if enabled is None:
                enabled = bool(s.get("taskbar_enabled", False))
            if position is None:
                position = s.get("taskbar_position", "底部")
        except Exception as e:  # noqa: BLE001
            logger.debug("读取任务栏设置失败，跳过避让: %s", e)
            return

    if not enabled:
        return

    pos = "top" if str(position).lower() in ("top", "顶部") else "bottom"

    for m in monitors:
        try:
            if _taskbar is not None:
                _, ty, _, th = _taskbar.bar_geometry(m, pos)
            else:
                if pos == "top":
                    ty = int(m.top + 8 + 24)
                else:
                    ty = int(m.top + m.height - 30 - 8)
                th = 30
        except Exception:  # noqa: BLE001
            if pos == "top":
                ty = int(m.top + 8 + 24)
            else:
                ty = int(m.top + m.height - 30 - 8)
            th = 30

        wl, wt = int(m.work_left), int(m.work_top)
        wb = wt + int(m.work_height)

        if pos == "bottom":
            limit_bottom = int(ty) - safety
            if wb > limit_bottom:
                new_bottom = max(wt + 100, limit_bottom)
                m.work_height = new_bottom - wt
        else:  # top
            limit_top = int(ty + th) + safety
            if wt < limit_top:
                diff = limit_top - wt
                m.work_top = limit_top
                m.work_height = max(100, (wb - wt) - diff)


# 显示器枚举带缓存：窗口工具会高频调用 enum_monitors()，而 system_profiler
# 子进程每次约耗时 1~2s，反复拉起会导致跨屏移动/分屏明显卡顿。加短时 TTL 缓存。
_CACHE_TTL = 2.0
_mon_cache = {"ts": 0.0, "data": None}

# macOS 主屏顶部菜单栏高度（点），用于推算可用工作区，避免顶部分屏被遮挡
_MENU_BAR_PT = 26


def invalidate_monitors_cache():
    """强制下次重新枚举（如用户点击"刷新显示器"）。"""
    _mon_cache["ts"] = 0.0
    _mon_cache["data"] = None


def _cg_is_builtin(did, default=False):
    """CGDisplayIsBuiltin 的安全包装；调用失败时返回 default。

    单独抽出来是因为「是否内建屏」只影响显示名称，绝不该因为它抛异常而拖垮
    整个枚举（调用链 refresh_monitors → enum_monitors 上没有 try）。
    """
    try:
        return bool(_cg.CGDisplayIsBuiltin(did))
    except Exception:  # noqa: BLE001
        return default


def enum_monitors(force=False, work=True):
    """枚举所有活跃显示器，返回 MonitorInfo 列表（带 2s 缓存）。

    work=True 时按 NSScreen.visibleFrame 填充工作区（NSScreen 为 Cocoa 调用，
    应在主线程上下文使用）；work=False 时跳过工作区计算，仅用 CoreGraphics 几何，
    可在后台线程安全调用（壁纸设置即走此路径）。
    """
    now = time.monotonic()
    if not force and _mon_cache["data"] is not None and now - _mon_cache["ts"] < _CACHE_TTL:
        # 缓存命中也必须返回深拷贝：调用方可能修改 MonitorInfo 字段，
        # 共享对象会让"未重新枚举"的修改留在缓存里（同 settings 的教训）
        return copy.deepcopy(_mon_cache["data"])

    monitors = []

    if _cg is None:
        return monitors

    # 1. 通过 CoreGraphics 获取所有显示器的 bounds
    cg_displays = []
    count = ctypes.c_uint32(0)
    _cg.CGGetActiveDisplayList(0, None, ctypes.byref(count))

    # 原实现只在 count>0 分支里取主屏 ID（count==0 时提前 return 了）。
    # 现在 count==0 也要用它兜底，所以必须保护住：调用链
    # refresh_monitors → enum_monitors 上没有 try，异常会直接崩到启动流程。
    main_id = None
    try:
        main_id = _cg.CGMainDisplayID()
    except Exception:  # noqa: BLE001
        logger.warning("CGMainDisplayID 调用失败，将按可用信息回退判定主屏",
                       exc_info=True)

    if count.value == 0:
        if main_id is None:
            return monitors  # 既无活跃显示器、又拿不到主屏 ID，无法兜底
        # CG 报告「没有活跃显示器」：锁屏 / 显示器休眠 / 无图形会话时会出现。
        # 此前这里静默返回空列表，会让分区、任务栏、触发器、壁纸等一系列功能
        # 全部无声失效且毫无提示，故改为：记日志 + 用主屏 bounds 兜底，
        # 保证至少主屏可用（真机 2026-09-20 复现：锁屏后 count=0 但主屏 ID 有效）。
        logger.error(
            "CoreGraphics 报告 0 个活跃显示器（可能已锁屏 / 显示器休眠 / "
            "无图形会话）；尝试用主屏 bounds 兜底")
        try:
            bounds = _cg.CGDisplayBounds(main_id)
            bw = int(bounds.size.width)
            bh = int(bounds.size.height)
            if bw > 0 and bh > 0:
                cg_displays.append({
                    "id": main_id,
                    "x": int(bounds.origin.x), "y": int(bounds.origin.y),
                    "width": bw, "height": bh,
                    # 不硬编码 True：外接显示器作主屏很常见（Mac mini / 台式机），
                    # 写死会把外接屏错标成内建屏（显示名会变成 "Built-in Display"）
                    "is_builtin": _cg_is_builtin(main_id, default=True),
                    "is_main": True,
                })
        except Exception:  # noqa: BLE001
            pass
        if not cg_displays:
            return monitors
    else:
        display_ids = (ctypes.c_uint32 * count.value)()
        _cg.CGGetActiveDisplayList(count.value, display_ids, ctypes.byref(count))
        if main_id is None:
            # 拿不到主屏 ID 时按第一块屏当主屏，避免所有屏都丢失 is_primary 标记
            main_id = display_ids[0] if count.value else None

        for i in range(count.value):
            did = display_ids[i]
            bounds = _cg.CGDisplayBounds(did)
            w = int(bounds.size.width)
            h = int(bounds.size.height)
            x = int(bounds.origin.x)
            y = int(bounds.origin.y)
            is_builtin = _cg_is_builtin(did)
            is_main = did == main_id

            cg_displays.append({
                "id": did,
                "x": x, "y": y,
                "width": w, "height": h,
                "is_builtin": is_builtin,
                "is_main": is_main,
            })

    # 2. 解析 system_profiler 获取显示器名称
    names_info = _parse_display_names()

    # 3. 匹配：按名称中的分辨率与 CGDisplay bounds 大小匹配
    #    例如 RV200 Pro "UI Looks like: 1600 x 900" → CGDisplay bounds 1600x900
    def _match_display(cg_info, names):
        """尝试将一个 CG 显示器匹配到 system_profiler 名称条目。"""
        for nm in names:
            if nm.get("matched"):
                continue
            # 尝试 UI Looks like 匹配
            if nm["ui_looks_like"]:
                uw, uh = _parse_resolution_to_wh(nm["ui_looks_like"])
                if uw == cg_info["width"] and uh == cg_info["height"]:
                    nm["matched"] = True
                    return nm
            # 尝试主分辨率匹配（非 Retina 时直接对得上）
            rw, rh = _parse_resolution_to_wh(nm["resolution"])
            if rw == cg_info["width"] and rh == cg_info["height"]:
                nm["matched"] = True
                return nm
        return None

    for i, cg in enumerate(cg_displays):
        matched = _match_display(cg, names_info)
        if matched:
            name = matched["name"]
            is_main = matched["is_main"] or cg["is_main"]
        else:
            # fallback: 使用 CG 信息构造名称
            if cg["is_builtin"]:
                name = "Built-in Display"
            else:
                name = f"Display {i + 1}"
            is_main = cg["is_main"]

        try:
            _v, _m, _sr = display_edid(cg["id"])
        except Exception:  # noqa: BLE001
            _v = _m = _sr = 0
        monitors.append(MonitorInfo(
            index=i,
            device_name=name,
            device_path=str(cg["id"]),
            is_primary=is_main,
            vendor_id=_v,
            model_id=_m,
            serial=_sr,
            left=cg["x"],
            top=cg["y"],
            width=cg["width"],
            height=cg["height"],
            work_left=cg["x"],
            work_top=cg["y"],
            work_width=cg["width"],
            work_height=cg["height"],
        ))

    # 工作区：逐屏取系统真实可见区域（扣除菜单栏 / Dock）；后台线程调用时跳过
    if work:
        _compute_work_areas(monitors)

    _mon_cache["data"] = monitors
    _mon_cache["ts"] = now
    # force 枚举同样必须返回深拷贝，否则返回值与缓存共享同一批 MonitorInfo，
    # 调用方原地修改会直接污染缓存（自测抓到过：改 width=999999 后缓存跟着变）
    return copy.deepcopy(monitors)


def get_virtual_screen():
    """获取虚拟桌面总区域 (left, top, width, height)。"""
    ms = enum_monitors()
    if not ms:
        return (0, 0, 0, 0)
    xs = [m.left for m in ms]
    ys = [m.top for m in ms]
    x2 = [m.left + m.width for m in ms]
    y2 = [m.top + m.height for m in ms]
    x, y = min(xs), min(ys)
    return (x, y, max(x2) - x, max(y2) - y)


def get_primary_monitor():
    """获取主显示器。"""
    ms = enum_monitors()
    for m in ms:
        if m.is_primary:
            return m
    return ms[0] if ms else None


def get_cursor_monitor():
    """获取当前鼠标光标所在的显示器（借鉴 TheRing PullDisplay 特性）。

    通过 CoreGraphics CGEventGetLocation 读取鼠标全局坐标，
    返回包含该光标坐标的 MonitorInfo；若无法确定则退回主显示器。
    """
    ms = enum_monitors()
    if not ms:
        return None
    pt = None
    if _cg:
        try:
            ev = _cg.CGEventCreate(None)
            if ev:
                pt = _cg.CGEventGetLocation(ctypes.c_void_p(ev))
                if _cf:
                    _cf.CFRelease(ctypes.c_void_p(ev))
        except Exception:
            pass
    if pt is not None:
        mx, my = float(pt.x), float(pt.y)
        for m in ms:
            if m.left <= mx < m.left + m.width and m.top <= my < m.top + m.height:
                return m
    return get_primary_monitor() or ms[0]


if __name__ == "__main__":
    for m in enum_monitors():
        print(m.device_name, m.width, "x", m.height, "pos", m.left, m.top, "primary", m.is_primary)
    print("virtual:", get_virtual_screen())
