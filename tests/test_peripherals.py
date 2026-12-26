"""Synthetic battery aggregation. Never contacts a receiver or changes startup."""
import json
from pathlib import Path
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from akko_monitor import app, logitech
from akko_monitor.peripherals import LogitechBatteries, akko_row, logitech_row, tooltip
from akko_monitor.power_panel import placement
from test_app_detection import FakeBluetooth, FakeReceiver, FakeTelemetry
from test_tray_startup import FakeTray


K270 = logitech.Reading(1, 'Wireless Keyboard K270', 70, 0, 4, False)
MX = logitech.Reading(2, 'MX Vertical Advanced Ergonomic Mouse', 50, 0, 4, True)


def complete(monitor):
    monitor.worker.join(1)
    assert not monitor.worker.is_alive()
    monitor.poll()


class BatteryTests(unittest.TestCase):
    def test_charge_states_avoid_false_low_battery_or_zero(self):
        for status, label in ((1,'充电中'), (2,'即将充满'), (3,'已充满'), (4,'慢速充电'), (6,'温度异常')):
            row = logitech_row(logitech.Reading(2, MX.name, None, status, 4, True), 0)
            self.assertIn(label, row.summary())
            self.assertEqual(row.percent, 100 if status == 3 else None)
        self.assertEqual(logitech_row(MX, 0).value, '约 50%')
        self.assertIn('可换电池', logitech_row(K270, 0).detail)
        self.assertIn('电量低', logitech_row(logitech.Reading(1,K270.name,20,0,4,False), 0).summary())
        self.assertTrue(logitech_row(K270, 300).stale)
        self.assertFalse(logitech_row(MX, 299).stale)

    def test_stale_or_unknown_akko_does_not_borrow_other_batteries(self):
        rows = [akko_row('BT1', ['', 'last_cache_read_failed', 0, 12, 'BT1']),
                logitech_row(MX, 4), logitech_row(K270, 4)]
        text = tooltip(rows, '12秒')
        for label in ('0%', '最后已知', 'BT1', 'MX Vertical', '约 50%', 'K270', '约 70%'):
            self.assertIn(label, text)
        self.assertLessEqual(len(text), 127)
        self.assertEqual(akko_row('有线 USB', ['', 'wired_battery_protocol_unverified', '', '', '']).value, '—')

    def test_only_one_in_flight_and_no_background_poll_after_inventory_rescan(self):
        monitor = LogitechBatteries()
        ready = threading.Event()
        with patch.object(logitech, 'scan', side_effect=lambda stop: [MX] if ready.wait(1) else []) as scan:
            monitor.receiver_changed(False)
            scan.assert_not_called()
            monitor.receiver_changed(True)
            monitor.refresh()
            ready.set()
            complete(monitor)
            monitor.refresh(min_age=30)
            monitor.receiver_changed(True)
            scan.assert_called_once()
            self.assertEqual(monitor.rows()[0].name, '罗技 MX Vertical')
            monitor.receiver_changed(False)
            self.assertTrue(monitor.rows()[0].stale)
            self.assertIn('未检测到接收器', monitor.rows()[0].detail)

    def test_replug_before_cancellation_discards_old_response(self):
        monitor = LogitechBatteries()
        started = threading.Event()
        def cancelled(stop):
            started.set()
            stop.wait(1)
            return [K270]
        with patch.object(logitech, 'scan', side_effect=cancelled):
            monitor.receiver_changed(True)
            self.assertTrue(started.wait(1))
            monitor.receiver_changed(False)
            monitor.receiver_changed(True)
            with patch.object(logitech, 'scan', return_value=[MX]):
                complete(monitor)
                complete(monitor)
            self.assertEqual([r.name for r in monitor.rows()], ['罗技 MX Vertical'])

    def test_partial_reply_and_restart_cache_are_not_fresh_samples(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'last.json'
            monitor = LogitechBatteries(path)
            with patch.object(logitech, 'scan', side_effect=[[K270, MX], [MX], PermissionError()]):
                monitor.refresh()
                complete(monitor)
                monitor.refresh()
                complete(monitor)
                mouse, keyboard = monitor.rows()
                self.assertTrue(keyboard.stale)
                self.assertFalse(mouse.stale)
                self.assertIn('上次', keyboard.summary())
                self.assertEqual(keyboard.percent, 70)
                monitor.refresh()
                complete(monitor)
                self.assertTrue(all(row.stale for row in monitor.rows()))
                self.assertIn('无法访问', monitor.rows()[0].detail)
            cached = LogitechBatteries(path).rows()
            self.assertEqual([r.percent for r in cached], [50,70])
            self.assertTrue(all(r.stale for r in cached))
            data = json.loads(path.read_text(encoding='utf8'))
            data[0]['at'] -= 8*86400
            data[1]['reading']['percent'] = 101
            path.write_text(json.dumps(data),encoding='utf8')
            self.assertEqual(LogitechBatteries(path).samples, {})
            path.write_text('bad',encoding='utf8')
            self.assertEqual(LogitechBatteries(path).samples, {})

    def test_panel_placement_on_left_and_top_monitors(self):
        for area, click in [((-1920,0,0,1040),(-50,1060)), ((0,-1080,1920,-40),(92,-20)),
                            ((0,50,1920,1080),(1820,20))]:
            x,y = placement(area, click, 736, 700, 20)
            self.assertGreaterEqual(x, area[0])
            self.assertGreaterEqual(y, area[1])
            self.assertLessEqual(x+736, area[2])
            self.assertLessEqual(y+700, area[3])


class PanelTests(unittest.TestCase):
    def test_one_icon_and_separate_refresh_commands_no_akko_activity(self):
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(app,'BASE',Path(folder)), patch.object(app,'Receiver',FakeReceiver), \
             patch.object(app,'Telemetry',FakeTelemetry), patch.object(app,'BluetoothMonitor',FakeBluetooth), \
             patch.object(app,'inventory',return_value=[{'vid_pid':'046D:C52B','path':'usb'}]), \
             patch.object(logitech,'scan',return_value=[K270,MX]) as scan:
            root=tk.Tk()
            root.withdraw()
            monitor=app.App(root)
            self.addCleanup(monitor.close)
            tray=FakeTray()
            monitor.attach_tray(tray)
            monitor.bt_status=False
            monitor.bt_observed=time.perf_counter()
            monitor.bt_battery={'percent':46,'queried_at':time.time()}
            monitor.refresh_tray()
            self.assertIn('最后已知',tray.states[-1][1])
            self.assertIn('已断开',tray.states[-1][1])
            self.assertEqual(tray.states[-1][0],'46')
            self.assertEqual(monitor.active_source,'')
            self.assertEqual(monitor.battery_sample('')[0],'')
            monitor.active_source='BT1'
            monitor.bt_status=True
            limit = time.monotonic() + 2
            while not monitor.logitech.busy and time.monotonic() < limit:
                monitor.pump()
                time.sleep(.01)
            complete(monitor.logitech)
            monitor.refresh_tray()
            self.assertEqual(monitor.inventory, [])
            self.assertIs(monitor.tray, tray)
            self.assertEqual(tray.states[-1][0], '46')
            self.assertIn('MX Vertical',tray.states[-1][1])
            self.assertIn('K270',tray.states[-1][1])
            with patch.object(monitor.telemetry, 'refresh_power_once') as rf, \
                 patch.object(monitor.telemetry, 'refresh') as bt, \
                 patch.object(app.PowerPanel,'show') as show:
                monitor.tray_events.put(('tray_batteries',40,700))
                monitor.pump_tray()
                show.assert_called_once()
                self.assertEqual([r.percent for r in show.call_args.args[2]], [46,50,70])
                self.assertEqual(root.state(),'withdrawn')
                scan.assert_called_once()
                monitor.tray_command(111)
                complete(monitor.logitech)
                self.assertEqual(scan.call_count, 2)
                rf.assert_not_called()
                bt.assert_not_called()
                self.assertIsNone(monitor.last_rf_activity)
                self.assertFalse(monitor.detector.snapshots(time.perf_counter()))
                monitor.tray_command(101)
                bt.assert_called_once()
                self.assertEqual(scan.call_count, 2)

    def test_hidden_main_panel_reflows_and_dismisses(self):
        for scale in (1.33, 2.0, 2.67):
            with self.subTest(scale=scale):
                root=tk.Tk()
                root.withdraw()
                root.tk.call('tk','scaling',scale)
                try:
                    panel=app.PowerPanel(root,lambda:None,lambda:None,lambda:None)
                    panel.window.attributes('-alpha',0)
                    rows=[akko_row('BT1',[46,'windows_cached',46,0,'BT1']),logitech_row(MX,1)]
                    panel.show(300,400,rows,True,False)
                    root.update()
                    height=panel.window.winfo_height()
                    panel.update(rows+[logitech_row(K270,1)],False,False)
                    root.update()
                    self.assertGreater(panel.window.winfo_height(),height)
                    self.assertEqual(root.state(),'withdrawn')
                    self.assertTrue(panel.window.attributes('-toolwindow'))
                    self.assertGreaterEqual(panel.view.winfo_height(),panel.view.px(78)*3)
                    self.assertIn('罗技 K270',[panel.view.itemcget(i,'text') for i in
                                               panel.view.find_all() if panel.view.type(i)=='text'])
                    panel.hide()
                    self.assertEqual(panel.window.state(),'withdrawn')
                finally:
                    root.destroy()
