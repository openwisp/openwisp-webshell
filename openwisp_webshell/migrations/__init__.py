"""Database migrations for Web Shell models as they are introduced."""

import swapper


def _get_swapped_model(apps, app_name, model_name):
    model_path = swapper.get_model_name(app_name, model_name)
    app_label, model = swapper.split(model_path)
    return apps.get_model(app_label, model)


def _get_or_create_webshell_permission(apps):
    Command = _get_swapped_model(apps, "connection", "Command")
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    content_type, _ = ContentType.objects.get_or_create(
        app_label=Command._meta.app_label,
        model=Command._meta.model_name,
    )
    permission, _ = Permission.objects.get_or_create(
        content_type=content_type,
        codename="open_webshell",
        defaults={"name": "Can open web shell"},
    )
    return permission


def assign_webshell_permission_to_groups(apps, schema_editor):
    permission = _get_or_create_webshell_permission(apps)
    Group = _get_swapped_model(apps, "openwisp_users", "Group")
    # The migration dependencies order this after the Command model and
    # the default groups migrations in the supported graph. Skip a missing
    # group instead of failing, following the Controller and Users data
    # migration helpers for installations without the default groups.
    for group_name in ("Administrator", "Operator"):
        try:
            group = Group.objects.get(name=group_name)
        except Group.DoesNotExist:
            continue
        group.permissions.add(permission)


def remove_webshell_permission_from_groups(apps, schema_editor):
    Command = _get_swapped_model(apps, "connection", "Command")
    Permission = apps.get_model("auth", "Permission")
    try:
        permission = Permission.objects.get(
            content_type__app_label=Command._meta.app_label,
            content_type__model=Command._meta.model_name,
            codename="open_webshell",
        )
    except Permission.DoesNotExist:
        return
    Group = _get_swapped_model(apps, "openwisp_users", "Group")
    for group_name in ("Administrator", "Operator"):
        try:
            group = Group.objects.get(name=group_name)
        except Group.DoesNotExist:
            continue
        group.permissions.remove(permission)
    permission.delete()
