"""AKKO 3098N local link monitor. Standard-library only."""
import csv
import ctypes
import json
import os
from pathlib import Path
import queue
import threading
import time
import sys
import subprocess
import uuid
from datetime import datetime
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk, messagebox
from .devices import inventory
from .raw_input import Receiver
from .metrics import Metrics
from .telemetry import Telemetry, RF_IDLE_SECONDS
from .detection import Detector, AUTO_FIELDS, MODIFIERS
from .identity import source_for, source_label
from .bluetooth_monitor import BluetoothMonitor

from .paths import DATA, PROJECT
from .startup import Registration, MODES
from .markers import MarkerStore
from .scroll_page import ScrollPage, FlowFrame
from .live_resize import LiveResize
from .peripherals import LogitechBatteries, akko_row, tooltip
from .power_panel import BatteryView, PowerPanel
from . import __version__, appearance, identity

BASE = DATA
TARGET = '320F:506B'

class App:
    def __init__(self, root, duration=0, record=False):
        self.root = root
        root.title(f'AKKO Link Monitor · v{__version__}')
        root.geometry('1180x900'); root.minsize(720, 420)
        self.closing = False
        self.metrics = {}
        self.receiver = Receiver()
        self.started = time.perf_counter()
        self.next_inventory_scan=self.started+60
        self.history = []
        self.present = None
        self.removals = self.arrivals = 0
        self.scan_queue = queue.Queue()
        self.scan_busy = False
        self.logfiles = []
        self.writers = None
        self.test = None
        self.test_result = '尚未测试'
        self.capture = True
        self.last_sample = self.started
        self.previous = {}
        self.folder = None
        self.telemetry=Telemetry()
        self.bluetooth=BluetoothMonitor(self.telemetry.events)
        self.bt_status=None;self.bt_observed=None;self.bt_error=None
        self.bt_battery=None;self.bt_battery_error=None
        self.active_source='';self.last_sources={}
        self.battery_preview_source=''
        self.last_rf_activity=None;self.rf_probes_active=False
        self.battery=None; self.battery_error=None; self.usb=None
        self.last_power_query_manual=False
        self.logitech=LogitechBatteries(BASE/'logitech-last.json')
        self.power_panel=None
        self.manual_pending=None
        self.report_folder=None; self.report_status={}; self.report_logged_update=0
        self.extra_files=[]; self.extra_writers={}
        self.detector=Detector(self.on_auto_event)
        try:self.settings=json.loads((BASE/'settings.json').read_text(encoding='utf8'))
        except (OSError,ValueError):self.settings={}
        if not isinstance(self.settings,dict):self.settings={}
        try:
            configured=float(self.settings.get('hold_seconds',2))
            if .5<=configured<=30:self.detector.hold_seconds=configured
        except (ValueError,TypeError):pass
        try:
            value=float(self.settings.get('modifier_seconds',5))
            if 1<=value<=120:self.detector.modifier_seconds=value
        except (ValueError,TypeError):pass
        self.initial_probes_enabled=self.settings.get('power_queries_enabled',True) is not False
        # Wait for an attributed input before querying 2.4G. A receiver plugged
        # in while the keyboard uses BT1 must not produce false RF incidents.
        self.detector.probes_enabled=False
        self.telemetry.set_battery_enabled(False)
        self.last_queue_dropped=0
        self.last_anomaly_update=0
        self.last_recovery_refresh=0
        self.auto_rows_logged=0
        self.last_auto_render=0
        self.auto_tree_values={}
        self.tray=None;self.tray_events=queue.Queue()
        self.registration=Registration()
        self.markers=MarkerStore(BASE);self.mark_feedback=None;self.last_marker_text='尚未手动标记'
        self.manual_outage=None;self.hold_preview=False
        self.settings.setdefault('launch_mode','ManualWindowStartupTray')
        mode=self.settings.get('window_theme')
        self.window_theme=mode if isinstance(mode,str) and mode in appearance.MODES else 'system'
        self.palette=appearance.palette_for(self.window_theme)
        self.build()
        self.live_resize=LiveResize(self.page)
        try: self.receiver.start()
        except Exception as exc:
            self.live_resize.close()
            messagebox.showerror('输入监控启动失败', str(exc)); self.closing=True;root.destroy(); return
        self.telemetry.start()
        self.bluetooth.start()
        self.note(f'监控 v{__version__}：输入诊断仅针对 AKKO。罗技优联单独读取键鼠电量，不记录其输入。')
        self.scan()
        root.protocol('WM_DELETE_WINDOW', self.hide_window)
        root.bind('<Unmap>',self.on_unmap)
        root.after(50, self.pump)
        root.after(1000, self.sample)
        if record: root.after(500, self.toggle_log)
        if duration: root.after(int(duration * 1000), self.close)

    def build(self):
        self.style=style=ttk.Style(self.root);style.theme_use('clam')
        appearance.apply_styles(style,self.palette)
        self.table_font=tkfont.Font(root=self.root,family='Microsoft YaHei UI',size=10)
        self.table_heading_font=tkfont.Font(root=self.root,family='Microsoft YaHei UI',size=10,weight='bold')
        style.configure('Treeview',font=self.table_font,
                        rowheight=max(26,self.table_font.metrics('linespace')+10))
        style.configure('Treeview.Heading',font=self.table_heading_font,padding=(6,6))
        style.configure('TLabel',font=('Microsoft YaHei UI', 10))
        style.configure('Title.TLabel', font=('Microsoft YaHei UI', 21, 'bold'))
        style.configure('Metric.TLabel', font=('Microsoft YaHei UI', 14, 'bold'))
        style.configure('TButton',font=self.table_font,padding=(9,5))
        style.configure('TLabelframe.Label',font=('Microsoft YaHei UI',10,'bold'))
        self.theme_window(self.root)
        self.page=ScrollPage(self.root);self.page.pack(fill='both',expand=True)
        frame=self.page.content
        self.wrap_label(frame,text='AKKO Link Monitor',style='Title.TLabel').pack(fill='x')
        self.wrap_label(frame,text='AKKO 3098N · BT1 / 2.4G / 有线 USB · 仅异常保存键名，不保存完整输入内容').pack(fill='x',pady=(4,12))
        self.power_view=BatteryView(frame,compact=True,dark=self.palette is appearance.DARK)
        self.power_view.pack(fill='x',pady=(0,12))
        overview=ttk.LabelFrame(frame,text='AKKO 连接与电量',padding=12);overview.pack(fill='x',pady=(0,10))
        self.status = tk.StringVar(value='正在查询接收器…')
        self.wrap_label(overview,textvariable=self.status,style='Metric.TLabel').pack(fill='x')
        self.bt_label=tk.StringVar(value='BT1：正在读取 Windows 蓝牙连接状态…')
        self.wrap_label(overview,textvariable=self.bt_label).pack(fill='x',pady=3)
        self.summary = tk.StringVar(value='等待来自 AKKO 的输入')
        self.wrap_label(overview,textvariable=self.summary).pack(fill='x',pady=3)
        self.auto_label=tk.StringVar(value='自动判定：等待采集（普通停顿不算掉线）')
        self.wrap_label(overview,textvariable=self.auto_label,style='Diagnostic.TLabel').pack(fill='x',pady=3)
        self.battery_label=tk.StringVar(value='电量：正在读取设备上报值…（充电状态及无线侧新鲜度待验证）')
        self.wrap_label(overview,textvariable=self.battery_label,style='Battery.TLabel').pack(fill='x',pady=3)
        self.usb_label=tk.StringVar(value='USB 声明轮询：未主动读取；可按需读取 USB 参数，日常仅被动记录输入。')
        self.wrap_label(overview,textvariable=self.usb_label).pack(fill='x',pady=3)
        records=ttk.LabelFrame(frame,text='记录与标记',padding=10);records.pack(fill='x',pady=(0,10))
        actions=FlowFrame(records);actions.pack(fill='x')
        self.log_button=actions.add(ttk.Button(actions,text='开始保存日志',command=self.toggle_log))
        self.pause_button=actions.add(ttk.Button(actions,text='暂停输入统计',command=self.toggle_capture))
        actions.add(ttk.Button(actions,text='标记刚才卡顿',command=lambda:self.mark_incident('window_button')))
        actions.add(ttk.Button(actions,text='打开日志目录',command=self.open_logs))
        diagnostics=ttk.LabelFrame(frame,text='设备与诊断',padding=10);diagnostics.pack(fill='x',pady=(0,10))
        report_actions=FlowFrame(diagnostics);report_actions.pack(fill='x')
        report_actions.add(ttk.Button(report_actions,text='刷新设备',command=self.scan))
        report_actions.add(ttk.Button(report_actions,text='选择 BT1…',command=self.choose_bluetooth))
        report_actions.add(ttk.Button(report_actions,text='刷新 AKKO 电量',command=self.refresh_battery_once))
        report_actions.add(ttk.Button(report_actions,text='刷新罗技电量',command=self.logitech.refresh))
        report_actions.add(ttk.Button(report_actions,text='读取 USB 参数（按需）',command=self.telemetry.refresh_usb_once))
        self.report_button=report_actions.add(ttk.Button(report_actions,text='启用 USB 报告计时（需 UAC）',command=self.start_reports))
        self.report_label=tk.StringVar(value='实际报告：未启用。只采集 USB 传输头，不采集按键内容，不安装驱动。')
        self.wrap_label(diagnostics,textvariable=self.report_label).pack(fill='x',pady=(2,0))
        tabs=ttk.Notebook(frame);tabs.pack(fill='x',pady=(0,5))
        keytab=ttk.Frame(tabs,padding=8);timingtab=ttk.Frame(tabs,padding=8);autotab=ttk.Frame(tabs,padding=8)
        tabs.add(autotab,text='自动异常时间线');tabs.add(keytab,text='按键统计');tabs.add(timingtab,text='报告 / 事件间隔')
        auto_options=FlowFrame(autotab);auto_options.pack(fill='x',pady=(0,5))
        hold_group=auto_options.add(ttk.Frame(auto_options))
        ttk.Label(hold_group,text='重复阈值（秒）：').pack(side='left')
        self.hold_threshold=tk.StringVar(value=str(self.detector.hold_seconds))
        threshold=ttk.Spinbox(hold_group,from_=0.5,to=30,increment=.5,textvariable=self.hold_threshold,width=5,command=self.update_threshold)
        threshold.pack(side='left');threshold.bind('<Return>',self.update_threshold);threshold.bind('<FocusOut>',self.update_threshold)
        modifier_group=auto_options.add(ttk.Frame(auto_options))
        ttk.Label(modifier_group,text='修饰键未松开（秒）：').pack(side='left')
        self.modifier_threshold=tk.StringVar(value=str(self.detector.modifier_seconds))
        modifier=ttk.Spinbox(modifier_group,from_=1,to=120,increment=1,textvariable=self.modifier_threshold,width=5,command=self.update_modifier_threshold)
        modifier.pack(side='left');modifier.bind('<Return>',self.update_modifier_threshold);modifier.bind('<FocusOut>',self.update_modifier_threshold)
        self.probes_enabled=tk.BooleanVar(value=self.initial_probes_enabled)
        ttk.Checkbutton(autotab,text='2.4G 主动电量查询 / 失联判定',variable=self.probes_enabled,command=self.toggle_probes).pack(anchor='w',pady=(0,6))
        self.auto_tree=self.make_table(autotab,('kind','key','start','duration','state'),4)
        for name,label,width in [('kind','自动事件',250),('key','异常键名',135),('start','观察开始 / 首次按下',190),('duration','已观察时长',110),('state','状态',260)]:
            self.auto_tree.heading(name,text=label);self.auto_tree.column(name,width=width)
        self.wrap_label(autotab,text='默认：重复 ≥10 次且按住 ≥2 秒；Alt / Ctrl / Shift / Win 未松开 ≥5 秒即记录（无需重复，主动长按也会触发）。蓝牙状态约每秒观察，正常停顿不判掉线。').pack(fill='x',pady=4)
        self.tree = self.make_table(keytab,('iface','down','up','repeat','held','orphan','idle'),5)
        for name, label, width in [('iface','键盘接口',230),('down','按下次数',100),('up','松开次数',100),('repeat','自动重复',100),('held','当前按住',100),('orphan','无配对松开',110),('idle','距上次输入',130)]:
            self.tree.heading(name, text=label); self.tree.column(name, width=width)
        self.wrap_label(keytab,text='各接口分别统计，不能直接相加为物理按键数；自动重复、长按、无配对松开不能单独证明掉线。').pack(fill='x',pady=5)
        self.wrap_label(timingtab,text='真实 USB 输入报告：UCX 成功的 Interrupt-IN 完成时间；EP82 为键盘 / 媒体键 / 私有回复等共享端点。').pack(fill='x')
        self.report_tree=self.make_table(timingtab,('ep','n','last','p50','p95','errors'),2)
        for name,label in [('ep','USB 端点'),('n','成功报告数'),('last','上次间隔 ms'),('p50','P50 ms'),('p95','P95 ms'),('errors','传输错误数')]:
            self.report_tree.heading(name,text=label);self.report_tree.column(name,width=150)
        self.wrap_label(timingtab,text='Raw Input 键盘事件：应用收到的按下 / 松开 / 重复事件，和上面的 USB 报告分别统计。').pack(fill='x')
        self.timing_tree=self.make_table(timingtab,('iface','n','last','p50','p95'),2)
        for name,label in [('iface','键盘接口'),('n','事件数'),('last','上次间隔 ms'),('p50','P50 ms'),('p95','P95 ms')]:
            self.timing_tree.heading(name,text=label);self.timing_tree.column(name,width=170)
        self.wrap_label(frame,text='间隔包含正常停顿及系统调度，不能换算成真实无线丢包率；USB 名义 1000 Hz 不代表每秒有 1000 个有效报告。').pack(fill='x',pady=3)
        for tree in (self.auto_tree,self.tree,self.report_tree,self.timing_tree):
            for column in tree['columns']:
                title=tree.heading(column,'text')
                minimum=self.table_heading_font.measure(title)+18
                if tree.column(column,'width')<minimum:
                    tree.column(column,width=minimum)
        self.canvas = tk.Canvas(frame, height=max(75,self.table_font.metrics('linespace')+54),
                                background=self.palette.surface, highlightthickness=0)
        self.canvas.bind('<Configure>',lambda event:self.draw_chart())
        self.canvas.pack(fill='x', pady=(6, 8))
        testframe=FlowFrame(frame);testframe.pack(fill='x')
        testframe.add(ttk.Button(testframe,text='开始 30 秒节拍测试',command=self.start_test))
        self.test_label = tk.StringVar(value='每个提示音后，轻点并松开同一个键；测试从 3 秒倒计时后开始。')
        self.wrap_label(frame,textvariable=self.test_label).pack(fill='x')
        self.wrap_label(frame,text='节拍测试仅比较人工操作与已收到事件；偏差包含操作误差和系统调度，不能视为射频丢包率。').pack(fill='x',pady=6)
        self.log_label = tk.StringVar(value='日志：未保存。点击“开始保存日志”后，每秒写入 CSV；关闭程序立即停止。')
        self.wrap_label(frame,textvariable=self.log_label).pack(fill='x',pady=5)
        self.events = tk.Text(frame,width=1,height=8,wrap='word',relief='flat',font=('Microsoft YaHei UI',10),state='disabled')
        self.theme_log()
        self.events.pack(fill='both', expand=True, pady=(5, 0))
        self.page.install_wheel_bindings()

    def theme_window(self, window):
        window.configure(background=self.palette.page)
        def on_map(event):
            if event.widget is window:
                appearance.title_bar(window,self.palette)
        window.bind('<Map>',on_map,add='+')

    def theme_log(self):
        p=self.palette
        self.events.configure(background=p.surface,foreground=p.ink,insertbackground=p.ink,
                              selectbackground=p.selection,selectforeground='white',
                              inactiveselectbackground=p.selection)

    def refresh_theme(self):
        # Keep one consistent palette until a drag has finished.
        if self.live_resize.layout:return
        palette=appearance.palette_for(self.window_theme)
        if palette is self.palette:return
        self.palette=palette
        appearance.apply_styles(self.style,palette)
        self.page.viewport.configure(background=palette.page)
        self.live_resize.canvas.configure(background=palette.page)
        self.power_view.set_palette(palette)
        self.theme_log()
        self.canvas.configure(background=palette.surface)
        self.draw_chart()
        for window in [self.root,*self.root.winfo_children()]:
            if window is self.root or (isinstance(window,tk.Toplevel) and
                                      str(window.transient())==str(self.root)):
                window.configure(background=palette.page)
                appearance.title_bar(window,palette)

    @staticmethod
    def wrap_label(parent,**options):
        label=ttk.Label(parent,anchor='w',justify='left',wraplength=400,**options)
        def wrap(event):
            width=max(1,event.width-4)
            if width!=int(label.cget('wraplength')):
                label.configure(wraplength=width)
        label.bind('<Configure>',wrap,add='+')
        return label

    @staticmethod
    def make_table(parent,columns,height):
        frame=ttk.Frame(parent);frame.pack(fill='x',pady=4)
        frame.columnconfigure(0,weight=1);frame.rowconfigure(0,weight=1)
        tree=ttk.Treeview(frame,columns=columns,show='headings',height=height)
        for column in columns:tree.column(column,stretch=False,minwidth=80)
        vertical=ttk.Scrollbar(frame,orient='vertical',command=tree.yview)
        horizontal=ttk.Scrollbar(frame,orient='horizontal',command=tree.xview)
        tree.configure(yscrollcommand=vertical.set,xscrollcommand=horizontal.set)
        tree.grid(row=0,column=0,sticky='nsew')
        vertical.grid(row=0,column=1,sticky='ns')
        horizontal.grid(row=1,column=0,sticky='ew')
        return tree

    def note(self, text, kind='info'):
        if kind=='incident':
            held=sorted({source_label(p)+':'+s.name for (p,*_),s in self.detector.keys.items() if s.name.endswith((' Alt',' Ctrl',' Shift',' Win'))})
            text+='；最近输入来源 '+(self.active_source or '未知')+'；当前未松开的修饰键 '+(', '.join(held) or '无')
        stamp = datetime.now().astimezone().isoformat(timespec='milliseconds')
        self.events.configure(state='normal')
        self.events.insert('end', stamp[11:23] + '  ' + text + '\n')
        if int(self.events.index('end-1c').split('.')[0]) > 300: self.events.delete('1.0','2.0')
        self.events.see('end'); self.events.configure(state='disabled')
        if self.writers:
            self.writers[1].writerow([stamp, kind, text])
            self.logfiles[1].flush()

    def hide_window(self):
        if self.tray:self.root.withdraw()
        else:self.close()  # Never hide an unreachable window if tray failed.

    def show_window(self):
        if self.power_panel:self.power_panel.hide()
        self.refresh_theme()
        self.root.deiconify();self.root.lift();self.root.focus_force()

    def on_unmap(self,event):
        if event.widget is self.root and self.tray and self.root.state()=='iconic':self.root.withdraw()

    def choose_bluetooth(self):
        try:candidates=identity.discover()
        except Exception as exc:messagebox.showerror('设备识别失败',str(exc));return
        if not candidates:
            messagebox.showinfo('尚未找到 BT1','请先在 Windows 中配对 AKKO 3098 BT-1，再重新选择。');return
        dialog=tk.Toplevel(self.root);dialog.title('选择 AKKO BT1');dialog.transient(self.root)
        self.theme_window(dialog)
        ttk.Label(dialog,text='仅选择你自己的 AKKO 3098 BT-1：',padding=12).pack()
        choice=tk.StringVar(value=candidates[0]['address'])
        for c in candidates:
            ttk.Radiobutton(dialog,text=c['name']+' · '+c['address'],variable=choice,value=c['address']).pack(anchor='w',padx=12)
        def select():
            self.bluetooth.stop()
            self.detector.end_source_keys('BT1',time.perf_counter(),'bluetooth_binding_changed')
            for p,m in self.metrics.items():
                if source_label(p)=='BT1':m.reset_pressed()
            identity.bind(next(c for c in candidates if c['address']==choice.get()))
            self.receiver.names.clear();self.bt_status=None;self.bt_observed=None;self.bt_error=None
            self.bt_battery=None;self.bt_battery_error=None
            self.detector.bluetooth_connected=None
            self.bluetooth=BluetoothMonitor(self.telemetry.events);self.bluetooth.start();self.telemetry.refresh()
            self.note('已更新本机 BT1 绑定；仅监控所选设备。','device_binding');dialog.destroy()
        ttk.Button(dialog,text='使用此设备',command=select).pack(pady=12)

    def attach_tray(self,tray):
        self.tray=tray;self.refresh_menu();self.refresh_tray()

    def mark_incident(self,source,when=None,monotonic=None):
        now=time.perf_counter() if monotonic is None else monotonic
        context={'trigger':source,'last_input_source':self.active_source,
          'held_modifiers':{mode:sorted({state.name for (path,*_),state in self.detector.keys.items()
                            if source_label(path)==mode and state.name in MODIFIERS}) for mode in ('BT1','2.4G','有线 USB')},
          'usb_present':self.present,'bluetooth_connected':self.current_bt_status(),
          'session_id':self.folder.name if self.writers and self.folder else None,
          'continuous_log_enabled':bool(self.writers),'clicked_monotonic':now}
        try:
            row=self.markers.append(context,when)
        except OSError as exc:
            self.last_marker_text='标记保存失败：'+str(exc)
            self.mark_feedback=('!',0xd97813,self.last_marker_text,float('inf'))
            self.refresh_menu();self.refresh_tray();return False
        self.last_marker_text='已记录卡顿 '+row['event_time'][11:19]
        self.mark_feedback=('✓',0x008baf,self.last_marker_text,time.perf_counter()+2)
        # Primary mark is durable even if the continuous session mirror fails.
        try:self.note('用户标记：感到输入卡顿 / 漏键；标记编号 '+row['marker_id'],'incident')
        except OSError as exc:self.last_marker_text+='（会话日志同步失败）'
        self.refresh_menu();self.refresh_tray();return True

    def refresh_menu(self):
        if not self.tray:return
        state=self.registration.read();mode=self.settings.get('launch_mode','ManualWindowStartupTray')
        self.tray.set_menu([
          (109,'外设电量（单击图标）',False,True,[]),
          (101,'刷新 AKKO 电量',False,not self.manual_pending,[]),
          (111,'正在读取罗技电量…' if self.logitech.busy else '刷新罗技电量',False,not self.logitech.busy,[]),
          (100,'显示监控窗口',False,True,[]),
          None,
          (108,'标记一次卡顿（双击图标）',False,True,[]),
          (107,('结束' if self.manual_outage else '开始')+'长断联标记（长按 1 秒松开）',bool(self.manual_outage),True,[]),
          (102,'最近标记：'+('无（双击托盘记录）' if self.last_marker_text=='尚未手动标记' else self.last_marker_text),False,False,[]),
          None,(103,'打开日志目录',False,True,[]),
          (104,'打开本地数据目录',False,True,[]),
          None,
          (106,'停止 USB 报告计时' if self.report_folder else '启用 USB 报告计时（需 UAC）',False,True,[]),
          None,
          (110,state.label,state.registered,True,[]),
          (0,'监控窗口主题',False,True,[(140+i,label,key==self.window_theme,True,[])
              for i,(key,label) in enumerate(appearance.MODES.items())]),
          (0,'启动时隐藏窗口',False,True,[(120+i,label,key==mode,True,[]) for i,(key,label) in enumerate(MODES.items())]),
          None,(130,'退出',False,True,[])])

    def battery_display_source(self):
        source=self.battery_preview_source or self.active_source
        # After a restart, BT1 may be asleep. Present its labelled cache
        # without attributing input, changing a sample or enabling RF probes.
        if (not source and self.bt_battery and not self.battery and not self.battery_error
                and self.manual_pending!='battery'):
            return 'BT1'
        return source

    def battery_rows(self,sample=None):
        source=self.battery_display_source()
        return [akko_row(source,sample or self.battery_sample(source),bool(self.battery_preview_source),
                         self.current_bt_status()),
                *self.logitech.rows()]

    def show_batteries(self,x,y):
        if self.power_panel is None:
            self.power_panel=PowerPanel(self.root,self.refresh_battery_once,self.logitech.refresh,self.show_window)
        self.logitech.refresh(min_age=30)
        self.power_panel.show(x,y,self.battery_rows(),self.logitech.busy,bool(self.manual_pending))

    def refresh_tray(self):
        sample=self.battery_sample(self.battery_display_source())
        rows=self.battery_rows(sample)
        self.power_view.show(rows)
        if self.power_panel:
            self.power_panel.update(rows,self.logitech.busy,bool(self.manual_pending))
        if not self.tray:return
        value,status=sample[:2]
        stale=value=='' and sample[2]!=''
        # Presentation only: keep the source's last number visible without
        # turning it into a fresh sample or causing another hardware query.
        if stale:value=sample[2]
        text=str(value) if value!='' else '?'
        fg=0x9ba5b3 if value=='' or stale else 0xf07369 if int(value)<30 else 0xf1cb57 if int(value)<60 else 0x7ad6a0
        tip=tooltip(rows,self.format_elapsed(sample[3]) if sample[3]!='' else '',
                    self.battery_error if status=='manual_query_failed' else None)
        background=0x273142
        if self.manual_outage:
            text='断';background=0x8b3ac6;fg=0xffffff
            elapsed=max(0,time.perf_counter()-self.manual_outage['started_monotonic'])
            tip=f'正在标记长时间断联：{elapsed:.0f} 秒\n再次长按约 1 秒后松开以结束；并非真实射频时长\n'+tip
        if self.hold_preview:
            text='…';background=0x8b3ac6;fg=0xffffff
            tip=('松开以结束长断联标记' if self.manual_outage else '松开以开始长断联标记')+'\n'+tip
        if self.mark_feedback and not self.hold_preview:
            symbol,bg,message,until=self.mark_feedback
            if time.perf_counter()<until:text=symbol;background=bg;fg=0xffffff;tip=message+'\n'+tip
            else:self.mark_feedback=None
        self.tray.update(text,tip[:127],background,fg)

    def pump_tray(self):
        while True:
            try:event=self.tray_events.get_nowait()
            except queue.Empty:break
            if event[0]=='tray_mark':self.mark_incident('tray_double_click',event[1],event[2])
            elif event[0]=='tray_hold_ready':self.hold_preview=True;self.refresh_tray()
            elif event[0]=='tray_hold_cancelled':self.hold_preview=False;self.refresh_tray()
            elif event[0]=='tray_hold':
                self.hold_preview=False
                self.toggle_manual_outage({'pressed_at':datetime.fromtimestamp(event[1]).astimezone().isoformat(timespec='milliseconds'),
                    'released_at':datetime.fromtimestamp(event[3]).astimezone().isoformat(timespec='milliseconds'),
                    'pressed_monotonic':event[2],'released_monotonic':event[4],'hold_seconds':round(event[5],3)},event[3])
            elif event[0]=='tray_menu_refresh':
                self.refresh_menu()
                if len(event)>1:event[1].set()
            elif event[0]=='tray_batteries':
                try:self.show_batteries(*event[1:])
                except tk.TclError as exc:
                    self.note('电量面板打开失败：'+str(exc),'tray_error')
                    self.show_window()
            elif event[0]=='tray_error':self.note('托盘错误：'+event[1],'tray_error')
            elif event[0]=='tray':
                try:self.tray_command(event[1])
                except Exception as exc:
                    self.last_marker_text='操作失败：'+str(exc)
                    self.mark_feedback=('!',0xd97813,self.last_marker_text,time.perf_counter()+5)
                    try:self.note(self.last_marker_text,'tray_command_error')
                    except OSError:pass
                    self.refresh_tray()

    def tray_command(self,command):
        if command==100:self.show_window()
        elif command==101:self.refresh_battery_once()
        elif command==103:self.open_logs()
        elif command==104:self.open_folder(BASE)
        elif command==106:self.start_reports();self.refresh_menu()
        elif command==107:self.toggle_manual_outage()
        elif command==108:self.mark_incident('tray_menu')
        elif command==109:self.show_batteries(*self.root.winfo_pointerxy())
        elif command==111:self.logitech.refresh()
        elif command==110:self.registration.set_registered(not self.registration.read().registered);self.refresh_menu()
        elif 120<=command<=122:
            self.settings['launch_mode']=list(MODES)[command-120];self.save_settings();self.refresh_menu()
        elif 140<=command<=142:
            self.window_theme=list(appearance.MODES)[command-140]
            self.settings['window_theme']=self.window_theme
            self.refresh_theme();self.save_settings();self.refresh_menu()
        elif command==130:self.close()

    def refresh_battery_once(self):
        now=time.perf_counter();last=self.last_sources.get(self.active_source)
        recent=last is not None and now-last<3
        if self.active_source=='BT1' or (self.current_bt_status() is True and not recent):
            self.manual_pending='bt_battery'
            self.battery_preview_source='BT1' if self.active_source!='BT1' else ''
            self.telemetry.refresh()
            self.note('手动刷新 BT1：只读取 Windows 电量缓存，不主动查询接收器。','manual_battery_query')
        else:
            self.manual_pending='battery'
            self.battery_preview_source='2.4G' if self.active_source=='有线 USB' else ''
            self.telemetry.refresh_power_once()
            self.battery_label.set('正在手动查询一次接收器电量（可能唤醒键盘）；不会恢复闲置轮询。')
            self.note('手动查询一次 2.4G 接收器电量，绕过闲置及自动查询开关；不延长活动窗口，失败不自动重试。','manual_battery_query')

    def toggle_manual_outage(self,operation=None,when=None,closing=False):
        operation=operation or {'pressed_at':datetime.now().astimezone().isoformat(timespec='milliseconds'),
                                'hold_seconds':None,'pressed_monotonic':time.perf_counter()}
        now=time.perf_counter();current=self.manual_outage
        context={'trigger':'tray_long_press' if operation['hold_seconds'] is not None else 'tray_menu',
                 'category':'manual_prolonged_disconnect','phase':'observation_ended' if closing else 'ended' if current else 'started',
                 'outage_id':current['outage_id'] if current else uuid.uuid4().hex,
                 'started_at':current['started_at'] if current else operation['pressed_at'],
                 'started_monotonic':current['started_monotonic'] if current else operation['pressed_monotonic'],
                 'ended_at':datetime.fromtimestamp(time.time() if when is None else when).astimezone().isoformat(timespec='milliseconds') if current else None,
                 'duration_seconds':round(max(0,now-current['started_monotonic']),3) if current else 0,
                 'operation':operation,'last_input_source':self.active_source,
                 'bluetooth_connected':self.current_bt_status(),'usb_present':self.present,
                 'session_id':self.folder.name if self.writers and self.folder else None,
                 'held_modifiers':{mode:sorted({state.name for (path,*_),state in self.detector.keys.items()
                           if source_label(path)==mode and state.name in MODIFIERS}) for mode in ('BT1','2.4G','有线 USB')},
                 'active_automatic_event_ids':[r['event_id'] for r in self.detector.snapshots(now,True)],
                 'duration_basis':'user_marked_interval_not_verified_physical_disconnect',
                 'reason':'monitor_exit_end_not_confirmed' if closing else 'user_marked_end' if current else 'user_marked_start'}
        try:row=self.markers.append(context,when)
        except OSError as exc:
            self.last_marker_text='长断联标记保存失败：'+str(exc)
            self.mark_feedback=('!',0xd97813,self.last_marker_text,float('inf'));self.refresh_tray();return False
        self.manual_outage=None if current else context
        self.last_marker_text=('长断联观察结束（未确认恢复）' if closing else f"已结束断联标记，{context['duration_seconds']:.1f} 秒" if current else '已开始长断联标记')
        self.mark_feedback=('✓',0x008baf,self.last_marker_text,now+2)
        try:self.note(self.last_marker_text+'；编号 '+context['outage_id']+'；标记 '+row['marker_id'],'manual_prolonged_disconnect')
        except OSError:pass
        self.refresh_menu();self.refresh_tray();return True

    def scan(self):
        if self.scan_busy or self.closing: return
        self.scan_busy = True
        def worker():
            try: self.scan_queue.put((inventory(), None))
            except Exception as exc: self.scan_queue.put((None, str(exc)))
        threading.Thread(target=worker, daemon=True).start()

    def pump(self):
        if self.closing: return
        self.logitech.poll()
        for _ in range(3000):
            try: event = self.receiver.events.get_nowait()
            except queue.Empty: break
            if event[0] == 'key' and self.capture:
                _, now, path, scan, flags, vkey = event
                source=source_label(path)
                identity=(path,scan,flags&6,vkey if scan==0 else 0)
                changed=(identity in self.detector.keys) if flags&1 else (identity not in self.detector.keys)
                if source=='2.4G' and changed:
                    self.last_rf_activity=now
                    self.telemetry.note_rf_input(now)
                if not flags&1 and identity not in self.detector.keys:self.select_source(source,now)
                self.last_sources[source]=now
                self.metrics.setdefault(path, Metrics()).key(now, scan, flags)
                needs_probe=self.detector.key(now,path,scan,flags,vkey)
                if needs_probe and time.perf_counter()-self.last_recovery_refresh>=3:
                    self.last_recovery_refresh=time.perf_counter();self.telemetry.refresh()
            elif event[0] == 'device':
                _, _, path, kind = event
                if kind == 'removal':
                    self.detector.end_source_keys(source_label(path),time.perf_counter(),'input_interface_removed_release_not_observed')
                    for p,m in self.metrics.items():
                        if source_label(p)==source_label(path):m.reset_pressed()
                self.note(f'AKKO 键盘接口{ "接入" if kind == "arrival" else "移除" }：{self.interface(path)}', 'interface_'+kind)
                self.scan()
            elif event[0] == 'error': self.note('采集错误：' + event[1], 'error')
        if self.receiver.dropped!=self.last_queue_dropped:
            self.detector.capture_gap(time.perf_counter(),self.receiver.dropped)
            self.last_queue_dropped=self.receiver.dropped
            for m in self.metrics.values():m.reset_pressed()
        self.update_probe_policy(time.perf_counter())
        if self.receiver.events.empty():self.detector.tick(time.perf_counter())
        while True:
            try:kind,data,error=self.telemetry.events.get_nowait()
            except queue.Empty:break
            if kind=='bluetooth':
                self.bt_observed=time.perf_counter();self.bt_error=error
                connected=data.get('connected') if not error else None
                if connected is not None:
                    old=self.bt_status;self.bt_status=connected
                    self.detector.bluetooth_status(connected,data.get('observed_monotonic',self.bt_observed))
                    if connected and not self.active_source:self.select_source('BT1',self.bt_observed)
                    if connected and old is not True:
                        last=self.last_sources.get(self.active_source)
                        recent=last is not None and self.bt_observed-last<3
                        if self.active_source not in ('','BT1') and not recent:
                            self.battery_preview_source='BT1'
                            self.update_probe_policy(self.bt_observed)
                            self.render_bt_battery();self.refresh_tray()
                            self.note('Windows 已观察到 BT1 连接；先显示蓝牙电量缓存，输入来源等待新的按键确认。','battery_source_hint')
                        self.telemetry.refresh()
                    elif not connected and self.battery_preview_source=='BT1':
                        self.battery_preview_source=''
                        self.update_probe_policy(self.bt_observed);self.render_selected_battery()
                    if old!=connected:self.note('BT1 Windows 连接状态：'+('已连接' if connected else '已断开（也可能主动切换模式 / 关机）'),'bluetooth_status')
            elif kind=='bt_battery':
                if self.manual_pending==kind:self.manual_pending=None
                self.bt_battery_error=error
                if not error:
                    self.bt_battery=data
                    if self.writers:
                        self.extra_writers['bt_battery'].writerow([
                            datetime.fromtimestamp(data['queried_at']).astimezone().isoformat(),
                            data['percent'],data['status'],self.current_bt_status(),data['cache_freshness'],data['source']])
                if self.battery_display_source()=='BT1':self.render_bt_battery()
            elif kind=='usb':
                if error:self.usb_label.set('USB 描述符读取失败：'+error)
                else:
                    self.usb=data
                    endpoints=[ep for d in data['devices'] for ep in d['endpoints'] if ep['direction']=='IN']
                    if endpoints:
                        self.usb_label.set('USB 声明轮询：'+'；'.join(f"MI_{ep['interface']:02X} / {ep['endpoint']} = {ep['interval_ms']:g} ms（{ep['nominal_hz']:g} Hz）" for ep in endpoints))
                    else:self.usb_label.set('USB 轮询：未取得端点参数（可能受权限限制或接收器已移除）')
                    if self.folder and self.writers:(self.folder/'usb-descriptors.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
            elif kind=='battery':
                # Ignore an in-flight result if the user has disabled active queries.
                manual=bool(data and data.get('manual_query'))
                if manual and self.manual_pending==kind:self.manual_pending=None
                if not manual and not self.rf_probes_active:continue
                self.battery_error=error
                self.last_power_query_manual=manual
                completed=data.get('probe_completed_monotonic',time.perf_counter()) if data else time.perf_counter()
                if not manual:self.detector.probe(not error, bool(error and data and data.get('error_kind')=='TimeoutError'),completed,data.get('probe_started_monotonic') if data else None)
                if error:
                    if self.battery_display_source() not in ('BT1','有线 USB'):self.battery_label.set('电量：本次查询失败'+(f"；上次设备上报 {self.battery['percent']}%" if self.battery else '')+'。'+error)
                    if manual:
                        self.mark_feedback=('!',0xd97813,'电量刷新失败：'+error+'\n请确认 2.4G 模式，按键唤醒后再刷新。',time.perf_counter()+5)
                        self.refresh_tray()
                    if self.writers:self.note('电量查询失败：'+error,'battery_error')
                else:
                    self.battery=data
                    if self.battery_display_source() not in ('BT1','有线 USB'):self.battery_label.set(f"{'手动读取接收器' if manual else '设备上报'}电量：{data['percent']}%  ·  状态原值 {data['power_state_raw']}（含义未验证） · 无线侧缓存 / 估算精度尚未验证")
                    if self.writers:
                        self.extra_writers['battery'].writerow([datetime.fromtimestamp(data['queried_at']).astimezone().isoformat(),data['percent'],data['power_state_raw'],data['payload_hex'],data['status'],data['charging'],data['wireless_freshness']])
                        self.extra_files[1].flush()
        try:
            rows, error = self.scan_queue.get_nowait()
            self.scan_busy = False
            if error: self.note('设备查询失败（不计作掉线）：'+error, 'error')
            else:
                self.logitech.receiver_changed(any(r.get('vid_pid')=='046D:C52B' for r in rows))
                rows=[r for r in rows if source_for(r.get('path',''))]
                target = [r for r in rows if r['vid_pid'] == TARGET]
                new = bool(target)
                if self.present is not None and self.present != new:
                    if new: self.arrivals += 1
                    else:
                        self.removals += 1
                        for p,m in self.metrics.items():
                            if source_label(p)=='2.4G':m.reset_pressed()
                    self.note('接收器 USB/HID '+('重新出现' if new else '消失')+'（设备快照确认）', 'receiver_change')
                self.present = new
                self.detector.set_usb(new,time.perf_counter())
                self.inventory = rows
                self.status.set('接收器：'+('USB 在线（无线链路状态未知）' if new else 'USB 未检测到')+f'     移除 {self.removals} 次 / 重新出现 {self.arrivals} 次')
        except queue.Empty: pass
        self.render()
        self.pump_tray()
        if not self.closing:
            self.root.after(50, self.pump)

    @staticmethod
    def interface(path):
        part=path.split('#')[1].split('&col')[-1] if source_for(path)=='BT1' else path.split('#')[1].replace('vid_320f&pid_506b&','').upper() if '#' in path else path
        return source_label(path)+' / '+part

    def select_source(self,source,now):
        if source not in ('BT1','2.4G','有线 USB'):return
        preview=bool(self.battery_preview_source);self.battery_preview_source=''
        if source==self.active_source:
            if preview:self.render_selected_battery()
            return
        self.active_source=source
        self.update_probe_policy(time.perf_counter())
        # Wake the cache reader on every transition, including wired -> BT1
        # where the automatic RF enable flag stays false throughout.
        self.telemetry.refresh()
        self.render_selected_battery();self.refresh_tray()
        self.note('最近确认输入来源：'+source+'；切换不代表另一连接已恢复，未松开状态继续保留。','input_source')

    def render_selected_battery(self):
        if self.active_source=='BT1':self.render_bt_battery()
        elif self.active_source=='有线 USB':self.battery_label.set('最近输入来自有线 USB；切换模式后请按一个键确认。手动刷新可预览无线电量。')
        else:self.battery_label.set('2.4G 电量：正在刷新本模式读数…')

    def update_probe_policy(self,now):
        recent=self.last_rf_activity is not None and 0<=now-self.last_rf_activity<RF_IDLE_SECONDS
        enabled=bool(self.probes_enabled.get() and self.active_source=='2.4G' and recent and self.battery_preview_source!='BT1')
        if enabled==self.rf_probes_active:return
        self.rf_probes_active=enabled
        idle=self.probes_enabled.get() and self.active_source=='2.4G' and not recent
        reason='power_queries_paused_idle_state_unknown' if idle else 'power_queries_disabled_state_unknown'
        self.detector.set_probes_enabled(enabled,now,reason)
        self.telemetry.set_battery_enabled(enabled)
        message=('收到近期 2.4G 输入，恢复主动电量查询。' if enabled else
                 f'2.4G 闲置 {RF_IDLE_SECONDS} 秒，暂停主动电量查询及查询失联判定；未确认键盘休眠或恢复。' if idle else
                 '暂停 2.4G 主动查询（按开关、输入来源或 BT1 连接提示）。')
        self.note(message,'power_query_policy')
        if idle:self.battery_label.set('2.4G 电量：闲置暂停查询，等待新的按键；上次读数仅供参考。')

    def render(self):
        now = time.perf_counter()
        bt='状态未知' if self.bt_status is None else 'Windows 已连接' if self.bt_status else 'Windows 已断开'
        if self.bt_error:bt='状态读取失败：'+self.bt_error
        elif self.bt_observed is not None and now-self.bt_observed>5:bt='状态观察已过期，连接未知'
        self.bt_label.set('BT1：'+bt+'  ·  最近确认输入来源：'+(self.active_source or '等待输入'))
        if self.battery_display_source()=='BT1':self.render_bt_battery()
        for path, m in self.metrics.items():
            values = (self.interface(path), m.downs, m.ups, m.repeats, len(m.pressed), m.orphans, f'{now-m.last_event:.1f} s' if m.last_event else '—')
            if self.tree.exists(path): self.tree.item(path, values=values)
            else: self.tree.insert('', 'end', iid=path, values=values)
            timing=m.event_summary()
            values=(self.interface(path),timing['events_total'],self.fmt(timing['last_ms']),self.fmt(timing['p50_ms']),self.fmt(timing['p95_ms']))
            if self.timing_tree.exists(path):self.timing_tree.item(path,values=values)
            else:self.timing_tree.insert('','end',iid=path,values=values)
        latest = max((m.last_event or 0 for m in self.metrics.values()), default=0)
        self.summary.set(f'运行 {int(now-self.started)} 秒  ·  '+(f'已确认收到 AKKO 输入，距上次 {now-latest:.1f} 秒' if latest else '等待 AKKO 输入验证')+f'  ·  采集队列溢出 {self.receiver.dropped} 条')
        if now-self.last_auto_render<.25:return
        self.last_auto_render=now
        active=self.detector.snapshots(now,active_only=True)
        stuck=[r for r in active if r['category']=='suspected_stuck_key']
        if self.active_source=='BT1':link='正在观察 BT1；2.4G 查询暂停'
        elif self.active_source=='有线 USB':link='正在观察有线 USB；2.4G 查询暂停'
        elif self.detector.usb_present is False:link='USB 接收器未检测到'
        elif not self.probes_enabled.get():link='电量查询已关闭，无线状态未判定'
        elif self.detector.wireless:link='疑似无线失联 / 响应超时，等待查询回复'
        elif self.detector.last_success is not None:link=f'最近查询响应正常（{now-self.detector.last_success:.0f} 秒前）'
        else:link='等待输入来源确认，再查询 2.4G 无线响应'
        input_status='；输入统计已暂停，未判定卡键' if not self.capture else '；疑似卡键：'+', '.join(r['key_name'] for r in stuck) if stuck else '；无持续重复告警'
        self.auto_label.set('自动判定：'+link+input_status)
        self.refresh_tray()
        labels={'suspected_stuck_key':'疑似卡键 / 未松开','suspected_wireless_disconnect':'疑似无线失联','bluetooth_disconnect':'蓝牙连接断开','usb_disconnect':'USB 接收器掉线','capture_gap':'采集连续性丢失'}
        states={'active':'进行中','resolved':'已观察到恢复','observation_ended':'观察结束（未确认恢复）'}
        rows=self.detector.snapshots(now)[-200:]
        identities={r['event_id'] for r in rows}
        for identity in self.auto_tree.get_children():
            if identity not in identities:
                self.auto_tree.delete(identity);self.auto_tree_values.pop(identity,None)
        for index,r in enumerate(reversed(rows)):
            state=states.get(r['phase'],r['phase'])
            if r['reason']=='key_release_received':state='已收到松开'
            elif r['reason']=='power_query_response_received':state='已恢复查询响应'
            context=json.loads(r['evidence_json']).get('modifiers_at_detection',[])
            name=r['key_name'] or '—'
            if context:name+=' ['+', '.join(context)+']'
            values=(r['transport']+' '+labels.get(r['category'],r['category']),name,r['started_at'][5:23],f"{r['duration_seconds']:.1f} s",state)
            if self.auto_tree_values.get(r['event_id'])==values:continue
            if self.auto_tree.exists(r['event_id']):self.auto_tree.item(r['event_id'],values=values)
            else:self.auto_tree.insert('',index,iid=r['event_id'],values=values)
            self.auto_tree_values[r['event_id']]=values

    def sample(self):
        if self.closing: return
        if self.root.winfo_ismapped():self.refresh_theme()
        now = time.perf_counter(); elapsed = now-self.last_sample
        stamp = datetime.now().astimezone().isoformat(timespec='milliseconds')
        total = 0
        for path, m in self.metrics.items():
            prev = self.previous.get(path, 0)
            rate = (m.downs-prev)/elapsed
            total = max(total, rate)
            self.previous[path] = m.downs
            if self.writers:
                power=self.battery_sample(source_label(path))
                self.writers[0].writerow([stamp, round(elapsed,3), path, self.present, m.downs, m.ups, m.repeats, m.orphans, len(m.pressed), round(rate,2), round(now-m.last_event,3) if m.last_event else '', self.removals, self.arrivals, self.receiver.dropped, power[0],power[1], self.capture,power[2],power[3],source_label(path),self.active_source,self.current_bt_status(),power[4]])
                timing=m.event_summary()
                self.extra_writers['timing'].writerow([stamp,path,*timing.values()])
        if self.writers and not self.metrics:
            power=self.battery_sample(self.active_source)
            self.writers[0].writerow([stamp, round(elapsed,3), '', self.present, 0,0,0,0,0,0,'',self.removals,self.arrivals,self.receiver.dropped,power[0],power[1],self.capture,power[2],power[3],'',self.active_source,self.current_bt_status(),power[4]])
        if self.writers: self.logfiles[0].flush()
        if self.writers:
            for f in self.extra_files:f.flush()
        self.read_reports()
        self.save_auto_state(now)
        self.last_sample = now
        self.history.append(total); self.history = self.history[-120:]
        self.draw_chart()
        if now>=self.next_inventory_scan:
            self.next_inventory_scan=now+60
            self.scan()
        self.root.after(1000, self.sample)

    def draw_chart(self):
        c = self.canvas; c.delete('all')
        w = c.winfo_width(); h = c.winfo_height()
        title=c.create_text(12,6,anchor='nw',text='输入活动趋势 · 近 120 秒 · 取最活跃接口的按下次数/秒',
                            fill=self.palette.muted,width=max(1,w-24))
        plot_height=max(1,h-16-c.bbox(title)[3])
        high = max(5, max(self.history, default=0))
        points=[]
        for i,v in enumerate(self.history): points.extend((12+i*(w-24)/119,h-10-v/high*plot_height))
        if len(points)>=4: c.create_line(*points, fill=self.palette.metric,width=2)

    def toggle_capture(self):
        if self.test: return
        self.capture = not self.capture
        self.detector.set_input_enabled(self.capture,time.perf_counter())
        for m in self.metrics.values(): m.reset_pressed()
        self.pause_button.configure(text='恢复输入统计' if not self.capture else '暂停输入统计')
        self.note('输入统计'+('恢复；起止边界可能产生无配对松开' if self.capture else '暂停'), 'capture')

    def toggle_log(self):
        if self.writers:
            self.save_auto_state(time.perf_counter(),force=True)
            self.note('日志保存停止', 'session_end')
            self.writers = None
            for f in self.logfiles: f.close()
            for f in self.extra_files:f.close()
            self.extra_files=[];self.extra_writers={}
            self.logfiles=[]
            self.log_button.configure(text='开始保存日志')
            self.log_label.set('日志已保存：'+str(self.folder))
            return
        try:
            self.folder = BASE/'logs'/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
            self.folder.mkdir(parents=True)
            (self.folder/'devices.json').write_text(json.dumps(getattr(self,'inventory',[]),ensure_ascii=False,indent=2),encoding='utf-8')
            for name in ('samples.csv','events.csv'):
                self.logfiles.append((self.folder/name).open('w',newline='',encoding='utf-8-sig'))
            self.writers = [csv.writer(f) for f in self.logfiles]
            for key,name,header in [('timing','input-timing.csv',['timestamp','interface','events_total','last_ms','min_ms','p50_ms','p95_ms','max_ms']),('battery','battery.csv',['timestamp','percent','state_raw','payload_hex','status','charging','wireless_freshness']),('reports','usb-reports.csv',['timestamp','endpoint','reports_total','transfer_errors','last_size','interval_samples','last_interval_ms','min_ms','p50_ms','p95_ms','max_ms','etw_events_lost']),('bt_battery','bluetooth-battery.csv',['timestamp','percent','status','bluetooth_connected','freshness','source']),('automatic','automatic-events.csv',AUTO_FIELDS)]:
                f=(self.folder/name).open('w',newline='',encoding='utf-8-sig');self.extra_files.append(f)
                writer=csv.writer(f);writer.writerow(header);self.extra_writers[key]=writer
            if self.usb:(self.folder/'usb-descriptors.json').write_text(json.dumps(self.usb,ensure_ascii=False,indent=2),encoding='utf8')
            self.writers[0].writerow(['timestamp','sample_seconds','interface','usb_present','downs_total','ups_total','autorepeats_total','unpaired_releases_total','held','downs_per_second','last_input_age_seconds','usb_removals_total','usb_arrivals_total','capture_queue_dropped_total','battery_percent','battery_status','input_capture_enabled','battery_last_known_percent','battery_query_age_seconds','transport','last_observed_input_source','bluetooth_connected','battery_transport'])
            self.writers[1].writerow(['timestamp','kind','description'])
            self.note('日志保存开始；计数为本次程序运行累计值', 'session_start')
            self.note('电量按来源分别记录；BT1 为 Windows 缓存，缓存读取时间不等于键盘测量时间。','battery_sources')
            for row in self.detector.snapshots(time.perf_counter()):
                self.write_auto_row(dict(row,phase='log_start_snapshot'))
            self.save_auto_state(time.perf_counter(),force=True)
            self.telemetry.refresh()
            self.log_button.configure(text='停止保存日志')
            self.log_label.set('正在保存：'+str(self.folder))
        except OSError as exc:
            self.writers=None
            for f in self.logfiles: f.close()
            for f in self.extra_files:f.close()
            self.extra_files=[];self.extra_writers={}
            self.logfiles=[]
            messagebox.showerror('日志保存失败',str(exc))

    def start_test(self):
        if self.test or not self.capture: return
        self.test={'start':time.perf_counter()+3,'beat':-1,'baseline':{},'times':{}}
        self.note('节拍测试准备：3 秒后开始，共 30 个提示音；每声轻点并松开同一个键。','test_start')
        self.tick_test()

    def tick_test(self):
        if self.closing or not self.test: return
        t=self.test; elapsed=time.perf_counter()-t['start']
        if elapsed<0: self.test_label.set(f'准备… {int(-elapsed)+1}')
        elif elapsed>=30:
            results=[]
            for path,m in self.metrics.items():
                count=m.test_downs-t['baseline'].get(path,0)
                if count: results.append(self.interface(path)+f' 收到 {count}/30 次，差值 {count-30:+d}')
            result='；'.join(results) or '未收到 AKKO 按下事件'
            self.test_label.set(result)
            self.note('节拍测试结束：'+result+'；差值不是丢包率。','test_result')
            self.test=None; return
        else:
            beat=int(elapsed)
            if beat!=t['beat']:
                if t['beat']==-1:
                    t['baseline']={p:m.test_downs for p,m in self.metrics.items()}
                t['beat']=beat
                self.root.bell()
                self.test_label.set(f'● 第 {beat+1}/30 拍：轻点并松开一个键')
        self.root.after(30,self.tick_test)

    def open_logs(self):
        self.open_folder(BASE/'logs')

    def open_folder(self,folder):
        folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
        explorer=Path(os.environ.get('WINDIR','C:/Windows'))/'explorer.exe'
        subprocess.Popen([str(explorer),str(folder.resolve())])

    @staticmethod
    def fmt(value):return f'{value:.3f}' if value is not None else '—'

    @staticmethod
    def format_elapsed(seconds):
        minutes,seconds=divmod(max(0,int(seconds)),60)
        hours,minutes=divmod(minutes,60)
        if hours:return f'{hours}小时{minutes:02d}分钟{seconds:02d}秒'
        if minutes:return f'{minutes}分钟{seconds:02d}秒'
        return f'{seconds}秒'

    def battery_status(self):
        if self.active_source=='BT1':return 'not_queried_in_bluetooth_mode'
        if self.battery_error and self.last_power_query_manual:return 'manual_query_failed'
        if not self.probes_enabled.get():return 'queries_disabled'
        if not self.rf_probes_active:return 'queries_paused_idle'
        if self.battery_error:return 'last_query_failed'
        return self.battery['status'] if self.battery else 'unavailable'

    def battery_age(self):
        return [self.battery['percent'],round(time.time()-self.battery['queried_at'],2)] if self.battery else ['','']

    def battery_sample(self,source):
        if source=='BT1':
            data=self.bt_battery
            status='last_cache_read_failed' if self.bt_battery_error else 'windows_cached' if data else 'bluetooth_battery_unavailable'
            valid=data and not self.bt_battery_error and self.current_bt_status() is True
            if data and not self.bt_battery_error and self.current_bt_status() is not True:status='windows_cached_connection_unknown_or_disconnected'
        elif source in ('2.4G',''):
            data=self.battery;status=self.battery_status()
            manual_recent=bool(data and data.get('manual_query') and 0<=time.time()-data['queried_at']<30)
            valid=data and not self.battery_error and (self.active_source=='2.4G' and self.rf_probes_active or manual_recent)
            if manual_recent:status='manual_query_failed' if self.battery_error else 'manual_receiver_read'
            elif self.active_source!='2.4G' and status!='manual_query_failed':status='not_queried_in_current_mode'
            source='2.4G'
        elif source=='有线 USB':return ['','wired_battery_protocol_unverified','','','有线 USB']
        else:return ['','unavailable','','','']
        return [data['percent'] if valid else '',status,data['percent'] if data else '',
                round(time.time()-data['queried_at'],2) if data else '',source]

    def render_bt_battery(self):
        if self.bt_battery:
            percent=self.bt_battery['percent'];age=max(0,time.time()-self.bt_battery['queried_at'])
            self.battery_label.set(f'BT1 电量：Windows 缓存 {percent}% · {self.format_elapsed(age)}前读取缓存，设备测量时间未知'+
                (' · 本次缓存读取失败' if self.bt_battery_error else '')+
                (' · 蓝牙当前未确认连接' if self.current_bt_status() is not True else ''))
        else:self.battery_label.set('BT1 电量：等待 Windows 电量缓存'+('；'+self.bt_battery_error if self.bt_battery_error else '…'))

    def update_threshold(self,event=None):
        try:
            value=float(self.hold_threshold.get())
            if not .5<=value<=30:raise ValueError
        except ValueError:
            self.hold_threshold.set(str(self.detector.hold_seconds));return
        if value!=self.detector.hold_seconds:
            self.detector.hold_seconds=value
            self.save_settings()
            self.note(f'疑似卡键阈值改为 {value:g} 秒且至少 10 次重复。','detection_config')

    def toggle_probes(self):
        self.update_probe_policy(time.perf_counter())
        enabled=self.rf_probes_active
        self.save_settings()
        if self.active_source=='BT1':self.render_bt_battery()
        elif self.active_source=='有线 USB':self.battery_label.set('有线 USB：正在记录输入；有线电量协议尚未验证，不查询接收器。')
        elif not enabled:self.battery_label.set('2.4G 电量主动查询已关闭或闲置暂停；保留被动输入 / USB 计时。')
        self.note('电量主动查询开关'+('启用（仅近期有 2.4G 输入时查询）' if self.probes_enabled.get() else '关闭；未结束的疑似失联记录为观察结束，不算恢复'),'detection_config')

    def save_settings(self):
        self.settings.update(hold_seconds=self.detector.hold_seconds,modifier_seconds=self.detector.modifier_seconds,power_queries_enabled=self.probes_enabled.get())
        try:
            tmp=BASE/'settings.tmp';tmp.write_text(json.dumps(self.settings,ensure_ascii=False,indent=2),encoding='utf8')
            os.replace(tmp,BASE/'settings.json')
        except OSError as exc:self.note('设置保存失败：'+str(exc),'settings_error')

    def current_bt_status(self):
        return self.bt_status if self.bt_observed is not None and time.perf_counter()-self.bt_observed<=5 and not self.bt_error else None

    def update_modifier_threshold(self,event=None):
        try:
            value=float(self.modifier_threshold.get())
            if not 1<=value<=120:raise ValueError
        except ValueError:
            self.modifier_threshold.set(str(self.detector.modifier_seconds));return
        self.detector.modifier_seconds=value;self.save_settings()
        self.note(f'修饰键未松开判定阈值 {value:g} 秒；不要求重复，主动长按也可能触发。','detection_config')

    def write_auto_row(self,row):
        writer=self.extra_writers.get('automatic')
        if writer and self.writers:
            writer.writerow([row.get(k,'') for k in AUTO_FIELDS])
            self.extra_files[-1].flush()
            self.auto_rows_logged+=1

    def on_auto_event(self,row):
        self.write_auto_row(row)
        if row['phase']=='evidence_update':return
        name=row['key_name']
        if row['category']=='suspected_stuck_key':
            if row['phase']=='detected':text=f"疑似卡键：{name}，已按住 {row['duration_seconds']:.2f} 秒，重复 {row['repeat_count']} 次（也可能是主动长按）。"
            elif row['phase']=='resolved':text=f"卡键观察结束：{name} 已收到松开，按住状态持续 {row['duration_seconds']:.2f} 秒，重复 {row['repeat_count']} 次。"
            else:text=f"卡键观察中断：{name}，已观察 {row['duration_seconds']:.2f} 秒；未确认松开，原因 {row['reason']}。"
        elif row['category']=='suspected_wireless_disconnect':
            if row['phase']=='detected':text='疑似无线失联：USB 在线，但电量查询响应超时；不排除休眠或迟到回复。'
            elif row['phase']=='resolved':text=f"恢复查询响应：距首次超时观察 {row['duration_seconds']:.2f} 秒；不代表精确射频掉线时长。"
            elif row['phase']=='input_response_observed':text='疑似失联期间已观察到按键状态变化，等待电量查询确认响应。'
            else:text='疑似失联观察中断，未确认恢复：'+row['reason']
            context=json.loads(row['evidence_json']).get('modifiers_at_detection',[])
            text+=' 当时按住的修饰键：'+(', '.join(context) or '无')+'。'
        elif row['category']=='bluetooth_disconnect':text='BT1 '+('Windows 已重新连接。' if row['phase']=='resolved' else 'Windows 观察到断开（主动切换 / 关机也可能导致）。' if row['phase']=='detected' else '断开观察结束，未确认恢复。')
        elif row['category']=='usb_disconnect':text='USB 接收器'+('重新出现。' if row['phase']=='resolved' else '未检测到。' if row['phase']=='detected' else '掉线观察结束，未确认恢复。')
        else:text='采集连续性异常：'+row['reason']
        self.note('['+row['transport']+'] '+text,'auto_'+row['category']+'_'+row['phase'])

    def save_auto_state(self,now,force=False):
        if not self.writers or not self.folder:return
        rows=self.detector.snapshots(now)
        if force or now-self.last_anomaly_update>=5:
            for row in rows:
                if row['phase']=='active':self.write_auto_row(dict(row,phase='ongoing'))
            self.last_anomaly_update=now
        state={'recorded_at':datetime.now().astimezone().isoformat(),'monitor_closing':self.closing,
               'settings':{'hold_seconds':self.detector.hold_seconds,'min_repeats':self.detector.min_repeats,
                           'modifier_seconds':self.detector.modifier_seconds,
                           'power_queries_enabled':self.probes_enabled.get(),'input_capture_enabled':self.capture},
               'power_queries_active':self.rf_probes_active,'power_query_idle_seconds':RF_IDLE_SECONDS,
               'device_access_policy':'os_inventory_only_usb_descriptors_on_demand',
               'logitech_battery_policy':'unifying_on_arrival_and_on_demand',
               'last_observed_input_source':self.active_source,'bluetooth_connected':self.current_bt_status(),
               'battery_preview_source':self.battery_preview_source,
               'bluetooth_battery':self.bt_battery,'bluetooth_battery_error':self.bt_battery_error,
               'manual_prolonged_disconnect':dict(self.manual_outage,duration_seconds=round(max(0,now-self.manual_outage['started_monotonic']),3)) if self.manual_outage else None,
               'events':rows}
        try:
            tmp=self.folder/'automatic-state.tmp'
            tmp.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf8')
            os.replace(tmp,self.folder/'automatic-state.json')
        except OSError as exc:
            self.log_label.set('自动事件快照写入失败：'+str(exc))

    def start_reports(self):
        if self.report_folder:
            (self.report_folder/'stop').touch()
            self.report_label.set('USB 报告计时：正在停止…')
            self.report_button.configure(state='disabled')
            return
        self.report_folder=BASE/'runtime'/uuid.uuid4().hex
        self.report_folder.mkdir(parents=True)
        (self.report_folder/'heartbeat').touch()
        shell=ctypes.WinDLL('shell32',use_last_error=True)
        shell.ShellExecuteW.argtypes=[ctypes.c_void_p,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_int]
        shell.ShellExecuteW.restype=ctypes.c_void_p
        pythonw=Path(sys.executable).with_name('pythonw.exe')
        params=f'"{PROJECT / "app.py"}" --etw-helper --folder "{self.report_folder}"'
        result=shell.ShellExecuteW(None,'runas',str(pythonw),params,str(PROJECT),0)
        if not result or result<=32:
            self.note('USB 报告计时未启用：UAC 被取消或启动失败。','reports_error')
            self.report_folder=None;return
        self.report_label.set('等待 Windows UAC 授权和 USB 拓扑映射…')
        self.report_button.configure(text='停止 USB 报告计时')
        self.note('已请求管理员 USB 头部追踪；不捕获按键内容，不安装驱动。','reports_start')

    def read_reports(self):
        if not self.report_folder:return
        (self.report_folder/'heartbeat').touch()
        path=self.report_folder/'reports-status.json'
        if not path.exists():return
        try:data=json.loads(path.read_text(encoding='utf8'))
        except (OSError,ValueError):return
        self.report_status=data
        state=data['status']
        if state=='error':
            self.report_label.set('USB 报告计时失败：'+data.get('error','未知错误'))
        elif state=='stopped':self.report_label.set('USB 报告计时：已停止')
        else:
            self.report_label.set(('USB 拓扑已匹配 AKKO' if data.get('mapped') else '正在映射 AKKO USB 拓扑')+f"；ETW 丢事件 {data.get('etw_events_lost')} / 解析错误 {data.get('callback_errors')}")
            for ep,stat in data.get('endpoints',{}).items():
                values=(ep,stat['reports_total'],self.fmt(stat['last_interval_ms']),self.fmt(stat['p50_ms']),self.fmt(stat['p95_ms']),stat['transfer_errors'])
                if self.report_tree.exists(ep):self.report_tree.item(ep,values=values)
                else:self.report_tree.insert('','end',iid=ep,values=values)
                if self.writers and data['updated']!=self.report_logged_update:
                    self.extra_writers['reports'].writerow([datetime.fromtimestamp(data['updated']).astimezone().isoformat(),ep,*stat.values(),data.get('etw_events_lost')])
            self.report_logged_update=data['updated']
        if state in ('error','stopped'):
            self.report_folder=None
            self.report_button.configure(text='启用 USB 报告计时（需 UAC）',state='normal')

    def close(self):
        if self.closing: return
        self.closing=True
        self.live_resize.close()
        # This app owns the Tk root. Include callbacks from a pending layout
        # and any earlier pump still queued when shutting down mid-refresh.
        for timer in self.root.tk.call('after','info'):
            self.root.after_cancel(timer)
        if self.manual_outage:self.toggle_manual_outage(closing=True)
        try:self.detector.close(time.perf_counter())
        except OSError:pass
        try:
            if self.report_folder:(self.report_folder/'stop').touch()
        except OSError:pass
        try:
            if self.writers:self.toggle_log()
        except OSError:pass
        finally:
            for file in self.logfiles+self.extra_files:
                try:file.close()
                except OSError:pass
            for stop in ([self.tray.stop] if self.tray else [])+[self.logitech.stop,self.telemetry.stop,self.bluetooth.stop,self.receiver.stop]:
                try:stop()
                except (OSError,RuntimeError):pass
            self.root.destroy()

