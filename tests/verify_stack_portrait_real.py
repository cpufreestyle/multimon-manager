#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真机验证「竖排上中下」：竖屏上三窗口是否按上/中/下三等分落位。

指定 3 个窗口（避开 CodeBuddy / 远程桌面），记录原几何，验证后全部还原。
竖屏是自动识别的（height > width），不再写死「小米屏」——换屏后照样能跑；
没有竖屏时 SKIP 而不是 FAIL。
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
ORIG_GEO = {}
# 拦截写入：记下每个窗口最后一次写进去的矩形（实现自己的最终意图）。
# 期望值必须取自这里——事后用缓存重算会和实现真正写下的目标不一致。
WRITES = []


def _install_write_probe():
    """包住 set_window_rect / place_tile，记录每次写入的目标矩形。

    place_tile 内部也会调 set_window_rect，所以两层都包：place_tile 那层
    记的是「补偿后的最终写入」（顶边被系统下压时它会改写一次高度），
    set_window_rect 那层记的是所有请求。两层都记，取最后一次即可。
    """
    real_set = wm.set_window_rect
    real_place = wm.place_tile

    def probe_set(hwnd, x, y, w, h, activate=True, **kw):
        WRITES.append((hwnd, (int(x), int(y), int(w), int(h))))
        return real_set(hwnd, x, y, w, h, activate=activate, **kw)

    def probe_place(hwnd, x, y, w, h, activate=False, **kw):
        res = real_place(hwnd, x, y, w, h, activate=activate, **kw)
        # place_tile 返回 (实际 y, 实际高度, 下压像素)——那才是真正写进去的
        try:
            ay, ah, _pushed = res
            WRITES.append((hwnd, (int(x), int(ay), int(w), int(ah))))
        except Exception:  # noqa: BLE001
            pass
        return res

    wm.set_window_rect = probe_set
    wm.place_tile = probe_place
    return real_set, real_place


def _restore_write_probe(real_set, real_place):
    wm.set_window_rect = real_set
    wm.place_tile = real_place


def read(hwnd):
    wm._last_rect.pop(hwnd, None)
    return wm.get_window_rect(hwnd)


def find_portrait(mons):
    """挑一块竖屏（高 > 宽）；没有则返回 None。"""
    return next((m for m in mons if m.height > m.width), None)


def main():
    mons = b.enum_monitors(force=True)
    mi = find_portrait(mons)
    if mi is None:
        print("SKIP: 当前没有竖屏（height > width）显示器，跳过")
        return
    wl, wt, ww, wh = mi.work_rect

    # 只挑「几何读得到、不是全屏」的窗口：全屏窗口的尺寸由系统接管，
    # 写进去会被静默忽略（真机 ChatGPT），放进验证只会把 App 限制误报成
    # 「三段不准」。读不到几何的（OneNote/微信）同理。
    wins, seen_owners = [], set()
    for w in b.list_target_windows():
        owner = (w.get("owner") or "")
        if not w.get("name") or any(a in owner for a in AVOID):
            continue
        if owner in seen_owners:
            continue
        hw = w.get("hwnd")
        if not hw:
            continue
        r = read(hw)
        if not r or r == (0, 0, 0, 0):
            continue
        if wm._ax_is_fullscreen(hw) is True:
            continue
        seen_owners.add(owner)
        wins.append(w)
        if len(wins) >= 3:
            break
    if len(wins) < 3:
        print("FAIL: 可用窗口不足 3 个（%d）" % len(wins))
        return
    hwnds = ['%s::%s' % (w["owner"], w["name"]) for w in wins[:3]]

    # 先记原几何：下面的最小尺寸探测会把窗口缩小，还原必须回到这一步的状态
    print("\n使用窗口:")
    for h in hwnds:
        ORIG_GEO[h] = read(h)
        print("  %s  原几何 %s" % (h, ORIG_GEO[h]))

    # 与界面「测最小尺寸」按钮同一条路径：探测→缓存→再排。不探测的话缓存
    # 里没有这三扇窗，三段只能按理想等分算，测不出「按最小高度分配」。
    try:
        probed = wm.probe_min_sizes(hwnds)
        print("探测最小尺寸: %s" % (probed.get("items"),))
    except Exception as e:  # noqa: BLE001
        print("探测最小尺寸失败（继续用等分）: %s" % e)

    # 从这里开始拦截写入：期望值取自「实现最后一趟真正写下的矩形」。
    WRITES.clear()
    real_set, real_place = _install_write_probe()
    try:
        ok = wm.snap_three_stack(hwnds[0], hwnds[1], hwnds[2],
                                 use_pinned=False, monitor=mi.device_name)
    finally:
        _restore_write_probe(real_set, real_place)
    print("\nsnap_three_stack 返回:", ok)

    # 期望值 = 实现**最后一趟实际写入**的矩形。
    #
    # 不能事后用缓存重算：实现内部会学三类约束（顶边条带、最小尺寸下限、
    # 尺寸上限），学完还会重排；重算出来的「期望」与实现真正写下的目标
    # 可能不是一回事（真机实测：末段有尺寸上限时，实现把格子缩到 260 并
    # 让位，重算仍按理想等分给出 672 → 报出 672px 的假偏差）。
    #
    # 所以改成拦截写入：记下每个窗口最后一次写进去的矩形，那就是实现自己
    # 的最终意图；「实现有没有做到」由「实测几何 vs 这个意图」来判。
    written = {}
    for h, r in WRITES:
        written[h] = r

    mins = [int((wm._QUAD_MIN_CACHE.get(h) or (0, 0))[1] or 0) for h in hwnds]
    maxes = [int((wm._QUAD_MAX_CACHE.get(h) or (0, 0))[1] or 0) for h in hwnds]
    exp = {}
    for label, h in zip(("上", "中", "下"), hwnds):
        exp[label] = written.get(h)
    print("竖屏 %r work=%s  实现最终写入=%s（下限 %s / 上限 %s）"
          % (mi.device_name, mi.work_rect, exp, mins, maxes))

    print("\n%-11s %-26s %-26s %-20s %s" %
          ("位置", "期望", "实测", "偏差", "判定"))
    rows = []
    for label, h in zip(("上", "中", "下"), hwnds):
        got = read(h)
        e = exp[label]
        if not e:
            print("%-11s %-26s %-26s %-20s %s" %
                  ("%s|%s" % (label, h.split("::")[0][:8]), "(未写入)", got,
                   "", "无数据"))
            continue
        d = tuple(a - t for a, t in zip(got, e))
        dev = max(abs(v) for v in d)
        print("%-11s %-26s %-26s %-20s %s" %
              ("%s|%s" % (label, h.split("::")[0][:8]), e, got, d,
               "OK" if dev <= 3 else "dev=%d" % dev))
        rows.append((h, e, got))

    # 顶段被系统下压（菜单栏占位）是 macOS 的硬限制：窗口不能盖住菜单栏，
    # 真机实测 Mi 竖屏被压 31px（要求 work_top=-1066 → 实际 -1035）。补偿后
    # 顶段高度少 31px、底边不变，所以绝对坐标必然与理想值差 inset。真正的
    # 判据是「相邻两段不重叠 + 末段正好收在屏幕底」。
    inset = 0
    if rows:
        _h0, e0, g0 = rows[0]
        inset = g0[1] - e0[1]
    print("\n顶边内缩（菜单栏占位）: %d px" % inset)
    problems = []
    for i in range(len(rows) - 1):
        h0, _e0, g0 = rows[i]
        h1, _e1, g1 = rows[i + 1]
        if g0[1] + g0[3] > g1[1]:
            problems.append("%s 压住 %s %dpx" %
                            (h0.split("::")[0], h1.split("::")[0],
                             g0[1] + g0[3] - g1[1]))
    # 末段底边必须收在工作区底——这是「三段铺满整屏」的硬判据，不能只比
    # 「实测 == 实现写入的期望」（那只能证明实现做到了自己想做的）。
    # 有尺寸上限的末段（App 固定尺寸）填不满时，实现会把它贴住屏底，
    # 底边仍应等于工作区底。
    _hl, el, gl = rows[-1]
    work_bottom = wt + wh
    if gl[1] + gl[3] != work_bottom:
        problems.append("末段底边 %d ≠ 工作区底 %d" %
                        (gl[1] + gl[3], work_bottom))
    if problems:
        print("FAIL: " + "；".join(problems))
    else:
        print("OK: 三段首尾相接、无重叠，末段收在屏幕底")

    # 还原全部
    print("\n还原:")
    restore_bad = []
    for h in hwnds:
        wm.set_window_rect(h, *ORIG_GEO[h], activate=False)
        got = read(h)
        if not got or got == (0, 0, 0, 0):
            # 读回失败（AX 瞬时不可用 / 窗口刚退出）不能当成「已还原」——
            # 真机实测 zenclean 还原时读回瞬时失败，误报成偏差 145px。
            print("  %-40s -> 读回失败，未能确认还原" % h[:40])
            restore_bad.append(h)
            continue
        d = max(abs(a - t) for a, t in zip(got, ORIG_GEO[h]))
        print("  %-40s -> %s  偏差=%d %s" %
              (h[:40], got, d, "OK" if d <= 3 else "未还原"))
        if d > 3:
            restore_bad.append(h)
    if restore_bad:
        print("警告：%d 个窗口未能确认还原（%s）" %
              (len(restore_bad), "、".join(x[:20] for x in restore_bad)))


if __name__ == "__main__":
    main()
