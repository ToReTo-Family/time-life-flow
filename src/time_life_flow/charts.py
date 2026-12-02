"""Interactive budget charts drawn by the local Tk interface."""
import tkinter as tk
from tkinter import font

from .appearance import PALETTES, on_resize
from .store import money


class BudgetCharts(tk.Frame):
    def __init__(self, parent, colors, first, last, select):
        super().__init__(parent, bg=colors.bg)
        self.colors, self.first, self.last, self.select = colors, first, last, select
        self.accents = (("#88B7EF", "#C2A1E6", "#83C9C3", "#E2B482") if colors == PALETTES["dark"]
                        else ("#396EA7", "#8053A3", "#2E7976", "#946329"))
        self.data = ([], [], [])
        self.days = []
        self.face = font.Font(root=self, family="Segoe UI", size=9)
        self.columnconfigure((0, 1), weight=1, uniform="chart")
        self.line, self.bars = [tk.Canvas(self, bg=colors.panel, width=1, height=142,
                                          highlightthickness=0) for _ in range(2)]
        for i, canvas in enumerate((self.line, self.bars)):
            canvas.grid(row=0, column=i, sticky="ew", padx=(0, 5) if not i else (5, 0))
            on_resize(canvas, lambda _, c=canvas: self.draw(c))
        self.line.bind("<Motion>", self.point)
        self.line.bind("<Leave>", lambda _: self.line.delete("hint"))
        self.line.bind("<Button-1>", lambda e: self.point(e, True))

    def update_data(self, data):
        if data != self.data:
            self.data = data
            for canvas in (self.line, self.bars):
                self.draw(canvas)

    def text(self, canvas, x, y, text, **kwargs):
        canvas.create_text(x, y, text=text, anchor=kwargs.pop("anchor", "w"),
                           fill=kwargs.pop("fill", self.colors.text), font=self.face, **kwargs)

    def draw(self, canvas):
        canvas.delete("all")
        w = canvas.winfo_width()
        if w < 20:
            return
        actual, forecast, categories = self.data
        if canvas == self.bars:
            self.text(canvas, 12, 15, "Расходы по категориям")
            if not categories:
                self.text(canvas, 12, 70, "За период нет оплаченных расходов", fill=self.colors.muted)
                return
            total = sum(value for _, value in categories)
            groups = [([name], value) for name, value in categories[:3]]
            if categories[3:]:
                groups.append(([name for name, _ in categories[3:]], sum(v for _, v in categories[3:])))
            peak = max(value for _, value in groups)
            for index, (names, value) in enumerate(groups):
                y, tag = 38 + 26*index, f"category{index}"
                name = "Другие категории" if len(names) > 1 else names[0] or "Без категории"
                amount = f"{money(value)}   {value / total:.0%}"
                canvas.create_rectangle(9, y-10, w-9, y+13, outline="", fill=self.colors.panel, tags=tag)
                width = w - self.face.measure(amount) - 36
                if self.face.measure(name) > width:
                    lo, hi = 0, len(name)
                    while lo < hi:
                        mid = (lo + hi + 1) // 2
                        if self.face.measure(name[:mid] + "…") <= width:
                            lo = mid
                        else:
                            hi = mid - 1
                    name = name[:lo] + "…"
                self.text(canvas, 12, y, name, tags=tag)
                self.text(canvas, w-12, y, amount, anchor="e", tags=tag)
                canvas.create_line(12, y+10, 12+(w-24)*value/peak, y+10,
                                   fill=self.accents[index], width=3, capstyle="round", tags=tag)
                canvas.tag_bind(tag, "<Button-1>", lambda _, n=names: self.select("category", n))
            return
        self.text(canvas, 12, 15, "Остаток по дням")
        self.days = []
        if not (actual or forecast):
            self.text(canvas, 12, 70, "За период нет данных об остатке", fill=self.colors.muted)
            return
        values = [v for _, v in actual + forecast]
        low, high = min(values), max(values)
        for value, y in ((high, 44), (low, 104)):
            canvas.create_line(12, y, w-12, y, fill=self.colors.edge)
        for points, planned in ((actual, False), (forecast, True)):
            coords = []
            for day, value in points:
                x = 14 + (w-28)*(day-self.first).days / max(1, (self.last-self.first).days)
                if self.first == self.last:
                    x = w/2
                y = 74 if low == high else 104 - 60*(value-low)/(high-low)
                self.days.append((x, y, day, value, planned))
                coords.extend((x, y))
            if not coords:
                continue
            color = self.accents[1 if planned else 0]
            if len(coords) >= 4:
                canvas.create_line(*coords, fill=color, width=2, dash=(4, 3) if planned else ())
            x, y = coords[-2:]
            canvas.create_oval(x-3, y-3, x+3, y+3, fill=color, outline="")
        self.text(canvas, 12, 32, f"{money(low)}  —  {money(high)}", fill=self.colors.muted)
        self.text(canvas, 12, 123, self.first.strftime("%d.%m"))
        self.text(canvas, w/2-4, 123, "━ факт", anchor="e", fill=self.accents[0])
        self.text(canvas, w/2+4, 123, "┄ прогноз", fill=self.accents[1])
        self.text(canvas, w-12, 123, self.last.strftime("%d.%m"), anchor="e")

    def point(self, event, activate=False):
        self.line.delete("hint")
        if not self.days:
            return
        _, _, day, value, planned = min(self.days, key=lambda p: (abs(p[0]-event.x), abs(p[1]-event.y)))
        if activate:
            self.select("day", str(day))
            return
        self.line.create_rectangle(0, 0, self.line.winfo_width(), 26, fill=self.colors.panel,
                                   outline="", tags="hint")
        self.text(self.line, 12, 14, f"{day:%d.%m}    {money(value)}    {'прогноз' if planned else 'факт'}", tags="hint")
