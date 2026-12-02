"""Launch the local Windows application."""

import os
from pathlib import Path
import sqlite3
import sys
import tkinter as tk

from .store import Store
from .ui import App
from .display import enable_windows_dpi_awareness


def set_window_icons(root, icon):
    """Give the native window distinct icon handles sized for its monitor."""
    from ctypes import WinDLL, wintypes

    user = WinDLL("user32")
    dpi_for_window = getattr(user, "GetDpiForWindow", None)
    metrics = getattr(user, "GetSystemMetricsForDpi", None)
    if dpi_for_window is None or metrics is None:
        return
    user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    user.GetAncestor.restype = wintypes.HWND
    dpi_for_window.argtypes = (wintypes.HWND,)
    dpi_for_window.restype = wintypes.UINT
    metrics.argtypes = (wintypes.INT, wintypes.UINT)
    user.LoadImageW.argtypes = (wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                               wintypes.INT, wintypes.INT, wintypes.UINT)
    user.LoadImageW.restype = wintypes.HANDLE
    user.SendMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user.SendMessageW.restype = wintypes.LPARAM
    user.DestroyIcon.argtypes = (wintypes.HICON,)
    previous_dpi = None
    owned = {}

    def refresh(event=None):
        nonlocal previous_dpi
        if event is not None and event.widget != root:
            return
        hwnd = user.GetAncestor(root.winfo_id(), 2)  # GA_ROOT
        dpi = dpi_for_window(hwnd)
        if not dpi or dpi == previous_dpi:
            return
        for kind, metric in ((0, 49), (1, 11)):  # ICON_SMALL / ICON_BIG, width metrics
            width, height = metrics(metric, dpi), metrics(metric + 1, dpi)
            handle = user.LoadImageW(None, str(icon), 1, width, height, 0x10)
            if handle:
                user.SendMessageW(hwnd, 0x0080, kind, handle)  # WM_SETICON
                if kind in owned:
                    user.DestroyIcon(owned[kind])
                owned[kind] = handle
        previous_dpi = dpi

    def release(event):
        if event.widget == root:
            for handle in owned.values():
                user.DestroyIcon(handle)

    root.bind("<Configure>", refresh, add="+")
    root.bind("<Destroy>", release, add="+")
    refresh()


def main() -> None:
    enable_windows_dpi_awareness()
    if sys.platform == "win32":
        from ctypes import WinDLL, c_wchar_p, c_uint, c_void_p

        # Register the application with Explorer before Tk creates its window.
        set_app_id = WinDLL("shell32").SetCurrentProcessExplicitAppUserModelID
        set_app_id.argtypes = (c_wchar_p,)
        set_app_id("TimeLifeFlow.Desktop")
        add_font = WinDLL("gdi32").AddFontResourceExW
        add_font.argtypes = (c_wchar_p, c_uint, c_void_p)
        for font_file in Path(__file__).with_name("fonts").glob("*.otf"):
            add_font(str(font_file), 0x10, None)  # FR_PRIVATE: available only in this process.
    root = tk.Tk()
    root.withdraw()
    icon = Path(__file__).with_name("time-life-flow.ico")
    data_dir = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Time Life Flow"
    store = None
    try:
        if icon.is_file():
            root.iconbitmap(default=str(icon))
        store = Store(data_dir / "data.sqlite3")
        App(root, store, icon)
    except (OSError, sqlite3.Error, ValueError, tk.TclError) as error:
        root.title("Time Life Flow")
        root.configure(bg="#1B1C1E")
        text = tk.Label(root, text=f"Не удалось открыть приложение.\n{error}", wraplength=580, bg="#1B1C1E",
                        fg="#EBECEB", font=("Segoe UI", 11), padx=24, pady=24, justify="left")
        text.pack(fill="both", expand=True)
        root.deiconify()
        try:
            root.mainloop()
        finally:
            if store:
                store.db.close()
        return
    if sys.platform == "win32":
        root.state("zoomed")
    root.deiconify()
    if sys.platform == "win32" and icon.is_file():
        set_window_icons(root, icon)
    try:
        root.mainloop()
    finally:
        store.db.close()
