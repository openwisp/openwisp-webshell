"""Verify commit-aware authorization messages to terminal workers."""

from unittest.mock import AsyncMock, Mock, patch

from django.db import transaction
from django.test import TestCase

from openwisp_controller.connection.tests.utils import CreateConnectionsMixin
from openwisp_webshell import receivers


class TestAuthorizationReceivers(CreateConnectionsMixin, TestCase):
    def setUp(self):
        self.user = self._create_admin()
        self.device = self._create_device()

    def test_user_change_sends_recheck_after_commit(self):
        layer = Mock(group_send=AsyncMock())
        with patch.object(receivers, "get_channel_layer", return_value=layer):
            with self.captureOnCommitCallbacks(execute=True):
                self.user.is_active = False
                self.user.save(update_fields=["is_active"])
                layer.group_send.assert_not_awaited()
            layer.group_send.assert_awaited_once_with(
                receivers.user_group(self.user.pk), {"type": "authorization.changed"}
            )

    def test_rollback_does_not_send_recheck(self):
        layer = Mock(group_send=AsyncMock())
        with patch.object(receivers, "get_channel_layer", return_value=layer):
            with self.captureOnCommitCallbacks(execute=True):
                with self.assertRaises(RuntimeError):
                    with transaction.atomic():
                        self.user.is_active = False
                        self.user.save(update_fields=["is_active"])
                        raise RuntimeError("Roll back the account change")
            layer.group_send.assert_not_awaited()
        self.user.refresh_from_db()
        self.assertEqual(self.user.is_active, True)

    def test_device_update_targets_only_its_terminals(self):
        layer = Mock(group_send=AsyncMock())
        with patch.object(receivers, "get_channel_layer", return_value=layer):
            with self.captureOnCommitCallbacks(execute=True):
                self.device.name = "Updated device"
                self.device.save(update_fields=["name"])
            layer.group_send.assert_awaited_once_with(
                receivers.device_group(self.device.pk),
                {"type": "authorization.changed"},
            )

    def test_channel_layer_failure_does_not_prevent_revocation(self):
        layer = Mock(group_send=AsyncMock(side_effect=RuntimeError("broker secret")))
        with (
            patch.object(receivers, "get_channel_layer", return_value=layer),
            patch.object(receivers.logger, "warning") as warning,
        ):
            with self.captureOnCommitCallbacks(execute=True):
                self.user.is_active = False
                self.user.save(update_fields=["is_active"])
            warning.assert_called_once_with(
                "Could not send access change to Web Shell sessions"
            )
        self.user.refresh_from_db()
        self.assertEqual(self.user.is_active, False)

    def test_receivers_are_registered_once(self):
        layer = Mock(group_send=AsyncMock())
        receivers.register_authorization_receivers()
        with patch.object(receivers, "get_channel_layer", return_value=layer):
            with self.captureOnCommitCallbacks(execute=True):
                self.user.save(update_fields=["is_active"])
            layer.group_send.assert_awaited_once()
