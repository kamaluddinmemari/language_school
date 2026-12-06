from django.conf import settings
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('class_management', '0056_weak_extra_class'),
    ]

    operations = [
        migrations.AddField(model_name='weakstudent', name='plan_sessions', field=models.PositiveSmallIntegerField(default=15)),
        migrations.CreateModel(
            name='WeakStudentDelivery',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('session_no', models.PositiveSmallIntegerField()),
                ('status', models.CharField(choices=[('delivered', 'تحویل شد'), ('not_delivered', 'تحویل نشد')], max_length=15)),
                ('recorded_at', models.DateTimeField(auto_now=True)),
                ('recorded_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('weak', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='deliveries', to='class_management.weakstudent')),
            ],
            options={'ordering': ['session_no']},
        ),
        migrations.AddConstraint(model_name='weakstudentdelivery', constraint=models.UniqueConstraint(fields=('weak', 'session_no'), name='unique_weak_delivery_session')),
        migrations.CreateModel(
            name='WeakStudentParentCall',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('session_no', models.PositiveSmallIntegerField()),
                ('called_at', models.DateTimeField(auto_now_add=True)),
                ('called_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('weak', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='calls', to='class_management.weakstudent')),
            ],
            options={'ordering': ['called_at']},
        ),
    ]
