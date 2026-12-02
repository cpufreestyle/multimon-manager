# 交接 — multimon-manager（2026-11-28：UI 毛玻璃 + 「无法打开程序」根治 + objc 崩溃根治）

> 本文件是**当前**交接入口，读完即可接管。
> 代码根：`/Users/a1-6/AI Shared/repo/multimon-manager/`
> 版本 0.3.3 · `master` 与 `origin/master` **同步**，HEAD `3f45712`（以 `git log -1` 为准）
> 运行形态：`dist/多屏管理器.app`（源码分发：launcher 选一个能 import tkinter 的
> python 跑 `main.py`；桌面快捷方式 `~/Desktop/多屏管理器`）
> 上一轮（四格「排完就废」、顶边下压、容量预检、崩溃恢复弹窗）的细节保留在 §2.1–§2.10。

## 0. 一分钟速览

| 项 | 值 |
|---|---|
| 当前 HEAD | `3f45712`（`master` 与 `origin/master` 同步，工作区干净） |
| 版本 | 0.3.3 |
| 测试基线 | `python@3.14` 全套 **726 例 OK**（`skipped=73`，全部是 Windows 专属用例按平台跳过） |
| 运行形态 | `dist/多屏管理器.app` —— launcher 选一个真能 `import tkinter` 的 python 跑 `main.py` |
| 最近三条修复 | ① 关窗不再弹模态框（否则事件循环假死）② 二次启动唤醒已有实例 ③ 僵死实例自动接管 |
| 最近一条功能 | macOS 原生毛玻璃（`mac_glass.py`）+ 紧凑控件样式 |
| 单例锁 | `$TMPDIR/multimon_manager.lock`，**内容是主进程 PID**（新版本才有；旧版本是空文件） |
| 命令通道 | `$TMPDIR/multimon-manager.cmd`（命令；`send()` 写入时带发送者 pid）与 `$TMPDIR/multimon-manager.open.ack`（唤醒回执 `ok|fail <pid>`） |
| 排障第一站 | `$TMPDIR/multimon-manager.log`（**不是** `/tmp`，macOS 是 per-user TMPDIR） |

## 0.2 最近三轮增量（2026-11-22 ~ 28）

### A. UI 毛玻璃 + 紧凑布局（`05033c1`）

- 新增 `mac_glass.py`：**纯 ctypes** 调系统 Objective-C runtime，给 Tk 主窗口挂
  `NSVisualEffectView`（`NSVisualEffectMaterialUnderWindowBackground`），
  不引入 PyObjC（项目「零第三方依赖」是硬约束）。
- 窗口 `setOpaque:NO` + 清空背景 + `titlebarAppearsTransparent`；玻璃视图用
  `addSubview:positioned:relativeTo:` 插到底层（`NSWindowBelow`），
  **不拦截点击**，Tk 控件照常接收鼠标。
- 任何一步失败都 `logger.warning` 后回退普通界面，绝不影响排列功能。
  关闭方式：环境变量 `MMM_GLASS=0`。
- 真机验证：`screencapture -l <CGWindowID>` 抓单窗口能看出背后内容透出；
  运行日志出现 `mac_glass: macOS 毛玻璃已启用`。
- `ui._configure_compact_style()` 统一收紧 TButton / TCheckbutton /
  TRadiobutton / TCombobox / TSpinbox / TLabelframe 的 padding。
- 窗口工具的吸附按钮**必须保持三行**：两行版本经
  `tests/test_snap_rows_mapped.py` 实测会丢掉「释放窗口 / 暂存 / 取回 /
  测最小尺寸」四个按钮的映射（Tk packer 装不下就静默不映射，对象还在、
  command 还绑着，用户就是点不到）。

### B. 「无法打开程序」根治（`018bdcf` / `804bcc0` / `78e50f8`）

**现象**：双击 App 毫无反应、主窗口不出现；日志只有一行
「已有实例在运行，退出」。

**根因是四条叠加**（少一条都不会同时满足「点不开 + 进程还在」）：

1. `on_close` 只 `root.withdraw()`，进程不退出 → 单例锁一直被占。
2. 第二次启动走「记一行日志就 `return`」→ **静默退出**，用户零反馈。
3. `on_close` 首次关闭弹 `messagebox.showinfo` —— **模态框会阻塞整个 Tk
   事件循环**，`root.after` 定时器全部停摆，托盘命令轮询收不到。这是
   「假死」的真凶：窗口藏着、进程活着，但任何唤醒命令都没人处理。
4. `_start_command_poll` 是「先 `_poll_command()` 再 `after()`」，一次异常
   就永久断链（tkinter 会吞掉回调异常，只往 stderr 打）。

**修法**：

| 位置 | 改动 |
|---|---|
| `ui.on_close` | 去掉模态 messagebox，改状态栏提示 + 日志，事件循环不中断 |
| `ui._start_command_poll` | **先排下一次 `after` 再执行本次**，try/except + `logger.exception` |
| `ui.show` | `deiconify/lift`、`_refresh_targets`、`_apply_topmost` 分步 try/except；结束写 `cmd_channel.ack_open("ok"/"fail")` |
| `cmd_channel` | 新增 `ACK_FILE` 唤醒回执；`send()` 写入时带上发送者 pid |
| `main._acquire_lock` | 用 `os.open(O_RDWR\|O_CREAT)` + `r+` 取代 `"w"`（`"w"` 会先清空，把在跑实例的 PID 抹掉），拿到锁后写入自身 PID |
| `main._lock_holder_pid` | 先读锁文件里的 PID；旧版本留下的空锁文件用 `lsof -t` 反查 |
| `main.main` | 二次启动：发 `open` → 等回执 3s → 再独立确认主窗口真在屏上 → 都失败才判僵死 → 接管 |
| `main._take_over_stale_instance` | 杀掉**全部**本 App 残留进程（按 cwd + 包路径判定；不用 `pkill -f`，实测会连调用方 shell 一起杀、exit 137）；按启动时间过滤并排除自身/父进程，防止杀掉刚起来的自己 |
| `main.main` 接管分支 | 接管后最多试 5 次（每次 0.6s）拿锁——内核释放 flock 有延迟 |

**主窗口判定**：托盘面板标题也叫「多屏管理器」，必须用 `·` 后缀
（「多屏管理器 · michaelqiu 出品」）**且宽度 ≥600** 才算主窗口，否则会把
托盘面板误判成「窗口已经在屏上」。

**真机验证（2026-11-28 晚，全部实测）**：

- 点 X 隐藏 → 再启动 App → 日志
  `已向已有实例发送 open 命令` → `已有实例已恢复显示窗口`（**约 1 秒**），
  ack 文件内容 `ok 93835`，窗口回到屏幕，实例数保持 1 主 + 1 托盘。
- 僵死/多实例残留：日志 `旧实例无响应（pid=…），结束它并接管` →
  `已接管僵死实例，继续启动（第 1 次尝试）`，残留进程全部收敛。

### C. 上游 Windows 分支合并（`e7e249c` / `bfaf0c3`）

- 远端 `e7e249c` 带来 Windows 侧实现（防休眠 `SetThreadExecutionState`、
  `windows.py` 的四宫格/容量预检、`dragsnap.py` 鼠标钩子、`install.py`
  快捷方式、AppUserModelID、图标资源解析等），已 rebase 合入。
- 冲突只有 `ui._start_command_poll` 一处（两边都在修同一条轮询链），
  合并成「先排下一次 + `logger.exception`」一份实现。
- 上游带来的 Windows 专属用例在 macOS 上会 ImportError/断言失败
  （`test_install_shortcut_paths.py` 用 `winreg`、`test_app_icon.py` 用
  `C:\` 路径、`test_snap_two_side_by_side.py` 顶层 `ctypes.windll`）。
  已按平台 `skipUnless` / try-import 收敛（`bfaf0c3`），不再污染 macOS 基线。

## 1. 环境事实（接手前必读，能省几小时）

### 1.1 跑测试前必须先停掉 App 后台实例

`bash run_tests.sh` 会有 3 个 `test_single_instance` 失败，报 `应当能拿到锁`。**这不是代码 bug**——是 launchd 守护的 App 实例持着单例锁：

```
$ launchctl list | grep -i multimon
25389  0  application.com.cpufreestyle.multimonmanager.*
```

这些进程**不是** `Python main.py` 命令行形式，`pkill -f "main.py"` 匹配不到，`ps aux | grep 多屏管理器` 也常看不到（命令行被 launchd 改写）。

**首选：不停 App 也能跑全套**——锁路径跟着 `TMPDIR` 走，给它一个临时目录即可与运行中的实例完全隔离（本轮 687 例就是这么跑绿的，用户桌面不受打扰）：

```bash
TD=$(mktemp -d); TMPDIR="$TD" bash run_tests.sh
```

**要清场时**（例如要验单例行为本身）：

```bash
python3 -c "import main, os, signal; [os.kill(p, signal.SIGKILL) for p in main._our_process_pids()]"
sleep 2
lsof $TMPDIR/multimon_manager.lock   # 必须为空
bash run_tests.sh
```

`pkill -9 -f "多屏管理器"` 靠不住：主进程命令行只有 `Python main.py`，
匹配不到，于是一个残留实例就足以让整套单例测试红掉。`main._our_process_pids()`
按 cwd（打包运行是包内 `Resources`，源码运行是仓库根）+ 托盘完整路径判定归属，
不会误伤别的项目。**新版本会把主进程 PID 写进锁文件**，所以
`cat $TMPDIR/multimon_manager.lock` 就能看出是谁占着（旧版本留下的空锁文件
由 `lsof -t` 兜底反查）。

`pkill` 打中的可能只是外层 shell，**真正持锁的是它的 Python 子进程**：本轮杀完 bash 后 `lsof` 仍列出另一个 PID，按那个 PID 精确 `kill -9` 才释放。**别去删锁文件**——先 `lsof` 查清谁持着，删文件只会让下一个实例和残留进程同时跑。锁文件在
`/private/var/folders/rz/y1d6t55x5y90zd4q09s_9x000000gn/T/multimon_manager.l`
（**不是** `/tmp/`，macOS 的 per-user TMPDIR）。同理，日志在
`/private/var/folders/rz/y1d6t55x5y90zd4q09s_9x000000gn/T/multimon-manager.log`
——排查运行时问题先看这里，比复现快得多。

### 1.2 Python 解释器必须选对

`run.sh` / `build.py` / `run_tests.sh` 都按候选顺序挑「真的能 `import tkinter`」的解释器。当前机器上：

- `/opt/homebrew/bin/python3` → **3.15，没有 tkinter**（`ModuleNotFoundError: Unsupported platform for standard library module '_tkinter'`），用它会静默少跑一整批 UI 测试
- `/opt/homebrew/bin/python3.14` → **可用**，跑 UI 相关脚本一律用它

`~/.multimon_python` 若存在会优先生效；**不要**把它设成 `/usr/bin/python3`（系统 3.9 + Tcl 8.5 会导致 tkinter 窗口黑屏，这正是历史上「页面空白」事故的根因）。

### 1.3 改了代码必须重新打包才生效

App 从 `dist/多屏管理器.app/Contents/Resources/` 运行，不是仓库根。改完 `.py` 后：

```bash
python3 build.py          # 会保留 settings.json / layouts.json / quad_cache.json 等用户数据
open ~/Desktop/多屏管理器
```

`build.py` 的用户数据快照/恢复逻辑是刻意做的（见 commit `2445444`），别改成「全量拷贝目录」——那会把内置模板文件当用户数据搬来搬去。

## 2. 本轮改动的技术细节

### 2.1 竖排三栏精度（用户报「不准」）

**现象**：竖屏（Mi Monitor 1152×2048，`work_rect=(1512,-1066,1152,2048)`）上点「竖排上中下」，三段之间有缝、高度不等。

**根因**：原实现写完后读回实测，用「上一段实测底部 +1px」作下一段起点。macOS 有系统级钳制——标题栏占住顶部约 30px，窗口物理上贴不到 `work_top`，于是顶段被整体下压 31px；这个偏移被当作下一段的起点，一级级传下去。实测偏差：

| 段 | 修复前 | 修复后 |
|---|---|---|
| 上 | y +31, h=682 | y +31（物理下限，无法消除）, h=683 |
| 中 | y **+32**, h=681 | y **0**, h=683 |
| 下 | y **+32**, h **652** | y **0**, h=682 |

另有一个独立缺陷：`2048 % 3 = 2` 的余数只补给了末段，三段高度不等也加重观感。

**修法**：理想等分（`base = wh//3`，余数摊到前 `rem` 段，每段最多差 1px），中/下段起点按上一段**理想**高度累加。单段自身的钳制交给 `set_window_rect` 已有的幂等重设（`_suppress_undo` / `_internal`）消化。

顶段那 31px 是 macOS 的物理限制，**不要再试图用坐标消掉它**——历史上试过反向补偿，反而引入了更严重的漂移。

### 2.2 一次误判的纠正 + 授权失效可见化

**先纠正旧结论**：§2.2 早期把「按钮没反应 + 下拉选不到程序」归因于 TCC 授权被撤销，这个判断**不成立**。日志里的授权错误确实存在（1183 次），但窗口枚举失败时界面还能显示启动前的旧列表，真正让新会话按钮全哑的是下面 §2.3 的 `_refresh_targets()` 丢失。授权失效可见化本身仍保留——它是另一条真实故障路径，别再把它当作「下拉空 + 按钮哑」的首选解释。

**授权失效路径**：macOS 的 TCC 授权被撤销后，`osascript` 全部返回
`osascript is not allowed assistive access (-1719/-25211)`，几何写入静默失败。

日志里的铁证（1183 次）：
```
2026-11-07 20:09:50,482 WARNING windows_mac: AppleScript 执行失败:
  osascript is not allowed assistive access. (-25211)
```

**触发场景**：本轮我在 20:09 跑了 `run_tests.sh`，测试里的 monkeypatch 加上我多次用不同方式启动 Python，让 macOS 重新评估并撤销了授权。**下次自己跑测试也可能触发同样的事**，届时用户的 App 会突然「所有排列按钮失效」。

**修法**：不是恢复授权（那需要用户在系统设置里点），而是让失败可见——
- `windows_mac.py:456` `_osa()` 识别授权拒绝并置位，另加 `ax_permission_lost()` / `reset_ax_permission_lost()`
- `backend.py` 转发这两个函数给 UI
- `ui.py:1570` `_snap_failed_msg(what, need)` 优先返回「macOS 辅助功能授权已失效，请在『隐私与安全性→辅助功能』中重新勾选本程序」，而不是那句把人引向错误方向的「需要至少 N 个可操作窗口」

**给维护者**：若以后加新的排列入口，失败分支一律走 `self._snap_failed_msg(...)`，不要另写文案。

### 2.2.1 更正：§2.2 的根因判断对不上用户报的那次故障

**§2.2 早期把同一次故障归因于授权撤销，这个结论不成立**；上面 §2.2 已就地更正并保留证据链。

本轮复测拿到的反证：

- `windows_mac.ax_permission_lost()` 返回 `False`；`list_target_windows()` 当场返回
  7 个真实窗口；日志 00:45:13–00:45:19 有成功的 `移动窗口` / `四宫格排列完成`。
  授权没丢，窗口枚举和几何写入都是通的。
- 全新构建一次 UI，dump 所有 Combobox 的 `values`：目标窗口 / 并排左右 / 竖排上中下 /
  四格四角**全部是 `nvals=0`**——控件在，但候选列表是空的，点开自然「看不到程序」。
- `self._target_map` 只在 `_refresh_targets()` 里创建，而 `_snap_two_side_by_side`、
  `_snap_three_stack`、`_on_target_selected` 是无保护直读。映射不存在时这三个处理器
  一执行就 `AttributeError`，被 Tk 回调吞掉——表象正是「排列按钮点了没反应」。

**真正的根因**：`ui.App.__init__` 里那次 `self._refresh_targets()` 被弄丢了。
`git show 696a511:ui.py` 第 147 行还在 `_build()` 之后调它；`9a7b118`
（极简/高级双模式）重写 `__init__` 时漏掉，之后再没人补上。启动路径上
`_refresh_targets()` 只剩三个调用点：「刷新列表」按钮、`show()`（托盘唤醒）、
显示器变化回调——用户不碰这三处，窗口下拉就永远是空的。

**影响范围**：只影响「新启动后没点过刷新列表/没从托盘唤醒过」的会话。
已经点过一次的会话不受影响，所以这个问题在手工测试里很难复现。

**修法**：[ui.py:166](file:///Users/a1-6/AI%20Shared/repo/multimon-manager/ui.py#L166) 在
`_build()` / `refresh_monitors()` 之后补回 `self._refresh_targets()`。
注意**不要**顺手加 `self._apply_topmost()`——那个方法早已改成「切换目标窗口置顶」的
按钮处理器，启动时调一次会真的去动别人的窗口。

**回归测试**：`tests/test_startup_window_lists.py`（4 个用例）。反向验证过：把这次调用
删掉，4 个用例里 3 个 failure + 1 个 error。

**给维护者**：§2.2 那套授权失效可见化本身仍然有用（授权确实可能被撤销，那是另一条
真实故障路径），保留。但再遇到「按钮没反应 + 下拉空的」组合，先查
`_refresh_targets()` 在不在启动路径上，别再往授权上靠。

### 2.3 本轮新增/改动的文件

| 文件 | 改动 |
|---|---|
| `windows_mac.py` | 三栏理想等分；`_osa()` 授权检测 + `ax_permission_lost()` / `reset_ax_permission_lost()` |
| `backend.py` | 转发 `ax_permission_lost` / `reset_ax_permission_lost` |
| `ui.py` | `_snap_failed_msg()` / `_open_ax_settings()`；并排/竖排/四宫格三个失败分支改走前者 |
| `tests/test_three_stack_geometry.py` | **新增** 5 个用例（理想几何 + 中下段不吃实测偏移） |
| `tests/test_ax_permission.py` | **新增** 5 个用例（授权拒绝识别，且不误判普通语法错误） |

`test_mid_and_bottom_use_ideal_origins` 是本次修复的核心回归：它 monkeypatch `set_window_rect` 模拟「顶段被下压 31px」，断言中/下段起点仍按理想高度算。修复前它是失败的（三段总高 2015 ≠ 2048）。

## 2.5 顶边下压补偿（本轮核心，接手者必读）

**用户报的现象**：「有些窗口无法手动移动 / 拖不动」「排列不准」。

**根因**：macOS 不让窗口盖住菜单栏。在非主屏（如 Mi 竖屏 1152x2048，
work_top=-1066）贴顶放置时，窗口顶边被系统整体下压 **31px**（实测
WorkBuddy / Comet / OneNote / ChatGPT / 系统设置 / Marvis 全部一样——是
**屏级**限制，与窗口无关；主屏 work_top=34 不压）。此前三栏/四格只按理想
格子写坐标，最上面那块实际比目标低 31px 且高度没变 → 底边比格子低 31px →
**压住第二块** → 下层窗口的标题栏被上层的画面盖住，用户点标题栏抓到的是
上面那扇，表现就是「这扇窗拖不动」。

**修复**：新增 `windows_mac.py:place_tile()`——写入目标后读回，若顶边被
下压 dy px，就把高度从 h 减到 h-dy 并**保持底边不动**再写一次。消费方：
`snap()`（所有单窗分区）、`snap_two_side_by_side()`（左右/上下并排）、
`snap_three_stack()`（顶段）、`_quad_write()`（四宫格贴顶的格子）。偏差
报告用 `_last_quad_written`（补偿后的实际写入值）作基准，菜单栏占位不再
被误报成「不准」。

**防误判**（都在 place_tile 里）：App 把尺寸钳在别处时读回的宽高与请求
不一致 → 不补偿；CG 几何写前写后完全一致（写入没生效）→ 不补偿；补完后
高度 < 120px（格子被压成一条缝）→ 保持原高度，宁可轻微重叠。

**测试**：`tests/test_top_push_compensation.py` 新增 6 例（补偿/不补偿/
钳制/写入无效/缝保护/三栏无重叠）。当轮 `run_tests.sh` → `Ran 442 tests / OK`
（当前全套 687 例，见 §0 与 §2.7）。

**真机验证**：`python3 tests/verify_stack_portrait_real.py` 三段首尾相接、
无重叠、末段收在屏幕底（顶边内缩 31px 属菜单栏占位，判据已按「不重叠」
重写）。`tests/verify_portrait_zones_real.py` 把「App 自身尺寸钳制」单独
归类不计入几何偏差（真机 Marvis 最小 900 宽、系统设置 754，塞不进窄格是
App 限制不是程序不准），合计不准 0。

## 2.6 四格容量提示与 packer 行宽（2026-11-08 追加）

`quad_capacity()` 新增 `alt`：点名屏排不满时，实算别的屏能否排满（横屏优先），
界面直接报「换 Big 可排满」；没有合适的屏才退回「全排需 W×H」。容量文案不再
重复工作区尺寸。

`alt` 的候选屏只取横屏：自动选屏与 `_quad_place()` 都不会主动把四宫格窗口
送到竖屏，容量提示也不该给出一条与正式排布相反的建议。找不到可排满的横屏
时保持 `alt=None`，界面退回「需 W×H」或「最多排 N/M」。

这一行曾因容量文字过长把行尾「自动四窗」按钮挤出映射：带尺寸的旧文案 362px，
整行自然宽 1012px，而窗口最小尺寸下可视宽只有 765px。修法是屏下拉、网格、
按钮先 `pack`，容量标签最后 `pack(fill="x", expand=True)`；纯说明性的
「点格=填/清空 · 拖分割线=改比例」标签并进画布 tooltip。实测本机三组真实
选择文案 145~220px，容量标签可用 317px，全部完整可读，按钮 `mapped=True`。

## 2.7 四格「排完就废」的三处根因（2026-11-13，HEAD `4187716`）

接手的是一批**未提交的在制品**：2×2 功能（`snap_four_quad`）本身早已实现并提交，
但工作区里躺着三个让它「排完就废」的缺陷。三个都先写反向验证用例（红），再改（绿）。

### A. 排列处理器自己删掉刚写的记忆

`_snap_two_side_by_side` / `_snap_three_stack` / `_snap_four_quad` / `_fill_grid`
末尾各有一段「释放记录：让用户后续手动拖动不被触发器吸附回去」，对刚排的每个
窗口调 `release_window()`。但 `set_window_rect` 在写入时就同时写了**两份**记忆
（`push_undo` → `_undo_stack`，`remember_arranged` → `_last_arranged`），这段等于
排完立刻把两份都清掉：「撤销移动」和「回摆放位」对刚排的窗口一律失效。

理由本身也站不住：`_last_arranged` **没有任何自动消费方**（只有「回摆放位」
按钮读它），不存在「排完会被自动吸回去」这回事。所以整段删除，释放改由用户点
「释放窗口」显式触发（`ui.py:574`，上一提交 `0f34b47` 加的按钮）。
顺带删掉从未被任何地方调用的 `windows_mac.release_all_windows()` 及 `backend` 转发。

回归：`tests/test_arrange_keeps_memory.py`（4 例）。替身 snap **复刻真实副作用**
（两份记忆都写），再调真的 `release_window`，断言记忆仍在——不是数 mock 调用次数。

### B. 主窗口兜底覆盖用户点名的 `#序号`

`hwnd` 形如 `「应用名::窗口名#序号」`，序号是同名窗口里的 1-based z-order。
Electron 类 App 会把一个 84x77 的输入法面板放在 AX `window 1`，所以此前加了
`_ax_main_window()` 兜底（优先 `AXStandardWindow`，其次 `AXMain=true`）。
但兜底是**无条件**的：几何匹配偏差 > 64px 时，即使用户点的是 `#3`，也会被改写成
主窗口 → 排第 3 扇动的却是第 1 扇（UU远程 6 扇窗的场景直接踩中）。

修法：`_ax_window_by_geometry(app, rect, name=None, seq=None)` 与
`_ax_window_by_name(app, name, seq=None)` 增 `seq`；**带显式序号就禁用主窗口兜底**，
宁可回退按序号选，也不许换窗口。4 个调用点全部传 `seq`：`set_window_rect`、
`_readback_rect`、最小尺寸探测、`raise_window`。不带序号时兜底照旧生效。

回归：`tests/test_hwnd_seq.py::TestMainWindowFallback`（7 例，含「带序号不被劫持」
「不带序号仍享受兜底」「几何够准时仍优先几何」「AX 静默时返回 None」）。

### C. 一行塞 13 个按钮，packer 静默丢掉末尾三个

**这是最容易被误判成「功能没做」的一个**：Tk 的 packer 在容器放不下子控件时
**不报错、不映射末尾控件**。按钮对象存在、`command` 绑好、`btn.invoke()` 也能跑，
但界面上根本看不见——「释放窗口 / 暂存 / 取回」三个按钮就是这么消失的。
实测那一行自然宽 1005px，而窗口最小尺寸下可视宽只有约 775px。

修法：拆成三行（`ui.py:791`）——第一行 8 个（跨屏 3 + 半屏 4 + 最大化）、
第二行 8 个（居中 + 三分之一 3 + 四角 4）、第三行 5 个（撤销移动 / 回摆放位 /
释放窗口 / 暂存 / 取回）。`btns[:8]` 进第一行、`btns[8:]` 进第二行，第三行单独建。

回归：`tests/test_snap_rows_mapped.py`（3 例：21 个按钮都建出来了 / 最小宽度下
全部 `winfo_ismapped()` / 没有按钮超出画布右边缘）。**写这类测试有两个坑**：

- **不能 `withdraw()`**：窗口未映射时 packer 不受窗口宽度约束，所有按钮都「放得下」，
  映射与越界判定全部失真（本轮一度 21 个按钮全被误报越界）。
- **整个测试类只建一个 Tk root**（`setUpClass`）：macOS 的 Tk 在同一进程里反复
  建/销毁真实窗口会 SIGSEGV（退出码 139）。

### 真机验证（用户授权后做的，不是只跑测试）

重打包 → 重启 App → 走**出货路径**触发：`cmd_channel.send("snap_quad")`，由
`ui._poll_command`（`ui.py:4938`）在 Tk 主线程消费，转 `_snap_four_quad(force_auto=True)`。
注意 `CMD_FILE` 在 `tempfile.gettempdir()` 下，**必须用 App 真实的 TMPDIR**，
自己 export 一个临时目录会写到另一个文件、App 永远收不到。

排布前后用 `CGWindowListCopyWindowInfo` 读回几何对比。RV200 Pro（工作区
x=0 y=-1080 w=1920 h=1080）结果：ChatGPT `(0,-1049,960,660)`、
Qoder CN `(960,-1049,960,660)`、Tuanjie `(0,-389,1920,389)`——**0 实质重叠、0 越界**，
分割比例横向 50% / 竖向 63%。第 4 个候选 PommeToys（最小 540x760）被容量预检
挡在排布之外，而不是硬塞进去造成重叠——这正是 `quad_capacity()` 该有的行为。

### 2.8 全量单测挂死修复（2026-11-13 末，未提交）

**现象**：`unittest discover -p "test_*.py"` 全量会挂死——75s 后 SIGTERM / exit 137，
整套 CI 拿不到任何结果。根因用 `faulthandler.dump_traceback_later` 抓栈定位（非猜）：

- `ui.App.__init__` 构造期排 **7 个 `root.after`** 定时器
  （`_poll_taskbar` / `_poll_display` / `_poll_rehome_capture` / `_start_command_poll` /
  `_poll_rules` / `_slideshow_restore` / 600ms 的 `_toggle_hk(quiet=True)`）；
- `settings.json` 的 `hk_enabled=true` 让最后一个在 600ms 后注册 **21 组真机全局热键**并起 `CGEventTap` 线程；
- root 销毁时**没有取消这些 after** → 跨用例刷 `invalid command name`；
- 更致命：已映射（未 `withdraw`）的 Tk root 调 `root.update()` 在 macOS 上**永不返回**
  （栈停在 `tkinter/__init__.py:1314`），`test_snap_rows_mapped.py` 的 `setUpClass` 直接卡死 → 全量套件 SIGTERM。
  `update_idletasks()` 0.1s 返回且 packer 映射仍然有效，可替代。

**修法（生产 `ui.py` 零改动）**：

- 新增 `tests/ui_harness.py`：`build_app()` 在构造期**冻结** `root.after` / `after_cancel`
  （定时器只登记不排入 Tcl，并让 `settings.save` 空转），构造完恢复；
  `close_app()` 停后台对象 → `tk.splitlist(tk.call("after","info"))` 取消该解释器**全部** pending → `destroy`。
- 8 个界面测试改用该夹具；`test_snap_rows_mapped.py` 的 `update()` 换成 `update_idletasks()`。
- 新增 `run_tests_guarded.py` + `run_tests.sh` 接入看门狗：`signal.alarm(240，可 MMM_TEST_TIMEOUT 覆盖)`，
  超时打全线程栈 + 输出 `TEST_SUITE_TIMEOUT` 拒因 + `os._exit(124)`
  （**不能 `raise SystemExit`**——会被 unittest 当用例异常吞掉、退化成 rc=1，看门狗失效）。
- `--selfcheck` 用故意 sleep 的假套件反验看门狗 1s 内掐掉。

**三个坑（已踩过，复用价值高）**：

1. `tk.call("after","info")` 在 macOS Tk 返回**空格分隔字符串**，必须 `tk.splitlist`，
   直接 `for x in` 会按字符遍历 → 一条 pending 都取消不掉。
2. `raise SystemExit(124)` 被 unittest 框架吞成「用例错误」，rc 退化成 1，看门狗等于没装；
   必须用 `os._exit(124)`。
3. 夹具原名 `_ui_harness.py` 被项目 `.gitignore` 的 `_*.py` 忽略 → 改名 `ui_harness.py`
   （不匹配 `test_*.py`，所以不会被 discover 收集，专门给别的测试 import）。

**验证（全实测）**：

- 全量 `./run_tests.sh` → **508/508 OK（skipped=1，既有非 macOS skip）、89s、rc=0**（原挂死/exit 137）。
- 夹具回归 `tests/test_ui_harness.py` 10/10；看门狗 `--selfcheck` PASS（假套件 1s 内被 124 掐掉）。
- **mutant 8/8 全按指定用例变红**（定时器集合 / settings 写入 / after 取消 / 裸 App 构造 /
  update 回归 / close_app 接线 / 栈打印 / alarm），还原后基线仍绿——确认真绿非假绿。
- 副作用审计：全量日志 `invalid command name`=0、热键注册行=0；`settings.json` SHA256 不变；
  Dock 两个偏好键（`autohide-delay` / `autohide-time-modifier`）仍「不存在」→ **本轮没碰用户系统**。

**状态更正（2026-11-28）**：本节内容当时确实未提交，但已在后续提交中入库，当前 `master` 与 `origin/master` 同步、工作区干净。原文的「未提交」只描述2026-11-13 那一刻。要跑全套现在用
`TD=$(mktemp -d); TMPDIR="$TD" bash run_tests.sh`（看门狗保护，不会再挂死）。

### 2.9 网格/并排容量预检 + 一键探测最小尺寸（2026-11-22，已提交）

- `grid_plan.capacity()`：按虚拟桌面与每格尺寸算「最多排几个、差多少像素、哪些窗口还没测过最小尺寸」。
- `ui._update_grid_capacity()`：换布局 / 改行列数 / 勾屏 / 排列完成后都会刷新容量行；
  容量标签**最后 pack 且 fill/expand**，否则长文案会把屏勾选框挤出可视区（老坑）。
- 「测最小尺寸」按钮（吸附第三行末尾）逐个缩小窗口读回再放回原位，让容量提示第一次就有依据。
- 并排/竖排的状态栏补 `_line_capacity_note` 差额提示。

### 2.10 macOS「上次 Python 意外退出」恢复弹窗（2026-11-22，已提交）

**现象**：反复弹
`The last time you opened Python, it unexpectedly quit while reopening windows. Do you want to try to reopen its windows again?`
而且**阻塞启动**——log 停在「四宫格缓存已读入」，界面要等有人点按钮才继续。

**根因**：本应用跑在 `Python.app/Contents/MacOS/Python` 上，进程归属 bundle
`org.python.python`。系统把**任何** python 进程的崩溃记到这个 bundle 头上
（实测崩溃报告 41 个历史 + 12 个新增，全由 Codex 启动的玻璃效果探针触发，
栈停在 pyobjc `id_to_python`，应用自身日志 0 错误）。只要记过一次崩溃，
下次启动就弹框；主进程 abort 被守护脚本拉起时再弹一次 → 「反复弹」。

**修法（全在 `build.py` 的 `_LAUNCHER`，不动应用代码）**：

1. `mmm_clear_python_restore_state()`：删掉
   `~/Library/Saved Application State/org.python.python.savedState`（弹窗触发源），
   并写三个偏好键 `NSQuitAlwaysKeepsWindows=false` / `NSDisableRelaunchOnReopen=true` /
   `ApplePersistenceIgnoreState=true`。
2. **每次**拉起 python 前都调一次——守护脚本重启链上每一步都不漏。
3. 写失败不再 `>/dev/null 2>&1` 吞掉，记进 `$TMPDIR/multimon-manager.log`（此前失败过但看不到）。
4. `--print-python` 分支跳过清理：单测跑它时不该改用户系统偏好。
5. `MMM_DEFAULTS_BIN` 可注入假 defaults，便于测试不碰真实系统。

**测试**：`tests/test_launcher_crash_dialog.py` 3 例（假 HOME + 假 defaults + 假 python）：
遗留 savedState 被删、三个键都写过、主进程 abort→重启链第二轮再清一次、
`--print-python` 不写偏好。当时全套 **583 例 OK（skipped=1）**（现在是 687 例，多出来的主要是 Windows 侧用例与唤醒/接管回归）。

**真机验证**：冷启动 5s 出界面（原要等 1 分钟）、无弹窗；手工造一个假 savedState 再重启，
日志出现 `[launcher] 已清理遗留的 Python 窗口恢复状态`，目录确实消失。

**注意**：`~/Library/Saved Application State/` 本身可能不存在，属正常；
`defaults domains` 里查不到 `org.python.python` 不代表没生效，那是 cfprefsd 缓存的域名列表。

## 2.11 objc_msgSend 野指针段错误根治（2026-11-28 追加）

### 现象

真机连续三次 `EXC_BAD_ACCESS`（SIGSEGV），崩溃报告在
`~/Library/Logs/DiagnosticReports/Retired/Python-2026-11-28-*.ips`
（16:04 / 19:21 / 19:58 / 20:27 四次），栈**完全一致**：

```
libobjcMsgSend.dylib objc_msgSend 56
libffi.dylib ffi_call_SYSV 80
_ctypes.cpython-314-darwin.so _ctypes_callproc 756
... Python 帧 ...
_tkinter.cpython-314-darwin.so PythonCmd
libtcl9.1.dylib TclNRRunCallbacks / AfterProc / TimerHandlerEventProc
```

即：**Tcl 定时器回调 → ctypes → objc_msgSend 打到野指针**
（地址 0x0 / 0x7500000000 / 0x7700000000）。

### 根因：共享的 ctypes 函数对象被就地改写签名

旧 `monitors_mac._ns_screen_frames()` 这么写：

```python
objc.objc_msgSend.restype = ctypes.c_void_p
objc.objc_msgSend.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
arr = objc.objc_msgSend(cls, objc.sel_registerName(b"screens"))
...
objc.objc_msgSend.restype = NSRect          # ← 同一个函数对象，又被改
f = objc.objc_msgSend(scr, sel_frame)
```

关键点：**ctypes 的 `CDLL.__getattr__` 会把取到的函数对象缓存到 CDLL 实例上**，
所以 `objc.objc_msgSend` 是**同一个对象**；而 `monitors_mac._objc` 是**模块级
全局**，于是这份 `restype/argtypes` 是**跨线程共享的可变状态**。

并发调用方（两条路径都到 `_ns_screen_frames`）：

| 线程 | 路径 | 频率 |
|---|---|---|
| 主线程 | `_poll_display`（`after` 定时器）→ `enum_monitors(force=True)` → `_compute_work_areas` | 每 1.5s |
| 热键 worker 线程 | `b.snap_active()` / `move_active_to_next_monitor()` → `enum_monitors()` | 每次热键 |

两边交错改写同一份签名 → 互相把对方踩坏 → ctypes 按**错误签名**调用
`objc_msgSend` → 指针被当成另一种类型解释 → 段错误。

**可复现**：4 线程并发跑 `_ns_screen_frames()`，几秒内即打出成片
`读取 NSScreen 失败: 'NSRect' object cannot be interpreted as ctypes.c_void_p`
/ `this function takes at least 3 arguments (2 given)`。

### 修复（`monitors_mac.py`）

1. **每种调用签名预编译一个独立的 `CFUNCTYPE`**（`ptr` / `uint` / `at` / `rect`），
   签名在创建时固定，调用期间不再被改写 —— 天然线程安全。
   用 `ctypes.CFUNCTYPE(...)(("objc_msgSend", objc))` 按「名字, 库」取地址，
   避开 `CDLL.__getattr__` 的函数对象缓存。
2. **锁串行化整个 objc 调用序列**（`_objc_lock`）：NSScreen 不是线程安全的，
   同一时刻只允许一个线程进入。
3. `_load_objc()` 加一次性初始化锁，避免并发首次加载时出现半初始化状态。
4. `count` 截断到 ≤16：这是从 ObjC 侧读回的原生值，异常时 `range()` 会
   构造超大列表把进程拖死。

**注意**：`dock_icon_mac.set_dock_icon()` 与 `mac_glass.apply()` 也改写
`objc_msgSend` 签名，但它们**只在启动时主线程调用一次**，且各自持有独立的
CDLL 实例（`mac_glass._ObjC.__init__` 每次 `LoadLibrary` 新建），**不用改**。
只有 `monitors_mac._objc` 是模块级共享且在轮询路径上被反复并发调用。

**测试**：`tests/test_objc_thread_safety.py` 6 例。关键断言是
「调用前后共享 `objc_msgSend` 的 `restype/argtypes` 必须原样不变」
（断言前先把签名重置成基线，避免用例顺序依赖导致假通过）；
并发用例同时断言日志里没有出现「读取 NSScreen 失败」。

**验证**：修复前把实现回退 → 签名断言失败（restype 变成 `NSRect`）+
并发用例捕获到 12 次签名错乱；修复后全绿。全套 **698 例 OK（skipped=73）**
（基线 687 + 三栏自愈 5 + 本次 6）。

## 2.12 三栏「尺寸上限」自愈（2026-11-28 追加，接 §2.11 之后）

### 现象

`tests/verify_stack_portrait_real.py` 真机验证（Mi 竖屏 work 1512x2048）
跑出 FAIL：末段底边 560 ≠ 期望 982。

根因是**第二类钳制**，方向与最小尺寸相反：某些 App 有**最大尺寸**。

| 窗口 | 请求 | 实测 | 类型 |
|---|---|---|---|
| System Settings | w=1152 | 754 | App 最大窗宽（AXMin/MaxSize 是 missing value） |
| 千问办公控制器 | h=672 | 260 | 固定尺寸面板 |

四宫格早已处理这一类（`_QUAD_MAX_CACHE` + 只收紧不放宽 + 二趟重排），
三栏此前只学最小尺寸、没学上限。

### 改动（`windows_mac.py`）

1. 学习循环第三类约束：读回比「实际写入高度」更小 → 尺寸上限，记进
   `_QUAD_MAX_CACHE`（新增 `_quad_max_remember`，按轴合并、只收紧不放宽）。
2. `_three_stack_heights` 新增 `maxes` 参数（**按段顺序**的高度上限列表）。
   削到上限后余量补给**前面的段**——三栏自上而下、末段固定占底部，余量必须
   优先给靠上的段，否则末段浮在中间、底部空一大截（实测底部空 251px）。
   让位后末段正好贴住屏底（722+260=982）。
3. **上限判定基准 = 实际写入的高度**（`place_tile` 返回值，含顶边下压补偿），
   不是理想高度。真机顶段请求 684、菜单栏下压后实际写入 653；拿请求高度去比
   会把 653 当成 App 的尺寸上限记进缓存，让该窗口**永久**只能占矮格子。
   四宫格 `_quad_write` 早已踩过这个坑（注释在 `place_tile` 上）。

### 真机复验

`tests/verify_stack_portrait_real.py`（2026-11-28）：三段偏差 **(0,0,0,0)**，
三段首尾相接、无重叠、末段收在屏底；误判日志消失，条带学习后一趟到位。

### 测试

`tests/test_three_stack_geometry.py` 新增 6 例：上限学到并落盘、末段格子不超过
App 上限、末段贴住屏底、以及「菜单栏下压不得被误判成尺寸上限」。
红绿都实测过：回退实现时最后一条失败（上限被误记为 `(1152, 652)`）。
全套 **704 例 OK（skipped=73）**。

## 2.13 三栏的两个隐藏 bug + 验证脚本失真（2026-11-28 追加）

### Bug 1：上限学习的日志格式化抛异常，中断整个学习循环（严重）

`三栏：%s 最大尺寸 %dx%d（要求 %dx%d）` 的最后一个参数传成了整个
`want_h` **列表**（应取 `want_h[i]`），logging 格式化时抛
`TypeError: %d format: a real number is required, not list`。

logging 把格式化异常吞掉（只在 stderr 打一行 `Logging error`），但它发生在
**学习循环中间** → 异常向上抛 → 后续重排全部中断 → 末段没贴住屏底。

**只有 App 有尺寸上限时才会走到这条路径**，所以之前一直没暴露——真机第一次
出现有上限的窗口（Keyboard Setup Assistant 宽 800）才撞上。

### Bug 2：条带学不到 → 顶段压住中段

条带学习的判据掺了高度条件（`abs(读回高 - 写入高) <= 8`），本意是防「窗口
没写动就拿旧位置当条带」。但顶段**同时**被 App 最小尺寸顶大时（真机
zenclean 最小高 752 > 格子 683），读回高度 ≠ 写入高度 → 判据不成立 →
条带永远学不到 → 后续分高一直按整屏高 2048 算 → 顶段比工作区高出一个
条带 → **压住中段 23px**（脚本报 FAIL）。

条带是**位置**概念，与高度无关。改判据：

- 优先用 `place_tile` 返回的下压像素（它内部用 CG 几何确认过写入生效）；
- 它在下压与尺寸钳制同时发生时会返回 0（`place_tile` 检测到读回尺寸与请求
  不符就放弃补偿），此时回退到「读回 y − 请求 y」，并用**宽度一致**确认
  写入确实生效。

### 验证脚本之前在验不存在的行为

两个真机脚本的期望值算法都与实现不同源：

| 脚本 | 问题 | 后果 |
|---|---|---|
| `verify_portrait_zones_real.py` | ① 竖屏方位没旋转（实现先过 `portrait_zone`，竖屏 `left-third`→`top-third`）② 没复用 `gap_rect`（`window_gap` 是设置项）③ 钳制判定用 3px，把 6~12px 取整噪声也判成钳制 ④ 挑窗口不看能否缩放 | 一直报「合计不准 0」，看着像通过，实际 7/7 全被判钳制而**不计入**——一个格子都没验 |
| `verify_stack_portrait_real.py` | 期望值事后用缓存重算，与实现真正写下的目标不是一回事（有上限时实现缩格让位，重算仍给理想等分 → 报 672px 假偏差） | 同上 |

修法：

- 期望值**必须与实现同源**：复用 `wm.portrait_zone()` / `wm.gap_rect()`；
  三栏脚本改成**拦截写入**，取每个窗口最后一次写进去的矩形（即实现自己的
  最终意图），「有没有做到」由「实测 vs 这个意图」判定。
- 窗口挑选：先用 `_QUAD_MIN_CACHE` 粗筛，再做一次**实测**（写入窄格尺寸
  读回，然后还原）。缓存按数据目录存放，跑仓库时读到的是仓库那份
  `quad_cache.json`，与 App 实际运行的 dist 包不是同一批 → 缓存只能当线索。
  主屏与竖屏的最窄格宽度不同（504 vs 378），两块屏各挑各的窗口。
- 还原环节区分「读回失败」与「未还原」：AX 读回瞬时失败会返回 `0,0,0,0`，
  旧代码把它当几何偏差报（真机误报 145px，窗口其实已还原）。

### 真机复验

- `verify_portrait_zones_real.py`：竖屏 7/7、主屏 7/7 全部 OK，偏差均
  `(0,0,0,0)`，0 个钳制。
- `verify_stack_portrait_real.py`：三段偏差 `(0,0,0,0)`，末段贴住屏底。

**结论：分区落位（zones）与三栏的产品代码本来就是对的，错的是验证脚本。**

### 测试

`tests/test_three_stack_geometry.py` 新增 5 例（条带在顶段被顶大时仍学到、
顶段不压住中段、末段贴住屏底、上限日志必须能成功格式化）。
红绿都实测过：回退 Bug 1 时日志格式化那条失败。全套 **708 例 OK（skipped=73）**。

## 2.14 代码精简与内存优化（2026-11-30 追加）

### 做了什么

| 改动 | 前 | 后 |
|---|---|---|
| `ui.py::_build_window_tools` | 540 行单函数 | 25 行主函数 + 8 个子方法 |
| `windows.py` / `windows_mac.py` 的 `fill_all_monitors` | 235 + 238 行（逐行重复） | 共用 `fill_plan.py`（243 行），两平台各约 110 行 |
| `windows_mac.py::_quad_overlap_metrics` | 内嵌在 `snap_four_quad` 里 | 提到模块级的纯函数 |

`windows.py` 2043→1919 行（-124），`windows_mac.py` 5230→5118 行（-112），
新增 `fill_plan.py` 243 行——重复的那份逻辑只留一份。

### 内存

**没有恶化，反而下降**：同条件下对比（git worktree 跑旧版 vs 当前版，各运行
6 分钟后采样 RSS 合计）：

| | RSS 合计 |
|---|---|
| 重构前 | ~71 MB |
| 重构后 | ~56 MB（-21%） |

主进程 44.6MB + 托盘面板 33.2MB（托盘是独立 Python 进程）。

**测量注意**：`ps -o rss=` 的输出要用 `awk` 按行求和，别把两次输出拼成一个
字符串再求和（我第一次就因此把 77.8MB 误读成 192MB）。RSS 本身在
48~87MB 之间波动（Python 堆随活动涨落），要看**稳定期**的值而不是刚启动
的瞬时低点。

### 怎么保证「零行为变化」

三种安全网，都已落库：

1. **控件树快照**（`tests/test_ui_window_tools_structure.py` +
   `tests/ui_window_tools_baseline.txt`）：记录窗口工具区 314 个控件的层级
   路径与类型。**只记结构不记文本**——文案里有随环境变化的部分（授权状态、
   快捷键说明会按平台改写），记进基线会每次运行都误报。
2. **差分等价性**（`tests/test_fill_plan_equivalence.py`、
   `tests/test_snap_four_quad_equivalence.py`）：把同一组输入分别喂给
   `git show HEAD:xxx.py` 的旧实现与新实现，比对返回值、每个窗口被写到的
   矩形（顺序也一致）、失败说明与实测落位。跨屏铺满 15 场景 × 2 平台、
   四宫格 20 场景。旧实现现场从 git 导出到临时目录，不入库。
3. **既有单测**：四宫格 82 例、跨屏铺满 6 例等原样保留，全套 **722 例 OK
   （skipped=73）**。

差分测试有两个坑（都已踩过并修好）：

- 夹具要**参数化**（`_run(..., _mod=...)`），否则新旧实现用的是同一个模块，
  比出来永远相同；
- `_last_quad_written` 是**模块级全局**，会被上一次运行残留（别的用例排过
  的窗口也在里面），跑之前必须清空，否则会报出「新版多了几个别人排过的
  窗口」这种假差异。

### 为什么没有机械拆分 `snap_four_quad`（590 行）

它内部有 119 个赋值变量、几十段精确的边界语义（最小尺寸只升不降、尺寸
上限只收紧不放宽、角与窗口的对应关系、装不下的窗口要放回原状…）。拆成
独立方法要么产生大量参数传递、要么需要引入状态对象——**复杂度反而上升**，
与「精简代码」相悖。改成只抽真正内聚、可复用的纯逻辑块（重叠度量）。

同理，剩余跨平台重复函数（`undo_last_move` 16 行、`stash_active` 28 行…）
相似部分大多是「平台无关骨架 + 平台 API 调用」，抽到公共模块要引入回调
参数化，收益不抵复杂度——**主动停手**。

### 真机复验

- `verify_stack_portrait_real.py`：三段偏差 (0,0,0,0)，末段贴住屏底
- `verify_portrait_zones_real.py`：竖屏 7/7 + 主屏 7/7 全部 OK，偏差均
  (0,0,0,0)

## 2.15 拖拽浮层点击穿透的 objc 野指针崩溃（2026-11-30 追加）

### 现象

真机概率性 `EXC_BAD_ACCESS`（`KERN_PROTECTION_FAILURE at 0x7a…/0x75…`），栈：

```
objc_msgSend ← ffi_call ← _ctypes_callproc ← PythonCmd ← AfterProc
```

即 **Tk `after` 定时器回调 → ctypes → objc_msgSend 野指针**。§2.11 修掉了
`monitors_mac._ns_screen_frames` 那处，但真机**又崩了**（00:16 / 00:49 两份报告），
说明还有第二处独立的 objc 野指针路径。

### 根因（实测复现，非读码推断）

`snap_preview._set_ignores_mouse_events` 把 `winfo_id()` 当 ObjC 对象直接发
`window` 消息。但 **Python 3.14 + Tcl 9.1 上 Tk 的 `winfo_id()` 不保证是合法
对象指针**——窗口未 realize / 已失效时是个非零野指针，`objc_msgSend` 读它的
isa 就段错误。而浮层 `show()` 正是在拖拽的 after 定时器里调用，所以栈顶是
AfterProc。

复现证据（用 `faulthandler` 抓 Python 栈）：对未 realize 的真实 Toplevel
`winfo_id()`、或任意非零垃圾值调用旧 `_set_ignores_mouse_events`，**稳定崩在
`snap_preview.py:149`**（`ffi_call→objc_msgSend`），崩溃地址与真机报告一致。

### 修复

不再碰裸 `winfo_id`。改为从 `[NSApp windows]` 按唯一标题（`_SNAP_TITLE`）定位
这个浮层的**活** NSWindow，只对 AppKit 亲自返回的指针发消息、且每次发前判空。
与 `mac_glass._window_for_title` 同一套安全模式。overrideredirect 无边框，标题
不显示但可被 AppKit 枚举匹配。

配套：`_enable_click_through` 空标题/精确匹配（避免误命中第一个窗口）；浮层
首次映射晚于第一帧时按帧重试至多 24 次（约 1.2s），不永久放弃；Windows 分支
保持 `winfo_id`→HWND 原样（HWND 是合法句柄，无效只返回错误、不崩）。

### 常驻崩溃诊断（本轮一并加）

`main.py` 与 `_tray_panel.py` 在启动最早处 `faulthandler.enable(file=...,
all_threads=True)`，把致命信号时的**所有线程 Python 栈**写到

- `$TMPDIR/multimon-manager-crash.log`（主进程）
- `$TMPDIR/multimon-tray-crash.log`（托盘）

历史上这类 C 层崩溃 try/except 抓不到、极难定位；现在真机再崩会直接留下
确切 Python 行。已实测验证诊断链路有效（用 `faulthandler._sigsegv()` 触发，
crash 日志正确记录了 Python 栈）。必须在 `import backend` 之前启用，才能覆盖
导入期崩溃。

### 测试

`tests/test_snap_preview_clickthrough.py` 4 例（坏/空标题返回 False 不崩、真实
浮层 `bound=True`、源码回归护栏）。全套 **726 例 OK（skipped=73）**。

### 教训

一个「objc 野指针崩溃」在这个项目里可能是**多处**同类 bug。§2.11 修了
monitors_mac，但 snap_preview 是独立的第二处。凡是「把某个指针直接 `msgSend`」
的地方都要问：这个指针是从 AppKit 拿的活对象，还是 Tk 给的 `winfo_id`？后者
在 3.14+Tcl9.1 上不可信。

## 2.16 显示器下拉截断 + 竖/横默认对应屏（2026-12-01 追加）

### 现象

用户实机反馈：**「截断看不清楚，竖屏和横屏就默认对应屏幕」**。截图显示
「竖排 / 四格 / 屏」三行的下拉里，条目是 `\.\DISPLAY1` 这类**设备路径**，
且「自动（按窗口所在屏）」也显示不全。

### 根因

1. Windows 上 `EnumDisplayMonitors` 给的设备名默认就是 `\.\DISPLAY2` 这种
   设备路径，对用户毫无意义，却要吃掉十几个字符；下拉控件宽度只有 91px
   （width=13），连「自动（按窗口所在屏）」这 120px 都放不下。
   更糟的是 **Tk 的下拉弹层宽度跟控件宽度走**——控件窄，弹出的列表也窄，
   于是列表里每一项都缺字，不只是当前值。
2. 「竖排上中下」适合竖屏、2×2 四宫格与并排左右适合横屏，这个对应关系
   本该由程序默认挑好，却要用户从（被截断的）下拉里逐条心算分辨率来认。

### 修复

- `_monitor_picker_label(index, m)`：条目改成
  「显示器N（主屏） 别名 WxH 竖/横」。用户设过别名（F6）才显示别名——
  那是有意义的区分，值得占宽度；没设别名就不显示设备名，靠编号 + 分辨率
  + 竖/横 区分。
- `_apply_monitor_default()`：竖排默认落竖屏、并排与四宫格默认落横屏；
  「移到指定屏」与方向无关，保持「自动（按窗口所在屏）」。
- `_mark_monitor_pinned()`：用户手动选过的下拉记进 `_monitor_pinned`，
  之后刷新显示器列表不再被方向默认值覆盖回去。
- `_fit_monitor_combo()`：按最长条目实算控件宽度（用 Tk 字体量字宽），
  行里放不下就退让，但至少要能显示「自动（按窗口所在屏）」。

### 真机复验

- 并排 → `显示器2（主屏）1920x1080 横`；竖排 → `显示器1 1080x1920 竖`；
  四格 → 横屏；移到 → `自动（按窗口所在屏）`。
- 列表里不再出现 `\.\DISPLAYn`。

### 测试

`tests/test_monitor_picker.py`：条目不含设备路径且带竖/横标记、下拉宽度够
显示最长一条、竖排落竖屏/四格落横屏、用户手动选过不被改回。

全量 `python run_tests_guarded.py`：**734 passed**（skipped=67）。

## 2.17 窗口图标：Tk 失败是静默的，必须自己验（2026-12-01 追加）

### 现象

用户实机反馈任务栏/标题栏上的程序图标「不见了」。放大截图后确认：那个图标
是 **Tcl/Tk 的羽毛**（解释器默认图标），不是本程序的双屏图标。

### 根因

Tk 的 `wm iconbitmap` 在 **.ico 解析不了**时**既不抛异常、也不设置**——窗口
就静默退回解释器的羽毛图标。日志里连一行警告都没有（异常在 Tk 内部被吞）。
所以「图标不显示」这类问题在日志里永远是查不到的。

代码里还有两个放大问题的口子：

1. `main.py` 里打包后找不到 `app.ico` 只打了一句 warning 就放弃，窗口
   必然是羽毛图标，没有任何兜底。
2. 覆盖 exe 重装时，shell 图标缓存里那条旧图标的**路径没变、只有 mtime 变了**，
   资源管理器/任务栏可能继续画旧图标。

### 修复

- `resources.resolve_app_ico()`：**保证**给得出一个 Windows 能读的 .ico。
  顺序：随包的 app.ico（必须是合法 DIB 条目）→ app.png 现转 → 内置纯 Python
  生成的多尺寸（16/32/48/64）设计图标。兜底产物写在 `%TEMP%\MultiMonManager`，
  **不在 _MEIPASS 里写**（那儿每次启动都会清空）。
- `resources._ico_entries_are_dib()`：校验 .ico 每个条目是不是标准 DIB。
  `.ico` 文件格式允许 PNG 压缩条目，资源管理器也认；但 Windows 的经典图标
  接口（ExtractIconEx / LoadImage / Tk 的 iconbitmap / PyInstaller 嵌 RT_ICON）
  一律按 BITMAPINFOHEADER 解析，喂 PNG 字节只会得到垃圾宽高。
- `main.py` 的 `_apply_window_icon()`：设完图标用 **WM_GETICON 验一遍**，
  没生效就用 Win32 的 `LoadImage` + `WM_SETICON` 直接补；并在**窗口显示之后
  再设一次**（任务栏按钮是在窗口首次显示那一刻创建的，若那时图标还没设上，
  任务栏就把羽毛缓存下来了）。
- `install.py` 的 `_refresh_shell_icons()`：装完发 `SHChangeNotify` +
  `ie4uinit.exe -show`，让 Explorer 立刻重画图标。
  **注意：shell32 只导出无后缀的 `SHChangeNotify`**（Unicode-only API），
  没有 `SHChangeNotifyW` / `SHChangeNotifyA`。

### 真机复验

- 启动日志出现两条 `窗口图标: ... 已生效=True`（启动时 + 显示后各一次）。
- 连续 5 次重启，任务栏图标稳定正确，无一次退回羽毛。
- 把 `asset_path` 打桩成「永远返回 None」模拟打包漏资源：兜底图标生成成功、
  是合法 DIB、**WM_GETICON 验得图标已设上**，渲染出来是正经的多屏图标。

### 测试

`tests/test_app_icon.py` 新增 10 条：坏 .ico（PNG 条目）判负、生成的 .ico 判正、
生成的 .ico 能被 Windows 的 `LoadImage` 读出来（16/32/48）、`resolve_app_ico`
在资源缺失/资源损坏时都有兜底、main.py 走的是 `resolve_app_ico` 且校验生效、
窗口显示后会再设一次、安装器会刷新 shell 图标缓存。

全量 `python run_tests_guarded.py`：**744 passed**（skipped=68）。

## 2.18 窗口标题收短成「多屏管理器」（2026-12-01 追加）

### 背景

用户截图里任务栏上那个按钮显示的是「多屏管」+ 被裁掉的尾巴，连着图标
一起看过去就觉得「图标也出问题了」。查下来：**任务栏上每一个应用的标签
都被裁**（设置 / 172.16 / Marv / Note. 全都只显示得下几个字）——是任务栏
本身太挤，不是我们标题的问题。

实测（同一个窗口用 Win32 改标题 A/B 对拍）：

| 窗口标题 | 任务栏上显示 |
| --- | --- |
| `多屏管理器` | 多屏管（裁） |
| `多屏管理器 · michaelqiu 出品` | 多屏管（裁） |

两者**完全一样**——任务栏的按钮宽度是它自己定的，跟标题长度无关。所以
「缩短标题让任务栏显示全」这条路走不通，别再试。

### 修复

标题仍然收短成「多屏管理器」，但不是为了任务栏，而是：

- 窗口列表 / Alt+Tab / 任务视图里，长标题本来也要被截，「多屏管理器」
  干净且完整；
- 品牌信息界面顶栏里本来有一份（ttk.Label「michaelqiu 出品」），标题里
  不必再塞一遍。

### 顺带锁住一处跨平台耦合

macOS 上靠**窗口标题**认出主窗口（判断「窗口在屏」）：主窗口与托盘面板
同名，都叫「多屏管理器」，改用**宽度**区分（主窗口最小 810 宽，托盘面板
只有 220）。这段只影响 macOS，Windows 上测不出来，只能靠断言钉住。

### 任务栏那个名字的真正来源（别再改窗口标题了）

任务栏按钮上显示的**不是窗口标题**，而是 shell 认定的**应用名**：

| 改什么 | 任务栏上显示 |
| --- | --- |
| 窗口标题 `多屏管理器` | Mul… |
| 窗口标题 `多屏管理器 · michaelqiu 出品` | Mul… |
| exe 的 FileDescription 改成「多屏管理器」 | Mul… |
| exe 的 ProductName 改成「多屏管理器」 | Mul… |

任务栏按钮上那个 `Mul…` 是 **ProductName 的旧值**（"Multi-Monitor Manager"）
被 shell 缓存下来的结果——改了 exe 的版本信息也不会立刻反映。

也就是说：**任务栏标签裁切这个问题，在应用侧改不动**。它由两件事决定：

1. 应用名（exe 的 ProductName，shell 缓存）；
2. 任务栏有多挤——这台机器上**每个**应用的标签都被裁（设置 / 172.16 /
   Marv / Note. 全都只显示得下几个字）。

要看到完整标签，只能从用户侧下手：任务栏里少钉几个应用，或者等 shell
换缓存。**不要再为这个去改窗口标题或版本信息。**

顺带把 exe 的版本信息统一成中文（与 README 的产品名一致）：

- `FileDescription` / `ProductName`：`Multi-Monitor Manager` → `多屏管理器`
  （资源管理器「详细信息」页、「程序和功能」里显示的就是它）；
- 卸载注册项的 `DisplayName`：`MultiMonManager {版本}` → `多屏管理器 {版本}`。

### 测试

`tests/test_window_title.py`：标题长度不超任务栏按钮容量、不带分隔后缀；
顶栏里仍有「michaelqiu 出品」；main.py 认主窗口的标题判断与实际标题一致。

全量 `python run_tests_guarded.py`：**747 passed**（skipped=68）。

## 3. 已知平台限制（不要「修」，已文档化）

`README.md:141` 记了一条：**窗口置顶切换是 Windows 独有**。macOS 的 `AXFloating` 写入被系统拒绝（-10006），SkyLight/CGS 接口从非 WindowServer 客户端调用无效。曾有人想「修好它」，结论是做不到，已在 README 明示不提供该按钮。

另：tkinter 的 `ttk::button` 不向 macOS 辅助功能暴露 `AXTitle`，所以 `osascript ... click button "竖排上中下"` 会失败（报 -1728 找不到）。**做 UI 自动化时不要走 AppleScript 点按钮**，用 `btn.invoke()`（在 Tk 实例内）或 CGEventPost 合成点击。

## 4. 未决 / 下一步

1. **工作区是干净的**：根因 A/B/C（`4187716`）、玻璃 + 紧凑布局（`05033c1`）、
   Windows 上游合并（`e7e249c`）、唤醒/接管（`018bdcf`/`804bcc0`/`78e50f8`）
   全部已提交并推送。改完 `.py` 记得按 §1.3 重新打包，否则改的是仓库、
   跑的是包里的旧代码。
2. **竖屏真机脚本**：`verify_stack_portrait_real.py` 与
   `verify_portrait_zones_real.py` 自动找 `height > width` 的屏，找不到就
   SKIP，不写死「小米屏」。两者入口有 `if __name__` 保护，`run_tests.sh`
   的 discover 不会加载，换屏后要手动跑：

```bash
python3 tests/verify_stack_portrait_real.py
python3 tests/verify_portrait_zones_real.py
```

注意：这两个脚本的窗口几何走的是 macOS 的 `windows_mac.py`
（`parse_hwnd` 收的是 `"App::标题::序号"` 字符串），在 Windows 上会直接
`AttributeError: 'int' object has no attribute 'partition'`——它们是 macOS
专属验证，换屏后要在 Mac 上跑。仓库路径已改成按 `__file__` 定位，不再写死
macOS 的旧绝对路径。
3. **真人鼠标点击仍未闭环**：`btn.invoke()` 验过绑定，托盘命令通道验过
   出货路径，「用户亲手点按钮」这一环仍待真人确认（AppleScript 点
   `ttk::button` 报 -1728；CGEventPost 可点原生窗口但点不到 Tk 按钮）。
4. **四窗 2×2 已存在**，叫 `snap_four_quad`（`windows_mac.py`，**别写死行号**，
   用 `rg -n '^def snap_four_quad'` 查）。带容量预检 `quad_capacity()`、
   最小尺寸缓存 `quad_cache.json`、智能四角分配、`quad_predict` 预演。
   改四宫格行为前先读这几个函数，别新写一套数学。
5. **改吸附按钮那一行时先看 §2.7 C**：加按钮很容易再次把行宽顶爆，而
   packer 是静默丢控件。加完跑 `tests/test_snap_rows_mapped.py`，它会在最小
   窗口宽度下逐个查映射。
6. **不要给 `on_close` 加回模态对话框**：`messagebox.*` 会阻塞 Tk 事件循环，
   直接复现「程序打不开」。`tests/test_close_does_not_block.py` 守着这条。
7. **主窗口判定不能用标题前缀**：托盘面板与主窗口同名（都叫「多屏管理器」），
   会误判成「窗口已在屏上」，于是永远不会接管。现在按**宽度**区分：
   `name == "多屏管理器" and w.get("w", 0) >= 600`（主窗口最小 810 宽，
   托盘面板只有 220）。旧文档里写的「`·` 后缀 + 宽度 ≥600」已随标题收短
   作废——窗口标题在 f20392c 里改了，那段判断必须同步改。
8. **接管逻辑不要用 `pkill -f`**：实测会连命令行里提到该字符串的调用方
   shell 一起杀掉（exit 137）。用 `main._our_process_pids()` 的 cwd 判定，
   并排除自身与父进程。

## 5. 快速命令

```bash
cd "/Users/a1-6/AI Shared/repo/multimon-manager"

# 跑测试（隔离 TMPDIR，不用停正在运行的 App）
TD=$(mktemp -d); TMPDIR="$TD" bash run_tests.sh

# 只有要验单例行为本身时才清场（见 §1.1）。
# 不要用 pkill -f "多屏管理器"：主进程命令行只有 `Python main.py`，匹配不到。
# 用项目自带的归属判定（按 cwd + 包路径，不会误伤别的项目/别的 shell）：
python3 -c "import main, os, signal; [os.kill(p, signal.SIGKILL) for p in main._our_process_pids()]"
sleep 2; lsof $TMPDIR/multimon_manager.lock    # 必须为空

# 看当前有哪些本项目实例（只读）
python3 -c "import main; print(main._our_process_pids())"

# 看单例锁持有者（退出码非空就是还占着）
lsof $TMPDIR/multimon_manager.lock

# 唤醒已隐藏的窗口（等价于托盘「打开」/ 二次启动发的命令）
python3 -c "import cmd_channel; cmd_channel.send('open')"
cat $TMPDIR/multimon-manager.open.ack

# 重新打包 + 启动
python3 build.py && open ~/Desktop/多屏管理器

# 看运行时日志（排障第一站）
tail -f /private/var/folders/rz/y1d6t55x5y90zd4q09s_9x000000gn/T/multimon-manager.log

# 枚举显示器 / 窗口（调试几何）
python3 -c "import monitors_mac as m; [print(i,x.device_name,x.work_rect) for i,x in enumerate(m.enum_monitors())]"
python3 -c "import windows_mac as w; [print(x['hwnd'],x['w'],'x',x['h']) for x in w.list_target_windows()]"
```
