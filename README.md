# QLTwin · 超导量子比特测控仿真台

QLTwin 在电脑上模拟超导量子比特的控制与读出。无需连接实验仪器，你就能调整信号参数、模拟设备故障，并从测试报告中了解系统为何触发保护。

**[下载 Windows 桌面版](https://github.com/kenn-bot/qubit-link-twin/releases/latest/download/QLTwin-Windows-x64.zip)** · [界面预览](docs/images/ui-overview.png) · [示例报告](outputs/reports/nominal-20261222T162503Z.md)

## 第一次运行

1. 完整解压 ZIP，双击文件夹里的 **QLTwin.exe**。无需安装 Python。
2. 进入「闭环测试台」，勾选「启用预防保护模式」，点击「开始闭环测试」。
3. 点击「查看完整报告」，了解哪些指标合格、系统为何停止加大功率。

桌面版适用于 64 位 Windows 10/11，需要 .NET Framework 4.8 和 Microsoft Edge WebView2 运行时。

## 试试连接器故障

在「链路仿真」里，把「读出链源端连接器 VSWR」从 **1.00** 调到 **2.00**，点击「重新仿真」，再回到「闭环测试台」运行一次。

对比两次报告，你会看到正常链路能完成扫频。连接器失配后，系统在自检时发现信号反射过强，**还没开始扫频就停止了测试**。

> 当前结果来自离线仿真，尚未用真实仪器验证。

[源码运行与技术参考](docs/使用与技术参考.md) · [模型与局限](docs/仿真与简化清单.md) · [验证数据](docs/R3验证.md) · [版本记录](https://github.com/kenn-bot/qubit-link-twin/releases) · [MIT 许可](LICENSE)
