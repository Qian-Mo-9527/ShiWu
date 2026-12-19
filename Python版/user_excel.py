"""管理端用户 Excel 文件。只交换用户资料，不读写表格中的登录凭据。"""
from contextlib import closing
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile

from store import Store, StoreError, money, parse_money


INITIAL_PASSWORD = "A123"
# 数据库字段、中文表头、Excel 列宽。ID 仅用于导出。
COLUMNS = (
    ("id", "ID", 12),
    ("account", "登录账号", 25),
    ("nickname", "昵称", 23),
    ("balance", "钱包余额（元）", 20),
    ("bio", "个人简介", 44),
)


@dataclass
class ImportResult:
    inserted: int = 0
    duplicates: int = 0
    blank: int = 0
    errors: list[tuple[int, str]] = field(default_factory=list)

    def summary(self):
        if not (self.inserted or self.duplicates or self.blank or self.errors):
            return "表格中没有用户数据。请从第 2 行开始填写。"
        lines = [f"新增 {self.inserted} 个用户，跳过重复账号 {self.duplicates} 行、"
                 f"空账号 {self.blank} 行。"]
        if self.inserted:
            lines.append(f"本次新增用户的初始密码为 {INITIAL_PASSWORD}，建议登录后修改。")
        if self.errors:
            lines.append(f"\n另有 {len(self.errors)} 行数据有误，修改后可重新导入。")
            for row, message in self.errors[:6]:
                lines.append(f"第 {row} 行　{message}")
            if len(self.errors) > 6:
                lines.append("这里只列出前 6 行错误。")
        return "\n".join(lines)


def _xlsx(path):
    path = Path(path)
    if path.suffix.lower() != ".xlsx":
        raise StoreError("请选择扩展名为 .xlsx 的 Excel 工作簿。")
    return path


def export_users(path, users=None):
    """users 为 None 时只写可填写的表头。空用户库导出时仍保留 ID 列。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    target = _xlsx(path)
    book = Workbook()
    sheet = book.active
    sheet.title = "用户信息"
    sheet.freeze_panes = "A2"
    sheet.sheet_view.zoomScale = 100
    columns = COLUMNS[1:] if users is None else COLUMNS
    if users is not None:
        sheet.sheet_view.showGridLines = True
    # Excel 的填充色会遮住默认网格线，仅在有底色的单元格上补同色细线。
    line = Side(style="thin", color="D4D4D4")
    grid = Border(left=line, right=line, top=line, bottom=line)
    header_font = Font(name="Microsoft YaHei UI", size=10, bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="146D56")
    center = Alignment(horizontal="center", vertical="center")
    sheet.row_dimensions[1].height = 24
    for index, (key, title, width) in enumerate(columns, 1):
        col = sheet.column_dimensions[get_column_letter(index)]
        col.width = width
        col.number_format = "#,##0.00" if key == "balance" else "@"
        cell = sheet.cell(1, index, title)
        cell.font, cell.fill, cell.alignment = header_font, header_fill, center
        if users is not None:
            cell.border = grid

    body_font = Font(name="Microsoft YaHei UI", size=10)
    stripe = PatternFill("solid", fgColor="F0F6F4")
    left = Alignment(horizontal="left", vertical="center", wrap_text=True, indent=1)
    right = Alignment(horizontal="right", vertical="center", indent=1)
    for row_no, user in enumerate(users or (), 2):
        for index, (key, _, _) in enumerate(columns, 1):
            cell = sheet.cell(row_no, index)
            cell.font = body_font
            if row_no % 2:
                cell.fill = stripe
                cell.border = grid
            if key == "balance":
                cell.value = Decimal(money(user[key]))
                cell.number_format = "#,##0.00"
                cell.alignment = right
            else:
                # 账号含前导零或资料以等号开头时，也一律保存为普通文本。
                cell.value = str(user[key])
                cell.data_type = "s"
                cell.number_format = "@"
                cell.alignment = left
    if users:
        sheet.auto_filter.ref = sheet.dimensions
    sheet.print_title_rows = "1:1"
    sheet.page_setup.orientation = "landscape"
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    # 先在目标目录写好临时文件。取消、文件被占用或保存失败时保留原文件。
    with NamedTemporaryFile(dir=target.parent, suffix=".xlsx", delete=False) as temp:
        pending = Path(temp.name)
    try:
        book.save(pending)
        pending.replace(target)
    finally:
        pending.unlink(missing_ok=True)


def _headers(row):
    fields = {title: key for key, title, _ in COLUMNS}
    fields.update({"账号": "account", "账号名": "account", "余额": "balance", "余额（元）": "balance",
                   "钱包余额": "balance", "简介": "bio"})
    columns = {}
    for index, cell in enumerate(row):
        name = str(cell.value or "").strip().replace("(元)", "（元）")
        key = fields.get(name)
        if key is None or key == "id":
            continue
        if key in columns:
            raise StoreError(f"表头中“{name}”列重复，请检查第 1 行。")
        columns[key] = index
    if "account" not in columns:
        raise StoreError("第 1 行缺少“登录账号”列，请使用下载的模板或导出的用户数据。")
    return columns


def _text(row, columns, key):
    index = columns.get(key)
    if index is None or index >= len(row):
        return ""
    cell = row[index]
    if cell.value is None:
        return ""
    if cell.data_type in ("f", "e"):
        raise StoreError("请填写实际内容，不要使用公式或 Excel 错误值")
    value = cell.value
    if type(value) not in (str, int, float):
        raise StoreError("请检查单元格类型，账号请设为文本格式")
    if key == "account" and type(value) is not str:
        if abs(value) >= 10**15 or int(value) != value:
            raise StoreError("请将账号列设为文本格式后重新填写账号")
        value = int(value)
    return str(value)


def _read_rows(path, known, result):
    from openpyxl import load_workbook

    records = []
    with path.open("rb") as stream, closing(
            load_workbook(stream, read_only=True, data_only=False, keep_links=False)) as book:
        if not book.worksheets:
            raise StoreError("文件中没有可读取的工作表。")
        sheet = book.worksheets[0]
        # 某些软件保存的使用区域会包含整列空白，按实际写入的行读取。
        sheet.reset_dimensions()
        rows = iter(sheet.rows)
        columns = _headers(next(rows, ()))
        for number, row in enumerate(rows, 2):
            if not any(cell.value is not None for cell in row):
                continue
            try:
                account = _text(row, columns, "account").strip()
                if not account:
                    result.blank += 1
                    continue
                if account in known:
                    result.duplicates += 1
                    continue
                amount = _text(row, columns, "balance").strip() or "0"
                user = dict(account=account,
                            nickname=_text(row, columns, "nickname").strip() or account,
                            balance=parse_money(amount, allow_zero=True),
                            bio=_text(row, columns, "bio"), avatar="")
                records.append((number, user))
            except StoreError as exc:
                result.errors.append((number, str(exc)))
    return records


def import_users(path, store):
    """完整读完工作表后才写库，坏文件不产生部分导入。"""
    path = _xlsx(path)
    result = ImportResult()
    known = store.user_accounts()
    try:
        records = _read_rows(path, known, result)
    except (StoreError, OSError, ImportError):
        raise
    except Exception as exc:
        raise StoreError("无法读取工作簿，请确认文件未损坏、未加密，并另存为 .xlsx 后重试。") from exc
    result.inserted, duplicates, errors = store.import_users(records, INITIAL_PASSWORD)
    result.duplicates += duplicates
    result.errors = sorted(result.errors + errors)
    return result


def excel_task(action, path, database):
    """工作线程使用独立的 SQLite 连接，不在 Tk 主线程批量计算密码。"""
    if action == "下载模板":
        export_users(path)
        return "模板已保存。请从第 2 行填写登录账号，其他列可留空。"
    with closing(Store(database)) as store:
        if action == "导出数据":
            users = store.users()
            export_users(path, users)
            return f"已导出全部 {len(users)} 个用户的资料，不含头像和密码。"
        if action == "导入数据":
            return import_users(path, store).summary()
    raise ValueError(action)
