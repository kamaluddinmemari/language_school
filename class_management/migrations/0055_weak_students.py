import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('class_management', '0054_classslot_teacher_confirmed'),
    ]

    operations = [
        migrations.CreateModel(
            name='WeakStudentSetting',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('start_score', models.PositiveSmallIntegerField(default=40)),
                ('target_score', models.PositiveSmallIntegerField(default=70)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
        ),
        migrations.CreateModel(
            name='WeakStudent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('level', models.CharField(blank=True, default='', max_length=20)),
                ('start_score', models.PositiveSmallIntegerField(default=40)),
                ('target_score', models.PositiveSmallIntegerField(default=70)),
                ('status', models.CharField(choices=[('active', 'ضعیف (در لیست)'), ('carried', 'منتقل‌شده به ترم بعد'), ('removed', 'خارج‌شده (بایگانی)')], default='active', max_length=10)),
                ('removal_reason', models.CharField(blank=True, default='', max_length=20)),
                ('note', models.TextField(blank=True, default='')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('removed_at', models.DateTimeField(blank=True, null=True)),
                ('class_slot', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='weak_students', to='class_management.classslot')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('student', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='weak_records', to=settings.AUTH_USER_MODEL)),
                ('term', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='weak_students', to='class_management.term')),
            ],
            options={'ordering': ['-created_at']},
        ),
        migrations.CreateModel(
            name='WeakStudentSession',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('session_no', models.PositiveSmallIntegerField()),
                ('score', models.PositiveSmallIntegerField()),
                ('exercises_done', models.BooleanField(default=False)),
                ('note', models.CharField(blank=True, default='', max_length=300)),
                ('recorded_at', models.DateTimeField(auto_now=True)),
                ('weak', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='sessions', to='class_management.weakstudent')),
            ],
            options={'ordering': ['session_no']},
        ),
        migrations.AddConstraint(
            model_name='weakstudent',
            constraint=models.UniqueConstraint(condition=models.Q(('status', 'active')), fields=('student', 'term'), name='unique_active_weak_student_term'),
        ),
        migrations.AddConstraint(
            model_name='weakstudentsession',
            constraint=models.UniqueConstraint(fields=('weak', 'session_no'), name='unique_weak_session'),
        ),
    ]
