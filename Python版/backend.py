"""拾物本地数据管理。用户端与管理端共用 store.py 的业务规则。"""
if __name__ == "__main__":
    from multiprocessing import freeze_support
    freeze_support()

from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from images import ImageError, icon, photo, pick_image
from store import StoreError, money, parse_money
from ui import (ACCENT as GREEN, BG, INK, LINE, MINT, MUTED, RED, WHITE,
                button, configure_controls, entry, font, label, configure_window, run)
from user_excel import excel_task

EXCEL_WORKER = ThreadPoolExecutor(max_workers=1)
EXCEL_LABEL = "Excel 操作  ▾"

# 每个选项同时对应数据库中的 sold 和 withdrawn 两个字段。
STATES = {
    "未售出": (0, 0),
    "已售出": (1, 0),
    "商品已下架": (0, 1),
    "商品已被管理员下架": (0, 2),
}


def product_state(product):
    if product.get("sold"):
        return "已售出"
    return {0: "未售出", 1: "商品已下架", 2: "商品已被管理员下架"}[product.get("withdrawn", 0)]


class AdminApp:
    def __init__(self, root, store):
        self.root, self.store = root, store
        self.products = False
        self.editor = None
        self.dashboard = None
        self._away = False
        self.refreshing = False
        root.configure(bg=BG)

        header = tk.Frame(root, bg=WHITE, padx=32, pady=16)
        header.pack(fill="x")
        mark = tk.Canvas(header, width=44, height=44, bg=WHITE, highlightthickness=0)
        mark.pack(side="left", padx=(0, 12))
        mark.create_polygon((0, 0, 22, 0, 44, 0, 44, 22,
                                             44, 44, 22, 44, 0, 44, 0, 22),
                            fill=GREEN, outline="", smooth=True)
        mark.icon = icon(mark, "market", 26, WHITE)
        mark.create_image(22, 22, image=mark.icon)
        label(header, "拾物", 26, GREEN, True).pack(side="left")
        tk.Frame(header, bg=LINE, width=1, height=26).pack(side="left", padx=16)
        label(header, "本地数据管理", 26, INK, True).pack(side="left")
        tk.Frame(root, height=1, bg=LINE).pack(fill="x")

        self.body = tk.Frame(root, bg=BG, padx=26, pady=16)
        self.body.pack(fill="both", expand=True)
        tabs = tk.Frame(self.body, bg=BG)
        tabs.pack(fill="x", padx=(8, 0))
        self.user_tab = self._tab(tabs, "用户管理", lambda: self.set_tab(False))
        self.product_tab = self._tab(tabs, "商品管理", lambda: self.set_tab(True))
        self.stats_tab = self._tab(tabs, "数据统计", self.show_stats)

        self.card = card = tk.Frame(self.body, bg=WHITE, padx=16, pady=14,
                                    highlightbackground=LINE, highlightthickness=1)
        actions = tk.Frame(card, bg=WHITE)
        actions.pack(fill="x", pady=(0, 14))
        self.add_button = button(actions, "新增用户", lambda: self.edit(True), "primary")
        self.edit_button = button(actions, "编辑用户", self.edit)
        self.delete_button = button(actions, "删除用户", self.delete, "danger")
        for action in (self.add_button, self.edit_button, self.delete_button):
            action.pack(side="left", padx=(0, 10))
        self.excel_job = None
        self.excel_button = tk.Menubutton(
            actions, text=EXCEL_LABEL, direction="below", takefocus=True,
            bg="#e9efee", fg=INK, activebackground="#dce7e5", activeforeground=GREEN,
            disabledforeground=MUTED, font=font(15), cursor="hand2", padx=19, pady=0,
            bd=0, relief="flat", highlightthickness=0)
        self.excel_menu = tk.Menu(self.excel_button, tearoff=False, font=font(15))
        for name in ("导出数据", "下载模板", "导入数据"):
            self.excel_menu.add_command(label=name, command=lambda op=name: self.excel(op))
        self.excel_button.configure(menu=self.excel_menu)
        button(actions, "刷新数据", self.refresh, icon_name="refresh").pack(side="right")

        footer = tk.Frame(card, bg=WHITE)
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        self.count = label(footer, "", 14, GREEN, True)
        self.count.pack(side="left")
        label(footer, "双击记录可编辑    ·    F5 刷新", 14, MUTED).pack(side="right")
        self._table(card)
        self.set_tab(False)
        root.bind("<FocusOut>", self._deactivated, add="+")
        root.bind("<FocusIn>", self._activated, add="+")
        root.bind("<F5>", lambda event: self.refresh())

    @staticmethod
    def _tab(parent, text, command):
        frame = tk.Frame(parent, bg=BG, width=132, height=46)
        frame.pack(side="left", padx=(0, 12))
        tab = button(frame, text, command, font=font(16), pady=5)
        tab.unbind("<Enter>")
        tab.unbind("<Leave>")
        # 在按钮下方留出 3 像素，用父框底色标识当前页签。
        tab.place(relwidth=1, relheight=1, height=-3)
        return tab

    def _highlight(self, current):
        for tab in (self.user_tab, self.product_tab, self.stats_tab):
            selected = tab is current
            tab.master.configure(bg=GREEN if selected else BG)
            tab.configure(bg=MINT if selected else "#e9efee", fg=GREEN if selected else INK,
                          font=font(16, selected),
                          activebackground="#d6e9df", activeforeground=GREEN)

    def _table(self, parent):
        style = configure_controls(parent)
        style.configure("Data.Treeview", font=font(16), rowheight=44,
                        background=WHITE, fieldbackground=WHITE, foreground=INK,
                        bordercolor=LINE, borderwidth=0)
        style.configure("Data.Treeview.Heading", font=font(15, True),
                        padding=(4, 10), foreground="#324c47", background="#eaf3ef",
                        borderwidth=0, relief="flat")
        style.map("Data.Treeview.Heading", background=[("active", "#eaf3ef")])
        # 首列仅展示缩略图或占位字，去掉树形控件默认的展开箭头和缩进。
        style.configure("Data.Treeview.Item", padding=(10, 0))
        style.layout("Data.Treeview.Item", [
            ("Treeitem.padding", {"sticky": "nswe", "children": [
                ("Treeitem.image", {"sticky": ""}), ("Treeitem.text", {"sticky": ""})]})])
        style.configure("Edit.TCombobox", arrowsize=16, padding=6,
                        bordercolor=LINE, foreground=INK)
        style.map("Edit.TCombobox", fieldbackground=[("readonly", WHITE)],
                  selectbackground=[("readonly", MINT)], selectforeground=[("readonly", INK)])
        style.map("Data.Treeview", background=[("selected", "#d8eee5")],
                  foreground=[("selected", "#114b3b")])
        table = tk.Frame(parent, bg=WHITE)
        table.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(table, style="Data.Treeview", show="tree headings",
                                 selectmode="browse", height=4)
        self._rows = []
        self._photos = {}
        self._photo_job = None
        self.scroll = ttk.Scrollbar(table, command=self.tree.yview)
        self.tree.configure(yscrollcommand=self._scrolled)
        self.scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.tag_configure("alternate", background="#f7faf9")
        self.tree.tag_configure("withdrawn", foreground=RED)
        self.tree.tag_configure("sold", foreground=GREEN)
        self.tree.bind("<<TreeviewSelect>>", self._selection)
        self.tree.bind("<Double-1>", self._double_click)
        self.tree.bind("<Return>", lambda event: self.edit())

    def _scrolled(self, first, last):
        self.scroll.set(first, last)
        self._schedule_photos()

    def _schedule_photos(self):
        if self._photo_job is None:
            self._photo_job = self.tree.after_idle(self._load_photo)

    def _load_photo(self):
        """每次只解码一张可见图片，滚动后按当前视口继续，避免阻塞表格。"""
        self._photo_job = None
        if not self.tree.winfo_ismapped() or self.dashboard or not self._rows:
            return
        first, last = (round(f * len(self._rows)) for f in self.tree.yview())
        # yview 只统计完整行，窗口底部还可能露出下一行的一部分。
        if (last < len(self._rows) and
                self.tree.identify_row(self.tree.winfo_height() - 3) == str(self._rows[last]["id"])):
            last += 1
        visible = {str(r["id"]): r for r in self._rows[first:last]}
        for ident in self._photos.keys() - visible.keys():
            self.tree.item(ident, image="")
            del self._photos[ident]
        for ident, row in visible.items():
            if ident in self._photos:
                continue
            path = row["image"] if self.products else row["avatar"]
            icon = photo(self.tree, path, 36, 36, cover=True, circle=not self.products)
            self._photos[ident] = icon
            if icon:
                self.tree.item(ident, image=icon, text="")
                self._photo_job = self.tree.after(1, self._load_photo)
                break

    def _deactivated(self, event):
        if event.widget is self.root:
            self._away = not self.editor and not self.refreshing

    def _activated(self, event):
        # 同一个窗口内移动焦点也会触发 FocusIn，只有从别的窗口返回才刷新。
        away, self._away = self._away, False
        if away and event.widget is self.root and not self.editor:
            self.refresh()

    def _selection(self, event=None):
        state = "normal" if self.tree.selection() else "disabled"
        self.edit_button.configure(state=state)
        self.delete_button.configure(state=state)

    def _double_click(self, event):
        item = self.tree.identify_row(event.y)
        if item and self.tree.identify_region(event.x, event.y) in ("cell", "tree"):
            self.tree.selection_set(item)
            self.edit()

    def show_stats(self):
        if self.dashboard is not None:
            return
        try:
            from analytics import Dashboard
            panel = Dashboard(self.body, self.store)
        except ImportError as exc:
            messagebox.showwarning("无法打开数据统计", f"请检查统计模块及其依赖。\n{exc}",
                                   parent=self.root)
            return
        self.card.pack_forget()
        self.dashboard = panel
        panel.pack(fill="both", expand=True, pady=(14, 0))
        self._highlight(self.stats_tab)

    def set_tab(self, products):
        if self.dashboard is not None:
            self.dashboard.destroy()
            self.dashboard = None
        self.card.pack(fill="both", expand=True, pady=(14, 0))
        self.products = products
        self._highlight(self.product_tab if products else self.user_tab)
        item = "商品" if products else "用户"
        self.add_button.configure(text="新增" + item)
        self.edit_button.configure(text="编辑" + item)
        self.delete_button.configure(text="下架商品" if products else "删除用户")
        if products:
            self.excel_button.pack_forget()
        else:
            self.excel_button.pack(side="left", after=self.delete_button, fill="y", padx=(2, 0))
        columns = ([("ID", 52), ("商品名称", 335), ("卖家", 164),
                    ("价格（元）", 126), ("状态", 180)] if products else
                   [("ID", 52), ("登录账号", 255), ("昵称", 275), ("钱包余额（元）", 200)])
        self.tree.delete(*self.tree.get_children())
        self._rows = []
        self._photos.clear()
        self.tree.configure(columns=[name for name, width in columns])
        self.tree.column("#0", width=56, minwidth=56, stretch=False, anchor="center")
        self.tree.heading("#0", text="图片" if products else "头像")
        minimum = {"ID": 52, "状态": 154, "价格（元）": 104, "钱包余额（元）": 134, "卖家": 68}
        # 在表格首次显示和切换页签时使用一致的列宽。
        for name, width in columns:
            anchor = "center" if name in ("ID", "状态") or "元" in name else "w"
            smallest = minimum.get(name, 82)
            self.tree.column(name, width=width, minwidth=smallest,
                             anchor=anchor, stretch=name != "ID")
            self.tree.heading(name, text=name, anchor=anchor)
        self.refresh()

    def excel(self, action):
        if self.excel_job is not None or self.products or self.dashboard:
            return
        options = dict(parent=self.root, title=action, defaultextension=".xlsx",
                       filetypes=[("Excel 工作簿", "*.xlsx")])
        if action == "导入数据":
            path = filedialog.askopenfilename(**options)
        else:
            filename = "用户导入模板.xlsx" if action == "下载模板" else "用户数据.xlsx"
            path = filedialog.asksaveasfilename(initialfile=filename, **options)
        if not path:
            return
        self.excel_button.configure(state="disabled", text=action + "中…")
        self.excel_job = EXCEL_WORKER.submit(excel_task, action, path, self.store.path)
        self.root.after(60, self._check_excel, action)

    def _check_excel(self, action):
        if not self.excel_job.done():
            self.root.after(60, self._check_excel, action)
            return
        job, self.excel_job = self.excel_job, None
        self.excel_button.configure(state="normal", text=EXCEL_LABEL)
        parent = self.editor or self.root
        try:
            result = job.result()
        except StoreError as exc:
            messagebox.showwarning(action + "失败", str(exc), parent=parent)
        except OSError:
            messagebox.showwarning(action + "失败", "无法访问文件，请关闭占用它的程序，"
                                   "并检查文件路径和读写权限。", parent=parent)
        except ImportError:
            messagebox.showwarning(action + "失败", "缺少 Excel 组件，请安装 requirements.txt "
                                   "中的依赖或使用完整的管理端程序。", parent=parent)
        else:
            if action == "导入数据":
                self.refresh()
            messagebox.showinfo(action + "完成", result, parent=parent)

    def refresh(self, select=None):
        if self.refreshing:
            return
        self._away = False
        self.refreshing = True
        try:
            if self.dashboard is not None:
                self.dashboard.refresh()
                return
            rows = self.store.products() if self.products else self.store.users()
            current = self.tree.selection()
            target = str(select) if select is not None else (current[0] if current else "")
            position = self.tree.yview()[0]
            self.tree.delete(*self.tree.get_children())
            self._photos.clear()
            self._rows = rows
            for i, row in enumerate(rows):
                tags = ["alternate"] if i % 2 else []
                if self.products:
                    values = (row["id"], row["name"], row["seller_name"],
                              money(row["price"]), product_state(row))
                    if row["sold"] or row["withdrawn"]:
                        tags.append("sold" if row["sold"] else "withdrawn")
                else:
                    values = (row["id"], row["account"], row["nickname"], money(row["balance"]))
                fallback = "—" if self.products else row["nickname"][:1]
                self.tree.insert("", "end", iid=str(row["id"]), text=fallback,
                                 values=values, tags=tags)
            self.tree.yview_moveto(position)
            if target and self.tree.exists(target):
                self.tree.selection_set(target)
                self.tree.focus(target)
                if select is not None:
                    self.tree.see(target)
            self._selection()
            self._schedule_photos()
            self.count.configure(text=f"共 {len(rows)} {'件商品' if self.products else '个用户'}")
        except StoreError as exc:
            messagebox.showwarning("刷新失败", str(exc), parent=self.root)
        finally:
            self.refreshing = False

    def edit(self, create=False):
        if self.editor:
            self.editor.lift()
            return
        selection = self.tree.selection()
        if not create and not selection:
            return
        original = None
        if not create:
            ident = int(selection[0])
            original = self.store.product(ident) if self.products else self.store.user(ident)
        users = self.store.users() if self.products else []
        if self.products and not users:
            messagebox.showinfo("尚无卖家", "请先新增一个用户，再为该用户添加商品。", parent=self.root)
            return
        self.editor = Editor(self, original, users)

    def delete(self):
        selection = self.tree.selection()
        if not selection:
            return
        ident = int(selection[0])
        if self.products:
            name = self.store.product(ident)["name"]
            title = "确认下架"
            text = (f"确定下架商品“{name}”？\n\n交易页将隐藏此商品，卖家仍能在"
                    "已上架列表中看到管理员下架的记录。已成交的商品不可下架。")
        else:
            account = self.store.user(ident)["account"]
            title = "确认删除"
            text = (f"确定删除用户“{account}”？\n\n账号、资料、钱包和上架商品会一并删除，"
                    "其他用户已有的购买记录会保留。\n\n删除后无法恢复。")
        if messagebox.askyesno(title, text, parent=self.root, default="no", icon="warning"):
            try:
                if self.products:
                    self.store.delete_product(ident)
                else:
                    self.store.delete_user(ident)
            finally:
                self.refresh()


class Editor(tk.Toplevel):
    """保留打开表单时的原始记录，保存时由数据层合并双方的改动。"""
    def __init__(self, app, original, users):
        super().__init__(app.root, bg=WHITE)
        self.withdraw()
        self.app = app
        self.original = original
        self.users = users
        self.product = app.products
        row = original or {}
        self.path = row.get("image" if self.product else "avatar", "")
        item = "商品" if self.product else "用户"
        title = ("编辑" if original else "新增") + item
        self.title(title)
        self.transient(app.root)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda event: self.close())
        self.bind("<Return>", self._enter)

        label(self, title, 24, INK, True).pack(anchor="w", padx=24, pady=(15, 10))
        tk.Frame(self, bg=LINE, height=1).pack(fill="x", padx=24)
        actions = tk.Frame(self, bg=WHITE)
        actions.pack(side="bottom", fill="x", padx=24, pady=14)
        label(actions, "带 * 的项目为必填项", 14, MUTED).pack(side="left")
        button(actions, "保存" + item, self.save, "primary").pack(side="right")
        button(actions, "取消", self.close).pack(side="right", padx=10)

        body = tk.Frame(self, bg=WHITE, padx=24, pady=4)
        body.pack(fill="both", expand=True)
        side = tk.Frame(body, bg=WHITE)
        side.pack(side="right", fill="y", padx=(24, 0), pady=(14, 0))
        self.preview = tk.Canvas(side, width=208, height=188, background=WHITE,
                                 highlightthickness=0)
        self.preview.pack(pady=(0, 12))
        button(side, "选择商品图片" if self.product else "选择头像", self.pick,
               icon_name="camera").pack(fill="x")
        label(side, "JPG / PNG · 最大 20 MB", 14, MUTED).pack(pady=10)
        if self.product:
            label(side, "已成交商品不可下架或再售。", 14, MUTED,
                  wraplength=200, justify="center").pack()
        self.draw_preview()

        form = tk.Frame(body, bg=WHITE)
        form.pack(fill="both", expand=True)
        if self.product:
            self._product_fields(form, row)
        else:
            self._user_fields(form, row)
        self._multiline(form, row)

        configure_window(self, 748, 600, parent=app.root)
        self.deiconify()
        self.grab_set()
        self.first.focus_set()

    @staticmethod
    def _caption(parent, text):
        label(parent, text, 15, INK).pack(anchor="w", pady=(7, 3))

    def _field(self, parent, title, value="", **options):
        self._caption(parent, title)
        field = entry(parent, value, **options)
        field.pack(fill="x")
        return field

    def _user_fields(self, form, row):
        self.account = self.first = self._field(form, "登录账号 *", row.get("account", ""))
        self.password = self._field(form, "新密码（留空保留原密码）" if row else "密码 *",
                                    password=True)
        self.nickname = self._field(form, "昵称 *", row.get("nickname", ""))
        self.amount = self._field(form, "钱包余额（元）*", money(row.get("balance", 0)), amount=True)

    def _product_fields(self, form, row):
        self.name = self.first = self._field(form, "商品名称 *", row.get("name", ""))
        self._caption(form, "卖家 *")
        names = [f"{u['nickname']}  ({u['account']})" for u in self.users]
        self.seller = ttk.Combobox(form, values=names, state="readonly",
                                   style="Edit.TCombobox", font=font(16))
        self.seller.pack(fill="x")
        self.seller.current(next((i for i, u in enumerate(self.users)
                                  if u["id"] == row.get("seller_id")), 0))
        self.amount = self._field(form, "价格（元）*", money(row["price"]) if row else "", amount=True)
        self._caption(form, "商品状态")
        self.status = ttk.Combobox(form, values=list(STATES), state="readonly",
                                   style="Edit.TCombobox", font=font(16))
        self.status.pack(fill="x")
        self.status.set(product_state(row))

    def _multiline(self, form, row):
        self._caption(form, "商品介绍 *" if self.product else "个人简介")
        area = tk.Frame(form, bg=WHITE)
        area.pack(fill="both", expand=True)
        self.description = tk.Text(area, font=font(16), bg=WHITE, fg=INK, height=2,
                                   width=10, padx=8, pady=5, wrap="char", relief="flat",
                                   highlightthickness=1, highlightbackground=LINE,
                                   highlightcolor=GREEN, undo=True)
        bar = ttk.Scrollbar(area, command=self.description.yview)
        self.description.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.description.pack(fill="both", expand=True)
        self.description.insert("1.0", row.get("description" if self.product else "bio", ""))
        self.description.bind("<Tab>", self._next_widget)

    @staticmethod
    def _next_widget(event):
        event.widget.tk_focusNext().focus_set()
        return "break"

    def draw_preview(self):
        self.preview.delete("all")
        if self.product:
            self.preview.create_rectangle(0, 0, 208, 188, fill=BG, outline="")
            self.picture = photo(self, self.path, 204, 184)
            fallback = "图片不可用" if self.path else "商品图片 *"
        else:
            self.preview.create_oval(18, 8, 190, 180, fill=MINT, outline="")
            self.picture = photo(self, self.path, 172, 172, cover=True, circle=True)
            fallback = (self.original or {}).get("nickname", "用户")[:1]
        if self.picture:
            self.preview.create_image(104, 94, image=self.picture)
        else:
            self.preview.create_text(104, 94, text=fallback,
                                     fill=MUTED if self.product else GREEN,
                                     font=font(15 if self.product else 40))

    def pick(self):
        try:
            path = pick_image(self)
            if path:
                self.path = path
                self.draw_preview()
        except ImageError as exc:
            messagebox.showwarning("选择图片", str(exc), parent=self)

    def _enter(self, event):
        if isinstance(event.widget, tk.Entry) and not isinstance(event.widget, ttk.Combobox):
            self.save()
            return "break"

    def save(self):
        try:
            amount = parse_money(self.amount.get(), allow_zero=not self.product)
            text = self.description.get("1.0", "end-1c")
            if self.product:
                index = self.seller.current()
                if index < 0:
                    raise StoreError("请选择卖家。")
                sold, withdrawn = STATES[self.status.get()]
                edited = dict(name=self.name.get(), seller_id=self.users[index]["id"],
                              price=amount, description=text, image=self.path,
                              sold=sold, withdrawn=withdrawn)
                ident = self.app.store.save_product(self.original, edited)
            else:
                edited = dict(account=self.account.get(), nickname=self.nickname.get(),
                              balance=amount, bio=text, avatar=self.path)
                ident = self.app.store.save_user(self.original, edited, self.password.get())
        except StoreError as exc:
            messagebox.showwarning("保存失败", str(exc), parent=self)
            return
        self.close(ident)

    def close(self, select=None):
        self.destroy()
        self.app.editor = None
        self.app.refresh(select)


def main():
    run(AdminApp, "拾物 · 本地数据管理", "backend.ico")


if __name__ == "__main__":
    main()
