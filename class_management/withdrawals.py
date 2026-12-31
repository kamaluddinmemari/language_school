"""افرادی که ثبت‌نام بودند ولی در Excel تازهٔ ثبت‌نامی‌ها نیستند (استرداد، کیف پول، انصراف).

چیزی خودکار حذف نمی‌شود: ابتدا فهرست با علت و مغایرت نشان داده می‌شود و حذف با تأیید کاربر است.
"""
import logging
import re

from datetime import timedelta

from django.utils import timezone
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models.signals import post_delete, post_save
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.menu_permissions import can_edit_menu
from .models import (ClassSlot, ClassSlotEnrollment, DropoutExtractList, EnrollmentRefund, Term, TermWithdrawal,
                     WalletTransaction)

logger = logging.getLogger(__name__)


def _digits(value):
    from .dropout_extract import _digits as digits
    return digits(value)


def _code(value):
    code = _digits(value)
    return code if len(code) == 10 else ''


def _phone(value):
    phone = _digits(value)[-10:]
    return phone if len(phone) == 10 else ''


def _name(value):
    value = str(value or '').replace('ي', 'ی').replace('ك', 'ک').replace('\u200c', ' ').casefold()
    return re.sub(r'\s+', ' ', value).strip()


def _jalali(value):
    from leads.no_answer import jalali
    return jalali(value)


def excel_people(rows):
    """شناسه‌های افراد فایل: کد ملی، (موبایل، نام)، موبایل و نام."""
    codes, pairs, phones, names = set(), set(), set(), set()
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        code, phone = _code(row.get('national_code')), _phone(row.get('phone'))
        name = _name(f"{row.get('first_name') or ''} {row.get('last_name') or ''}" if row.get('first_name') or row.get('last_name') else row.get('student_name'))
        if code:
            codes.add(code)
        if phone:
            phones.add(phone)
        if name:
            names.add(name)
        if phone and name:
            pairs.add((phone, name))
    return codes, pairs, phones, names


def identity_list(rows):
    """برای نگه‌داشتن «فهرست قبلی» در متادیتای لیست."""
    codes, pairs, _, _ = excel_people(rows)
    return sorted(codes) + sorted(f'{phone}|{name}' for phone, name in pairs)


class _TermOnly:
    """مقایسهٔ Excel پیش از ذخیرهٔ لیست: فقط ترم معلوم است."""
    pk = None

    def __init__(self, term):
        self.term, self.meta = term, {}


def remember_excel(saved, rows):
    if not saved.pk:
        return
    meta = dict(saved.meta or {})
    meta['excel_people'] = sorted(set(meta.get('excel_people') or []) | set(identity_list(rows)))
    saved.meta = meta
    saved.save(update_fields=['meta'])


def candidates(saved, rows):
    """ثبت‌نام‌شده‌های ترم (یا مستردشده‌ها) که در فایل تازه نیستند."""
    term = saved.term
    codes, pairs, phones, names = excel_people(rows)
    previous = set((saved.meta or {}).get('excel_people') or [])
    enrollments = {}
    for item in ClassSlotEnrollment.objects.filter(class_slot__term=term, payment_verified=True).exclude(
            is_carryover=True, carryover_confirmed=False).select_related('class_slot', 'student'):
        enrollments.setdefault(item.student_id, []).append(item)
    refunds = {}
    for item in EnrollmentRefund.objects.filter(class_slot__term=term).select_related('class_slot').order_by('created_at'):
        refunds[item.student_id] = item
    wallets = {}
    for item in WalletTransaction.objects.filter(class_slot__term=term, kind=WalletTransaction.Kind.CREDIT).select_related(
            'class_slot').order_by('created_at'):
        wallets[item.student_id] = item
    done = set(TermWithdrawal.objects.filter(term=term).values_list('student_id', flat=True))
    ids = (set(enrollments) | set(refunds) | set(wallets)) - done

    result = []
    for student in get_user_model().objects.filter(pk__in=ids, role='student').order_by('last_name', 'first_name'):
        code, phone = _code(student.national_code), _phone(student.phone)
        name = _name(f'{student.first_name} {student.last_name}')
        if (code and code in codes) or (phone and name and (phone, name) in pairs):
            continue
        items = enrollments.get(student.pk, [])
        refund, wallet = refunds.get(student.pk), wallets.get(student.pk)
        if items:
            # بعد از استرداد دوباره ثبت‌نام شده: آن استرداد علتِ نبودن در فایل نیست
            latest = max(item.created_at for item in items)
            refund = refund if refund and refund.created_at >= latest else None
            wallet = wallet if wallet and wallet.created_at >= latest else None
        problem = ''
        if not code and not phone:
            problem = 'کد ملی و موبایل معتبر در پرونده ندارد؛ تطبیق با فایل ممکن نیست'
        elif name and name in names:
            problem = 'هم‌نام او در فایل هست ولی کد ملی/موبایل فرق دارد؛ پیش از حذف بررسی کنید'
        elif phone and phone in phones:
            problem = 'شمارهٔ موبایل او در فایل با نام دیگری هست (خانواده یا اشتباه تایپی)'
        elif not code:
            problem = 'کد ملی معتبر ندارد؛ فقط با نام و موبایل بررسی شد'
        in_previous = bool((code and code in previous) or (phone and f'{phone}|{name}' in previous))
        if refund:
            reason, why = 'refund', f'استرداد {refund.amount:,} تومان در {_jalali(refund.created_at)} ثبت شده است'
        elif wallet:
            reason, why = 'wallet', f'{wallet.amount:,} تومان در {_jalali(wallet.created_at)} به کیف پول رفته است'
        else:
            reason = 'wallet' if items else ''
            why = ('در فایل قبلی بود و در فایل تازه نیست' if in_previous
                   else 'در سامانه ثبت‌نام است ولی در این فایل نیست') + '؛ شهریه به کیف پول منتقل می‌شود'
        current = items[0] if items else None
        slot = current.class_slot if current else getattr(refund or wallet, 'class_slot', None)
        result.append({
            'student_id': student.pk, 'name': f'{student.first_name} {student.last_name}'.strip(),
            'national_code': code, 'phone': student.phone or '',
            'class_number': getattr(slot, 'number', None), 'level': getattr(slot, 'assigned_level', '') or '',
            'amount': int(refund.amount if refund else wallet.amount if wallet else sum(i.tuition_amount or 0 for i in items)),
            'reason': reason, 'why': why, 'problem': problem, 'enrolled': bool(items),
            'credit': _credit_of(student.pk, term) if items else 0,
            'selected': not problem,
        })
    # فایل ناقص نباید باعث واریز گروهی شود
    if too_many(len(result), len(enrollments)):
        for row in result:
            row['selected'] = False
    return result


def too_many(missing, enrolled):
    return missing > max(10, enrolled * 0.3)


def _credit_of(student_id, term):
    """مبلغی که می‌شود به کیف پول برگرداند: شهریهٔ کلاس‌های قطعیِ همین ترم که هنوز برنگشته است."""
    total = 0
    for item in ClassSlotEnrollment.objects.filter(
            student_id=student_id, class_slot__term=term, payment_verified=True,
    ).exclude(is_carryover=True, carryover_confirmed=False):
        returned = (EnrollmentRefund.objects.filter(student_id=student_id, class_slot=item.class_slot,
                                                    created_at__gte=item.created_at).exists()
                    or WalletTransaction.objects.filter(student_id=student_id, class_slot=item.class_slot,
                                                        kind=WalletTransaction.Kind.CREDIT,
                                                        created_at__gte=item.created_at).exists())
        if not returned:
            total += item.tuition_amount or 0
    return int(total)


def _label(item):
    head = {'wallet': 'ریزشی — انتقال به کیف پول از ترم گذشته', 'refund': 'ریزشی — استرداد وجه از ترم گذشته'}
    return f"{head.get(item.reason, 'ریزشی — انصراف در ترم گذشته')} | {item.term.title}"[:255]


def done_rows(term):
    return [{
        'student_id': item.student_id, 'name': f'{item.student.first_name} {item.student.last_name}'.strip(),
        'level': item.level, 'class_number': item.class_number, 'reason_text': item.reason_text,
        'date': _jalali(item.created_at), 'carried_to': item.carried_to.title if item.carried_to else '',
    } for item in TermWithdrawal.objects.filter(term=term).select_related('student', 'carried_to')]


def withdrawn_students(term):
    """حذف‌شده‌های این ترم که دوباره ثبت‌نام قطعی نشده‌اند (نباید به لیست انتظار همین ترم برگردند)."""
    items = list(TermWithdrawal.objects.filter(term=term).select_related('student'))
    if not items:
        return []
    again = set(ClassSlotEnrollment.objects.filter(
        class_slot__term=term, payment_verified=True, student_id__in=[i.student_id for i in items],
    ).exclude(is_carryover=True, carryover_confirmed=False).values_list('student_id', flat=True))
    return [item.student for item in items if item.student_id not in again]


def _records_of(student, term):
    from leads.followup_sync import _identity, _same
    from leads.models import UnregisteredStudent
    identity = (student.national_code, student.phone, f'{student.first_name} {student.last_name}')
    return [r for r in UnregisteredStudent.objects.filter(term=term) if _same(_identity(r), identity)]


HIDE_AFTER = timedelta(days=1)


def hidden_codes(term_id):
    """کد ملیِ استرداد/حذف‌شده‌هایی که یک روز از حذفشان گذشته و دیگر در فهرست پیگیری آن ترم دیده نمی‌شوند."""
    return set(TermWithdrawal.objects.filter(term_id=term_id, created_at__lte=timezone.now() - HIDE_AFTER)
               .exclude(student__national_code__isnull=True).exclude(student__national_code='')
               .values_list('student__national_code', flat=True))


def refunded_codes(term_id):
    """کد ملی افرادِ مستردشده در ترم؛ برای حذف فوری از مخرج آمار، مستقل از زمان پنهان‌شدن از فهرست."""
    return set(TermWithdrawal.objects.filter(term_id=term_id, reason=TermWithdrawal.Reason.REFUND)
               .exclude(student__national_code__isnull=True).exclude(student__national_code='')
               .values_list('student__national_code', flat=True))


def hidden_ids(kind, term_id):
    """شناسهٔ ردیف‌های پنهان‌شدهٔ یک عنوان پیگیری."""
    from leads.models import UnregisteredStudent
    from .models import DropoutExtractFollowUp
    model = {'unregistered': UnregisteredStudent, 'consecutive-dropouts': DropoutExtractFollowUp}.get(kind)
    codes = hidden_codes(term_id) if model else set()
    if not codes:
        return set()
    return set(model.objects.filter(term_id=term_id, national_code__in=codes).values_list('pk', flat=True))


def _was_called(record):
    return bool(record.contacted or record.no_answer or record.in_class or record.not_coming or record.followups.exists())


def carry_to_next_terms():
    """حذف‌شده‌هایی که ترم بعدشان تعریف شده، با برچسب «استرداد وجه» وارد لیست انتظار آن ترم می‌شوند."""
    from leads.models import UnregisteredStudent
    for item in TermWithdrawal.objects.filter(carried_to__isnull=True).select_related('student', 'term'):
        next_term = Term.objects.filter(start_date__gt=item.term.start_date).order_by('start_date', 'id').first()
        if not next_term:
            continue
        student = item.student
        label = _label(item)
        try:
            with transaction.atomic():
                records = _records_of(student, next_term)
                registered = ClassSlotEnrollment.objects.filter(
                    student=student, class_slot__term=next_term, payment_verified=True,
                ).exclude(is_carryover=True, carryover_confirmed=False).exists()
                if records:
                    for record in records:
                        record.refund_label = label
                        record.is_dropout = True
                        record.save()
                elif not registered:
                    UnregisteredStudent.objects.create(
                        first_name=student.first_name or '—', last_name=student.last_name or '—',
                        national_code=student.national_code or '', phone=student.phone or '',
                        class_level=item.level or 'نامشخص', gender=student.gender or '', term=next_term,
                        refund_label=label, row_description=label, submitted_by=item.created_by,
                        is_dropout=True, dropout_from_term=item.term,
                        followup_category=UnregisteredStudent.FollowupCategory.DROPOUT,
                    )
                item.carried_to = next_term
                item.save(update_fields=['carried_to'])
        except Exception:
            logger.exception('carry withdrawal to next term failed: %s', item.pk)


def apply(saved, rows, chosen, user):
    from leads.models import UnregisteredStudent
    term = saved.term
    current = {row['student_id']: row for row in candidates(saved, rows)}
    removed, failed = [], []
    for entry in chosen:
        row = current.get(entry.get('student_id'))
        if not row:
            failed.append({'student_id': entry.get('student_id'), 'error': 'این فرد دیگر در فهرست کم‌شده‌ها نیست.'})
            continue
        reason = entry.get('reason') or row['reason']
        if reason not in TermWithdrawal.Reason.values:
            failed.append({'student_id': row['student_id'], 'error': f"علت حذف «{row['name']}» را انتخاب کنید."})
            continue
        with transaction.atomic():
            student = get_user_model().objects.select_for_update().get(pk=row['student_id'])
            if TermWithdrawal.objects.filter(student=student, term=term).exists():
                continue
            # واریز به کیف پول فقط برای علت «کیف پول» و فقط پولی که قبلاً برنگشته است
            credit = 0
            if reason == 'wallet':
                credit = _credit_of(student.pk, term)
                try:
                    credit = max(0, min(credit, int(entry['amount'])))
                except (KeyError, TypeError, ValueError):
                    pass
            TermWithdrawal.objects.create(
                student=student, term=term, reason=reason, note=str(entry.get('note') or row['why'])[:255],
                amount=max(credit if reason == 'wallet' else row['amount'], 0), class_number=str(row['class_number'] or ''), level=row['level'],
                created_by=user,
            )
            slot = None
            for enrollment in ClassSlotEnrollment.objects.filter(student=student, class_slot__term=term) \
                    .select_related('class_slot'):
                slot = slot or enrollment.class_slot
                enrollment.delete()
            if credit:
                student.wallet_balance += credit
                student.save(update_fields=['wallet_balance'])
                WalletTransaction.objects.create(
                    student=student, kind=WalletTransaction.Kind.CREDIT, amount=credit, class_slot=slot,
                    reason=f'ریزشی — انتقال شهریهٔ {term.title} به کیف پول'[:255],
                )
            # در همین ترم دوباره وارد لیست انتظار/پیگیری نمی‌شود
            for record in _records_of(student, term):
                if record.status == UnregisteredStudent.Status.TRACKING and not _was_called(record):
                    record.delete()
            # از آمارِ «ثبت‌نامِ تازه از Excel» هم بیرون می‌رود
            for other in DropoutExtractList.objects.select_for_update().filter(term=term):
                meta = dict(other.meta or {})
                log = meta.get('manual_registered_log') or []
                kept = [x for x in log if str((x or {}).get('student_id')) != str(student.pk)]
                if len(kept) != len(log):
                    meta['manual_registered_log'] = kept
                    other.meta = meta
                    other.save(update_fields=['meta'])
        removed.append({'student_id': student.pk, 'name': row['name'], 'credit': credit})
    carry_to_next_terms()
    return removed, failed


def _confirmed(student_id, term_id):
    return ClassSlotEnrollment.objects.filter(
        student_id=student_id, class_slot__term_id=term_id, payment_verified=True,
    ).exclude(is_carryover=True, carryover_confirmed=False).exists()


def auto_withdraw(student_id, term_id):
    """استرداد/کیف پول ثبت شده و فرد دیگر در هیچ کلاسِ آن ترم نیست ← وضعیت استرداد و پیگیری ترم بعد."""
    if not student_id or not term_id or _confirmed(student_id, term_id):
        return
    if TermWithdrawal.objects.filter(student_id=student_id, term_id=term_id).exists():
        return
    refund = EnrollmentRefund.objects.filter(student_id=student_id, class_slot__term_id=term_id) \
        .select_related('class_slot').order_by('-created_at').first()
    wallet = None if refund else WalletTransaction.objects.filter(
        student_id=student_id, class_slot__term_id=term_id, kind=WalletTransaction.Kind.CREDIT,
    ).select_related('class_slot').order_by('-created_at').first()
    source = refund or wallet
    if not source:
        return
    from leads.models import UnregisteredStudent
    student = get_user_model().objects.get(pk=student_id)
    term = Term.objects.get(pk=term_id)
    with transaction.atomic():
        item = TermWithdrawal.objects.create(
            student=student, term=term, reason='refund' if refund else 'wallet', amount=source.amount,
            class_number=str(getattr(source.class_slot, 'number', '') or ''),
            level=getattr(source.class_slot, 'assigned_level', '') or '',
            created_by=getattr(refund, 'refunded_by', None),
        )
        TermWithdrawal.objects.filter(pk=item.pk).update(created_at=source.created_at)  # تاریخ واقعی استرداد
        for record in _records_of(student, term):
            if record.status == UnregisteredStudent.Status.TRACKING and not _was_called(record):
                record.delete()
    carry_to_next_terms()


def undo_withdrawal(student_id, term_id):
    """دوباره در همان ترم ثبت‌نام شد: برچسب استرداد برداشته می‌شود."""
    if not _confirmed(student_id, term_id):
        return
    for item in TermWithdrawal.objects.filter(student_id=student_id, term_id=term_id).select_related(
            'student', 'term', 'carried_to'):
        if item.carried_to:
            for record in _records_of(item.student, item.carried_to):
                if not record.refund_label:
                    continue
                untouched = (record.row_description == record.refund_label and not record.assigned_to_id
                             and not record.followups.exists())
                if untouched:
                    record.delete()
                else:
                    record.refund_label = ''
                    record.save()
        item.delete()


def _later(action, student_id, term_id):
    def run():
        try:
            action(student_id, term_id)
        except Exception:
            logger.exception('%s failed: student=%s term=%s', action.__name__, student_id, term_id)
    transaction.on_commit(run)


def _money_saved(sender, instance, created, raw=False, **kwargs):
    if created and not raw and instance.class_slot_id and getattr(instance, 'kind', 'credit') == 'credit':
        _later(auto_withdraw, instance.student_id, instance.class_slot.term_id)


def _slot_term(class_slot_id):
    return ClassSlot.objects.filter(pk=class_slot_id).values_list('term_id', flat=True).first()


def _enrollment_deleted(sender, instance, **kwargs):
    term_id = _slot_term(instance.class_slot_id)
    if term_id and EnrollmentRefund.objects.filter(student_id=instance.student_id, class_slot__term_id=term_id).exists():
        _later(auto_withdraw, instance.student_id, term_id)


def _enrollment_saved(sender, instance, raw=False, **kwargs):
    if raw or not TermWithdrawal.objects.filter(student_id=instance.student_id).exists():
        return
    term_id = _slot_term(instance.class_slot_id)
    if term_id:
        _later(undo_withdrawal, instance.student_id, term_id)


class DropoutExtractWithdrawalView(APIView):
    """POST {list_id, b_rows} پیش‌نمایش؛ با {items:[{student_id, reason, note}]} حذف تأییدشده."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not can_edit_menu(request.user, 'class-management'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            if request.data.get('list_id'):
                saved = DropoutExtractList.objects.select_related('term').get(pk=int(request.data.get('list_id')))
            else:
                saved = _TermOnly(Term.objects.get(pk=int(request.data.get('term_id'))))
        except (DropoutExtractList.DoesNotExist, Term.DoesNotExist, TypeError, ValueError):
            return Response({'error': 'لیست یا ترم پیدا نشد'}, status=status.HTTP_400_BAD_REQUEST)
        rows = request.data.get('b_rows')
        if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
            return Response({'error': 'ابتدا فایل Excel ثبت‌نامی‌ها را وارد کنید.'}, status=status.HTTP_400_BAD_REQUEST)
        removed, failed = [], []
        chosen = request.data.get('items')
        if isinstance(chosen, list) and chosen:
            removed, failed = apply(saved, rows, [x for x in chosen if isinstance(x, dict)], request.user)
        else:
            carry_to_next_terms()
        next_term = Term.objects.filter(start_date__gt=saved.term.start_date).order_by('start_date', 'id').first()
        missing = candidates(saved, rows)
        remember_excel(saved, rows)  # مبنای «در فایل قبلی بود» برای دفعهٔ بعد
        return Response({
            'term': saved.term.title, 'next_term': next_term.title if next_term else '',
            'missing': missing, 'done': done_rows(saved.term),
            'partial_file': too_many(len(missing), ClassSlotEnrollment.objects.filter(
                class_slot__term=saved.term, payment_verified=True).values('student_id').distinct().count()),
            'removed': removed, 'failed': failed,
            'reasons': [{'value': v, 'label': label} for v, label in TermWithdrawal.Reason.choices],
        })


def _term_saved(sender, instance, **kwargs):
    transaction.on_commit(carry_to_next_terms)


def connect():
    for model in (EnrollmentRefund, WalletTransaction):
        post_save.connect(_money_saved, sender=model, dispatch_uid=f'withdraw_{model.__name__}')
    post_delete.connect(_enrollment_deleted, sender=ClassSlotEnrollment, dispatch_uid='withdraw_enrollment_deleted')
    post_save.connect(_enrollment_saved, sender=ClassSlotEnrollment, dispatch_uid='withdraw_enrollment_saved')
    post_save.connect(_term_saved, sender=Term, dispatch_uid='carry_withdrawals_to_next_term')
