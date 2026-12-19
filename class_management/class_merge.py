from collections import Counter

from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.menu_permissions import can_edit_menu
from .models import ClassSlot, ClassSlotEnrollment


def _parse_ids(request):
    raw_sources = request.data.get('source_slot_ids') or []
    if not isinstance(raw_sources, (list, tuple)):
        raise ValueError('کلاس‌های مبدأ باید به‌صورت فهرست ارسال شوند')
    try:
        source_ids = list(dict.fromkeys(int(value) for value in raw_sources))
        target_id = int(request.data.get('target_slot_id'))
    except (TypeError, ValueError):
        raise ValueError('کلاس مقصد و کلاس‌های مبدأ را به‌درستی انتخاب کنید')
    if not source_ids:
        raise ValueError('حداقل یک کلاس مبدأ انتخاب کنید')
    if target_id in source_ids:
        raise ValueError('کلاس مقصد نمی‌تواند هم‌زمان کلاس مبدأ باشد')
    return source_ids, target_id


def _class_info(slot):
    return {
        'id': slot.pk,
        'number': slot.number,
        'term_id': slot.term_id,
        'term_title': slot.term.title if slot.term_id else 'بدون ترم',
        'day_type_display': slot.get_day_type_display(),
        'time_slot': slot.time_slot,
        'assigned_level': slot.assigned_level or '',
        'teacher_name': slot.teacher_name or '',
        'enrolled_count': slot.enrollments.count(),
        'capacity': slot.capacity,
    }


def _makeup_plans(sources, target):
    from level_tests.models import StandardLevel

    levels = list(StandardLevel.objects.all().order_by('age_group', 'order', 'code'))
    available = [{'code': item.code, 'age_group': item.age_group} for item in levels]
    by_code = {item.code.strip().lower(): item for item in levels}
    target_level = by_code.get(str(target.assigned_level or '').strip().lower())
    plans = []
    for source in sources:
        source_level = by_code.get(str(source.assigned_level or '').strip().lower())
        enrolled_count = source.enrollments.count()
        age_jump = bool(enrolled_count and (
            not source_level or not target_level or source_level.age_group != target_level.age_group
        ))
        missing_levels = []
        if not age_jump and source_level and target_level and target_level.order > source_level.order:
            missing_levels = [
                item.code for item in levels
                if item.age_group == source_level.age_group
                and source_level.order < item.order < target_level.order
            ]
        plans.append({
            'source_slot_id': source.pk,
            'source_class_number': source.number,
            'source_level': source.assigned_level or '',
            'target_level': target.assigned_level or '',
            'enrolled_count': enrolled_count,
            'age_group_jump': age_jump,
            'suggested_levels': missing_levels,
            'manual_configuration_required': age_jump,
        })
    return plans, available


def _validated_makeup_settings(raw, plans):
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError('تنظیمات کلاس‌های جبرانی نامعتبر است')

    from level_tests.models import StandardLevel
    available_codes = {str(code).strip().lower(): code for code in StandardLevel.objects.values_list('code', flat=True)}
    normalized = {}
    for plan in plans:
        source_id = plan['source_slot_id']
        if not plan['enrolled_count']:
            continue
        entries = raw.get(str(source_id), raw.get(source_id, []))
        if not isinstance(entries, list):
            raise ValueError(f'تنظیمات جبرانی کلاس مبدأ {plan["source_class_number"]} نامعتبر است')
        if plan['manual_configuration_required'] and not entries:
            raise ValueError(f'پرش ردهٔ سنی در کلاس مبدأ {plan["source_class_number"]} وجود دارد؛ سطح و تعداد جلسهٔ جبرانی را دستی تعیین کنید')
        parsed = []
        seen = set()
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError('هر سطح جبرانی باید همراه تعداد جلسه مشخص شود')
            code_key = str(entry.get('level') or '').strip().lower()
            code = available_codes.get(code_key)
            if not code or code_key in seen:
                raise ValueError(f'سطح جبرانی «{entry.get("level", "") }» نامعتبر یا تکراری است')
            try:
                count = int(entry.get('session_count'))
            except (TypeError, ValueError):
                raise ValueError(f'تعداد جلسهٔ سطح {code} را وارد کنید')
            if count < 1 or count > 100:
                raise ValueError('تعداد جلسات جبرانی باید بین ۱ تا ۱۰۰ باشد')
            seen.add(code_key)
            parsed.append({'level': code, 'session_count': count})
        expected = {str(code).strip().lower() for code in plan['suggested_levels']}
        selected = {str(item['level']).strip().lower() for item in parsed}
        if not plan['manual_configuration_required'] and selected != expected:
            raise ValueError(f'همهٔ سطح‌های جاافتادهٔ کلاس مبدأ {plan["source_class_number"]} باید در برنامهٔ جبرانی لحاظ شوند')
        normalized[source_id] = parsed
    return normalized


def _build_preview(source_ids, target_id, lock=False):
    slots = ClassSlot.objects
    if lock:
        slots = slots.select_for_update()
    found = list(slots.filter(pk__in=[*source_ids, target_id]).select_related('term'))
    by_id = {slot.pk: slot for slot in found}
    missing = sorted(set(source_ids + [target_id]) - set(by_id))
    if missing:
        return None, f'کلاس با شناسهٔ {missing[0]} پیدا نشد', status.HTTP_404_NOT_FOUND
    target = by_id[target_id]
    sources = [by_id[slot_id] for slot_id in source_ids]
    if target.merged_into_id:
        return None, 'کلاس مقصد قبلاً در کلاس دیگری ادغام شده است', status.HTTP_400_BAD_REQUEST
    if any(slot.merged_into_id for slot in sources):
        return None, 'یکی از کلاس‌های مبدأ قبلاً ادغام شده است؛ فهرست کلاس‌ها را تازه‌سازی کنید', status.HTTP_400_BAD_REQUEST
    if any(slot.term_id != target.term_id for slot in sources):
        return None, 'همهٔ کلاس‌های مبدأ و مقصد باید متعلق به یک ترم باشند', status.HTTP_400_BAD_REQUEST
    if any(target.gender != source.gender and target.gender != ClassSlot.Gender.MIXED for source in sources):
        return None, 'کلاس مقصد باید هم‌جنس همهٔ کلاس‌های مبدأ یا مختلط باشد', status.HTTP_400_BAD_REQUEST
    if not str(target.assigned_level or '').strip():
        return None, 'ابتدا سطح کلاس مقصد را تعیین کنید تا سطح همهٔ زبان‌آموزان پس از ادغام مشخص باشد', status.HTTP_400_BAD_REQUEST

    enrollment_qs = ClassSlotEnrollment.objects.filter(class_slot_id__in=source_ids)
    target_enrollment_qs = ClassSlotEnrollment.objects.filter(class_slot=target)
    if lock:
        enrollment_qs = enrollment_qs.select_for_update()
        target_enrollment_qs = target_enrollment_qs.select_for_update()
    source_enrollments = list(
        enrollment_qs.select_related('student', 'class_slot')
        .order_by('class_slot__number', 'student__last_name', 'student__first_name', 'id')
    )
    target_student_ids = set(target_enrollment_qs.values_list('student_id', flat=True))
    source_counts = Counter(item.student_id for item in source_enrollments)
    duplicate_ids = {student_id for student_id, count in source_counts.items() if count > 1}
    duplicate_ids.update(target_student_ids.intersection(source_counts.keys()))
    enrollment_by_student = {}
    for enrollment in source_enrollments:
        enrollment_by_student.setdefault(enrollment.student_id, enrollment)
    conflicts = []
    for student_id in sorted(duplicate_ids):
        enrollment = enrollment_by_student[student_id]
        locations = [
            f'کلاس {item.class_slot.number}' for item in source_enrollments
            if item.student_id == student_id
        ]
        if student_id in target_student_ids:
            locations.append(f'کلاس مقصد {target.number}')
        conflicts.append({
            'student_id': student_id,
            'name': enrollment.student.get_full_name() or str(enrollment.student),
            'national_code': getattr(enrollment.student, 'national_code', '') or '',
            'locations': '، '.join(locations),
        })

    rows = [{
        'student_id': item.student_id,
        'name': item.student.get_full_name() or str(item.student),
        'national_code': getattr(item.student, 'national_code', '') or '',
        'source_class_id': item.class_slot_id,
        'source_class_number': item.class_slot.number,
        'source_level': item.class_slot.assigned_level or '',
        'payment_verified': item.payment_verified,
        'is_carryover': item.is_carryover,
    } for item in source_enrollments]
    target_count = target.enrollments.count()
    merged_count = target_count + len(source_enrollments)
    makeup_plans, available_makeup_levels = _makeup_plans(sources, target)
    return {
        'target': _class_info(target),
        'sources': [_class_info(slot) for slot in sources],
        'source_count': len(sources),
        'students_to_move': len(source_enrollments),
        'target_current_students': target_count,
        'result_student_count': merged_count,
        'target_level': target.assigned_level,
        'capacity': target.capacity,
        'over_capacity': merged_count > target.capacity,
        'duplicate_conflicts': conflicts,
        'can_merge': not conflicts,
        'students': rows,
        'makeup_plans': makeup_plans,
        'available_makeup_levels': available_makeup_levels,
    }, None, None


class ClassMergePreviewView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            source_ids, target_id = _parse_ids(request)
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        preview, error, code = _build_preview(source_ids, target_id)
        if error:
            return Response({'error': error}, status=code)
        return Response(preview)


class ClassMergeExecuteView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            source_ids, target_id = _parse_ids(request)
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            preview, error, code = _build_preview(source_ids, target_id, lock=True)
            if error:
                return Response({'error': error}, status=code)
            if preview['duplicate_conflicts']:
                return Response({
                    'error': 'ادغام انجام نشد؛ بعضی زبان‌آموزان در چند کلاس انتخاب‌شده یا در کلاس مقصد ثبت‌نام دارند. موارد تکراری را ابتدا تعیین تکلیف کنید.',
                    'duplicate_conflicts': preview['duplicate_conflicts'],
                }, status=status.HTTP_400_BAD_REQUEST)

            try:
                makeup_settings = _validated_makeup_settings(request.data.get('makeup_settings'), preview['makeup_plans'])
            except ValueError as exc:
                return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

            target = ClassSlot.objects.select_for_update().get(pk=target_id)
            sources = list(ClassSlot.objects.select_for_update().filter(pk__in=source_ids).order_by('pk'))
            enrollment_ids = list(ClassSlotEnrollment.objects.filter(class_slot_id__in=source_ids).values_list('pk', flat=True))
            student_ids = list(ClassSlotEnrollment.objects.filter(pk__in=enrollment_ids).values_list('student_id', flat=True).distinct())
            if enrollment_ids:
                ClassSlotEnrollment.objects.filter(pk__in=enrollment_ids).update(class_slot=target)

            User = get_user_model()
            User.objects.filter(pk__in=student_ids, role='student').update(language_level=target.assigned_level)
            from leads.models import Debtor
            Debtor.objects.filter(student_id__in=student_ids).exclude(
                status=Debtor.Status.SETTLED,
            ).update(class_level=target.assigned_level)

            from group_classes.models import GroupSession, GroupSessionParticipant, ensure_meetings
            students_by_source = {}
            for row in preview['students']:
                students_by_source.setdefault(row['source_class_id'], []).append(row['student_id'])
            source_by_id = {source.pk: source for source in sources}
            makeup_created = []
            for plan in preview['makeup_plans']:
                source_id = plan['source_slot_id']
                source_students = students_by_source.get(source_id, [])
                source = source_by_id[source_id]
                for setting in makeup_settings.get(source_id, []):
                    level = setting['level']
                    group_session = GroupSession.objects.create(
                        session_type=GroupSession.SessionType.MAKEUP,
                        title=f'جبرانی گروهی کلاس {source.number} به مقصد {target.number} - {level}',
                        is_online=target.is_online,
                        meeting_link=target.meeting_link or '',
                        language_level=level,
                        session_count=setting['session_count'],
                        capacity=max(2, len(source_students)),
                        notes=(
                            f'[sequence-skip-remedial] ایجاد خودکار هنگام ادغام کلاس مبدأ {source.number} در کلاس مقصد {target.number}. '
                            f'سطح مبدأ: {source.assigned_level or "نامشخص"}؛ سطح مقصد: {target.assigned_level}; '
                            f'سطح جبرانی: {level}؛ تعداد جلسات: {setting["session_count"]}.'
                        ),
                        created_by=request.user,
                    )
                    GroupSessionParticipant.objects.bulk_create(
                        [GroupSessionParticipant(group_session=group_session, student_id=student_id) for student_id in source_students],
                        ignore_conflicts=True,
                    )
                    ensure_meetings(group_session)
                    makeup_created.append({
                        'group_session_id': group_session.pk,
                        'source_slot_id': source_id,
                        'level': level,
                        'session_count': setting['session_count'],
                        'participant_count': len(source_students),
                    })

            target.current_count = sum([target.current_count, *(slot.current_count for slot in sources)])
            target.save(update_fields=['current_count', 'updated_at'])
            for source in sources:
                source.merged_into = target
                source.current_count = 0
                source.save(update_fields=['merged_into', 'current_count', 'updated_at'])

        message = f'{len(source_ids)} کلاس در کلاس {target.number} ادغام شد؛ {preview["students_to_move"]} ثبت‌نام به مقصد منتقل شد و سطح افراد به {target.assigned_level} تغییر کرد.'
        if makeup_created:
            message += f' {len(makeup_created)} کلاس جبرانی گروهی هم با شرکت‌کنندگان و تعداد جلسه‌های تعیین‌شده ایجاد شد.'
        return Response({
            'message': message,
            'target_slot_id': target.pk,
            'merged_source_ids': source_ids,
            'students_moved': preview['students_to_move'],
            'result_student_count': preview['result_student_count'],
            'over_capacity': preview['over_capacity'],
            'target_level': target.assigned_level,
            'makeup_sessions_created': makeup_created,
        })
