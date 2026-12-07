"""
برنامهٔ تمرین پیشنهادی ۱۵ جلسه‌ای برای دانش‌آموز ضعیف، بر اساس کتاب و یونیت‌های سطحش (StandardLevel).
هر جلسه فقط ۲ تا ۳ تمرین کوتاه دارد تا حجم سنگین نشود و دانش‌آموز متوجه برنامهٔ ویژه نشود.
"""
import re

from level_tests.models import StandardLevel

SESSION_COUNT = 15

_KIDS_BOOKS = {
    'e': 'Super Minds Starter', 's': 'Super Minds 1', 'g': 'Super Minds 2',
    'u': 'Super Minds 3', 'm': 'Super Minds 4', 'h': 'Super Minds 5',
}


def quiz_session_map(count):
    """شمارهٔ جلسهٔ برگزاری کوییز اول و دوم در برنامهٔ ۸ یا ۱۵ جلسه‌ای."""
    return {1: 4, 2: 8} if int(count or SESSION_COUNT) == 8 else {1: 6, 2: 15}

# (کلید، عنوان، شرح کوتاه، مراحل دقیق انجام، چیزی که باید تحویل دهد، زمان تقریبی به دقیقه)
_SKILLS = [
    ('vocab', 'واژگان', 'یادگیری و کاربرد واژگان همان بخش ({unit})',
     ['از واژگان همان یونیتِ کتاب معرفی‌شده برای این سطح، ۶ واژه (برای کودکان) یا ۸ واژه (برای نوجوانان و بزرگسالان) انتخاب کن.',
      'معنی و تلفظ هر واژه را از کتاب/فایل صوتی همان درس بررسی کن و در دفتر بنویس.',
      'برای هر واژه یک جملهٔ تازه و متناسب با سطح خودت بساز؛ سه واژهٔ دشوارتر را جلسهٔ بعد از حفظ بازگو کن.'],
     'دفتر واژگان همان یونیت با معنی، تلفظ و جملهٔ نمونه', 15),
    ('grammar', 'گرامر', 'یادگیری و تمرین گرامر همان بخش ({unit})',
     ['قاعده و مثال‌های گرامریِ همین یونیت را در کتاب بخوان و با زبان خودت در یک یا دو خط خلاصه کن.',
      'تمرین‌های گرامری همان یونیت را در کتاب کار حل کن؛ اگر کتاب کار در دسترس نیست، استاد سه تمرین از همان قاعده تعیین کند.',
      'سه جملهٔ تازه با همان قاعده بنویس و پاسخ‌ها را با کلید یا استاد بررسی کن.'],
     'خلاصهٔ قاعده + پاسخ تمرین‌های کتاب کار + سه جملهٔ خودساخته', 15),
    ('listening', 'شنیداری', 'گوش‌دادن فعال به فایل صوتی ({unit})',
     ['فایل صوتی همین بخش از کتاب یا سایت را یک بار بدون نگاه‌کردن به متن گوش بده.',
      'بار دوم گوش بده و ۵ واژه یا عبارت جدید یادداشت کن.',
      'به ۳ سؤال زیر فایل (یا سؤال‌هایی که استاد تعیین می‌کند) کتبی و کوتاه پاسخ بده.'],
     'برگهٔ ۵ واژهٔ یادداشت‌شده + پاسخ ۳ سؤال', 15),
    ('speaking', 'مکالمه', 'تمرین گفتاری دربارهٔ {unit}',
     ['۶ جملهٔ ساده دربارهٔ موضوع {unit} با واژه‌ها و گرامر همین درس در ذهن یا روی کاغذ آماده کن.',
      'آن‌ها را بلند و بدون نگاه‌کردن به متن بگو و ضبط کن (حدود ۱ دقیقه).',
      'یک بار گوش بده؛ اگر اشتباه تلفظی یا گرامری شنیدی همان جمله را دوباره ضبط کن.'],
     'فایل صوتی ۱ دقیقه‌ای (یا اجرای شفاهی در ابتدای جلسه برای استاد)', 10),
    ('reading', 'خواندن', 'خواندن و درک متن ({unit})',
     ['متن کوتاه همین بخش را یک بار تا آخر بخوان و واژه‌های ناآشنا را زیرشان خط بکش.',
      'معنی حداکثر ۵ واژهٔ ناآشنا را از دیکشنری پیدا کن و کنار متن بنویس.',
      'ایدهٔ اصلی متن را در ۲ جملهٔ انگلیسی کوتاه بنویس.'],
     'متن علامت‌گذاری‌شده + ۲ جملهٔ ایدهٔ اصلی', 15),
    ('writing', 'نوشتاری', 'نوشتن کوتاه دربارهٔ {unit}',
     ['دربارهٔ موضوع {unit} یک پاراگراف ۴ تا ۵ جمله‌ای بنویس و از حداقل ۳ واژه یا ساختار همین جلسه استفاده کن.',
      'یک بار با صدای بلند بخوانش و املا و فعل‌ها را بازبینی کن.',
      'نسخهٔ تمیز را برای استاد بیاور تا اشتباهات را با هم اصلاح کنید.'],
     'یک پاراگراف ۴ تا ۵ جمله‌ای تمیز', 15),
]
_ORDER = [
    ('vocab', 'grammar'), ('grammar', 'listening'), ('vocab', 'speaking'), ('reading', 'vocab'),
    ('grammar', 'writing'), ('listening', 'speaking'), ('vocab', 'reading'),
]


def _units(text):
    """«Units 1-4» ← [1,2,3,4]؛ «Unit 3» ← [3]"""
    nums = [int(x) for x in re.findall(r'\d+', str(text or ''))]
    if not nums:
        return []
    if len(nums) >= 2 and nums[1] >= nums[0]:
        return list(range(nums[0], nums[1] + 1))
    return nums[:1]


def _term_position(sl):
    """جایگاه ترم در کتاب؛ کدهای استاندارد را مستقیماً می‌خواند و برای کد سفارشی از گروه هم‌کتاب کمک می‌گیرد."""
    if not sl:
        return None
    inferred = _term_from_code(sl.age_group, sl.code)
    if inferred:
        return inferred
    if sl.book:
        peers = list(StandardLevel.objects.filter(age_group=sl.age_group, book__iexact=sl.book).order_by('order', 'code'))
        if len(peers) > 1:
            for index, peer in enumerate(peers, start=1):
                if peer.pk == sl.pk:
                    return index
    return None


def _term_from_code(age_group, code):
    """ترم کتاب را از کدهای رایج سطح استخراج می‌کند: E1..E5، Teen1..15 و 11..66/101..606."""
    value = str(code or '').strip().lower()
    if age_group == 'kids':
        match = re.fullmatch(r'[a-z]([1-5])', value)
        return int(match.group(1)) if match else None
    if age_group == 'teen':
        match = re.fullmatch(r'teen\s*(\d+)', value)
        number = int(match.group(1)) if match else 0
        return (number - 1) % 3 + 1 if 1 <= number <= 15 else None
    if age_group == 'adult':
        match = re.fullmatch(r'([1-6])0([1-6])', value) or re.fullmatch(r'([1-6])([1-6])', value)
        return int(match.group(2)) if match else None
    return None


def _book_from_code(age_group, code):
    """نام کتاب استاندارد را در صورت شناخته‌شدن از سطح استنتاج می‌کند؛ مقدار ثبت‌شدهٔ پنل اولویت دارد."""
    value = str(code or '').strip().lower()
    if age_group == 'kids':
        match = re.fullmatch(r'([a-z])[1-5]', value)
        return _KIDS_BOOKS.get(match.group(1)) if match else None
    if age_group == 'teen':
        match = re.fullmatch(r'teen\s*(\d+)', value)
        number = int(match.group(1)) if match else 0
        return f'Project {(number - 1) // 3 + 1}' if 1 <= number <= 15 else None
    if age_group == 'adult':
        match = re.fullmatch(r'([1-6])0[1-6]', value) or re.fullmatch(r'([1-6])[1-6]', value)
        return f'Evolve {match.group(1)}' if match else None
    return None


def curriculum_units(age_group, term_no):
    """یونیت‌های تدریس‌شده در ترم ‎term_no‎ از کتاب.
    بزرگسال: ۶ ترم، هر ترم ۲ یونیت (۱-۲، ۳-۴، …).
    کودک: ۵ ترم؛ ترم ۱ Welcome + Unit 1، سپس ۲-۳، ۴-۵، ۶-۷، ۸-۹.
    نوجوان: ۳ ترم؛ هر ترم دو یونیت (۱-۲، ۳-۴، ۵-۶)."""
    k = int(term_no or 0)
    if age_group == 'adult' and 1 <= k <= 6:
        return [f'Unit {2 * k - 1}', f'Unit {2 * k}']
    if age_group == 'kids' and 1 <= k <= 5:
        return ['Welcome Unit', 'Unit 1'] if k == 1 else [f'Unit {2 * k - 2}', f'Unit {2 * k - 1}']
    if age_group == 'teen' and 1 <= k <= 3:
        return [f'Unit {2 * k - 1}', f'Unit {2 * k}']
    return []


def level_info(level):
    sl = StandardLevel.objects.filter(code__iexact=str(level or '').strip()).first()
    term_no = _term_position(sl)
    units = curriculum_units(sl.age_group, term_no) if sl and term_no else []
    if not units and sl:  # سطحی که از الگوی بالا پیروی نمی‌کند: همان یونیت‌های تعریف‌شده در سطح
        nums = _units(sl.final_units) or _units(sl.midterm_units)
        units = [f'Unit {n}' for n in nums]
    book = ((sl.book if sl else '') or '').strip() or (_book_from_code(sl.age_group, sl.code) if sl else None) or ''
    return {'level': str(level or ''), 'book': book, 'term_in_book': term_no, 'term_units': units,
            'age_group': sl.age_group if sl else ''}


def build_plan(level, count=SESSION_COUNT):
    count = 8 if int(count or 15) == 8 else 15
    quiz_sessions = {session: quiz for quiz, session in quiz_session_map(count).items()}
    info = level_info(level)
    units = info['term_units']
    by_key = {key: (title, text, steps, submit, minutes) for key, title, text, steps, submit, minutes in _SKILLS}
    review = (count + 1) // 2  # ۱۵ جلسه ← ۸ ؛ ۸ جلسه ← ۴
    sessions = []
    for no in range(1, count + 1):
        unit = units[min((no - 1) * len(units) // count, len(units) - 1)] if units else None
        unit_label = unit or 'درس‌های این جلسه'
        if no == review:
            keys = ('vocab', 'grammar')
            first = units[:max(1, len(units) // 2 + len(units) % 2)] if units else []
            unit_label = f'مرور میان‌ترم ({"، ".join(first) or unit_label})'
        elif no == count:
            keys = ('vocab', 'speaking')
            unit_label = f'مرور پایان‌ترم ({"، ".join(units) or unit_label})'
        else:
            keys = _ORDER[(no - 1) % len(_ORDER)]
        items = []
        for k in keys:
            title_k, text_k, steps_k, submit_k, minutes_k = by_key[k]
            item = {'skill': title_k, 'text': text_k.format(unit=unit_label),
                    'steps': [t.format(unit=unit_label) for t in steps_k], 'submit': submit_k, 'minutes': minutes_k}
            if k == 'grammar':
                item['title'] = f'قاعدهٔ گرامری {unit_label}'
            elif k == 'vocab':
                item['title'] = f'واژگان {unit_label}'
            items.append(item)
        homework = (f'تکلیف سایت/اپ آموزشی (حدود ۱۰ دقیقه): وارد حساب خودت در سایت شو، تمرین‌های بخش {unit_label} '
                    f'(کتاب {info["book"] or "درسی"}) را کامل کن و پیش از جلسهٔ بعد نتیجه را به استاد نشان بده.')
        quiz_number = quiz_sessions.get(no)
        if quiz_number:
            homework += f' کویز شمارهٔ {quiz_number} سایت نیز در این جلسه الزامی است؛ پس از انجام، نمره ثبت شود.'
        sessions.append({
            'session_no': no, 'unit': unit, 'items': items, 'homework': homework,
            'quiz_number': quiz_number,
            'hint_for_teacher': 'تمرین‌ها را داخل کلاس و عادی ارائه دهید؛ اشاره‌ای به «ضعیف‌بودن» نشود.',
        })
    return {**info, 'count': count, 'sessions': sessions}


def next_level_code(level):
    """سطح بعدیِ همان رده (بر اساس ترتیب StandardLevel)؛ اگر سطح آخر باشد همان سطح."""
    sl = StandardLevel.objects.filter(code__iexact=str(level or '').strip()).first()
    if not sl:
        return str(level or '')
    nxt = StandardLevel.objects.filter(age_group=sl.age_group, order__gt=sl.order).order_by('order', 'code').first()
    return nxt.code if nxt and not sl.is_terminal else sl.code
