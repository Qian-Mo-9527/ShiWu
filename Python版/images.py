"""通过 Windows 自带的 GDI+ 读取和缩放图片，Tkinter 负责显示。"""

import atexit
from collections import OrderedDict
from contextlib import ExitStack
import ctypes as c
from functools import lru_cache
import math
from pathlib import Path
import struct
import sys
import tkinter as tk
from tkinter import filedialog
from uuid import uuid4
import zlib


BASE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
MAX_BYTES = 20 * 1024 * 1024
PNG_HEADER = b"\x89PNG\r\n\x1a\n"
ARGB32 = 0x26200A  # GDI+ PixelFormat32bppARGB


class ImageError(Exception):
    """可直接在选图对话框中显示的错误。"""


class _Startup(c.Structure):
    _fields_ = [("version", c.c_uint), ("callback", c.c_void_p),
                ("no_thread", c.c_int), ("no_codecs", c.c_int)]


def _check(status):
    if status:
        raise ImageError("无法解码这张图片，请选择有效的 JPG 或 PNG 文件。")


@lru_cache(maxsize=1)
def _gdiplus():
    if sys.platform != "win32":
        raise ImageError("此版本的图片处理需要 Windows。")
    dll = c.WinDLL("gdiplus")
    token = c.c_size_t()
    _check(dll.GdiplusStartup(c.byref(token), c.byref(_Startup(1)), None))
    atexit.register(dll.GdiplusShutdown, token)
    return dll


def _render(path, width, height, cover):
    """返回 BGRA 缓冲区。缩放前限制原图大小，退出时释放所有原生对象和文件锁。"""
    if not 0 < path.stat().st_size <= MAX_BYTES:
        raise ImageError("图片为空或超过 20 MB。")
    with path.open("rb") as file:
        header = file.read(8)
    if header != PNG_HEADER and not header.startswith(b"\xff\xd8\xff"):
        raise ImageError("请选择有效的 JPG 或 PNG 文件。")

    dll = _gdiplus()
    pixels = bytearray(width * height * 4)
    buffer = (c.c_ubyte * len(pixels)).from_buffer(pixels)
    with ExitStack() as stack:
        def acquire(create, dispose, *args):
            handle = c.c_void_p()
            _check(create(*args, c.byref(handle)))
            stack.callback(dispose, handle)
            return handle

        source = acquire(dll.GdipCreateBitmapFromFile, dll.GdipDisposeImage, str(path))
        w, h = c.c_uint(), c.c_uint()
        _check(dll.GdipGetImageWidth(source, c.byref(w)))
        _check(dll.GdipGetImageHeight(source, c.byref(h)))
        w, h = w.value, h.value
        if not w or not h or max(w, h) > 12000 or w * h > 40_000_000:
            raise ImageError("图片的宽高不能超过 12000 像素，总像素不能超过 4000 万。")

        target = acquire(dll.GdipCreateBitmapFromScan0, dll.GdipDisposeImage,
                         width, height, width * 4, ARGB32, buffer)
        graphics = acquire(dll.GdipGetImageGraphicsContext, dll.GdipDeleteGraphics, target)
        attrs = acquire(dll.GdipCreateImageAttributes, dll.GdipDisposeImageAttributes)
        _check(dll.GdipSetInterpolationMode(graphics, 7))  # 高质量双三次插值
        _check(dll.GdipSetPixelOffsetMode(graphics, 4))
        _check(dll.GdipSetImageAttributesWrapMode(attrs, 3, 0, 0))  # 边缘镜像，避免白边

        if cover:  # 裁剪原图中央与目标同宽高比的区域
            scale = max(width / w, height / h)
            sw, sh = width / scale, height / scale
            dw, dh = width, height
        else:  # 等比例居中，留白透明
            scale = min(width / w, height / h)
            sw, sh = w, h
            dw, dh = max(1, round(w * scale)), max(1, round(h * scale))
        rects = ((width - dw) // 2, (height - dh) // 2, dw, dh,
                 (w - sw) / 2, (h - sh) / 2, sw, sh)
        _check(dll.GdipDrawImageRectRect(graphics, source, *map(c.c_float, rects),
                                          2, attrs, None, None))  # 2 表示像素单位
    return pixels


def _circle(pixels, width, height):
    """只改变透明度，边界处平滑过渡，保留图片本身的透明通道。"""
    radius = min(width, height) / 2
    for y in range(height):
        for x in range(width):
            distance = math.hypot(x + 0.5 - width / 2, y + 0.5 - height / 2)
            if distance > radius - 0.5:
                i = (y * width + x) * 4 + 3
                pixels[i] = round(pixels[i] * max(0, radius + 0.5 - distance))


def _png(pixels, width, height):
    """将 GDI+ 的 BGRA 转成 Tk 直接接受的 RGBA PNG，无需写临时文件。"""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    pixels[::4], pixels[2::4] = pixels[2::4], pixels[::4]
    stride = width * 4
    rows = b"".join(b"\0" + pixels[i:i + stride] for i in range(0, len(pixels), stride))
    header = struct.pack(">II5B", width, height, 8, 6, 0, 0, 0)
    return PNG_HEADER + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows, 1)) + chunk(b"IEND", b"")


def _arc(x, y, radius, start=0, end=360):
    steps = math.ceil(abs(end - start) / 15)
    angles = (math.radians(start + (end - start) * i / steps) for i in range(steps + 1))
    return [(x + radius * math.cos(a), y + radius * math.sin(a)) for a in angles]


# 每个图标由 24 × 24 坐标系中的几条折线组成，弧线也用相同的圆头笔画。
_ICONS = {
    "eye_open": [_arc(12, 16.5, 11, 204, 336), _arc(12, 7.5, 11, 24, 156),
                 _arc(12, 12, 3.1)],
    "eye_closed": [_arc(12, 1, 12.5, 37, 143),
                   [(5, 11.35), (3, 14)], [(9.5, 13.25), (8.8, 16.7)],
                   [(14.5, 13.25), (15.2, 16.7)], [(19, 11.35), (21, 14)]],
    "market": [[(2, 9), (5, 3), (19, 3), (22, 9)],
               *[_arc(x, 9, 2.5, 180, 0) for x in (4.5, 9.5, 14.5, 19.5)],
               [(4, 12), (4, 21), (20, 21), (20, 12)],
               [(9, 21), (9, 15), (15, 15), (15, 21)]],
    "publish": [[*_arc(6, 6, 3, 180, 270), *_arc(18, 6, 3, 270, 360),
                 *_arc(18, 18, 3, 0, 90), *_arc(6, 18, 3, 90, 180), (3, 6)],
                [(8, 12), (16, 12)], [(12, 8), (12, 16)]],
    "my": [_arc(12, 7, 4), [(4, 21), *_arc(9, 19, 5, 180, 270),
                             *_arc(15, 19, 5, 270, 360), (20, 21)]],
    "logout": [[(11, 3), *_arc(6, 6, 3, 270, 180), *_arc(6, 18, 3, 180, 90), (11, 21)],
               [(10, 12), (21, 12)], [(16, 7), (21, 12), (16, 17)]],
    "refresh": [_arc(12, 12, 8.5, 188, 339), [(20, 3.5), (20, 9), (14.5, 9)],
                _arc(12, 12, 8.5, 8, 159), [(4, 20.5), (4, 15), (9.5, 15)]],
    "back": [[(3.5, 12), (20.5, 12)], [(10.5, 5), (3.5, 12), (10.5, 19)]],
    "camera": [[(4, 7), (7, 7), (9, 4), (15, 4), (17, 7), *_arc(20, 9, 2, 270, 360),
                *_arc(20, 18, 2, 0, 90), *_arc(4, 18, 2, 90, 180), *_arc(4, 9, 2, 180, 270)],
               _arc(12, 13, 4)],
    "wallet": [[(3, 8), (4, 6), (17, 2.5), (17, 7)],
               [(21, 14), *_arc(19, 19, 2, 0, 90), *_arc(5, 19, 2, 90, 180),
                *_arc(5, 9, 2, 180, 270), *_arc(19, 9, 2, 270, 360), (21, 14)],
               [(21, 11), *_arc(16, 14, 3, 270, 90), (21, 17)]],
    "purchased": [[(5, 7.5), (19, 7.5), (20.5, 21), (3.5, 21), (5, 7.5)],
                  _arc(12, 7.5, 4.5, 180, 360), [(8.5, 14), (11, 16.5), (15.5, 12)]],
    "listed": [[(3, 3), (12, 3), (21.5, 12.5), (12.5, 21.5), (3, 12), (3, 3)],
               _arc(7.5, 7.5, 0.65)],
}


def icon(master, name, size, color):
    """按控件实际像素绘制透明图标。同一 Tk 窗口中的相同图标复用一张图。"""
    cache = vars(master._root()).setdefault("_shiw_icons", {})
    key = (name, size, str(color))
    if key in cache:
        return cache[key]
    r, g, b = (v // 257 for v in master.winfo_rgb(color))
    pixels = bytearray((b, g, r, 0)) * (size * size)
    scale = size / 24
    edge = 0.93 * scale + 0.5
    for path in _ICONS[name]:
        points = [(x * scale, y * scale) for x, y in path]
        for (x, y), (u, v) in zip(points, points[1:]):
            dx, dy = u - x, v - y
            # 以像素中心到线段的距离估算覆盖度，交界处取较大值，避免颜色叠加。
            for j in range(max(0, int(min(y, v) - edge)), min(size, math.ceil(max(y, v) + edge))):
                for i in range(max(0, int(min(x, u) - edge)), min(size, math.ceil(max(x, u) + edge))):
                    a, b = i + 0.5 - x, j + 0.5 - y
                    t = max(0, min(1, (a * dx + b * dy) / (dx * dx + dy * dy)))
                    coverage = edge - math.hypot(a - t * dx, b - t * dy)
                    index = (j * size + i) * 4 + 3
                    pixels[index] = max(pixels[index], min(255, round(255 * coverage)))
    cache[key] = tk.PhotoImage(master=master, data=_png(pixels, size, size), format="png")
    return cache[key]


def photo(master, path, width, height, *, cover=False, circle=False):
    """返回指定大小的 PhotoImage，图片不存在或无法读取时返回 None。"""
    if not path or width <= 0 or height <= 0:
        return None
    try:
        source = BASE / path
        stat = source.stat()
        # Tk 图像属于创建它的解释器。不同根窗口分别缓存，关闭后随窗口释放。
        root = master._root()
        if not hasattr(root, "_shiw_images"):
            root._shiw_images = OrderedDict()
        cache = root._shiw_images
        key = (source, stat.st_mtime_ns, stat.st_size, width, height, cover, circle)
        if key in cache:
            cache.move_to_end(key)
            return cache[key]

        pixels = _render(source, width, height, cover or circle)
        if circle:
            _circle(pixels, width, height)
        result = tk.PhotoImage(master=master, data=_png(pixels, width, height), format="png")
        cache[key] = result
        size = sum(k[3] * k[4] * 4 for k in cache)
        while len(cache) > 80 or size > 64 * 1024 * 1024:
            old, _ = cache.popitem(last=False)
            size -= old[3] * old[4] * 4
        return result
    except (ImageError, OSError, ValueError, tk.TclError):
        return None


def pick_image(parent):
    """校验并导入本地图片。返回相对路径，取消返回 None，失败抛出 ImageError。"""
    name = filedialog.askopenfilename(
        parent=parent, title="选择一张图片", filetypes=[("图片", "*.jpg *.jpeg *.png")]
    )
    if not name:
        return None
    source = Path(name)
    ext = source.suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png"):
        raise ImageError("请选择 JPG 或 PNG 图片。")
    relative = Path("data") / "images" / ("{" + str(uuid4()).upper() + "}" + ext)
    target = BASE / relative
    try:
        with source.open("rb") as file:
            data = file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ImageError("图片不能超过 20 MB。")
        target.parent.mkdir(parents=True, exist_ok=True)
        output = target.open("xb")
        try:
            with output:
                output.write(data)
            _render(target, 96, 96, False)
        except (OSError, ImageError):
            target.unlink(missing_ok=True)
            raise
    except OSError as exc:
        raise ImageError("图片读写失败，请确认文件可读且程序目录可写。") from exc
    return str(relative)
