"""Synthetic tray callbacks only. No desktop, HID or input injection."""
import queue
import unittest
from unittest.mock import patch

from akko_monitor import tray as native


class TrayClickTests(unittest.TestCase):
    def setUp(self):
        self.events=queue.Queue()
        self.tray=native.Tray(self.events)
        self.now=0.0
        self.point=(10,10)
        self.down=False

        def cursor(pointer):
            pointer._obj.x,pointer._obj.y=self.point
            return 1

        def rect(identifier,pointer):
            target=pointer._obj
            target.left=target.top=0
            target.right=target.bottom=30
            return 0

        for item in (
            patch.object(native.u,'GetDoubleClickTime',return_value=650),
            patch.object(native.u,'GetAsyncKeyState',side_effect=lambda key:0x8000 if self.down else 0),
            patch.object(native.u,'GetCursorPos',side_effect=cursor),
            patch.object(native.s,'Shell_NotifyIconGetRect',side_effect=rect),
            patch.object(native.time,'perf_counter',side_effect=lambda:self.now),
            patch.object(native.time,'time',side_effect=lambda:self.now+1000)
        ):
            item.start()
            self.addCleanup(item.stop)

    def shell(self,t,code,x=10,y=10):
        self.now=t
        self.tray.handle_click(code,((y&0xffff)<<16)|(x&0xffff))

    def poll(self,t,down=False,point=(10,10)):
        self.now=t
        self.point=point
        self.down=down
        self.tray.poll_hold()

    def test_single_waits_for_system_interval_and_preserves_release_on_left_monitor(self):
        self.shell(0,0x201,-200,-100)
        self.shell(.1,0x202,-198,-102)
        self.shell(.1,0x400)  # NIN_SELECT duplicates a shell click.
        self.poll(.74,point=(100,200))
        self.assertTrue(self.events.empty())
        self.poll(.76,point=(101,205))
        self.poll(2)
        self.assertEqual(self.events.get_nowait(),('tray_batteries',-198,-102))
        self.assertTrue(self.events.empty())

    def test_polled_release_racing_native_release_delivers_only_one_click(self):
        self.poll(0,True)
        self.shell(.02,0x201)
        self.poll(.1,False,(12,11))
        self.shell(.11,0x202,12,11)
        self.poll(1)
        self.assertEqual(self.events.get_nowait(),('tray_batteries',12,11))
        self.assertTrue(self.events.empty())

    def test_polled_short_press_alone_does_not_open_a_window(self):
        self.poll(0,True)
        self.poll(.1)
        self.poll(1)
        self.assertTrue(self.events.empty())

    def test_double_click_cancels_first_click_and_marks_only(self):
        self.shell(0,0x201)
        self.shell(.1,0x202)
        self.poll(.3,True)
        self.shell(.31,0x203)
        self.poll(.4)
        self.shell(.41,0x202)
        self.poll(1)
        self.assertEqual(self.events.get_nowait()[0],'tray_mark')
        self.assertTrue(self.events.empty())

    def test_second_press_held_past_deadline_is_only_a_hold(self):
        self.shell(0,0x201)
        self.shell(.1,0x202)
        self.shell(.2,0x203)
        self.poll(1.3,True)
        self.shell(1.4,0x202)
        self.poll(3)
        self.assertEqual(self.events.get_nowait()[0],'tray_hold_ready')
        self.assertEqual(self.events.get_nowait()[0],'tray_hold')
        self.assertTrue(self.events.empty())

    def test_right_click_context_menu_and_drag_cancel_pending_panel(self):
        for code in (0x204,0x205,0x7b):
            self.shell(0,0x201)
            self.shell(.1,0x202)
            self.shell(.2,code)
            self.poll(1)
            self.assertTrue(self.events.empty())
        self.shell(2,0x201)
        self.shell(2.05,0x202,40,80)
        self.poll(3)
        self.assertTrue(self.events.empty())

    def test_keyboard_activation_uses_shell_anchor_immediately(self):
        self.shell(0,0x401,-42,900)
        self.assertEqual(self.events.get_nowait(),('tray_batteries',-42,900))
        self.poll(1)
        self.assertTrue(self.events.empty())
