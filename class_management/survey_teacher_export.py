"""فایل اکسل قابل ارسال برای استاد، با قالب استاندارد safir-survey-template-fa.xlsx."""
import re
import zipfile
from collections import defaultdict
from copy import copy
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from core.excel_font import apply_excel_font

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
        values.append(round(yes / (yes + no), 4) if yes + no else None)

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

    apply_excel_font(workbook)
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


def _collect(responses, question_by_id, column_ids):
    """شمارش بله/خیر هر سؤال، رضایت کلی و نظرهای متنی برای یک گروه پاسخ."""
    counts = defaultdict(lambda: [0, 0])
    notes = []
    yes_total = answer_total = 0
    for item in responses:
        for question_id, value in (item.answers or {}).items():
            question = question_by_id.get(str(question_id))
            if question and question.is_feedback:
                note = value.get('note', '').strip() if isinstance(value, dict) else ''
                if note:
                    notes.append(item)
                    notes[-1] = (item, note)
                continue
            answer = _answer_of(value)
            if not answer:
                continue
            answer_total += 1
            yes_total += answer == 'yes'
            if str(question_id) in column_ids:
                counts[str(question_id)][0 if answer == 'yes' else 1] += 1
    return counts, yes_total, answer_total, [n for n in notes if isinstance(n, tuple)]


def build_combined_workbook(teacher_rows, term_code, questions, age_of):
    """یک اکسل برای همهٔ استادان با چند برگهٔ تجمیعی جدا؛ در همهٔ برگه‌ها هر ردیف نام استاد را دارد.
    برگه‌ها: ۱) کل، ۲) هر ردهٔ سنی (کودک/نوجوان/بزرگسال)، ۳) به تفکیک سطح، ۴) انتقاد و پیشنهادها.
    teacher_rows: فهرست (نام استاد، شناسه، پاسخ‌های تکمیل‌شده)."""
    question_by_id = {str(q.id): q for q in questions}
    workbook = load_workbook(TEMPLATE_PATH)
    first = workbook.worksheets[0]
    header_style, fixed_style, text_style, percent_style = (copy(first['A1']), copy(first['A2']), copy(first['B2']), copy(first['E2']))
    first.delete_rows(1, first.max_row)
    first.delete_cols(1, first.max_column)
    first.column_dimensions.clear()

    def question_columns(ages):
        return sorted(
            (q for q in questions if q.age_group in ages and not q.is_feedback),
            key=lambda q: (AGE_ORDER.index(q.age_group), q.sort_order, q.id),
        )

    def write_sheet(sheet, title, fixed_headers, rows, columns, merge_by_text=False):
        """rows: فهرست (مقادیر ثابت، پاسخ‌ها[، پررنگ]).
        merge_by_text=True: سؤال‌های هم‌متنِ ردهٔ سنی‌های مختلف یک ستون می‌شوند (برای هر سؤال فقط یک درصد)."""
        sheet.title = title[:31]
        column_ids = {str(q.id) for q in columns}
        groups = {}
        for question in columns:
            if merge_by_text:
                key, head_text = question.text, question.text
            else:
                suffix = f' ({AGE_LABELS[question.age_group]})' if question.age_group in AGE_LABELS else ''
                key, head_text = question.id, f'{question.text}{suffix}'
            groups.setdefault(key, {'head': head_text, 'ids': []})['ids'].append(str(question.id))
        headers = list(fixed_headers) + ['تعداد افراد نظرسنجی\u200cشده', 'رضایت کلی [درصد]']
        headers += [f"{group['head']} [درصد]" for group in groups.values()]
        fixed_count = len(fixed_headers)
        for column, header in enumerate(headers, start=1):
            head = sheet.cell(row=1, column=column, value=header)
            _style(head, header_style)
            head.data_type = 's'
            sheet.column_dimensions[get_column_letter(column)].width = 34 if column > fixed_count + 1 else (26 if column <= fixed_count else 22)
        row_number = 1
        for row_item in rows:
            fixed_values, responses = row_item[0], row_item[1]
            bold = len(row_item) > 2 and row_item[2]
            counts, yes_total, answer_total, _notes = _collect(responses, question_by_id, column_ids)
            values = list(fixed_values) + [len(responses), round(yes_total / answer_total, 4) if answer_total else None]
            for group in groups.values():
                yes = sum(counts[qid][0] for qid in group['ids'])
                no = sum(counts[qid][1] for qid in group['ids'])
                values.append(round(yes / (yes + no), 4) if yes + no else None)
            row_number += 1
            for column, value in enumerate(values, start=1):
                cell = sheet.cell(row=row_number, column=column, value=value)
                is_percent = column > fixed_count + 1
                _style(cell, percent_style if (is_percent or column == fixed_count + 2) else (fixed_style if column == 1 else text_style))
                if column >= fixed_count + 2:
                    cell.number_format = '0%' if column > fixed_count + 1 else 'General'
                elif isinstance(value, str):
                    cell.data_type = 's'
                if bold:
                    bold_font = copy(cell.font)
                    bold_font.bold = True
                    cell.font = bold_font
            sheet.row_dimensions[row_number].height = 34
        sheet.row_dimensions[1].height = 62
        sheet.auto_filter.ref = f'A1:{get_column_letter(len(headers))}{max(row_number, 2)}'
        sheet.freeze_panes = 'B2'
        sheet.page_setup.orientation = 'landscape'
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.sheet_view.rightToLeft = True
        sheet.sheet_view.topLeftCell = 'A1'
        for selection in sheet.sheet_view.selection:
            selection.activeCell = 'A2'
            selection.sqref = 'A2'

    all_ages = {'all'}
    for _n, _i, responses in teacher_rows:
        all_ages |= {age_of(item) for item in responses}

    # برگهٔ ۱: ستون اول نام استاد؛ هر استاد یک ردیف، برای هر سؤال فقط یک درصد (میانگین وزنی همهٔ نظرسنجی‌های او)
    # و یک رضایت کلی؛ ردیف اول تجمیع همهٔ استادان
    everyone = [item for _n, _i, part in teacher_rows for item in part]
    first_rows = [(('همه استادان (تجمیعی)',), everyone, True)]
    for name, tid, responses in teacher_rows:
        first_rows.append(((name,), responses))
    write_sheet(first, 'تجمیعی همه استادان', ['نام استاد'], first_rows, question_columns(all_ages), merge_by_text=True)

    # برگه‌های ردهٔ سنی
    for age_key in ('kids', 'teen', 'adult'):
        rows = []
        for name, tid, responses in teacher_rows:
            part = [item for item in responses if age_of(item) == age_key]
            if part:
                rows.append(((name, str(tid or ''), term_code), part))
        if rows:
            write_sheet(workbook.create_sheet(), f'رده {AGE_LABELS[age_key]}', ['نام استاد', 'شناسه استاد', 'شماره ترم'],
                        rows, question_columns({'all', age_key}))

    # برگهٔ تفکیک سطح (استاد × سطح)
    level_rows = []
    for name, tid, responses in teacher_rows:
        by_level = defaultdict(list)
        for item in responses:
            by_level[item.class_slot.assigned_level or 'بدون سطح'].append(item)
        for level, part in sorted(by_level.items()):
            level_rows.append(((name, level, term_code), part))
    if level_rows:
        write_sheet(workbook.create_sheet(), 'به تفکیک سطح', ['نام استاد', 'سطح کلاس', 'شماره ترم'], level_rows, question_columns(all_ages))

    # برگهٔ نظرها
    feedback_sheet = workbook.create_sheet('انتقاد و پیشنهادها')
    feedback_sheet.append(['نام استاد', 'سطح', 'شماره کلاس', 'نظر ثبت‌شده'])
    for name, _tid, responses in teacher_rows:
        _c, _y, _a, notes = _collect(responses, question_by_id, set())
        for item, note in notes:
            feedback_sheet.append([name, item.class_slot.assigned_level or 'بدون سطح', str(item.class_slot.number or ''), note])
    feedback_sheet.sheet_view.rightToLeft = True
    feedback_sheet.page_setup.orientation = 'landscape'
    feedback_sheet.page_setup.fitToWidth = 1
    feedback_sheet.page_setup.fitToHeight = 0
    feedback_sheet.sheet_properties.pageSetUpPr.fitToPage = True
    for letter, width in (('A', 24), ('B', 24), ('C', 16), ('D', 80)):
        feedback_sheet.column_dimensions[letter].width = width

    # برگهٔ راهنمای قالب برای فایل تجمیعی لازم نیست
    for sheet in list(workbook.worksheets):
        if sheet.title == 'راهنما':
            workbook.remove(sheet)

    apply_excel_font(workbook, persian_digits=True)
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
