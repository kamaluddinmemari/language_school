"""فرمول امتیاز استادان (بدون وابستگی به Django تا قابل بررسی و آزمایش باشد)."""

# کلید، عنوان، سقف امتیاز، وزن تعدیل (معادل تعداد دادهٔ «میانگین مؤسسه»)
COMPONENTS = (
    ('yes_no', 'پاسخ‌های بله/خیر', 34, 10),
    ('retention', 'ماندگاری (عدم ریزش نسبت به ترم قبل)', 25, 5),
    ('feedback', 'فیدبک (انتقاد و پیشنهاد)', 13, 5),
    ('opinions', 'نظرات نوشته‌شده کنار سؤال‌ها', 13, 5),
)
QUALITY_MAX = sum(item[2] for item in COMPONENTS)  # ۸۵
# وزن کلاسی: نسبت به پرکارترین استاد همان ترم
WORKLOAD = (('students', 'تعداد زبان‌آموزان', 10), ('classes', 'تعداد کلاس‌ها', 5))

POSITIVE_CUES = (
    'عالی', 'خوب', 'راضی', 'ممنون', 'متشکر', 'تشکر', 'سپاس', 'مفید', 'منظم', 'مناسب', 'دوست دار',
    'بهترین', 'فوق العاده', 'پیشرفت کرد', 'دلسوز', 'صبور', 'حرفه ای',
)
NEGATIONS = ('نیست', 'نبود', 'نمی', 'نشد', 'ندار', 'نداشت')


def normalize_name(value):
    text = str(value or '').replace('ي', 'ی').replace('ك', 'ک').replace('\u200c', ' ')
    return ' '.join(text.split()).casefold()


def classify_text(text, is_negative):
    """positive / negative / neutral؛ محافظه‌کارانه: متن مبهم در امتیاز اثر ندارد."""
    if is_negative(text):
        return 'negative'
    value = normalize_name(text)
    if any(cue in value for cue in POSITIVE_CUES) and not any(word in value for word in NEGATIONS):
        return 'positive'
    return 'neutral'


def empty_counts():
    return {key: [0, 0] for key, *_ in COMPONENTS}  # [مثبت، منفی]


def score_teachers(counts_by_teacher, workload=None):
    """counts_by_teacher: {شناسه: empty_counts()} ← خروجی مرتب از بهترین به ضعیف‌ترین."""
    averages = {}
    for key, *_ in COMPONENTS:
        positive = sum(c[key][0] for c in counts_by_teacher.values())
        total = positive + sum(c[key][1] for c in counts_by_teacher.values())
        averages[key] = positive / total if total else None

    workload = workload or {}
    top = {key: max((item.get(key, 0) for item in workload.values()), default=0) for key, *_ in WORKLOAD}
    workload_max = sum(maximum for key, _, maximum in WORKLOAD if top[key])
    available = sum(maximum for key, _, maximum, _ in COMPONENTS if averages[key] is not None)
    # معیاری که در کل مؤسسه داده ندارد حذف و سقف بقیه متناسب بزرگ می‌شود
    scale = (100 - workload_max) / available if available else 0

    results = []
    for teacher_id, counts in counts_by_teacher.items():
        parts, earned = [], 0.0
        for key, label, maximum, weight in COMPONENTS:
            positive, negative = counts[key]
            total = positive + negative
            points = None
            if averages[key] is not None:
                ratio = (positive + weight * averages[key]) / (total + weight)
                points = ratio * maximum * scale
                earned += points
            parts.append({
                'key': key, 'label': label, 'max': round(maximum * scale, 1) if points is not None else maximum, 'positive': positive, 'negative': negative,
                'points': round(points, 1) if points is not None else None,
                'percent': round(positive * 100 / total, 1) if total else None,
            })
        has_data = any(sum(value) for value in counts.values())
        load = workload.get(teacher_id, {})
        for key, label, maximum in WORKLOAD:
            points = maximum * load.get(key, 0) / top[key] if top[key] else None
            earned += points or 0
            parts.append({'key': key, 'label': label, 'max': maximum, 'value': load.get(key, 0), 'top': top[key],
                          'points': round(points, 1) if points is not None else None})
        answers = sum(sum(counts[key]) for key in ('yes_no', 'feedback', 'opinions'))
        results.append({
            'id': teacher_id, 'parts': parts, 'rank': None,
            'score': round(earned, 1) if has_data and available else None,
            'classes': load.get('classes', 0), 'students': load.get('students', 0),
            'low_data': has_data and (answers < 10 or sum(counts['retention']) < 5),
        })

    results.sort(key=lambda r: (r['score'] is None, -(r['score'] or 0), str(r['id'])))
    rank, previous = 0, None
    for position, row in enumerate(results, 1):
        if row['score'] is None:
            continue
        if row['score'] != previous:
            rank, previous = position, row['score']
        row['rank'] = rank
    return results
