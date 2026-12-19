"""拾物二手交易端。页面负责交互，账号与交易规则集中在 store.py。"""
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.font import Font

from images import icon, photo, pick_image
from store import StoreError, money, parse_money
from ui import (ACCENT, BG, INK, LINE, MINT, MUTED, RED, WHITE,
                button, configure_controls, entry, font, label, run)


def panel(parent, bg=WHITE, **kwargs):
    return tk.Frame(parent, bg=bg, **kwargs)


def rounded(canvas, x, y, w, h, r, color):
    return canvas.create_polygon(
        x+r, y, x+w-r, y, x+w, y, x+w, y+r, x+w, y+h-r, x+w, y+h,
        x+w-r, y+h, x+r, y+h, x, y+h, x, y+h-r, x, y+r, x, y,
        smooth=True, splinesteps=24, fill=color, outline="")


def status(item):
    if item["sold"]:
        return "已售出"
    return ("在售", "商品已下架", "商品已被管理员下架")[item["withdrawn"]]


def preview(parent, path, width, height, *, avatar=None, hint="暂无图片"):
    """固定预览区域，缺失的头像使用昵称首字。"""
    letter_size = width//2
    bg = parent["bg"] if avatar is not None else "#f2f5f5"
    frame = tk.Canvas(parent, bg=bg, width=width, height=height, highlightthickness=0)
    image = photo(frame, path, width, height, cover=avatar is not None,
                  circle=avatar is not None) if path else None
    if image:
        frame.create_image(width/2, height/2, image=image)
        frame.picture = image
    elif avatar is not None:
        frame.create_oval(0, 0, width, height, fill=MINT, outline="")
        frame.create_text(width/2, height/2, text=avatar[:1] or "拾",
                          font=font(letter_size, True), fill=ACCENT)
    else:
        frame.create_text(width/2, height/2, text=hint, fill=MUTED, font=font(15))
    return frame


def multiline(parent, value, rows, readonly=False):
    wrap = panel(parent, highlightthickness=1, highlightbackground=LINE)
    wrap.pack(fill="x")
    scroll = ttk.Scrollbar(wrap)
    text = tk.Text(wrap, wrap="char", undo=True, font=font(16), bd=0,
                   width=1, height=rows, bg=WHITE, fg=INK, padx=10, pady=8,
                   spacing2=3, spacing3=3, yscrollcommand=scroll.set)
    scroll.configure(command=text.yview)
    scroll.pack(side="right", fill="y")
    text.pack(side="left", fill="both", expand=True)
    text.insert("1.0", value)
    if readonly:
        text.configure(state="disabled")
    return text


class ScrollPage:
    """卡片和长表单共用的滚动区域。短内容自动隐藏滚动条。"""
    def __init__(self, parent, wide=False):
        self.wide = wide
        self.canvas = tk.Canvas(parent, bg=BG, highlightthickness=0)
        self.bar = ttk.Scrollbar(parent, command=self.canvas.yview)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.body = panel(self.canvas, BG)
        self.window = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.canvas.bind("<Configure>", self.resize)
        self.body.bind("<Configure>", self.resize)
        self.delta = 0

    def resize(self, event):
        width = self.canvas.winfo_width()
        limit = width if self.wide else min(width, 1020)
        self.canvas.itemconfigure(self.window, width=limit)
        self.canvas.coords(self.window, (width-limit)//2, 0)
        height = self.body.winfo_reqheight()
        self.canvas.configure(scrollregion=(0, 0, width, height))
        if height > self.canvas.winfo_height() and not self.bar.winfo_manager():
            self.bar.pack(side="right", fill="y", padx=(8, 0))
        elif height <= self.canvas.winfo_height() and self.bar.winfo_manager():
            self.bar.pack_forget()

    def wheel(self, event):
        if not self.bar.winfo_manager():
            return
        # 介绍或简介太短时，滚轮仍能带动外层表单，长文本交给 Text 自身滚动。
        if isinstance(event.widget, tk.Text) and event.widget.yview() != (0.0, 1.0):
            return
        self.delta += event.delta
        steps = int(self.delta / 120)
        self.delta -= steps * 120
        if steps:
            self.canvas.yview_scroll(-steps, "units")


class MarketApp:
    titles = {"market": "发现好物", "publish": "上架物品", "my": "我的",
              "detail": "商品详情", "listed": "已上架", "purchased": "已购买",
              "profile": "编辑个人信息", "wallet": "我的钱包"}

    def __init__(self, root, store):
        self.root, self.db = root, store
        configure_controls(root)
        self.user = None
        self.last_account = ""
        self.page = "login"
        self.origin = "market"
        self.product_id = None
        self.scroll = None
        self.active = True
        self.card_font = Font(root=root, font=font(18, True))
        self.note_font = Font(root=root, font=font(15))
        root.bind("<MouseWheel>", self.wheel)
        root.bind("<FocusIn>", self.focus_in)
        root.bind("<FocusOut>", self.focus_out)
        root.bind("<F5>", lambda e: self.refresh())
        self.auth()

    def wheel(self, event):
        if self.scroll:
            self.scroll.wheel(event)

    def focus_out(self, event):
        if event.widget is self.root:
            self.active = False

    def focus_in(self, event):
        if event.widget is self.root and not self.active:
            self.active = True
            self.root.after_idle(self.refresh)

    def refresh(self):
        # 切换窗口后同步数据。不重建填写中的表单，避免丢失未保存的输入。
        if not self.user or self.root.grab_current():
            return
        if self.page in ("profile", "publish", "wallet"):
            if self.sync_user():
                self.side_name.configure(text=self.fit(self.user["nickname"], 96, self.note_font))
                if self.page == "wallet":
                    self.balance_label.configure(text="¥ " + money(self.user["balance"]))
        else:
            self.show(self.page)

    def sync_user(self):
        if not self.user:
            return False
        try:
            self.user = self.db.user(self.user["id"])
        except StoreError:
            # 暂时的读写错误由统一的提示框处理，只有确认账号不存在时才退出。
            if any(u["id"] == self.user["id"] for u in self.db.users()):
                raise
            self.auth()
            messagebox.showinfo("账号已删除", "此账号已在本地数据管理中删除，请重新登录。",
                                parent=self.root)
            return False
        return True

    def clear(self):
        self.scroll = None
        for child in self.root.winfo_children():
            child.destroy()

    def auth(self, register=False):
        self.user = None
        self.page = "register" if register else "login"
        self.clear()
        left = tk.Canvas(self.root, bg="#e5f1e9", highlightthickness=0)
        left.place(relwidth=.49, relheight=1)
        left.bind("<Configure>", self.brand)
        right = panel(self.root)
        right.place(relx=.49, relwidth=.51, relheight=1)
        form = panel(right)
        form.place(relx=.5, rely=.49, width=410, anchor="center")
        label(form, "创建账号" if register else "欢迎回来", 32, bold=True).pack(fill="x")
        label(form, "填写账号和密码，即可注册。" if register else "登录拾物，发现身边的二手好物。",
              17, MUTED).pack(fill="x", pady=(10, 34))
        label(form, "账号", bold=True).pack(fill="x", pady=(0, 8))
        account = entry(form, self.last_account, font=font(17))
        account.pack(fill="x", ipady=4)
        label(form, "密码", bold=True).pack(fill="x", pady=(20, 8))
        row = panel(form, highlightthickness=1, highlightbackground=LINE, highlightcolor=ACCENT)
        row.pack(fill="x")
        password = entry(row, password=True, highlightthickness=0, width=1, font=font(17))
        password.pack(side="left", fill="x", expand=True, ipady=4)
        closed = icon(row, "eye_closed", 24, MUTED)
        opened = icon(row, "eye_open", 24, ACCENT)

        def toggle():
            reveal = bool(password["show"])
            password.configure(show="" if reveal else "*")
            eye.configure(image=opened if reveal else closed,
                          text="隐藏密码" if reveal else "显示密码")
            password.focus_set()

        eye = button(row, "显示密码", toggle, "ghost", image=closed, width=36, height=36,
                     padx=0, pady=0, activebackground=MINT)
        eye.pack(side="right", padx=(3, 5))
        eye.bind("<FocusIn>", lambda e: eye.configure(bg=MINT))
        eye.bind("<FocusOut>", lambda e: eye.configure(bg=WHITE))
        password.bind("<FocusIn>", lambda e: row.configure(highlightbackground=ACCENT))
        password.bind("<FocusOut>", lambda e: row.configure(highlightbackground=LINE))

        def switch():
            self.last_account = account.get()
            self.auth(not register)

        def submit(event=None):
            self.last_account = account.get()
            if register:
                self.db.register(self.last_account, password.get())
                self.auth()
                messagebox.showinfo("注册成功", "请使用新账号登录。", parent=self.root)
            else:
                self.user = self.db.login(self.last_account, password.get())
                self.show("market")

        for field in (account, password):
            field.bind("<Return>", submit)
        button(form, "注 册" if register else "登 录", submit, "primary",
               font=font(17, True), pady=11).pack(fill="x", pady=(30, 10))
        button(form, "已有账号？去登录" if register else "没有账号？去注册",
               switch, "ghost", font=font(16)).pack(fill="x")
        (password if self.last_account else account).focus_set()

    def brand(self, event):
        c, w, h = event.widget, event.width, event.height
        if w < 100 or h < 100:
            return
        c.delete("all")
        x, y = 72, 52
        mark = icon(c, "market", 25, WHITE)
        c.pictures = [mark]
        rounded(c, x, y, 43, 43, 11, ACCENT)
        c.create_image(x+22, y+22, image=mark)
        c.create_text(x+56, y+20, text="拾物", font=font(28, True),
                      fill=ACCENT, anchor="w")
        c.create_text(x, y+80, text="让闲置好物，\n遇见下一位主人。",
                      font=font(34, True), fill=INK, anchor="nw")
        for name, dx, dy, pw in (("lamp", 0, 215, 254), ("camera", 185, 332, 198)):
            ph = round(.75*pw)
            left, top = x+dx, y+dy
            border = 8
            for offset, color in ((4, "#d2e5db"), (0, WHITE)):
                rounded(c, left, top+offset, pw+2*border, ph+2*border, 12, color)
            image = photo(c, f"assets/{name}.png", pw, ph)
            if image:
                c.pictures.append(image)
                c.create_image(left+border, top+border, anchor="nw", image=image)
        c.create_text(x, y+535, text="每件好物，都有新的可能。",
                      font=font(16), fill=ACCENT, anchor="w")

    def show(self, page):
        if not self.sync_user():
            return
        uid = self.user["id"]
        rows = None
        if page == "market":
            rows = self.db.products(exclude_seller=uid, available_only=True)
        elif page == "listed":
            rows = self.db.products(only_seller=uid)
        elif page == "purchased":
            rows = self.db.orders(uid)
        elif page == "detail":
            try:
                item = self.db.product(self.product_id)
            except StoreError:
                self.show(self.origin)
                raise
        self.page = page
        self.clear()
        self.sidebar()
        main = panel(self.root, BG)
        main.pack(side="right", fill="both", expand=True, padx=26,
                  pady=(24, 18))
        header = panel(main, BG)
        header.pack(fill="x", pady=(0, 20))
        if page in ("market", "publish", "my"):
            button(header, "刷新", self.refresh, icon_name="refresh", bg=WHITE).pack(side="right")
        else:
            target = self.origin if page == "detail" else "my"
            button(header, "返回", lambda: self.show(target), icon_name="back", bg=WHITE
                   ).pack(side="left", padx=(0, 16))
        label(header, self.titles[page], 26, bold=True).pack(side="left")
        if rows is not None:
            label(header, f"共 {len(rows)} 件", 15, MUTED).pack(side="left", padx=14)
        self.scroll = ScrollPage(main, wide=rows is not None)
        if rows is not None:
            self.cards(rows)
        elif page == "detail":
            self.detail(item)
        else:
            {"my": self.my, "profile": self.profile, "wallet": self.wallet,
             "publish": self.publish}[page]()

    def sidebar(self):
        nav = panel(self.root, width=184)
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        logo = panel(nav)
        logo.pack(anchor="w", padx=23, pady=(26, 36))
        mark = tk.Canvas(logo, bg=WHITE, width=42, height=42, highlightthickness=0)
        rounded(mark, 0, 0, 42, 42, 11, ACCENT)
        mark.icon = icon(mark, "market", 25, WHITE)
        mark.create_image(21, 21, image=mark.icon)
        mark.pack(side="left")
        label(logo, "拾物", 27, ACCENT, True).pack(side="left", padx=11)
        active = self.page if self.page in ("market", "publish", "detail") else "my"
        if active == "detail":
            active = "my" if self.origin == "listed" else "market"
        for key, name in (("market", "交易"), ("publish", "上架"), ("my", "我的")):
            selected = key == active
            button(nav, name, lambda k=key: self.show(k), "selected" if selected else "ghost",
                   icon_name=key, icon_size=22, font=font(18, selected), anchor="w",
                   fg=ACCENT if selected else INK, padx=18, pady=11
                   ).pack(fill="x", padx=15, pady=4)
        button(nav, "退出登录", self.auth, "ghost", icon_name="logout", fg=MUTED
               ).pack(side="bottom", fill="x", padx=14, pady=(12, 22))
        row = panel(nav)
        row.pack(side="bottom", fill="x", padx=17)
        preview(row, self.user["avatar"], 40, 40, avatar=self.user["nickname"]).pack(side="left")
        nickname = self.fit(self.user["nickname"], 96, self.note_font)
        self.side_name = label(row, nickname, 15)
        self.side_name.pack(side="left", padx=(10, 0))
        panel(nav, LINE, height=1).pack(side="bottom", fill="x", padx=18, pady=20)

    @staticmethod
    def fit(text, space, face):
        text = " ".join(text.splitlines())
        if face.measure(text) <= space:
            return text
        while text and face.measure(text + "…") > space:
            text = text[:-1]
        return text + "…"

    def cards(self, rows):
        body = self.scroll.body
        if not rows:
            title, hint = {
                "market": ("暂时没有可购买的商品", "交易页只显示其他用户未售出的商品。"),
                "listed": ("你还没有上架商品", "在左侧“上架”发布第一件闲置物品。"),
                "purchased": ("你还没有购买记录", "去交易页看看有没有心仪的好物吧。"),
            }[self.page]
            box = panel(body)
            box.pack(fill="x")
            label(box, title, 22, bold=True).pack(pady=(130, 12))
            label(box, hint, 16, MUTED).pack(pady=(0, 130))
            return
        # 固定四列，列间单独留出 14 像素。每屏能看完两行的全部商品信息。
        for i in range(7):
            if i % 2:
                body.columnconfigure(i, minsize=14)
            else:
                body.columnconfigure(i, weight=1, uniform="products")
        for index, item in enumerate(rows):
            self.card(body, item).grid(row=index//4, column=2*(index%4), sticky="ew",
                                       pady=(0, 14))

    def card(self, body, item):
        history = self.page == "purchased"
        own = self.page == "listed"
        title = item["product_name"] if history else item["name"]
        note, color = "来自 " + item["seller_name"], MUTED
        if history:
            note = f"{item['seller_name']}   ·   {item['created_at'][:10]}"
        if own:
            note = status(item)
            color = RED if item["withdrawn"] else ACCENT
        c = tk.Canvas(body, width=1, height=256, bg=BG, highlightthickness=0,
                      takefocus=not history, cursor="arrow" if history else "hand2")

        def draw():
            c.pending = None
            width = c.winfo_width()
            if width < 50:
                return
            pad = 10
            image_w = width-2*pad
            image_h = 152
            height = c.winfo_height()
            c.delete("all")
            c.box = rounded(c, 1, 1, width-2, height-2, 16, WHITE)
            rounded(c, pad, pad, image_w, image_h, 9, "#f6f8f8")
            c.picture = photo(c, item["image"], image_w, image_h)
            if c.picture:
                c.create_image(pad, pad, anchor="nw", image=c.picture)
            else:
                c.create_text(width/2, pad+image_h/2, text="暂无图片", fill=MUTED, font=font(16))
            x = 13
            c.create_text(x, image_h+30, anchor="w", font=self.card_font, fill=INK,
                          text=self.fit(title, width-2*x, self.card_font))
            c.create_text(x, image_h+59, anchor="w", font=font(20, True), fill=RED,
                          text="¥ " + money(item["price"]))
            c.create_text(x, image_h+85, anchor="w", font=self.note_font, fill=color,
                          text=self.fit(note, width-2*x, self.note_font))

        def resize(event):
            if c.pending:
                c.after_cancel(c.pending)
            c.pending = c.after(45, draw)

        def open_detail(event):
            self.origin = self.page
            self.product_id = item["id"]
            self.show("detail")

        def outline(event):
            if hasattr(c, "box"):
                on = event.type in (tk.EventType.Enter, tk.EventType.FocusIn)
                c.itemconfigure(c.box, outline=ACCENT if on else "", width=2)

        c.pending = None
        c.bind("<Configure>", resize)
        c.bind("<Destroy>", lambda e: c.after_cancel(c.pending) if c.pending else None)
        if not history:
            for event in ("<Button-1>", "<Return>", "<space>"):
                c.bind(event, open_detail)
            for event in ("<Enter>", "<Leave>", "<FocusIn>", "<FocusOut>"):
                c.bind(event, outline)
        return c

    def detail(self, item):
        sheet = panel(self.scroll.body, padx=26, pady=26)
        sheet.pack(fill="x")
        top = panel(sheet)
        top.pack(fill="x")
        top.columnconfigure(0, weight=45, uniform="detail")
        top.columnconfigure(1, weight=55, uniform="detail")
        picture = tk.Canvas(top, bg=BG, height=286, width=1, highlightthickness=0)
        picture.grid(row=0, column=0, sticky="new")

        def draw_picture(event):
            picture.delete("all")
            picture.picture = photo(picture, item["image"], event.width, event.height)
            if picture.picture:
                picture.create_image(0, 0, anchor="nw", image=picture.picture)
            else:
                picture.create_text(event.width/2, event.height/2, text="暂无图片",
                                    fill=MUTED, font=font(16))

        picture.bind("<Configure>", draw_picture)
        info = panel(top)
        info.grid(row=0, column=1, sticky="nsew", padx=(28, 0))
        name = label(info, item["name"], 23, bold=True, wraplength=300)
        name.pack(fill="x", pady=(4, 10))
        label(info, "¥ " + money(item["price"]), 30, RED, True).pack(fill="x", pady=(0, 16))
        seller = label(info, "卖家  " + item["seller_name"], 16, MUTED, wraplength=300)
        seller.pack(fill="x", pady=4)

        def wrap_details(event):
            for field in (name, seller):
                field.configure(wraplength=max(150, event.width - 4))

        info.bind("<Configure>", wrap_details)
        label(info, status(item), 16, ACCENT).pack(fill="x", pady=4)
        label(info, "你的余额  ¥ " + money(self.user["balance"]), 16, MUTED).pack(
            fill="x", pady=4)
        own = item["seller_id"] == self.user["id"]
        action = button(info, "下架这件商品" if own else "确认购买",
                        lambda: self.transact(item, own), "primary", pady=12, font=font(17, True))
        action.pack(side="bottom", fill="x", pady=(20, 0))
        if item["sold"] or item["withdrawn"]:
            action.configure(text=status(item), bg=LINE, state="disabled", cursor="arrow")
        label(sheet, "商品介绍", 20, bold=True).pack(fill="x", pady=(26, 12))
        multiline(sheet, item["description"], 4, readonly=True)

    def transact(self, item, own):
        if not self.sync_user():
            return
        if not own and self.user["balance"] < item["price"]:
            messagebox.showwarning("余额不足", "余额不足，请前往“我的”充值。", parent=self.root)
            return
        title = "确认下架" if own else "确认购买"
        question = (f"确定下架“{item['name']}”？\n下架后可在“已上架”中查看记录。" if own else
                    f"确认以 ¥ {money(item['price'])} 购买“{item['name']}”？\n款项将转入卖家钱包。")
        if not messagebox.askyesno(title, question, parent=self.root, default="no"):
            return
        try:
            if own:
                self.db.withdraw(self.user["id"], item["id"])
            else:
                self.db.buy(self.user["id"], item["id"], item["price"])
        except StoreError:
            self.show("detail")
            raise
        self.show("listed" if own else "purchased")
        if not own:
            messagebox.showinfo("购买成功", "商品已保存到“我的 → 已购买”。", parent=self.root)


    def my(self):
        u = self.user
        body = self.scroll.body
        profile = panel(body, padx=26, pady=30)
        profile.pack(fill="x")
        preview(profile, u["avatar"], 90, 90, avatar=u["nickname"]).pack(side="left")
        button(profile, "编辑个人信息", lambda: self.show("profile")).pack(side="right")
        text = panel(profile)
        text.pack(side="left", fill="x", expand=True, padx=20)
        nickname = label(text, u["nickname"], 23, bold=True, wraplength=330)
        nickname.pack(fill="x")
        account = label(text, "账号  " + u["account"], 15, MUTED, wraplength=330)
        account.pack(fill="x", pady=5)
        bio = label(text, " ".join(u["bio"].splitlines()) or "还没有填写个人简介",
                    16, MUTED, wraplength=330)
        bio.pack(fill="x")

        def wrap_details(event):
            for field in (nickname, account, bio):
                field.configure(wraplength=max(160, event.width-2))

        text.bind("<Configure>", wrap_details)

        def link(widget):
            widget.configure(cursor="hand2")
            widget.bind("<Button-1>", lambda e: self.show("profile"))
            for child in widget.winfo_children():
                if not isinstance(child, tk.Button):
                    link(child)

        link(profile)
        wallet = panel(body, MINT, padx=26, pady=27)
        wallet.pack(fill="x", pady=20)
        button(wallet, "查看钱包 / 充值", lambda: self.show("wallet"),
               "primary", icon_name="wallet").pack(side="right")
        label(wallet, "钱包余额", 16, ACCENT).pack(anchor="w")
        label(wallet, "¥ " + money(u["balance"]), 30, ACCENT, True).pack(anchor="w", pady=(6, 0))
        actions = panel(body, BG)
        actions.pack(fill="x")
        for page in ("purchased", "listed"):
            button(actions, self.titles[page], lambda p=page: self.show(p), "ghost",
                   bg=WHITE, fg=INK, font=font(18, True), icon_name=page, icon_size=25, pady=32).pack(
                       side="left", fill="x", expand=True,
                       padx=(0, 9) if page == "purchased" else (9, 0))

    def wallet(self):
        sheet = panel(self.scroll.body)
        sheet.pack(fill="x")
        wallet = panel(sheet, MINT, padx=34, pady=35)
        wallet.pack(fill="x")
        label(wallet, "当前余额", 17, ACCENT).pack(anchor="w")
        self.balance_label = label(wallet, "¥ " + money(self.user["balance"]), 35, ACCENT, True)
        self.balance_label.pack(anchor="w", pady=(12, 0))
        label(sheet, "充值金额（元）", 16).pack(fill="x", padx=34, pady=(34, 9))
        row = panel(sheet)
        row.pack(fill="x", padx=34)
        amount = entry(row, amount=True)
        amount.pack(side="left", fill="x", expand=True, ipady=3, padx=(0, 16))

        def recharge(event=None):
            if self.sync_user():
                self.db.recharge(self.user["id"], parse_money(amount.get()))
                amount.delete(0, "end")
                self.refresh()
                messagebox.showinfo("充值成功", "余额已更新。", parent=self.root)

        button(row, "确认充值", recharge, "primary", padx=32).pack(side="right")
        amount.bind("<Return>", recharge)
        label(sheet, "仅用于本地模拟交易，充值不会产生真实扣款。",
              14, MUTED).pack(anchor="w", padx=34, pady=(20, 45))
        amount.focus_set()

    def editor(self, profile=False):
        user = self.user.copy()
        path = user["avatar"] if profile else ""
        sheet = panel(self.scroll.body, padx=26, pady=28)
        sheet.pack(fill="x")
        media = panel(sheet)
        media.pack(side="left", padx=(0, 30), anchor="n")
        holder = panel(media)
        holder.pack()

        def update_image():
            for child in holder.winfo_children():
                child.destroy()
            if profile:
                preview(holder, path, 150, 150, avatar=user["nickname"]).pack(padx=30, pady=18)
            else:
                preview(holder, path, 234, 224, hint="添加一张商品图片 *").pack()

        def select_image():
            nonlocal path
            selected = pick_image(self.root)
            if selected:
                path = selected
                update_image()

        update_image()
        button(media, "更换头像" if profile else "选择商品图片", select_image, icon_name="camera").pack(
            fill="x", pady=(16, 12))
        label(media, "JPG / PNG   ·   最大 20 MB", 14, MUTED).pack()

        form = panel(sheet)
        form.pack(side="left", fill="both", expand=True)
        label(form, "昵称" if profile else "商品名称 *", bold=True).pack(fill="x", pady=(0, 7))
        name = entry(form, user["nickname"] if profile else "")
        name.pack(fill="x")
        label(form, "个人简介" if profile else "商品介绍 *", bold=True).pack(fill="x", pady=(18, 7))
        description = multiline(form, user["bio"] if profile else "", 5 if profile else 6)
        label(form, "新密码（留空则保持原密码）" if profile else "售价（元）*", bold=True).pack(
            fill="x", pady=(18, 7))
        extra = entry(form, password=profile, amount=not profile)
        extra.pack(fill="x")

        def save():
            if not self.sync_user():
                return
            text = description.get("1.0", "end-1c")
            if profile:
                # 和后台相同，只更新手动修改的字段，保留别人刚改过的余额和账号。
                changes = dict(user, nickname=name.get(), bio=text, avatar=path)
                self.db.save_user(user, changes, extra.get())
                self.show("my")
                messagebox.showinfo("保存成功", "个人信息已保存。", parent=self.root)
            else:
                price = parse_money(extra.get())
                self.db.add_product(user["id"], name.get(), text, price, path)
                self.show("listed")
                messagebox.showinfo("上架成功", "可在“我的 → 已上架”查看商品。", parent=self.root)

        button(form, "保存修改" if profile else "确认上架", save, "primary",
               pady=11, font=font(17, True)).pack(fill="x", pady=(24, 0))
        name.focus_set()

    def profile(self):
        self.editor(profile=True)

    def publish(self):
        self.editor()


def main():
    run(MarketApp, "拾物 · 二手交易", "app.ico")


if __name__ == "__main__":
    main()

