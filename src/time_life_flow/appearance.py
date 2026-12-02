"""Theme colors and animated desktop controls."""

from dataclasses import dataclass
from collections import OrderedDict
from functools import lru_cache
from time import monotonic
import tkinter as tk
from tkinter import font
from PIL import Image, ImageDraw, ImageTk


@dataclass(frozen=True)
class Palette:
    bg: str
    panel: str
    edge: str
    text: str
    muted: str
    blue: str
    green: str
    red: str
    amber: str
    accent_fill: str
    accent_hover: str
    accent_text: str
    hover: str
    selected: str
    done: str
    cancelled: str
    today: str
    brand: str
    shadow: str


PALETTES = {
    "dark": Palette("#1B1E24", "#242932", "#343D49", "#EEF1F5", "#B1BBC9", "#A8C4E3",
                    "#A3C7BA", "#DBADB1", "#D6BF9D", "#A8C4E3", "#C2D6EA", "#1D2C3C",
                    "#303947", "#334456", "#303E49", "#333840", "#29333F", "#304158", "#191D23"),
    "light": Palette("#F3F5F8", "#FFFFFF", "#DFE5ED", "#263244", "#58677A", "#456C99",
                     "#41695E", "#8B4C53", "#785E3F", "#456C99", "#385D86", "#FFFFFF",
                     "#E8EEF5", "#DCE7F2", "#E0E9ED", "#E7EAEE", "#E9EFF6", "#E5ECF4", "#D2DBE5"),
}


@lru_cache(maxsize=48)
def surface_bitmap(width, height, radius, fill):
    scale = 3
    mask = Image.new("L", (width * scale, height * scale))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, mask.width - 1, mask.height - 1),
                                           radius * scale, fill=255)
    surface = Image.new("RGBA", (width, height), fill)
    surface.putalpha(mask.resize(surface.size, Image.Resampling.LANCZOS))
    return surface


def surface(canvas, left, top, width, height, radius, fill, tags=()):
    width, height = max(1, round(width)), max(1, round(height))
    bitmap = cached_image(canvas, ("surface", width, height, radius, fill),
                          lambda: surface_bitmap(width, height, radius, fill))
    item = canvas.create_image(left, top, image=bitmap, anchor="nw", tags=tags)
    if not hasattr(canvas, "surfaces"):
        canvas.surfaces = {}
    canvas.surfaces[item] = bitmap
    return item


def cached_image(widget, key, factory):
    """Keep a bounded image cache per Tcl interpreter, never across roots."""
    root = widget._root()
    if not hasattr(root, "_image_cache"):
        root._image_cache = OrderedDict()
    cache = root._image_cache
    if key not in cache:
        cache[key] = ImageTk.PhotoImage(factory(), master=root)
    cache.move_to_end(key)
    while len(cache) > 96:
        cache.popitem(last=False)
    return cache[key]


def status_image(widget, diameter, color):
    def draw():
        scale = 4
        image = Image.new("RGBA", (diameter * scale, diameter * scale))
        ImageDraw.Draw(image).ellipse((2, 2, image.width - 3, image.height - 3), fill=color)
        return image.resize((diameter, diameter), Image.Resampling.LANCZOS)
    return cached_image(widget, ("status", diameter, color), draw)


def radio_image(root, diameter, palette, selected):
    scale = 4
    size = diameter * scale
    image = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(image)
    edge = palette.blue if selected else palette.muted
    draw.ellipse((2, 2, size - 3, size - 3), fill=palette.bg, outline=edge, width=scale)
    if selected:
        inset = round(size * .27)
        draw.ellipse((inset, inset, size - inset - 1, size - inset - 1), fill=palette.blue)
    return ImageTk.PhotoImage(image.resize((diameter, diameter), Image.Resampling.LANCZOS), master=root)


def on_resize(widget, callback):
    """Coalesce configure bursts and skip position-only events."""
    pending = None
    previous = None
    latest = None

    def flush():
        nonlocal pending, previous
        pending = None
        size = (latest.width, latest.height)
        if size != previous:
            previous = size
            callback(latest)

    def schedule(event):
        nonlocal pending, latest
        if event.widget != widget:
            return
        latest = event
        if pending is None:
            pending = widget.after_idle(flush)

    def cleanup(event):
        nonlocal pending
        if event.widget == widget and pending is not None:
            widget.after_cancel(pending)
            pending = None

    widget.bind("<Configure>", schedule)
    widget.bind("<Destroy>", cleanup, add="+")


def clear_surfaces(canvas, tag="all"):
    for item in canvas.find_withtag(tag):
        if hasattr(canvas, "surfaces"):
            canvas.surfaces.pop(item, None)
    canvas.delete(tag)


def rounded(canvas, left, top, right, bottom, radius, **options):
    return canvas.create_polygon(
        left + radius, top, right - radius, top, right, top, right, top + radius,
        right, bottom - radius, right, bottom, right - radius, bottom,
        left + radius, bottom, left, bottom, left, bottom - radius,
        left, top + radius, left, top, smooth=True, splinesteps=16, **options,
    )


def mix(start, end, progress):
    first, last = (bytes.fromhex(color[1:]) for color in (start, end))
    return "#" + bytes(round(a + (b - a) * progress) for a, b in zip(first, last)).hex()


@lru_cache(maxsize=32)
def corner_mask(radius):
    """Count covered subpixels on an 8 by 8 grid for one rounded corner."""
    samples = [(i + .5) / 8 for i in range(8)]
    return tuple(tuple(sum((x + dx - radius)**2 + (y + dy - radius)**2 <= radius**2
                           for dx in samples for dy in samples)
                       for x in range(radius)) for y in range(radius))


def button_bitmap(width, height, background, fill, focus):
    """Compose antialiased edges against the actual parent surface."""
    radius = min(13, width // 2, height // 2)
    outer = focus or fill
    def ramp(first, last):
        start, end = bytes.fromhex(first[1:]), bytes.fromhex(last[1:])
        return [bytes((a * (64 - n) + b * n + 32) // 64 for a, b in zip(start, end)) for n in range(65)]

    def scanline(w, r, y, colors):
        if y >= r:
            return colors[64] * w
        edge = [colors[n] for n in corner_mask(r)[y]]
        return b"".join(edge) + colors[64] * (w - 2 * r) + b"".join(reversed(edge))

    colors = ramp(background, outer)
    inner = ramp(outer, fill) if focus else None
    rows = []
    for y in range((height + 1) // 2):
        line = scanline(width, radius, y, colors)
        if inner and y >= 2 and width > 4:
            middle = scanline(width - 4, radius - 2, y - 2, inner)
            # Preserve the outside of each curved corner beneath the focus ring.
            mask = corner_mask(radius - 2)
            skip = mask[y - 2].count(0) * 3 if y < radius else 0
            margin = 6 + skip
            line = line[:margin] + middle[skip:len(middle) - skip] + line[-margin:]
        rows.append(line)
    return f"P6\n{width} {height}\n255\n".encode() + b"".join(rows + rows[:height // 2][::-1])


class Action(tk.Canvas):
    def __init__(self, parent, title, command, colors, primary=False):
        self.colors, self.command = colors, command
        self.normal = colors.accent_fill if primary else colors.panel
        self.hover = colors.accent_hover if primary else colors.hover
        self.fill = self.normal
        self.foreground = colors.accent_text if primary else colors.text
        self.title = title
        self.typeface = font.Font(root=parent, family="Segoe UI", size=10, weight="bold" if primary else "normal")
        px = getattr(getattr(parent._root(), "_flow_display", None), "pixels", lambda size: size)
        super().__init__(parent, bg=parent.cget("bg"), bd=0, highlightthickness=0, takefocus=True,
                         cursor="hand2", width=self.typeface.measure(title) + px(24),
                         height=max(px(31), self.typeface.metrics("linespace") + px(12)))
        self.animation = None
        self.pressed = self.focused = False
        on_resize(self, self.draw)
        self.bind("<Enter>", lambda _=None: self.pointer(True))
        self.bind("<Leave>", lambda _=None: self.pointer(False))
        self.bind("<ButtonPress-1>", self.press)
        self.bind("<ButtonRelease-1>", self.release)
        self.bind("<FocusIn>", lambda _=None: self.focus_changed(True))
        self.bind("<FocusOut>", lambda _=None: self.focus_changed(False))
        self.bind("<Return>", lambda _=None: self.invoke())
        self.bind("<space>", lambda _=None: self.invoke())

    def draw(self, _=None):
        width, height = self.winfo_width(), self.winfo_height()
        if min(width, height) < 4:
            return
        signature = (width, height, self.cget("bg"), self.fill, self.focused, self.pressed, self.title)
        if getattr(self, "_draw_signature", None) == signature:
            return
        self._draw_signature = signature
        pixels = button_bitmap(width, height, self.cget("bg"), self.fill,
                               self.colors.blue if self.focused else None)
        self.surface = tk.PhotoImage(master=self, data=pixels, format="PPM")
        if not hasattr(self, "_background_item"):
            self._background_item = self.create_image(0, 0, anchor="nw")
            self._text_item = self.create_text(0, 0, fill=self.foreground, font=self.typeface)
        self.itemconfigure(self._background_item, image=self.surface)
        self.coords(self._text_item, width / 2, height / 2 + int(self.pressed))
        self.itemconfigure(self._text_item, text=self.title, fill=self.foreground)

    def set_selected(self, selected):
        if self.animation:
            self.after_cancel(self.animation)
            self.animation = None
        self.normal = self.colors.accent_fill if selected else self.colors.panel
        self.hover = self.colors.accent_hover if selected else self.colors.hover
        self.foreground = self.colors.accent_text if selected else self.colors.text
        self.typeface.configure(weight="bold" if selected else "normal")
        self.configure(width=self.typeface.measure(self.title) + 24)
        self.fill = self.normal
        self.draw()

    def focus_changed(self, focused):
        self.focused = focused
        self.draw()

    def pointer(self, inside):
        if self.animation:
            self.after_cancel(self.animation)
        initial, target, start = self.fill, self.hover if inside else self.normal, monotonic()

        def frame():
            progress = min(1, (monotonic() - start) / .14)
            self.fill = mix(initial, target, 1 - (1 - progress)**3) if progress < 1 else target
            self.draw()
            self.animation = self.after(15, frame) if progress < 1 else None

        frame()

    def press(self, _):
        self.focus_set()
        self.pressed = True
        self.draw()

    def release(self, event):
        pressed = self.pressed
        self.pressed = False
        self.draw()
        if pressed and 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.invoke()

    def invoke(self):
        self.command()
        return "break"

    def destroy(self):
        if self.animation:
            self.after_cancel(self.animation)
        super().destroy()
