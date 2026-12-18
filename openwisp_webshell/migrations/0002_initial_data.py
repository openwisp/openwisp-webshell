"""Create Web Shell settings for organizations that predate installation."""

import swapper
from django.conf import settings as django_settings
from django.db import migrations

from . import (
    assign_settings_permissions_to_groups,
    assign_webshell_permission_to_groups,
    remove_webshell_permission_from_groups,
)

if swapper.is_swapped("connection", "Command"):
    command_dependency = swapper.dependency("connection", "Command")
else:
    command_dependency = swapper.dependency(
        "connection", "Command", version="0007_command"
    )


def create_settings(apps, schema_editor):
    organization = apps.get_model(
        swapper.get_model_name("openwisp_users", "Organization")
    )
    settings = apps.get_model(
        swapper.get_model_name("webshell", "OrganizationWebshellSettings")
    )
    alias = schema_editor.connection.alias
    existing = settings.objects.using(alias).values_list("organization_id", flat=True)
    organizations = organization.objects.using(alias).exclude(pk__in=existing)
    batch = []
    for organization_id in organizations.values_list("pk", flat=True).iterator():
        batch.append(settings(organization_id=organization_id, enabled=None))
        if len(batch) == 500:
            settings.objects.using(alias).bulk_create(batch)
            batch.clear()
    if batch:
        settings.objects.using(alias).bulk_create(batch)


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
