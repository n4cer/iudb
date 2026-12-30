import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('planning', '0004_fill_team_parts'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='teamassignment',
            name='teamassignment_unique',
        ),
        migrations.RemoveField(
            model_name='teamassignment',
            name='goal',
        ),
        migrations.AlterField(
            model_name='teamassignment',
            name='part',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='assignments', to='planning.teampart'),
        ),
        migrations.AddConstraint(
            model_name='teamassignment',
            constraint=models.UniqueConstraint(fields=('part', 'user'), name='teamassignment_part_unique'),
        ),
        migrations.RemoveField(
            model_name='teamgoal',
            name='item',
        ),
        migrations.RemoveField(
            model_name='teamgoal',
            name='amount',
        ),
        migrations.RemoveField(
            model_name='teamgoal',
            name='wanted',
        ),
    ]
