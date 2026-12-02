"""Windows desktop interface for the calendar and budget."""

import calendar
from collections import defaultdict
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
import re
import sqlite3
import sys
from time import monotonic
import tkinter as tk
from tkinter import ttk
from tkinter import font as tkfont
from uuid import uuid4
from PIL import Image, ImageOps, ImageTk

from .appearance import Action, PALETTES, clear_surfaces, rounded, surface, status_image, on_resize, mix, radio_image
from .store import TASK_COLUMNS, local_email, money, parse_money, repeat_dates
from .charts import BudgetCharts
from .display import DisplayReader


C = PALETTES["dark"]
MONTHS = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август",
          "сентябрь", "октябрь", "ноябрь", "декабрь")
WEEKDAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
TASK_STATES = {"open": "Запланировано", "done": "Выполнено", "partial": "Частично выполнено",
               "missed": "Не выполнено", "cancelled": "Отменено"}
OP_STATES = {"planned": "Запланировано", "posted": "Уже оплачено / получено", "cancelled": "Отменено"}
KINDS = {"income": "Доход", "expense": "Расход"}
NO_REPEAT = "Без повтора"
EVENT_REPEATS = {"Каждую неделю": "weekly", "Через неделю": "fortnight"}
PAYMENT_REPEATS = {"Еженедельно": "weekly", "Ежемесячно": "monthly"}
DAY_NOTES = (
    "Начните с одной задачи, которая продвинет день вперёд.",
    "Оставьте в расписании немного места для неожиданного.",
    "Выделите время на то, что важно именно вам.",
    "Хороший план оставляет время на паузу.",
    "Завершите одно важное дело, прежде чем браться за следующее.",
    "Посмотрите на неделю целиком, прежде чем добавлять новые дела.",
    "Выберите, что хотите успеть сегодня и что может подождать.",
)


def required(value):
    if not value.strip():
        raise ValueError("Заполните обязательные поля.")
    return value.strip()


def parse_day(value):
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise ValueError("Введите дату в формате ГГГГ-ММ-ДД.") from None


def parse_time(value):
    if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", value):
        raise ValueError("Введите время в формате ЧЧ:ММ.")
    try:
        return datetime.strptime(value, "%H:%M").time().isoformat(timespec="minutes")
    except ValueError:
        raise ValueError("Проверьте время начала и окончания.") from None


def minutes(value):
    hours, mins = map(int, value.split(":"))
    return hours * 60 + mins


def clock(value):
    return f"{value // 60:02d}:{value % 60:02d}"


def entry_state(row):
    return (row["outcome"] or "open") if row["status"] == "open" else row["status"]


def state_fields(state):
    return {"status": "open", "outcome": state} if state in ("partial", "missed") else {
        "status": state, "outcome": ""}


def button(parent, label, action, primary=False):
    return Action(parent, label, action, C, primary)


def label(parent, text, size=10, fg=None, bold=False, bg=None):
    return tk.Label(parent, text=text, bg=bg or parent.cget("bg"), fg=fg or C.text,
                    font=("Segoe UI", size, "bold" if bold else "normal"), anchor="w")


def validate_email(entry, hint, existing=None):
    value = entry.get()
    if not value.strip():
        hint.configure(text="Например, name@gmail.com или name@yandex.ru", fg=C.muted)
        return
    try:
        local_email(value)
    except ValueError as error:
        if value.strip().casefold() == existing:
            hint.configure(text="Сохранённый локальный адрес", fg=C.muted)
        else:
            hint.configure(text=str(error), fg=C.red)
    else:
        hint.configure(text="Формат адреса верный", fg=C.green)


class Overlay(tk.Canvas):
    """A modal surface inside the existing window."""

    def __init__(self, root, minimum_width=440):
        super().__init__(root, bg=C.bg, highlightthickness=0)
        self.previous_grab = root.grab_current()
        self.previous_focus = root.focus_get()
        px = getattr(getattr(root, "_flow_display", None), "pixels", lambda size: size)
        self.minimum_width = px(minimum_width)
        self.accept = None
        self.content = tk.Frame(self, bg=C.panel, padx=20, pady=16)
        self.embedded = self.create_window(16, 16, window=self.content, anchor="nw")
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.yview)
        self.configure(yscrollcommand=self.scrollbar.set)
        self.fit_callback = self.after_idle(self.fit)
        self.content.bind("<Configure>", self.fit)
        self.resize_binding = root.bind("<Configure>", self.resize, add="+")
        self.wheel_binding = root.bind("<MouseWheel>", self.wheel, add="+")
        self.place(relx=.5, rely=.5, anchor="center")
        self.bind("<Map>", lambda _: self.grab_set())

    def fit(self, _=None):
        width = max(self.minimum_width, self.content.winfo_reqwidth()) + 32
        if self.master.winfo_width() > 56:
            width = min(width, self.master.winfo_width() - 24)
        height = self.content.winfo_reqheight() + 32
        available = self.master.winfo_height() - 24
        visible = min(height, available) if available > 100 else height
        self.configure(width=width, height=visible, scrollregion=(0, 0, width, height))
        if visible < height:
            self.scrollbar.place(relx=1, rely=0, relheight=1, anchor="ne")
        else:
            self.scrollbar.place_forget()
        if self.itemcget(self.embedded, "width") != str(width - 32):
            self.itemconfigure(self.embedded, width=width - 32)
        size = (width, height, C.panel)
        if getattr(self, "_surface_size", None) != size:
            self._surface_size = size
            clear_surfaces(self, "surface")
            surface(self, 2, 4, width - 4, height - 5, 20, C.shadow, "surface")
            surface(self, 2, 1, width - 4, height - 6, 20, C.panel, "surface")
            self.tag_lower("surface")

    def resize(self, event):
        if event.widget == self.master:
            self.fit()

    def wheel(self, event):
        if self.grab_current() == self and self.scrollbar.winfo_ismapped():
            self.yview_scroll(-int(event.delta / 120), "units")
            return "break"

    def destroy(self):
        self.after_cancel(self.fit_callback)
        self.master.unbind("<Configure>", self.resize_binding)
        self.master.unbind("<MouseWheel>", self.wheel_binding)
        active = self.grab_current() == self
        if active:
            self.grab_release()
        super().destroy()
        if active and self.previous_grab and self.previous_grab.winfo_exists():
            self.previous_grab.grab_set()
        if active and self.previous_focus and self.previous_focus.winfo_exists():
            self.previous_focus.focus_set()


class Form:
    def __init__(self, parent, title, save, submit="Сохранить"):
        self.window = Overlay(parent)
        self.window.accept = self.submit
        self.body = tk.Frame(self.window.content, bg=C.panel)
        self.body.pack(fill="x")
        label(self.body, title, 16, bold=True).pack(fill="x", pady=(0, 12))
        self.error = label(self.window.content, "", 9, C.red)
        self.error.configure(wraplength=400, justify="left")
        self.error.pack(fill="x", pady=(3, 0))
        self.footer = tk.Frame(self.window.content, bg=C.panel)
        self.footer.pack(fill="x", pady=(8, 0))
        cancel = button(self.footer, "Отмена", self.window.destroy)
        button(self.footer, submit, self.submit, True).pack(side="right")
        if submit not in ("Закрыть", "Готово"):
            cancel.pack(side="right", padx=(0, 6))
        self.save = save
        self.fields = {}

    def field(self, key, title, value="", choices=None, secret=False):
        label(self.body, title, fg=C.muted).pack(fill="x", pady=(5, 2))
        variable = tk.StringVar(self.window, value=value)
        self.fields[key] = variable
        if choices:
            options = tk.Frame(self.body, bg=C.panel)
            options.pack(fill="x")
            for choice in choices:
                ttk.Radiobutton(options, text=choice, value=choice, variable=variable).pack(side="left", padx=(0, 9))
            return
        else:
            entry = tk.Entry(self.body, textvariable=variable, bg=C.bg, fg=C.text,
                             insertbackground=C.text, font=("Segoe UI", 11), relief="flat",
                             highlightthickness=1, highlightbackground=C.edge, highlightcolor=C.blue,
                             show="•" if secret else "", width=43)
        entry.pack(fill="x", ipady=3)
        if len(self.fields) == 1:
            entry.focus_set()
        entry.bind("<Return>", lambda _: self.submit())
        return entry

    def description(self, key, title, value=""):
        label(self.body, title, fg=C.muted).pack(fill="x", pady=(5, 2))
        variable = tk.StringVar(self.window, value=value)
        self.fields[key] = variable
        frame = tk.Frame(self.body, bg=C.panel)
        frame.pack(fill="x")
        editor = tk.Text(frame, height=8, width=43, wrap="word", undo=True,
                         bg=C.bg, fg=C.text, insertbackground=C.text,
                         font=("Segoe UI", 11), relief="flat", padx=8, pady=6)
        scrollbar = ttk.Scrollbar(frame, command=editor.yview)
        scrollbar.pack(side="right", fill="y")
        editor.pack(side="left", fill="both", expand=True)
        editor.configure(yscrollcommand=scrollbar.set)
        editor.insert("1.0", value)

        def refresh(*_):
            if editor.get("1.0", "end-1c") != variable.get():
                editor.delete("1.0", "end")
                editor.insert("1.0", variable.get())

        def changed(_):
            if editor.edit_modified():
                variable.set(editor.get("1.0", "end-1c"))
                editor.edit_modified(False)

        trace = variable.trace_add("write", refresh)
        editor.bind("<<Modified>>", changed)
        editor.bind("<Destroy>", lambda _: variable.trace_remove("write", trace))
        editor.bind("<Return>", lambda _: (editor.insert("insert", "\n"), "break")[-1])
        editor.edit_modified(False)
        return editor

    def submit(self):
        try:
            if self.save({key: value.get() for key, value in self.fields.items()}) is not False and self.window.winfo_exists():
                self.window.destroy()
        except (ValueError, sqlite3.Error, OSError, tk.TclError) as error:
            if self.window.winfo_exists():
                self.error.configure(text=str(error))


def notice(root, title, text, confirm=False):
    accepted = False
    overlay = Overlay(root)
    label(overlay.content, title, 16, bold=True).pack(anchor="w")
    message = label(overlay.content, text, 10, C.muted)
    message.configure(wraplength=420, justify="left")
    message.pack(fill="x", pady=(8, 18))

    def agree():
        nonlocal accepted
        accepted = True
        overlay.destroy()

    row = tk.Frame(overlay.content, bg=C.panel)
    row.pack(fill="x")
    action = button(row, "Подтвердить" if confirm else "Готово", agree, True)
    action.pack(side="right")
    if confirm:
        button(row, "Отмена", overlay.destroy).pack(side="right", padx=(0, 6))
    action.focus_set()
    root.wait_window(overlay)
    return accepted


def choose_file(root, title, extensions, suggested=None):
    """Browse local folders from the main window and return a selected file."""
    overlay = Overlay(root, 560)
    selected = None
    home = Path.home()
    locations = [("Домой", home), ("Изображения", home / "Pictures"), ("Загрузки", home / "Downloads"),
                 ("Рабочий стол", home / "Desktop"), ("Документы", home / "Documents")]
    if not hasattr(root, "browser_folders"):
        root.browser_folders = {}
    default = home / ("Pictures" if ".png" in extensions else "Documents")
    directory = root.browser_folders.get(extensions, default)
    if not directory.is_dir():
        directory = home
    history = []
    position = -1
    entries = []
    folders = []
    label(overlay.content, title, 16, bold=True).pack(anchor="w")
    label(overlay.content, "Папка", 9, C.muted).pack(anchor="w", pady=(10, 3))
    path_row = tk.Frame(overlay.content, bg=C.panel)
    path_row.pack(fill="x")
    path = tk.StringVar(overlay, str(directory))
    name = tk.StringVar(overlay, suggested or "")
    entry_style = dict(bg=C.bg, fg=C.text, insertbackground=C.text, relief="flat", font=("Segoe UI", 10),
                       highlightthickness=1, highlightbackground=C.edge, highlightcolor=C.blue)
    folder_entry = tk.Entry(path_row, textvariable=path, **entry_style)
    folder_entry.pack(side="left", fill="x", expand=True, ipady=5)
    shortcuts = tk.Frame(overlay.content, bg=C.panel)
    shortcuts.pack(fill="x", pady=(6, 2))
    for caption, location in locations:
        if location.is_dir():
            button(shortcuts, caption, lambda p=location: browse(p)).pack(side="left", padx=(0, 3))
    search_row = tk.Frame(overlay.content, bg=C.panel)
    search_row.pack(fill="x", pady=3)
    label(search_row, "Поиск в папке", 9, C.muted).pack(side="left", padx=(0, 8))
    query = tk.StringVar(overlay)
    search_entry = tk.Entry(search_row, textvariable=query, **entry_style)
    search_entry.pack(side="left", fill="x", expand=True, ipady=4)
    listing = tk.Frame(overlay.content, bg=C.panel)
    listing.pack(fill="x", pady=8)
    rows = tk.Listbox(listing, height=9, bg=C.bg, fg=C.text, selectbackground=C.selected,
                      selectforeground=C.text, relief="flat", highlightthickness=0, font=("Segoe UI", 10),
                      activestyle="none")
    scroll = ttk.Scrollbar(listing, orient="vertical", command=rows.yview)
    scroll.pack(side="right", fill="y")
    rows.configure(yscrollcommand=scroll.set)
    rows.pack(side="left", fill="both", expand=True)
    label(overlay.content, "Имя файла · " + ", ".join(extensions), 9, C.muted).pack(anchor="w")
    file_entry = tk.Entry(overlay.content, textvariable=name, **entry_style)
    file_entry.pack(fill="x", ipady=5, pady=(3, 0))
    status = label(overlay.content, "", 9, C.red)
    status.configure(wraplength=520, justify="left")
    status.pack(fill="x", pady=(4, 2))

    def filter_rows(*_):
        nonlocal folders
        needle = query.get().strip().casefold()
        folders = [pair for pair in entries if needle in pair[1].name.casefold()]
        rows.delete(0, "end")
        for is_dir, item in folders:
            rows.insert("end", ("›  " if is_dir else "    ") + item.name)
        status.configure(text="" if folders else "Подходящих файлов и папок нет.", fg=C.muted)

    query.trace_add("write", filter_rows)

    def browse(target, index=None):
        nonlocal directory, entries, position
        try:
            target = target.expanduser().resolve()
            items = [(item.is_dir(), item) for item in target.iterdir()]
        except (OSError, ValueError, RuntimeError):
            status.configure(text="Не удалось открыть папку. Проверьте путь и права доступа.", fg=C.red)
            return
        if index is not None:
            position = index
        elif not history or history[position] != target:
            history[position + 1:] = [target]
            position += 1
        if target != directory and not suggested:
            name.set("")
        directory = target
        root.browser_folders[extensions] = directory
        entries = sorted(((is_dir, item) for is_dir, item in items
                          if is_dir or item.suffix.lower() in extensions),
                         key=lambda pair: (not pair[0], pair[1].name.casefold()))
        path.set(str(directory))
        query.set("")

    def travel(step):
        index = position + step
        if 0 <= index < len(history):
            browse(history[index], index)

    def choose():
        nonlocal selected
        target = name.get().strip().strip('"')
        try:
            if not target:
                raise ValueError("Выберите файл или введите его имя.")
            file = directory / Path(target).expanduser()
            if suggested and not file.suffix:
                file = file.with_suffix(extensions[0])
            if file.suffix.lower() not in extensions:
                raise ValueError("Выберите файл подходящего формата.")
            if not suggested and not file.is_file():
                raise ValueError("Файл не найден.")
            if suggested:
                if not file.parent.is_dir() or file.is_dir():
                    raise ValueError("Укажите имя файла в существующей папке.")
                if file.exists() and not notice(root, "Заменить файл?", file.name, confirm=True):
                    return
        except (OSError, ValueError) as error:
            status.configure(text=str(error))
            return
        selected = file
        overlay.destroy()

    def select(_=None):
        if rows.curselection():
            is_dir, item = folders[rows.curselection()[0]]
            if not is_dir:
                name.set(item.name)

    def open_item(_=None):
        if rows.curselection():
            is_dir, item = folders[rows.curselection()[0]]
            if is_dir:
                browse(item)
            elif not suggested:
                name.set(item.name)
                choose()

    rows.bind("<<ListboxSelect>>", select)
    rows.bind("<Double-1>", open_item)
    rows.bind("<Return>", open_item)
    folder_entry.bind("<Return>", lambda _: browse(Path(path.get().strip().strip('"'))))
    file_entry.bind("<Return>", lambda _: choose())
    button(path_row, "Перейти", lambda: browse(Path(path.get().strip().strip('"')))).pack(side="left", padx=4)
    button(path_row, "Вверх", lambda: browse(directory.parent)).pack(side="left")
    button(path_row, "‹", lambda: travel(-1)).pack(side="left")
    button(path_row, "›", lambda: travel(1)).pack(side="left")
    footer = tk.Frame(overlay.content, bg=C.panel)
    footer.pack(fill="x", pady=(6, 0))
    button(footer, "Сохранить" if suggested else "Выбрать", choose, True).pack(side="right")
    button(footer, "Отмена", overlay.destroy).pack(side="right", padx=6)
    overlay.accept = choose
    browse(directory)
    (file_entry if suggested else search_entry).focus_set()
    root.wait_window(overlay)
    return selected


class App:
    def __init__(self, root, store, icon):
        self.root, self.store = root, store
        self.drawer = None
        self._view_key = None
        self._shell_key = None
        self._cards = {}
        self._scroll = None
        self.drawer_callback = None
        root.title("Time Life Flow")
        self.display_reader = DisplayReader()
        self.set_display(self.display_reader.read(root))
        width, height = self.display.window_size()
        root.geometry(f"{width}x{height}")
        root.resizable(True, True)
        if sys.platform == "win32" and icon.is_file():
            root.iconbitmap(str(icon))
        self.apply_theme()
        self.card_title = tkfont.Font(root=root, family="Segoe UI", size=10)
        self.card_meta = tkfont.Font(root=root, family="Segoe UI", size=9)
        self.day = date.today()
        self.mode = "Неделя"
        self.section = "Календарь"
        self.budget_mode = "Месяц"
        self.budget_all_operations = True
        self.budget_visible = False
        self.show_finance = True
        self.signed_in = False
        self.category_filter = ""
        self.show_timeline = False
        self.budget_sort = "date"
        self.budget_desc = True
        self.budget_widths = {}
        self.budget_status = "Все статусы"
        self._saved_view = {}
        self.notified = set()
        self.reminder_text = tk.StringVar(root)
        self._reminder_timer = root.after(1000, self.check_reminders)
        root.bind("<Destroy>", self.stop_timers, add="+")
        root.bind("<Control-n>", self.quick_add)
        root.bind("<Escape>", self.escape)
        root.bind("<Control-Return>", self.submit_overlay)
        if self.store.remembered_login():
            self.signed_in = True
            self.load_view()
            self.render()
        else:
            self.login_screen()

        self._display_timer = root.after(1000, self.check_display)

    def set_display(self, display):
        self.display = self.root._flow_display = display
        self.root.tk.call("tk", "scaling", display.scale * 96 / 72)
        self.root.minsize(display.pixels(900), display.pixels(650))

    def check_display(self):
        self._display_timer = self.root.after(1000, self.check_display)
        display = self.display_reader.read(self.root)
        if display == self.display or self.drawer or any(isinstance(child, Overlay) for child in self.root.winfo_children()):
            return
        previous_scale = self.display.scale
        self.set_display(display)
        if self.root.state() == "normal":
            width, height = display.window_size()
            current_width = self.root.winfo_width()
            current_height = self.root.winfo_height()
            if current_width > display.width or current_height > display.height - display.pixels(60):
                self.root.geometry(f"{min(current_width, width)}x{min(current_height, height)}")
        if display.scale == previous_scale:
            return
        self.apply_theme()
        self.card_title = tkfont.Font(root=self.root, family="Segoe UI", size=10)
        self.card_meta = tkfont.Font(root=self.root, family="Segoe UI", size=9)
        if self.signed_in:
            scroll = self._scroll.yview()[0] if self._scroll and self._scroll.winfo_exists() else None
            self._shell_key = self._view_key = None
            self.render()
            if scroll is not None and self._scroll:
                self._scroll.yview_moveto(scroll)
        else:
            values = [entry.get() if entry is not None else None for entry in self._login_entries]
            self.login_screen()
            for entry, value in zip(self._login_entries, values):
                if entry is not None and value is not None:
                    entry.insert(0, value)

    def quick_add(self, _):
        if self.signed_in and not self.drawer and not self.root.grab_current():
            self.new_item()

    def stop_timers(self, event):
        if event.widget == self.root:
            self.root.after_cancel(self._reminder_timer)
            if hasattr(self, "_display_timer"):
                self.root.after_cancel(self._display_timer)
            if self.drawer_callback:
                self.root.after_cancel(self.drawer_callback)

    def escape(self, _):
        layer = self.root.grab_current()
        if isinstance(layer, Overlay):
            layer.destroy()
        elif self.drawer:
            self.close_profile()
        return "break"

    def submit_overlay(self, _):
        layer = self.root.grab_current()
        if isinstance(layer, Overlay) and layer.accept:
            layer.accept()
        return "break"

    def apply_theme(self):
        global C
        self.theme = self.store.theme()
        C = PALETTES[self.theme]
        self.root.configure(bg=C.bg)
        style = ttk.Style(self.root)
        style.theme_use("clam")
        px = self.display.pixels
        style.configure("Treeview", background=C.panel, fieldbackground=C.panel, foreground=C.text, rowheight=px(30),
                        bordercolor=C.edge, font=("Segoe UI", 10))
        style.configure("Treeview.Heading", background=C.brand, foreground=C.text, relief="flat", padding=px(8))
        style.map("Treeview.Heading", background=[("active", C.hover)])
        style.map("Treeview", background=[("selected", C.selected)], foreground=[("selected", C.text)])
        style.configure("TRadiobutton", background=C.panel, foreground=C.text, indicatorcolor=C.bg,
                        bordercolor=C.edge, focuscolor=C.blue)
        style.map("TRadiobutton", background=[("active", C.hover)],
                  indicatorcolor=[("selected", C.accent_fill)])
        diameter = px(15)
        indicator = f"Flow.{self.theme}.{diameter}.radio"
        if not hasattr(self, "_radio_images"):
            self._radio_images = {}
        if indicator not in self._radio_images:
            normal, selected = (radio_image(self.root, diameter, C, value) for value in (False, True))
            self._radio_images[indicator] = (normal, selected)
            style.element_create(indicator, "image", normal, ("selected", selected), padding=(0, 0, 6, 0))
        style.layout("TRadiobutton", [
            ("Radiobutton.padding", {"sticky": "nswe", "children": [
                (indicator, {"side": "left"}),
                ("Radiobutton.focus", {"side": "left", "children": [("Radiobutton.label", {"sticky": "nswe"})]})
            ]})
        ])
        style.configure("Vertical.TScrollbar", background=C.edge, troughcolor=C.bg, arrowcolor=C.text)
        style.map("Vertical.TScrollbar", background=[("active", C.hover)])

    def toggle_theme(self):
        self.store.set_theme("light" if self.theme == "dark" else "dark")
        self.apply_theme()
        if self.signed_in:
            self.render()
        else:
            self.login_screen()

    def sign_out(self):
        self.store.forget_login()
        self.store.task_undo = None
        self.reminder_text.set("")
        self.section = "Календарь"
        self.day = date.today()
        self.login_screen()

    def theme_button(self, parent):
        title = "☀  Светлая тема" if self.theme == "dark" else "☾  Тёмная тема"
        return button(parent, title, self.toggle_theme)

    def clear(self):
        self._shell_key = self._view_key = None
        self._cards = {}
        self._scroll = None
        self.remove_profile()
        for child in reversed(self.root.winfo_children()):
            child.destroy()

    def recovery_dialog(self, code):
        form = Form(self.root, "Код восстановления", lambda _: None, "Готово")
        label(form.body, "Сохраните код отдельно. Он понадобится для сброса пароля.", fg=C.muted).pack(fill="x")
        entry = form.field("code", "Одноразовый код", code)
        entry.configure(state="readonly", readonlybackground=C.panel)
        entry.selection_range(0, "end")
        button(form.footer, "Копировать", lambda: self.copy(code)).pack(side="left")

    def copy(self, value):
        self.root.clipboard_clear()
        self.root.clipboard_append(value)

    def login_screen(self):
        self.budget_visible = False
        self.signed_in = False
        self.root.title("Time Life Flow — Вход")
        self.clear()
        profile = self.store.profile()
        self.theme_button(self.root).place(relx=1, x=-22, y=18, anchor="ne")
        card = tk.Frame(self.root, bg=C.panel)
        card.place(relx=.5, rely=.5, anchor="center")
        px = self.display.pixels
        brand = tk.Frame(card, bg=C.brand, padx=px(30), pady=px(28), width=px(330))
        brand.pack(side="left", fill="y")
        label(brand, "Time Life Flow", 24, bold=True).pack(anchor="w")
        label(brand, "Ваш день и бюджет", 12, C.blue).pack(anchor="w", pady=(3, 18))
        art = tk.Canvas(brand, width=255, height=154, bg=C.brand, highlightthickness=0)
        art.pack(anchor="w")
        rounded(art, 24, 13, 218, 126, 16, fill=C.panel, outline=C.edge)
        for index in range(5):
            x = 37 + index * 34
            rounded(art, x, 30, x + 24, 38, 4, fill=C.edge, outline="")
        for index, extent, color in ((0, 141, C.hover), (1, 105, C.done), (2, 159, C.selected)):
            y = 50 + index * 22
            rounded(art, 37, y, 37 + extent, y + 15, 7, fill=color, outline="")
        rounded(art, 179, 87, 239, 143, 15, fill=C.accent_fill, outline="")
        art.create_line(198, 116, 206, 124, 222, 107, fill=C.accent_text, width=4,
                        capstyle="round", joinstyle="round")
        art.scale("all", 0, 0, self.display.scale, self.display.scale)
        art.configure(width=px(255), height=px(154))
        statement = label(brand, "Запланируйте важное. Посмотрите, сколько останется после ближайших платежей.",
                          11, C.muted)
        statement.configure(wraplength=px(244), justify="left")
        statement.pack(anchor="w", pady=(10, 0))
        panel = tk.Frame(card, bg=C.panel, padx=px(28), pady=px(26))
        panel.pack(side="left", fill="both")
        greeting = f"Здравствуйте, {profile['name']}!" if profile else "Создайте профиль"
        heading = label(panel, greeting, 20, bold=True)
        heading.configure(wraplength=px(330), justify="left")
        heading.pack(fill="x")
        label(panel, "Вход в локальный профиль" if profile else "Ваши данные хранятся на этом компьютере.",
              10, C.muted).pack(fill="x", pady=(4, 8))

        def auth_field(title, secret=False):
            label(panel, title, fg=C.muted).pack(fill="x", pady=(8, 3))
            entry = tk.Entry(panel, width=37, font=("Segoe UI", 12), bg=C.bg, fg=C.text,
                             insertbackground=C.text, relief="flat", show="•" if secret else "",
                             highlightthickness=1, highlightbackground=C.edge, highlightcolor=C.blue)
            entry.pack(fill="x", ipady=6)
            return entry

        name = None if profile else auth_field("Имя")
        surname = None if profile else auth_field("Фамилия · по желанию")
        email = auth_field("Электронная почта")
        if not profile:
            hint = label(panel, "Например, name@gmail.com или name@yandex.ru", 9, C.muted)
            hint.pack(fill="x", pady=(3, 0))
            email.bind("<FocusOut>", lambda _: validate_email(email, hint))
        password = auth_field("Пароль" if profile else "Пароль · от 8 символов")
        self._login_entries = (name, surname, email, password)
        (email if profile else name).focus_set()
        status = label(panel, "", 9, C.red)
        status.pack(fill="x", pady=(4, 0))

        def authorize():
            try:
                code = None
                if profile:
                    if not self.store.authenticate(email.get(), password.get()):
                        raise ValueError("Проверьте почту и пароль.")
                else:
                    code = self.store.register(required(name.get()), email.get(), password.get(), surname.get().strip())
                self.store.remember_login()
                self.signed_in = True
                self.load_view()
                self.render()
                if code:
                    self.recovery_dialog(code)
            except (ValueError, sqlite3.Error) as error:
                status.configure(text=str(error))

        password.bind("<Return>", lambda _: authorize())
        button(panel, "Войти" if profile else "Создать профиль", authorize, True).pack(fill="x", pady=(18, 6))
        if profile:
            email.insert(0, profile["email"])
            button(panel, "Забыли пароль?", self.reset_form).pack(fill="x")
        else:
            button(panel, "Восстановить из копии", self.restore).pack(fill="x")

    def reset_form(self):
        def save(values):
            code = self.store.reset_password(values["email"], values["code"], values["password"])
            self.root.after_idle(lambda: self.recovery_dialog(code))

        form = Form(self.root, "Сброс пароля", save)
        form.field("email", "Электронная почта")
        form.field("code", "Код восстановления")
        form.field("password", "Новый пароль", secret=True)

    def new_item(self):
        if self.section == "Бюджет":
            self.operation_form()
        else:
            self.task_form()

    def select_section(self, section):
        self.budget_visible = False
        self.section = section
        self.render()

    def toggle_budget_visibility(self):
        self.budget_visible = not self.budget_visible
        self.render()

    def set_day(self, day):
        self.day = day
        self.render()

    def set_mode(self, mode):
        if self.section == "Бюджет":
            self.budget_mode = mode
        else:
            self.mode = mode
        self.render()

    def period(self):
        mode = self.budget_mode if self.section == "Бюджет" else self.mode
        if mode == "День":
            return self.day, self.day
        if mode == "Неделя":
            start = self.day - timedelta(days=self.day.weekday())
            return start, start + timedelta(days=6)
        return self.day.replace(day=1), self.day.replace(day=calendar.monthrange(self.day.year, self.day.month)[1])

    def shift(self, direction):
        first, last = self.period()
        self.set_day(last + timedelta(days=1) if direction > 0 else first - timedelta(days=1))

    def jump(self):
        form = Form(self.root, "Перейти к дате", lambda values: self.set_day(parse_day(values["day"])), "Перейти")
        form.field("day", "Дата · ГГГГ-ММ-ДД", str(self.day))

    view_keys = ("section", "mode", "budget_mode", "budget_all_operations", "budget_sort", "budget_desc", "budget_widths",
                 "budget_status", "show_finance", "show_timeline", "category_filter")

    def load_view(self):
        saved = self.store.view_settings()
        for key in self.view_keys:
            if key in saved and type(saved[key]) is type(getattr(self, key)):
                setattr(self, key, saved[key])
        if saved.get("day"):
            self.day = date.fromisoformat(saved["day"])
        self._saved_view = saved

    def remember_view(self):
        settings = {key: getattr(self, key) for key in self.view_keys}
        settings["day"] = str(self.day)
        if self.signed_in and settings != self._saved_view:
            self.store.save_view_settings(settings)
            self._saved_view = settings

    def render(self):
        self.remember_view()
        profile = self.store.profile()
        shell_key = (self.theme, self.section, tuple(profile))
        view_key = (shell_key, self.day, self.mode, self.budget_mode,
                    self.category_filter, self.show_finance, self.show_timeline, self.budget_visible)
        if view_key == self._view_key and self.section == "Календарь" and not self.show_timeline:
            if self.refresh_calendar():
                return
        if view_key == self._view_key and self.section == "Бюджет":
            if self.budget_visible:
                self._refresh_budget()
            return
        old_workspace = getattr(self, "_workspace", None)
        scroll = self._scroll.yview()[0] if self._scroll and self._scroll.winfo_exists() else None
        same_view = view_key == self._view_key
        if shell_key != self._shell_key:
            self.clear()
            old_workspace = None
            self.build_sidebar(profile)
            self._shell_key = shell_key
        self._cards = {}
        self._scroll = None
        self._view_key = view_key
        self.build_workspace(profile)
        # Resolve geometry while the previous content is still mapped.
        self.root.update_idletasks()
        if old_workspace and old_workspace.winfo_exists():
            old_workspace.destroy()
        if same_view and scroll is not None and self._scroll:
            board = self._scroll
            board.after_idle(lambda: board.yview_moveto(scroll) if board.winfo_exists() else None)
        for child in self.root.winfo_children():
            if isinstance(child, Overlay):
                # Canvas.lift raises a drawing item; raise the overlay window itself.
                self.root.tk.call("raise", child._w)

    def build_sidebar(self, profile):
        self.root.title(f"Time Life Flow — {self.section}")
        px = self.display.pixels
        nav = tk.Frame(self.root, bg=C.panel, width=px(198), padx=px(14), pady=px(20))
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        label(nav, "Time Life Flow", 16, bold=True).pack(fill="x")
        label(nav, "Личный планировщик", 9, C.muted).pack(fill="x", pady=(3, 21))
        for section in ("Календарь", "Бюджет"):
            button(nav, section, lambda s=section: self.select_section(s), self.section == section).pack(fill="x", pady=4)
        button(nav, "Выйти", self.sign_out).pack(side="bottom", fill="x", pady=(6, 0))
        button(nav, "Профиль", self.profile_form).pack(side="bottom", fill="x")
        identity = tk.Frame(nav, bg=C.panel)
        identity.pack(side="bottom", fill="x", pady=(16, 8))
        avatar = tk.Label(identity, bg=C.brand, fg=C.blue, font=("Segoe UI Semibold", 11), pady=4, padx=5)
        avatar.pack(side="left", padx=(0, 7))
        self.sidebar_avatar = avatar
        self.show_avatar(avatar, profile["avatar"], self.initials(profile), 26)
        fullname = " ".join(filter(None, (profile["name"], profile["surname"])))
        label(identity, fullname[:15] + ("…" if len(fullname) > 15 else ""), 9, C.muted).pack(side="left")
        self.theme_button(nav).pack(side="bottom", fill="x")

    def build_workspace(self, profile):
        px = self.display.pixels
        workspace = tk.Frame(self.root, bg=C.bg, padx=px(20), pady=px(14))
        self._workspace = workspace
        sidebar_width = px(198)
        workspace.place(x=sidebar_width, y=0, relwidth=1, width=-sidebar_width, relheight=1)
        welcome = self.section == "Календарь" and self.mode == "День" and self.day == date.today()
        hero_height = px(78 if welcome else 58)
        hero = tk.Canvas(workspace, bg=C.bg, highlightthickness=0, height=hero_height)
        hero.pack(fill="x", pady=(0, px(12)))
        header = tk.Frame(hero, bg=C.brand)
        embedded = hero.create_window(px(16), hero_height / 2, anchor="w", window=header)

        def layout_hero(event):
            clear_surfaces(hero, "background")
            surface(hero, 0, 0, event.width, event.height, 18, C.brand, "background")
            hero.tag_lower("background")
            hero.itemconfigure(embedded, width=max(1, event.width - px(32)))

        on_resize(hero, layout_hero)
        heading = tk.Frame(header, bg=C.brand)
        heading.pack(side="left")
        name = profile["name"]
        display_name = name if len(name) <= 28 else name[:27] + "…"
        title = f"Здравствуйте, {display_name}!" if welcome else self.section
        label(heading, title, 20, bold=True).pack(anchor="w")
        if welcome:
            label(heading, DAY_NOTES[date.today().weekday()], 9, C.muted).pack(anchor="w", pady=(2, 0))
        button(header, "+ Задача" if self.section == "Календарь" else "+ Операция",
               self.new_item, True).pack(side="right")
        if self.section == "Календарь":
            button(header, "Функции", self.calendar_functions).pack(side="right", padx=6)
        else:
            button(header, "Скрыть бюджет" if self.budget_visible else "Показать бюджет",
                   self.toggle_budget_visibility).pack(side="right", padx=6)
            if not self.budget_visible:
                self._budget_tree = None
                self._refresh_budget = None
                label(workspace, "Суммы и операции скрыты", 11, C.muted).pack(anchor="w", pady=8)
                return
        reminder = label(workspace, "", 10, C.blue)
        reminder.configure(textvariable=self.reminder_text)
        reminder.bind("<Button-1>", lambda _: self.reminder_text.set(""))

        def show_reminder(*_):
            if self.reminder_text.get():
                reminder.pack(fill="x", pady=(0, 5), after=hero)
            else:
                reminder.pack_forget()

        trace = self.reminder_text.trace_add("write", show_reminder)
        reminder.bind("<Destroy>", lambda _: self.reminder_text.trace_remove("write", trace))
        show_reminder()
        bar = tk.Frame(workspace, bg=C.bg)
        bar.pack(fill="x", pady=(0, 10))
        button(bar, "‹", lambda: self.shift(-1)).pack(side="left")
        button(bar, "›", lambda: self.shift(1)).pack(side="left", padx=(3, 7))
        today_action = self.open_day if self.section == "Календарь" else self.set_day
        button(bar, "Сегодня", lambda: today_action(date.today())).pack(side="left")
        first, last = self.period()
        mode = self.budget_mode if self.section == "Бюджет" else self.mode
        period = (f"{MONTHS[self.day.month - 1].capitalize()} {self.day.year}" if mode == "Месяц"
                  else first.strftime("%d.%m.%Y") if first == last
                  else f"{first:%d.%m} — {last:%d.%m.%Y}")
        button(bar, period, self.jump).pack(side="left", padx=8)
        for item in ("Месяц", "Неделя", "День"):
            button(bar, item, lambda m=item: self.set_mode(m), item == mode).pack(side="right", padx=(3, 0))
        if self.section == "Бюджет":
            self.render_budget(workspace, first, last)
        else:
            self.render_calendar(workspace, first, last)

    def profile_form(self):
        if self.drawer:
            return
        profile = self.store.profile()
        avatar = profile["avatar"]
        initials = self.initials(profile)
        self.drawer = tk.Frame(self.root, bg=C.shadow)
        panel = tk.Frame(self.drawer, bg=C.panel, padx=20, pady=16)
        panel.pack(fill="both", expand=True, padx=(0, 1))
        heading = tk.Frame(panel, bg=C.panel)
        heading.pack(fill="x")
        label(heading, "Профиль", 20, bold=True).pack(side="left")
        close = button(heading, "Закрыть", self.close_profile)
        close.pack(side="right")
        label(panel, "Данные для входа и настройки профиля", 9, C.muted).pack(anchor="w", pady=(3, 12))

        identity = tk.Frame(panel, bg=C.brand, padx=10, pady=8)
        identity.pack(fill="x", pady=(0, 9))
        picture_box = tk.Frame(identity, bg=C.panel, width=76, height=76)
        picture_box.pack(side="left", padx=(0, 11))
        picture_box.pack_propagate(False)
        picture = tk.Label(picture_box, bg=C.panel, fg=C.blue, font=("Segoe UI Semibold", 22))
        picture.pack(fill="both", expand=True)
        self.show_avatar(picture, avatar, initials, 70)
        controls = tk.Frame(identity, bg=C.brand)
        controls.pack(side="left", fill="x", expand=True)
        status = label(panel, "", 9, C.red)

        def choose():
            nonlocal avatar
            path = choose_file(self.root, "Выбрать аватар", (".png", ".jpg", ".jpeg", ".webp", ".gif"))
            if not path:
                return
            try:
                with open(path, "rb") as stream:
                    candidate = stream.read(16 * 1024**2 + 1)
                if len(candidate) > 16 * 1024**2 or not self.avatar_image(candidate, 70):
                    raise ValueError("Выберите изображение до 16 МБ и 40 мегапикселей.")
                self.store.set_avatar(candidate)
                avatar = candidate
                self.show_avatar(picture, avatar, initials, 70)
                self.show_avatar(self.sidebar_avatar, avatar, initials, 26)
                status.configure(text="Аватар сохранён", fg=C.blue)
            except (ValueError, OSError, sqlite3.Error) as error:
                status.configure(text=str(error), fg=C.red)

        def remove():
            nonlocal avatar
            self.store.set_avatar(None)
            avatar = None
            self.show_avatar(picture, avatar, initials, 70)
            self.show_avatar(self.sidebar_avatar, avatar, initials, 26)
            status.configure(text="Аватар удалён", fg=C.muted)

        button(controls, "Выбрать аватар", choose).pack(side="top", anchor="w")
        button(controls, "Убрать", remove).pack(side="top", anchor="w", pady=(4, 0))

        def field(parent, title, value):
            label(parent, title, 9, C.muted).pack(anchor="w", pady=(5, 3))
            entry = tk.Entry(parent, bg=C.bg, fg=C.text, insertbackground=C.text, width=12,
                             font=("Segoe UI", 11), relief="flat", highlightthickness=1,
                             highlightbackground=C.edge, highlightcolor=C.blue)
            entry.pack(fill="x", ipady=4)
            entry.insert(0, value)
            return entry

        names = tk.Frame(panel, bg=C.panel)
        names.pack(fill="x")
        first_name = tk.Frame(names, bg=C.panel)
        first_name.pack(side="left", fill="x", expand=True, padx=(0, 4))
        last_name = tk.Frame(names, bg=C.panel)
        last_name.pack(side="right", fill="x", expand=True, padx=(4, 0))
        name = field(first_name, "Имя", profile["name"])
        surname = field(last_name, "Фамилия", profile["surname"])
        email = field(panel, "Электронная почта", profile["email"])
        hint = label(panel, "", 9, C.muted)
        hint.pack(anchor="w", pady=(3, 4))
        validate_email(email, hint, profile["email"])
        email.bind("<FocusOut>", lambda _: validate_email(email, hint, profile["email"]))

        def save():
            try:
                self.store.update_profile(required(name.get()), surname.get().strip(), email.get())
            except (ValueError, sqlite3.Error) as error:
                status.configure(text=str(error), fg=C.red)
                return
            self.animate_profile(False, self.render)

        button(panel, "Сохранить профиль", save, True).pack(fill="x")
        status.configure(wraplength=340, justify="left")
        status.pack(fill="x", pady=(2, 1))
        tk.Frame(panel, bg=C.edge, height=1).pack(fill="x", pady=(1, 8))
        button(panel, "Изменить пароль", self.change_password_form).pack(fill="x")
        button(panel, "Сохранить резервную копию", self.backup).pack(fill="x", pady=4)
        button(panel, "Восстановить из копии", self.restore).pack(fill="x")
        button(panel, "Выйти", self.sign_out).pack(fill="x", pady=(6, 0))
        self.drawer.place(relheight=1, x=-390, width=390, anchor="nw")
        self.drawer_offset = -390
        self.animate_profile(True, close.focus_set)

    def animate_profile(self, opening, finished):
        if self.drawer_callback:
            self.root.after_cancel(self.drawer_callback)
        drawer = self.drawer
        initial, target, start = self.drawer_offset, 0 if opening else -390, monotonic()

        def frame():
            progress = min(1, (monotonic() - start) / .21)
            self.drawer_offset = round(initial + (target - initial) * (1 - (1 - progress)**3))
            drawer.place_configure(x=self.drawer_offset)
            self.drawer_callback = self.root.after(15, frame) if progress < 1 else None
            if progress == 1:
                finished()

        frame()

    def close_profile(self):
        self.animate_profile(False, self.remove_profile)
        return "break"

    def remove_profile(self):
        if self.drawer_callback:
            self.root.after_cancel(self.drawer_callback)
            self.drawer_callback = None
        if self.drawer:
            self.drawer.destroy()
            self.drawer = None

    def change_password_form(self):
        def save(values):
            self.store.change_password(values["current"], values["new"])
            self.store.remember_login()

        form = Form(self.root, "Изменить пароль", save)
        form.field("current", "Текущий пароль", secret=True)
        form.field("new", "Новый пароль · от 8 символов", secret=True)

    @staticmethod
    def initials(profile):
        return "".join(value[:1].upper() for value in (profile["name"], profile["surname"]) if value) or "?"

    def show_avatar(self, widget, data, initials, size):
        widget.image = self.avatar_image(data, size)
        widget.configure(image=widget.image or "", text="" if widget.image else initials)

    def avatar_image(self, data, size=56):
        if not data:
            return None
        try:
            with Image.open(BytesIO(data)) as source:
                if source.width * source.height > 40_000_000:
                    return None
                image = ImageOps.exif_transpose(source).convert("RGBA")
                image.thumbnail((size, size), Image.Resampling.LANCZOS)
                return ImageTk.PhotoImage(image, master=self.root)
        except (tk.TclError, OSError, ValueError, Image.DecompressionBombError):
            return None

    def backup(self):
        path = choose_file(self.root, "Резервная копия", (".sqlite3",), f"Time Life Flow {date.today()}.sqlite3")
        if path:
            try:
                self.store.backup(path)
                notice(self.root, "Копия сохранена", str(path))
            except (ValueError, OSError, sqlite3.Error) as error:
                notice(self.root, "Резервная копия", str(error))

    def restore(self):
        path = choose_file(self.root, "Открыть резервную копию", (".sqlite3",))
        if not path or not notice(self.root, "Восстановить данные?",
                                  "Текущее содержимое будет сохранено в отдельной копии перед заменой.", confirm=True):
            return
        try:
            previous = self.store.path.with_name(f"before-restore-{uuid4().hex[:8]}.sqlite3")
            self.store.restore(path, previous)
            self.apply_theme()
            self.login_screen()
            notice(self.root, "Данные восстановлены", f"Предыдущая база сохранена:\n{previous}")
        except (ValueError, sqlite3.Error, OSError) as error:
            notice(self.root, "Восстановление", str(error))

    def task_form(self, task=None, day=None, start="", end="", copy=None):
        day = day or self.day
        defaults = task or copy or {}

        def save(values):
            title = required(values["title"])
            planned_day = parse_day(values["day"])
            start_text, end_text = values["start"].strip(), values["end"].strip()
            if start_text or end_text:
                start_text, end_text = parse_time(start_text), parse_time(end_text)
                if end_text <= start_text:
                    raise ValueError("Окончание должно быть позже начала в тот же день.")
            reminder = self.parse_reminder(values["reminder"], start_text)
            status = next(key for key, name in TASK_STATES.items() if name == values["status"])
            entry_type = "task" if count_task.get() else "event"
            if entry_type == "event" and not start_text:
                raise ValueError("Для записи расписания укажите начало и окончание.")
            fields = dict(title=title, start=start_text or None, end=end_text or None,
                          category=values["category"].strip(), note=values["note"].strip(),
                          entry_type=entry_type, location=values["location"].strip(),
                          teacher=values["teacher"].strip(), reminder=reminder, **state_fields(status))
            if task:
                future = values.get("scope") == "И следующие"
                affected = self.store.future_series(task) if future else [task]
                shift = planned_day - date.fromisoformat(task["day"])
                changes = []
                for row in affected:
                    try:
                        shifted = date.fromisoformat(row["day"]) + shift
                    except OverflowError:
                        raise ValueError("Одна из дат серии выходит за пределы календаря.") from None
                    updated = dict(fields, day=str(shifted))
                    if row["id"] != task["id"] and status != "cancelled":
                        updated.update(status=row["status"], outcome=row["outcome"])
                    if not future and task["series"] and any(
                            task[key] != updated[key] for key in ("day", "start", "end", "title", "location", "teacher", "entry_type")):
                        updated["series"] = None
                    changes.append((row["id"], updated))
            else:
                repeat = EVENT_REPEATS.get(values["repeat"])
                dates = repeat_dates(planned_day, parse_day(values["until"]), repeat) if repeat else [planned_day]
                series = uuid4().hex if repeat else None
                changes = [(None, dict(fields, day=str(d), series=series)) for d in dates]
            if not self.confirm_changes(changes):
                return False
            self.store.change_tasks(changes)
            self.set_day(planned_day)

        form = Form(self.root, "Задача" if task else "Новая задача", save)
        if task is None:
            presets = tk.Frame(form.body, bg=C.panel)
            presets.pack(fill="x", pady=(0, 6))
            label(presets, "Шаблоны", 9, C.muted).pack(side="left", padx=(0, 6))

            def apply_template(title, category, duration, default_start, note):
                current_start = form.fields["start"].get().strip() or default_start
                try:
                    begin = minutes(parse_time(current_start))
                except ValueError as error:
                    form.error.configure(text=str(error))
                    return
                begin = min(begin, 1439 - duration)
                for key, value in (("title", title), ("category", category), ("note", note),
                                   ("start", clock(begin)), ("end", clock(begin + duration))):
                    form.fields[key].set(value)
                count_task.set(True)
                form.error.configure(text="")

            templates = (("Фокус", "Работа без отвлечений", "Работа", 50, "09:00", "Какой результат хочу получить?"),
                         ("Встреча", "Встреча", "Встречи", 30, "10:00", "Повестка и договорённости"),
                         ("Обзор дня", "Подвести итоги дня", "Планирование", 15, "18:00", "Что завершено? Что перенести на завтра?"))
            for caption, *values in templates:
                button(presets, caption, lambda v=values: apply_template(*v)).pack(side="left", padx=2)

            def schedule_preset(category):
                form.fields["category"].set(category)
                count_task.set(False)
                show_details()

            for category in ("Учёба", "Работа"):
                button(presets, category, lambda c=category: schedule_preset(c)).pack(side="left", padx=2)
        form.field("title", "Название", defaults["title"] if defaults else "")
        form.field("day", "Дата · ГГГГ-ММ-ДД", task["day"] if task else str(day))
        form.field("start", "Начало · ЧЧ:ММ", (defaults["start"] or "") if defaults else start)
        form.field("end", "Окончание · ЧЧ:ММ", (defaults["end"] or "") if defaults else end)
        form.field("category", "Категория", defaults["category"] if defaults else "")
        form.description("note", "Описание · план занятия и результат", defaults["note"] if defaults else "")
        self.status_choices(form, TASK_STATES[entry_state(task)] if task else TASK_STATES["open"])
        detail_button = button(form.body, "Дополнительно", lambda: toggle_details())
        detail_button.pack(anchor="w", pady=(6, 0))
        body = form.body
        details = tk.Frame(body, bg=C.panel)
        form.body = details
        count_task = tk.BooleanVar(form.window, not defaults or defaults["entry_type"] == "task")
        tk.Checkbutton(details, text="Учитывать в выполнении задач", variable=count_task, bg=C.panel,
                       fg=C.text, activebackground=C.panel, activeforeground=C.text, selectcolor=C.bg).pack(anchor="w")
        form.field("location", "Аудитория или место", defaults["location"] if defaults else "")
        form.field("teacher", "Преподаватель", defaults["teacher"] if defaults else "")
        form.field("reminder", "Напоминание за сколько минут",
                   str(defaults["reminder"]) if defaults and defaults["reminder"] >= 0 else "")
        if not task:
            form.field("repeat", "Повтор", NO_REPEAT, (NO_REPEAT, *EVENT_REPEATS))
            form.field("until", "Повторять до (ГГГГ-ММ-ДД)")
        elif task["series"]:
            form.field("scope", "Применить изменения", "Только это", ("Только это", "И следующие"))
        form.body = body

        def show_details():
            details.pack(fill="x", after=detail_button)

        def toggle_details():
            if details.winfo_manager():
                details.pack_forget()
            else:
                show_details()

        if defaults and defaults["entry_type"] == "event":
            show_details()
        self.entry_actions(form, task)
        if not task:
            button(form.footer, "Мои шаблоны", lambda: self.personal_templates(form)).pack(side="left")
        if task and task["status"] != "cancelled":
            status = "open" if task["status"] == "done" else "done"

            def toggle():
                self.store.change_tasks([(task["id"], state_fields(status))])
                form.window.destroy()
                self.render()

            button(form.body, "Вернуть в план" if status == "open" else "✓ Выполнено",
                   toggle).pack(anchor="w", pady=(5, 0))

    @staticmethod
    def parse_reminder(value, start):
        if not value.strip():
            return -1
        if not start or not value.strip().isdigit() or not 0 <= int(value) <= 1440:
            raise ValueError("Для напоминания укажите время начала и целое число от 0 до 1440 минут.")
        return int(value)

    def check_reminders(self):
        if self.signed_in:
            now = datetime.now()
            for row in self.store.tasks(now.date(), now.date() + timedelta(days=1)):
                if entry_state(row) not in ("open", "partial") or not row["start"] or row["reminder"] < 0:
                    continue
                starts = datetime.fromisoformat(f"{row['day']}T{row['start']}")
                key = row["id"], starts, row["reminder"]
                if key not in self.notified and starts - timedelta(minutes=row["reminder"]) <= now < starts + timedelta(minutes=1):
                    self.notified.add(key)
                    message = f"{row['start']} · {row['title']}"
                    previous = self.reminder_text.get()
                    self.reminder_text.set(f"{previous}  |  {message}" if previous else f"Напоминание · {message}")
                    self.root.bell()
        self._reminder_timer = self.root.after(15000, self.check_reminders)

    def entry_actions(self, form, row):
        if row is None:
            return

        def duplicate():
            form.window.destroy()
            self.task_form(copy=row)

        def delete():
            if notice(self.root, "Удалить запись?", row["title"], confirm=True):
                self.store.change_tasks([(row["id"], None)])
                form.window.destroy()
                self.render()

        def template(values):
            self.store.save_template("task", required(values["name"]),
                                     {key: row[key] or "" for key in ("title", "start", "end", "category", "note")})

        def name_template():
            dialog = Form(self.root, "Сохранить шаблон задачи", template)
            dialog.field("name", "Название шаблона", row["title"])

        actions = tk.Frame(form.body, bg=C.panel)
        actions.pack(fill="x", pady=(6, 0))
        button(actions, "Дублировать", duplicate).pack(side="left")
        button(actions, "Удалить", delete).pack(side="left", padx=4)
        if row["entry_type"] == "task":
            button(actions, "В шаблоны", name_template).pack(side="left")

    def confirm_changes(self, changes):
        excluded = {task_id for task_id, _ in changes}
        conflicts = []
        new_by_day = defaultdict(list)
        for _, fields in changes:
            if fields["status"] != "open" or fields.get("outcome") == "missed" or not fields.get("start"):
                continue
            day, start, end = fields["day"], fields["start"], fields["end"]
            neighbors = [row for row in self.store.tasks(day, day) if row["id"] not in excluded]
            for row in [*neighbors, *new_by_day[day]]:
                outcome = row["outcome"] if "outcome" in row.keys() else ""
                if row["status"] == "open" and outcome != "missed" and row["start"] and row["start"] < end and start < row["end"]:
                    conflicts.append(f"{day} · {row['title']}")
            new_by_day[day].append(fields)
        if not conflicts:
            return True
        preview = "\n".join(dict.fromkeys(conflicts[:5]))
        return notice(self.root, "Есть пересечения", preview + "\n\nСохранить записи?", confirm=True)

    def personal_templates(self, target):
        saved = dict(self.store.templates("task"))
        if not saved:
            return notice(self.root, "Мои шаблоны", "Откройте сохранённую задачу и нажмите «В шаблоны».")

        def apply(values):
            for key, value in saved[values["name"]].items():
                target.fields[key].set(value)
            target.error.configure(text="")

        form = Form(self.root, "Мои шаблоны", apply, "Подставить")
        self.choice_list(form, "name", tuple(saved))

    @staticmethod
    def choice_list(form, key, choices):
        variable = tk.StringVar(form.window, choices[0])
        form.fields[key] = variable
        for choice in choices:
            ttk.Radiobutton(form.body, text=choice, value=choice, variable=variable).pack(anchor="w")

    def save_day_template(self):
        rows = [row for row in self.store.tasks(self.day, self.day) if row["status"] != "cancelled"]
        if not rows:
            return notice(self.root, "Шаблон дня", "Добавьте хотя бы одну запись на выбранный день.")
        entries = [{key: row[key] for key in TASK_COLUMNS if key not in ("day", "series")} for row in rows]
        for fields in entries:
            fields["status"] = "open"
            fields["outcome"] = ""

        def save(values):
            self.store.save_template("day", required(values["name"]), entries)

        form = Form(self.root, "Сохранить шаблон дня", save)
        form.field("name", "Название", f"План на {self.day:%d.%m}")

    def use_day_template(self):
        saved = dict(self.store.templates("day"))
        if not saved:
            return notice(self.root, "Шаблоны дня", "Выберите день с записями и сохраните его как шаблон.")

        def preview(values):
            fields = saved[values["name"]]
            target = parse_day(values["day"])
            selector.window.destroy()
            self.preview_day_template(target, fields)

        selector = Form(self.root, "Шаблоны дня", preview, "Предпросмотр")
        self.choice_list(selector, "name", tuple(saved))
        selector.field("day", "Дата · ГГГГ-ММ-ДД", str(self.day))

    def preview_day_template(self, day, entries):
        selected = []

        def apply(_):
            changes = [(None, dict(fields, day=str(day))) for checked, fields in selected if checked.get()]
            if not changes:
                raise ValueError("Выберите хотя бы одну запись.")
            if not self.confirm_changes(changes):
                return False
            self.store.change_tasks(changes)
            self.open_day(day)

        form = Form(self.root, f"Записи на {day:%d.%m.%Y}", apply, "Добавить выбранные")
        existing = self.store.tasks(day, day)
        for fields in entries:
            checked = tk.BooleanVar(form.window, True)
            selected.append((checked, fields))
            start = fields["start"]
            conflict = start and any(row["status"] == "open" and row["start"]
                                     and row["start"] < fields["end"] and start < row["end"] for row in existing)
            caption = f"{start or 'Без времени'} · {fields['title']}"
            if conflict:
                caption += " · пересечение"
            check = tk.Checkbutton(form.body, text=caption[:75], variable=checked, bg=C.panel,
                                   fg=C.amber if conflict else C.text, activebackground=C.panel,
                                   activeforeground=C.text, selectcolor=C.bg)
            check.pack(anchor="w")

    def search_calendar(self):
        form = Form(self.root, "Поиск по календарю", lambda _: False, "Найти")
        form.field("query", "Название, заметка, аудитория или преподаватель")
        tree = self.table(form.body, (("date", "Дата", 95), ("title", "Запись", 310)))
        tree.configure(height=7)
        results = {}

        def find(values):
            query = required(values["query"])
            tree.delete(*tree.get_children())
            results.clear()
            for row in self.store.search_tasks(query):
                key = str(row["id"])
                results[key] = row["day"]
                tree.insert("", "end", iid=key, values=(row["day"], row["title"]))
            form.error.configure(text="" if results else "Совпадений нет.")
            return False

        def open_result(_=None):
            if tree.selection():
                self.open_day(date.fromisoformat(results[tree.selection()[0]]))

        form.save = find
        tree.bind("<Double-1>", open_result)
        tree.bind("<Return>", open_result)
        button(form.footer, "Перейти к дате", open_result).pack(side="left")

    def calendar_options(self):
        first, last = self.store.visible_hours()

        def save(values):
            if not values["first"].isdigit() or not values["last"].isdigit():
                raise ValueError("Укажите часы целыми числами.")
            start, end = int(values["first"]), int(values["last"])
            if not 0 <= start < end <= 24:
                raise ValueError("Диапазон должен быть между 0 и 24 часами.")
            self.store.set_visible_hours(start, end)
            self.category_filter = values["category"].strip()
            self.render()

        form = Form(self.root, "Настройки календаря", save)
        form.field("first", "Начало видимого диапазона", str(first))
        form.field("last", "Конец видимого диапазона", str(last))
        form.field("category", "Категория · пусто для всех", self.category_filter)

    def undo_calendar(self):
        try:
            self.store.undo_task()
        except ValueError as error:
            return notice(self.root, "Отмена действия", str(error))
        self.render()

    def confirm_overlap(self, day, start, end, task_id):
        conflicts = [row["title"] for row in self.store.tasks(day, day)
                     if row["id"] != task_id and entry_state(row) in ("open", "partial") and row["start"]
                     and row["start"] < end and start < row["end"]]
        if not conflicts:
            return True
        names = ", ".join(conflicts[:3])
        return notice(self.root, "Пересечение задач", f"Это время занято задачами «{names}». Сохранить?",
                      confirm=True)

    def operation_templates(self):
        form = Form(self.root, "Шаблоны бюджета", lambda _: None, "Закрыть")
        query = tk.StringVar(form.window)
        label(form.body, "Поиск по названию или категории", 9, C.muted).pack(anchor="w")
        search = ttk.Entry(form.body, textvariable=query)
        search.pack(fill="x", pady=(3, 8))
        tree = self.table(form.body, (("title", "Шаблон", 215), ("kind", "Тип", 78),
                                      ("category", "Категория", 112), ("amount", "Сумма", 100)))
        tree.configure(height=7)
        hint = label(form.body, "", 9, C.muted)
        hint.pack(fill="x", pady=(5, 0))
        templates = {}

        def refresh(*_):
            templates.clear()
            templates.update(self.store.templates("operation"))
            tree.delete(*tree.get_children())
            needle = query.get().strip().casefold()
            for index, (name, data) in enumerate(sorted(templates.items(), key=lambda item: item[0].casefold())):
                if needle not in f"{name} {data['title']} {data['category']}".casefold():
                    continue
                tree.insert("", "end", iid=str(index), text=name, tags=(data["kind"],),
                            values=(name, KINDS[data["kind"]], data["category"], money(data["amount"])))
            rows = tree.get_children()
            if rows:
                tree.selection_set(rows[0])
                tree.focus(rows[0])
            hint.configure(text="Ничего не найдено." if templates and not rows else
                           "Сохраните шаблон из формы операции." if not templates else "")

        def chosen():
            selection = tree.selection()
            return tree.item(selection[0], "text") if selection else None

        def use(_=None):
            name = chosen()
            if name is not None:
                data = templates[name]
                form.window.destroy()
                self.operation_form(template=data)

        def delete():
            name = chosen()
            if name is not None and notice(self.root, "Удалить шаблон?", name, confirm=True):
                self.store.delete_template("operation", name)
                refresh()

        button(form.footer, "Использовать", use, True).pack(side="left")
        button(form.footer, "Удалить шаблон", delete).pack(side="left", padx=5)
        tree.bind("<Double-1>", lambda event: use() if tree.identify_row(event.y) else None)
        tree.bind("<Return>", use)
        search.bind("<Return>", use)
        query.trace_add("write", refresh)
        refresh()
        search.focus_set()

    def save_operation_template(self, operation_form):
        def save(values):
            name = required(values["name"])
            fields = operation_form.fields
            amount = parse_money(fields["amount"].get())
            if amount <= 0:
                raise ValueError("Введите в операции сумму больше нуля.")
            kind = next(key for key, label_text in KINDS.items() if label_text == fields["kind"].get())
            data = dict(title=required(fields["title"].get()), kind=kind,
                        category=fields["category"].get().strip(), amount=amount)
            if name in dict(self.store.templates("operation")):
                if not notice(self.root, "Заменить шаблон?", name, confirm=True):
                    return False
            self.store.save_template("operation", name, data)

        form = Form(self.root, "Сохранить шаблон операции", save)
        form.field("name", "Название шаблона", operation_form.fields["title"].get())

    def operation_form(self, operation=None, day=None, posted=False, template=None):
        today = date.today()
        selected_day = day or self.day
        old_status = operation["status"] if operation else None
        status = ("posted" if posted or (not operation and selected_day < today) else old_status or "planned")
        default_day = today if posted else date.fromisoformat(operation["day"]) if operation else selected_day
        defaults = operation or template
        default_amount = money(defaults["amount"]).replace(" ₽", "") if defaults else ""

        def save(values):
            day = parse_day(values["day"])
            amount = parse_money(values["amount"])
            kind = next(key for key, name in KINDS.items() if name == values["kind"])
            status = next(key for key, name in OP_STATES.items() if name == values["status"])
            if status == "posted" and day > date.today():
                raise ValueError("Для оплаченной или полученной операции выберите сегодняшнюю или прошедшую дату.")
            if amount <= 0:
                raise ValueError("Введите сумму больше нуля. Знак задаётся типом операции.")
            repeat = PAYMENT_REPEATS.get(values.get("repeat"))
            repeats = list(repeat_dates(day, parse_day(values["until"]), repeat))[1:] if repeat else ()
            planned_day, planned_amount = str(day), amount
            if operation and status == "posted":
                planned_day, planned_amount = operation["planned_day"], operation["planned_amount"]
            self.store.save_operation((required(values["title"]), kind, values["category"].strip(),
                                       planned_day, planned_amount, str(day) if status == "posted" else None,
                                       amount if status == "posted" else None, status),
                                      operation["id"] if operation else None, repeats,
                                      included=old_status != "posted" and included.get())
            # The write is committed. Release the modal grab before updating the view.
            form.window.destroy()
            if self.section == "Бюджет" and self.budget_all_operations:
                self.render()
            else:
                self.set_day(day)

        form = Form(self.root, "Операция" if operation else "Новая операция", save)
        form.field("title", "Название", defaults["title"] if defaults else "")
        form.field("kind", "Тип", KINDS[defaults["kind"]] if defaults else "Расход", tuple(KINDS.values()))
        form.field("category", "Категория", defaults["category"] if defaults else "")
        form.field("day", "Дата (ГГГГ-ММ-ДД)", str(default_day))
        form.field("amount", "Сумма, ₽", default_amount)
        form.field("status", "Статус", OP_STATES[status], tuple(OP_STATES.values()))
        button(form.footer, "В шаблоны", lambda: self.save_operation_template(form)).pack(side="left")
        included = tk.BooleanVar(form.window)
        check = self.store.latest_balance_check(today)
        if check and old_status != "posted":
            option = tk.Checkbutton(form.body, text="Уже учтено в указанном балансе", variable=included,
                                    bg=C.panel, fg=C.text, activebackground=C.panel,
                                    activeforeground=C.text, selectcolor=C.bg)

            def update_inclusion(*_):
                try:
                    operation_day = parse_day(form.fields["day"].get())
                except ValueError:
                    return
                checkpoint_day = date.fromisoformat(check["recorded_at"][:10])
                eligible = operation_day <= checkpoint_day and form.fields["status"].get() == OP_STATES["posted"]
                included.set(eligible and operation_day < checkpoint_day)
                if eligible:
                    option.pack(anchor="w", pady=(6, 2), before=repeat_fields)
                else:
                    option.pack_forget()

        repeat_fields = tk.Frame(form.body, bg=C.panel)
        repeat_fields.pack(fill="x")
        if not operation:
            form.body = repeat_fields
            form.field("repeat", "Повтор для будущих операций", NO_REPEAT, (NO_REPEAT, *PAYMENT_REPEATS))
            form.field("until", "Повторять до · ГГГГ-ММ-ДД")
        if check and old_status != "posted":
            form.fields["day"].trace_add("write", update_inclusion)
            form.fields["status"].trace_add("write", update_inclusion)
            update_inclusion()

    def balance_form(self):
        current = self.store.balance_at(date.today())

        def save(values):
            self.store.reconcile_balance(parse_money(values["amount"]))
            self.render()

        form = Form(self.root, "Указать текущий баланс", save)
        label(form.body, "Укажите сумму, которая доступна вам сейчас.", 9, C.muted).pack(anchor="w")
        value = "" if current is None else money(current).replace(" ₽", "").replace("−", "-")
        form.field("amount", "Доступно сейчас, ₽", value)

    def balance_history(self):
        form = Form(self.root, "Сверки баланса", lambda _: None, "Закрыть")
        tree = self.table(form.body, (("date", "Время", 150), ("amount", "Остаток", 120), ("delta", "Корректировка", 125)))
        tree.configure(height=7)
        for row in self.store.db.execute("SELECT * FROM balance_checks ORDER BY recorded_at DESC,id DESC"):
            when = datetime.fromisoformat(row["recorded_at"]).strftime("%d.%m.%Y %H:%M")
            tree.insert("", "end", values=(when, money(row["amount"]), money(row["adjustment"])))

    def opening_form(self):
        day, amount = self.store.opening()

        def save(values):
            opening_day = parse_day(values["day"])
            if opening_day > date.today():
                raise ValueError("Дата начального остатка должна наступить.")
            self.store.set_opening(str(opening_day), parse_money(values["amount"]))
            self.render()

        form = Form(self.root, "Начальный остаток", save)
        form.field("day", "Дата · остаток на начало дня", day or str(self.day))
        form.field("amount", "Сумма, ₽", money(amount).replace(" ₽", "").replace("−", "-"))

    def table(self, parent, columns):
        frame = tk.Frame(parent, bg=C.bg)
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=[name for name, _, _ in columns], show="headings", selectmode="browse")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        for name, heading, width in columns:
            tree.heading(name, text=heading)
            tree.column(name, width=width, minwidth=min(width, 65), stretch=name == "title", anchor="w")
        tree.tag_configure("income", foreground=C.green)
        tree.tag_configure("expense", foreground=C.red)
        tree.tag_configure("pending", foreground=C.amber)
        tree.tag_configure("cancelled", foreground=C.muted)
        return tree

    def render_budget(self, parent, first, last):
        today = date.today()
        income, expense, balance, forecast = self.store.totals(first, last, today)
        summary = tk.Frame(parent, bg=C.bg)
        summary.pack(fill="x", pady=(0, 10))
        metrics = [("Доходы за период", income, C.green), ("Расходы за период", expense, C.red),
                   ("Итог периода", income - expense, C.text),
                   ("Доступно сейчас", self.store.balance_at(today), C.text)]
        if last >= today:
            metrics.append((f"Прогноз на {last:%d.%m}", forecast, C.blue))
        else:
            metrics.append((f"Остаток на {last:%d.%m}", balance, C.blue))
        metric_cards = []
        for title, amount, color in metrics:
            card = tk.Canvas(summary, bg=C.bg, highlightthickness=0, width=122, height=66)
            card.pack(side="left", fill="x", expand=True, padx=(0, 5))
            card.metric = (title, amount, color)
            on_resize(card, lambda event: self.draw_metric(event, *event.widget.metric))
            metric_cards.append(card)
        toolbar = tk.Frame(parent, bg=C.bg)
        toolbar.pack(fill="x", pady=(0, 7))
        projection = self.store.budget_projection(first, last, today, balance)
        projection_label = label(toolbar, "", 9, C.muted)
        projection_label.pack(side="left")
        comparison = tk.Frame(parent, bg=C.bg)
        comparison.pack(fill="x", pady=(0, 6))
        planned_income, planned_expense = self.store.planned_totals(first, last)
        comparisons = []
        for title, plan, actual in (("Доходы", planned_income, income), ("Расходы", planned_expense, expense)):
            item = label(comparison, "", 9, C.muted)
            item.pack(side="left", padx=(0, 12))
            comparisons.append(item)
        actions = tk.Frame(parent, bg=C.bg)
        drill = {}

        def select_chart(key, value):
            drill.clear()
            if key:
                drill[key] = value
                reset_filter.pack(side="right")
            else:
                reset_filter.pack_forget()
            refresh()

        charts = BudgetCharts(parent, C, first, last, select_chart)
        charts.pack(fill="x", pady=(0, 6))
        actions.pack(fill="x", pady=(0, 7))
        scope = tk.StringVar(parent, "all" if self.budget_all_operations else "period")
        scope_row = tk.Frame(parent, bg=C.bg)
        scope_row.pack(fill="x", pady=(0, 6))
        label(scope_row, "Список операций", 9, C.muted).pack(side="left", padx=(0, 12))
        scope_buttons = {}
        for value, caption in (("all", "Все операции"), ("period", "За выбранный период")):
            item = button(scope_row, caption, lambda v=value: scope.set(v), value == scope.get())
            item.pack(side="left", padx=(0, 5))
            scope_buttons[value] = item
        statuses = {"Все статусы": None, "Запланировано": "planned", "Проведено": "posted", "Отменено": "cancelled"}
        def open_status_menu():
            menu = tk.Frame(parent, bg=C.panel, padx=4, pady=4)
            choices = []

            def close(_=None):
                menu.destroy()
                state_choice.focus_set()
                return "break"

            def choose(value):
                close()
                self.budget_status = value
                state_choice.title = value + "  ▾"
                state_choice.draw()
                self.remember_view()
                refresh()

            for index, value in enumerate(statuses):
                item = button(menu, value, lambda v=value: choose(v), value == self.budget_status)
                item.pack(fill="x", pady=1)
                choices.append(item)
                item.bind("<Escape>", close)
                for key, step in (("<Down>", 1), ("<Up>", -1), ("<Tab>", 1), ("<Shift-Tab>", -1)):
                    item.bind(key, lambda _, i=index+step: (choices[i % len(choices)].focus_set(), "break")[1])
            menu.place(in_=state_choice, rely=1, y=2, relwidth=1)
            menu.lift()
            menu.grab_set()
            menu.bind("<ButtonPress-1>", lambda e: close() if not (
                0 <= e.x < menu.winfo_width() and 0 <= e.y < menu.winfo_height()) else None)
            choices[list(statuses).index(self.budget_status)].focus_set()

        state_choice = button(scope_row, self.budget_status + "  ▾", open_status_menu)
        state_choice.configure(width=max(state_choice.typeface.measure(s + "  ▾") for s in statuses) + 28)
        state_choice.bind("<Down>", lambda _: open_status_menu())
        state_choice.pack(side="left")
        reset_filter = button(scope_row, "Сбросить фильтр графика", lambda: select_chart(None, None))
        operation_actions = tk.Frame(parent, bg=C.bg)
        operation_actions.pack(fill="x", pady=(0, 7))
        tree = self.table(parent, (("date", "Дата", 88), ("title", "Операция", 165), ("category", "Категория", 108),
                                   ("amount", "Сумма", 110), ("state", "Статус", 168)))
        records = {}
        self._budget_tree = tree
        self.enable_budget_resize(tree)
        empty = label(parent, "", fg=C.muted)
        empty.pack(fill="x", pady=6)

        def refresh():
            today = date.today()
            income, expense, balance, forecast = self.store.totals(first, last, today)
            amounts = (income, expense, income-expense, self.store.balance_at(today),
                       forecast if last >= today else balance)
            for card, amount in zip(metric_cards, amounts):
                title, old_amount, color = card.metric
                card.metric = (title, amount, color)
                if old_amount != amount and card.winfo_width() > 1:
                    from types import SimpleNamespace
                    self.draw_metric(SimpleNamespace(widget=card, width=card.winfo_width(), height=card.winfo_height()),
                                     *card.metric)
            projection = self.store.budget_projection(first, last, today, balance)
            if projection:
                minimum, day = projection
                projection_label.configure(text=f"Минимум по прогнозу · {money(minimum)} на {day:%d.%m}",
                                           fg=C.red if minimum < 0 else C.muted)
            else:
                projection_label.configure(text="")
            planned_income, planned_expense = self.store.planned_totals(first, last)
            for item, title, plan, actual in zip(comparisons, ("Доходы", "Расходы"),
                                                (planned_income, planned_expense), (income, expense)):
                item.configure(text=f"{title} · план {money(plan)} / факт {money(actual)}")
            if self.budget_all_operations:
                rows = self.store.operations()
            else:
                rows = self.store.operations(first, last)
            charts.update_data(self.store.chart_data(first, last, today))
            status = statuses.get(self.budget_status)
            if status:
                rows = [r for r in rows if r["status"] == status]
            if "day" in drill:
                rows = [r for r in rows if r["day"] == drill["day"]]
            if "category" in drill:
                rows = [r for r in rows if r["status"] == "posted" and r["kind"] == "expense"
                        and str(first) <= r["day"] <= str(last) and r["category"].strip() in drill["category"]]
            headers = {"date": "Дата", "title": "Операция", "category": "Категория", "amount": "Сумма", "state": "Статус"}
            column = self.budget_sort
            def sort_value(row):
                if column == "amount":
                    return row["amount"] if row["kind"] == "income" else -row["amount"]
                if column == "state":
                    return OP_STATES[row["status"]]
                return row["day" if column == "date" else column].casefold()
            rows = sorted(rows, key=lambda row: (sort_value(row), row["id"]), reverse=self.budget_desc)
            for key, caption in headers.items():
                arrow = (" ↓" if self.budget_desc else " ↑") if key == column else ""
                tree.heading(key, text=caption + arrow)
            current = {str(row["id"]): row for row in rows}
            position, selection = tree.yview()[0], tree.selection()
            for key in records.keys() - current.keys():
                tree.delete(key)
            for index, (key, row) in enumerate(current.items()):
                if key in records and dict(row) == dict(records[key]):
                    continue
                overdue = row["status"] == "planned" and row["day"] < str(today)
                status = "Ожидает подтверждения" if overdue else OP_STATES[row["status"]]
                if row["status"] == "posted":
                    status = "Получено" if row["kind"] == "income" else "Оплачено"
                sign = "+ " if row["kind"] == "income" else "− "
                color = "pending" if overdue else "cancelled" if row["status"] == "cancelled" else row["kind"]
                values = (date.fromisoformat(row["day"]).strftime("%d.%m.%Y"), row["title"], row["category"],
                          sign + money(row["amount"]), status)
                if key not in records:
                    tree.insert("", index, iid=key, tags=(color,), values=values)
                else:
                    tree.item(key, tags=(color,), values=values)
            if tree.get_children() != tuple(current):
                for index, key in enumerate(current):
                    tree.move(key, "", index)
            records.clear()
            records.update(current)
            tree.selection_set([key for key in selection if key in records])
            tree.yview_moveto(position)
            empty.configure(text="" if records else "Операций пока нет." if self.budget_all_operations else
                            "В этом периоде пока нет операций.")

        def change_scope(*_):
            self.budget_all_operations = scope.get() == "all"
            for key, item in scope_buttons.items():
                item.set_selected(key == scope.get())
            self.remember_view()
            refresh()

        def sort_by(key):
            self.budget_desc = not self.budget_desc if self.budget_sort == key else key == "date"
            self.budget_sort = key
            self.remember_view()
            refresh()

        self._refresh_budget = refresh
        for key in tree["columns"]:
            tree.heading(key, command=lambda k=key: sort_by(k))
        scope.trace_add("write", change_scope)
        refresh()

        def edit(post=False):
            selected = tree.selection()
            if selected:
                row = records[selected[0]]
                if not post or row["status"] == "planned":
                    self.operation_form(row, posted=post)

        def delete(_=None):
            selected = tree.selection()
            if not selected:
                return
            row = records[selected[0]]
            detail = f"{row['title']}\n{money(row['amount'])} · {date.fromisoformat(row['day']):%d.%m.%Y}"
            if row["status"] == "posted":
                detail += "\n\nУдаление изменит учтённые доходы или расходы и может изменить остаток."
            if notice(self.root, "Удалить операцию?", detail, confirm=True):
                try:
                    self.store.delete_operation(row["id"])
                except (ValueError, sqlite3.Error) as error:
                    notice(self.root, "Операция не удалена", str(error))
                refresh()

        button(actions, "Указать текущий баланс", self.balance_form, True).pack(side="left")
        button(actions, "Сверки", self.balance_history).pack(side="left", padx=5)
        button(actions, "Начальный остаток", self.opening_form).pack(side="left")
        button(operation_actions, "Шаблоны", self.operation_templates).pack(side="left")
        button(operation_actions, "Удалить", delete).pack(side="right")
        button(operation_actions, "Изменить", edit).pack(side="right", padx=6)
        button(operation_actions, "Провести", lambda: edit(True)).pack(side="right")
        tree.bind("<Delete>", delete)
        tree.bind("<Double-1>", lambda _: edit())
        tree.bind("<Return>", lambda _: edit())

    def enable_budget_resize(self, tree):
        columns = tree["columns"]
        for key in columns:
            width = self.budget_widths.get(key, tree.column(key, "width"))
            tree.column(key, width=max(44, width), minwidth=44, stretch=False)
        scroll = ttk.Scrollbar(tree.master, orient="horizontal", command=tree.xview)
        scroll.pack(side="bottom", fill="x", before=tree)
        tree.configure(xscrollcommand=scroll.set)
        drag = None

        def press(event):
            nonlocal drag
            if tree.identify_region(event.x, event.y) == "separator":
                key = tree.identify_column(event.x)
                drag = key, event.x_root, tree.column(key, "width")
                return "break"

        def move(event):
            if drag:
                key, x, width = drag
                tree.column(key, width=max(44, width + event.x_root - x))
                return "break"

        def release(event):
            nonlocal drag
            if drag:
                move(event)
                drag = None
                self.budget_widths = {key: tree.column(key, "width") for key in columns}
                self.remember_view()
                return "break"

        def fit_default(event):
            if not self.budget_widths and not drag:
                others = sum(tree.column(key, "width") for key in columns if key != "title")
                tree.column("title", width=max(165, event.width - others - 4))

        tree.bind("<Configure>", fit_default, add="+")
        tree.bind("<ButtonPress-1>", press)
        tree.bind("<B1-Motion>", move)
        tree.bind("<ButtonRelease-1>", release)

    @staticmethod
    def draw_metric(event, title, amount, color):
        card, width, height = event.widget, event.width, event.height
        clear_surfaces(card)
        surface(card, 0, 0, width, height, 15, C.panel)
        card.create_text(12, 20, text=title, fill=C.muted, font=("Segoe UI", 9), anchor="w")
        formatted = money(amount) if amount is not None else "—"
        card.create_text(12, 45, text=formatted, fill=color, font=("Segoe UI Semibold", 12), anchor="w")

    def toggle_finance(self):
        self.show_finance = not self.show_finance
        self.render()

    def overdue(self, rows):
        form = Form(self.root, "Осталось с прошлых дней", lambda _: None, "Закрыть")
        table = self.table(form.body, (("date", "Дата", 100), ("title", "Задача", 300), ("time", "Время", 80)))
        table.configure(height=min(10, len(rows)))
        records = {str(row["id"]): row for row in rows}
        for key, row in records.items():
            table.insert("", "end", iid=key, values=(row["day"], row["title"], row["start"] or "—"))

        def edit():
            if table.selection():
                row = records[table.selection()[0]]
                form.window.destroy()
                self.task_form(row)

        table.bind("<Double-1>", lambda _: edit())
        table.bind("<Return>", lambda _: edit())
        button(form.footer, "Открыть задачу", edit).pack(side="left")

    def render_calendar(self, parent, first, last):
        if self.category_filter:
            label(parent, f"Фильтр: {self.category_filter[:36]}", 9, C.blue).pack(fill="x", pady=(0, 4))
        tasks = defaultdict(list)
        operations = defaultdict(list)
        period_tasks = [row for row in self.store.tasks(first, last) if not self.category_filter
                        or self.category_filter.casefold() in row["category"].casefold()]
        for row in period_tasks:
            tasks[row["day"]].append(row)
        self._calendar_rows = {row["id"]: dict(row) for row in period_tasks}
        self._calendar_summary = label(parent, "", 9, C.muted)
        self._calendar_summary.pack(fill="x", pady=(0, 3))
        progress = tk.Frame(parent, bg=C.bg)
        progress.pack(fill="x", pady=(0, 7))
        self._progress_label = label(progress, "", 9, C.muted)
        self._progress_label.pack(side="left")
        self._progress_track = tk.Canvas(progress, width=100, height=6, highlightthickness=0, bg=C.bg)
        self._progress_track.pack(side="left", padx=10)
        self.update_calendar_summary(period_tasks)
        if self.show_finance:
            for row in self.store.operations(first, last):
                if row["status"] != "cancelled":
                    operations[row["day"]].append(row)
        self._calendar_operations = {row["id"]: dict(row) for rows in operations.values() for row in rows}
        if self.mode == "Месяц":
            self.month_view(parent, tasks, operations)
        elif self.show_timeline:
            self.schedule(parent, first, last, tasks, operations)
        else:
            self.agenda(parent, first, last, tasks, operations)

    def update_calendar_summary(self, rows):
        active = [row for row in rows if row["status"] != "cancelled"]
        total = sum(row["entry_type"] == "task" for row in active)
        done = sum(row["entry_type"] == "task" and row["status"] == "done" for row in active)
        days = defaultdict(list)
        for row in rows:
            days[row["day"]].append(row)
        busy = sum(occupied_minutes(day) for day in days.values())
        self._calendar_summary.configure(text=f"Событий {len(active)-total}     Занято {busy//60} ч {busy%60:02d} мин")
        self._progress_label.configure(text=f"Выполнено {done} из {total}     Осталось {total-done}" if total else "Нет задач для отметки выполнения")
        track = self._progress_track
        track.delete("all")
        rounded(track, 0, 0, 100, 6, 3, fill=C.edge, outline="")
        if done:
            length = max(2, 100 * done / total)
            rounded(track, 0, 0, length, 6, min(3, length / 2), fill=C.blue, outline="")

    def refresh_calendar(self):
        first, last = self.period()
        rows = {row["id"]: dict(row) for row in self.store.tasks(first, last)
                if not self.category_filter or self.category_filter.casefold() in row["category"].casefold()}
        operations = {row["id"]: dict(row) for row in self.store.operations(first, last)
                      if row["status"] != "cancelled"} if self.show_finance else {}
        # In-place updates are safe only when membership and ordering are unchanged.
        def layout(records):
            return {key: (row["day"], row.get("start")) for key, row in records.items()}
        if layout(rows) != layout(self._calendar_rows) or layout(operations) != layout(self._calendar_operations):
            return False
        for payment, current, previous in ((False, rows, self._calendar_rows),
                                           (True, operations, self._calendar_operations)):
            for key, row in current.items():
                if row != previous[key]:
                    for card in self._cards.get((payment, key), ()):
                        card.update_record(row)
        self._calendar_rows, self._calendar_operations = rows, operations
        self.update_calendar_summary(list(rows.values()))
        return True

    def calendar_functions(self):
        form = Form(self.root, "Функции календаря", lambda _: None, "Закрыть")

        def run(action):
            form.window.destroy()
            action()

        def toggle_layout():
            self.show_timeline = not self.show_timeline
            if self.mode == "Месяц":
                self.mode = "Неделя"
            self.render()

        commands = [("Поиск", self.search_calendar), ("Фильтр и часы сетки", self.calendar_options),
                    ("Компактное расписание" if self.show_timeline else "Почасовая сетка", toggle_layout),
                    ("Шаблоны дня", self.use_day_template), ("Сохранить день как шаблон", self.save_day_template),
                    ("Добавить доход или расход", self.operation_form),
                    ("Скрыть платежи" if self.show_finance else "Показать платежи", self.toggle_finance)]
        overdue = self.store.overdue_tasks(date.today())
        if overdue:
            commands.append((f"Просроченные задачи ({len(overdue)})", lambda: self.overdue(overdue)))
        if self.store.task_undo:
            commands.append(("Отменить действие", self.undo_calendar))
        for title, action in commands:
            button(form.body, title, lambda a=action: run(a)).pack(fill="x", pady=2)

    def status_choices(self, form, current):
        label(form.body, "Статус", 9, C.muted).pack(anchor="w", pady=(6, 2))
        value = tk.StringVar(form.window, current)
        form.fields["status"] = value
        options = tk.Frame(form.body, bg=C.panel)
        options.pack(fill="x")
        for index, title in enumerate(TASK_STATES.values()):
            ttk.Radiobutton(options, text=title, variable=value, value=title).grid(
                row=index // 2, column=index % 2, sticky="w", padx=(0, 12), pady=1)

    @staticmethod
    def status_color(state):
        return {"open": C.blue, "done": C.green, "partial": C.amber, "missed": C.red,
                "cancelled": C.muted}[state]

    def mark_entry(self, row):
        def save(values):
            state = next(key for key, name in TASK_STATES.items() if name == values["status"])
            self.store.change_tasks([(row["id"], state_fields(state))])
            self.render()

        form = Form(self.root, row["title"][:54], save)
        self.status_choices(form, TASK_STATES[entry_state(row)])

    @staticmethod
    def fit_text(text, face, width):
        if width <= 0:
            return ""
        if face.measure(text) <= width:
            return text
        low, high = 0, len(text)
        while low < high:
            middle = (low + high + 1) // 2
            if face.measure(text[:middle] + "…") <= width:
                low = middle
            else:
                high = middle - 1
        return text[:low].rstrip() + "…" if low else ""

    def entry_card(self, parent, row, compact=False, payment=False):
        row = dict(row)
        line = self.card_meta.metrics("linespace")
        height = self.card_title.metrics("linespace") + line + (10 if compact else 19)
        card = tk.Canvas(parent, bg=parent.cget("bg"), width=1, height=height, highlightthickness=0,
                         takefocus=True, cursor="hand2")
        self._cards.setdefault((payment, row["id"]), []).append(card)
        scale = max(1, float(card.tk.call("tk", "scaling")) / (96 / 72))
        diameter = max(8, round((8 if compact else 11) * scale))
        dot_x = diameter / 2 + (4 if compact else 7)
        inset = round(dot_x + diameter / 2 + (5 if compact else 9))
        background = card.create_image(0, 0, anchor="nw")
        marker = card.create_image(dot_x, 0)
        title_item = card.create_text(0, 0, anchor="nw", fill=C.text)
        detail_item = card.create_text(0, 0, anchor="nw", fill=C.muted, font=self.card_meta)
        animation = None
        hint_timer = None
        hint = None
        shown_color = None
        signature = None

        def color_for_record():
            return (C.green if row["kind"] == "income" else C.red) if payment else self.status_color(entry_state(row))

        def set_marker(color):
            nonlocal shown_color
            shown_color = color
            card.marker_image = status_image(card, diameter, color)
            card.itemconfigure(marker, image=card.marker_image)

        def paint(_=None):
            nonlocal signature
            width = card.winfo_width()
            if width < 28:
                return
            current = (width, tuple(row.values()))
            if signature == current:
                return
            signature = current
            # The rounded surface is reused across cards and redraws.
            from .appearance import cached_image, surface_bitmap
            card.background_image = cached_image(card, ("surface", width, height, 7 if compact else 10, C.brand),
                lambda: surface_bitmap(width, height, 7 if compact else 10, C.brand))
            card.itemconfigure(background, image=card.background_image)
            first_y = 3 if compact else 7
            center = first_y + self.card_title.metrics("linespace") / 2
            card.coords(marker, dot_x, center)
            if shown_color is None:
                set_marker(color_for_record())
            title = row["title"].replace(" · ", " — ")
            if payment:
                detail = ("+ " if row["kind"] == "income" else "− ") + money(row["amount"])
            else:
                detail = f"{row['start']}–{row['end']}" if row["start"] else "Без времени"
                if not compact and (row["location"] or row["category"]):
                    detail += "    " + (row["location"] or row["category"])
            face = self.card_meta if compact else self.card_title
            card.coords(title_item, inset, first_y)
            card.itemconfigure(title_item, text=self.fit_text(title, face, width-inset-5), font=face)
            card.coords(detail_item, inset, first_y + self.card_title.metrics("linespace") + 2)
            card.itemconfigure(detail_item, text=self.fit_text(detail, self.card_meta, width-inset-5))

        def update_record(updated):
            nonlocal animation
            row.clear()
            row.update(updated)
            paint()
            if animation:
                card.after_cancel(animation)
                animation = None
            initial, target, start = shown_color or color_for_record(), color_for_record(), monotonic()
            if initial == target:
                return
            def frame():
                nonlocal animation
                progress = min(1, (monotonic() - start) / .12)
                set_marker(mix(initial, target, progress) if progress < 1 else target)
                animation = card.after(16, frame) if progress < 1 else None
            frame()

        def edit():
            (self.operation_form if payment else self.task_form)(row)

        def click(event):
            hide_hint()
            if not payment and event.x < inset:
                self.mark_entry(row)
            else:
                edit()

        def hide_hint(_=None):
            nonlocal hint_timer, hint
            if hint_timer:
                card.after_cancel(hint_timer)
                hint_timer = None
            if hint is not None and hint.winfo_exists():
                hint.destroy()
            hint = None

        def hover(event):
            nonlocal hint_timer
            if payment or event.x >= inset:
                hide_hint()
                return
            if hint_timer or hint:
                return
            def show():
                nonlocal hint_timer, hint
                hint_timer = None
                hint = tk.Label(self.root, text=TASK_STATES[entry_state(row)], bg=C.panel, fg=C.text,
                                font=self.card_meta, padx=9, pady=5)
                x = min(card.winfo_rootx()-self.root.winfo_rootx(),
                        self.root.winfo_width()-hint.winfo_reqwidth()-8)
                y = card.winfo_rooty()-self.root.winfo_rooty()+height
                y = min(y, self.root.winfo_height()-hint.winfo_reqheight()-8)
                hint.place(x=max(0, x), y=max(0, y))
                hint.lift()
            hint_timer = card.after(450, show)

        def cleanup(event):
            nonlocal animation
            if event.widget == card:
                hide_hint()
            if event.widget == card and animation:
                card.after_cancel(animation)
                animation = None

        card.update_record = update_record
        card.record = row
        on_resize(card, paint)
        card.bind("<Destroy>", cleanup, add="+")
        card.bind("<Button-1>", click)
        card.bind("<Motion>", hover)
        card.bind("<Leave>", hide_hint)
        card.bind("<Return>", lambda _: edit())
        if not payment:
            card.bind("<space>", lambda _: self.mark_entry(row))
        return card

    def agenda(self, parent, first, last, tasks, operations):
        dates = [first + timedelta(days=i) for i in range((last-first).days+1)]
        shown = [day for day in dates if tasks[str(day)] or operations[str(day)]]
        nav = tk.Frame(parent, bg=C.bg)
        nav.pack(fill="x", pady=(0, 6))
        for day in dates:
            caption = f"{WEEKDAYS[day.weekday()]} {day:%d.%m}"
            button(nav, caption, lambda d=day: self.open_day(d), day == self.day).pack(side="left", padx=(0, 3))
        if not shown:
            label(parent, "Записей на выбранный период пока нет.", 10, C.muted).pack(fill="x", pady=10)
            return
        pane = tk.Frame(parent, bg=C.bg)
        pane.pack(fill="both", expand=True)
        board = tk.Canvas(pane, bg=C.bg, highlightthickness=0)
        self._scroll = board
        scroll = ttk.Scrollbar(pane, orient="vertical", command=board.yview)
        scroll.pack(side="right", fill="y")
        board.pack(side="left", fill="both", expand=True)
        board.configure(yscrollcommand=scroll.set)
        listing = tk.Frame(board, bg=C.bg)
        window = board.create_window(0, 0, window=listing, anchor="nw")
        board.bind("<Configure>", lambda e: board.itemconfigure(window, width=e.width))
        listing.bind("<Configure>", lambda _: board.configure(scrollregion=board.bbox("all")))

        def wheel(event):
            hovered = board.winfo_containing(event.x_root, event.y_root)
            if not self.root.grab_current() and hovered and (
                    hovered == board or str(hovered).startswith(str(board) + ".")):
                board.yview_scroll(-int(event.delta / 120) * 3, "units")

        binding = self.root.bind("<MouseWheel>", wheel, add="+")
        board.bind("<Destroy>", lambda _: self.root.unbind("<MouseWheel>", binding))
        for day in shown:
            label(listing, f"{WEEKDAYS[day.weekday()]}  {day:%d.%m}", 10, C.blue, True).pack(
                fill="x", pady=(8, 4))
            group = tk.Frame(listing, bg=C.bg)
            group.pack(fill="x")
            columns = 3 if self.mode == "Неделя" else 1
            rows = [(row, False) for row in sorted(tasks[str(day)], key=lambda r: r["start"] or "24:00")]
            rows.extend((row, True) for row in operations[str(day)])
            for column in range(columns):
                group.grid_columnconfigure(column, weight=1, uniform="entries")
            for i, (row, payment) in enumerate(rows):
                self.entry_card(group, row, payment=payment).grid(
                    row=i // columns, column=i % columns, sticky="ew", padx=(0, 6), pady=(0, 5))

    def open_day(self, day):
        self.mode = "День"
        self.set_day(day)

    def month_view(self, parent, tasks, operations):
        grid = tk.Frame(parent, bg=C.bg)
        grid.pack(fill="both", expand=True)
        for index, name in enumerate(WEEKDAYS):
            grid.grid_columnconfigure(index, weight=1, uniform="day")
            label(grid, name, fg=C.muted).grid(row=0, column=index, sticky="ew", padx=6)
        for week, numbers in enumerate(calendar.monthcalendar(self.day.year, self.day.month), 1):
            grid.grid_rowconfigure(week, weight=1, uniform="week")
            for index, number in enumerate(numbers):
                cell = tk.Frame(grid, bg=C.panel)
                cell.grid(row=week, column=index, sticky="nsew", padx=2, pady=2)
                cell.pack_propagate(False)
                if not number:
                    continue
                day = self.day.replace(day=number)
                top = tk.Frame(cell, bg=C.panel)
                top.pack(fill="x")
                day_label = label(top, str(number), 10, C.blue if day == date.today() else C.text, True)
                day_label.configure(padx=5, pady=3, cursor="hand2")
                day_label.pack(side="left")
                day_label.bind("<Button-1>", lambda _, d=day: self.open_day(d))
                count = len(operations[str(day)])
                if count:
                    label(top, f"₽ {count}", 9, C.green).pack(side="right", padx=4)
                if tasks[str(day)]:
                    self.fill_month_cell(cell, top, day, tasks[str(day)])
                cell.bind("<Double-1>", lambda _, d=day: self.task_form(day=d))

    def fill_month_cell(self, cell, top, day, rows):
        height = self.card_title.metrics("linespace") + self.card_meta.metrics("linespace") + 11
        cards = [self.entry_card(cell, row, compact=True) for row in
                 sorted(rows, key=lambda row: row["start"] or "24:00")[:5]]
        more = label(top, "", 8, C.blue)
        more.bind("<Button-1>", lambda _: self.open_day(day))
        shown = None

        def resize(event):
            nonlocal shown
            available = max(0, event.height - top.winfo_reqheight() - 2)
            slots = min(len(cards), available // height)
            if slots == shown:
                return
            shown = slots
            more.pack_forget()
            for i, card in enumerate(cards):
                if i < slots:
                    card.pack(fill="x", padx=3, pady=(0, 1))
                else:
                    card.pack_forget()
            if slots < len(rows):
                more.configure(text=f"+{len(rows) - slots}", cursor="hand2")
                more.pack(side="right", padx=3)

        cell.bind("<Configure>", resize)

    def day_items(self, day, tasks, operations):
        form = Form(self.root, f"{day:%d.%m.%Y} · Задачи и платежи", lambda _: None, "Закрыть")
        tree = self.table(form.body, (("time", "Время", 70), ("title", "Запись", 280), ("state", "Статус", 155)))
        records = {}
        for index, row in enumerate([*tasks, *operations]):
            is_task = "start" in row.keys()
            title = row["title"] if is_task else f"{row['title']} · {money(row['amount'])}"
            states = TASK_STATES if is_task else OP_STATES
            state = states[entry_state(row) if is_task else row["status"]]
            records[str(index)] = row, is_task
            tree.insert("", "end", iid=str(index),
                        values=((row["start"] or "—") if is_task else "₽", title, state))

        def edit():
            if tree.selection():
                row, is_task = records[tree.selection()[0]]
                form.window.destroy()
                (self.task_form if is_task else self.operation_form)(row)

        tree.bind("<Double-1>", lambda _: edit())
        tree.bind("<Return>", lambda _: edit())
        button(form.footer, "Открыть", edit).pack(side="left")
        button(form.footer, "+ Операция", lambda: (form.window.destroy(), self.operation_form(day=day))).pack(side="left", padx=4)

    def schedule(self, parent, first, last, tasks, operations):
        dates = [first + timedelta(days=index) for index in range((last - first).days + 1)]
        header = tk.Frame(parent, bg=C.bg)
        header.pack(fill="x", padx=(55, 16), pady=(0, 5))
        for index, day in enumerate(dates):
            header.grid_columnconfigure(index, weight=1, uniform="day")
            cell = tk.Frame(header, bg=C.panel, height=100)
            cell.grid(row=0, column=index, sticky="nsew", padx=1)
            cell.pack_propagate(False)
            button(cell, f"{WEEKDAYS[day.weekday()]}  {day:%d.%m}", lambda d=day: self.open_day(d),
                   day == self.day).pack(fill="x")
            day_tasks, payments = tasks[str(day)], operations[str(day)]
            untimed = [row for row in day_tasks if row["start"] is None]
            entries = [(row, True) for row in untimed] + [(row, False) for row in payments]
            for row, is_task in entries[:2]:
                if is_task:
                    prefix = "✓ " if row["status"] == "done" else "× " if row["status"] == "cancelled" else ""
                    title, color = prefix + row["title"], C.muted
                else:
                    prefix, color = ("+ ", C.green) if row["kind"] == "income" else ("− ", C.red)
                    title = prefix + money(row["amount"])
                item = label(cell, title, 9, color)
                item.pack(fill="x", padx=4)
                item.bind("<Button-1>", lambda _, r=row, t=is_task: (self.task_form if t else self.operation_form)(r))
            if len(entries) > 2:
                more = label(cell, f"Ещё {len(entries) - 2}", 8, C.blue)
                more.pack(fill="x", padx=4)
                more.bind("<Button-1>", lambda _, d=day, t=day_tasks, p=payments: self.day_items(d, t, p))
            cell.bind("<Button-3>", lambda _, d=day, t=day_tasks, p=payments: self.day_items(d, t, p))
        footer = tk.Frame(parent, bg=C.bg)
        footer.pack(side="bottom", fill="x", pady=(5, 0))
        label(footer, "Двойной щелчок добавляет задачу. Потяните нижний край записи, чтобы изменить длительность.",
              9, C.muted).pack(side="left")
        button(footer, "Записи дня", lambda: self.day_items(self.day, tasks[str(self.day)],
                                                               operations[str(self.day)])).pack(side="right")
        body = tk.Frame(parent, bg=C.bg)
        body.pack(fill="both", expand=True)
        canvas = tk.Canvas(body, bg=C.panel, highlightthickness=0, takefocus=True)
        self._scroll = canvas
        scroll = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        canvas.bind("<MouseWheel>", lambda event: canvas.yview_scroll(-int(event.delta / 120) * 3, "units"))
        gutter, px_per_hour = 55, 68
        first_hour, last_hour = self.store.visible_hours()
        total_height = px_per_hour * (last_hour - first_hour)
        drag = None

        def column_width():
            return max(1, (canvas.winfo_width() - gutter) / len(dates))

        def location(event):
            x = event.x - gutter
            index = int(x / column_width())
            if x < 0 or index >= len(dates):
                return None
            minute = int(canvas.canvasy(event.y) * 60 / px_per_hour) + first_hour * 60
            return dates[index], max(0, min(1439, minute)) // 15 * 15

        def begin(event, row):
            nonlocal drag
            position = canvas.canvasy(event.y) * 60 / px_per_hour + first_hour * 60
            resize = abs(position - minutes(row["end"])) * px_per_hour / 60 <= 6
            anchor = row["end"] if resize else row["start"]
            drag = row, event.x_root, event.y_root, position - minutes(anchor), resize
            return "break"

        def release(event):
            nonlocal drag
            if not drag:
                return
            row, x, y, offset, resize = drag
            drag = None
            if abs(event.x_root - x) + abs(event.y_root - y) < 7:
                self.task_form(row)
                return
            target = location(event)
            if not target:
                return
            day, _ = target
            duration = minutes(row["end"]) - minutes(row["start"])
            raw = round((canvas.canvasy(event.y) * 60 / px_per_hour + first_hour * 60 - offset) / 15) * 15
            if resize:
                day = date.fromisoformat(row["day"])
                start = minutes(row["start"])
                finish = min(1439, max(start + 1, raw))
            else:
                start = max(0, min(1439 - duration, raw))
                finish = start + duration
            new_start, new_end = clock(start), clock(finish)
            if entry_state(row) in ("open", "partial") and not self.confirm_overlap(day, new_start, new_end, row["id"]):
                return
            self.store.save_task((row["title"], str(day), new_start, new_end, row["category"], row["note"], row["status"]),
                                 row["id"])
            self.set_day(day)

        def create(event):
            if canvas.find_withtag("current"):
                current = canvas.gettags("current")
                if "task" in current:
                    return
            target = location(event)
            if target:
                day, minute = target
                self.task_form(day=day, start=clock(minute), end=clock(min(1439, minute + 60)))

        def draw(_=None):
            clear_surfaces(canvas)
            width, step = canvas.winfo_width(), column_width()
            canvas.configure(scrollregion=(0, 0, width, total_height + 5))
            for index, day in enumerate(dates):
                x = gutter + index * step
                if day == date.today():
                    canvas.create_rectangle(x, 0, x + step, total_height, fill=C.today, outline="")
                canvas.create_line(x, 0, x, total_height, fill=C.edge)
            for hour in range(first_hour, last_hour):
                y = (hour - first_hour) * px_per_hour
                canvas.create_line(gutter, y, width, y, fill=C.edge)
                canvas.create_text(9, y + 10, text=f"{hour:02d}:00", anchor="w", fill=C.muted, font=("Segoe UI", 9))
            for index, day in enumerate(dates):
                timed = [row for row in tasks[str(day)] if row["start"] and minutes(row["start"]) < last_hour * 60
                         and minutes(row["end"]) > first_hour * 60]
                for group in schedule_groups(timed):
                    lane_count = max(lane for _, lane in group) + 1
                    lane_width = step / lane_count
                    for row, lane in group:
                        x = gutter + index * step + lane * lane_width + 2
                        y = max(0, (minutes(row["start"]) - first_hour * 60) * px_per_hour / 60)
                        end = min(total_height, (minutes(row["end"]) - first_hour * 60) * px_per_hour / 60)
                        right = x + max(2, lane_width - 4)
                        tag = f"task{row['id']}"
                        fill = {"open": C.selected, "done": C.done, "cancelled": C.cancelled}[row["status"]]
                        if row["entry_type"] == "event" and row["status"] == "open":
                            fill = C.brand
                        bottom = max(y + 2, end)
                        radius = min(6, (right - x) / 2, (bottom - y) / 2)
                        surface(canvas, x, y, right - x, bottom - y, radius, fill, (tag, "task"))
                        text = f"{row['start']}  {row['title'].replace(' · ', ' — ')}"
                        if end - y >= 16 and lane_width >= 28:
                            bitmap = status_image(canvas, 9, self.status_color(entry_state(row)))
                            item = canvas.create_image(x+7, y+10, image=bitmap, tags=(tag, "task"))
                            canvas.surfaces[item] = bitmap
                            canvas.create_text(x + 14, y + 9,
                                               text=self.fit_text(text, self.card_meta, lane_width - 19),
                                               anchor="w", fill=C.text, font=self.card_meta, tags=(tag, "task"))
                        canvas.tag_bind(tag, "<ButtonPress-1>", lambda event, r=row: begin(event, r))
                        canvas.tag_bind(tag, "<Button-3>", lambda _, r=row: self.task_form(r))
            draw_now()

        def draw_now():
            canvas.delete("now")
            now = datetime.now()
            if now.date() in dates and first_hour <= now.hour < last_hour:
                x = gutter + dates.index(now.date()) * column_width()
                y = (now.hour - first_hour + now.minute / 60) * px_per_hour
                canvas.create_line(x, y, x + column_width(), y, fill=C.blue, width=2, tags="now")
                canvas.create_oval(x - 3, y - 3, x + 3, y + 3, fill=C.blue, outline="", tags="now")
                if canvas.find_withtag("task"):
                    canvas.tag_lower("now", "task")

        def tick():
            nonlocal timer
            if canvas.winfo_exists():
                draw_now()
                timer = self.root.after(60000, tick)

        on_resize(canvas, draw)
        canvas.bind("<ButtonRelease-1>", release)
        canvas.bind("<Double-1>", create)
        timed_today = [minutes(row["start"]) for row in tasks[str(self.day)] if row["start"]]
        now = datetime.now()
        target = now.hour * 60 + now.minute - 90 if now.date() in dates else min([7 * 60, *timed_today])
        fraction = max(0, (target - first_hour * 60) / ((last_hour - first_hour) * 60))
        canvas.after_idle(lambda: canvas.yview_moveto(fraction) if canvas.winfo_exists() else None)
        timer = self.root.after(60000, tick)

        def stop_tick(_):
            self.root.after_cancel(timer)

        canvas.bind("<Destroy>", stop_tick, add="+")


def occupied_minutes(rows):
    intervals = sorted((minutes(row["start"]), minutes(row["end"])) for row in rows
                       if row["start"] and row["status"] != "cancelled")
    total = boundary = 0
    for start, end in intervals:
        total += max(0, end - max(start, boundary))
        boundary = max(boundary, end)
    return total


def schedule_groups(rows):
    """Assign separate columns to overlapping intervals."""
    group, ends = [], []
    for row in rows:
        if group and row["start"] >= max(ends):
            yield group
            group, ends = [], []
        lane = next((index for index, end in enumerate(ends) if end <= row["start"]), len(ends))
        if lane == len(ends):
            ends.append(row["end"])
        else:
            ends[lane] = row["end"]
        group.append((row, lane))
    if group:
        yield group
