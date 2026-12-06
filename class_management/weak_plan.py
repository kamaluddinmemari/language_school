"""
برنامهٔ تمرین پیشنهادی ۱۵ جلسه‌ای برای دانش‌آموز ضعیف، بر اساس کتاب و یونیت‌های سطحش (StandardLevel).
هر جلسه فقط ۲ تا ۳ تمرین کوتاه دارد تا حجم سنگین نشود و دانش‌آموز متوجه برنامهٔ ویژه نشود.
"""
import re

from level_tests.models import StandardLevel

from .weak_content import pick

SESSION_COUNT = 15


def quiz_session_map(count):
    """شمارهٔ جلسهٔ برگزاری کوییز اول و دوم در برنامهٔ ۸ یا ۱۵ جلسه‌ای."""
    return {1: 4, 2: 8} if int(count or SESSION_COUNT) == 8 else {1: 6, 2: 15}

# (کلید، عنوان، شرح کوتاه، مراحل دقیق انجام، چیزی که باید تحویل دهد، زمان تقریبی به دقیقه)
_SKILLS = [
    ('vocab', 'واژگان', 'یادگیری و کاربرد ۸ واژهٔ پیشنهادی ({unit})',
     ['هر واژه را ۳ بار بلند بخوان و تلفظ آن را با دیکشنری آنلاین یا اپ آموزشی بشنو و تکرار کن.',
      'در دفتر مخصوص واژگان، برای هر واژه یک سطر بنویس: معنی فارسی، نوع کلمه (اسم/فعل/صفت) و یک جملهٔ انگلیسی ساخته‌شدهٔ خودت.',
      'سه واژه‌ای را که سخت‌تر بود فردا دوباره بدون نگاه‌کردن بنویس و با دفتر چک کن.'],
     'دفتر واژگان با ۸ سطر کامل (واژه + معنی + نوع کلمه + جمله)', 15),
    ('grammar', 'گرامر', 'یادگیری و تمرین قاعدهٔ گرامری ({unit})',
     ['فرمول و مثال‌های این قاعده را از کتاب یا یادداشت کلاس بخوان و فرمول را یک بار در دفتر بنویس.',
      'سه تمرین مصداقی همین برگه را در دفتر حل کن (بدون نگاه‌کردن به جواب‌ها)؛ بعد جواب‌های داخل پرانتز را با خودت چک کن.',
      'پنج جملهٔ جدید دربارهٔ زندگی خودت با همین قاعده بنویس.'],
     'پاسخ سه تمرین + پنج جملهٔ خودت در دفتر گرامر', 15),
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
    """جایگاه این سطح (ترم) در کتابش: از ترتیب سطح‌های هم‌کتاب؛ برای بزرگسالان کدهای دورقمی مثل ۱۱…۱۶ هم پشتیبانی می‌شود."""
    if not sl:
        return None
    if sl.book:
        peers = list(StandardLevel.objects.filter(age_group=sl.age_group, book__iexact=sl.book).order_by('order', 'code'))
        if len(peers) > 1:
            for index, peer in enumerate(peers, start=1):
                if peer.pk == sl.pk:
                    return index
    code = str(sl.code or '').strip()
    if sl.age_group == 'adult' and re.fullmatch(r'\d{2}', code) and 1 <= int(code[-1]) <= 6:
        return int(code[-1])
    return None


def curriculum_units(age_group, term_no):
    """یونیت‌های تدریس‌شده در ترم ‎term_no‎ از کتاب.
    بزرگسال: ۶ ترم، هر ترم ۲ یونیت (۱-۲، ۳-۴، …).
    کودک: ۵ ترم؛ ترم ۱ Welcome + Unit 1، سپس ۲-۳، ۴-۵، ۶-۷، ۸-۹.
    نوجوان: ۳ ترم؛ ترم ۱ Project + Unit 1-2، سپس ۳-۴ و ۵-۶."""
    k = int(term_no or 0)
    if age_group == 'adult' and 1 <= k <= 6:
        return [f'Unit {2 * k - 1}', f'Unit {2 * k}']
    if age_group == 'kids' and 1 <= k <= 5:
        return ['Welcome Unit', 'Unit 1'] if k == 1 else [f'Unit {2 * k - 2}', f'Unit {2 * k - 1}']
    if age_group == 'teen' and 1 <= k <= 3:
        return (['Project', 'Unit 1', 'Unit 2'] if k == 1 else [f'Unit {2 * k - 1}', f'Unit {2 * k}'])
    return []


def level_info(level):
    sl = StandardLevel.objects.filter(code__iexact=str(level or '').strip()).first()
    term_no = _term_position(sl)
    units = curriculum_units(sl.age_group, term_no) if sl and term_no else []
    if not units and sl:  # سطحی که از الگوی بالا پیروی نمی‌کند: همان یونیت‌های تعریف‌شده در سطح
        nums = _units(sl.final_units) or _units(sl.midterm_units)
        units = [f'Unit {n}' for n in nums]
    frac = 0.0
    if sl:
        order = list(StandardLevel.objects.filter(age_group=sl.age_group).order_by('order', 'code').values_list('pk', flat=True))
        if len(order) > 1 and sl.pk in order:
            frac = order.index(sl.pk) / (len(order) - 1)
    return {'level': str(level or ''), 'book': (sl.book if sl else '') or '', 'term_in_book': term_no, 'term_units': units,
            'age_group': sl.age_group if sl else '', 'level_frac': frac}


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
        unit_idx = min((no - 1) * max(len(units), 1) // count, max(len(units), 1) - 1) if units else 0
        (g_title, g_examples), (v_title, v_words) = pick(info['age_group'], info['level_frac'], unit_idx)
        items = []
        for k in keys:
            title_k, text_k, steps_k, submit_k, minutes_k = by_key[k]
            item = {'skill': title_k, 'text': text_k.format(unit=unit_label),
                    'steps': [t.format(unit=unit_label) for t in steps_k], 'submit': submit_k, 'minutes': minutes_k}
            if k == 'grammar':
                item.update(title=g_title, examples=g_examples)
            elif k == 'vocab':
                item.update(title=v_title, words=v_words)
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
