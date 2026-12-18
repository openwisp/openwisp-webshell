"""Create Web Shell settings for organizations that predate installation."""

import swapper
from django.conf import settings as django_settings
from django.db import migrations

from . import (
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
        ("webshell", "0001_initial"),
        command_dependency,
        swapper.dependency(
            *swapper.split(django_settings.AUTH_USER_MODEL),
            version="0004_default_groups",
        ),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]
    if swapper.is_swapped("webshell", "OrganizationWebshellSettings"):
        dependencies.append(
            swapper.dependency("webshell", "OrganizationWebshellSettings")
        )

    operations = [
        migrations.RunPython(
            assign_webshell_permission_to_groups, remove_webshell_permission_from_groups
        ),
        migrations.RunPython(
            assign_settings_permissions_to_groups, migrations.RunPython.noop
        ),
        migrations.RunPython(create_settings, migrations.RunPython.noop),
    ]
