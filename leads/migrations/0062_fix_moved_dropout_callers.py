from django.db import migrations


def fix(apps, schema_editor):
    """پیگیرِ موارد قبلاً منتقل‌شده در همهٔ ترم‌ها: ارجاع ریزشی، وگرنه کارمندی که تماس را ثبت کرده."""
    Old = apps.get_model('class_management', 'DropoutExtractFollowUp')
    term_ids = list(Old.objects.values_list('term_id', flat=True).distinct())
    if not term_ids:
        return
    from class_management.models import Term
    from leads.followup_sync import FROM_DROPOUT, fix_moved_assignees
    from leads.models import UnregisteredStudent
    for term in Term.objects.filter(pk__in=term_ids):
        fixed = fix_moved_assignees(term)
        left = UnregisteredStudent.objects.filter(
            term=term, assigned_to__isnull=True, last_change_text__contains=FROM_DROPOUT,
        ).count()
        print(f'\n  term {term.pk}: fixed={fixed}, still without follower={left}', end='')


class Migration(migrations.Migration):
    dependencies = [('leads', '0061_fix_moved_dropout_assignees')]
    operations = [migrations.RunPython(fix, migrations.RunPython.noop)]
