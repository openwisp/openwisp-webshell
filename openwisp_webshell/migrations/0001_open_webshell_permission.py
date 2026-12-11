"""Create the dedicated Web Shell permission on the Command content type."""

import swapper
from django.conf import settings
from django.db import migrations

from . import (
    assign_webshell_permission_to_groups,
    remove_webshell_permission_from_groups,
)


class Migration(migrations.Migration):
    dependencies = [
        # Pin the migration that creates the Command model so the
        # historical model lookup in the data migration always resolves
        # in the supported Controller graph.
        swapper.dependency("connection", "Command", version="0007_command"),
        # Pin the migration that creates the default Operator and
        # Administrator groups, following Controller's own migrations.
        swapper.dependency(
            *swapper.split(settings.AUTH_USER_MODEL),
            version="0004_default_groups",
        ),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [
        migrations.RunPython(
            assign_webshell_permission_to_groups,
            reverse_code=remove_webshell_permission_from_groups,
        ),
    ]
