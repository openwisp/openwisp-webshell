import asyncio
import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db import transaction
from django.db.models.signals import m2m_changed, post_delete, post_save
from swapper import load_model

User = get_user_model()
Device = load_model("config", "Device")
Organization = load_model("openwisp_users", "Organization")
OrganizationWebshellSettings = load_model("webshell", "OrganizationWebshellSettings")
AUTHORIZATION_GROUP = "webshell.authorization"
# A stalled broker must not hang the transaction commit callback that
# registered this send. The deadline bounds only this notification.
AUTHORIZATION_GROUP_SEND_TIMEOUT = 2
logger = logging.getLogger(__name__)


def user_group(user_id):
    return f"webshell.user.{user_id}"


def device_group(device_id):
    return f"webshell.device.{device_id}"


def schedule_authorization_recheck(group, using):
    def send():
        # Channel messages are hints, not authority. Periodic checks also cover
        # lost messages and writes which bypass Django's model signals.
        try:
            layer = get_channel_layer()
            if layer is not None:
                async_to_sync(_send_authorization_recheck)(layer, group)
        except Exception:
            # A channel layer failure must not undo the administrator's change.
            logger.warning("Could not send access change to Web Shell sessions")

    transaction.on_commit(send, using=using)


def access_changed(sender, instance, using, raw=False, **kwargs):
    if raw:
        return
    if sender is User:
        group = user_group(instance.pk)
    elif sender is Device:
        group = device_group(instance.pk)
    else:
        # Membership, ownership and group changes can affect several users.
        # Broadcast a recheck rather than maintaining a second access index.
        group = AUTHORIZATION_GROUP
    schedule_authorization_recheck(group, using)


def permissions_changed(action, using, **kwargs):
    if action in ("post_add", "post_remove", "post_clear"):
        schedule_authorization_recheck(AUTHORIZATION_GROUP, using)


def create_organization_settings(sender, instance, created, raw, using, **kwargs):
    if created and not raw:
        OrganizationWebshellSettings.objects.using(using).get_or_create(
            organization_id=instance.pk
        )


def register_authorization_receivers():
    """Schedule rechecks after account, device, organization or permission changes.

    Messages are sent after commit so active terminal sessions check the updated permissions.
    """
    models = (
        User,
        Device,
        Organization,
        load_model("openwisp_users", "OrganizationUser"),
        load_model("openwisp_users", "OrganizationOwner"),
        OrganizationWebshellSettings,
    )
    for model in models:
        for signal, name in ((post_save, "saved"), (post_delete, "deleted")):
            signal.connect(
                access_changed,
                sender=model,
                dispatch_uid=f"webshell.access.{model._meta.label_lower}.{name}",
            )
    for model in (Group, Permission):
        post_delete.connect(
            access_changed,
            sender=model,
            dispatch_uid=f"webshell.access.{model._meta.label_lower}.deleted",
        )
    for field in (User.groups, User.user_permissions, Group.permissions):
        m2m_changed.connect(
            permissions_changed,
            sender=field.through,
            dispatch_uid=f"webshell.access.{field.through._meta.label_lower}",
        )


async def _send_authorization_recheck(layer, group):
    async with asyncio.timeout(AUTHORIZATION_GROUP_SEND_TIMEOUT):
        await layer.group_send(group, {"type": "authorization.changed"})
