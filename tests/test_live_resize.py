"""Real Tk layout with synthetic drag state. No input or hardware access."""
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

from akko_monitor import app
from akko_monitor import live_resize
from test_app_detection import FakeReceiver, FakeTelemetry, FakeBluetooth


class LiveResizeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.multiple(app, BASE=Path(tmp.name), Receiver=FakeReceiver,
                                         Telemetry=FakeTelemetry, BluetoothMonitor=FakeBluetooth,
                                         inventory=lambda: []))
        self.root = r = tk.Tk()
        r.withdraw()
        r.attributes('-alpha', 0)
        self.monitor = m = app.App(r)
        self.addCleanup(m.close)
        for timer in r.tk.call('after', 'info'):
            if str(r.tk.call('after', 'info', timer)[0]).endswith(('pump', 'sample')):
                r.after_cancel(timer)
        self.page = m.page
        self.live = m.live_resize
        self.tabs = next(w for w in self.page.content.pack_slaves() if isinstance(w, ttk.Notebook))
        m.render()
        r.geometry('1180x640')
        r.deiconify()
        r.update()
        self.assertFalse(live_resize.sizing(r))
        self.drag = self.enterContext(patch.object(live_resize, 'sizing', return_value=False))

    def start_drag(self):
        self.drag.return_value = True
        self.root.geometry(f'{self.root.winfo_width()+1}x{self.root.winfo_height()}')
        self.root.update()
        self.assertIsNotNone(self.live.layout)

    def release(self):
        self.drag.return_value = False
        self.root.after(60, self.root.quit)
        self.root.mainloop()
        self.root.update()
        self.assertIsNone(self.live.pending)
        self.assertIsNone(self.live.layout)

    def test_one_surface_while_dragging_then_layout_latest_values(self):
        self.assertEqual(self.page.content.winfo_height(), self.page.content.winfo_reqheight())
        self.start_drag()
        self.assertTrue(self.live.canvas.winfo_ismapped())
        self.assertFalse(self.page.winfo_ismapped())
        original = self.live.canvas.find_all()
        self.assertTrue(original)
        self.root.geometry('1181x480')
        self.root.update()
        self.assertEqual(original, self.live.canvas.find_all())
        self.assertEqual(self.live.canvas.winfo_height(), 480)
        previous_width = self.page.content.winfo_width()
        for width in (900, 1260, 720):
            self.root.geometry(f'{width}x520')
            self.root.update()
            self.assertEqual(self.page.content.winfo_width(), previous_width)
            self.assertEqual(self.live.canvas.winfo_width(), width)
        self.monitor.status.set('new status during drag')
        self.monitor.note('test during drag')
        self.release()
        self.assertFalse(self.live.canvas.winfo_ismapped())
        self.assertFalse(self.live.canvas.find_all())
        self.assertTrue(self.page.content.winfo_ismapped())
        self.assertEqual(self.page.content.winfo_width(), self.page.viewport.winfo_width())
        self.assertEqual(self.page.content.winfo_height(), self.page.content.winfo_reqheight())
        self.assertEqual(self.monitor.status.get(), 'new status during drag')
        self.assertIn('test during drag', self.monitor.events.get('1.0', 'end'))

    def test_preserve_table_settings_scroll_and_reopen(self):
        m = self.monitor
        for i in range(25):
            m.auto_tree.insert('', 'end', values=(i, 'test', '', '', ''))
        m.hold_threshold.set('3.5')
        self.root.update()
        m.auto_tree.yview_moveto(.4)
        position = m.auto_tree.yview()
        self.page.viewport.yview_moveto(1)
        self.root.update()
        self.start_drag()
        self.root.geometry('780x510')
        self.root.update()
        self.assertAlmostEqual(self.live.canvas.yview()[1], 1, places=2)
        self.release()
        self.assertAlmostEqual(self.page.viewport.yview()[1], 1, places=2)
        self.assertEqual(m.hold_threshold.get(), '3.5')
        self.assertEqual(m.auto_tree.yview(), position)
        for tab in self.tabs.tabs():
            self.tabs.select(tab)
            self.root.update()
            self.start_drag()
            self.assertTrue(self.live.canvas.winfo_ismapped())
            self.root.withdraw()
            self.root.update()
            self.drag.return_value = False
            self.root.deiconify()
            self.root.update()
            self.assertIsNone(self.live.layout)
            self.assertIsNone(self.live.pending)
            self.assertTrue(self.page.winfo_ismapped())
            self.assertEqual(self.tabs.select(), tab)
