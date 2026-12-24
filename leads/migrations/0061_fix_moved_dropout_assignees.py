from django.db import migrations
from django.utils import timezone


def fix(apps, schema_editor):
    """یک‌بار: پیگیرِ مواردی که قبلاً از ریزشی منتقل شده‌اند (ترم جاری و بعد) اصلاح می‌شود."""
    Old = apps.get_model('class_management', 'DropoutExtractFollowUp')
    term_ids = list(Old.objects.filter(term__end_date__gte=timezone.localdate(), assigned_to__isnull=False)
                    .values_list('term_id', flat=True).distinct())
    if not term_ids:
        return
    from class_management.models import Term
    from leads.followup_sync import fix_moved_assignees
    for term in Term.objects.filter(pk__in=term_ids):
        print(f'\n  term {term.pk}: {fix_moved_assignees(term)} assignee(s) fixed', end='')


class Migration(migrations.Migration):
    dependencies = [('leads', '0060_backfill_followup_sync')]
    operations = [migrations.RunPython(fix, migrations.RunPython.noop)]
