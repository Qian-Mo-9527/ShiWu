"""管理端的嵌入式统计页。Tk 线程读库、画图，工作线程加载依赖并计算分组。"""
from concurrent.futures import ThreadPoolExecutor
import math
import tkinter as tk
from tkinter import font as tkfont, ttk

from clustering import PRODUCT, USER, analyze, limit_k, samples_for, transform
from images import photo
from store import StoreError, money
from ui import ACCENT, BG, INK, LINE, MUTED, WHITE, FONT, button, configure_window, font, label

COLORS = ("#168369", "#3970cc", "#dc7927", "#8953bb", "#c04473")
WORKER = ThreadPoolExecutor(max_workers=1)


def compute(samples, k):
    # 首次加载科学计算库较慢，切换标签时仍允许用户操作其他界面。
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
    return analyze(samples, k), Figure, FigureCanvasTkAgg


def ticks(values, log, integer=False):
    """以原始单位标注坐标轴。按数据范围选刻度，避免写死现有样本边界。"""
    low, high = min(values), max(values)
    if log:
        places = [0] if low == 0 else []
        for exponent in range(-2 if not integer else 0, 9):
            for factor in (1, 2, 5):
                v = factor * 10**exponent
                if max(.01, low * .85) <= v <= high * 1.15:
                    places.append(v)
        step = max(1, math.ceil(len(places)/7))
        return places[::step] or [low, high]
    if low == high:
        return [low]
    unit = 10 ** math.floor(math.log10((high-low)/5))
    step = next(f * unit for f in (1, 2, 5, 10) if f * unit >= (high-low)/5)
    step = max(1 if integer else .01, step)
    places = [i * step for i in range(math.ceil(low/step), math.floor(high/step)+1)]
    return places if len(places) > 1 else [low, high]


def number(value):
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def spaced_ticks(values, log, integer, extent):
    """数据跨度很大、低值密集时按绘图间距过滤刻度，保留全部散点。"""
    positions, labels = [], []
    previous_width = 0
    for v in ticks(values, log, integer):
        pos = transform(v, log)
        caption = number(v)
        # 整数刻度位于纵轴，按字高排布。横轴金额则需考虑数字和千位分隔符。
        width = round(30 if integer else 16 + 9.5 * len(caption))
        distance = (width + previous_width) / (2 * extent)
        if not positions or pos - positions[-1] >= distance:
            positions.append(pos)
            labels.append(caption)
            previous_width = width
    return positions, labels


class Dashboard(tk.Frame):
    def __init__(self, parent, store):
        super().__init__(parent, bg=WHITE)
        self.store = store
        self.result = None
        self.future = None
        self.poll_id = self.watch_id = None
        self.version = None
        self.chart = None
        self.last_data = None
        self.k_preference = 3
        self.hint_font = tkfont.Font(root=self, font=font(15))
        self.viewport()
        self.controls()
        self.refresh()
        self.watch_id = self.after(1600, self.watch)

    def viewport(self):
        # 小屏允许滚动整个统计面板，避免挤压图例和刻度。
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        canvas = tk.Canvas(self, bg=WHITE, highlightthickness=0, height=1, width=1)
        canvas.grid(row=0, column=0, sticky="nsew")
        vbar = ttk.Scrollbar(self, command=canvas.yview)
        hbar = ttk.Scrollbar(self, command=canvas.xview, orient="horizontal")
        canvas.configure(yscrollcommand=vbar.set, xscrollcommand=hbar.set)
        self.sheet = tk.Frame(canvas, bg=WHITE)
        window = canvas.create_window(0, 0, window=self.sheet, anchor="nw")

        def resize(e=None):
            width, height = canvas.winfo_width(), canvas.winfo_height()
            count = len(self.result.centers) if self.result else 0
            w, h = max(666, width), max(max(352, 177 + count * 51), height)
            compact = h < 475 or w < 850
            self.sheet.configure(padx=12 if compact else 20, pady=8 if compact else 16)
            self.groups.configure(width=max(235, min(330, round(.25 * w))))
            canvas.itemconfigure(window, width=w, height=h)
            canvas.configure(scrollregion=(0, 0, w, h))
            if h > height:
                vbar.grid(row=0, column=1, sticky="ns")
            else:
                vbar.grid_remove()
            if w > width:
                hbar.grid(row=1, column=0, sticky="ew")
            else:
                hbar.grid_remove()

        self.resize = resize
        canvas.bind("<Configure>", resize)

    def controls(self):
        top = tk.Frame(self.sheet, bg=WHITE)
        top.pack(fill="x", pady=(0, 5))
        label(top, "K-Means 聚类分析", 23, bold=True).pack(side="left")
        style = ttk.Style(self)
        style.configure("Stats.TCombobox", bordercolor=LINE, arrowcolor=ACCENT,
                        arrowsize=15, padding=5, background=WHITE)
        style.map("Stats.TCombobox", fieldbackground=[("readonly", WHITE)],
                  selectbackground=[("readonly", WHITE)], selectforeground=[("readonly", INK)])
        self.mode = ttk.Combobox(top, state="readonly", width=9, font=font(16), style="Stats.TCombobox",
                                 values=[PRODUCT, USER])
        self.mode.current(0)
        self.mode.pack(side="left", padx=(20, 0), ipady=2)
        self.mode.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        button(top, "刷新数据", lambda: self.refresh(force=True), "primary",
               icon_name="refresh", pady=7).pack(side="right")
        self.k_box = ttk.Combobox(top, state="readonly", width=3, font=font(16),
                                  style="Stats.TCombobox")
        self.k_box.pack(side="right", padx=(8, 18), ipady=2)
        self.k_box.bind("<<ComboboxSelected>>", self.change_k)
        label(top, "分组数 K", 15, MUTED).pack(side="right")
        self.summary = label(self.sheet, "", 15, MUTED)
        self.summary.pack(fill="x", pady=(0, 9))
        tk.Frame(self.sheet, bg=LINE, height=1).pack(fill="x")
        hint_bar = tk.Frame(self.sheet, bg="#edf7f3")
        hint_bar.pack(side="bottom", fill="x", pady=(8, 0))
        self.stripe = tk.Frame(hint_bar, bg=ACCENT, width=4)
        self.stripe.pack(side="left", fill="y")
        self.hint = label(hint_bar, "", 15, ACCENT, padx=12, pady=8)
        self.hint.pack(fill="x")
        main = tk.Frame(self.sheet, bg=WHITE)
        main.pack(fill="both", expand=True, pady=(10, 0))
        self.groups = tk.Frame(main, bg=WHITE, width=255)
        self.groups.pack(side="right", fill="y")
        self.groups.pack_propagate(False)
        tk.Frame(main, bg=LINE, width=1).pack(side="right", fill="y", padx=(10, 15))
        self.plot = tk.Frame(main, bg=WHITE)
        self.plot.pack(fill="both", expand=True)
        self.message = label(self.plot, "", 16, MUTED, anchor="center",
                             justify="center", wraplength=340)

    def change_k(self, event):
        self.k_preference = int(self.k_box.get())
        self.refresh()

    def watch(self):
        try:
            if self.version != self.store.data_version():
                self.refresh()
        except StoreError as exc:
            self.hint.configure(text=str(exc))
        self.watch_id = self.after(1600, self.watch)

    def stop_pending(self):
        if self.poll_id:
            self.after_cancel(self.poll_id)
            self.poll_id = None
        if self.future:
            self.future.cancel()
            self.future = None

    def destroy(self):
        self.stop_pending()
        if self.watch_id:
            self.after_cancel(self.watch_id)
        if self.chart:
            self.chart.figure.clear()
        super().destroy()

    def refresh(self, force=False):
        self.version = self.store.data_version()
        mode = self.mode.get()
        samples = samples_for(self.store, mode)
        limit = limit_k(samples)
        k = min(self.k_preference, limit)
        snapshot = mode, k, samples
        if self.last_data == snapshot and not force:
            return
        self.stop_pending()
        self.last_data = snapshot
        self.result = None
        self.stripe.configure(bg=ACCENT)
        self.k_box.configure(values=tuple(range(2, limit+1)),
                             state="readonly" if limit >= 2 else "disabled")
        self.k_box.set(str(k) if k else "—")
        if self.chart:
            self.chart.get_tk_widget().pack_forget()
        for child in self.groups.winfo_children():
            child.destroy()
        if self.winfo_ismapped() and not samples:
            self.resize()
        self.message.pack(fill="both", expand=True)
        if mode == PRODUCT:
            self.summary.configure(text=f"全部商品  {len(samples)} 件    ·    商品标价与介绍字数    ·    含已售出和下架商品")
        else:
            self.summary.configure(text=f"全部用户  {len(samples)} 人    ·    钱包余额与发布商品数    ·    含未发布商品的用户")
        if not samples:
            self.message.configure(text="暂无商品，请先上架商品。" if mode == PRODUCT
                                   else "暂无用户，请先添加用户。")
            self.hint.configure(text="数据有变化时，统计页会自动更新。")
            return
        self.message.configure(text="正在计算分组并绘制散点图…")
        self.hint.configure(text="正在分析当前数据库中的记录…")
        self.future = WORKER.submit(compute, samples, k)
        self.poll_id = self.after(50, self.receive)

    def receive(self):
        self.poll_id = None
        if not self.future.done():
            self.poll_id = self.after(50, self.receive)
            return
        try:
            self.result, figure, canvas = self.future.result()
            if self.chart is None:
                fig = figure(figsize=(5, 3), dpi=100, facecolor=WHITE)
                self.chart = canvas(fig, master=self.plot)
                # TkAgg 在 Windows 显示画布时会再乘一次系统 DPI，此处保留固定的图表坐标和字号。
                self.chart.get_tk_widget().unbind("<Map>")
                self.chart.mpl_connect("resize_event", self.layout_axes)
                self.chart.mpl_connect("motion_notify_event", self.hover)
                self.chart.mpl_connect("figure_leave_event", lambda e: self.reset_hint())
                self.chart.mpl_connect("button_press_event", self.inspect)
            self.message.pack_forget()
            self.resize()
            self.chart.get_tk_widget().pack(fill="both", expand=True)
            self.draw()
        except Exception as exc:
            self.result = None
            self.last_data = None
            if self.chart:
                self.chart.get_tk_widget().pack_forget()
            self.message.configure(text=f"统计图加载失败\n{exc}")
            self.message.pack(fill="both", expand=True)
            self.hint.configure(text="请检查统计依赖是否已安装，随后点击“刷新数据”。")
        finally:
            self.future = None


    def draw(self):
        result = self.result
        product = self.mode.get() == PRODUCT
        fig = self.chart.figure
        fig.clear()
        ax = self.axes = fig.add_axes((.1, .16, .85, .8))
        ax.set_facecolor("#f8fbfa")
        ax.set_axisbelow(True)
        ax.grid(color="#e0e9e7", linewidth=.8)
        ax.spines[["top", "right"]].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color("#cadaD7")
        ax.tick_params(length=0, pad=5, labelsize=10.5, colors=MUTED)
        self.values = [s.x for s in result.samples], [s.y for s in result.samples]
        coords = [[transform(v, log) for v in values]
                  for values, log in zip(self.values, result.log_axes)]
        self.coords = list(zip(*coords))
        colors = [COLORS[group] for group in result.labels]
        ax.scatter(*coords, c=colors, s=110, alpha=.9, edgecolors=WHITE, linewidth=1.2)
        for x, y in result.centers:
            ax.scatter([x], [y], marker="D", s=138, facecolors="none", zorder=4,
                       edgecolors=INK, linewidths=1.6)
        self.layout_axes()
        self.chart.draw()
        self.legend(product)
        self.reset_hint()

    def layout_axes(self, event=None):
        """按画布实际像素重排轴标题与刻度。缩放窗口不重新聚类。"""
        if self.result is None:
            return
        width, height = self.chart.figure.bbox.size
        y_chars = max(len(number(v)) for v in ticks(self.values[1], self.result.log_axes[1], True))
        left, bottom = round(42 + y_chars * 9.5), 58
        plot_w, plot_h = width - left - 15, height - bottom - 16
        if min(plot_w, plot_h) < 90:
            return
        ax = self.axes
        ax.set_position((left / width, bottom / height, plot_w / width, plot_h / height))
        titles = (("商品标价（元）", "介绍字数（字）") if self.mode.get() == PRODUCT else
                  ("钱包余额（元）", "发布商品数（件）"))
        for i, values in enumerate(self.values):
            log = self.result.log_axes[i]
            lo, hi = transform(min(values), log), transform(max(values), log)
            # 为最长金额预留至少半个标签的水平距离，避免边缘数字被裁切。
            extent = plot_h if i else plot_w
            edge = 16 if i else round(5 + 4.8 * max(len(number(v)) for v in ticks(values, log)))
            fraction = min(.32, max(.08, edge / extent))
            margin = (hi - lo) * fraction / (1 - 2 * fraction) if hi > lo else .5
            scale = extent / (hi - lo + 2 * margin)
            locs, names = spaced_ticks(values, log, bool(i), scale)
            axis = ax.yaxis if i else ax.xaxis
            axis.set_ticks(locs, labels=names, family=FONT)
            (ax.set_ylim if i else ax.set_xlim)(lo - margin, hi + margin)
            title = titles[i]
            if i and plot_h < 218:
                title = "介绍（字）" if self.mode.get() == PRODUCT else "发布（件）"
            (ax.set_ylabel if i else ax.set_xlabel)(
                title + (" · 对数" if log else ""), family=FONT, size=11.5,
                color=INK, labelpad=6)

    def legend(self, product):
        result = self.result
        heading = tk.Frame(self.groups, bg=WHITE)
        heading.pack(fill="x", pady=(0, 5))
        label(heading, "分组概览", 18, bold=True).pack(side="left")
        label(heading, "● 样本   ◇ 聚类中心", 14, MUTED).pack(side="right")
        total = len(result.samples)
        few = len(result.centers) <= 2
        for group, color in enumerate(COLORS[:len(result.centers)]):
            members = [s for s, g in zip(result.samples, result.labels) if g == group]
            count = len(members)
            mean = sum(s.x for s in members) / count
            mean_y = sum(s.y for s in members) / count
            block = tk.Frame(self.groups, bg=WHITE)
            block.pack(fill="x", expand=not few, pady=12 if few else 0)
            row = tk.Frame(block, bg=WHITE)
            row.pack(fill="x")
            label(row, f"●  第 {group+1} 组", 16, color, True).pack(side="left")
            label(row, f"{count/total:.0%}", 14, MUTED).pack(side="right", padx=(10, 0))
            label(row, f"{count:,} {'件' if product else '人'}", 16, bold=True).pack(side="right")
            track = tk.Frame(block, bg="#eaf0ee", height=4)
            track.pack(fill="x", pady=2)
            tk.Frame(track, bg=color).place(relwidth=count / total, relheight=1)
            stats = tk.Frame(block, bg=WHITE)
            stats.pack(fill="x")
            caption = "均价" if product else "人均余额"
            label(stats, f"{caption} ¥{mean:,.2f}", 14, MUTED).pack(side="left")
            label(stats, f"{mean_y:,.1f} {'字' if product else '件'}", 14, MUTED).pack(side="right")

    def reset_hint(self):
        if not self.result:
            return
        text = "鼠标悬停查看数值，单击圆点查看详情。色条表示各组占比，条下显示组内平均值。"
        if len(self.result.centers) == 1:
            text = "当前记录的坐标相同，显示为 1 组。单击圆点可逐条查看详情。"
        self.stripe.configure(bg=ACCENT)
        self.hint.configure(text=text)
        self.chart.get_tk_widget().configure(cursor="")

    def nearest(self, event):
        if self.result is None or event.inaxes is not self.axes:
            return []
        # 在屏幕像素坐标中寻找附近的点，重叠点可在弹窗中逐条查看。
        positions = self.axes.transData.transform(self.coords)
        hits = []
        for i, (x, y) in enumerate(positions):
            dist = (event.x-x)**2 + (event.y-y)**2
            if dist <= 12**2:
                hits.append((dist, i))
        return [i for _, i in sorted(hits)]

    def hover(self, event):
        indices = self.nearest(event)
        if not indices:
            self.reset_hint()
            return
        i = indices[0]
        s = self.result.samples[i]
        name = " ".join(s.name.split())
        product = self.mode.get() == PRODUCT
        group = self.result.labels[i]
        prefix = f"第 {group+1} 组    ·    "
        suffix = f"    ·    {'标价' if product else '余额'} ¥{s.x:,.2f}    ·    "
        suffix += f"介绍 {s.y:,} 字" if product else f"发布 {s.y:,} 件"
        if len(indices) > 1:
            suffix += f"    ·    附近有 {len(indices)} 条记录"
        available = self.hint.winfo_width() - 26 - self.hint_font.measure(prefix + suffix)
        if self.hint_font.measure(name) > available:
            name = name[:max(1, available // 16 - 1)] + "…"
        self.stripe.configure(bg=COLORS[group])
        self.hint.configure(text=prefix + name + suffix)
        self.chart.get_tk_widget().configure(cursor="hand2")

    def inspect(self, event):
        indices = self.nearest(event)
        if not indices or event.button != 1:
            return
        result = self.result
        product = self.mode.get() == PRODUCT
        dialog = tk.Toplevel(self)
        dialog.withdraw()
        dialog.title("商品详情" if product else "用户详情")
        dialog.transient(self.winfo_toplevel())
        dialog.configure(bg=WHITE, padx=24, pady=20)
        width = 564
        heading = tk.Frame(dialog, bg=WHITE)
        heading.pack(fill="x")
        group = label(heading, "", 16, ACCENT, True)
        group.pack(side="left")
        identifier = label(heading, "", 15, MUTED)
        identifier.pack(side="left", padx=16)
        counter = label(heading, "", 15, MUTED)
        counter.pack(side="right")
        tk.Frame(dialog, bg=LINE, height=1).pack(fill="x", pady=14)
        actions = tk.Frame(dialog, bg=WHITE)
        actions.pack(side="bottom", fill="x", pady=(18, 0))
        info = tk.Frame(dialog, bg=WHITE)
        info.pack(fill="x")
        side = 128
        preview = tk.Frame(info, bg=BG, width=side, height=side)
        preview.pack(side="left", padx=(0, 20), anchor="n")
        preview.pack_propagate(False)
        image = label(preview, "", 15, MUTED, anchor="center")
        image.pack(fill="both", expand=True)
        wrap = width - 72 - side
        name = label(info, "", 20, bold=True, wraplength=wrap)
        name.pack(fill="x")
        amount = label(info, "", 19, ACCENT, True)
        amount.pack(fill="x", pady=5)
        details = label(info, "", 15, MUTED, wraplength=wrap)
        details.pack(fill="x")
        if product:
            caption = label(dialog, "", 16, bold=True)
            caption.pack(fill="x", pady=(16, 6))
            body = tk.Frame(dialog, bg=BG)
            body.pack(fill="both", expand=True)
            more = tk.Text(body, font=font(15), fg=INK, bg=BG, width=1, height=5,
                           relief="flat", wrap="char", padx=12, pady=10, bd=0)
            scroll = ttk.Scrollbar(body, command=more.yview)
            more.configure(yscrollcommand=scroll.set)
            scroll.pack(side="right", fill="y")
            more.pack(fill="both", expand=True)
        position = 0

        def display(n):
            nonlocal position
            position = n % len(indices)
            i = indices[position]
            s = result.samples[i]
            row = s.row
            group.configure(text=f"●  第 {result.labels[i]+1} 组", fg=COLORS[result.labels[i]])
            identifier.configure(text=f"ID {row['id']}")
            counter.configure(text=f"第 {position+1} 条，共 {len(indices)} 条")
            img = photo(image, row["image" if product else "avatar"], side, side, circle=not product)
            image.configure(image=img or "", text="" if img else "暂无图片")
            image.picture = img
            name.configure(text=s.name)
            if product:
                state = ("已售出" if row["sold"] else
                         ("在售", "卖家下架", "管理员下架")[row["withdrawn"]])
                amount.configure(text=f"¥ {money(row['price'])}")
                details.configure(text=f"商品状态   {state}\n卖家   {row['seller_name']}")
                caption.configure(text=f"商品介绍   ·   {s.y:,} 字")
                more.configure(state="normal")
                more.delete("1.0", "end")
                more.insert("1.0", row["description"])
                more.configure(state="disabled")
                more.yview_moveto(0)
            else:
                amount.configure(text=f"余额  ¥ {money(row['balance'])}")
                details.configure(text=f"账号   {row['account']}\n已发布   {s.y:,} 件商品")

        if len(indices) > 1:
            button(actions, "上一条", lambda: display(position-1)).pack(side="left")
            button(actions, "下一条", lambda: display(position+1)).pack(side="left", padx=10)
            dialog.bind("<Left>", lambda e: display(position-1))
            dialog.bind("<Right>", lambda e: display(position+1))
        button(actions, "关闭", dialog.destroy, "primary").pack(side="right")
        dialog.bind("<Escape>", lambda e: dialog.destroy())
        display(0)
        configure_window(dialog, width, 512 if product else 328, parent=self)
        dialog.deiconify()
        dialog.grab_set()

