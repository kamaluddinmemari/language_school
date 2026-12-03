"""رتبه‌بندی زندهٔ استادان؛ در هر درخواست از داده‌های روز محاسبه می‌شود و چیزی ذخیره نمی‌کند."""
import logging
from types import SimpleNamespace

from django.db.models import Q
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.menu_permissions import can_view_menu
from accounts.models import User
from .models import ClassSlot, ClassSlotEnrollment, ClassSurveyQuestion, ClassSurveyResponse, Term
from .survey import _is_explicitly_negative_feedback
from .teacher_rating_logic import classify_text, empty_counts, normalize_name, score_teachers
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
    for row in results:
        row['name'] = names[row['id']]
    return results, previous, note, sorted(unmatched)


def _teacher_names():
    return {t.id: f'{t.first_name} {t.last_name}'.strip() or t.username
            for t in User.objects.filter(role__in=User.TEACHER_LIKE_ROLES)}


class TeacherRatingView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not can_view_menu(request.user, 'teachers'):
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
            history.append({
                'id': term.id, 'title': term.title, 'year': term.year,
                'scores': {str(row['id']): {key: row[key] for key in ('score', 'rank', 'classes', 'students')}
                           for row in results if row['score'] is not None},
            })
        return Response({'terms': history, 'teachers': [{'id': key, 'name': value} for key, value in sorted(names.items(), key=lambda item: item[1])]})
