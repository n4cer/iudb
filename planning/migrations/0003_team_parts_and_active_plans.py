import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    """New fields and the parts of team goals. 0004 moves the data, 0005 drops the old fields: three
    migrations, because PostgreSQL does not alter a table in the transaction that changed its rows."""

    dependencies = [
        ('planning', '0002_team_goals'),
        ('techtree', '0011_item_dates_from_source'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='buildplan',
            options={'ordering': ['user__username', '-is_active', 'name', 'pk'], 'verbose_name': 'Ausbauplan', 'verbose_name_plural': 'Ausbaupläne'},
        ),
        migrations.AddField(
            model_name='buildplan',
            name='is_active',
            field=models.BooleanField(default=False, help_text='Nach ihm richten sich Startseite und Überblick; höchstens einer.', verbose_name='Aktiver Plan'),
        ),
        migrations.AddField(
            model_name='buildplan',
            name='is_template',
            field=models.BooleanField(default=False, help_text='Alle Mitglieder sehen die Ziele (ohne Planeten und Fortschritt) und können sie übernehmen.', verbose_name='Vorlage'),
        ),
        migrations.AddField(
            model_name='teamgoal',
            name='title',
            field=models.CharField(default='', max_length=100, verbose_name='Titel'),
            preserve_default=False,
        ),
        migrations.AlterField(
            model_name='teamgoal',
            name='note',
            field=models.TextField(blank=True, max_length=1000, verbose_name='Beschreibung'),
        ),
        migrations.CreateModel(
            name='TeamPart',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('order', models.PositiveIntegerField(default=0, verbose_name='Reihenfolge')),
                ('amount', models.PositiveIntegerField(default=1, verbose_name='Anzahl oder Stufe')),
                ('mode', models.CharField(choices=[('each', 'Jeder'), ('some', 'Einige'), ('sum', 'Alle zusammen')], default='each', max_length=4, verbose_name='Für wen')),
                ('wanted', models.PositiveSmallIntegerField(blank=True, help_text='Nur bei „Einige“.', null=True, verbose_name='Wie viele Mitglieder')),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('goal', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='parts', to='planning.teamgoal')),
                ('item', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='techtree.techitem', verbose_name='Was')),
            ],
            options={
                'verbose_name': 'Teil eines Teamziels',
                'verbose_name_plural': 'Teile der Teamziele',
                'ordering': ['order', 'pk'],
            },
        ),
        migrations.AddField(
            model_name='teamassignment',
            name='amount',
            field=models.PositiveIntegerField(blank=True, help_text='Nur bei „Alle zusammen“.', null=True, verbose_name='Zugesagt'),
        ),
        migrations.AddField(
            model_name='teamassignment',
            name='part',
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='assignments', to='planning.teampart'),
        ),
    ]
