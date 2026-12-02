"""فایل اکسل قابل ارسال برای استاد، با قالب استاندارد safir-survey-template-fa.xlsx."""
import re
import zipfile
from collections import defaultdict
from copy import copy
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

TEMPLATE_PATH = Path(__file__).resolve().parent / 'survey_templates' / 'safir-survey-template-fa.xlsx'
AGE_ORDER = ('all', 'kids', 'teen', 'adult')
AGE_LABELS = {'kids': 'کودک', 'teen': 'نوجوان', 'adult': 'بزرگسال'}
FIXED_HEADERS = ['شناسه استاد', 'نام استاد', 'شماره ترم', 'تعداد کل افراد نظرسنجی\u200cشده', 'رضایت کلی [درصد]']


def _answer_of(value):
    answer = value.get('answer') if isinstance(value, dict) else value
    return answer if answer in ('yes', 'no') else None


def _style(target, source):
    for attr in ('font', 'fill', 'border', 'alignment', 'protection'):
        setattr(target, attr, copy(getattr(source, attr)))


def safe_filename(name):
    return re.sub(r'[\\/:*?"<>|\r\n]+', ' ', name).strip() or 'استاد'


def build_teacher_workbook(teacher_name, teacher_id, term_code, responses, questions, age_of):
    """responses: پاسخ‌های تکمیل‌شدهٔ همین استاد؛ questions: پرسش‌های فعال؛ age_of: تابع ردهٔ سنی هر پاسخ."""
    ages = {'all'} | {age_of(item) for item in responses}
    columns = sorted(
        (q for q in questions if q.age_group in ages and not q.is_feedback),
        key=lambda q: (AGE_ORDER.index(q.age_group), q.sort_order, q.id),
    )
    counts = defaultdict(lambda: [0, 0])  # question_id -> [بله, خیر]
    feedback_comments = []
    yes_total = answer_total = 0
    column_ids = {str(q.id) for q in columns}
    for item in responses:
        for question_id, value in (item.answers or {}).items():
            question = next((q for q in questions if str(q.id) == str(question_id)), None)
            if question and question.is_feedback:
                note = value.get('note', '').strip() if isinstance(value, dict) else ''
                if note:
                    feedback_comments.append((item.class_slot.assigned_level or 'بدون سطح', str(item.class_slot.number or ''), note))
                continue
            answer = _answer_of(value)
            if not answer:
                continue
            # رضایت کلی مثل گزارش استادان از همهٔ پاسخ‌های بله/خیر محاسبه می‌شود
            answer_total += 1
            yes_total += answer == 'yes'
            if str(question_id) in column_ids:
                counts[str(question_id)][0 if answer == 'yes' else 1] += 1

    workbook = load_workbook(TEMPLATE_PATH)
    sheet = workbook.worksheets[0]
    header_style, fixed_style, text_style, percent_style = (copy(sheet['A1']), copy(sheet['A2']), copy(sheet['B2']), copy(sheet['E2']))
    sheet.delete_rows(1, sheet.max_row)
    sheet.delete_cols(1, sheet.max_column)
    sheet.column_dimensions.clear()

    headers = list(FIXED_HEADERS)
    values = [str(teacher_id or ''), teacher_name, term_code, len(responses),
              yes_total / answer_total if answer_total else None]
    for question in columns:
        suffix = f' ({AGE_LABELS[question.age_group]})' if question.age_group in AGE_LABELS else ''
        headers.append(f'{question.text}{suffix} [درصد]')
        yes, no = counts[str(question.id)]
        values.append(yes / (yes + no) if yes + no else None)

    for column, (header, value) in enumerate(zip(headers, values), start=1):
        head = sheet.cell(row=1, column=column, value=header)
        _style(head, header_style)
        head.data_type = 's'
        cell = sheet.cell(row=2, column=column, value=value)
        is_percent = column >= 5
        _style(cell, percent_style if is_percent else (fixed_style if column in (1, 3) else text_style))
        if is_percent:
            cell.number_format = '0%'
        elif isinstance(value, str):
            cell.data_type = 's'  # نام‌هایی که با = شروع شوند فرمول نشوند
        sheet.column_dimensions[get_column_letter(column)].width = 34 if column > 5 else (18, 24, 18, 32, 23)[column - 1]
    sheet.row_dimensions[1].height = 62
    sheet.row_dimensions[2].height = 34
    sheet.auto_filter.ref = f'A1:{get_column_letter(len(headers))}2'
    sheet.freeze_panes = 'A2'
    sheet.page_setup.orientation = 'landscape'
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.sheet_view.rightToLeft = True
    sheet.sheet_view.selection[0].activeCell = 'A2'
    sheet.sheet_view.selection[0].sqref = 'A2'
    sheet.sheet_view.topLeftCell = 'A1'

    feedback_sheet = workbook.create_sheet('انتقاد و پیشنهادها')
    feedback_sheet.append(['سطح', 'شماره کلاس', 'نظر ثبت‌شده'])
    for level, class_number, note in feedback_comments:
        feedback_sheet.append([level, class_number, note])
    feedback_sheet.sheet_view.rightToLeft = True
    feedback_sheet.page_setup.orientation = 'landscape'
    feedback_sheet.page_setup.fitToWidth = 1
    feedback_sheet.page_setup.fitToHeight = 0
    feedback_sheet.sheet_properties.pageSetUpPr.fitToPage = True
    feedback_sheet.column_dimensions['A'].width = 24
    feedback_sheet.column_dimensions['B'].width = 16
    feedback_sheet.column_dimensions['C'].width = 80

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def zip_files(files):
    buffer = BytesIO()
    used = set()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, content in files:
            candidate, index = f'{safe_filename(name)}.xlsx', 2
            while candidate in used:
                candidate, index = f'{safe_filename(name)} ({index}).xlsx', index + 1
            used.add(candidate)
            archive.writestr(candidate, content)
    return buffer.getvalue()
