from django.utils import timezone

from .models import Debtor, UnregisteredStudent, normalize_phone


CARRYOVER_DEBT_LABEL = 'دانش‌آموز انتقالی از ترم قبل در دست بررسی و منتظر ثبت‌نام'


def _same_person(record, student):
    record_phone = normalize_phone(getattr(record, 'phone', ''))
    student_phone = normalize_phone(getattr(student, 'phone', ''))
    names_match = (
        (record.first_name or '').strip().casefold() == (student.first_name or '').strip().casefold()
        and (record.last_name or '').strip().casefold() == (student.last_name or '').strip().casefold()
    )
    if record_phone and student_phone:
        return record_phone == student_phone and names_match
    return names_match


def create_carryover_debtor(student, source_term, target_slot):
    """Create/update the target-term debt tracker for a roster-only carryover."""
    from class_management.models import DiscountedPerson

    level = str(target_slot.assigned_level or '').strip()
    tuition_amount = target_slot.term.tuition_for_registration() if target_slot.term_id else 0
    discount = DiscountedPerson.objects.filter(student=student).order_by('-updated_at').first()
    discount_percent = discount.discount_percent if discount else 0
    amount = round(tuition_amount * (100 - discount_percent) / 100)
    phone = (student.phone or '').strip() or f'ID{student.pk}'

    debtor = None
    for candidate in Debtor.objects.filter(term=target_slot.term).order_by('-created_at'):
        if _same_person(candidate, student):
            debtor = candidate
            break
    description = (debtor.description if debtor else '').strip()
    if CARRYOVER_DEBT_LABEL not in description:
        description = f'{CARRYOVER_DEBT_LABEL} — {description}'.strip(' —')
    if debtor is None:
        debtor = Debtor(
            first_name=student.first_name or 'دانش‌آموز', last_name=student.last_name or '',
            phone=phone, class_level=level, debt_amount=amount, description=description,
            status=Debtor.Status.PENDING, term=target_slot.term,
        )
    else:
        debtor.first_name = student.first_name or debtor.first_name
        debtor.last_name = student.last_name or debtor.last_name
        debtor.phone = phone
        debtor.class_level = level
        debtor.debt_amount = amount if amount else debtor.debt_amount
        debtor.description = description
        debtor.status = Debtor.Status.PENDING
        debtor.settled_at = None
    debtor.save()
    return debtor


def mark_student_registered(student, term):
    """Move matching debt/unregistered trackers to registered after a class enrollment."""
    if not term:
        return
    now = timezone.now()
    for debtor in Debtor.objects.filter(term=term).exclude(status=Debtor.Status.REGISTERED):
        if _same_person(debtor, student):
            debtor.status = Debtor.Status.REGISTERED
            debtor.settled_at = now
            debtor.save(update_fields=['status', 'settled_at', 'updated_at'])
    for record in UnregisteredStudent.objects.filter(term=term).exclude(status=UnregisteredStudent.Status.REGISTERED):
        if _same_person(record, student):
            record.status = UnregisteredStudent.Status.REGISTERED
            record.registered_at = now
            record.save(update_fields=['status', 'registered_at', 'updated_at'])


def auto_register_waiting_leads_throttled(seconds=300):
    """برای صفحه‌هایی که مدام تازه می‌شوند؛ ثبت‌نام‌های جدید خودشان از طریق signal فوراً اعمال می‌شوند."""
    from django.core.cache import cache
    if not cache.add('auto_register_waiting_run', 1, seconds):
        return 0
    return auto_register_waiting_leads()


def auto_register_waiting_leads():
    """
    هر فردِ «در انتظار پیگیری» در لیست انتظار ورودی‌های جدید که (از هر راهی: ثبت در کلاس، ثبت‌نام مستقیم، اپ،
    اکسل، تأیید ریزشی/انتقالی، ...) ثبت‌نام قطعی در کلاسِ ترمِ خودش یا ترم‌های بعدتر دارد، خودکار «ثبت‌نام شد» می‌شود
    و از لیست انتظار خارج می‌شود. تطبیق: کدملی؛ در نبود آن، نام‌ونام‌خانوادگی + موبایل. برمی‌گرداند: تعداد افراد خارج‌شده.
    """
    from class_management.models import ClassSlotEnrollment, get_current_term
    from .models import NewLead, normalize_national_code, normalize_phone
    # تعیین‌سطح‌شده‌ای که «نمی‌آید» ثبت شده ولی بعداً ثبت‌نام کرده هم خارج می‌شود
    from django.db.models import Q
    open_q = Q(status=NewLead.Status.PENDING) | Q(status=NewLead.Status.CANCELLED, lt_listed_at__isnull=False)
    pending = list(NewLead.objects.filter(open_q).select_related('term'))
    if not pending:
        return 0
    fallback_term = get_current_term()

    def lead_start(lead):
        term = lead.term or fallback_term
        return getattr(term, 'start_date', None)

    starts = [d for d in (lead_start(l) for l in pending) if d]
    if not starts:
        return 0
    enrollments = (
        ClassSlotEnrollment.objects.filter(payment_verified=True, class_slot__term__start_date__gte=min(starts))
        .exclude(is_carryover=True, carryover_confirmed=False)
        .select_related('student', 'class_slot__term')
    )
    by_code, by_name_phone = {}, {}
    for e in enrollments:
        st, start = e.student, e.class_slot.term.start_date if e.class_slot.term_id else None
        if not start:
            continue
        code = normalize_national_code(getattr(st, 'national_code', '') or '')
        phone = normalize_phone(getattr(st, 'phone', '') or '')
        if code:
            by_code[code] = max(by_code.get(code, start), start)
        if phone:
            key = ((st.first_name or '').strip().casefold(), (st.last_name or '').strip().casefold(), phone)
            by_name_phone[key] = max(by_name_phone.get(key, start), start)
    done = []
    for lead in pending:
        need = lead_start(lead)
        if not need:
            continue
        code = normalize_national_code(lead.national_code or '')
        reached = by_code.get(code) if code else None
        if reached is None:
            reached = by_name_phone.get(((lead.first_name or '').strip().casefold(), (lead.last_name or '').strip().casefold(), normalize_phone(lead.phone or '')))
        if reached is not None and reached >= need:
            done.append(lead.id)
    if done:
        NewLead.objects.filter(open_q, id__in=done).update(
            status=NewLead.Status.REGISTERED, registered_at=timezone.now(), no_response=False,
        )
    return len(done)
