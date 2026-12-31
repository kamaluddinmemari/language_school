"""وضعیت دستی «اتمام»، توقف شخصی و بایگانی کارت‌های پیگیری کارمندان.

هیچ‌کدام از این‌ها ارجاع‌ها، نتایج تماس یا سابقهٔ اتمام (EmployeeFollowupRound) را تغییر نمی‌دهد.
"""
import jdatetime
from django.db import transaction
from django.utils import timezone

from .models import EmployeeFollowupArchive, EmployeeFollowupState


def _stamp(value):
    local = jdatetime.datetime.fromgregorian(datetime=timezone.localtime(value))
    return local.strftime('%Y/%m/%d'), local.strftime('%H:%M')


def set_state(term_id, key, employee_id, finished, user):
    rows = EmployeeFollowupState.objects.filter(term_id=term_id, followup_type=key, employee_id=employee_id)
    row = rows.first()
    if row:
        rows.exclude(pk=row.pk).delete()
        row.finished, row.updated_by = finished, user
        row.save()
    else:
        EmployeeFollowupState.objects.create(term_id=term_id, followup_type=key, employee_id=employee_id,
                                             finished=finished, updated_by=user)


@transaction.atomic
def toggle(term_id, key, employee_id, finished, user, employee_ids):
    """کارت کلی روی همهٔ کارمندانش اثر دارد؛ کارت یک کارمند فقط روی خودش."""
    set_state(term_id, key, employee_id, finished, user)
    if employee_id:
        return
    known = EmployeeFollowupState.objects.filter(term_id=term_id, followup_type=key, employee_id__isnull=False)
    for other in set(employee_ids) | set(known.values_list('employee_id', flat=True)):
        if other:
            set_state(term_id, key, other, finished, user)


def apply_states(items, term_id, employee_id):
    """وضعیت دستی را روی خروجی محاسبه‌شده اعمال می‌کند و پرچم‌های دکمه‌ها را می‌افزاید."""
    states = {(s.followup_type, s.employee_id): s for s in EmployeeFollowupState.objects.filter(term_id=term_id)}
    archived = set(EmployeeFollowupArchive.objects.filter(term_id=term_id, employee_id=employee_id).values_list('followup_type', flat=True))
    for key, item in items.items():
        state = states.get((key, employee_id))
        if state:
            item['finished'] = state.finished
            if not state.finished:
                for field in ('completed_at', 'date', 'time', 'completed_by_name'):
                    item.pop(field, None)
            elif not item.get('date'):
                item['date'], item['time'] = _stamp(state.updated_at)
                item['completed_at'] = state.updated_at.isoformat()
        item['toggleable'] = bool(state) or bool(item.get('finished'))
        item['archived'] = key in archived
        if employee_id:
            continue
        completions = {c['employee_id']: c for c in item.get('employee_completions', [])}
        for (state_key, other), other_state in states.items():
            if state_key != key or not other:
                continue
            if not other_state.finished:
                completions.pop(other, None)
            elif other not in completions:
                date, time = _stamp(other_state.updated_at)
                completions[other] = {'employee_id': other, 'date': date, 'time': time, 'completed_by_name': ''}
        item['employee_completions'] = list(completions.values())
    return items


def save_archive(term_id, key, employee_id, item, user):
    values = {
        'total': item.get('total') or 0, 'completed': item.get('completed') or 0,
        'completed_at_text': f"{item.get('date', '')} {item.get('time', '')}".strip(),
        'archived_at': timezone.now(), 'archived_by': user,
    }
    rows = EmployeeFollowupArchive.objects.filter(term_id=term_id, followup_type=key, employee_id=employee_id)
    if not rows.update(**values):
        EmployeeFollowupArchive.objects.create(term_id=term_id, followup_type=key, employee_id=employee_id, **values)


def archive_rows():
    """همهٔ برگه‌های بایگانی با وضعیت فعلی هرکدام (اتمام‌خورده یا دوباره فعال‌شده)."""
    from .followup_titles import followup_titles
    labels = followup_titles()
    states = {(s.term_id, s.followup_type, s.employee_id): s.finished for s in EmployeeFollowupState.objects.all()}
    rows = []
    for row in EmployeeFollowupArchive.objects.select_related('term', 'employee', 'archived_by'):
        start = row.term.start_date
        year = jdatetime.date.fromgregorian(date=start).year if start else None
        date, time = _stamp(row.archived_at)
        person = row.employee
        rows.append({
            'id': row.pk, 'term_id': row.term_id, 'term_title': row.term.title, 'year': year,
            'followup_type': row.followup_type, 'title': labels.get(row.followup_type, row.followup_type),
            'employee_id': row.employee_id,
            'employee_name': (person.get_full_name().strip() or person.username) if person else '',
            'total': row.total, 'completed': row.completed, 'completed_at': row.completed_at_text,
            'archived_date': date, 'archived_time': time,
            'finished': states.get((row.term_id, row.followup_type, row.employee_id), True),
        })
    return rows
