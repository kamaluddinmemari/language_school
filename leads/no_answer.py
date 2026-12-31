"""ثبت و شمارش دفعات «پاسخگو نبود»."""
import logging

from django.db.models.signals import post_save
from django.utils import timezone

logger = logging.getLogger(__name__)
WORDS = ('جواب نداد', 'پاسخگو نبود', 'جوابگو نبود')


def record(kind, row_id, user=None):
    from .models import FollowupNoAnswerLog
    try:
        FollowupNoAnswerLog.objects.create(
            kind=kind, row_id=row_id, created_by=user if getattr(user, 'pk', None) else None)
    except Exception:
        logger.exception('no-answer log failed')


def tries(kind, ids):
    """{شناسه: (تعداد بی‌پاسخ، آخرین زمان)}"""
    from .models import FollowupNoAnswerLog
    result = {}
    for row_id, at in FollowupNoAnswerLog.objects.filter(kind=kind, row_id__in=list(ids)) \
            .order_by('created_at', 'id').values_list('row_id', 'created_at'):
        result[row_id] = (result.get(row_id, (0, None))[0] + 1, at)
    return result


def _history(kind, ids):
    """{شناسه: تعداد «پاسخگو نبود» در سابقهٔ پیگیری‌ها}؛ با عوض شدن وضعیت ردیف پاک نمی‌شود."""
    from django.db.models import Q
    from class_management.models import WeakStudentParentCall
    from .models import DebtorFollowup, NewLeadFollowup, UnregisteredStudentFollowup
    words = Q()
    for word in WORDS:
        words |= Q(note__contains=word)
    source = {
        'unregistered': (UnregisteredStudentFollowup.objects.filter(words), 'student_id'),
        'debtors': (DebtorFollowup.objects.filter(words), 'debtor_id'),
        'waiting-list': (NewLeadFollowup.objects.filter(answered=False), 'lead_id'),
        'level-test-unregistered': (NewLeadFollowup.objects.filter(answered=False), 'lead_id'),
        'weak-students': (WeakStudentParentCall.objects.filter(no_answer=True), 'weak_id'),
    }.get(kind)
    if kind == 'consecutive-dropouts':
        return _dropout_history(ids, words)
    if not source:
        return {}
    queryset, field = source
    counts = {}
    for pk in queryset.filter(**{f'{field}__in': list(ids)}).values_list(field, flat=True):
        counts[pk] = counts.get(pk, 0) + 1
    return counts


def _dropout_history(ids, words):
    """ریزشی: «پاسخگو نبود»ی که از همین فرد در لیست بالای ثبت‌نام‌نشده‌ها مانده است."""
    from class_management.models import DropoutExtractFollowUp
    from .models import UnregisteredStudentFollowup
    people = {(term_id, code): pk for pk, term_id, code in DropoutExtractFollowUp.objects.filter(pk__in=list(ids))
              .values_list('pk', 'term_id', 'national_code')}
    if not people:
        return {}
    found = UnregisteredStudentFollowup.objects.filter(
        words, student__term_id__in={t for t, _ in people}, student__national_code__in={c for _, c in people},
    ).values_list('student__term_id', 'student__national_code')
    return {people[key]: 1 for key in found if key in people}


def retry_state(kind, term, ids, silent):
    """(کسانی که دور دوم لازم داشته‌اند، کسانی که تماس دومشان انجام شده).

    تماس دوم از چند نشانه فهمیده می‌شود تا تماس‌های قبل از ثبت سابقه هم شمرده شوند:
    دو بار ثبت در سابقه، بسته شدن ردیف دور دوم، یا تماسی در روزی بعد از اولین تماس.
    """
    ids, silent = set(ids), set(silent)
    logged = tries(kind, ids)
    again = {pk for pk, (count, _) in logged.items() if count >= 2}
    queued, past = set(), set()
    try:
        for pk, count in _history(kind, ids).items():
            past.add(pk)
            if count >= 2:
                again.add(pk)
        from payroll.models import FollowupQuotaItem, FollowupRetryItem
        from payroll.quota import _last_calls
        for pk, done_on in FollowupRetryItem.objects.filter(term=term, kind=kind, item_id__in=ids) \
                .values_list('item_id', 'done_on'):
            queued.add(pk)
            if done_on:
                again.add(pk)
        first_call = {}
        for pk, day in FollowupQuotaItem.objects.filter(
                term=term, kind=kind, item_id__in=ids, contacted_on__isnull=False).values_list('item_id', 'contacted_on'):
            first_call[pk] = min(day, first_call.get(pk, day))
        # ریزشی سابقهٔ تماس ندارد؛ تماس در روزی بعد از تماس اول یعنی همان تماس دوم
        known = set(logged) | silent | queued | past
        candidates = set(first_call) if kind == 'consecutive-dropouts' else known & set(first_call)
        for pk, last in (_last_calls(kind, list(candidates)) if candidates else {}).items():
            if last and timezone.localtime(last).date() > first_call[pk]:
                again.add(pk)
                past.add(pk)
    except Exception:
        logger.exception('retry state failed: %s', kind)
    first = set(logged) | silent | queued | past
    # کسی که دیگر «پاسخگو نبود» نیست، تماس دومش نتیجه داده است
    return first, (again | (first - silent)) & first


def jalali(value):
    if not value:
        return ''
    import jdatetime
    local = timezone.localtime(value)
    return jdatetime.datetime.fromgregorian(datetime=local).strftime('%Y/%m/%d ساعت %H:%M')


def _unregistered(sender, instance, created, **kwargs):
    if created and any(w in (instance.note or '') for w in WORDS):
        record('unregistered', instance.student_id, instance.followed_up_by)


def _debtor(sender, instance, created, **kwargs):
    if created and any(w in (instance.note or '') for w in WORDS):
        record('debtors', instance.debtor_id, instance.followed_up_by)


def _lead(sender, instance, created, **kwargs):
    if created and not instance.answered:
        kind = 'level-test-unregistered' if instance.lead.lt_listed_at else 'waiting-list'
        record(kind, instance.lead_id, instance.followed_up_by)


def _weak(sender, instance, created, **kwargs):
    if created and instance.no_answer:
        record('weak-students', instance.weak_id, instance.called_by)


def connect():
    from class_management.models import WeakStudentParentCall
    from .models import DebtorFollowup, NewLeadFollowup, UnregisteredStudentFollowup
    for handler, model in ((_unregistered, UnregisteredStudentFollowup), (_debtor, DebtorFollowup),
                           (_lead, NewLeadFollowup), (_weak, WeakStudentParentCall)):
        post_save.connect(handler, sender=model, dispatch_uid=f'no_answer_{model.__name__}')
