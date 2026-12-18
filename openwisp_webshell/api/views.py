"""Expose settings only for organizations managed by the requester."""

from rest_framework import generics
from rest_framework.generics import get_object_or_404
from swapper import load_model

from openwisp_controller.mixins import ProtectedAPIMixin

from .serializers import OrganizationWebshellSettingsSerializer

OrganizationWebshellSettings = load_model("webshell", "OrganizationWebshellSettings")


class OrganizationWebshellSettingsView(
    ProtectedAPIMixin, generics.RetrieveUpdateAPIView
):
    serializer_class = OrganizationWebshellSettingsSerializer
    queryset = OrganizationWebshellSettings.objects.all()

    def get_object(self):
        obj = get_object_or_404(
            self.get_queryset(), organization_id=self.kwargs["organization_pk"]
        )
        self.check_object_permissions(self.request, obj)
        return obj


organization_settings = OrganizationWebshellSettingsView.as_view()
