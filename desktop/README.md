# QLTwin Windows 桌面版

完整解压后双击 `QLTwin.exe`。右上角可以切换「简体中文 / English」，偏好保存在 `%LOCALAPPDATA%\QLTwin\language.txt`。切换不会重启测量或改写报告。随包的 `QLTwin-Lab.html` 使用独立的语言开关。详见[使用说明](使用说明.txt)和[真实台架接入](../docs/真实台架接入.md)。

仿真结果位于 `%LOCALAPPDATA%\QLTwin\outputs\ui`，联合测控记录位于 `%LOCALAPPDATA%\QLTwin\outputs\station`。日志和手动保存的台架配置位于 `%LOCALAPPDATA%\QLTwin`。请勿公开包含设备标识或内部地址的文件。

## 构建

使用 Windows x64、.NET Framework 4.8、WebView2 运行时、64 位 CPython 3.13 和项目专用虚拟环境。从仓库根目录执行以下命令。首次打包时输出目录 `dist/QLTwin` 应不存在，构建器不会清空已有程序。

```powershell
$py = '..\.venv\Scripts\python.exe'
& $py -m pip install -e . pillow
& $py desktop/build.py --zip
```

构建器从 NuGet 取得固定版本的 WebView2 SDK 并校验 SHA-256。可预先将相同文件放在 `build/webview.zip`。程序目录为 `dist/QLTwin`，便携包为 `dist/QLTwin-Windows-x64.zip`。若仅改了窗口或项目源码且没有删除文件，关闭程序后可用 `--refresh` 增量更新。更换依赖或删除文件时请使用新的输出目录重新完整构建。

使用 `--release --zip` 可将独立的发布构建写到 `dist/release/`。单文件网页和它的校验文件位于 `dist/`。发布前，运行 `python -m scripts.check_lab_artifact` 核对网页数据，完整解压新包，再对解压后的程序执行自测。

压缩包生成后会校验包内文件并在同一目录写出 `QLTwin-Windows-x64.zip.sha256`。发布前应核对第三方组件版本。补充许可证来自 [QuTiP 5.4.0](https://github.com/qutip/qutip/blob/v5.4.0/LICENSE.txt) 和 [scikit-rf 2.3.0](https://github.com/scikit-rf/scikit-rf/blob/v2.3.0/LICENSE.txt)。

## 自测与通信

```powershell
$p = Start-Process .\dist\QLTwin\QLTwin.exe -ArgumentList '--smoke-test' -Wait -PassThru -WindowStyle Hidden
$p.ExitCode
```

自测使用独立的 `%TEMP%\QLTwin-smoke`，检查总览、链路与比特图、保护模式、报告渲染、审计通过标记，以及组合故障演练与离线回放。自测不访问仪器。退出码 0 表示本次通过，最近一次成功的保护信息写入 `verified.txt`。失败时查看 `startup.log` 和 `engine.log`，旧日志会保留。

窗口通过匿名管道接收随机本机端口和会话凭据。内嵌 WebView2 只向此回环地址附加凭据。引擎拒绝其他主机名和缺少凭据的请求，监测到父进程管道关闭时退出。开发用 `qltwin ui` 保持原有浏览器启动方式。
