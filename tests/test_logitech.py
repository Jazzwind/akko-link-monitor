"""Synthetic Unifying collections and the two observed HID++ report formats."""
import ctypes as C
from threading import Event
import unittest
from unittest.mock import Mock, call, patch

from akko_monitor import logitech as hidpp


def collection(number, receiver='example'):
    size = {1: 7, 2: 20}[number]
    return dict(path=rf'\\?\hid#vid_046d&pid_c52b&mi_02&col0{number}#8&{receiver}&0&000{number-1}#guid',
                usage_page=0xFF00, usage=number, input_bytes=size, output_bytes=size)


class ReceiverTests(unittest.TestCase):
    def test_absent_and_cancelled_scans_never_open_devices(self):
        stop = Event()
        with patch.object(hidpp, 'inventory', return_value=[]) as inventory, \
             patch.object(hidpp.kernel, 'CreateFileW') as opened:
            self.assertEqual(hidpp.scan(stop), [])
            stop.set()
            self.assertEqual(hidpp.scan(stop), [])
        inventory.assert_called_once_with('046D:C52B', descriptors=True)
        opened.assert_not_called()

    def test_mismatched_ambiguous_or_incomplete_collections_are_rejected(self):
        for rows in ([collection(1), collection(2, 'other')],
                     [collection(1), collection(2), collection(1, 'other')],
                     [collection(1), dict(collection(2), usage_page=1)],
                     [collection(1), dict(collection(2), input_bytes=7)],
                     [collection(1)]):
            with self.subTest(rows=rows), patch.object(hidpp, 'inventory', return_value=rows), \
                 patch.object(hidpp.kernel, 'CreateFileW') as opened:
                with self.assertRaises(OSError):
                    hidpp.scan(Event())
                opened.assert_not_called()

    def test_second_open_failure_closes_first_handle(self):
        with patch.object(hidpp, 'inventory', return_value=[collection(2), collection(1)]), \
             patch.object(hidpp.kernel, 'CreateFileW', side_effect=[10, C.c_void_p(-1).value]), \
             patch.object(hidpp.kernel, 'CloseHandle') as close:
            with self.assertRaises(OSError):
                hidpp.scan(Event())
            close.assert_called_once_with(10)

    def test_two_slots_follow_distinct_feature_indices_and_chunked_names(self):
        keyboard = b'Wireless Keyboard K270'
        mouse = b'MX Vertical Advanced Ergonomic Mouse'

        def exchange(handles, packet, stop):
            self.assertEqual(handles, [10, 11])
            self.assertEqual(len(packet), 7)
            self.assertEqual(packet[0], 0x10)
            slot = packet[1]
            if slot > 2:
                self.assertEqual(packet[2:], bytes.fromhex('00 0e 10 00 00'))
                return None
            index, name = (4, keyboard) if slot == 1 else (8, mouse)
            if packet[2:4] == bytes.fromhex('03 1e'):
                return name[packet[4]:packet[4]+16].ljust(16, b'\0')
            return {
                bytes.fromhex('00 0e 10 00 00'): bytes([index, 0, 0]),
                bytes.fromhex('00 0e 00 05 00'): bytes([3, 0, 0]),
                bytes.fromhex('03 0e 00 00 00'): bytes([len(name), 0, 0]),
                bytes([index, 0x0E, 0, 0, 0]): bytes([70 if slot == 1 else 50, 20, 0]),
                bytes([index, 0x1E, 0, 0, 0]): bytes([4, 0 if slot == 1 else 4, 0]),
            }[packet[2:]]

        with patch.object(hidpp, 'inventory', return_value=[collection(2), collection(1)]), \
             patch.object(hidpp.kernel, 'CreateFileW', side_effect=[10, 11]) as opened, \
             patch.object(hidpp.kernel, 'CloseHandle') as closed, \
             patch.object(hidpp, '_exchange', side_effect=exchange) as query:
            items = hidpp.scan(Event())
        self.assertEqual(items, [hidpp.Reading(1, keyboard.decode(), 70, 0, 4, False),
                                 hidpp.Reading(2, mouse.decode(), 50, 0, 4, True)])
        self.assertEqual([c.args[0] for c in opened.call_args_list],
                         [collection(1)['path'], collection(2)['path']])
        self.assertEqual({c.args[1][1] for c in query.call_args_list}, set(range(1, 7)))
        self.assertEqual(closed.call_args_list, [call(11), call(10)])

    def test_unknown_level_never_becomes_a_zero_percent_alarm(self):
        for raw, status in [(0, 1), (0, 3), (255, 0)]:
            replies = [b'\x08\0\0', bytes([raw, 0, status]), b'\x04\x04\0', None]
            with patch.object(hidpp, '_exchange', side_effect=replies):
                item = hidpp._read_slot([], 2, Event())
            self.assertIsNone(item.percent)
            self.assertEqual(item.status, status)
            self.assertTrue(item.rechargeable)

    def test_missing_or_invalid_feature_skips_the_device(self):
        for reply in (None, b'\0\0\0', b'\x80\0\0', b'\xff\0\0'):
            with patch.object(hidpp, '_exchange', return_value=reply) as query:
                self.assertIsNone(hidpp._read_slot([], 1, Event()))
                self.assertEqual(query.call_count, 1)


class ExchangeTests(unittest.TestCase):
    packet = bytes.fromhex('10 02 08 0e 00 00 00')

    def test_unrelated_reports_are_ignored_until_matching_long_reply(self):
        short, long, write, other, error, next_read = (Mock() for _ in range(6))
        write.finish.return_value = self.packet
        short.finish.return_value = bytes.fromhex('10 01 08 0e 00 00 00')  # wrong slot
        other.finish.return_value = bytes.fromhex('10 02 08 01 00 00 00')  # wrong software
        error.finish.return_value = bytes.fromhex('10 02 8f 08 01 09 00')  # unrelated error
        long.finish.return_value = bytes.fromhex('11 02 08 0e 32 14 00') + bytes(13)
        operations = [short, long, write, other, error, next_read]
        with patch.object(hidpp, 'Pending', side_effect=operations) as pending, \
             patch.object(hidpp, '_wait', side_effect=[0, 0, 0, 0, 1]):
            result = hidpp._exchange([10, 11], self.packet, Event())
        self.assertEqual(result, bytes([50, 20]) + bytes(14))
        self.assertEqual(pending.call_args_list[:3],
                         [call(10, 7), call(11, 20), call(10, self.packet, write=True)])
        for op in operations:
            op.close.assert_called_once_with()

    def test_timeout_error_or_cancellation_closes_all_operations(self):
        for index in (None, 0, 1):
            short, long, write = Mock(), Mock(), Mock()
            write.finish.return_value = self.packet
            short.finish.return_value = bytes.fromhex('10 02 8f 08 0e 09 00')
            long.finish.return_value = bytes.fromhex('11 02 ff 08 0e 09 00') + bytes(13)
            with patch.object(hidpp, 'Pending', side_effect=[short, long, write]), \
                 patch.object(hidpp, '_wait', side_effect=[0, index]):
                self.assertIsNone(hidpp._exchange([10, 11], self.packet, Event()))
            for op in (short, long, write):
                op.close.assert_called_once_with()

    def test_cancellation_while_waiting_prevents_further_requests(self):
        short, long, write = Mock(), Mock(), Mock()
        stop = Event()
        with patch.object(hidpp, 'Pending', side_effect=[short, long, write]) as pending, \
             patch.object(hidpp, '_wait', side_effect=lambda *_: stop.set()):
            self.assertIsNone(hidpp._exchange([10, 11], self.packet, stop))
            self.assertIsNone(hidpp._exchange([10, 11], self.packet, stop))
            self.assertEqual(pending.call_count, 3)
        for op in (short, long, write):
            op.close.assert_called_once_with()
