from django.core.validators import MinValueValidator
from django.db import migrations, models

from apps.courses.models import new_join_id


def keep_existing_ids(apps, schema_editor):
    course = apps.get_model("courses", "Course")
    course.objects.using(schema_editor.connection.alias).update(
        join_id=models.functions.Cast("pk", output_field=models.CharField(max_length=32)),
    )


class Migration(migrations.Migration):
    dependencies = [("courses", "0017_course_join_key")]
    operations = [
        migrations.AddField(
            model_name="course", name="join_id",
            field=models.CharField(max_length=32, null=True, editable=False),
        ),
        migrations.RunPython(keep_existing_ids, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="course", name="join_id",
            field=models.CharField(max_length=32, default=new_join_id, unique=True, editable=False),
        ),
        migrations.AddField(
            model_name="course", name="capacity",
            field=models.PositiveIntegerField(null=True, blank=True, editable=False, validators=[MinValueValidator(1)]),
        ),
        migrations.AddConstraint(
            model_name="course",
            constraint=models.CheckConstraint(condition=models.Q(capacity__gte=1), name="course_capacity_positive"),
        ),
    ]
