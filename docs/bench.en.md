# Experimental bench integration

**The hardware adapters have not been validated on physical instruments.** The software has been tested with local simulated instrument endpoints. Start with the offline lab and an independently known reference. For the complete configuration, limits, and vendor references, see the [Chinese bench guide](真实台架接入.md).

## Supported scope

- Keysight / Agilent E5071C: S11 input reflection and S21 forward transmission on channel 1.
- Keysight / Agilent 34461A: DC voltage at an external bias monitor.
- Offline simulation and saved-run replay do not connect to instruments. Cached readings do not trigger a sweep and their original settings and sampling times may be unknown.
- A single acquisition reads the meter before and after the sweep. It can emit RF, replace stored meter readings and consume entries in the instrument error queue. Use this mode only after the responsible bench operator has approved the physical setup and active acquisition.

## Safety and interpretation

QLTwin does not switch RF output, set source power, frequency or voltage, or shut down an instrument on errors or exit. A stopped workflow does not mean the hardware is off. Bias is sampled before and after a sweep, so transients may be missed. Keep independent hardware protections and physical shutdown access. If communication is lost after a trigger, confirm hardware state in person before any retry.

Use the two distinct private-network instrument addresses on an isolated LAN. Independently verify device identity, configuration, actual power at the sample plane, calibration reference plane, grounding and equipment ratings. Do not use synthetic demonstration thresholds as hardware safety limits. Any doubt or mismatch should stop the workflow.

The reports screen for reflection, loss, resonance detuning and bias anomalies; a result does not prove that a particular component is faulty. Low signal-to-noise ratio, multiple minima or insufficient sampling may preclude a valid resonance estimate. The raw station records can contain device identifiers, internal addresses and sensitive measurement data; keep them private. The browser lab analyzes imported files locally.

For the actual instrument settings, supported operations, acceptance procedure, acquisition timing, limitations, and manufacturer manuals, consult the [full bench guide](真实台架接入.md). The Chinese guide is the detailed operational reference; this summary does not replace on-site authorization or commissioning.
