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
    if not (user.is_superuser or user.is_manager(device.organization_id)):
        return False
    # A Web Shell gives an unrestricted shell, so the organization must
    # allow custom commands. Allowing only predefined commands, such as
    # reboot, is not enough. Superuser status does not override this
    # organization command policy.
    allowed_commands = Command.get_org_allowed_commands(
        organization_id=device.organization_id
    )
    return "custom" in dict(allowed_commands)
