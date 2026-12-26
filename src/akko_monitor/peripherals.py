"""Presentation snapshots and on-demand Logitech reads, separate from AKKO telemetry."""
from dataclasses import asdict, dataclass
import json
import queue
import threading
import time

from . import logitech
from .paths import save_json


@dataclass(frozen=True)
class BatteryRow:
    name: str
    kind: str
    percent: int | None
    detail: str
    stale: bool = False
    approximate: bool = False
    alert: bool = False
    state: str = ''

    @property
    def value(self):
        if self.percent is None:
            return self.state or '—'
        return ('约 ' if self.approximate else '') + f'{self.percent}%'

    def summary(self):
        value = self.value
        if self.stale and self.percent is not None:
            value += '（上次）'
        elif self.state and self.percent is not None:
            value += ' ' + self.state
        if self.kind == 'receiver':
            return self.name + '  ' + self.detail
        return self.name + '  ' + value


def akko_row(source, sample, preview=False, connected=None):
    current, status, previous, age, _ = sample
    stale = current == '' and previous != ''
    percent = previous if stale else current
    status_label = {
        'windows_cached': 'Windows 缓存',
        'windows_cached_connection_unknown_or_disconnected':
            '已断开 · Windows 缓存' if connected is False else '连接未确认 · Windows 缓存',
        'bluetooth_battery_unavailable': '暂无缓存',
        'last_cache_read_failed': '缓存读取失败',
        'queries_paused_idle': '闲置暂停',
        'queries_disabled': '自动查询已关',
        'last_query_failed': '读取失败',
        'manual_query_failed': '手动刷新失败',
        'manual_receiver_read': '手动读取',
        'wired_battery_protocol_unverified': '电量不可用',
        'not_queried_in_current_mode': '等待按键',
        'unavailable': '等待读取',
    }.get(status, '设备上报')
    via = source or ('2.4G' if percent != '' else '来源待确认')
    if preview or (not source and percent != ''):
        via += ' 电量来源预览'
    detail = via + ' · ' + status_label
    if age != '' and source != 'BT1':
        detail += ' · ' + age_label(age)
    return BatteryRow('AKKO 3098N', 'keyboard', None if percent == '' else percent, detail, stale)


def tooltip(rows, akko_age, error=None):
    akko = rows[0]
    known = '（最后已知）' if akko.stale else ''
    lines = [f'{akko.name}  {akko.value}{known} · {akko.detail}']
    lines.extend(row.summary() for row in rows[1:])
    if akko_age:
        lines.append('AKKO 距读取' + ('缓存 ' if 'BT1' in akko.detail else ' ') + akko_age)
    if error:
        lines.append(str(error))
    return '\n'.join(lines)


def age_label(seconds):
    if seconds < 60:
        return '刚刚'
    if seconds < 3600:
        return f'{int(seconds // 60)} 分钟前'
    return f'{int(seconds // 3600)} 小时前'


def logitech_row(item, age, reason=''):
    name = ' '.join(item.name.split())
    lower = name.lower()
    mouse = 'mouse' in lower or 'mx vertical' in lower
    if 'mx vertical' in lower:
        name = '罗技 MX Vertical'
    elif 'k270' in lower:
        name = '罗技 K270'
    elif len(name) > 20:
        name = name[:19] + '…'
    kind = 'mouse' if mouse else 'keyboard' if 'keyboard' in lower or 'k270' in lower else 'device'
    percent = 100 if item.status == 3 else item.percent
    state = {1:'充电中', 2:'即将充满', 3:'已充满', 4:'慢速充电',
             5:'电池异常', 6:'温度异常', 7:'充电异常'}.get(item.status, '')
    if item.status == 0 and percent is not None and percent < 30:
        state = '电量低'
    if reason or age >= 300:
        note = '上次读取' if not reason else reason
        return BatteryRow(name, kind, percent, note + ' · ' + age_label(age), True,
                          item.status != 3)
    power = '可充电' if item.rechargeable else '可换电池' if item.levels else '无线'
    detail = ' · '.join(filter(None, ('优联', state or power, age_label(age))))
    return BatteryRow(name, kind, percent, detail, approximate=item.status != 3,
                      alert=item.status in (5,6,7), state=state)


class LogitechBatteries:
    """The UI owns all state. A short-lived worker only posts completed snapshots."""
    def __init__(self, cache=None):
        self.present = None
        self.last_attempt = None
        self.samples = {}
        self.live = set()
        self.problem = ''
        self.results = queue.Queue()
        self.worker = None
        self.cancel = threading.Event()
        self.cache = cache
        if cache:
            self._load()

    def _load(self):
        # Older sessions can help identify a sleeping keyboard. Never restore
        # their "live" flag or use cached names to address a receiver.
        try:
            records = json.loads(self.cache.read_text(encoding='utf8'))
            for entry in records[:6]:
                age = time.time() - entry['at']
                item = logitech.Reading(**entry['reading'])
                if not (0 <= age < 7*86400 and type(item.slot) is int and 1 <= item.slot <= 6
                        and isinstance(item.name, str) and 0 < len(item.name) <= 96
                        and type(item.status) is int and 0 <= item.status <= 255
                        and type(item.levels) is int and type(item.rechargeable) is bool
                        and (item.percent is None or type(item.percent) is int and 1 <= item.percent <= 100)):
                    continue
                self.samples[item.slot] = (item, time.monotonic() - age)
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            pass

    def _save(self):
        offset = time.time() - time.monotonic()
        try:
            save_json(self.cache, [{'at': offset + stamp, 'reading': asdict(item)}
                                   for item, stamp in self.samples.values()])
        except OSError:
            pass  # Keep in-memory readings if the local cache is unavailable.

    @property
    def busy(self):
        return self.worker is not None

    def receiver_changed(self, present):
        if present == self.present:
            return
        self.present = present
        if present:
            self.refresh()
        else:
            self.cancel.set()
            self.live.clear()
            self.problem = '未检测到接收器'
            self.last_attempt = None

    def refresh(self, min_age=0):
        if self.busy:
            return
        if self.last_attempt is not None and time.monotonic() - self.last_attempt < min_age:
            return
        self.cancel = threading.Event()
        self.worker = threading.Thread(target=self._read, args=(self.cancel,),
                                       name='LogitechBattery', daemon=True)
        self.worker.start()

    def _read(self, cancel):
        try:
            items = logitech.scan(cancel)
            error = '' if items else '没有设备回应'
        except PermissionError:
            items, error = [], '无法访问接收器'
        except Exception:
            items, error = [], '读取失败，请重试'
        self.results.put((items, error, time.monotonic()))

    def poll(self):
        if not self.busy:
            return
        try:
            items, error, completed = self.results.get_nowait()
        except queue.Empty:
            return
        self.worker = None
        if self.cancel.is_set():
            if self.present:
                self.refresh()
            return
        self.last_attempt = completed
        self.problem = error
        self.live = {item.slot for item in items}
        if items:
            self.present = True
        for item in items:
            self.samples[item.slot] = (item, completed)
        if items and self.cache:
            self._save()

    def rows(self):
        if not self.samples:
            text = '正在读取…' if self.busy else self.problem or '正在检测…'
            return [BatteryRow('罗技优联', 'receiver', None, text)]
        now = time.monotonic()
        rows = []
        for slot, (item, stamp) in sorted(self.samples.items()):
            reason = '' if slot in self.live else '读取中' if self.busy else self.problem or '未响应'
            rows.append(logitech_row(item, now - stamp, reason))
        return sorted(rows, key=lambda r: r.kind != 'mouse')

    def stop(self):
        self.cancel.set()
        if self.worker:
            self.worker.join(2)
