"""Apply the Web Shell initial data to the example model."""

import swapper
from django.conf import settings
from django.db import migrations

from openwisp_webshell.migrations import (
    assign_settings_permissions_to_groups,
    assign_webshell_permission_to_groups,
    create_settings,
    remove_webshell_permission_from_groups,
)

if swapper.is_swapped("connection", "Command"):
    command_dependency = swapper.dependency("connection", "Command")
else:
    command_dependency = swapper.dependency(
        "connection", "Command", version="0007_command"
    )


class Migration(migrations.Migration):
    dependencies = [
        ("sample_webshell", "0001_initial"),
        command_dependency,
        swapper.dependency(
            *swapper.split(settings.AUTH_USER_MODEL), version="0004_default_groups"
        ),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [
        migrations.RunPython(
            assign_webshell_permission_to_groups, remove_webshell_permission_from_groups
        ),
        migrations.RunPython(
            assign_settings_permissions_to_groups, migrations.RunPython.noop
        ),
        migrations.RunPython(create_settings, migrations.RunPython.noop),
    ]
