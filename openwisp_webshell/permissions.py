"""Share Web Shell access checks between the admin and SSH consumer."""

from swapper import load_model

Command = load_model("connection", "Command")


def has_webshell_permission(user, device):
    if not user.is_active:
        return False
    # The dedicated permission is attached to the Command content type,
    # so the app label follows the swappable Command model. It is separate
    # from the command permission and from the organization command policy.
    if not user.has_perm(f"{Command._meta.app_label}.open_webshell"):
        return False
    if device.is_deactivated() or not device.organization.is_active:
        return False
    if not (user.is_superuser or user.is_manager(device.organization_id)):
        return False
    return True
