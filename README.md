# QLTwin · 超导量子比特读出链路诊断

[English](README.en.md) · **[Try the demo](https://kenn-bot.github.io/qubit-link-twin/?lang=en&case=diagnose)** · **[在线体验](https://kenn-bot.github.io/qubit-link-twin/?lang=zh&case=diagnose)** · [下载 Windows 版](https://github.com/kenn-bot/qubit-link-twin/releases/latest/download/QLTwin-Windows-x64.zip) · [下载离线网页](https://github.com/kenn-bot/qubit-link-twin/releases/latest/download/QLTwin-Lab.html)

只需一份扫频文件，QLTwin 就能提示先查输入匹配还是传输损耗，列出判断依据和复测建议。文件留在浏览器里，可导出带图的诊断报告。

[![单文件初筛，带边驻波比 2.13，插损 8.01 dB，建议先查输入端](docs/images/lab-zh.png)](https://kenn-bot.github.io/qubit-link-twin/?lang=zh&case=diagnose)

## 先试一次

- **没有正常数据**　直接打开[故障样例](https://kenn-bot.github.io/qubit-link-twin/?lang=zh&case=diagnose)，或拖入双端口 `.s2p` 或桌面版 `sweep.csv`。默认按无源单谐振链路和示例阈值初筛。
- **想判断频偏**　为样例设置 7 GHz 设计目标，或点「加入正常样例」。凹陷偏高 18 MHz，新增插损约 5 dB，输入反射变化只能解释约 0.6 dB。
- **想演练联合测控**　解压 Windows 版，双击 `QLTwin.exe`，在「联合测控」中选择「偏置超限」，查看模拟扫频为何被拦截。

桌面版右上角可切换「简体中文 / English」，下次启动会沿用选择。另含微波链路、单比特仿真和模拟闭环测试。支持 Windows 10/11 x64，需要 .NET Framework 4.8 和 WebView2，无需安装 Python。

> **实机适配尚未通过实物验证。** 桌面版可按配置读取 E5071C 与 34461A 的缓存或请求一次联合采集。偏置仅在扫频前后抽样，程序不会关闭射频输出。接入前请阅读[台架说明](docs/真实台架接入.md)。

[源码与技术参考](docs/使用与技术参考.md) · [模型局限](docs/仿真与简化清单.md) · [验证数据](docs/R3验证.md) · [版本与校验值](https://github.com/kenn-bot/qubit-link-twin/releases/latest) · [反馈与贡献](CONTRIBUTING.md) · [MIT](LICENSE)
