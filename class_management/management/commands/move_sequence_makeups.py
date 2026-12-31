"""انتقال جبرانی‌های قبلیِ «توالی سطوح» از کلاس‌های گروهی به «درخواست کلاس‌ها».

    python manage.py move_sequence_makeups                  فقط فهرست (چیزی ثبت نمی‌شود)
    python manage.py move_sequence_makeups --apply          انتقال
    python manage.py move_sequence_makeups --include-merge  همراه جبرانی‌های ادغام کلاس‌ها

کلاس گروهی قدیمی حذف یا تغییر داده نمی‌شود. اجرای دوباره، مورد تکراری نمی‌سازد.
"""
import uuid

from django.core.management.base import BaseCommand
from django.db import transaction

from accounts.models import ClassRequest
from group_classes.models import GroupSession

STATUS_MAP = {
    GroupSession.Status.OPEN: ClassRequest.Status.PENDING,
    GroupSession.Status.ASSIGNING: ClassRequest.Status.REFERRED,
    GroupSession.Status.CONFIRMED: ClassRequest.Status.CONFIRMED,
}


class Command(BaseCommand):
    help = 'انتقال جبرانی‌های قبلی توالی سطوح به «درخواست کلاس‌ها»'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='ثبت واقعی')
        parser.add_argument('--include-merge', action='store_true', help='جبرانی‌های ادغام کلاس‌ها هم منتقل شوند')

    @transaction.atomic
    def handle(self, *args, **options):
        sessions = GroupSession.objects.filter(
            session_type=GroupSession.SessionType.MAKEUP,
            notes__startswith='[sequence-skip-remedial]',
        ).order_by('created_at', 'id')
        if not options['include_merge']:
            sessions = sessions.exclude(notes__contains='هنگام ادغام')

        moved = 0
        for session in sessions:
            label = f'گروه #{session.pk} — سطح {session.language_level}'
            if session.status not in STATUS_MAP or session.is_completed:
                self.stdout.write(f'رد شد ({session.get_status_display()}): {label}')
                continue
            held = (session.meetings.filter(completed_at__isnull=False).exists()
                    or session.meetings.filter(attendances__status__in=['present', 'absent']).exists())
            if held:
                self.stdout.write(f'رد شد (جلسهٔ برگزارشده دارد): {label}')
                continue

            marker = f'group-session:{session.pk};'
            participants = list(session.participants.select_related('student'))
            pending = []
            for participant in participants:
                existing = ClassRequest.objects.filter(student_id=participant.student_id, class_type=ClassRequest.ClassType.MAKEUP)
                if existing.filter(notes__contains=marker).exists() or existing.filter(
                        language_level=session.language_level, status__in=list(STATUS_MAP.values())).exists():
                    self.stdout.write(f'رد شد (قبلاً ثبت شده): {participant.student.get_full_name()} — {label}')
                    continue
                pending.append(participant)
            if not pending:
                continue

            group_key = f'seq-{uuid.uuid4().hex[:32]}' if len(pending) > 1 else ''
            for participant in pending:
                self.stdout.write(f'انتقال: {participant.student.get_full_name()} — {label} — {session.session_count} جلسه')
                moved += 1
                if not options['apply']:
                    continue
                item = ClassRequest.objects.create(
                    student_id=participant.student_id,
                    class_type=ClassRequest.ClassType.MAKEUP,
                    language_level=session.language_level,
                    session_count=session.session_count,
                    session_duration=session.session_duration,
                    group_key=group_key,
                    group_size=len(pending),
                    is_online=session.is_online,
                    meeting_link=session.meeting_link,
                    class_date=session.class_date,
                    teacher=session.teacher,
                    status=STATUS_MAP[session.status],
                    notes=f'[sequence-skip-remedial] {marker} منتقل‌شده از کلاس‌های گروهی. {session.notes}',
                )
                item.assigned_teachers.set(session.assigned_teachers.all())
                item.accepted_teachers.set(session.accepted_teachers.all())

        if options['apply']:
            self.stdout.write(self.style.SUCCESS(f'{moved} مورد منتقل شد. کلاس‌های گروهی قدیمی سر جایشان هستند.'))
        else:
            self.stdout.write(self.style.WARNING(f'{moved} مورد آمادهٔ انتقال. چیزی ثبت نشد؛ برای انتقال --apply را اضافه کنید.'))
