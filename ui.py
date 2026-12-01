"""多屏管理器 GUI（tkinter，零第三方依赖）。"""
import os
import os as _os
import sys
import time
import threading
import re
import subprocess
import logging

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
from tkinter import font as tkfont

import autostart
import backend as b
import config_io
import profiles
import quad_plan
import grid_plan
import rehome
import keep_awake
import power_guard
import settings
import layouts
import screen_math
import scenarios
import snap_preview
import rules
import slideshow
import taskbar
import triggers
import title_match
import cmd_channel

logger = logging.getLogger(__name__)

# 多屏任务栏：界面显示值 → 内部位置值
TASKBAR_POS = {"底部": "bottom", "顶部": "top"}
# 触发器：界面显示值 → 内部键值
TRIG_EVENT_KEY = {v: k for k, v in triggers.EVENT_LABELS.items()}
TRIG_ACTION_KEY = {v: k for k, v in triggers.ACTION_LABELS.items()}
ZONE_KEY = {v: k for k, v in rules.ZONE_LABELS.items()}
# 吸附方位 -> 状态栏短文案
_SNAP_ZONE_LABELS = {
    "left": "左半屏", "right": "右半屏", "top": "上半屏", "bottom": "下半屏",
    "maximize": "整屏", "center": "居中",
    "left-third": "左1/3", "middle-third": "中1/3", "right-third": "右1/3",
    "quad-tl": "左上角", "quad-tr": "右上角", "quad-bl": "左下角", "quad-br": "右下角",
}

VK_LEFT = b.VK_LEFT
VK_UP = b.VK_UP
VK_RIGHT = b.VK_RIGHT
VK_DOWN = b.VK_DOWN
VK_Z = b.VK_Z

# 目标窗口下拉框的"自动"选项：由程序判断最前面的非本程序窗口
AUTO_TARGET = "自动（上次活动窗口）"
# 后端给同名窗口加的「#n 」序号前缀（如「#2 UU远程」）。四宫格短标签重新
# 编号前先剥掉它，避免出现「#3 #2 UU远程」这种叠编号。
_QUAD_SEQ_RE = re.compile(r"^#\d+\s*")
# 并排/竖排显示器下拉框的"自动"选项：按窗口当前所在屏决定
AUTO_MON = "自动（按窗口所在屏）"
# 跨屏铺满的两种铺法（界面显示值，同时作为 spread_mode_var 的取值）。
# 前缀「每屏」由标签「跨屏铺满:」承担：文案太长会把模式、按钮和屏勾选框
# 挤出一行放不下（Combobox 要 width=14 才不截断「每屏左上角四分之一」）。
# 虚拟网格「自定义行列」项：放在预设布局之后，选中时按 Spinbox 的列/行数
# 等分。没有它，用户改 Spinbox 会被上面的预设布局覆盖，「改了没反应」。
GRID_LAYOUT_CUSTOM = "自定义行列"
SPREAD_MODE_MAX = "整屏最大化"
SPREAD_MODE_FOUR_QUAD = "每屏4窗(2×2)"
SPREAD_MODE_QUAD = "左上四分之一" 
# 规则引擎（F5）：目标屏"不换屏"选项 + 位置预设（中文 → 内部键）
AUTO_RULE_MON = "当前屏（不换屏）"
_ZONE_BY_LABEL = {
    "整屏": "full", "左半屏": "left", "右半屏": "right",
    "上半屏": "top", "下半屏": "bottom",
}

# 壁纸轮换支持的图片扩展名
ROTATE_EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".webp", ".gif", ".tif", ".tiff")

# 常见图片格式的文件头（扩展名可以骗人，损坏文件交给系统会把壁纸置空）
_IMAGE_MAGIC = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"BM",
                b"GIF87a", b"GIF89a", b"II*\x00", b"MM\x00*")


def _looks_like_image(path):
    """按文件头判断文件是否真的是图片，读不到或格式不符返回 False。

    轮换是无人值守的：目录里混进一个空文件/半截下载的图，SetWallpaper 会
    成功返回但把壁纸清空，用户只会看到黑屏。所以扫描时就把这类文件剔掉。
    """
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return False
    if len(head) < 8:
        return False
    if any(head.startswith(magic) for magic in _IMAGE_MAGIC):
        return True
    return head[:4] == b"RIFF" and head[8:12] == b"WEBP"


class App:
    # 窗口宽度下限：比内容还窄时横向没有滚动条可救，用户无法自救。
    # minsize 拦不住 Windows 贴边分屏与跨 DPI 显示器拖动（两者都能把窗口
    # 压到比最小跟踪尺寸还窄），所以 _clamp_min_width() 会再兜一次。
    _MIN_WIN_W = 810

    def __init__(self, root):
        self.root = root
        # 窗口标题就写「多屏管理器」：任务栏/Alt+Tab 的按钮宽度有限，
        # 标题一长就被裁成半个字（实测「多屏管理器 · michaelqiu 出品」
        # 在任务栏上只显示得下「多屏管理」）。品牌信息界面顶栏里有一份，
        # 不必在标题里再塞一遍。
        self.root.title("多屏管理器")
        # 默认宽度取 820：窗口工具里有「并排」「竖排」两组下拉，120 DPI 下
        # 760 宽会把最右侧的按钮挤出可视区（横向没有滚动条）。
        # 竖屏友好：默认 820x680，内容超出时靠垂直滚动
        self.root.geometry("820x680")
        self.monitors = []
        self.mon_rows = []
        self.fit_var = tk.StringVar(value="fill")
        self.mode_var = tk.StringVar(value="per")
        self.single_var = tk.StringVar()
        # 全局快捷键开关：持久化到 settings，重启后自动恢复上次状态
        self.hk_enabled = tk.BooleanVar(
            value=bool(settings.load().get("hk_enabled", False)))
        # 全局快捷键修饰键：按平台默认（macOS ⌘⌥，Windows Ctrl+Alt），用户可改并持久化
        self.hk_mods_var = tk.StringVar(value=self._default_hk_mods())
        # 开机自动启动（v0.2.1）
        self.autostart_var = tk.BooleanVar(value=autostart.is_enabled())
        # 常驻置顶：默认关闭。按钮已改为不激活目标窗口，管理器不会被挤走，
        # 无需常驻置顶；需要始终压住其它窗口时可手动勾选。
        self.topmost = tk.BooleanVar(value=False)
        self.hk = None
        # 显示器别名（F6）：device_path -> 别名，持久化在 settings.json
        self.aliases = settings.load().get("monitor_aliases", {})
        # 显示器热插拔监听（主线程轮询，避免后台 CFRunLoop 与 Tk 主循环冲突）
        self.monitor_watch = None
        self._display_poll_id = None
        self._last_mon_sig = None
        # 显示器插拔后的稳定等待：签名停止变化后才套用情景（Moom wake 思路）
        self._display_settle_id = None
        self._pending_mon_sig = None
        # 插拔归位的持续采集调度 id
        self._rehome_cap_id = None
        # 拖拽吸附预览（F3）：浮层懒创建，监听器按开关启停
        self._snap_preview = None
        self._drag_watcher = None
        self._drag_zone = None
        self._last_zone_ts = 0.0
        # 拖拽事件在 CGEventTap 原生回调里只记录坐标，真正的 UI/窗口操作延迟到主循环
        self._drag_pending = None
        self._drag_job = None
        self._drag_down_pos = None
        self._drag_target_hwnd = None
        # 规则引擎（F5）：记录已知窗口，用于识别"新出现的窗口"
        self._rule_seen = None
        # 幻灯片并入轮换卡后不再有独立开关控件；托盘/旧代码仍读写这个
        # 影子变量，真实状态以 slideshow 模块为准
        self.slideshow_enabled_var = tk.BooleanVar(value=False)
        self._build()
        self.refresh_monitors()
        # 启动即填充窗口下拉。_refresh_targets 里才创建 self._target_map 与
        # self._quad_short_map；漏掉这次调用会有两个连在一起的后果：
        # ① 「目标窗口 / 并排 / 竖排 / 四格」各下拉的 values 全是空列表，
        #    点开看不到任何程序可选；
        # ② self._target_map 根本不存在，_on_target_selected / 并排左右 /
        #    竖排上中下 一执行就 AttributeError，被 Tk 吞掉后表现为
        #    「排列按钮点了没反应」。
        # 这条调用在 696a511 里本来就有，9a7b118 重写 __init__ 时丢了。
        # 注意不要再顺手加 self._apply_topmost()：那个方法早已改成「切换目标
        # 窗口置顶」的按钮处理器，启动时调一次会真的去动别人的窗口。
        self._refresh_targets()
        self._start_command_poll()
        self.root.after(1500, self._poll_rules)
        # 壁纸幻灯片：恢复上次的启用状态（若有图片则续跑调度）
        self._slideshow_job = None
        self.root.after(2000, self._slideshow_restore)
        # 上次会话启用过全局快捷键则自动恢复（免每次启动手动勾选；失败静默降级）
        if self.hk_enabled.get():
            self.root.after(600, lambda: self._toggle_hk(quiet=True))
        # 窗口大小变化时防抖重绘布局图，并设最小尺寸避免控件被压坏
        # 最小宽度按 body 的自然宽度（120 DPI 下约 773）取齐，缩到这一步即停，
        # 再窄就会把窗口工具里的下拉/按钮挤出可视区。
        # 竖屏友好：最小高度降到 480，内容多时靠垂直滚动
        self.root.minsize(810, 480)
        self._resize_job = None
        self.root.bind("<Configure>", self._on_window_resize)

    # ---------- 构建 ----------
    def _build(self):
        self._configure_compact_style()
        # 所有分区放在同一个页面里：纵向内容超出窗口高度时，用画布 + 垂直滑块
        # 上下滚动浏览（不再分页）。
        self.content = ttk.Frame(self.root)
        self.content.pack(fill="both", expand=True)

        top = ttk.Frame(self.content)
        top.pack(fill="x", padx=6, pady=(4, 1))
        # 顶栏与状态栏留着引用：窗口变窄时 _fit_top_bar() 要按这两个算账
        self._top_bar = top
        rm_btn = ttk.Button(top, text="刷新显示器", command=self.refresh_monitors)
        rm_btn.pack(side="left")
        self._tooltip(rm_btn, "重新检测当前连接的显示器（插拔屏幕后点这里）")
        self.status_var = tk.StringVar(value="")
        # 状态栏必须有宽度上限：文案最长能到 170 多字（四宫格排完的明细，
        # 实测请求 1950px）。不限宽时 Tk packer 装不下会**不映射后 pack 的
        # 控件**——实测 126 字时右侧的「michaelqiu 出品」整个消失，界面像
        # 坏掉一样（本仓库历史上多次栽在同一个坑：四宫格下拉、跨屏勾选框
        # 都是这么不见的）。超出的文字不显示，但悬停 0.5s 有全文，信息不丢。
        # 90 只是起始值不是恒定值：窗口比顶栏自然宽度窄时，_fit_top_bar()
        # 会按其余控件的自然宽度反推后把它缩进去。别改成「删掉 width 让
        # Label 自适应文字」——实测那样状态栏会独吞整个顶栏，右侧控件直接
        # 不映射（详见 _fit_top_bar 的注释）。
        status_lbl = ttk.Label(top, textvariable=self.status_var, width=90)
        self._status_lbl = status_lbl
        status_lbl.pack(side="left", padx=10)
        # 限宽后正文会被裁掉，悬停 0.5s 弹全文（气泡取**当前**状态，
        # 不是建控件那一刻的旧文案）——信息不丢，布局不变。
        self._tooltip(status_lbl, lambda: self.status_var.get())
        ttk.Label(top, text="michaelqiu 出品", foreground="#666666").pack(side="right", padx=(4, 2))
        # 顶栏兜底：窗口一旦比顶栏自然宽度窄，就让状态栏让位，
        # 保住右侧的署名不被 packer 整个吞掉。
        top.bind("<Configure>", self._fit_top_bar)
        self._fit_top_bar()

        # 辅助功能授权提示（默认隐藏，未授权时由 main 调用 show 显示）
        self._perm_frame = ttk.Frame(self.content)
        # 文案运行时才填：macOS 的辅助功能授权按「真正负责的进程」记账，要加进
        # 列表的是本进程的可执行文件（Homebrew 的 framework Python 跑起来会变成
        # .../Python.app/Contents/MacOS/Python，不是 sys.executable 那个软链）。
        # 旧文案写「源码运行版为 python3」是错的，照它去加往往加了没反应。
        self._perm_text = tk.StringVar(value="")
        ttk.Label(self._perm_frame, textvariable=self._perm_text,
                  foreground="#a15c00", wraplength=700, justify="left",
                  ).pack(side="left", padx=6, fill="x", expand=True)
        ttk.Button(self._perm_frame, text="在 Finder 中显示",
                   command=self._reveal_accessibility_binary,
                   ).pack(side="left", padx=4)
        ttk.Button(self._perm_frame, text="打开系统设置",
                   command=self._open_accessibility_settings).pack(side="left", padx=4)
        ttk.Button(self._perm_frame, text="已授权/知道了",
                   command=self.hide_accessibility_hint).pack(side="left", padx=4)

        # ---- 可滚动主区域：单页 + 垂直滑块 ----
        self._scroll_area = ttk.Frame(self.content)
        self._scroll_area.pack(fill="both", expand=True, padx=6, pady=(0, 6))

        # 画布背景取当前主题底色，避免与周围 ttk 控件出现色差
        try:
            canvas_bg = ttk.Style(self.root).lookup("TFrame", "background") or "#f0f0f0"
        except Exception:  # noqa: BLE001
            canvas_bg = "#f0f0f0"

        self._canvas = tk.Canvas(self._scroll_area, highlightthickness=0, bg=canvas_bg)
        self._canvas.pack(side="left", fill="both", expand=True)
        self._vscroll = ttk.Scrollbar(self._scroll_area, orient="vertical",
                                      command=self._canvas.yview)
        self._vscroll.pack(side="right", fill="y")
        self._canvas.configure(yscrollcommand=self._vscroll.set)

        # 真正承载各分区的内部容器
        self.body = ttk.Frame(self._canvas)
        self._body_win = self._canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._on_body_configure)
        self._canvas.bind("<Configure>", self._on_canvas_configure)
        self._bind_mousewheel()

        # 按用途分三组：16 个分区平铺一页时，用户要滚过十几个框才能点到
        # 「备份」这类一次性设置。分组后首屏就是窗口工具/四宫格，零滚动可达。
        # 刻意不用 ttk.Notebook：实测本机 Python 3.14 + Tcl 9.1 下 Notebook
        # 会让主进程在启动 15 秒内静默死亡（Fatal PyEval_RestoreThread），
        # 托盘按钮随之全部失效——那正是「很多按钮点了没效果」的根因。
        # 改用一组按钮 + pack/pack_forget 切换 Frame，只碰普通控件。
        self._tab_btns = {}
        tab_bar = ttk.Frame(self.body)
        tab_bar.pack(fill="x", padx=6, pady=(4, 0))
        self._tab_common = ttk.Frame(self.body)
        self._tab_config = ttk.Frame(self.body)
        self._tab_settings = ttk.Frame(self.body)
        for _key, _label, _frame in (
                ("common", "常用", self._tab_common),
                ("config", "布局与壁纸", self._tab_config),
                ("settings", "设置", self._tab_settings)):
            _btn = ttk.Button(tab_bar, text=_label, width=12,
                              command=lambda f=_frame, k=_key: self._show_tab(k))
            _btn.pack(side="left", padx=(0, 4))
            self._tab_btns[_key] = (_btn, _frame)
        self._tab_active = None
        self._show_tab("common")

        # 极简 / 高级模式：建卡时按 Frame 登记，一键显隐整卡。
        # 极简只留日常卡片，情景/触发器/规则/防休眠/热插拔/任务栏/拖拽吸附
        # 这类一次性或进阶配置全部收进高级模式，首屏不再被填满。
        self._adv_cards = {
            "情景模式（按显示器组合自动套用）": self._tab_config,
            "触发器（窗口移动自动触发动作）": self._tab_config,
            "窗口规则": self._tab_config,
            "全局快捷键": self._tab_settings,
            "防休眠": self._tab_settings,
            "显示器热插拔": self._tab_settings,
            "多屏任务栏": self._tab_common,
            "拖拽吸附预览": self._tab_common,
        }

        # 常用页：打开就要用的窗口操作
        self._build_window_tools(self._tab_common)
        self._build_taskbar(self._tab_common)
        self._build_drag_snap(self._tab_common)
        # 上手建议放页面最底：环境就绪时整卡隐藏，不再占首屏
        self._build_getting_started(self._tab_common)
        # 布局与壁纸页：方案类配置，改一次就不常动
        self._build_wallpaper(self._tab_config)
        self._build_profiles(self._tab_config)
        self._build_rotate(self._tab_config)
        self._build_layouts(self._tab_config)
        self._build_scenarios(self._tab_config)
        self._build_triggers(self._tab_config)
        self._build_rules(self._tab_config)
        # 设置页：快捷键说明、启动/备份/热插拔等一次性项
        self._build_hotkeys(self._tab_settings)
        self._build_autostart(self._tab_settings)
        self._build_keep_awake(self._tab_settings)
        self._build_power_guard(self._tab_settings)
        self._build_backup(self._tab_settings)
        self._build_display_watch(self._tab_settings)

        # 开关放标签栏右侧，极简模式默认（与上一轮「界面太多」的诉求一致）
        self.advanced_mode = tk.BooleanVar(
            value=bool(settings.load().get("advanced_mode", False))
            or _os.environ.get("MMM_ADVANCED_UI") == "1")
        self.advanced_cb = ttk.Checkbutton(
            tab_bar, text="高级模式", variable=self.advanced_mode,
            command=self._apply_ui_mode)
        self.advanced_cb.pack(side="right", padx=(4, 0))
        # 按 (父页, 卡片标题) 建立索引；多个同名卡时取最后一个（同页内标题唯一）
        self._card_frames = {}
        for parent in (self._tab_common, self._tab_config, self._tab_settings):
            for w in parent.winfo_children():
                if w.winfo_class() == "TLabelframe":
                    self._card_frames[(parent, str(w.cget("text")))] = w
        self._apply_ui_mode()

    def _configure_compact_style(self):
        """统一收紧控件间距，给主窗口留出更多有效排列空间。"""
        try:
            style = ttk.Style(self.root)
            style.configure("TButton", padding=(5, 2))
            style.configure("TCheckbutton", padding=(1, 0))
            style.configure("TRadiobutton", padding=(1, 0))
            style.configure("TCombobox", padding=(3, 1))
            style.configure("TSpinbox", padding=(2, 0))
            style.configure("TLabelframe", padding=(3, 2))
        except Exception:  # noqa: BLE001
            pass

    def _apply_ui_mode(self):
        """极简：隐藏进阶卡并把「布局与壁纸/设置」标签一起藏掉（其全部卡片均为进阶）。"""
        advanced = bool(self.advanced_mode.get())
        s = settings.load()
        if bool(s.get("advanced_mode", False)) != advanced:
            s["advanced_mode"] = advanced
            settings.save(s)
        for title, parent in self._adv_cards.items():
            frame = self._card_frames.get((parent, title))
            if frame is None:
                continue
            if advanced:
                frame.pack(fill="x", padx=6, pady=3)
            else:
                frame.pack_forget()
        # 布局与壁纸 / 设置 两页在极简模式下没有可见内容，标签一并隐藏
        for key, label in (("config", "布局与壁纸"), ("settings", "设置")):
            btn, _frame = self._tab_btns[key]
            try:
                if not advanced:
                    btn.pack_forget()
                elif btn.winfo_manager() != "pack":
                    # after=常用按钮：保证顺序仍是 常用 → 布局与壁纸 → 设置
                    btn.pack(side="left", padx=(0, 4),
                             after=self._tab_btns["common"][0])
            except Exception:  # noqa: BLE001
                pass
        if not advanced and self._tab_active in ("config", "settings"):
            self._show_tab("common")
        self._on_body_configure()

    def _fit_top_bar(self, _event=None):
        """顶栏让位：窗口变窄时先缩状态栏，绝不动右侧的署名。

        Tk 的 packer 在容器装不下时会压缩**后 pack 的控件**，而且一声不吭——
        顶栏右侧的「michaelqiu 出品」就是这么坏的：状态栏文案一长，它就被
        整个挤掉（不映射），界面上像凭空少了一块。

        状态栏是顶栏里唯一有弹性的东西（纯文字，超长内容悬停 0.5s 有全文
        tooltip），所以这里按「其余控件的自然宽度合计」反推它的宽度上限：
        右侧永远拿满自然尺寸，剩下的残羹才给状态栏。宁可少显示几个字，也不
        能让右侧控件消失。

        窗口默认 820 宽，顶栏里除状态栏外的自然合计远小于它，正常情况下
        这里算出来的值不小于 90，等于不生效；它兜的是用户把窗口拖到比内容
        还窄（Windows 贴边分屏、跨不同 DPI 的显示器拖动，都能绕过 minsize），
        以及以后往顶栏加控件这几种情况。
        """
        top = getattr(self, "_top_bar", None)
        lbl = getattr(self, "_status_lbl", None)
        if top is None or lbl is None:
            return
        try:
            need = 0
            for k in top.winfo_children():
                if k is lbl:
                    continue
                _info = k.pack_info() or {}
                _px = _info.get("padx") or 0
                # pack_info 的 padx 可能是 int，也可能是 (左, 右) 元组——
                # 直接 int() 会抛 TypeError，被下面的宽泛 except 吞掉后
                # 整段兜底静默失效（踩过一次）
                if isinstance(_px, (tuple, list)):
                    _px = sum(int(v or 0) for v in _px)
                # padx 按左右两侧都算：宁可少给状态栏几个字，也不能再把右侧
                # 控件挤下去
                need += k.winfo_reqwidth() + 2 * int(_px)
            # 状态栏自己的左右内边距也要算：它 pack 时带 padx=10，两侧共
            # 20px。漏算的话窗口窄一点时右侧控件会被挤掉几个像素。
            _own = lbl.pack_info() or {}
            _opx = _own.get("padx") or 0
            if isinstance(_opx, (tuple, list)):
                _opx = sum(int(v or 0) for v in _opx)
            need += 2 * int(_opx)
            # withdraw 状态下 winfo_width 恒为 1，budget 会是负数，直接返回
            budget = top.winfo_width() - need - 16
            if budget < 40:
                return
            try:
                _cw = tkfont.nametofont("TkDefaultFont").measure("0")
            except Exception:  # noqa: BLE001  取不到命名字体就退回经验值
                _cw = 7
            _cw = max(1.0, float(_cw))
            want = int(budget / _cw)
            cur = int(lbl.cget("width") or 0)
            # 只往窄处改：窗口够宽时保持 90 这个起步值，不无故放大
            if 24 <= want < cur:
                lbl.configure(width=want)
        except Exception:  # noqa: BLE001  顶栏排版不该拖垮主程序
            pass

    def _show_tab(self, key):
        """切到指定分组：显示目标 Frame、隐藏其余，并高亮当前按钮。"""
        if key == self._tab_active:
            return
        for k, (_btn, frame) in self._tab_btns.items():
            if k == key:
                frame.pack(fill="both", expand=True)
            else:
                frame.pack_forget()
        # 用 state 区分当前组：ttk 没有「按下」态，disabled 视觉上够明显
        for k, (btn, _frame) in self._tab_btns.items():
            try:
                btn.state(["disabled"] if k == key else ["!disabled"])
            except Exception:  # noqa: BLE001
                pass
        self._tab_active = key
        self._on_body_configure()

    # ---------- 滚动支持 ----------
    def _on_body_configure(self, event=None):
        """内容尺寸变化时同步滚动区域（决定滑块可拖动范围）。"""
        try:
            self._canvas.configure(scrollregion=self._canvas.bbox("all"))
        except Exception:  # noqa: BLE001
            pass

    def _on_canvas_configure(self, event):
        """内容宽度跟随画布宽度，避免出现横向滚动。"""
        try:
            self._canvas.itemconfigure(self._body_win, width=event.width)
        except Exception:  # noqa: BLE001
            pass
        self._on_body_configure()

    def _bind_mousewheel(self):
        """绑定滚轮：macOS/Windows 用 <MouseWheel>，X11 另有 Button-4/5。"""
        self.root.bind_all("<MouseWheel>", self._on_mousewheel, add="+")
        self.root.bind_all("<Button-4>", self._on_mousewheel_button, add="+")
        self.root.bind_all("<Button-5>", self._on_mousewheel_button, add="+")

    def _pointer_in_scroll_area(self, event):
        """指针是否落在滚动区域内；自带滚动的控件交还给它们自己处理。"""
        try:
            w = self.root.winfo_containing(event.x_root, event.y_root)
        except Exception:  # noqa: BLE001
            return False
        if w is None:
            return False
        if isinstance(w, (tk.Listbox, tk.Text, ttk.Treeview)):
            return False
        while w is not None:
            if w == self._scroll_area:
                return True
            w = getattr(w, "master", None)
        return False

    def _on_mousewheel(self, event):
        if not self._pointer_in_scroll_area(event):
            return
        delta = getattr(event, "delta", 0) or 0
        if not delta:
            return
        if abs(delta) >= 120:  # Windows / X11：一格 120
            units = int(-delta / 120) or (-1 if delta > 0 else 1)
        else:                  # macOS：量级很小，按方向滚一格
            units = -1 if delta > 0 else 1
        self._canvas.yview_scroll(units, "units")
        return "break"

    def _on_mousewheel_button(self, event):
        if not self._pointer_in_scroll_area(event):
            return
        self._canvas.yview_scroll(-1 if event.num == 4 else 1, "units")
        return "break"

    def _build_wallpaper(self, parent):
        f = ttk.LabelFrame(parent, text="壁纸")
        f.pack(fill="x", padx=6, pady=3)

        mode = ttk.Frame(f)
        mode.pack(fill="x", pady=4)
        ttk.Radiobutton(mode, text="每屏不同", variable=self.mode_var, value="per",
                        command=self._on_mode).pack(side="left")
        ttk.Radiobutton(mode, text="统一单图(所有屏)", variable=self.mode_var, value="single",
                        command=self._on_mode).pack(side="left")

        # 显示器布局可视化：直观看到哪块屏在左/右/上/下（几何数据已由 monitors_mac 提供）
        self.layout_canvas = tk.Canvas(f, height=272, bg="#fafafa",
                                       relief="sunken", borderwidth=1)
        self.layout_canvas.pack(fill="x", padx=6, pady=(2, 6))

        self.mon_frame = ttk.Frame(f)
        self.single_frame = ttk.Frame(f)
        ttk.Button(self.single_frame, text="选择图片",
                   command=lambda: self._pick(self.single_var)).pack(side="left")
        ttk.Entry(self.single_frame, textvariable=self.single_var, width=45).pack(
            side="left", padx=4, fill="x", expand=True)
        self._on_mode()

        fit = ttk.Frame(f)
        fit.pack(fill="x", pady=4)
        ttk.Label(fit, text="填充方式:").pack(side="left")
        ttk.Combobox(fit, textvariable=self.fit_var, values=list(b.POSITION.keys()),
                     width=10, state="readonly").pack(side="left", padx=4)
        ttk.Button(f, text="应用壁纸", command=self.apply_wallpaper).pack(anchor="e", pady=4)

        # ---- 壁纸幻灯片：按间隔自动轮换一组图片（纯标准库，主线程定时器驱动）----
        # 幻灯片功能并入下方「壁纸轮换（幻灯片）」卡：同屏两张重复的轮换卡
        # 曾让用户找不到入口；托盘/启动恢复仍走 slideshow 模块。

    def _on_mode(self):
        if self.mode_var.get() == "per":
            self.mon_frame.pack(fill="x", pady=4)
            self.single_frame.pack_forget()
        else:
            self.mon_frame.pack_forget()
            self.single_frame.pack(fill="x", pady=4)

    def _pick(self, var):
        p = filedialog.askopenfilename(
            title="选择图片", filetypes=[("图片", "*.jpg;*.jpeg;*.png;*.bmp")]
        )
        if p:
            var.set(p)

    def _monitor_display_name(self, m):
        """显示器展示名：优先别名，否则回退系统名。"""
        return self.aliases.get(m.device_path) or m.device_name

    def _tooltip(self, widget, text):
        """给控件加悬停提示（tk 无内置 tooltip，用 Toplevel 实现）。

        悬停 ~0.5s 后在控件下方弹出淡黄色说明气泡，移开即消失。

        text 也可以传**可调用对象**：每次弹出时现取一次值。状态栏这类
        「内容会变、宽度又被限死」的控件需要它——限宽后正文看不全，气泡里
        必须能给出**当前**那一条，而不是建控件那一刻的旧文案。
        """
        tip = {"win": None, "job": None}

        def _show(_e=None):
            if tip["win"] is not None:
                return
            value = text() if callable(text) else text
            if not value:
                # 空内容不弹泡：状态栏空闲时悬停弹一个空框，比不弹更烦。
                # 必须在建 Toplevel **之前**返回——否则会留下一个空壳气泡
                # 挂在控件底下（winfo_children() 里看得见）。
                return
            w = tk.Toplevel(widget)
            tip["win"] = w
            w.wm_overrideredirect(True)
            x = widget.winfo_rootx()
            y = widget.winfo_rooty() + widget.winfo_height() + 4
            w.wm_geometry(f"+{x}+{y}")
            lbl = tk.Label(
                w, text=value, justify="left", background="#ffffe0",
                foreground="#333333", relief="solid", borderwidth=1,
                font=("Arial", 11), padx=8, pady=5, wraplength=360,
            )
            lbl.pack()

        def _hide(_e=None):
            if tip["job"] is not None:
                try:
                    widget.after_cancel(tip["job"])
                except Exception:  # noqa: BLE001
                    pass
                tip["job"] = None
            if tip["win"] is not None:
                try:
                    tip["win"].destroy()
                except Exception:  # noqa: BLE001
                    pass
                tip["win"] = None

        def _schedule(_e=None):
            _hide()
            tip["job"] = widget.after(500, _show)

        widget.bind("<Enter>", _schedule)
        widget.bind("<Leave>", _hide)
        widget.bind("<ButtonPress>", _hide)

    def _tip(self, widget, text):
        """_tooltip 的简短别名，返回传入的 widget 便于链式调用。"""
        self._tooltip(widget, text)
        return widget

    def _on_alias_change(self, device_path, var):
        """显示器别名变更：更新内存与 settings.json，并刷新相关展示。"""
        val = (var.get() or "").strip()
        if val:
            self.aliases[device_path] = val
        else:
            self.aliases.pop(device_path, None)
        s = settings.load()
        s["monitor_aliases"] = self.aliases
        settings.save(s)
        try:
            self._refresh_monitor_choices()
            self._draw_layout()
        except Exception:  # noqa: BLE001
            pass

    def _undo_move(self):
        """撤销上一次窗口移动（F7）；快捷键由工作线程回调，UI 更新切回主线程。"""
        try:
            hwnd = b.undo_last_move()
        except Exception as e:  # noqa: BLE001
            self.root.after(0, lambda: messagebox.showerror("错误", f"撤销失败:\n{e}"))
            return
        if hwnd is None:
            self.root.after(0, lambda: self.status_var.set("没有可撤销的窗口移动"))
        else:
            self.root.after(0, lambda: self.status_var.set("已撤销上一次窗口移动"))
            self.root.after(0, self._keep_front)

    def _back_to_arranged(self):
        """把目标窗口送回上次被程序摆好的位置（第二层撤销 / snap back）。"""
        if getattr(b, "return_to_last_arranged", None) is None:
            self.status_var.set("当前平台暂不支持回到上次摆放位")
            return
        hwnd = self._current_target_hwnd()
        if not hwnd:
            self.status_var.set("请先在「目标窗口」选择一个窗口")
            return
        try:
            ok = b.return_to_last_arranged(hwnd)
        except Exception as e:  # noqa: BLE001
            self.status_var.set(f"回到上次摆放位失败：{e}")
            return
        if ok:
            self.status_var.set("已回到上次摆放位")
        else:
            self.status_var.set("该窗口没有被程序摆放过，没有可回的位置")

    def _release_window(self):
        """释放程序对目标窗口的位置记忆，不再把它自动拉回。"""
        target_map = getattr(self, "_target_map", None) or {}
        label = self.target_var.get()
        hwnd = target_map.get(label)
        if not hwnd:
            try:
                hwnd = b.get_foreground_window(False)
            except Exception:  # noqa: BLE001
                hwnd = None
        if not hwnd:
            self.root.after(0, lambda: self.status_var.set("没有可释放的目标窗口"))
            return
        if getattr(b, "release_window", None) is None:
            self.root.after(0, lambda: self.status_var.set("当前平台暂不支持释放窗口"))
            return
        try:
            ok = b.release_window(hwnd)
        except Exception as e:  # noqa: BLE001
            self.root.after(0, lambda: self.status_var.set(f"释放窗口失败：{e}"))
            return
        msg = "已释放窗口记忆，不会再自动把它拉回" if ok else "该窗口未被程序记录位置"
        self.root.after(0, lambda m=msg: self.status_var.set(m))

    def _current_target_hwnd(self):
        """当前界面选中的目标窗口 hwnd；「自动」时返回 None。"""
        target_map = getattr(self, "_target_map", None) or {}
        label = self.target_var.get()
        return target_map.get(label) if label else None

    def _back_to_active_arranged(self):
        """快捷键版「回到摆放位」：作用于当前活动窗口（不依赖界面选择）。"""
        if getattr(b, "return_to_last_arranged", None) is None:
            return
        try:
            hwnd = b.get_foreground_window(False)
        except Exception:  # noqa: BLE001
            hwnd = None
        if not hwnd:
            self.root.after(0, lambda: self.status_var.set("没有可回摆放位的活动窗口"))
            return
        try:
            ok = b.return_to_last_arranged(hwnd)
        except Exception:  # noqa: BLE001
            ok = False
        msg = "已回到上次摆放位" if ok else "该窗口没有被程序摆放过"
        self.root.after(0, lambda m=msg: self.status_var.set(m))

    def _stash_active_shortcut(self):
        """快捷键版暂存：作用于当前活动窗口。"""
        if getattr(b, "stash_active", None) is None:
            return
        try:
            ok = b.stash_active(use_pinned=False)
        except Exception:  # noqa: BLE001
            ok = False
        msg = ("已暂存到屏幕顶边（⌘⌥+D 取回）" if ok
               else "暂存失败：没有可操作的活动窗口")
        self.root.after(0, lambda m=msg: self.status_var.set(m))

    def _unstash_active_shortcut(self):
        """快捷键版取回：取回最早暂存的窗口。"""
        if getattr(b, "unstash_first", None) is None:
            return
        try:
            hwnd, ok = b.unstash_first()
        except Exception:  # noqa: BLE001
            ok, hwnd = False, None
        if ok:
            msg = "已取回最早暂存的窗口，位置尺寸原样恢复"
        elif hwnd is None:
            msg = "暂存列表是空的（或最早的窗口已关闭）"
        else:
            msg = "取回失败：窗口可能已关闭"
        self.root.after(0, lambda m=msg: self.status_var.set(m))

    def _stash_action(self):
        """暂存目标窗口到屏幕顶边。"""
        if getattr(b, "stash_active", None) is None:
            self.status_var.set("当前平台暂不支持暂存窗口")
            return
        try:
            ok = b.stash_active(use_pinned=True)
        except Exception as e:  # noqa: BLE001
            self.status_var.set(f"暂存失败：{e}")
            return
        if ok:
            self.status_var.set("已暂存到屏幕顶边（「取回」可还原，快捷键 ⌘⌥+D）")
        else:
            self.status_var.set("暂存失败：请先在「目标窗口」选择一个窗口")

    def _unstash_action(self):
        """取回最早暂存的窗口。"""
        if getattr(b, "unstash_first", None) is None:
            self.status_var.set("当前平台暂不支持取回窗口")
            return
        try:
            hwnd, ok = b.unstash_first()
        except Exception as e:  # noqa: BLE001
            self.status_var.set(f"取回失败：{e}")
            return
        if ok:
            self.status_var.set("已取回最早暂存的窗口，位置尺寸原样恢复")
        elif hwnd is None:
            self.status_var.set("暂存列表是空的（或最早的窗口已关闭）")
        else:
            self.status_var.set("取回失败：窗口可能已关闭")

    def _snap_btn(self, zone):
        """吸附按钮的统一入口：摆完后在状态栏如实报告钳制情况。

        App 的最小/固定尺寸会吃掉一部分吸附请求（真机 UU远程固定 921x680、
        CrossPaste 固定 600x700），windows 层已把该贴的边重新钉到边界上，
        这里把实测几何与目标格子的差值报给用户，避免「点了没反应」的错觉。
        """
        def run():
            try:
                b.snap_active(zone, activate=False)
                self._report_snap_status(zone)
            finally:
                self._keep_front()
        return run

    def _quad_hwnd_name(self, hwnd):
        """把后端报上来的窗口标识转成给人看的名字。

        macOS 侧的标识是「应用::窗口」复合串，Windows 侧是整数句柄。
        以前各处直接 split("::")，在 Windows 上会 AttributeError：吸附/
        四宫格的状态栏明细、布局还原的标题匹配整条链路静默死掉——Tk 把
        traceback 吞在 --noconsole 里，界面像「点了没反应」。这里按类型
        分流，优先后端自己的窗口标签函数（进程名优先），取不到再退回
        字符串形式。
        """
        if hwnd is None:
            return ""
        if isinstance(hwnd, int):
            try:
                fn = getattr(self._quad_backend_mod(),
                             "_quad_window_label", None)
                if fn is not None:
                    name = fn(hwnd)
                    if name:
                        return name
            except Exception:  # noqa: BLE001  只是取个名字，取不到就退化
                pass
            return str(hwnd)
        return str(hwnd).split("::")[0] or "窗口"

    def _report_snap_status(self, zone):
        report = getattr(b, "last_snap_report", None) or []
        if not report:
            return
        hwnd, want, got = report[-1]
        app = self._quad_hwnd_name(hwnd) or "窗口"
        label = _SNAP_ZONE_LABELS.get(zone, zone)
        if got is None:
            self.status_var.set(f"吸附「{app}」到{label}失败：读不到窗口几何")
            return
        gx, gy, gw, gh = got
        tx, ty, tw, th = want
        dev = max(abs(g - t) for g, t in zip((gx, gy, gw, gh), (tx, ty, tw, th)))
        if dev <= 2:
            # 与 set_window_rect 的收敛容差一致：2px 内视为完全贴合，
            # 不用「被钳制」的文案吓用户
            self.status_var.set(f"已吸附「{app}」到{label}，与目标一致")
            return
        self.status_var.set(
            f"已吸附「{app}」到{label}：该贴的边已贴住；"
            f"应用把尺寸钳制为 {gw}×{gh}（与目标差 {dev}px）")

    def _build_window_tools(self, parent):
        """窗口工具区。

        本函数只负责搭出容器，具体控件由下面各个子方法构建，
        每个子方法对应界面上一块独立的区域：

        - _build_target_picker     目标窗口选择器 + 三行吸附/记忆按钮。
        - _build_gap_and_adjacent  窗口间距与「联动相邻」两个设置项。
        - _build_move_to_monitor   「移到该屏」：直接选目标屏跳过去。
        - _build_two_side          并排左右：目标屏 + 左右两个窗口。
        - _build_three_stack       竖排上中下：目标屏 + 上/中/下三个窗口。
        - _build_four_quad         四宫格 2×2：四个方位下拉 + 点格网格 + 容量预检。
        - _build_spread_monitors   跨屏铺满：若干窗口分别铺满各自勾选的屏。
        - _build_virtual_grid      虚拟网格：把勾选的多块屏当成一块大桌面切 m×n 格子。
        """
        f = ttk.LabelFrame(parent, text="窗口工具")
        f.pack(fill="x", padx=6, pady=3)
        self._build_target_picker(f)
        self._build_gap_and_adjacent(f)
        self._build_move_to_monitor(f)
        self._build_two_side(f)
        self._build_three_stack(f)
        self._build_four_quad(f)
        self._build_spread_monitors(f)
        self._build_virtual_grid(f)

    def _build_target_picker(self, f):
        """目标窗口选择器 + 三行吸附/记忆按钮。"""
        # 目标窗口显式选择：自动判断（"最前面的非本程序窗口"）常猜错，
        # 例如停在 IDE 聊天窗口时点按钮会把 IDE 分屏，故改为可手动指定。
        sel = ttk.Frame(f)
        sel.pack(fill="x", padx=6, pady=(6, 2))
        ttk.Label(sel, text="目标窗口:").pack(side="left")
        self.target_var = tk.StringVar(value=AUTO_TARGET)
        self.target_cb = ttk.Combobox(sel, textvariable=self.target_var,
                                      state="readonly", width=34)
        self.target_cb.pack(side="left", fill="x", expand=True, padx=4)
        self.target_cb.bind("<<ComboboxSelected>>", self._on_target_selected)
        self._tooltip(
            self.target_cb,
            "选择要操作的窗口。「自动」取上次活动窗口；同名窗口（如多个 UU远程）"
            "按 #序号 区分，可分别选中。下面所有移动/分屏按钮都作用在这里选中的窗口上。")
        rf_btn = ttk.Button(sel, text="刷新列表", command=self._refresh_targets)
        rf_btn.pack(side="left")
        self._tooltip(rf_btn, "重新枚举当前所有可选窗口（新开/关闭窗口后点这里）")
        topmost_cb = ttk.Checkbutton(sel, text="常驻置顶", variable=self.topmost,
                                     command=self._apply_topmost)
        topmost_cb.pack(side="left", padx=(8, 0))
        self._tooltip(
            topmost_cb,
            "勾选后本管理器窗口始终浮在最前，操作别的窗口时不会被盖住。")

        # activate=False：只移动窗口、不激活它，管理器才不会被挤到后面
        btns = [
            ("移到上一屏", lambda: b.move_active_to_next_monitor(-1, activate=False),
             "把目标窗口按相对位置移到上一块显示器"),
            ("移到下一屏", lambda: b.move_active_to_next_monitor(1, activate=False),
             "把目标窗口按相对位置移到下一块显示器"),
            ("拉到本屏", lambda: b.pull_window_to_cursor_monitor(activate=False),
             "把其他屏幕的目标窗口直接拉到当前鼠标所在的显示器（居中且避开Dock）"),
            ("左半", self._snap_btn("left"),
             "目标窗口贴到当前屏幕的左半屏"),
            ("右半", self._snap_btn("right"),
             "目标窗口贴到当前屏幕的右半屏"),
            ("上半", self._snap_btn("top"),
             "目标窗口贴到当前屏幕的上半屏"),
            ("下半", self._snap_btn("bottom"),
             "目标窗口贴到当前屏幕的下半屏"),
            ("最大化", self._snap_btn("maximize"),
             "目标窗口铺满当前屏幕的工作区"),
            ("居中", self._snap_btn("center"),
             "目标窗口在当前屏幕居中，尺寸不变"),
            ("左1/3", self._snap_btn("left-third"),
             "目标窗口占当前屏幕左三分之一"),
            ("中1/3", self._snap_btn("middle-third"),
             "目标窗口占当前屏幕中间三分之一"),
            ("右1/3", self._snap_btn("right-third"),
             "目标窗口占当前屏幕右三分之一"),
            ("左上", self._snap_btn("quad-tl"),
             "目标窗口占当前屏幕左上角四分之一"),
            ("右上", self._snap_btn("quad-tr"),
             "目标窗口占当前屏幕右上角四分之一"),
            ("左下", self._snap_btn("quad-bl"),
             "目标窗口占当前屏幕左下角四分之一"),
            ("右下", self._snap_btn("quad-br"),
             "目标窗口占当前屏幕右下角四分之一"),
        ]
        # 窗口置顶切换（当前仅 Windows 提供实现，其它平台自动隐藏入口）
        if getattr(b, "toggle_topmost", None) is not None:
            btns.append(("置顶切换", lambda: self._toggle_topmost_action(),
                         "切换目标窗口是否置顶显示"))
        # 三行紧凑分组：第一行是移动/半屏，第二行是三分之一/四角，
        # 第三行是记忆与尺寸工具。两行会让末尾按钮被 Tk packer 静默挤掉。
        snap_rows = []
        for _ in range(3):
            r = ttk.Frame(f)
            r.pack(fill="x", pady=1)
            snap_rows.append(r)
        for text, cmd, tip in btns[:8]:
            btn = ttk.Button(snap_rows[0], text=text,
                             command=self._keep_front_after(cmd))
            btn.pack(side="left", padx=1)
            self._tooltip(btn, tip)
        for text, cmd, tip in btns[8:16]:
            btn = ttk.Button(snap_rows[1], text=text,
                             command=self._keep_front_after(cmd))
            btn.pack(side="left", padx=1)
            self._tooltip(btn, tip)
        for text, cmd, tip in btns[16:]:
            btn = ttk.Button(snap_rows[2], text=text,
                             command=self._keep_front_after(cmd))
            btn.pack(side="left", padx=1)
            self._tooltip(btn, tip)
        undo_btn = ttk.Button(snap_rows[2], text="撤销移动",
                              command=self._undo_move)
        undo_btn.pack(side="left", padx=(4, 1))
        self._tooltip(undo_btn, "回退上一次窗口的移动/缩放（快捷键 F7）")
        back_btn = ttk.Button(snap_rows[2], text="回摆放位",
                              command=self._back_to_arranged)
        back_btn.pack(side="left", padx=(4, 1))
        self._tooltip(back_btn,
                      "把目标窗口送回上次被本程序摆好的位置"
                      "（窗口被拖乱后一键归位）")
        release_btn = ttk.Button(snap_rows[2], text="释放窗口",
                                 command=self._release_window)
        release_btn.pack(side="left", padx=(4, 1))
        self._tooltip(release_btn,
                      "清除程序对该窗口的位置记忆，以后不会自动把它拉回"
                      "（窗口拖不动或排完后弹回时使用）")
        stash_btn = ttk.Button(snap_rows[2], text="暂存",
                               command=self._stash_action)
        stash_btn.pack(side="left", padx=(4, 1))
        self._tooltip(stash_btn,
                      "把目标窗口收到当前屏幕顶边（只露一小条），"
                      "位置尺寸会记住，之后用「取回」还原（快捷键 ⌘⌥+S）")
        unstash_btn = ttk.Button(snap_rows[2], text="取回",
                                 command=self._unstash_action)
        unstash_btn.pack(side="left", padx=1)
        self._tooltip(unstash_btn,
                      "取回最早暂存的窗口到它原来的位置（快捷键 ⌘⌥+D）")
        probe_btn = ttk.Button(snap_rows[2], text="测最小尺寸",
                               command=self._probe_min_sizes)
        probe_btn.pack(side="left", padx=(4, 1))
        self._tooltip(
            probe_btn,
            "把下面点名过的窗口逐个缩到最小再读回，然后放回原位置——"
            "这样并排/竖排/网格的容量提示第一次就有依据。"
            "每个窗口约 0.6~1.2 秒，会看到窗口短暂缩小。")
        # 窗口间距：吸附/排列时窗口之间、窗口与屏幕边之间留出缝隙。
        # 借鉴 Rectangle Pro 的 GapCalculation：间距一是让四格清清楚楚分开，

    def _build_gap_and_adjacent(self, f):
        """窗口间距与「联动相邻」两个设置项。"""
        gap_row = ttk.Frame(f)
        gap_row.pack(fill="x", padx=6, pady=(0, 0))
        ttk.Label(gap_row, text="间距:").pack(side="left")
        self.window_gap_var = tk.IntVar(
            value=int(settings.load().get("window_gap", 0) or 0))
        gap_spin = ttk.Spinbox(gap_row, from_=0, to=60, width=4,
                               textvariable=self.window_gap_var,
                               command=self._on_gap_change)
        gap_spin.pack(side="left", padx=(4, 2))
        gap_spin.bind("<FocusOut>", lambda _e: self._on_gap_change())
        gap_spin.bind("<Return>", lambda _e: self._on_gap_change())
        self._tooltip(gap_spin,
                      "窗口之间的可见缝隙（像素）。0 = 不留缝，与以前一致。"
                      "每个窗口在相应方向让出一半，两边凑成一个完整缝隙。")
        self.gap_edges_var = tk.BooleanVar(
            value=bool(settings.load().get("gap_screen_edges", False)))
        gap_edges_cb = ttk.Checkbutton(
            gap_row, text="屏幕边也留", variable=self.gap_edges_var,
            command=self._on_gap_change)
        gap_edges_cb.pack(side="left", padx=(4, 0))
        self._tooltip(gap_edges_cb,
                      "勾选后窗口与屏幕四边之间也留出间距；不勾则四格仍贴住屏幕边，"
                      "只在窗口之间留缝。")
        # 相邻窗口联动（复刻 Rectangle Pro 的 adjustAdjacentWindows）：
        # 吸附时若窗口左/上缘移动，相邻窗口自动让位，不会互相压盖。
        self.adjacent_var = tk.BooleanVar(
            value=bool(settings.load().get("adjacent_resize", False)))
        adj_cb = ttk.Checkbutton(gap_row, text="联动相邻",
                                 variable=self.adjacent_var,
                                 command=self._on_adjacent_change)
        adj_cb.pack(side="left", padx=(8, 0))
        self._tooltip(adj_cb,
                      "吸附时若窗口左/上缘移动，真正相邻的窗口自动让位"
                      "（不会互相压盖，也不留缝）。默认关闭。")

        # 移到指定屏：只有"上一屏/下一屏"时，三屏以上要连点好几次才能到位，

    def _build_move_to_monitor(self, f):
        """「移到该屏」：直接选目标屏跳过去。"""
        mon_row = ttk.Frame(f)
        mon_row.pack(fill="x", padx=6, pady=(1, 0))
        ttk.Label(mon_row, text="指定屏:").pack(side="left")
        self.move_mon_var = tk.StringVar(value=AUTO_MON)
        self.move_mon_cb = ttk.Combobox(mon_row, textvariable=self.move_mon_var,
                                        state="readonly", width=13)
        self.move_mon_cb.pack(side="left", padx=(4, 2))
        self._tooltip(
            self.move_mon_cb,
            "选择目标显示器。「自动」按窗口当前所在屏；要跨屏一次跳到位时，"
            "在这里选定具体某块屏，再点右侧「移到该屏」。")
        mv_btn = ttk.Button(mon_row, text="移到该屏",
                            command=self._keep_front_after(
                                self._move_to_selected_monitor))
        mv_btn.pack(side="left")
        self._tooltip(mv_btn, "把目标窗口一次移动到左侧下拉框选中的显示器")

    def _build_two_side(self, f):
        """并排左右：目标屏 + 左右两个窗口。"""
        sbs = ttk.Frame(f)
        sbs.pack(fill="x", padx=6, pady=(0, 0))
        ttk.Label(sbs, text="并排:").pack(side="left")
        self.sbs_mon_var = tk.StringVar(value=AUTO_MON)
        # 下拉宽度按 120 DPI 下的实际像素收窄：原先并排/竖排整行会超出窗口，
        # 最右侧按钮被横向截断（画布只做纵向滚动，横向溢出无法补救）。
        self.sbs_mon_cb = ttk.Combobox(sbs, textvariable=self.sbs_mon_var,
                                       state="readonly", width=13)
        self.sbs_mon_cb.pack(side="left", padx=(4, 2))
        self._tooltip(self.sbs_mon_cb, "并排到哪块屏。「自动」按左窗口当前所在屏。")
        self.sbs_left_var = tk.StringVar(value=AUTO_TARGET)
        self.sbs_right_var = tk.StringVar(value=AUTO_TARGET)
        ttk.Label(sbs, text="左").pack(side="left", padx=(8, 2))
        self.sbs_left_cb = ttk.Combobox(sbs, textvariable=self.sbs_left_var,
                                        state="readonly", width=11)
        self.sbs_left_cb.pack(side="left")
        self._tooltip(self.sbs_left_cb, "并排的左窗口。竖屏时改作上半屏。")
        ttk.Label(sbs, text="右").pack(side="left", padx=(8, 2))
        self.sbs_right_cb = ttk.Combobox(sbs, textvariable=self.sbs_right_var,
                                         state="readonly", width=11)
        self.sbs_right_cb.pack(side="left")
        self._tooltip(self.sbs_right_cb, "并排的右窗口。竖屏时改作下半屏。")
        sbs_btn = ttk.Button(sbs, text="并排左右",
                             command=self._snap_two_side_by_side)
        sbs_btn.pack(side="left", padx=(10, 0))
        self._tooltip(
            sbs_btn,
            "把「左」「右」两个窗口并排到同一屏。竖屏上自动改成上/下各半屏堆叠。"
            "留「自动」时取最前面的两个窗口。")

    def _build_three_stack(self, f):
        """竖排上中下：目标屏 + 上/中/下三个窗口。"""
        stack = ttk.Frame(f)
        stack.pack(fill="x", padx=6, pady=(0, 0))
        ttk.Label(stack, text="竖排:").pack(side="left")
        self.stack_mon_var = tk.StringVar(value=AUTO_MON)
        self.stack_mon_cb = ttk.Combobox(stack, textvariable=self.stack_mon_var,
                                         state="readonly", width=7)
        self.stack_mon_cb.pack(side="left", padx=(4, 2))
        self._tooltip(self.stack_mon_cb, "竖排到哪块屏。「自动」按上窗口当前所在屏。")
        self.stack_top_var = tk.StringVar(value=AUTO_TARGET)
        self.stack_mid_var = tk.StringVar(value=AUTO_TARGET)
        self.stack_bot_var = tk.StringVar(value=AUTO_TARGET)
        ttk.Label(stack, text="上").pack(side="left", padx=(8, 2))
        self.stack_top_cb = ttk.Combobox(stack, textvariable=self.stack_top_var,
                                         state="readonly", width=11)
        self.stack_top_cb.pack(side="left")
        self._tooltip(self.stack_top_cb, "竖排最上面的窗口。同名窗口按 #序号 选。")
        ttk.Label(stack, text="中").pack(side="left", padx=(6, 2))
        self.stack_mid_cb = ttk.Combobox(stack, textvariable=self.stack_mid_var,
                                         state="readonly", width=11)
        self.stack_mid_cb.pack(side="left")
        self._tooltip(self.stack_mid_cb, "竖排中间的窗口。同名窗口按 #序号 选。")
        ttk.Label(stack, text="下").pack(side="left", padx=(6, 2))
        self.stack_bot_cb = ttk.Combobox(stack, textvariable=self.stack_bot_var,
                                         state="readonly", width=11)
        self.stack_bot_cb.pack(side="left")
        self._tooltip(self.stack_bot_cb, "竖排最下面的窗口。同名窗口按 #序号 选。")
        stack_btn = ttk.Button(stack, text="竖排上中下",
                               command=self._snap_three_stack)
        stack_btn.pack(side="left", padx=(10, 0))
        self._tooltip(
            stack_btn,
            "把「上」「中」「下」三个窗口竖向堆叠到同一屏，各占三分之一。"
            "同名窗口（如多个 UU远程）请在下拉框按 #序号 选不同窗口。")

        # 四宫格 2×2：四个窗口一次排满一屏（左上/右上/左下/右下）。
        # 分两行排：第 1 行 = 四个方位下拉 + 排列按钮 + 智能开关；
        # 第 2 行 = 目标屏下拉 + 2×2 点格网格 + 操作提示。
        #
        # 原先四个下拉被塞进一个硬写 390px 宽的容器里（为了省行宽），而 Tk
        # 的 packer 在容器装不下时**不会映射**后面的子控件——真机实测只有前
        # 三个下拉可见可点，右下角那个 x=0 w=1 根本没被映射，用户永远选不到
        # 第四个窗口；第 4 格于是由程序随便补一个「最靠前的未占用窗口」，
        # 这正是「4 格模式只能选三个窗口」且「智能 / 非智能都不准」的主因。

    def _build_four_quad(self, f):
        """四宫格 2×2：四个方位下拉 + 点格网格 + 容量预检。"""
        quad = ttk.Frame(f)
        quad.pack(fill="x", padx=6, pady=(0, 0))

        quad_row = ttk.Frame(quad)
        quad_row.pack(fill="x")
        ttk.Label(quad_row, text="四格:").pack(side="left")
        self.quad_tl_var = tk.StringVar(value=AUTO_TARGET)
        self.quad_tr_var = tk.StringVar(value=AUTO_TARGET)
        self.quad_bl_var = tk.StringVar(value=AUTO_TARGET)
        self.quad_br_var = tk.StringVar(value=AUTO_TARGET)
        self.quad_smart_var = tk.BooleanVar(value=False)
        # 四个下拉不重复写「左上/右上/左下/右下」文字标签：下方 2×2 网格本身
        # 就是方位图，格子与下拉按 TL/TR/BL/BR 同序对应（tooltip 里说明）。
        for key, var, pos in (
            ("tl", self.quad_tl_var, "左上"),
            ("tr", self.quad_tr_var, "右上"),
            ("bl", self.quad_bl_var, "左下"),
            ("br", self.quad_br_var, "右下"),
        ):
            cb = ttk.Combobox(quad_row, textvariable=var, state="readonly",
                              width=11)
            cb.pack(side="left", padx=(4, 0))
            self._tooltip(cb, f"四宫格{pos}角的窗口。自动 = 取最前面的未占用窗口。")
            setattr(self, "quad_%s_cb" % key, cb)
            # 选完下拉必须重画网格：只更新容量文字的话，预览还停在旧选择
            # 上——用户看到的就是「选了没反应」
            cb.bind("<<ComboboxSelected>>",
                    lambda e: (self._update_quad_capacity(),
                               self._refresh_quad_grid()))
        quad_btn = ttk.Button(quad_row, text="2×2 排列",
                              command=self._snap_four_quad)
        quad_btn.pack(side="left", padx=(6, 0))
        self._tooltip(
            quad_btn,
            "把四个窗口按 2×2 四宫格排到同一屏（即上下左右四分屏）。"
            "留「自动」时取最前面的四个窗口。")
        # 智能分配：用户只管选哪四个窗口，谁去哪个角、用什么比例由程序算。
        # 判据是各窗口的宽高比——把窗口放进宽高比最接近的格子，反之会被
        # App 的最小尺寸钳制（真机 ChatGPT 请求高 448 实测 600）。
        smart_cb = ttk.Checkbutton(
            quad_row, text="智能", variable=self.quad_smart_var,
            command=self._on_quad_smart_toggle)
        smart_cb.pack(side="left", padx=(6, 0))
        self._tooltip(
            smart_cb,
            "勾选后不用管四个下拉的顺序：程序按每个窗口的宽高比，"
            "决定谁去哪个角、左右上下怎么切，让每格都贴合窗口。"
            "下拉此时只表示「参与排列的四个窗口」。")

        # 第 2 行：目标屏 + 四宫格可视化。
        quad_row2 = ttk.Frame(quad)
        quad_row2.pack(fill="x", pady=(1, 0))
        ttk.Label(quad_row2, text="屏:").pack(side="left")
        self.quad_mon_var = tk.StringVar(value=AUTO_MON)
        self.quad_mon_cb = ttk.Combobox(quad_row2,
                                        textvariable=self.quad_mon_var,
                                        state="readonly", width=13)
        self.quad_mon_cb.pack(side="left", padx=(4, 2))
        self.quad_mon_cb.bind("<<ComboboxSelected>>",
                              lambda e: self._update_quad_capacity())
        # 用户手动选过屏就别再被「方向默认」覆盖回去
        for _cb in (self.move_mon_cb, self.sbs_mon_cb, self.stack_mon_cb,
                    self.quad_mon_cb):
            _cb.bind("<<ComboboxSelected>>",
                     lambda e, cb=_cb: self._mark_monitor_pinned(cb))
        self._tooltip(self.quad_mon_cb,
                      "四宫格排到哪块屏。「自动」按左上窗口当前所在屏。")

        # 把「左上/右上/左下/右下」四个下拉对应到一块 2×2 网格，
        # 点格子直接填/清空那一格，不用记住下拉框和方位的对应关系。
        # 两条分割线可拖拽改比例——四等分并不总是合适（左栏放终端想窄一点、
        # 右栏放浏览器想宽一点），拖动时实时重画，比例随「2×2 排列」一起生效。
        self.quad_grid_canvas = tk.Canvas(
            quad_row2, width=self._quad_grid_w, height=self._quad_grid_h,
            bg="#fafafa", relief="sunken", borderwidth=1, highlightthickness=0)
        # 必须 pack：画布只 create_* 而不 pack 就永远不显示，网格、点格、
        # 分割线全都看不见（这正是「新功能没有渲染出来」的原因）。
        self.quad_grid_canvas.pack(side="left", padx=(4, 4))
        # 容量预检：点「2×2 排列」之前就说清这块屏排得下几个。四宫格容量是
        # 硬上限（App 最小窗口尺寸改不了），排完才发现「只动了两个」会被当成
        # 「不准」——事前说清，用户才知道该关谁、换谁。数据用上次排布缓存的
        # 最小尺寸：探测最小尺寸要把窗口缩小再读回，不能挂在预检里做。
        self.quad_cap_var = tk.StringVar(value="")
        cap_lb = ttk.Label(quad_row2, textvariable=self.quad_cap_var,
                           font=("Helvetica", 8), foreground="#777")
        self._tooltip(cap_lb,
                      "这块屏上，当前选择最多能排几个窗口。放不下四个是 App 最小"
                      "窗口尺寸的硬上限，不是排布算错；没探测过最小尺寸的窗口按"
                      " 0 计，容量偏乐观。")
        self._quad_split_x = tk.DoubleVar(value=0.5)
        self._quad_split_y = tk.DoubleVar(value=0.5)
        self._quad_drag = None
        self._quad_cells = {}
        self.quad_grid_canvas.bind("<Button-1>", self._on_quad_grid_press)
        self.quad_grid_canvas.bind("<B1-Motion>", self._on_quad_grid_drag)
        self.quad_grid_canvas.bind("<ButtonRelease-1>", self._on_quad_grid_release)
        for key in self._QUAD_KEYS:
            rid = self.quad_grid_canvas.create_rectangle(
                0, 0, 1, 1, fill="#e9e9e9", outline="#5a5a5a", width=1.2,
                activefill="#d0d0d0")
            self.quad_grid_canvas.tag_bind(
                rid, "<Button-1>",
                lambda e, k=key: self._on_quad_cell_click(k))
            self._quad_cells[key] = rid
        self._quad_labels = {}
        for key in self._QUAD_KEYS:
            self._quad_labels[key] = self.quad_grid_canvas.create_text(
                0, 0, text="空", font=("Helvetica", 7), fill="#333")
            # 空格子宽或高为 0（T 形、堆叠时那一格不存在），矩形点不到；标签
            # 浮在格子原点上方（z 序最高），点击绑在标签上——空角照样能点
            # 一下填入最靠前的未占用窗口，与下拉框等价。
            self.quad_grid_canvas.tag_bind(
                self._quad_labels[key], "<Button-1>",
                lambda e, k=key: self._on_quad_cell_click(k))
        # 分割线一横一竖 + 命中加粗：命中区宽 4px，方便鼠标点中
        self._quad_vline = self.quad_grid_canvas.create_line(
            0, 0, 0, 0, fill="#3b6ea5", width=1)
        self._quad_hline = self.quad_grid_canvas.create_line(
            0, 0, 0, 0, fill="#3b6ea5", width=1)
        self._quad_vhit = self.quad_grid_canvas.create_rectangle(
            0, 0, 0, 0, fill="", outline="")
        self._quad_hhit = self.quad_grid_canvas.create_rectangle(
            0, 0, 0, 0, fill="", outline="")
        self._quad_title_id = self.quad_grid_canvas.create_text(
            self._quad_grid_w // 2, 1, text="",
            font=("Helvetica", 6), fill="#777", anchor="n")
        self.quad_grid_canvas.bind("<Configure>", self._on_quad_grid_resize)
        self._refresh_quad_grid()
        self._tooltip(self.quad_grid_canvas,
                      "点格子 = 把最靠前的未占用窗口放进该方位，"
                      "再点一次 = 清空该方位（与左侧下拉框联动）。"
                      "拖两条分割线可改左右/上下比例，四等分不总是合适"
                      "——比例随「2×2 排列」一起生效。")
        # 原先这里还有一条「点格=填/清空 · 拖分割线=改比例」的常驻说明标签，
        # 占 159px。它纯说明、内容已并进上面的画布 tooltip，去掉后这一行把
        # 宽度让给容量提示——否则「换哪块屏可排满」会被截断读不全。
        # 一键四窗：无视下拉当前选择，直接取最前面四个窗口排 2×2，与
        # ⌘⌥+Q、托盘同项同一动作（force_auto）。放第 2 行末尾而不是挤进
        # 第 1 行：第 1 行实测 720px、窗口可视宽约 765-793px，再加按钮
        # 会被 packer 吞掉不映射——「四格只能选三个」当年正是这么来的。
        quad_auto_btn = ttk.Button(
            quad_row2, text="自动四窗",
            command=lambda: self._snap_four_quad(force_auto=True))
        quad_auto_btn.pack(side="left", padx=(8, 0))
        self._tooltip(
            quad_auto_btn,
            "一键模式：无视下拉选择，直接取前面的四个窗口排 2×2"
            "（等价于快捷键和托盘里的同项）。下拉选了具体窗口时，"
            "「2×2 排列」仍按你的选择排。")
        # 容量文字长度随选择/屏数变化，必须最后 pack 并吃掉剩余空间：pack 按
        # 顺序分配宽度，先 pack 的固定控件（下拉、网格、按钮）一定拿到
        # 自己的宽度，装不下时只截断这段文字。反过来先 pack 它，长出几十像素
        # 就把行尾按钮顶出可视区——「按钮点了没效果」正是这么来的。
        cap_lb.pack(side="left", fill="x", expand=True, padx=(6, 0))

        # 跨屏铺满：若干窗口分别铺满各自勾选的屏（一个窗口一块屏）。
        # 模式、按钮与屏勾选框同排一行：勾选框按屏数动态重建，宽度实测
        # 743px（模式下拉用短文案换来的空间），在窗口 820 时 775px 的可视
        # 宽内、缩到最小尺寸 810 时 765px 也放得下。
        #
        # 注意 _rebuild_spread_checks() 只删自己记下的勾选框控件：早先它
        # 直接 destroy 父 Frame 的**全部**子控件，而「跨屏铺满:」标签、模式
        # 下拉和「铺所选屏」按钮就在同一个 Frame 里——于是每次
        # refresh_monitors() 都把这一行整行删掉，界面上只剩勾选框，这才是

    def _build_spread_monitors(self, f):
        """跨屏铺满：若干窗口分别铺满各自勾选的屏。"""
        spread = ttk.Frame(f)
        spread.pack(fill="x", padx=6, pady=(0, 0))
        ttk.Label(spread, text="跨屏铺满:").pack(side="left")
        self._spread_checks_parent = spread
        self._last_monitors = list(self.monitors)
        # 记住这套勾选框上次是按哪批 device_path 建的：迁移旧勾选时用它配
        # （device_path, value），不再拿 _last_monitors[i] 与 _spread_checks[i]
        # 按下标配对。那两个列表分属两处维护，只要有一处先被外部改掉（热插拔
         # 重排、枚举顺序变化），配出来的就是别的屏的值——横屏继承「竖屏不勾」、
        # 竖屏继承「横屏勾」，窗口就被发到竖屏上压成一条。
        self._spread_check_paths = []
        self.spread_mode_var = tk.StringVar(value=SPREAD_MODE_MAX)
        self.spread_mode_cb = ttk.Combobox(
            spread, textvariable=self.spread_mode_var, state="readonly",
            width=11, values=[SPREAD_MODE_MAX, SPREAD_MODE_FOUR_QUAD, SPREAD_MODE_QUAD])
        self.spread_mode_cb.pack(side="left", padx=(4, 2))
        self._tooltip(self.spread_mode_cb,
                     "铺到每块屏的方式：整屏最大化、每屏4窗(2×2四宫格)，或只占左上四分之一。")
        spread_btn = ttk.Button(spread, text="铺所选屏",
                                command=self._fill_all_monitors)
        spread_btn.pack(side="left", padx=(4, 2))
        self._tooltip(
            spread_btn,
            "把窗口依次铺到勾选的屏，第 1 个窗口去第 1 块勾选的屏、依此类推。"
            "窗口比勾选的屏少时有几屏铺几屏，多出来的屏不动。")

        quad_spread_btn = ttk.Button(spread, text="一屏4窗",
                                     command=self._fill_quad_monitors)
        quad_spread_btn.pack(side="left", padx=(2, 2))
        self._tooltip(quad_spread_btn, "快捷将所选屏幕按 2×2 四宫格排满4个窗口（自动避让竖屏）")

        manual_btn = ttk.Button(spread, text="手动选择",
                                command=self._open_spread_manual_dialog)
        manual_btn.pack(side="left", padx=(2, 0))
        self._tooltip(manual_btn, "手动为各块屏幕挑选指定窗口，并查看竖屏适配提示")
        # 勾选框按当前屏数生成（屏数为 1 时跨屏铺满等价于最大化，故不显示）
        self._rebuild_spread_checks()

        # 虚拟网格：把勾选的多块屏当成一块大桌面，按 m×n 或加权比例切格子，
        # 一个格子一个窗口。与「跨屏铺满」的分工：那个是「屏多窗口少」
        # （一个窗口一块屏），这个是「窗口多、屏要合起来用」。
        #
        # 布局分两行：第 1 行布局下拉 + 自定义行列 Spinbox + 智能勾选 + 按钮；
        # 第 2 行屏勾选框（与跨屏铺满共用 _spread_checks，选同一批屏）。
        # 第 1 行宽度实测 705px，在窗口可视宽 765px 内。
        #
        # Spinbox 必须 pack 并给足宽度：容器装不下时 Tk packer 不映射后面的

    def _build_virtual_grid(self, f):
        """虚拟网格：把勾选的多块屏当成一块大桌面切 m×n 格子。"""
        grid = ttk.Frame(f)
        grid.pack(fill="x", padx=6, pady=(0, 0))
        grid_row = ttk.Frame(grid)
        grid_row.pack(fill="x")
        ttk.Label(grid_row, text="虚拟网格:").pack(side="left")
        self.grid_layout_var = tk.StringVar(value="2×2 四等分")
        self.grid_layout_cb = ttk.Combobox(
            grid_row, textvariable=self.grid_layout_var, state="readonly",
            width=13, values=list(grid_plan.layout_labels()))
        self.grid_layout_cb.pack(side="left", padx=(4, 2))
        # 换布局/换行列数/勾选屏都要立刻刷新容量预检：否则用户看到的还是
        # 上一个布局的结论，比不显示更糟。
        self.grid_layout_cb.bind("<<ComboboxSelected>>",
                                 lambda e: self._update_grid_capacity())
        self._tooltip(
            self.grid_layout_cb,
            "网格形状。等分（2×2 / 3×2 / 3×3）= 每格一样大；"
            "「2/3+1/3」让一侧吃掉三分之二——左栏放终端想窄一点、"
            "右栏放浏览器想宽一点就用它。选「自定义」按右边的行列数等分。")
        # 选「自定义」时才让 Spinbox 生效：否则布局下拉已经定了形状，
        # 改 Spinbox 没反应，用户看到的就是「点了没效果」
        self.grid_cols_var = tk.IntVar(value=2)
        self.grid_rows_var = tk.IntVar(value=2)
        cols_sb = tk.Spinbox(grid_row, from_=1, to=grid_plan.MAX_COLS,
                             textvariable=self.grid_cols_var, width=2,
                             command=self._on_grid_dims_change)
        cols_sb.pack(side="left", padx=(2, 0))
        self._tooltip(cols_sb, "自定义列数（1~%d，需先把布局改成「自定义」）"
                      % grid_plan.MAX_COLS)
        rows_sb = tk.Spinbox(grid_row, from_=1, to=grid_plan.MAX_ROWS,
                             textvariable=self.grid_rows_var, width=2,
                             command=self._on_grid_dims_change)
        rows_sb.pack(side="left", padx=(1, 0))
        self._tooltip(rows_sb, "自定义行数（1~%d，需先把布局改成「自定义」）"
                      % grid_plan.MAX_ROWS)
        # 布局下拉里加一项「自定义」：列在前两个预设之后插不进去顺序，
        # 放最后，文案说清它用哪两个数
        self.grid_layout_cb["values"] = (list(grid_plan.layout_labels())
                                         + [GRID_LAYOUT_CUSTOM])
        self.grid_layout_var.set("2×2 四等分")
        self.grid_smart_var = tk.BooleanVar(value=False)
        smart_cb = ttk.Checkbutton(
            grid_row, text="智能", variable=self.grid_smart_var,
            command=self._on_grid_smart_toggle)
        smart_cb.pack(side="left", padx=(6, 0))
        self._tooltip(
            smart_cb,
            "勾选后不管窗口顺序：程序按每个窗口的宽高比，"
            "决定谁去哪一格，让每格都贴合窗口。")
        grid_btn = ttk.Button(grid_row, text="网格批排",
                              command=self._fill_grid)
        grid_btn.pack(side="left", padx=(6, 0))
        self._tooltip(
            grid_btn,
            "把最前面的若干窗口依次排进网格（一个格子一个窗口）。"
            "格子绝不跨屏：每格按比例切出来后裁进它所在的那块屏，"
            "装不下 App 最小尺寸的窗口保持原位并说明原因。"
            "屏勾选与「跨屏铺满」共用。")
        grid_row2 = ttk.Frame(grid)
        grid_row2.pack(fill="x", pady=(1, 0))
        ttk.Label(grid_row2, text="屏:").pack(side="left")
        self._grid_checks_parent = grid_row2
        self._grid_checks = []
        self._grid_check_widgets = []
        self._rebuild_grid_checks()
        # 容量预检：与四格同一套路——只读缓存的最小尺寸，在点「网格批排」
        # 之前就说清最多排几个、差多少像素。必须最后 pack 并 fill/expand：
        # 固定控件（屏勾选框）先拿到自己的宽度，长文案只截断自己，不会把
        # 勾选框挤出可视区（「按钮点了没效果」的老坑）。
        self.grid_cap_var = tk.StringVar(value="")
        self._grid_cap_lb = ttk.Label(
            grid_row2, textvariable=self.grid_cap_var,
            font=("Helvetica", 8), foreground="#777")
        self._grid_cap_lb.pack(side="left", fill="x", expand=True, padx=(6, 0))


    def _on_gap_change(self):
        """窗口间距改动即存盘：吸附/排列函数每次都会重新读设置。"""
        try:
            gap = int(self.window_gap_var.get())
        except Exception:  # noqa: BLE001
            gap = 0
        s = settings.load()
        s["window_gap"] = max(0, min(60, gap))
        s["gap_screen_edges"] = bool(self.gap_edges_var.get())
        settings.save(s)

    def _on_adjacent_change(self):
        """相邻窗口联动开关即存盘。"""
        s = settings.load()
        s["adjacent_resize"] = bool(self.adjacent_var.get())
        settings.save(s)
        self.status_var.set(
            "相邻窗口联动已" + ("开启" if self.adjacent_var.get() else "关闭"))

    def _refresh_targets(self):
        """刷新可选窗口列表，尽量保留当前选择。"""
        try:
            wins = b.list_target_windows()
        except Exception:  # noqa: BLE001
            wins = []
        labels = [AUTO_TARGET]
        self._target_map = {AUTO_TARGET: None}
        for w in wins:
            if w["label"] in self._target_map:
                continue
            labels.append(w["label"])
            self._target_map[w["label"]] = w["hwnd"]
        self.target_cb["values"] = labels
        # 四宫格那四个下拉单独用短标签：完整标签形如
        # 「ChatGPT — ChatGPT  (1512×895)」，Combobox 会按最长项把自己
        # 撑到 121px/个，四个加网格和按钮整行溢出可视区（这是四宫格选项
        # 在界面里看不见的直接原因）。压缩成「#1 应用名」后宽度可控，
        # 也与网格里显示的文字一致。
        short = [AUTO_TARGET]
        known = [w for w in wins if w["label"] in self._target_map]
        short, self._quad_short_map, self._quad_hwnd_short, \
            self._quad_short_rev = self.build_quad_short_labels(known)
        # 并排窗口下拉与目标窗口共用同一份列表（含"自动"）
        if hasattr(self, "sbs_left_cb"):
            for cb, var in ((self.sbs_left_cb, self.sbs_left_var),
                            (self.sbs_right_cb, self.sbs_right_var),
                            (self.stack_top_cb, self.stack_top_var),
                            (self.stack_mid_cb, self.stack_mid_var),
                            (self.stack_bot_cb, self.stack_bot_var),
                            ):
                cb["values"] = labels
                if var.get() and var.get() not in self._target_map:
                    var.set(AUTO_TARGET)
        if hasattr(self, "quad_tl_cb"):
            short_map = self._quad_short_map
            for cb, var in ((self.quad_tl_cb, self.quad_tl_var),
                            (self.quad_tr_cb, self.quad_tr_var),
                            (self.quad_bl_cb, self.quad_bl_var),
                            (self.quad_br_cb, self.quad_br_var)):
                cb["values"] = short
                # 现存的可能是短标签（自己写的）或完整标签（别处写的），
                # 都要归一到短标签，否则下面按 short_map 查不到会掉成「自动」
                raw = var.get()
                cur = raw if raw in short_map else self._quad_short_rev.get(raw)
                if cur not in short_map:
                    cur = AUTO_TARGET
                var.set(cur)
        # 窗口列表变了：网格上显示的窗口名可能已失效，按新选择重画
        if hasattr(self, "quad_grid_canvas"):
            self._refresh_quad_grid()
        if self.target_var.get() not in self._target_map:
            self.target_var.set(AUTO_TARGET)
            b.set_target(None)
        # 窗口列表变了：容量预检的输入（选择 + 缓存的最小尺寸）也可能变
        self._update_quad_capacity()
        self._refresh_trigger_pattern_candidates(wins)

    def _refresh_trigger_pattern_candidates(self, wins=None):
        """刷新触发器「匹配文字」下拉的候选：按匹配依据列出当前应用名或窗口标题。"""
        cb = getattr(self, "trig_pattern_cb", None)
        if cb is None:
            return
        if wins is None:
            try:
                wins = b.list_target_windows()
            except Exception:  # noqa: BLE001
                wins = []
        field = getattr(self, "trig_field_var", None)
        by_title = field is not None and field.get() == "title"
        seen, vals = set(), []
        for w in wins:
            v = (w.get("name") or "") if by_title else (w.get("owner") or "")
            v = v.strip()
            if v and v not in seen:
                seen.add(v)
                vals.append(v)
        cb["values"] = vals

    def _refresh_monitor_choices(self):
        """刷新并排/竖排所用的显示器下拉（含"自动"），尽量保留当前选择。"""
        labels = [AUTO_MON]
        self._monitor_map = {AUTO_MON: None}
        # 每块屏的方向：竖排上中下适合竖屏，2×2 四宫格与并排左右适合横屏。
        # 用户不用从（曾经被截断的）下拉里逐条认方向——没手动选过时，默认
        # 就落在方向对应的那块屏上。
        portrait = {}
        for i, m in enumerate(self.monitors):
            label = self._monitor_picker_label(i, m)
            portrait[label] = m.height > m.width
            labels.append(label)
            self._monitor_map[label] = i
        for cb, var, prefer_portrait in (
                (self.move_mon_cb, self.move_mon_var, None),
                (self.sbs_mon_cb, self.sbs_mon_var, False),
                (self.stack_mon_cb, self.stack_mon_var, True),
                (self.quad_mon_cb, self.quad_mon_var, False)):
            cb["values"] = labels
            self._apply_monitor_default(cb, var, labels, portrait,
                                         prefer_portrait)
            self._fit_monitor_combo(cb, labels)
        # 跨屏铺满的勾选框按 device_path 保留勾选（显示器增减后仍对得上）
        self._rebuild_spread_checks()
        # 屏变了，网格的虚拟桌面与容量都变了
        self._update_grid_capacity()

    def _monitor_picker_label(self, index, m):
        r"""显示器下拉里的条目文案。

        Windows 上默认的设备名是 `\\.\DISPLAY2` 这种设备路径——对用户毫无意义，
        却要吃掉十几个字符，把下拉框挤到截断（实测下拉 width=13 只有 91px，
        连「自动（按窗口所在屏）」这 120px 都显示不全）。所以：

        - 用户设过别名（F6）→ 显示别名，那是有意义的区分，值得占宽度；
        - 没设别名 → 不显示设备名，靠编号 + 分辨率 + 竖/横 区分。

        竖/横 是必须的：竖排上中下配竖屏、2×2 四宫格配横屏，光看分辨率
        要心算，不如直接标出来。
        """
        name = (self.aliases.get(m.device_path) or "").strip()
        orient = "竖" if m.height > m.width else "横"
        return (f"显示器{index + 1}"
                + ("（主屏）" if m.is_primary else "")
                + (f" {name}" if name else "")
                + f" {m.width}x{m.height} {orient}")

    def _mark_monitor_pinned(self, cb):
        """记住这个下拉是用户亲自选的：之后不再套用方向默认值。"""
        if getattr(self, "_monitor_pinned", None) is None:
            self._monitor_pinned = set()
        self._monitor_pinned.add(str(cb))

    def _apply_monitor_default(self, cb, var, labels, portrait, prefer_portrait):
        """没手动选过屏时，默认落在方向对应的那块屏上。

        prefer_portrait=None 表示这个操作与方向无关（移到指定屏），保持
        「自动（按窗口所在屏）」。用户手动选过就别再改回去——用
        _monitor_pinned 记住哪些下拉是用户亲自选的。
        """
        if getattr(self, "_monitor_pinned", None) is None:
            self._monitor_pinned = set()
        key = str(cb)
        if key in self._monitor_pinned:
            if var.get() in self._monitor_map:
                return
        if prefer_portrait is None:
            if var.get() not in self._monitor_map:
                var.set(AUTO_MON)
            return
        if var.get() in self._monitor_map and var.get() != AUTO_MON:
            return          # 用户已经选定了具体某块屏，尊重它
        for label in labels:
            if label == AUTO_MON:
                continue
            if portrait.get(label) == prefer_portrait:
                var.set(label)
                return
        # 没有方向匹配的屏（全是竖屏或全是横屏）：退回「自动」
        if var.get() not in self._monitor_map:
            var.set(AUTO_MON)

    def _fit_monitor_combo(self, cb, labels):
        """把下拉框宽度调到刚好显示最长的那一条（受所在行剩余空间限制）。

        Tk 的 Combobox 下拉弹层宽度跟控件宽度走——控件窄，**弹出的列表也跟着
        截断**，用户看到的每一项都缺字（这正是「截断看不清楚」的由来）。
        所以这里按最长条目实算宽度；行里放不下就退让，但至少要能显示
        「自动（按窗口所在屏）」。
        """
        try:
            font = tkfont.nametofont("TkDefaultFont")
            cw = font.measure("0") or 7
            need = max([font.measure(t)
                        for t in list(labels) + [AUTO_MON]] or [0]) + 12
            row = cb.master
            others = sum(k.winfo_reqwidth() for k in row.winfo_children()
                         if k is not cb)
            body_w = self.body.winfo_width()
            if body_w <= 1:
                body_w = self._canvas.winfo_width()
            if body_w <= 1:
                body_w = 780
            avail = body_w - others - 10
            want = int(need / cw)
            limit = int(avail / cw)
            if limit < 18:
                limit = 18
            if want > limit:
                want = limit
            if want < 18:
                want = 18
            cb.configure(width=want)
        except Exception:  # noqa: BLE001  宽度算不出来就维持原值
            pass

    def _rebuild_spread_checks(self):
        """重建跨屏铺满的屏勾选框，尽量保留原有勾选。

        热插拔会改变屏的数量与顺序，勾选框是构建期建的静态控件，
        这里按 device_path 迁移旧状态，再对新屏按「横屏勾、竖屏不勾」给默认值。

        旧状态取自 _spread_check_paths（上次 rebuild 记下的 device_path 顺序）与
        _spread_checks 的值：两者都由本函数成对写入，配不错。早先是拿
        _last_monitors[i] 与 _spread_checks[i] 按下标配对，那两个列表分属两处
        维护，只要有一处先被外部改掉（枚举顺序变化、换替身屏），配出来的就是
        别的屏的值——横屏继承「竖屏不勾」、竖屏继承「横屏勾」，窗口就被发到
        竖屏上压成一条。
        """
        parent = getattr(self, "_spread_checks_parent", None)
        if parent is None:
            return
        old = {}
        paths = getattr(self, "_spread_check_paths", [])
        for i, var in getattr(self, "_spread_checks", []):
            if i < len(paths):
                old[paths[i]] = bool(var.get())
        for child in list(getattr(self, "_spread_check_widgets", [])):
            try:
                child.destroy()
            except Exception:  # noqa: BLE001
                pass
        self._spread_check_widgets = []
        self._spread_checks = []
        self._spread_check_paths = []
        # 单屏时跨屏铺满等价于最大化，没有可选项，勾选区整个不显示
        if len(self.monitors) < 2:
            self._last_monitors = list(self.monitors)
            return
        head = ttk.Label(parent, text="屏:")
        head.pack(side="left", padx=(6, 2))
        self._spread_check_widgets.append(head)
        for i, m in enumerate(self.monitors):
            portrait = m.height > m.width
            if m.device_path in old:
                val = old[m.device_path]
            else:
                val = not portrait
            var = tk.BooleanVar(value=val)
            label = (f"{i + 1}"
                     + ("★" if m.is_primary else "")
                     + ("竖" if portrait else "横")
                     + f" {m.width}x{m.height}")
            cb = ttk.Checkbutton(parent, text=label, variable=var,
                                 command=self._on_spread_check)
            cb.pack(side="left", padx=(1, 0))
            self._tooltip(
                cb,
                f"勾选则把窗口铺到这块屏（{self._monitor_display_name(m)}）。"
                "竖屏上的横屏应用会被压扁，默认不勾。")
            self._spread_checks.append((i, var))
            self._spread_check_widgets.append(cb)
            self._spread_check_paths.append(m.device_path)
        self._last_monitors = list(self.monitors)

    # ---------- 虚拟网格（跨屏 m×n 批排） ----------
    def _rebuild_grid_checks(self):
        """重建虚拟网格的屏勾选框：与跨屏铺满共用勾选，同步两边的状态。

        不另建一套勾选框：两处选的是同一批「要参与的大桌面」的屏，各建一套
        必然出现「这边勾了那边没勾」的错位。做法是销毁自己的控件，再把跨屏
        铺满的勾选状态镜像过来（按 device_path 对，热插拔后仍对得上）。
        """
        parent = getattr(self, "_grid_checks_parent", None)
        if parent is None:
            return
        # 跨屏铺满那套勾选框的状态按 device_path 取（下标会随屏数变）。
        # 配对用 _spread_check_paths：它与 _spread_checks 由 _rebuild_spread_checks
        # 成对写入，不依赖 _last_monitors 的顺序。
        spread = {}
        paths = getattr(self, "_spread_check_paths", [])
        for i, var in getattr(self, "_spread_checks", []):
            if i < len(paths):
                spread[paths[i]] = bool(var.get())
        for child in list(getattr(self, "_grid_check_widgets", [])):
            try:
                child.destroy()
            except Exception:  # noqa: BLE001
                pass
        self._grid_check_widgets = []
        self._grid_checks = []
        # 单屏时网格就是这块屏上的 m×n，没有可选项，勾选区整个不显示
        if len(self.monitors) < 2:
            return
        head = ttk.Label(parent, text="同铺满:")
        head.pack(side="left", padx=(6, 2))
        self._grid_check_widgets.append(head)
        for i, m in enumerate(self.monitors):
            portrait = m.height > m.width
            val = spread.get(m.device_path, not portrait)
            var = tk.BooleanVar(value=val)
            label = (f"{i + 1}"
                     + ("★" if m.is_primary else "")
                     + ("竖" if portrait else "横")
                     + f" {m.width}x{m.height}")
            cb = ttk.Checkbutton(parent, text=label, variable=var,
                                 command=self._on_grid_check)
            cb.pack(side="left", padx=(1, 0))
            self._tooltip(
                cb,
                f"这块屏加入虚拟桌面（{self._monitor_display_name(m)}）。"
                "格子绝不跨屏：每格裁进它所在的那块屏。"
                "竖屏上的横屏应用会被压扁，默认不勾。")
            self._grid_checks.append((i, var))
            self._grid_check_widgets.append(cb)

    def _grid_indices(self):
        """虚拟网格勾选的屏下标（按界面顺序）。"""
        out = []
        for i, var in getattr(self, "_grid_checks", []):
            try:
                if var.get():
                    out.append(i)
            except Exception:  # noqa: BLE001
                continue
        return out

    def _on_grid_check(self):
        """勾选/取消某块屏后即时提示，并同步到跨屏铺满那套勾选框。"""
        idx = self._grid_indices()
        # 同步：两处选的是同一批屏，改一边另一边要跟着变。按 device_path 对
        # （下标会随屏数变）。grid 里没有对应下标的屏**不动它的勾选**——
        # 旧写法拿 bool(None) 当「不勾」写回去，会把竖屏悄悄勾上（真机就
        # 这么把窗口发到竖屏，横屏应用被压成一条）。
        grid_by_idx = dict(self._grid_checks)
        spread_by_path = {}
        paths = getattr(self, "_spread_check_paths", [])
        for i, var in getattr(self, "_spread_checks", []):
            if i < len(paths):
                spread_by_path[paths[i]] = var
        for i, m in enumerate(self.monitors):
            var = grid_by_idx.get(i)
            target = spread_by_path.get(m.device_path)
            if var is not None and target is not None:
                target.set(bool(var.get()))
        _upd = getattr(self, "_update_grid_capacity", None)
        if _upd is not None:
            _upd()
        if not idx:
            self.status_var.set("未选择任何屏（至少勾一块才能排网格）")
            return
        self.status_var.set(
            "网格将使用 %d 块屏: %s" % (
                len(idx),
                "、".join(self._monitor_short_name(self.monitors[i])
                          for i in idx)))

    def _on_grid_dims_change(self):
        """改自定义行列数时把布局切到「自定义」：否则预设会把这两个数盖掉。"""
        if self.grid_layout_var.get() != GRID_LAYOUT_CUSTOM:
            self.grid_layout_var.set(GRID_LAYOUT_CUSTOM)
        _upd = getattr(self, "_update_grid_capacity", None)
        if _upd is not None:
            _upd()

    def _update_grid_capacity(self):
        """刷新网格容量预检：只读后端缓存，不动任何窗口。"""
        var = getattr(self, "grid_cap_var", None)
        if var is None:
            return
        try:
            cols, rows, label = self._grid_layout_args()
            cap = b.grid_capacity(cols=cols, rows=rows, layout=label,
                                  monitor_indices=self._grid_indices())
        except Exception:  # noqa: BLE001 预检失败不该影响界面
            cap = None
        try:
            var.set(self._grid_capacity_text(cap))
        except Exception:  # noqa: BLE001
            var.set("")

    @staticmethod
    def _grid_capacity_text(cap):
        """grid_capacity 的返回值 → 一行小字；None 时返回空串。"""
        if not cap:
            return ""
        fit, total = cap.get("fit") or 0, cap.get("total") or 0
        if not total:
            return ""
        head = "%d/%d 可排" % (fit, total)
        dw = (cap.get("deficit") or {}).get("w") or 0
        dh = (cap.get("deficit") or {}).get("h") or 0
        bits = []
        if dw:
            bits.append("宽差%d" % dw)
        if dh:
            bits.append("高差%d" % dh)
        if bits:
            head += " · " + "/".join(bits)
        if cap.get("uncached"):
            head += "，%d 个未探测" % len(cap["uncached"])
        return head

    def _on_grid_smart_toggle(self):
        self.status_var.set(
            "虚拟网格智能分配已" + ("开启" if self.grid_smart_var.get()
                                   else "关闭"))

    def _grid_layout_args(self):
        """界面选择 → fill_grid 的 (cols, rows, layout) 参数。"""
        label = self.grid_layout_var.get()
        if label == GRID_LAYOUT_CUSTOM:
            return (max(1, int(self.grid_cols_var.get() or 2)),
                    max(1, int(self.grid_rows_var.get() or 2)), None)
        if grid_plan.layout_by_label(label) is None:
            # 显示值不认识（改了代码/配置文件）：按自定义行列处理，不静默
            # 排成别的形状——用户看到的就是「选了这个排出来是那个」
            import logging
            logging.getLogger("ui.grid").warning(
                "界面选了未知网格布局 %r，按自定义行列处理", label)
            return (max(1, int(self.grid_cols_var.get() or 2)),
                    max(1, int(self.grid_rows_var.get() or 2)), None)
        return (None, None, label)

    def _fill_grid(self):
        """把窗口排进跨屏虚拟网格。

        竖屏默认不勾（不适合竖屏的窗口不发过去），用户想用就自己勾。
        排列后把后端说明如实显示：装不下的窗口、写入无效的窗口、被应用钳制
        的窗口——「不准」的观感多半来自这三类物理限制，不说清用户只会
        以为程序算错。
        """
        if self.topmost.get():
            try:
                self.root.attributes("-topmost", False)
            except Exception:  # noqa: BLE001
                pass
        indices = self._grid_indices()
        if not indices:
            self.status_var.set("网格批排失败：请先勾选至少一块目标屏")
            return
        cols, rows, label = self._grid_layout_args()
        try:
            done = b.fill_grid(cols=cols, rows=rows, layout=label,
                               smart=bool(self.grid_smart_var.get()),
                               monitor_indices=indices)
        except Exception as e:  # noqa: BLE001
            self.status_var.set(f"网格批排失败：{e}")
            return
        if not done:
            self.status_var.set("网格批排失败：没有可操作的窗口")
            return
        bm = self._quad_backend_mod()
        notes = [n for n in (getattr(bm, "_last_grid_notes", None) or []) if n]
        shape = label or "%d列×%d行" % (cols, rows)
        head = f"已按 {shape} 排 {done} 个窗口（{len(indices)} 块屏）"
        if notes:
            head += "｜ " + "；".join(notes[:3])
        self.status_var.set(head)
        # 这次刚探测过最小尺寸（缓存已更新），容量预检跟着刷新：用户接着换
        # 布局时看到的是最新事实，不是排布前的旧值。
        _upd = getattr(self, "_update_grid_capacity", None)
        if _upd is not None:
            _upd()

    def _move_to_selected_monitor(self):
        """把目标/活动窗口一次移动到下拉框选中的显示器。"""
        idx = self._monitor_map.get(self.move_mon_var.get())
        if idx is None:
            self.status_var.set("请先在下拉框选择目标显示器（「自动」无法一次定位）")
            return
        try:
            ok = b.move_target_to_monitor(idx, activate=False)
        except Exception as e:  # noqa: BLE001
            self.status_var.set(f"移动失败：{e}")
            return
        if ok:
            self.status_var.set(f"窗口已移到 {self.move_mon_var.get()}")
        else:
            self.status_var.set("移动失败：未找到可操作窗口")

    def _on_target_selected(self, _event=None):
        label = self.target_var.get()
        b.set_target(self._target_map.get(label))
        self.status_var.set(f"目标窗口: {label}")

    def _snap_two_side_by_side(self):
        """按选择的左右窗口并排；选"自动"则由程序取最前面两个窗口。

        并排后两个窗口需要显示到最前面，故临时取消主窗口置顶（若开启），
        让出 z 序给被并排的窗口，不再沿用其它按钮的 _keep_front_after。
        """
        if self.topmost.get():
            try:
                self.root.attributes("-topmost", False)
            except Exception:  # noqa: BLE001
                pass
        left = self._target_map.get(self.sbs_left_var.get())
        right = self._target_map.get(self.sbs_right_var.get())
        if left and right and left == right:
            messagebox.showwarning("提示", "左右窗口不能选同一个")
            return
        mon_idx = self._monitor_map.get(self.sbs_mon_var.get())
        mon_label = self.sbs_mon_var.get()
        if b.snap_two_side_by_side(left_hwnd=left, right_hwnd=right, monitor=mon_idx):
            # 竖屏上自动变成上下堆叠，状态栏如实反映
            mon = (self.monitors[mon_idx]
                   if mon_idx is not None and mon_idx < len(self.monitors) else None)
            if mon is not None and mon.height > mon.width:
                msg = f"竖屏已上下堆叠（{mon_label}）"
            else:
                msg = ("已并排左右"
                       + (f"（{mon_label}）" if mon_idx is not None else ""))
            note = ""
            try:
                note = self._line_capacity_note([left, right], "auto", mon_idx)
            except Exception:  # noqa: BLE001  预检失败不影响排布结果
                note = ""
            self.status_var.set(msg + note)
        else:
            self.status_var.set(self._snap_failed_msg("并排", "两个"))

    def _capacity_probe_targets(self):
        """要探测最小尺寸的窗口：界面上点名过的优先，一个都没点名取最前 4 个。"""
        out = []

        def add(h):
            if h and h not in out:
                out.append(h)

        smap = getattr(self, "_quad_short_map", {}) or {}
        for v in (getattr(self, "quad_tl_var", None),
                  getattr(self, "quad_tr_var", None),
                  getattr(self, "quad_bl_var", None),
                  getattr(self, "quad_br_var", None)):
            if v is not None:
                add(smap.get(v.get()))
        tmap = getattr(self, "_target_map", {}) or {}
        for v in (getattr(self, "sbs_left_var", None),
                  getattr(self, "sbs_right_var", None),
                  getattr(self, "stack_top_var", None),
                  getattr(self, "stack_mid_var", None),
                  getattr(self, "stack_bot_var", None),
                  getattr(self, "target_var", None)):
            if v is not None:
                add(tmap.get(v.get()))
        if out:
            return out[:8]
        try:
            wins = b.list_target_windows()
        except Exception:  # noqa: BLE001
            return []
        for w in wins[:4]:
            add(w.get("hwnd"))
        return out[:8]

    def _probe_min_sizes(self):
        """主动实测并缓存最小尺寸，让容量提示在首次使用时也有依据。"""
        fn = getattr(b, "probe_min_sizes", None)
        if fn is None:
            self.status_var.set("当前平台暂不支持最小尺寸探测")
            return
        hwnds = self._capacity_probe_targets()
        if not hwnds:
            self.status_var.set(
                "没有可探测的窗口：先在并排/竖排/四格里点名，或打开几个应用")
            return
        self.status_var.set(
            "正在探测 %d 个窗口的最小尺寸（会短暂缩小后复位）…" % len(hwnds))
        # 先把状态栏刷出来再进阻塞探测：否则界面看起来像卡死。
        try:
            self.root.update_idletasks()
        except Exception:  # noqa: BLE001
            pass
        try:
            res = fn(hwnds) or {}
        except Exception as e:  # noqa: BLE001
            self.status_var.set(f"最小尺寸探测失败：{e}")
            return
        probed = int(res.get("probed") or 0)
        failed = int(res.get("failed") or 0)
        missing = int(res.get("missing") or 0)
        parts = ["已探测 %d 个窗口的最小尺寸" % probed]
        if failed:
            parts.append("%d 个读不到" % failed)
        if missing:
            parts.append("%d 个已关闭" % missing)
        parts.append("容量提示已更新")
        self.status_var.set("，".join(parts))
        # 缓存刚更新：四格与网格的预检跟着刷新
        self._update_quad_capacity()
        self._update_grid_capacity()

    def _line_capacity_note(self, hwnds, axis, mon_idx):
        """并排/竖排完成后，如果两个/三个窗口的最小尺寸本就装不下，补一句实话。

        这类「排完互相压着」的根因是 App 的最小窗口尺寸（真机 ChatGPT 高
        600、Qoder CN 540，三段合计已超 900 高的副屏），不是坐标算错。
        状态栏直接报出「最小高合计 X > 屏 Y」，用户才知道该少放一个。
        依赖上次排布缓存的最小尺寸；没缓存时返回空串，行为与以前一致。
        """
        try:
            cap = b.line_capacity(hwnds, axis=axis, monitor=mon_idx)
        except Exception:  # noqa: BLE001  预检失败不能影响排布结果
            return ""
        if not cap or not cap.get("deficit"):
            return ""
        unit = "宽" if cap.get("axis") == "row" else "高"
        return ("｜ 最小%s合计 %dpx > 屏 %dpx，窗口会被各自下限顶开"
                % (unit, cap.get("need") or 0, cap.get("available") or 0))

    def _snap_failed_msg(self, what, need):
        """排列失败时的状态栏文案。

        辅助功能（Accessibility）授权被撤销时，osascript 会全部返回
        "not allowed assistive access"，几何写入静默失败——此时不能再说
        「需要至少 N 个可操作窗口」，那会把用户引向错误的方向（去找窗口，
        而真正要修的是系统设置里的授权）。故优先按 b.ax_permission_lost()
        给出授权引导，附一键打开系统设置面板的入口。
        """
        try:
            lost = b.ax_permission_lost()
        except Exception:  # noqa: BLE001
            lost = False
        if lost:
            return "排列失败：macOS 辅助功能授权已失效，请在「隐私与安全性→辅助功能」中重新勾选本程序"
        return f"{what}失败：需要至少{need}可操作窗口"

    def _open_ax_settings(self):
        """打开 macOS 辅助功能设置面板，让用户直接勾选授权。"""
        try:
            subprocess.Popen(
                ["open", "x-apple.systempreferences:com.apple.preference."
                         "security?Privacy_Accessibility"])
        except Exception as e:  # noqa: BLE001
            logger.warning("打开辅助功能设置失败: %s", e)

    def _snap_three_stack(self):
        """按选择的上/中/下窗口竖排；选"自动"则由程序取最前面三个窗口。

        排列后三个窗口需要显示到最前面，故临时取消主窗口置顶（若开启），
        让出 z 序给被排列的窗口，不再沿用其它按钮的 _keep_front_after。
        """
        if self.topmost.get():
            try:
                self.root.attributes("-topmost", False)
            except Exception:  # noqa: BLE001
                pass
        top = self._target_map.get(self.stack_top_var.get())
        mid = self._target_map.get(self.stack_mid_var.get())
        bot = self._target_map.get(self.stack_bot_var.get())
        chosen = [x for x in (top, mid, bot) if x]
        if len(set(chosen)) < len(chosen):
            messagebox.showwarning("提示", "上/中/下窗口不能重复选择")
            return
        mon_idx = self._monitor_map.get(self.stack_mon_var.get())
        mon_label = self.stack_mon_var.get()
        if b.snap_three_stack(top_hwnd=top, mid_hwnd=mid, bot_hwnd=bot, monitor=mon_idx):
            msg = ("已竖排上中下"
                   + (f"（{mon_label}）" if mon_idx is not None else ""))
            note = ""
            try:
                note = self._line_capacity_note([top, mid, bot], "col", mon_idx)
            except Exception:  # noqa: BLE001
                note = ""
            self.status_var.set(msg + note)
        else:
            self.status_var.set(self._snap_failed_msg("竖排", "三个"))

    def _snap_four_quad(self, force_auto=False):
        """按选择的左上/右上/左下/右下窗口做 2×2 四宫格排列。

       排列后四个窗口需要显示到最前面，故临时取消主窗口置顶（若开启），
       与并排 / 竖排一致，不沿用 _keep_front_after。

       force_auto：一键模式（⌘⌥+Q / 托盘「2×2 排最近四窗」/「自动四窗」
       按钮）——先把四个下拉复位成「自动」，即无视当前选择，直接取最
       前面的四个窗口。选过的窗口可能已关闭，一键要的是「现在最靠前
       的四个」，不是上次的选择。
        """
        if force_auto:
            for v in (self.quad_tl_var, self.quad_tr_var,
                      self.quad_bl_var, self.quad_br_var):
                v.set(AUTO_TARGET)
            self._refresh_quad_grid()
        if self.topmost.get():
            try:
                self.root.attributes("-topmost", False)
            except Exception:  # noqa: BLE001
                pass
        quad_vars = (self.quad_tl_var, self.quad_tr_var,
                     self.quad_bl_var, self.quad_br_var)
        # 四宫格下拉存的是短标签，经 _quad_short_map 换回 hwnd
        short_map = getattr(self, "_quad_short_map", {AUTO_TARGET: None})
        chosen = [short_map.get(v.get()) for v in quad_vars]
        smart = bool(self.quad_smart_var.get())
        filled = [x for x in chosen if x]
        if len(set(filled)) < len(filled):
            messagebox.showwarning("提示", "四宫格四个窗口不能重复选择")
            return
        mon_idx = self._monitor_map.get(self.quad_mon_var.get())
        mon_label = self.quad_mon_var.get()
        # 排列预演：用上次实测缓存的尺寸先只读算一遍，把「这一格会留多少
        # 空白 / 谁按上次实测放不下」提前摆出来，用户确认再动窗口。没有
        # 缓存（首次排列）时静默放行——预演退化成原来的行为，不添阻碍。
        try:
            fn = getattr(b, "quad_predict", None)
            if fn is not None:
                warns, _detail = fn(
                    tl_hwnd=chosen[0], tr_hwnd=chosen[1],
                    bl_hwnd=chosen[2], br_hwnd=chosen[3],
                    monitor=mon_idx, smart=smart,
                    split_x=self._quad_split_x.get(),
                    split_y=self._quad_split_y.get())
                if warns:
                    body = "\n".join("· " + w for w in warns[:5])
                    if not messagebox.askyesno(
                            "排列预演",
                            "按上次实测的窗口尺寸，这次排列预计：\n\n"
                            + body + "\n\n仍要排列吗？"):
                        self.status_var.set("已取消排列")
                        return
        except Exception:  # noqa: BLE001  预演只是预告，失败不该拦着排列
            pass
        if b.snap_four_quad(tl_hwnd=chosen[0], tr_hwnd=chosen[1],
                            bl_hwnd=chosen[2], br_hwnd=chosen[3],
                            monitor=mon_idx,
                            split_x=self._quad_split_x.get(),
                            split_y=self._quad_split_y.get(),
                            smart=smart):
            bm = self._quad_backend_mod()
            # 比例同步：智能模式下程序自己定了比例，把它同步回分割线，
            # 网格显示才与实际排出来的一致
            sx2, sy2 = getattr(bm, "_last_quad_splits", (None, None))
            if sx2 is not None:
                self._quad_split_x.set(sx2)
                self._quad_split_y.set(sy2)
            # 把**实际分配**写回四个下拉/网格。智能模式会按窗口宽高比重排
            # 四个角的归属，若界面仍显示用户排的顺序，看到的就是「不准」；
            # 写回实测归属后，下次再点「2×2 排列」也是确定性的同一结果，
            # 不会再由程序随机补一个「最靠前的未占用窗口」。
            slots = getattr(bm, "_last_quad_slots", None) or []
            rev = getattr(self, "_quad_hwnd_short", {})
            names = []
            if slots:
                by_corner = dict(slots)
                for corner, v in enumerate(quad_vars):
                    nm = rev.get(by_corner.get(corner))
                    nm = nm if nm in short_map else AUTO_TARGET
                    names.append(nm)
                    v.set(nm)
            self._refresh_quad_grid()
            assigned = "、".join(f"{k}={v}" for k, v in
                              zip(("左上", "右上", "左下", "右下"), names)
                              if v and v != AUTO_TARGET)
            head = "已 2×2 四宫格排列"
            if mon_idx is not None:
                head += f"（{mon_label}）"
            head += (f" 左{self._quad_split_x.get():.0%}/"
                     f"上{self._quad_split_y.get():.0%}")
            if assigned:
                head += " · " + assigned
            # 逐格实测 vs 目标：App 有最小窗口尺寸时某一格缩不到目标值，
            # 呈现为「不准」，但那是应用侧钳制、不是坐标算错。如实报出来。
            # 「写入无效」与「被最小尺寸钳制」必须分开说：前者是窗口一步都没
            # 动（App 不开放自动化 / 被系统钉住，真机 CrossPaste、Sidecar 上的
            # UU远程），后者是动了但被 App 的最小尺寸顶到目标值之外。混在一起
            # 报，用户会以为是自己应用的最小尺寸太大。
            dead = set(getattr(bm, "_last_quad_unwritable", None) or [])
            clamped = []
            for hwnd, want, got in (getattr(bm, "_last_quad_report", None)
                                    or []):
                if got is None:
                    clamped.append("读不到")
                    continue
                if hwnd in dead:
                    continue
                dev = max(abs(g - t) for g, t in zip(got, want))
                if dev > 8:
                    app = self._quad_hwnd_name(hwnd)
                    clamped.append(f"{app}差{dev}px")
            # 后端如实记录的异常情况（屏装不下四个最小尺寸、某窗口被系统判给
            # 了别的屏）。「四个窗口不在一个屏幕上」是根因级问题，必须报出来，
            # 不能只靠「被最小尺寸钳制」这么说——那是现象不是原因。
            notes = [n for n in (getattr(bm, "_last_quad_notes", None) or []) if n]
            parts = [head]
            if notes:
                parts.append("｜ " + "；".join(notes[:2]))
            if dead:
                names = "、".join(self._quad_hwnd_name(h)
                                 for h in list(dead)[:4])
                parts.append("｜ 写入无效（不开放自动化/被系统钉住）：" + names)
            if clamped:
                parts.append("｜ 被应用最小尺寸钳制：" + "、".join(clamped[:4]))
            self.status_var.set(" ".join(parts))
            # 这次排布刚探过最小尺寸（缓存已更新），容量预检跟着刷新：用户
            # 接着改选择 / 换屏时，看到的就是最新事实
            self._update_quad_capacity()
        else:
            # 失败原因不止一种：窗口不足两个、全部锁尺寸、全部不响应写入。
            # 后端已把具体原因写进 _last_quad_notes（首条以「排列失败」开头），
            # 直接转述它；没有说明时才退回「窗口不足」这条兜底文案。
            bm = self._quad_backend_mod()
            notes = [n for n in (getattr(bm, "_last_quad_notes", None) or []) if n]
            if notes:
                self.status_var.set("；".join(notes[:2]))
            else:
                self.status_var.set(self._snap_failed_msg("四宫格", "两个")
                                    + "（网格里点掉几格可以只排两三个）")

    def _update_quad_capacity(self):
        """刷新四宫格容量预检行：只读后端缓存，不动任何窗口。"""
        var = getattr(self, "quad_cap_var", None)
        if var is None:
            return
        try:
            b = self._quad_backend_mod()
            fn = getattr(b, "quad_capacity", None)
            if fn is None:
                return
            short_map = getattr(self, "_quad_short_map", {})
            hwnds = []
            for v in (self.quad_tl_var, self.quad_tr_var,
                      self.quad_bl_var, self.quad_br_var):
                h = short_map.get(v.get())
                if h and h not in hwnds:
                    hwnds.append(h)
            if not hwnds:
                var.set("")
                return
            mon_idx = self._monitor_map.get(self.quad_mon_var.get())
            cap = fn(hwnds, mon_idx)
            var.set(self._quad_capacity_text(cap))
        except Exception:  # noqa: BLE001  预检只是建议，失败就不显示
            var.set("")

    @staticmethod
    def _quad_capacity_text(cap):
        """quad_capacity 的返回值 → 一行字；None（没缓存/没选窗）时返回空串。"""
        if not cap:
            return ""
        fit, total = cap.get("fit") or 0, cap.get("total") or 0
        scr = cap.get("screen") or ""
        need = cap.get("need")
        alt = cap.get("alt") or {}
        # 文案只留「能排几个 + 怎么办」：工作区尺寸不再写进来——同一行左边的
        # 「屏」下拉已经指明是哪块屏，尺寸在上方显示器列表里也有。实测带尺寸
        # 的旧文案要 362px，整行自然宽 1012px，远超窗口可视宽 765px，会把行尾
        # 的「自动四窗」按钮挤出映射（用户看到的就是「按钮点了没效果」）。
        # 有窗口没探过最小尺寸时 fit 偏乐观（未探测按 0 计），不能结论成
        # 「放得下」——只能说上限，并把未探测个数报出来
        if fit >= total and not cap.get("uncached"):
            return "%d/%d 放得下（%s）" % (fit, total, scr)
        head = "最多排 %d/%d" % (fit, total)
        # 有别的屏真能排满就直接说换哪块——比只报「全排需 W×H」可操作
        if alt.get("screen"):
            head += " · 换%s可排满" % alt["screen"]
        elif need:
            # 差在哪一轴、差多少像素：比「需 1539×1266」直接——用户不用自己
            # 拿工作区去减。两轴都差时并排写，文案长度仍在容量标签的余量内。
            dw = (cap.get("deficit") or {}).get("w") or 0
            dh = (cap.get("deficit") or {}).get("h") or 0
            gaps = []
            if dw:
                gaps.append("宽差%d" % dw)
            if dh:
                gaps.append("高差%d" % dh)
            if gaps:
                head += " · " + "/".join(gaps)
            else:
                head += " · 需%d×%d" % (need[0], need[1])
        head += "（%s）" % scr
        if cap.get("uncached"):
            head += "，%d 个未探测" % len(cap["uncached"])
        return head

    # ---------- 四宫格可视化 ----------
    _QUAD_KEYS = ("TL", "TR", "BL", "BR")
    # 网格画布尺寸：2×2 网格要能放得下短标签（每格约 95×50，够放
    # 「Chrome」「CodeBuddy」这类 11 字内的短名），也留出拖分割线的余量。
    _quad_grid_w = 200
    _quad_grid_h = 104

    @staticmethod
    def _quad_backend_mod():
        """当前平台真正干活的窗口模块（mac 与 Windows 的模块名不同）。"""
        # 必须按平台判断，不能靠 try import：windows_mac 在 Windows 上也能
        # 导入（CoreGraphics 找不到时会退化成 AppleScript），但它那边的
        # 尺寸缓存 / 实测报告与 Windows 侧不是同一份，读过来就是空的——
        # 状态栏的「被应用最小尺寸钳制」「写入无效」明细会整个消失，容量
        # 预检那一行也永远是空的。
        if sys.platform == "darwin":
            import windows_mac as wm
            return wm
        import windows as ww
        return ww

    def _quad_var(self, key):
        return {"TL": self.quad_tl_var, "TR": self.quad_tr_var,
                "BL": self.quad_bl_var, "BR": self.quad_br_var}[key]

    @staticmethod
    def _quad_key_names():
        return {"TL": "左上", "TR": "右上", "BL": "左下", "BR": "右下"}

    def _on_quad_cell_click(self, key):
        """点格子：未填则把最靠前的未占用窗口放进该方位，已填则清空。

        与下拉框共用同一批 StringVar，这里改完下拉框同步跟着变，
        「2×2 排列」按钮读的还是同一份状态。
        """
        var = self._quad_var(key)
        cur = var.get()
        if cur and cur != AUTO_TARGET:
            var.set(AUTO_TARGET)          # 再点一次 = 清空该方位
            self._refresh_quad_grid()
            return
        taken = set()
        for k in self._QUAD_KEYS:
            v = self._quad_var(k).get()
            if v and v != AUTO_TARGET:
                taken.add(v)
        # 按界面窗口列表顺序取第一个未被其它方位占用的窗口
        pick = None
        for short in getattr(self, "_quad_short_map", {}):
            if short == AUTO_TARGET or short in taken:
                continue
            pick = short
            break
        if pick is None:
            self.status_var.set("没有更多窗口可填了（先清空某一格）")
            return
        var.set(pick)
        self._refresh_quad_grid()
        self.status_var.set(f"{self._quad_key_names()[key]} ← {pick}")

    def _quad_grid_geom(self, cv):
        """算预览几何：格子、分割线、比例全部由同一份 shape 决定。

        界面预览必须与 windows 侧 _quad_cells 写出去的几何同源，否则用户
        看到的就是「预览四格、实际三格还对不上」——那就是「不准」。占用哪
        几个角、哪排/列撑满、哪格拉通整宽全走 quad_plan.quad_shape /
        quad_cells，与实排共用同一组纯函数；比例取分割线当前值（智能模式
        下是排列后写回来的实测比例）。App 最小尺寸对格子的微调预览层看不
        到，点过「2×2 排列」后比例写回，预览即与实际一致。
        """
        occ = [i for i, k in enumerate(self._QUAD_KEYS)
               if self._quad_var(k).get() not in ("", AUTO_TARGET, None)]
        shape = quad_plan.quad_shape(occ)
        # 0.05~1.0：与 windows 侧 splits 的钳制一致。整排/整列空着时
        # quad_cells 会按 row_full/col_full 把切分顶到满值（比例报 100%），
        # 此时 sy/sx 取多少都不影响画出来的几何；两排都有窗口时实排侧
        # _quad_split 保证切分落在 (0, 满值)，写回的比例也到不了 1.0，
        # 预览不会画出零高度的格子。
        sx = min(max(self._quad_split_x.get(), 0.05), 1.0)
        sy = min(max(self._quad_split_y.get(), 0.05), 1.0)
        cw, ch = cv.winfo_width(), cv.winfo_height()
        if cw < 4 or ch < 4:                # 还没布局完，取请求尺寸兜底
            cw, ch = self._quad_grid_w, self._quad_grid_h
        # 顶部留给「已填 n/4」小标题，正文从 10px 开始
        top = 10
        col_x = int(round(cw * sx))
        row_y = top + int(round((ch - top) * sy))
        # 与 windows 侧 _quad_cells(shape, c1, r1, wl, wt, ww, wh) 同约定：
        # 工作区矩形 (0, top, cw, ch-top)，切分毛值 (col_x, row_y-top)
        cells = quad_plan.quad_cells(shape, col_x, row_y - top,
                                     0, top, cw, ch - top)
        boxes = {k: (x, y, x + w, y + h)
                 for k, (x, y, w, h) in zip(self._QUAD_KEYS, cells)}
        cnt_row, cnt_col = shape["cnt_row"], shape["cnt_col"]
        # 生效切分与 quad_cells 内部保持一致：row_full/col_full 时它按 shape
        # 把 r1/c1 顶到满值，分割线与命中区必须按生效值算——否则两窗左右铺满
        # 时竖线只画到 57px，格子却撑到了 104px，线挂在格子中间
        if shape["row_full"]:
            row_y = top + ((ch - top) if cnt_row[0] else 0)
        if shape["col_full"]:
            col_x = cw if cnt_col[0] else 0
        # 竖线只画「有 2 格的那排」：T 形下拉通整宽的那排没有竖线，整列撑满
        # （两窗上下堆叠）时也没有；线区间跟着那一排的上下缘走
        show_v = (not shape["col_full"]) and 2 in cnt_row
        v_y0 = top if cnt_row[0] == 2 else row_y
        v_y1 = ch if cnt_row[1] == 2 else row_y
        # 横线只在两排都非空时画：某一排撑满整高时横线贴在画布边上，多余
        show_h = ((not shape["row_full"])
                  and cnt_row[0] > 0 and cnt_row[1] > 0)
        # 生效比例按画出来的几何算，与 windows 侧 splits 同口径：撑满的排/
        # 列、拉通整宽的格子都让那一轴报 100%
        occ_keys = [self._QUAD_KEYS[i] for i in occ]
        occ_boxes = [boxes[k] for k in occ_keys]
        sx_eff = (1.0 if (shape["col_full"]
                          or (occ_boxes
                              and all(x1 - x0 >= cw
                                      for x0, _y, x1, _y1 in occ_boxes)))
                  else sx)
        sy_eff = (1.0 if (shape["row_full"]
                          or (occ_boxes
                              and all(y1 - y0 >= ch - top
                                      for _x, y0, _x1, y1 in occ_boxes)))
                  else sy)
        return {"occ": occ, "shape": shape, "sx": sx, "sy": sy,
                "sx_eff": sx_eff, "sy_eff": sy_eff, "cw": cw, "ch": ch,
                "top": top, "col_x": col_x, "row_y": row_y,
                "boxes": boxes, "show_v": show_v, "v_y0": v_y0,
                "v_y1": v_y1, "show_h": show_h}

    def _refresh_quad_grid(self):
        """按当前选择重画网格：格子、分割线、文字一起更新。

        格子几何走 _quad_grid_geom（与实排同源的 quad_shape/quad_cells）：
        选三个窗口是 T 形、选同列两个是上下堆叠、选同行两个是左右铺满，
        不再是永远四等分加一横一竖两条贯通线。空格子宽或高为 0（那一格在
        真实排布里不存在，被拉通格覆盖），矩形整个藏起来，只留一个可点的
        「空」字标在格子原点。
        """
        cv = getattr(self, "quad_grid_canvas", None)
        if cv is None:
            return
        g = self._quad_grid_geom(cv)
        boxes, cw, ch, top = g["boxes"], g["cw"], g["ch"], g["top"]
        for key in self._QUAD_KEYS:
            val = self._quad_var(key).get()
            filled = bool(val) and val != AUTO_TARGET
            x0, y0, x1, y1 = boxes[key]
            rid = self._quad_cells.get(key)
            if rid is not None:
                if x1 > x0 and y1 > y0:
                    cv.itemconfigure(rid, state="normal")
                    cv.coords(rid, x0 + 1, y0 + 1, x1, y1)
                    cv.itemconfigure(
                        rid, fill="#d8e6ff" if filled else "#e9e9e9")
                else:
                    # 空格子不占地方：藏起来，别留一条发丝线充当假边界
                    cv.itemconfigure(rid, state="hidden")
            lid = self._quad_labels.get(key)
            if lid is not None:
                if filled:
                    cv.coords(lid, (x0 + x1) // 2, (y0 + y1) // 2)
                    cv.itemconfigure(lid, text=self._short_label(val),
                                     fill="#1a3d6d")
                else:
                    # 空格：标在格子原点（钳进画布内，7 号字也别贴边）
                    lx = min(max(x0, 8), max(8, cw - 8))
                    ly = min(max(y0, top + 6), max(top + 6, ch - 6))
                    cv.coords(lid, lx, ly)
                    cv.itemconfigure(lid, text="空", fill="#999")
        # 分割线贴在格子边界上，命中区加宽到 4px 方便鼠标抓；没线的方向
        # 必须显隐一起处理——留着上一个形状的线就是「预览与实际脱节」
        if getattr(self, "_quad_vline", None) is not None:
            if g["show_v"]:
                cv.itemconfigure(self._quad_vline, state="normal")
                cv.itemconfigure(self._quad_vhit, state="normal")
                cv.coords(self._quad_vline, g["col_x"], g["v_y0"],
                          g["col_x"], g["v_y1"])
                cv.coords(self._quad_vhit, g["col_x"] - 2, g["v_y0"],
                          g["col_x"] + 2, g["v_y1"])
            else:
                cv.itemconfigure(self._quad_vline, state="hidden")
                cv.itemconfigure(self._quad_vhit, state="hidden")
        if getattr(self, "_quad_hline", None) is not None:
            if g["show_h"]:
                cv.itemconfigure(self._quad_hline, state="normal")
                cv.itemconfigure(self._quad_hhit, state="normal")
                cv.coords(self._quad_hline, 0, g["row_y"], cw, g["row_y"])
                cv.coords(self._quad_hhit, 0, g["row_y"] - 2,
                          cw, g["row_y"] + 2)
            else:
                cv.itemconfigure(self._quad_hline, state="hidden")
                cv.itemconfigure(self._quad_hhit, state="hidden")
        sx_eff, sy_eff = g["sx_eff"], g["sy_eff"]
        cv.itemconfigure(
            self._quad_title_id,
            text="已填 %d/4 · %.0f%%/%.0f%%" % (len(g["occ"]),
                                              sx_eff * 100, sy_eff * 100))

    # ---------- 四宫格分割线拖拽 ----------
    def _quad_hit_which(self, event):
        """判断鼠标落在哪条分割线的命中区里；不在命中区返回 None。

        命中区跟着实际画出来的线走：竖线只在有 2 格的那排范围内有效（T 形
        下拉通整宽的那排没有竖线），横线只在两排都非空时有效。预览不画线
        的地方不响应拖拽——否则拖一条不存在的线，比例改了预览却不动。
        """
        g = self._quad_grid_geom(self.quad_grid_canvas)
        if (g["show_v"] and abs(event.x - g["col_x"]) <= 3
                and g["v_y0"] - 2 <= event.y <= g["v_y1"] + 2):
            return "v"
        if g["show_h"] and abs(event.y - g["row_y"]) <= 3:
            return "h"
        return None

    def _on_quad_grid_press(self, event):
        """按下：抓分割线并改成可拖拽光标。"""
        if self.quad_smart_var.get():
            # 智能模式下比例由程序算，不接受手动拖
            self.status_var.set("智能分配已开，比例由程序计算；"
                                "想手动拖分割线请先取消勾选")
            return
        which = self._quad_hit_which(event)
        if which is None:
            return
        self._quad_drag = which
        self.quad_grid_canvas.configure(cursor="sb_h_double_arrow"
                                        if which == "v" else "sb_v_double_arrow")

    def _on_quad_grid_drag(self, event):
        """拖动：按鼠标位置更新比例并重画（实时预览）。"""
        if self._quad_drag is None:
            return
        g = self._quad_grid_geom(self.quad_grid_canvas)
        cw, ch, top = g["cw"], g["ch"], g["top"]
        # 这条线当前没画（比如两窗上下堆叠时没有竖线）就不动比例
        if self._quad_drag == "v" and not g["show_v"]:
            return
        if self._quad_drag == "h" and not g["show_h"]:
            return
        x = min(max(event.x, int(cw * 0.05)), int(cw * 0.95))
        y = min(max(event.y, top + int((ch - top) * 0.05)),
                top + int((ch - top) * 0.95))
        if self._quad_drag == "v":
            self._quad_split_x.set(x / cw)
        else:
            self._quad_split_y.set((y - top) / (ch - top))
        self._refresh_quad_grid()

    def _on_quad_grid_release(self, _event=None):
        """松手：还原光标并提示当前比例（按画出来的生效几何报）。"""
        if self._quad_drag is None:
            return
        self._quad_drag = None
        self.quad_grid_canvas.configure(cursor="")
        g = self._quad_grid_geom(self.quad_grid_canvas)
        sx, sy = g["sx_eff"], g["sy_eff"]
        self.status_var.set(
            "四宫格比例：横向 %.0f%%（左栏）/ %.0f%%（右栏），"
            "竖向 %.0f%%（上排）/ %.0f%%（下排）——点「2×2 排列」生效" % (
                sx * 100, (1 - sx) * 100,
                sy * 100, (1 - sy) * 100))

    def _on_quad_smart_toggle(self):
        """勾选/取消智能分配。智能模式下分割线由程序计算，不接受手动拖。"""
        smart = bool(self.quad_smart_var.get())
        if smart:
            # 比例将被程序算出，先提示用户下拉框 semantics 的变化
            self.status_var.set(
                "智能分配已开：四个下拉只表示参与排列的窗口，"
                "谁去哪个角、比例怎么切都由程序按窗口宽高比算；"
                "想手动指定就取消勾选")
        else:
            self.status_var.set("智能分配已关：按四个下拉的位置摆放，"
                                "比例用分割线的当前位置")

    @staticmethod
    def _short_label(label):
        """把窗口标签压短，让 96px 宽的格子里放得下。

        标签形如「ChatGPT — ChatGPT  (1512×895)」或「#1 UU远程  (1080×647)」。
        先去掉末尾的分辨率后缀，再只留「应用 — 窗口」里的应用名；同名窗口的
        #序号 要保留——它正是区分多个同类窗口的依据。
        """
        s = (label or "").strip()
        if not s:
            return "空"
        # 去掉末尾的「(宽×高)」后缀
        s = s.split("(", 1)[0].strip()
        # 只留「应用 — 窗口」里的应用名
        if "—" in s:
            s = s.split("—", 1)[0].strip() or s
        s = s.replace("::", " ").strip() or s
        return s if len(s) <= 11 else s[:10] + "…"

    @classmethod
    def build_quad_short_labels(cls, wins):
        """把窗口列表压成四宫格下拉/网格用的短标签。

        返回 (values, short_map, hwnd_short, short_rev)：
        - values:     下拉框候选（首个是「自动」），每个窗口都有唯一一项
        - short_map:  短标签 -> hwnd，按钮据此把选择换回窗口
        - hwnd_short: hwnd -> 短标签，排列完成后把实际分配写回界面用
        - short_rev:  完整标签 -> 短标签，别处写入完整标签时归一用

        压缩后会同名撞车：一个应用开多个窗口（两个 Chrome）时短标签都是
        「Chrome」，四个下拉可选项只剩一个，用户没法把不同窗口放进不同角，
        选了还会被「不能重复选择」挡住——这正是四宫格「只能选三个」之外的
        另一半症状。撞车时按出现顺序补 #n 后缀，保证每项唯一。
        """
        items = []
        for w in wins:
            lb = w.get("label")
            hwnd = w.get("hwnd")
            if not lb or not hwnd:
                continue
            base = cls._short_label(lb)
            # 后端已给同名窗口加过序号（「#1 UU远程」）。剥掉序号再统计，
            # 否则「#2 #1 UU远程」这种叠编号会一路套下去。
            core = _QUAD_SEQ_RE.sub("", base)
            items.append((lb, hwnd, base, core))
        # 撞车的（同一应用多窗口）统一重编号：不带序号的会变成「#1 名字」，
        # 与「#2 名字」配对，读起来一致，也不会出现孤零零的 #2。
        total = {}
        for _lb, _h, _b, core in items:
            total[core] = total.get(core, 0) + 1
        values = [AUTO_TARGET]
        short_map = {AUTO_TARGET: None}
        hwnd_short = {}
        short_rev = {}
        seen_n = {}
        for lb, hwnd, base, core in items:
            if total[core] > 1:
                seen_n[core] = seen_n.get(core, 0) + 1
                s = f"#{seen_n[core]} {core}"
            else:
                s = base
            if s in short_map:      # 兜底：理论上不会撞，真撞了往后顺延
                n = seen_n.get(core, 0)
                while s in short_map:
                    n += 1
                    s = f"#{n} {core}"
                seen_n[core] = n
            short_map[s] = hwnd
            hwnd_short[hwnd] = s
            short_rev[lb] = s
            values.append(s)
        return values, short_map, hwnd_short, short_rev

    def _on_quad_grid_resize(self, _event=None):
        """格子是固定像素网格，尺寸变化不影响布局，只需重画内容。"""
        self._refresh_quad_grid()

    # ---------- 跨屏铺满 ----------
    def _spread_indices(self):
        """返回勾选的屏下标（按界面顺序）。"""
        out = []
        for i, var in getattr(self, "_spread_checks", []):
            try:
                if var.get():
                    out.append(i)
            except Exception:  # noqa: BLE001
                continue
        return out

    def _on_spread_check(self):
        """勾选/取消某块屏后即时提示当前选了哪些屏。"""
        idx = self._spread_indices()
        if not idx:
            self.status_var.set("未选择任何屏（至少勾一块才能铺）")
        else:
            self.status_var.set(
                "已选 %d 块屏: %s" % (
                    len(idx),
                    "、".join(self._monitor_short_name(self.monitors[i])
                              for i in idx)))

    def _monitor_short_name(self, m):
        """屏的短名，用于状态栏（避免长设备名把状态栏挤爆）。"""
        name = (self._monitor_display_name(m) or "").strip()
        return name or f"{m.width}x{m.height}"

    def _fill_all_monitors(self):
        """把若干窗口分别铺满各自勾选的屏。

        支持整屏铺满、一屏4窗(2×2)与左上四分之一。
        横向宽窗自动避让竖屏（不适合竖屏的窗口绝不发往竖屏）。
        """
        if self.topmost.get():
            try:
                self.root.attributes("-topmost", False)
            except Exception:  # noqa: BLE001
                pass
        indices = self._spread_indices()
        if not indices and self.monitors:
            indices = [i for i, m in enumerate(self.monitors) if m.width >= m.height] or [0]
        total = len(indices)
        mode_val = self.spread_mode_var.get()
        if mode_val == SPREAD_MODE_FOUR_QUAD:
            mode = "four_quad"
        elif mode_val == SPREAD_MODE_QUAD:
            mode = "quad"
        else:
            mode = "max"
        try:
            done = b.fill_all_monitors(mode=mode, monitor_indices=indices, filter_portrait=True)
        except Exception as e:  # noqa: BLE001
            self.status_var.set(f"逐屏铺满失败：{e}")
            return
        finally:
            try:
                self.root.attributes("-topmost", bool(self.topmost.get()))
            except Exception:  # noqa: BLE001
                pass
        if mode == "four_quad":
            if done:
                self.status_var.set(f"一屏4窗完成：已排布 {done} 个窗口（已避让不适合竖屏的宽窗）")
            else:
                self.status_var.set("未排布窗口：可用窗口不足或屏幕设置限制")
        else:
            if done < total:
                self.status_var.set(
                    f"已铺 {done} 屏：窗口不足或部分竖屏已避让，勾选的屏还剩 %d 块未动"
                    % (total - done))
            else:
                self.status_var.set(f"已铺满勾选的 {done} 块屏（已避让不适合竖屏的宽窗）")

    def _fill_quad_monitors(self):
        """一屏4窗快捷操作：将4个窗口按 2×2 四宫格排满所选屏幕（支持单屏或多屏）。"""
        if self.topmost.get():
            try:
                self.root.attributes("-topmost", False)
            except Exception:  # noqa: BLE001
                pass
        indices = self._spread_indices()
        if not indices and self.monitors:
            indices = [i for i, m in enumerate(self.monitors) if m.width >= m.height] or [0]
        try:
            done = b.fill_all_monitors(mode="four_quad", monitor_indices=indices, filter_portrait=True)
        except Exception as e:  # noqa: BLE001
            self.status_var.set(f"一屏4窗排布失败：{e}")
            return
        finally:
            try:
                self.root.attributes("-topmost", bool(self.topmost.get()))
            except Exception:  # noqa: BLE001
                pass
        if done:
            self.status_var.set(f"一屏4窗完成：已排布 {done} 个窗口（2×2 四宫格，自动避让竖屏）")
        else:
            self.status_var.set("未排布窗口：可用窗口不足或屏幕设置限制")

    def _open_spread_manual_dialog(self):
        """弹出手动选择窗口对话框，为各屏精确指定窗口并实时提示竖屏适应性。"""
        if getattr(self, "_spread_manual_dlg", None):
            try:
                if self._spread_manual_dlg.winfo_exists():
                    self._spread_manual_dlg.lift()
                    return
            except Exception:  # noqa: BLE001
                pass

        dlg = tk.Toplevel(self.root)
        self._spread_manual_dlg = dlg
        dlg.title("跨屏铺满 — 手动分配窗口")
        dlg.minsize(620, 420)
        try:
            dlg.transient(self.root)
        except Exception:  # noqa: BLE001
            pass

        top_bar = ttk.Frame(dlg)
        top_bar.pack(fill="x", padx=10, pady=(10, 6))
        ttk.Label(top_bar, text="铺满模式:").pack(side="left")
        mode_var = tk.StringVar(value="整屏铺满")
        mode_cb = ttk.Combobox(top_bar, textvariable=mode_var, state="readonly",
                               width=14, values=["整屏铺满", "一屏4窗(2×2)"])
        mode_cb.pack(side="left", padx=(4, 12))

        filter_port_var = tk.BooleanVar(value=True)
        port_chk = ttk.Checkbutton(top_bar, text="智能避让竖屏（不将横屏宽窗发到竖屏）",
                                   variable=filter_port_var)
        port_chk.pack(side="left")

        content_box = ttk.Frame(dlg)
        content_box.pack(fill="both", expand=True, padx=10, pady=4)

        bot_bar = ttk.Frame(dlg)
        bot_bar.pack(fill="x", padx=10, pady=(6, 10))

        state_holder = {}

        def render_rows():
            for child in content_box.winfo_children():
                try:
                    child.destroy()
                except Exception:  # noqa: BLE001
                    pass

            try:
                wins = b.list_target_windows()
            except Exception:  # noqa: BLE001
                wins = []

            win_choices = ["自动（智能匹配）", "不分配此屏"]
            win_map = {}
            for i, w in enumerate(wins):
                hwnd = w.get("hwnd")
                owner = w.get("owner", "")
                name = w.get("name", "")
                cw = w.get("w", 0)
                ch = w.get("h", 0)
                aspect = cw / max(ch, 1) if ch > 0 else 1.0
                tag = "适竖" if aspect < 1.15 else "横宽"
                label = f"#{i + 1} {owner}: {name} ({cw}×{ch} · {tag})"
                win_choices.append(label)
                win_map[label] = hwnd

            is_four_quad = (mode_var.get() == "一屏4窗(2×2)")
            mon_vars = {}

            checked_indices = self._spread_indices()
            target_mons = []
            for i, m in enumerate(self.monitors):
                if not checked_indices or i in checked_indices:
                    target_mons.append((i, m))

            if not target_mons:
                ttk.Label(content_box, text="暂无勾选的显示器，请在主面板勾选屏幕。").pack(pady=20)
                return mon_vars, win_map

            for mon_idx, mon in target_mons:
                wh = getattr(mon, "work_height", mon.height)
                ww = getattr(mon, "work_width", mon.width)
                portrait = (mon.height > mon.width) or (wh > ww)
                lf_title = (f"显示器 {mon_idx + 1}：{self._monitor_display_name(mon)} "
                            f"({mon.width}x{mon.height} · {竖屏 if portrait else 横屏})")
                lf = ttk.LabelFrame(content_box, text=lf_title)
                lf.pack(fill="x", pady=4, padx=2)

                if is_four_quad:
                    quad_grid = ttk.Frame(lf)
                    quad_grid.pack(fill="x", padx=4, pady=4)
                    row_vars = []
                    for pos1, pos2 in (("左上", "右上"), ("左下", "右下")):
                        r_f = ttk.Frame(quad_grid)
                        r_f.pack(fill="x", pady=2)
                        for pos in (pos1, pos2):
                            ttk.Label(r_f, text=f"{pos}:").pack(side="left", padx=(4, 2))
                            v = tk.StringVar(value="自动（智能匹配）")
                            cb = ttk.Combobox(r_f, textvariable=v, state="readonly",
                                              width=22, values=win_choices)
                            cb.pack(side="left", padx=(0, 8))
                            row_vars.append(v)
                    if portrait:
                        ttk.Label(lf, text="⚠️ 提示：竖屏 2×2 四等分较窄，请优先选择纵向窗口",
                                  foreground="#9a5a00").pack(anchor="w", padx=6, pady=(0, 2))
                    mon_vars[mon_idx] = row_vars
                else:
                    r_f = ttk.Frame(lf)
                    r_f.pack(fill="x", padx=4, pady=4)
                    ttk.Label(r_f, text="窗口:").pack(side="left", padx=(4, 2))
                    v = tk.StringVar(value="自动（智能匹配）")
                    cb = ttk.Combobox(r_f, textvariable=v, state="readonly",
                                      width=36, values=win_choices)
                    cb.pack(side="left", padx=4)
                    mon_vars[mon_idx] = v
                    if portrait:
                        ttk.Label(r_f, text="⚠️ 竖屏：宽窗会被压扁，建议留「自动」或选 [适竖] 窗口",
                                  foreground="#9a5a00").pack(side="left", padx=4)

            return mon_vars, win_map

        def refresh():
            mon_vars, win_map = render_rows()
            state_holder["mon_vars"] = mon_vars
            state_holder["win_map"] = win_map

        mode_cb.bind("<<ComboboxSelected>>", lambda e: refresh())
        refresh()

        def apply_manual():
            mon_vars = state_holder.get("mon_vars", {})
            win_map = state_holder.get("win_map", {})
            is_four = (mode_var.get() == "一屏4窗(2×2)")
            mode = "four_quad" if is_four else "max"
            assignments = {}
            for m_idx, v_or_list in mon_vars.items():
                if is_four:
                    hwnds_for_m = []
                    for v in v_or_list:
                        raw = v.get()
                        if raw == "不分配此屏":
                            hwnds_for_m.append("none")
                        elif raw.startswith("自动"):
                            hwnds_for_m.append("auto")
                        else:
                            hwnds_for_m.append(win_map.get(raw, raw))
                    assignments[m_idx] = hwnds_for_m
                else:
                    raw = v_or_list.get()
                    if raw == "不分配此屏":
                        assignments[m_idx] = "none"
                    elif raw.startswith("自动"):
                        assignments[m_idx] = "auto"
                    else:
                        assignments[m_idx] = win_map.get(raw, raw)

            if self.topmost.get():
                try:
                    self.root.attributes("-topmost", False)
                except Exception:  # noqa: BLE001
                    pass
            try:
                done = b.fill_all_monitors(
                    mode=mode,
                    assignments=assignments,
                    filter_portrait=bool(filter_port_var.get()))
            except Exception as e:  # noqa: BLE001
                self.status_var.set(f"手动分配排布失败: {e}")
                return
            finally:
                try:
                    self.root.attributes("-topmost", bool(self.topmost.get()))
                except Exception:  # noqa: BLE001
                    pass

            if done:
                self.status_var.set(f"手动跨屏铺满完成：已排布 {done} 个窗口")
            else:
                self.status_var.set("未排布窗口：未选择有效窗口或被筛选避让")
            try:
                dlg.destroy()
            except Exception:  # noqa: BLE001
                pass

        ttk.Button(bot_bar, text="应用铺满", command=apply_manual).pack(side="left", padx=4)
        ttk.Button(bot_bar, text="刷新窗口", command=refresh).pack(side="left", padx=4)
        ttk.Button(bot_bar, text="关闭", command=dlg.destroy).pack(side="right", padx=4)


    def _toggle_topmost_action(self):
        """切换目标窗口的置顶（always-on-top）状态并反馈。"""
        try:
            res = b.toggle_topmost(use_pinned=True)
        except Exception as e:  # noqa: BLE001
            self.status_var.set(f"置顶切换失败：{e}")
            return
        if res is True:
            self.status_var.set("目标窗口已置顶")
        elif res is False:
            self.status_var.set("目标窗口已取消置顶")
        else:
            self.status_var.set("置顶切换失败：未找到可操作窗口")

    # ---------- 置顶 ----------
    def _apply_topmost(self):
        """应用/取消主窗口置顶。"""
        try:
            self.root.attributes("-topmost", bool(self.topmost.get()))
        except Exception:  # noqa: BLE001
            pass

    # ---------- 辅助功能授权提示 ----------
    def show_accessibility_hint(self):
        """未获得辅助功能授权时，在界面顶部显示引导提示。

        路径每次显示时重算：用户换了 Python 版本或运行方式，要授权的二进制就变了
        （Homebrew 升级 python 是常事），写死只会指错路。
        """
        try:
            path = b.accessibility_responsible_binary()
            if path:
                self._perm_text.set(
                    "未授权「辅助功能」：窗口控制与全局快捷键不可用。\n"
                    "需授权的文件（macOS 按实际运行的进程记账）：\n%s\n"
                    "点「在 Finder 中显示」把它拖进 "
                    "系统设置 → 隐私与安全性 → 辅助功能，再打开右侧开关。"
                    % path)
            else:
                self._perm_text.set(
                    "未授权「辅助功能」：窗口控制与全局快捷键不可用。\n"
                    "请到 系统设置 → 隐私与安全性 → 辅助功能，"
                    "开启本程序后点「已授权/知道了」。")
            self._perm_frame.pack(fill="x", padx=4, pady=(0, 4),
                                  before=self._scroll_area)
        except Exception:  # noqa: BLE001
            pass

    def hide_accessibility_hint(self):
        """关闭授权提示条。"""
        try:
            self._perm_frame.pack_forget()
        except Exception:  # noqa: BLE001
            pass

    def _open_accessibility_settings(self):
        """跳转到系统设置的辅助功能页面。"""
        try:
            b.open_accessibility_settings()
        except Exception:  # noqa: BLE001
            pass

    def _reveal_accessibility_binary(self):
        """在 Finder 中显示出需要授权的那个二进制（选中状态）。

        辅助功能列表支持直接拖入文件，这是最省事的授权路径：比让用户在文件
        选择器里手敲 /opt/homebrew/Cellar/... 一长串路径可靠得多。
        """
        try:
            if not b.accessibility_reveal_binary():
                self.status_var.set("没能打开 Finder，请手动到辅助功能页面添加")
        except Exception:  # noqa: BLE001
            pass

    # ---------- 窗口事件触发器 ----------
    def _build_triggers(self, parent):
        """窗口被移动（或新出现）时自动执行动作。"""
        self._trig_last = {}    # hwnd -> (x, y, w, h) 上次几何快照
        self._trig_fired = {}   # (hwnd, 触发器序号) -> 上次触发时刻（冷却用）
        self._trig_rows = []

        f = ttk.LabelFrame(parent, text="触发器（窗口移动自动触发动作）")
        f.pack(fill="x", padx=6, pady=(4, 8), anchor="n")

        form = ttk.Frame(f)
        form.pack(fill="x", padx=4, pady=2)
        self.trig_field_var = tk.StringVar(value="owner")
        trig_field_cb = ttk.Combobox(form, textvariable=self.trig_field_var, width=6,
                                     state="readonly", values=["owner", "title"])
        trig_field_cb.pack(side="left")
        trig_field_cb.bind("<<ComboboxSelected>>",
                           lambda _e: self._refresh_trigger_pattern_candidates())
        self._tooltip(trig_field_cb,
                      "匹配依据：owner=应用名，title=窗口标题。")
        self.trig_pattern_var = tk.StringVar()
        # 用可编辑下拉框替代纯文本框：下拉列出当前各应用名/标题便于直接选，
        # 也可手动输入（如要匹配尚未打开的窗口）。候选在刷新窗口列表时更新。
        self.trig_pattern_cb = ttk.Combobox(form, textvariable=self.trig_pattern_var,
                                            width=14)
        self.trig_pattern_cb.pack(side="left", padx=2)
        self._tooltip(self.trig_pattern_cb,
                      "要匹配的文字（包含即可）。下拉列出当前应用名可直接选，"
                      "也可手动输入；留空则匹配所有窗口。")
        self.trig_event_var = tk.StringVar(value=triggers.EVENT_LABELS["moved"])
        trig_ev_cb = ttk.Combobox(form, textvariable=self.trig_event_var, width=8,
                                  state="readonly",
                                  values=[triggers.EVENT_LABELS[e] for e in triggers.EVENTS])
        trig_ev_cb.pack(side="left", padx=2)
        self._tooltip(trig_ev_cb,
                      "触发时机：「被移动」= 窗口被拖动后；「新出现」= 窗口刚打开。")
        self.trig_action_var = tk.StringVar(value=triggers.ACTION_LABELS["snap"])
        act_cb = ttk.Combobox(form, textvariable=self.trig_action_var, width=12,
                              state="readonly",
                              values=[triggers.ACTION_LABELS[a] for a in triggers.ACTIONS])
        act_cb.pack(side="left", padx=2)
        act_cb.bind("<<ComboboxSelected>>", self._on_trig_action_change)
        self.trig_param_var = tk.StringVar()
        self.trig_param_cb = ttk.Combobox(form, textvariable=self.trig_param_var,
                                          width=16, state="readonly")
        self.trig_param_cb.pack(side="left", padx=2)
        ttk.Button(form, text="添加", command=self._add_trigger).pack(side="left", padx=2)
        ttk.Button(form, text="删除", command=self._delete_trigger).pack(side="left", padx=2)
        ttk.Button(form, text="启/停", command=self._toggle_trigger).pack(side="left", padx=2)

        ttk.Label(f,
                  text="匹配应用名/标题的窗口「被移动」或「新出现」时自动执行动作。"
                       "与「窗口规则」的分工：规则管新窗口归位，触发器管被移动的窗口。",
                  foreground="#666", wraplength=720, justify="left").pack(anchor="w", padx=4)
        self.trig_list = tk.Listbox(f, height=4, activestyle="none")
        self.trig_list.pack(fill="x", padx=4, pady=2)
        self._refresh_trigger_params()
        self._refresh_trigger_list()
        self._refresh_trigger_pattern_candidates()

    def _on_trig_action_change(self, event=None):
        """动作类型变化时刷新参数候选。"""
        self._refresh_trigger_params()

    def _refresh_trigger_params(self):
        """按当前动作类型刷新参数下拉的候选值与默认选中。"""
        try:
            action = TRIG_ACTION_KEY.get(self.trig_action_var.get(), "snap")
            if action == "snap":
                values = [rules.ZONE_LABELS[z] for z in rules.ZONES]
            elif action == "monitor":
                values = [self._monitor_label(m) for m in (self.monitors or [])]
            elif action == "scenario":
                values = self._scenario_names()
            else:  # rules：无参数
                values = []
            self.trig_param_cb["values"] = values
            if values:
                if self.trig_param_var.get() not in values:
                    self.trig_param_var.set(values[0])
            else:
                self.trig_param_var.set("")
        except Exception:  # noqa: BLE001
            pass

    def _monitor_label(self, mon):
        r"""显示器的可读名。

        优先用户设的别名（F6）；没有别名时回退设备名，但要去掉 Windows 的
        `\\.\DISPLAY2` 前缀——那个设备路径对用户毫无意义，却把下拉框撑到
        截断（实测 `\\.\DISPLAY2` 要 12 个字符宽）。只留 `DISPLAY2` 既
        唯一可辨，又不占多余宽度。
        """
        alias = (self.aliases.get(mon.device_path) or "").strip()
        if alias:
            return alias
        name = getattr(mon, "device_name", None) or mon.device_path
        name = str(name)
        for prefix in ("\\\\.\\", "\\.\\"):
            if name.startswith(prefix):
                return name[len(prefix):]
        return name

    def _scenario_names(self):
        """情景显示名列表。"""
        try:
            return [(scen.get("name") or scenarios.describe(s))
                    for s, scen in sorted(scenarios.list_scenarios().items())]
        except Exception:  # noqa: BLE001
            return []

    def _device_path_by_label(self, label):
        """按显示名反查显示器 device_path。"""
        for m in (self.monitors or []):
            if self._monitor_label(m) == label:
                return m.device_path
        return None

    def _add_trigger(self):
        pattern = (self.trig_pattern_var.get() or "").strip()
        if not pattern:
            self.status_var.set("请先填写匹配关键词")
            return
        action = TRIG_ACTION_KEY.get(self.trig_action_var.get(), "snap")
        label = self.trig_param_var.get()
        if action == "snap":
            param = ZONE_KEY.get(label, "full")
        elif action == "monitor":
            param = self._device_path_by_label(label) or ""
        elif action == "scenario":
            param = self._signature_by_name(label) or ""
        else:  # rules
            param = ""
        if action in ("monitor", "scenario") and not param:
            self.status_var.set("请先选择有效的目标（显示器 / 情景）")
            return
        triggers.add_trigger({
            "enabled": True,
            "field": self.trig_field_var.get(),
            "pattern": pattern,
            "regex": False,
            "event": TRIG_EVENT_KEY.get(self.trig_event_var.get(), "moved"),
            "action": action,
            "param": param,
        })
        self._refresh_trigger_list()
        self.status_var.set(f"已添加触发器：{pattern}")

    def _delete_trigger(self):
        idx = self._selected_index(self.trig_list)
        if idx is None:
            self.status_var.set("请先在触发器列表中选中一条")
            return
        triggers.delete_trigger(idx)
        self._refresh_trigger_list()
        self.status_var.set("已删除该触发器")

    def _toggle_trigger(self):
        idx = self._selected_index(self.trig_list)
        if idx is None:
            self.status_var.set("请先在触发器列表中选中一条")
            return
        triggers.toggle_trigger(idx)
        self._refresh_trigger_list()
        self.status_var.set("已切换该触发器的启用状态")

    def _trigger_param_label(self, t):
        """把触发器参数（内部值）转成可读文本。"""
        action, param = t.get("action"), t.get("param") or ""
        if action == "snap":
            return rules.ZONE_LABELS.get(param, param)
        if action == "monitor":
            for m in (self.monitors or []):
                if m.device_path == param:
                    return self._monitor_label(m)
            return param
        if action == "scenario":
            try:
                scen = scenarios.get(param)
                if scen:
                    return scen.get("name") or scenarios.describe(param)
            except Exception:  # noqa: BLE001
                pass
            return param
        return ""

    def _refresh_trigger_list(self):
        self._trig_rows = []
        try:
            self.trig_list.delete(0, "end")
            for t in triggers.list_triggers():
                label = (f'{t.get("pattern")} · '
                         f'{triggers.EVENT_LABELS.get(t.get("event"), t.get("event"))} → '
                         f'{triggers.ACTION_LABELS.get(t.get("action"), t.get("action"))}'
                         f' {self._trigger_param_label(t)}')
                if not t.get("enabled", True):
                    label += "  [停用]"
                self.trig_list.insert("end", label)
                self._trig_rows.append(t)
        except Exception:  # noqa: BLE001
            pass

    def _check_triggers(self, wins):
        """窗口移动 / 出现时执行触发器动作（复用规则轮询的同一次枚举结果）。"""
        items = [t for t in triggers.list_triggers() if t.get("enabled", True)]
        if not items:
            return
        last = getattr(self, "_trig_last", None) or {}
        fired = getattr(self, "_trig_fired", None) or {}
        if not last:
            # 首次只记录快照：否则会把已经打开的所有窗口当成「新出现」全触发一遍
            self._trig_last = {w.get("hwnd"): (w.get("x"), w.get("y"),
                                               w.get("w"), w.get("h"))
                               for w in wins or []}
            return
        now = time.monotonic()
        snapshot = {}
        for w in wins or []:
            hwnd = w.get("hwnd")
            geo = (w.get("x"), w.get("y"), w.get("w"), w.get("h"))
            snapshot[hwnd] = geo
            prev = last.get(hwnd)
            moved = triggers.is_moved(prev, geo)
            created = prev is None
            for i, t in enumerate(items):
                event = t.get("event", "moved")
                if event == "moved" and not moved:
                    continue
                if event == "created" and not created:
                    continue
                if not triggers.match(t, w):
                    continue
                key = (hwnd, i)
                if now - fired.get(key, 0) < triggers.COOLDOWN_SEC:
                    continue  # 冷却中：避免动作自身造成的位移反复触发
                fired[key] = now
                self._run_trigger_action(t, w)
                break  # 一个窗口一次轮询只执行首个命中的触发器
        self._trig_last = snapshot
        self._trig_fired = fired

    def _run_trigger_action(self, t, win):
        """执行触发器动作。"""
        action = t.get("action", "snap")
        try:
            if action == "snap":
                mon = triggers.monitor_of_window(self.monitors, win)
                if mon is None:
                    return
                zone = t.get("param") or "full"
                rect = rules.zone_rect(mon, zone)
                b.set_window_rect(win["hwnd"], rect[0], rect[1], rect[2], rect[3],
                                  activate=False)
                self.status_var.set(
                    f'触发器：已吸附窗口到「{rules.ZONE_LABELS.get(zone, zone)}」')
            elif action == "monitor":
                mon = rules.find_monitor(self.monitors, t.get("param"))
                if mon is None:
                    return
                b.move_to_monitor(win["hwnd"], mon)
                self.status_var.set("触发器：已把窗口移到目标显示器")
            elif action == "scenario":
                sig = t.get("param")
                if not scenarios.get(sig):
                    # 情景不存在时不能报"已套用"，那是误导
                    self.status_var.set(
                        f"触发器：情景不存在（{scenarios.describe(sig)}）")
                elif self._apply_scenario_by_signature(sig):
                    self.status_var.set("触发器：已套用情景")
                else:
                    # 情景存在但壁纸方案/布局都被删了：实际什么都没套用
                    self.status_var.set(
                        "触发器：情景无可用预设（壁纸方案/布局可能已被删除）")
            elif action == "rules":
                self._apply_rules_now()
        except Exception:  # noqa: BLE001
            pass

    # ---------- 多屏任务栏 ----------
    def _build_taskbar(self, parent):
        """每块显示器一个细条：列出该屏窗口，可点击激活、◀ ▶ 移到相邻屏。"""
        s = settings.load()
        enabled = bool(s.get("taskbar_enabled", False))
        position = s.get("taskbar_position", "底部")
        self.taskbar_enabled_var = tk.BooleanVar(value=enabled)
        self.taskbar_pos_var = tk.StringVar(
            value=position if position in TASKBAR_POS else "底部")
        self._taskbar = None
        self._taskbar_job = None

        f = ttk.LabelFrame(parent, text="多屏任务栏")
        f.pack(fill="x", padx=6, pady=(4, 8), anchor="n")
        tb_cb = ttk.Checkbutton(f, text="启用（每块显示器显示一条窗口列表）",
                                variable=self.taskbar_enabled_var,
                                command=self._taskbar_toggle)
        tb_cb.pack(anchor="w", padx=4, pady=2)
        self._tooltip(
            tb_cb,
            "勾选后，每块显示器边缘各显示一条该屏的窗口列表，"
            "点窗口名可直接把它提到最前。")
        row = ttk.Frame(f)
        row.pack(fill="x", padx=4, pady=2)
        ttk.Label(row, text="位置:").pack(side="left")
        pos_cb = ttk.Combobox(row, textvariable=self.taskbar_pos_var, width=6,
                              state="readonly", values=list(TASKBAR_POS))
        pos_cb.pack(side="left", padx=2)
        self._tooltip(pos_cb, "任务栏贴在屏幕的底部还是顶部。")
        hint_lbl = ttk.Label(
            row, text="点窗口名激活；◀ ▶ 把选中窗口移到相邻显示器",
            foreground="#666")
        hint_lbl.pack(side="left", padx=8)
        self._tooltip(
            hint_lbl,
            "任务栏用法：点窗口名把它激活到最前；点 ◀ ▶ 箭头把该窗口"
            "移到相邻的显示器。")
        if enabled:
            self._taskbar_toggle()
        # 轮询刷新（仅启用时才真正枚举窗口）
        self.root.after(3000, self._poll_taskbar)

    def _taskbar_toggle(self):
        """启用 / 停用任务栏，并把偏好写入设置。"""
        enabled = self.taskbar_enabled_var.get()
        st = settings.load()
        st["taskbar_enabled"] = enabled
        st["taskbar_position"] = self.taskbar_pos_var.get()
        settings.save(st)
        if not enabled:
            if self._taskbar is not None:
                self._taskbar.destroy()
                self._taskbar = None
            self.status_var.set("多屏任务栏已停用")
        else:
            self._ensure_taskbar()
            self.status_var.set("多屏任务栏已启用（列出窗口需辅助功能授权）")
        try:
            self.refresh_monitors()
        except Exception:  # noqa: BLE001
            pass

    def _ensure_taskbar(self):
        """确保任务栏实例存在并可见。"""
        if self._taskbar is None:
            self._taskbar = taskbar.TaskBar(
                self.root, on_focus=self._taskbar_focus, on_move=self._taskbar_move,
                position=TASKBAR_POS.get(self.taskbar_pos_var.get(), "bottom"))
        self._taskbar.set_position(TASKBAR_POS.get(self.taskbar_pos_var.get(), "bottom"))
        self._taskbar.show()

    def _poll_taskbar(self):
        """主线程轮询：刷新多屏任务栏（仅启用时才枚举窗口，避免无谓开销）。"""
        self._taskbar_job = None
        try:
            if (getattr(self, "taskbar_enabled_var", None) is not None
                    and self.taskbar_enabled_var.get()):
                self._ensure_taskbar()
                self._taskbar.refresh(self.monitors, b.list_target_windows())
        except Exception:  # noqa: BLE001
            pass
        self.root.after(3000, self._poll_taskbar)

    def _taskbar_focus(self, win):
        """激活任务栏上点击的窗口（沿用原几何，仅前置）。"""
        try:
            b.set_window_rect(win["hwnd"], win["x"], win["y"], win["w"], win["h"],
                              activate=True)
        except Exception:  # noqa: BLE001
            pass

    def _taskbar_move(self, win, target_mon):
        """把窗口移到相邻显示器。"""
        try:
            b.move_to_monitor(win["hwnd"], target_mon)
            self.status_var.set("已移动窗口到其他显示器（可用「撤销」还原）")
        except Exception:  # noqa: BLE001
            self.status_var.set("移动窗口失败")

    # ---------- 上手建议卡片 ----------
    def _build_getting_started(self, parent):
        """常用页底部的动态「上手建议」卡：仅在未授权 / 单屏时显示。"""
        self._gs_frame = ttk.LabelFrame(parent, text="上手建议")
        self._gs_card_registered = False

        self._gs_text = tk.StringVar(value="")
        # 摘要/全文两套显示：只有需要用户处理（未授权 / 单屏）时才整卡显示，
        # 把窗口工具、四宫格这些核心操作留在首屏。
        # _gs_brief_var / _gs_expanded 必须在这里建——_refresh_getting_started
        # 在构造末尾就会读它们。
        self._gs_brief_var = tk.StringVar(value="")
        self._gs_expanded = True
        self._gs_label = ttk.Label(self._gs_frame, textvariable=self._gs_text,
                                   wraplength=720, justify="left")
        self._gs_brief = ttk.Label(self._gs_frame,
                                   textvariable=self._gs_brief_var,
                                   wraplength=720, justify="left",
                                   foreground="#666666", cursor="hand2")
        self._gs_brief.bind("<Button-1>",
                            lambda _e: self._toggle_getting_started())
        self._gs_label.pack(fill="x", padx=8, pady=(4, 2), anchor="w")

        btn_row = ttk.Frame(self._gs_frame)
        btn_row.pack(fill="x", padx=8, pady=(0, 6))
        ttk.Button(btn_row, text="刷新状态",
                   command=self._refresh_getting_started).pack(side="left", padx=4)
        ttk.Button(btn_row, text="去授权辅助功能",
                   command=self._open_accessibility_settings).pack(side="left", padx=4)
        ttk.Button(btn_row, text="收起",
                   command=lambda: self._gs_frame.pack_forget()).pack(side="left", padx=4)

    def _toggle_getting_started(self):
        """在上手建议的摘要/全文之间切换（点摘要行即可展开）。"""
        self._gs_expanded = not self._gs_expanded
        if self._gs_expanded:
            self._gs_brief.pack_forget()
            self._gs_label.pack(fill="x", padx=8, pady=(4, 2), anchor="w")
        else:
            self._gs_label.pack_forget()
            self._gs_brief.pack(fill="x", padx=8, pady=(4, 2), anchor="w")

        self._refresh_getting_started()

    def _refresh_getting_started(self):
        """根据辅助功能授权状态与显示器数量，动态给出实用建议。"""
        parent = self._tab_common
        try:
            trusted = b.is_accessibility_trusted()
        except Exception:  # noqa: BLE001
            trusted = False
        n = len(self.monitors or [])
        lines = []
        if b.IS_MAC and not trusted:
            lines.append("• 尚未授权「辅助功能」：窗口控制、全局快捷键、拖拽吸附会静默失效。"
                         "点「去授权辅助功能」，在系统设置中开启本程序后点「刷新状态」。")
        if n <= 1:
            lines.append("• 当前仅 1 块显示器：情景(F2)、拖拽吸附(F3)、窗口规则(F5) 的多屏效果"
                         "需在多屏真机验证；UI 与配置读写均可正常使用。")
        if not lines:
            lines.append("• 环境就绪（已授权、多屏）。三步上手：")
            lines.append("  F6 给显示器起别名 → F2 绑定当前组合的情景（壁纸+布局）→ F5 加窗口规则自动归位。")
            lines.append("  F3 拖拽吸附 + ⌘⌥/Ctrl+Alt+Z 撤销误移动；F8 导出设置以便换机备份。")
        else:
            lines.append("• 通用建议：F6 起别名 → F2 建情景 → F5 加规则；F3 拖拽吸附 + 撤销；F8 备份设置。")
        self._gs_text.set("\n".join(lines))
        # 需要用户处理的状态（未授权 / 单屏）默认展开全文，其余只留摘要
        needs_attention = (b.IS_MAC and not trusted) or n <= 1
        brief = ("环境就绪：已授权、多屏。三步上手 F6 起别名 -> F2 建情景 "
                 "-> F5 加规则（点此展开详情）")
        if needs_attention:
            brief = lines[0].split("：")[0] + "（点此展开详情）"
        self._gs_brief_var.set(brief)
        try:
            if b.IS_MAC and not trusted:
                color = "#a15c00"
            elif n <= 1:
                color = "#1a6bb3"
            else:
                color = "#1f7a1f"
            self._gs_label.configure(foreground=color)
        except Exception:  # noqa: BLE001
            pass
        if needs_attention != self._gs_expanded:
            self._toggle_getting_started()
        # 环境就绪时整卡隐藏，不占版面；需要处理时显示在常用页底部
        if needs_attention:
            self._gs_frame.pack(fill="x", padx=6, pady=(4, 8), anchor="n")
        else:
            self._gs_frame.pack_forget()
        if needs_attention and not self._gs_card_registered:
            self._card_frames[(parent, "上手建议")] = self._gs_frame
            self._gs_card_registered = True

    def _keep_front_after(self, cmd):
        """包装窗口操作：执行后重新置顶，避免被激活的目标窗口盖住。"""
        def run():
            try:
                cmd()
            finally:
                self._keep_front()
        return run

    def _keep_front(self):
        """操作后保持主窗口可见。

        按钮已改用 activate=False，目标窗口不会被激活到最前，本窗口自然保持在
        前面；因此默认无需常驻置顶，仅勾选时才强制浮动。
        """
        try:
            if self.topmost.get():
                self.root.attributes("-topmost", True)
            else:
                self.root.attributes("-topmost", False)
                self.root.lift()
        except Exception:  # noqa: BLE001
            pass

    def _build_profiles(self, parent):
        f = ttk.LabelFrame(parent, text="壁纸方案")
        f.pack(fill="x", padx=6, pady=3)
        top = ttk.Frame(f)
        top.pack(fill="x", pady=4)
        self.profile_name = tk.StringVar()
        ttk.Label(top, text="名称:").pack(side="left")
        ttk.Entry(top, textvariable=self.profile_name, width=15).pack(side="left", padx=4)
        ttk.Button(top, text="保存当前", command=self.save_profile).pack(side="left", padx=3)
        self.profile_var = tk.StringVar()
        self.profile_combo = ttk.Combobox(top, textvariable=self.profile_var, width=15, state="readonly")
        self.profile_combo.pack(side="left", padx=4)
        ttk.Button(top, text="应用", command=self.apply_profile).pack(side="left", padx=3)
        ttk.Button(top, text="删除", command=self.delete_profile).pack(side="left", padx=3)
        self._refresh_profile_list()

    # ---------- 窗口布局方案 ----------
    def _build_layouts(self, parent):
        f = ttk.LabelFrame(parent, text="窗口布局方案")
        f.pack(fill="x", padx=6, pady=3)
        ttk.Label(
            f,
            text="保存当前所有窗口的位置/大小，之后一键还原（按「应用::窗口」匹配，"
                 "标题变化会自动按应用名兜底）。方案会记下保存时的显示器配置，"
                 "显示器数量或排列变化后应用会先提示。",
            justify="left", wraplength=620,
        ).pack(anchor="w", padx=4, pady=(0, 4))
        row = ttk.Frame(f)
        row.pack(fill="x", padx=4, pady=4)
        ttk.Label(row, text="方案:").pack(side="left")
        self.layout_var = tk.StringVar()
        self.layout_cb = ttk.Combobox(row, textvariable=self.layout_var,
                                      state="readonly", width=26)
        self.layout_cb.pack(side="left", padx=4, fill="x", expand=True)
        ttk.Button(row, text="保存当前…", command=self._save_layout).pack(side="left", padx=2)
        ttk.Button(row, text="应用", command=self._apply_layout).pack(side="left", padx=2)
        ttk.Button(row, text="删除", command=self._delete_layout).pack(side="left", padx=2)
        self._refresh_layout_list()

    def _refresh_layout_list(self):
        names = layouts.list_layouts()
        self.layout_cb["values"] = names
        if names and self.layout_var.get() not in names:
            self.layout_var.set(names[0])
        elif not names:
            self.layout_var.set("")
        self._sync_scenario_options()

    def _save_layout(self):
        wins = b.list_target_windows()
        if not wins:
            messagebox.showwarning("提示", "当前没有可保存的窗口")
            return
        name = simpledialog.askstring("保存布局", "方案名称：", parent=self.root)
        if not name:
            return
        data = []
        for w in wins:
            item = {"hwnd": w["hwnd"], "owner": w["owner"], "name": w["name"],
                    "x": w["x"], "y": w["y"], "w": w["w"], "h": w["h"]}
            # 记下窗口在所在屏工作区上的相对框：屏幕组合变化后还原时按
            # 比例重映射（Moom 的 Relative Frame 思路），不再一换屏就错位
            try:
                wl, wt, ww, wh = screen_math.best_work_for_rect(
                    list(self.monitors or []), w["x"], w["y"], w["w"], w["h"])
                item["rel"] = [round(v, 6) for v in screen_math.normalize_to_work(
                    w["x"], w["y"], w["w"], w["h"], wl, wt, ww, wh)]
            except Exception:  # noqa: BLE001
                pass
            data.append(item)
        # 同时存分辨率指纹与显示器 UUID：指纹用于「配置整体变化」的粗判，
        # UUID 用于精确认出「这块屏还是原来那块」（两台同分辨率也能区分）。
        layouts.save_layout(name, data,
                            monitor_sig=self._monitor_signature(),
                            monitor_uuids=screen_math.display_uuids(
                                list(self.monitors or [])))
        self._refresh_layout_list()
        self.layout_var.set(name)
        s = settings.load()
        s["last_layout"] = name
        settings.save(s)
        self.status_var.set(f"已保存布局：{name}（{len(data)} 个窗口）")

    def _layout_monitor_changed(self, name):
        """布局保存时的显示器配置是否与当前不同（老方案无指纹时返回 False）。"""
        saved = layouts.monitor_signature(name)
        if not saved:
            return False
        try:
            current = self._monitor_signature() or ()
            return (tuple(tuple(item) for item in saved)
                    != tuple(tuple(item) for item in current))
        except Exception:  # noqa: BLE001
            return False

    def _layout_uuid_matched(self, name):
        """按显示器 UUID 判断「保存时的屏现在是否都还在」。

        返回 (matched, saved, current)：
          matched=True 表示每块保存过的屏都能按 UUID 找到，可以按绝对坐标
          精确还原——这是 UUID 绑定比分辨率指纹强的地方：两台同为 1920x1080
          的屏换个位置，指纹说「变了」，UUID 说「还是那两块」。
        保存时没有 UUID（老方案 / 非 macOS）时 matched=False。
        """
        saved = layouts.monitor_uuids(name)
        if not saved:
            return (False, None, None)
        current = screen_math.display_uuids(list(self.monitors or []))
        if not current:
            return (False, saved, None)
        cur_by_uuid = {v: k for k, v in current.items()}
        for _path, u in saved.items():
            if u not in cur_by_uuid:
                return (False, saved, current)
        return (True, saved, current)

    def _apply_layout(self):
        self._apply_layout_by_name(self.layout_var.get())

    def _apply_layout_by_name(self, name, silent=False):
        """还原指定布局。silent=True（如情景自动套用）时不弹窗，仅更新状态栏。"""
        if not name:
            if not silent:
                messagebox.showwarning("提示", "请先选择或保存一个布局方案")
            return False
        layout = layouts.load_layout(name)
        if not layout:
            if not silent:
                messagebox.showwarning("提示", f"布局方案不存在：{name}")
            return False
        # 显示器配置变了（数量/分辨率/相对位置）时：老布局（没记相对框）才提示
        # 并继续按绝对坐标还原；新布局按相对框重映射到新屏，自适应不再错位。
        monitors_now = list(self.monitors or [])
        if self._layout_monitor_changed(name):
            layouts.apply_relative_frames(name, monitors_now)
        # UUID 能对上时按绝对坐标还原（最精确）；对不上才走相对框重映射。
        uuid_ok, _saved_u, _cur_u = self._layout_uuid_matched(name)
        has_rel = any(isinstance(w.get("rel"), (list, tuple)) and len(w.get("rel")) == 4
                      for w in layout.get("windows", [])
                      if isinstance(w, dict))
        changed = self._layout_monitor_changed(name)
        if changed and not has_rel and not uuid_ok:
            if not silent:
                self.show()   # 托盘触发时主窗口可能已隐藏，弹窗前先亮出来
                if not messagebox.askyesno(
                        "显示器配置已变化",
                        f"布局「{name}」保存时的显示器配置与当前不一致"
                        "（数量 / 分辨率 / 相对位置已变），\n"
                        "还原后窗口位置可能不在预期的屏幕上。\n\n仍要继续吗？"):
                    self.status_var.set("已取消：显示器配置与布局保存时不一致")
                    return False
        if changed and uuid_ok and not silent:
            # 指纹变了但 UUID 对得上：不弹警告，按绝对坐标还原
            self.status_var.set(
                f"布局「{name}」：显示器排列有变，但 UUID 匹配，按原坐标还原")
        ok, miss = 0, 0
        current = {w["hwnd"]: w["owner"] for w in b.list_target_windows()}
        # 标题宽松匹配要用「窗口名」而不是应用名，单独取一份
        cur_names = {w["hwnd"]: (w.get("name") or "")
                     for w in b.list_target_windows()}
        adapt_n = 0
        fuzzy_n = 0
        for item in layout["windows"]:
            hwnd = item["hwnd"]
            # 精确匹配；否则按应用名兜底（窗口标题可能已变化）
            target = hwnd if hwnd in current else next(
                (h for h, o in current.items() if o == item["owner"]), None)
            # 应用名兜底仍可能选错：同一 App 开多个窗口时第一个不一定是保存的
            # 那个。加一层标题宽松匹配（Rectangle Pro 的 lenientMatch /
            # TitleMatchingMode）：标题变了但实词还在，也能认出来。
            # 整数句柄（Windows）拆不出「应用::窗口」结构：应用名/窗口名改取
            # 布局里存的 owner/name。以前这里直接 split，Windows 上一还原
            # 布局就 AttributeError，整条链路静默死掉。
            if isinstance(hwnd, int):
                hwnd_app = item.get("owner") or ""
                hwnd_title = item.get("name") or ""
            else:
                hwnd_app, _, hwnd_title = str(hwnd).partition("::")
            if isinstance(target, int):
                picked_app = current.get(target)
            elif target:
                picked_app = str(target).split("::", 1)[0]
            else:
                picked_app = None
            if not target or picked_app != hwnd_app:
                same_app = [(h, cur_name.get(h) or "")
                            for h, cur_name in cur_names.items()
                            if cur_name and hwnd_title
                            and (current.get(h) if isinstance(h, int)
                                 else str(h).split("::", 1)[0]) == hwnd_app]
                if same_app:
                    cand_h, mode, score = title_match.best_candidate(
                        hwnd_title, same_app)
                    if cand_h and (not target or cand_h != target
                                   or mode == "exact"):
                        target = cand_h
                        fuzzy_n += 1
            # 匹配不上时按邻近度兜底：窗口标题全变了但还开着，也能按
            # 「当前哪个窗口离这个格子最近」归位（Moom 的 Proximity 匹配思路）
            if not target:
                target = self._nearest_layout_window(item, current)
            if not target:
                miss += 1
                continue
            try:
                tx, ty, tw, th = item["x"], item["y"], item["w"], item["h"]
                rel = item.get("rel")
                if (self._layout_monitor_changed(name)
                        and isinstance(rel, (list, tuple)) and len(rel) == 4
                        and monitors_now):
                    wl, wt, ww, wh = screen_math.best_work_for_rect(
                        monitors_now, tx, ty, tw, th)
                    tx, ty, tw, th = screen_math.denormalize_to_work(
                        rel, wl, wt, ww, wh)
                    tx, ty, tw, th = screen_math.clamp_to_work(
                        tx, ty, tw, th, wl, wt, ww, wh)
                    adapt_n += 1
                b.set_window_rect(target, tx, ty, tw, th, activate=False)
                ok += 1
            except Exception:  # noqa: BLE001
                miss += 1
        s = settings.load()
        s["last_layout"] = name
        settings.save(s)
        status = f"已还原布局「{name}」：成功 {ok}，未找到 {miss}"
        if adapt_n:
            status += f"，按比例重映射 {adapt_n} 个（显示器配置已变化）"
        if fuzzy_n:
            status += f"，其中 {fuzzy_n} 个按标题宽松匹配认出"
        self.status_var.set(status)
        if silent:
            return True
        if miss:
            messagebox.showinfo(
                "完成",
                f"布局「{name}」还原完成：成功 {ok} 个，未找到 {miss} 个"
                "（窗口可能已关闭或标题已变）。")
        else:
            messagebox.showinfo("完成", f"布局「{name}」已全部还原（{ok} 个窗口）")
        return True

    def _nearest_layout_window(self, item, current):
        """布局格没匹配到窗口时，按中心点距离取最近的未占用窗口（邻近度兜底）。"""
        try:
            tx = item["x"] + item["w"] // 2
            ty = item["y"] + item["h"] // 2
        except Exception:  # noqa: BLE001
            return None
        best, best_d = None, None
        wins = {w["hwnd"]: w for w in b.list_target_windows()
                if w["hwnd"] in current and w.get("x") is not None}
        for h, w in wins.items():
            try:
                d = ((w["x"] + w["w"] // 2 - tx) ** 2
                     + (w["y"] + w["h"] // 2 - ty) ** 2)
            except Exception:  # noqa: BLE001
                continue
            if best_d is None or d < best_d:
                best, best_d = h, d
        return best

    def _delete_layout(self):
        name = self.layout_var.get()
        if not name:
            messagebox.showwarning("提示", "请先选择要删除的布局方案")
            return
        if not messagebox.askyesno("确认", f"删除布局方案「{name}」？"):
            return
        layouts.delete_layout(name)
        self._refresh_layout_list()
        self.status_var.set(f"已删除布局：{name}")

    def _build_hotkeys(self, parent):
        f = ttk.LabelFrame(parent, text="全局快捷键")
        f.pack(fill="x", padx=6, pady=3)
        # 修饰键按平台可选：macOS 习惯 ⌘⌥，Windows 习惯 Ctrl+Alt
        is_mac = sys.platform.startswith("darwin")
        self._mod_options = (
            ["⌘⌥ (Cmd+Option)", "⌃⌥ (Ctrl+Option)"] if is_mac
            else ["Ctrl+Alt", "Ctrl+Win"]
        )
        self._mod_value_map = {
            "⌘⌥ (Cmd+Option)": "cmd+alt",
            "⌃⌥ (Ctrl+Option)": "ctrl+alt",
            "Ctrl+Alt": "ctrl+alt",
            "Ctrl+Win": "ctrl+win",
        }
        self._mod_symbol = {
            "⌘⌥ (Cmd+Option)": "⌘⌥",
            "⌃⌥ (Ctrl+Option)": "⌃⌥",
            "Ctrl+Alt": "Ctrl+Alt",
            "Ctrl+Win": "Ctrl+Win",
        }
        cur_val = self.hk_mods_var.get()
        cur_label = next((k for k, v in self._mod_value_map.items() if v == cur_val),
                         self._mod_options[0])
        self.hk_mod_label = tk.StringVar(value=cur_label)
        self.hk_info = ttk.Label(f, text=self._hk_help_text(cur_label), justify="left")
        self.hk_info.pack(anchor="w", padx=4)
        hk_row = ttk.Frame(f)
        hk_row.pack(anchor="w", padx=4, pady=4)
        ttk.Label(hk_row, text="修饰键:").pack(side="left")
        ttk.OptionMenu(
            hk_row, self.hk_mod_label, cur_label, *self._mod_options,
            command=self._on_hk_mod_change,
        ).pack(side="left", padx=(4, 8))
        ttk.Checkbutton(hk_row, text="启用全局快捷键", variable=self.hk_enabled,
                        command=self._toggle_hk).pack(side="left")

    def _build_autostart(self, parent):
        f = ttk.LabelFrame(parent, text="启动选项")
        f.pack(fill="x", padx=6, pady=3)
        ttk.Checkbutton(f, text="开机自动启动", variable=self.autostart_var,
                        command=self._toggle_autostart).pack(anchor="w", padx=4, pady=2)
        # 静默启动：自启命令带 --minimized，开机后只进托盘不弹主窗口
        self.autostart_min_var = tk.BooleanVar(value=autostart.is_minimized())
        ttk.Checkbutton(f, text="开机自启时最小化到托盘（静默启动）",
                        variable=self.autostart_min_var,
                        command=self._toggle_autostart).pack(anchor="w", padx=4, pady=2)
        # 托盘面板可以自己关掉；这里提供一键找回，不用重启程序
        ttk.Button(f, text="显示快速面板",
                   command=self._show_quick_panel).pack(anchor="w", padx=4, pady=2)
        # Dock 自动隐藏是 macOS 的系统偏好。它会影响 NSScreen.visibleFrame，
        # 所以切换成功后要刷新显示器工作区；状态以系统读回值为准。
        if getattr(b, "IS_MAC", False):
            current = b.dock_autohide_get()
            self._dock_autohide_last = current
            self.dock_autohide_var = tk.BooleanVar(value=bool(current))
            row = ttk.Frame(f)
            row.pack(fill="x", padx=4, pady=2)
            self.dock_autohide_cb = ttk.Checkbutton(
                row, text="自动隐藏 Dock 栏", variable=self.dock_autohide_var,
                command=self._on_dock_autohide_change)
            self.dock_autohide_cb.pack(side="left")
            self._tooltip(
                self.dock_autohide_cb,
                "勾选后 Dock 只在鼠标移到屏幕边缘时出现，屏幕底部可以留给窗口。"
                "这是 macOS 系统设置，关闭本程序后仍会保持。")
            ttk.Label(
                row, text="鼠标移到屏幕边缘时显示",
                foreground="#666666").pack(side="left", padx=(8, 0))
            self._dock_autohide_status = tk.StringVar(
                value="" if current is not None else "系统状态读取失败，可勾选后重试")
            ttk.Label(
                row, textvariable=self._dock_autohide_status,
                foreground="#555555").pack(side="left", padx=(8, 0))

    def _on_dock_autohide_change(self):
        """切换 macOS Dock 自动隐藏；失败时回到系统实际状态。"""
        wanted = bool(self.dock_autohide_var.get())
        self._dock_autohide_status.set("正在设置…")
        try:
            ok, text = b.dock_autohide_set(wanted)
        except Exception as e:  # noqa: BLE001
            ok, text = False, f"设置 Dock 自动隐藏失败：{e}"

        if ok:
            self._dock_autohide_last = wanted
            self.dock_autohide_var.set(wanted)
            self._dock_autohide_status.set(text)
            # 自动隐藏会改变 macOS 的工作区边界，分屏计算必须用新值。
            try:
                self.refresh_monitors()
            except Exception as e:  # noqa: BLE001
                text = f"{text}（显示器刷新失败：{e}）"
            self.status_var.set(text)
            return

        # 写入可能已经成功、只是重启或复验失败。优先显示系统真实状态，
        # 读不到时才退回切换前的值，避免勾选框和系统设置互相矛盾。
        actual = b.dock_autohide_get()
        if actual is None:
            actual = bool(self._dock_autohide_last)
        self._dock_autohide_last = actual
        self.dock_autohide_var.set(actual)
        self._dock_autohide_status.set(text)
        self.status_var.set(text)
        messagebox.showerror("隐藏 Dock 栏失败", text)

    def _build_power_guard(self, parent):
        """省电守护 + Dock 弹出速度。两者都会改变系统/用户行为，默认全关。"""
        f = ttk.LabelFrame(parent, text="省电守护 / Dock 速度")
        f.pack(fill="x", padx=6, pady=3)
        s = settings.load()
        self._power_throttle = False
        self._power_last_check = 0.0
        self._power_decision = None
        self._power_status_var = tk.StringVar(value="省电守护：关闭")
        self._power_enabled = tk.BooleanVar(
            value=bool(s.get("power_guard_enabled", False)))

        row = ttk.Frame(f)
        row.pack(fill="x", padx=4, pady=2)
        ttk.Checkbutton(
            row, text="低电量 / 过热时暂停壁纸轮换、降低窗口轮询频率",
            variable=self._power_enabled,
            command=self._on_power_guard_toggle).pack(side="left")
        ttk.Label(f, textvariable=self._power_status_var, foreground="#555",
                  wraplength=620, justify="left").pack(anchor="w", padx=4)
        ttk.Label(
            f,
            text="判据：电量 ≤ 20% 且未接电，或系统热状态达到「严重」。读不到数据时"
                 "显示「状态未知」，不会误停功能；不动防休眠档位。",
            wraplength=620, justify="left").pack(anchor="w", padx=4, pady=(0, 4))

        drow = ttk.Frame(f)
        drow.pack(fill="x", padx=4, pady=2)
        ttk.Label(drow, text="Dock 弹出速度:").pack(side="left")
        labels = [power_guard.DOCK_PRESET_LABELS[n]
                  for n in power_guard.DOCK_PRESETS]
        current = s.get("dock_speed_preset", power_guard.DEFAULT_PRESET)
        if current not in power_guard.DOCK_PRESETS:
            current = power_guard.DEFAULT_PRESET
        self._dock_preset_var = tk.StringVar(
            value=power_guard.DOCK_PRESET_LABELS[current])
        self._dock_preset_cb = ttk.Combobox(
            drow, textvariable=self._dock_preset_var, state="readonly",
            width=28, values=labels)
        self._dock_preset_cb.pack(side="left", padx=4)
        ttk.Button(drow, text="应用",
                   command=self._on_dock_speed_apply).pack(side="left", padx=2)
        ttk.Button(drow, text="恢复系统默认",
                   command=self._on_dock_speed_restore).pack(side="left", padx=2)
        self._dock_status_var = tk.StringVar(value="")
        ttk.Label(f, textvariable=self._dock_status_var, foreground="#555",
                  wraplength=620, justify="left").pack(anchor="w", padx=4, pady=(0, 2))
        ttk.Label(
            f,
            text="修改的是 macOS 全局 Dock 偏好并会重启 Dock（图标会闪一下）。"
                 "应用前自动备份原值；「恢复系统默认」按备份还原。",
            wraplength=620, justify="left").pack(anchor="w", padx=4, pady=(0, 2))
        if self._power_enabled.get():
            self._power_guard_tick()

    def _on_power_guard_toggle(self):
        s = settings.load()
        s["power_guard_enabled"] = bool(self._power_enabled.get())
        settings.save(s)
        if not s["power_guard_enabled"]:
            self._power_throttle = False
            self._power_decision = None
            self._power_status_var.set("省电守护：已关闭")
        else:
            self._power_last_check = 0.0
            self._power_guard_tick()

    def _power_guard_tick(self):
        """低频（30s）读系统状态；返回是否收手。关闭时零系统调用。"""
        if not getattr(self, "_power_enabled", None) or not self._power_enabled.get():
            return False
        now = time.monotonic()
        if self._power_decision is not None and now - self._power_last_check < 30.0:
            return self._power_throttle
        self._power_last_check = now
        snap = power_guard.collect_snapshot()
        decision = power_guard.evaluate(snap)
        previous = self._power_throttle
        self._power_decision = decision
        self._power_throttle = decision.throttle
        self._power_status_var.set(decision.summary())
        if decision.throttle != previous:
            logger.info("省电守护状态变化: %s", decision.summary())
        return decision.throttle

    def _dock_preset_name(self):
        for name, label in power_guard.DOCK_PRESET_LABELS.items():
            if label == self._dock_preset_var.get():
                return name
        return power_guard.DEFAULT_PRESET

    def _on_dock_speed_apply(self):
        name = self._dock_preset_name()
        if name == power_guard.DEFAULT_PRESET:
            self._on_dock_speed_restore()
            return
        if not messagebox.askyesno(
                "修改 Dock 偏好",
                "这会写入 macOS 全局 Dock 设置并重启 Dock（图标会闪一下）。\n\n"
                "应用前会保存原值，随时可用「恢复系统默认」还原。继续吗？"):
            return
        ok, detail, backup = power_guard.apply_preset(name)
        if ok and isinstance(backup, dict):
            s = settings.load()
            s["dock_speed_backup"] = backup
            s["dock_speed_preset"] = name
            settings.save(s)
        self._dock_status_var.set(detail)
        if not ok:
            messagebox.showwarning("未能应用 Dock 速度", detail)

    def _on_dock_speed_restore(self):
        s = settings.load()
        backup = s.get("dock_speed_backup")
        if not isinstance(backup, dict):
            self._dock_status_var.set("没有本程序保存的原值备份，未改动系统")
            return
        ok, detail = power_guard.restore(backup)
        if ok:
            s["dock_speed_backup"] = None
            s["dock_speed_preset"] = power_guard.DEFAULT_PRESET
            settings.save(s)
            self._dock_preset_var.set(
                power_guard.DOCK_PRESET_LABELS[power_guard.DEFAULT_PRESET])
        self._dock_status_var.set(detail)

    def _build_keep_awake(self, parent):
        """防休眠（复刻 LayoutKeeper 的 KeepAwake）：合盖/拔电/锁屏时继续干活。"""
        f = ttk.LabelFrame(parent, text="防休眠")
        f.pack(fill="x", padx=6, pady=3)
        ttk.Label(
            f,
            text="让 Mac 在合盖、拔电源、锁屏时也不睡眠，挂下载 / 跑长任务 / 当看板时有用。"
                 "前三档只持本程序的电源断言，退出即失效；最后一档会改系统级设置"
                 "（需管理员授权，退出时自动还原）。",
            justify="left", wraplength=620,
        ).pack(anchor="w", padx=4, pady=(0, 4))
        row = ttk.Frame(f)
        row.pack(fill="x", padx=4, pady=2)
        ttk.Label(row, text="模式:").pack(side="left")
        self.keep_awake_var = tk.StringVar(
            value=settings.load().get("keep_awake_mode", keep_awake.DEFAULT_MODE))
        # 候选顺序按 keep_awake.MODES（关闭 → 息屏 → 常亮 → 合盖）
        self.keep_awake_cb = ttk.Combobox(
            row, textvariable=self.keep_awake_var, state="readonly", width=16,
            values=[keep_awake.MODE_LABELS[m] for m in keep_awake.MODES])
        self.keep_awake_cb.pack(side="left", padx=4)
        self.keep_awake_cb.bind(
            "<<ComboboxSelected>>", lambda *_a: self._on_keep_awake_change())
        self._keep_awake_status = tk.StringVar(value="")
        ttk.Label(row, textvariable=self._keep_awake_status,
                  foreground="#0a5", wraplength=420,
                  justify="left").pack(side="left", padx=6, fill="x", expand=True)
        ttk.Button(row, text="立即生效", command=self._on_keep_awake_change,
                   ).pack(side="right", padx=2)
        ttk.Button(row, text="全部释放", command=self._keep_awake_release,
                   ).pack(side="right", padx=2)
        # 当前状态一行：持有哪些断言、是否合盖、系统级是否已改
        self._keep_awake_detail = tk.StringVar(value="")
        ttk.Label(f, textvariable=self._keep_awake_detail, foreground="#555",
                  wraplength=620, justify="left").pack(anchor="w", padx=4, pady=(0, 2))
        self._refresh_keep_awake_status()

    def _keep_awake_mode_from_label(self, label):
        for m in keep_awake.MODES:
            if keep_awake.MODE_LABELS[m] == label:
                return m
        return keep_awake.DEFAULT_MODE

    def _on_keep_awake_change(self):
        """切模式并立即套用（不等到重启）。"""
        mode = self._keep_awake_mode_from_label(self.keep_awake_var.get())
        # 合盖档会改系统级设置：先说明白再授权，别让用户被突如其来的授权框吓到
        allow_prompt = True
        if mode == keep_awake.MODE_CLAMSHELL:
            self.show()
            if not messagebox.askyesno(
                    "合盖断电也不眠",
                    "这一档会设置系统级「禁止睡眠」（pmset -a disablesleep 1），"
                    "需要管理员授权。\n\n"
                    "· 生效后：合盖、拔电源、拔显示器都不会睡\n"
                    "· 退出本程序时会自动还原成原状\n"
                    "· 发热与耗电会明显增加，长时间无人看管不建议开\n\n"
                    "要继续吗？"):
                # 用户取消：退回上一档，不静默改成 off
                prev = settings.load().get("keep_awake_mode",
                                           keep_awake.DEFAULT_MODE)
                self.keep_awake_var.set(
                    keep_awake.MODE_LABELS.get(prev, keep_awake.MODE_LABELS[keep_awake.DEFAULT_MODE]))
                self._refresh_keep_awake_status()
                return
        ok, text, detail = b.keep_awake_apply(mode, allow_prompt=allow_prompt)
        s = settings.load()
        s["keep_awake_mode"] = mode
        settings.save(s)
        self._keep_awake_status.set(text)
        self._refresh_keep_awake_status()
        if not ok:
            # 没生效要说清缺什么，不能只显示一个「失败」
            self.status_var.set(text)

    def _keep_awake_release(self):
        b.keep_awake_release()
        self.keep_awake_var.set(keep_awake.MODE_LABELS[keep_awake.MODE_OFF])
        s = settings.load()
        s["keep_awake_mode"] = keep_awake.MODE_OFF
        settings.save(s)
        self._refresh_keep_awake_status()
        self.status_var.set("防休眠已全部释放")

    def _refresh_keep_awake_status(self):
        """刷新模式下拉与状态说明（含合盖 / 系统级是否已改）。"""
        cur = settings.load().get("keep_awake_mode", keep_awake.DEFAULT_MODE)
        if cur in keep_awake.MODES:
            self.keep_awake_var.set(keep_awake.MODE_LABELS[cur])
        snap = b.keep_awake_snapshot()
        bits = []
        held = snap.get("held") or []
        if keep_awake.IS_WIN:
            # Windows 侧没有「断言/合盖」那套概念：靠 SetThreadExecutionState
            # 的执行标志顶着，文案要说人话，别让用户看到 macOS 的术语。
            bits.append("持标志 %d 个" % len(held) if held else "未持标志")
        else:
            bits.append("持断言 %d 个" % len(held) if held else "未持断言")
            if keep_awake.has_lid() is False:
                bits.append("本机无盖子")
            else:
                cl = snap.get("clamshell")
                bits.append("合盖中" if cl else ("盖子合上状态:开" if cl is False else "盖子状态未知"))
        if snap.get("sleep_disabled"):
            if keep_awake.IS_WIN:
                bits.append("合盖动作=不采取任何操作" + ("（本程序改的，退出还原）" if snap.get("owns_disablesleep") else "（非本程序改的，退出不会还原）"))
            else:
                bits.append("系统级禁止睡眠已开启" + ("（本程序设的）" if snap.get("owns_disablesleep") else "（非本程序设的，退出不会还原）"))
        self._keep_awake_detail.set(" · ".join(bits))
        if not self._keep_awake_status.get():
            hint = keep_awake.MODE_HINTS.get(cur, "")
            self._keep_awake_status.set(hint)

    def _toggle_autostart(self):
        try:
            autostart.set_enabled(self.autostart_var.get(),
                                  minimized=self.autostart_min_var.get())
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("错误", f"设置开机自启失败:\n{e}")
            self.autostart_var.set(autostart.is_enabled())
            self.autostart_min_var.set(autostart.is_minimized())

    # ---------- 配置备份 ----------
    def _build_backup(self, parent):
        f = ttk.LabelFrame(parent, text="配置备份")
        f.pack(fill="x", padx=6, pady=3)
        ttk.Label(
            f,
            text="导出 / 恢复窗口布局、壁纸方案和偏好；换机或重装后导入即可"
                 "（同名覆盖，其它保留）。",
            justify="left", wraplength=620,
        ).pack(anchor="w", padx=4, pady=(0, 4))
        row = ttk.Frame(f)
        row.pack(fill="x", padx=4, pady=4)
        ttk.Button(row, text="导出配置…", command=self._export_config).pack(side="left", padx=2)
        ttk.Button(row, text="导入配置…", command=self._import_config).pack(side="left", padx=2)
        # 全量 zip 备份：settings/profiles/layouts 原样打包，导入整体覆盖
        row2 = ttk.Frame(f)
        row2.pack(fill="x", padx=4, pady=4)
        ttk.Button(row2, text="导出完整备份…",
                   command=self._export_settings).pack(side="left", padx=2)
        ttk.Button(row2, text="导入完整备份…",
                   command=self._import_settings).pack(side="left", padx=2)
        ttk.Label(row2, text="打包全部配置文件，导入时整体覆盖",
                  foreground="#666666").pack(side="left", padx=6)

    def _export_config(self):
        path = filedialog.asksaveasfilename(
            title="导出配置", defaultextension=".json",
            initialfile="multimon-config.json",
            filetypes=[("JSON", "*.json")])
        if not path:
            return
        try:
            n_layouts, n_profiles = config_io.collect_and_write(path)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("错误", f"导出配置失败:\n{e}")
            return
        self.status_var.set(
            f"已导出配置：{n_layouts} 个窗口布局 / {n_profiles} 个壁纸方案")
        messagebox.showinfo(
            "完成",
            f"已导出到：\n{path}\n\n"
            f"窗口布局 {n_layouts} 个，壁纸方案 {n_profiles} 个。")

    def _import_config(self):
        path = filedialog.askopenfilename(
            title="导入配置", filetypes=[("JSON", "*.json")])
        if not path:
            return
        if not messagebox.askyesno(
                "确认", "导入会把备份里的方案合并到当前配置（同名覆盖），继续吗？"):
            return
        try:
            n_settings, n_layouts, n_profiles = config_io.read_and_restore(path)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("错误", f"导入配置失败:\n{e}")
            return
        self._refresh_layout_list()
        self._refresh_profile_list()
        self._reload_settings_into_ui()
        self.status_var.set(
            f"已导入配置：{n_layouts} 个布局 / {n_profiles} 个壁纸方案")
        messagebox.showinfo(
            "完成",
            "配置已导入并合并：\n"
            f"· 窗口布局 {n_layouts} 个\n"
            f"· 壁纸方案 {n_profiles} 个\n"
            f"· 偏好项 {n_settings} 项\n\n"
            "开机自启属于系统设置，不随备份迁移；全局快捷键开关如已变化，"
            "取消再勾选「启用全局快捷键」即可立即生效。")

    def _reload_settings_into_ui(self):
        """导入配置后把受影响的控件同步成新值。"""
        s = settings.load()
        try:
            self.hk_enabled.set(bool(s.get("hk_enabled", self.hk_enabled.get())))
            self.watch_enabled.set(bool(s.get("watch_displays", self.watch_enabled.get())))
            self.auto_apply_watch.set(
                bool(s.get("watch_auto_apply", self.auto_apply_watch.get())))
            self._toggle_display_watch()
        except Exception:  # noqa: BLE001
            pass

    # ---------- 显示器热插拔 ----------
    def _show_quick_panel(self):
        """重新打开常驻的托盘快速面板（隐藏后从设置页一键找回）。"""
        try:
            t = b.tray.TrayIcon()
            t.create(None, "多屏管理器")
            if getattr(t, "proc", None) is not None:
                b.windows.register_own_pid(t.proc.pid)
            self.status_var.set("快速面板已打开")
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("错误", f"打开快速面板失败:\n{e}")

    def _export_settings(self):
        """全量 zip 备份：settings/profiles/layouts 原样打包。"""
        p = filedialog.asksaveasfilename(
            defaultextension=".zip", filetypes=[("配置包", "*.zip")],
            title="导出配置")
        if not p:
            return
        try:
            out = settings.export_all(p)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("错误", f"导出失败:\n{e}")
            return
        if out:
            messagebox.showinfo("完成", f"配置已导出到:\n{out}")
            self.status_var.set("已导出配置")
        else:
            messagebox.showwarning("提示", "当前没有可导出的配置文件")

    def _import_settings(self):
        """全量 zip 恢复：导入整体覆盖，原配置自动备份。"""
        p = filedialog.askopenfilename(
            filetypes=[("配置包", "*.zip")], title="导入配置")
        if not p:
            return
        if not messagebox.askyesno("确认",
                                   "导入将覆盖当前配置（原配置会自动备份）。继续？"):
            return
        try:
            ok, msg = settings.import_all(p)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("错误", f"导入失败:\n{e}")
            return
        if ok:
            self.aliases = settings.load().get("monitor_aliases", {})
            self.refresh_monitors()
            self._refresh_profile_list()
            self.status_var.set("已导入配置")
            messagebox.showinfo("完成", msg)
        else:
            messagebox.showerror("错误", msg)

    def _build_display_watch(self, parent):
        f = ttk.LabelFrame(parent, text="显示器热插拔")
        f.pack(fill="x", padx=6, pady=3)
        self.watch_enabled = tk.BooleanVar(
            value=bool(settings.load().get("watch_displays", True)))
        self.auto_apply_watch = tk.BooleanVar(
            value=bool(settings.load().get("watch_auto_apply", False)))
        ttk.Checkbutton(f, text="显示器增减/重排时自动刷新列表",
                        variable=self.watch_enabled,
                        command=self._toggle_display_watch).pack(anchor="w", padx=4, pady=2)
        ttk.Checkbutton(f, text="并自动重应用上次使用的壁纸方案",
                        variable=self.auto_apply_watch,
                        command=self._save_watch_prefs).pack(anchor="w", padx=4, pady=2)
        # 插拔归位（LayoutKeeper 的 reconnect restore）：拔/插副屏后把窗口送回
        # 它原来所在的那块屏。原先「显示器变了」只有刷新列表 + 情景两条路，
        # 窗口会被 macOS 顺手搬到主屏，用户得自己一个个拖回去。
        self.rehome_var = tk.BooleanVar(
            value=bool(settings.load().get("rehome_enabled", True)))
        ttk.Checkbutton(f, text="显示器变化后把窗口送回原来所在的屏（插拔归位）",
                        variable=self.rehome_var,
                        command=self._save_rehome_prefs).pack(anchor="w", padx=4, pady=2)
        self.rehome_mode_var = tk.StringVar(
            value=settings.load().get("rehome_mode", rehome.DEFAULT_MODE))
        mode_row = ttk.Frame(f)
        mode_row.pack(fill="x", padx=4, pady=2)
        ttk.Label(mode_row, text="归位方式:").pack(side="left")
        ttk.OptionMenu(mode_row, self.rehome_mode_var,
                       self.rehome_mode_var.get(),
                       *self._rehome_mode_labels(),
                       command=lambda *_a: self._save_rehome_prefs()).pack(
                           side="left", padx=(4, 6))
        # 按钮必须单独占一行：状态标签带 fill="x" + expand=True，同行的右侧按钮
        # 会被挤到容器外——packer 不映射它们，用户看到的就是「按钮建了但点了
        # 没反应」（本项目历史上多次出现同一类 packer 故障）。
        self._rehome_status = tk.StringVar(value="")
        ttk.Label(mode_row, textvariable=self._rehome_status,
                  foreground="#0a5").pack(side="left", fill="x", expand=True)
        btn_row = ttk.Frame(f)
        btn_row.pack(fill="x", padx=4, pady=(0, 2))
        ttk.Button(btn_row, text="立即归位",
                   command=self._rehome_now).pack(side="left", padx=2)
        ttk.Button(btn_row, text="每屏设置…",
                   command=self._rehome_per_monitor).pack(side="left", padx=2)
        ttk.Button(btn_row, text="暂停 1 小时",
                   command=self._rehome_pause).pack(side="left", padx=2)
        self._toggle_display_watch()

    def _save_watch_prefs(self):
        s = settings.load()
        s["watch_displays"] = self.watch_enabled.get()
        s["watch_auto_apply"] = self.auto_apply_watch.get()
        settings.save(s)

    # ---------- 插拔归位（LayoutKeeper 的 reconnect restore）----------
    _REHOME_MODE_TEXT = {"off": "关闭", "ask": "先询问", "auto": "自动"}

    def _rehome_mode_labels(self):
        """界面选项（含当前值，避免 OptionMenu 初始值不在列表里而不显示）。"""
        vals = list(rehome.MODES)
        cur = self.rehome_mode_var.get() if hasattr(self, "rehome_mode_var") else ""
        if cur and cur not in vals:
            vals.insert(0, cur)
        return [self._REHOME_MODE_TEXT.get(v, v) for v in vals]

    def _save_rehome_prefs(self, *_a):
        s = settings.load()
        s["rehome_enabled"] = bool(self.rehome_var.get())
        s["rehome_mode"] = self.rehome_mode_var.get()
        settings.save(s)

    def _rehome_label_for(self, mode):
        return self._REHOME_MODE_TEXT.get(mode, mode)

    def _rehome_screen_names(self):
        """当前屏的 {key: 显示名}，用于每屏设置列表。"""
        out = {}
        try:
            ms = b.enum_monitors(force=True)
        except Exception:  # noqa: BLE001
            return out
        for m in ms:
            k = b.rehome_monitor_key(m)
            if k:
                out[k] = self._monitor_display_name(m) or m.device_name or k
        return out

    def _rehome_wanted(self):
        """归位是否启用（开关 + 全局模式不是 off）。"""
        return bool(getattr(self, "rehome_var", None)
                    and self.rehome_var.get()
                    and self.rehome_mode_var.get() != rehome.MODE_OFF)

    def _rehome_capture_now(self):
        """采集一次「每块屏上有哪些窗口」；失败静默（采集不该打断正常流程）。"""
        try:
            b.rehome_capture(list(self.monitors or []), b.list_target_windows())
        except Exception:  # noqa: BLE001
            pass

    def _rehome_on_display_change(self, removed_keys, added_keys):
        """显示器指纹变化后的归位处理（由 _handle_display_change 调用）。

        LayoutKeeper 的 ReconnectWatch 用「屏 key 与上次稳定态不同」触发；这里
        同样：拔掉的屏先把采集记录冻结（它上面的窗口此刻还在主屏上，再不记就
        晚了），插回的屏算出归位计划，再按策略机决定自动搬、先问、还是不动。
        """
        if not getattr(self, "rehome_var", None) or not self.rehome_var.get():
            return
        try:
            if removed_keys:
                n = b.rehome_freeze(list(self.monitors or []), removed_keys)
                if n:
                    self._rehome_status.set(
                        f"已记录 {n} 块拔出屏的窗口（插回时归位）")
            rows = b.rehome_plan(list(self.monitors or []), added_keys or removed_keys)
        except Exception as e:  # noqa: BLE001
            self._rehome_status.set(f"归位准备失败：{e}")
            return
        if not rows:
            return
        text = b.rehome_summary(rows)
        # 每屏模式优先于全局（LayoutKeeper 的 ReconnectPolicy 语义）：用户在
        # 「每屏设置」里给某块屏选了「永不归位」，就一直生效。取计划里第一块
        # 有窗口的屏当代表——一次插拔通常只动一块屏，多块屏时逐块判更准。
        modes = b.rehome_per_monitor_modes()
        per_key = None
        for r in rows:
            if r.get("wins"):
                per_key = r.get("key")
                break
        action = b.rehome_policy_action(
            self.rehome_mode_var.get(),
            modes.get(per_key) if per_key else None,
            b.rehome_paused_until())
        if action == "off":
            self._rehome_status.set(f"归位已关闭（{text}）")
            return
        if action == "paused":
            self._rehome_status.set(f"归位已暂停（{text}）")
            return
        if action == "ask":
            self.show()
            if not messagebox.askyesno(
                    "插拔归位",
                    f"检测到显示器变化，可以{text}。\n\n现在归位吗？"
                    "（选「否」仅这次不搬；可在「每屏设置」里改为永不归位）"):
                self._rehome_status.set(f"已跳过本次归位（{text}）")
                return
        self._rehome_run(rows)

    def _rehome_run(self, rows):
        """执行归位计划并如实报告。"""
        try:
            ok, detail = b.rehome_apply(
                rows, b.set_window_rect, activate=False)
        except Exception as e:  # noqa: BLE001
            self._rehome_status.set(f"归位失败：{e}")
            return
        remapped = [d for d in detail if d.get("where") in ("remapped", "fallback")]
        text = b.rehome_summary(rows)
        msg = f"归位完成：成功 {ok} 个"
        if remapped:
            msg += f"；其中 {len(remapped)} 个的原屏已不在，已按比例落到现存屏"
        failed = [d for d in detail if not d.get("ok")]
        if failed:
            msg += f"；失败 {len(failed)} 个（{failed[0].get('err', '')[:40]}）"
        self._rehome_status.set(f"{msg}（{text}）")
        # 归位成功后清掉冻结记录：下次拔屏重新采集，避免拿着几小时前的旧记录
        # 反复搬窗。
        b.rehome_clear_frozen([r.get("key") for r in rows])
        self.refresh_monitors()

    def _rehome_now(self):
        """手动「立即归位」：按当前记录把窗口送回各自的原屏。"""
        rows = b.rehome_plan(list(self.monitors or []), None)
        if not rows:
            messagebox.showinfo("提示", "当前没有可归位的记录（先正常使用一会儿，"
                                        "程序会记下每块屏上有哪些窗口）")
            return
        self._rehome_run(rows)

    def _rehome_pause(self):
        b.rehome_pause(60)
        self._rehome_status.set("归位已暂停 1 小时")

    def _rehome_per_monitor(self):
        """每屏归位模式（LayoutKeeper 的 MonitorPreferences.restore）。"""
        win = tk.Toplevel(self.root)
        win.title("每屏归位设置")
        win.transient(self.root)
        names = self._rehome_screen_names()
        known = b.rehome_known_screens()
        modes = b.rehome_per_monitor_modes()
        rows = []
        for k in sorted(set(list(names.keys()) + list(known.keys()))):
            info = known.get(k) or {}
            label = names.get(k) or info.get("name") or k
            res = info.get("res", "?")
            rows.append((k, f"{label}（{res}）", info.get("frozen", False)))
        ttk.Label(win, text="给某块屏单独选归位方式（优先于全局设置）：",
                  justify="left").pack(anchor="w", padx=8, pady=(8, 4))
        box = ttk.Frame(win)
        box.pack(fill="both", expand=True, padx=8, pady=4)
        vars_ = {}
        for k, label, frozen in rows:
            r = ttk.Frame(box)
            r.pack(fill="x", pady=2)
            ttk.Label(r, text=label, width=34).pack(side="left")
            v = tk.StringVar(value=modes.get(k, "跟随全局"))
            cb = ttk.Combobox(r, textvariable=v, width=10, state="readonly",
                              values=["跟随全局", "关闭", "先询问", "自动"])
            cb.pack(side="left", padx=4)
            vars_[k] = v
            if frozen:
                ttk.Label(r, text="有冻结记录", foreground="#a15c00").pack(side="left")
        ttk.Button(win, text="保存", command=lambda: self._rehome_save_modes(
            vars_, win)).pack(pady=8)

    def _rehome_save_modes(self, vars_, win):
        n = 0
        for k, v in vars_.items():
            want = v.get()
            mode = None if want == "跟随全局" else {
                "关闭": rehome.MODE_OFF, "先询问": rehome.MODE_ASK,
                "自动": rehome.MODE_AUTO}.get(want)
            if b.rehome_set_mode(k, mode):
                n += 1
        win.destroy()
        self._rehome_status.set(f"已保存 {n} 块屏的归位方式")

    def _toggle_display_watch(self):
        self._save_watch_prefs()
        if self.watch_enabled.get():
            if self._display_poll_id is None:
                self._last_mon_sig = self._monitor_signature()
                self._display_poll_id = self.root.after(1500, self._poll_display)
            # 插拔归位的持续采集：与显示器轮询同一开关。LayoutKeeper 是
            # 「外接屏插着且稳定时就一直记录」，这里同样持续记，拔屏那一刻
            # 才有东西可冻结（只在拔屏时才采集就晚了——屏一拔，它上面的
            # 窗口已经被 macOS 搬到主屏，再也分不出原来在哪块屏）。
            if self._rehome_cap_id is None and self._rehome_wanted():
                self._rehome_cap_id = self.root.after(5000, self._poll_rehome_capture)
        else:
            if self._display_poll_id is not None:
                try:
                    self.root.after_cancel(self._display_poll_id)
                except Exception:  # noqa: BLE001
                    pass
                self._display_poll_id = None
            if self._rehome_cap_id is not None:
                try:
                    self.root.after_cancel(self._rehome_cap_id)
                except Exception:  # noqa: BLE001
                    pass
                self._rehome_cap_id = None

    def _poll_rehome_capture(self):
        """每 5s 采集一次「每块屏上有哪些窗口」（归位的依据）。"""
        self._rehome_cap_id = None
        try:
            if self._rehome_wanted():
                b.rehome_capture(list(self.monitors or []), b.list_target_windows())
        except Exception:  # noqa: BLE001
            pass
        if self._rehome_wanted():
            self._rehome_cap_id = self.root.after(5000, self._poll_rehome_capture)

    def _monitor_signature(self):
        """生成当前显示器配置的指纹，用于检测热插拔/重排。"""
        try:
            ms = b.enum_monitors(force=True)
        except Exception:  # noqa: BLE001
            return None
        return tuple(sorted(
            (m.width, m.height, m.left, m.top, bool(m.is_primary)) for m in ms))

    def _poll_display(self):
        """主线程轮询：显示器配置变化则刷新（不依赖后台 CFRunLoop，避免 GIL 崩溃）。"""
        # 两个开关任一开着都要继续轮询：「自动刷新列表」管 UI 刷新，「插拔归位」
        # 管窗口归位。早先这里只在 watch_enabled 开着时跑，用户关掉刷新列表却想
        # 要归位时，轮询整体停摆，归位永远不会触发（点了没效果）。
        if not (self.watch_enabled.get() or self._rehome_wanted()):
            self._display_poll_id = None
            return
        try:
            sig = self._monitor_signature()
            if sig is not None and sig != self._last_mon_sig:
                self._last_mon_sig = sig
                # 插拔后屏幕配置往往还要再变几次（分辨率握手、主屏切换）。
                # Moom 唤醒恢复的做法是先等屏稳定再套布局（standing by for
                # additional displays）；这里同样延迟 2.5s，签名再变就重排
                # 等待，稳定在同一个签名后才真正套用情景/布局。
                self._pending_mon_sig = sig
                if self._display_settle_id is not None:
                    try:
                        self.root.after_cancel(self._display_settle_id)
                    except Exception:  # noqa: BLE001
                        pass
                self._display_settle_id = self.root.after(
                    2500, self._apply_display_change_if_settled)
        except Exception:  # noqa: BLE001
            pass
        if self.watch_enabled.get() or self._rehome_wanted():
            self._display_poll_id = self.root.after(1500, self._poll_display)

    def _apply_display_change_if_settled(self):
        """延迟到期且签名未再变化时才处理显示器变化（等待配置稳定）。"""
        self._display_settle_id = None
        if not (self.watch_enabled.get() or self._rehome_wanted()):
            self._pending_mon_sig = None
            return
        try:
            sig = self._monitor_signature()
        except Exception:  # noqa: BLE001
            sig = None
        if sig is not None and sig != self._pending_mon_sig:
            # 等待期间配置又变了：重置等待窗口，避免在中间态上套布局
            self._pending_mon_sig = sig
            self._display_settle_id = self.root.after(
                2500, self._apply_display_change_if_settled)
            return
        self._pending_mon_sig = None
        self._handle_display_change()

    def _handle_display_change(self):
        """显示器配置变化后：刷新列表，并按当前组合套用匹配情景（F2）。

        优先级：① 匹配到且开启自动应用的情景 → 套用；② 旧的"重应用上次壁纸方案"；
        ③ 仅刷新列表。

        另外单独走插拔归位（LayoutKeeper 的 reconnect restore）：把窗口送回
        它原来所在的屏。与情景是两件事——情景换的是壁纸 + 整套布局，归位只动
        「原本在拔掉/插回那块屏上的窗口」，不动其它屏。
        """
        # 指纹必须**先**算：refresh_monitors() 会把 self.monitors 换成新枚举结果，
        # 拔掉的那块屏从列表里消失，再算就算不出「拔了哪块」。
        # 另外不能拿 self._last_mon_sig 当 old：_poll_display 在检测到变化的那一
        # 刻就把它改成了新签名（为了重排等待），到这里两者已经相等，diff 永远是空
        # ——归位因此从未触发过。用 _pending_mon_sig（= 检测到的那次签名）才拿得到
        # 真正的前一态；极少数路径它为空时退回 _last_mon_sig。
        old_sig = self._pending_mon_sig or self._last_mon_sig
        # 读完后就地清掉：若本次又检测到新的插拔，_poll_display 会重新写入；
        # 不清的话下一次 _handle_display_change 会拿着同一个旧签名再 diff 一次。
        self._pending_mon_sig = None
        self.refresh_monitors()
        try:
            removed, added = b.rehome_fingerprint_diff(
                old_sig, b.rehome_fingerprint(self.monitors))
        except Exception:  # noqa: BLE001
            removed, added = [], []
        # 采集要在 refresh 之后做：self.monitors 刚更新，窗口也还在原处
        self._rehome_capture_now()
        if removed or added:
            self._rehome_on_display_change(removed, added)
        try:
            self._refresh_scenario_ui()
        except Exception:  # noqa: BLE001
            pass
        if getattr(self, "scen_auto", None) is not None and self.scen_auto.get():
            try:
                _sig, scen = scenarios.match(self.monitors)
            except Exception:  # noqa: BLE001
                scen = None
            if scen and scen.get("auto_apply", True):
                applied = self._apply_scenario(_sig, scen, silent=True)
                if applied:
                    self.status_var.set(
                        f"检测到显示器变化：已套用情景「{scen.get('name')}」"
                        f"（{' + '.join(applied)}）")
                    return
        name = settings.load().get("last_wallpaper_profile")
        if self.auto_apply_watch.get() and name and profiles.load_profiles().get(name):
            try:
                profiles.apply_profile(name)
                self.status_var.set(f"检测到显示器变化：已刷新并重应用方案「{name}」")
            except Exception as e:  # noqa: BLE001
                self.status_var.set(f"检测到显示器变化：已刷新（重应用失败：{e}）")
        else:
            self.status_var.set("检测到显示器变化：已刷新显示器列表")

    # ---------- 情景模式（F2）----------
    def _sync_scenario_options(self):
        """同步情景分区"壁纸方案/布局"下拉候选（构建早期属性未就绪时静默忽略）。"""
        try:
            self.scen_profile_cb["values"] = list(profiles.load_profiles().keys())
            self.scen_layout_cb["values"] = layouts.list_layouts()
        except Exception:  # noqa: BLE001
            pass

    def _build_scenarios(self, parent):
        f = ttk.LabelFrame(parent, text="情景模式（按显示器组合自动套用）")
        f.pack(fill="x", padx=6, pady=3)
        ttk.Label(
            f,
            text="把「壁纸方案 + 窗口布局」绑定到一组显示器；插拔或重排后自动套用对应情景。",
            justify="left", wraplength=620,
        ).pack(anchor="w", padx=4, pady=(0, 4))

        self._scenario_sig_var = tk.StringVar()
        cur = ttk.Frame(f)
        cur.pack(fill="x", padx=4, pady=2)
        ttk.Label(cur, text="当前组合:").pack(side="left")
        ttk.Label(cur, textvariable=self._scenario_sig_var,
                  foreground="#0a5").pack(side="left", padx=4)

        bind_row = ttk.Frame(f)
        bind_row.pack(fill="x", padx=4, pady=2)
        ttk.Label(bind_row, text="壁纸方案:").pack(side="left")
        self.scen_profile_var = tk.StringVar()
        self.scen_profile_cb = ttk.Combobox(
            bind_row, textvariable=self.scen_profile_var, width=14, state="readonly")
        self.scen_profile_cb.pack(side="left", padx=4)
        ttk.Label(bind_row, text="布局:").pack(side="left")
        self.scen_layout_var = tk.StringVar()
        self.scen_layout_cb = ttk.Combobox(
            bind_row, textvariable=self.scen_layout_var, width=14, state="readonly")
        self.scen_layout_cb.pack(side="left", padx=4)
        ttk.Button(bind_row, text="绑定当前组合",
                   command=self._bind_scenario).pack(side="left", padx=3)

        row = ttk.Frame(f)
        row.pack(fill="x", padx=4, pady=2)
        self.scen_list = tk.Listbox(row, height=4, activestyle="none")
        self.scen_list.pack(side="left", fill="x", expand=True)
        btns = ttk.Frame(row)
        btns.pack(side="left", padx=4, fill="y")
        ttk.Button(btns, text="应用", command=self._apply_scenario_selected).pack(fill="x", pady=1)
        ttk.Button(btns, text="删除", command=self._delete_scenario).pack(fill="x", pady=1)

        self.scen_auto = tk.BooleanVar(
            value=bool(settings.load().get("scenario_auto_apply", True)))
        ttk.Checkbutton(f, text="显示器变化时自动套用匹配情景",
                        variable=self.scen_auto,
                        command=self._save_scenario_prefs).pack(anchor="w", padx=4, pady=2)

        # ---- 定时套用：到点自动套用指定情景（每天一次）----
        tf = ttk.Frame(f)
        tf.pack(fill="x", padx=4, pady=(2, 2))
        ttk.Label(tf, text="定时套用").pack(side="left")
        self.scen_time_sig_var = tk.StringVar()
        self.scen_time_sig_cb = ttk.Combobox(tf, textvariable=self.scen_time_sig_var,
                                             width=18, state="readonly")
        self.scen_time_sig_cb.pack(side="left", padx=2)
        self.scen_time_var = tk.StringVar(value="09:00")
        ttk.Entry(tf, textvariable=self.scen_time_var, width=6).pack(side="left", padx=2)
        ttk.Button(tf, text="添加", command=self._add_scenario_time).pack(side="left", padx=2)
        ttk.Button(tf, text="删除", command=self._delete_scenario_time).pack(side="left", padx=2)

        ttk.Label(f, text="到点自动套用对应情景（每天一次，时间格式 HH:MM）",
                  foreground="#666").pack(anchor="w", padx=4)
        self.scen_time_list = tk.Listbox(f, height=3, activestyle="none")
        self.scen_time_list.pack(fill="x", padx=4, pady=2)
        self._refresh_scenario_ui()

    def _save_scenario_prefs(self):
        s = settings.load()
        s["scenario_auto_apply"] = self.scen_auto.get()
        settings.save(s)

    def _current_signature(self):
        """当前显示器组合签名：优先用已枚举结果，避免重复拉起 system_profiler。"""
        ms = getattr(self, "monitors", None) or []
        if not ms:
            try:
                ms = b.enum_monitors(force=True)
            except Exception:  # noqa: BLE001
                ms = []
        return scenarios.monitors_signature(ms)

    def _refresh_scenario_ui(self):
        """刷新"当前组合"文本、下拉候选与已绑定情景列表。"""
        sig = self._current_signature()
        try:
            self._scenario_sig_var.set(scenarios.describe(sig))
        except Exception:  # noqa: BLE001
            pass
        self._sync_scenario_options()
        self.scen_list.delete(0, "end")
        self._scen_rows = []
        for s, scen in sorted(scenarios.list_scenarios().items()):
            bits = []
            if scen.get("profile"):
                bits.append(f"壁纸「{scen['profile']}」")
            if scen.get("layout"):
                bits.append(f"布局「{scen['layout']}」")
            label = f"{scen.get('name') or scenarios.describe(s)}  →  " + (
                " + ".join(bits) if bits else "（未绑定预设）")
            if not scen.get("auto_apply", True):
                label += "  [手动]"
            if s == sig:
                label = "★ " + label
            self.scen_list.insert("end", label)
            self._scen_rows.append(s)
        self._refresh_scenario_time_ui()

    def _refresh_scenario_time_ui(self):
        """刷新"定时套用"的情景下拉候选与已设定列表。"""
        try:
            sigs = scenarios.list_scenarios()
            names = [(scen.get("name") or scenarios.describe(s))
                     for _s, scen in sorted(sigs.items())]
            self.scen_time_sig_cb["values"] = names
            if names and self.scen_time_sig_var.get() not in names:
                self.scen_time_sig_var.set(names[0])
        except Exception:  # noqa: BLE001
            pass
        self._scen_time_rows = []
        try:
            self.scen_time_list.delete(0, "end")
            for t in scenarios.list_time_triggers():
                sig = t.get("signature")
                scen = scenarios.get(sig)
                if scen:
                    label = scen.get("name") or scenarios.describe(sig)
                else:
                    label = sig or "?"
                if not t.get("enabled", True):
                    label += "  [停用]"
                self.scen_time_list.insert("end", f"{label}  {t.get('time')}")
                self._scen_time_rows.append(sig)
        except Exception:  # noqa: BLE001
            pass

    def _signature_by_name(self, name):
        """按情景显示名反查签名；找不到返回 None。"""
        try:
            for s, scen in scenarios.list_scenarios().items():
                if (scen.get("name") or scenarios.describe(s)) == name:
                    return s
        except Exception:  # noqa: BLE001
            pass
        return None

    def _selected_index(self, listbox):
        """Listbox 当前选中索引；无选中返回 None。"""
        try:
            sel = listbox.curselection()
            return int(sel[0]) if sel else None
        except Exception:  # noqa: BLE001
            return None

    def _add_scenario_time(self):
        """添加一个定时套用（情景 + HH:MM）。"""
        name = self.scen_time_sig_var.get()
        hhmm = (self.scen_time_var.get() or "").strip()
        sig = self._signature_by_name(name) or self._current_signature()
        try:
            ok, _items = scenarios.add_time_trigger(sig, hhmm)
        except Exception:  # noqa: BLE001
            ok = False
        self._refresh_scenario_time_ui()
        self.status_var.set(
            f"已添加定时：{name} @ {hhmm}" if ok else f"添加失败（时间需为 HH:MM）：{hhmm}")

    def _delete_scenario_time(self):
        idx = self._selected_index(self.scen_time_list)
        if idx is None:
            self.status_var.set("请先在定时列表中选中一条")
            return
        scenarios.remove_time_trigger(idx)
        self._refresh_scenario_time_ui()
        self.status_var.set("已删除该定时套用")

    def _bind_scenario(self):
        sig = self._current_signature()
        if not sig:
            messagebox.showwarning("提示", "未检测到显示器，无法绑定情景")
            return
        profile = (self.scen_profile_var.get() or "").strip() or None
        layout = (self.scen_layout_var.get() or "").strip() or None
        if not profile and not layout:
            messagebox.showwarning("提示", "请至少选择壁纸方案或窗口布局其中之一")
            return
        scen = scenarios.bind(sig, layout=layout, profile=profile,
                              auto_apply=self.scen_auto.get())
        self._refresh_scenario_ui()
        self.status_var.set(f"已绑定情景：{scen['name']}")

    def _scenario_selected_signature(self):
        sel = self.scen_list.curselection()
        rows = getattr(self, "_scen_rows", [])
        if not sel or sel[0] >= len(rows):
            return None
        return rows[sel[0]]

    def _apply_scenario_selected(self):
        sig = self._scenario_selected_signature()
        if not sig:
            messagebox.showwarning("提示", "请先在列表中选择一个情景")
            return
        scen = scenarios.get(sig)
        if scen:
            self._apply_scenario(sig, scen)

    def _apply_scenario(self, signature, scen, silent=False):
        """套用一个情景：先壁纸方案，后窗口布局。返回已应用的描述列表。"""
        applied = []
        profile = scen.get("profile")
        if profile and profiles.load_profiles().get(profile):
            try:
                profiles.apply_profile(profile)
                applied.append(f"壁纸「{profile}」")
            except Exception as e:  # noqa: BLE001
                if not silent:
                    messagebox.showerror("错误", f"应用壁纸方案失败：\n{e}")
        layout = scen.get("layout")
        if layout and self._apply_layout_by_name(layout, silent=True):
            applied.append(f"布局「{layout}」")
        if applied:
            self.status_var.set(
                f"已套用情景「{scen.get('name')}」：{' + '.join(applied)}")
        elif not silent:
            self.status_var.set(
                f"情景「{scen.get('name')}」暂无可用预设（方案/布局可能已被删除）")
        return applied

    def _delete_scenario(self):
        sig = self._scenario_selected_signature()
        if not sig:
            messagebox.showwarning("提示", "请先在列表中选择一个情景")
            return
        scen = scenarios.get(sig) or {}
        if not messagebox.askyesno(
                "确认", f"删除情景「{scen.get('name') or scenarios.describe(sig)}」？"):
            return
        scenarios.unbind(sig)
        self._refresh_scenario_ui()
        self.status_var.set("已删除情景")

    # ---------- 拖拽吸附预览（F3）----------
    def _is_own_window(self, owner):
        """判断窗口是否属于本程序（避免把自己的浮层/主窗当成吸附目标）。"""
        o = (owner or "").lower()
        return "python" in o or "多屏管理器" in o or "multimon" in o

    def _build_drag_snap(self, parent):
        f = ttk.LabelFrame(parent, text="拖拽吸附预览")
        f.pack(fill="x", padx=6, pady=3)
        ttk.Label(
            f,
            text="开启后，把窗口拖到屏幕左/右/上/下边缘时，半透明高亮将吸附的区域；"
                 "松手即吸附到该区域（可用「撤销」还原）。需辅助功能授权。",
            justify="left", wraplength=620,
        ).pack(anchor="w", padx=4, pady=(0, 4))
        self.drag_snap_enabled = tk.BooleanVar(
            value=bool(settings.load().get("drag_snap_enabled", False)))
        ttk.Checkbutton(f, text="启用拖拽吸附预览（拖到边缘 → 高亮 → 松手吸附）",
                        variable=self.drag_snap_enabled,
                        command=self._toggle_drag_snap).pack(anchor="w", padx=4, pady=2)
        self._toggle_drag_snap()

    def _toggle_drag_snap(self):
        s = settings.load()
        s["drag_snap_enabled"] = self.drag_snap_enabled.get()
        settings.save(s)
        if self.drag_snap_enabled.get():
            self._start_drag_snap()
        else:
            self._stop_drag_snap()

    def _start_drag_snap(self):
        if self._drag_watcher is not None:
            return
        try:
            watcher = b.DragSnapWatcher()
            watcher.set_callback(self._on_mouse_event)
            if not watcher.start():
                self.status_var.set("拖拽吸附：无法启动鼠标监听（请确认已授予辅助功能权限）")
                return
            self._drag_watcher = watcher
            self.status_var.set("拖拽吸附预览已启用")
        except Exception as e:  # noqa: BLE001
            self.status_var.set(f"拖拽吸附启动失败：{e}")

    def _stop_drag_snap(self):
        if self._drag_watcher is not None:
            try:
                self._drag_watcher.stop()
            except Exception:  # noqa: BLE001
                pass
            self._drag_watcher = None
        if self._snap_preview is not None:
            self._snap_preview.hide()
        self._drag_down_pos = None
        self._drag_target_hwnd = None

    def _snap_overlay(self):
        if self._snap_preview is None:
            try:
                self._snap_preview = snap_preview.SnapPreview(self.root)
            except Exception:  # noqa: BLE001
                self._snap_preview = None
        return self._snap_preview

    def _snap_zone_at(self, x, y):
        """鼠标位置 → 吸附目标区域 (x, y, w, h)；不在边缘命中时返回 None。

        只用内存里的 self.monitors：事件回调必须极快返回，不能触发枚举或子进程，
        否则事件 tap 会因超时被系统禁用。
        """
        for m in (self.monitors or []):
            if m.left <= x < m.left + m.width and m.top <= y < m.top + m.height:
                rx = (x - m.left) / max(m.width, 1)
                ry = (y - m.top) / max(m.height, 1)
                wl, wt = m.work_left, m.work_top
                ww, wh = m.work_width, m.work_height
                half_w, half_h = ww // 2, wh // 2
                if rx <= 0.12:
                    return (wl, wt, half_w, wh)
                if rx >= 0.88:
                    return (wl + ww - half_w, wt, half_w, wh)
                if ry <= 0.08:
                    return (wl, wt, ww, half_h)
                if ry >= 0.92:
                    return (wl, wt + wh - half_h, ww, half_h)
                return None
        return None

    def _find_window_at(self, x, y, windows=None):
        """寻找包含指定坐标 (x, y) 的最前非本程序合理尺寸窗口。

        按 z 序从前到后匹配；忽略本程序自身窗口与过小的浮层/通知（w<160 或 h<120）。
        """
        if windows is None:
            try:
                windows = b.list_target_windows()
            except Exception:  # noqa: BLE001
                windows = []
        for w in windows:
            if self._is_own_window(w.get("owner")):
                continue
            ww = w.get("w", 0) or 0
            wh = w.get("h", 0) or 0
            if ww < 160 or wh < 120:
                continue
            wx = w.get("x", 0) or 0
            wy = w.get("y", 0) or 0
            if wx <= x <= wx + ww and wy <= y <= wy + wh:
                return w
        return None

    def _on_mouse_event(self, stage, x, y):
        """拖拽监听回调：**运行在 CGEventTap 原生回调上下文中**。

        这里只记录最新事件并调度一次主循环任务，绝不能做 Tk 操作或窗口枚举：
        1) 原生回调必须立刻返回，否则事件 tap 会因超时被系统禁用；
        2) 在 tap 回调里重入 Tk（deiconify/lift/update_idletasks）或调用 objc
           会触发原生崩溃（Segmentation fault，Python 的 try/except 抓不到）。
        """
        try:
            if stage == "down":
                self._drag_down_pos = (int(x), int(y))
                self._drag_target_hwnd = None
            self._drag_pending = (stage, int(x), int(y))
            if self._drag_job is None:
                self._drag_job = self.root.after_idle(self._process_drag_event)
        except Exception:  # noqa: BLE001
            pass

    def _process_drag_event(self):
        """在 Tk 主循环里处理暂存的拖拽事件（唯一允许做 UI/窗口操作的地方）。"""
        self._drag_job = None
        try:
            stage, x, y = self._drag_pending
        except Exception:  # noqa: BLE001
            return
        try:
            if stage == "down":
                self._drag_zone = None
                if self._snap_preview is not None:
                    self._snap_preview.hide()
                target = self._find_window_at(x, y)
                if target:
                    self._drag_target_hwnd = target.get("hwnd")
                return
            if stage == "drag":
                if not self._drag_target_hwnd:
                    check_pos = self._drag_down_pos or (x, y)
                    target = self._find_window_at(check_pos[0], check_pos[1])
                    if target:
                        self._drag_target_hwnd = target.get("hwnd")
                now = time.monotonic()
                if now - self._last_zone_ts < 0.05:  # 节流到约 20fps
                    # 未到节流窗口：稍后重调度，避免吞掉最后一次移动
                    try:
                        self._drag_job = self.root.after(20, self._process_drag_event)
                    except Exception:  # noqa: BLE001
                        pass
                    return
                self._last_zone_ts = now
                zone = self._snap_zone_at(x, y)
                self._drag_zone = zone
                ov = self._snap_overlay()
                if ov is None:
                    return
                if zone:
                    ov.show(zone[0], zone[1], zone[2], zone[3])
                else:
                    ov.hide()
                return
            if stage == "up":
                zone = self._drag_zone
                self._drag_zone = None
                if self._snap_preview is not None:
                    self._snap_preview.hide()
                if not zone:
                    self._drag_down_pos = None
                    self._drag_target_hwnd = None
                    return

                # 定位真正被拖拽的窗口：优先拖拽起点/过程中捕获的窗口，
                # 其次降级到释放坐标下的窗口，再次前台合理外部窗口，最后才取列表首项。
                target_hwnd = self._drag_target_hwnd
                if not target_hwnd:
                    target = self._find_window_at(x, y)
                    if target:
                        target_hwnd = target.get("hwnd")
                if not target_hwnd:
                    fw = b.front_external_window()
                    if fw:
                        target_hwnd = b.make_hwnd(fw.get("owner"), fw.get("name") or "")
                if not target_hwnd:
                    wins = [w for w in b.list_target_windows()
                            if not self._is_own_window(w.get("owner"))]
                    if wins:
                        target_hwnd = wins[0]["hwnd"]

                self._drag_down_pos = None
                self._drag_target_hwnd = None

                if not target_hwnd:
                    return
                b.set_window_rect(target_hwnd, zone[0], zone[1], zone[2], zone[3],
                                  activate=False)
                self.status_var.set("已吸附窗口到预览区域（可用「撤销」还原）")
        except Exception:  # noqa: BLE001
            pass

    # ---------- 窗口规则引擎（F5）----------
    def _build_rules(self, parent):
        f = ttk.LabelFrame(parent, text="窗口规则")
        f.pack(fill="x", padx=6, pady=3)
        ttk.Label(
            f,
            text="按应用名/标题把窗口自动放到指定屏与位置；规则自上而下匹配，先命中先执行。",
            justify="left", wraplength=620,
        ).pack(anchor="w", padx=4, pady=(0, 4))

        self.rule_rows = tk.Listbox(f, height=4, activestyle="none")
        self.rule_rows.pack(fill="x", padx=4, pady=2)
        self.rule_rows.bind("<Double-Button-1>", lambda _e: self._toggle_rule())

        btns = ttk.Frame(f)
        btns.pack(fill="x", padx=4, pady=2)
        ttk.Button(btns, text="启用/停用", command=self._toggle_rule).pack(side="left", padx=2)
        ttk.Button(btns, text="上移", command=lambda: self._move_rule(-1)).pack(side="left", padx=2)
        ttk.Button(btns, text="下移", command=lambda: self._move_rule(1)).pack(side="left", padx=2)
        ttk.Button(btns, text="删除", command=self._delete_rule).pack(side="left", padx=2)
        ttk.Button(btns, text="立即应用", command=self._apply_rules_now).pack(side="left", padx=2)

        form = ttk.Frame(f)
        form.pack(fill="x", padx=4, pady=2)
        ttk.Label(form, text="匹配").pack(side="left")
        self.rule_field_var = tk.StringVar(value="应用名")
        ttk.Combobox(form, textvariable=self.rule_field_var, width=7, state="readonly",
                     values=["应用名", "标题"]).pack(side="left", padx=2)
        self.rule_pattern_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.rule_pattern_var, width=16).pack(side="left", padx=2)
        self.rule_regex_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(form, text="正则", variable=self.rule_regex_var).pack(side="left", padx=2)

        form2 = ttk.Frame(f)
        form2.pack(fill="x", padx=4, pady=2)
        ttk.Label(form2, text="目标屏").pack(side="left")
        self.rule_mon_var = tk.StringVar(value=AUTO_RULE_MON)
        self.rule_mon_cb = ttk.Combobox(form2, textvariable=self.rule_mon_var, width=16,
                                        state="readonly", values=[AUTO_RULE_MON])
        self.rule_mon_cb.pack(side="left", padx=2)
        ttk.Label(form2, text="位置").pack(side="left", padx=(8, 0))
        self.rule_zone_var = tk.StringVar(value="整屏")
        ttk.Combobox(form2, textvariable=self.rule_zone_var, width=8, state="readonly",
                     values=["整屏", "左半屏", "右半屏", "上半屏", "下半屏"]).pack(side="left", padx=2)
        ttk.Button(form2, text="添加规则", command=self._add_rule).pack(side="left", padx=4)

        # 内置规则模板：一键导入常用组合（跨平台关键词，不依赖具体显示器）
        form3 = ttk.Frame(f)
        form3.pack(fill="x", padx=4, pady=2)
        ttk.Label(form3, text="模板:").pack(side="left")
        self.rule_tpl_var = tk.StringVar()
        self.rule_tpl_cb = ttk.Combobox(form3, textvariable=self.rule_tpl_var,
                                        width=26, state="readonly",
                                        values=list(rules.TEMPLATES))
        self.rule_tpl_cb.pack(side="left", padx=2)
        if rules.TEMPLATES:
            self.rule_tpl_var.set(next(iter(rules.TEMPLATES)))
        ttk.Button(form3, text="追加导入",
                   command=lambda: self._import_rule_template(False)).pack(side="left", padx=2)
        ttk.Button(form3, text="替换导入",
                   command=lambda: self._import_rule_template(True)).pack(side="left", padx=2)
        ttk.Button(form3, text="从当前窗口学习",
                   command=self._learn_rules_from_windows).pack(side="left", padx=(10, 2))

        self.rules_auto = tk.BooleanVar(
            value=bool(settings.load().get("rules_auto_apply", False)))
        ttk.Checkbutton(f, text="自动应用（新窗口出现时）",
                        variable=self.rules_auto,
                        command=self._save_rules_prefs).pack(anchor="w", padx=4, pady=2)
        self._refresh_rule_list()

    def _save_rules_prefs(self):
        s = settings.load()
        s["rules_auto_apply"] = self.rules_auto.get()
        settings.save(s)

    def _import_rule_template(self, replace=False):
        """一键导入内置规则模板（replace=True 时先清空现有规则）。"""
        name = self.rule_tpl_var.get()
        if not name:
            self.status_var.set("请先选择一个模板")
            return
        try:
            added, total = rules.apply_template(name, replace=replace)
        except Exception:  # noqa: BLE001
            self.status_var.set("导入模板失败")
            return
        self._refresh_rule_list()
        self.status_var.set(f"已导入模板「{name}」：新增 {added} 条，当前共 {total} 条")

    def _learn_rules_from_windows(self):
        """从当前窗口布局一键生成规则（同应用名只取一次，按所在屏 + 位置推断）。"""
        try:
            wins = [w for w in b.list_target_windows()
                    if not self._is_own_window(w.get("owner"))]
        except Exception:  # noqa: BLE001
            wins = []
        learned = rules.learn_from_windows(self.monitors, wins)
        if not learned:
            self.status_var.set("未发现可学习的窗口（需已授权、且能枚举到窗口）")
            return
        added, total = rules.add_rules(learned)
        self._refresh_rule_list()
        self.status_var.set(
            f"已从当前窗口学习：识别 {len(learned)} 个应用，新增 {added} 条规则（共 {total} 条）")

    # ---------- 壁纸幻灯片 ----------
    def _slideshow_refresh(self):
        """把幻灯片配置同步到 UI 控件。"""
        try:
            cfg = slideshow.get_config()
        except Exception:  # noqa: BLE001
            return
        self.slideshow_enabled_var.set(cfg["enabled"])
        self.slideshow_shuffle_var.set(cfg["shuffle"])
        try:
            self.slideshow_list.delete(0, "end")
            cur = slideshow.current_path()
            for p in cfg["items"]:
                mark = "★ " if (cur and p == cur) else "   "
                self.slideshow_list.insert("end", mark + os.path.basename(p))
            state = "已启用" if cfg["enabled"] else "未启用"
            extra = f"，当前：{os.path.basename(cur)}" if cur else ""
            self.slideshow_status_var.set(f"{len(cfg['items'])} 张｜{state}{extra}")
        except Exception:  # noqa: BLE001
            pass

    def _slideshow_minutes(self):
        """幻灯片间隔沿用轮换卡的「间隔(分钟)」输入，非法时回退 10 分钟。"""
        try:
            return max(1, int(float(self.rotate_interval_var.get())))
        except Exception:  # noqa: BLE001
            return 10

    def _slideshow_schedule(self, secs):
        """（重新）安排下一次切换：主线程 after，安全且随窗口关闭自动取消。"""
        self._slideshow_cancel()
        try:
            self._slideshow_job = self.root.after(max(10, int(secs)) * 1000,
                                                  self._slideshow_tick)
        except Exception:  # noqa: BLE001
            self._slideshow_job = None

    def _slideshow_cancel(self):
        if self._slideshow_job is not None:
            try:
                self.root.after_cancel(self._slideshow_job)
            except Exception:  # noqa: BLE001
                pass
            self._slideshow_job = None

    def _apply_single_async(self, path, position, on_done=None):
        """后台应用单张壁纸（macOS 走线程，Windows 同步），完成后回主线程回调。

        壁纸应用是 osascript 子进程（macOS）或 COM 调用，耗时 0.3~1s；放后台可避免
        幻灯片轮播 / 立即切换时主界面冻结。Windows 端 COM 跨线程不安全，保持同步。
        """
        def _work():
            try:
                b.apply_single(path, position)
                ok, err = True, None
            except Exception as e:  # noqa: BLE001
                ok, err = False, e
            self.root.after(0, self._on_apply_single_done, ok, err, on_done)
        if b.IS_MAC:
            threading.Thread(target=_work, daemon=True).start()
        else:
            _work()

    def _on_apply_single_done(self, ok, err, on_done):
        if err is not None:
            self.status_var.set("应用壁纸失败")
        if on_done is not None:
            try:
                on_done(ok, err)
            except Exception:  # noqa: BLE001
                pass

    def _slideshow_toggle(self):
        """托盘「开始/停止幻灯片」：与轮换按钮同一开关。"""
        if bool(slideshow.get_config()["enabled"]):
            self._stop_rotate()
            self.status_var.set("幻灯片已停用")
        else:
            self._slideshow_start()
            self.status_var.set("幻灯片已启用")

    def _slideshow_tick(self):
        """定时切换壁纸：切换动作放后台线程，避免主界面冻结。"""
        self._slideshow_job = None
        try:
            cfg = slideshow.get_config()
        except Exception:  # noqa: BLE001
            return
        if not cfg["enabled"] or not cfg["items"]:
            return
        if getattr(self, "_power_throttle", False):
            # 省电守护：跳过本轮壁纸切换，但保持调度，恢复后自动继续。
            self._slideshow_schedule(cfg["interval"])
            return
        p = slideshow.next_path()
        position = cfg["position"]
        interval = cfg["interval"]
        if not p:
            self._slideshow_refresh()
            self._slideshow_schedule(interval)
            return

        def _after(ok, err):
            self._slideshow_refresh()
            self._slideshow_schedule(interval)

        self._apply_single_async(p, position, on_done=_after)

    def _slideshow_next_now(self):
        """立即切到下一张（不影响既有调度）；切换动作放后台线程。"""
        p = slideshow.next_path()
        if not p:
            self.status_var.set("幻灯片没有图片，请先添加")
            return
        position = slideshow.get_config()["position"]
        self.status_var.set(f"正在切换：{os.path.basename(p)}")

        def _after(ok, err):
            self._slideshow_refresh()
            self.status_var.set(f"已切换到：{os.path.basename(p)}")

        self._apply_single_async(p, position, on_done=_after)

    def _slideshow_add(self):
        """选择图片加入幻灯片。"""
        paths = filedialog.askopenfilenames(
            title="选择幻灯片图片",
            filetypes=[("图片", "*.jpg;*.jpeg;*.png;*.bmp")])
        if not paths:
            return
        try:
            cfg = slideshow.add_items(list(paths))
        except Exception:  # noqa: BLE001
            self.status_var.set("添加图片失败")
            return
        self._slideshow_refresh()
        self.status_var.set(f"已添加：共 {len(cfg['items'])} 张")

    def _slideshow_clear(self):
        """清空幻灯片图片并停止调度。"""
        slideshow.clear_items()
        self._slideshow_cancel()
        self._slideshow_refresh()
        self.status_var.set("幻灯片已清空")

    def _slideshow_remove_selected(self):
        """移除列表中选中的图片。"""
        idx = self._selected_index(self.slideshow_list)
        if idx is None:
            self.status_var.set("请先在幻灯片列表中选中一张")
            return
        slideshow.remove_item(idx)
        self._slideshow_refresh()
        self.status_var.set("已移除该图片")

    def _slideshow_restore(self):
        """启动后恢复：同步 UI，并在上次为启用状态时续跑调度。"""
        self._slideshow_refresh()
        try:
            cfg = slideshow.get_config()
        except Exception:  # noqa: BLE001
            return
        if cfg["enabled"] and cfg["items"]:
            self._slideshow_schedule(cfg["interval"])
            self._rotate_running = False
            try:
                self.rotate_btn.configure(text="停止轮换")
            except Exception:  # noqa: BLE001
                pass
            self.rotate_status_var.set(
                f"幻灯片轮换中：{len(cfg['items'])} 张，每 {cfg['interval'] // 60} 分钟切换")

    def _refresh_rule_list(self):
        self.rule_rows.delete(0, "end")
        self._rule_mon_map = {AUTO_RULE_MON: None}
        for m in (self.monitors or []):
            self._rule_mon_map[self._monitor_display_name(m)] = m.device_path
        for r in rules.list_rules():
            device = r.get("monitor")
            if device:
                m = rules.find_monitor(self.monitors, device)
                mon_label = self._monitor_display_name(m) if m else "（已断开）"
            else:
                mon_label = "当前屏"
            zone = rules.ZONE_LABELS.get(r.get("zone", "full"), "整屏")
            mark = "✓" if r.get("enabled", True) else "✗"
            field = "应用名" if r.get("field", "owner") == "owner" else "标题"
            self.rule_rows.insert(
                "end", f"[{mark}] {field}含「{r.get('pattern', '')}」→ {mon_label} / {zone}")
        try:
            self.rule_mon_cb["values"] = list(self._rule_mon_map.keys())
        except Exception:  # noqa: BLE001
            pass

    def _selected_rule_index(self):
        sel = self.rule_rows.curselection()
        return sel[0] if sel else None

    def _add_rule(self):
        pattern = (self.rule_pattern_var.get() or "").strip()
        if not pattern:
            messagebox.showwarning("提示", "请填写要匹配的应用名或标题关键词")
            return
        rule = {
            "enabled": True,
            "field": "owner" if self.rule_field_var.get() == "应用名" else "title",
            "pattern": pattern,
            "regex": bool(self.rule_regex_var.get()),
            "monitor": self._rule_mon_map.get(self.rule_mon_var.get()),
            "zone": _ZONE_BY_LABEL.get(self.rule_zone_var.get(), "full"),
        }
        rules.add_rule(rule)
        self.rule_pattern_var.set("")
        self._refresh_rule_list()
        self.status_var.set(f"已添加规则：{pattern}")

    def _toggle_rule(self):
        i = self._selected_rule_index()
        if i is None:
            return
        rules.toggle_rule(i)
        self._refresh_rule_list()

    def _move_rule(self, delta):
        i = self._selected_rule_index()
        if i is None:
            return
        rules.move_rule(i, delta)
        self._refresh_rule_list()
        j = i + delta
        try:
            self.rule_rows.selection_clear(0, "end")
            self.rule_rows.selection_set(j)
        except Exception:  # noqa: BLE001
            pass

    def _delete_rule(self):
        i = self._selected_rule_index()
        if i is None:
            messagebox.showwarning("提示", "请先选择一条规则")
            return
        rules.delete_rule(i)
        self._refresh_rule_list()
        self.status_var.set("已删除规则")

    def _apply_rules_now(self):
        """对当前所有窗口立即应用规则（手动触发）。"""
        wins = [w for w in b.list_target_windows()
                if not self._is_own_window(w.get("owner"))]
        active = [r for r in rules.list_rules() if r.get("enabled", True)]
        if not wins or not active:
            self.status_var.set("规则引擎：没有可应用的窗口或已启用的规则")
            return
        moved = 0
        for w in wins:
            for r in active:
                if rules.match_window(r, w):
                    try:
                        if rules.apply_to_window(r, w, self.monitors):
                            moved += 1
                    except Exception:  # noqa: BLE001
                        pass
                    break  # 先命中先执行
        self.status_var.set(f"规则引擎：已应用规则，移动 {moved} 个窗口")

    def _poll_rules(self):
        """主线程轮询：新窗口套规则；窗口移动/出现触发触发器；并检查情景定时触发。

        Moom 用 AXObserver 事件驱动代替全量轮询；macOS 的 AX 回调与
        Tk 主循环并发容易踩原生崩溃，这里第一版先保留轮询兜底，
        后续版本再做事件驱动。
        """
        # 省电守护：收手时跳过本轮全量 AX 窗口枚举与情景定时（最耗电的一块），
        # 改成 5s 低频轮询；供电恢复 / 降温后自动回到 1.5s，功能不丢。
        throttle = False
        try:
            throttle = self._power_guard_tick()
        except Exception:  # noqa: BLE001 - 守护失败不能拖垮主轮询
            logger.debug("省电守护检查失败", exc_info=True)
        if throttle:
            self.root.after(5000, self._poll_rules)
            return
        try:
            auto = (getattr(self, "rules_auto", None) is not None
                    and self.rules_auto.get())
            has_trig = triggers.any_enabled()
            if auto or has_trig:
                # 一次枚举供规则与触发器共用，避免每轮重复调用窗口枚举
                wins = [w for w in b.list_target_windows()
                        if not self._is_own_window(w.get("owner"))]
                if auto:
                    self._scan_new_windows(wins)
                if has_trig:
                    self._check_triggers(wins)
        except Exception:  # noqa: BLE001
            pass
        # 情景定时套用：到点（分钟级）且当天未触发过则自动套用
        try:
            for sig in scenarios.due_time_triggers():
                self._apply_scenario_by_signature(sig)
                self.status_var.set("定时触发：已套用情景")
        except Exception:  # noqa: BLE001
            pass
        self.root.after(1500, self._poll_rules)

    def _scan_new_windows(self, wins=None):
        """扫描新出现的窗口并套用规则；wins 可传入已枚举结果以复用（省一次枚举）。"""
        if wins is None:
            wins = [w for w in b.list_target_windows()
                    if not self._is_own_window(w.get("owner"))]
        current = {w["hwnd"] for w in wins}
        if self._rule_seen is None:
            self._rule_seen = current  # 首次只记录，避免把已开窗口全移一遍
            return
        new = [w for w in wins if w["hwnd"] not in self._rule_seen]
        self._rule_seen = current
        if not new:
            return
        active = [r for r in rules.list_rules() if r.get("enabled", True)]
        if not active:
            return
        moved = 0
        for w in new:
            for r in active:
                if rules.match_window(r, w):
                    try:
                        if rules.apply_to_window(r, w, self.monitors):
                            moved += 1
                    except Exception:  # noqa: BLE001
                        pass
                    break
        if moved:
            self.status_var.set(f"规则引擎：已自动分配 {moved} 个新窗口")

    # ---------- 托盘命令通道 ----------
    def _start_command_poll(self):
        """定时轮询托盘子进程发来的命令（每 800ms）。"""
        # 先排下一次再执行本次：_poll_command 里任何一次异常（Tk 回调的
        # 异常会被 tkinter 静默吞掉，只往 stderr 打印）如果发生在
        # after() 之前，整条轮询链就**永久断掉**——托盘按钮从此全部失效，
        # 而主进程还活着并持着单例锁，双击 App 只会得到「已有实例在运行」
        # 然后静默退出，用户看到的正是「无法打开程序」。
        self.root.after(800, self._start_command_poll)
        try:
            self._poll_command()
        except Exception as e:  # noqa: BLE001
            # 一条命令出错不能带走整条轮询链：否则托盘之后的打开/刷新/
            # 退出全部静默失效，只能重启程序才恢复。traceback 进日志，
            # 界面保持可用。
            logger.exception("托盘命令处理失败（轮询继续）: %s", e)

    def _poll_command(self):
        cmd = cmd_channel.take()
        if not cmd:
            return
        if cmd == "refresh":
            self.refresh_monitors()
        elif cmd == "snap_quad":
            # 托盘「2×2 排最近四窗」：一键模式取最前面四个窗口。托盘发这
            # 条命令时刻意不激活主窗——激活会把主窗盖到刚排好的四个窗口
            # 上面，与「排完窗口要到最前面」直接矛盾。
            self._snap_four_quad(force_auto=True)
        elif cmd == "apply_layout":
            self._apply_last_layout()
        elif cmd == "open":
            self.show()
        elif cmd == "toggle_slideshow":
            # 托盘「开始/停止幻灯片」：走 UI 开关，无模态框（状态栏反馈结果）
            enabled = not bool(slideshow.get_config()["enabled"])
            self.slideshow_enabled_var.set(enabled)
            self._slideshow_toggle()
        elif cmd.startswith("apply_scenario:"):
            self._apply_scenario_by_signature(cmd.split(":", 1)[1])
        elif cmd == "exit":
            # 托盘「退出」：命令发回 Tk 主线程安全退出（托盘线程只发命令）
            self.quit()

    def _apply_last_layout(self):
        """应用最近保存/使用的窗口布局（供托盘一键调用）。"""
        name = settings.load().get("last_layout")
        if not name or not layouts.load_layout(name):
            self.status_var.set("托盘：尚无窗口布局方案，请先在主界面保存")
            self.show()
            return
        self.layout_var.set(name)
        self._apply_layout()

    def _apply_scenario_by_signature(self, signature):
        """套用指定签名对应的情景（供托盘"切换情景"与触发器调用）。

        返回实际应用的描述列表（为空表示情景存在但没有可用预设）。
        """
        scen = scenarios.get(signature)
        if not scen:
            self.status_var.set(
                f"托盘：情景不存在（{scenarios.describe(signature)}）")
            return []
        return self._apply_scenario(signature, scen)

    # ---------- 逻辑 ----------
    def refresh_monitors(self):
        self.monitors = b.enum_monitors(force=True)
        for w in self.mon_frame.winfo_children():
            w.destroy()
        self.mon_rows = []
        self.status_var.set(f"检测到 {len(self.monitors)} 块显示器")
        for m in self.monitors:
            row = ttk.Frame(self.mon_frame)
            row.pack(fill="x", pady=2)
            label = f"{self._monitor_display_name(m)}  {m.width}x{m.height}" + (
                "  [主屏]" if m.is_primary else "")
            ttk.Label(row, text=label, width=30).pack(side="left")
            var = tk.StringVar()
            ttk.Button(row, text="选择", command=lambda v=var: self._pick(v)).pack(side="left")
            ttk.Entry(row, textvariable=var, width=32).pack(side="left", padx=4, fill="x", expand=True)
            # 显示器别名（F6）：直接在此行编辑，回车/失焦即保存
            avar = tk.StringVar(value=self.aliases.get(m.device_path, ""))
            ttk.Entry(row, textvariable=avar, width=16,
                      foreground="#555").pack(side="left", padx=4)
            avar.trace_add(
                "write",
                lambda *_a, dp=m.device_path, v=avar: self._on_alias_change(dp, v),
            )
            self.mon_rows.append({"device_path": m.device_path, "var": var})
        # 刷新后重绘布局可视化（点击屏幕可直接为该屏选壁纸）
        self._draw_layout()
        # 同步并排/竖排的显示器下拉选项
        self._refresh_monitor_choices()
        # 虚拟网格的屏勾选框跟着重建（_refresh_monitor_choices 里已重建跨屏
        # 铺满那套，这里镜像它的最新状态——两处选的是同一批屏）
        self._rebuild_grid_checks()
        # 显示器数量变化后，同步「上手建议」卡片的屏数提示
        self._refresh_getting_started()
        # 窗口下拉也必须在这里刷新：_refresh_targets 以前只在点「刷新列表」
        # 按钮或从托盘还原（show）时才跑，新启动的下拉是空的——用户打开
        # 「目标窗口」看到一个空列表，没法固定目标窗口（真机复现）。刷新
        # 显示器本就是启动/换屏的必经路径，窗口列表跟着一起更新才一致；
        # 否则用户新开了程序，点「刷新显示器」也看不到它。
        self._refresh_targets()

    def _draw_layout(self):
        """在 Canvas 上按比例画出各显示器相对位置。

        monitors_mac 返回的是 CoreGraphics 的全局拼接坐标：原点在主屏左上、
        x 向右为正、y 向下为正（与 Canvas 方向一致，故不做 y 翻转）。

        画布高度随宽度自适应（尽量铺满宽度），内容再在画布内居中，这样窗口
        放大/缩小时布局图都保持合适大小、不偏在角落。标签按矩形尺寸自适应
        （分级内容 + 动态字号 + 强制折行），避免文字溢出边界或与相邻屏重叠。
        """
        cv = self.layout_canvas
        cv.delete("all")
        ms = self.monitors
        if not ms:
            return
        min_x = min(m.left for m in ms)
        min_y = min(m.top for m in ms)
        world_w = max(m.left + m.width for m in ms) - min_x
        world_h = max(m.top + m.height for m in ms) - min_y
        cw = max(400, cv.winfo_width())
        pad = 14
        avail_w = max(cw - 2 * pad, 80)
        # 高度自适应：按宽度铺满算出的理想高度，限制在 [180, 320]，
        # 避免过矮看不清、过高把下面的面板挤出窗口。
        ideal_h = pad * 2 + (world_h / world_w) * avail_w
        target_h = int(max(180, min(ideal_h, 320)))
        if abs(cv.winfo_height() - target_h) > 4:
            cv.configure(height=target_h)
        ch = target_h
        scale = min(avail_w / world_w, (ch - 2 * pad) / world_h)
        # 内容整体在画布内居中（左右、上下留白均匀）
        off_x = (cw - world_w * scale) / 2
        off_y = (ch - world_h * scale) / 2
        for i, m in enumerate(ms):
            x1 = off_x + (m.left - min_x) * scale
            y1 = off_y + (m.top - min_y) * scale
            x2 = x1 + m.width * scale
            y2 = y1 + m.height * scale
            bw, bh = x2 - x1, y2 - y1
            fill = "#d8e6ff" if m.is_primary else "#e9e9e9"
            rid = cv.create_rectangle(x1, y1, x2, y2, fill=fill,
                                      outline="#5a5a5a", width=1.5)
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            # 按矩形大小分级：太小只显示编号，否则编号 + 屏幕名 + 分辨率。
            # 主屏用 ★ 前缀（省宽度）；create_text 的 width 限制折行，保证不越界。
            head = f"★{i + 1}" if m.is_primary else f"{i + 1}"
            name = (self._monitor_display_name(m) or "").strip()
            res = f"{m.width}x{m.height}"
            pct = getattr(m, "scale_percent", 100)
            if pct and pct != 100:
                res += f" @{pct}%"
            if bw < 52 or bh < 22:
                txt, size = head, 8
            elif bw < 128 or bh < 66:
                txt, size = f"{head}. {name}\n{res}", 8
            else:
                txt, size = f"{head}. {name}\n{res}", 10
            cv.create_text(cx, cy, text=txt, font=("Helvetica", size), fill="#222",
                           width=max(int(bw) - 8, 16), justify="center")
            cv.tag_bind(rid, "<Button-1>",
                        lambda e, idx=i: self._on_screen_click(idx))

    def _on_window_resize(self, event):
        """窗口尺寸变化后防抖重绘布局图，让其随窗口大小合理适配。"""
        if event.widget is not self.root:
            return
        self._clamp_min_width()
        if getattr(self, "_resize_job", None) is not None:
            try:
                self.root.after_cancel(self._resize_job)
            except Exception:  # noqa: BLE001
                pass
        self._resize_job = self.root.after(120, self._draw_layout)

    def _clamp_min_width(self):
        """宽度掉到下限以下就拉回来。

        __init__ 里的 minsize 拦不住所有情况：Windows 贴边分屏、把窗口拖到
        另一块不同 DPI 的显示器上，都会把窗口压到比最小跟踪尺寸还窄。横向
        没有滚动条可救，用户没法自救，所以这里主动兜回下限。高度不管：矮了
        有纵向滚动条，缩内容不裁功能。
        """
        try:
            w = self.root.winfo_width()
            # 1 是 withdraw 状态下的假宽度，别拿它当真
            if 1 < w < self._MIN_WIN_W:
                self.root.geometry("%dx%d+%d+%d" % (
                    self._MIN_WIN_W, self.root.winfo_height(),
                    self.root.winfo_rootx(), self.root.winfo_rooty()))
        except Exception:  # noqa: BLE001  尺寸回夹失败不影响功能
            pass

    def _on_screen_click(self, index):
        """点击可视化中的屏幕，直接为该屏选择壁纸。"""
        if 0 <= index < len(self.mon_rows):
            self._pick(self.mon_rows[index]["var"])

    def _current_mapping(self):
        position = self.fit_var.get()
        if self.mode_var.get() == "single":
            p = self.single_var.get()
            mapping = {m.device_path: p for m in self.monitors} if p else {}
            return mapping, position
        mapping = {}
        for r in self.mon_rows:
            p = r["var"].get()
            if p:
                mapping[r["device_path"]] = p
        return mapping, position

    def apply_wallpaper(self):
        """应用壁纸。耗时操作（macOS 上 osascript 子进程约 0.3~1s）放后台线程，
        避免按钮点击时主界面冻结；Windows 因 COM 跨线程不安全故保持同步。
        """
        mapping, position = self._current_mapping()
        if not mapping:
            messagebox.showwarning("提示", "请先为显示器选择图片")
            return
        # 校验图片路径存在
        for dev, img in list(mapping.items()):
            if img and not os.path.exists(img):
                messagebox.showwarning("提示", f"图片文件不存在:\n{img}")
                return
        # 部分屏幕未选图时提醒（per 模式）：已选的照常应用，未选的保持原样
        if self.mode_var.get() == "per" and len(mapping) < len(self.monitors):
            if not getattr(self, "_partial_hinted", False):
                self._partial_hinted = True
                messagebox.showwarning(
                    "提示",
                    f"有 {len(self.monitors) - len(mapping)} 块显示器未选择图片，"
                    "将保持当前壁纸。")
        use_single = self.mode_var.get() == "single"
        # 在主线程读取参数值后传入后台线程（线程内只读，避免共享 UI 状态）
        src = self.single_var.get() if use_single else mapping
        self.status_var.set("正在应用壁纸…")

        def _work():
            try:
                if use_single:
                    ok = b.apply_single(src, position)
                else:
                    ok = b.apply_per_monitor(src, position)
                err = None
            except Exception as e:  # noqa: BLE001
                ok, err = False, e
            self.root.after(0, self._wallpaper_applied, ok, err)

        if b.IS_MAC:
            threading.Thread(target=_work, daemon=True).start()
        else:
            _work()

    def _wallpaper_applied(self, ok, err):
        """壁纸应用完成的回调（主线程执行）。"""
        if err is not None:
            messagebox.showerror("错误", f"应用壁纸失败:\n{err}")
            self.status_var.set("应用壁纸失败")
            return
        messagebox.showinfo("完成", "壁纸已应用" if ok else "已用回退方式应用(单屏)")
        self.status_var.set("壁纸已应用")

    def _refresh_profile_list(self):
        self.profile_combo["values"] = list(profiles.load_profiles().keys())
        self._sync_scenario_options()

    def save_profile(self):
        name = self.profile_name.get().strip()
        if not name:
            messagebox.showwarning("提示", "请输入方案名称")
            return
        mapping, position = self._current_mapping()
        profiles.save_profile(name, mapping, position)
        self._refresh_profile_list()
        messagebox.showinfo("完成", f"已保存方案「{name}」")

    def apply_profile(self):
        name = self.profile_var.get()
        if not name:
            return
        allp = profiles.load_profiles()
        p = allp.get(name)
        if not p:
            messagebox.showwarning("提示", f"方案「{name}」不存在，可能已被删除。")
            self._refresh_profile_list()
            return
        mapping = p.get("mapping", {})
        position = p.get("position", "fill")
        # profile 保存后原图可能被移动/删除，应用前先校验路径（与 apply_wallpaper 一致）
        missing = [img for img in mapping.values() if img and not os.path.exists(img)]
        if missing:
            messagebox.showwarning(
                "提示",
                f"方案「{name}」中有 {len(missing)} 张图片已不存在，已取消应用。\n"
                "请重新选择图片后再次保存方案。")
            return
        self.fit_var.set(position)
        try:
            if mapping and len(set(mapping.values())) <= 1:
                self.mode_var.set("single")
                self._on_mode()
                self.single_var.set(next(iter(mapping.values())))
                ok = b.apply_single(self.single_var.get(), position)
            else:
                self.mode_var.set("per")
                self._on_mode()
                for r in self.mon_rows:
                    r["var"].set(mapping.get(r["device_path"], ""))
                ok = b.apply_per_monitor(mapping, position)
            self._refresh_profile_list()
            # 记录最近应用的方案，供显示器热插拔时自动重应用
            s = settings.load()
            s["last_wallpaper_profile"] = name
            settings.save(s)
            messagebox.showinfo("完成", "壁纸已应用" if ok else "已用回退方式应用(单屏)")
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("错误", f"应用方案「{name}」失败:\n{e}")

    def delete_profile(self):
        name = self.profile_var.get()
        if not name:
            return
        profiles.delete_profile(name)
        self._refresh_profile_list()

    # ---------- 壁纸轮换（幻灯片） ----------
    def _build_rotate(self, parent):
        f = ttk.LabelFrame(parent, text="壁纸轮换（幻灯片）")
        f.pack(fill="x", padx=6, pady=3)
        s = settings.load()
        self.rotate_dir_var = tk.StringVar(value=s.get("rotate_dir", "") or "")
        try:
            interval = int(s.get("rotate_interval_min", 10))
        except Exception:  # noqa: BLE001
            interval = 10
        self.rotate_interval_var = tk.IntVar(value=max(1, interval))
        self.rotate_status_var = tk.StringVar(value="未运行")
        self._rotate_running = False
        self._rotate_job = None
        self._rotate_index = 0
        self._rotate_count = 0

        row = ttk.Frame(f)
        row.pack(fill="x", padx=6, pady=(6, 2))
        ttk.Label(row, text="图片目录:").pack(side="left")
        ttk.Entry(row, textvariable=self.rotate_dir_var, width=40).pack(
            side="left", padx=4, fill="x", expand=True)
        ttk.Button(row, text="选择目录", command=self._pick_rotate_dir).pack(side="left")

        row2 = ttk.Frame(f)
        row2.pack(fill="x", padx=6, pady=2)
        ttk.Label(row2, text="间隔(分钟):").pack(side="left")
        ttk.Spinbox(row2, from_=1, to=1440, width=6,
                    textvariable=self.rotate_interval_var).pack(side="left", padx=4)
        self.rotate_btn = ttk.Button(row2, text="开始轮换", command=self._toggle_rotate)
        self.rotate_btn.pack(side="left", padx=(8, 6))
        ttk.Label(row2, textvariable=self.rotate_status_var).pack(side="left", padx=4)

        # 幻灯片：手动挑选的图片列表，与目录轮换共用 slideshow 后端和托盘开关。
        # 目录为空时这里是唯一入口；两边同时配了以「幻灯片图片」优先。
        row3 = ttk.Frame(f)
        row3.pack(fill="x", padx=6, pady=2)
        ttk.Button(row3, text="添加幻灯片图片…",
                   command=self._slideshow_add).pack(side="left")
        ttk.Button(row3, text="移除选中",
                   command=self._slideshow_remove_selected).pack(side="left", padx=4)
        ttk.Button(row3, text="清空",
                   command=self._slideshow_clear).pack(side="left", padx=4)
        ttk.Button(row3, text="立即切换",
                   command=self._slideshow_next_now).pack(side="left", padx=4)
        self.slideshow_shuffle_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(row3, text="随机",
                        variable=self.slideshow_shuffle_var).pack(side="left", padx=6)
        self.slideshow_list = tk.Listbox(f, height=2, activestyle="none")
        self.slideshow_list.pack(fill="x", padx=6, pady=2)
        self.slideshow_status_var = tk.StringVar(value="")
        ttk.Label(f, textvariable=self.slideshow_status_var,
                  foreground="#666666").pack(anchor="w", padx=6, pady=(0, 2))
        self._slideshow_refresh()

        ttk.Label(
            f,
            text="「每屏不同」模式下同一时刻各屏显示不同图片；「统一单图」模式下所有屏"
                 "同步切换。填充方式沿用壁纸区的设置，路径与间隔会被记住。",
            justify="left", wraplength=620,
        ).pack(anchor="w", padx=6, pady=(0, 6))

    def _pick_rotate_dir(self):
        d = filedialog.askdirectory(title="选择图片目录")
        if d:
            self.rotate_dir_var.set(d)
            self._save_rotate_prefs()
            self._update_rotate_status()

    def _rotate_images(self):
        """扫描轮换目录下的图片文件（按文件名排序，保证顺序稳定）。

        只收真正像图片的文件（校验文件头），避免把损坏/空文件喂给系统把壁纸清空。
        """
        d = (self.rotate_dir_var.get() or "").strip()
        if not d or not os.path.isdir(d):
            return []
        try:
            names = sorted(os.listdir(d))
        except OSError:
            return []
        out = []
        for n in names:
            p = os.path.join(d, n)
            if (n.lower().endswith(ROTATE_EXTS) and os.path.isfile(p)
                    and _looks_like_image(p)):
                out.append(p)
        return out

    def _save_rotate_prefs(self):
        s = settings.load()
        s["rotate_dir"] = (self.rotate_dir_var.get() or "").strip()
        try:
            s["rotate_interval_min"] = max(1, int(self.rotate_interval_var.get()))
        except Exception:  # noqa: BLE001
            s["rotate_interval_min"] = 10
        settings.save(s)

    def _update_rotate_status(self):
        if self._rotate_running:
            return
        n = len(self._rotate_images())
        self.rotate_status_var.set(f"未运行（目录内 {n} 张图片）" if n else "未运行")

    def _toggle_rotate(self):
        """轮换/幻灯片统一开关：有幻灯片图片走 slideshow，否则走目录轮换。"""
        if self._rotate_running or bool(slideshow.get_config()["enabled"]):
            self._stop_rotate()
        else:
            if slideshow.get_config()["items"]:
                self._slideshow_start()
            else:
                self._start_rotate()

    def _slideshow_start(self):
        """启用幻灯片轮播：间隔/填充沿用轮换卡与壁纸区的当前设置。"""
        cfg = slideshow.set_config(
            enabled=True,
            interval=self._slideshow_minutes() * 60,
            position=self.fit_var.get() or "fill",
        )
        self._slideshow_schedule(cfg["interval"])
        self._rotate_running = False
        try:
            self.rotate_btn.configure(text="停止轮换")
        except Exception:  # noqa: BLE001
            pass
        self.rotate_status_var.set(
            f"幻灯片轮换中：{len(cfg['items'])} 张，每 {cfg['interval'] // 60} 分钟切换")

    def _start_rotate(self):
        total = len(self._rotate_images())
        if total == 0:
            messagebox.showwarning("提示", "请先选择一个包含图片的目录")
            return
        self._save_rotate_prefs()
        self._rotate_running = True
        self._rotate_index = 0
        self._rotate_count = 0
        try:
            self.rotate_btn.configure(text="停止轮换")
        except Exception:  # noqa: BLE001
            pass
        self._rotate_step()

    def _stop_rotate(self, quiet=False, persist=True):
        self._rotate_running = False
        if persist:
            try:
                slideshow.set_config(enabled=False)
            except Exception:  # noqa: BLE001
                self.slideshow_enabled_var.set(False)
        if self._rotate_job is not None:
            try:
                self.root.after_cancel(self._rotate_job)
            except Exception:  # noqa: BLE001
                pass
            self._rotate_job = None
        try:
            self.rotate_btn.configure(text="开始轮换")
        except Exception:  # noqa: BLE001
            pass
        if not quiet:
            self.rotate_status_var.set(f"已停止（本次切换 {self._rotate_count} 次）")
        self._slideshow_refresh()

    def _rotate_step(self):
        """定时切一张；目录为空或应用失败时自动停止并给出原因。"""
        if not self._rotate_running:
            return
        # 触发本次的定时器已经消费掉，先清空句柄，避免手动调用时重复累积
        self._rotate_job = None
        files = self._rotate_images()
        if not files:
            self._stop_rotate(quiet=True)
            self.rotate_status_var.set("目录内已无可用图片，轮换已停止")
            return
        try:
            self._apply_rotate(files)
        except Exception as e:  # noqa: BLE001
            self._stop_rotate(quiet=True)
            self.rotate_status_var.set(f"轮换失败已停止：{e}")
            return
        self._rotate_count += 1
        self._rotate_index = (self._rotate_index + 1) % len(files)
        self.rotate_status_var.set(
            f"轮换中：已切换 {self._rotate_count} 次（共 {len(files)} 张）")
        try:
            minutes = max(1, int(self.rotate_interval_var.get()))
        except Exception:  # noqa: BLE001
            minutes = 10
        self._rotate_job = self.root.after(minutes * 60000, self._rotate_step)

    def _apply_rotate(self, files):
        """按当前模式套用这一轮图片；同时把路径回填到界面，便于再保存为方案。"""
        position = self.fit_var.get()
        if self.mode_var.get() == "single":
            img = files[self._rotate_index % len(files)]
            self.single_var.set(img)
            b.apply_single(img, position)
            return
        mapping = {}
        for i, r in enumerate(self.mon_rows):
            img = files[(self._rotate_index + i) % len(files)]
            r["var"].set(img)
            mapping[r["device_path"]] = img
        if mapping:
            b.apply_per_monitor(mapping, position)

    # ---------- 快捷键修饰键 ----------
    def _default_hk_mods(self):
        """读取已保存的修饰键选择，否则按平台返回默认值。"""
        saved = settings.load().get("hk_mods")
        if saved:
            return saved
        return "cmd+alt" if sys.platform.startswith("darwin") else "ctrl+alt"

    def _hk_help_text(self, label):
        sym = self._mod_symbol.get(label, label)
        return (f"{sym}+←/→ : 活动窗口移到上一/下一屏 · {sym}+↓ : 拉到当前鼠标屏幕\n"
                f"{sym}+1/2/3/4 : 左/右/上/下半屏\n"
                f"{sym}+5/6 : 最大化 / 居中\n"
                f"{sym}+Z : 撤销上一次移动 · {sym}+B : 回到上次摆放位\n"
                f"{sym}+S : 暂存窗口 · {sym}+D : 取回最早暂存的窗口\n"
                f"{sym}+7/8/9 : 三分屏（左/中/右）\n"
                f"{sym}+Shift+1/2/3/4 : 四象限（左上/右上/左下/右下）\n"
                f"{sym}+Q : 一键 2×2 排列最近四个窗口")

    def _current_hk_mods(self):
        """把用户选择的修饰键组合映射为 backend 的 MOD_* 位掩码。"""
        v = self.hk_mods_var.get()
        if v == "cmd+alt":
            return b.MOD_WIN | b.MOD_ALT        # macOS 上 MOD_WIN 即 ⌘
        if v == "ctrl+alt":
            return b.MOD_CONTROL | b.MOD_ALT
        if v == "ctrl+win":
            return b.MOD_CONTROL | b.MOD_WIN
        return b.MOD_CONTROL | b.MOD_ALT       # 兜底

    def _on_hk_mod_change(self, label):
        """用户切换修饰键：持久化并（若已启用）热重载快捷键。"""
        value = self._mod_value_map.get(
            label, "cmd+alt" if sys.platform.startswith("darwin") else "ctrl+alt")
        self.hk_mods_var.set(value)
        s = settings.load()
        s["hk_mods"] = value
        settings.save(s)
        self.hk_info["text"] = self._hk_help_text(label)
        if self.hk_enabled.get() and self.hk is not None:
            try:
                self.hk.stop()
            except Exception:  # noqa: BLE001
                pass
            self.hk = None
            self._toggle_hk()

    def _register_hotkeys(self):
        """把全部快捷键组合登记到 self.hk（已构造好的管理器）。"""
        mods = self._current_hk_mods()
        dk = b.DIGIT_KEYS
        self.hk.register(mods, VK_RIGHT,
                         lambda: b.move_active_to_next_monitor(1, use_pinned=False))
        self.hk.register(mods, VK_LEFT,
                         lambda: b.move_active_to_next_monitor(-1, use_pinned=False))
        self.hk.register(mods, VK_DOWN,
                         lambda: b.pull_window_to_cursor_monitor(use_pinned=False))
        self.hk.register(mods, dk[1],
                         lambda: b.snap_active("left", use_pinned=False))
        self.hk.register(mods, dk[2],
                         lambda: b.snap_active("right", use_pinned=False))
        self.hk.register(mods, dk[3],
                         lambda: b.snap_active("top", use_pinned=False))
        self.hk.register(mods, dk[4],
                         lambda: b.snap_active("bottom", use_pinned=False))
        self.hk.register(mods, dk[5],
                         lambda: b.snap_active("maximize", use_pinned=False))
        self.hk.register(mods, dk[6],
                         lambda: b.snap_active("center", use_pinned=False))
        self.hk.register(mods, dk[7],
                         lambda: b.snap_active("left-third", use_pinned=False))
        self.hk.register(mods, dk[8],
                         lambda: b.snap_active("middle-third", use_pinned=False))
        self.hk.register(mods, dk[9],
                         lambda: b.snap_active("right-third", use_pinned=False))
        self.hk.register(mods, VK_Z, lambda: self._undo_move())
        self.hk.register(mods, getattr(b, "VK_B", 0),
                         lambda: self._back_to_active_arranged())
        self.hk.register(mods, getattr(b, "VK_S", 0),
                         lambda: self._stash_active_shortcut())
        self.hk.register(mods, getattr(b, "VK_D", 0),
                         lambda: self._unstash_active_shortcut())
        for vk, zone in ((dk[1], "quad-tl"), (dk[2], "quad-tr"),
                         (dk[3], "quad-bl"), (dk[4], "quad-br")):
            self.hk.register(mods | b.MOD_SHIFT, vk,
                             lambda z=zone: b.snap_active(z, use_pinned=False))
        self.hk.register(mods, getattr(b, "VK_Q", 0),
                         lambda: self.root.after(
                             0, lambda: self._snap_four_quad(force_auto=True)))
    def _toggle_hk(self, quiet=False):
        import logging as _lg
        _log = _lg.getLogger("ui.hk")
        _log.info("HK-enter: enabled=%s hk=%s",
                  self.hk_enabled.get(), self.hk)
        if self.hk_enabled.get():
            if self.hk is None:
                try:
                    self.hk = b.HotkeyManager()
                except Exception as e:  # noqa: BLE001
                    _log.warning("HK-construct-failed: %r", e)
                    if quiet:
                        # 启动自动恢复失败：保留勾选状态，下次启动再试
                        self.status_var.set(f"全局快捷键恢复失败：{e}")
                    else:
                        messagebox.showerror("错误", f"快捷键初始化失败:\n{e}")
                        self.hk_enabled.set(False)
                    return
                try:
                    self._register_hotkeys()
                except Exception as _e:  # noqa: BLE001
                    import traceback
                    _log.warning("HK-register-failed: %r %s", _e,
                                 traceback.format_exc())
                    raise
                _log.info("HK-registered: %d 个组合", len(self.hk.hotkeys))
            self.hk.start()
            _log.info("HK-after-start: running=%s tap=%s",
                      getattr(self.hk, "_running", None),
                      bool(getattr(self.hk, "_tap", None)))
        else:
            if self.hk:
                self.hk.stop()
        # 记住开关状态，下次启动自动恢复
        s = settings.load()
        s["hk_enabled"] = bool(self.hk_enabled.get())
        settings.save(s)

    # ---------- 窗口管理 ----------
    def show(self):
        ok = True
        try:
            self.root.deiconify()
            self.root.lift()
        except Exception as e:  # noqa: BLE001
            ok = False
            logger.warning("唤醒窗口失败: %s", e)
        try:
            # 从托盘唤醒时刷新一次窗口列表，避免操作已关闭的窗口
            self._refresh_targets()
        except Exception as e:  # noqa: BLE001
            ok = False
            logger.warning("唤醒后刷新窗口列表失败: %s", e)
        try:
            self._apply_topmost()
        except Exception:  # noqa: BLE001
            pass
        # 回执告诉发起方「旧实例到底能不能显示窗口」：不能的话新实例会
        # 接管（杀掉僵死的旧进程并自己启动），而不是让用户对着空气点图标。
        cmd_channel.ack_open("ok" if ok else "fail")

    def on_close(self):
        self.root.withdraw()
        # 首次关闭时告知用户：窗口只是最小化到托盘，而非退出程序。
        # 绝不能用 messagebox：那是**模态**对话框，会阻塞整个 Tk 事件循环
        # （连 after 定时器都停摆），此时托盘命令轮询收不到、窗口无法被
        # 唤醒——用户看到的就是「程序打不开」。改用状态栏 + 托盘命令提示，
        # 不阻塞。
        if not getattr(self, "_close_hinted", False):
            self._close_hinted = True
            try:
                self.status_var.set(
                    "已最小化到系统托盘：双击 App 或托盘图标可重新打开。")
            except Exception:  # noqa: BLE001
                pass
            logger.info("窗口已最小化到托盘（首次关闭，状态栏提示）")

    def quit(self):
        # persist=False：退出只是停本次调度，不改「已启用」的持久化状态，
        # 否则下次启动幻灯片不再自动恢复
        self._stop_rotate(quiet=True, persist=False)
        if self._display_poll_id is not None:
            try:
                self.root.after_cancel(self._display_poll_id)
            except Exception:  # noqa: BLE001
                pass
            self._display_poll_id = None
        if self._display_settle_id is not None:
            try:
                self.root.after_cancel(self._display_settle_id)
            except Exception:  # noqa: BLE001
                pass
            self._display_settle_id = None
        if self.hk:
            self.hk.stop()
        # 告诉外层守护脚本「这是用户主动退出，不要重启」：守护靠退出码区分
        # 正常退出与崩溃，但 abort 类崩溃的退出码不可预期，用标记文件更可靠。
        try:
            import os as _os
            _flag = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                                  ".no_restart")
            with open(_flag, "w", encoding="utf-8") as _f:
                _f.write("1")
        except Exception:  # noqa: BLE001
            pass
        self.root.destroy()
