"""Monitor window colours. Use the app preference independently of the taskbar."""
import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
import winreg


MODES = {'system': '跟随系统', 'light': '浅色', 'dark': '深色'}


def windows_dark(setting='AppsUseLightTheme'):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as key:
            return winreg.QueryValueEx(key, setting)[0] == 0
    except OSError:
        return False


def palette_for(mode):
    if mode == 'dark':
        return DARK
    if mode == 'light':
        return LIGHT
    return DARK if windows_dark() else LIGHT


@dataclass(frozen=True)
class Palette:
    page: str
    surface: str
    ink: str
    muted: str
    border: str
    button: str
    hover: str
    pressed: str
    selection: str
    metric: str
    diagnostic: str
    battery: str
    accent: str
    warning: str
    track: str
    trough: str
    thumb: str


DARK = Palette(
    page='#191c21', surface='#242930', ink='#eef2f6', muted='#b1bdca',
    border='#444d59', button='#2e353e', hover='#3a4653', pressed='#202731',
    selection='#185779', metric='#83cdfa', diagnostic='#ffb680', battery='#f2ce84',
    accent='#66dcc9', warning='#ff9875', track='#414b57', trough='#171a1f', thumb='#586574',
)
LIGHT = Palette(
    page='#f4f6fa', surface='#ffffff', ink='#182636', muted='#546477',
    border='#a0acba', button='#e6ebf1', hover='#d7e3ef', pressed='#c2d5e7',
    selection='#265e83', metric='#185c87', diagnostic='#8a3900', battery='#8a5900',
    accent='#007e72', warning='#b73e17', track='#e3e9ef', trough='#e1e7ee', thumb='#a6b2bf',
)


def apply_styles(style, p):
    """Override clam's state maps as well as its default colours."""
    style.configure('.', background=p.page, foreground=p.ink, bordercolor=p.border,
                    lightcolor=p.page, darkcolor=p.page, focuscolor=p.metric,
                    fieldbackground=p.surface, troughcolor=p.trough, arrowcolor=p.ink,
                    selectbackground=p.selection, selectforeground='white')
    style.map('.', background=[('disabled', p.page), ('active', p.button)],
              foreground=[('disabled', p.muted)], selectbackground=[('!focus', p.selection)])
    for name in ('TFrame', 'TLabel', 'TLabelframe', 'TLabelframe.Label', 'TNotebook'):
        style.configure(name, background=p.page, foreground=p.ink)
    style.configure('Metric.TLabel', foreground=p.metric)
    style.configure('Diagnostic.TLabel', foreground=p.diagnostic)
    style.configure('Battery.TLabel', foreground=p.battery)

    for name in ('TButton', 'Treeview.Heading', 'TSpinbox'):
        style.configure(name, background=p.button, foreground=p.ink,
                        lightcolor=p.button, darkcolor=p.button)
        states = [('disabled', p.surface), ('pressed', p.pressed), ('active', p.hover)]
        style.map(name, background=states, lightcolor=states, darkcolor=states,
                  bordercolor=[('focus', p.metric), ('active', p.muted)])
    style.configure('TSpinbox', fieldbackground=p.surface, insertcolor=p.ink)
    style.map('TSpinbox', arrowcolor=[('disabled', p.muted), ('active', p.metric)])
    for name in ('TCheckbutton', 'TRadiobutton'):
        style.configure(name, background=p.page, indicatorbackground=p.surface,
                        indicatorforeground=p.ink, foreground=p.ink)
        style.map(name, indicatorbackground=[('disabled', p.button), ('pressed', p.pressed),
                                             ('selected', p.selection), ('active', p.hover)],
                  background=[('active', p.button)])

    style.configure('Treeview', background=p.surface, fieldbackground=p.surface,
                    foreground=p.ink, lightcolor=p.surface, darkcolor=p.surface)
    style.map('Treeview', foreground=[('disabled', p.muted), ('selected', 'white')],
              background=[('disabled', p.button), ('selected', p.selection)],
              bordercolor=[('focus', p.metric)])
    tabs = [('selected', p.page), ('active', p.hover), ('!selected', p.button)]
    style.map('TNotebook.Tab', background=tabs, lightcolor=tabs, darkcolor=tabs,
              foreground=[('selected', p.metric), ('!selected', p.ink)])
    for name in ('Vertical.TScrollbar', 'Horizontal.TScrollbar'):
        style.configure(name, background=p.thumb, arrowcolor=p.ink, troughcolor=p.trough,
                        lightcolor=p.thumb, darkcolor=p.thumb, bordercolor=p.trough)
        states = [('disabled', p.button), ('pressed', p.metric), ('active', p.muted)]
        style.map(name, background=states, lightcolor=states, darkcolor=states,
                  arrowcolor=[('active', p.page), ('disabled', p.muted)])


def title_bar(window, palette):
    """Opt in to the Windows dark frame when the Tk wrapper HWND is ready."""
    if not window.winfo_ismapped():
        return
    try:
        user = C.WinDLL('user32')
        user.GetAncestor.argtypes = [W.HWND, W.UINT]
        user.GetAncestor.restype = W.HWND
        hwnd = user.GetAncestor(window.winfo_id(), 2)  # GA_ROOT
        set_attribute = C.WinDLL('dwmapi').DwmSetWindowAttribute
        set_attribute.argtypes = [W.HWND, W.DWORD, C.c_void_p, W.DWORD]
        value = W.BOOL(palette is DARK)
        set_attribute(hwnd, 20, C.byref(value), C.sizeof(value))  # DWMWA_USE_IMMERSIVE_DARK_MODE
    except (OSError, AttributeError):
        pass  # A desktop without DWM keeps its native title bar.
