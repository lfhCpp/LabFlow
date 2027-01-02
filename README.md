# LabFlow 1.0 RC1

The **Experiment** window combines experiment details, the current run and history. Closing it leaves the run active. See the [Agent reporting contract](CAEN_AutoDAQ/docs/CORE.md).

**English** · [简体中文](README.zh-CN.md)

LabFlow is an Ubuntu desktop workbench for detector experiments. Draw the signal path, bind physical instruments and review device states and key operations. Codex or another MCP agent reads the same experiment context to plan work and request operations.

Choose **Experiment → … → Select agent** for [Codex Desktop or DSH ACP](CAEN_AutoDAQ/docs/TASKS.md). Each experiment remembers one session per adapter.

**The 1.0 release candidate freezes the core architecture. Hardware acceptance is pending.** [Freeze policy](CAEN_AutoDAQ/docs/RC1.md) · [Plugin guide](CAEN_AutoDAQ/docs/drivers-v1/README.md) · [Hardware checklist](CAEN_AutoDAQ/docs/ACCEPTANCE.md)

![LabFlow canvas showing a detector and pulse generator connected to a preamplifier, splitter, digitizer and oscilloscope](CAEN_AutoDAQ/docs/canvas-en.png)

## Responsibilities

| Component | Role |
|---|---|
| LabFlow | Topology, logical channels, experiment relationships, approvals and records. A sync label records intent only |
| Device service and plugins | Shared GUI, CLI and MCP connections, per-device locking, supported readbacks and alerts |
| Independent DAQ and analysis | The device service captures data. WaveDAQ and Analysis Studio are optional. Multi-board synchronization and verification require a capable DAQ backend |
| Codex or another agent | Plans experiments, reviews evidence and selects the next step. Local monitoring needs no model calls |

## Run on Ubuntu

Use Python 3.11 or newer with venv. Ubuntu 24.04 Desktop is recommended. To install missing system dependencies, run `sudo apt install python3-venv libxcb-cursor0 libgl1 fonts-noto-cjk`.

```bash
git clone https://github.com/lfhCpp/LabFlow.git
cd LabFlow
./LabFlow --install
./LabFlow --lang en
```

The installer uses `~/.local/share/caen-autodaq/venv` by default. Set `AUTODAQ_HOME` to use another location. Choose an experiment directory outside the repository when the desktop opens.

**Language** — Choose **View → Language / 语言** and restart the desktop to save your preference across launches. The initial language is Simplified Chinese. Use `./LabFlow --lang en` or `./LabFlow --lang zh` for a single launch. Put the option before any subcommand, e.g. `./LabFlow --lang en studio`.

## First session

**Ctrl+F** finds instruments or channels, **Esc** cancels canvas interactions and **Ctrl+Y** redoes edits. Fork a recent design directly or recover an unsaved draft from the File menu.

Press **A** on the canvas to place a model, **Ctrl+D** to duplicate a node or **Ctrl+1** for the library. [New from current experiment](CAEN_AutoDAQ/docs/REUSE.md) keeps wiring, parameters and a plan draft with independent records.

1. Open the example below in a fresh workspace without device bindings. Double-click a bundle to inspect the 32 channels and save a copy. Review orange wiring warnings against the physical setup.
2. Before using hardware, follow the [checklist](CAEN_AutoDAQ/docs/ACCEPTANCE.md) to verify models, drivers and links. Begin read-only and request approval for each initial action.
3. Verify the diagram, serial numbers, goal and permitted actions before handing off to an agent. A setpoint cannot confirm physical output.

```bash
./LabFlow --lang en CAEN_AutoDAQ/configs/wiring.multichannel.json
```

| Command | Purpose |
| --- | --- |
| `./LabFlow` | Open the canvas with the saved language |
| `./LabFlow connections` | Discover instruments and manage connections |
| `./LabFlow wavedaq` | Open the acquisition window |
| `./LabFlow studio` | Analyze archived waveforms and spectra |
| `./LabFlow mcp` | Start the stdio MCP server for an agent |
| `./LabFlow agent agent_handoff` | Read the running desktop’s experiment context |
| `./LabFlow --help` | List CLI commands |

Open **Plugins → Plugin dependencies** or run `./LabFlow deps check dt5740`. See [installation, local import and offline migration](CAEN_AutoDAQ/docs/drivers-v1/DEPENDENCIES.md). Obtain CAEN native SDKs separately.

On a machine dedicated to acquisition and analysis, use `./LabFlow --install-headless` to omit Qt. The regular `./LabFlow --install` includes desktop support.

## Instruments and analysis

- [Generic detectors](CAEN_AutoDAQ/docs/drivers-v1/DETECTORS.md) cover gas, semiconductor and scintillation detectors. Double-click to edit a subtype and reuse instances under Detectors. Protocol 22 checks direct wiring and channel limits before supervised bias operations.
- The canvas and offline analysis do not need the CAEN SDK. Physical CAEN DT5740 acquisition requires the official Linux SDK and the C++ extension. Check firmware compatibility before capture.
- Open the [32-channel example](CAEN_AutoDAQ/configs/wiring.multichannel.json) in LabFlow. [Wiring and grouping](CAEN_AutoDAQ/docs/drivers-v1/WIRING.md) covers port banks, CSV mappings and declared synchronization.
- [Search installed instruments](CAEN_AutoDAQ/docs/drivers-v1/CATALOG.md) with `./LabFlow devices search hv_enable`. Compact MCP scopes routine updates to canvas bindings and preserves cross-device alerts.
- [Background monitoring and event history](CAEN_AutoDAQ/docs/drivers-v1/MONITORING.md). Connected profiles with reviewed readbacks can update locally without an agent. Use `./LabFlow devices summary` or MCP `get_state`.
- [Illustrated instruments](CAEN_AutoDAQ/docs/drivers-v1/PANELS.md) appear at 125% zoom. Wire named ports and see cached readbacks. Add artwork and JSON under `Panels/<id>/` without changing drivers.
- [Add a driver without rebuilding](CAEN_AutoDAQ/docs/drivers-v1/PLUGINS.md). Bundled and imported models use the same loader and visible `Drivers/` directory. Declare actions in a model JSON and place the Python protocol in `Drivers/`. Review code locally before use. Scripts run without a sandbox. The panel, CLI and MCP share one service.
- Pending hardware verification for multichannel scope frames (Tek, RIGOL, Keysight), arbitrary waveform upload with outputs off (AFG31000, DG1000Z), and an optional FELib/Dig2 backend for CAEN DT/VX 2730, 2740 and 2745 Scope firmware. All use a common HDF5 waveform interface.
- [CAEN and mesytec setup](CAEN_AutoDAQ/docs/drivers-v1/NIM.md) covers the shared N14xx driver (N1410, N1419, N1470, N1471, N1471H), verification levels, NIM monitoring and [supervised controls](CAEN_AutoDAQ/docs/drivers-v1/CONTROLS.md), MPR-16 wiring and hardware acceptance.
- LabFlow includes definitions for Tektronix MDO3000/4000 oscilloscopes and AFG31000 generators. Store model definitions in `Instruments/` and individual connection profiles in `Devices/` under the experiment root.
- Import CoMPASS ROOT data or open a closed LabFlow HDF5 archive. Inspect noise, shape pulses, fit spectra and review coincidences. Verify the sampling interval before specifying shaping times in microseconds.

Double-click a digitizer to open its control panel. Connect and bind the DT5740, set the duration, event target and idle timeout, then confirm the capture. Open WaveDAQ for live plots. Existing projects retain their software nodes and wiring. Third-party software and MCP imports remain available.

[Analysis plugins](CAEN_AutoDAQ/docs/drivers-v1/ANALYSIS.md) live under `AnalysisPlugins/` in the experiment root. Discover baseline, CR-RC and trapezoidal shaping with `get_capabilities(topic="plugins")`. Use `analyze(operation="plugin", params=...)` on archived traces without opening Analysis Studio. CR-RC defaults to 0.5 µs and requires a verified timebase. Trapezoid rise and flat lengths use samples.

## Connect an agent

[Approve a bounded bias scan once](CAEN_AutoDAQ/docs/drivers-v1/SCAN.md) with one monitored supply channel and DT5740. Use the red stop button, F12 or `./LabFlow devices emergency-stop`. Only local confirmation clears the latch. Verify shutdown on site and retain independent hardware protection.

Use [the ten MCP tools](CAEN_AutoDAQ/docs/CORE.md) with the [client configuration](CAEN_AutoDAQ/configs/mcp.example.json). Keep LabFlow open. Start with `get_context` and request operation schemas via `get_capabilities`. Review [run limits](CAEN_AutoDAQ/docs/drivers-v1/ACTIONS.md) and [waveform plugins](CAEN_AutoDAQ/docs/drivers-v1/ANALYSIS.md). Permissions default to read-only. Existing clients can use `--full` or `--portable`.

The repository excludes vendor binaries, local device profiles and experimental data. Detailed guides are currently in Chinese.

[Workbench](CAEN_AutoDAQ/README.md) · [Driver specification](CAEN_AutoDAQ/docs/drivers-v1/README.md) · [CAEN hardware](CAEN_AutoDAQ/docs/HARDWARE_INTEGRATION_GUIDE.md) · [Agent handoff](CAEN_AutoDAQ/docs/PLANNING.md) · [Data format](CAEN_AutoDAQ/docs/STORAGE.md)

## Copyright, licensing and limitations

Copyright 2026–2027 LabFlow contributors. Original code, documentation and illustrations are under the [Apache License 2.0](LICENSE) unless identified separately. LabFlow is independent. Model names identify compatibility targets. No vendor certification or endorsement is claimed. Third-party plugins, SDKs and firmware retain their own terms. Vendor SDKs are not bundled. Check field acceptance and independent protection before operating hardware.

[Notice](NOTICE) · [Third-party terms](THIRD_PARTY_NOTICES.md) · [Trademarks and illustrations](TRADEMARKS.md) · [Disclaimer](DISCLAIMER.md) · [Plugin provenance](CAEN_AutoDAQ/docs/drivers-v1/LICENSING.md)
