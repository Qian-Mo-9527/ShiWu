"""两个程序共用的固定像素布局、字体和控件。"""
import ctypes
from ctypes import wintypes
import re
import sys
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import messagebox, ttk

from images import ImageError
from store import Store, StoreError

BASE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
BG = "#f3f6f6"
WHITE = "#ffffff"
INK = "#192e31"
MUTED = "#607275"
LINE = "#d9e3e2"
ACCENT = "#146d56"
MINT = "#e1f2ea"
RED = "#cc4934"
FONT = "Microsoft YaHei UI"
WINDOW_WIDTH, WINDOW_HEIGHT = 1120, 640


def enable_native_pixels():
    """让 Windows 直接按像素显示本程序，不更改系统的缩放设置。"""
    if sys.platform == "win32":
        user32 = ctypes.windll.user32
        aware = getattr(user32, "SetProcessDpiAwarenessContext", None)
        if not aware or not aware(ctypes.c_void_p(-4)):  # Per Monitor V2
            user32.SetProcessDPIAware()


def configure_window(window, width=WINDOW_WIDTH, height=WINDOW_HEIGHT, *, parent=None):
    """主窗口和各对话框均固定内容区尺寸。只按工作区计算起始位置。"""
    if parent is None:
        window.tk.call("tk", "scaling", 96 / 72)
        window.option_add("*Font", font(16))
        window.option_add("*TCombobox*Listbox.font", font(15))
    area = wintypes.RECT(0, 0, window.winfo_screenwidth(), window.winfo_screenheight())
    if sys.platform == "win32":
        ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0)
    if parent is None:
        x = (area.left + area.right - width) // 2
        y = (area.top + area.bottom - height) // 2
    else:
        x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
    x = max(area.left, min(x, area.right - width - 12))
    y = max(area.top, min(y, area.bottom - height - 48))
    window.geometry(f"{width}x{height}+{x}+{y}")
    window.minsize(width, height)
    window.maxsize(width, height)
    window.resizable(False, False)


def font(size, bold=False):
    return (FONT, -size, "bold" if bold else "normal")


def configure_controls(root):
    """同一套纵向滚动条用于列表、表格和多行输入框。"""
    style = ttk.Style(root)
    style.theme_use("clam")
    style.layout("Vertical.TScrollbar", [
        ("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
            ("Vertical.Scrollbar.thumb", {"sticky": "nswe"})]})])
    style.configure("Vertical.TScrollbar", width=12, troughcolor=BG,
                    bordercolor=BG, background="#c9d7d4", lightcolor="#c9d7d4",
                    darkcolor="#c9d7d4", borderwidth=0)
    style.map("Vertical.TScrollbar", background=[("disabled", BG),
              ("pressed", "#8caea6"), ("active", "#a8c4bd")])
    return style


def label(parent, text, size=16, color=INK, bold=False, **kwargs):
    options = dict(bg=parent["bg"], fg=color, font=font(size, bold),
                   anchor="w", justify="left", bd=0, padx=0, pady=0)
    return tk.Label(parent, text=text, **(options | kwargs))


def button(parent, text, command, kind="secondary", *, icon_name=None, icon_size=19, **kwargs):
    bg, fg, hover = {
        "primary": (ACCENT, WHITE, "#175f4b"),
        "secondary": ("#e9efee", INK, "#dce7e5"),
        "danger": ("#fcebe9", "#b6362c", "#fadbd8"),
        "ghost": (parent["bg"], ACCENT, "#eff6f2"),
        "selected": (MINT, ACCENT, "#d6e9df"),
    }[kind]
    options = dict(bg=bg, fg=fg, activebackground=hover, activeforeground=fg,
                   disabledforeground=MUTED, font=font(15, kind == "primary"),
                   relief="flat", overrelief="flat", bd=0, padx=11 if icon_name else 16, pady=8,
                   highlightthickness=0, cursor="hand2", takefocus=True)
    widget = tk.Button(parent, text=text, command=command, **(options | kwargs))
    if icon_name:
        from images import icon
        # compound 直接使用按钮的 padx 作为图文间隔。
        widget.icon = icon(widget, icon_name, icon_size, widget["fg"])
        widget.configure(image=widget.icon, compound="left")
    base = widget["bg"]
    widget.bind("<Enter>", lambda e: widget.configure(bg=hover)
                if str(widget["state"]) == "normal" else None)
    widget.bind("<Leave>", lambda e: widget.configure(bg=base))
    widget.bind("<Return>", lambda e: (widget.invoke(), "break")[1])
    return widget


class _AmountEntry(tk.Entry):
    """回车或点提交不一定使输入框失焦，两种情况下都按同样的规则读取金额。"""

    def get(self):
        text = super().get()
        if text.startswith(".") and len(text) > 1:
            return "0" + text
        return text.removesuffix(".")

    def normalize(self, event):
        text = self.get()
        if text != super().get():
            self.delete(0, "end")
            self.insert(0, text)


def entry(parent, value="", *, password=False, amount=False, **kwargs):
    options = dict(font=font(16), bg=WHITE, fg=INK, insertbackground=INK,
                   show="*" if password else "", relief="flat", bd=8,
                   highlightthickness=1, highlightbackground=LINE,
                   highlightcolor=ACCENT, selectbackground=ACCENT)
    field_type = _AmountEntry if amount else tk.Entry
    field = field_type(parent, **(options | kwargs))
    if amount:
        # 允许暂时输入小数点，最终的金额范围由数据层校验。
        def valid(proposed):
            return (len(proposed) <= 16 and
                    re.fullmatch(r"[0-9]*(?:\.[0-9]{0,2})?", proposed) is not None)

        field.configure(validate="key", validatecommand=(field.register(valid), "%P"))
        field.bind("<FocusOut>", field.normalize)
    field.insert(0, value)
    return field


def run(app_class, title, icon):
    enable_native_pixels()
    root = tk.Tk()
    root.withdraw()
    root.title(title)
    root.configure(bg=BG)
    configure_window(root)
    if (BASE / "assets" / icon).exists():
        try:
            root.iconbitmap(default=str(BASE / "assets" / icon))
        except tk.TclError:
            pass

    def report(exc, error, tb):
        if not isinstance(error, (StoreError, ImageError)):
            traceback.print_exception(exc, error, tb)
        messagebox.showwarning("操作提示", str(error), parent=root.grab_current() or root)

    root.report_callback_exception = report
    db = None
    try:
        db = Store()
        app_class(root, db)
        root.deiconify()
        root.mainloop()
    except (StoreError, ImageError, OSError) as exc:
        messagebox.showerror("启动失败", str(exc), parent=root)
        root.destroy()
    finally:
        if db is not None:
            db.close()
