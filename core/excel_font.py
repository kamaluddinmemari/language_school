"""یکسان‌کردن ظاهر فایل‌های اکسل خروجی: فونت وزیرمتن، مجموعه‌نویسهٔ عربی/فارسی و رنگ مشکی."""
from copy import copy

from openpyxl.styles import PatternFill

EXCEL_FONT_NAME = 'Vazirmatn'
ARABIC_CHARSET = 178  # مجموعه‌نویسهٔ عربی/فارسی در اکسل
DARK_HEADER_FILL = '155E75'  # سرستون تیره‌ی قالب؛ با متن مشکی ناخوانا می‌شد
LIGHT_HEADER_FILL = 'CFE8E5'
_PERSIAN_DIGITS = str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹')


def apply_excel_font(workbook, name=EXCEL_FONT_NAME, persian_digits=False):
    """فونت همهٔ سلول‌ها را وزیرمتن و مشکی می‌کند (اندازه و پررنگی و ... می‌ماند).
    persian_digits=True: رقم‌های متن‌های سلول‌ها فارسی می‌شود (عددها و فرمول‌ها دست نمی‌خورند)."""
    cache = {}
    light = PatternFill('solid', fgColor=LIGHT_HEADER_FILL)
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                font = cell.font
                key = id(font)
                if key not in cache:
                    new = copy(font)
                    new.name = name
                    new.charset = ARABIC_CHARSET
                    new.color = 'FF000000'
                    cache[key] = new
                cell.font = cache[key]
                fill = cell.fill
                if fill is not None and fill.fill_type == 'solid' and str(fill.fgColor.rgb or '').upper().endswith(DARK_HEADER_FILL):
                    cell.fill = light
                if persian_digits and cell.data_type == 's' and isinstance(cell.value, str) and not cell.value.startswith('='):
                    cell.value = cell.value.translate(_PERSIAN_DIGITS)
    return workbook
