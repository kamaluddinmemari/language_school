"""Generation of recurring DailyTasks from attendance session calendars."""
from django.db import transaction
from django.utils import timezone

from .models import DailyTask, RecurringDailyTask


def slots_for_recurrence(rule):
    """Return reference slot and explicitly carried-forward copies through final same-year term."""
    from class_management.models import Term
    slot = rule.reference_slot
    year = slot.term.year
    final_term = Term.objects.filter(year=year).order_by('-term_number').first()
    if final_term is None:
        return []
    slots = [slot]
    visited = {slot.pk}
    while slot.term_id != final_term.pk:
        next_slot = slot.next_term_copies.filter(term__year=year).order_by('term__term_number', 'pk').first()
        if next_slot is None or next_slot.pk in visited:
            break
        if next_slot.term.term_number <= slot.term.term_number or next_slot.term.term_number > final_term.term_number:
            break
        slots.append(next_slot)
        visited.add(next_slot.pk)
        slot = next_slot
    return slots


@transaction.atomic
def generate_due_tasks(today=None):
    """Create tasks for all due cadence positions; safe to invoke repeatedly."""
    from class_management.attendance import attendance_session_dates_for_slot
    today = today or timezone.localdate()
    created = 0
    for rule in RecurringDailyTask.objects.filter(is_active=True).select_related('task', 'reference_slot__term'):
        template = rule.task
        if not template.is_active:
            continue
        for slot in slots_for_recurrence(rule):
            dates = attendance_session_dates_for_slot(slot, session_count=rule.session_count)
            for index, date_value in enumerate(dates, start=1):
                if index < rule.first_session_number or (index - rule.first_session_number) % rule.cadence_sessions:
                    continue
                if date_value > today:
                    continue
                key = f'recurrence:{rule.pk}:slot:{slot.pk}:session:{index}'
                _task, was_created = DailyTask.objects.get_or_create(
                    source_key=key,
                    defaults={
                        'title': template.title, 'body': template.body,
                        'link_label': template.link_label, 'link_url': template.link_url,
                        'start_date': date_value, 'start_time': template.start_time,
                        'end_date': date_value, 'end_time': template.end_time,
                        'audience_mode': template.audience_mode,
                        'is_information': template.is_information,
                        'show_body_with_title': template.show_body_with_title,
                        'is_active': True, 'is_starred': True,
                        'created_by': template.created_by,
                    },
                )
                if was_created:
                    _task.assigned_to.set(template.assigned_to.all())
                    created += 1
    return created
