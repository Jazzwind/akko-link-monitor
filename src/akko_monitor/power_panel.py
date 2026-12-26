"""Small, DPI-scaled battery views. All Tk operations run on the main thread."""
import ctypes as C
from functools import lru_cache
from ctypes import wintypes as W
import tkinter as tk
from tkinter import font as tkfont
from .appearance import DARK, LIGHT, windows_dark


class MonitorInfo(C.Structure):
    _fields_ = [('size', W.DWORD), ('screen', W.RECT), ('work', W.RECT), ('flags', W.DWORD)]


def work_area(x, y, root):
    user = C.WinDLL('user32')
    user.MonitorFromPoint.argtypes = [W.POINT, W.DWORD]
    user.MonitorFromPoint.restype = W.HANDLE
    user.GetMonitorInfoW.argtypes = [W.HANDLE, C.POINTER(MonitorInfo)]
    info = MonitorInfo(C.sizeof(MonitorInfo))
    if user.GetMonitorInfoW(user.MonitorFromPoint(W.POINT(x, y), 2), C.byref(info)):
        r = info.work
        return r.left, r.top, r.right, r.bottom
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def placement(area, anchor, width, height, gap):
    left, top, right, bottom = area
    x, y = anchor
    # Keep the panel above a bottom taskbar or below a top taskbar.
    x = x - width // 2
    y = y - height - gap if y >= (top + bottom) / 2 else y + gap
    return (max(left + gap, min(x, right - width - gap)),
            max(top + gap, min(y, bottom - height - gap)))


def dark_taskbar():
    return windows_dark('SystemUsesLightTheme')


class BatteryView(tk.Canvas):
    """Three compact columns in the dashboard, larger rows in the flyout."""
    def __init__(self, parent, *, compact=False, dark=False):
        self.scale = parent.winfo_fpixels('1i') / 96
        self.compact = compact
        super().__init__(parent, width=1, height=1, highlightthickness=0, takefocus=False)
        self.small = tkfont.Font(self, family='Microsoft YaHei UI', size=-self.px(12))
        self.name = tkfont.Font(self, family='Microsoft YaHei UI', size=-self.px(13 if compact else 14),
                                weight='bold')
        self.value = tkfont.Font(self, family='Microsoft YaHei UI', size=-self.px(16 if compact else 19),
                                 weight='bold')
        self.rows = ()
        self.set_palette(DARK if dark else LIGHT)
        self.measure = lru_cache(maxsize=256)(lambda key, text: getattr(self, key).measure(text))
        self.bind('<Configure>', lambda e: self.draw(e.width))

    def set_palette(self, palette):
        self.bg, self.ink, self.muted = palette.surface, palette.ink, palette.muted
        self.track, self.accent, self.warn = palette.track, palette.accent, palette.warning
        self.configure(background=self.bg)
        if self.rows:
            self.draw(self.winfo_width())

    def px(self, n):
        return round(n * self.scale)

    def show(self, rows):
        if self.rows != rows:
            self.rows = rows
            self.draw(self.winfo_width())

    def text_fit(self, canvas, x, y, text, key, width, color):
        if width <= 0:
            return
        if self.measure(key, text) > width:
            while text and self.measure(key, text + '…') > width:
                text = text[:-1]
            text += '…'
        canvas.create_text(x, y, text=text, font=getattr(self, key), fill=color, anchor='w')

    def glyph(self, x, y, kind, color):
        p = self.px
        def line(*coords, width=1.6):
            self.create_line(*[(x if i % 2 == 0 else y) + p(v) for i,v in enumerate(coords)],
                             width=p(width), fill=color, capstyle='round', joinstyle='round')
        if kind == 'mouse':
            self.create_oval(x-p(9), y-p(14), x+p(9), y+p(14), outline=color, width=p(1.8))
            line(0,-8,0,-3,width=2)
        elif kind == 'keyboard':
            line(-13,-9,13,-9,14,-8,14,8,13,9,-13,9,-14,8,-14,-8,-13,-9)
            for dy in (-4,0):
                for dx in (-9,-3,3,9):
                    line(dx-0.6,dy,dx+0.6,dy)
            line(-6,4,6,4)
        else:
            self.create_rectangle(x-p(11), y-p(7), x+p(10), y+p(7), outline=color, width=p(1.8))
            line(13,-2,13,2,width=2)

    def draw(self, width):
        if width < 2 or not self.rows:
            return
        self.delete('all')
        needed = self.paint(self, 0, 0, width)
        if int(self.cget('height')) != needed:
            self.configure(height=needed)

    def paint(self, canvas, x0, y0, width):
        """Share the dashboard card layout with the interactive sizing canvas."""
        if not self.rows:
            return 1
        p = self.px
        columns = min(len(self.rows), max(1, width // p(182))) if self.compact else 1
        if len(self.rows) == 3 and columns == 2:
            columns = 1
        height = p(78 if not self.compact or columns > 1 else 64)
        needed = ((len(self.rows) + columns - 1) // columns) * height
        if canvas is not self:
            canvas.create_rectangle(x0, y0, x0+width, y0+needed, fill=self.bg, outline='')
        for i, row in enumerate(self.rows):
            col = i % columns
            y = y0 + i // columns * height
            left, right = x0 + width * col // columns, x0 + width * (col + 1) // columns
            if col:
                canvas.create_line(left, y+p(12), left, y+height-p(12), fill=self.track)
            elif y != y0:
                canvas.create_line(x0+p(18), y, x0+width-p(18), y, fill=self.track)
            x = left + p(11 if self.compact else 68)
            end = right - p(11 if self.compact else 22)
            color = self.muted if row.stale or row.percent is None else self.accent
            if not row.stale and (row.alert or (row.percent is not None and row.percent < 30)):
                color = self.warn
            if not self.compact:
                self.glyph(left+p(34), y+height//2, row.kind, self.muted if row.stale else self.ink)
            center = y + height//2
            available = end-x-self.measure('value', row.value)-p(8)
            name = row.name
            if self.compact and self.measure('name', name) > available:
                name = name.removeprefix('罗技 ')
            self.text_fit(canvas, x, center-p(15), name, 'name', available, self.ink)
            canvas.create_text(end, center-p(15), text=row.value, fill=color, font=self.value, anchor='e')
            bar = center + p(3)
            canvas.create_line(x, bar, end, bar, width=p(4), capstyle='round', fill=self.track)
            if row.percent:
                canvas.create_line(x, bar, x+(end-x)*row.percent/100, bar, width=p(4),
                                   capstyle='round', fill=color)
            detail = row.detail
            if row.stale and row.percent is not None and '上次' not in detail:
                detail = '上次 · ' + detail
            self.text_fit(canvas, x, center+p(19), detail, 'small', end-x, self.muted)
        return needed


class PowerPanel:
    """One transient tool window, independent of the dashboard's visibility."""
    def __init__(self, root, refresh_akko, refresh_logitech, dashboard):
        self.root = root
        self.window = win = tk.Toplevel(root)
        win.withdraw()
        win.title('AKKO Link Monitor · 外设电量')
        win.overrideredirect(True)
        win.attributes('-toolwindow', True)
        win.attributes('-topmost', True)
        dark = dark_taskbar()
        self.view = view = BatteryView(win, dark=dark)
        p = view.px
        win.configure(bg='#49525e' if dark else '#bdc8d2', padx=1, pady=1)
        header = tk.Frame(win, bg=view.bg)
        header.pack(fill='x')
        tk.Label(header, text='外设电量', font=('Microsoft YaHei UI', -p(18), 'bold'),
                 fg=view.ink, bg=view.bg).pack(side='left', padx=p(18), pady=p(12))

        def button(parent, text, action, link=False):
            bg = view.bg if link else ('#323943' if dark else '#edf2f7')
            return tk.Button(parent, text=text, command=action, relief='flat', bd=0,
                             padx=p(10), pady=p(5), bg=bg, fg=view.accent if link else view.ink,
                             activebackground=view.track, activeforeground=view.ink,
                             disabledforeground=view.muted, font=('Microsoft YaHei UI', -p(13)),
                             cursor='hand2', highlightthickness=0)
        button(header, '关闭', self.hide, True).pack(side='right', padx=p(10))
        view.pack(fill='x')
        footer = tk.Frame(win, bg=view.bg, padx=p(14), pady=p(14))
        footer.pack(fill='x')
        button(footer, '连接诊断', dashboard, True).pack(side='left')
        self.logi_button = button(footer, '刷新罗技', refresh_logitech)
        self.logi_button.pack(side='right', padx=p(4))
        self.akko_button = button(footer, '刷新 AKKO', refresh_akko)
        self.akko_button.pack(side='right', padx=p(4))
        win.bind('<Escape>', self.hide)
        win.bind('<FocusOut>', self._focus_out)
        win.protocol('WM_DELETE_WINDOW', self.hide)
        self.anchor = None
        self.layout = None

    def _focus_out(self, event):
        if self.anchor and event.widget == self.window:
            self.window.after_idle(self._dismiss_if_inactive)

    def _dismiss_if_inactive(self):
        if self.anchor:
            focused = self.window.focus_displayof()
            if not focused or focused.winfo_toplevel() != self.window:
                self.hide()

    def hide(self, event=None):
        self.anchor = None
        self.window.withdraw()

    def show(self, x, y, rows, busy, akko_busy):
        self.anchor = (x, y)
        self.layout = None
        self.update(rows, busy, akko_busy)
        self.window.deiconify()
        self.window.lift()
        self.window.focus_force()

    def update(self, rows, busy, akko_busy):
        if not self.anchor:
            return
        self.logi_button.configure(text='罗技读取中' if busy else '刷新罗技',
                                   state='disabled' if busy else 'normal')
        self.akko_button.configure(text='AKKO 读取中' if akko_busy else '刷新 AKKO',
                                   state='disabled' if akko_busy else 'normal')
        self.view.show(rows)
        if self.layout == len(rows):
            return
        self.layout = len(rows)
        p = self.view.px
        width = p(368)
        self.view.draw(width - 2)
        self.window.update_idletasks()
        height = self.window.winfo_reqheight()
        x, y = placement(work_area(*self.anchor, self.root), self.anchor, width, height, p(10))
        # Tk treats a '-' immediately after the size as an offset from the
        # right/bottom. A literal '+' prefix preserves negative monitor origins.
        self.window.geometry(f'{width}x{height}+{x}+{y}')
