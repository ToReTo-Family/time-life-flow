"""Draw the calendar and clock icon as a multi-resolution Windows ICO."""

import math
from pathlib import Path
import struct
import zlib


def rounded(x, y, left, top, right, bottom, radius):
    if not (left <= x <= right and top <= y <= bottom):
        return False
    delta_x = max(left + radius - x, 0, x - right + radius)
    delta_y = max(top + radius - y, 0, y - bottom + radius)
    return delta_x**2 + delta_y**2 <= radius**2


def near_line(x, y, start, end, thickness):
    dx, dy = end[0] - start[0], end[1] - start[1]
    t = ((x - start[0]) * dx + (y - start[1]) * dy) / (dx**2 + dy**2)
    t = min(1, max(0, t))
    return math.hypot(x - start[0] - t * dx, y - start[1] - t * dy) <= thickness / 2


def color(x, y):
    distance = math.hypot(x - 68, y - 68)
    if distance <= 19:
        if near_line(x, y, (68, 60), (68, 68), 4.8) or near_line(x, y, (68, 68), (75, 72), 4.8):
            return (235, 244, 255, 255)
        return (62, 98, 141, 255)
    if distance <= 22:
        return (32, 43, 58, 255)
    if rounded(x, y, 32, 20, 40, 35, 4) or rounded(x, y, 55, 20, 63, 35, 4):
        return (235, 244, 255, 255)
    if rounded(x, y, 20, 27, 76, 76, 10):
        return (134, 175, 220, 255) if y < 41 else (185, 209, 235, 255)
    if rounded(x, y, 3, 3, 97, 97, 23):
        return (32, 43, 58, 255)
    return (0, 0, 0, 0)


def small_color(x, y):
    if not rounded(x, y, 3, 3, 97, 97, 20):
        return (0, 0, 0, 0)
    if near_line(x, y, (50, 49), (50, 65), 8) or near_line(x, y, (50, 65), (63, 73), 8):
        return (32, 43, 58, 255)
    if rounded(x, y, 32, 16, 41, 36, 3) or rounded(x, y, 59, 16, 68, 36, 3):
        return (235, 244, 255, 255)
    if rounded(x, y, 16, 26, 84, 84, 10):
        return (134, 175, 220, 255) if y < 43 else (185, 209, 235, 255)
    return (32, 43, 58, 255)


def png(size):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    offsets = (0.125, 0.375, 0.625, 0.875) if size <= 64 else (0.25, 0.75)
    artwork = small_color if size <= 40 else color
    rows = bytearray()
    for y in range(size):
        rows.append(0)
        for x in range(size):
            samples = [artwork(100 * (x + dx) / size, 100 * (y + dy) / size)
                       for dx in offsets for dy in offsets]
            visible = [sample for sample in samples if sample[3]]
            count = len(visible)
            rows.extend(sum(sample[c] for sample in visible) // max(1, count) for c in range(3))
            rows.append(round(255 * count / len(samples)))
    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def main():
    sizes = (16, 20, 24, 28, 32, 36, 40, 48, 64, 128, 256)
    directory = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
    images = bytearray()
    for size in sizes:
        data = png(size)
        offset = 6 + 16 * len(sizes) + len(images)
        directory.extend(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset))
        images.extend(data)
    target = Path(__file__).resolve().parents[1] / "src" / "time_life_flow" / "time-life-flow.ico"
    target.write_bytes(directory + images)


if __name__ == "__main__":
    main()
