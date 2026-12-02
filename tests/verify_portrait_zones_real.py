#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""最终验证：幂等重设改造后，竖屏与横屏（主屏）的分区落位精度。

必须同时验证两块屏——改动是通用的，不能只修竖屏而弄坏主屏。
竖屏自动识别（height > width），测试窗口也自动挑一个并记录原几何后还原，
不再写死「小米屏」和某个固定 App 的窗口标题。
"""
import os
import sys
import time

# 按脚本自身位置定位仓库根目录：原来写死了 macOS 的旧路径，在 Windows
# 上直接 ModuleNotFoundError（连脚本都进不去，更别说验证）。
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import backend as b
import windows_mac as wm

AVOID = ("CodeBuddy", "UU远程", "ToDesk", "Chrome", "Safari")
HWND = None
ORIG = None


def read(hwnd=None):
    global ORIG
    h = hwnd or HWND
    wm._last_rect.pop(h, None)
    return wm.get_window_rect(h)


def find_portrait(mons):
    """挑一块竖屏（高 > 宽）；没有则返回 None。"""
    return next((m for m in mons if m.height > m.width), None)


def pick_candidates():
    """所有可操作的普通窗口（避开远程桌面/浏览器这类会被打断的）。"""
    out = []
    for w in b.list_target_windows():
        owner = w.get("owner") or ""
        if not w.get("name") or any(a in owner for a in AVOID):
            continue
        if owner in ("Python", "脚本编辑器"):
            continue
        out.append(w["hwnd"])
    return out


def min_size_of(hwnd):
    """该窗口的已知最小尺寸 (w, h)；未知返回 (0, 0)。

    取自 _QUAD_MIN_CACHE（App 自己报的 AXMinSize，真机上「系统设置 754 /
    Marvis 900 / UU远程 921」都记在里面）。

    **缓存可能为空**：它按数据目录存放，跑在仓库里时读到的是仓库那份
    quad_cache.json，条目跟 App 实际运行的 dist 包不是同一批。所以缓存
    只当线索，不当依据——真正的判据是下面 can_shrink_to() 的实测。
    """
    try:
        v = wm._QUAD_MIN_CACHE.get(hwnd) or (0, 0)
        return int(v[0] or 0), int(v[1] or 0)
    except Exception:  # noqa: BLE001
        return 0, 0


def can_shrink_to(hwnd, want_w, want_h):
    """实测：这个窗口能不能缩到 (want_w, want_h)？

    macOS 查不到 AXMinSize，只能写小再读回——这会**真的搬动窗口**，
    所以调用方必须负责还原。逐个候选试会搬动一串真机窗口，代价太大；
    这里只对**一个**候选做实测（挑中的那个），且用最小破坏性的方式：
    写完立刻读回并还原原几何。

    高度取目标格子的一半即可：App 常见的是「最小宽」限制（如系统设置 754、
    Marvis 900），最小高很少成为瓶颈（真机实测 ChatGPT 最小高 600、
    WeChat 444），拿整高去测会被高度下限误判成「装不下」。
    """
    orig = read(hwnd)
    if not orig or orig == (0, 0, 0, 0):
        return False
    try:
        wm.set_window_rect(hwnd, orig[0], orig[1], want_w, want_h,
                           activate=False)
        got = read(hwnd)
        if not got or got == (0, 0, 0, 0):
            return False
        # 能缩到目标附近（±8px）才算装得下；否则说明 App 有下限/固定尺寸
        return (got[2] <= want_w + 8 and got[3] <= want_h + 8)
    finally:
        try:
            wm.set_window_rect(hwnd, *orig, activate=False)
        except Exception:  # noqa: BLE001
            pass


def pick_window(mi):
    """挑一个可操作的普通窗口，避开远程桌面/浏览器这类会被打断的。

    **必须挑能自由缩放的**：有最小尺寸限制的 App（真机 Marvis 最小 900 宽、
    系统设置 754）塞不进三分之一的窄格，只会得到「App 尺寸钳制」——run()
    把它单独归类、不计入几何精度，于是整轮验证等于什么都没验（真机实测：
    挑到 Activity Monitor（最小宽 740）时 7/7 全被钳制，合计「不准 0」是假象）。

    办法：先用缓存的最小尺寸粗筛（只筛掉明显装不下的），再对剩下的
    候选做一次**实测**（写入窄格尺寸再读回，然后还原）。实测挑中的是
    真机能缩到 300 宽的 magpie（真机：Terminal 303、WeChat 424、
    ChatGPT 480 都不够窄）。
    """
    cands = pick_candidates()
    if not cands:
        return None
    wl, wt, ww, wh = mi.work_rect
    narrow_w = ww // 3          # 最窄的目标格子宽度
    narrow_h = max(1, wh // 2)  # 高度只探一半，避开最小高限制的干扰
    # 粗筛：缓存里有明确下限且装不下最窄格子的，先排除
    rough = [h for h in cands
             if min_size_of(h)[0] <= narrow_w]
    for h in (rough or cands):
        if can_shrink_to(h, narrow_w, narrow_h):
            return h
    # 全都缩不动：退回第一个，调用方会看到「App 尺寸钳制」的提示
    return cands[0]


def expect(mi, zone, inset=0):
    """按 zone 计算期望矩形（与实现同源）。

    inset: 该屏窗口顶边被系统下压的像素（菜单栏占位）。真机实测 Mi 竖屏
    被压 31px：窗口不能盖住菜单栏，贴顶放置的顶边会被钳到 work_top+31，
    高度相应少 31px（place_tile 的补偿，底边不变）。

    两处必须与实现同源，否则验的是不存在的行为：
    ① **竖屏方位要旋转 90°**：实现里 snap() 先过 portrait_zone()，竖屏上
       left-third → top-third、left → top（竖屏上左右切分不合理，上下才对）。
       脚本若按横屏语义算期望，竖屏必然全对不上（真机实测 7/7 全「钳制」）。
    ② **窗口间距**：window_gap 是设置项，实现里由 gap_rect 让出，自己另算
       一份期望就会把「按设置让出的缝隙」当成几何错位（真机实测：仓库
       settings 里 window_gap=12，1/3 格期望 504、实测 498，差的正是每边
       让出的 6px）。
    """
    wl, wt, ww, wh = mi.work_rect
    # ① 与 snap() 同源：竖屏上先把方位旋转成实现真正会用的那个
    real_zone = wm.portrait_zone(zone, ww, wh)
    base = {
        "left": (wl, wt, ww // 2, wh),
        "right": (wl + ww // 2, wt, ww - ww // 2, wh),
        "top": (wl, wt, ww, wh // 2),
        "bottom": (wl, wt + wh // 2, ww, wh - wh // 2),
        "left-third": (wl, wt, ww // 3, wh),
        "middle-third": (wl + ww // 3, wt, ww // 3, wh),
        "right-third": (wl + 2 * (ww // 3), wt, ww - 2 * (ww // 3), wh),
        "top-third": (wl, wt, ww, wh // 3),
        "middle-third-h": (wl, wt + wh // 3, ww, wh // 3),
        "bottom-third": (wl, wt + 2 * (wh // 3), ww, wh - 2 * (wh // 3)),
    }.get(real_zone)
    if base is None:
        return (wl, wt + inset, ww, wh - inset)
    x, y, w, h = base
    # 贴顶的格子会被系统下压 inset：顶边下移、高度相应少 inset（底边不变）
    if y <= wt:
        y += inset
        h -= inset
    # ② 与实现同源：按设置让出窗口间距（gap_rect 按 real_zone 判定让位方向）
    return wm.gap_rect(real_zone, x, y, w, h, wl, wt, ww, wh)


def measure_inset(mi):
    """实测该屏的顶边内缩：贴顶放一次，读回实际顶边与请求顶边的差。

    macOS 不让窗口盖住菜单栏（Mi 竖屏实测 31px）。这是屏级硬限制，不是
    「排歪了」——补偿后顶边落在 work_top+inset、高度少 inset、底边不变。
    """
    wl, wt, ww, wh = mi.work_rect
    wm.snap(HWND, mi, "maximize", activate=False)
    got = read()
    if not got or got == (0, 0, 0, 0):
        return 0
    return max(0, got[1] - wt)


def run(mi, label, zones, hwnd):
    """在 mi 上逐个区域验证落位精度。hwnd 是这块屏要用的测试窗口。"""
    global HWND
    HWND = hwnd
    print("\n=== %s  work=%s (%dx%d) ===" % (label, mi.work_rect, mi.width, mi.height))
    inset = measure_inset(mi)
    print("顶边内缩（菜单栏占位）: %d px" % inset)
    print("%-13s %-26s %-26s %-20s %s" % ("zone", "期望", "实测", "偏差", "判定"))
    bad = 0
    clamped = 0
    for z in zones:
        exp = expect(mi, z, inset)
        wm.snap(HWND, mi, z, activate=False)
        got = read()
        d = tuple(a - e for a, e in zip(got, exp))
        dev = max(abs(v) for v in d)
        # App 自己的最小/固定尺寸把要求改了尺寸 → 位置偏差没意义，分开报。
        # 阈值取 16px：实测真钳制差 236~762px，而取整噪声只有 6~12px，
        # 用 3px 会把噪声误判成钳制、把真正的几何偏差藏进「不计入」。
        if abs(got[2] - exp[2]) > 16 or abs(got[3] - exp[3]) > 16:
            clamped += 1
            print("%-13s %-26s %-26s %-20s %s" %
                  (z, exp, got, d, "App 尺寸钳制"))
            continue
        ok = dev <= 3
        if not ok:
            bad += 1
        print("%-13s %-26s %-26s %-20s %s" %
              (z, exp, got, d, "OK" if ok else "dev=%d" % dev))
    print("小计: 不准 %d / %d（另有 %d 个被 App 自身尺寸钳制，不计入）" %
          (bad, len(zones), clamped))
    if clamped == len(zones):
        print("提示：这个窗口有最小尺寸限制（真机 Marvis 最小 900 宽、系统设置 "
              "754），所有窄格都装不下——换一个可自由缩放的窗口再验几何精度")
    elif clamped:
        print("提示：%d 个区域因窗口自身尺寸限制被跳过，其余已验证几何精度"
              % clamped)
    return bad


def main():
    mons = b.enum_monitors(force=True)
    mi = find_portrait(mons)
    main_mon = next((m for m in mons if m.is_primary), mons[0])

    global HWND, ORIG
    zones = ["top", "bottom", "left", "right",
             "left-third", "middle-third", "right-third"]

    # 两块屏各挑一个能装进各自最窄格子的窗口：竖屏 1/3 格 = 屏宽/3，
    # 主屏 1/3 格 = 1512/3 = 504。用同一个窗口验两块屏会有一边全被钳制。
    tasks = []
    if mi:
        tasks.append((mi, "竖屏(portrait) %r" % mi.device_name,
                      pick_window(mi)))
    else:
        print("SKIP: 当前没有竖屏，跳过竖屏分区验证")
    tasks.append((main_mon, "主屏(landscape)", pick_window(main_mon)))

    usable = [(m, lbl, h) for m, lbl, h in tasks if h]
    if not usable:
        print("SKIP: 没有可用窗口（都避开了），跳过")
        return
    HWND = usable[0][2]
    ORIG = read()
    print("测试窗口: %s  原几何 %s" % (HWND, ORIG))

    total = 0
    for mon, lbl, hwnd in usable:
        # 每块屏用它的窗口；切换前把上一个窗口还原
        if hwnd != HWND:
            wm.set_window_rect(HWND, *ORIG, activate=False)
            HWND = hwnd
            ORIG = read()
            print("\n换测试窗口: %s  原几何 %s" % (HWND, ORIG))
        total += run(mon, lbl, zones, hwnd)

    wm.set_window_rect(HWND, *ORIG, activate=False)
    fin = read()
    print("\n最终还原: %s 目标 %s 偏差=%d" %
          (fin, ORIG, max(abs(a - t) for a, t in zip(fin, ORIG))))
    print("合计不准: %d" % total)


if __name__ == "__main__":
    main()
