"""Swappable Web Shell organization settings model."""

import swapper

from .base.models import AbstractOrganizationWebshellSettings


class OrganizationWebshellSettings(AbstractOrganizationWebshellSettings):
    class Meta(AbstractOrganizationWebshellSettings.Meta):
        abstract = False
        swappable = swapper.swappable_setting(
            "webshell", "OrganizationWebshellSettings"
        )
