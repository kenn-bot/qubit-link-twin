# QLTwin · Qubit readout diagnostics

[中文](README.md) · [Live demo (deployment pending)](https://kenn-bot.github.io/qubit-link-twin/?lang=en&case=mixed) · [Published Windows releases](https://github.com/kenn-bot/qubit-link-twin/releases/latest) · **[v0.3.0 offline HTML CI artifact](https://github.com/kenn-bot/qubit-link-twin/actions/workflows/ci.yml)**

> The source includes the new v0.3.0 features. The v0.3.0 Windows release and hosted demo are pending; the previous v0.2.0 package does not contain the new features described below. Download `qltwin-offline-lab` from a successful CI run and extract its HTML, or build it locally with `python -m scripts.build_lab --standalone`.

A weaker readout signal can point to a mismatch, extra loss, a shifted resonance or unstable bias. QLTwin shows the evidence for each possibility and suggests what to check next.

[![A simulated 12 MHz shift and a background VSWR of 2.13 compared with a healthy trace](docs/images/lab-en.png)](https://kenn-bot.github.io/qubit-link-twin/?lang=en&case=mixed)

## Try it with or without hardware

- **Explore a fault.** In the offline lab's mixed case (also available [online after deployment](https://kenn-bot.github.io/qubit-link-twin/?lang=en&case=mixed)), the S21 dip moves about 12 MHz to the right of the dashed reference. Switch to S11 to spot the extra reflection.
- **Compare your measurements.** Open a two-port Touchstone `.s2p` or station `sweep.csv` and add a matching reference. Inspect pointwise differences and export a CSV. Your files stay in the browser. [Get a synthetic sample](site/example.s2p).
- **Rehearse a run.** Use a v0.3.0 local build (or the release when published), extract the entire Windows folder and launch `QLTwin.exe`. Open 联合测控 and select 偏置超限 to see a bias check block a simulated sweep. Inspect the evidence and replay the run.

The bilingual browser lab works without installation. The Chinese desktop app also simulates microwave chains, single-qubit experiments and a closed-loop test bench. It requires Windows 10/11 x64, .NET Framework 4.8 and WebView2.

> **Experimental hardware support.** The E5071C and 34461A adapters have been tested with simulated instruments only. A single sweep can emit RF and replace DMM readings. Bias is sampled before and after the sweep. The app cannot shut down RF. Read the [bench guide](docs/bench.en.md) first.

[Getting started](CONTRIBUTING.md) · [Source reference (中文)](docs/使用与技术参考.md) · [Model limits (中文)](docs/仿真与简化清单.md) · [MIT](LICENSE)
