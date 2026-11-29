#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨屏铺满（每屏一窗 / 每屏四宫格）的**分配决策**——纯逻辑，跨平台共用。

背景：`windows.py`（Windows）与 `windows_mac.py`（macOS）各有一份
`fill_all_monitors`（235/238 行），函数体几乎逐行重复——实测差异只有三类：

1. 怎么把窗口摆到槽位上：win 用 `_place_window(...)`、mac 用
   `set_window_rect(..., activate=False)`；
2. 变量名（`keep` / `picked`）；
3. **真实行为差异**：Windows 版枚举到的窗口列表要去重，mac 版不去重。

第 3 条是行为差异、不能抹平，所以「摆窗口」和「枚举窗口」都做成**回调**
由平台侧提供；本模块只负责**纯决策**：

- 四宫格模式的 2×2 槽位划分（余数归右列/下行）；
- 自动分配的「竖屏避让」：竖屏只吃适合竖屏的纵向窗，横屏宽窗不主动发往
  竖屏；竖屏凑不够合适窗口就整块跳过（不硬塞）；
- 手动 assignments 的 auto/none 解析。

与 `grid_plan` / `quad_plan` 同一套思路：**纯函数、不碰窗口、不碰显示器枚举**，
便于单测，也保证「界面预览算出来的」与「真机排出来的」是同一套几何。
"""
import logging

logger = logging.getLogger(__name__)

# 四宫格模式的各种别名（两个平台历史上写法不一，合并到这里）
FOUR_QUAD_ALIASES = ("four_quad", "4quad", "quad4", "2x2", "2×2")


def is_four_quad_mode(mode):
    """mode 是否表示「每屏 2×2 四宫格」。"""
    return mode in FOUR_QUAD_ALIASES


def work_rect_of(mon):
    """取显示器的工作区 (left, top, width, height)。

    优先用 work_*（已扣掉菜单栏/Dock 的真实可用区），没有就退回几何尺寸。
    """
    wl = getattr(mon, "work_left", None)
    wt = getattr(mon, "work_top", None)
    ww = getattr(mon, "work_width", None)
    wh = getattr(mon, "work_height", None)
    if None in (wl, wt, ww, wh):
        wl = getattr(mon, "left", 0)
        wt = getattr(mon, "top", 0)
        ww = getattr(mon, "width", 0)
        wh = getattr(mon, "height", 0)
    return int(wl), int(wt), int(ww), int(wh)


def is_portrait(mon):
    """该屏是不是竖屏（高 > 宽）。

    用**工作区**判定而不是几何尺寸：外接屏竖着放时工作区才是真实可用形状。
    """
    wl, wt, ww, wh = work_rect_of(mon)
    return bool((getattr(mon, "height", 0) > getattr(mon, "width", 0))
                or (wh > ww))


def quad_slots(mon):
    """四宫格的 4 个槽位：左上、右上、左下、右下（2×2，余数归右/下）。"""
    wl, wt, ww, wh = work_rect_of(mon)
    w_left = ww // 2
    w_right = ww - w_left
    h_top = wh // 2
    h_bottom = wh - h_top
    return [
        (wl, wt, w_left, h_top),
        (wl + w_left, wt, w_right, h_top),
        (wl, wt + h_top, w_left, h_bottom),
        (wl + w_left, wt + h_top, w_right, h_bottom),
    ]


def single_slot(mon, mode):
    """整屏（或左上四分之一）模式的槽位。"""
    wl, wt, ww, wh = work_rect_of(mon)
    if mode == "quad":
        return (wl, wt, ww // 2, wh // 2)
    return (wl, wt, ww, wh)


def resolve_auto(value, pool, suitable_fn, portrait, filter_portrait):
    """把 "auto" 解析成一个具体窗口。

    pool 会被就地消费（取出选中的那个）——与原实现「remove 掉已用窗口」
    的语义一致，避免同一窗口被两块屏抢走。
    """
    if value != "auto":
        return value
    for cand in pool:
        if filter_portrait and portrait and not suitable_fn(cand, None):
            continue
        pool.remove(cand)
        return cand
    return None


def pick_monitors(ms, monitor_indices):
    """按给定下标挑屏；下标非法/重复的忽略。返回新的列表。"""
    picked = []
    for i in monitor_indices or []:
        try:
            idx = int(i)
        except (ValueError, TypeError):
            continue
        if 0 <= idx < len(ms) and idx not in picked:
            picked.append(idx)
    return [ms[i] for i in picked]


def plan_four_quad(ms, hwnds, suitable_fn, filter_portrait=True):
    """四宫格模式的分配决策：返回 [(显示器, [窗口, ...]), ...]。

    规则（与原实现一致）：
    - 竖屏且 filter_portrait：只从「适合竖屏」的窗口里挑，不足 2 个就**整块
      屏跳过**（不硬塞，避免宽窗盖住竖屏）；
    - 其余屏：直接取窗口池前 4 个（**不筛选**，横屏本来就该放宽窗）；
    - 每块屏最多 4 个，用掉的从池里移除，剩下的留给后面的屏。
    """
    rem = list(hwnds)
    plan = []
    for mon in ms:
        portrait = is_portrait(mon)
        if portrait and filter_portrait:
            suitable = [h for h in rem if suitable_fn(h, mon)]
            if len(suitable) < 2:
                logger.info("跨屏铺满(四宫格)：跳过竖屏 %s，缺少适合竖屏的窗口",
                            getattr(mon, "device_name", "?"))
                continue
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


def plan_single(ms, hwnds, suitable_fn, filter_portrait=True):
    """整屏模式的分配决策：返回 [(窗口, 显示器), ...]。

    规则（与原实现一致）：
    - 竖屏：只吃适合竖屏的纵向窗；没有就跳过这块屏（保护竖屏不被宽窗占）；
    - 横屏且后面还有竖屏：优先挑**不适合竖屏**的宽窗（把宽窗留给横屏）；
    - 其余情况取窗口池第一个。
    """
    rem = list(hwnds)
    pairs = []
    if not filter_portrait:
        for hwnd, mon in zip(rem, ms):
            pairs.append((hwnd, mon))
        return pairs
    has_portrait_later = any(is_portrait(m) for m in ms)
    for mon in ms:
        if not rem:
            break
        if is_portrait(mon):
            target = None
            for cand in rem:
                if suitable_fn(cand, mon):
                    target = cand
                    break
            if target:
                rem.remove(target)
                pairs.append((target, mon))
            else:
                logger.info("跨屏铺满：跳过竖屏 %s，无适合竖屏的纵向窗口",
                            getattr(mon, "device_name", "?"))
        else:
            chosen = None
            if has_portrait_later:
                for cand in rem:
                    if not suitable_fn(cand, None):
                        chosen = cand
                        break
            if not chosen:
                chosen = rem[0]
            rem.remove(chosen)
            pairs.append((chosen, mon))
    return pairs


def plan_manual(ms, assignments, pool, suitable_fn, mode,
                filter_portrait=True):
    """手动 assignments 的分配决策：返回 [(显示器, 窗口列表), ...]。

    assignments: {屏下标: 窗口标识 | [窗口标识, ...]}，值可以是 "auto"
    （自动挑）或 "none"（留空）。auto 从 pool 里取，取出的从 pool 移除。
    """
    out = []
    for m_idx, target in (assignments or {}).items():
        try:
            m_idx = int(m_idx)
        except (ValueError, TypeError):
            continue
        if not (0 <= m_idx < len(ms)):
            continue
        mon = ms[m_idx]
        portrait = is_portrait(mon)
        if is_four_quad_mode(mode):
            items = list(target) if isinstance(target, (list, tuple)) else [target]
            resolved = []
            for item in items[:4]:
                if item == "auto":
                    cand = resolve_auto(item, pool, suitable_fn, portrait,
                                        filter_portrait)
                    if cand:
                        resolved.append(cand)
                elif item and item != "none":
                    resolved.append(item)
            if resolved:
                out.append((mon, resolved))
        else:
            h = target[0] if isinstance(target, (list, tuple)) and target \
                else target
            if h == "auto":
                h = resolve_auto(h, pool, suitable_fn, portrait,
                                 filter_portrait)
            if not h or h == "none":
                continue
            out.append((mon, [h]))
    return out


def explicit_hwnds(assignments):
    """手动指定里明确点名的窗口（不含 auto/none）。"""
    out = set()
    for t in (assignments or {}).values():
        if isinstance(t, (list, tuple)):
            for item in t:
                if item and item not in ("auto", "none", "", None):
                    out.add(item)
        elif t and t not in ("auto", "none", "", None):
            out.add(t)
    return out
