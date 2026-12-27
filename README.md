# QLTwin · 超导量子比特读出链路诊断

[English](README.en.md) · [在线体验（待部署）](https://kenn-bot.github.io/qubit-link-twin/?lang=zh&case=mixed) · [Windows 已发布版](https://github.com/kenn-bot/qubit-link-twin/releases/latest) · **[v0.3.0 离线网页 CI 产物](https://github.com/kenn-bot/qubit-link-twin/actions/workflows/ci.yml)**

> 当前源码包含 v0.3.0 的新增功能。Windows v0.3.0 Release 和在线网页尚待发布；旧 v0.2.0 安装包不包含以下新增功能。可从通过的 CI 运行下载 `qltwin-offline-lab`，解压后打开 HTML，或在本地源码中运行 `python -m scripts.build_lab --standalone`。

读出信号变弱，先查连接、损耗还是谐振频率？QLTwin 把反射、传输和偏置读数放在一起，给出异常依据和下一步排查建议。

[![组合故障演示，谐振偏移约 12 MHz，带边驻波比升至 2.13](docs/images/lab-zh.png)](https://kenn-bot.github.io/qubit-link-twin/?lang=zh&case=mixed)

## 先试一次

- **没有仪器**　打开离线网页的「组合故障」案例（在线网页部署后也可使用[此链接](https://kenn-bot.github.io/qubit-link-twin/?lang=zh&case=mixed)），对照虚线看 S21 凹陷向右移了约 12 MHz。切到 S11，查看为什么还要检查输入端匹配。
- **已有测量文件**　打开双端口 `.s2p` 或桌面版 `sweep.csv`，添加同类参考文件，叠图对比并导出 CSV。文件只在浏览器本地处理。[查看合成样例](site/example.s2p)
- **想演练完整流程**　使用 v0.3.0 本地构建（或正式发布后下载），完整解压 Windows 版，双击 `QLTwin.exe`，进入「联合测控」。选择「偏置超限」，看程序为何在扫频前停止，再回放测量记录。

桌面版另含微波链路、单比特仿真和模拟闭环测试。支持 Windows 10/11 x64，需要 .NET Framework 4.8 和 WebView2，无需安装 Python。

> **实机适配尚未通过实物验证。** 桌面版可按配置读取 E5071C 与 34461A 的缓存或请求一次联合采集。偏置仅在扫频前后抽样，程序不会关闭射频输出。接入前请阅读[台架说明](docs/真实台架接入.md)。

[源码与技术参考](docs/使用与技术参考.md) · [模型局限](docs/仿真与简化清单.md) · [验证数据](docs/R3验证.md) · [反馈与贡献](CONTRIBUTING.md) · [MIT](LICENSE)
