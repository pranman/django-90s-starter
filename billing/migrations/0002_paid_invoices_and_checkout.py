import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('billing', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='billingaccount',
            name='checkout_lock_until',
            field=models.DateTimeField(null=True),
        ),
        migrations.AddField(
            model_name='billingaccount',
            name='currency',
            field=models.CharField(blank=True, max_length=3),
        ),
        migrations.CreateModel(
            name='InvoicePaid',
            fields=[
                ('invoice_id', models.CharField(max_length=255, primary_key=True, serialize=False)),
                ('subscription_id', models.CharField(max_length=255)),
                ('live', models.BooleanField()),
                ('amount_minor', models.PositiveBigIntegerField()),
                ('currency', models.CharField(max_length=3)),
                ('initial', models.BooleanField()),
                ('paid_at', models.DateTimeField()),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL)),
            ],
        ),
    ]
