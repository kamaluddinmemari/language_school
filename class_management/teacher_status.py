"""
وضعیت استادِ ترم بعد: تا وقتی همان استادِ ترم قبل (انتقالی) است و مدیر تیک «استاد قطعی است» را نزده، قطعی نیست.
استادی که مدیر عوض کرده، یا کلاسی که از ترم قبل منتقل نشده، قطعی حساب می‌شود.
"""
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.menu_permissions import can_edit_menu
from .models import ClassSlot, ClassSlotEnrollment


def _norm(value):
    return ' '.join(str(value or '').replace('ي', 'ی').replace('ك', 'ک').replace('\u200c', ' ').split()).casefold()


def teacher_status(slot, previous=''):
    """slot = کلاس ترم بعد؛ previous = استادِ خودِ فرد در ترم قبل (اگر معلوم باشد)."""
    name = str(slot.teacher_name or '').strip()
    carried = str(slot.previous_teacher_name or '').strip()
    previous = str(previous or '').strip() or carried
    confirmed = bool(name) and (slot.teacher_confirmed or not carried or _norm(name) != _norm(carried))
    before = f'استاد ترم قبل: {previous}' if previous else 'استاد ترم قبل: نامشخص'
    if confirmed:
        label = f'استاد: {name} (قطعی) — {before}'
    elif name:
        label = f'{before} — استاد ترم بعد هنوز قطعی نشده (انتقالی: {name})'
    else:
        label = f'{before} — استاد ترم بعد هنوز تعیین نشده'
    return {'name': name, 'previous': previous, 'confirmed': confirmed, 'label': label}


def teacher_display(slot, previous=''):
    """متن نمایشی استاد: تا قطعی نشدن استاد ترم بعد «قطعی نشده» + نام استاد ترم قبل."""
    if slot is None:
        return ''
    st = teacher_status(slot, previous)
    if not st['name']:
        return ''
    if st['confirmed']:
        return st['name']
    if st['previous']:
        return f"قطعی نشده (استاد ترم قبل: {st['previous']})"
    return 'قطعی نشده'


def apply_teacher_labels(saved, rows):
    """ستون استادِ لیست انتقالی را با وضعیت زندهٔ استاد ترم بعد جایگزین می‌کند (فقط برای نمایش)."""
    ids = {row.get('student_id') for row in rows if row.get('student_id')}
    if saved.mode != 'carryover' or not ids:
        return rows
    next_slots = {}
    # ثبت‌نام قطعی بر ردیف خاکستری مقدم است
    for e in ClassSlotEnrollment.objects.filter(
        class_slot__term_id=saved.term_id, student_id__in=ids, payment_verified=True,
    ).select_related('class_slot', 'class_slot__carried_from_slot').order_by('-is_carryover', 'carryover_confirmed', 'id'):
        next_slots[e.student_id] = e.class_slot
    previous = {}
    if saved.source_term_id:
        for e in ClassSlotEnrollment.objects.filter(
            class_slot__term_id=saved.source_term_id, student_id__in=ids, payment_verified=True,
        ).exclude(is_carryover=True, carryover_confirmed=False).select_related('class_slot').order_by('id'):
            previous[e.student_id] = e.class_slot.teacher_name
    for row in rows:
        slot = next_slots.get(row.get('student_id'))
        if not slot:
            continue
        origin = slot.carried_from_slot
        row['teacher'] = teacher_status(slot, previous.get(row['student_id']) or (origin.teacher_name if origin else ''))['label']
    return rows


class ConfirmSlotTeacherView(APIView):
    """POST {confirmed: true|false} : قطعی‌کردن (یا برداشتن قطعیت) استادِ یک کلاس."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ویرایش ندارید'}, status=status.HTTP_403_FORBIDDEN)
        slot = ClassSlot.objects.filter(pk=pk).first()
        if not slot:
            return Response({'error': 'کلاس پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        confirmed = str(request.data.get('confirmed', '')).lower() in ('1', 'true', 'yes', 'on')
        if confirmed and not str(slot.teacher_name or '').strip():
            return Response({'error': 'ابتدا استاد کلاس را تعیین کنید'}, status=status.HTTP_400_BAD_REQUEST)
        # update() تا اعتبارسنجی/زمان‌بندی کلاس دوباره اجرا نشود
        ClassSlot.objects.filter(pk=pk).update(teacher_confirmed=confirmed)
        return Response({'id': slot.pk, 'teacher_confirmed': confirmed})
