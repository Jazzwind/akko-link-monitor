"""Interactive Windows sizing: reflow one canvas while the edge is held."""
import ctypes as C
from ctypes import wintypes as W
from functools import cache
import tkinter as tk
from tkinter import ttk

from .power_panel import BatteryView
from .resize_details import DetailPreview
from .scroll_page import FlowFrame, flow_layout


class GuiThreadInfo(C.Structure):
    _fields_ = [('cbSize', W.DWORD), ('flags', W.DWORD), ('active', W.HWND),
                ('focus', W.HWND), ('capture', W.HWND), ('menu', W.HWND),
                ('move_size', W.HWND), ('caret', W.HWND), ('rect', W.RECT)]


_user = C.WinDLL('user32')
_user.GetGUIThreadInfo.argtypes = [W.DWORD, C.POINTER(GuiThreadInfo)]
_user.GetGUIThreadInfo.restype = W.BOOL
_user.GetAncestor.argtypes = [W.HWND, W.UINT]
_user.GetAncestor.restype = W.HWND
_kernel = C.WinDLL('kernel32')
_kernel.GetCurrentThreadId.restype = W.DWORD
GUI_INMOVESIZE = 2
GA_ROOT = 2


def sizing(root):
    """Check only our GUI thread, from Tk's own event loop."""
    info = GuiThreadInfo(C.sizeof(GuiThreadInfo))
    return bool(_user.GetGUIThreadInfo(_kernel.GetCurrentThreadId(), C.byref(info))
                and info.flags & GUI_INMOVESIZE and info.move_size
                and info.move_size == _user.GetAncestor(root.winfo_id(), GA_ROOT))


class LiveResize:
    """Swap the packed page for a single drawing surface during an edge drag."""
    def __init__(self, page):
        self.page = page
        self.root = root = page.winfo_toplevel()
        bg = page.viewport['background']
        root.configure(background=bg)
        self.canvas = tk.Canvas(root, background=bg, highlightthickness=0, takefocus=False)
        self.canvas.bind('<Configure>', lambda event: self.draw(event.width, event.height))
        self.canvas.bind('<Unmap>', lambda event: self.end())
        self.layout = None
        self.pending = None
        self.binding = root.bind('<Configure>', self._configure, add='+')

    def _configure(self, event):
        if event.widget is not self.root or self.layout:
            return
        # A title-bar move also enters the native sizing loop, but keeps the
        # page dimensions. Programmatic geometry changes use normal layout.
        if (event.width, event.height) != (self.page.winfo_width(), self.page.winfo_height()):
            if sizing(self.root):
                self.begin()

    def _check_release(self):
        self.pending = None
        if sizing(self.root):
            self.pending = self.root.after(12, self._check_release)
        else:
            self.end()

    def begin(self):
        if self.layout or not self.page.content.winfo_ismapped():
            return
        # Only share style lookups within this drag. The next one may use a
        # different theme, font size or disabled/selected control state.
        self.lookup = cache(ttk.Style(self.page).lookup)
        bar = 'Vertical.TScrollbar'
        state = self.page.vertical.state()
        self.trough = self.lookup(bar, 'troughcolor', state)
        self.thumb_fill = self.lookup(bar, 'background', state)
        self.thumb_edge = self.lookup(bar, 'bordercolor', state)
        self.bar_width = self.page.vertical.winfo_width()
        self.offset = int(self.page.viewport.canvasy(0))
        self.at_bottom = self.offset > 0 and self.page.viewport.yview()[1] >= 1
        self.width = None
        self.layout = self._stack(self.page.content)
        self.draw(self.root.winfo_width(), self.root.winfo_height())
        self.page.pack_forget()
        self.canvas.pack(fill='both', expand=True)
        self.pending = self.root.after(12, self._check_release)

    def draw(self, width, height):
        if not self.layout or width <= self.bar_width or height < 2:
            return
        try:
            c = self.canvas
            right = width - self.bar_width
            if width != self.width:
                self.width = width
                c.delete('all')
                self.total = self.layout(0, 0, right)
                self.track = c.create_rectangle(0, 0, 0, 0, fill=self.trough, outline='')
                self.thumb = c.create_rectangle(0, 0, 0, 0, fill=self.thumb_fill, outline=self.thumb_edge)
            # Only the scrollbar and clipping change on a vertical drag.
            limit = max(0, self.total-height)
            top = limit if self.at_bottom else min(self.offset, limit)
            c.configure(scrollregion=(0, 0, width, max(height, self.total)))
            c.yview_moveto(top / max(height, self.total))
            ratio = height / max(height, self.total)
            c.coords(self.track, right, top, width, top+height)
            c.coords(self.thumb, right, top+top*ratio, width-1, top+(top+height)*ratio)
        except Exception:
            self.end()
            raise

    def end(self):
        if not self.layout:
            return
        if self.pending is not None:
            self.root.after_cancel(self.pending)
            self.pending = None
        self.layout = None
        self.canvas.pack_forget()
        self.page.pack(fill='both', expand=True)
        self.canvas.delete('all')

    def close(self):
        self.root.unbind('<Configure>', self.binding)
        self.end()

    def _stack(self, frame):
        # Capture actual packed margins and gaps once. Reuse the text, fonts
        # and requested button sizes; Tk still measures the wrapped lines.
        children = []
        for widget in frame.pack_slaves():
            pad = widget.pack_info()['pady']
            before, after = pad if isinstance(pad, tuple) else (pad, pad)
            children.append((int(before), self._renderer(widget), int(after)))
        first = frame.pack_slaves()[0]
        inset = first.winfo_x()
        top = first.winfo_y() - children[0][0]

        def stack(x, y, width):
            offset = top
            for before, draw, after in children:
                offset += before
                offset += draw(x+inset, y+offset, width-2*inset) + after
            return offset + inset
        return stack

    def _renderer(self, widget):
        c = self.canvas
        if isinstance(widget, BatteryView):
            return lambda x, y, width: widget.paint(c, x, y, width)
        if isinstance(widget, ttk.Label):
            style = str(widget.cget('style') or 'TLabel')
            state = widget.state()
            font = widget.cget('font') or self.lookup(style, 'font', state)
            ink = widget.cget('foreground') or self.lookup(style, 'foreground', state)
            text = widget.cget('text')

            def label(x, y, width):
                item = c.create_text(x+2, y+2, anchor='nw', font=font, fill=ink,
                                     text=text, width=max(1, width-4))
                return c.bbox(item)[3] - y + 2
            return label
        if isinstance(widget, ttk.LabelFrame):
            title = widget.cget('text')
            font = self.lookup('TLabelframe.Label', 'font')
            ink = self.lookup('TLabelframe.Label', 'foreground')
            edge = self.lookup('TLabelframe', 'bordercolor')
            fill = self.lookup('TLabelframe', 'background')
            stack = self._stack(widget)
            header = widget.pack_slaves()[0]
            border = header.winfo_y() - header.winfo_x()

            def group(x, y, width):
                box = c.create_rectangle(0, 0, 0, 0, fill=fill, outline=edge)
                c.create_text(x+2, y-1, anchor='nw', font=font, fill=ink, text=title)
                height = stack(x, y, width)
                c.coords(box, x, y+border, x+width-1, y+height-1)
                return height
            return group
        if isinstance(widget, FlowFrame):
            buttons = []
            for b in widget.items:
                style, state = str(b.cget('style') or 'TButton'), b.state()
                appearance = (b.cget('text'), self.lookup(style, 'font', state),
                              self.lookup(style, 'foreground', state), self.lookup(style, 'background', state),
                              self.lookup(style, 'bordercolor', state))
                buttons.append((appearance, b.winfo_reqwidth(), b.winfo_reqheight()))

            def flow(x, y, width):
                layout, height = flow_layout(buttons, width)
                for (text, font, ink, fill, edge), dx, dy, w, h in layout:
                    left, top = x+dx, y+dy
                    c.create_rectangle(left, top, left+w-1, top+h-1, fill=fill, outline=edge)
                    c.create_text(left+w//2, top+h//2, font=font, fill=ink, text=text)
                return height
            return flow
        detail = DetailPreview(c, widget, self.lookup)
        height = widget.winfo_height()

        def fixed(x, y, width):
            detail.draw(x, y, width)
            return height
        return fixed
