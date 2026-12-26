"""Lightweight, read-once views of the monitor's lower panels during a drag."""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont, ttk


class DetailPreview:
    def __init__(self, canvas, widget, lookup=None):
        self.canvas = canvas
        self.lookup = lookup or ttk.Style(widget).lookup
        self.width, self.height = widget.winfo_width(), widget.winfo_height()
        self.boxes = []
        self.labels = []
        self.points = []
        if isinstance(widget, ttk.Notebook):
            self._notebook(widget)
        else:
            # Plain Tk widgets already carry the current palette and font.
            self.boxes.append((0, 0, 0, self.height, widget['background'], self.lookup('TFrame', 'bordercolor')))
            if isinstance(widget, tk.Text):
                self._events(widget)
            else:
                for item in widget.find_all():
                    kind = widget.type(item)
                    if kind == 'line':
                        self.points = widget.coords(item)
                        self.stroke = widget.itemcget(item, 'fill')
                    elif kind == 'text':
                        self._label(*widget.coords(item), widget.itemcget(item, 'text'),
                                    widget.itemcget(item, 'font'), widget.itemcget(item, 'fill'), 'nw',
                                    widget.itemcget(item, 'width') or 0)

    def _box(self, x, y, right, bottom, style, state=(), field=False):
        background = self.lookup(style, 'fieldbackground', state) if field else ''
        self.boxes.append((x, y, right, bottom, background or self.lookup(style, 'background', state),
                           self.lookup(style, 'bordercolor', state)))

    def _label(self, x, y, text, font, color, anchor='w', wrap=0):
        self.labels.append((x, y, dict(text=text, font=font, fill=color, anchor=anchor, width=wrap)))

    def _events(self, events):
        # Cache only visible display lines, even for a long, scrolled event log.
        index = events.index('@0,0')
        while info := events.dlineinfo(index):
            x, y, _, height, _ = info
            if y + height > self.height:
                break
            self._label(x, y, events.get(index, f'{index} display lineend'),
                        events['font'], events['foreground'], 'nw')
            following = events.index(f'{index} +1 display lines')
            if following == index:
                break
            index = following

    def _notebook(self, tabs):
        page = tabs.nametowidget(tabs.select())
        ox, oy = tabs.winfo_rootx(), tabs.winfo_rooty()
        top = page.winfo_rooty() - oy
        self._box(0, top, 0, self.height, 'TFrame')
        left = 0
        for tab in tabs.tabs():
            state = ('selected',) if tab == str(page) else ()
            if tabs.tab(tab, 'state') == 'disabled':
                state += ('disabled',)
            font = tkfont.Font(root=tabs, font=self.lookup('TNotebook.Tab', 'font', state))
            title = tabs.tab(tab, 'text')
            right = left + font.measure(title) + 16
            self._box(left, 1, right, top, 'TNotebook.Tab', state)
            self._label(left + 8, top / 2, title, font, self.lookup('TNotebook.Tab', 'foreground', state))
            left = right
        children = page.winfo_children()
        while children:
            child = children.pop()
            x, y = child.winfo_rootx() - ox, child.winfo_rooty() - oy
            w, h = child.winfo_width(), child.winfo_height()
            if isinstance(child, ttk.Treeview):
                self._table(child, x, y, w, h)
            elif isinstance(child, (ttk.Label, ttk.Checkbutton, ttk.Spinbox)):
                style = str(child['style'] or child.winfo_class())
                state = child.state()
                font = self.lookup(style, 'font', state)
                ink = self.lookup(style, 'foreground', state)
                if isinstance(child, ttk.Label):
                    self._label(x + 2, y + 1, child['text'], child['font'] or font,
                                child['foreground'] or ink, 'nw', child['wraplength'] or 0)
                elif isinstance(child, ttk.Checkbutton):
                    mark = '☑ ' if 'selected' in state else '☐ '
                    self._label(x, y + h / 2, mark + child['text'], font, ink)
                else:
                    self._box(x, y, x + w, y + h, style, state, field=True)
                    self._label(x + 4, y + h / 2, child.get(), font, ink)
            else:
                children.extend(child.winfo_children())

    def _table(self, tree, x, y, w, h):
        columns = tree['columns']
        widths = [tree.column(col, 'width') for col in columns]
        start = x - round(sum(widths) * tree.xview()[0])
        items = tree.get_children()
        first = round(len(items) * tree.yview()[0])
        count = int(tree['height'])
        header = h - count * int(self.lookup('Treeview', 'rowheight') or 20) - 2
        edge = x + w - self.width
        self._box(x, y, edge, y + h, 'Treeview', field=True)
        self._box(x, y, edge, y + header, 'Treeview.Heading')
        rows = [(header / 2, [tree.heading(col, 'text') for col in columns], 'Treeview.Heading', ())]
        selected = set(tree.selection())
        for item in items[first:first + count]:
            if bounds := tree.bbox(item):
                state = ('selected',) if item in selected else ()
                if state:
                    self._box(x, y + bounds[1], edge, y + bounds[1] + bounds[3], 'Treeview', state)
                rows.append((bounds[1] + bounds[3] / 2, tree.item(item, 'values'), 'Treeview', state))
        fonts = {name: tkfont.Font(root=tree, font=self.lookup(name, 'font')) for name in ('Treeview', 'Treeview.Heading')}
        for center, values, name, state in rows:
            left = start
            font = fonts[name]
            ink = self.lookup(name, 'foreground', state)
            for width, value in zip(widths, values):
                anchor = 'center' if name == 'Treeview.Heading' else 'w'
                if left >= x:
                    text = str(value)
                    if font.measure(text) > width - 8:
                        text = text[:max(0, (width - 8) // font.measure('汉') - 1)] + '…'
                    self._label(left + (width / 2 if anchor == 'center' else 4), y + center, text, font, ink, anchor)
                left += width

    def draw(self, x, y, width):
        for left, top, right, bottom, color, edge in self.boxes:
            if right <= 0:  # Relative to the new right edge.
                right += width
            self.canvas.create_rectangle(x + left, y + top, x + right, y + bottom, fill=color, outline=edge)
        for dx, dy, options in self.labels:
            if dx < width:
                self.canvas.create_text(x + dx, y + dy, **options)
        if self.points:
            scale = (width - 24) / max(1, self.width - 24)
            coords = [y + n if i % 2 else x + 12 + (n - 12) * scale for i, n in enumerate(self.points)]
            self.canvas.create_line(*coords, fill=self.stroke, width=2)
