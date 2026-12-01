from django.db import migrations


def create_locations(apps, schema_editor):
    Location = apps.get_model("warehouse", "Location")
    for row in range(1, 6):
        for col in "ABCDE":
            Location.objects.get_or_create(
                code=f"{col}{row}", defaults={"column": col, "row": row, "is_transfer_point": col == "A" and row == 1}
            )


class Migration(migrations.Migration):
    dependencies = [("warehouse", "0001_initial")]
    operations = [migrations.RunPython(create_locations, migrations.RunPython.noop)]
