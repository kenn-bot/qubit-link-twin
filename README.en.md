# QLTwin · Qubit readout diagnostics

[中文](README.md) · **[Try the live demo](https://kenn-bot.github.io/qubit-link-twin/?lang=en&case=mixed)** · [Windows download](https://github.com/kenn-bot/qubit-link-twin/releases/latest/download/QLTwin-Windows-x64.zip) · [Offline HTML](https://github.com/kenn-bot/qubit-link-twin/releases/latest/download/QLTwin-Lab.html)

A weaker readout signal can point to a mismatch, extra loss, a shifted resonance or unstable bias. QLTwin shows the evidence for each possibility and suggests what to check next.

[![A simulated 12 MHz shift and a background VSWR of 2.13 compared with a healthy trace](docs/images/lab-en.png)](https://kenn-bot.github.io/qubit-link-twin/?lang=en&case=mixed)

## Try it with or without hardware

- **Explore a fault.** In the [mixed case](https://kenn-bot.github.io/qubit-link-twin/?lang=en&case=mixed), the S21 dip moves about 12 MHz to the right of the dashed reference. Switch to S11 to spot the extra reflection.
- **Compare your measurements.** Open a two-port Touchstone `.s2p` or station `sweep.csv` and add a matching reference. Inspect pointwise differences and export a CSV. Your files stay in the browser. [Get a synthetic sample](https://kenn-bot.github.io/qubit-link-twin/example.s2p).
- **Rehearse a run.** Extract the Windows ZIP and launch `QLTwin.exe`. Open 联合测控 and select 偏置超限 to see a bias check block a simulated sweep. Inspect the evidence and replay the run.

The bilingual browser lab works without installation. The Chinese desktop app also simulates microwave chains, single-qubit experiments and a closed-loop test bench. It requires Windows 10/11 x64, .NET Framework 4.8 and WebView2.

> **Experimental hardware support.** The E5071C and 34461A adapters have been tested with simulated instruments only. A single sweep can emit RF and replace DMM readings. Bias is sampled before and after the sweep. The app cannot shut down RF. Read the [bench guide](docs/bench.en.md) first.

[Contributing](CONTRIBUTING.md) · [Source reference (中文)](docs/使用与技术参考.md) · [Model limits (中文)](docs/仿真与简化清单.md) · [Releases and checksums](https://github.com/kenn-bot/qubit-link-twin/releases/latest) · [MIT](LICENSE)
