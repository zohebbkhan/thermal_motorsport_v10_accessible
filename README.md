# Team 5 — Active Thermal Control · Accessible OEM Workstation v10

This is a **new standalone version** of the v9 thermal-control desktop GUI. It retains the simulated Live Monitor, circuit thermal map, session analysis, test reports, calibration manager, and diagnostics. **It does not connect to real STM32 hardware or perform motor control.** The UI is intended to become the final operator frontend as data sources are integrated.

## Run on Windows

1. Extract the ZIP into its own folder.
2. Open PowerShell in `thermal_motorsport_v10_accessible`.
3. Install dependencies:
   ```powershell
   python -m pip install -r requirements.txt
   ```
4. Launch:
   ```powershell
   python main_motorsport_v10.py
   ```

## Accessibility additions

Open **TEST SETUP → ACCESSIBILITY · DISPLAY & AUDIO**:

- **Text scaling:** 100%, 125%, or 150%. The live monitor can scroll vertically when controls need more height. A maximised application window is recommended.
- **High-contrast mode:** darkened backgrounds, brighter muted labels, clearer focus outlines. It complements (not replaces) Windows accessibility features.
- **Enhanced graph traces:** thicker lines and solid / dashed / dotted styles so trace identity is not indicated by colour alone.
- **Sector labels:** the circuit legend includes symbols and the readout identifies sectors as **LOW / MODERATE / HIGH / NOT VISITED** plus numeric values. The display thresholds are illustrative, not validated motor safety thresholds.
- **Audio warnings:** OFF by default. Enable to sound once when the simulated thermal torque restriction crosses 5% or 15%, and at test completion. Alerts are event-driven, not repeated at the 100 ms GUI update rate.
- **Spoken warnings:** OFF by default. Optional `QTextToSpeech` uses a compatible local speech engine if installed. If speech is unavailable, an explanatory message appears; audible system tones can still be enabled separately. No cloud speech services are used.
- **READ CURRENT MOTOR STATUS:** manually announces the three simulated thermal estimates, permitted torque, and restriction. Shortcut **Alt+R**.
- **TEST AUDIO ALERT:** lets the operator check that sound and optional speech work before testing.
- **Keyboard shortcuts:** **Ctrl+1** Live Monitor; **Ctrl+2** Session Analysis; **Ctrl+3** Diagnostics; **Ctrl+4** Test Setup. Standard Tab and Shift+Tab focus order remains available.

Preferences are saved locally using Qt `QSettings`. Audio and speech are opt-in. The simulator and GUI do **not** provide safety-critical alarms; all hardware protection must be independent in the STM32s.

## Known limitations

- The temperatures, torque values, strategy comparisons, control budgets, sector timing, and lap records are **synthetic examples**. The temperature model does not yet feed torque curtailment back into thermal losses.
- Audio tone availability depends on system audio hardware; spoken warnings depend on Qt TextToSpeech and an installed operating-system speech engine. Windows Narrator / NVDA compatibility still requires real assistive-technology testing.
- At 150% scaling, smaller displays may require scrolling on the Live Monitor and Test Setup pages. The design hasn't been certified to a formal accessibility standard.
- CAN connectivity, hardware fault flags, real calibrations and genuine lap timing are planned integration work, not live hardware features.

## Files

- `main_motorsport_v10.py` — GUI, telemetry playback, calibration/report exports, accessibility features.
- `sim_model.py` — deterministic demonstration thermal/torque signal generation.
- `circuits.py`, `circuits.json` — circuit geometry under the included third-party attribution.
- `requirements.txt` — Python dependencies.

No original v8/v9 files are overwritten.
