"""عیدی پایان سال و سنوات پایان خدمت (سالانه).

عیدی = کمترینِ (۶۰ روز مزد مبنا، ۹۰ روز حداقل مزد قانونی همان سال) × کارکرد مؤثر سال
سنوات = ۳۰ روز مزد مبنا × کارکرد مؤثر سال
کارکرد مؤثر = Σ (روزهای ماه ÷ روزهای سال) × (۱ − کسری ساعت ÷ ساعت موظفی)؛ اضافه‌کاری حساب نمی‌شود.
"""
import jdatetime

from .models import MonthlyPayroll, SalaryProfile, YearEndSettlement, days_in_jalali_month, PERSIAN_MONTHS

# حداقل مزد ماهانهٔ ۳۰ روزه (تومان) طبق بخشنامهٔ شورای عالی کار؛ هر سال یک ردیف اضافه شود
LEGAL_MINIMUM_MONTHLY = {1403: 7_166_184, 1404: 10_390_968, 1405: 16_625_550}
KIND_LABELS = {'eidi': 'عیدی پایان سال', 'severance': 'سنوات پایان خدمت'}


def calculate(user, year):
    profile = SalaryProfile.objects.filter(work_year=year).first()
    if not profile or not profile.base_salary:
        return {'error': f'حقوق پایهٔ سال {year} ثبت نشده است.'}
    hire = getattr(getattr(user, 'employee_profile', None), 'hire_date', None)
    records = {r.jalali_month: r for r in MonthlyPayroll.objects.filter(user=user, jalali_year=year)}
    year_days = sum(days_in_jalali_month(year, m) for m in range(1, 13))
    months, fraction, prepaid, missing = [], 0.0, 0, []
    for m in range(1, 13):
        dim = days_in_jalali_month(year, m)
        first = jdatetime.date(year, m, 1).togregorian()
        last = jdatetime.date(year, m, dim).togregorian()
        if hire and hire > last:
            continue
        record = records.get(m)
        if not record:
            missing.append(PERSIAN_MONTHS[m - 1])
            continue
        days = dim - max(0, (hire - first).days) if hire else dim
        required = float(record.minimum_monthly_hours) * days / dim
        worked = float(record.effective_worked_hours or 0)
        manual = (float(record.absence_days or 0) * float(record.minimum_monthly_hours) / dim
                  + float(record.absence_hours or 0) + float(record.undertime_hours or 0)
                  + float(record.excess_daily_leave_hours_this_month or 0))
        deficit = min(required, max(0.0, required - worked, manual))
        ratio = 1 - deficit / required if required else 0
        fraction += days / year_days * ratio
        prepaid += record.component_amounts_this_month.get('seniority_base', 0)
        months.append({'month': PERSIAN_MONTHS[m - 1], 'days': days, 'required_hours': round(required, 2),
                       'worked_hours': round(worked, 2), 'deficit_hours': round(deficit, 2), 'percent': round(ratio * 100, 2)})
    base = profile.base_salary
    minimum = LEGAL_MINIMUM_MONTHLY.get(year)
    cap = 3 * (minimum or base)
    warnings = []
    if not minimum:
        warnings.append(f'حداقل مزد قانونی سال {year} در سامانه تعریف نشده؛ سقف عیدی از حقوق پایهٔ ثبت‌شده حساب شد.')
    elif base < minimum:
        warnings.append(f'حقوق پایهٔ ثبت‌شده کمتر از حداقل قانونی سال ({minimum:,} تومان) است.')
    if missing:
        warnings.append('برای این ماه‌ها فیش ثبت نشده و در محاسبه نیامده‌اند: ' + '، '.join(missing))
    return {'year': year, 'base_salary': base, 'effective_months': round(fraction * 12, 3), 'months': months,
            'eidi': round(min(2 * base, cap) * fraction), 'severance': round(base * fraction),
            'severance_prepaid': prepaid, 'warnings': warnings}


def schedule(total, count, start_year, start_month):
    """اقساط ماه‌های پشت‌سرهم؛ باقیماندهٔ تقسیم روی قسط آخر."""
    part = total // count
    result = []
    for i in range(count):
        offset = start_month - 1 + i
        result.append({'year': start_year + offset // 12, 'month': offset % 12 + 1, 'index': i + 1,
                       'amount': total - part * (count - 1) if i == count - 1 else part})
    return result


def lines_for(payroll):
    lines = []
    for s in YearEndSettlement.objects.filter(user_id=payroll.user_id, approved=True).order_by('jalali_year', 'kind'):
        for item in schedule(s.amount, s.installments, s.start_year, s.start_month):
            if (item['year'], item['month']) != (payroll.jalali_year, payroll.jalali_month) or not item['amount']:
                continue
            suffix = f' — قسط {item["index"]} از {s.installments}' if s.installments > 1 else ' — کامل'
            lines.append({'kind': s.kind, 'label': f'{KIND_LABELS[s.kind]} {s.jalali_year}{suffix}', 'amount': item['amount']})
    return lines
