"""گزارش جذب هر کارمند در هر ترم.

کل فهرست = همهٔ افرادی که به کارمند ارجاع شده‌اند؛ با ثبت‌نام/تسویه کم نمی‌شود.
گفتگوی موفق = افرادی از همان فهرست که خودِ کارمند با آن‌ها تماسِ پاسخ‌داده‌شده و دارای زمان دارد
(پاسخگو نبودن تا وقتی تماس بعدی پاسخ داده نشود حساب نیست؛ «کلاً نمی‌آید» حساب نیست). با ثبت‌نام کم نمی‌شود.
جذب = از میان همان گفتگوهای موفق، کسانی که بعد از گفتگو از هر راهی ثبت‌نام/تسویه کرده‌اند.
درصد جذب = جذب ÷ گفتگوی موفق؛ درصد کلی = میانگین دسته‌های دارای فهرست.
ریزشی‌ها و ثبت‌نام‌نشده‌ها (جدول بالا) یک فهرست‌اند: عدد هر دو ردیف یکی است، در جمع کل یک‌بار حساب می‌شوند
و امتیاز هر نفر یک‌بار داده می‌شود (در ردیف ریزشی اگر در فهرست ریزشی باشد).
زمان ثبت‌نامِ دانش‌آموز انتقالی، زمان قطعی شدن آن است.
یک ثبت‌نام اگر در چند دسته باشد، فقط یک‌بار (در دسته‌ای که امتیاز بیشتری دارد) امتیاز می‌گیرد.
"""
import datetime

from django.db.models import Q
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import User
from class_management.models import (ClassSlotEnrollment, DropoutExtractFollowUp, DropoutExtractList, Term,
                                     get_current_term)
from leads.models import (Debtor, DropoutFollowup, NewLead, UnregisteredStudent, _jalali,
                          normalize_national_code, normalize_phone)

from .models import FollowupQuotaItem, RecruitmentManual, RecruitmentPoints

# نام عنوان در سابقهٔ ارجاع‌ها برای هر دسته
QUOTA_KINDS = {'dropout': 'consecutive-dropouts', 'unregistered': 'unregistered', 'debtor': 'debtors',
               'waiting': 'waiting-list', 'level_test': 'level-test-unregistered'}

CATEGORIES = [('dropout', 'ریزشی‌ها'), ('unregistered', 'ثبت‌نام‌نشده‌ها'), ('debtor', 'تسویهٔ بدهکاران'),
              ('waiting', 'لیست انتظار'), ('level_test', 'تعیین سطح بدون ثبت‌نام')]
STAFF_ROLES = ['employee', 'office']
LEGACY = 'ثبت نشده (سابقهٔ قبلی)'
PAIR = ('dropout', 'unregistered')
NO_ANSWER_WORDS = ('جواب نداد', 'پاسخگو نبود', 'جوابگو نبود')


def _name(obj):
    return f'{obj.first_name or ""} {obj.last_name or ""}'.strip()


def _legacy_call(p):
    """تماس‌های قدیمی که فقط با تیک «تماس گرفته شد» ثبت شده‌اند (زمان تقریبی)."""
    answered = (p.contacted or p.respondent) and not getattr(p, 'no_answer', False) and not getattr(p, 'in_class', False)
    if not (answered and p.assigned_to_id):
        return []
    return [(getattr(p, 'last_change_at', None) or p.updated_at, p.assigned_to_id, True)]


def _norm_name(*parts):
    text = ' '.join(str(x or '') for x in parts).replace('ي', 'ی').replace('ك', 'ک').replace('\u200c', ' ')
    return ''.join(text.split()).casefold()


def _code(value):
    """کد ملی ده‌رقمی؛ کلیدهای داخلی «S…» و مقدارهای ناقص کد ملی نیستند."""
    raw = str(value or '').strip()
    if raw[:1] in ('S', 's'):
        return ''
    digits = normalize_national_code(raw)
    return digits if len(digits) == 10 else ''


def _phone_name(phone, name):
    phone, name = normalize_phone(phone), _norm_name(name)
    return f'{phone}|{name}' if phone and name else ''


def _record(category, pk, name, phone, code, calls, done, owner, no_answer=False, not_coming=False):
    return {'category': category, 'pk': str(pk), 'name': name, 'phone': phone or '', 'code': _code(code),
            'calls': [c for c in calls if c[0] and c[1]], 'done': done, 'owner': owner,
            'no_answer': no_answer, 'not_coming': not_coming}


def _next_start(term):
    later = Term.objects.filter(start_date__gt=term.start_date).order_by('start_date').first()
    return later.start_date if later else None


def _in_window(value, start, end):
    if not value:
        return False
    day = timezone.localtime(value).date()
    return day >= start and (end is None or day < end)


def _payments(term, history):
    """ثبت‌نام‌نشده‌ها و بدهکاران."""
    end = _next_start(term)
    sources = [(UnregisteredStudent, 'unregistered', 'registered_at', 'registered', Q(term=term), False),
               (Debtor, 'debtor', 'settled_at', 'settled', Q(term=term), False),
               # کارت بدهکاران بدهی‌های ترم‌های قبل را هم دارد
               (Debtor, 'debtor', 'settled_at', 'settled',
                Q(term__start_date__lt=term.start_date) | Q(term__isnull=True), True)]
    for model, category, stamp, done_status, query, carried in sources:
        for p in model.objects.filter(query).prefetch_related('followups'):
            done = getattr(p, stamp) or (p.updated_at if p.status == done_status else None)
            if carried and done and not _in_window(done, term.start_date, end):
                continue  # پیش از این ترم تسویه شده
            if category == 'debtor' and p.awaiting_registration and not done:
                continue  # منتظر ثبت‌نام؛ در کارت بدهکاران نیست
            owner = p.assigned_to_id or history.get((QUOTA_KINDS[category], str(p.pk)))
            if carried and not owner:
                continue
            followups = list(p.followups.all())
            calls = [(f.followed_up_at, f.followed_up_by_id or owner, False) for f in followups
                     if not any(w in (f.note or '') for w in NO_ANSWER_WORDS)]
            if not followups:
                calls = _legacy_call(p)
            # ردیفِ بدون تماسی که به جدول پایینِ «منتظر ثبت‌نام» رفته، در فهرست کارمند نیست
            if (category == 'unregistered' and p.followup_category == 'waiting'
                    and not (followups or calls or p.not_coming or p.in_class)):
                continue
            yield _record(category, p.pk, _name(p), p.phone, getattr(p, 'national_code', ''), calls, done, owner,
                          getattr(p, 'no_answer', False) or (bool(followups) and not calls), p.not_coming)


def _leads(term, history):
    """لیست انتظار و تعیین‌سطحِ بدون ثبت‌نام."""
    end = _next_start(term)
    in_term = Q(term=term)
    if term.start_date and term.end_date:
        in_term |= Q(term__isnull=True, created_at__date__range=(term.start_date, term.end_date))
    current = list(NewLead.objects.filter(in_term).prefetch_related('followups'))
    seen = {p.pk for p in current}
    # کارت لیست انتظار افرادِ ارجاعیِ ترم‌های قبل را هم دارد
    older = Q(term__start_date__lt=term.start_date) | Q(term__isnull=True, created_at__date__lt=term.start_date)
    carried = [p for p in NewLead.objects.filter(older, lt_listed_at__isnull=True).prefetch_related('followups')
               if p.pk not in seen and (p.status == NewLead.Status.PENDING
                                        or (p.status == NewLead.Status.REGISTERED
                                            and _in_window(p.registered_at, term.start_date, end)))]
    for p, old in [(p, False) for p in current] + [(p, True) for p in carried]:
        category = 'level_test' if p.lt_listed_at else 'waiting'
        owner = p.assigned_to_id or history.get((QUOTA_KINDS[category], str(p.pk)))
        if old and not owner:
            continue
        followups = list(p.followups.all())
        calls = [(f.followed_up_at, f.followed_up_by_id or owner, False) for f in followups if f.answered]
        # «پاسخگو نبود»ِ تلاشِ بعدی، گفتگوی موفقِ قبلی را پاک نمی‌کند
        calls += [(at, by or owner, False) for at, by in ((p.followup1_at, p.followup1_by_id), (p.followup2_at, p.followup2_by_id))
                  if at and (not p.no_response or any(not f.answered and f.followed_up_at > at for f in followups))]
        done = (p.registered_at or p.updated_at) if p.status == NewLead.Status.REGISTERED else None
        yield _record(category, p.pk, _name(p), p.phone, p.national_code, calls, done, owner,
                      p.no_response or (bool(followups) and not calls),
                      p.status == NewLead.Status.CANCELLED or bool(p.cancelled_at))


def _dropout_rows(term, history):
    """(ردیف، صاحب، لیست). فقط فهرست اصلی هر کارمند در «کل» او می‌آید؛ نتیجهٔ تماسِ ردیف‌های تکراری
    در فهرست‌های دیگر به همان فرد اضافه می‌شود. انتخاب فهرست اصلی با ثبت‌نام افراد تغییر نمی‌کند."""
    rows = list(DropoutExtractFollowUp.objects.filter(term=term))
    lists = {s.pk: s for s in DropoutExtractList.objects.filter(pk__in={d.saved_list_id for d in rows if d.saved_list_id})}
    owners, owned = {}, {}
    for d in rows:
        owner = d.assigned_to_id or history.get(('consecutive-dropouts', str(d.pk)))
        owners[d.pk] = owner
        if owner:
            owned.setdefault(owner, {}).setdefault(d.saved_list_id or f'u:{d.mode}', []).append(d)
    main = set()
    for groups in owned.values():
        saved = [g for g in groups if g in lists]
        if saved:
            best = min(saved, key=lambda g: (lists[g].mode == 'carryover', -len(groups[g]), -g))
        else:
            best = max(groups, key=lambda g: len(groups[g]))
        main.update(d.pk for d in groups[best])
    for d in rows:
        yield d, owners[d.pk] if d.pk in main else None, lists.get(d.saved_list_id)


def _dropouts(term, history):
    rows = list(_dropout_rows(term, history))
    people = []
    indexes = {}
    for d, owner, saved in rows:
        if saved and saved.pk not in indexes:
            indexes[saved.pk] = {str(r.get('key')): r for r in (saved.rows or []) if isinstance(r, dict)}
        row = indexes[saved.pk].get(str(d.national_code), {}) if saved else {}
        key = str(d.national_code or '')
        student = row.get('student_id') or (int(key[1:]) if key[:1] == 'S' and key[1:].isdigit() else None)
        code = _code(row.get('national_code')) or _code(key)
        people.append((d, owner, row, student, code))
    codes = {c for *_, c in people if c}
    ids = {s for _d, _o, _r, s, _c in people if s}
    users = list(User.objects.filter(Q(national_code__in=codes) | Q(pk__in=ids)))
    by_code = {u.national_code: u for u in users if u.national_code}
    by_id = {u.pk: u for u in users}

    # ثبت‌نام قطعی از هر راهی (اکسل، دستی، اپ، ...): با شناسه، کد ملی یا «موبایل + نام کامل»
    first_by_id, first_by_code, first_by_contact = {}, {}, {}
    enrollments = (ClassSlotEnrollment.objects.filter(class_slot__term__start_date__gte=term.start_date, payment_verified=True)
                   .exclude(is_carryover=True, carryover_confirmed=False).select_related('student').order_by('created_at'))
    stamped = sorted(((e.carryover_confirmed_at or e.created_at) if e.is_carryover else e.created_at, e.pk, e.student)
                     for e in enrollments)
    for when, _pk, s in stamped:
        first_by_id.setdefault(s.pk, when)
        if _code(s.national_code):
            first_by_code.setdefault(_code(s.national_code), when)
        contact = _phone_name(s.phone, _name(s))
        if contact:
            first_by_contact.setdefault(contact, (when, _code(s.national_code)))

    for d, owner, row, student, code in people:
        u = by_id.get(student) or by_code.get(code)
        name = (_name(u) if u else '') or f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip() or d.national_code
        phone = getattr(u, 'phone', '') or row.get('phone') or ''
        code = code or _code(getattr(u, 'national_code', ''))
        stamps = [first_by_id.get(student), first_by_code.get(code)]
        contact = first_by_contact.get(_phone_name(phone, name))
        if contact and not (code and contact[1] and contact[1] != code):
            stamps.append(contact[0])
        done = min((x for x in stamps if x), default=None)
        caller = owner or d.assigned_to_id
        calls = [(d.contacted_at or d.updated_at, d.updated_by_id or caller, not d.contacted_at)] if d.contacted and not d.no_answer else []
        if d.answered_at:
            calls.append((d.answered_at, d.answered_by_id or caller, False))
        yield _record('dropout', d.pk, name, phone, code, calls, done, owner, d.no_answer, d.not_coming)

    # پیگیری‌های صفحهٔ دانش‌آموزان ریزشی
    old = {}
    for f in DropoutFollowup.objects.filter(to_term=term).select_related('student'):
        if not any(w in (f.note or '') for w in NO_ANSWER_WORDS):
            old.setdefault(f.student, []).append((f.followed_up_at, f.followed_up_by_id, False))
    for student, calls in old.items():
        contact = first_by_contact.get(_phone_name(getattr(student, 'phone', ''), _name(student)))
        done = first_by_id.get(student.pk) or first_by_code.get(_code(student.national_code)) or (contact[0] if contact else None)
        yield _record('dropout', f's{student.pk}', _name(student), getattr(student, 'phone', ''),
                      student.national_code, calls, done, None)


def _people(term, history):
    """هر فرد در هر دسته یک‌بار؛ ردیف‌های تکراری (چند سطح، چند فهرست) با هم ادغام می‌شوند."""
    records = list(_dropouts(term, history)) + list(_payments(term, history)) + list(_leads(term, history))
    known = {}  # موبایل+نام ← کد ملی، برای ردیف‌هایی که کد ملی ندارند
    for r in records:
        contact = _phone_name(r['phone'], r['name'])
        if contact and r['code']:
            known.setdefault(contact, set()).add(r['code'])
    merged = {}
    for r in records:
        contact = _phone_name(r['phone'], r['name'])
        codes = known.get(contact, ())
        # هم‌خانواده‌ها موبایل مشترک دارند؛ موبایل بدون نام هیچ‌وقت ملاک یکی بودن نیست
        person = r['code'] or (next(iter(codes)) if len(codes) == 1 else contact) or f"#{r['category']}:{r['pk']}"
        group = 'pair' if r['category'] in PAIR else r['category']
        item = merged.get((group, person))
        if item is None:
            item = merged[group, person] = {**r, 'person': person, 'pks': [], 'owners': [], 'calls': []}
        if r['category'] == 'dropout':
            item['category'] = 'dropout'
        item['pks'].append((r['category'], r['pk']))
        item['calls'] += r['calls']
        # «پاسخگو نبود» یا «کلاً نمی‌آید»ِ یک ردیف نباید گفتگوی موفقِ ثبت‌شدهٔ ردیف دیگر را پاک کند؛
        # تماسِ دومِ پاسخ‌داده‌شده همان گفتگوی موفق است. فقط وقتی هیچ گفتگوی موفقی نیست،
        # وضعیت «کلاً نمی‌آید» ملاک کنارگذاشتن از گفتگوست (در build بررسی می‌شود).
        # هر تماسِ موفقِ ثبت‌شده (از هر ردیف) گفتگوی موفق است؛ no_answer/not_coming فقط وضعیت فعلی‌اند
        # و وقتی هیچ تماس موفقی نیست ملاک‌اند. پس اگر تا اینجا یا در این ردیف تماس موفقی هست،
        # پرچم‌ها False می‌مانند و در پایانِ ادغام بر اساس «وجود تماس موفق» دوباره محاسبه می‌شوند.
        item['no_answer'] = item.get('no_answer', False) or r['no_answer']
        item['not_coming'] = item.get('not_coming', False) or r['not_coming']
        if r['owner'] and r['owner'] not in item['owners']:
            item['owners'].append(r['owner'])
        if r['done'] and (not item['done'] or r['done'] < item['done']):
            item['done'] = r['done']
        item['code'] = item['code'] or r['code']
        item['phone'] = item['phone'] or r['phone']
    for item in merged.values():
        # گفتگوی موفقِ ثبت‌شده هرگز با وضعیت بعدی (پاسخگو نبود/کلاً نمی‌آید) پاک نمی‌شود
        if item['calls']:
            item['no_answer'] = False
            item['not_coming'] = False
    return list(merged.values())


# امتیاز نسبی بر اساس سختی جذب
DEFAULT_POINTS = {'dropout': 5, 'debtor': 4, 'level_test': 3, 'unregistered': 2, 'waiting': 1}


def points_for(term):
    """امتیاز هر دسته در این ترم؛ ترم بدون تنظیم، آخرین تنظیم ترم‌های قبل یا پیش‌فرض."""
    row = RecruitmentPoints.objects.filter(term__start_date__lte=term.start_date).order_by('-term__start_date').first()
    return {key: float((row.points if row else {}).get(key, DEFAULT_POINTS[key])) for key, _ in CATEGORIES}


# جذب‌های تا این تاریخ «سابقهٔ قبلی» هستند و بدون تماس ثبت‌شده هم برای کارمند ارجاع‌شده حساب می‌شوند
LEGACY_UNTIL = datetime.date(2026, 12, 26)


def _live_answered(term):
    """کلید ردیف‌های پاسخگو را از همان منبع شمارنده‌های بالای پیگیری بساز.

    سابقهٔ تماس برای تشخیص زمان تماس و ثبت‌نام لازم است، اما عدد «گفتگوی موفق»
    باید دقیقاً با وضعیت زندهٔ دکمهٔ سبز صفحهٔ پیگیری یکی باشد.
    """
    from leads.followup_outcomes import ANSWERED, BUILDERS

    answered = set()
    for category, kind in QUOTA_KINDS.items():
        builder = BUILDERS.get(kind)
        if not builder:
            continue
        for row in builder(kind, term):
            if row.get('state') != ANSWERED:
                continue
            for owner_id in row.get('owner_ids') or ():
                answered.add((category, str(row.get('id')), int(owner_id)))
    return answered


def build(terms, only_user=None):
    staff = {pk: {} for pk in User.objects.filter(role__in=STAFF_ROLES, is_active=True).values_list('pk', flat=True)}
    callers = set(User.objects.filter(role__in=STAFF_ROLES).values_list('pk', flat=True))

    def cell(user_id, category):
        return staff.setdefault(user_id, {}).setdefault(category, {'reached': set(), 'owned': set(), 'rows': [], 'self': set()})

    credited, unassigned, listed = {}, [], set()
    for term in terms:
        if not term.start_date:
            continue
        points = points_for(term)
        labels = dict(CATEGORIES)
        live_answered = _live_answered(term)
        manual = {(m.category, m.person): m.employee_id for m in RecruitmentManual.objects.filter(term=term)}
        # سابقهٔ ارجاع: حتی اگر ارجاع بعداً برداشته شده باشد
        history = {}
        for kind, item, owner in FollowupQuotaItem.objects.filter(term=term).order_by('assigned_on', 'pk').values_list('kind', 'item_id', 'user_id'):
            history[kind, str(item)] = owner
        # کل فهرست ثابت: هر موردی که یک‌بار به کارمند ارجاع شده (حتی اگر بعداً ارجاع برداشته شود
        # یا ردیف از فهرست جاری حذف شود) همیشه در «کل» او می‌ماند. کلید همان کلیدِ build است.
        inv_quota = {v: k for k, v in QUOTA_KINDS.items()}
        for (kind, item), owner in history.items():
            if owner not in callers:
                continue
            category = inv_quota.get(kind)
            if not category:
                continue
            # person در _people بر اساس کد ملی/تماس+نام ساخته می‌شود؛ از روی رکوردِ زنده همان کلید را می‌سازیم
            cell(owner, category)['owned'].add(('__hist__', category, term.pk, item))
        # دسته‌های پرامتیازتر اول، تا ثبت‌نامِ مشترک در آن‌ها امتیاز بگیرد
        order = sorted(points, key=lambda k: -points[k])
        for r in sorted(_people(term, history), key=lambda r: order.index(r['category'])):
            category, person, done = r['category'], r['person'], r['done']
            # بدهی و لیست انتظار از ترمی به ترم بعد همان مورد می‌مانند
            key = (category, person) if category in ('debtor', 'waiting') else (category, term.pk, person)
            owners = [o for o in r['owners'] if o in callers]
            for user_id in owners:
                cell(user_id, category)['owned'].add(key)
            # فقط تماسِ خودِ صاحب فهرست؛ ثبتِ حساب مدیر (غیرکارمند) به نام صاحب فهرست است
            calls = []
            for at, user_id, approx in r['calls']:
                if user_id in callers:
                    if user_id in owners:
                        calls.append((at, user_id, approx))
                elif owners:
                    calls.append((at, owners[0], approx))
            calls.sort(key=lambda c: c[0])
            chosen = next((manual[pk] for pk in r['pks'] if pk in manual), None)
            # عدد گفتگوی موفق از شمارندهٔ زندهٔ بالای صفحه می‌آید؛ calls فقط برای
            # تعیین زمان تماس و بررسی اینکه ثبت‌نام بعد از گفتگو بوده نگه داشته می‌شود.
            for user_id in owners:
                if any((row_category, str(row_pk), user_id) in live_answered
                       for row_category, row_pk in r['pks']):
                    cell(user_id, category)['reached'].add(key)
            if not done:
                continue
            before = [c for c in calls if c[2] or c[0] <= done]
            if chosen:  # تأیید صریح مدیر برای سابقهٔ بدون کارمند
                user_id, called = chosen, 'تأیید دستی مدیر'
                cell(user_id, category)['reached'].add(key)
            elif before and (not r['not_coming'] or calls):
                called_at, user_id, approx = before[-1]
                called = _jalali(called_at) + (' (تقریبی)' if approx else '')
            else:  # بدون گفتگوی موفق؛ خودِ فرد ثبت‌نام کرده و جذب کارمند نیست
                for user_id in owners:
                    cell(user_id, category)['self'].add(key)
                if (not r['owners'] and not r['calls'] and not r['no_answer'] and not r['not_coming']
                        and done.date() <= LEGACY_UNTIL and (category, person) not in listed):
                    listed.add((category, person))
                    unassigned.append({'term_id': term.pk, 'category': category, 'person': next(pk for c, pk in r['pks'] if c == category), 'name': r['name'],
                                       'phone': r['phone'], 'recruited_at': _jalali(done)})
                continue
            point, duplicate = points[category], False
            kind = 'debt' if category == 'debtor' else 'registration'
            previous = credited.get((kind, person))
            if previous:
                prev_user, prev_term, prev_day, prev_category = previous
                if prev_term == term.pk:
                    if prev_user != user_id:
                        continue  # همین ثبت‌نام قبلاً برای همکار دیگری حساب شده است
                    point, duplicate = 0, True
                    called += f' — امتیاز در «{labels[prev_category]}» حساب شده'
                elif prev_day == done.date() or category in ('debtor', 'waiting'):
                    continue
            if not duplicate:
                credited[kind, person] = (user_id, term.pk, done.date(), category)
            c = cell(user_id, category)
            c['owned'].add(key)
            c['rows'].append({'name': r['name'], 'phone': r['phone'], 'national_code': r['code'], 'called_at': called,
                              'recruited_at': _jalali(done), 'point': point, 'duplicate': duplicate})
    if only_user:
        staff, unassigned = {k: v for k, v in staff.items() if k == only_user}, []
    names = {u.pk: u.get_full_name() or u.username
             for u in User.objects.filter(pk__in=list(staff)).exclude(role__in=['admin', 'teacher', 'student'])}
    current_points = points_for(terms[0]) if terms else DEFAULT_POINTS
    result = []
    for user_id, data in staff.items():
        if user_id not in names:
            continue
        categories, active = [], []
        empty = {'reached': set(), 'owned': set(), 'rows': [], 'self': set()}
        for key, label in CATEGORIES:
            own = data.get(key) or empty
            # ریزشی و ثبت‌نام‌نشده (لیست بالا) یک فهرست‌اند: هر دو ردیف دقیقاً یک عدد را نشان می‌دهند
            # و در جمع/امتیاز فقط یک‌بار حساب می‌شوند. پس ردیف‌های جذب از هر دو بخش با هم dedupe می‌شوند
            # و امتیاز فقط از بخش ریزشی (یا همان بخش اصلی) می‌آید تا دوباره‌شماری نشود.
            if key in PAIR:
                parts = [data.get(k) or empty for k in PAIR]
                seen_rows, rows = set(), []
                for part in parts:
                    for row in part['rows']:
                        sig = (row['name'], row['phone'], row['national_code'], row['called_at'], row['recruited_at'])
                        if sig not in seen_rows:
                            seen_rows.add(sig)
                            rows.append(row)
            else:
                parts = [own]
                rows = list(own['rows'])
            total = len(set().union(*(p['owned'] for p in parts)))
            reached = len(set().union(*(p['reached'] for p in parts)))
            # جذب هرگز از گفتگوی موفق بیشتر نمی‌شود. ردیف‌های تکراری (امتیاز صفر، حساب‌شده در دستهٔ دیگر)
            # در «جذب» و امتیاز نمی‌آیند ولی برای نمایش جزئیات می‌مانند. مازادِ احتمالیِ جذبِ یکتا
            # بر گفتگوی موفق (دادهٔ ناقص) برای نمایش کنار گذاشته می‌شود تا count ≤ reached همیشه برقرار باشد.
            unique_rows = [row for row in rows if not row['duplicate']][:reached]
            allowed = {id(row) for row in unique_rows}
            rows = [row for row in rows if row['duplicate'] or id(row) in allowed]
            item = {'key': key, 'label': label, 'total': total, 'reached': reached, 'count': len(unique_rows), 'rows': rows,
                    'self': len(set().union(*(p['self'] for p in parts))),
                    'percent': round(100 * len(unique_rows) / reached, 1) if reached else 0,
                    'point': current_points[key],
                    'score': round(sum(row['point'] for row in unique_rows), 2)}
            categories.append(item)
        once = [c for c in categories if c['key'] != 'unregistered']  # دو ردیفِ یکسان، در جمع یک‌بار
        active = [c['percent'] for c in once if c['total']]
        result.append({'id': user_id, 'name': names[user_id], 'categories': categories,
                       'total': sum(c['total'] for c in once), 'reached': sum(c['reached'] for c in once),
                       'count': sum(1 for c in once for row in c['rows'] if not row['duplicate']),
                       'score': round(sum(c['score'] for c in once), 2),  # PAIR فقط یک‌بار در امتیاز کل
                       'percent': round(sum(active) / len(active), 1) if active else 0})
    return sorted(result, key=lambda e: -e['score']), unassigned


class RecruitmentReportView(APIView):
    """GET ?term_id= گزارش و فهرست ترم‌ها. POST امتیازها (فقط مدیر)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .views import _can_manage_performance
        terms = list(Term.objects.order_by('-start_date'))
        raw = request.query_params.get('term_id')
        every = raw == 'all'
        term = get_current_term() if every or not raw else next((t for t in terms if str(t.pk) == raw), None)
        if not term:
            return Response({'terms': [], 'employees': []})
        only = None if _can_manage_performance(request.user) else request.user.pk
        from leads.views import _refresh_registrations
        _refresh_registrations(term.pk)  # ثبت‌نام‌های تازه پیش از شمارش اعمال شوند
        employees, unassigned = build(terms if every else [term], only)
        return Response({'terms': [{'id': t.pk, 'label': str(t)} for t in terms], 'term_id': 'all' if every else term.pk, 'unassigned': unassigned,
                         'categories': [{'key': k, 'label': l} for k, l in CATEGORIES],
                         'points': points_for(term), 'employees': employees})

    def post(self, request):
        if request.user.role != 'admin':
            return Response({'error': 'فقط مدیر'}, status=403)
        if request.data.get('action') == 'assign':
            d = request.data
            user = User.objects.filter(pk=d.get('employee') or 0, role__in=['employee', 'office']).first()
            term = Term.objects.filter(pk=d.get('term_id') or 0).first()
            if not (user and term and d.get('category') in dict(CATEGORIES) and d.get('person')):
                return Response({'error': 'ورودی نامعتبر'}, status=400)
            RecruitmentManual.objects.update_or_create(term=term, category=d['category'], person=str(d['person'])[:20],
                                                       defaults={'employee': user})
            return Response({'ok': True})
        try:
            term = Term.objects.get(pk=int(request.data['term_id']))
            points = {k: max(0.0, float(request.data['points'][k])) for k, _ in CATEGORIES}
        except (KeyError, TypeError, ValueError, Term.DoesNotExist):
            return Response({'error': 'ورودی نامعتبر'}, status=400)
        RecruitmentPoints.objects.update_or_create(term=term, defaults={'points': points})
        return Response({'ok': True})
