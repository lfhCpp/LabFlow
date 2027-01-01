# LabFlow

**English** · [简体中文](README.zh-CN.md)

LabFlow is an Ubuntu desktop workbench for detector experiments. Draw the signal path, bind instruments to the diagram, acquire waveforms in WaveDAQ and inspect saved data in Analysis Studio. An AI agent can use the same workspace through the Model Context Protocol (MCP).

![LabFlow canvas showing a detector and pulse generator connected to a preamplifier, splitter, digitizer and oscilloscope](CAEN_AutoDAQ/docs/canvas-en.png)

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

## Try the wiring canvas

```bash
./LabFlow --lang en CAEN_AutoDAQ/configs/wiring.en.example.json
```

Drag modules from the library, connect their ports and double-click a module to inspect its parameters. A warning highlights incompatible ports without preventing a connection. The diagram records intended wiring. Check it against the physical setup before operating instruments.

| Command | Purpose |
| --- | --- |
| `./LabFlow` | Open the canvas with the saved language |
| `./LabFlow connections` | Discover instruments and manage connections |
| `./LabFlow wavedaq` | Open the acquisition window |
| `./LabFlow studio` | Analyze archived waveforms and spectra |
| `./LabFlow mcp` | Start the stdio MCP server for an agent |
| `./LabFlow agent agent_handoff` | Read the running desktop’s experiment context |
| `./LabFlow --help` | List CLI commands |

## Instruments and analysis

- The canvas and offline analysis do not need the CAEN SDK. Physical CAEN DT5740 acquisition requires the official Linux SDK and the C++ extension. Check firmware compatibility before capture.
- Open the [32-channel example](CAEN_AutoDAQ/configs/wiring.multichannel.json) in LabFlow. [Wiring and grouping](CAEN_AutoDAQ/docs/drivers-v1/WIRING.md) covers port banks, CSV mappings and declared synchronization.
- [Search installed instruments](CAEN_AutoDAQ/docs/drivers-v1/CATALOG.md) with `./LabFlow devices search hv_enable`. Compact MCP scopes routine updates to canvas bindings and preserves cross-device alerts.
- [Background monitoring and event history](CAEN_AutoDAQ/docs/drivers-v1/MONITORING.md). Connected profiles with reviewed readbacks can update locally without an agent. Use `./LabFlow devices summary` or MCP `get_lab_state`.
- [Illustrated instruments](CAEN_AutoDAQ/docs/drivers-v1/PANELS.md) appear at 125% zoom. Wire named ports and see cached readbacks. Add artwork and JSON under `Panels/<id>/` without changing drivers.
- [Add a driver without rebuilding](CAEN_AutoDAQ/docs/drivers-v1/PLUGINS.md). Bundled and imported models use the same loader and visible `Drivers/` directory. Declare actions in a model JSON and place the Python protocol in `Drivers/`. Review code locally before use. Scripts run without a sandbox. The panel, CLI and MCP share one service.
- New, pending hardware verification: multichannel scope frames (Tek, RIGOL, Keysight), arbitrary waveform upload with outputs off (AFG31000, DG1000Z), and an optional FELib/Dig2 backend for CAEN DT/VX 2730, 2740 and 2745 Scope firmware. All use a common HDF5 waveform interface.
- [CAEN and mesytec setup](CAEN_AutoDAQ/docs/drivers-v1/NIM.md) covers the shared N14xx driver (N1410, N1419, N1470, N1471, N1471H), verification levels, NIM monitoring and [supervised controls](CAEN_AutoDAQ/docs/drivers-v1/CONTROLS.md), MPR-16 wiring and hardware acceptance.
- LabFlow includes definitions for Tektronix MDO3000/4000 oscilloscopes and AFG31000 generators. Store model definitions in `Instruments/` and individual connection profiles in `Devices/` under the experiment root.
- Import CoMPASS ROOT data or open a closed LabFlow HDF5 archive. Inspect noise, shape pulses, fit spectra and review coincidences. Verify the sampling interval before specifying shaping times in microseconds.

## Connect an agent

Use [the ten MCP tools](CAEN_AutoDAQ/docs/CORE.md) with the [client configuration](CAEN_AutoDAQ/configs/mcp.example.json). Keep LabFlow open. Start with `get_context` and request operation schemas via `get_capabilities`. Review [run limits](CAEN_AutoDAQ/docs/drivers-v1/ACTIONS.md) and [waveform plugins](CAEN_AutoDAQ/docs/drivers-v1/ANALYSIS.md). Permissions default to read-only. Existing clients can use `--full` or `--portable`.

The repository excludes vendor binaries, local device profiles and experimental data. Detailed guides are currently in Chinese.

[Workbench](CAEN_AutoDAQ/README.md) · [Driver specification](CAEN_AutoDAQ/docs/drivers-v1/README.md) · [CAEN hardware](CAEN_AutoDAQ/docs/HARDWARE_INTEGRATION_GUIDE.md) · [Agent handoff](CAEN_AutoDAQ/docs/PLANNING.md) · [Data format](CAEN_AutoDAQ/docs/STORAGE.md)
