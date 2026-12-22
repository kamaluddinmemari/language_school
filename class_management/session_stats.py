"""
منطق خالص «آمار دقیق ثبت‌نام بر اساس جلسات» (بدون وابستگی به جنگو؛ قابل تست مستقل).

قواعد:
  * گروه‌ها: روز زوج (شنبه/دوشنبه/چهارشنبه)، روز فرد (یکشنبه/سه‌شنبه/پنجشنبه)، پنجشنبه و جمعهٔ یک‌روزدرهفته.
  * کلاس‌های یک‌روزدرهفته در هر روز سه جلسه دارند؛ پس ۵ روز = ۱۵ جلسه و «گام» k = جلسه‌های 3k-2 تا 3k.
  * هر ثبت‌نام قطعی دقیقاً در یک خانه قرار می‌گیرد: پیش‌ثبت‌نام | جلسهٔ ۱..۱۵ | پس از جلسهٔ آخر | بدون تاریخ.
    «جلسهٔ i» یعنی ثبت‌نام‌هایی که بعد از جلسهٔ قبلی و تا تاریخ همان جلسه انجام شده‌اند.
    بنابراین جمع همهٔ خانه‌ها همیشه برابر کل ثبت‌نام قطعی ترم است.
"""
from datetime import timedelta

SESSIONS = 15
ONE_DAY_GROUPS = ('thursday', 'friday')
GROUPS = ('even', 'odd', 'thursday', 'friday', 'other')
WEEKDAYS = {'even': (5, 0, 2), 'odd': (6, 1, 3), 'thursday': (3,), 'friday': (4,)}
GENDERS = ('female', 'male', 'unknown')
_DAY_NAMES = {
    'saturday': 5, 'شنبه': 5, 'sunday': 6, 'یکشنبه': 6, 'monday': 0, 'دوشنبه': 0, 'tuesday': 1, 'سه‌شنبه': 1,
    'wednesday': 2, 'چهارشنبه': 2, 'thursday': 3, 'پنجشنبه': 3, 'friday': 4, 'جمعه': 4,
}


def group_of(day_type, schedule_days=None):
    """گروه روزِ یک کلاس؛ کلاسی که جزو هیچ‌کدام نیست «other» است."""
    day_type = str(day_type or '').strip().lower()
    if day_type.startswith('thursday'):
        return 'thursday'
    if day_type.startswith('friday'):
        return 'friday'
    if day_type in ('even', 'odd'):
        return day_type
    days = {_DAY_NAMES.get(str(d).strip().lower()) for d in (schedule_days or [])} - {None}
    if days:
        for group in ('thursday', 'friday', 'even', 'odd'):
            if days <= set(WEEKDAYS[group]):
                return group
        return 'other'
    if day_type in ('rotating', 'hybrid', 'online'):
        return 'even'
    return 'other'


def calendar_for(group, start, end, holidays=()):
    """تاریخ ۱۵ جلسهٔ یک گروه (ممکن است کمتر باشد اگر بازهٔ ترم کافی نباشد)."""
    if not start or not end or end < start or group not in WEEKDAYS:
        return []
    per_day = 3 if group in ONE_DAY_GROUPS else 1
    holidays = set(holidays)
    dates, cursor = [], start
    while cursor <= end and len(dates) < SESSIONS:
        if cursor.weekday() in WEEKDAYS[group] and cursor not in holidays:
            dates.extend([cursor] * per_day)
        cursor += timedelta(days=1)
    return dates[:SESSIONS]


def bucket_of(registered, dates, term_start=None, pre_end=None):
    """'pre' | 0..14 (ایندکس جلسه) | 'after' | 'undated'."""
    if not registered:
        return 'undated'
    if pre_end:
        if registered <= pre_end:
            return 'pre'
    elif term_start and registered < term_start:
        return 'pre'
    for index, date_value in enumerate(dates):
        if registered <= date_value:
            return index
    return 'after'


def empty_cell():
    return {'pre': [0, 0, 0], 's': [[0, 0, 0] for _ in range(SESSIONS)], 'after': [0, 0, 0], 'undated': [0, 0, 0]}


def aggregate(people, calendars, term_start=None, pre_end=None):
    """
    people: [{'group', 'gender', 'level', 'date'}]
    خروجی: {سطح: {گروه: cell}} — کلید '*' یعنی همهٔ سطح‌ها. هر شمارنده [دختر، پسر، نامشخص] است.
    """
    cube = {'*': {}}
    for person in people:
        group = person['group'] if person['group'] in GROUPS else 'other'
        dates = calendars.get(group) or calendars.get('even') or []
        bucket = bucket_of(person['date'], dates, term_start, pre_end)
        gender = GENDERS.index(person['gender']) if person['gender'] in GENDERS else 2
        for level in ('*', person['level']):
            cell = cube.setdefault(level, {}).setdefault(group, empty_cell())
            target = cell['s'][bucket] if isinstance(bucket, int) else cell[bucket]
            target[gender] += 1
    return cube


def aggregate_pre_window(people, pre_start, days=7):
    """
    ثبت‌نام‌های داخل بازهٔ پیش‌ثبت‌نام، روزبه‌روز.
    خروجی: {سطح: {گروه: {'days': [[دختر، پسر، نامشخص] × days], 'before': [...], 'estimated': n}}}
    'before' = ثبت‌نام پیش از شروع بازه (جزو بازه نیست)؛ 'estimated' = تعدادِ داخل بازه با تاریخ تقریبی.
    """
    cube = {'*': {}}
    if not pre_start:
        return cube
    for person in people:
        date_value = person['date']
        if not date_value:
            continue
        offset = (date_value - pre_start).days
        if offset >= days:
            continue
        group = person['group'] if person['group'] in GROUPS else 'other'
        gender = GENDERS.index(person['gender']) if person['gender'] in GENDERS else 2
        for level in ('*', person['level']):
            cell = cube.setdefault(level, {}).setdefault(
                group, {'days': [[0, 0, 0] for _ in range(days)], 'before': [0, 0, 0], 'estimated': 0})
            if offset < 0:
                cell['before'][gender] += 1
            else:
                cell['days'][offset][gender] += 1
                cell['estimated'] += 1 if person.get('estimated') else 0
    return cube
