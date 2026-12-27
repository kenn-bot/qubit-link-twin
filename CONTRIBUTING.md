# 参与 QLTwin · Contributing

[中文首页](README.md) · [English overview](README.en.md) · [Issues](https://github.com/kenn-bot/qubit-link-twin/issues/new/choose)

## 复现问题 · Reproduce a problem

优先使用[内置案例](https://kenn-bot.github.io/qubit-link-twin/?lang=zh&case=mixed)或[合成样例](site/example.s2p)。报告问题时写明版本、操作系统、复现步骤、预期和实际结果。提交仪器兼容性反馈时请区分模拟、缓存和实机单次采集。中文或英文均可。

Try a [built-in case](https://kenn-bot.github.io/qubit-link-twin/?lang=en&case=mixed) or the [synthetic example](site/example.s2p) first. Include the version, environment, steps and expected and observed results. Distinguish simulated runs, cached data and physical measurements.

**公开反馈请先脱敏。** 不要上传原始台架记录、内部地址、序列号、配置文件或未经许可的测量数据。无需为提交反馈而连接设备或触发采集。

**Keep private data out of public reports.** Omit raw logs, addresses, serial numbers, configurations and confidential traces. No hardware access or new measurements are needed to contribute.

## 本地验证 · Local checks

用 Node.js 22 验证网页解析、诊断与设计预测。Open `site/index.html` in a browser to try the lab. The lab tests need only Node.js 22.

```sh
node --test tests/lab.test.cjs
```

在独立 Python 3.11 或 3.12 环境中从仓库根目录运行以下命令。For the Python suite and offline artifact checks, use a virtual environment in the repository root.

```sh
python -m pip install -e ".[dev]"
python -m pytest
python -m scripts.check_lab_artifact
python -m qltwin station --demo mixed --profile configs/station-example.json --out build/demo
```

可选的浏览器验收需要 Playwright 和 Microsoft Edge。After the artifact check, run `python -m scripts.check_lab_browser` with Playwright and Edge installed to test the local site and offline HTML.

## 提交修改 · Pull requests

每次聚焦一个问题，附上复现步骤和对应测试。页面或诊断规则变更请核对中英文、单位、阈值和证据不足的处理。修改仪器适配时附厂商手册依据和本机模拟测试，不在 CI 中访问实物。

Keep changes focused. Include a regression test, explain any changes to units or decision thresholds, and check both languages. Instrument changes should cite the relevant manual and use simulated endpoints. Keep CI offline from physical equipment.
