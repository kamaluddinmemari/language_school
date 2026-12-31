"""ثبت تغییر دستی سطح دانش‌آموز تا در محاسبهٔ «آخرین سطح» لحاظ شود."""
from django.db.models.signals import post_save, pre_save


def _remember(sender, instance, update_fields=None, **kwargs):
    instance._previous_level = None
    if instance.pk and (update_fields is None or 'language_level' in update_fields):
        instance._previous_level = sender.objects.filter(pk=instance.pk).values_list('language_level', flat=True).first()


def _record(sender, instance, created, **kwargs):
    previous = getattr(instance, '_previous_level', None)
    level = (getattr(instance, 'language_level', '') or '').strip()
    if created or previous is None or not level or level == (previous or '').strip():
        return
    from .models import StudentLevelChange
    StudentLevelChange.objects.create(student=instance, level=level[:50])


def latest_change(student_id):
    from .models import StudentLevelChange
    return StudentLevelChange.objects.filter(student_id=student_id).order_by('-changed_at', '-id').first()


def connect():
    from accounts.models import User
    pre_save.connect(_remember, sender=User, dispatch_uid='level_history_pre')
    post_save.connect(_record, sender=User, dispatch_uid='level_history_post')
