"""رتبه‌بندی زندهٔ استادان؛ در هر درخواست از داده‌های روز محاسبه می‌شود و چیزی ذخیره نمی‌کند."""
import logging
from collections import defaultdict
from types import SimpleNamespace

from django.db.models import Q
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.menu_permissions import can_edit_menu, can_view_menu
from accounts.models import User
from .models import ClassSlot, ClassSlotEnrollment, ClassSurveyQuestion, ClassSurveyResponse, Term
from .survey import _is_explicitly_negative_feedback
from .teacher_rating_logic import classify_text, empty_counts, normalize_name, score_teachers
from teacher_priority.models import TeacherPriorityConfig
from teacher_priority.scoring import TermFacts, compute_term_score
from .views import TeacherDropoutRankingView


def _add_text(counts, key, text):
    result = classify_text(text, _is_explicitly_negative_feedback)
    if result != 'neutral':
        counts[key][0 if result == 'positive' else 1] += 1


def _previous_term(term):
    ordered = list(Term.objects.order_by('start_date', 'id'))
    index = next((i for i, item in enumerate(ordered) if item.id == term.id), 0)
    return ordered[index - 1] if index else None


def compute_ratings(term, names):
    """امتیاز استادان در یک ترم: نظرسنجی همان ترم و ترم قبل، ریزش نسبت به ترم قبل، کلاس‌های همان ترم."""
    ids_by_name = {}
    for teacher_id, name in names.items():
        ids_by_name.setdefault(normalize_name(name), []).append(teacher_id)
    counts = {teacher_id: empty_counts() for teacher_id in names}
    unmatched = set()

    def targets(teacher_name):
        found = ids_by_name.get(normalize_name(teacher_name), [])
        if not found and str(teacher_name or '').strip() not in ('', 'بدون استاد'):
            unmatched.add(str(teacher_name).strip())
        return found

    previous = _previous_term(term) if term else None
    terms = [item for item in (previous, term) if item]
    feedback_ids = {str(pk) for pk in ClassSurveyQuestion.objects.filter(is_feedback=True).values_list('id', flat=True)}
    responses = ClassSurveyResponse.objects.filter(
        survey_list__term__in=terms, completed=True,
    ).select_related('class_slot')
    for response in responses:
        for teacher_id in targets(response.class_slot.teacher_name):
            counter = counts[teacher_id]
            for question_id, raw in (response.answers or {}).items():
                answer = raw.get('answer') if isinstance(raw, dict) else raw
                note = str(raw.get('note') or '').strip() if isinstance(raw, dict) else ''
                free = str(answer or '').strip()
                if free.lower() in ('yes', 'no'):
                    if str(question_id) not in feedback_ids:
                        counter['yes_no'][0 if free.lower() == 'yes' else 1] += 1
                    free = ''
                key = 'feedback' if str(question_id) in feedback_ids else 'opinions'
                for text in {note, free} - {''}:
                    _add_text(counter, key, text)

    note = ''
    if previous:
        try:
            dropout = TeacherDropoutRankingView()._compute(SimpleNamespace(query_params={'term_id': term.id}))
            for row in dropout.data.get('teachers', []):
                for teacher_id in targets(row['teacher']):
                    counts[teacher_id]['retention'][0] += row['retained_count']
                    counts[teacher_id]['retention'][1] += row['dropout_count']
        except Exception:
            logging.getLogger(__name__).exception('teacher rating: dropout failed for term %s', term.id)
            note = 'محاسبهٔ ریزش ممکن نشد و در امتیاز لحاظ نشده است.'
    else:
        note = 'ترم قبلی ثبت نشده؛ ریزش در امتیاز لحاظ نشده است.'

    # وزن کلاسی: فقط کلاس‌هایی که زبان‌آموز قطعی دارند
    students, classes = {}, {}
    if term:
        enrollments = ClassSlotEnrollment.objects.filter(
            class_slot__term=term, student__role='student', payment_verified=True,
        ).filter(Q(is_carryover=False) | Q(carryover_confirmed=True))
        for student_id, slot_id, teacher_name in enrollments.values_list('student_id', 'class_slot_id', 'class_slot__teacher_name'):
            for teacher_id in targets(teacher_name):
                students.setdefault(teacher_id, set()).add(student_id)
                classes.setdefault(teacher_id, set()).add(slot_id)
    workload = {teacher_id: {'students': len(students[teacher_id]), 'classes': len(classes[teacher_id])} for teacher_id in students}

    results = score_teachers(counts, workload)

    # برنامهٔ واقعیِ کلاس‌های ترم هم در امتیاز لحاظ شود: حجم کلاس/شیفت، پوشش زوج و فرد،
    # و کلاس‌های یک‌روزدرهفته. از همان روبریک تنظیم‌پذیر اولویت استادان استفاده می‌کنیم.
    schedule_by_teacher = defaultdict(list)
    if term:
        slots = ClassSlot.objects.filter(term=term).exclude(teacher_name='').values_list(
            'teacher_name', 'day_type', 'time_slot', 'schedule_kind',
        )
        for teacher_name, day_type, time_slot, schedule_kind in slots:
            for teacher_id in targets(teacher_name):
                schedule_by_teacher[teacher_id].append({
                    'day_type': day_type, 'time_slot': time_slot or '', 'schedule_kind': schedule_kind or '',
                })
    schedule_config = TeacherPriorityConfig.get().scoring_config()
    for row in results:
        teacher_id = row['id']
        row['name'] = names[teacher_id]
        survey_score = row['score']
        survey_parts = [dict(part) for part in row['parts']]
        scheduled_slots = schedule_by_teacher.get(teacher_id, [])
        day_types = [slot['day_type'] for slot in scheduled_slots]
        schedule_facts = TermFacts(
            day_types=day_types,
            student_count=len(students.get(teacher_id, set())),
            absence_count=0,
        )
        schedule_result = compute_term_score(schedule_facts, schedule_config) if scheduled_slots else None
        schedule_score = schedule_result['score'] if schedule_result else None
        time_shift_keys = {
            (slot['day_type'], slot['time_slot'], slot['schedule_kind']) for slot in scheduled_slots
        }
        time_schedule = {
            'class_count': len(scheduled_slots),
            'time_shift_count': len(time_shift_keys),
            'student_count': len(students.get(teacher_id, set())),
            'even_class_count': day_types.count('even'),
            'odd_class_count': day_types.count('odd'),
            'one_day_class_count': sum(1 for value in day_types if value in (
                'thursday_morning', 'thursday_evening', 'friday', 'friday_morning', 'friday_evening',
            )),
            'two_day_class_count': day_types.count('two_day'),
            'rotating_class_count': day_types.count('rotating'),
            'unique_time_slots': len({slot['time_slot'] for slot in scheduled_slots if slot['time_slot']}),
        }

        # ترکیب امتیاز: در صورت وجود هر دو منبع، ۸۰٪ بازخورد/ماندگاری و ۲۰٪ برنامهٔ تایم‌شیفت.
        # اگر یکی از منابع برای این استاد هنوز داده ندارد، امتیاز منبع موجود به‌تنهایی نمایش داده می‌شود.
        if survey_score is not None and schedule_score is not None:
            row['score'] = round(survey_score * 0.8 + schedule_score * 0.2, 1)
            row['parts'] = [
                {**part,
                 'points': round(part['points'] * 0.8, 1) if part.get('points') is not None else None,
                 'max': round(part['max'] * 0.8, 1) if part.get('max') is not None else None}
                for part in row['parts']
            ]
            row['parts'].extend({
                'key': f"schedule_{criterion['key']}",
                'label': f"برنامهٔ تایم‌شیفت — {criterion['label']}",
                'points': round(criterion['points'] * 0.2, 1),
                'max': round(criterion['max'] * 0.2, 1),
                'detail': criterion['detail'],
                'schedule_detail': True,
            } for criterion in schedule_result['criteria'][:4])
            row['score_basis'] = 'ترکیبی: ۸۰٪ نظرسنجی/ماندگاری + ۲۰٪ برنامهٔ تایم‌شیفت'
        elif schedule_score is not None:
            row['score'] = schedule_score
            row['parts'] = [{
                'key': f"schedule_{criterion['key']}",
                'label': f"برنامهٔ تایم‌شیفت — {criterion['label']}",
                'points': criterion['points'], 'max': criterion['max'],
                'detail': criterion['detail'], 'schedule_detail': True,
            } for criterion in schedule_result['criteria'][:4]]
            row['score_basis'] = 'فقط برنامهٔ تایم‌شیفت؛ دادهٔ نظرسنجی کافی نیست'
            row['low_data'] = True
        else:
            row['score_basis'] = 'فقط نظرسنجی/ماندگاری؛ برنامهٔ کلاسی برای این ترم ثبت نشده'
        row['survey_score'] = survey_score
        row['survey_parts'] = survey_parts
        row['schedule_score'] = schedule_score
        row['time_schedule'] = time_schedule

    results.sort(key=lambda row: (row['score'] is None, -(row['score'] or 0), str(row['id'])))
    rank, previous_score = 0, None
    for position, row in enumerate(results, 1):
        if row['score'] is None:
            row['rank'] = None
            continue
        if row['score'] != previous_score:
            rank, previous_score = position, row['score']
        row['rank'] = rank
    return results, previous, note, sorted(unmatched)


def _teacher_names():
    return {t.id: f'{t.first_name} {t.last_name}'.strip() or t.username
            for t in User.objects.filter(role__in=User.TEACHER_LIKE_ROLES, is_teaching_active=True)}


class TeacherRatingView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not (can_view_menu(request.user, 'teachers') or can_view_menu(request.user, 'class-management') or can_edit_menu(request.user, 'class-management')):
            return Response({'error': 'دسترسی ندارید'}, status=403)
        term, _, _ = TeacherDropoutRankingView._pick_terms(None)
        results, previous, note, unmatched = compute_ratings(term, _teacher_names())
        return Response({
            'teachers': results,
            'term': term.title if term else None,
            'previous_term': previous.title if previous else None,
            'note': note,
            'unmatched_names': unmatched,
            'generated_at': timezone.now().isoformat(),
        })


class TeacherRatingHistoryView(APIView):
    """روند امتیاز و رتبه در همهٔ ترم‌های شروع‌شده؛ فقط هنگام باز کردن نمودار محاسبه می‌شود."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not can_view_menu(request.user, 'teachers'):
            return Response({'error': 'دسترسی ندارید'}, status=403)
        names = _teacher_names()
        terms = Term.objects.filter(start_date__lte=timezone.localdate()).order_by('start_date', 'id')
        history = []
        for term in terms:
            results = compute_ratings(term, names)[0]
            scores = {}
            for row in results:
                if row['score'] is None:
                    continue
                survey_scale = 0.8 if row.get('survey_score') is not None and row.get('schedule_score') is not None else 1
                details = [{
                    'key': part.get('key'),
                    'label': part.get('label'),
                    'positive': part.get('positive'),
                    'negative': part.get('negative'),
                    'percent': part.get('percent'),
                    'detail': part.get('detail'),
                    'points': round(part['points'] * survey_scale, 1) if part.get('points') is not None else None,
                    'max': round(part['max'] * survey_scale, 1) if part.get('max') is not None else None,
                } for part in row.get('survey_parts', [])]
                details.extend({
                    'key': part.get('key'), 'label': part.get('label'),
                    'points': part.get('points'), 'max': part.get('max'), 'detail': part.get('detail'),
                } for part in row.get('parts', []) if part.get('schedule_detail'))
                score_data = {key: row[key] for key in ('score', 'rank', 'classes', 'students')}
                score_data['details'] = details
                score_data['score_basis'] = row.get('score_basis')
                scores[str(row['id'])] = score_data
            history.append({
                'id': term.id, 'title': term.title, 'year': term.year,
                'scores': scores,
            })
        return Response({'terms': history, 'teachers': [{'id': key, 'name': value} for key, value in sorted(names.items(), key=lambda item: item[1])]})
