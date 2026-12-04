from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('library', '0012_book_purchase_percent'),
    ]

    operations = [
        migrations.AddField(
            model_name='bookstockaddition',
            name='unit_purchase_price_at_addition',
            field=models.PositiveIntegerField(
                blank=True,
                default=None,
                help_text='قیمت خرید هر جلد هنگام ثبت تأمین موجودی؛ برای حفظ سابقهٔ بهای خرید',
                null=True,
            ),
        ),
    ]
