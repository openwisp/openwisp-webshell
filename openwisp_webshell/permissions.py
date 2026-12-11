"""Share Web Shell access checks between the admin and SSH consumer."""


def has_webshell_permission(user, device):
    """Require the same organization scope as changing an active device."""
    if not user.is_authenticated or not user.is_active or not user.is_staff:
        return False
    if not user.has_perm("config.change_device"):
        return False
    if device.is_deactivated() or not device.organization.is_active:
        return False
    return user.is_superuser or user.is_manager(device.organization_id)
