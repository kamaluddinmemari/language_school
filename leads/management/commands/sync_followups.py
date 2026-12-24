from django.core.management.base import BaseCommand

from class_management.models import DropoutExtractFollowUp
from leads.followup_sync import assign_from_dropout, sync_from_dropout


class Command(BaseCommand):
    help = 'یک‌بار: تماس‌هایی که قبلاً در لیست ریزشی ثبت شده‌اند را به ثبت‌نام‌نشده‌ها منتقل می‌کند.'

    def add_arguments(self, parser):
        parser.add_argument('--term', type=int, required=True)
        parser.add_argument('--assign-only', action='store_true',
                            help='فقط پیگیرِ موارد منتقل‌شدهٔ قبلی را از ریزشی پر می‌کند؛ وضعیت تماس تغییر نمی‌کند.')

    def handle(self, *args, **options):
        items = DropoutExtractFollowUp.objects.filter(term_id=options['term']).select_related('saved_list', 'updated_by').order_by('updated_at')
        if options['assign_only']:
            assigned = sum(assign_from_dropout(item, item.saved_list)
                           for item in items.exclude(mode='carryover').order_by('-updated_at'))
            self.stdout.write(f'{assigned} مورد به پیگیر ریزشی ارجاع شد')
            return
        count = 0
        for item in items:
            if item.contacted or item.no_answer or item.not_coming:
                sync_from_dropout(item, item.saved_list, item.updated_by, at=item.contacted_at or item.updated_at)
                count += 1
        self.stdout.write(f'{count} مورد بررسی و همگام شد')
