"""Create the example organization settings model."""

import django.db.models.deletion
import swapper
from django.db import migrations, models

import openwisp_utils.fields
from openwisp_webshell import settings as app_settings


class Migration(migrations.Migration):
    initial = True
    dependencies = [swapper.dependency("openwisp_users", "Organization")]

    operations = [
        migrations.CreateModel(
            name="OrganizationWebshellSettings",
            fields=[
                (
                    "organization",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        primary_key=True,
                        related_name="webshell_settings",
                        serialize=False,
                        to=swapper.get_model_name("openwisp_users", "Organization"),
                        verbose_name="organization",
                    ),
                ),
                (
                    "enabled",
                    openwisp_utils.fields.FallbackBooleanChoiceField(
                        blank=True,
                        default=None,
                        fallback=app_settings.ENABLED,
                        help_text="Whether Web Shell is enabled for this organization.",
                        null=True,
                        verbose_name="Web Shell enabled",
                    ),
                ),
                ("details", models.CharField(blank=True, max_length=255)),
            ],
            options={
                "verbose_name": "Web Shell settings",
                "verbose_name_plural": "Web Shell settings",
                "swappable": swapper.swappable_setting(
                    "webshell", "OrganizationWebshellSettings"
                ),
            },
        )
    ]
