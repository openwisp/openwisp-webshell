"""Share Web Shell access checks between the admin and SSH consumer."""

from swapper import load_model

Command = load_model("connection", "Command")


def has_webshell_permission(user, device):
    if not user.is_active:
        return False
    if not user.has_perm(f"{Command._meta.app_label}.add_command"):
        return False
    if device.is_deactivated() or not device.organization.is_active:
        return False
    return user.is_superuser or user.is_manager(device.organization_id)
