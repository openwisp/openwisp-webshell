"""Extend the Web Shell organization settings model."""

import swapper
from django.db import models

from openwisp_webshell.base.models import AbstractOrganizationWebshellSettings


class OrganizationWebshellSettings(AbstractOrganizationWebshellSettings):
    details = models.CharField(max_length=255, blank=True)

    class Meta(AbstractOrganizationWebshellSettings.Meta):
        abstract = False
        swappable = swapper.swappable_setting(
            "webshell", "OrganizationWebshellSettings"
        )
