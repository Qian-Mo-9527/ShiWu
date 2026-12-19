"""拾物交易端与管理端共用的 SQLite 数据层。所有金额都以整数分表示。"""

import hashlib
import hmac
import re
import secrets
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import wraps
from itertools import repeat
from pathlib import Path


BASE_DIR = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
MONEY_MAX = 999_999_999
HASH_ITERATIONS = 120_000


class StoreError(Exception):
    """可直接显示在界面上的操作错误。"""


def money(cents):
    """将整数分格式化为元，不带货币符号。"""
    if type(cents) is not int:
        raise StoreError("金额必须使用整数分")
    whole, fraction = divmod(abs(cents), 100)
    return f"{'-' if cents < 0 else ''}{whole}.{fraction:02d}"


def parse_money(text, allow_zero=False):
    """按元解析，最多两位小数。避免浮点误差及隐式四舍五入。"""
    match = re.fullmatch(r"([0-9]+)(?:\.([0-9]{1,2}))?", text) if isinstance(text, str) else None
    if not match:
        raise StoreError("请输入有效金额，最多保留两位小数")
    whole = match[1].lstrip("0") or "0"
    if len(whole) > 7:
        raise StoreError("金额最高为 9999999.99 元")
    cents = int(whole) * 100 + int((match[2] or "").ljust(2, "0"))
    if not allow_zero and cents == 0:
        raise StoreError("金额须大于 0")
    return cents


def _length(text):
    # 原程序用 Windows wchar_t 缓冲区，扩展字符（如部分表情）占两个位置。
    if not isinstance(text, str) or "\x00" in text:
        raise StoreError("输入包含无效字符")
    try:
        return len(text.encode("utf-16-le")) // 2
    except UnicodeEncodeError as exc:
        raise StoreError("输入包含无效字符") from exc


def _check_account(account):
    if not 1 <= _length(account) <= 32:
        raise StoreError("账号长度须为 1 至 32 个字符")
    if any(ch.isspace() or ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in account):
        raise StoreError("账号不能包含空白或控制字符")


def _check_profile(nickname, bio, avatar):
    if _length(nickname) > 32 or not nickname.strip():
        raise StoreError("昵称不能为空，最多 32 个字符")
    if _length(bio) > 256:
        raise StoreError("个人简介最多 256 个字符")
    if _length(avatar) > 511:
        raise StoreError("头像路径过长")


_USER_FIELDS = ("account", "nickname", "bio", "avatar", "balance")


def _user_values(user):
    _check_account(user["account"])
    _check_profile(user["nickname"], user["bio"], user["avatar"])
    if type(user["balance"]) is not int or not 0 <= user["balance"] <= MONEY_MAX:
        raise StoreError("余额须在 0 至 9999999.99 元之间")
    return tuple(user[key] for key in _USER_FIELDS)


def _check_product(product):
    if _length(product["name"]) > 80 or not product["name"].strip():
        raise StoreError("商品名称不能为空，最多 80 个字符")
    if _length(product["description"]) > 1000 or not product["description"].strip():
        raise StoreError("商品介绍不能为空，最多 1000 个字符")
    if type(product["price"]) is not int or not 0 < product["price"] <= MONEY_MAX:
        raise StoreError("商品价格须大于 0，最高 9999999.99 元")
    if _length(product["image"]) > 511 or not product["image"].strip():
        raise StoreError("请选择一张商品图片")
    if product["sold"] not in (0, 1) or product["withdrawn"] not in (0, 1, 2):
        raise StoreError("商品状态无效")
    if product["sold"] and product["withdrawn"]:
        raise StoreError("已完成购买的商品不可下架")


def _check_password(password):
    if not 1 <= _length(password) <= 64:
        raise StoreError("密码长度须为 1 至 64 个字符")


def _password_hash(password, salt):
    # 与 C 版完全相同的编码、迭代次数与输出长度，旧账号可以沿用。
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, HASH_ITERATIONS, 32)


def _new_credentials(password):
    _check_password(password)
    salt = secrets.token_bytes(16)
    return salt, _password_hash(password, salt)


def _database_errors(method):
    """在公开方法的边界统一转换 SQLite 错误，保留原始异常以便排查。"""
    @wraps(method)
    def call(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except sqlite3.Error as exc:
            code = getattr(exc, "sqlite_errorname", "")
            if code == "SQLITE_CONSTRAINT_UNIQUE" or "UNIQUE constraint failed" in str(exc):
                message = "账号已存在，请使用其他账号"
            elif code == "SQLITE_CONSTRAINT_FOREIGNKEY" or "FOREIGN KEY constraint failed" in str(exc):
                message = "用户或商品不存在，请刷新后重试"
            elif code.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")):
                message = "数据正在使用中，请稍后重试"
            elif code.startswith(("SQLITE_READONLY", "SQLITE_CANTOPEN")):
                message = "无法写入本地数据库，请确认程序目录可写"
            elif code == "SQLITE_FULL":
                message = "磁盘空间不足，数据未保存"
            else:
                message = "本地数据操作失败，请检查数据库文件及目录权限"
            raise StoreError(message) from exc

    return call


_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account TEXT NOT NULL UNIQUE COLLATE BINARY,
        password_salt BLOB NOT NULL CHECK(length(password_salt)=16),
        password_hash BLOB NOT NULL CHECK(length(password_hash)=32),
        nickname TEXT NOT NULL, bio TEXT NOT NULL DEFAULT '', avatar TEXT NOT NULL DEFAULT '',
        balance INTEGER NOT NULL DEFAULT 0 CHECK(balance BETWEEN 0 AND 999999999)
    )""",
    """CREATE TABLE IF NOT EXISTS products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        seller_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name TEXT NOT NULL, description TEXT NOT NULL,
        price INTEGER NOT NULL CHECK(price BETWEEN 1 AND 999999999),
        image TEXT NOT NULL, sold INTEGER NOT NULL DEFAULT 0 CHECK(sold IN (0,1)),
        withdrawn INTEGER NOT NULL DEFAULT 0 CHECK(withdrawn IN (0,1,2)),
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime'))
    )""",
    """CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
        buyer_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        seller_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        product_name TEXT NOT NULL, image TEXT NOT NULL, price INTEGER NOT NULL CHECK(price>0),
        buyer_name TEXT NOT NULL, seller_name TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime'))
    )""",
    "CREATE INDEX IF NOT EXISTS products_seller ON products(seller_id)",
    "CREATE INDEX IF NOT EXISTS orders_buyer ON orders(buyer_id)",
)

_USERS = "SELECT id, account, nickname, bio, avatar, balance FROM users"
_INSERT_USER = """INSERT INTO users(account,nickname,bio,avatar,balance,password_salt,password_hash)
                  VALUES(?,?,?,?,?,?,?)"""
_PRODUCTS = """SELECT p.*, u.nickname AS seller_name
               FROM products AS p JOIN users AS u ON u.id=p.seller_id"""


def _merge(current, original, edited, fields):
    """仅合并表单改动过的字段，保留其他窗口刚写入的值。"""
    if edited.get("id", original["id"]) != original["id"]:
        raise StoreError("编辑记录无效，请刷新后重试")
    for key in fields:
        if edited[key] != original[key]:
            current[key] = edited[key]
    return current


class Store:
    """每个窗口进程使用独立连接，跨进程的写入由 SQLite 事务同步。"""

    @_database_errors
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else BASE_DIR / "data" / "market.db"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StoreError("无法创建数据目录，请确认程序目录可写") from exc
        self._db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA encoding='UTF-16le'")
            self._db.execute("PRAGMA foreign_keys=ON")
            self._enable_wal()
            self._db.execute("PRAGMA synchronous=FULL")
            with self._write():
                for statement in _SCHEMA:
                    self._db.execute(statement)
                columns = {row["name"] for row in self._db.execute("PRAGMA table_info(products)")}
                if "withdrawn" not in columns:
                    self._db.execute(
                        "ALTER TABLE products ADD COLUMN withdrawn INTEGER NOT NULL "
                        "DEFAULT 0 CHECK(withdrawn IN (0,1,2))"
                    )
        except Exception:
            self._db.close()
            raise

    def _enable_wal(self):
        # 两个程序同时首次建库时，切换日志模式可能直接报忙，绕过连接的等待时间。
        deadline = time.monotonic() + 5
        while True:
            try:
                self._db.execute("PRAGMA journal_mode=WAL").fetchone()
                return
            except sqlite3.OperationalError as exc:
                if str(exc) != "database is locked" or time.monotonic() >= deadline:
                    raise
                time.sleep(0.02)

    @contextmanager
    def _write(self):
        # 在读取余额、价格或状态前取得写锁，异常和提交失败均回滚。
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            yield

    @_database_errors
    def close(self):
        self._db.close()

    @_database_errors
    def user(self, uid):
        row = self._db.execute(_USERS + " WHERE id=?", (uid,)).fetchone()
        if row is None:
            raise StoreError("用户不存在，请重新登录")
        return dict(row)

    @_database_errors
    def users(self):
        return [dict(row) for row in self._db.execute(_USERS + " ORDER BY id")]

    @_database_errors
    def user_accounts(self):
        return {row[0] for row in self._db.execute("SELECT account FROM users")}

    @_database_errors
    def user_stats(self):
        """在同一次查询中读取所有用户、余额和累计发布量，含已售及下架商品。"""
        rows = self._db.execute(
            """SELECT u.id, u.account, u.nickname, u.balance, u.avatar, COUNT(p.id) AS listings
               FROM users AS u LEFT JOIN products AS p ON p.seller_id=u.id
               GROUP BY u.id ORDER BY u.id"""
        )
        return [dict(row) for row in rows]

    @_database_errors
    def data_version(self):
        """在同一个连接上比较两次返回值，判断其他连接是否提交了更改。"""
        return self._db.execute("PRAGMA data_version").fetchone()[0]

    @_database_errors
    def login(self, account, password):
        _check_account(account)
        _check_password(password)
        row = self._db.execute(
            "SELECT id, password_salt, password_hash FROM users WHERE account=?", (account,)
        ).fetchone()
        if row is None or not hmac.compare_digest(
            row["password_hash"], _password_hash(password, row["password_salt"])
        ):
            raise StoreError("账号或密码错误")
        return self.user(row["id"])

    def register(self, account, password):
        return self.save_user(None, {
            "account": account, "nickname": account, "bio": "", "avatar": "", "balance": 0,
        }, password)

    @_database_errors
    def save_user(self, original, edited, password=""):
        """后台新增或编辑用户。编辑时留空密码表示保留现有密码。"""
        credentials = _new_credentials(password) if original is None or password else None
        with self._write():
            if original is None:
                user = edited
            else:
                user = _merge(self.user(original["id"]), original, edited, _USER_FIELDS)
            values = _user_values(user)
            if original is None:
                return self._db.execute(_INSERT_USER, values + credentials).lastrowid
            sql = "UPDATE users SET account=?, nickname=?, bio=?, avatar=?, balance=?"
            if credentials:
                sql += ", password_salt=?, password_hash=?"
                values += credentials
            self._db.execute(sql + " WHERE id=?", values + (user["id"],))
            return user["id"]

    @_database_errors
    def import_users(self, rows, password):
        """批量新增 (表格行号, 用户资料)，返回新增数、重复数和逐行校验错误。"""
        _check_password(password)
        seen = self.user_accounts()
        pending, errors = [], []
        duplicates = 0
        for number, user in rows:
            account = user["account"]
            if account is None or (isinstance(account, str) and not account.strip()):
                continue
            if account in seen:
                duplicates += 1
                continue
            try:
                values = _user_values(user)
            except StoreError as exc:
                errors.append((number, str(exc)))
                continue
            seen.add(account)
            pending.append(values)

        if not pending:
            return 0, duplicates, errors
        # 写锁外并行计算每个用户独立的密码盐和哈希，避免长时间阻塞交易端。
        with ThreadPoolExecutor(max_workers=4) as pool:
            credentials = list(pool.map(_new_credentials, repeat(password, len(pending))))
        with self._write():
            # 预检查之后仍可能有人注册。只跳过账号冲突，其他数据库错误整批回滚。
            inserted = self._db.executemany(
                _INSERT_USER + " ON CONFLICT(account) DO NOTHING",
                (values + secret for values, secret in zip(pending, credentials)),
            ).rowcount
        return inserted, duplicates + len(pending) - inserted, errors

    @_database_errors
    def profile(self, uid, nickname, bio, avatar, password=""):
        _check_profile(nickname, bio, avatar)
        sql = "UPDATE users SET nickname=?, bio=?, avatar=?"
        values = (nickname, bio, avatar)
        if password:
            sql += ", password_salt=?, password_hash=?"
            values += _new_credentials(password)
        if not self._db.execute(sql + " WHERE id=?", values + (uid,)).rowcount:
            raise StoreError("用户不存在，请重新登录")

    @_database_errors
    def recharge(self, uid, amount):
        if type(amount) is not int or not 0 < amount <= MONEY_MAX:
            raise StoreError("充值金额须大于 0，最高 9999999.99 元")
        changed = self._db.execute(
            "UPDATE users SET balance=balance+? WHERE id=? AND balance<=?",
            (amount, uid, MONEY_MAX - amount),
        ).rowcount
        if not changed:
            self.user(uid)
            raise StoreError("充值后余额超出上限 9999999.99 元")

    @_database_errors
    def delete_user(self, uid):
        if not self._db.execute("DELETE FROM users WHERE id=?", (uid,)).rowcount:
            raise StoreError("用户不存在，请刷新列表")

    @_database_errors
    def products(self, exclude_seller=0, only_seller=0, available_only=False):
        rows = self._db.execute(
            _PRODUCTS + """ WHERE (?=0 OR p.seller_id<>?) AND (?=0 OR p.seller_id=?)
                            AND (?=0 OR (p.sold=0 AND p.withdrawn=0)) ORDER BY p.id DESC""",
            (exclude_seller, exclude_seller, only_seller, only_seller, available_only),
        )
        return [dict(row) for row in rows]

    @_database_errors
    def product(self, pid):
        row = self._db.execute(_PRODUCTS + " WHERE p.id=?", (pid,)).fetchone()
        if row is None:
            raise StoreError("商品不存在，可能已被删除")
        return dict(row)

    def add_product(self, seller_id, name, description, price, image):
        return self.save_product(None, {
            "seller_id": seller_id, "name": name, "description": description, "price": price,
            "image": image, "sold": 0, "withdrawn": 0,
        })

    def _has_orders(self, pid):
        return self._db.execute(
            "SELECT 1 FROM orders WHERE product_id=? LIMIT 1", (pid,)
        ).fetchone() is not None

    @_database_errors
    def save_product(self, original, edited):
        fields = ("seller_id", "name", "description", "price", "image")
        with self._write():
            if original is None:
                product = edited
            else:
                product = _merge(self.product(original["id"]), original, edited, fields)
                # 两列共同表示一个状态，不能只恢复其中一列。
                if any(edited[key] != original[key] for key in ("sold", "withdrawn")):
                    product["sold"], product["withdrawn"] = edited["sold"], edited["withdrawn"]
                if (not product["sold"] or product["withdrawn"]) and self._has_orders(product["id"]):
                    raise StoreError("已完成购买的商品不可删除或重新上架")
            _check_product(product)
            values = tuple(product[key] for key in fields + ("sold", "withdrawn"))
            if original is None:
                return self._db.execute(
                    """INSERT INTO products(seller_id,name,description,price,image,sold,withdrawn)
                       VALUES(?,?,?,?,?,?,?)""", values
                ).lastrowid
            self._db.execute(
                """UPDATE products SET seller_id=?,name=?,description=?,price=?,image=?,sold=?,
                   withdrawn=? WHERE id=?""", values + (product["id"],)
            )
            return product["id"]

    @_database_errors
    def withdraw(self, seller_id, product_id):
        """卖家只能下架自己在售的商品。"""
        with self._write():
            product = self.product(product_id)
            if product["seller_id"] != seller_id:
                raise StoreError("只能下架自己上架的商品")
            if product["sold"] or self._has_orders(product_id):
                raise StoreError("已完成购买的商品不可删除")
            if product["withdrawn"]:
                raise StoreError("商品已被管理员下架" if product["withdrawn"] == 2 else "商品已下架")
            self._db.execute("UPDATE products SET withdrawn=1 WHERE id=?", (product_id,))

    @_database_errors
    def delete_product(self, pid):
        """管理端的下架操作保留商品记录。"""
        with self._write():
            if self.product(pid)["sold"] or self._has_orders(pid):
                raise StoreError("已完成购买的商品不可删除")
            self._db.execute("UPDATE products SET withdrawn=2 WHERE id=?", (pid,))

    @_database_errors
    def buy(self, buyer_id, product_id, expected_price):
        """在同一事务内核对确认价、转账、标记售出并保存成交快照。"""
        with self._write():
            product = self.product(product_id)
            price = product["price"]
            if expected_price != price:
                raise StoreError("商品价格已变更，请刷新后重新确认")
            buyer = self.user(buyer_id)
            if product["withdrawn"]:
                raise StoreError("商品已被管理员下架" if product["withdrawn"] == 2 else "商品已下架")
            if product["sold"]:
                raise StoreError("商品已售出，请选择其他商品")
            if product["seller_id"] == buyer["id"]:
                raise StoreError("不能购买自己上架的商品")
            if buyer["balance"] < price:
                raise StoreError("余额不足，请充值")
            seller = self.user(product["seller_id"])
            if seller["balance"] > MONEY_MAX - price:
                raise StoreError("卖家余额已达上限，暂时无法购买")

            self._db.execute("UPDATE users SET balance=balance-? WHERE id=?", (price, buyer_id))
            self._db.execute("UPDATE users SET balance=balance+? WHERE id=?", (price, seller["id"]))
            changed = self._db.execute(
                "UPDATE products SET sold=1 WHERE id=? AND sold=0 AND withdrawn=0", (product_id,)
            ).rowcount
            if changed != 1:
                raise StoreError("商品状态已变化，请刷新后重试")
            self._db.execute(
                """INSERT INTO orders(product_id,buyer_id,seller_id,product_name,image,price,
                                      buyer_name,seller_name) VALUES(?,?,?,?,?,?,?,?)""",
                (product_id, buyer_id, seller["id"], product["name"], product["image"], price,
                 buyer["nickname"], seller["nickname"]),
            )

    @_database_errors
    def orders(self, buyer_id=0):
        rows = self._db.execute(
            "SELECT * FROM orders WHERE (?=0 OR buyer_id=?) ORDER BY id DESC", (buyer_id, buyer_id)
        )
        return [dict(row) for row in rows]
