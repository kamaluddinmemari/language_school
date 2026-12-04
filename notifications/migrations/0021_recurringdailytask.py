from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('class_management', '0053_classsurveyquestion_is_feedback'),
        ('notifications', '0020_remove_auto_followup_tasks'),
    ]

    operations = [
        migrations.AddConstraint(
            model_name='dailytask',
            constraint=models.UniqueConstraint(
                fields=('source_key',),
                condition=models.Q(source_key__startswith='recurrence:'),
                name='unique_recurring_daily_task_source_key',
            ),
        ),
        migrations.CreateModel(
            name='RecurringDailyTask',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('cadence_sessions', models.PositiveSmallIntegerField(help_text='Repeat every N attendance sessions')),
                ('first_session_number', models.PositiveSmallIntegerField(default=1)),
                ('session_count', models.PositiveSmallIntegerField(default=15)),
                ('is_active', models.BooleanField(default=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('reference_slot', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='daily_task_recurrences', to='class_management.classslot')),
                ('task', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='recurrence', to='notifications.dailytask')),
            ],
        ),
        migrations.AddConstraint(model_name='recurringdailytask', constraint=models.CheckConstraint(condition=models.Q(('cadence_sessions__gte', 1)), name='recurring_task_cadence_positive')),
        migrations.AddConstraint(model_name='recurringdailytask', constraint=models.CheckConstraint(condition=models.Q(('first_session_number__gte', 1)), name='recurring_task_first_session_positive')),
        migrations.AddConstraint(model_name='recurringdailytask', constraint=models.CheckConstraint(condition=models.Q(('session_count__gte', 1)), name='recurring_task_session_count_positive')),
    ]
