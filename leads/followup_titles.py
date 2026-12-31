"""عنوان‌های دلخواه پیگیری‌ها؛ تنها منبع عنوانِ نمایشی در کل سامانه."""


def followup_titles():
    from .models import EmployeeFollowupDeadlineRule, FollowupTitle
    titles = dict(EmployeeFollowupDeadlineRule.FollowupType.choices)
    titles.update({row.followup_type: row.title for row in FollowupTitle.objects.all() if row.title.strip()})
    return titles
