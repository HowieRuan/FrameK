# FrameK · 原位观测工作站

**Every frame, a measurement.**

FrameK 是一套面向**材料溶胀 / 形变原位光学观测**的桌面工作站：把“工业相机取流 → 自跟踪虚拟千分尺测宽 → 实时溶胀趋势 → PIN 门禁 → 可复核的记录证据链”放进一个深色仪器风界面。它不绑定任何单一相机品牌：大恒、海康机器人、任意支持 GenTL 的工业相机、UVC 摄像头、图像 / 视频文件与内置合成演示源统一在同一套工作流里。

<p align="center">
  <img src="docs/screenshots/03_workbench_live.png" alt="FrameK 工作台 — 合成演示源实时测量" width="100%">
</p>

> 截图中为**合成演示源**（界面与记录中始终标注「合成演示 · 非实测」，不会伪装成真实相机数据）。

> 📖 **完整使用说明书：[docs/MANUAL.md](docs/MANUAL.md)** —— 安装与锁屏、输入源、测量轨的自动寻边 / 自动阈值 / 手动阈值 / 固定卡尺、记录与导出、文件格式、FAQ 都在这里。

---

## 目录

- [使用说明书（完整版）](docs/MANUAL.md)
- [为什么是 FrameK](#为什么是-framek)
- [核心特性](#核心特性)
- [界面一览](#界面一览)
- [支持的输入源](#支持的输入源)
- [安装与启动](#安装与启动)
- [PIN 门禁与数据安全](#pin-门禁与数据安全)
- [工作流：从取流到证据链](#工作流从取流到证据链)
- [测量原理](#测量原理)
- [记录文件结构](#记录文件结构)
- [设置项](#设置项)
- [快捷键](#快捷键)
- [独立打包（PyInstaller）](#独立打包pyinstaller)
- [测试](#测试)
- [项目结构](#项目结构)
- [与已有开源方案的差异](#与已有开源方案的差异)
- [已知限制与路线图](#已知限制与路线图)
- [许可与致谢](#许可与致谢)

---

## 为什么是 FrameK

> **名字**：`Frame` 代表每一帧都是一次测量（Every frame, a measurement.），`K` 让它像一个顺手的工具（Kit）。简短、好记，而且不把软件锁死在“溶胀”这一个词上——同一套取流、虚拟千分尺、趋势与证据链，也可以用于拉伸 / 收缩、位移、接触角、液滴轮廓等任意原位光学观测。

溶胀实验（水凝胶、聚合物薄膜、吸水树脂、纤维 / 膜材料）的原位光学观测通常长这样：相机软件里看画面，手动量两条边，再用秒表记事件、用另一个工具画曲线，最后整理表格写报告。FrameK 把这套流程收敛到一个可审计的工具里，并针对实验室共享工位加入 PIN 门禁。

设计上做了四个取舍：

1. **门禁先于一切** —— 启动时只存在锁屏窗口；PIN 校验通过之前，主窗口、相机后端、采集线程、缓存帧一律不创建。锁定 = 先销毁主窗口并释放相机，再显示锁屏。
2. **测量只信原始灰度** —— 画面增强（低照度拉伸）只影响显示；边缘检测、趋势、CSV 与存挡快照全部使用未经增强的原始灰度帧。
3. **测量尺会“跟着样品走”** —— 自跟踪虚拟千分尺在每一帧有效测量后缓慢跟进两条边缘，样品溶胀超出初始搜索半径时不会轻易丢锁；而报告值始终来自当帧实测，不来自缓动后的尺位。
4. **没有相机也能完整体验** —— 内置合成溶胀源（明确标注非实测）与图像 / 视频回放；前者用于演示与培训，后者可把离线拍摄的素材原样走一遍分析管线。

## 核心特性

- **PIN 门禁**：锁屏数字键盘 / 物理键盘输入；`scrypt` 加盐哈希存储；连续输错递增冷却且跨重启保持；空闲自动锁定（停止记录、关流、释放设备、销毁主窗）。
- **多厂商输入源**：大恒 Galaxy SDK（原生 `gxipy`）、海康机器人 MVS（原生 `MvCameraControl` ctypes）、通用 GenTL / GenICam（`harvesters`，自动发现 `.cti`）、UVC（OpenCV）、图像 / 视频文件回放、合成演示。按序列号去重，原生后端优先。
- **可配置的虚拟千分尺**：水平 / 垂直两种测量轨；**对比** `自动 / 暗样品 / 亮样品`；**捕捉** `自动捕捉 / 固定卡尺`；**阈值** `自动阈值（4×MAD 噪声自适应）/ 手动阈值（0.1–50 任意设定）`。
- **自动寻边与失锁重捕**：一键「自动寻边」在当前测量带内找最强的一对边界并把把手吸附过去；自跟踪（`α = 0.25`）在连续失锁时自动扩大到 4× 搜索窗重捕，并以 55%–165% 宽度门限防止误锁。
- **灰度剖面可视化**：画面叠层 + 剖面图显示灰度曲线、梯度曲线、搜索窗、`±阈值` 线与 `L / R` 亚像素边缘；状态行实时说明「自动阈值 / 手动阈值 · 自动识别 · 暗样品 / 亮样品」或失锁原因。
- **实时读数与趋势**：亚像素宽度（px）、溶胀率（%）、毫米换算（需标定 `px/mm`）；锁定率、灰度均值、最小梯度；趋势图支持 宽度 / 溶胀率 / 毫米 切换与 60 s / 5 min / 全部 窗口。
- **基线逻辑**：默认自动取首个有效宽度为基线；可手动「设基准」；「清除基准」后不再自动；记录开始时会重置趋势与时间原点。
- **证据链记录**：每个会话一个目录，包含 `session.json`（元数据、事件、快照索引、基线、采集参数）、`timeseries.csv`（UTF-8-SIG，可直接用 Excel 打开）、`snapshots/*.png`（原始灰度）。支持自动快照间隔、事件快照、手动快照与 CSV 导出。
- **记录页**：会话列表 / 搜索，摘要瓦片（峰值溶胀、最终溶胀、宽度范围、锁定率），趋势回放，事件时间轴，快照缩略图与原始灰度预览，导出 / 打开文件夹 / 删除。
- **设置页**：自动锁定时间、修改 PIN、从文件导入 PIN、分析频率、像素标定、快照间隔、记录目录、低照度显示增强、后端诊断。
- **无厂商 SDK 也可运行**：缺少某个 SDK 时对应后端显示为不可用 / 枚举为空，不影响其他后端与程序启动。

## 界面一览

| 锁屏（PIN 门禁） | 首次运行 · 创建 PIN |
| :---: | :---: |
| ![锁屏](docs/screenshots/01_lock.png) | ![首次运行](docs/screenshots/02_first_run.png) |

| 工作台 · 记录中 |
| :---: |
| ![工作台记录中](docs/screenshots/04_workbench_recording.png) |

| 记录页 · 证据链 | 设置页 |
| :---: | :---: |
| ![记录页](docs/screenshots/05_records.png) | ![设置页](docs/screenshots/06_settings.png) |

| 开始记录会话 | 快照原始灰度预览 |
| :---: | :---: |
| ![开始记录](docs/screenshots/07_start_session.png) | ![快照预览](docs/screenshots/08_snapshot_preview.png) |

## 支持的输入源

| 后端 | 依赖 | 接入方式 | 说明 |
| --- | --- | --- | --- |
| **大恒 Daheng** | 本机安装 Galaxy SDK（含 `Samples/Python SDK/gxipy`） | 原生 `gxipy` | 曝光、增益、限帧模式、帧率、链路带宽、ROI 可调；默认 `C:\Program Files\Daheng Imaging\GalaxySDK`，可用环境变量 `GALAXY_GENICAM_ROOT` 指向 `...\GenICam` 目录 |
| **海康机器人 Hikrobot** | 本机安装 MVS（`MvCameraControl`） | 原生 ctypes | 曝光、增益、帧率、ROI 等参数按能力暴露；SDK 缺失时静默跳过 |
| **通用 GenTL / GenICam** | `harvesters` + `genicam`（已列入 requirements） | 任意 GenTL Producer `.cti` | 按顺序查找 `.cti`：`FRAMEK_GENTL_PATH` → `GENICAM_GENTL64_PATH` → 项目 `gentl/` → 大恒 / 海康 / Basler 常见安装目录；可把任意厂商 `.cti` 放进 `gentl/` |
| **UVC / OpenCV** | `opencv-python` | 系统 USB 视频设备 | 即插即用；不支持曝光 / 增益等相机参数调节 |
| **图像 / 视频文件** | `opencv-python` | 「输入源 → 打开图像 / 视频文件…」 | 单张图像（PNG / JPG / BMP / TIFF / WebP）或视频（MP4 / AVI / MOV / MKV / WMV）循环回放，用于方法验证与离线复现 |
| **合成演示** | 无 | 设备列表中的「合成演示 · 溶胀样品（非实测）」 | 24 s 周期的收缩 / 溶胀（约 +25% / −18%），**仅显式选择时启用**，界面、CSV 与元数据始终标记为模拟 |

- 扫描在后台线程执行，不会阻塞界面；某个后端抛错只影响它自己的诊断条目。
- 同一台相机同时被原生后端与通用 GenTL 枚举到时，按序列号去重，优先展示原生后端。
- 大恒相机被 GalaxyView 或其他程序占用时会提示「设备正被其他程序占用…」，而不是抛出原始 SDK 报错。

## 安装与启动

**环境**：Windows 10 / 11 x64，Python 3.10 x64（已在 3.10.11 上测试）。界面为中文。

```powershell
# 1) 创建并激活虚拟环境（推荐）
python -m venv .venv
.\.venv\Scripts\activate

# 2) 安装依赖
python -m pip install -r requirements.txt

# 3) 启动（任选其一）
python -m framek
.\run.bat
python main.py
```

首次启动会进入「首次运行 · 创建访问 PIN」页面：可以直接导入默认路径 `D:\DATA\RHW\PIN.txt`（可用环境变量 `FRAMEK_PIN_FILE` 改写），也可以选择其他文本文件，或手动设置 4–12 位数字 PIN。创建完成后需输入一次 PIN 解锁——**创建后不会自动放行**。

### 关于相机 SDK

- 大恒、海康的 SDK 与 GenTL Producer（`.cti`）**不随本项目分发**，需要按厂商指引单独安装。
- 没有安装任何厂商 SDK 时，仍可使用合成演示源、图像 / 视频文件与 UVC 摄像头。
- 首次启动独立打包版时，Windows 防火墙可能询问是否允许 FrameK 访问网络——这是通用 GenTL 在探测 GigE 相机。仅使用 USB 相机、演示源或离线文件时可以直接取消，不影响使用。
- 运行数据默认写在项目根目录（打包版则写在 `FrameK.exe` 同级的）`config/`、`sessions/` 下；设置环境变量 `FRAMEK_HOME` 可整体改到其他目录。
- 其它 GenTL 相机：把厂商提供的 `.cti` 文件放入 `gentl/` 目录（见 `gentl/README.txt`）后重新扫描即可。

## PIN 门禁与数据安全

| 项目 | 行为 |
| --- | --- |
| 启动 | 仅创建并显示 `LockScreen`；`MainWindow`、相机后端、`CaptureWorker` 均尚未存在 |
| 校验 | 4–12 位纯数字；`hashlib.scrypt`（N=32768, r=8, p=1，16 字节随机盐）；比较使用 `hmac.compare_digest` |
| 存储 | 仅 `config/security.json` 保存盐、哈希与参数；**明文 PIN 不写入源码、日志、配置或会话文件** |
| 明文来源 | 默认仅用于「首次运行导入」或命令行工具 `tools/set_pin.py` 读取 `D:\DATA\RHW\PIN.txt`；读取后立即丢弃 |
| 节流 | 第 1 次输错无冷却，之后依次 5 / 15 / 30 / 60 / 120 / 300 秒；失败次数与截止时间写入 `config/lock_state.json`，重启不清零 |
| 手动锁定 | 右上角「锁定」、`Ctrl+L`、或关闭主窗口：先隐藏主窗口并弹出锁屏，再停止记录、断开相机、销毁主窗口；解锁后重建工作区并尝试自动重连上次输入源 |
| 空闲自动锁定 | 无可鼠标 / 键盘操作达到设定时长（1–60 分钟）即自动锁定；如当时有模态对话框（开始记录、修改 PIN 等），会先取消对话框再锁定 |
| 退出 | 锁屏上关闭窗口（Alt+F4）或主窗 `Ctrl+Q` 退出程序并释放全部资源 |

> ⚠️ 这是**应用级门禁**（防止未授权者看到画面、操作系统或触碰相机），不能替代 Windows 账户密码、BitLocker 等系统级安全措施。

命令行管理（不会打印或落盘明文）：

```powershell
python tools\set_pin.py import [--file D:\DATA\RHW\PIN.txt]   # 从纯文本文件导入并仅保存哈希
python tools\set_pin.py set                                   # 交互式修改 PIN（需先验证旧 PIN）
python tools\set_pin.py verify                                # 交互式验证并清零失败计数
python tools\set_pin.py status                                # 查看哈希 / 冷却状态
```

## 工作流：从取流到证据链

1. **解锁** → 工作台自动扫描输入源；首次运行且列表中有真实相机时会自动连接首个真实设备（合成演示源永远不会被自动选中）。
2. **选择输入源并连接**（如使用演示，请在「输入源」下拉框显式选择「合成演示 · 溶胀样品（非实测）」）。连接成功即自动开始取流。
3. **对准测量轨**：默认「自动捕捉 + 自动阈值 + 自动对比」，水平测量轨横跨画面中部。可点「自动寻边」把两条把手吸附到当前帧的边界；需要手动量取 / 对刻度时切到「固定卡尺」；阈值可切「手动阈值」自行输入。也可在画面上拖拽把手、测量带，或「重画」一条新的测量带；「重置」恢复默认比例。
4. **设基准**：首个有效测量自动成为基线（读数区显示「基线 … · 自动」）。需要自定义基线时点击「设基准」；「清除基准」后需手动重新设基准才会计算溶胀率。
5. **开始记录**：点击右上角「开始记录」，填写实验名称与备注。记录开始即重置趋势与时间原点，并写入「开始记录」事件。
6. **标记事件 / 保存快照**：记录过程中点击「开始溶胀 / 溶胀平衡 / 溶液更换 / 异常干扰 / 自定义… / 保存快照」，当时的时间点、备注与原始灰度 PNG 一并写入会话；系统还会按「快照间隔」自动保存快照。
7. **停止记录**：再次点击顶部按钮（或停止取流 / 锁定 / 退出时自动停止）。
8. **复盘与导出**：切到「记录」页查看摘要与趋势回放、预览快照、导出 CSV 或打开会话文件夹。
9. **锁定**：点击「锁定」回到 PIN 锁屏；相机流关闭、设备释放。再次解锁会自动尝试重连上次输入源（离线时给出提示并列出当前设备）。

## 测量原理

1. **测量带平均**：沿测量轨方向（水平轨取列、垂直轨取行）对带状区域取均值，得到一维灰度剖面 $P(x)$。
2. **平滑与梯度**：高斯平滑（`smooth`）后求一阶差分 $G(x)$。
3. **搜索窗**：每条边缘在「把手位置 ± 搜索窗」内寻找；两窗间隔至少 2.5 px，防止同时收敛到同一条边。
4. **对比极性**：`暗样品`（样品比背景暗）左边缘取负梯度峰、右边缘取正梯度峰；`亮样品` 相反；`自动` 在同一搜索窗内同时评估两种假设，先看哪一对通过阈值，都通过时取「两侧较弱者梯度」更大的一对。
5. **亚像素拟合**：取峰值及其左右邻点做抛物线插值，得到亚像素边缘位置；宽度 = 右边缘 − 左边缘。
6. **阈值与有效性判定**：`自动阈值` = `max(1.0, 4.0 × 1.4826 × MAD(G))`（梯度剖面的稳健噪声尺度，每帧重算）；`手动阈值` 使用用户设定值。左右边缘须有限、有序、宽度 > 1 px 且**两侧梯度强度均不小于阈值**，否则给出原因（`边缘对比度不足` / `未找到有效边缘` / `测量轨已关闭`…），该帧不进入趋势，记录行 `locked=0`。当帧阈值写入 `EdgeResult.threshold`、CSV 的 `threshold` 列，并以 `±阈值` 虚线画在剖面图上。
7. **自跟踪**：有效测量后，以 `α = 0.25` 将把手向实测边缘缓动：`a ← (1−α)·a + α·edge`，使搜索窗持续跟随缓慢溶胀 / 收缩的边界；报告宽度始终是该帧实测值。
8. **失锁自动重捕**：`自动跟随` 开启且连续 3 帧失锁后，每 3 帧用 4× 搜索窗（上限 200 px）重新检测；仅当新宽度在当前把手间距的 55%–165% 之间才接受并吸附把手。
9. **自动寻边**：在整条测量带上寻找最强的一对反号梯度峰（按当前对比模式），把两条把手吸附过去（`snap_edges`），用于初始对准或失锁后找回。
10. **固定卡尺**：`捕捉 = 固定卡尺` 时不做边缘检测，宽度直接等于两条把手的间距（`locked=1`，`strength_* / threshold` 为空）；适合对已知刻度或纯手动量取。
11. **溶胀率**：`(width − baseline) / baseline × 100%`；毫米读数 = `width / px_per_mm`（`px_per_mm = 0` 时隐藏毫米）。

## 记录文件结构

```
sessions/
└── 20261230-114453_PAAm-10pct_DI-water/
    ├── session.json          # 元数据、测量参数、基线、事件、快照索引、结束状态
    ├── timeseries.csv        # 时序数据（UTF-8-SIG，Excel 可直接打开）
    └── snapshots/
        ├── t0000.05s_auto.png
        ├── t0000.19s_开始溶胀.png
        └── t0002.80s_manual.png
```

### `timeseries.csv` 字段

| 字段 | 含义 |
| --- | --- |
| `elapsed_s` | 相对记录开始的时间（秒） |
| `time_iso` | 写入时的本机时间（ISO 8601） |
| `width_px` / `width_mm` / `swelling_pct` | 宽度（px）、宽度（mm，未标定时为空）、相对基线的溶胀率（%） |
| `left_px` / `right_px` | 左右边缘位置（px） |
| `locked` | `1` = 有效测量（固定卡尺模式恒为 1），`0` = 未锁定（该行宽度为 `NaN`，原因见 `note`） |
| `strength_left` / `strength_right` | 左右边缘梯度强度（固定卡尺模式为空） |
| `threshold` | 当帧所用梯度阈值（自动阈值或手动阈值；固定卡尺为空） |
| `mean_gray` | 当前帧全图平均灰度 |
| `fps` / `exposure_us` / `gain_db` | 当时的取流帧率与相机参数 |
| `note` | 未锁定原因 |

### `session.json` 主要键

`app`、`app_version`、`id`、`name`、`note`、`status`（`recording` → `completed`）、`started_at` / `ended_at` / `duration_s`、`recorded_at_local`、`timezone`、`samples`、`baseline_px`、`baseline_mode`（`auto` / `manual` / `none`）、`snapshot_interval_s`、`measurement`（`axis`、`polarity`（`auto` / `dark` / `bright`）、`band_px`、`search_px`、`smooth_sigma`、`min_strength`、`auto_track`、`auto_capture`、`auto_threshold`、`threshold_mode`、帧尺寸、`px_per_mm`、分析频率）、`camera`（曝光、增益、帧率、ROI 等）、`source`（后端、型号、序列号、`simulated` 标记）、`events[]`（`elapsed_s`、`time_iso`、`kind`、`label`、`note`、`snapshot`）、`snapshots[]`、`end_note`。

- 每次事件 / 快照写入都会原子更新 `session.json`；`timeseries.csv` 每行 `flush`。
- 记录期间每 10 秒也会把累计行数刷入 `session.json`，便于异常断电后辨识。

## 设置项

| 分组 | 设置 | 说明 |
| --- | --- | --- |
| 访问控制 | 空闲自动锁定 | 1 / 5 / 10 / 15（默认）/ 30 / 60 分钟 |
| 访问控制 | 修改 PIN / 从文件导入 PIN | 修改需验证当前 PIN；导入文件会替换当前 PIN；均只保存新哈希并重置节流 |
| 测量与记录 | 分析频率 | 2–30 Hz；相机帧率可更高，分析只取最新帧；同时决定 CSV 行频 |
| 测量与记录 | 像素标定 `px/mm` | 0 = 未标定；> 0 时启用毫米读数、毫米趋势与镜头比例尺 |
| 测量与记录 | 自动快照间隔 | 0–60 s；0 = 关闭自动快照（事件与手动快照仍可用） |
| 测量与记录 | 记录目录 | 默认 `<home>/sessions`；更改后对新会话生效，已有会话留在原目录（把记录目录改回原路径即可再次列出） |
| 画面显示 | 低照度显示增强 | 按直方图 0.4% / 99.6% 分位拉伸显示；不影响测量与存档快照 |
| 相机后端诊断 | 检测 / 重新检测 / 打开 gentl 目录 | 显示各后端 SDK / Producer 是否就绪 |

## 快捷键

| 位置 | 快捷键 | 作用 |
| --- | --- | --- |
| 锁屏 | 数字键 `0–9`、`Backspace`、`Enter` | 输入 / 退格 / 提交（输满自动校验，也可点「清空 / 退格 / 解锁」） |
| 主窗 | `Ctrl+1` / `Ctrl+2` / `Ctrl+3` | 工作台 / 记录 / 设置 |
| 主窗 | `Ctrl+L` | 立即锁定 |
| 主窗 | `Ctrl+Q` | 退出程序 |
| 画面视图（工作台） | `+` / `-` / `0` / 滚轮 / 拖动 | 缩放 / 适应窗口 / 平移 |
| 画面视图（工作台） | `Esc` | 取消「重画测量轨」模式 |

## 独立打包（PyInstaller）

```powershell
python -m pip install -e ".[dev]"     # 需要 pyinstaller 与 Pillow
pyinstaller FrameK.spec --noconfirm
```

- 产物为 `dist/FrameK/`（onedir，Windows 无控制台窗口，含程序图标）；把整个文件夹压缩即可分享。
- 打包包含 Python 运行时、PySide6、`harvesters`/`genicam` 客户端栈等；**不包含**任何厂商 SDK 或 `.cti`。
- 打包版的 `config/`、`sessions/`、`gentl/` 位于 `FrameK.exe` 同级目录；也可用 `FRAMEK_HOME` 指定其他目录。
- `assets/icon.ico` 为程序图标源文件（由 `framek.widgets.logo_pixmap` 渲染）。

### Windows 安装包（Inno Setup 6）

仓库附带 `installer/FrameK.iss`（含简体中文语言文件），编译后得到 `dist/FrameK-Setup-1.0.0.exe`：

```powershell
# 先安装 Inno Setup 6（winget install JRSoftware.InnoSetup），再编译：
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" installer\FrameK.iss
```

- 按用户安装到 `%LOCALAPPDATA%\Programs\FrameK`，**无需管理员权限**；自动创建开始菜单项（按 `Win` 搜索 `FrameK` 即可找到），可选桌面快捷方式，并注册卸载程序。
- 安装包只写入程序文件，不会覆盖已有的 `config/`（PIN 哈希、设置）与 `sessions/`；卸载时同样保留用户数据。
- 静默安装：`FrameK-Setup-1.0.0.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /MERGETASKS="desktopicon"`。

## 测试

```powershell
python -m unittest discover -s tests -v
```

- `tests/test_analysis.py`：边缘检测（水平暗 / 亮样品、垂直噪声、无效帧）、自动极性、自动阈值（噪声拒绝 / 随噪声抬升 / 手动阈值覆盖）、自动寻边、失锁重捕与宽度门限、大位移自跟踪、参数往返。
- `tests/test_image_view.py`：画面上的测量轨交互（水平 / 垂直的整体拖动、边缘把手、测量带边缘、重画），回归验证垂直轨沿 y 移动边界、沿 x 平移且不会跳到画面最右。
- `tests/test_session.py`：会话写入 / 收尾、CSV、摘要、导出、Unicode 路径快照。
- `tests/test_security.py`：哈希与校验、节流持久化、PIN 文件格式校验、篡改防护。
- `tests/test_media_backend.py`：图像 / 视频回放后端。
- `tests/test_ui_smoke.py`：**PIN 门禁不变量**（未解锁不创建主窗 / 错误 PIN 被拒 / 锁定销毁主窗 / 重组主窗），offscreen 运行、隔离临时配置。

共 **38** 项，全部通过。

硬件冒烟脚本 `tools/test_backends.py` 会真实打开本机所有可用后端（演示、大恒、通用 GenTL、UVC、图像 / 视频），需要相机与厂商 SDK，不属于单元测试。

UI 已在 Windows 11（150% 缩放）上完成真实桌面端到端验证：解锁 → 连接演示 → 自动基线 → 手动设基准 / 清除 → 自动 / 手动阈值切换 → 自动 / 手控对比 → 固定卡尺 → 自动寻边 → 垂直轨拖动 → 记录（CSV 含 `threshold` 列）→ 事件 / 快照 → 停止 → 记录页复盘 → 导出 → 设置调频 → 锁定 → 自动重连 → 空闲自动锁定（含模态对话框被取消）→ 退出；锁屏的最小化 / 关闭按钮也做了真实点击测试。另验证真实大恒 `MER2-135-150U3M` 原生取流（640×480 @ 100 fps）、UVC 与 `GxU3VTL.cti` 通用 GenTL 取流。

## 项目结构

```
framek/
├── __main__.py          # python -m framek 入口
├── app.py               # QApplication 创建 + 锁屏 ↔ 主窗控制器、空闲自动锁定
├── analysis.py          # 纯 NumPy 边缘检测 / 自跟踪 / 测量轨配置
├── security.py          # PIN 哈希、校验、持久化节流
├── session.py           # 会话写入、CSV、摘要、导出、历史列表
├── paths.py             # 数据目录、默认设置、PIN 源路径
├── theme.py             # 调色板、QSS、字体、Windows 深色标题栏
├── widgets.py           # 卡片 / 滑尺 / 分段选择 / 状态点 / 通知等基础控件
├── cameras/
│   ├── base.py          # BaseBackend、FramePacket、错误友好化、灰度转换
│   ├── worker.py        # CaptureWorker（独占后端句柄）与 DeviceScanner 线程
│   ├── daheng.py        # 大恒原生 gxipy 后端
│   ├── hikrobot.py      # 海康机器人 MVS 原生 ctypes 后端
│   ├── gentl.py         # 通用 GenTL / GenICam 后端（harvesters）
│   ├── opencv_backend.py# UVC 与图像 / 视频文件后端
│   └── demo.py          # 合成溶胀演示源
└── ui/
    ├── lock_screen.py   # PIN 锁屏与首次运行设置
    ├── main_window.py   # 页签、顶栏记录按钮、底部状态栏
    ├── workbench.py     # 工作台：取流、测量、趋势、事件、记录
    ├── records_page.py  # 记录页：会话列表、摘要、回放、快照、导出
    ├── settings_page.py # 设置页
    ├── image_view.py    # 画面视图：缩放 / 平移、测量轨叠加、拖拽重画
    ├── plot_views.py    # 灰度剖面与直方图
    ├── trend.py         # pyqtgraph 趋势图（实时 / 静态）
    └── dialogs.py       # 无边框卡片式对话框
tests/                   # 无需硬件的单元 / UI 冒烟测试（38 项）
tools/                   # set_pin.py（PIN 管理）、test_backends.py（硬件冒烟）
installer/               # Inno Setup 安装包脚本 FrameK.iss + 简体中文语言文件
assets/                  # 程序图标
docs/
├── MANUAL.md            # 完整使用说明书（也随安装版附带离线副本）
└── screenshots/         # README / 说明书截图
gentl/README.txt         # 把第三方 .cti 放到这里即可被通用 GenTL 后端发现
main.py                  # 开发与 PyInstaller 入口
FrameK.spec              # PyInstaller 配置
```

## 与已有开源方案的差异

| 常见方案 | 侧重点 | FrameK 的不同 |
| --- | --- | --- |
| 相机厂商工具（GalaxyView、MVS、pylon Viewer 及 SDK 示例） | 单品牌相机调试 | 品牌无关的统一入口；面向溶胀实验的测量、趋势与证据链；带 PIN 门禁 |
| µManager、ImSwitch 等开源显微控制平台 | 电动显微镜、多设备编排、通用采集 | 轻量单工位工具；专注“边缘测宽—溶胀率—事件记录”；内置自跟踪测量尺、记录页与门禁 |
| 通用 OpenCV 测宽脚本 | 固定 ROI 取边缘 | 自跟踪搜索窗、自动 / 手动阈值、自动 / 固定极性、自动寻边与失锁重捕、亚像素拟合、GUI、事件 / 快照 / CSV 证据链、多后端与回放 |
| 卡尺式机器视觉测量库（visiometry、gaugefit、fovea::measure 等） | 脚本 / 产线几何量测 | 借鉴其「搜索窗 + 极性 + 阈值 + 亚像素」卡尺结构，做成面向实验台的实时 GUI：逐帧趋势、自动寻边、失锁重捕、事件快照与证据链 |
| ImageJ / Fiji | 离线图像分析 | 实时采集与测量闭环；离线图像 / 视频也可通过同一管线回放；自动阈值借鉴 RATS / Auto Threshold 的 MAD 稳健噪声估计 |

可以明确表述的项目级创新点：

1. **PIN 门禁与采集生命周期的绑定**：未解锁不创建主窗与相机线程；“锁定即销毁工作区并释放设备”，锁屏是唯一可见窗口（自带最小化 / 关闭按钮）——适合多人轮用的实验室工位，也避免他人锁定屏幕后相机仍被占用。
2. **可解释、可切换的测量策略**：同一测量轨上可选 `自动 / 暗 / 亮` 对比、`自动捕捉 / 固定卡尺`、`自动阈值 / 手动阈值`；状态行实时说明当前阈值、自动识别的极性或失锁原因，剖面图叠加 `±阈值` 线——把「黑盒自动」变成看得见、可接管的过程。
3. **自跟踪 + 自动重捕虚拟千分尺**：搜索窗缓动跟随 + 报告值取当帧实测的解耦设计；连续失锁后以 4× 搜索窗重捕并施加 55%–165% 宽度门限，使大范围溶胀不丢锁也不乱锁。
4. **原生优先的异构后端聚合**：同一设备同时被原生 SDK 与通用 GenTL 发现时按序列号去重；用户在同一个下拉框里选择大恒 / 海康 / 任意 GenTL / UVC / 文件 / 演示，断线、占用、SDK 缺失都以可读中文提示呈现。
5. **面向复盘的证据链**：时序 CSV（含当帧阈值）+ 事件时间轴 + 原始灰度快照 + 可复核的元数据（基线、测量策略、相机参数）一次性落盘；事件 / 手动快照与自动快照统一索引。
6. **模拟数据来源透明**：合成演示源永远带「非实测」标记并写入 `source.simulated` 与 CSV 元数据，截图和记录中都不会与真实相机混淆。
7. **显示增强与测量解耦**：低照度增强只改观看画面，不进入边缘检测、趋势、CSV 与存档 PNG。

## 已知限制与路线图

- 目前仅支持**单相机**同时采集；不支持硬件触发同步、多相机拼接或电动位移台控制。
- 每条测量轨只测一对边界；多点 / 多区域测量在路线图中。
- 失锁自动重捕以当前把手间距的 55%–165% 作为宽度门限：若样品一次性跳变超过约 65%，请先点「自动寻边」或调大搜索窗。
- 自动阈值基于梯度剖面 MAD 的稳健噪声估计；画面若充满刻度 / 纹理，建议改用手动阈值并缩小搜索窗。
- 界面与深色标题栏主要针对 **Windows 10 / 11** 调校；Python 层代码未在 Linux / macOS 上验证。
- 大恒 / 海康原生后端依赖厂商 SDK 的具体版本；不同型号暴露的可调参数可能不同，界面会按能力隐藏不支持的参数。
- 海康后端已按 MVS `MvCameraControl` 接口实现并在“SDK 存在、无设备”场景下验证，尚未在本机接入真实海康相机实测；通用 GenTL 与 UVC 回退路径可覆盖同型号设备。
- 尚未内置 `.cti` 的一键下载；GenTL Producer 需自行安装或放入 `gentl/`。
- 应用级 PIN 门禁不等同于操作系统账户安全或磁盘加密。
- 路线图：多区域测量（多点宽度）、温度 / pH 等外部通道同步、会话对比叠加、更多导出格式（XLSX / Parquet）、Hikrobot 真机回归与 Linux 冒烟。

## 许可与致谢

- 本项目以 **GNU General Public License v3.0 or later** 发布，详见 [`LICENSE`](LICENSE)。选择 GPLv3 是为与 GPLv3 的 `PySide6-Fluent-Widgets` 依赖兼容。
- 依赖与致谢：PySide6（Qt for Python，LGPLv3）、PySide6-Fluent-Widgets（GPLv3，本项目仅使用其 `Slider` / `SwitchButton` / `InfoBar`，并在应用内切换为深色主题）、pyqtgraph（MIT）、OpenCV（Apache-2.0）、NumPy（BSD）、harvesters（Apache-2.0）、genicam（Apache-2.0）、大恒 Galaxy SDK 与海康 MVS（各厂商许可，不随本项目分发）。
- 名称 **FrameK**、副标题「原位观测工作站」、标语 **Every frame, a measurement.** 与程序视觉标识为本项目原创。
- 安装包由 [Inno Setup 6](https://jrsoftware.org/isinfo.php) 生成；`installer/ChineseSimplified.isl` 来自社区简体中文翻译（[kira-96/Inno-Setup-Chinese-Simplified-Translation](https://github.com/kira-96/Inno-Setup-Chinese-Simplified-Translation)）。
