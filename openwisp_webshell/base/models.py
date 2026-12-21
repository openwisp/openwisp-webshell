"""Extensible organization settings for Web Shell."""

import swapper
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from openwisp_utils.fields import FallbackBooleanChoiceField

from .. import settings as app_settings


class AbstractOrganizationWebshellSettings(models.Model):
    organization = models.OneToOneField(
        swapper.get_model_name("openwisp_users", "Organization"),
        verbose_name=_("organization"),
        related_name="webshell_settings",
        on_delete=models.CASCADE,
        primary_key=True,
    )
    enabled = FallbackBooleanChoiceField(
        verbose_name=_("Web Shell enabled"),
        help_text=_("Whether Web Shell is enabled for this organization."),
        fallback=app_settings.ENABLED,
    )

    class Meta:
        abstract = True
        verbose_name = _("Web Shell settings")
        verbose_name_plural = verbose_name

    def __str__(self):
        return self.organization.name

    def clean(self):
        super().clean()
        if not app_settings.CONFIGURED and self.enabled:
            raise ValidationError(
                {"enabled": _("Web Shell must be configured before it can be enabled.")}
            )
