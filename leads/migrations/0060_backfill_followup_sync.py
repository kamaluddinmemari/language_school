from django.db import migrations
from django.utils import timezone


def backfill(apps, schema_editor):
    """یک‌بار: تماس‌های قبلیِ لیست ریزشی در ترم جاری و ترم‌های بعد به ثبت‌نام‌نشده‌ها منتقل می‌شوند."""
    Old = apps.get_model('class_management', 'DropoutExtractFollowUp')
    ids = list(Old.objects.filter(term__end_date__gte=timezone.localdate()).order_by('updated_at').values_list('pk', flat=True))
    if not ids:
        return
    from class_management.models import DropoutExtractFollowUp
    from leads.followup_sync import sync_from_dropout
    for pk in ids:
        item = DropoutExtractFollowUp.objects.select_related('saved_list', 'updated_by').get(pk=pk)
        if item.contacted or item.no_answer or item.not_coming:
            sync_from_dropout(item, item.saved_list, item.updated_by, at=item.contacted_at or item.updated_at)


class Migration(migrations.Migration):
    dependencies = [('leads', '0059_level_test_followup'), ('class_management', '0072_dropoutfollowup_last_change')]
    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
