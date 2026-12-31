import jdatetime
from django.db import models, transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from accounts.models import User
from accounts.menu_permissions import can_edit_menu
from .models import MissedExamFollowup, Term, infer_age_group_from_level
from .teacher_status import teacher_display as _teacher_display


def _allowed(user):
    return can_edit_menu(user, 'class-management') or can_edit_menu(user, 'followups') or user.role in ('admin', 'office', 'employee')


def _can_manage(user):
    return user.role in ('admin', 'office') or can_edit_menu(user, 'class-management')


def _resequence(term_id):
    """شمارهٔ ردیف‌های یک ترم را پشت‌سرهم (۱، ۲، ۳، …) و بدون تکرار نگه می‌دارد؛ ترتیب قبلی حفظ می‌شود."""
    rows = list(MissedExamFollowup.objects.filter(term_id=term_id).order_by('row_number', 'id').only('id', 'row_number'))
    changed = []
    for number, row in enumerate(rows, start=1):
        if row.row_number != number:
            row.row_number = number
            changed.append(row)
    if changed:
        MissedExamFollowup.objects.bulk_update(changed, ['row_number'])


def _payload(row):
    local = timezone.localtime(row.contacted_at) if row.contacted_at else None
    full = row.completed_by.get_full_name().strip() if row.completed_by else ''
    labels = dict(MissedExamFollowup.EXAM_TYPES)
    exam_types = row.exam_types or ([row.exam_type] if row.exam_type else [])
    return {'id': row.id, 'term_id': row.term_id, 'term_title': row.term.title if row.term_id else '', 'row_number': row.row_number, 'student_id': row.student_id, 'first_name': row.first_name,
        'last_name': row.last_name, 'national_code': row.national_code, 'phone': row.phone,
        'non_attendance_reason': row.non_attendance_reason,
        'full_name': f'{row.first_name} {row.last_name}'.strip(), 'exam_types': exam_types,
        'exam_labels': [labels.get(value, value) for value in exam_types],
        'level': row.level, 'age_group': row.age_group, 'exam_type': row.exam_type, 'assigned_to': row.assigned_to_id,
        'assigned_name': row.assigned_to.get_full_name().strip() if row.assigned_to else '', 'completed': row.completed,
        'no_answer': row.no_answer, 'respondent_name': row.respondent_name, 'contacted_at': row.contacted_at.isoformat() if row.contacted_at else None,
        'contacted_at_jalali': jdatetime.datetime.fromgregorian(datetime=local).strftime('%Y/%m/%d - %H:%M') if local else '',
        'completed_by_name': full, 'exam_label': dict(MissedExamFollowup.EXAM_TYPES).get(row.exam_type, row.exam_type), 'class_schedule': _class_schedule(row)}


def _previous_term(term):
    """ترم بلافاصله قبل از ترم داده‌شده را بر اساس سال و شمارهٔ ترم پیدا می‌کند."""
    if not term:
        return None
    return Term.objects.filter(
        models.Q(year__lt=term.year) | models.Q(year=term.year, term_number__lt=term.term_number)
    ).order_by('-year', '-term_number').first()


def _previous_term_warning_map(rows):
    """برای هر ردیف، وجود سابقهٔ امتحان‌ندادن همان فرد در ترم قبل را مشخص می‌کند."""
    term_ids = {row.term_id for row in rows}
    previous_by_term = {}
    for term in Term.objects.filter(id__in=term_ids):
        previous = _previous_term(term)
        if previous:
            previous_by_term[term.id] = previous
    previous_ids = {term.id for term in previous_by_term.values()}
    if not previous_ids:
        return {}
    previous_rows = MissedExamFollowup.objects.filter(term_id__in=previous_ids).values('term_id', 'student_id', 'national_code')
    keys = {(item['term_id'], 'student', item['student_id']) for item in previous_rows if item['student_id']}
    keys.update((item['term_id'], 'national_code', item['national_code']) for item in previous_rows if item['national_code'])
    result = {}
    for row in rows:
        previous = previous_by_term.get(row.term_id)
        if not previous:
            continue
        has_previous = (previous.id, 'student', row.student_id) in keys if row.student_id else False
        if not has_previous and row.national_code:
            has_previous = (previous.id, 'national_code', row.national_code) in keys
        if has_previous:
            result[row.id] = {'previous_term_title': previous.title, 'has_previous_term_missed': True}
    return result


def _history_chart_stats(rows):
    """آمار افراد یکتا به تفکیک ترم، سطح، ردهٔ سنی و نوع آزمون برای نمودار تاریخچه."""
    labels = dict(MissedExamFollowup.EXAM_TYPES)
    age_labels = dict(MissedExamFollowup.AGE_GROUPS)
    identity_sets, term_meta = {}, {}
    for row in rows:
        identity = f'student:{row.student_id}' if row.student_id else f'national_code:{row.national_code or row.id}'
        term_meta[row.term_id] = {'term_title': row.term.title if row.term_id else '', 'year': row.term.year if row.term_id else None, 'term_number': row.term.term_number if row.term_id else None}
        for exam_type in (row.exam_types or ([row.exam_type] if row.exam_type else [])):
            key = (row.term_id, row.level or 'نامشخص', row.age_group or 'نامشخص', exam_type)
            identity_sets.setdefault(key, set()).add(identity)
    stats = []
    for (term_id, level, age_group, exam_type), people in identity_sets.items():
        meta = term_meta[term_id]
        stats.append({'term_id': term_id, 'term_title': meta['term_title'], 'year': meta['year'], 'term_number': meta['term_number'], 'level': level, 'age_group': age_group, 'age_group_label': age_labels.get(age_group, age_group), 'exam_type': exam_type, 'exam_label': labels.get(exam_type, exam_type), 'count': len(people)})
    return sorted(stats, key=lambda item: (item['year'] or 0, item['term_number'] or 0, item['level'], item['age_group'], item['exam_label']))




def _class_schedule(row):
    """All registered class slots for this student in the missed-exam row's term."""
    from .models import ClassSlotEnrollment
    student_id = row.student_id
    if not student_id and row.national_code:
        from accounts.models import User
        student_id = User.objects.filter(role='student', national_code=row.national_code).values_list('id', flat=True).first()
    if not student_id:
        return []
    weekday_fa = {
        'saturday': 'شنبه', 'sunday': 'یکشنبه', 'monday': 'دوشنبه',
        'tuesday': 'سه‌شنبه', 'wednesday': 'چهارشنبه', 'thursday': 'پنجشنبه', 'friday': 'جمعه',
    }
    slots = ClassSlotEnrollment.objects.filter(
        student_id=student_id, class_slot__term_id=row.term_id,
    ).select_related('class_slot').order_by('class_slot__number', 'class_slot__time_slot')
    result = []
    for enrollment in slots:
        slot = enrollment.class_slot
        days = list(slot.schedule_days or [])
        if slot.day_type == 'even':
            days = ['saturday', 'monday', 'wednesday']
        elif slot.day_type == 'odd':
            days = ['sunday', 'tuesday', 'thursday']
        elif slot.day_type in ('thursday_morning', 'thursday_evening'):
            days = ['thursday']
        elif slot.day_type in ('friday', 'friday_morning', 'friday_evening'):
            days = ['friday']
        day_text = '، '.join(weekday_fa.get(day, str(day)) for day in days) or slot.get_day_type_display()
        result.append({
            'class_number': slot.number,
            'teacher': _teacher_display(slot) or 'نامشخص',
            'days': day_text,
            'time': slot.time_slot or 'نامشخص',
        })
    return result

def _sync_missed_exam_archive(term_id):
    """Archive a term when every row has a recorded call outcome."""
    term = Term.objects.filter(pk=term_id).first()
    if not term:
        return
    rows = MissedExamFollowup.objects.filter(term_id=term_id)
    all_contacted = rows.exists() and not rows.filter(contacted_at__isnull=True).exists()
    if all_contacted and not term.missed_exam_archived_at:
        Term.objects.filter(pk=term_id, missed_exam_archived_at__isnull=True).update(missed_exam_archived_at=timezone.now())
    elif not all_contacted and term.missed_exam_archived_at:
        Term.objects.filter(pk=term_id).update(missed_exam_archived_at=None)


def _exam_options():
    """فهرست آزمون مطابق ستون‌های برگهٔ چاپ کلاس؛ Oral در چاپ برای همهٔ رده‌هاست."""
    common = [
        {'value': 'oral', 'label': 'Oral'},
        {'value': 'final', 'label': 'پایان‌ترم'},
    ]
    other = [
        {'value': 'writing1', 'label': 'Writing 1'},
        {'value': 'midterm', 'label': 'میان‌ترم'},
        {'value': 'writing2', 'label': 'Writing 2'},
    ]
    return {'kids': common, 'teen': other + common, 'adult': other + common}


class MissedExamFollowupView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _allowed(request.user): return Response({'error': 'دسترسی ندارید'}, status=403)
        search = request.query_params.get('search')
        if search is not None:
            if not _can_manage(request.user): return Response({'error': 'دسترسی جستجوی دانش‌آموز ندارید'}, status=403)
            from .models import ClassSlotEnrollment
            query = ' '.join(search.split())
            term_id = request.query_params.get('term_id')
            if len(query) < 2 or not term_id:
                return Response({'results': []})
            enrollments = ClassSlotEnrollment.objects.filter(
                class_slot__term_id=term_id, payment_verified=True,
            ).select_related('student', 'class_slot')
            from django.db.models import Q
            if query.replace(' ', '').isdigit():
                enrollments = enrollments.filter(student__national_code__icontains=query.replace(' ', ''))
            else:
                for token in query.split():
                    enrollments = enrollments.filter(
                        Q(student__first_name__icontains=token) | Q(student__last_name__icontains=token)
                    )
            results, seen = [], set()
            for enrollment in enrollments.order_by('student__last_name', 'student__first_name', 'class_slot__number')[:40]:
                student, slot = enrollment.student, enrollment.class_slot
                if student.id in seen:
                    continue
                seen.add(student.id)
                results.append({
                    'student_id': student.id, 'first_name': student.first_name or '',
                    'last_name': student.last_name or '', 'national_code': student.national_code or '',
                    'level': slot.assigned_level or '', 'age_group': infer_age_group_from_level(slot.assigned_level) or '',
                    'class_number': slot.number, 'phone': student.phone or '',
                })
            return Response({'results': results})
        # تازه‌ترین ردیف‌ها بالای جدول می‌آیند و بعد از باز کردن دوباره هم همین ترتیب حفظ می‌شود.
        qs = MissedExamFollowup.objects.select_related('assigned_to', 'completed_by', 'term')
        history_mode = request.query_params.get('history') == '1'
        archive_mode = request.query_params.get('archive') == '1'
        if not history_mode:
            qs = qs.filter(term__missed_exam_archived_at__isnull=not archive_mode)
        term_id = request.query_params.get('term_id')
        if term_id: qs = qs.filter(term_id=term_id)
        if history_mode:
            history_search = ' '.join((request.query_params.get('history_search') or '').split())
            student_id = request.query_params.get('student_id')
            if student_id: qs = qs.filter(student_id=student_id)
            if history_search:
                from django.db.models import Q
                for token in history_search.split():
                    qs = qs.filter(Q(first_name__icontains=token) | Q(last_name__icontains=token) | Q(national_code__icontains=token) | Q(phone__icontains=token))
        assigned = request.query_params.get('assigned_to')
        if assigned:
            if str(assigned) != str(request.user.id) and request.user.role not in ('admin', 'office') and not can_edit_menu(request.user, 'class-management'):
                return Response({'error': 'فقط موارد ارجاع‌شده به شما قابل مشاهده است'}, status=403)
            qs = qs.filter(assigned_to_id=assigned)
        elif request.user.role == 'employee' and not can_edit_menu(request.user, 'class-management'):
            qs = qs.filter(assigned_to=request.user)
        if request.query_params.get('no_answer') == '1': qs = qs.filter(no_answer=True, completed=False)
        if not archive_mode and not history_mode:
            for tid in list(qs.order_by().values_list('term_id', flat=True).distinct()):
                _resequence(tid)  # ردیف‌های قدیمی با شمارهٔ تکراری هم اصلاح می‌شوند
        qs = qs.order_by('term__start_date', 'term_id', 'row_number', 'id') if history_mode else qs.order_by('-row_number', '-id')
        terms = [
            {'id': item.id, 'title': item.title, 'year': item.year, 'term_number': item.term_number,
             'is_archived': bool(item.missed_exam_archived_at),
             'archived_at': item.missed_exam_archived_at.isoformat() if item.missed_exam_archived_at else '',
             'start_date': item.start_date.isoformat() if item.start_date else ''}
            for item in Term.objects.order_by('-year', 'term_number')
        ]
        rows = list(qs)
        previous_warnings = _previous_term_warning_map(rows) if not history_mode else {}
        items = [{**_payload(x), **previous_warnings.get(x.id, {}), 'reason_editable': _can_manage(request.user) or x.assigned_to_id == request.user.id} for x in rows]
        response = {'items': items, 'terms': terms, 'staff': [{'id':u.id,'name':u.get_full_name().strip() or u.username} for u in User.objects.filter(role__in=('admin','office','employee'),is_active=True).order_by('first_name','last_name')], 'can_manage': _can_manage(request.user), 'exam_options': _exam_options()}
        if history_mode:
            response['chart_stats'] = _history_chart_stats(rows)
        return Response(response)

    def post(self, request):
        if not _allowed(request.user): return Response({'error':'دسترسی ندارید'}, status=403)
        data=request.data
        action=data.get('action','create')
        if action == 'clear_assignments':
            # حذف کلی ارجاع‌های ترم (برای همهٔ کارمندان یا فقط یک کارمند)؛ خود ردیف‌ها و نتیجهٔ تماس‌ها دست‌نخورده می‌مانند.
            if not _can_manage(request.user): return Response({'error':'دسترسی ارجاع ندارید'},status=403)
            try:
                term_id = int(data['term_id'])
                employee_id = int(data['employee_id']) if data.get('employee_id') else None
            except (KeyError, TypeError, ValueError): return Response({'error':'ترم یا کارمند نامعتبر است'},status=400)
            rows = MissedExamFollowup.objects.filter(term_id=term_id, assigned_to__isnull=False, term__missed_exam_archived_at__isnull=True)
            if employee_id: rows = rows.filter(assigned_to_id=employee_id)
            employee_ids = list(rows.order_by().values_list('assigned_to_id', flat=True).distinct())
            cleared = rows.update(assigned_to=None)
            if employee_ids:
                from leads.views import _delete_followup_notices
                _delete_followup_notices('دانش‌آموزان امتحان‌نداده', employee_ids)
            return Response({'ok': True, 'cleared': cleared})
        if action == 'create':
            if not _can_manage(request.user): return Response({'error':'فقط مدیران می‌توانند ردیف جدید ثبت کنند'},status=403)
            try:
                age = data.get('age_group')
                exams = data.get('exam_types') or ([data.get('exam_type')] if data.get('exam_type') else [])
                if not isinstance(exams, list):
                    return Response({'error':'فهرست آزمون‌ها نامعتبر است'},status=400)
                exams = list(dict.fromkeys(exam for exam in exams if exam))
                if not exams: return Response({'error':'حداقل یک آزمون انتخاب کنید'},status=400)
                allowed={group:{item['value'] for item in options} for group, options in _exam_options().items()}
                if any(exam not in allowed.get(age,set()) for exam in exams): return Response({'error':'یکی از آزمون‌های انتخاب‌شده با ردهٔ سنی سازگار نیست'},status=400)
                last_name, level = str(data['last_name']).strip(), str(data['level']).strip()
                if not last_name or not level: return Response({'error':'نام خانوادگی و سطح را وارد کنید'},status=400)
                student_id = int(data['student_id']) if data.get('student_id') else None
                student = User.objects.filter(pk=student_id, role='student').first() if student_id else None
                if student_id and not student: return Response({'error':'دانش‌آموز انتخاب‌شده پیدا نشد'},status=400)
                merged = False
                with transaction.atomic():
                    term_id = int(data['term_id'])
                    Term.objects.filter(pk=term_id).update(missed_exam_archived_at=None)
                    row = None
                    if student:
                        row = MissedExamFollowup.objects.select_for_update().filter(term_id=term_id, student_id=student.id).first()
                    if row is None and data.get('national_code'):
                        row = MissedExamFollowup.objects.select_for_update().filter(
                            term_id=term_id, national_code=str(data.get('national_code')).strip(), student__isnull=True,
                        ).first()
                    if row:
                        existing_exams = row.exam_types or ([row.exam_type] if row.exam_type else [])
                        if set(existing_exams).intersection(exams):
                            return Response({'error': 'این فرد قبلاً با همین آزمون در فهرست بوده است'}, status=400)
                        merged = True
                        merged_exams = list(dict.fromkeys(existing_exams + exams))
                        row.exam_types = merged_exams
                        row.exam_type = merged_exams[0]
                        row.completed = False
                        row.no_answer = False
                        row.respondent_name = ''
                        row.contacted_at = None
                        row.completed_by = None
                        row.save(update_fields=['exam_types', 'exam_type', 'completed', 'no_answer', 'respondent_name', 'contacted_at', 'completed_by', 'updated_at'])
                    else:
                        # شمارهٔ ردیف همیشه خودکار و پشت‌سرهم است (آخرین شماره + ۱)؛ حتی بعد از بستن و باز کردن برنامه ادامه می‌یابد.
                        last_number = MissedExamFollowup.objects.filter(term_id=term_id).aggregate(m=models.Max('row_number'))['m'] or 0
                        row = MissedExamFollowup.objects.create(
                            term_id=term_id, row_number=last_number + 1,
                            student=student, first_name=str(data.get('first_name') or (student.first_name if student else '')).strip(),
                            last_name=last_name, national_code=str(data.get('national_code') or (student.national_code if student else '')).strip(),
                            phone=str(data.get('phone') or (student.phone if student else '')).strip(),
                            level=level, age_group=age, exam_type=exams[0], exam_types=exams,
                        )
                _resequence(term_id)
                row.refresh_from_db()
                return Response({**_payload(row), 'merged': merged},status=201)
            except (KeyError,TypeError,ValueError): return Response({'error':'اطلاعات ردیف ناقص یا نامعتبر است'},status=400)
        row=MissedExamFollowup.objects.filter(pk=data.get('id')).first()
        if not row: return Response({'error':'ردیف پیدا نشد'},status=404)
        if request.user.role == 'employee' and not can_edit_menu(request.user,'class-management') and row.assigned_to_id != request.user.id: return Response({'error':'این مورد به شما ارجاع نشده است'},status=403)
        if row.term.missed_exam_archived_at:
            return Response({'error':'این فهرست بایگانی شده و فقط قابل مشاهده است'}, status=409)
        if action == 'update_reason':
            if not (_can_manage(request.user) or row.assigned_to_id == request.user.id):
                return Response({'error': 'فقط مدیر یا کارمند ارجاع‌شده می‌تواند علت را ثبت کند'}, status=403)
            row.non_attendance_reason = str(data.get('non_attendance_reason') or '').strip()[:5000]
            row.save(update_fields=['non_attendance_reason', 'updated_at'])
            return Response(_payload(row))
        if action == 'delete':
            if request.user.role not in ('admin','office') and not can_edit_menu(request.user,'class-management'): return Response({'error':'دسترسی حذف ندارید'},status=403)
            term_id = row.term_id
            row.delete(); _resequence(term_id); _sync_missed_exam_archive(term_id)
            return Response({'ok':True})
        if action == 'assign':
            if not _can_manage(request.user): return Response({'error':'دسترسی ارجاع ندارید'},status=403)
            try: row.assigned_to_id=int(data['employee_id']) if data.get('employee_id') else None
            except (TypeError,ValueError): return Response({'error':'کارمند نامعتبر است'},status=400)
            row.save(update_fields=['assigned_to','updated_at'])
        elif action == 'call':
            row.contacted_at=timezone.now(); row.no_answer=bool(data.get('no_answer'))
            row.completed=not row.no_answer
            row.respondent_name=str(data.get('respondent_name') or '').strip() if row.completed else ''
            if row.completed and not row.respondent_name: return Response({'error':'نام فرد پاسخگو را وارد کنید'},status=400)
            row.completed_by=request.user if row.completed else None
            row.save()
            if row.no_answer:
                from leads.no_answer import record
                record('missed-exam', row.pk, request.user)
            _sync_missed_exam_archive(row.term_id)
        elif action == 'update':
            if not _can_manage(request.user): return Response({'error':'دسترسی ویرایش ندارید'},status=403)
            for key in ('row_number','last_name','level'):
                if key in data: setattr(row,key,data[key])
            row.save()
        return Response(_payload(row))
