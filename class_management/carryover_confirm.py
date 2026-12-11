"""
ثبت‌نام قطعیِ «انتقالی‌های منتظر ثبت‌نام» از روی Excelِ افرادِ ثبت‌نام‌قطعی‌شده.

Excel با همهٔ منتظرهای ترم مقصد (ثبت‌نام خاکستری) مقایسه می‌شود، نه فقط ردیف‌های یک لیست.
  preview : فقط خواندن؛ سطح/کلاس ترم جاری و ترم بعدِ افراد مشترک را برمی‌گرداند.
  commit  : تطبیق دوباره در سرور انجام می‌شود و فقط افراد انتخاب‌شده در همان کلاس خاکستری قطعی می‌شوند.
"""
import logging

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.menu_permissions import can_edit_menu
from .carryover import DEBTOR_CARRY_DESCRIPTION, finalize_registration
from .disciplinary import person_reasons
from .models import ClassSlotEnrollment, DropoutExtractList
from .teacher_status import teacher_status
from .views import ClassSlotExcelImportView
from .teacher_status import teacher_display as _teacher_display

MAX_ROWS = 5000


def _code(value):
    code = ClassSlotExcelImportView._national_code_key(value)
    return code if len(code) == 10 else ''


def _phone(value):
    phone = ClassSlotExcelImportView._national_code_key(value)
    if len(phone) == 10 and phone.startswith('9'):
        phone = '0' + phone
    return phone if len(phone) == 11 else ''


def _name(first, last):
    value = f'{first or ""} {last or ""}'.replace('ي', 'ی').replace('ك', 'ک').replace('‌', ' ')
    return ' '.join(value.split()).casefold()


def _is_confirmed(enrollment):
    return enrollment.payment_verified and (not enrollment.is_carryover or enrollment.carryover_confirmed)


class _PeopleIndex:
    """تطبیق با کد ملی؛ در نبود کد ملی در یکی از دو طرف، موبایل همراه با نام کامل."""

    def __init__(self, students):
        self.by_code, self.by_phone_name = {}, {}
        for student in students:
            code, phone = _code(student.national_code), _phone(student.phone)
            if code:
                self.by_code[code] = student
            if phone:
                key = (phone, _name(student.first_name, student.last_name))
                self.by_phone_name.setdefault(key, {})[student.pk] = student

    def find(self, row):
        code = _code(row.get('national_code'))
        if code and code in self.by_code:
            return self.by_code[code]
        phone, name = _phone(row.get('phone')), _name(row.get('first_name'), row.get('last_name'))
        if not phone or not name:
            return None
        candidates = [
            student for student in self.by_phone_name.get((phone, name), {}).values()
            # دو کد ملیِ معتبر و متفاوت یعنی دو شخص مستقل
            if not (code and _code(student.national_code))
        ]
        return candidates[0] if len(candidates) == 1 else None


def _slot_info(slot):
    if not slot:
        return None
    return {
        'level': slot.assigned_level or '', 'class_number': slot.number, 'day': slot.day_type_display or '',
        'time_slot': slot.time_slot or '', 'teacher': _teacher_display(slot),
    }


def match_waiting(term_id, source_term_id, excel_rows):
    """(matched, unmatched, waiting_total). هر عضو matched: {student, gray, row_payload}."""
    enrollments = list(ClassSlotEnrollment.objects.filter(
        class_slot__term_id=term_id, student__role='student',
    ).select_related('student', 'class_slot', 'class_slot__carried_from_slot').order_by('class_slot__number', 'id'))
    confirmed = {e.student_id: e for e in enrollments if _is_confirmed(e)}
    waiting = {}
    for e in enrollments:
        if e.is_carryover and not e.carryover_confirmed and e.payment_verified and e.student_id not in confirmed:
            waiting.setdefault(e.student_id, e)

    waiting_index = _PeopleIndex([e.student for e in waiting.values()])
    confirmed_index = _PeopleIndex([e.student for e in confirmed.values()])
    found, unmatched, seen = [], [], set()
    for row in excel_rows:
        student = waiting_index.find(row)
        if student:
            if student.pk not in seen:
                seen.add(student.pk)
                found.append(waiting[student.pk])
            continue
        registered = confirmed_index.find(row)
        first, last = str(row.get('first_name') or '').strip(), str(row.get('last_name') or '').strip()
        if not (first or last or _code(row.get('national_code')) or _phone(row.get('phone'))):
            continue
        unmatched.append({
            'name': f'{first} {last}'.strip(), 'national_code': _code(row.get('national_code')),
            'phone': _phone(row.get('phone')),
            'reason': (f'قبلاً ثبت‌نام قطعی شده (کلاس {confirmed[registered.pk].class_slot.number})' if registered
                       else 'در فهرست منتظر ثبت‌نام این ترم نیست'),
        })

    # کلاس ترم جاری (مبدأ) هر فرد
    source_ids = {e.carried_from_term_id or source_term_id for e in found} - {None}
    previous = {}
    if source_ids:
        for e in ClassSlotEnrollment.objects.filter(
            class_slot__term_id__in=source_ids, student_id__in=[g.student_id for g in found],
        ).select_related('class_slot').order_by('id'):
            if _is_confirmed(e):
                previous.setdefault((e.student_id, e.class_slot.term_id), []).append(e.class_slot)

    matched = []
    for gray in found:
        student = gray.student
        origin = gray.class_slot.carried_from_slot
        slots = previous.get((student.pk, gray.carried_from_term_id or source_term_id), [])
        current = next((s for s in slots if origin and s.pk == origin.pk), slots[0] if slots else origin)
        reasons, _count = person_reasons(student, skip_unregistered=True)
        matched.append({'student': student, 'gray': gray, 'payload': {
            'key': student.pk,
            'first_name': student.first_name, 'last_name': student.last_name,
            'national_code': student.national_code or '', 'phone': student.phone or '',
            'current': _slot_info(current),
            'next': {**_slot_info(gray.class_slot),
                     'teacher': teacher_status(gray.class_slot, current.teacher_name if current else '')['label']},
            'warning': '؛ '.join(item['text'] for item in reasons),
        }})
    matched.sort(key=lambda m: (m['gray'].class_slot.number, m['student'].last_name, m['student'].first_name))
    return matched, unmatched, len(waiting)


_FEMALE_WORDS = ('خانم', 'زن', 'دختر', 'female', 'woman', 'girl')
_MALE_WORDS = ('آقا', 'مرد', 'پسر', 'male', 'man', 'boy')


def _gender_word(value):
    text = str(value or '').strip().casefold()
    if not text:
        return ''
    if any(text.startswith(word) for word in _FEMALE_WORDS):
        return 'female'
    if any(text.startswith(word) for word in _MALE_WORDS):
        return 'male'
    return ''


def _class_gender_ok(class_item, gender):
    class_gender = str(class_item.get('gender') or 'mixed')
    if not gender or class_gender == 'mixed':
        return True
    return (class_gender == 'girls' and gender == 'female') or (class_gender == 'boys' and gender == 'male')


def _annotate_newcomers(saved, people, classes, excel_rows):
    """
    برای هر فرد جدید:
    - جنسیت: اول از کلاسِ ترم قبل (روز فرد = آقا، روز زوج = خانم)، بعد پروندهٔ سامانه، بعد ستون جنسیت Excel؛
    - سطح: اگر آزمون تعیین‌سطح ندارد، از آخرین سطح/آخرین ثبت‌نام او حدس زده می‌شود (قابل تغییر در رابط)؛
    - کلاس پیشنهادی: فقط کلاسِ ترم مقصد که با جنسیت فرد بخواند یا مختلط باشد.
    """
    from django.contrib.auth import get_user_model
    from leads.views import _gender_from_enrolled_slot, _register_class_options
    from .views import _compute_level_suggestion

    excel_gender = {}
    for row in excel_rows:
        gender = _gender_word(row.get('gender') or row.get('sex') or row.get('جنسیت'))
        if not gender:
            continue
        if _code(row.get('national_code')):
            excel_gender[('c', _code(row.get('national_code')))] = gender
        if _phone(row.get('phone')):
            excel_gender[('p', _phone(row.get('phone')))] = gender

    ids = [p['student_id'] for p in people if p.get('student_id')]
    students = {u.pk: u for u in get_user_model().objects.filter(pk__in=ids)} if ids else {}
    last_slot = {}
    if ids:
        for e in ClassSlotEnrollment.objects.filter(
            student_id__in=ids, payment_verified=True, class_slot__term__isnull=False,
        ).exclude(class_slot__term_id=saved.term_id).exclude(
            is_carryover=True, carryover_confirmed=False,
        ).select_related('class_slot', 'class_slot__term').order_by(
            'class_slot__term__year', 'class_slot__term__term_number', 'id',
        ):
            last_slot[e.student_id] = e.class_slot

    def level_key(value):
        return ''.join(str(value or '').split()).replace('_', '').replace('-', '').casefold()

    def pick_class(level, gender):
        options = [c for c in classes if level_key(c.get('assigned_level')) == level_key(level) and _class_gender_ok(c, gender)]
        if not options:
            return None

        def seats(item):
            try:
                return int(item.get('real_seats_left', item.get('seats_left')))
            except (TypeError, ValueError):
                return -1
        return max(options, key=lambda c: (seats(c) > 0, seats(c), -int(c.get('number') or 0), -int(c.get('id') or 0)))

    for index, person in enumerate(people):
        student = students.get(person.get('student_id'))
        gender, source = _gender_from_enrolled_slot(last_slot.get(person.get('student_id'))), 'کلاس ترم قبل'
        if not gender and student and student.gender in ('female', 'male'):
            gender, source = student.gender, 'پروندهٔ زبان‌آموز'
        if not gender:
            gender = (excel_gender.get(('c', _code(person.get('national_code')))) or excel_gender.get(('p', _phone(person.get('phone')))) or '')
            source = 'فایل Excel' if gender else ''
        person['gender'], person['gender_source'] = gender, source

        placement = str(person.get('placement_level') or '').strip()
        level, level_source = placement, 'placement' if placement else ''
        if not level:
            hint = ''
            if student:
                try:
                    hint = str(_compute_level_suggestion(student).get('level') or '').strip()
                except Exception:  # حدس سطح نباید پیش‌نمایش را خراب کند
                    hint = ''
            hint = hint or str(person.get('unverified_excel_level') or '').strip()
            if hint and index < 400:
                try:
                    _lvl, progressive = _register_class_options(saved.term_id, student, hint, [], gender, progressive_levels=True)
                except Exception:
                    progressive = []
                if progressive:
                    level, level_source = str(progressive[0].get('assigned_level') or '').strip(), 'previous'
        person['suggested_level'], person['suggested_level_source'] = level, level_source
        chosen = pick_class(level, gender) if level else None
        person['suggested_class_id'] = chosen.get('id') if chosen else None
        person['suggested_class_number'] = chosen.get('number') if chosen else None


def find_newcomers(saved, excel_rows, unmatched):
    """
    افراد Excel که منتظر ثبت‌نام نبوده‌اند و در ترم مقصد پرونده‌ای ندارند (ورودی جدید یا برگشته از ترم‌های قبل)،
    با سطح و کلاس پیشنهادی از آزمون تعیین‌سطح تکمیل‌شده. ثبت آن‌ها از مسیر refresh-confirm (ثبت دستی) انجام می‌شود.
    """
    from .dropout_extract import _carryover_excel_matches
    _matches, people, levels, classes = _carryover_excel_matches(saved, excel_rows)
    ids = [p['student_id'] for p in people if p.get('student_id')]
    last = {}
    if ids:
        for e in ClassSlotEnrollment.objects.filter(
            student_id__in=ids, payment_verified=True, class_slot__term__isnull=False,
        ).exclude(class_slot__term_id=saved.term_id).exclude(
            is_carryover=True, carryover_confirmed=False,
        ).select_related('class_slot', 'class_slot__term').order_by(
            'class_slot__term__year', 'class_slot__term__term_number', 'id',
        ):
            last[e.student_id] = f'{e.class_slot.term.title} — سطح {e.class_slot.assigned_level or "—"}'
    for person in people:
        person['last_enrollment'] = last.get(person.get('student_id'), '')
    _annotate_newcomers(saved, people, classes, excel_rows)

    codes = {_code(p.get('national_code')) for p in people} - {''}
    phone_names = {(_phone(p.get('phone')), _name(p.get('first_name'), p.get('last_name'))) for p in people}
    rest = [
        row for row in unmatched
        if not (row['national_code'] in codes or (row['phone'] and (row['phone'], _name(row['name'], '')) in phone_names))
    ]
    return people, levels, classes, rest


class DropoutExtractCarryoverConfirmView(APIView):
    """
    POST {list_id, rows:[…Excel…], action:'preview'}
    POST {list_id, rows, action:'commit', keys:[student_id], accepted_warnings:[student_id]}
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            saved = DropoutExtractList.objects.select_related('term', 'source_term').get(
                pk=int(request.data.get('list_id')), mode='carryover')
        except (DropoutExtractList.DoesNotExist, TypeError, ValueError):
            return Response({'error': 'لیست انتقالی پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        rows = request.data.get('rows')
        if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
            return Response({'error': 'فایل Excel ثبت‌نام‌قطعی‌شده‌ها را وارد کنید'}, status=status.HTTP_400_BAD_REQUEST)
        if len(rows) > MAX_ROWS:
            return Response({'error': 'فایل Excel بیش از ۵۰۰۰ ردیف دارد'}, status=status.HTTP_400_BAD_REQUEST)
        action = request.data.get('action') or 'preview'
        if action not in ('preview', 'commit'):
            return Response({'error': 'درخواست نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)

        matched, unmatched, waiting_total = match_waiting(saved.term_id, saved.source_term_id, rows)
        if action == 'preview':
            newcomers, levels, classes, unmatched = find_newcomers(saved, rows, unmatched)
            return Response({
                'newcomers': newcomers, 'levels': levels, 'classes': classes,
                'term_title': saved.term.title,
                'source_title': saved.source_term.title if saved.source_term_id else 'ترم جاری',
                'excel_count': len(rows), 'waiting_total': waiting_total,
                'matched': [m['payload'] for m in matched], 'unmatched': unmatched,
            })

        try:
            keys = {int(k) for k in request.data.get('keys') or []}
            accepted = {int(k) for k in request.data.get('accepted_warnings') or []}
        except (TypeError, ValueError):
            return Response({'error': 'فهرست انتخاب‌شده معتبر نیست'}, status=status.HTTP_400_BAD_REQUEST)
        if not keys:
            return Response({'error': 'هیچ فردی انتخاب نشده است'}, status=status.HTTP_400_BAD_REQUEST)

        current = {m['student'].pk: m for m in matched}
        done, failed = [], []
        for key in keys:
            item = current.get(key)
            if not item:
                failed.append({'key': key, 'name': str(key), 'error': 'دیگر در فهرست منتظر ثبت‌نام نیست'})
                continue
            student, payload = item['student'], item['payload']
            name = f'{student.first_name} {student.last_name}'.strip()
            if payload['warning'] and key not in accepted:
                failed.append({'key': key, 'name': name, 'error': payload['warning']})
                continue
            try:
                with transaction.atomic():
                    if not self._confirm(student, item['gray'], saved.term_id):
                        failed.append({'key': key, 'name': name, 'error': 'وضعیت این فرد تغییر کرده؛ دوباره بررسی کنید'})
                        continue
                done.append({'key': key, 'name': name, 'class_number': item['gray'].class_slot.number,
                             'level': item['gray'].class_slot.assigned_level or ''})
            except Exception:  # خطای یک نفر بقیه را متوقف نکند
                logging.getLogger(__name__).exception('carryover confirm failed for %s', key)
                failed.append({'key': key, 'name': name, 'error': 'خطای پیش‌بینی‌نشده؛ این فرد را تکی ثبت کنید'})
        return Response({'registered_count': len(done), 'registered': done,
                         'failed_count': len(failed), 'failed': failed})

    @staticmethod
    def _confirm(student, gray, term_id):
        """خاکستری ← ثبت‌نام قطعی در همان کلاس، و خروج از لیست‌های پیگیری همان ترم."""
        from leads.models import Debtor, auto_mark_unregistered_registered

        enrollment = ClassSlotEnrollment.objects.select_for_update().filter(
            pk=gray.pk, is_carryover=True, carryover_confirmed=False, payment_verified=True,
        ).select_related('class_slot').first()
        if not enrollment:
            return False
        enrollment.carryover_confirmed = True
        enrollment.save(update_fields=['carryover_confirmed'])
        finalize_registration(student, enrollment.class_slot)
        auto_mark_unregistered_registered(student, term_id, enrollment.class_slot_id)
        # انتقالی‌ای که قبلاً از «منتظر ثبت‌نام» به پیگیری شهریه برده شده است
        # فقط ردیفِ ساخته‌شده توسط «انتقال کلاس»؛ بدهی‌های دستی/واقعی دست نمی‌خورند.
        Debtor.objects.filter(
            Q(carried_from_term__isnull=False) | Q(description=DEBTOR_CARRY_DESCRIPTION),
            term_id=term_id, student=student, status=Debtor.Status.PENDING,
        ).update(status=Debtor.Status.SETTLED, settled_at=timezone.now(), awaiting_registration=False)
        return True
