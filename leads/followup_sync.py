"""همگام‌سازی دوطرفهٔ نتیجهٔ تماس بین «ریزشی دو ترم متوالی» و «ثبت‌نام‌نشده‌ها»."""
import logging

from django.db import transaction
from django.utils import timezone

from .models import UnregisteredStudent, UnregisteredStudentFollowup, build_identity_key
from .no_answer import record as record_no_answer

logger = logging.getLogger(__name__)

SYNC_MARK = 'همگام‌سازی از لیست ریزشی'
FROM_DROPOUT = 'از لیست ریزشی دو ترم متوالی'
FROM_UNREGISTERED = 'از پیگیری ثبت‌نام‌نشده‌ها'
FROM_WAITING = 'از لیست منتظر ثبت‌نام (پایین)'
_DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')


def _digits(value):
    return ''.join(c for c in str(value or '').translate(_DIGITS) if c.isdigit())


def _name(value):
    return ''.join(str(value or '').replace('ي', 'ی').replace('ك', 'ک').replace('\u200c', '').split()).casefold()


def _same(a, b):
    """a و b به شکل (کد ملی، موبایل، نام کامل). کد ملی‌های متفاوت همیشه دو فرد جدا هستند."""
    code_a, code_b = _digits(a[0]), _digits(b[0])
    if code_a and code_b:
        return code_a == code_b
    phone_a, phone_b = _digits(a[1])[-10:], _digits(b[1])[-10:]
    name = _name(a[2])
    if not name or name != _name(b[2]):
        return False
    if phone_a and phone_b:
        return phone_a == phone_b
    return not (code_a or code_b or phone_a or phone_b)


def _identity(record):
    return (record.national_code, record.phone, f'{record.first_name} {record.last_name}')


def _row_identity(row):
    name = row.get('student_name') or f"{row.get('first_name') or ''} {row.get('last_name') or ''}"
    return (row.get('national_code'), row.get('phone'), name)


def _who(user):
    if not user:
        return ''
    return user.get_full_name().strip() or user.username


def state_label(contacted, no_answer, not_coming, in_class=False):
    if not_coming:
        return 'فرد کلاً نمی‌آید'
    if in_class:
        return 'فرد سر کلاس است'
    if no_answer:
        return 'فرد جواب نداد'
    if contacted:
        return 'تماس گرفته شد'
    return 'وضعیت تماس برداشته شد'


def change_text(what, source, user):
    who = _who(user)
    return (f'«{what}» — {source}' + (f' — توسط {who}' if who else ''))[:255]


def mark_moved(record, how, user):
    """ثبت آخرین وضعیت برای جابه‌جایی دستی یا انتقال از اپ."""
    label = state_label(record.contacted, record.no_answer, record.not_coming, record.in_class)
    if not (record.contacted or record.no_answer or record.not_coming or record.in_class):
        label = 'هنوز تماسی ثبت نشده'
    record.last_change_at = timezone.now()
    record.last_change_text = change_text(label, how, user)
    UnregisteredStudent.objects.filter(pk=record.pk).update(
        last_change_at=record.last_change_at, last_change_text=record.last_change_text,
    )


def _is_registered(identity, term):
    from class_management.models import ClassSlotEnrollment
    code = _digits(identity[0])
    if not code or not term:
        return False
    return ClassSlotEnrollment.objects.filter(
        class_slot__term=term, student__role='student', student__national_code=code,
    ).exclude(is_carryover=True, carryover_confirmed=False).exists()


def _find_record(identity, term):
    matches = [r for r in UnregisteredStudent.objects.filter(term=term).order_by('-created_at', '-id')
               if _same(_identity(r), identity)]
    # ردیف لیست بالا بر ردیف «منتظر ثبت‌نام» مقدم است
    matches.sort(key=lambda r: r.followup_category == UnregisteredStudent.FollowupCategory.WAITING)
    return matches[0] if matches else None


def dropout_assignee_lookup(term, only_called=False):
    """تابعی که برای هر فرد، پیگیرِ او در «ریزشی دو ترم متوالی» همین ترم را برمی‌گرداند (یا None)."""
    from class_management.models import DropoutExtractFollowUp
    by_code, people, lists = {}, [], {}
    items = DropoutExtractFollowUp.objects.filter(term=term).exclude(mode='carryover').select_related(
        'saved_list', 'assigned_to', 'updated_by',
    ).order_by('-updated_at', '-id')
    explicit, callers = [], []
    for item in items:
        called = item.contacted or item.no_answer or item.not_coming or item.in_class
        if only_called and not called:
            continue
        if item.assigned_to and item.assigned_to.is_active:
            explicit.append((item, item.assigned_to_id))
        elif not item.assigned_to_id and called and item.updated_by and item.updated_by.is_active \
                and item.updated_by.role in ('office', 'employee', 'evaluator'):
            # بدون ارجاع صریح: همان کارمندی که تماس را ثبت کرده پیگیر است
            callers.append((item, item.updated_by_id))
    for item, assignee_id in explicit + callers:  # ارجاع صریح مقدم است
        code = _digits(item.national_code) if len(str(item.national_code)) == 10 else ''
        if item.saved_list_id:
            if item.saved_list_id not in lists:
                lists[item.saved_list_id] = {str(r.get('key')): r for r in (item.saved_list.rows or []) if isinstance(r, dict)}
            row = lists[item.saved_list_id].get(item.national_code)
            if row is not None:
                identity = _row_identity(row)
                code = _digits(identity[0]) or code
                people.append((identity, assignee_id))
        if len(code) == 10:
            by_code.setdefault(code, assignee_id)

    def lookup(identity):
        code = _digits(identity[0])
        if code and code in by_code:
            return by_code[code]
        return next((assignee for other, assignee in people if _same(other, identity)), None)

    return lookup


def assign_from_dropout(item, saved, previous_id=None):
    """پیگیرِ ریزشی را روی ردیفِ همان فرد در لیست بالای ثبت‌نام‌نشده‌ها می‌گذارد.
    فقط ردیف بدون پیگیر (یا با پیگیر قبلیِ همین ریزشی) تغییر می‌کند."""
    if not item.assigned_to_id or not (item.contacted or item.no_answer or item.not_coming or item.in_class):
        return 0
    row = next((r for r in ((saved.rows if saved else None) or [])
                if isinstance(r, dict) and str(r.get('key')) == item.national_code), None)
    identity = _row_identity(row) if row else (item.national_code, '', '')
    if not _digits(identity[0]) and len(_digits(item.national_code)) == 10:
        identity = (item.national_code, identity[1], identity[2])
    records = UnregisteredStudent.objects.filter(term=saved.term if saved else item.term).exclude(
        followup_category=UnregisteredStudent.FollowupCategory.WAITING,
    ).exclude(status=UnregisteredStudent.Status.REGISTERED)
    ids = [r.pk for r in records
           if r.assigned_to_id in (None, previous_id) and r.assigned_to_id != item.assigned_to_id
           and _same(_identity(r), identity)]
    return UnregisteredStudent.objects.filter(pk__in=ids).update(assigned_to_id=item.assigned_to_id)


def fix_moved_assignees(term):
    """اصلاح موارد ازقبل‌منتقل‌شده: پیگیر ردیف لیست بالا همان پیگیر ریزشی می‌شود.
    ردیفی که از ریزشی آمده، حتی اگر پیگیر دیگری داشته باشد، اصلاح می‌شود؛ بقیه فقط اگر بدون پیگیر باشند."""
    lookup = dropout_assignee_lookup(term, only_called=True)
    records = UnregisteredStudent.objects.filter(term=term).exclude(
        followup_category=UnregisteredStudent.FollowupCategory.WAITING,
    ).exclude(status=UnregisteredStudent.Status.REGISTERED)
    from_dropout = set(records.filter(last_change_text__contains=FROM_DROPOUT).values_list('pk', flat=True))
    from_dropout |= set(records.filter(followups__note__contains=SYNC_MARK).values_list('pk', flat=True))
    changed = 0
    for record in records:
        assignee_id = lookup(_identity(record))
        if not assignee_id or record.assigned_to_id == assignee_id:
            continue
        if record.assigned_to_id and record.pk not in from_dropout:
            continue
        changed += UnregisteredStudent.objects.filter(pk=record.pk).update(assigned_to_id=assignee_id)
    return changed


def _came_from_dropout(record):
    return (FROM_DROPOUT in (record.last_change_text or '')
            or record.followups.filter(note__contains=SYNC_MARK).exists())


def _state_of(record):
    return (record.contacted, record.no_answer, record.not_coming, record.in_class)


def _move_below(record, now):
    record.category_before_move = record.followup_category
    record.followup_category = UnregisteredStudent.FollowupCategory.WAITING
    record.move_direction, record.moved_at = 'down', now


def _apply_to_unregistered(identity, term, state, user, source, row, at=None, assignee_id=None, new_try=False):
    """«پاسخگو نبود»، «سر کلاس است» و «احتمالاً می‌آید» خودکار به لیست بالا می‌روند؛
    فقط «این ترم نمی‌آید» در لیست پایین می‌ماند."""
    contacted, no_answer, not_coming, in_class = state
    if not term or _is_registered(identity, term):
        return
    record = _find_record(identity, term)
    if record and record.status == UnregisteredStudent.Status.REGISTERED:
        return
    waiting = bool(record) and record.followup_category == UnregisteredStudent.FollowupCategory.WAITING
    goes_up = (contacted or no_answer or in_class) and not not_coming
    if not record and not goes_up:
        return
    now = at or timezone.now()
    # پیگیرِ بخش ریزشی، پیگیرِ همین فرد در لیست بالا هم می‌شود
    assignee_id = assignee_id or dropout_assignee_lookup(term)(identity)
    if not record:
        first = str(row.get('first_name') or '').strip()
        last = str(row.get('last_name') or '').strip()
        if not (first or last):
            parts = str(identity[2] or '').split()
            first, last = (parts[0] if parts else ''), ' '.join(parts[1:])
        if not (first or last):
            return
        level = str(row.get('level') or '').strip()
        level = (level if level and level != '—' else 'نامشخص')[:50]
        national, phone = _digits(identity[0])[:20], str(identity[1] or '').strip()[:20]
        if UnregisteredStudent.objects.filter(
            term=term, identity_key=build_identity_key(national, phone, first, last, level),
        ).exists():
            return
        record = UnregisteredStudent.objects.create(
            first_name=(first or 'نامشخص')[:150], last_name=(last or 'نامشخص')[:150],
            class_level=level, national_code=national, phone=phone, term=term,
            submitted_by=user, move_direction='up', moved_at=now, assigned_to_id=assignee_id,
        )
    elif waiting:
        if goes_up:
            record.assigned_to_id = assignee_id or record.assigned_to_id
            before = record.category_before_move
            record.followup_category = before if before in ('unpaid', 'dropout', 'none') else UnregisteredStudent.FollowupCategory.UNPAID
            record.category_before_move = ''
            record.move_direction, record.moved_at = 'up', now
        elif _state_of(record) == state and not new_try:
            return
    else:
        newly_assigned = bool(assignee_id) and not record.assigned_to_id
        if newly_assigned:
            record.assigned_to_id = assignee_id
        if not_coming and _came_from_dropout(record):
            _move_below(record, now)
        elif _state_of(record) == state and not (new_try and no_answer):
            if newly_assigned:
                record.save(update_fields=['assigned_to', 'updated_at'])
            return
    changed_call = (record.contacted, record.no_answer) != (contacted, no_answer) or (new_try and no_answer)
    record.contacted, record.no_answer, record.not_coming, record.in_class = state
    record.last_change_at = now
    record.last_change_text = change_text(state_label(*state), source, user)
    record.save()
    # ردیفی که بالا آمده باید سابقهٔ تماس داشته باشد تا دوباره «تماس‌نگرفته» شمرده نشود
    if changed_call or ((contacted or no_answer) and not record.followups.exists()):
        if contacted or no_answer:
            note = 'تماس گرفته شد، پاسخگو نبود' if no_answer else 'پیگیری شد'
            call = UnregisteredStudentFollowup.objects.create(student=record, followed_up_by=user, note=f'{note} ({SYNC_MARK})')
            if at:  # تماس قدیمی به اسم امروز حساب نشود
                UnregisteredStudentFollowup.objects.filter(pk=call.pk).update(followed_up_at=at)
        elif not (in_class or not_coming):
            record.followups.filter(note__contains=SYNC_MARK).delete()


def _apply_to_dropout(identity, term, state, user, source, skip_pk=None, at=None, new_try=False):
    from class_management.models import DropoutExtractFollowUp, DropoutExtractList
    if not term:
        return
    # تماسِ پاسخ‌داده‌شده در ثبت‌نام‌نشده‌ها باید در ریزشی هم «گفتگوی موفق» ثبت شود؛
    # و برعکس، گفتگوی موفقِ قبلیِ ریزشی با تماسِ «پاسخگو نبود»ِ بعدی پاک نمی‌شود.
    # در هر دو جهت، اولین زمان و تماس‌گیرندهٔ گفتگوی موفق حفظ می‌شود تا سابقهٔ قبلی کارمند گم نشود.
    contacted, no_answer, not_coming, _in_class = state
    answered_now = bool(contacted and not no_answer and not not_coming)
    targets = {}
    for saved in DropoutExtractList.objects.filter(term=term).exclude(mode='carryover'):
        for row in (saved.rows or []):
            if isinstance(row, dict) and _same(_row_identity(row), identity):
                code = _digits(row.get('national_code') or row.get('key'))
                key = code if len(code) == 10 else str(row.get('key') or '')[:10]
                if key:
                    targets[(saved.pk, key)] = saved
    items = []
    for (_, key), saved in targets.items():
        item = DropoutExtractFollowUp.objects.filter(saved_list=saved, national_code=key).first()
        if not item:
            if not any(state):
                continue
            item = DropoutExtractFollowUp(national_code=key, term=term, mode=saved.mode, saved_list=saved)
        items.append(item)
    code = _digits(identity[0])
    if len(code) == 10:
        items += list(DropoutExtractFollowUp.objects.filter(term=term, national_code=code, saved_list__isnull=True))
    now = at or timezone.now()
    for item in items:
        if item.pk and item.pk == skip_pk:
            continue
        # گفتگوی موفقِ قبلی هرگز با یک وضعیت بعدی پاک نمی‌شود؛ فقط اگر هنوز ثبت نشده و این تماس پاسخ‌داده‌شده است ثبت می‌شود.
        keep_answered = bool(item.answered_at) if item.pk else False
        again = new_try and no_answer
        if item.pk and _state_of(item) == state and not (answered_now and not keep_answered) and not again:
            continue
        if not item.pk or (item.contacted, item.no_answer) != state[:2] or item.in_class != state[3] or again:
            item.contacted_at = now if (state[0] or state[1] or state[3]) else None
        item.contacted, item.no_answer, item.not_coming, item.in_class = state
        if keep_answered:
            # وضعیت فعلی عوض می‌شود، ولی «اولین گفتگوی موفق» و تماس‌گیرنده‌اش دست‌نخورده می‌ماند
            # (save() مدل هم فقط وقتی answered_at خالی است آن را پر می‌کند).
            pass
        elif answered_now:
            item.answered_at = now
            item.answered_by_id = user.pk if user else item.answered_by_id
        item.last_change_at = now
        item.last_change_text = change_text(state_label(*state), source, user)
        item.updated_by = user
        item.save()
        if again:
            record_no_answer('consecutive-dropouts', item.pk, user)


def sync_from_dropout(item, saved, user, at=None, new_try=False):
    """بعد از تغییر وضعیت در لیست ریزشی."""
    try:
        with transaction.atomic():
            row = next((r for r in ((saved.rows if saved else None) or [])
                        if isinstance(r, dict) and item.national_code in (str(r.get('key')), _digits(r.get('national_code')))), None)
            if row is None:
                from accounts.models import User
                person = User.objects.filter(role='student', national_code=item.national_code).first()
                if not person:
                    return
                row = {'first_name': person.first_name, 'last_name': person.last_name,
                       'national_code': person.national_code, 'phone': person.phone}
            identity = _row_identity(row)
            if not _digits(identity[0]) and len(_digits(item.national_code)) == 10:
                identity = (item.national_code, identity[1], identity[2])
            term = saved.term if saved else item.term
            state = _state_of(item)
            _apply_to_unregistered(identity, term, state, user, FROM_DROPOUT, row, at=at,
                                   assignee_id=item.assigned_to_id, new_try=new_try)  # خالی = از روی تماس‌گیرنده
            _apply_to_dropout(identity, term, state, user, FROM_DROPOUT, skip_pk=item.pk, at=at, new_try=new_try)
    except Exception:
        logger.exception('followup sync from dropout failed')


def _lower_not_coming(record):
    """«این ترم نمی‌آید» روی ردیف ریزشیِ لیست بالا: ردیف به لیست پایین برمی‌گردد."""
    if not record.not_coming or record.followup_category == UnregisteredStudent.FollowupCategory.WAITING:
        return
    if record.status == UnregisteredStudent.Status.REGISTERED or not _came_from_dropout(record):
        return
    _move_below(record, timezone.now())
    record.save()


def _raise_from_waiting(record):
    """نتیجه‌ای که روی ردیف لیست پایین ثبت شده: اگر فرد ریزشی است و «نمی‌آید» نیست، بالا می‌رود."""
    if record.followup_category != UnregisteredStudent.FollowupCategory.WAITING or record.not_coming:
        return
    if record.status == UnregisteredStudent.Status.REGISTERED or not (record.contacted or record.no_answer or record.in_class):
        return
    if not (_came_from_dropout(record) or _in_dropout(_identity(record), record.term)):
        return
    before = record.category_before_move
    record.followup_category = before if before in ('unpaid', 'dropout', 'none') else UnregisteredStudent.FollowupCategory.UNPAID
    record.category_before_move = ''
    record.move_direction, record.moved_at = 'up', timezone.now()
    record.assigned_to_id = record.assigned_to_id or dropout_assignee_lookup(record.term)(_identity(record))
    record.save()


def _in_dropout(identity, term):
    from class_management.models import DropoutExtractList
    return any(isinstance(row, dict) and _same(_row_identity(row), identity)
               for saved in DropoutExtractList.objects.filter(term=term).exclude(mode='carryover')
               for row in (saved.rows or []))


def raise_previous():
    """موارد قبلی: هر فرد ریزشیِ «پاسخگو نبود»/«سر کلاس»/«احتمالاً می‌آید» به لیست بالا می‌رود."""
    from class_management.models import DropoutExtractFollowUp
    latest = {}
    for item in DropoutExtractFollowUp.objects.exclude(mode='carryover').select_related(
            'saved_list', 'term', 'updated_by').order_by('updated_at', 'id'):
        saved = item.saved_list
        term = saved.term if saved else item.term
        row = next((r for r in ((saved.rows if saved else None) or [])
                    if isinstance(r, dict) and str(r.get('key')) == item.national_code), None)
        if row is None:
            from accounts.models import User
            person = User.objects.filter(role='student', national_code=item.national_code).first()
            if not person:
                continue
            row = {'first_name': person.first_name, 'last_name': person.last_name,
                   'national_code': person.national_code, 'phone': person.phone}
        identity = _row_identity(row)
        if not _digits(identity[0]) and len(_digits(item.national_code)) == 10:
            identity = (item.national_code, identity[1], identity[2])
        if term:  # آخرین وضعیت هر فرد ملاک است
            latest[term.pk, _digits(identity[0]) or item.national_code] = (identity, term, item, row)
    for identity, term, item, row in latest.values():
        state = _state_of(item)
        if item.not_coming or not (item.contacted or item.no_answer or item.in_class):
            continue
        record = _find_record(identity, term)
        if record and record.followup_category != UnregisteredStudent.FollowupCategory.WAITING:
            continue
        try:
            with transaction.atomic():
                _apply_to_unregistered(identity, term, state, item.updated_by, FROM_DROPOUT, row,
                                       at=item.contacted_at, assignee_id=item.assigned_to_id)
        except Exception:
            logger.exception('raise previous dropout row failed: %s', item.pk)


def sync_from_unregistered(record, user, source=FROM_UNREGISTERED, new_try=False):
    """بعد از تغییر وضعیت در ثبت‌نام‌نشده‌ها (یا لیست پایین)."""
    try:
        with transaction.atomic():
            _apply_to_dropout(_identity(record), record.term, _state_of(record), user, source, new_try=new_try)
            _lower_not_coming(record)
            _raise_from_waiting(record)
    except Exception:
        logger.exception('followup sync from unregistered failed')


def pull_from_dropout(record, user):
    """ردیفی که تازه به لیست بالا آمده، وضعیت قبلیِ ثبت‌شده در لیست ریزشی را می‌گیرد."""
    from class_management.models import DropoutExtractFollowUp
    try:
        identity = _identity(record)
        items = DropoutExtractFollowUp.objects.filter(term=record.term).prefetch_related('saved_list').order_by('-updated_at')
        for item in items:
            if not (item.contacted or item.no_answer or item.not_coming or item.in_class):
                continue
            code = _digits(identity[0])
            matched = bool(code) and item.national_code == code
            if not matched and item.saved_list:
                matched = any(isinstance(r, dict) and str(r.get('key')) == item.national_code and _same(_row_identity(r), identity)
                              for r in (item.saved_list.rows or []))
            if matched:
                with transaction.atomic():
                    _apply_to_unregistered(identity, record.term, _state_of(item),
                                           item.updated_by or user, FROM_DROPOUT, {})
                record.refresh_from_db()
                return True
    except Exception:
        logger.exception('followup pull from dropout failed')
    return False
