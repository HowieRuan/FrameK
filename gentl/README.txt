把任意厂商的 GenTL Producer（*.cti）放在这个目录，FrameK 的「通用 GenTL / GenICam」后端就会自动发现它。

搜索顺序（先找到先用）：
  1. 环境变量 FRAMEK_GENTL_PATH
  2. 环境变量 GENICAM_GENTL64_PATH
  3. 本目录（<FrameK 数据目录>/gentl）
  4. 常见安装位置：大恒 Galaxy SDK、海康机器人 MVS、Basler pylon 等

说明：
- .cti 文件通常位于厂商 SDK 安装目录，例如：
    C:\Program Files\Daheng Imaging\GalaxySDK\GenTL\Win64\*.cti
    C:\Program Files (x86)\Common Files\MVS\Runtime\Win64_x64\*.cti
- 本项目不随包分发任何厂商的 .cti 或 SDK；请按厂商许可自行安装。
- GigE 相机枚举时 Windows 防火墙可能询问网络访问权限；仅用 USB 相机或离线源时可直接取消，不影响使用。
