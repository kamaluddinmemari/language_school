"""پیشرفت «ریزشی دو ترم متوالی» — دقیقاً همان فهرستی که صفحهٔ پیگیریِ کارمند باز می‌کند.

ردیف‌های همان افراد ممکن است در چند لیست ذخیره‌شده (یا نسخهٔ ذخیره‌نشده) تکرار شده باشند؛
برای هر کارمند فقط فهرست اصلی او شمرده می‌شود و ثبت‌نام‌قطعی‌ها کنار می‌روند.
"""
from django.core.cache import cache


def active_codes(saved):
    """کد ملی افرادِ هنوز ثبت‌نام‌نشدهٔ یک لیست؛ چند ثانیه نگه داشته می‌شود تا صفحه‌ها سریع باز شوند."""
    from class_management.dropout_reference import reference_rows
    key = f'dropout_active:{saved.pk}:{len(saved.rows or [])}'
    codes = cache.get(key)
    if codes is None:
        codes = {str(row.get('national_code')) for row in reference_rows(saved) if not row.get('is_confirmed')}
        cache.set(key, codes, 60)
    return codes


def list_order(mode, count, list_id):
    """ترتیب فهرست‌های کارمند: ریزشی پیش از «انتقالی»، بعد بیشترین مورد، بعد تازه‌ترین."""
    return (mode == 'carryover', -count, -list_id)


def dropout_followup_ids(term_id, who, *, exclude_refunded=False):
    """شناسهٔ ردیف‌های فعالِ هر کارمند. who مثل {'assigned_to_id': 5} یا {'assigned_to__isnull': False}."""
    from class_management.carryover import registered_national_codes
    from class_management.models import DropoutExtractFollowUp, DropoutExtractList

    rows = list(DropoutExtractFollowUp.objects.filter(term_id=term_id, **who)
                .values_list('pk', 'assigned_to_id', 'saved_list_id', 'mode', 'national_code'))
    lists = {s.pk: s for s in DropoutExtractList.objects.select_related('term').filter(pk__in={r[2] for r in rows if r[2]})}
    registered = None
    codes_by_list = {}  # خواندن از کش برای هر ردیف گران است
    saved_groups, unsaved_groups = {}, {}
    for pk, employee, list_id, mode, code in rows:
        if list_id:
            if list_id not in lists:
                continue
            if list_id not in codes_by_list:
                codes_by_list[list_id] = active_codes(lists[list_id])
            if str(code) in codes_by_list[list_id]:
                saved_groups.setdefault(employee, {}).setdefault(list_id, []).append(pk)
        else:
            if registered is None:
                registered = set(registered_national_codes(term_id))
            if code not in registered:
                unsaved_groups.setdefault(employee, {}).setdefault(mode, []).append(pk)

    result = []
    # پنهان‌شدن از فهرست اصلی همچنان فقط تماس‌نگرفته‌ها را حذف می‌کند.
    from class_management.withdrawals import hidden_ids
    hidden = hidden_ids('consecutive-dropouts', term_id)
    if hidden:
        uncalled = set(DropoutExtractFollowUp.objects.filter(
            pk__in=hidden, contacted=False, no_answer=False, not_coming=False, in_class=False).values_list('pk', flat=True))
        for groups in (saved_groups, unsaved_groups):
            for lists_ in groups.values():
                for key in list(lists_):
                    lists_[key] = [pk for pk in lists_[key] if pk not in uncalled]
    if exclude_refunded:
        from class_management.withdrawals import refunded_codes
        codes = refunded_codes(term_id)
        if codes:
            refunded = set(DropoutExtractFollowUp.objects.filter(
                term_id=term_id, national_code__in=codes).values_list('pk', flat=True))
            for groups in (saved_groups, unsaved_groups):
                for lists_ in groups.values():
                    for key in list(lists_):
                        lists_[key] = [pk for pk in lists_[key] if pk not in refunded]
    for groups in (saved_groups, unsaved_groups):
        for employee in list(groups):
            groups[employee] = {key: ids for key, ids in groups[employee].items() if ids}
            if not groups[employee]:
                del groups[employee]
    for employee in set(saved_groups) | set(unsaved_groups):
        mine = saved_groups.get(employee)
        if mine:
            best = min(mine, key=lambda i: list_order(lists[i].mode, len(mine[i]), i))
            result += mine[best]
        else:
            result += max(unsaved_groups[employee].values(), key=len)
    return result
