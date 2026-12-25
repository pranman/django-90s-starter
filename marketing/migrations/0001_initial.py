import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('privacy', '0001_initial'),
    ]

    operations = [
        migrations.CreateModel(
            name='Attribution',
            fields=[
                ('consent', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, primary_key=True, serialize=False, to='privacy.consentreceipt')),
                ('click_type', models.CharField(blank=True, max_length=8)),
                ('click_id', models.CharField(blank=True, max_length=256)),
                ('clicked_at', models.DateTimeField(null=True)),
                ('signup_at', models.DateTimeField(null=True)),
                ('signup_agent', models.CharField(blank=True, max_length=512)),
                ('checkout_key', models.UUIDField(null=True, unique=True)),
                ('checkout_at', models.DateTimeField(null=True)),
                ('checkout_agent', models.CharField(blank=True, max_length=512)),
            ],
        ),
        migrations.CreateModel(
            name='Conversion',
            fields=[
                ('id', models.CharField(max_length=64, primary_key=True, serialize=False)),
                ('provider', models.CharField(choices=[('google', 'Google Ads'), ('meta', 'Meta Conversions API')], max_length=8)),
                ('kind', models.CharField(choices=[('signup', 'Verified signup'), ('purchase', 'Subscription purchase'), ('renewal', 'Automatic renewal')], max_length=10)),
                ('occurred_at', models.DateTimeField(db_index=True)),
                ('payload', models.JSONField()),
                ('state', models.CharField(choices=[('ready', 'Queued'), ('sent', 'API accepted'), ('failed', 'Review needed')], default='ready', max_length=10)),
                ('attempts', models.PositiveSmallIntegerField(default=0)),
                ('available_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('reference', models.CharField(blank=True, max_length=255)),
                ('last_status', models.PositiveSmallIntegerField(null=True)),
                ('consent', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='privacy.consentreceipt')),
            ],
            options={
                'indexes': [models.Index(fields=['state', 'available_at'], name='marketing_c_state_a247ff_idx')],
            },
        ),
    ]
