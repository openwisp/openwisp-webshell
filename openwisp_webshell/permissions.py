"""Share Web Shell access checks between the admin and SSH consumer."""

from swapper import load_model

from . import settings as app_settings

Command = load_model("connection", "Command")
OrganizationWebshellSettings = load_model("webshell", "OrganizationWebshellSettings")


def has_webshell_permission(user, device):
    if not app_settings.CONFIGURED:
        return False
    org_settings = getattr(device.organization, "webshell_settings", None)
    if org_settings is None:
        org_settings = OrganizationWebshellSettings(organization=device.organization)
    if not org_settings.enabled:
        return False
    if not user.is_active:
        return False
    # The dedicated permission is attached to the Command content type,
    # so the app label follows the swappable Command model.
    if not user.has_perm(f"{Command._meta.app_label}.open_webshell"):
        return False
    if device.is_deactivated() or not device.organization.is_active:
        return False
    if not (user.is_superuser or user.is_manager(device.organization_id)):
        return False
    # An interactive shell permits arbitrary commands. Even superusers must
    # respect the organization's custom-command policy, as Controller does.
    return "custom" in dict(
        Command.get_org_allowed_commands(organization_id=device.organization_id)
    )
