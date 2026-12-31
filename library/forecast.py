"""پیش‌بینی خودکار تعداد زبان‌آموز ترم بعد برای هر کتاب، از روی ثبت‌نام‌های ترم ملاک.

 - ترم ملاک: پیش‌فرض ترم جاریِ کتابخانه بر اساس تاریخ شروع ترم؛ با پارامتر ?forecast_term=<id> قابل تغییر است.
  پیش‌ثبت‌نام در این بخش ملاک جابه‌جایی ترم نیست و تا هفت روز پس از شروع ترم بعد، ترم قبلی حفظ می‌شود.
- فقط زبان‌آموزان ثبت‌نام‌شده‌ی قطعی (پرداخت‌تأییدشده و نه «منتظر ثبت‌نام» خاکستری) در کلاس‌های
  زوج، فرد و یک‌روز در هفته شمرده می‌شوند. هر زبان‌آموز برای هر کتاب فقط یک‌بار.
- سطح‌های هر کتاب: اگر در فیلد forecast_levels کتاب چیزی نوشته شده همان؛ وگرنه جدول پیش‌فرض
  زیر که از روی عنوان کتاب تشخیص داده می‌شود.
"""
import re
from datetime import timedelta

from django.utils import timezone

ONE_AND_TWO_DAY_TYPES = (
    'even', 'odd',
    'thursday_morning', 'thursday_evening',
    'friday', 'friday_morning', 'friday_evening',
)

SUPERMIND_LEVELS = {1: 'e5', 2: 's5', 3: 'g5', 4: 'u5', 5: 'm5', 6: 'h5'}
EVOLVE_LEVELS = {1: '101', 2: '106', 3: '206', 4: '306', 5: '406', 6: '506'}
PROJECT_LEVELS = {1: 'teen1', 2: 'teen3', 3: 'teen6', 4: 'teen9', 5: 'teen12'}

# داستان‌ها: (الگوی عنوان، سطح). ترتیب مهم است — الگوهای اختصاصی‌تر اول.
STORY_RULES = [
    (r'little\s*tr\w*\s*(in)?\s*cali', 'teen1'),
    (r'little\s*tr\w*\s*(in)?\s*(dub|dob)', 'teen5'),
    (r'little\s*tr\w*\s*(in)?\s*(ams|qme|mst)', 'teen9'),
    (r'little\s*tr\w*\s*(in)?\s*(york|yor)', 'teen14'),
    (r'cali', 'teen1'),
    (r'^gone', 'teen1'),
    (r'quick\s*change', 'teen2'),
    (r'summer\s*sound', 'teen3'),
    (r'(vinn|vienn|vini)', 'teen4'),
    (r'(dublin|doblin)', 'teen5'),
    (r'(others?\s*see\s*us|other\s*see\s*us)', 'teen6'),
    (r'ask\s*alice', 'teen7'),
    (r'(kil+er|kilker)\s*bees', 'teen8'),
    (r'(amsterdam|qmester|msterdam)', 'teen9'),
    (r'part\w*\s*(and|abd|&)\s*pran', 'teen10'),
    (r'london', 'teen11'),
    (r'running\s*wild', 'teen12'),
    (r'(tales?|talse)\s*of\s*terror', 'teen13'),
    (r'(york|yorkshire)', 'teen14'),
]


def purchase_students(count, percent):
    """تعداد افراد ملاک خرید: ceil(count × درصد / ۱۰۰)؛ درصد نامعتبر = ۱۰۰."""
    try:
        percent = int(percent)
    except (TypeError, ValueError):
        percent = 100
    if not 1 <= percent <= 100:
        percent = 100
    return -(-int(count or 0) * percent // 100)


def normalize_level(value):
    return re.sub(r'[\s\-_]+', '', str(value or '').strip().lower())


def _team_level_from_title(title):
    normalized = str(title or '').strip().lower().translate(
        str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')
    )
    match = re.search(r'(?:team|teen|تیم)\s*[-_#]?\s*(1[0-5]|[1-9])\b', normalized)
    return f'teen{match.group(1)}' if match else None


def default_levels_for_title(title):
    t = str(title or '').strip().lower()
    if not t:
        return []
    t = t.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789'))
    compact = re.sub(r'\s+', ' ', t)
    team_level = _team_level_from_title(compact)
    if team_level:
        return [team_level]
    num = re.search(r'(\d)', compact)
    n = int(num.group(1)) if num else None
    if re.search(r'ev[oa][lk]ve', compact):
        if 'جلدی' in compact:
            return []
        return [EVOLVE_LEVELS[n]] if n in EVOLVE_LEVELS else []
    if 'oxford' in compact:
        # هر ۱۲ ترم یک کتاب آکسفورد: Elementary ← 101–206، Intermediate ← 301–406، Advanced ← 501–606.
        # نیاز سفارش = افرادِ سطح مرزیِ قبل از شروع هر کتاب (Intermediate ← 206، Advanced ← 406).
        if re.search(r'elem', compact):
            return ['101']
        if re.search(r'inter', compact):
            return ['206']
        if re.search(r'adv', compact):
            return ['406']
        return []
    if re.search(r'little\s*tr', compact) or any(re.search(p, compact) for p, _ in STORY_RULES[4:]):
        for pattern, level in STORY_RULES:
            if re.search(pattern, compact):
                return [level]
    if re.search(r'bogs|bugs|mr\.?\s*b', compact):
        return ['e1']
    if re.search(r'super\s*-?\s*mind', compact):
        if 'starter' in compact:
            return ['e1']
        return [SUPERMIND_LEVELS[n]] if n in SUPERMIND_LEVELS else []
    if re.search(r'project', compact):
        return [PROJECT_LEVELS[n]] if n in PROJECT_LEVELS else []
    return []


def parse_levels(text):
    return [normalize_level(x) for x in re.split(r'[,،;\n]+', str(text or '')) if normalize_level(x)]


def own_levels_for_book(book):
    """سطحی که خودِ کتاب در آن خوانده می‌شود (برای داستان‌ها)."""
    stored = parse_levels(getattr(book, 'forecast_levels', ''))
    return stored if stored else [normalize_level(x) for x in default_levels_for_title(book.title)]


def is_story(book):
    if book.category == 'story':
        return True
    title = str(book.title or '').strip().lower()
    return book.category == 'other' and (
        _team_level_from_title(title) is not None
        or any(re.search(pattern, title) for pattern, _ in STORY_RULES)
    )


def previous_level(code):
    """یک سطح پایین‌تر در همان ردهٔ سنی؛ برای اولین سطح همان خودش."""
    from level_tests.models import StandardLevel
    key = normalize_level(code)
    ordered = [(lv.age_group, normalize_level(lv.code)) for lv in StandardLevel.objects.all().order_by('age_group', 'order', 'code')]
    for i, (group, value) in enumerate(ordered):
        if value == key:
            return ordered[i - 1][1] if i and ordered[i - 1][0] == group else key
    return key


def levels_for_book(book):
    """سطح‌هایی که افرادشان برای سفارش این کتاب شمرده می‌شوند: یک سطح پایین‌تر از سطح کتاب.

    کتاب‌های درسی از قبل با سطح مرزیِ پایین‌تر تعریف شده‌اند؛ داستان‌ها اینجا یک سطح پایین می‌روند.
    """
    levels = own_levels_for_book(book)
    return [previous_level(x) for x in levels] if is_story(book) else levels


def ordered_terms():
    from class_management.models import Term
    return sorted(Term.objects.all(), key=lambda t: (t.start_date, t.id))


def library_current_term(terms, today=None):
    """ترم ملاک اختصاصی کتابخانه را بر اساس تاریخ شروع ترم برمی‌گرداند.

    این منطق عمداً از ``class_management.models.get_current_term`` جداست:
    پیش‌ثبت‌نام ترم بعد باعث تغییر ملاک کتابخانه نمی‌شود و از روز شروع ترم
    بعد تا پایان هفت روز اول، شمارش کتاب همچنان برای ترم قبلی انجام می‌شود.
    """
    if not terms:
        return None
    today = today or timezone.localdate()
    started = [term for term in terms if term.start_date and term.start_date <= today]
    if not started:
        return terms[0]
    latest_started = started[-1]
    previous = started[-2] if len(started) > 1 else None
    if previous and latest_started.start_date <= today <= latest_started.start_date + timedelta(days=7):
        return previous
    return latest_started


def resolve_term(term_id=None):
    terms = ordered_terms()
    if not terms:
        return None, terms
    if term_id not in (None, ''):
        try:
            wanted = int(term_id)
            for t in terms:
                if t.id == wanted:
                    return t, terms
        except (TypeError, ValueError):
            pass
    return library_current_term(terms), terms


def current_mode():
    from .models import LibrarySetting
    return LibrarySetting.get().forecast_mode


def current_started_term(terms, today=None):
    """ترم جاریِ واقعی بر اساس تاریخ: آخرین ترمی که تاریخ شروعش رسیده است.
    تا رسیدن تاریخ شروعِ ترم جدید، ترم جاری همان ترم قبلی می‌ماند و ترم آتی (پیش‌ثبت‌نام) ملاک نیست؛
    از روز شروع ترم جدید، همان ترم جدید ملاک می‌شود (بدون مهلت هفت‌روزه‌ی library_current_term)."""
    if not terms:
        return None
    today = today or timezone.localdate()
    started = [term for term in terms if term.start_date and term.start_date <= today]
    return started[-1] if started else terms[0]


def build_context(term_id=None, mode=None, term=None, all_day_types=False):
    """شمارش یکتای زبان‌آموزان هر سطح در ترم ملاک: {سطح_نرمال: {student_id,...}}
    mode='registered': همه‌ی ثبت‌نام‌شده‌ها (روش قبلی)؛ mode='deposit': فقط افراد بیعانه‌داده.
    term: خودِ ترم (اگر داده شود به‌جای term_id استفاده می‌شود).
    all_day_types=True: کلاس‌های همهٔ نوع‌ها (زوج/فرد/یک‌روزه/دوروزه/چرخشی/آنلاین/ترکیبی) شمرده می‌شوند، نه فقط زوج/فرد/یک‌روزه.
    gender_index: {سطح: {'girls': {...}, 'boys': {...}, 'mixed': {...}}} بر اساس جنسیت کلاس."""
    from class_management.models import ClassSlotEnrollment
    from .models import BookDeposit
    terms = ordered_terms()
    if term is None:
        term, terms = resolve_term(term_id)
    mode = mode or current_mode()
    index = {}
    gender_index = {}
    paid_ids = None
    if term and mode == 'deposit':
        paid_ids = set(BookDeposit.objects.filter(term_id=term.id, paid=True).values_list('student_id', flat=True))
    if term:
        queryset = ClassSlotEnrollment.objects.filter(class_slot__term_id=term.id, payment_verified=True)
        if not all_day_types:
            queryset = queryset.filter(class_slot__day_type__in=ONE_AND_TWO_DAY_TYPES)
        rows = queryset.exclude(is_carryover=True, carryover_confirmed=False).values_list('student_id', 'class_slot__assigned_level', 'class_slot__gender')
        for student_id, level, gender in rows:
            if paid_ids is not None and student_id not in paid_ids:
                continue
            key = normalize_level(level)
            if key:
                index.setdefault(key, set()).add(student_id)
                bucket = gender if gender in ('girls', 'boys') else 'mixed'
                gender_index.setdefault(key, {'girls': set(), 'boys': set(), 'mixed': set()})[bucket].add(student_id)
    return {'term': term, 'terms': terms, 'index': index, 'gender_index': gender_index, 'mode': mode}


def preregistration_sales(ctx):
    """فروش هر کتاب از روز شروع پیش‌ثبت‌نامِ «ترم بعدِ ترم ملاک» تا امروز: {book_id: تعداد}.

    کسی که کتاب را از آن روز به بعد می‌خرد، برای ترم بعد می‌خرد؛ پس باید از «تعداد مورد نیاز» همان کتاب کم شود.
    تعداد مورد نیاز فقط از ثبت‌نام‌های ترم ملاک (جاری) شمرده می‌شود و پیش‌ثبت‌نام ترم بعد به آن اضافه نمی‌شود.
    اگر ترم بعد یا تاریخ پیش‌ثبت‌نامش تعریف نشده باشد، چیزی کم نمی‌شود."""
    cached = ctx.get('_prereg_sales')
    if cached is not None:
        return cached
    from django.db.models import Sum
    from .models import BookSale
    result = {}
    term = ctx.get('term')
    if term and term.start_date:
        later = [t for t in (ctx.get('terms') or []) if t.start_date and (t.start_date, t.id) > (term.start_date, term.id)]
        nxt = later[0] if later else None
        start = getattr(nxt, 'pre_registration_start', None) if nxt else None
        if start:
            rows = (BookSale.objects.filter(sold_at__date__gte=start)
                    .values('book_id').annotate(total=Sum('quantity')))
            result = {row['book_id']: int(row['total'] or 0) for row in rows}
    ctx['_prereg_sales'] = result
    return result


def books_by_level():
    """{سطح: [عنوان کتاب‌های همان سطح]} — با همان قاعدهٔ «سطح‌های پوشش‌داده‌شده» در جدول سفارش کتاب."""
    from level_tests.models import StandardLevel
    from .models import Book
    position = {normalize_level(lv.code): i for i, lv in enumerate(StandardLevel.objects.all().order_by('age_group', 'order', 'code'))}

    def group_of(key):
        return level_group(key) or ('single', key)

    members = {}
    for key in position:
        members.setdefault(group_of(key), []).append(key)
    order = sorted(members, key=lambda g: position[members[g][0]])

    def next_group(group):
        at = order.index(group)
        return order[at + 1] if at + 1 < len(order) and order[at + 1][0] == group[0] else None

    result = {}
    for book in Book.objects.all():
        keys = [k for k in levels_for_book(book) if k in position]
        covered = set()
        for key in keys:
            if is_story(book):
                covered.add(key)
                continue
            start = group_of(key)
            if key == members[start][-1] and next_group(start):
                start = next_group(start)
            groups = [start]
            if 'oxford' in str(book.title).lower() and next_group(start):
                groups.append(next_group(start))
            for group in groups:
                covered.update(members[group])
        for key in covered:
            result.setdefault(key, []).append(book.title)
    return result


def forecast_for_book(book, ctx):
    """(تعداد خودکار یا None، فهرست سطح‌های مؤثر)"""
    levels = levels_for_book(book)
    if not levels or not ctx.get('term'):
        return None, levels
    students = set()
    for level in levels:
        students |= ctx['index'].get(level, set())
    return len(students), levels


def available_levels(term, ctx=None):
    """سطح‌های قابل انتخاب برای ملاک سفارش — از «سطوح استاندارد» سامانه؛ با تعداد ثبت‌نام‌شده‌ی ترم ملاک."""
    from level_tests.models import StandardLevel
    counts = {}
    if term:
        # اگر ملاک فعلی همان «ثبت‌نام‌شده‌ها» و همان ترم است، از شمارش آماده استفاده می‌شود (بدون خواندن دوباره ثبت‌نام‌ها)
        if not (ctx and ctx.get('mode') == 'registered' and ctx.get('term') and ctx['term'].id == term.id):
            ctx = build_context(term.id, mode='registered')
        counts = {k: len(v) for k, v in ctx['index'].items()}
    group_labels = dict(StandardLevel.AgeGroup.choices)
    out = []
    for lv in StandardLevel.objects.all().order_by('age_group', 'order', 'code'):
        key = normalize_level(lv.code)
        out.append({'key': key, 'label': lv.code, 'group': lv.age_group, 'group_label': group_labels.get(lv.age_group, lv.age_group), 'count': counts.get(key, 0)})
    return out


def level_group(code):
    """گروه کتابیِ یک سطح: همهٔ سطح‌های یک گروه یک کتاب مشترک دارند.
      بزرگسال: 101..106 ← Evolve 1، 201..206 ← Evolve 2، … 601..606 ← Evolve 6 (گروه = رقم صدگان)
      نوجوان:  Teen1..3، Teen4..6، … (هر سه سطح یک کتاب)
      کودک:    E1..E5، S1..S5، … (هر پنج سطحِ یک حرف یک کتاب)
    برای کدی که در این الگوها نباشد None برمی‌گردد (فقط خودش یک گروه است)."""
    key = normalize_level(code)
    match = re.fullmatch(r'([1-9])0\d', key)
    if match:
        return ('adult', match.group(1))
    match = re.fullmatch(r'teen(\d+)', key)
    if match:
        return ('teen', str((int(match.group(1)) - 1) // 3))
    match = re.fullmatch(r'([a-z])([1-9])', key)
    if match:
        return ('kids', match.group(1))
    return None
