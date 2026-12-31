"""استردادهای قبلیِ ترم جاری و ترم قبل هم وضعیت «استرداد» می‌گیرند."""
from django.db import migrations


def forwards(apps, schema_editor):
    Refund = apps.get_model('class_management', 'EnrollmentRefund')
    Wallet = apps.get_model('class_management', 'WalletTransaction')
    Term = apps.get_model('class_management', 'Term')
    pairs = set(Refund.objects.filter(class_slot__isnull=False).values_list('student_id', 'class_slot__term_id'))
    pairs |= set(Wallet.objects.filter(kind='credit', class_slot__isnull=False)
                 .values_list('student_id', 'class_slot__term_id'))
    if not pairs:
        return
    from django.utils import timezone
    started = list(Term.objects.filter(start_date__lte=timezone.localdate()).order_by('-start_date')
                   .values_list('pk', flat=True)[:2])
    upcoming = list(Term.objects.filter(start_date__gt=timezone.localdate()).values_list('pk', flat=True))
    recent = set(started + upcoming)
    from class_management.withdrawals import auto_withdraw
    for student_id, term_id in sorted(pairs):
        if term_id in recent:
            auto_withdraw(student_id, term_id)


class Migration(migrations.Migration):

    dependencies = [('class_management', '0075_termwithdrawal'), ('leads', '0074_backfill_noanswer_log')]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
