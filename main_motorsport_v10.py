"""Team 5 thermal control: OEM-style simulated calibration and validation frontend.

PySide6 UI, pyqtgraph traces, no actual control commands. All thermal model data
and performance caps are illustrative. Existing v9 source files are not modified.
"""
from __future__ import annotations

import csv
import json
import re
import html
import statistics
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer, Signal, QSettings
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFrame, QFileDialog, QGridLayout,
    QHBoxLayout, QLabel, QMainWindow, QProgressBar, QPushButton, QSlider, QStackedWidget,
    QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
    QDoubleSpinBox, QDialog, QHeaderView, QSplitter, QScrollArea,
    QMessageBox, QLineEdit,
)

try:
    from PySide6.QtTextToSpeech import QTextToSpeech
except ImportError:
    QTextToSpeech = None  # speech gracefully degrades to optional audible tones

from circuits import CIRCUITS_BY_NAME, DEFAULT_CIRCUIT, path_for
from sim_model import MotorDemo, PROFILE, DEMO_PEAK_TORQUE_NM, DEMO_CONTINUOUS_TORQUE_NM, lerp

BG = '#12131c'
PANEL = '#1d1f2c'
PANEL2 = '#262837'
LINE = '#353849'
TEXT = '#f3f4ff'
MUTED = '#aab2d0'
BLUE = '#3c9cfa'
RED = '#fb525e'
GREEN = '#35d578'
AMBER = '#ffb93e'
CYAN = '#4ad8ed'
GREY = '#626b80'
PURPLE = '#ba8eff'

STYLE = f'''
QMainWindow,QWidget {{background:{BG};color:{TEXT};font-family:'Segoe UI';font-size:12px;}}
QFrame#panel {{background:{PANEL};border:1px solid {LINE};border-radius:4px;}}
QLabel {{background:transparent;}}
QLabel#title {{font-size:21px;font-weight:800;color:white;}}
QLabel#section {{font-size:12px;font-weight:800;color:#f8f8fd;}}
QLabel#muted {{font-size:10px;color:{MUTED};}}
QLabel#number {{font-size:25px;font-weight:800;}}
QPushButton {{background:#2b2e40;color:#f0f1fd;border:1px solid #44485b;padding:8px 12px;font-weight:750;border-radius:3px;}}
QPushButton:hover {{background:#43495f;}}
QPushButton#run {{background:#16664e;border-color:#249b71;}}
QPushButton#danger {{background:#9d3443;border-color:#d84c5e;}}
QPushButton#blue {{background:#21547c;border-color:#3376a6;}}
QPushButton:disabled {{background:#242633;color:#666d82;border-color:#33374a;}}
QCheckBox {{spacing:7px;}}
QToolTip {{background:#272a3a;color:white;border:1px solid #515970;padding:6px;}}
QComboBox,QDoubleSpinBox,QLineEdit {{background:#2a2c3b;color:#f1f4ff;border:1px solid #494d65;min-height:24px;padding:4px 8px;}}
QComboBox QAbstractItemView {{background:#292b3b;color:white;selection-background-color:#365575;}}
QTabWidget::pane {{border:0;}}
QTabBar::tab {{padding:10px 18px;color:#a7b3d5;font-weight:750;border-bottom:2px solid transparent;}}
QTabBar::tab:selected {{color:white;border-bottom:2px solid {BLUE};}}
QProgressBar {{background:#303344;border:0;color:white;text-align:center;border-radius:3px;min-height:14px;}}
QProgressBar::chunk {{background:{BLUE};border-radius:3px;}}
QSlider::groove:horizontal {{height:5px;background:#4a4d60;}}
QSlider::handle:horizontal {{background:{CYAN};width:13px;margin:-5px 0;border-radius:6px;}}
QTableWidget {{background:{PANEL};gridline-color:#323647;alternate-background-color:#272939;selection-background-color:#28577e;}}
QHeaderView::section {{background:#303243;color:white;padding:7px;font-weight:700;border:1px solid #3d4055;}}
QSplitter::handle {{background:#353849;}}
'''


def label(value, style=None, color=None, size=None, bold=False):
    w = QLabel(str(value))
    if style: w.setObjectName(style)
    qss = []
    if color: qss.append(f'color:{color}')
    if size: qss.append(f'font-size:{size}px')
    if bold: qss.append('font-weight:800')
    if qss: w.setStyleSheet(';'.join(qss) + ';background:transparent;')
    return w


def panel():
    frame = QFrame()
    frame.setObjectName('panel')
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(13,10,13,10)
    lay.setSpacing(5)
    return frame, lay


def compact_plot():
    p = pg.PlotWidget()
    p.setBackground('#171b26')
    p.showGrid(x=True,y=True,alpha=0.14)
    p.setMenuEnabled(False)
    p.getPlotItem().getViewBox().setDefaultPadding(.06)
    p.getAxis('left').setTextPen(MUTED)
    p.getAxis('bottom').setTextPen(MUTED)
    p.getAxis('left').setWidth(42)
    p.getPlotItem().setClipToView(True)
    return p


class BudgetBar(QWidget):
    """An unavailable budget cannot be mistaken for a measured MCU execution time."""
    def __init__(self, name, period):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0,3,0,3)
        row = QHBoxLayout()
        row.addWidget(label(name,bold=True))
        row.addStretch()
        self.value = label(f'PERIOD {period}  |  AWAITING MCU TIMING',color=MUTED,size=10)
        row.addWidget(self.value)
        lay.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setRange(0,1000)
        self.bar.setValue(0)
        self.bar.setFormat('NO MCU DATA')
        self.name=name
        self.period=period
        self.bar.setStyleSheet('QProgressBar{background:#303242;color:#aeb6ce;border:0;min-height:17px;text-align:center;}QProgressBar::chunk{background:#565c6e;}')
        lay.addWidget(self.bar)

    def show_demo(self, enabled):
        # These are invented examples solely to show how the final gauges will look.
        demo = {'DRIVE FOC': (14., 50., 'µs'), 'LOAD FOC': (17., 50., 'µs'),
                'MPC TASK': (18., 100., 'ms'), 'LOAD SPEED PI': (.15, 1., 'ms')}
        if not enabled:
            self.value.setText(f'PERIOD {self.period}  |  AWAITING MCU TIMING')
            self.bar.setValue(0)
            self.bar.setFormat('NO MCU DATA')
            return
        elapsed, period, unit = demo[self.name]
        pct = elapsed / period * 100.
        self.value.setText(f'DEMO EXAMPLE · {elapsed:g} {unit} / {period:g} {unit}')
        self.bar.setValue(round(pct * 10))
        self.bar.setFormat(f'{pct:.0f}% OF TASK PERIOD · SIMULATED')


class ThermalMonitor(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle('LIVE MOTOR THERMAL MONITOR — SIMULATED')
        self.setMinimumSize(880,480)
        self.setStyleSheet(STYLE)
        lay = QVBoxLayout(self)
        lay.setSpacing(12)
        lay.addWidget(label('THREE-NODE THERMAL MONITOR',size=22,bold=True,color=CYAN))
        lay.addWidget(label('Illustrative winding, stator iron and rotor magnet estimates — NOT measured motor temperatures.',color=MUTED))
        self.readouts = {}
        for key, title, color in [('winding','WINDING',AMBER),('iron','IRON CORE',CYAN),('magnet','ROTOR MAGNET',RED)]:
            f,fl = panel()
            row = QHBoxLayout()
            row.addWidget(label(title,bold=True))
            row.addStretch()
            val = label('— °C',size=22,bold=True,color=color)
            row.addWidget(val)
            fl.addLayout(row)
            bar = QProgressBar();bar.setRange(0,1000)
            bar.setStyleSheet(f'QProgressBar{{background:#333648;border:none;min-height:20px;text-align:center;}}QProgressBar::chunk{{background:{color};}}')
            fl.addWidget(bar)
            fl.addWidget(label('Bar scale: 0–100°C for visual demonstration; NOT a physical safety limit.',color=MUTED,size=10))
            lay.addWidget(f)
            self.readouts[key] = (val,bar)
        lay.addStretch()
        b = QPushButton('CLOSE');b.clicked.connect(self.close);lay.addWidget(b)
        self.update_values(None)

    def update_values(self, sample):
        for key, (val,bar) in self.readouts.items():
            raw = getattr(sample, {'winding':'winding_temp_c','iron':'iron_temp_c','magnet':'magnet_temp_c'}[key]) if sample else None
            val.setText(f'{raw:.1f} °C' if raw is not None else '— °C')
            bar.setValue(int(max(0,min(1000,raw*10))) if raw is not None else 0)
            bar.setFormat(f'{raw:.1f} °C (simulation)' if raw is not None else 'NO DATA')


class Workstation(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('Team 5 | Active Thermal Control — Motorsport Operator Interface v10 · Accessible OEM Workstation')
        self.resize(1500,900)
        self.setMinimumSize(1120,700)
        self.setStyleSheet(STYLE)
        self.preferences = QSettings('Team5', 'ThermalWorkstationV10')
        self.text_scale = int(self.preferences.value('text_scale', 100))
        self.high_contrast = str(self.preferences.value('high_contrast', 'false')).lower() == 'true'
        self.enhanced_traces = str(self.preferences.value('enhanced_traces', 'true')).lower() == 'true'
        self.audio_alerts = str(self.preferences.value('audio_alerts', 'false')).lower() == 'true'
        self.speech_alerts = str(self.preferences.value('speech_alerts', 'false')).lower() == 'true'
        self.speech_engine = None
        self._last_alert_band = 0
        self._last_comm_alert = False
        self.model = MotorDemo()
        self.state = 'IDLE'
        self.records = []
        self.run_archive = []
        self.run_counter = 0
        self.reference_cache = {}
        self.active_strategy = 'Balanced'
        self.sector_temp = [None]*3
        self.sector_restrict = [None]*3
        self.sector_demand = [None]*3
        self.track_name = DEFAULT_CIRCUIT
        self.x,self.y = path_for(self.track_name)
        self.last_sample_at = time.perf_counter()
        self.callback_t = deque(maxlen=500)
        self.graph_t = deque(maxlen=500)
        self.csv_t = deque(maxlen=500)
        self.interval_t = deque(maxlen=500)
        self.csv_handle = None
        self.csv_writer = None
        self.inspect_enabled = False
        self.inspect_snapshot = []
        self.inspect_proxies = []
        self.analysis_proxies = []
        self._history_table_busy = False
        self.mon = None
        self.cal_name = 'Balanced · Demo Baseline'
        self.cal_revision = '01'
        self.rig_id = 'SIM-RIG-01'
        self.cal_notes = 'Illustrative motor profile; controller parameters are not validated.'
        self.session_id = datetime.now().strftime('SIM-%Y%m%d-%H%M')
        self._profile_counter = 0
        self._make_gui()
        self._seed_example_sessions()
        self._update_reference_caption()
        self._track_static()
        self._update_controls()
        self._render_current(None)
        self._update_history()
        self._refresh_calibration_header()
        self._update_validation()
        self._setup_accessibility_shortcuts()
        self._apply_accessibility()
        self.timer = QTimer(self);self.timer.timeout.connect(self._tick);self.timer.start(100)
        self.anim = QTimer(self);self.anim.timeout.connect(self._move_marker);self.anim.start(33)

    def _make_gui(self):
        root_widget = QWidget();self.setCentralWidget(root_widget)
        base = QVBoxLayout(root_widget);base.setContentsMargins(12,8,12,7);base.setSpacing(7)
        head = QHBoxLayout()
        head.addWidget(label('ACTIVE THERMAL CONTROL','title'))
        head.addWidget(label('TEAM 5  /  MOTORSPORT WORKSTATION',color=MUTED,size=10))
        self.environment = label('CONDITIONS · AMBIENT 24°C · SIMULATED',color=MUTED,size=10)
        head.addWidget(self.environment)
        head.addStretch()
        self.head_status = label('● SIMULATION | IDLE',color=GREEN,bold=True)
        head.addWidget(self.head_status)
        base.addLayout(head)

        toolbar = QHBoxLayout();toolbar.setSpacing(8)
        toolbar.addWidget(label('CIRCUIT',color=MUTED,size=10))
        self.track_pick = QComboBox();self.track_pick.addItems(sorted(CIRCUITS_BY_NAME));self.track_pick.setCurrentText(self.track_name)
        self.track_pick.currentTextChanged.connect(self._change_track)
        self.track_pick.setMinimumWidth(180);self.track_pick.setToolTip('Illustrative circuit geometry only; changing circuit does not change the synthetic motor demand profile')
        toolbar.addWidget(self.track_pick,3)
        toolbar.addWidget(label('CONTROL STRATEGY',color=MUTED,size=10))
        self.strategy_pick = QComboBox();self.strategy_pick.addItems(['Balanced','Conservative','Performance']);self.strategy_pick.currentTextChanged.connect(self._change_strategy);self.strategy_pick.setToolTip('Illustrative thermal derating presets; not implemented MPC settings')
        toolbar.addWidget(self.strategy_pick,1)
        toolbar.addWidget(label('REFERENCE STRATEGY',color=MUTED,size=10))
        self.compare_pick = QComboBox()
        self.compare_pick.addItems(['None', 'Conservative', 'Balanced', 'Performance'])
        self.compare_pick.setCurrentText('Conservative')
        self.compare_pick.setMinimumWidth(135)
        self.compare_pick.setToolTip('Overlay a clearly simulated reference strategy using the same input demands')
        self.compare_pick.currentTextChanged.connect(self._reference_changed)
        toolbar.addWidget(self.compare_pick,1)
        self.run_button = QPushButton('START TEST');self.run_button.clicked.connect(self._toggle_run);toolbar.addWidget(self.run_button)
        self.reset_button = QPushButton('RESET');self.reset_button.clicked.connect(lambda checked=False:self._reset());toolbar.addWidget(self.reset_button)
        self.rec_button = QPushButton('START CSV');self.rec_button.clicked.connect(self._csv_toggle);toolbar.addWidget(self.rec_button)
        fullscreen = QPushButton('FULLSCREEN');fullscreen.clicked.connect(lambda:self.showNormal() if self.isFullScreen() else self.showFullScreen());toolbar.addWidget(fullscreen)
        base.addLayout(toolbar)
        info=QHBoxLayout()
        self.cal_header=label('CALIBRATION · Demo Baseline',color=CYAN,size=10,bold=True)
        info.addWidget(self.cal_header)
        info.addStretch()
        info.addWidget(label('SOURCE · SIMULATED MOTOR TELEMETRY',color=AMBER,size=10,bold=True))
        base.addLayout(info)
        self.tabs = QTabWidget();base.addWidget(self.tabs,1)
        self.dashboard_tab = QScrollArea()
        self.dashboard_tab.setWidgetResizable(True)
        self.dashboard_tab.setFrameShape(QFrame.Shape.NoFrame)
        self.dashboard_surface = QWidget()
        self.dashboard_tab.setWidget(self.dashboard_surface)
        self.tabs.addTab(self.dashboard_tab,'LIVE MONITOR')
        self.history_tab = QWidget();self.tabs.addTab(self.history_tab,'SESSION ANALYSIS')
        self.diag_tab = QWidget();self.tabs.addTab(self.diag_tab,'DIAGNOSTICS')
        self.settings_tab = QWidget();self.tabs.addTab(self.settings_tab,'TEST SETUP')
        self._make_dashboard();self._make_history();self._make_diag();self._make_settings()
        foot = QHBoxLayout()
        foot.addWidget(label('SIMULATION · Synthetic thermal response · Profile passes ≠ physical laps · No hardware CAN connected',color=AMBER,size=10))
        foot.addStretch()
        foot.addWidget(label('DISPLAY 100 ms   ·   TRACK MARKER 33 ms',color=MUTED,size=10))
        base.addLayout(foot)

    def _make_dashboard(self):
        root = QVBoxLayout(self.dashboard_surface)
        root.setContentsMargins(5,5,5,5);root.setSpacing(7)
        # F1 layout: compact selector bar, then symmetrical three-column hero.
        status_row = QHBoxLayout()
        self.run_time = label('PROFILE LAP  00:00.0',color=RED,size=21,bold=True)
        status_row.addWidget(self.run_time)
        status_row.addSpacing(22)
        self.sector_label = label('SECTOR 1 / 3',color=CYAN,bold=True)
        status_row.addWidget(self.sector_label)
        status_row.addSpacing(22)
        self.progress_label = label('TEST PROGRESS 0%',color=MUTED,bold=True)
        status_row.addWidget(self.progress_label)
        status_row.addSpacing(18)
        self.split_status=label('S1 —  ·  S2 —  ·  S3 —',color=MUTED,size=11,bold=True)
        status_row.addWidget(self.split_status)
        status_row.addStretch()
        self.dashboard_state = label('IDLE / SYNTHETIC DATA',color=GREEN,bold=True)
        status_row.addWidget(self.dashboard_state)
        root.addLayout(status_row)
        self.hero = QHBoxLayout();self.hero.setSpacing(7)
        lf,ll = panel();cf,cl = panel();rf,rl=panel()
        self.hero.addWidget(lf,24);self.hero.addWidget(cf,43);self.hero.addWidget(rf,33)
        # Height is explicit; don't compress track to a sliver due to nested plot minimums.
        for frame in (lf,cf,rf):
            frame.setMinimumHeight(300)
            frame.setMaximumHeight(335)
        ll.addWidget(label('CURRENT TEST · SIMULATED',style='section',color=RED))
        self.active_strategy_label = label('ACTIVE STRATEGY  BALANCED',color=GREEN,size=14,bold=True)
        ll.addWidget(self.active_strategy_label)
        self.reference_caption = label('REFERENCE · CONSERVATIVE',color=CYAN,size=10,bold=True)
        ll.addWidget(self.reference_caption)
        self.big_speed = label('— RPM',color=BLUE,size=26,bold=True)
        ll.addWidget(self.big_speed)
        ll.addWidget(label('SIMULATED MOTOR SPEED',color=MUTED,size=10))
        self.perf_values={}
        for key,title in [('target','Target speed'),('request','Requested torque'),('permitted','Permitted torque'),('restriction','Torque restriction'),('boost','Boost above continuous')]:
            row=QHBoxLayout();row.addWidget(label(title,color=MUTED));row.addStretch();v=label('—',bold=True)
            row.addWidget(v);ll.addLayout(row);self.perf_values[key]=v
        self.limiting_state=label('NO LIMITING DATA',color=MUTED,bold=True)
        ll.addWidget(self.limiting_state)
        self.reference_result = label('Reference data pending',color=MUTED,size=10)
        self.reference_result.setWordWrap(True)
        ll.addWidget(self.reference_result)
        ll.addStretch(1)
        cl.addWidget(label('TRACK THERMAL MAP',style='section',color=TEXT))
        controls=QHBoxLayout();controls.addWidget(label('COLOUR BY',color=MUTED,size=10))
        self.colour_pick=QComboBox();self.colour_pick.addItems(['Torque restriction','Magnet temperature','Simulated torque demand']);self.colour_pick.currentTextChanged.connect(lambda _:self._paint_sectors())
        controls.addWidget(self.colour_pick,1);cl.addLayout(controls)
        self.track_plot=compact_plot();self.track_plot.hideAxis('left');self.track_plot.hideAxis('bottom')
        self.track_plot.setAspectLocked(True);self.track_plot.setMouseEnabled(False,False)
        self.track_plot.setMinimumHeight(160)
        cl.addWidget(self.track_plot,1)
        legend = QHBoxLayout()
        for col,name in ((GREEN,'✓ LOW'),(AMBER,'! MODERATE'),(RED,'⚠ HIGH'),(GREY,'— NOT VISITED')):
            legend.addWidget(label(name,color=col,size=10))
        legend.addStretch();cl.addLayout(legend)
        self.sector_readout=label('S1 —  |  S2 —  |  S3 —',color=MUTED,size=10)
        self.sector_readout.setWordWrap(True)
        self.sector_readout.setToolTip('Maximum recorded value within each visited third of the fixed-time test. Demand mode uses the preset input profile.')
        cl.addWidget(self.sector_readout)
        rl.addWidget(label('MOTOR THERMAL STATE',style='section',color=GREEN))
        self.thermal_labels={}
        for key,title,col in [('magnet','ROTOR MAGNET',RED),('winding','WINDING',AMBER),('iron','IRON CORE',CYAN)]:
            row=QHBoxLayout();row.addWidget(label(title,color=MUTED,size=10));row.addStretch()
            v=label('— °C',color=col,size=18,bold=True);row.addWidget(v);rl.addLayout(row);self.thermal_labels[key]=v
        self.torque_bar=QProgressBar();self.torque_bar.setRange(0,1000)
        rl.addWidget(label('AVAILABLE TORQUE CAP / DEMO PEAK',color=MUTED,size=10))
        rl.addWidget(self.torque_bar)
        self.cap_value=label('— Nm',size=18,bold=True,color=GREEN);rl.addWidget(self.cap_value)
        self.headroom=label('Available headroom: —',color=MUTED);rl.addWidget(self.headroom)
        rl.addWidget(label('CURRENT TORQUE RESTRICTION',color=MUTED,size=10))
        self.restriction_bar=QProgressBar();self.restriction_bar.setRange(0,1000)
        self.restriction_bar.setStyleSheet(f'QProgressBar{{background:#353849;text-align:center;min-height:16px;}}QProgressBar::chunk{{background:{RED};}}')
        rl.addWidget(self.restriction_bar)
        self.restriction_value=label('—',color=RED,bold=True);rl.addWidget(self.restriction_value)
        rl.addStretch(1)
        self.monitor_button=QPushButton('OPEN LIVE THERMAL MONITOR')
        self.monitor_button.setObjectName('blue')
        self.monitor_button.setMinimumHeight(34)
        self.monitor_button.setToolTip('Open a larger readout for the three simulated thermal nodes')
        self.monitor_button.clicked.connect(self._open_monitor)
        rl.addWidget(self.monitor_button)
        root.addLayout(self.hero,0)

        strip_header=QHBoxLayout();strip_header.addWidget(label('REAL-TIME TEST TELEMETRY',style='section'))
        strip_header.addStretch();self.inspect_box=QCheckBox('INSPECT TRACE');self.inspect_box.toggled.connect(self._inspect_toggle);strip_header.addWidget(self.inspect_box)
        root.addLayout(strip_header)
        self.plot_rows={};self.plot_traces={};self._xmaster=None
        for key,title,series in (
            ('speed','SPEED · TARGET AND ACTUAL', [('Target',AMBER),('Actual',CYAN)]),
            ('torque','TORQUE · REQUESTED AND PERMITTED',[('Requested',AMBER),('Permitted',GREEN),('Cap',BLUE)]),
            ('thermal','THERMAL · THREE NODES',[('Winding',AMBER),('Iron',CYAN),('Magnet',RED)]),
        ):
            line=QHBoxLayout();line.setSpacing(6)
            name=label(title,color=MUTED,size=10);name.setFixedWidth(210);line.addWidget(name)
            p=compact_plot();p.setMinimumHeight(53);p.setMaximumHeight(77)
            p.getPlotItem().showAxis('bottom',key=='thermal')
            if self._xmaster is None:self._xmaster=p
            else:p.setXLink(self._xmaster)
            curves={n:p.plot(pen=self._accessible_pen(c,n,1.7)) for n,c in series}
            line.addWidget(p,1);root.addLayout(line,1)
            self.plot_rows[key]=p;self.plot_traces[key]=curves
        self.inspect_line=QHBoxLayout();self.inspect_text=label('LIVE',color=MUTED,size=10)
        self.inspect_line.addWidget(self.inspect_text)
        self.inspect_slider=QSlider(Qt.Orientation.Horizontal);self.inspect_slider.setRange(0,0);self.inspect_slider.setEnabled(False)
        self.inspect_slider.valueChanged.connect(self._inspect_at)
        self.inspect_line.addWidget(self.inspect_slider,1)
        self.inspect_hint=label('Hover over any trace to inspect · or use slider',color=MUTED,size=10)
        self.inspect_line.addWidget(self.inspect_hint)
        root.addLayout(self.inspect_line)
        self.inspect_cursors={}
        for key,p in self.plot_rows.items():
            cursor=pg.InfiniteLine(pos=0,angle=90,movable=False,pen=pg.mkPen('#8291aa',width=1))
            cursor.setVisible(False);p.addItem(cursor);self.inspect_cursors[key]=cursor
            # Plot hover moves one shared cursor across every telemetry trace.
            proxy=pg.SignalProxy(p.scene().sigMouseMoved, rateLimit=35,
                slot=lambda evt, plot=p: self._inspect_mouse(plot, evt))
            self.inspect_proxies.append(proxy)

    def _make_history(self):
        """Readable F1-inspired recorded-run workspace. No giant scroll of tiny plots."""
        lay=QVBoxLayout(self.history_tab)
        lay.setContentsMargins(12,9,12,9)
        lay.setSpacing(9)
        top=QHBoxLayout()
        top.addWidget(label('SESSION & LAP ANALYSIS',size=21,bold=True))
        top.addWidget(label('SYNTHETIC RUN DATA',color=AMBER,size=10,bold=True))
        top.addStretch()
        lapbtn=QPushButton('SESSION LAP / PROFILE HISTORY');lapbtn.setToolTip('Inspect passes and thermal results by three equal profile sections; no real lap timing')
        lapbtn.clicked.connect(self._open_lap_history);top.addWidget(lapbtn)
        report=QPushButton('EXPORT REPORT');report.setObjectName('blue')
        report.clicked.connect(self._export_report);top.addWidget(report)
        compare=QPushButton('COMPARE STRATEGIES');compare.setObjectName('blue')
        compare.clicked.connect(self._compare_strategies);top.addWidget(compare)
        export=QPushButton('EXPORT CSV');export.clicked.connect(self._export_csv);top.addWidget(export)
        lay.addLayout(top)
        lay.addWidget(label('SELECT A RUN TO INSPECT · Same demand profile across all demonstration strategies',color=MUTED,size=11))

        # Prioritise genuinely meaningful thermal metrics over 3 repetitive 20s splits.
        self.session_table=QTableWidget(0,6)
        self.session_table.setHorizontalHeaderLabels(['RUN','STRATEGY','PEAK MAGNET','MAX TORQUE LIMIT','MEAN PERMITTED','TIME LIMITED'])
        self.session_table.verticalHeader().setVisible(False)
        self.session_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.session_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.session_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.session_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.session_table.setAlternatingRowColors(True)
        self.session_table.setMinimumHeight(125)
        self.session_table.setMaximumHeight(150)
        self.session_table.cellClicked.connect(self._session_row_clicked)
        lay.addWidget(self.session_table)

        self.selected_run_summary=label('Select a run above to review its response',color=CYAN,size=12,bold=True)
        lay.addWidget(self.selected_run_summary)
        self.validation_summary=label('VALIDATION · NOT EVALUATED · no accepted engineering limits',color=AMBER,size=10,bold=True)
        lay.addWidget(self.validation_summary)

        actions=QHBoxLayout();actions.setSpacing(9)
        actions.addWidget(label('VIEW',color=MUTED,size=10))
        self.analysis_mode=QComboBox();self.analysis_mode.addItems(['FOCUSED ANALYSIS','STACKED TELEMETRY'])
        self.analysis_mode.setMinimumWidth(165)
        self.analysis_mode.currentIndexChanged.connect(self._set_analysis_mode)
        actions.addWidget(self.analysis_mode)
        actions.addWidget(label('SIGNAL',color=MUTED,size=10))
        self.channel_pick=QComboBox()
        self.channel_pick.addItems(['Torque / requested and permitted','Three thermal nodes','Speed / target and actual','Thermal restriction (%)'])
        self.channel_pick.setMinimumWidth(225)
        self.channel_pick.currentIndexChanged.connect(self._refresh_analysis)
        actions.addWidget(self.channel_pick)
        actions.addStretch()
        self.reference_status=label('REFERENCE: CONSERVATIVE · dashed purple = permitted torque only',color=PURPLE,size=10)
        actions.addWidget(self.reference_status)
        # Keep internal run selector for existing archive and current-run logic, but
        # user picks runs using the session table instead of a duplicate dropdown.
        self.run_choice=QComboBox();self.run_choice.addItem('CURRENT RUN',None)
        self.run_choice.currentIndexChanged.connect(self._update_history)
        lay.addLayout(actions)

        self.analysis_stack=QStackedWidget()
        self.analysis_plot=compact_plot()
        self.analysis_plot.setMinimumHeight(250)
        self.analysis_plot.setLabel('bottom','Test elapsed time','s')
        self.analysis_plot.addLegend(offset=(8,5))
        self.analysis_stack.addWidget(self.analysis_plot)

        stacked=QWidget();stacked_lay=QVBoxLayout(stacked)
        stacked_lay.setContentsMargins(0,1,0,1);stacked_lay.setSpacing(8)
        self.stacked_plots={};self.stacked_lines={}
        self._analysis_shared=None
        for key,title,names in [
            ('speed','SPEED · target / actual',[('Target',AMBER),('Actual',CYAN)]),
            ('torque','TORQUE · request / permitted / cap',[('Requested',AMBER),('Permitted',GREEN),('Cap',BLUE)]),
            ('thermal','TEMPERATURE · three nodes',[('Winding',AMBER),('Iron',CYAN),('Magnet',RED)]),
        ]:
            row=QHBoxLayout();row.setSpacing(10)
            caption=label(title,color=MUTED,size=11);caption.setFixedWidth(188);row.addWidget(caption)
            plot=compact_plot();plot.setMinimumHeight(90)
            if self._analysis_shared is not None:plot.setXLink(self._analysis_shared)
            else:self._analysis_shared=plot
            plot.getPlotItem().showAxis('bottom',key=='thermal')
            self.stacked_plots[key]=plot
            self.stacked_lines[key]={name:plot.plot(pen=self._accessible_pen(color,name,1.9)) for name,color in names}
            row.addWidget(plot,1);stacked_lay.addLayout(row,1)
        self.analysis_stack.addWidget(stacked)
        self.stacked_ref_curve=self.stacked_plots['torque'].plot(
            pen=pg.mkPen(PURPLE,width=3 if self.enhanced_traces else 2,style=Qt.PenStyle.DashLine))
        self.analysis_proxies=[]
        for plot in [self.analysis_plot,*self.stacked_plots.values()]:
            proxy=pg.SignalProxy(plot.scene().sigMouseMoved,rateLimit=25,
                slot=lambda event, p=plot:self._hover_analysis(p,event))
            self.analysis_proxies.append(proxy)
        lay.addWidget(self.analysis_stack,1)

        inspect=QHBoxLayout();inspect.addWidget(label('INSPECT AT',color=MUTED,size=10))
        self.history_slider=QSlider(Qt.Orientation.Horizontal)
        self.history_slider.setRange(0,0)
        self.history_slider.setMinimumHeight(26)
        self.history_slider.valueChanged.connect(self._inspect_history)
        inspect.addWidget(self.history_slider,1)
        self.history_point=label('No samples',color=CYAN,size=11,bold=True)
        inspect.addWidget(self.history_point)
        lay.addLayout(inspect)
        # Available when requested; doesn't consume 120 px in normal analysis mode.
        sector_line=QHBoxLayout()
        self.sector_toggle=QPushButton('SHOW SECTOR DETAILS ▾')
        self.sector_toggle.setToolTip('Expand thermal results recorded in each third of this test profile')
        self.sector_toggle.clicked.connect(self._toggle_sector_details)
        sector_line.addWidget(self.sector_toggle)
        sector_line.addStretch()
        self.analysis_notes=label('Sector divisions represent profile time, not GPS timing',color=MUTED,size=10)
        sector_line.addWidget(self.analysis_notes)
        lay.addLayout(sector_line)
        self.sector_table=QTableWidget(3,4)
        self.sector_table.setHorizontalHeaderLabels(['SECTOR','PEAK MAGNET °C','MAX TORQUE LIMIT %','MAX REQUEST %'])
        self.sector_table.verticalHeader().setVisible(False)
        self.sector_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.sector_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.sector_table.setFixedHeight(118)
        self.sector_table.hide()
        lay.addWidget(self.sector_table)
        self.analysis_stack.setCurrentIndex(0)

    def _toggle_sector_details(self):
        show=not self.sector_table.isVisible()
        self.sector_table.setVisible(show)
        self.sector_toggle.setText('HIDE SECTOR DETAILS ▴' if show else 'SHOW SECTOR DETAILS ▾')

    def _hover_analysis(self,plot,event):
        if not event or self.tabs.currentWidget() is not self.history_tab:return
        records=self._selected_run()
        if not records:return
        pos=event[0]
        if not plot.getPlotItem().sceneBoundingRect().contains(pos):return
        seconds=plot.getPlotItem().vb.mapSceneToView(pos).x()
        idx=min(range(len(records)),key=lambda i:abs(records[i].time_s-seconds))
        if self.history_slider.value()!=idx:self.history_slider.setValue(idx)

    def _set_analysis_mode(self, index):
        self.analysis_stack.setCurrentIndex(index)
        self.channel_pick.setEnabled(index==0)
        self._refresh_analysis()

    def _seed_example_sessions(self):
        # Filled history is a frontend EXAMPLE. No measured vehicle lap times.
        for n,strategy in enumerate(('Conservative','Balanced','Performance'),1):
            m=MotorDemo();m.strategy=strategy;m.running=True
            samples=[]
            while m.running and len(samples)<1000:
                samples.append(m.step(0.1))
            run={'name':f'DEMO PASS {n:02d} · {strategy}',
                 'strategy':strategy,'track':self.track_name,
                 'ambient_c':24.0,'margin_c':0.0,'records':samples,'example':True,'calibration':f'{strategy} · Demo Preset','revision':'EXAMPLE','rig_id':'SIM-RIG-01','session_id':'DEMO-SAMPLES'}
            self.run_archive.append(run)
            self.run_choice.addItem(run['name'],len(self.run_archive)-1)
        self._populate_sessions()
        self.run_choice.setCurrentIndex(2)

    def _make_diag(self):
        # Nested scroll ONLY for diagnostics ensures timing gauges never overlap.
        outside=QVBoxLayout(self.diag_tab)
        outside.setContentsMargins(4,4,4,4)
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setFrameShape(QFrame.Shape.NoFrame)
        surface=QWidget();scroll.setWidget(surface);outside.addWidget(scroll)
        lay=QVBoxLayout(surface);lay.setContentsMargins(12,10,12,16);lay.setSpacing(11)
        lay.addWidget(label('SYSTEM DIAGNOSTICS',size=19,bold=True))
        row=QHBoxLayout();self.diag_labels={}
        for key,title in [('mean','CALLBACK AVERAGE'),('p99','CALLBACK P99'),('max','CALLBACK MAXIMUM'),('interval','OBSERVED UPDATE INTERVAL')]:
            f,fl=panel();fl.addWidget(label(title,color=MUTED,size=10));v=label('—',color=CYAN,size=19,bold=True);fl.addWidget(v)
            row.addWidget(f,1);self.diag_labels[key]=v
        lay.addLayout(row)
        f,fl=panel();fl.addWidget(label('PYTHON GUI PROCESSING',style='section'))
        self.gui_budget=QProgressBar();self.gui_budget.setRange(0,1000);fl.addWidget(self.gui_budget)
        self.gui_budget_note=label('Callback duration relative to 100 ms update target; not total CPU usage.',color=MUTED,size=10)
        fl.addWidget(self.gui_budget_note)
        metrics=QHBoxLayout();self.diag_more={}
        for key,title in [('plot','Graph update avg'),('csv','CSV write avg'),('late','Updates delayed >150 ms'),('count','Samples recorded')]:
            cell=QVBoxLayout();cell.addWidget(label(title,color=MUTED,size=10));v=label('—',bold=True,color=BLUE)
            cell.addWidget(v);metrics.addLayout(cell,1);self.diag_more[key]=v
        fl.addLayout(metrics);lay.addWidget(f)
        f,fl=panel()
        t=QHBoxLayout();t.addWidget(label('CONTROLLER EXECUTION BUDGET',style='section'));t.addStretch()
        t.addWidget(label('SIMULATED MCU EXAMPLES',color=AMBER,bold=True,size=10))
        fl.addLayout(t)
        self.demo_mcu_box=QCheckBox('SHOW EXAMPLE GAUGES')
        self.demo_mcu_box.setToolTip('Demonstration data only; not measured by either STM32')
        fl.addWidget(self.demo_mcu_box)
        self.demo_note=label('These FOC and MPC times are illustrative placeholders, not measured MCU execution.',color=AMBER,size=10)
        self.demo_note.setWordWrap(True);fl.addWidget(self.demo_note)
        self.budget_rows=[]
        grid=QGridLayout();grid.setHorizontalSpacing(12);grid.setVerticalSpacing(10)
        for i,(name,period) in enumerate([('DRIVE FOC','50 µs'),('LOAD FOC','50 µs'),('MPC TASK','100 ms'),('LOAD SPEED PI','1 ms')]):
            card=QFrame();card.setObjectName('panel');inner=QVBoxLayout(card)
            inner.setContentsMargins(12,8,12,8)
            widget=BudgetBar(name,period);inner.addWidget(widget)
            card.setMinimumHeight(82)
            grid.addWidget(card,i//2,i%2);self.budget_rows.append(widget)
        fl.addLayout(grid)
        self.demo_mcu_box.toggled.connect(self._toggle_mcu_demo)
        self.demo_mcu_box.setChecked(True)  # Simulated values visibly identified, useful for pitch demo.
        lay.addWidget(f)
        f,fl=panel();fl.addWidget(label('SYSTEM STATUS',style='section'))
        self.conn_state=label('Simulation active · Controller communication not connected')
        self.conn_state.setWordWrap(True);fl.addWidget(self.conn_state)
        lay.addWidget(f)
        f,fl=panel();fl.addWidget(label('CAN COMMUNICATION & FAULT HEALTH',style='section'))
        fl.addWidget(label('DRIVE STM32   ● NOT CONNECTED      |      LOAD STM32   ● NOT CONNECTED',color=AMBER,bold=True))
        fl.addWidget(label('CAN messages: —   |   Signal age: —   |   Message loss: —   |   Fault flags: unavailable',color=MUTED,size=11))
        fl.addWidget(label('These are honest disconnected placeholders, not fabricated telemetry. Embedded MCU retains fault authority.',color=MUTED,size=10))
        lay.addWidget(f)
        lay.addStretch(1)

    def _make_settings(self):
        outer=QVBoxLayout(self.settings_tab);outer.setContentsMargins(4,4,4,4)
        settings_scroll=QScrollArea();settings_scroll.setWidgetResizable(True);settings_scroll.setFrameShape(QFrame.Shape.NoFrame)
        settings_surface=QWidget();settings_scroll.setWidget(settings_surface);outer.addWidget(settings_scroll)
        lay=QVBoxLayout(settings_surface)
        lay.setContentsMargins(18,16,18,16);lay.setSpacing(13)
        lay.addWidget(label('TEST SETUP & CALIBRATION MANAGEMENT',size=19,bold=True))
        f,fl=panel();fl.addWidget(label('OPERATING CONDITIONS',style='section'))
        form=QGridLayout();form.setVerticalSpacing(14);form.setHorizontalSpacing(22)
        form.addWidget(label('Ambient temperature'),0,0)
        self.ambient_spin=QDoubleSpinBox();self.ambient_spin.setRange(10.,40.)
        self.ambient_spin.setSuffix(' °C');self.ambient_spin.setDecimals(1)
        self.ambient_spin.setValue(24.);self.ambient_spin.valueChanged.connect(self._change_ambient)
        form.addWidget(self.ambient_spin,0,1)
        form.addWidget(label('Thermal control strategy'),1,0)
        self.strategy_settings=QComboBox();self.strategy_settings.addItems(['Balanced','Conservative','Performance'])
        self.strategy_settings.setCurrentText(self.active_strategy)
        self.strategy_settings.currentTextChanged.connect(self.strategy_pick.setCurrentText)
        self.strategy_pick.currentTextChanged.connect(self.strategy_settings.setCurrentText)
        form.addWidget(self.strategy_settings,1,1)
        form.addWidget(label('Additional thermal margin (demo)'),2,0)
        self.margin_spin=QDoubleSpinBox();self.margin_spin.setRange(0.,12.)
        self.margin_spin.setDecimals(1);self.margin_spin.setSingleStep(1.0);self.margin_spin.setSuffix(' °C')
        self.margin_spin.setValue(0.);self.margin_spin.setToolTip('Extra offset that reduces the simulated torque cap earlier. Does not tune the real MPC.')
        self.margin_spin.valueChanged.connect(self._change_margin)
        form.addWidget(self.margin_spin,2,1)
        form.addWidget(label('Test duration'),3,0)
        form.addWidget(label('60 s · repeatable profile',color=CYAN,bold=True),3,1)
        fl.addLayout(form);lay.addWidget(f)
        f,fl=panel();fl.addWidget(label('TEST CONTROLS',style='section'))
        row=QHBoxLayout()
        launch=QPushButton('START / RESUME TEST');launch.setObjectName('run');launch.clicked.connect(self._settings_start)
        reset=QPushButton('RESET RUN');reset.clicked.connect(lambda:self._reset())
        row.addWidget(launch);row.addWidget(reset);row.addStretch()
        fl.addLayout(row);lay.addWidget(f)
        cal,cl=panel()
        title=QHBoxLayout();title.addWidget(label('CALIBRATION MANAGER',style='section'));title.addStretch()
        title.addWidget(label('LOCAL JSON · VERSIONED',color=CYAN,size=10,bold=True))
        cl.addLayout(title)
        calform=QGridLayout();calform.setHorizontalSpacing(20);calform.setVerticalSpacing(8)
        self.cal_name_field=QLineEdit(self.cal_name);self.cal_name_field.setToolTip('Human-readable name saved with each calibration and run')
        self.cal_revision_field=QLineEdit(self.cal_revision)
        self.rig_id_field=QLineEdit(self.rig_id)
        self.cal_notes_field=QLineEdit(self.cal_notes)
        for r,(title,w) in enumerate([('Calibration name',self.cal_name_field),('Revision',self.cal_revision_field),('Rig identification',self.rig_id_field),('Notes',self.cal_notes_field)]):
            calform.addWidget(label(title),r,0);calform.addWidget(w,r,1)
        cl.addLayout(calform)
        calbtns=QHBoxLayout()
        for title,callback in [('SAVE CALIBRATION',self._save_calibration),('LOAD CALIBRATION',self._load_calibration),('APPLY METADATA',self._apply_cal_metadata)]:
            button=QPushButton(title);button.clicked.connect(callback);calbtns.addWidget(button)
        calbtns.addStretch();cl.addLayout(calbtns)
        cl.addWidget(label('Saved settings apply to the illustrative simulator only. No real MCU calibration commands are sent.',color=AMBER,size=10))
        lay.addWidget(cal)
        validation,vl=panel();vl.addWidget(label('VALIDATION WORKFLOW',style='section'))
        vl.addWidget(label('Configure → Run repeatable profile → Inspect permitted torque → Save report',color=CYAN,bold=True))
        vl.addWidget(label('Formal PASS/FAIL requires approved thermal limits and validated measurements. Until then, tests are NOT EVALUATED.',color=MUTED,size=10))
        lay.addWidget(validation)
        self._make_accessibility_panel(lay)
        lay.addWidget(label('SIMULATION MODE · All values and thresholds are examples, not validated motor limits.',color=AMBER,size=11))
        lay.addStretch(1)


    # --- Accessibility and inclusive operator interaction (presentation + future rig) ---
    @staticmethod
    def _scaled_css(css, scale):
        """Scale stylesheet typography and minimum control heights without touching graph data."""
        css = re.sub(r'(font-size\s*:\s*)(\d+(?:\.\d+)?)px',
                     lambda m: m.group(1) + str(max(10,round(float(m.group(2))*scale))) + 'px', css)
        css = re.sub(r'(min-height\s*:\s*)(\d+(?:\.\d+)?)px',
                     lambda m: m.group(1) + str(round(float(m.group(2))*scale)) + 'px', css)
        return css

    def _accessible_pen(self, colour, name, width):
        if not self.enhanced_traces:
            return pg.mkPen(colour, width=width)
        patterns={'Permitted':Qt.PenStyle.DashLine, 'Actual':Qt.PenStyle.DashLine,
                  'Iron':Qt.PenStyle.DashLine, 'Cap':Qt.PenStyle.DotLine,
                  'Magnet':Qt.PenStyle.DotLine, 'Restriction':Qt.PenStyle.DashLine}
        return pg.mkPen(colour, width=max(2.7,width+1.0),
                        style=patterns.get(name,Qt.PenStyle.SolidLine))

    def _make_accessibility_panel(self, lay):
        frame, body=panel()
        body.addWidget(label('ACCESSIBILITY · DISPLAY & AUDIO',style='section',color=CYAN))
        body.addWidget(label('Optional operator aids. MCU safety and fault handling remain independent of these alerts.',color=MUTED,size=10))
        body.addWidget(label('Keyboard: Ctrl+1…4 opens pages · Alt+R reads current telemetry · Tab/Shift+Tab moves focus.',color=MUTED,size=10))
        grid=QGridLayout();grid.setVerticalSpacing(12);grid.setHorizontalSpacing(20)
        self.access_scale=QComboBox()
        self.access_scale.addItems(['100% — Standard','125% — Larger','150% — Large'])
        self.access_scale.setCurrentIndex({100:0,125:1,150:2}.get(self.text_scale,0))
        self.access_scale.currentIndexChanged.connect(self._set_text_scale)
        grid.addWidget(label('Text scaling'),0,0);grid.addWidget(self.access_scale,0,1)
        self.access_contrast=QCheckBox('High-contrast theme')
        self.access_contrast.setChecked(self.high_contrast)
        self.access_contrast.toggled.connect(self._set_high_contrast)
        grid.addWidget(self.access_contrast,1,0)
        self.access_graphs=QCheckBox('Thicker traces and distinct line patterns')
        self.access_graphs.setChecked(self.enhanced_traces)
        self.access_graphs.toggled.connect(self._set_enhanced_traces)
        grid.addWidget(self.access_graphs,1,1)
        self.access_audio=QCheckBox('Audible thermal warnings and test completion')
        self.access_audio.setChecked(self.audio_alerts)
        self.access_audio.toggled.connect(self._set_audio_alerts)
        grid.addWidget(self.access_audio,2,0)
        self.access_speech=QCheckBox('Speak warnings and readouts (if speech engine available)')
        self.access_speech.setChecked(self.speech_alerts)
        self.access_speech.toggled.connect(self._set_speech_alerts)
        grid.addWidget(self.access_speech,2,1)
        body.addLayout(grid)
        buttons=QHBoxLayout()
        readout=QPushButton('READ CURRENT MOTOR STATUS  (ALT+R)')
        readout.clicked.connect(self._read_status)
        test=QPushButton('TEST AUDIO ALERT')
        test.clicked.connect(lambda:self._announce('This is an accessibility audio test',sound=True,force=True))
        buttons.addWidget(readout);buttons.addWidget(test);buttons.addStretch()
        body.addLayout(buttons)
        self.access_note=label('Audio is optional and does not trigger motor protection. Spoken readout needs a local speech engine.',color=MUTED,size=10)
        self.access_note.setWordWrap(True);body.addWidget(self.access_note)
        lay.addWidget(frame)

    def _setup_accessibility_shortcuts(self):
        self._shortcuts=[]
        for i in range(4):
            key=QShortcut(QKeySequence(f'Ctrl+{i+1}'),self)
            key.activated.connect(lambda index=i:self.tabs.setCurrentIndex(index))
            self._shortcuts.append(key)
        key=QShortcut(QKeySequence('Alt+R'),self)
        key.activated.connect(self._read_status)
        self._shortcuts.append(key)
        for tab, name in zip((self.dashboard_tab,self.history_tab,self.diag_tab,self.settings_tab),
                             ('Live motor telemetry','Session and lap analysis','System diagnostics','Test setup and accessibility')):
            tab.setAccessibleName(name)
        for widget,name in ((self.run_button,'Start, pause or resume simulated test'),
                            (self.reset_button,'Reset simulated test'),
                            (self.rec_button,'Start or stop CSV logging'),
                            (self.colour_pick,'Choose circuit colouring metric'),
                            (self.margin_spin,'Additional thermal margin in degrees Celsius; simulation only')):
            widget.setAccessibleName(name)

    def _apply_accessibility(self):
        factor=self.text_scale/100.0
        css=STYLE
        if self.high_contrast:
            # Use deeper panel separation and brighter labels with strong visible focus.
            css=css.replace(BG,'#050608').replace(PANEL,'#10141a').replace(PANEL2,'#171c24')
            css=css.replace(LINE,'#77869b').replace(MUTED,'#eef1f7')
            css+='''
QPushButton:focus,QComboBox:focus,QDoubleSpinBox:focus,QCheckBox:focus {border:2px solid #ffffff;}
QTabBar::tab:selected {background:#24496a;color:#ffffff;}
'''
        self.setStyleSheet(self._scaled_css(css,factor))
        # Explicit per-label styles override inherited Qt stylesheets; scale them too.
        for widget in self.findChildren(QLabel):
            if widget.property('access_base_style') is None:
                widget.setProperty('access_base_style', widget.styleSheet())
            baseline=widget.property('access_base_style') or ''
            if baseline:
                if self.high_contrast:
                    baseline=baseline.replace(MUTED,'#eef1f7')
                widget.setStyleSheet(self._scaled_css(baseline,factor))
        self.setMinimumSize(int(1120*min(factor,1.13)),700)
        # Give increased font sizes room; Live Monitor scrolls if necessary.
        for frame in (self.hero.itemAt(0).widget(),self.hero.itemAt(1).widget(),self.hero.itemAt(2).widget()):
            frame.setMaximumHeight(int(335*factor))
            frame.setMinimumHeight(int(300*factor))
        for group in self.plot_traces.values():
            for name,curve in group.items():
                colour={'Target':AMBER,'Actual':CYAN,'Requested':AMBER,'Permitted':GREEN,
                        'Cap':BLUE,'Winding':AMBER,'Iron':CYAN,'Magnet':RED}[name]
                curve.setPen(self._accessible_pen(colour,name,1.7))
        for group in self.stacked_lines.values():
            for name,curve in group.items():
                colour={'Target':AMBER,'Actual':CYAN,'Requested':AMBER,'Permitted':GREEN,
                        'Cap':BLUE,'Winding':AMBER,'Iron':CYAN,'Magnet':RED}[name]
                curve.setPen(self._accessible_pen(colour,name,1.9))
        self.stacked_ref_curve.setPen(pg.mkPen(PURPLE,width=3 if self.enhanced_traces else 2,style=Qt.PenStyle.DashLine))
        self._refresh_analysis()

    def _set_text_scale(self, index):
        self.text_scale=(100,125,150)[index]
        self.preferences.setValue('text_scale',self.text_scale)
        self._apply_accessibility()

    def _set_high_contrast(self, selected):
        self.high_contrast=bool(selected)
        self.preferences.setValue('high_contrast',self.high_contrast)
        self._apply_accessibility()

    def _set_enhanced_traces(self, selected):
        self.enhanced_traces=bool(selected)
        self.preferences.setValue('enhanced_traces',self.enhanced_traces)
        self._apply_accessibility()

    def _set_audio_alerts(self, selected):
        self.audio_alerts=bool(selected)
        self.preferences.setValue('audio_alerts',self.audio_alerts)

    def _set_speech_alerts(self, selected):
        self.speech_alerts=bool(selected)
        self.preferences.setValue('speech_alerts',self.speech_alerts)
        if selected:self._get_speech_engine()

    def _get_speech_engine(self):
        if self.speech_engine is None and QTextToSpeech is not None:
            try:
                engine=QTextToSpeech(self)
                if engine.availableEngines():
                    engine.setRate(-0.10)
                    self.speech_engine=engine
            except Exception:
                self.speech_engine=None
        return self.speech_engine

    def _announce(self, message, sound=False, force=False):
        if sound and (self.audio_alerts or force):
            QApplication.beep()
        if self.speech_alerts or force:
            engine=self._get_speech_engine()
            if engine:
                try:
                    engine.stop()  # don't queue outdated warnings
                    engine.say(message)
                    return
                except Exception:
                    pass
            if hasattr(self,'access_note'):
                self.access_note.setText('Speech unavailable on this PC. Install a compatible Windows speech engine; audible tones can still be used.')

    def _check_audio_threshold(self, sample):
        # Only announce when severity increases, not at each 100 ms update.
        pct=sample.restriction_pct
        band=2 if pct>=15. else 1 if pct>=5. else 0
        if band>self._last_alert_band:
            message=('High thermal torque restriction, fifteen percent or more' if band==2
                     else 'Moderate thermal torque restriction, five percent or more')
            self._announce(message,sound=True)
        self._last_alert_band=band

    def _read_status(self):
        if not self.records:
            self._announce('No test telemetry is currently available',sound=False,force=True)
            return
        s=self.records[-1]
        text=(f'Magnet {s.magnet_temp_c:.1f} degrees Celsius. '
              f'Winding {s.winding_temp_c:.1f} degrees. '
              f'Iron core {s.iron_temp_c:.1f} degrees. '
              f'Permitted torque {s.permitted_torque_nm:.2f} newton metres. '
              f'Thermal torque restriction {s.restriction_pct:.1f} percent.')
        self._announce(text,sound=False,force=True)

    def _refresh_calibration_header(self):
        if hasattr(self,'cal_header'):
            self.cal_header.setText(f'CALIBRATION · {self.cal_name}  |  REV {self.cal_revision}  |  {self.rig_id}')

    def _apply_cal_metadata(self):
        if self.records and (self.cal_name_field.text().strip()!=self.cal_name or
                             self.cal_revision_field.text().strip()!=self.cal_revision or
                             self.rig_id_field.text().strip()!=self.rig_id):
            QMessageBox.warning(self,'Finish run first',
                'Reset or finish the current run before changing calibration identity, to preserve test traceability.')
            return False
        name=self.cal_name_field.text().strip()
        revision=self.cal_revision_field.text().strip()
        rig=self.rig_id_field.text().strip()
        if not name or not revision or not rig:
            QMessageBox.warning(self,'Missing calibration information','Calibration name, revision and rig ID are required.')
            return False
        self.cal_name=name;self.cal_revision=revision;self.rig_id=rig
        self.cal_notes=self.cal_notes_field.text().strip()
        self._refresh_calibration_header()
        return True

    def _save_calibration(self):
        if not self._apply_cal_metadata():return
        path,_=QFileDialog.getSaveFileName(self,'Save demonstration calibration',f'calibration_rev_{self.cal_revision}.json','JSON (*.json)')
        if not path:return
        payload={'format':'TEAM5_OEM_CAL_V1','created_utc':datetime.utcnow().isoformat(timespec='seconds')+'Z',
                 'calibration_name':self.cal_name,'revision':self.cal_revision,'rig_id':self.rig_id,'notes':self.cal_notes,
                 'model':'SYNTHETIC DEMO ONLY','track':self.track_pick.currentText(),
                 'strategy':self.strategy_pick.currentText(),'reference_strategy':self.compare_pick.currentText(),
                 'ambient_c':self.ambient_spin.value(),'additional_margin_c':self.margin_spin.value(),
                 'limitations':'Not tested on STM32; simulated derating only; not an MCU calibration file.'}
        try:
            Path(path).write_text(json.dumps(payload,indent=2),encoding='utf-8')
        except OSError as e:QMessageBox.critical(self,'Save failed',str(e));return
        QMessageBox.information(self,'Calibration saved','Saved local JSON configuration. No MCU command was sent.')

    def _load_calibration(self):
        path,_=QFileDialog.getOpenFileName(self,'Load demonstration calibration','','JSON (*.json)')
        if not path:return
        try:
            doc=json.loads(Path(path).read_text(encoding='utf-8'))
            if doc.get('format')!='TEAM5_OEM_CAL_V1':raise ValueError('Unrecognised calibration file format')
            strategy=doc['strategy'];reference=doc.get('reference_strategy','None')
            if strategy not in ('Balanced','Conservative','Performance'):raise ValueError('Invalid strategy')
            ambient=float(doc['ambient_c']);margin=float(doc['additional_margin_c'])
            if not(10<=ambient<=40 and 0<=margin<=12):raise ValueError('Parameter outside supported demonstration range')
            track=doc['track'];
            if track not in CIRCUITS_BY_NAME:raise ValueError('Unknown track')
            if reference not in ('None','Balanced','Conservative','Performance'):raise ValueError('Unknown reference strategy')
        except (OSError,ValueError,KeyError,TypeError) as e:
            QMessageBox.warning(self,'Invalid calibration',str(e));return
        # Existing callbacks archive/reset the current run before changed test conditions.
        if self.records:self._reset()
        self.track_pick.setCurrentText(track)
        self.strategy_pick.setCurrentText(strategy)
        self.ambient_spin.setValue(ambient)
        self.margin_spin.setValue(margin)
        self.compare_pick.setCurrentText(reference)
        self.cal_name_field.setText(str(doc.get('calibration_name','Imported')))
        self.cal_revision_field.setText(str(doc.get('revision','01')))
        self.rig_id_field.setText(str(doc.get('rig_id','SIM-RIG-01')))
        self.cal_notes_field.setText(str(doc.get('notes','')))
        self._apply_cal_metadata()
        self._reset()
        QMessageBox.information(self,'Calibration loaded','Settings applied to simulated GUI. No commands sent to STM32.')

    def _update_validation(self):
        # Intentionally no fake pass/fail; criteria need to come from project requirements.
        if not hasattr(self,'validation_summary'):return
        idx=self.run_choice.currentData() if hasattr(self,'run_choice') else None
        calibration=self.run_archive[idx].get('calibration','Demo') if idx is not None else self.cal_name
        self.validation_summary.setText(f'VALIDATION · NOT EVALUATED  |  {calibration}  |  No validated pass/fail limits')

    def _open_lap_history(self):
        dlg=QDialog(self);dlg.setWindowTitle('PROFILE PASS / LAP HISTORY — SIMULATED')
        dlg.resize(1080,610);dlg.setStyleSheet(STYLE)
        lay=QVBoxLayout(dlg);lay.setSpacing(10)
        lay.addWidget(label('SESSION & LAP HISTORY',size=20,bold=True))
        note=label('Each row is ONE repeatable 60 s profile pass (not a real vehicle lap). Three 20 s segments are example splits.\nPhysical lap timing and cumulative thermal effects require future integration.',color=AMBER,size=11)
        note.setWordWrap(True);lay.addWidget(note)
        table=QTableWidget(0,10)
        table.setHorizontalHeaderLabels(['PASS','PROFILE TIME','S1','S2','S3','STRATEGY','MAX MAGNET','MAX LIMIT','TIME LIMITED','CAL REV'])
        table.verticalHeader().hide();table.setAlternatingRowColors(True)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        runs=list(self.run_archive)
        if self.records:
            runs.append({'records':self.records,'name':'CURRENT RUN','strategy':self.active_strategy,
                         'calibration':self.cal_name,'revision':self.cal_revision})
        table.setRowCount(len(runs))
        for row,run in enumerate(runs):
            records=run['records'];t=records[-1].time_s if records else 0
            metric=self._run_metrics(records)
            values=[run['name'].split(' · ')[0],f'{t:.1f}s',*['20.0s' if t>=20*(i+1)-0.01 else ('—' if t<20*i else f'{t-20*i:.1f}s') for i in range(3)],run['strategy'],metric[1],metric[2],metric[4],str(run.get('revision','—'))]
            for col,v in enumerate(values):table.setItem(row,col,QTableWidgetItem(str(v)))
        lay.addWidget(table,1)
        lay.addWidget(label('Select a completed pass in Session Analysis to inspect synchronised torque, speed and temperature traces.',color=MUTED,size=11))
        close=QPushButton('CLOSE');close.clicked.connect(dlg.accept);lay.addWidget(close)
        dlg.exec()

    def _export_report(self):
        records=self._selected_run()
        if not records:
            QMessageBox.information(self,'No data','Select a run with samples before exporting a report.');return
        idx=self.run_choice.currentData()
        meta=(self.run_archive[idx] if idx is not None else {'name':'CURRENT RUN','strategy':self.active_strategy,
                 'track':self.track_name,'calibration':self.cal_name,'revision':self.cal_revision,
                 'rig_id':self.rig_id,'ambient_c':self.model.ambient_c,'margin_c':self.model.demo_derating_margin_c})
        path,_=QFileDialog.getSaveFileName(self,'Export test summary','thermal_validation_report.html','HTML report (*.html)')
        if not path:return
        peak=max(r.magnet_temp_c for r in records)
        maxlimit=max(r.restriction_pct for r in records)
        total_limited=sum(r.restriction_pct>0.05 for r in records)*0.1
        mean=sum(r.permitted_torque_nm for r in records)/len(records)
        esc=lambda v:html.escape(str(v))
        pts=lambda key,low,high: ' '.join(f'{(i/(len(records)-1) if len(records)>1 else 0)*900:.1f},{180-((getattr(r,key)-low)/max(.001,high-low))*140:.1f}' for i,r in enumerate(records))
        max_temp=max(max(r.winding_temp_c,r.iron_temp_c,r.magnet_temp_c) for r in records)+5
        figure=f'''<svg viewBox="0 0 920 205" style="width:100%;background:#151925;border-radius:8px"><line x1="0" y1="184" x2="920" y2="184" stroke="#536071"/>
        <polyline points="{pts('winding_temp_c',20,max_temp)}" fill="none" stroke="#ffb93e" stroke-width="2"/>
        <polyline points="{pts('iron_temp_c',20,max_temp)}" fill="none" stroke="#4ad8ed" stroke-width="2"/>
        <polyline points="{pts('magnet_temp_c',20,max_temp)}" fill="none" stroke="#fb525e" stroke-width="2"/></svg>'''
        torque_plot=f'''<svg viewBox="0 0 920 205" style="width:100%;background:#151925;border-radius:8px"><line x1="0" y1="184" x2="920" y2="184" stroke="#536071"/>
        <polyline points="{pts('requested_torque_nm',0,8.5)}" fill="none" stroke="#ffb93e" stroke-width="2"/>
        <polyline points="{pts('permitted_torque_nm',0,8.5)}" fill="none" stroke="#35d578" stroke-width="2"/></svg>'''
        content=f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Team 5 simulated thermal report</title><style>
        body{{font-family:Segoe UI,Arial,sans-serif;max-width:1050px;margin:36px auto;color:#1c2632;padding:0 24px}}h1{{margin-bottom:0}}
        .sub{{color:#65717d}}.warning{{background:#fff1d8;border-left:4px solid #d49a36;padding:12px}}
        table{{border-collapse:collapse;width:100%;margin-top:16px}}td,th{{text-align:left;border-bottom:1px solid #ddd;padding:11px}}
        .stats{{display:flex;gap:12px;flex-wrap:wrap}}.stat{{flex:1;min-width:160px;background:#edf1f6;padding:18px;border-radius:8px}}
        .stat b{{display:block;font-size:25px}}</style></head><body>
        <h1>Thermal control — test summary</h1><p class="sub">Team 5 · {esc(meta.get('name'))} · generated {esc(datetime.now().isoformat(timespec='seconds'))}</p>
        <p class="warning"><strong>SIMULATED · NOT VALIDATED</strong> — This report contains illustrative simulator values, not physical test evidence.
        No formal thermal safety acceptance criteria have been established. Validation status: <strong>NOT EVALUATED</strong>.</p>
        <div class="stats"><div class="stat">Peak magnet temperature<b>{peak:.1f} °C</b></div>
        <div class="stat">Maximum torque restriction<b>{maxlimit:.1f}%</b></div>
        <div class="stat">Estimated time torque-limited<b>{total_limited:.1f} s</b></div>
        <div class="stat">Mean permitted torque<b>{mean:.2f} Nm</b></div></div>
        <h2>Temperature traces — illustrative</h2>{figure}<p>Winding (amber) · Iron core (cyan) · Rotor magnet (red)</p>
        <h2>Requested vs permitted torque — illustrative</h2>{torque_plot}<p>Requested torque (amber) · Permitted torque (green)</p>
        <h2>Run traceability</h2><table><tbody>
        <tr><th>Calibration</th><td>{esc(meta.get('calibration','Demo'))}</td></tr>
        <tr><th>Revision</th><td>{esc(meta.get('revision','—'))}</td></tr>
        <tr><th>Rig ID</th><td>{esc(meta.get('rig_id','SIM-RIG-01'))}</td></tr>
        <tr><th>Strategy</th><td>{esc(meta.get('strategy'))}</td></tr>
        <tr><th>Circuit (illustration)</th><td>{esc(meta.get('track'))}</td></tr>
        <tr><th>Ambient</th><td>{esc(meta.get('ambient_c'))} °C</td></tr>
        <tr><th>Extra thermal margin</th><td>{esc(meta.get('margin_c'))} °C</td></tr>
        <tr><th>Recorded profile duration</th><td>{records[-1].time_s:.1f} s</td></tr>
        <tr><th>Source</th><td>SIMULATED MOTOR DEMO</td></tr></tbody></table>
        <p class="sub">Synthetic demo parameters and temperature traces do not establish real motor safety or performance improvements.</p>
        </body></html>'''
        try:Path(path).write_text(content,encoding='utf-8')
        except OSError as e:QMessageBox.critical(self,'Export failed',str(e));return
        QMessageBox.information(self,'Report exported',f'Saved HTML report to:\n{path}')

    def _settings_start(self):
        if self.state != 'RUNNING':
            self._toggle_run()
            self.tabs.setCurrentWidget(self.dashboard_tab)

    def _change_margin(self, value):
        self._archive_current()
        self._reset(archive=False)
        self.model.demo_derating_margin_c=float(value)
        self.reference_cache.clear()
        self._update_reference_caption()

    def _toggle_mcu_demo(self, enabled):
        self.demo_note.setText(
            'SIMULATED FOC/MPC TIMINGS · Example execution values, not measured on STM32 hardware.'
            if enabled else
            'MCU timing unavailable · Toggle to preview explicitly simulated examples.'
        )
        for w in self.budget_rows:
            w.show_demo(enabled)

    def _reference_changed(self, *args):
        self._update_reference_caption(self.records[-1] if self.records else None)
        if hasattr(self,'analysis_plot'):
            self._refresh_analysis()

    def _reference_records(self, name):
        if not name or name=='None':return []
        cache_key=(name,self.model.ambient_c,self.model.demo_derating_margin_c)
        if cache_key not in self.reference_cache:
            ref=MotorDemo()
            ref.strategy=name
            ref.ambient_c=self.model.ambient_c
            ref.demo_derating_margin_c=self.model.demo_derating_margin_c
            ref.running=True
            out=[]
            for _ in range(650):
                s=ref.step(.1)
                if s is not None:out.append(s)
                if ref.finished:break
            self.reference_cache[cache_key]=out
        return self.reference_cache[cache_key]

    def _update_reference_caption(self, current=None):
        if not hasattr(self,'active_strategy_label'):return
        self.active_strategy_label.setText('ACTIVE STRATEGY · '+self.active_strategy.upper())
        name=self.compare_pick.currentText()
        self.reference_caption.setText('REFERENCE · '+(name.upper() if name!='None' else 'NONE'))
        if name=='None':
            self.reference_result.setText('Comparison is off')
            return
        if name==self.active_strategy:
            self.reference_result.setText('Same strategy selected · no expected difference')
            return
        if current is None:
            self.reference_result.setText('Comparison ready · run the test')
            return
        rows=self._reference_records(name)
        if not rows:
            self.reference_result.setText('Reference unavailable')
            return
        ref=min(rows,key=lambda r:abs(r.time_s-current.time_s))
        delta=current.permitted_torque_nm-ref.permitted_torque_nm
        self.reference_result.setText(f'Vs {name}: {delta:+.2f} Nm permitted at this point')

    @staticmethod
    def _run_metrics(records):
        if not records:return ('—','—','—','—','—')
        return (f'{records[-1].time_s:.1f} s',
                f'{max(x.magnet_temp_c for x in records):.1f} °C',
                f'{max(x.restriction_pct for x in records):.1f}%',
                f'{sum(x.permitted_torque_nm for x in records)/len(records):.2f} Nm',
                f'{sum(x.restriction_pct>.05 for x in records)*.1:.1f} s')

    def _populate_sessions(self):
        if not hasattr(self,'session_table'):return
        runs=[(f'{i+1:02d}'+('*' if run.get('example') else ''),run['strategy'],run['records'])
              for i,run in enumerate(self.run_archive)]
        if self.records:runs.append(('LIVE',self.active_strategy,self.records))
        self.session_table.blockSignals(True)
        self.session_table.setRowCount(len(runs))
        for i,(name,strategy,records) in enumerate(runs):
            metrics=self._run_metrics(records)
            values=[name,strategy,metrics[1],metrics[2],metrics[3],metrics[4]]
            for j,value in enumerate(values):
                item=QTableWidgetItem(value)
                if j==0:item.setForeground(pg.mkColor(CYAN if name=='LIVE' else BLUE))
                self.session_table.setItem(i,j,item)
        self.session_table.blockSignals(False)
        if self.session_table.rowCount():
            idx=self.run_choice.currentData()
            row=len(self.run_archive) if idx is None and self.records else (idx if idx is not None else 0)
            if row<self.session_table.rowCount():self.session_table.selectRow(row)

    def _session_row_clicked(self,row,col):
        if row < len(self.run_archive):
            self.run_choice.setCurrentIndex(row+1)
        else:
            self.run_choice.setCurrentIndex(0)

    def _inspect_mouse(self, plot, event):
        if not self.inspect_enabled or not self.inspect_snapshot:
            return
        if not event:
            return
        pos=event[0]  # pg.SignalProxy supplies (QPointF,) as a tuple
        if not plot.getPlotItem().sceneBoundingRect().contains(pos):
            return
        plot_time=plot.getPlotItem().vb.mapSceneToView(pos).x()
        idx=min(range(len(self.inspect_snapshot)),
                key=lambda j: abs(self.inspect_snapshot[j].time_s-plot_time))
        if idx != self.inspect_slider.value():
            self.inspect_slider.setValue(idx)

    def _track_static(self):
        self.track_plot.clear()
        n=len(self.x)-1
        self.track_plot.plot(self.x,self.y,pen=pg.mkPen('#343a4d',width=12))
        self.segment_items=[]
        for i in range(3):
            a=round(i*n/3);b=min(n+1,round((i+1)*n/3)+1)
            it=self.track_plot.plot(self.x[a:b],self.y[a:b],pen=pg.mkPen(GREY,width=7))
            self.segment_items.append(it)
            j=round((i+.5)*n/3)
            item=pg.TextItem(f'S{i+1}',color='white',anchor=(.5,.5))
            item.setPos(float(self.x[j]),float(self.y[j]));self.track_plot.addItem(item)
        self.marker=pg.ScatterPlotItem(size=15,brush=pg.mkBrush('white'),pen=pg.mkPen('#151626',width=2))
        self.track_plot.addItem(self.marker)
        self.track_plot.getViewBox().autoRange(padding=.17)
        self._paint_sectors();self._move_marker()

    def _paint_sectors(self):
        if not hasattr(self,'segment_items'):return
        mode=self.colour_pick.currentText()
        vals=[]
        for i,it in enumerate(self.segment_items):
            if mode=='Simulated torque demand':
                v=lerp(PROFILE['position_pct'],PROFILE['torque_pct'],(i+.5)*100./3.)
                low,high=35.,70.;unit='% demand'
            elif mode=='Magnet temperature':
                v=self.sector_temp[i];low,high=40.,55.;unit='°C'
            else:
                v=self.sector_restrict[i];low,high=5.,15.;unit='% limited'
            colour = GREY if v is None else GREEN if v<low else AMBER if v<high else RED
            it.setPen(pg.mkPen(colour,width=7))
            severity=('NOT VISITED' if v is None else
                      'LOW' if v < low else 'MODERATE' if v < high else 'HIGH')
            vals.append(f'S{i+1} {severity}: {v:.1f}{unit}' if v is not None else f'S{i+1} NOT VISITED')
        self.sector_readout.setText('   |   '.join(vals))

    def _move_marker(self):
        if not hasattr(self,'marker'):return
        p=self.records[-1].progress_pct if self.records else 0.
        if self.state=='RUNNING' and self.records:
            p=min(100.,p+(time.perf_counter()-self.last_sample_at)*100/PROFILE['duration_s'])
        j=round((len(self.x)-1)*p/100.)
        j=min(len(self.x)-1,max(0,j))
        self.marker.setData([float(self.x[j])],[float(self.y[j])])

    def _change_track(self,name):
        if not name:return
        self._archive_current()
        self._reset(archive=False)
        self.track_name=name;self.x,self.y=path_for(name)
        self._track_static()

    def _change_strategy(self,name):
        self._archive_current()
        self._reset(archive=False)
        self.model.strategy=name
        self.active_strategy=name
        self._update_reference_caption()

    def _change_ambient(self,v):
        self._archive_current();self._reset(archive=False)
        self.model.ambient_c=float(v)
        self.environment.setText(f'CONDITIONS · AMBIENT {v:.0f}°C · SIMULATED')
        self.reference_cache.clear()
        self._update_reference_caption()

    def _archive_current(self):
        if not self.records:return
        self.run_counter += 1
        self.run_archive.append({'name':f'PASS {self.run_counter:02d}  ·  {self.active_strategy}  ·  {self.track_name}',
                                 'strategy':self.active_strategy,'track':self.track_name,
                                 'ambient_c':self.model.ambient_c,'margin_c':self.model.demo_derating_margin_c,
                                 'records':list(self.records),
                                 'calibration':self.cal_name,'revision':self.cal_revision,
                                 'rig_id':self.rig_id,'session_id':self.session_id,
                                 'created_at':datetime.now().isoformat(timespec='seconds')})
        self.run_choice.addItem(self.run_archive[-1]['name'],len(self.run_archive)-1)
        self._populate_sessions()

    def _toggle_run(self):
        if self.state=='RUNNING':
            self.state='PAUSED';self.model.running=False
        else:
            if self.state=='COMPLETE':
                self._reset()
            self.state='RUNNING';self.model.running=True
            self.last_sample_at=time.perf_counter()
        self._update_controls()

    def _reset(self,archive=True):
        if archive:self._archive_current()
        self.model.reset();self.records.clear()
        self.sector_temp=[None]*3;self.sector_restrict=[None]*3;self.sector_demand=[None]*3
        self._last_alert_band=0
        self.state='IDLE';self.last_sample_at=time.perf_counter()
        self.callback_t.clear();self.graph_t.clear();self.csv_t.clear();self.interval_t.clear()
        self.inspect_snapshot=[]
        self.inspect_box.blockSignals(True);self.inspect_box.setChecked(False);self.inspect_box.blockSignals(False)
        self.inspect_enabled=False
        self.inspect_slider.setEnabled(False)
        self.inspect_hint.setVisible(True)
        for cursor in self.inspect_cursors.values():cursor.setVisible(False)
        self._update_controls();self._render_current(None)
        self._refresh_traces();self._paint_sectors();self._update_history();self._update_diag();self._populate_sessions();self._update_validation()

    def _update_controls(self):
        words={'IDLE':'START TEST','RUNNING':'PAUSE TEST','PAUSED':'RESUME TEST','COMPLETE':'RESTART TEST'}
        self.run_button.setText(words[self.state])
        self.run_button.setObjectName('danger' if self.state=='RUNNING' else 'run')
        self.run_button.style().unpolish(self.run_button);self.run_button.style().polish(self.run_button)
        self.head_status.setText('● SIMULATION  |  '+self.state)
        self.dashboard_state.setText(self.state+' · SIMULATED')

    def _tick(self):
        started=time.perf_counter()
        if self.state!='RUNNING':return
        interval=started-self.last_sample_at;self.last_sample_at=started
        sample=self.model.step(interval)
        if not sample:return
        self.records.append(sample)
        k=min(2,int(sample.progress_pct/100*3))
        for arr,v in [(self.sector_temp,sample.magnet_temp_c),
                      (self.sector_restrict,sample.restriction_pct),
                      (self.sector_demand,sample.torque_demand_pct)]:
            arr[k]=v if arr[k] is None else max(arr[k],v)
        self._render_current(sample)
        self._check_audio_threshold(sample)
        graph_started=time.perf_counter()
        self._refresh_traces()
        self.graph_t.append((time.perf_counter()-graph_started)*1000.)
        self._paint_sectors()
        if self.csv_writer:
            t=time.perf_counter()
            self.csv_writer.writerow(self._csv_row(sample))
            self.csv_handle.flush()
            self.csv_t.append((time.perf_counter()-t)*1000.)
        self.interval_t.append(interval*1000.)
        self.callback_t.append((time.perf_counter()-started)*1000.)
        if len(self.records)%5==0:
            self._update_history();self._update_diag()
            self._populate_sessions()
        if self.model.finished:
            self._announce('Profile test complete', sound=True)
            self.state='COMPLETE';self._update_controls();self._update_history();self._update_diag();self._populate_sessions()

    def _render_current(self,s):
        if s is None:
            self.big_speed.setText('— RPM')
            self._update_reference_caption()
            for v in self.perf_values.values():v.setText('—')
            for v in self.thermal_labels.values():v.setText('— °C')
            self.limiting_state.setText('AWAITING TEST')
            self.run_time.setText('PROFILE LAP  00:00.0');self.sector_label.setText('SECTOR 1 / 3')
            self.progress_label.setText('TEST PROGRESS 0%')
            self.split_status.setText('S1 —  ·  S2 —  ·  S3 —')
            self.torque_bar.setValue(0);self.restriction_bar.setValue(0)
            self.cap_value.setText('— Nm');self.headroom.setText('—')
            self.restriction_value.setText('—')
            return
        self.big_speed.setText(f'{s.speed_rpm:,.0f} RPM')
        self._update_reference_caption(s)
        for k,v in {'target':f'{s.target_speed_rpm:,.0f} RPM','request':f'{s.requested_torque_nm:.2f} Nm',
                    'permitted':f'{s.permitted_torque_nm:.2f} Nm','restriction':f'{s.restriction_pct:.1f}%',
                    'boost':f'+{s.boost_pct:.1f}%'}.items():self.perf_values[k].setText(v)
        for k,v in {'magnet':s.magnet_temp_c,'winding':s.winding_temp_c,'iron':s.iron_temp_c}.items():
            self.thermal_labels[k].setText(f'{v:.1f} °C')
        self.limiting_state.setText('⚠ TORQUE LIMITING ACTIVE' if s.restriction_pct>.05 else '✓ NO TORQUE RESTRICTION')
        self.limiting_state.setStyleSheet(f'color:{RED if s.restriction_pct>.05 else GREEN};font-weight:800;font-size:{max(12,round(12*self.text_scale/100))}px;')
        self.run_time.setText(f'PROFILE LAP  {int(s.time_s//60):02d}:{s.time_s%60:04.1f}')
        self.sector_label.setText(f'SECTOR {min(3,int(s.progress_pct//(100/3))+1)} / 3')
        self.progress_label.setText(f'TEST PROGRESS {s.progress_pct:.0f}%')
        self.split_status.setText('  ·  '.join(f'S{i+1} '+('20.0s' if s.time_s >= (i+1)*20 else f'{max(0,s.time_s-i*20):.1f}s' if s.time_s > i*20 else '—') for i in range(3)))
        self.torque_bar.setValue(round(max(0,min(1000,s.available_torque_nm/DEMO_PEAK_TORQUE_NM*1000))))
        self.torque_bar.setFormat(f'CAP {s.available_torque_nm:.2f} / {DEMO_PEAK_TORQUE_NM:.0f} Nm (DEMO)')
        self.cap_value.setText(f'{s.available_torque_nm:.2f} Nm CAP')
        self.headroom.setText(f'Unused available torque: {max(0,s.available_torque_nm-s.requested_torque_nm):.2f} Nm')
        self.restriction_bar.setValue(round(max(0,min(1000,s.restriction_pct*10))))
        self.restriction_bar.setFormat(f'{s.restriction_pct:.1f}% LIMITED')
        self.restriction_value.setText(f'{s.requested_torque_nm-s.permitted_torque_nm:.2f} Nm curtailed')
        if self.mon and self.mon.isVisible():self.mon.update_values(s)

    def _refresh_traces(self):
        self._xmaster.setXRange(0,PROFILE['duration_s'],padding=0)
        records=self.inspect_snapshot if self.inspect_enabled and self.inspect_snapshot else self.records
        if not records:
            for curves in self.plot_traces.values():
                for c in curves.values():c.setData([],[])
            return
        t=np.fromiter((s.time_s for s in records),float,count=len(records))
        def arr(k,scale=1.):return np.fromiter((getattr(s,k)/scale for s in records),float,count=len(records))
        datasets={'speed':{'Target':arr('target_speed_rpm',1000),'Actual':arr('speed_rpm',1000)},
                  'torque':{'Requested':arr('requested_torque_nm'),'Permitted':arr('permitted_torque_nm'),'Cap':arr('available_torque_nm')},
                  'thermal':{'Winding':arr('winding_temp_c'),'Iron':arr('iron_temp_c'),'Magnet':arr('magnet_temp_c')},
                  'restriction':{'Demand':arr('torque_demand_pct'),'Restriction':arr('restriction_pct')}}
        for k,curves in self.plot_traces.items():
            for name,curve in curves.items():curve.setData(t,datasets[k][name])

    def _inspect_toggle(self,checked):
        self.inspect_enabled=checked
        self.inspect_snapshot=list(self.records) if checked else []
        self.inspect_slider.setEnabled(checked and bool(self.inspect_snapshot))
        self.inspect_slider.setRange(0,max(0,len(self.inspect_snapshot)-1))
        self.inspect_slider.setValue(max(0,len(self.inspect_snapshot)-1))
        self._refresh_traces()
        for cursor in self.inspect_cursors.values():cursor.setVisible(checked and bool(self.inspect_snapshot))
        self.inspect_hint.setVisible(not checked)
        if not checked:self.inspect_text.setText('LIVE')

    def _inspect_at(self,index):
        if not self.inspect_enabled or not self.inspect_snapshot:return
        s=self.inspect_snapshot[min(index,len(self.inspect_snapshot)-1)]
        self.inspect_text.setText(f'{s.time_s:.2f}s  |  magnet {s.magnet_temp_c:.1f}°C  |  torque {s.permitted_torque_nm:.2f} Nm')
        for cursor in self.inspect_cursors.values():cursor.setPos(s.time_s)

    def _selected_run(self):
        idx=self.run_choice.currentData()
        return self.records if idx is None else self.run_archive[idx]['records']

    def _refresh_analysis(self,*args):
        if not hasattr(self,'analysis_plot'):return
        records=self._selected_run()
        self.analysis_plot.clear()
        if hasattr(self,'reference_status'):
            selected=(self.active_strategy if self.run_choice.currentData() is None else self.run_archive[self.run_choice.currentData()]['strategy'])
            reference=self.compare_pick.currentText()
            self.reference_status.setText(('REFERENCE OFF' if reference=='None' else f'{selected} vs {reference}  ·  purple = reference permitted torque'))
        if not records:return
        t=np.array([s.time_s for s in records],dtype=float)
        def a(k,scale=1):return np.array([getattr(s,k)/scale for s in records])
        category=self.channel_pick.currentIndex()
        if category==1:
            series=[('Winding','winding_temp_c',AMBER,1),('Iron core','iron_temp_c',CYAN,1),('Magnet','magnet_temp_c',RED,1)]
            self.analysis_plot.setLabel('left','Temperature','°C')
        elif category==0:
            series=[('Requested','requested_torque_nm',AMBER,1),('Permitted','permitted_torque_nm',GREEN,1),('Cap','available_torque_nm',BLUE,1)]
            self.analysis_plot.setLabel('left','Torque','Nm')
        elif category==2:
            series=[('Target','target_speed_rpm',AMBER,1000),('Actual','speed_rpm',CYAN,1000)]
            self.analysis_plot.setLabel('left','Speed','krpm')
        else:
            series=[('Torque restriction','restriction_pct',RED,1)]
            self.analysis_plot.setLabel('left','Restriction','%')
        for name,field,col,scale in series:
            self.analysis_plot.plot(t,a(field,scale),pen=self._accessible_pen(col,name,2),name=name)
        ref = self._reference_records(self.compare_pick.currentText())
        if ref and category in (0,3) and self.compare_pick.currentText() != (self.active_strategy if self.run_choice.currentData() is None else self.run_archive[self.run_choice.currentData()]['strategy']):
            # Reference is an independent synthetic run, not recorded hardware telemetry.
            if self.run_choice.currentData() is None:ref=[r for r in ref if r.time_s <= records[-1].time_s]
            tr = np.array([s.time_s for s in ref],dtype=float)
            if category == 0: field,scale='permitted_torque_nm',1
            else: field,scale='restriction_pct',1
            self.analysis_plot.plot(tr,np.array([getattr(s,field)/scale for s in ref]),
                                    pen=pg.mkPen(PURPLE,width=3 if self.enhanced_traces else 2,style=Qt.PenStyle.DashLine),
                                    name=('Reference permitted torque: ' if category==0 else 'Reference restriction: ')+self.compare_pick.currentText())
        # Reuse exactly the same sample history in the F1-style stacked view.
        
        stacks = {
            'speed': {
                'Target': a('target_speed_rpm', 1000),
                'Actual': a('speed_rpm', 1000)
            },
            'torque': {
                'Requested': a('requested_torque_nm'),
                'Permitted': a('permitted_torque_nm'),
                'Cap': a('available_torque_nm')
            },
            'thermal': {
                'Winding': a('winding_temp_c'),
                'Iron': a('iron_temp_c'),
                'Magnet': a('magnet_temp_c')
            }
        }

        for key,fields in stacks.items():
            for name,curve in self.stacked_lines[key].items():
                curve.setData(t,fields[name])
            self.stacked_plots[key].setXRange(0,PROFILE['duration_s'],padding=0)
        selected_strategy=(self.active_strategy if self.run_choice.currentData() is None
                           else self.run_archive[self.run_choice.currentData()]['strategy'])
        if ref and self.compare_pick.currentText()!=selected_strategy:
            ref_visible=([r for r in ref if r.time_s<=records[-1].time_s] if self.run_choice.currentData() is None else ref)
            self.stacked_ref_curve.setData([r.time_s for r in ref_visible],[r.permitted_torque_nm for r in ref_visible])
        else:
            self.stacked_ref_curve.setData([],[])
        self.analysis_plot.setXRange(0,PROFILE['duration_s'],padding=0)
        old_index=self.history_slider.value()
        old_max=self.history_slider.maximum()
        self.history_slider.blockSignals(True)
        self.history_slider.setRange(0,len(records)-1)
        self.history_slider.setValue(len(records)-1 if old_index >= old_max else min(old_index,len(records)-1))
        self.history_slider.blockSignals(False)
        self._inspect_history(self.history_slider.value())

    def _inspect_history(self,index):
        if not hasattr(self,'history_point'):return
        records=self._selected_run()
        if not records:self.history_point.setText('No samples');return
        s=records[min(index,len(records)-1)]
        self.history_point.setText(f'{s.time_s:.1f}s  |  {s.magnet_temp_c:.1f}°C  |  {s.permitted_torque_nm:.2f} Nm')
        # One global marker follows the chosen historical sample.
        if hasattr(self,'history_vline'):
            try:self.analysis_plot.removeItem(self.history_vline)
            except Exception:pass
        self.history_vline=pg.InfiniteLine(pos=s.time_s,angle=90,movable=False,pen=pg.mkPen('#8c99ba',width=1))
        self.analysis_plot.addItem(self.history_vline)
        if not hasattr(self,'stacked_cursor'):
            self.stacked_cursor={}
            for key,plot in self.stacked_plots.items():
                line=pg.InfiniteLine(pos=s.time_s,angle=90,movable=False,pen=pg.mkPen('#899bb7',width=1))
                plot.addItem(line);self.stacked_cursor[key]=line
        for line in self.stacked_cursor.values():line.setPos(s.time_s)

    def _update_history(self):
        if not hasattr(self,'selected_run_summary'):return
        records=self._selected_run()
        if not records:
            self.selected_run_summary.setText('NO SAMPLES FOR SELECTED PASS')
            for i in range(3):
                for j in range(4):self.sector_table.setItem(i,j,QTableWidgetItem('—' if j else f'S{i+1}'))
            self._refresh_analysis();return
        last=records[-1]
        sel=self.run_choice.currentData()
        current_name=('LIVE PROFILE PASS' if sel is None else self.run_archive[sel]['name'])
        meta=(self.run_archive[sel] if sel is not None else {'calibration':self.cal_name,'revision':self.cal_revision})
        self.selected_run_summary.setText(f'{current_name}  |  {last.time_s:.1f}s  |  Peak magnet {max(x.magnet_temp_c for x in records):.1f}°C  |  Max restriction {max(x.restriction_pct for x in records):.1f}%')
        self.validation_summary.setText(f"CALIBRATION · {meta.get('calibration','Demo')}  /  Rev {meta.get('revision','—')}    •    VALIDATION · NOT EVALUATED (synthetic data)")
        for i in range(3):
            subset=[s for s in records if min(2,int(s.progress_pct/100*3))==i]
            data=[f'S{i+1}',
                  f'{max(s.magnet_temp_c for s in subset):.1f}' if subset else '—',
                  f'{max(s.restriction_pct for s in subset):.1f}' if subset else '—',
                  f'{max(s.torque_demand_pct for s in subset):.1f}' if subset else '—']
            for j,v in enumerate(data):self.sector_table.setItem(i,j,QTableWidgetItem(v))
        # Preserve scrollbar/scrub position during live updates when user is viewing history.
        if self.tabs.currentWidget()==self.history_tab:
            self._refresh_analysis()

    def _update_diag(self):
        if not self.callback_t:return
        vals=sorted(self.callback_t)
        def avg(data):return statistics.mean(data) if data else 0.
        self.diag_labels['mean'].setText(f'{avg(vals):.2f} ms')
        self.diag_labels['p99'].setText(f'{vals[min(len(vals)-1,int((len(vals)-1)*.99))]:.2f} ms')
        self.diag_labels['max'].setText(f'{max(vals):.2f} ms')
        self.diag_labels['interval'].setText(f'{avg(self.interval_t):.1f} ms')
        pct=avg(vals)/100*100
        self.gui_budget.setValue(max(0,min(1000,round(pct*10))))
        self.gui_budget.setFormat(f'Average callback: {pct:.1f}% of scheduled period')
        self.diag_more['plot'].setText(f'{avg(self.graph_t):.2f} ms')
        self.diag_more['csv'].setText(f'{avg(self.csv_t):.2f} ms' if self.csv_t else 'Not recording')
        self.diag_more['late'].setText(str(sum(x>150 for x in self.interval_t)))
        self.diag_more['count'].setText(str(len(self.records)))
        self.conn_state.setText(f'SIMULATION · State: {self.state} · CSV: {"ON" if self.csv_handle else "OFF"} · Hardware PWM and faults unavailable')

    def _csv_toggle(self):
        if self.csv_handle:
            self.csv_handle.close();self.csv_handle=None;self.csv_writer=None
            self.rec_button.setText('START CSV')
        else:
            logs=Path(__file__).resolve().parent/'logs';logs.mkdir(exist_ok=True)
            name=logs/f'thermal_sim_{datetime.now():%Y%m%d_%H%M%S}.csv'
            self.csv_handle=open(name,'w',newline='',encoding='utf-8')
            self.csv_writer=csv.writer(self.csv_handle);self.csv_writer.writerow(self._columns())
            self.rec_button.setText('STOP CSV')

    @staticmethod
    def _columns():
        return ('strategy','circuit_display','ambient_c','demo_margin_c','calibration','revision','rig_id','data_source','time_s','progress_pct','target_speed_rpm','speed_rpm','winding_temp_c','iron_temp_c','magnet_temp_c',
                'torque_demand_pct','requested_torque_nm','permitted_torque_nm','available_torque_nm','restriction_pct','boost_pct')

    def _csv_row(self, sample, run=None):
        meta=run or {'strategy':self.active_strategy,'track':self.track_name,
                      'ambient_c':self.model.ambient_c,'margin_c':self.model.demo_derating_margin_c,
                      'calibration':self.cal_name,'revision':self.cal_revision,'rig_id':self.rig_id}
        return [meta['strategy'],meta['track'],meta['ambient_c'],meta['margin_c'],
                meta.get('calibration','Demo'),meta.get('revision','—'),meta.get('rig_id','SIM-RIG-01'),
                'SIMULATED'] + [getattr(sample,k) for k in self._columns()[8:]]

    def _compare_strategies(self):
        """Offline illustration: identical torque demand, different example thermal caps."""
        rows=[]
        for strategy in ('Conservative','Balanced','Performance'):
            model=MotorDemo()
            model.strategy=strategy
            model.ambient_c=self.model.ambient_c
            model.demo_derating_margin_c=self.model.demo_derating_margin_c
            model.running=True
            results=[]
            while model.running and len(results)<1000:
                sample=model.step(0.1)
                if sample is not None:
                    results.append(sample)
            if results:
                rows.append((strategy,
                             f'{sum(r.permitted_torque_nm for r in results)/len(results):.2f} Nm',
                             f'{max(r.restriction_pct for r in results):.1f}%',
                             f'{sum(r.restriction_pct > 0.05 for r in results)*0.1:.1f} s',
                             f'{max(r.magnet_temp_c for r in results):.1f} °C'))
        dialog=QDialog(self)
        dialog.setWindowTitle('Thermal Control Strategy Comparison — Simulated')
        dialog.resize(900,380)
        dialog.setStyleSheet(STYLE)
        layout=QVBoxLayout(dialog)
        layout.addWidget(label('STRATEGY COMPARISON',color=CYAN,size=20,bold=True))
        text=label('All three strategies follow the SAME synthetic demand. Only an illustrative torque cap differs. These are NOT validated MPC, lap-time or motor performance predictions.',color=MUTED)
        text.setWordWrap(True)
        layout.addWidget(text)
        table=QTableWidget(len(rows),5)
        table.setHorizontalHeaderLabels(['Strategy','Mean permitted torque','Peak restriction','Time restricted','Peak magnet temp'])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for i,row in enumerate(rows):
            for j,value in enumerate(row):
                table.setItem(i,j,QTableWidgetItem(value))
        layout.addWidget(table)
        note=label('For the actual project, meaningful strategy gains must be validated on the motor rig under identical conditions.',color=AMBER,size=11)
        note.setWordWrap(True)
        layout.addWidget(note)
        close=QPushButton('CLOSE');close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec()

    def _export_csv(self):
        records=self._selected_run()
        if not records:return
        path,_=QFileDialog.getSaveFileName(self,'Export synthetic run','thermal_run.csv','CSV (*.csv)')
        if not path:return
        with open(path,'w',newline='',encoding='utf-8') as f:
            writer=csv.writer(f);writer.writerow(self._columns())
            run_idx=self.run_choice.currentData()
            run_meta=self.run_archive[run_idx] if run_idx is not None else None
            for s in records:writer.writerow(self._csv_row(s,run_meta))

    def _open_monitor(self):
        if self.mon is None:self.mon=ThermalMonitor(self)
        self.mon.update_values(self.records[-1] if self.records else None)
        self.mon.show();self.mon.raise_();self.mon.activateWindow()

    def closeEvent(self,event):
        if self.csv_handle:self.csv_handle.close()
        super().closeEvent(event)


def main():
    pg.setConfigOptions(antialias=True)
    app=QApplication(sys.argv)
    app.setFont(QFont('Segoe UI',10))
    w=Workstation();w.show()
    sys.exit(app.exec())

if __name__=='__main__':main()
