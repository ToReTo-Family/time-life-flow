"""Read the current display and fit the interface to its usable area."""

from dataclasses import dataclass
import sys


def enable_windows_dpi_awareness():
    """Set DPI awareness before creating the first Tk window."""
    if sys.platform != "win32":
        return
    from ctypes import WinDLL, c_void_p, wintypes

    user = WinDLL("user32", use_last_error=True)
    set_context = getattr(user, "SetProcessDpiAwarenessContext", None)
    if set_context is not None:
        set_context.argtypes = (c_void_p,)
        set_context.restype = wintypes.BOOL
        if set_context(-4) or set_context(-3):  # Per Monitor v2, then v1.
            return
    user.SetProcessDPIAware()


@dataclass(frozen=True)
class Display:
    width: int  # Work area, excluding the taskbar.
    height: int
    dpi: int

    @property
    def scale(self):
        return min(self.dpi / 96, self.width / 940, self.height / 710)

    def pixels(self, size):
        return max(1, round(size * self.scale))

    def window_size(self):
        return (min(self.pixels(1250), self.width - self.pixels(24)),
                min(self.pixels(810), self.height - self.pixels(60)))


class DisplayReader:
    def __init__(self):
        self.user = None
        if sys.platform != "win32":
            return
        from ctypes import Structure, WinDLL, POINTER, wintypes

        class MonitorInfo(Structure):
            _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT),
                        ("work", wintypes.RECT), ("flags", wintypes.DWORD)]

        self.info_type = MonitorInfo
        self.user = WinDLL("user32")
        self.user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
        self.user.GetAncestor.restype = wintypes.HWND
        self.user.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
        self.user.MonitorFromWindow.restype = wintypes.HANDLE
        self.user.GetMonitorInfoW.argtypes = (wintypes.HANDLE, POINTER(MonitorInfo))
        self.user.GetMonitorInfoW.restype = wintypes.BOOL
        self.get_dpi = getattr(self.user, "GetDpiForWindow", None)
        if self.get_dpi is not None:
            self.get_dpi.argtypes = (wintypes.HWND,)
            self.get_dpi.restype = wintypes.UINT

    def read(self, root):
        width, height = root.winfo_screenwidth(), root.winfo_screenheight()
        # Retain Tk's initial system DPI as a fallback, even after changing tk scaling.
        dpi = getattr(root, "_initial_display_dpi", None)
        if dpi is None:
            dpi = round(root.winfo_fpixels("1i"))
            root._initial_display_dpi = dpi
        if self.user is not None:
            from ctypes import byref, sizeof

            child = root.winfo_id()
            hwnd = self.user.GetAncestor(child, 2) or child  # GA_ROOT
            native_dpi = self.get_dpi(hwnd) if self.get_dpi is not None else 0
            dpi = native_dpi or dpi
            monitor = self.user.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
            info = self.info_type()
            info.size = sizeof(info)
            if monitor and self.user.GetMonitorInfoW(monitor, byref(info)):
                width = info.work.right - info.work.left
                height = info.work.bottom - info.work.top
        return Display(width, height, dpi)
