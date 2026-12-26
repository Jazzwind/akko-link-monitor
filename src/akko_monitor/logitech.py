"""Read HID++ 2.0 battery and name data on one Unifying receiver."""
from contextlib import closing, ExitStack
import ctypes as C
from ctypes import wintypes as W
from dataclasses import asdict, dataclass
import json
import re
from threading import Event
import time

from .devices import inventory, kernel
from .hid_transport import Pending

kernel.WaitForMultipleObjects.argtypes = [W.DWORD, C.POINTER(W.HANDLE), W.BOOL, W.DWORD]
kernel.WaitForMultipleObjects.restype = W.DWORD


@dataclass(frozen=True)
class Reading:
    slot: int
    name: str
    percent: int | None
    status: int
    levels: int
    rechargeable: bool


def _paths():
    rows = inventory('046D:C52B', descriptors=True)
    if not rows:
        return None

    # The MI_02 collections share an instance prefix. Their final Windows
    # collection numbers differ, even when they belong to one USB device.
    paths = {}
    receiver = None
    for row in rows:
        match = re.search(r'&mi_02&col0([12])#([^#]+)&[0-9a-f]+#', row['path'], re.I)
        if not match:
            continue
        collection, prefix = int(match[1]), match[2].lower()
        if (receiver and prefix != receiver) or collection in paths:
            raise OSError('检测到多个罗技优联接收器，无法唯一匹配')
        receiver = prefix
        if row.get('open_error'):
            raise C.WinError(row['open_error'])
        size = 7 if collection == 1 else 20
        if (row.get('usage_page'), row.get('usage'), row.get('input_bytes'),
                row.get('output_bytes')) != (0xFF00, collection, size, size):
            raise OSError('罗技优联接收器的 HID++ 接口不匹配')
        paths[collection] = row['path']
    if len(paths) != 2:
        raise OSError('罗技优联接收器缺少 HID++ 接口')
    return paths[1], paths[2]


def _wait(operations, deadline, stop):
    """Wait for either report, checking for shutdown every 50 ms."""
    events = (W.HANDLE * len(operations))(*(op.ov.event for op in operations))
    while not stop.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        index = kernel.WaitForMultipleObjects(len(events), events, False,
                                              min(50, max(1, int(remaining * 1000))))
        if index < len(events):
            return index
        if index != 258:  # WAIT_TIMEOUT
            raise C.WinError(C.get_last_error())
    return None


def _exchange(handles, packet, stop):
    if stop.is_set():
        return None
    # Arm both collections before writing. A 7-byte request can have a
    # 20-byte reply or a short error such as "slot not paired".
    reads = []
    sizes = (7, 20)
    try:
        for handle, size in zip(handles, sizes):
            reads.append(Pending(handle, size))
        with closing(Pending(handles[0], packet, write=True)) as write:
            if _wait([write], time.monotonic() + 1, stop) is None:
                if stop.is_set():
                    return None
                raise TimeoutError('罗技电量查询发送超时')
            if len(write.finish(0)) != len(packet):
                raise OSError('罗技电量查询发送不完整')
        # The idle K270 can take several 500 ms radio intervals to respond.
        deadline = time.monotonic() + 1.6
        while True:
            index = _wait(reads, deadline, stop)
            if index is None:
                return None
            reply = reads[index].finish(0)
            if len(reply) == sizes[index] and reply[0] == 0x10 + index and reply[1] == packet[1]:
                if reply[2:4] == packet[2:4]:
                    return reply[4:]
                if reply[2] in (0x8F, 0xFF) and reply[3:5] == packet[2:4]:
                    return None
            # Ignore notifications and replies addressed to other software.
            reads[index].close()
            reads[index] = Pending(handles[index], sizes[index])
    finally:
        for read in reads:
            read.close()


def _name(query):
    feature = query(0, 0, b'\x00\x05')
    if not feature or not 0 < feature[0] < 0x80:
        return ''
    length = query(feature[0], 0)
    if not length or not 0 < length[0] <= 96:
        return ''
    raw = bytearray()
    while len(raw) < length[0]:
        chunk = query(feature[0], 1, bytes([len(raw)]))
        if not chunk:
            return ''
        raw.extend(chunk)
    name = raw[:length[0]].decode('utf-8', errors='replace')
    return ''.join(c for c in name if c.isprintable()).strip()


def _read_slot(handles, slot, stop):
    def query(feature, function, params=b''):
        # Low nibble 0xE is our HID++ software ID. Only GetFeature and
        # the two getters on each discovered feature are used.
        header = bytes([0x10, slot, feature, (function << 4) | 0xE])
        return _exchange(handles, header + params.ljust(3, b'\0'), stop)

    feature = query(0, 0, b'\x10\x00')
    if not feature or not 0 < feature[0] < 0x80:
        return None
    battery = query(feature[0], 0)
    if not battery:
        return None
    caps = query(feature[0], 1)
    name = _name(query) or f'罗技设备 {slot}'
    # 0x1000 can return zero for unavailable charge (e.g. while charging).
    # On devices reporting few levels this is a coarse estimate.
    percent = battery[0] if 1 <= battery[0] <= 100 else None
    return Reading(slot, name, percent, battery[2], caps[0] if caps else 0,
                   bool(caps and caps[1] & 4))


def scan(stop: Event) -> list[Reading]:
    """Query the six slots once. Sleeping and empty slots have no reading."""
    paths = None if stop.is_set() else _paths()
    if not paths:
        return []
    readings = []
    with ExitStack() as stack:
        handles = []
        for path, access in zip(paths, (0xC0000000, 0x80000000)):
            handle = kernel.CreateFileW(path, access, 3, None, 3, 0x40000000, None)
            if handle == C.c_void_p(-1).value:
                raise C.WinError(C.get_last_error())
            stack.callback(kernel.CloseHandle, handle)
            handles.append(handle)
        for slot in range(1, 7):
            if stop.is_set():
                break
            reading = _read_slot(handles, slot, stop)
            if reading and not stop.is_set():
                readings.append(reading)
    return readings


if __name__ == '__main__':
    print(json.dumps([asdict(r) for r in scan(Event())], ensure_ascii=False, indent=2))
