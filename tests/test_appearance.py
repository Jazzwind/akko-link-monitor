"""Window theme checks. Never write the Windows theme or access real devices."""
import json
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from akko_monitor import app, appearance
from test_app_detection import FakeReceiver, FakeTelemetry, FakeBluetooth
from test_tray_startup import FakeTray


class AppearanceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.enterContext(patch.multiple(app, BASE=self.base, Receiver=FakeReceiver,
                                        Telemetry=FakeTelemetry, BluetoothMonitor=FakeBluetooth,
                                        inventory=lambda: []))
        self.dark = self.enterContext(patch.object(appearance, 'windows_dark', return_value=True))

    def open_window(self):
        root = tk.Tk()
        root.withdraw()
        root.attributes('-alpha', 0)
        m = app.App(root)
        self.addCleanup(m.close)
        for timer in root.tk.call('after', 'info'):
            if str(root.tk.call('after', 'info', timer)[0]).endswith(('pump', 'sample')):
                root.after_cancel(timer)
        m.attach_tray(FakeTray())
        root.deiconify()
        root.update()
        return m

    def test_system_theme_switch_preserves_widgets_and_drag_palette(self):
        m = self.open_window()
        self.assertIs(m.palette, appearance.DARK)
        tree = m.auto_tree
        item = tree.insert('', 'end', values=('test', 'K', '', '', ''))
        tree.selection_set(item)
        m.note('keep this event')
        m.root.update()
        m.live_resize.begin()
        self.dark.return_value = False
        m.refresh_theme()
        self.assertIs(m.palette, appearance.DARK)
        canvas = m.live_resize.canvas
        fills = {canvas.itemcget(i, 'fill') for i in canvas.find_all()}
        self.assertTrue({m.palette.button, m.palette.selection, m.palette.ink,
                         m.palette.surface, m.palette.trough}.issubset(fills))
        self.assertNotIn('#ffffff', fills)
        m.live_resize.end()
        m.refresh_theme()
        m.root.update()
        self.assertIs(m.palette, appearance.LIGHT)
        self.assertEqual(m.auto_tree.selection(), (item,))
        self.assertIn('keep this event', m.events.get('1.0', 'end'))
        m.hide_window()
        self.dark.return_value = True
        m.show_window()
        m.root.update()
        self.assertIs(m.palette, appearance.DARK)
        self.assertFalse((self.base / 'settings.json').exists())

    def test_manual_theme_menu_and_palette_persist_without_system_changes(self):
        m = self.open_window()
        m.history = [1, 4, 16]
        for command, palette in ((141, appearance.LIGHT), (142, appearance.DARK)):
            self.dark.reset_mock()
            m.tray_command(command)
            m.root.update()
            self.dark.assert_not_called()
            self.assertIs(m.palette, palette)
            choices = next(row[-1] for row in m.tray.menu if row and row[1] == '监控窗口主题')
            self.assertEqual([r[0] for r in choices if r[2]], [command])
            for widget in (m.root, m.page.viewport, m.live_resize.canvas):
                self.assertEqual(str(widget['background']), palette.page)
            for widget in (m.power_view, m.events, m.canvas):
                self.assertEqual(str(widget['background']), palette.surface)
            self.assertEqual(m.style.lookup('Treeview', 'background', ('selected',)), palette.selection)
            self.assertEqual(m.style.lookup('TSpinbox', 'fieldbackground'), palette.surface)
            self.assertEqual(m.style.lookup('TButton', 'background', ('active',)), palette.hover)
            self.assertEqual(m.style.lookup('Battery.TLabel', 'foreground'), palette.battery)
            self.assertEqual(m.style.lookup('Diagnostic.TLabel', 'foreground'), palette.diagnostic)
            title, line = m.canvas.find_all()
            self.assertLess(m.canvas.bbox(title)[3], min(m.canvas.coords(line)[1::2]))
            self.assertEqual(m.canvas.itemcget(line, 'fill'), palette.metric)
        settings = json.loads((self.base / 'settings.json').read_text(encoding='utf8'))
        self.assertEqual(settings['window_theme'], 'dark')
        m.close()
        self.dark.return_value = False
        m = self.open_window()
        self.assertIs(m.palette, appearance.DARK)
        m.tray_command(140)
        self.assertIs(m.palette, appearance.LIGHT)
