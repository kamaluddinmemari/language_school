from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('group_classes', '0004_groupsession_is_online_groupsession_meeting_link'),
    ]

    operations = [
        migrations.AlterField(
            model_name='groupsession',
            name='session_type',
            field=models.CharField(
                choices=[
                    ('workshop', 'ورکشاپ'),
                    ('private_group', 'خصوصی گروهی'),
                    ('makeup', 'جبرانی'),
                ],
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name='groupsessionparticipant',
            name='payment_method',
            field=models.CharField(
                blank=True,
                choices=[('cash', 'نقدی'), ('card_to_card', 'کارت به کارت'), ('pos', 'پوز')],
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name='groupsessionparticipant',
            name='payment_reference',
            field=models.CharField(blank=True, max_length=100),
        ),
        migrations.AddField(
            model_name='groupsessionparticipant',
            name='payment_confirmed_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
