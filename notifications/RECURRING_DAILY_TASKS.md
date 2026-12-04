# Recurring DailyTask generation

Create a recurring task through `POST /api/daily-tasks/` by adding a `recurrence` object to the normal DailyTask fields:

```json
{"reference_slot": 123, "cadence_sessions": 3, "first_session_number": 1, "session_count": 15}
```

The reference slot must belong to a term. `cadence_sessions` is the interval in attendance-session numbers; first session defaults to 1 and the schedule defaults to 15 sessions. The reference slot's calendar is used for its term. Later terms in that same year are included only when the matching slot is linked through `carried_from_slot`/`next_term_copies`. Generation stops at the final configured term for that year. Generated instances are starred, retain the template's content and audience, and are idempotent by `source_key`.

No scheduler is installed by this app. Invoke daily from cron (from the Django project directory, with its normal virtualenv/environment), for example:

```cron
15 0 * * * cd /path/to/language-school && /path/to/venv/bin/python manage.py generate_recurring_daily_tasks
```
