"""
قواعد محاسبهٔ امتیاز عملکرد کارکنان — بخش «خالص» (بدون وابستگی به دیتابیس/جنگو).

هر تابع score_* ورودی عددی می‌گیرد و یک دیکشنری برمی‌گرداند:
    {
      'applicable': bool,          # آیا در این دوره داده‌ای برای سنجش این معیار وجود داشته است؟
      'score': float | None,       # ۰ تا ۱۰۰
      'formula': str,              # فرمول به زبان ساده (برای استناد در فیش و گزارش)
      'metrics': {...},            # عددهای مبنا (مستند)
      'advice': [str, ...],        # توصیه‌های مشخص برای بهبود
    }

اصل مهم: معیاری که در یک دوره «داده ندارد» (مثلاً کارمند پیگیری ارجاع‌شده نداشته)
نمرهٔ صفر نمی‌گیرد؛ از محاسبه حذف می‌شود و وزن بقیهٔ معیارها متناسباً بازتوزیع می‌شود.
"""

FACTORS = [
    # (کلید نمره, کلید وزن, عنوان)
    ('attendance_score', 'attendance_weight', 'نظم ورود و خروج'),
    ('leave_score', 'leave_weight', 'مرخصی و ساعتی'),
    ('progress_score', 'progress_weight', 'پیشرفت و رعایت ددلاین'),
    ('dropout_score', 'dropout_weight', 'جذب ریزشی'),
    ('unregistered_debtor_score', 'unregistered_debtor_weight', 'ثبت‌نام‌نشده و بدهکار'),
    ('speed_score', 'speed_weight', 'سرعت انجام کارهای روزانه'),
    ('satisfaction_score', 'satisfaction_weight', 'رضایت مدیر'),
]
SCORE_KEYS = [f[0] for f in FACTORS]
WEIGHT_KEYS = [f[1] for f in FACTORS]
TITLES = {f[0]: f[2] for f in FACTORS}

STRONG_AT = 90
OK_AT = 75

_FA_DIGITS = str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹')


def fa(value, digits=1):
    """عدد را با ارقام فارسی و حداکثر `digits` رقم اعشار نمایش می‌دهد."""
    if value is None:
        return '—'
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    text = f'{number:.{digits}f}'.rstrip('0').rstrip('.') if digits else f'{round(number)}'
    return text.translate(_FA_DIGITS)


def clamp(value, low=0.0, high=100.0):
    return max(low, min(high, float(value)))


def _na(formula, reason, metrics=None):
    return {'applicable': False, 'score': None, 'formula': formula, 'metrics': metrics or {}, 'advice': [], 'reason': reason}


def _ok(score, formula, metrics, advice):
    return {'applicable': True, 'score': round(clamp(score), 2), 'formula': formula, 'metrics': metrics, 'advice': advice, 'reason': ''}


# ---------------------------------------------------------------- ۱) نظم ورود و خروج
def score_attendance(expected_hours, covered_hours, workdays, incomplete_logs=0, late_days=0,
                     present_days=0, late_enabled=False, absent_days=0):
    formula = ('درصد پوشش ساعات مورد انتظار (کارکرد ثبت‌شده + اعتبار مرخصی تأییدشده ÷ ساعات مورد انتظار روزهای کاری سپری‌شده)'
               ' − ۵ امتیاز برای هر روز ورود بدون ثبت خروج'
               + (' − حداکثر ۳۰ امتیاز متناسب با نسبت روزهای تأخیر' if late_enabled else ''))
    if not workdays or expected_hours <= 0:
        return _na(formula, 'در این دوره روز کاری سپری‌شده‌ای برای سنجش وجود ندارد')
    coverage = clamp(covered_hours / expected_hours * 100)
    late_penalty = 30 * late_days / present_days if (late_enabled and present_days) else 0
    score = coverage - 5 * incomplete_logs - late_penalty
    advice = []
    if absent_days:
        advice.append(f'{fa(absent_days, 0)} روز کاری بدون هیچ ثبت ورود/خروج یا مرخصی تأییدشده بوده است؛ در صورت حضور واقعی، ثبت ورود و خروج را فراموش نکنید و در غیر این صورت مرخصی را از قبل ثبت کنید.')
    if coverage < 100:
        missing = max(0.0, expected_hours - covered_hours)
        advice.append(f'کارکرد شما {fa(missing)} ساعت کمتر از حد مورد انتظار است (پوشش {fa(coverage)}٪).')
    if incomplete_logs:
        advice.append(f'در {fa(incomplete_logs, 0)} روز فقط ورود ثبت شده و خروج ثبت نشده است؛ هر مورد ۵ امتیاز کسر دارد. هنگام خروج حتماً دکمهٔ خروج را بزنید.')
    if late_penalty:
        advice.append(f'{fa(late_days, 0)} روز با تأخیر وارد شده‌اید (کسر {fa(late_penalty)} امتیاز).')
    metrics = {
        'expected_hours': round(expected_hours, 2), 'covered_hours': round(covered_hours, 2), 'coverage_percent': round(coverage, 2),
        'workdays': workdays, 'absent_days': absent_days, 'incomplete_logs': incomplete_logs,
        'late_days': late_days, 'present_days': present_days, 'late_penalty': round(late_penalty, 2),
    }
    return _ok(score, formula, metrics, advice)


# ---------------------------------------------------------------- ۲) مرخصی
def score_leave(used_days, share_days, excess_days, hourly_used, hourly_allowance):
    formula = ('۱۰۰ تا سقف سهم ماهانهٔ مرخصی روزانه (سهمیهٔ سالانه ÷ ۱۲)؛ به‌ازای هر ۱۰۰٪ مصرف بیش از سهم ۵۰ امتیاز کسر می‌شود. '
               'مرخصی ساعتی بیش از سهمیهٔ ماهانه نیز متناسباً کسر دارد. هر روز مرخصی مازاد بر سهمیهٔ سالانه ۲۵ امتیاز کسر دارد.')
    daily_score = 100.0
    if share_days > 0 and used_days > share_days:
        daily_score = 100 - (used_days / share_days - 1) * 50
    elif share_days <= 0 and used_days > 0:
        daily_score = 50.0
    hourly_score = 100.0
    if hourly_allowance and hourly_allowance > 0 and hourly_used > hourly_allowance:
        hourly_score = 100 - (hourly_used / hourly_allowance - 1) * 100
    score = min(clamp(daily_score), clamp(hourly_score)) - 25 * excess_days
    advice = []
    if share_days > 0 and used_days > share_days:
        advice.append(f'مرخصی روزانهٔ این ماه ({fa(used_days)} روز) از سهم ماهانه ({fa(share_days)} روز) بیشتر است؛ مرخصی‌ها را در ماه‌های آینده بهتر پخش کنید.')
    if excess_days:
        advice.append(f'{fa(excess_days, 0)} روز مرخصی خارج از سهمیهٔ سالانه استفاده شده که علاوه بر کسر امتیاز، کسرکار حقوقی هم دارد.')
    if hourly_allowance and hourly_used > hourly_allowance:
        advice.append(f'مرخصی ساعتی ({fa(hourly_used)} ساعت) از سهمیهٔ ماهانه ({fa(hourly_allowance)} ساعت) بیشتر شده است.')
    metrics = {'used_days': round(used_days, 2), 'share_days': round(share_days, 2), 'excess_days': excess_days,
               'hourly_used': round(hourly_used, 2), 'hourly_allowance': round(float(hourly_allowance or 0), 2)}
    return _ok(score, formula, metrics, advice)


# ---------------------------------------------------------------- ۳) پیشرفت و ددلاین
def deadline_item_score(status, days_late=0, percent_done=0):
    if status == 'on_time':
        return 100.0
    if status == 'late':
        return max(40.0, 100.0 - 10.0 * days_late)
    if status == 'completed_unrecorded':
        return 85.0
    if status == 'missed':
        return 0.6 * percent_done
    return None  # open: هنوز سررسید نشده


def score_progress(completion_items, deadline_items):
    """
    completion_items: [{'label', 'total', 'done'}]
    deadline_items:   [{'label', 'status', 'days_late', 'percent_done'}]
    """
    formula = ('۵۰٪ میانگین درصد پیشرفت موارد ارجاع‌شده + ۵۰٪ میانگین رعایت ددلاین عنوان‌های سررسیدشده '
               '(به‌موقع ۱۰۰، با تأخیر ۱۰۰ منهای ۱۰ به‌ازای هر روز با کف ۴۰، سررسیدشدهٔ ناتمام ۶۰٪ پیشرفت). '
               'اگر فقط یکی از دو بخش داده داشته باشد همان ملاک است.')
    comp = [i for i in completion_items if i['total'] > 0]
    due = []
    for item in deadline_items:
        value = deadline_item_score(item['status'], item.get('days_late', 0), item.get('percent_done', 0))
        if value is not None:
            due.append((item, value))
    if not comp and not due:
        return _na(formula, 'پیگیری ارجاع‌شده یا ددلاین سررسیدشده‌ای برای این کارمند نیست')
    comp_avg = sum(i['done'] / i['total'] * 100 for i in comp) / len(comp) if comp else None
    due_avg = sum(v for _, v in due) / len(due) if due else None
    parts = [p for p in (comp_avg, due_avg) if p is not None]
    score = sum(parts) / len(parts)
    advice = []
    for item in sorted(comp, key=lambda i: i['done'] / i['total']):
        remaining = item['total'] - item['done']
        if remaining > 0:
            advice.append(f'در «{item["label"]}» {fa(remaining, 0)} مورد از {fa(item["total"], 0)} مورد هنوز پیگیری نشده است.')
    for item, value in due:
        if item['status'] == 'late':
            advice.append(f'«{item["label"]}» با {fa(item.get("days_late", 0), 0)} روز تأخیر تمام شده است؛ پیش از سررسید آن را تمام کنید.')
        elif item['status'] == 'missed':
            advice.append(f'ددلاین «{item["label"]}» گذشته و فقط {fa(item.get("percent_done", 0), 0)}٪ انجام شده است؛ فوراً تکمیل کنید.')
        elif item['status'] == 'completed_unrecorded':
            advice.append(f'«{item["label"]}» انجام شده اما زمان «تمام شد» ثبت نشده؛ دکمهٔ پایان پیگیری را بزنید تا رعایت ددلاین مستند شود.')
    metrics = {
        'completion': [{'label': i['label'], 'total': i['total'], 'done': i['done']} for i in completion_items],
        'deadlines': [{'label': i['label'], 'status': i['status'], 'days_late': i.get('days_late', 0), 'percent_done': i.get('percent_done', 0)} for i in deadline_items],
        'completion_avg': None if comp_avg is None else round(comp_avg, 2),
        'deadline_avg': None if due_avg is None else round(due_avg, 2),
    }
    return _ok(score, formula, metrics, advice[:6])


# ---------------------------------------------------------------- ۴) جذب ریزشی
def score_dropout(total, contacted, no_answer, recovered, activity_in_period=0):
    formula = ('۷۰٪ تلاش (تماس موفق ۱ و بی‌پاسخ ۰٫۶ برای هر مورد ÷ کل ارجاع‌شده‌ها) + ۳۰٪ جذب (تعداد ریزشی‌هایی که دوباره ثبت‌نام شدند ÷ کل ارجاع‌شده‌ها)')
    if total <= 0:
        return _na(formula, 'ریزشی ارجاع‌شده‌ای برای این کارمند نیست', {'activity_in_period': activity_in_period})
    unanswered_only = max(0, no_answer)
    effort = clamp((contacted + 0.6 * unanswered_only) / total * 100)
    recovery = clamp(recovered / total * 100)
    score = 0.7 * effort + 0.3 * recovery
    remaining = max(0, total - contacted - no_answer)
    advice = []
    if remaining:
        advice.append(f'{fa(remaining, 0)} ریزشی هنوز تماس گرفته نشده است.')
    if no_answer:
        advice.append(f'با {fa(no_answer, 0)} نفر تماس بی‌پاسخ مانده؛ در ساعت‌های دیگر دوباره تماس بگیرید.')
    if contacted and recovered < contacted:
        advice.append(f'از {fa(contacted, 0)} تماس موفق تنها {fa(recovered, 0)} نفر برگشته‌اند؛ دلیل ریزش را بپرسید و پیشنهاد کلاس/زمان مناسب بدهید.')
    metrics = {'total': total, 'contacted': contacted, 'no_answer': no_answer, 'recovered': recovered,
               'effort_percent': round(effort, 2), 'recovery_percent': round(recovery, 2), 'activity_in_period': activity_in_period}
    return _ok(score, formula, metrics, advice)


# ---------------------------------------------------------------- ۵) ثبت‌نام‌نشده و بدهکار
def score_unregistered_debtor(unreg_total, unreg_followed, unreg_registered, debtor_total, debtor_followed, debtor_settled):
    formula = ('برای هر گروه: ۶۵٪ پیگیری‌شده‌ها ÷ کل ارجاع‌شده‌ها + ۳۵٪ نتیجه (ثبت‌نام‌شده‌ها یا تسویه‌شده‌ها ÷ کل)؛ '
               'میانگین دو گروه به نسبت تعداد موارد هر گروه.')
    total = unreg_total + debtor_total
    if total <= 0:
        return _na(formula, 'فرد ثبت‌نام‌نشده یا بدهکار ارجاع‌شده‌ای برای این کارمند نیست')

    def group(n, followed, resolved):
        if n <= 0:
            return None
        return 0.65 * clamp(followed / n * 100) + 0.35 * clamp(resolved / n * 100)

    ug, dg = group(unreg_total, unreg_followed, unreg_registered), group(debtor_total, debtor_followed, debtor_settled)
    score = ((ug or 0) * unreg_total + (dg or 0) * debtor_total) / total
    advice = []
    if unreg_total and unreg_followed < unreg_total:
        advice.append(f'{fa(unreg_total - unreg_followed, 0)} فرد ثبت‌نام‌نشده هنوز حتی یک بار پیگیری نشده است.')
    if debtor_total and debtor_followed < debtor_total:
        advice.append(f'{fa(debtor_total - debtor_followed, 0)} بدهکار هنوز پیگیری نشده است.')
    if debtor_total and debtor_settled < debtor_total:
        advice.append(f'از {fa(debtor_total, 0)} بدهکار فقط {fa(debtor_settled, 0)} نفر تسویه کرده‌اند؛ برای باقی‌مانده زمان قطعی تسویه بگیرید و ثبت کنید.')
    if unreg_total and unreg_registered < unreg_total:
        advice.append(f'از {fa(unreg_total, 0)} فرد ثبت‌نام‌نشده فقط {fa(unreg_registered, 0)} نفر ثبت‌نام کرده‌اند.')
    metrics = {'unregistered': {'total': unreg_total, 'followed': unreg_followed, 'registered': unreg_registered, 'score': None if ug is None else round(ug, 2)},
               'debtors': {'total': debtor_total, 'followed': debtor_followed, 'settled': debtor_settled, 'score': None if dg is None else round(dg, 2)}}
    return _ok(score, formula, metrics, advice)


# ---------------------------------------------------------------- ۶) سرعت کارهای روزانه
def speed_item_score(kind, delay_minutes=0, elapsed_fraction=None, elapsed_hours=None):
    if kind == 'missed':
        return 0.0
    if delay_minutes and delay_minutes > 0:
        return max(0.0, 60.0 - delay_minutes / 60.0 * 5.0)
    if elapsed_fraction is not None:
        return 100.0 - 40.0 * clamp(elapsed_fraction * 100, 0, 100) / 100.0
    hours = elapsed_hours or 0.0
    return 100.0 - min(40.0, max(0.0, hours - 2.0) * 4.0)


def score_speed(item_scores, on_time, late, missed, avg_hours):
    formula = ('میانگین نمرهٔ هر کار: انجام‌شده در مهلت = ۱۰۰ منهای تا ۴۰ امتیاز بر اساس سهم زمان مصرف‌شده از بازهٔ مجاز؛ '
               'انجام با تأخیر = ۶۰ منهای ۵ امتیاز به‌ازای هر ساعت تأخیر؛ مهلت گذشتهٔ انجام‌نشده = ۰. '
               'کار بدون ارجاع: اولین کارمندی که انجامش را ثبت کند ۱۰۰ می‌گیرد.')
    if not item_scores:
        return _na(formula, 'در این دوره کار روزانهٔ سررسیدشده یا انجام‌شده‌ای وجود ندارد')
    score = sum(item_scores) / len(item_scores)
    advice = []
    if missed:
        advice.append(f'{fa(missed, 0)} کار تا پایان مهلت انجام نشده و نمرهٔ صفر گرفته است.')
    if late:
        advice.append(f'{fa(late, 0)} کار با تأخیر انجام شده؛ کارهای دارای مهلت را در اولین فرصت بزنید «انجام شد».')
    if on_time and avg_hours is not None and avg_hours > 6:
        advice.append(f'میانگین زمان انجام کارها {fa(avg_hours)} ساعت است؛ سریع‌تر انجام دادن، نمرهٔ هر کار را تا ۴۰ امتیاز بالا می‌برد.')
    metrics = {'tasks': len(item_scores), 'on_time': on_time, 'late': late, 'missed': missed,
               'avg_hours': None if avg_hours is None else round(avg_hours, 2)}
    return _ok(score, formula, metrics, advice)


# ---------------------------------------------------------------- ۷) رضایت مدیر
def score_satisfaction(value, entered):
    formula = 'عدد ۰ تا ۱۰۰ که مدیر به‌صورت دستی ثبت می‌کند؛ تا ثبت نشود از محاسبه کنار گذاشته می‌شود.'
    if not entered:
        return _na(formula, 'مدیر هنوز نمرهٔ رضایت را ثبت نکرده است')
    return _ok(value, formula, {'manager_score': float(value)}, [])


# ---------------------------------------------------------------- جمع‌بندی
def weighted_total(results, weights):
    """
    results: {score_key: result_dict}; weights: {weight_key: int}
    خروجی: (امتیاز کل یا None, وزن مؤثرِ هر معیار پس از بازتوزیع)
    """
    active = {}
    for score_key, weight_key, _ in FACTORS:
        result = results.get(score_key)
        weight = float(weights.get(weight_key, 0) or 0)
        if result and result.get('applicable') and weight > 0:
            active[score_key] = weight
    total_weight = sum(active.values())
    if total_weight <= 0:
        return None, {}
    effective = {k: round(w / total_weight * 100, 2) for k, w in active.items()}
    total = sum(results[k]['score'] * w for k, w in active.items()) / total_weight
    return round(total, 2), effective


def status_for(score):
    if score is None:
        return 'na'
    if score >= STRONG_AT:
        return 'strong'
    if score >= OK_AT:
        return 'ok'
    return 'weak'


def build_coaching(results, effective_weights, total, threshold):
    """راهنمای بهبود: نقاط قوت/ضعف، اولویت کار (بر اساس امتیازی که از هر معیار از دست رفته)، و فاصله تا آستانهٔ پاداش."""
    strengths, weaknesses, actions = [], [], []
    losses = []
    for score_key, _, title in FACTORS:
        result = results.get(score_key)
        if not result or not result.get('applicable'):
            continue
        score = result['score']
        weight = effective_weights.get(score_key, 0)
        lost = round((100 - score) * weight / 100, 2)
        state = status_for(score)
        if state == 'strong':
            strengths.append({'factor': score_key, 'title': title, 'score': score})
        elif state == 'weak':
            weaknesses.append({'factor': score_key, 'title': title, 'score': score, 'lost_points': lost})
        losses.append((lost, score_key, title, result))
    losses.sort(reverse=True, key=lambda row: row[0])
    for lost, score_key, title, result in losses:
        if lost < 0.5 or not result['advice']:
            continue
        actions.append({'factor': score_key, 'title': title, 'lost_points': lost, 'steps': result['advice']})
    gap = None
    if total is not None:
        gap = round(max(0.0, float(threshold) - total), 2)
    return {
        'strengths': strengths,
        'weaknesses': sorted(weaknesses, key=lambda w: -w['lost_points']),
        'actions': actions[:4],
        'points_to_threshold': gap,
        'top_priority': actions[0]['title'] if actions else None,
    }


def bonus_for(total, threshold, max_percent):
    """درصد پاداش: در صورت رسیدن به آستانه، سقف پاداش × (امتیاز ÷ ۱۰۰)."""
    if total is None or total < float(threshold):
        return 0.0
    return round(min(float(max_percent), max(0.0, total / 100 * float(max_percent))), 2)
