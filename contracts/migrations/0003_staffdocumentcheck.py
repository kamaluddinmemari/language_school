from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def seed_from_contracts(apps, schema_editor):
    """تیک‌هایی که قبلاً داخل قراردادها ذخیره شده‌اند حفظ شوند."""
    StaffContract = apps.get_model('contracts', 'StaffContract')
    Check = apps.get_model('contracts', 'StaffDocumentCheck')
    for contract in StaffContract.objects.exclude(user=None).order_by('id'):
        docs = ((contract.data or {}).get('form') or {}).get('docs') or []
        for doc in docs:
            if not isinstance(doc, dict) or not doc.get('got'):
                continue
            title = ' '.join(str(doc.get('t') or '').split())[:500]
            if title:
                Check.objects.get_or_create(kind=contract.kind, user_id=contract.user_id, title=title, defaults={'checked': True})


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('contracts', '0002_staffcontractdocument'),
    ]

    operations = [
        migrations.CreateModel(
            name='StaffDocumentCheck',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('employee', 'کارمند (اداری)'), ('teacher', 'استاد (مدرس)')], max_length=10)),
                ('title', models.CharField(max_length=500)),
                ('checked', models.BooleanField(default=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.AddConstraint(
            model_name='staffdocumentcheck',
            constraint=models.UniqueConstraint(fields=('kind', 'user', 'title'), name='uniq_staff_doc_check'),
        ),
        migrations.RunPython(seed_from_contracts, migrations.RunPython.noop),
    ]
