"""Validate organization Web Shell settings submitted through the API."""

from swapper import load_model

from openwisp_utils.api.serializers import ValidatedModelSerializer

OrganizationWebshellSettings = load_model("webshell", "OrganizationWebshellSettings")


class OrganizationWebshellSettingsSerializer(ValidatedModelSerializer):
    class Meta:
        model = OrganizationWebshellSettings
        fields = ("organization", "enabled")
        read_only_fields = ("organization",)
