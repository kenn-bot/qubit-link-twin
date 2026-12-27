# QLTwin · Qubit readout diagnostics

[中文](README.md) · **[Try the live demo](https://kenn-bot.github.io/qubit-link-twin/?lang=en&case=diagnose)** · [Windows download](https://github.com/kenn-bot/qubit-link-twin/releases/latest/download/QLTwin-Windows-x64.zip) · [Offline HTML](https://github.com/kenn-bot/qubit-link-twin/releases/latest/download/QLTwin-Lab.html)

Open one sweep to see whether to check input matching or transmission loss first. QLTwin shows the evidence, suggests follow-up checks and exports a report with plots. Your files stay in the browser.

[![Single-file screening flags an edge VSWR of 2.13 and insertion loss of 8.01 dB](docs/images/lab-en.png)](https://kenn-bot.github.io/qubit-link-twin/?lang=en&case=diagnose)

## Try it with or without hardware

- **Start with one sweep.** Open the [synthetic fault](https://kenn-bot.github.io/qubit-link-twin/?lang=en&case=diagnose) or drop a two-port `.s2p` or station `sweep.csv`. Screening assumes a passive single-notch path and uses example thresholds.
- **Check for detuning.** Give the sample a 7 GHz design target or click **Use sample reference**. The dip is 18 MHz high. Input reflection explains only about 0.6 dB of the extra 5 dB of loss.
- **Rehearse a run.** Extract the Windows ZIP and launch `QLTwin.exe`. Select **English** at the top right. Open **VNA + DMM** and run **Bias out of range** to see a bias check block a simulated sweep.

The browser lab works without installation. The bilingual desktop app remembers your language and keeps saved reports in their original language. It also simulates microwave chains, single-qubit experiments and a closed-loop test bench. It requires Windows 10/11 x64, .NET Framework 4.8 and WebView2.

> **Experimental hardware support.** The E5071C and 34461A adapters have been tested with simulated instruments only. A single sweep can emit RF and replace DMM readings. Bias is sampled before and after the sweep. The app cannot shut down RF. Read the [bench guide](docs/bench.en.md) first.

[Contributing](CONTRIBUTING.md) · [Source reference (中文)](docs/使用与技术参考.md) · [Model limits (中文)](docs/仿真与简化清单.md) · [Releases and checksums](https://github.com/kenn-bot/qubit-link-twin/releases/latest) · [MIT](LICENSE)
