"""مقایسهٔ ثبت‌نام‌های «بازهٔ پیش‌ثبت‌نام» هر ترم با سایر ترم‌ها (به تفکیک سطح، رده سنی و جنسیت)."""
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from datetime import datetime
import jdatetime

from accounts.menu_permissions import can_edit_menu, can_view_menu
from .models import ClassSlotEnrollment, Term
from level_tests.models import StandardLevel

AGE_LABELS = {'kids': 'کودک', 'teen': 'نوجوان', 'adult': 'بزرگسال', '': 'نامشخص'}
GENDER_LABELS = {'female': 'خانم', 'male': 'آقا', 'unknown': 'نامشخص'}


def _digits(value):
    table = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')
    return ''.join(ch for ch in str(value or '').translate(table) if ch.isdigit())


def _jalali_text(day):
    return jdatetime.date.fromgregorian(date=day).strftime('%Y/%m/%d') if day else ''


class TermPreRegistrationComparisonView(APIView):
    """
    GET: برای هر ترم، تعداد زبان‌آموزان یکتایی که ثبت‌نام قطعی‌شان در بازهٔ پیش‌ثبت‌نام همان ترم
    (از «شروع پیش‌ثبت‌نام» تا هفت روز) انجام شده؛ تفکیک سطح × رده سنی × جنسیت.
    ملاک «ثبت‌نام قطعی» و تاریخ ثبت‌نام دقیقاً مثل TermEnrollmentTimelineView است.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not (can_view_menu(request.user, 'class-management') or can_edit_menu(request.user, 'class-management')):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)

        terms = list(Term.objects.all().order_by('start_date', 'id'))
        term_by_id = {term.id: term for term in terms}
        age_by_level = {}
        for std in StandardLevel.objects.all():
            age_by_level[str(std.code).strip().lower()] = std.age_group or ''

        # هر فرد در هر ترم یک بار؛ با زودترین ثبت‌نامِ قطعی‌اش
        first_registration = {}
        tuition_by_key = {}  # (term_id, identity) -> مجموع شهریهٔ ثبت‌نام‌های قطعی همان فرد در همان ترم
        enrollments = ClassSlotEnrollment.objects.filter(
            class_slot__term_id__in=term_by_id.keys(), student__role='student', payment_verified=True,
        ).filter(Q(is_carryover=False) | Q(carryover_confirmed=True)).select_related('student', 'class_slot').order_by('created_at', 'id')
        for enrollment in enrollments.iterator(chunk_size=2000):
            student, slot = enrollment.student, enrollment.class_slot
            term = term_by_id.get(slot.term_id)
            if not term:
                continue
            registered_at = enrollment.created_at
            if timezone.is_naive(registered_at):
                registered_at = timezone.make_aware(registered_at, timezone.get_current_timezone())
            # ردیف انتقالیِ تاییدشده که پیش از شروع پیش‌ثبت‌نام ساخته شده، در روز شروع پیش‌ثبت‌نام حساب می‌شود
            if (enrollment.is_carryover and enrollment.carryover_confirmed and term.pre_registration_start
                    and timezone.localtime(registered_at).date() < term.pre_registration_start):
                registered_at = timezone.make_aware(
                    datetime.combine(term.pre_registration_start, datetime.min.time()), timezone.get_current_timezone())
            key = (slot.term_id, _digits(student.national_code) or f'id:{student.id}')
            level = (slot.assigned_level or '').strip() or 'بدون سطح'
            gender = student.gender if student.gender in ('female', 'male') else 'unknown'
            tuition_by_key[key] = tuition_by_key.get(key, 0) + int(enrollment.tuition_amount or 0)
            previous = first_registration.get(key)
            if previous is None or registered_at < previous['at']:
                first_registration[key] = {'at': registered_at, 'level': level, 'gender': gender}

        counts = {}  # (term_id, level, age_group, gender) -> count
        registration_income_by_term = {}
        pre_registration_count_by_term = {}
        pre_registration_income_by_term = {}
        for (term_id, _identity), person in first_registration.items():
            term = term_by_id[term_id]
            registered_date = timezone.localtime(person['at']).date()
            in_window = bool(term.pre_registration_start and term.pre_registration_start <= registered_date <= term.pre_registration_end)
            if in_window:
                age = age_by_level.get(person['level'].lower(), '')
                cell = (term_id, person['level'], age, person['gender'])
                counts[cell] = counts.get(cell, 0) + 1
                pre_registration_count_by_term[term_id] = pre_registration_count_by_term.get(term_id, 0) + 1
                pre_registration_income_by_term[term_id] = pre_registration_income_by_term.get(term_id, 0) + int(term.pre_registration_tuition or 0)
            else:
                registration_income_by_term[term_id] = registration_income_by_term.get(term_id, 0) + int(term.regular_tuition or 0)

        levels = sorted({cell[1] for cell in counts}, key=str.casefold)
        terms_payload = [{
            'id': term.id, 'title': term.title, 'year': term.year, 'term_number': term.term_number,
            'has_window': bool(term.pre_registration_start),
            'window_start_jalali': _jalali_text(term.pre_registration_start),
            'window_end_jalali': _jalali_text(term.pre_registration_end),
            'total': sum(value for cell, value in counts.items() if cell[0] == term.id),
            'pre_registration_tuition': int(term.pre_registration_tuition or 0),
            'regular_tuition': int(term.regular_tuition or 0),
            'pre_registration_income': pre_registration_income_by_term.get(term.id, 0),
            'registration_income': registration_income_by_term.get(term.id, 0),
            'total_income': pre_registration_income_by_term.get(term.id, 0) + registration_income_by_term.get(term.id, 0),
            'income': registration_income_by_term.get(term.id, 0),
        } for term in terms]
        cells = [{
            'term_id': term_id, 'level': level, 'age_group': age, 'age_label': AGE_LABELS.get(age, 'نامشخص'),
            'gender': gender, 'gender_label': GENDER_LABELS[gender], 'count': count,
        } for (term_id, level, age, gender), count in sorted(counts.items(), key=lambda item: (item[0][0], item[0][1].casefold(), item[0][2], item[0][3]))]
        return Response({
            'terms': terms_payload, 'levels': levels, 'cells': cells,
            'age_groups': [{'key': key, 'label': label} for key, label in AGE_LABELS.items()],
            'genders': [{'key': key, 'label': label} for key, label in GENDER_LABELS.items()],
            'generated_at': timezone.now().isoformat(),
        })
