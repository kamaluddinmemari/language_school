import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [('class_management', '0058_weak_student_session_quizzes'), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [migrations.CreateModel(name='MissedExamFollowup', fields=[
        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
        ('row_number', models.PositiveIntegerField(default=1)), ('last_name', models.CharField(max_length=150)),
        ('level', models.CharField(max_length=40)),
        ('age_group', models.CharField(choices=[('kids','کودکان'),('teen','نوجوانان'),('adult','بزرگسالان')],max_length=10)),
        ('exam_type', models.CharField(choices=[('midterm','میان‌ترم'),('final','پایان‌ترم'),('writing1','رایتینگ ۱'),('writing2','رایتینگ ۲')],max_length=12)),
        ('completed', models.BooleanField(default=False)), ('no_answer', models.BooleanField(default=False)),
        ('respondent_name', models.CharField(blank=True,default='',max_length=150)), ('contacted_at',models.DateTimeField(blank=True,null=True)),
        ('updated_at',models.DateTimeField(auto_now=True)), ('created_at',models.DateTimeField(auto_now_add=True)),
        ('assigned_to',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.SET_NULL,related_name='+',to=settings.AUTH_USER_MODEL)),
        ('completed_by',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.SET_NULL,related_name='+',to=settings.AUTH_USER_MODEL)),
        ('term',models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name='missed_exam_followups',to='class_management.term')),
    ], options={'ordering':['row_number','id']})]
