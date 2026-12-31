"""
استخراج ریزشی از مقایسه‌ی اکسلِ دو ترم متوالی.

  ۱) parse   : یک اکسل (با همان بازه‌ی ستون/سطرِ «ورود دانش‌آموزان از Excel» کلاس) خوانده و نرمال می‌شود.
  ۲) compute : لیست ترم اول − لیست ترم دوم = ریزشی‌ها (بر پایه‌ی کد ملی؛ در نبود کد ملی معتبر: موبایل، بعد نام کامل).
  ۳) commit  : اگر دو ترم «ترم اخیر و ترم قبلش» باشند، ریزشی‌ها مستقیم وارد «ثبت‌نام‌نشده‌ها» (با برچسب) می‌شوند؛
               در غیر این صورت به بخش «ریزشی‌ها» می‌روند.
"""
import json
import re

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.menu_permissions import can_edit_menu
from .models import ClassSlotEnrollment, DropoutExtractFollowUp, DropoutExtractList, DropoutExtractReference, Term
from .views import ClassSlotExcelImportView
from .teacher_status import teacher_display as _teacher_display

_COLUMN_RE = re.compile(r'^[A-Z]{1,2}$')
_DEFAULT_COLUMNS = {
    'first_name_start_column': 'N', 'first_name_end_column': 'U',
    'last_name_start_column': 'N', 'last_name_end_column': 'U',
    'national_code_start_column': 'K', 'national_code_end_column': 'M',
    'phone_start_column': 'A', 'phone_end_column': 'D',
}


def _digits(value):
    return ClassSlotExcelImportView._national_code_key(value)


def _ordered_terms():
    return list(Term.objects.order_by('year', 'term_number', 'id'))


def _term_pair(term1_id, term2_id):
    """(term1, term2, error, is_recent_pair). term1 باید ترمِ قبل و بلافاصله‌ی ترم2 باشد."""
    terms = _ordered_terms()
    position = {term.id: index for index, term in enumerate(terms)}
    try:
        term1_id, term2_id = int(term1_id), int(term2_id)
    except (TypeError, ValueError):
        return None, None, 'ترم اول و ترم دوم را انتخاب کنید', False
    if term1_id not in position or term2_id not in position:
        return None, None, 'ترم انتخاب‌شده پیدا نشد', False
    if term1_id == term2_id:
        return None, None, 'ترم اول و دوم باید متفاوت باشند', False
    if position[term2_id] - position[term1_id] != 1:
        return None, None, 'دو ترم باید متوالی باشند؛ ترم اول همان ترمِ بلافاصله قبل از ترم دوم است', False
    is_recent = position[term2_id] == len(terms) - 1
    return terms[position[term1_id]], terms[position[term2_id]], '', is_recent


def _person_keys(row):
    keys = []
    code = _digits(row.get('national_code'))
    if len(code) == 10:
        keys.append(f'nc:{code}')
    phone = _digits(row.get('phone'))
    if len(phone) == 10 and phone.startswith('9'):
        phone = '0' + phone
    if len(phone) == 11:
        keys.append(f'ph:{phone}')
    name = ' '.join(f"{row.get('first_name', '')} {row.get('last_name', '')}".split()).casefold()
    if name:
        keys.append(f'nm:{name}')
    return keys


def _single_term(term_id):
    """(term, error, is_latest) برای حالت «همه‌ی دانش‌آموزان ثبت‌شده در برابر یک ترم»."""
    terms = _ordered_terms()
    try:
        term = next(t for t in terms if t.id == int(term_id))
    except (StopIteration, TypeError, ValueError):
        return None, 'ترم انتخاب‌شده پیدا نشد', False
    return term, '', terms[-1].id == term.id


def _valid_code(value):
    code = _digits(value)
    return code if len(code) == 10 else ''


def _db_rows(term_ids):
    """لیست دانش‌آموزان با ثبت‌نام قطعی در ترم(های) داده‌شده، از خود سامانه."""
    rows = {}
    qs = ClassSlotEnrollment.objects.filter(
        class_slot__term_id__in=term_ids, student__role='student', payment_verified=True,
    ).exclude(is_carryover=True, carryover_confirmed=False).select_related('student')
    for enrollment in qs:
        student = enrollment.student
        rows[student.id] = {'first_name': student.first_name, 'last_name': student.last_name,
                            'national_code': student.national_code or '', 'phone': student.phone or ''}
    return list(rows.values())


def _all_student_rows():
    """کل دانش‌آموزان ثبت‌شده در بخش «اطلاعات دانش‌آموزان» (بدون نیاز به ثبت‌نام ترمی)."""
    from django.contrib.auth import get_user_model
    User = get_user_model()
    return [{
        'first_name': u.first_name, 'last_name': u.last_name, 'national_code': u.national_code or '',
        'phone': u.phone or '', 'level_fallback': u.language_level or '',
    } for u in User.objects.filter(role='student')]


def _enrollment_info(codes, term_ids):
    """برای هر کد ملی، آخرین ثبت‌نام قطعی در `term_ids`: سطح، روز، ساعت، استاد، شماره کلاس و ترم."""
    if not codes:
        return {}
    position = {t.id: i for i, t in enumerate(_ordered_terms())}
    best = {}
    qs = ClassSlotEnrollment.objects.filter(
        class_slot__term_id__in=term_ids, student__national_code__in=list(codes), payment_verified=True,
    ).exclude(is_carryover=True, carryover_confirmed=False).select_related('student', 'class_slot', 'class_slot__term')
    for enrollment in qs:
        code = _valid_code(enrollment.student.national_code)
        current = best.get(code)
        if not current or position.get(enrollment.class_slot.term_id, 0) > position.get(current.class_slot.term_id, 0):
            best[code] = enrollment
    info = {}
    for code, enrollment in best.items():
        slot = enrollment.class_slot
        info[code] = {
            'level': slot.assigned_level or '', 'day': slot.day_type_display or '', 'time_slot': slot.time_slot or '',
            'teacher': slot.teacher_name or '', 'class_number': slot.number,
            'last_term_id': slot.term_id, 'last_term_title': slot.term.title,
        }
    return info


def _difference(a_rows, b_rows, info_term_ids):
    """
    ریزشی = کدهای ملیِ (غیرتکراری) لیست الف که در لیست ب نیستند.
    خروجی: (dropouts, skipped_no_code) — ردیف‌های بدون کد ملی معتبر قابل مقایسه نیستند و شمرده می‌شوند.
    """
    b_codes = {_valid_code(row.get('national_code')) for row in b_rows}
    b_codes.discard('')
    seen, skipped, candidates = set(), 0, []
    for row in a_rows:
        code = _valid_code(row.get('national_code'))
        if not code:
            skipped += 1
            continue
        if code in seen or code in b_codes:
            continue
        seen.add(code)
        candidates.append((code, row))
    info = _enrollment_info({c for c, _ in candidates}, info_term_ids)
    dropouts = []
    for code, row in candidates:
        extra = info.get(code, {})
        phone = _digits(row.get('phone'))
        if len(phone) == 10 and phone.startswith('9'):
            phone = '0' + phone
        dropouts.append({
            'key': code, 'row_number': code,
            'first_name': str(row.get('first_name') or '').strip(), 'last_name': str(row.get('last_name') or '').strip(),
            'national_code': code, 'phone': phone,
            'level': extra.get('level', '') or str(row.get('level_fallback') or ''), 'day': extra.get('day', ''), 'time_slot': extra.get('time_slot', ''),
            'teacher': extra.get('teacher', ''), 'class_number': extra.get('class_number'),
            'last_term_id': extra.get('last_term_id'), 'last_term_title': extra.get('last_term_title', ''),
        })
    dropouts.sort(key=lambda r: (r['level'], r['last_name'], r['first_name']))
    return dropouts, skipped


class DropoutExtractParseView(APIView):
    """POST (multipart): خواندن یک اکسل با همان پارامترهای ورود دانش‌آموزان کلاس؛ خروجی: سطرهای نرمال‌شده."""
    parser_classes = [MultiPartParser, FormParser]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        uploaded = request.FILES.get('file')
        if not uploaded:
            return Response({'error': 'فایل Excel را انتخاب کنید'}, status=status.HTTP_400_BAD_REQUEST)
        columns = {}
        for key, default in _DEFAULT_COLUMNS.items():
            value = str(request.data.get(key) or default).strip().upper()
            if not _COLUMN_RE.match(value):
                return Response({'error': 'بازه‌های ستون را به‌درستی انتخاب کنید'}, status=status.HTTP_400_BAD_REQUEST)
            columns[key] = ClassSlotExcelImportView._excel_column_index(value)
        pairs = [('first_name_start_column', 'first_name_end_column'), ('last_name_start_column', 'last_name_end_column'),
                 ('national_code_start_column', 'national_code_end_column'), ('phone_start_column', 'phone_end_column')]
        if any(columns[a] > columns[b] for a, b in pairs):
            return Response({'error': 'ستون «از» باید قبل از ستون «تا» باشد'}, status=status.HTTP_400_BAD_REQUEST)
        ranges = [(columns[a], columns[b]) for a, b in pairs]
        same_full_name = ranges[0] == ranges[1]
        for i, (s1, e1) in enumerate(ranges):
            for j in range(i + 1, len(ranges)):
                s2, e2 = ranges[j]
                if s1 <= e2 and s2 <= e1 and not (i == 0 and j == 1 and same_full_name):
                    return Response({'error': 'بازه‌های نام، نام خانوادگی، کد ملی و شمارهٔ همراه نباید هم‌پوشانی داشته باشند'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            start_row = int(request.data.get('start_row') or 14)
            end_row = int(request.data.get('end_row') or 0)
        except (TypeError, ValueError):
            return Response({'error': 'شمارهٔ سطر شروع و پایان را وارد کنید'}, status=status.HTTP_400_BAD_REQUEST)
        if start_row < 1 or end_row < start_row:
            return Response({'error': 'بازهٔ سطرها معتبر نیست'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            from accounts.views import _load_excel_rows
            sheet_rows = _load_excel_rows(uploaded)
        except Exception as exc:
            return Response({'error': str(exc) or 'خواندن فایل Excel انجام نشد'}, status=status.HTTP_400_BAD_REQUEST)
        if start_row > len(sheet_rows):
            return Response({'error': f'فایل فقط {len(sheet_rows)} سطر قابل‌خواندن دارد'}, status=status.HTTP_400_BAD_REQUEST)
        actual_end = min(end_row, len(sheet_rows))

        def join_range(values, start, end):
            parts = []
            for index in range(start, end + 1):
                value = values[index] if index < len(values) else ''
                text = str(value).strip() if value is not None else ''
                if text:
                    parts.append(text)
            return ' '.join(parts)

        rows = []
        for row_number in range(start_row, actual_end + 1):
            values = sheet_rows[row_number - 1] or ()
            if same_full_name:
                parts = join_range(values, *ranges[0]).split()
                first_name, last_name = (parts[0] if parts else ''), ' '.join(parts[1:])
            else:
                first_name, last_name = join_range(values, *ranges[0]), join_range(values, *ranges[1])
            national_code = _digits(join_range(values, *ranges[2]))
            phone = _digits(join_range(values, *ranges[3]))
            if len(phone) == 10 and phone.startswith('9'):
                phone = '0' + phone
            if not (first_name or last_name or national_code or phone):
                continue
            rows.append({'row_number': row_number, 'first_name': first_name, 'last_name': last_name,
                         'national_code': national_code, 'phone': phone})
        return Response({'rows': rows, 'count': len(rows), 'selected_range': {'start': start_row, 'end': actual_end}})


class DropoutExtractComputeView(APIView):
    """
    POST (json). هر دو لیست می‌توانند «از سامانه» یا «از اکسل» باشند:
      mode = 'pair'        : term1_id, term2_id, a_source('db'|'excel'), a_rows, b_source, b_rows
      mode = 'all_vs_term' : term_id,  a_source (کل دانش‌آموزان ثبت‌شده)، a_rows, b_source, b_rows
    لیست الف منهای لیست ب بر پایه‌ی کد ملی = ریزشی‌ها.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        mode = request.data.get('mode') or 'pair'
        a_source, b_source = request.data.get('a_source') or 'db', request.data.get('b_source') or 'db'
        if a_source not in ('db', 'excel') or b_source not in ('db', 'excel'):
            return Response({'error': 'منبع داده نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        terms = _ordered_terms()
        position = {t.id: i for i, t in enumerate(terms)}
        if mode == 'all_vs_term':
            term2, error, is_recent = _single_term(request.data.get('term_id'))
            term1 = None
        elif a_source == 'excel' and not request.data.get('term1_id'):
            term1, term2, error, is_recent = None, None, '', False
            try:
                term2 = next(t for t in terms if t.id == int(request.data.get('term2_id')))
                is_recent = bool(terms and terms[-1].id == term2.id)
            except (StopIteration, TypeError, ValueError):
                error = 'ترم دوم را انتخاب کنید'
        else:
            term1, term2, error, is_recent = _term_pair(request.data.get('term1_id'), request.data.get('term2_id'))
        if error:
            return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)

        def side_rows(source, rows, db_term_ids, label, all_students=False):
            if source == 'excel':
                if not isinstance(rows, list) or not rows:
                    return None, f'اکسل «{label}» باید خوانده شده باشد'
                return rows, ''
            if all_students:
                data = _all_student_rows()
                if not data:
                    return None, 'در بخش «اطلاعات دانش‌آموزان» دانش‌آموزی ثبت نشده است'
                return data, ''
            data = _db_rows(db_term_ids)
            if not data:
                total = ClassSlotEnrollment.objects.filter(class_slot__term_id__in=db_term_ids).count()
                hint = f' ({total} ثبت‌نام در انتظار تأیید پرداخت یا خاکستری هست که قطعی حساب نمی‌شود)' if total else ''
                return None, f'در سامانه برای «{label}» ثبت‌نام قطعی‌ای پیدا نشد{hint}. اگر لیست این ترم را دارید، گزینهٔ «ورود از Excel» را انتخاب کنید.'
            return data, ''

        if mode == 'all_vs_term':
            earlier = [t.id for t in terms if position[t.id] < position[term2.id]]
            a_rows, err = side_rows(a_source, request.data.get('a_rows'), earlier, 'کل دانش‌آموزان ثبت‌شده', all_students=True)
            info_terms = earlier
            a_label = 'کل دانش‌آموزان ثبت‌شده (اطلاعات دانش‌آموزان)'
        else:
            a_rows, err = side_rows(a_source, request.data.get('a_rows'), [term1.id] if term1 else [], term1.title if term1 else 'اطلاعات ورودی از اکسل')
            info_terms = [term1.id] if term1 else [t.id for t in terms if position[t.id] < position[term2.id]]
            a_label = term1.title if term1 else 'اطلاعات ورودی از اکسل'
        if err:
            return Response({'error': err}, status=status.HTTP_400_BAD_REQUEST)
        b_rows, err = side_rows(b_source, request.data.get('b_rows'), [term2.id], term2.title)
        if err:
            return Response({'error': err}, status=status.HTTP_400_BAD_REQUEST)
        dropouts, skipped = _difference(a_rows, b_rows, info_terms)
        return Response({
            'mode': mode,
            'a': {'label': a_label, 'source': a_source, 'count': len(a_rows)},
            'b': {'label': term2.title, 'source': b_source, 'count': len(b_rows)},
            'term1': {'id': term1.id, 'title': term1.title} if term1 else None,
            'term2': {'id': term2.id, 'title': term2.title},
            'is_recent_pair': is_recent, 'dropouts': dropouts, 'dropout_count': len(dropouts),
            'skipped_no_national_code': skipped,
        })


class DropoutExtractCommitView(APIView):
    """POST (json): term1_id, term2_id, rows (ریزشی‌های انتخاب‌شده) — ثبت نهایی."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from accounts.services import sync_student_from_lead
        from leads.models import ExcelDropout, UnregisteredStudent, build_identity_key, build_person_key
        all_mode = request.data.get('mode') == 'all_vs_term'
        excel_source = request.data.get('a_source') == 'excel'
        ordered = _ordered_terms()
        terms_by_id = {t.id: t for t in ordered}
        previous_term = None
        if all_mode:
            term2, error, is_recent = _single_term(request.data.get('term_id'))
            term1 = None
            if term2:
                idx = [t.id for t in ordered].index(term2.id)
                previous_term = ordered[idx - 1] if idx > 0 else None
        elif excel_source and not request.data.get('term1_id'):
            term1 = None
            term2, error, is_recent = _single_term(request.data.get('term2_id'))
            if term2:
                idx = [t.id for t in ordered].index(term2.id)
                previous_term = ordered[idx - 1] if idx > 0 else None
        else:
            term1, term2, error, is_recent = _term_pair(request.data.get('term1_id'), request.data.get('term2_id'))
        if error:
            return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)
        rows = request.data.get('rows')
        if not isinstance(rows, list) or not rows:
            return Response({'error': 'حداقل یک نفر را انتخاب کنید'}, status=status.HTTP_400_BAD_REQUEST)
        if len(rows) > 3000:
            return Response({'error': 'در هر نوبت حداکثر ۳۰۰۰ نفر قابل ثبت است'}, status=status.HTTP_400_BAD_REQUEST)
        created = duplicates = failed = 0
        with transaction.atomic():
            for row in rows:
                first_name = str(row.get('first_name') or '').strip()
                last_name = str(row.get('last_name') or '').strip()
                national_code = _digits(row.get('national_code'))
                phone = _digits(row.get('phone'))
                if len(phone) == 10 and phone.startswith('9'):
                    phone = '0' + phone
                if not (first_name or last_name):
                    failed += 1
                    continue
                try:
                    student, _ = sync_student_from_lead(
                        first_name=first_name, last_name=last_name, phone=phone,
                        national_code=national_code if len(national_code) == 10 else '', language_level='',
                    )
                except Exception:
                    failed += 1
                    continue
                if not student:
                    failed += 1
                    continue
                row_term1 = (terms_by_id.get(int(row.get('last_term_id') or 0)) or previous_term) if all_mode or excel_source else term1
                if row_term1 and row_term1.id == term2.id:
                    failed += 1
                    continue
                last_enrollment = ClassSlotEnrollment.objects.filter(
                    student=student, class_slot__term=row_term1).select_related('class_slot').order_by('-created_at').first() if row_term1 else None
                level = (last_enrollment.class_slot.assigned_level if last_enrollment else '') or getattr(student, 'language_level', '') or ''
                if is_recent:
                    prefix = build_person_key(national_code, phone, first_name, last_name) + '|level:'
                    if UnregisteredStudent.objects.filter(term=term2, identity_key__startswith=prefix).exists():
                        duplicates += 1
                        continue
                    try:
                        with transaction.atomic():
                            UnregisteredStudent.objects.create(
                                first_name=first_name, last_name=last_name, class_level=level or 'نامشخص',
                                national_code=national_code, phone=phone, term=term2,
                                is_dropout=True, dropout_from_term=row_term1, submitted_by=request.user,
                                followup_category=UnregisteredStudent.FollowupCategory.DROPOUT,
                            )
                        created += 1
                    except IntegrityError:
                        duplicates += 1
                else:
                    _item, was_created = ExcelDropout.objects.get_or_create(
                        student=student, from_term=row_term1, to_term=term2,
                        defaults={'level': level, 'created_by': request.user},
                    )
                    created += 1 if was_created else 0
                    duplicates += 0 if was_created else 1
        destination = 'unregistered' if is_recent else 'dropouts'
        return Response({
            'created': created, 'duplicates': duplicates, 'failed': failed, 'destination': destination,
            'message': (f'{created} نفر به «ثبت‌نام‌نشده‌ها» (با برچسب ریزشی) اضافه شد — از همان‌جا می‌توانید در کلاس ثبتشان کنید یا حذفشان کنید.'
                        if is_recent else f'{created} نفر به بخش «ریزشی‌ها» منتقل شد.'),
        })


class DropoutExtractFollowUpView(APIView):
    """
    پیگیری لیست ریزشی‌ها (ارجاع به کارمند، چک‌مارک تماس، توضیحات).
    GET  ?term_id=&mode=  : وضعیت ذخیره‌شده‌ی همه‌ی افراد این ترم/حالت + فهرست کارمندان
    POST {term_id, mode, items:[{national_code, assigned_to?, contacted?, note?}]} : ذخیره‌ی جزئی (فقط فیلدهای ارسال‌شده)
    """
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _payload(item):
        return {
            'id': item.pk,
            'national_code': item.national_code,
            'assigned_to': item.assigned_to_id,
            'contacted': item.contacted,
            'no_answer': item.no_answer,
            'not_coming': item.not_coming,
            'in_class': item.in_class,
            'contacted_at': item.contacted_at.isoformat() if item.contacted_at else '',
            'note': item.note,
            'last_change_text': item.last_change_text,
            'last_change_at': item.last_change_at.isoformat() if item.last_change_at else '',
        }

    @staticmethod
    def _scope(data):
        """(term, mode, saved_list, error) — با list_id پیگیری مخصوص همان لیست ذخیره‌شده است، وگرنه بر پایه‌ی ترم و حالت."""
        list_id = data.get('list_id')
        if list_id not in (None, ''):
            try:
                saved = DropoutExtractList.objects.select_related('term').get(pk=int(list_id))
            except (DropoutExtractList.DoesNotExist, TypeError, ValueError):
                return None, None, None, 'لیست ذخیره‌شده پیدا نشد'
            return saved.term, saved.mode, saved, ''
        mode = data.get('mode') or 'pair'
        try:
            term = Term.objects.get(pk=int(data.get('term_id')))
        except (Term.DoesNotExist, TypeError, ValueError):
            return None, None, None, 'ترم پیدا نشد'
        return term, mode, None, ''

    def get(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        no_answer_for = request.query_params.get('no_answer_for')
        if no_answer_for:
            # همهٔ افرادی که پاسخگو نبودند، برای این کارمند (از همهٔ لیست‌های ذخیره‌شده)
            qs = DropoutExtractFollowUp.objects.filter(assigned_to_id=no_answer_for, no_answer=True).prefetch_related('saved_list').order_by('-contacted_at')
            term_id = request.query_params.get('term_id')
            if term_id:
                qs = qs.filter(term_id=term_id)
            people = []
            for item in qs:
                row = {}
                if item.saved_list_id:
                    from .dropout_reference import reference_rows
                    active_codes = {str(r.get('national_code')) for r in reference_rows(item.saved_list) if not r.get('is_confirmed')}
                    if str(item.national_code) not in active_codes:
                        continue
                    row = next((r for r in (item.saved_list.rows or []) if isinstance(r, dict) and str(r.get('key')) == str(item.national_code)), {}) or {}
                people.append({
                    'id': item.pk,
                    'national_code': item.national_code,
                    'saved_list_id': item.saved_list_id, 'term_id': item.term_id, 'mode': item.mode,
                    'first_name': row.get('first_name', ''), 'last_name': row.get('last_name', ''),
                    'phone': row.get('phone', ''), 'level': row.get('level', ''),
                    'teacher': row.get('teacher', ''), 'list_name': item.saved_list.name if item.saved_list_id else '',
                    'contacted': item.contacted, 'no_answer': item.no_answer, 'not_coming': item.not_coming,
                    'contacted_at': item.contacted_at.isoformat() if item.contacted_at else None,
                    'note': item.note,
                })
            return Response({'people': people})
        assigned = request.query_params.get('assigned_lists')
        if assigned:
            # لیست‌های ذخیره‌شده‌ای که ردیفی به این کارمند ارجاع شده است (بیشترین ردیف اول)
            from django.db.models import Count
            from leads.dropout_progress import active_codes, list_order
            qs = DropoutExtractFollowUp.objects.filter(assigned_to_id=assigned, saved_list__isnull=False)
            term_id = request.query_params.get('term_id')
            if term_id:
                qs = qs.filter(saved_list__term_id=term_id)
            active_pairs, modes = set(), {}
            for saved_id, saved_term_id in qs.values_list('saved_list_id', 'saved_list__term_id').distinct():
                saved = DropoutExtractList.objects.select_related('term').get(pk=saved_id)
                modes[saved_id] = saved.mode
                active_pairs.update((saved_id, code) for code in active_codes(saved))
            rows = []
            for saved_id, saved_name in qs.values_list('saved_list_id', 'saved_list__name').distinct():
                count = qs.filter(saved_list_id=saved_id, national_code__in=[code for pair_id, code in active_pairs if pair_id == saved_id]).count()
                if count:
                    rows.append({'saved_list_id': saved_id, 'saved_list__name': saved_name, 'n': count})
            rows.sort(key=lambda row: list_order(modes[row['saved_list_id']], row['n'], row['saved_list_id']))
            unsaved = DropoutExtractFollowUp.objects.filter(assigned_to_id=assigned, saved_list__isnull=True)
            if term_id:
                unsaved = unsaved.filter(term_id=term_id)
            unsaved = unsaved.values('term_id', 'mode').annotate(n=Count('id')).order_by('-n')
            payload_unsaved = [{'term_id': r['term_id'], 'mode': r['mode'], 'count': r['n']} for r in unsaved]
            return Response({'lists': [{'id': r['saved_list_id'], 'name': r['saved_list__name'], 'count': r['n']} for r in rows], 'unsaved': payload_unsaved})
        term, mode, saved, error = self._scope(request.query_params)
        if error:
            return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)
        from accounts.models import User
        staff = User.objects.filter(role__in=('admin', 'office', 'employee'), is_active=True).order_by('first_name', 'last_name')
        items = DropoutExtractFollowUp.objects.filter(saved_list=saved) if saved else DropoutExtractFollowUp.objects.filter(term=term, mode=mode, saved_list__isnull=True)
        if saved and request.query_params.get('include_registered') != '1':
            from leads.dropout_progress import active_codes
            items = items.filter(national_code__in=active_codes(saved))
        return Response({
            'items': {i.national_code: self._payload(i) for i in items},
            'staff': [{'id': u.id, 'name': (f'{u.first_name} {u.last_name}'.strip() or u.username)} for u in staff],
        })

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        term, mode, saved, error = self._scope(request.data)
        if error:
            return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)
        rows = request.data.get('items')
        if not isinstance(rows, list) or not rows:
            return Response({'error': 'موردی برای ذخیره ارسال نشده است'}, status=status.HTTP_400_BAD_REQUEST)
        if len(rows) > 3000:
            return Response({'error': 'در هر نوبت حداکثر ۳۰۰۰ مورد قابل ذخیره است'}, status=status.HTTP_400_BAD_REQUEST)
        from accounts.models import User
        staff_ids = set(User.objects.filter(role__in=('admin', 'office', 'employee'), is_active=True).values_list('id', flat=True))
        saved_result = {}
        active_saved_codes = None
        if saved:
            from .dropout_reference import reference_rows
            active_saved_codes = {str(row.get('national_code')) for row in reference_rows(saved) if not row.get('is_confirmed')}
        # در لیست‌های ذخیره‌شده، کلید ردیف می‌تواند کد ملی یا (برای افراد بدون کد ملی) شناسه‌ی داخلی «S…» باشد
        list_keys = {str(r.get('key')) for r in (saved.rows or [])} if saved else set()
        with transaction.atomic():
            for row in rows:
                raw_key = str(row.get('national_code') or '').strip()
                code = raw_key if raw_key in list_keys else _valid_code(raw_key)
                if not code:
                    continue
                if active_saved_codes is not None and code not in active_saved_codes:
                    continue
                item, _ = DropoutExtractFollowUp.objects.get_or_create(national_code=code, term=term, mode=mode, saved_list=saved)
                previous_assignee_id = item.assigned_to_id
                if 'assigned_to' in row:
                    value = row.get('assigned_to')
                    if value in (None, ''):
                        item.assigned_to_id = None
                    else:
                        try:
                            value = int(value)
                        except (TypeError, ValueError):
                            return Response({'error': 'کارمند نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
                        if value not in staff_ids:
                            return Response({'error': 'کارمند انتخاب‌شده معتبر نیست'}, status=status.HTTP_400_BAD_REQUEST)
                        item.assigned_to_id = value
                if 'contacted' in row or 'no_answer' in row:
                    if 'contacted' in row:
                        item.contacted = bool(row.get('contacted'))
                        if item.contacted:
                            item.no_answer = False
                    if 'no_answer' in row:
                        item.no_answer = bool(row.get('no_answer'))
                        if item.no_answer:
                            item.contacted = False
                    if item.contacted or item.no_answer:
                        item.contacted_at = timezone.now()
                    else:
                        item.contacted_at = None
                if 'not_coming' in row:
                    item.not_coming = bool(row.get('not_coming'))
                if 'in_class' in row:
                    item.in_class = bool(row.get('in_class'))
                    if item.in_class:
                        item.contacted = item.no_answer = item.not_coming = False
                        item.contacted_at = timezone.now()
                if 'note' in row:
                    item.note = str(row.get('note') or '')[:2000]
                state_changed = any(k in row for k in ('contacted', 'no_answer', 'not_coming', 'in_class'))
                if state_changed:  # تغییر مستقیم همین لیست؛ برچسبِ قبلیِ «از طرف دیگر» پاک می‌شود
                    item.last_change_at, item.last_change_text = None, ''
                item.updated_by = request.user
                item.save()
                new_try = bool(row.get('no_answer'))
                if new_try:
                    from leads.no_answer import record
                    record('consecutive-dropouts', item.pk, request.user)
                if state_changed:
                    from leads.followup_sync import sync_from_dropout
                    sync_from_dropout(item, saved, request.user, new_try=new_try)
                if 'assigned_to' in row:  # ارجاعِ بعد از تماس (یا تغییر پیگیر) هم به لیست بالا برسد
                    from leads.followup_sync import assign_from_dropout
                    assign_from_dropout(item, saved, previous_assignee_id)
                saved_result[code] = self._payload(item)
        return Response({'items': saved_result})


_LIST_ROW_KEYS = ('key', 'row_number', 'first_name', 'last_name', 'national_code', 'phone', 'level', 'day', 'time_slot',
                  'teacher', 'class_number', 'last_term_id', 'last_term_title', 'student_id')


class DropoutExtractReferenceView(APIView):
    """انتخاب یک آرشیو پیگیری به‌عنوان مرجع سراسریِ تمام ترم‌ها."""
    permission_classes = [IsAuthenticated]

    @staticmethod
    def allowed(user):
        return can_edit_menu(user, 'class-management')

    def get(self, request):
        if not self.allowed(request.user):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from .dropout_reference import get_dropout_reference, reference_anchor_term
        ref = get_dropout_reference(auto_select=True)
        candidates = []
        for item in DropoutExtractList.objects.select_related('term').order_by('-created_at', '-id')[:200]:
            if not item.rows:
                continue
            meta = item.meta if isinstance(item.meta, dict) else {}
            source = meta.get('a_source') or (meta.get('a') or {}).get('source') or ''
            candidates.append({'id': item.id, 'name': item.name, 'term_id': item.term_id,
                               'term_title': item.term.title, 'count': len(item.rows or []),
                               'created_at': item.created_at.isoformat(), 'source': source,
                               'is_excel_source': str(source).lower() == 'excel'})
        anchor = reference_anchor_term()
        return Response({'required': bool(anchor), 'anchor_term_id': anchor.id if anchor else None,
                         'selected_id': ref.saved_list_id if ref else None,
                         'selected_name': ref.saved_list.name if ref else '', 'candidates': candidates})

    def post(self, request):
        if not self.allowed(request.user):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            saved = DropoutExtractList.objects.select_related('term').get(pk=int(request.data.get('list_id')))
        except (DropoutExtractList.DoesNotExist, TypeError, ValueError):
            return Response({'error': 'آرشیو انتخاب‌شده معتبر نیست'}, status=status.HTTP_400_BAD_REQUEST)
        if not saved.rows:
            return Response({'error': 'یک آرشیو ذخیره‌شدهٔ دارای ردیف انتخاب کنید'}, status=status.HTTP_400_BAD_REQUEST)
        from .dropout_reference import reference_is_anchor
        if reference_is_anchor(saved.term):
            meta = saved.meta if isinstance(saved.meta, dict) else {}
            source = meta.get('a_source') or (meta.get('a') or {}).get('source') or ''
            if str(source).lower() != 'excel':
                return Response({'error': 'برای مرجع اولیهٔ ترم ۶، آرشیو ساخته‌شده از ورودی Excel را انتخاب کنید'}, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            # مرجع سراسری است: انتخاب تازه، انتخاب قبلی هر ترمی را جایگزین می‌کند.
            DropoutExtractReference.objects.all().delete()
            ref = DropoutExtractReference.objects.create(term=saved.term, saved_list=saved, scope='global', selected_by=request.user)
        return Response({'selected_id': ref.saved_list_id, 'selected_name': ref.saved_list.name,
                         'term_id': saved.term_id, 'term_title': saved.term.title,
                         'saved_count': len(ref.saved_list.rows or [])})


class DropoutExtractListView(APIView):
    """
    لیست‌های ریزشیِ ذخیره‌شده برای پیگیری.
    GET  : فهرست لیست‌ها (با آمار) | GET ?id=N : یک لیست کامل (ردیف‌ها + meta)
    POST {name, term_id, mode, meta, rows} : ذخیره‌ی لیست؛ پیگیری‌های قبلیِ همان افراد (ارجاع/چک‌مارک/توضیحات) به لیست منتقل می‌شود
    DELETE ?id=N : حذف لیست
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        list_id = request.query_params.get('id')
        if list_id:
            try:
                saved = DropoutExtractList.objects.select_related('term', 'created_by').get(pk=int(list_id))
            except (DropoutExtractList.DoesNotExist, TypeError, ValueError):
                return Response({'error': 'لیست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
            # لیست بازشده هم یکتا و زنده است؛ کد ملی‌های تکراری یکی می‌شوند.
            from .dropout_reference import reference_rows, registered_total
            from .teacher_status import apply_teacher_labels
            rows = apply_teacher_labels(saved, reference_rows(saved))
            registered_count = registered_total(saved, rows)
            # لیست اصلی (include_registered=1) ثبت‌نام‌شده‌ها را هم نشان می‌دهد؛ لیست کارمند آن‌ها را حذف می‌کند.
            if request.query_params.get('include_registered') != '1':
                rows = [row for row in rows if not row.get('is_confirmed') and not row.get('withdrawn_hidden')]
            return Response({
                'id': saved.id, 'name': saved.name, 'mode': saved.mode, 'term_id': saved.term_id,
                'meta': saved.meta, 'rows': rows, 'registered_count': registered_count, 'created_at': saved.created_at.isoformat(),
            })
        data = []
        from .dropout_reference import get_dropout_reference
        reference = get_dropout_reference(auto_select=True)
        reference_list_id = reference.saved_list_id if reference else None
        for saved in DropoutExtractList.objects.select_related('term', 'source_term', 'created_by').all()[:200]:
            follow = DropoutExtractFollowUp.objects.filter(saved_list=saved).select_related('assigned_to')
            from .dropout_reference import reference_rows, registered_total
            current_rows = reference_rows(saved)
            active_codes = {str(row.get('national_code')) for row in current_rows if not row.get('is_confirmed')}
            registered = registered_total(saved, current_rows)
            employee_stats = {}
            for item in follow.filter(assigned_to__isnull=False):
                employee = item.assigned_to
                employee_id = employee.id
                employee_name = (f'{employee.first_name} {employee.last_name}'.strip() or employee.username)
                stats = employee_stats.setdefault(employee_id, {'id': employee_id, 'name': employee_name, 'assigned_count': 0, 'initial_assigned_count': 0, 'contacted_count': 0})
                stats['initial_assigned_count'] += 1
            for item in follow:
                if str(item.national_code) not in active_codes:
                    continue
                employee = item.assigned_to
                employee_id = employee.id if employee else 0
                employee_name = (f'{employee.first_name} {employee.last_name}'.strip() or employee.username) if employee else 'بدون ارجاع'
                stats = employee_stats.setdefault(employee_id, {'id': employee_id, 'name': employee_name, 'assigned_count': 0, 'initial_assigned_count': 0, 'contacted_count': 0})
                stats['assigned_count'] += 1
                if item.contacted:
                    stats['contacted_count'] += 1
            meta = saved.meta if isinstance(saved.meta, dict) else {}
            from .dropout_reference import reference_is_required, reference_is_anchor
            data.append({
                'id': saved.id, 'name': saved.name, 'mode': saved.mode, 'auto': saved.mode == 'carryover',
                'reference_required': reference_is_required(saved.term), 'reference_anchor': reference_is_anchor(saved.term),
                'is_reference': reference_list_id == saved.id,
                'term_id': saved.term_id, 'reference_term_number': saved.term.term_number,
                'not_coming_count': follow.filter(not_coming=True).count(),
                'registered_count': registered, 'term_title': saved.term.title,
                'a_source': 'db' if saved.mode == 'carryover' else (meta.get('a_source') or (meta.get('a') or {}).get('source') or 'db'),
                'b_source': 'db' if saved.mode == 'carryover' else (meta.get('b_source') or (meta.get('b') or {}).get('source') or 'db'),
            'count': len(active_codes), 'contacted_count': follow.filter(contacted=True, national_code__in=active_codes).count(),
                'assigned_count': follow.filter(assigned_to__isnull=False, national_code__in=active_codes).count(),
                'initial_assigned_count': follow.filter(assigned_to__isnull=False).count(),
                'employee_stats': sorted(employee_stats.values(), key=lambda row: (row['id'] == 0, row['name'])),
                'created_at': saved.created_at.isoformat(),
                'created_by': (f'{saved.created_by.first_name} {saved.created_by.last_name}'.strip() or saved.created_by.username) if saved.created_by else '',
            })
        return Response({'lists': data})

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            term = Term.objects.get(pk=int(request.data.get('term_id')))
        except (Term.DoesNotExist, TypeError, ValueError):
            return Response({'error': 'ترم پیدا نشد'}, status=status.HTTP_400_BAD_REQUEST)
        mode = request.data.get('mode') or 'pair'
        rows = request.data.get('rows')
        if not isinstance(rows, list) or not rows:
            return Response({'error': 'لیست ریزشی خالی است'}, status=status.HTTP_400_BAD_REQUEST)
        if len(rows) > 5000:
            return Response({'error': 'حداکثر ۵۰۰۰ نفر در هر لیست قابل ذخیره است'}, status=status.HTTP_400_BAD_REQUEST)
        clean_rows, seen = [], set()
        for row in rows:
            code = _valid_code(row.get('national_code')) if isinstance(row, dict) else ''
            if not code or code in seen:
                continue
            seen.add(code)
            item = {key: row.get(key) for key in _LIST_ROW_KEYS}
            item['key'] = code
            item['national_code'] = code
            clean_rows.append(item)
        if not clean_rows:
            return Response({'error': 'هیچ فردی با کد ملی معتبر در لیست نیست'}, status=status.HTTP_400_BAD_REQUEST)
        name = str(request.data.get('name') or '').strip()[:200] or f'لیست ریزشی {term.title}'
        meta = request.data.get('meta') if isinstance(request.data.get('meta'), dict) else {}
        with transaction.atomic():
            saved = DropoutExtractList.objects.create(
                name=name, term=term, mode=mode, meta=meta, rows=clean_rows, created_by=request.user,
            )
            # پیگیری‌هایی که پیش از ذخیره روی همین افراد ثبت شده بود، به لیست جدید منتقل می‌شود
            DropoutExtractFollowUp.objects.filter(
                term=term, mode=mode, saved_list__isnull=True, national_code__in=list(seen),
            ).update(saved_list=saved)
        return Response({'id': saved.id, 'name': saved.name, 'count': len(clean_rows)}, status=status.HTTP_201_CREATED)

    def patch(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            saved = DropoutExtractList.objects.get(pk=int(request.data.get('id')))
        except (DropoutExtractList.DoesNotExist, TypeError, ValueError):
            return Response({'error': 'لیست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        name = str(request.data.get('name') or '').strip()
        if not name:
            return Response({'error': 'عنوان جدید را وارد کنید'}, status=status.HTTP_400_BAD_REQUEST)
        saved.name = name[:200]
        saved.save(update_fields=['name'])
        return Response({'id': saved.id, 'name': saved.name})

    def delete(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            item = DropoutExtractList.objects.get(pk=int(request.query_params.get('id')))
            if DropoutExtractReference.objects.filter(saved_list=item).exists():
                return Response({'error': 'این آرشیو مرجع سراسری فعال است؛ ابتدا یک آرشیو دیگر را با رادیوباتن به‌عنوان مرجع انتخاب کنید.'}, status=status.HTTP_409_CONFLICT)
            item.delete()
        except (DropoutExtractList.DoesNotExist, TypeError, ValueError):
            return Response({'error': 'لیست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)


def _saved_list_refresh_candidates(saved, a_source_override=None, a_rows_override=None,
                                   b_source_override=None, b_rows_override=None):
    """بازسازی افراد جدید از منبع/مقصد سامانه یا فایل‌های Excel تازه‌واردشده."""
    meta = saved.meta if isinstance(saved.meta, dict) else {}
    destination = saved.term
    mode = saved.mode or 'pair'
    stored_a_source = meta.get('a_source') or (meta.get('a') or {}).get('source') or 'db'
    stored_b_source = meta.get('b_source') or (meta.get('b') or {}).get('source') or 'db'
    a_source = a_source_override or ('db' if mode == 'carryover' else stored_a_source)
    b_source = b_source_override or ('db' if mode == 'carryover' else stored_b_source)
    if a_source not in ('db', 'excel', 'all_students', 'saved_list') or b_source not in ('db', 'excel'):
        return None, 'منبع مقایسه معتبر نیست.'
    if a_source in ('all_students', 'saved_list') and mode == 'carryover':
        return None, 'برای لیست انتقالی، منبع باید ترم مبدأ یا Excel باشد.'

    if mode == 'carryover':
        source_id = saved.source_term_id or meta.get('term1_id') or (meta.get('term1') or {}).get('id')
        try:
            source = Term.objects.get(pk=int(source_id))
        except (Term.DoesNotExist, TypeError, ValueError):
            return None, 'ترم مبدأ این لیست مشخص نیست.'
        info_term_ids = [source.id]
        source_title = source.title
    elif mode == 'all_vs_term':
        try:
            destination_id = int(meta.get('term2_id') or (meta.get('term2') or {}).get('id') or destination.id)
            selected_destination = Term.objects.get(pk=destination_id)
        except (Term.DoesNotExist, TypeError, ValueError):
            return None, 'ترم مقصد این لیست پیدا نشد.'
        if selected_destination.id != destination.id:
            return None, 'ترم مقصد متادیتای لیست با ترم مقصد ذخیره‌شده هم‌خوان نیست.'
        terms = _ordered_terms()
        positions = {term.id: index for index, term in enumerate(terms)}
        info_term_ids = [term.id for term in terms if positions[term.id] < positions[destination.id]]
        source = None
        source_title = ('اطلاعات فعلی همین لیست ذخیره‌شده' if a_source == 'saved_list' else
                        'همهٔ زبان‌آموزان فعلی سامانه' if a_source == 'all_students' else
                        ((meta.get('a') or {}).get('label') or 'کل زبان‌آموزان ثبت‌شده'))
    elif mode == 'pair':
        first_id = meta.get('term1_id') or (meta.get('term1') or {}).get('id')
        second_id = meta.get('term2_id') or (meta.get('term2') or {}).get('id') or destination.id
        try:
            selected_destination = Term.objects.get(pk=int(second_id))
        except (Term.DoesNotExist, TypeError, ValueError):
            return None, 'ترم مقصد این لیست پیدا نشد.'
        if selected_destination.id != destination.id:
            return None, 'ترم مقصد متادیتای لیست با ترم مقصد ذخیره‌شده هم‌خوان نیست.'
        source = None
        info_term_ids = []
        if a_source == 'db':
            source, selected_destination, error, _ = _term_pair(first_id, second_id)
            if error:
                return None, error
            if selected_destination.id != destination.id:
                return None, 'ترم مقصد متادیتای لیست با ترم مقصد ذخیره‌شده هم‌خوان نیست.'
            info_term_ids = [source.id]
        elif a_source == 'excel' and first_id:
            source = Term.objects.filter(pk=first_id).first()
            if source:
                info_term_ids = [source.id]
        if a_source in ('excel', 'all_students', 'saved_list') and not info_term_ids:
            terms = _ordered_terms()
            positions = {term.id: index for index, term in enumerate(terms)}
            info_term_ids = [term.id for term in terms if positions[term.id] < positions[destination.id]]
        source_title = ('اطلاعات فعلی همین لیست ذخیره‌شده' if a_source == 'saved_list' else
                        'همهٔ زبان‌آموزان فعلی سامانه' if a_source == 'all_students' else
                        (source.title if source else ((meta.get('a') or {}).get('label') or 'Excel مبدأ')))
    else:
        return None, 'نوع این لیست برای به‌روزرسانی پشتیبانی نمی‌شود.'

    if a_source == 'excel':
        if not isinstance(a_rows_override, list) or not a_rows_override or not all(isinstance(row, dict) for row in a_rows_override):
            return None, 'برای به‌روزرسانی، فایل Excel مبدأ را دوباره وارد کنید.'
        if len(a_rows_override) > 5000:
            return None, 'فایل Excel مبدأ بیش از ۵۰۰۰ ردیف دارد؛ لطفاً آن را کوچک‌تر کنید.'
        a_rows = a_rows_override
    elif a_source == 'saved_list':
        a_rows = [row for row in (saved.rows or []) if isinstance(row, dict)]
        if not a_rows:
            return None, 'در لیست ذخیره‌شده ردیفی برای مقایسه وجود ندارد.'
    elif mode == 'all_vs_term' or a_source == 'all_students':
        a_rows = _all_student_rows()
        if not a_rows:
            return None, 'در بخش اطلاعات دانش‌آموزان، فردی برای مقایسه پیدا نشد.'
    else:
        a_rows = _db_rows([source.id])

    if b_source == 'excel':
        if not isinstance(b_rows_override, list) or not b_rows_override or not all(isinstance(row, dict) for row in b_rows_override):
            return None, 'برای مقایسه، فایل Excel مقصد را وارد کنید.'
        if len(b_rows_override) > 5000:
            return None, 'فایل Excel مقصد بیش از ۵۰۰۰ ردیف دارد؛ لطفاً آن را کوچک‌تر کنید.'
        b_rows = b_rows_override
    else:
        b_rows = _db_rows([destination.id])

    fresh_rows, skipped = _difference(a_rows, b_rows, info_term_ids)
    comparison_rows = fresh_rows if a_source == 'saved_list' else []
    existing_rows = list(saved.rows or [])
    existing_keys = {str(row.get('key') or '') for row in existing_rows if isinstance(row, dict)}
    existing_codes = {
        code for row in existing_rows if isinstance(row, dict)
        for code in [_valid_code(row.get('national_code') or row.get('key'))] if code
    }
    additions = [
        row for row in fresh_rows
        if row.get('key') not in existing_keys and _valid_code(row.get('national_code')) not in existing_codes
    ]
    matched_waiting = []
    manual_additions = []
    manual_levels = []
    manual_classes = []
    excel_audit = None
    if mode == 'carryover' and b_source == 'excel':
        excel_audit = {}
        matched_waiting, manual_additions, manual_levels, manual_classes = _carryover_excel_matches(saved, b_rows, excel_audit)
        # در لیست انتقالی، فایل اکسل مقصد نشانهٔ ثبت‌نامِ افراد همین لیست است، نه فهرستِ افراد تازه برای افزودن.
        additions = []
    # ردیف‌های قبلی حذف نمی‌شوند؛ وضعیت ثبت‌نام آن‌ها از ثبت‌نام واقعی ترم مقصد
    # خوانده می‌شود و در رابط به‌صورت خاکستری و قفل‌شده نمایش داده خواهد شد.
    from .carryover import list_registration_status
    registration_statuses = list_registration_status(saved)
    registered_count = sum(1 for value in registration_statuses.values() if value == 'ثبت‌نام قطعی شد')
    if len(additions) > 5000:
        return None, 'بیش از ۵۰۰۰ فرد جدید پیدا شد؛ لیست را به چند بخش تقسیم کنید.'
    return {
        'source_term': {'id': source.id if source else None, 'title': source_title},
        'target_term': {'id': destination.id, 'title': destination.title},
        'source_count': len(a_rows), 'target_count': len(b_rows),
        'existing_count': len(existing_rows), 'additions': additions,
        'matched_waiting': matched_waiting,
        'manual_additions': manual_additions,
        'manual_levels': manual_levels, 'manual_classes': manual_classes,
        'registration_statuses': registration_statuses, 'registered_count': registered_count,
        'comparison_rows': comparison_rows,
        'skipped_no_national_code': skipped, 'excel_audit': excel_audit,
    }, ''


def _carryover_excel_matches(saved, excel_rows, audit=None):
    """انتقالی‌های منتظر را برای ثبت مستقیم و افراد تازه را جداگانه برای ثبت دستی پیدا می‌کند."""
    from django.contrib.auth import get_user_model
    from django.db.models import Q
    from .carryover import list_registration_status
    from .teacher_status import teacher_status

    def phone_key(value):
        phone = _digits(value)
        if len(phone) == 10 and phone.startswith('9'):
            phone = '0' + phone
        return phone if len(phone) == 11 else ''

    def name_key(first, last):
        value = f'{first or ""} {last or ""}'.replace('ي', 'ی').replace('ك', 'ک').replace('\u200c', ' ').casefold()
        return re.sub(r'\s+', ' ', value).strip()

    # حسابرسی: هر ردیف اکسل باید دقیقاً در یکی از دسته‌ها دیده شود تا هیچ فردی بی‌صدا گم نشود.
    audit = audit if audit is not None else {}
    audit.update({
        'excel_total': len(excel_rows), 'duplicate_rows': 0, 'no_identity': 0,
        'already_registered': 0, 'other_status': 0, 'waiting_total': 0, 'waiting_registrable': 0,
        'waiting_no_student': 0, 'waiting_no_gray': 0, 'new_total': 0, 'new_already_enrolled': 0, 'new_listed': 0,
        'lost': [],
    })

    def lose(item, reason):
        audit['lost'].append({
            'name': f"{item.get('first_name') or ''} {item.get('last_name') or ''}".strip(),
            'national_code': _valid_code(item.get('national_code')), 'phone': phone_key(item.get('phone')), 'reason': reason,
        })

    saved_rows = [row for row in (saved.rows or []) if isinstance(row, dict)]
    by_code, by_phone = {}, {}
    for row in saved_rows:
        code = _valid_code(row.get('national_code') or row.get('key'))
        phone = phone_key(row.get('phone'))
        if code:
            by_code.setdefault(code, row)
        if phone:
            by_phone.setdefault(phone, []).append(row)

    matches, seen, manual_candidates = [], set(), []
    manual_codes, manual_identities = set(), set()
    for imported in excel_rows:
        code = _valid_code(imported.get('national_code'))
        phone = phone_key(imported.get('phone'))
        row = by_code.get(code) if code else None
        if not row and phone:
            incoming_name = name_key(imported.get('first_name'), imported.get('last_name'))
            phone_candidates = by_phone.get(phone, [])
            named_candidates = [
                candidate for candidate in phone_candidates
                if incoming_name and incoming_name == name_key(candidate.get('first_name'), candidate.get('last_name'))
                and (not code or not _valid_code(candidate.get('national_code') or candidate.get('key')) or code == _valid_code(candidate.get('national_code') or candidate.get('key')))
            ]
            if len(named_candidates) == 1:
                row = named_candidates[0]
        if row:
            if str(row.get('key') or '') in seen:
                audit['duplicate_rows'] += 1
                continue
            seen.add(str(row.get('key') or ''))
            matches.append(row)
            continue
        first = str(imported.get('first_name') or '').strip()
        last = str(imported.get('last_name') or '').strip()
        if not (first or last) or not (code or phone):
            audit['no_identity'] += 1
            lose(imported, 'نام یا (کدملی/تلفن) معتبر ندارد؛ نه در لیست تطبیق خورد و نه به‌عنوان فرد جدید قابل ثبت است')
            continue
        normalized_name = name_key(first, last)
        identity = ('code', code) if code else ('phone_name', phone, normalized_name)
        if (code and code in manual_codes) or identity in manual_identities:
            audit['duplicate_rows'] += 1
            continue
        if code:
            manual_codes.add(code)
        manual_identities.add(identity)
        key = code or f'P{phone}:{normalized_name}'
        manual_candidates.append({
            'key': key, 'row_number': imported.get('_row_number') or key,
            'student_id': None, 'first_name': first, 'last_name': last,
            'national_code': code, 'phone': phone,
            'level': '', 'unverified_excel_level': str(imported.get('level') or imported.get('level_fallback') or '').strip(),
            'day': '', 'time_slot': '', 'teacher': '', 'class_number': None,
            'last_term_id': saved.source_term_id, 'last_term_title': saved.source_term.title if saved.source_term_id else '',
        })

    statuses = list_registration_status(saved)
    audit['waiting_total'] = len(matches)
    audit['already_registered'] = sum(1 for row in matches if statuses.get(row.get('key')) == 'ثبت‌نام قطعی شد')
    audit['other_status'] = sum(1 for row in matches if statuses.get(row.get('key')) not in ('منتظر ثبت‌نام', 'ثبت‌نام قطعی شد'))
    for row in matches:
        if statuses.get(row.get('key')) not in ('منتظر ثبت‌نام', 'ثبت‌نام قطعی شد'):
            lose(row, f"در لیست هست ولی وضعیتش «{statuses.get(row.get('key')) or 'نامشخص'}» است، نه منتظر ثبت‌نام")
    matches = [row for row in matches if statuses.get(row.get('key')) == 'منتظر ثبت‌نام']
    audit['new_total'] = len(manual_candidates)
    lookup_rows = matches + manual_candidates
    if not lookup_rows:
        return [], [], [], []

    User = get_user_model()
    ids = {row.get('student_id') for row in lookup_rows if row.get('student_id')}
    codes = {_valid_code(row.get('national_code')) for row in lookup_rows}
    codes.discard('')
    phones = {phone_key(row.get('phone')) for row in lookup_rows}
    phones.discard('')
    query = Q(pk__in=ids)
    if codes:
        query |= Q(national_code__in=codes)
    if phones:
        query |= Q(phone__in=phones)
    students = list(User.objects.filter(role='student').filter(query))
    by_id = {student.pk: student for student in students}
    by_code = {_valid_code(student.national_code): student for student in students if _valid_code(student.national_code)}
    by_phone = {}
    for student in students:
        phone = phone_key(student.phone)
        if phone:
            by_phone.setdefault(phone, []).append(student)
    student_for_row = {}
    for row in lookup_rows:
        student = by_id.get(row.get('student_id')) or by_code.get(_valid_code(row.get('national_code')))
        if not student:
            incoming_name = name_key(row.get('first_name'), row.get('last_name'))
            phone_candidates = by_phone.get(phone_key(row.get('phone')), [])
            named_candidates = [candidate for candidate in phone_candidates if name_key(candidate.first_name, candidate.last_name) == incoming_name]
            if incoming_name and len(named_candidates) == 1:
                student = named_candidates[0]
        if student:
            student_for_row[row.get('key')] = student
    student_ids = {student.pk for student in student_for_row.values()}
    gray_by_student = {}
    for enrollment in gray_enrollments_for_ids(student_ids, saved.term_id):
        gray_by_student.setdefault(enrollment.student_id, []).append(enrollment)

    result = []
    for row in matches:
        student = student_for_row.get(row.get('key'))
        if not student:
            audit['waiting_no_student'] += 1
            lose(row, 'در لیست منتظر هست ولی پروندهٔ دانش‌آموز در سامانه پیدا نشد')
            continue
        gray = next(iter(gray_by_student.get(student.pk, [])), None)
        if not gray:
            audit['waiting_no_gray'] += 1
            lose(row, 'در لیست منتظر هست ولی ثبت‌نام خاکستری (کلاس پیشنهادی) در ترم مقصد ندارد')
            continue
        result.append({
            'key': row.get('key'), 'student_id': student.pk, 'class_slot_id': gray.class_slot_id,
            'first_name': row.get('first_name') or student.first_name or '',
            'last_name': row.get('last_name') or student.last_name or '',
            'national_code': _valid_code(row.get('national_code') or student.national_code),
            'phone': row.get('phone') or student.phone or '', 'level': gray.class_slot.assigned_level or row.get('level') or '',
            'class_number': gray.class_slot.number, 'day': gray.class_slot.day_type_display or '',
            'time_slot': gray.class_slot.time_slot or '', 'teacher': teacher_status(gray.class_slot)['label'],
        })
    # افراد تازه‌ای که در سامانه از قبل پروندهٔ کلاس ترم مقصد دارند دوباره برای ثبت دستی پیشنهاد نمی‌شوند.
    candidate_ids = {student_for_row[row['key']].pk for row in manual_candidates if row['key'] in student_for_row}
    enrolled_ids = set(ClassSlotEnrollment.objects.filter(
        student_id__in=candidate_ids, class_slot__term_id=saved.term_id,
    ).values_list('student_id', flat=True)) if candidate_ids else set()
    manual_result = []
    for row in manual_candidates:
        student = student_for_row.get(row['key'])
        if student and student.pk in enrolled_ids:
            audit['new_already_enrolled'] += 1
            continue
        if student:
            row['student_id'] = student.pk
        manual_result.append(row)
    audit['waiting_registrable'] = len(result)
    audit['new_listed'] = len(manual_result)

    manual_levels, manual_classes = [], []
    if manual_result:
        from level_tests.models import LevelTest, StandardLevel
        from leads.views import _register_class_options

        manual_levels = list(StandardLevel.objects.order_by('age_group', 'order', 'code').values_list('code', flat=True))
        _level, manual_classes = _register_class_options(saved.term_id, None, '', [], '')
        manual_classes_by_id = {str(item.get('id')): item for item in manual_classes}

        def canonical_level(value):
            return re.sub(r'[\s_-]+', '', str(value or '')).casefold()

        def class_gender_matches(class_item, student):
            gender = str(getattr(student, 'gender', '') or '')
            class_gender = str(class_item.get('gender') or 'mixed')
            if not gender or class_gender == 'mixed':
                return True
            return (class_gender == 'girls' and gender == 'female') or (class_gender == 'boys' and gender == 'male')

        def available_seats(class_item):
            try:
                return int(class_item.get('real_seats_left', class_item.get('seats_left')))
            except (TypeError, ValueError):
                return -1

        codes = {_valid_code(row.get('national_code')) for row in manual_result} - {''}
        phones = {phone_key(row.get('phone')) for row in manual_result} - {''}
        ids = {row.get('student_id') for row in manual_result if row.get('student_id')}
        test_query = Q(pk__in=[])
        if ids:
            test_query |= Q(student_id__in=ids)
        if codes:
            test_query |= Q(national_code__in=codes)
        if phones:
            test_query |= Q(phone__in=phones)
        tests = list(LevelTest.objects.filter(
            status=LevelTest.Status.COMPLETED,
        ).filter(test_query).select_related('assigned_class_slot').order_by('-updated_at', '-id')) if (ids or codes or phones) else []
        for row in manual_result:
            student = student_for_row.get(row['key'])
            code = _valid_code(row.get('national_code'))
            phone = phone_key(row.get('phone'))
            person_name = name_key(row.get('first_name'), row.get('last_name'))
            matched_tests = []
            for test in tests:
                same_student = bool(student and test.student_id == student.pk)
                same_code = bool(code and _valid_code(test.national_code) == code)
                same_phone_and_name = bool(phone and phone_key(test.phone) == phone and person_name and name_key(test.first_name, test.last_name) == person_name)
                if same_student or same_code or same_phone_and_name:
                    priority = 3 if same_student else 2 if same_code else 1
                    matched_tests.append((priority, test))
            if matched_tests:
                _priority, test = max(matched_tests, key=lambda pair: (pair[0], pair[1].updated_at.timestamp() if pair[1].updated_at else 0, pair[1].id))
                row['placement_level'] = str(test.level or getattr(test.assigned_class_slot, 'assigned_level', '') or '').strip()
                row['placement_test_id'] = test.pk
                row['placement_test_date'] = test.updated_at.isoformat() if test.updated_at else ''
                slot = test.assigned_class_slot
                suggested_class = manual_classes_by_id.get(str(slot.pk)) if (
                    row['placement_level'] and slot and slot.term_id == saved.term_id
                    and canonical_level(slot.assigned_level) == canonical_level(row['placement_level'])
                ) else None
                if suggested_class and not class_gender_matches(suggested_class, student):
                    suggested_class = None
                if not suggested_class:
                    same_level_classes = [
                        item for item in manual_classes
                        if row['placement_level'] and canonical_level(item.get('assigned_level')) == canonical_level(row['placement_level'])
                        and class_gender_matches(item, student)
                    ]
                    if same_level_classes:
                        suggested_class = max(
                            same_level_classes,
                            key=lambda item: (available_seats(item), -int(item.get('number') or 0), -int(item.get('id') or 0)),
                        )
                if suggested_class:
                    row['suggested_class_id'] = suggested_class.get('id')
                    row['suggested_class_number'] = suggested_class.get('number')
                    row['suggested_class_level'] = suggested_class.get('assigned_level') or row['placement_level']
            else:
                row['placement_level'] = ''
                row['placement_test_id'] = None
                row['placement_test_date'] = ''
                row['suggested_class_id'] = None
                row['suggested_class_number'] = None
                row['suggested_class_level'] = ''

        manual_levels = list(dict.fromkeys(manual_levels + [str(item.get('assigned_level') or '').strip() for item in manual_classes if item.get('assigned_level')]))
    return result, manual_result, manual_levels, manual_classes


def gray_enrollments_for_ids(student_ids, term_id):
    """ثبت‌نام‌های خاکستریِ انتقالی در کلاس‌های ترم مقصد برای گروهی از دانش‌آموزان."""
    from .models import ClassSlotEnrollment
    if not student_ids:
        return []
    return ClassSlotEnrollment.objects.filter(
        student_id__in=student_ids, class_slot__term_id=term_id,
        is_carryover=True, carryover_confirmed=False, payment_verified=True,
    ).select_related('class_slot').order_by('class_slot__number', 'id')


class DropoutExtractListRefreshPreviewView(APIView):
    """پیش‌نمایش افراد جدیدِ پیدا‌شده در بازخوانی ترم مبدأ/مقصد؛ بدون تغییر لیست ذخیره‌شده."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            saved = DropoutExtractList.objects.select_related('term', 'source_term').get(pk=int(request.data.get('list_id')))
        except (DropoutExtractList.DoesNotExist, TypeError, ValueError):
            return Response({'error': 'لیست ذخیره‌شده پیدا نشد'}, status=status.HTTP_400_BAD_REQUEST)
        preview, error = _saved_list_refresh_candidates(
            saved, request.data.get('a_source'), request.data.get('a_rows'),
            request.data.get('b_source'), request.data.get('b_rows'),
        )
        if error:
            return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)
        # مغایرت‌یابی باید در همان پیش‌نمایش دیده شود، نه در صفحه/درخواست جداگانه.
        # endpoint مستقل همچنان برای بازخوانی دستی حفظ شده است.
        reconciliation = None
        if request.data.get('b_source') == 'excel' and isinstance(request.data.get('b_rows'), list):
            from rest_framework.test import APIRequestFactory
            from rest_framework.request import Request as DRFRequest
            factory = APIRequestFactory()
            internal_request = factory.post(
                '/internal/dropout-reconcile/',
                {'list_id': saved.id, 'b_rows': request.data.get('b_rows')},
                format='json',
            )
            internal_request.user = request.user
            reconciliation_response = DropoutExtractReconcileView().post(DRFRequest(internal_request))
            reconciliation = getattr(reconciliation_response, 'data', None)
        return Response({
            'list_id': saved.id, 'list_name': saved.name,
            'source_term': preview['source_term'], 'target_term': preview['target_term'],
            'source_count': preview['source_count'], 'target_count': preview['target_count'],
            'existing_count': preview['existing_count'], 'addition_count': len(preview['additions']),
            'registered_count': preview['registered_count'], 'registration_statuses': preview['registration_statuses'],
            'comparison_count': len(preview['comparison_rows']),
            'a_source': request.data.get('a_source') or 'db',
            'b_source': request.data.get('b_source') or 'db',
            'skipped_no_national_code': preview['skipped_no_national_code'],
            'excel_audit': preview.get('excel_audit'),
            'additions': preview['additions'],
            'matched_waiting': preview['matched_waiting'],
            'manual_additions': preview['manual_additions'],
            'manual_levels': preview['manual_levels'], 'manual_classes': preview['manual_classes'],
            'comparison_rows': preview['comparison_rows'],
            'reconciliation': reconciliation,
            'reconciliation_register_url': '/api/class-management/dropout-extract/register/',
        })


class DropoutExtractListRefreshConfirmView(APIView):
    """پس از مرور کاربر، افراد انتخاب‌شده را با حفظ جزئیات به ابتدای لیست و پیگیری‌ها اضافه می‌کند."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        requested = request.data.get('items')
        if not isinstance(requested, list):
            return Response({'error': 'فهرست افراد انتخاب‌شده معتبر نیست.'}, status=status.HTTP_400_BAD_REQUEST)
        requested_matches = request.data.get('register_matches', [])
        if not isinstance(requested_matches, list):
            return Response({'error': 'فهرست انتقالی‌های تطبیق‌یافته معتبر نیست.'}, status=status.HTTP_400_BAD_REQUEST)
        requested_manual_registrations = request.data.get('manual_registrations', [])
        if not isinstance(requested_manual_registrations, list):
            return Response({'error': 'فهرست ثبت‌نام دستی افراد تازه معتبر نیست.'}, status=status.HTTP_400_BAD_REQUEST)
        if len(requested) > 5000:
            return Response({'error': 'در هر نوبت حداکثر ۵۰۰۰ فرد قابل افزودن است.'}, status=status.HTTP_400_BAD_REQUEST)
        if len(requested_matches) > 5000:
            return Response({'error': 'در هر نوبت حداکثر ۵۰۰۰ انتقالی قابل ثبت است.'}, status=status.HTTP_400_BAD_REQUEST)
        if len(requested_manual_registrations) > 5000:
            return Response({'error': 'در هر نوبت حداکثر ۵۰۰۰ فرد تازه برای ثبت دستی قابل پردازش است.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            list_id = int(request.data.get('list_id'))
        except (TypeError, ValueError):
            return Response({'error': 'شناسهٔ لیست معتبر نیست.'}, status=status.HTTP_400_BAD_REQUEST)

        selected = {}
        for item in requested:
            if not isinstance(item, dict):
                continue
            code = _valid_code(item.get('national_code') or item.get('key'))
            if code:
                selected[code] = item.get('assigned_to')
        selected_match_keys = {
            str(item.get('key') or '') for item in requested_matches if isinstance(item, dict) and item.get('key')
        }
        selected_manual_registrations = {
            str(item.get('key') or ''): item for item in requested_manual_registrations
            if isinstance(item, dict) and item.get('key')
        }
        from accounts.models import User
        registered_matches, failed_matches = [], []
        with transaction.atomic():
            try:
                saved = DropoutExtractList.objects.select_for_update().select_related('term', 'source_term').get(pk=list_id)
            except DropoutExtractList.DoesNotExist:
                return Response({'error': 'لیست ذخیره‌شده پیدا نشد.'}, status=status.HTTP_404_NOT_FOUND)
            preview, error = _saved_list_refresh_candidates(
                saved, request.data.get('a_source'), request.data.get('a_rows'),
                request.data.get('b_source'), request.data.get('b_rows'),
            )
            if error:
                return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)
            current_additions = {row['key']: row for row in preview['additions']}
            available_codes = set(current_additions)
            chosen_codes = [code for code in selected if code in available_codes]
            current_matches = {str(row['key']): row for row in preview.get('matched_waiting', [])}
            from .carryover import finalize_registration
            from leads.models import UnregisteredStudent
            for key in selected_match_keys:
                candidate = current_matches.get(key)
                if not candidate:
                    failed_matches.append({'key': key, 'error': 'این فرد دیگر در فهرست منتظر ثبت‌نامِ قابل تطبیق نیست.'})
                    continue
                enrollment = ClassSlotEnrollment.objects.select_for_update().select_related('student', 'class_slot').filter(
                    student_id=candidate['student_id'], class_slot_id=candidate['class_slot_id'],
                    class_slot__term_id=saved.term_id, is_carryover=True,
                    carryover_confirmed=False, payment_verified=True,
                ).first()
                if not enrollment:
                    failed_matches.append({'key': key, 'error': 'ثبت‌نام خاکستریِ کلاس مقصد پیدا نشد؛ وضعیت فهرست را دوباره بررسی کنید.'})
                    continue
                from .disciplinary import disciplinary_guard
                warning = disciplinary_guard(request, [enrollment.student], skip_unregistered=True)
                if warning:
                    warning_data = getattr(warning, 'data', {}) or {}
                    failed_matches.append({'key': key, 'error': warning_data.get('error') or 'هشدار انضباطی/بدهی دارد؛ ثبت‌نام انجام نشد.'})
                    continue
                enrollment.carryover_confirmed = True
                enrollment.save(update_fields=['carryover_confirmed'])
                finalize_registration(enrollment.student, enrollment.class_slot)
                conditions = Q()
                code = _valid_code(enrollment.student.national_code)
                phone = _digits(enrollment.student.phone)
                if code:
                    conditions |= Q(national_code=code)
                elif phone and (candidate.get('first_name') or candidate.get('last_name')):
                    conditions |= Q(phone=phone)
                    if candidate.get('first_name'):
                        conditions &= Q(first_name__iexact=candidate['first_name'])
                    if candidate.get('last_name'):
                        conditions &= Q(last_name__iexact=candidate['last_name'])
                if conditions:
                    UnregisteredStudent.objects.filter(
                        term=saved.term, status=UnregisteredStudent.Status.TRACKING,
                    ).filter(conditions).update(status=UnregisteredStudent.Status.REGISTERED, registered_at=timezone.now())
                registered_matches.append({
                    'key': key, 'name': f"{candidate.get('first_name') or ''} {candidate.get('last_name') or ''}".strip(),
                    'class_number': enrollment.class_slot.number,
                })

            current_manual = {str(row['key']): row for row in preview.get('manual_additions', [])}
            manual_registered, failed_manual = [], []
            from types import SimpleNamespace
            from .models import ClassSlot
            from .carryover import register_student_in_slot
            from leads.views import _resolve_unregistered_student, _slot_gender_ok
            from .disciplinary import disciplinary_guard

            def canonical_level(value):
                return re.sub(r'[\s_-]+', '', str(value or '')).casefold()

            for key, item in selected_manual_registrations.items():
                candidate = current_manual.get(key)
                if not candidate:
                    failed_manual.append({'key': key, 'error': 'این فرد دیگر در فهرست تازه‌های Excel نیست؛ پیش‌نمایش را دوباره بسازید.'})
                    continue
                level = str(item.get('level') or '').strip()
                chosen_gender = str(item.get('gender') or '').strip()
                chosen_gender = chosen_gender if chosen_gender in ('female', 'male') else ''
                slot_value = item.get('class_slot_id')
                if not level or slot_value in (None, ''):
                    continue
                try:
                    slot_id = int(slot_value)
                except (TypeError, ValueError):
                    failed_manual.append({'key': key, 'error': 'کلاس انتخاب‌شده معتبر نیست.'})
                    continue
                slot = ClassSlot.objects.select_for_update().filter(pk=slot_id, term_id=saved.term_id).first()
                if not slot:
                    failed_manual.append({'key': key, 'error': 'کلاس انتخاب‌شده متعلق به ترم مقصد نیست یا پیدا نشد.'})
                    continue
                if not slot.assigned_level or canonical_level(slot.assigned_level) != canonical_level(level):
                    failed_manual.append({'key': key, 'error': 'سطح انتخاب‌شده با سطح کلاس انتخابی یکسان نیست.'})
                    continue
                adapter = SimpleNamespace(
                    first_name=candidate.get('first_name') or '', last_name=candidate.get('last_name') or '',
                    national_code=_valid_code(candidate.get('national_code')), phone=_digits(candidate.get('phone')),
                    class_level=level, gender=chosen_gender,
                )
                student = User.objects.filter(pk=candidate.get('student_id'), role='student').first() if candidate.get('student_id') else None
                if not student:
                    student = _resolve_unregistered_student(adapter, create=True)
                if not student:
                    failed_manual.append({'key': key, 'error': 'ساخت یا یافتن پروندهٔ دانش‌آموز ممکن نشد.'})
                    continue
                if chosen_gender and not student.gender:
                    student.gender = chosen_gender  # جنسیتِ مشخص‌شده در پیش‌نمایش در پرونده ثبت می‌شود
                    student.save(update_fields=['gender'])
                warning = disciplinary_guard(request, [student], skip_unregistered=True)
                if warning:
                    warning_data = getattr(warning, 'data', {}) or {}
                    failed_manual.append({'key': key, 'error': warning_data.get('error') or 'هشدار انضباطی/بدهی دارد؛ ثبت‌نام انجام نشد.'})
                    continue
                if not _slot_gender_ok(slot, student.gender):
                    failed_manual.append({'key': key, 'error': 'جنسیت فرد با کلاس انتخاب‌شده همخوانی ندارد.'})
                    continue
                payment_method = str(item.get('payment_method') or ClassSlotEnrollment.PaymentMethod.CASH)
                if payment_method not in {choice for choice, _label in ClassSlotEnrollment.PaymentMethod.choices}:
                    failed_manual.append({'key': key, 'error': 'روش پرداخت انتخاب‌شده معتبر نیست.'})
                    continue
                try:
                    tuition_amount = max(int(item.get('tuition_amount') or 0), 0)
                except (TypeError, ValueError):
                    failed_manual.append({'key': key, 'error': 'مبلغ ثبت‌نام معتبر نیست.'})
                    continue
                _enrollment, registration_error = register_student_in_slot(
                    student, slot, payment_method=payment_method, tuition_amount=tuition_amount,
                )
                if registration_error:
                    failed_manual.append({'key': key, 'error': registration_error})
                    continue
                conditions = Q()
                if adapter.national_code:
                    conditions |= Q(national_code=adapter.national_code)
                elif adapter.phone and (adapter.first_name or adapter.last_name):
                    conditions |= Q(phone=adapter.phone)
                    if adapter.first_name:
                        conditions &= Q(first_name__iexact=adapter.first_name)
                    if adapter.last_name:
                        conditions &= Q(last_name__iexact=adapter.last_name)
                if conditions:
                    UnregisteredStudent.objects.filter(
                        term=saved.term, status=UnregisteredStudent.Status.TRACKING,
                    ).filter(conditions).update(status=UnregisteredStudent.Status.REGISTERED, registered_at=timezone.now())
                manual_registered.append({
                    'key': key, 'name': f"{candidate.get('first_name') or ''} {candidate.get('last_name') or ''}".strip(),
                    'class_number': slot.number, 'level': slot.assigned_level,
                    'national_code': _valid_code(student.national_code) or adapter.national_code or '', 'student_id': student.pk,
                })

            assignments = {}
            for code in chosen_codes:
                raw_staff_id = selected[code]
                if raw_staff_id in (None, ''):
                    assignments[code] = None
                    continue
                try:
                    assignments[code] = int(raw_staff_id)
                except (TypeError, ValueError):
                    return Response({'error': 'کارمند انتخاب‌شده معتبر نیست.'}, status=status.HTTP_400_BAD_REQUEST)
            staff_ids = {value for value in assignments.values() if value is not None}
            valid_staff_ids = set(User.objects.filter(
                pk__in=staff_ids, role__in=('admin', 'office', 'employee'), is_active=True,
            ).values_list('pk', flat=True))
            if staff_ids - valid_staff_ids:
                return Response({'error': 'یکی از کارمندان انتخاب‌شده معتبر یا فعال نیست.'}, status=status.HTTP_400_BAD_REQUEST)

            rows = list(saved.rows or [])
            added_rows = []
            for code in chosen_codes:
                row = current_additions[code]
                followup, _ = DropoutExtractFollowUp.objects.get_or_create(
                    national_code=code, term=saved.term, mode=saved.mode, saved_list=saved,
                )
                if assignments[code] is not None:
                    followup.assigned_to_id = assignments[code]
                followup.updated_by = request.user
                followup.save()
                added_rows.append(row)
            saved.rows = added_rows + rows
            meta = dict(saved.meta or {})
            meta['last_refreshed_at'] = timezone.now().isoformat()
            meta['last_refresh_added_count'] = len(added_rows)
            # افراد جدیدِ ثبت‌شده از اکسل وارد ردیف‌های لیست نمی‌شوند؛ برای آمار دقیق، ثبتشان در متادیتا نگه‌داری می‌شود.
            if manual_registered:
                log = [item for item in (meta.get('manual_registered_log') or []) if isinstance(item, dict)]
                known = {str(item.get('student_id')) for item in log}
                now_iso = timezone.now().isoformat()
                for item in manual_registered:
                    if str(item.get('student_id')) not in known:
                        log.append({**{k: item.get(k) for k in ('student_id', 'national_code', 'name', 'level', 'class_number')}, 'at': now_iso})
                meta['manual_registered_log'] = log
            saved.meta = meta
            saved.save(update_fields=['rows', 'meta'])
            if request.data.get('b_source') == 'excel' and isinstance(request.data.get('b_rows'), list):
                from .withdrawals import remember_excel  # «فهرست قبلی» برای مقایسهٔ دفعهٔ بعد
                remember_excel(saved, request.data['b_rows'])

        return Response({
            'added_count': len(added_rows), 'manual_added_count': 0,
            'added_keys': chosen_codes,
            'addition_remaining_count': max(len(preview['additions']) - len(added_rows), 0),
            'manual_registered_count': len(manual_registered),
            'manual_registered': manual_registered,
            'manual_unplaced_count': max(len(selected_manual_registrations) - len(manual_registered), 0),
            'manual_remaining_count': max(len(preview.get('manual_additions', [])) - len(manual_registered), 0),
            'failed_manual_registrations': failed_manual,
            'registered_count': preview['registered_count'], 'list_id': saved.id,
            'list_name': saved.name, 'total_count': len(saved.rows or []),
            'registered_matches_count': len(registered_matches), 'registered_matches': registered_matches,
            'matched_waiting_remaining_count': max(len(preview.get('matched_waiting', [])) - len(registered_matches), 0),
            'failed_matches': failed_matches,
        })


def _list_row_context(saved, key, create=False):
    """(row, student, adapter) برای یک ردیف لیست ذخیره‌شده؛ adapter شبیه رکورد «ثبت‌نام‌نشده» است تا منطق ثبت در کلاس همان بماند."""
    from types import SimpleNamespace
    from accounts.models import User
    from leads.views import _resolve_unregistered_student
    row = next((r for r in (saved.rows or []) if str(r.get('key')) == str(key)), None)
    if not row:
        return None, None, None
    adapter = SimpleNamespace(
        first_name=row.get('first_name') or '', last_name=row.get('last_name') or '',
        national_code=_valid_code(row.get('national_code')), phone=_digits(row.get('phone')),
        class_level=row.get('level') or '', gender='',
    )
    student = None
    if row.get('student_id'):
        student = User.objects.filter(pk=row.get('student_id'), role='student').first()
    if not student:
        student = _resolve_unregistered_student(adapter, create=create)
    return row, student, adapter


def _reconcile_classes(term):
    """کلاس‌های قابل انتخاب برای «ثبت در کلاس» افراد مغایر (در صورت خطا خالی)."""
    try:
        from leads.views import _register_class_options
        return _register_class_options(term.id, None, '', [], '')[1]
    except Exception:
        return []


class DropoutExtractReconcileView(APIView):
    """مغایرت‌یاب: هر فرد یکتای فایل Excel را با ثبت‌نام واقعی و با آمار ریزشی تطبیق می‌دهد و دقیقاً می‌گوید
    چه کسانی ثبت‌نام قطعی نشده‌اند یا در آمار شمرده نشده‌اند و چرا. چیزی تغییر نمی‌کند."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            saved = DropoutExtractList.objects.select_related('term').get(pk=int(request.data.get('list_id')))
        except (DropoutExtractList.DoesNotExist, TypeError, ValueError):
            return Response({'error': 'لیست ذخیره‌شده پیدا نشد'}, status=status.HTTP_400_BAD_REQUEST)
        excel_rows = request.data.get('b_rows')
        if not isinstance(excel_rows, list) or not excel_rows or not all(isinstance(row, dict) for row in excel_rows):
            return Response({'error': 'ابتدا فایل Excel را وارد و پیش‌نمایش را بگیرید.'}, status=status.HTTP_400_BAD_REQUEST)
        from django.contrib.auth import get_user_model
        from .dropout_reference import get_dropout_reference, reference_rows

        def phone_key(value):
            phone = _digits(value)
            if len(phone) == 10 and phone.startswith('9'):
                phone = '0' + phone
            return phone if len(phone) == 11 else ''

        def name_key(first, last):
            value = f'{first or ""} {last or ""}'.replace('ي', 'ی').replace('ك', 'ک').replace('\u200c', ' ').casefold()
            return re.sub(r'\s+', ' ', value).strip()

        term = saved.term
        # آنچه در آمار شمرده می‌شود: ثبت‌نام‌شدگان آرشیو مرجع + افراد جدیدِ ثبت‌شده از اکسل
        reference = get_dropout_reference(term, auto_select=True)
        archive_codes, archive_registered = set(), set()
        if reference:
            for item in reference_rows(reference.saved_list, term=term):
                code = _valid_code(item.get('national_code'))
                if code:
                    archive_codes.add(code)
                    if item.get('reg_status') == 'ثبت‌نام قطعی شد':
                        archive_registered.add(code)
        new_ids = set()
        for lst in DropoutExtractList.objects.filter(term=term).only('meta'):
            meta = lst.meta if isinstance(lst.meta, dict) else {}
            for item in (meta.get('manual_registered_log') or []):
                if isinstance(item, dict) and item.get('student_id'):
                    new_ids.add(item['student_id'])
        list_codes = {c for row in (saved.rows or []) if isinstance(row, dict) for c in [_valid_code(row.get('national_code') or row.get('key'))] if c}

        # افراد یکتای فایل
        people, order = {}, []
        for imported in excel_rows:
            code = _valid_code(imported.get('national_code'))
            phone = phone_key(imported.get('phone'))
            name = name_key(imported.get('first_name'), imported.get('last_name'))
            ident = ('c', code) if code else (('p', phone, name) if phone and name else ('r', imported.get('_row_number') or len(order)))
            if ident in people:
                people[ident]['repeats'] += 1
                continue
            people[ident] = {'row': imported, 'code': code, 'phone': phone, 'name_key': name, 'repeats': 0}
            order.append(ident)

        User = get_user_model()
        codes = {p['code'] for p in people.values() if p['code']}
        phones = {p['phone'] for p in people.values() if p['phone']}
        query = Q(pk__in=[])
        if codes:
            query |= Q(national_code__in=codes)
        if phones:
            query |= Q(phone__in=phones)
        students = list(User.objects.filter(role='student').filter(query))
        by_code = {_valid_code(st.national_code): st for st in students if _valid_code(st.national_code)}
        by_phone = {}
        for st in students:
            if phone_key(st.phone):
                by_phone.setdefault(phone_key(st.phone), []).append(st)
        enroll_by_student = {}
        for enrollment in ClassSlotEnrollment.objects.filter(class_slot__term=term, student__in=students).select_related('class_slot'):
            enroll_by_student.setdefault(enrollment.student_id, []).append(enrollment)

        result, counts = [], {}

        def put(kind, label, person, student=None, enrollment=None):
            counts[kind] = counts.get(kind, 0) + 1
            row = person['row']
            result.append({
                'kind': kind, 'label': label,
                'name': f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip(),
                'national_code': person['code'], 'phone': person['phone'],
                'level': getattr(getattr(enrollment, 'class_slot', None), 'assigned_level', '') or '',
                'class_number': getattr(getattr(enrollment, 'class_slot', None), 'number', None),
                'in_list': bool(person['code'] and person['code'] in list_codes),
                'row_number': row.get('_row_number'), 'repeats': person['repeats'],
                'student_id': getattr(student, 'id', None), 'enrollment_id': getattr(enrollment, 'id', None),
                'slot_id': getattr(enrollment, 'class_slot_id', None),
                'tuition_amount': int(getattr(enrollment, 'tuition_amount', 0) or 0),
                'student_name': f'{student.first_name} {student.last_name}'.strip() if student else '',
            })

        for ident in order:
            person = people[ident]
            student = by_code.get(person['code']) if person['code'] else None
            if not student and person['phone'] and person['name_key']:
                named = [st for st in by_phone.get(person['phone'], []) if name_key(st.first_name, st.last_name) == person['name_key']]
                if len(named) == 1:
                    student = named[0]
            if not student:
                put('no_student', 'پروندهٔ دانش‌آموز در سامانه ندارد (ثبت‌نام نشده است)', person)
                continue
            enrollments = enroll_by_student.get(student.pk, [])
            confirmed = next((e for e in enrollments if e.payment_verified and (not e.is_carryover or e.carryover_confirmed)), None)
            if not confirmed:
                pending = next((e for e in enrollments if not e.is_carryover and not e.payment_verified), None)
                grey = next((e for e in enrollments if e.is_carryover and not e.carryover_confirmed), None)
                if pending:
                    put('pending_payment', 'ثبت‌نام شده ولی پرداخت هنوز تأیید نشده', person, student, pending)
                elif grey:
                    put('still_waiting', 'هنوز منتظر ثبت‌نام (کلاس خاکستری) است؛ قطعی نشده', person, student, grey)
                else:
                    put('no_enrollment', 'پرونده دارد ولی در ترم مقصد در هیچ کلاسی ثبت‌نام نیست', person, student)
                continue
            code = _valid_code(student.national_code)
            if code and code in archive_registered:
                put('ok', 'ثبت‌نام قطعی و جزو ردیف‌های آرشیو مرجع (در «ثبت‌نام‌شده در ترم» شمرده می‌شود)', person, student, confirmed)
            elif not code:
                put('registered_no_valid_code', 'ثبت‌نام قطعی است ولی کدملی معتبر ندارد؛ فقط در «جمع کل» می‌آید، نه در شمارش آرشیو', person, student, confirmed)
            elif code in archive_codes:
                put('registered_archive_stale', 'در آرشیو مرجع هست ولی وضعیتش «ثبت‌نام قطعی» حساب نشده', person, student, confirmed)
            else:
                put('registered_not_in_stats', 'ثبت‌نام قطعی است ولی جزو ردیف‌های آرشیو مرجع نیست (فرد جدید/برگشته)؛ فقط در «جمع کل» می‌آید', person, student, confirmed)

        problems = [row for row in result if row['kind'] != 'ok']
        return Response({
            'term': {'id': term.id, 'title': term.title},
            'excel_rows': len(excel_rows), 'unique_people': len(order), 'repeated_rows': len(excel_rows) - len(order),
            'counts': counts, 'ok_count': counts.get('ok', 0), 'problem_count': len(problems),
            'problems': problems,
            'classes': _reconcile_classes(term),
            'has_reference': bool(reference),
        })


class DropoutExtractReconcileFixView(APIView):
    """اصلاح مستقیم یک فردِ مغایر از لیست مغایرت‌یابی.
    POST {list_id, action, student_id, [national_code], [enrollment_id]}
      set_national_code : ثبت/اصلاح کدملی ده‌رقمیِ پرونده (کد تکراری رد می‌شود)
      add_to_archive    : افزودن فرد (ثبت‌نام قطعی) به ردیف‌های آرشیو مرجع تا در «ثبت‌نام‌شده در ترم» شمرده شود
      confirm_payment   : تأیید پرداخت یک ثبت‌نامِ در انتظار و قطعی‌کردن آن
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from django.contrib.auth import get_user_model
        from .dropout_reference import get_dropout_reference
        from .carryover import finalize_registration
        User = get_user_model()
        try:
            saved = DropoutExtractList.objects.select_related('term').get(pk=int(request.data.get('list_id')))
            student = User.objects.get(pk=int(request.data.get('student_id')), role='student')
        except (DropoutExtractList.DoesNotExist, User.DoesNotExist, TypeError, ValueError):
            return Response({'error': 'لیست یا دانش‌آموز پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        action = str(request.data.get('action') or '')
        with transaction.atomic():
            if action == 'set_national_code':
                code = _valid_code(request.data.get('national_code'))
                if not code:
                    return Response({'error': 'کدملی باید دقیقاً ۱۰ رقم باشد'}, status=status.HTTP_400_BAD_REQUEST)
                other = User.objects.filter(national_code=code).exclude(pk=student.pk).first()
                if other:
                    return Response({'error': f'این کدملی برای «{other.first_name} {other.last_name}» ثبت است؛ احتمالاً پروندهٔ تکراری است.'}, status=status.HTTP_400_BAD_REQUEST)
                student.national_code = code
                student.save(update_fields=['national_code'])
                return Response({'ok': True, 'message': 'کدملی ثبت شد'})
            if action == 'add_to_archive':
                code = _valid_code(student.national_code)
                if not code:
                    return Response({'error': 'ابتدا کدملی معتبر برای این فرد ثبت کنید'}, status=status.HTTP_400_BAD_REQUEST)
                confirmed = ClassSlotEnrollment.objects.filter(student=student, class_slot__term=saved.term, payment_verified=True).exclude(
                    is_carryover=True, carryover_confirmed=False).select_related('class_slot').first()
                if not confirmed:
                    return Response({'error': 'این فرد در این ترم ثبت‌نام قطعی ندارد'}, status=status.HTTP_400_BAD_REQUEST)
                reference = get_dropout_reference(saved.term, auto_select=True)
                if not reference:
                    return Response({'error': 'آرشیو مرجع ریزشی تعیین نشده است'}, status=status.HTTP_400_BAD_REQUEST)
                target = reference.saved_list
                rows = [dict(item) for item in (target.rows or []) if isinstance(item, dict)]
                if any(_valid_code(item.get('national_code') or item.get('key')) == code for item in rows):
                    return Response({'ok': True, 'message': 'این فرد از قبل در آرشیو مرجع هست'})
                rows.append({
                    'key': code, 'national_code': code, 'student_id': student.id,
                    'first_name': student.first_name, 'last_name': student.last_name, 'phone': student.phone or '',
                    'level': confirmed.class_slot.assigned_level or '', 'added_by_reconcile': True,
                })
                target.rows = rows
                target.save(update_fields=['rows'])
                return Response({'ok': True, 'message': 'به آرشیو مرجع اضافه شد'})
            if action == 'confirm_payment':
                try:
                    enrollment = ClassSlotEnrollment.objects.select_related('class_slot').get(pk=int(request.data.get('enrollment_id')), student=student)
                except (ClassSlotEnrollment.DoesNotExist, TypeError, ValueError):
                    return Response({'error': 'ثبت‌نام پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
                if enrollment.is_carryover and not enrollment.carryover_confirmed:
                    return Response({'error': 'این ثبت‌نام خاکستری است؛ باید در کلاس ثبت‌نام شود'}, status=status.HTTP_400_BAD_REQUEST)
                enrollment.payment_verified = True
                enrollment.save(update_fields=['payment_verified'])
                finalize_registration(student, enrollment.class_slot)
                return Response({'ok': True, 'message': 'پرداخت تأیید و ثبت‌نام قطعی شد'})
        return Response({'error': 'عملیات نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)


class DropoutExtractRegisterOptionsView(APIView):
    """GET ?list_id=&key= : کلاس‌های پیشنهادی برای «ثبت در کلاس» یک نفر از لیست پیگیری (همان منطق پیگیری ثبت‌نام‌نشده‌ها)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            saved = DropoutExtractList.objects.select_related('term').get(pk=int(request.query_params.get('list_id')))
        except (DropoutExtractList.DoesNotExist, TypeError, ValueError):
            return Response({'error': 'لیست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        row, student, adapter = _list_row_context(saved, request.query_params.get('key'))
        if not row:
            return Response({'error': 'این فرد در لیست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        from leads.views import _register_class_options
        from .carryover import gray_enrollments
        term_id = saved.term_id
        gray_slot_ids = [e.class_slot_id for e in gray_enrollments(student, term_id)] if student else []
        # ملاک این مسیر فقط ستون «سطح» همان ردیفِ لیست ذخیره‌شده است؛
        # سطح پرونده یا آخرین ثبت‌نام نباید پیشنهادها را تغییر دهد.
        current_level = adapter.class_level
        level, classes = _register_class_options(term_id, student, current_level, gray_slot_ids, '', progressive_levels=True)
        return Response({
            'student_id': getattr(student, 'id', None), 'student_name': f"{adapter.first_name} {adapter.last_name}",
            'level': level, 'term': term_id, 'term_title': saved.term.title, 'standard_level': current_level,
            'has_gray_class': bool(gray_slot_ids), 'classes': classes,
        })


class DropoutExtractRegisterView(APIView):
    """
    POST {list_id, key, excel_row, class_slot_id, payment_method, tuition_amount, pos_reference_code}
    ثبت قطعیِ فرد در کلاس انتخاب‌شده (همان منطق «ثبت در کلاس» پیگیری ثبت‌نام‌نشده‌ها). بعد از آن اسم او در همه‌ی لیست‌ها
    خاکستری و غیرفعال می‌شود و ردیف «ثبت‌نام‌نشده/ریزشی» هم‌ترمش (اگر باشد) «ثبت‌نام شد» می‌شود.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from .models import ClassSlot
        from .carryover import register_student_in_slot
        from leads.models import UnregisteredStudent
        from leads.views import _slot_gender_ok
        try:
            saved = DropoutExtractList.objects.select_related('term').get(pk=int(request.data.get('list_id')))
        except (DropoutExtractList.DoesNotExist, TypeError, ValueError):
            return Response({'error': 'لیست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        with transaction.atomic():
            row, student, adapter = _list_row_context(saved, request.data.get('key'), create=True)
            # افراد مغایر ممکن است هنوز در ردیف‌های لیست ذخیره‌شده نباشند؛
            # دکمهٔ «ثبت در کلاس» از پیش‌نمایش، خودِ ردیف Excel را می‌فرستد.
            if not row and isinstance(request.data.get('excel_row'), dict):
                imported = request.data.get('excel_row')
                code = _valid_code(imported.get('national_code'))
                phone = _digits(imported.get('phone'))
                key = code or f"P{phone}:{str(imported.get('first_name') or '').strip()}:{str(imported.get('last_name') or '').strip()}"
                row = {
                    'key': key, 'row_number': imported.get('row_number') or key,
                    'student_id': imported.get('student_id'),
                    'first_name': str(imported.get('first_name') or '').strip(),
                    'last_name': str(imported.get('last_name') or '').strip(),
                    'national_code': code, 'phone': phone,
                    'level': str(imported.get('level') or imported.get('level_fallback') or '').strip(),
                }
                saved.rows = [row] + [item for item in (saved.rows or []) if isinstance(item, dict) and str(item.get('key')) != key]
                saved.save(update_fields=['rows'])
                row, student, adapter = _list_row_context(saved, key, create=True)
            if not row:
                return Response({'error': 'این فرد در لیست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
            if not student:
                return Response({'error': 'ساخت/پیدا کردن پرونده‌ی دانش‌آموز ممکن نشد'}, status=status.HTTP_400_BAD_REQUEST)
            try:
                slot = ClassSlot.objects.select_for_update().get(pk=int(request.data.get('class_slot_id')))
            except (ClassSlot.DoesNotExist, TypeError, ValueError):
                return Response({'error': 'کلاس انتخاب‌شده پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
            from .disciplinary import disciplinary_guard
            warning = disciplinary_guard(request, [student], skip_unregistered=True)
            if warning:
                transaction.set_rollback(True)
                return warning
            if not _slot_gender_ok(slot, student.gender):
                return Response({'error': 'جنسیت این فرد با کلاس انتخاب‌شده (دخترانه/پسرانه) مغایرت دارد؛ ثبت‌نام انجام نشد'}, status=status.HTTP_400_BAD_REQUEST)
            payment_method = str(request.data.get('payment_method') or ClassSlotEnrollment.PaymentMethod.CASH)
            if payment_method not in {v for v, _l in ClassSlotEnrollment.PaymentMethod.choices}:
                return Response({'error': 'روش پرداخت نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
            try:
                tuition_amount = max(int(request.data.get('tuition_amount') or 0), 0)
            except (TypeError, ValueError):
                return Response({'error': 'مبلغ نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
            _enrollment, error = register_student_in_slot(
                student, slot, payment_method=payment_method, tuition_amount=tuition_amount,
                pos_reference_code=str(request.data.get('pos_reference_code') or '')[:50],
            )
            if error:
                transaction.set_rollback(True)
                return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)
            # ردیف‌های «ثبت‌نام‌نشده/ریزشی» همین فرد در همین ترم: ثبت‌نام شد
            conditions = Q()
            if adapter.national_code:
                conditions |= Q(national_code=adapter.national_code)
            if adapter.phone:
                conditions |= Q(phone=adapter.phone)
            if conditions:
                UnregisteredStudent.objects.filter(term=saved.term, status=UnregisteredStudent.Status.TRACKING).filter(conditions).update(
                    status=UnregisteredStudent.Status.REGISTERED, registered_at=timezone.now(),
                )
            meta = dict(saved.meta or {})
            log = [item for item in (meta.get('manual_registered_log') or []) if isinstance(item, dict)]
            if not any(str(item.get('student_id')) == str(student.id) for item in log):
                log.append({
                    'student_id': student.id, 'national_code': _valid_code(student.national_code),
                    'name': f'{student.first_name} {student.last_name}'.strip(),
                    'level': slot.assigned_level or row.get('level') or '',
                    'class_number': slot.number, 'at': timezone.now().isoformat(),
                })
            meta['manual_registered_log'] = log
            saved.meta = meta
            saved.save(update_fields=['meta'])
        return Response({'registered_class_number': slot.number, 'student_id': student.id})


class DropoutStatsView(APIView):
    """آمار مقایسه‌ای ریزش بین ترم انتخابی و ترم بلافاصله قبل، با تفکیک سطح و استاد."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        term2, error, _ = _single_term(request.query_params.get('term_id'))
        if error:
            return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)
        terms = _ordered_terms()
        index = next(i for i, item in enumerate(terms) if item.id == term2.id)
        if index == 0:
            return Response({'error': 'برای این ترم، ترم قبلی در سامانه وجود ندارد'}, status=status.HTTP_400_BAD_REQUEST)
        term1 = terms[index - 1]
        from .dropout_reference import get_dropout_reference, reference_rows, reference_is_required
        reference = get_dropout_reference(term2, auto_select=True)
        if reference_is_required(term2) and not reference:
            return Response({'error': 'برای این ترم ابتدا یک آرشیو مرجع در بخش «لیست‌های ذخیره‌شده برای پیگیری» انتخاب کنید.', 'reference_required': True}, status=status.HTTP_409_CONFLICT)
        if reference:
            archived_rows = reference_rows(reference.saved_list, term=term2)
            by_level, by_teacher, people = {}, {}, {}
            registered_codes = set()
            pending_codes = set()
            for item in archived_rows:
                code = _valid_code(item.get('national_code'))
                if not code:
                    continue
                key = code
                level = str(item.get('level') or 'نامشخص').strip() or 'نامشخص'
                teacher = str(item.get('teacher') or 'نامشخص').strip() or 'نامشخص'
                state = item.get('reg_status') or ''
                registered = state == 'ثبت‌نام قطعی شد'
                pending = state == 'در انتظار تأیید پرداخت'
                if registered:
                    registered_codes.add(code)
                elif pending:
                    pending_codes.add(code)
                for bucket in (by_level.setdefault((level, teacher), {'previous': set(), 'dropouts': set()}),
                               by_teacher.setdefault(teacher, {'previous': set(), 'dropouts': set(), 'levels': {}, 'classes': {}}),):
                    bucket['previous'].add(key)
                level_group = by_teacher[teacher]['levels'].setdefault(level, {'previous': set(), 'dropouts': set()})
                level_group['previous'].add(key)
                class_number = str(item.get('class_number') or 'بدون شماره')
                class_group = by_teacher[teacher]['classes'].setdefault((level, class_number), {'previous': set(), 'dropouts': set()})
                class_group['previous'].add(key)
                if not registered and not pending:
                    by_level[(level, teacher)]['dropouts'].add(key)
                    by_teacher[teacher]['dropouts'].add(key)
                    level_group['dropouts'].add(key)
                    class_group['dropouts'].add(key)
                    people[key] = {'student_id': item.get('student_id'), 'name': item.get('student_name') or f"{item.get('first_name', '')} {item.get('last_name', '')}".strip(),
                                   'national_code': code, 'level': level, 'teacher': teacher, 'class_number': item.get('class_number')}
            def pack_ref(group):
                total, count = len(group['previous']), len(group['dropouts'])
                return {'previous_enrollment_count': total, 'dropout_count': count, 'retained_count': total-count,
                        'dropout_rate': round(count * 100 / total, 2) if total else 0}
            level_rows = [{'level': level, 'teacher': teacher, **pack_ref(group)} for (level, teacher), group in by_level.items()]
            level_rows.sort(key=lambda row: (-row['dropout_count'], row['level'], row['teacher']))
            teachers = [{'teacher': teacher, **pack_ref(group), 'levels': [{'level': level, **pack_ref(data)} for level, data in sorted(group['levels'].items())], 'classes': [{'level': level, 'class_number': number, **pack_ref(data)} for (level, number), data in sorted(group['classes'].items())]} for teacher, group in by_teacher.items()]
            teachers.sort(key=lambda row: (row['dropout_rate'], row['dropout_count'], row['teacher']))
            dropout_codes = {_valid_code(row.get('national_code')) for row in people.values()}
            followup_rows = DropoutExtractFollowUp.objects.filter(term=term2, national_code__in=dropout_codes).values('national_code', 'not_coming', 'assigned_to_id', 'contacted') if dropout_codes else []
            not_coming_codes, active_followup_codes = set(), set()
            for followup in followup_rows:
                if followup['not_coming']: not_coming_codes.add(followup['national_code'])
                elif followup['assigned_to_id'] or followup['contacted']: active_followup_codes.add(followup['national_code'])
            active_followup_codes -= not_coming_codes
            # همهٔ ثبت‌نام‌شدگان قطعی ترم از پایگاه داده (همان مبنای «مقایسهٔ ترم‌ها»)؛ هر کدام که در ردیف‌های آرشیو مرجع
            # نیست (فرد جدید/برگشته/بدون کدملی معتبر در آرشیو) جداگانه شمرده می‌شود تا جمع با مقایسهٔ ترم‌ها برابر شود.
            new_registered = set()
            all_registered = set()
            for student_id, student_code in ClassSlotEnrollment.objects.filter(
                class_slot__term=term2, payment_verified=True, student__role='student',
            ).exclude(is_carryover=True, carryover_confirmed=False).values_list('student_id', 'student__national_code'):
                all_registered.add(student_id)
                if _valid_code(student_code) not in registered_codes:
                    new_registered.add(student_id)
            raw_archive_count = len([row for row in (reference.saved_list.rows or []) if isinstance(row, dict)])
            return Response({
                'term': {'id': term2.id, 'title': term2.title},
                'previous_term': {'id': term1.id, 'title': term1.title},
                'reference': {'list_id': reference.saved_list_id, 'list_name': reference.saved_list.name, 'count': len(archived_rows)},
                'totals': {'previous_enrollment_count': len(archived_rows), 'current_enrollment_count': len(registered_codes),
                           'not_coming_count': len(not_coming_codes), 'under_followup_count': len(active_followup_codes),
                           'dropout_count': len(people), 'dropout_rate': round(len(people)*100/len(archived_rows), 2) if archived_rows else 0,
                           'pending_payment_count': len(pending_codes),
                           'new_registered_count': len(new_registered),
                           'archive_raw_rows': raw_archive_count,
                           'archive_skipped_rows': max(0, raw_archive_count - len(archived_rows)),
                           'total_registered_count': len(all_registered)},
                'by_level_and_teacher': level_rows, 'teachers_ranked': teachers,
                'dropouts': sorted(people.values(), key=lambda row: (row['teacher'], row['level'], row['name'])),
            })
        eligible = ClassSlotEnrollment.objects.filter(
            student__role='student', payment_verified=True,
        ).exclude(is_carryover=True, carryover_confirmed=False)
        previous = list(eligible.filter(class_slot__term=term1).select_related('student', 'class_slot'))
        current_ids = set(_valid_code(code) or f'id:{sid}' for sid, code in eligible.filter(class_slot__term=term2).values_list('student_id', 'student__national_code').distinct())
        by_level, by_teacher, people = {}, {}, {}
        for enrollment in previous:
            student = enrollment.student
            person_key = _valid_code(student.national_code) or f'id:{student.id}'
            level = enrollment.class_slot.assigned_level.strip() or 'نامشخص'
            teacher = enrollment.class_slot.teacher_name.strip() or 'نامشخص'
            key = (level, teacher)
            group = by_level.setdefault(key, {'previous': set(), 'dropouts': set()})
            group['previous'].add(person_key)
            teacher_group = by_teacher.setdefault(teacher, {'previous': set(), 'dropouts': set(), 'levels': {}, 'classes': {}})
            teacher_group['previous'].add(person_key)
            level_group = teacher_group['levels'].setdefault(level, {'previous': set(), 'dropouts': set()})
            level_group['previous'].add(person_key)
            class_number = str(enrollment.class_slot.number or 'بدون شماره')
            class_group = teacher_group['classes'].setdefault((level, class_number), {'previous': set(), 'dropouts': set()})
            class_group['previous'].add(person_key)
            if person_key not in current_ids:
                group['dropouts'].add(person_key)
                teacher_group['dropouts'].add(person_key)
                level_group['dropouts'].add(person_key)
                class_group['dropouts'].add(person_key)
                people[person_key] = {
                    'student_id': student.id,
                    'name': (student.get_full_name() or student.username),
                    'national_code': student.national_code or '',
                    'level': level, 'teacher': teacher,
                    'class_number': enrollment.class_slot.number,
                }
        def pack(group):
            total, count = len(group['previous']), len(group['dropouts'])
            return {'previous_enrollment_count': total, 'dropout_count': count,
                    'retained_count': total - count,
                    'dropout_rate': round(count * 100 / total, 2) if total else 0}
        level_rows = [
            {'level': level, 'teacher': teacher, **pack(group)}
            for (level, teacher), group in by_level.items()
        ]
        level_rows.sort(key=lambda row: (-row['dropout_count'], row['level'], row['teacher']))
        teachers = []
        for teacher, group in by_teacher.items():
            teachers.append({
                'teacher': teacher, **pack(group),
                'levels': [{'level': level, **pack(level_data)}
                           for level, level_data in sorted(group['levels'].items())],
                'classes': [{'level': level, 'class_number': number, **pack(class_data)}
                            for (level, number), class_data in sorted(group.get('classes', {}).items())],
            })
        teachers.sort(key=lambda row: (row['dropout_rate'], row['dropout_count'], row['teacher']))
        # وضعیت «نمی‌آید» و ارجاع/تماس از لیست‌های پیگیری همین ترم خوانده می‌شود؛ شمارش فقط
        # روی افراد ریزشی همین مقایسه انجام می‌شود تا لیست‌های دیگر باعث دوباره‌شماری نشوند.
        dropout_codes = {
            _valid_code(person.get('national_code'))
            for person in people.values()
            if _valid_code(person.get('national_code'))
        }
        followup_rows = DropoutExtractFollowUp.objects.filter(
            term=term2, national_code__in=dropout_codes,
        ).values('national_code', 'not_coming', 'assigned_to_id', 'contacted') if dropout_codes else []
        not_coming_codes, active_followup_codes = set(), set()
        for followup in followup_rows:
            if followup['not_coming']:
                not_coming_codes.add(followup['national_code'])
            elif followup['assigned_to_id'] or followup['contacted']:
                active_followup_codes.add(followup['national_code'])
        active_followup_codes -= not_coming_codes
        return Response({
            'term': {'id': term2.id, 'title': term2.title},
            'previous_term': {'id': term1.id, 'title': term1.title},
            'totals': {
                'previous_enrollment_count': len({_valid_code(item.student.national_code) or f'id:{item.student_id}' for item in previous}),
                'current_enrollment_count': len(current_ids),
                'not_coming_count': len(not_coming_codes),
                'under_followup_count': len(active_followup_codes),
                'dropout_count': len(people),
                'dropout_rate': round(len(people) * 100 / len({_valid_code(item.student.national_code) or f'id:{item.student_id}' for item in previous}), 2)
                    if previous else 0,
            },
            'by_level_and_teacher': level_rows,
            'teachers_ranked': teachers,
            'dropouts': sorted(people.values(), key=lambda row: (row['teacher'], row['level'], row['name'])),
        })


# ---------------------------------------------------------------------------
# ثبت گروهی افراد یک لیست ذخیره‌شده در «پیشنهاد اصلی» (کلاس خاکستری) — با فهرست بررسی نهایی پیش از انتقال
# ---------------------------------------------------------------------------
def _slot_brief(slot):
    return {
        'id': slot.id, 'number': slot.number, 'level': slot.assigned_level or '', 'day': slot.day_type_display or '',
        'time_slot': slot.time_slot or '', 'teacher': _teacher_display(slot), 'gender': slot.gender,
        'seats_left': slot.real_seats_left,
    }


class DropoutExtractBulkRegisterPreviewView(APIView):
    """
    GET ?list_id= : فهرست بررسی نهایی. برای هر فردِ هنوز ثبت‌نام‌نشده‌ی لیست (و نه «نمی‌آید»):
    کلاس/سطح/روز قبلی (از ردیف لیست) و کلاس پیشنهاد اصلی جدید (کلاس خاکستری همان ترم). همراه با فهرست کلاس‌های ترم برای ویرایش.
    (با کوئری‌های گروهی ساخته می‌شود تا برای لیست‌های بزرگ هم سریع و بدون تایم‌اوت باشد.)
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from django.db.models import Count
        from django.contrib.auth import get_user_model
        from .models import ClassSlot
        from .carryover import list_registration_status
        try:
            saved = DropoutExtractList.objects.select_related('term').get(pk=int(request.query_params.get('list_id')))
        except (DropoutExtractList.DoesNotExist, TypeError, ValueError):
            return Response({'error': 'لیست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        try:
            all_rows = [r for r in (saved.rows or []) if isinstance(r, dict)]
            statuses = list_registration_status(saved)
            not_coming = set(DropoutExtractFollowUp.objects.filter(saved_list=saved, not_coming=True).values_list('national_code', flat=True))
            slots = list(
                ClassSlot.objects.filter(term_id=saved.term_id).select_related('carried_from_slot')
                .annotate(_seats_used=Count('enrollments', filter=Q(enrollments__payment_verified=True), distinct=True))
                .order_by('number', 'day_type', 'time_slot')
            )
            slot_map = {sl.id: sl for sl in slots}

            from .teacher_status import teacher_status

            def brief(sl):
                return {
                    'id': sl.id, 'number': sl.number, 'level': sl.assigned_level or '', 'day': sl.day_type_display or '',
                    'time_slot': sl.time_slot or '', 'teacher': teacher_status(sl)['label'], 'gender': sl.gender,
                    'seats_left': sl.capacity - sl._seats_used,
                }

            # دانش‌آموزان و ثبت‌نام‌های خاکستری به‌صورت گروهی
            User = get_user_model()
            codes = {_valid_code(r.get('national_code')) for r in all_rows}
            codes.discard('')
            ids = {r.get('student_id') for r in all_rows if r.get('student_id')}
            students = User.objects.filter(role='student').filter(Q(national_code__in=codes) | Q(pk__in=ids))
            by_id = {u.pk: u for u in students}
            by_code = {_valid_code(u.national_code): u for u in students if u.national_code}
            gray_by_student = {}
            for e in ClassSlotEnrollment.objects.filter(
                student_id__in=list(by_id.keys()), class_slot__term_id=saved.term_id,
                is_carryover=True, carryover_confirmed=False, payment_verified=True,
            ).order_by('class_slot__number', 'id'):
                gray_by_student.setdefault(e.student_id, []).append(e)

            rows, skipped_registered, skipped_not_coming = [], 0, 0
            for row in all_rows:
                key = str(row.get('key'))
                if statuses.get(key) == 'ثبت‌نام قطعی شد':
                    skipped_registered += 1
                    continue
                if key in not_coming:
                    skipped_not_coming += 1
                    continue
                student = by_id.get(row.get('student_id')) or by_code.get(_valid_code(row.get('national_code')))
                gray = next((e for e in gray_by_student.get(student.pk, []) if e.class_slot_id in slot_map), None) if student else None
                new_slot = slot_map.get(gray.class_slot_id) if gray else None
                origin = new_slot.carried_from_slot if (saved.mode == 'carryover' and new_slot) else None
                rows.append({
                    'key': key, 'first_name': row.get('first_name') or '', 'last_name': row.get('last_name') or '',
                    'national_code': row.get('national_code') or '',
                    'old': {
                        'level': row.get('level') or '', 'class_number': row.get('class_number'),
                        'day': row.get('day') or '', 'time_slot': row.get('time_slot') or '', 'teacher': row.get('teacher') or '',
                        # ردیف لیست انتقالی مشخصات کلاس مقصد را دارد؛ «قبلی» از کلاس مبدأ خوانده می‌شود
                        **({'level': origin.assigned_level or '', 'class_number': origin.number, 'day': origin.day_type_display or '',
                            'time_slot': origin.time_slot or '', 'teacher': origin.teacher_name or ''} if origin else {}),
                    },
                    'new_slot_id': new_slot.id if new_slot else None,
                    'new': brief(new_slot) if new_slot else None,
                })
            return Response({
                'list_id': saved.id, 'list_name': saved.name, 'term_id': saved.term_id, 'term_title': saved.term.title,
                'rows': rows, 'slots': [brief(sl) for sl in slots],
                'total_in_list': len(all_rows), 'skipped_registered': skipped_registered, 'skipped_not_coming': skipped_not_coming,
                'with_suggestion': sum(1 for r in rows if r['new_slot_id']), 'without_suggestion': sum(1 for r in rows if not r['new_slot_id']),
            })
        except Exception as exc:  # علت دقیق به کاربر نمایش داده شود تا قابل پیگیری باشد
            import logging
            logging.getLogger(__name__).exception('bulk register preview failed')
            return Response({'error': f'خطای سرور در ساخت فهرست: {type(exc).__name__}: {exc}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class DropoutExtractBulkRegisterView(APIView):
    """
    POST {list_id, items:[{key, class_slot_id}]} : ثبت قطعی همه‌ی ردیف‌های تأییدشده در کلاس انتخاب‌شده‌شان.
    هر نفر در تراکنش جدا ثبت می‌شود؛ خطای یک نفر بقیه را متوقف نمی‌کند. شهریه/روش پرداخت از ثبت‌نام خاکستری قبلی حفظ می‌شود
    (کیف پول دوباره کسر نمی‌شود).
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from .models import ClassSlot
        from .carryover import register_student_in_slot, gray_enrollments
        from .disciplinary import disciplinary_guard
        from leads.models import UnregisteredStudent
        from leads.views import _slot_gender_ok
        try:
            saved = DropoutExtractList.objects.select_related('term').get(pk=int(request.data.get('list_id')))
        except (DropoutExtractList.DoesNotExist, TypeError, ValueError):
            return Response({'error': 'لیست پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        items = request.data.get('items')
        if not isinstance(items, list) or not items:
            return Response({'error': 'موردی برای ثبت انتخاب نشده است'}, status=status.HTTP_400_BAD_REQUEST)
        done, failed = [], []
        for item in items:
            key = str((item or {}).get('key') or '')
            label = key
            try:
                with transaction.atomic():
                    row, student, adapter = _list_row_context(saved, key, create=True)
                    if not row:
                        raise ValueError('این فرد در لیست پیدا نشد')
                    label = f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip() or key
                    if not student:
                        raise ValueError('ساخت/پیدا کردن پرونده‌ی دانش‌آموز ممکن نشد')
                    slot = ClassSlot.objects.select_for_update().filter(pk=(item or {}).get('class_slot_id'), term_id=saved.term_id).first()
                    if not slot:
                        raise ValueError('کلاس انتخاب‌شده در این ترم پیدا نشد')
                    existing = ClassSlotEnrollment.objects.filter(student=student, class_slot=slot).first()
                    already_here = bool(existing and existing.payment_verified and (not existing.is_carryover or existing.carryover_confirmed))
                    warning = disciplinary_guard(request, [student], skip_unregistered=True)
                    if warning:
                        raise ValueError('هشدار انضباطی/بدهی دارد؛ این فرد را تکی و با تأیید هشدار ثبت کنید')
                    if not _slot_gender_ok(slot, student.gender):
                        raise ValueError('جنسیت فرد با کلاس انتخاب‌شده مغایرت دارد')
                    gray = next(iter(gray_enrollments(student, saved.term_id)), None)
                    method = gray.payment_method if gray else ClassSlotEnrollment.PaymentMethod.CASH
                    amount = gray.tuition_amount if gray else 0
                    discount = gray.discount_percent if gray else 0
                    if method == ClassSlotEnrollment.PaymentMethod.WALLET:
                        method, amount = ClassSlotEnrollment.PaymentMethod.CASH, 0  # کسر دوباره از کیف پول انجام نشود
                    _enrollment, error = register_student_in_slot(
                        student, slot, payment_method=method, tuition_amount=amount, discount_percent=discount,
                        pos_reference_code=(gray.pos_reference_code if gray else '') or '',
                    )
                    if error:
                        raise ValueError(error)
                    conditions = Q()
                    if adapter.national_code:
                        conditions |= Q(national_code=adapter.national_code)
                    if adapter.phone:
                        conditions |= Q(phone=adapter.phone)
                    if conditions:
                        UnregisteredStudent.objects.filter(term=saved.term, status=UnregisteredStudent.Status.TRACKING).filter(conditions).update(
                            status=UnregisteredStudent.Status.REGISTERED, registered_at=timezone.now(),
                        )
                    done.append({'key': key, 'name': label, 'class_number': slot.number})
            except ValueError as exc:
                failed.append({'key': key, 'name': label, 'error': str(exc)})
            except Exception:  # یک نفر خراب، بقیه را متوقف نکند
                import logging
                logging.getLogger(__name__).exception('bulk dropout register failed for %s', key)
                failed.append({'key': key, 'name': label, 'error': 'خطای پیش‌بینی‌نشده؛ این فرد را تکی ثبت کنید'})
        return Response({'registered_count': len(done), 'failed_count': len(failed), 'registered': done, 'failed': failed})
