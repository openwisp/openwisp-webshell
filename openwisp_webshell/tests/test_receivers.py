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
        self.layer = Mock(group_send=AsyncMock())
        patcher = patch.object(receivers, "get_channel_layer", return_value=self.layer)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _disable_user(self):
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])

    def test_user_change_sends_recheck_after_commit(self):
        with self.captureOnCommitCallbacks(execute=True):
            self._disable_user()
            self.layer.group_send.assert_not_awaited()
        self.layer.group_send.assert_awaited_once_with(
            receivers.user_group(self.user.pk), {"type": "authorization.changed"}
        )

    def test_rollback_does_not_send_recheck(self):
        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(RuntimeError):
                with transaction.atomic():
                    self._disable_user()
                    raise RuntimeError("Roll back the account change")
        self.layer.group_send.assert_not_awaited()
        self.user.refresh_from_db()
        self.assertEqual(self.user.is_active, True)

    def test_device_update_targets_only_its_terminals(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.device.name = "Updated device"
            self.device.save(update_fields=["name"])
        self.layer.group_send.assert_awaited_once_with(
            receivers.device_group(self.device.pk),
            {"type": "authorization.changed"},
        )

    def test_channel_layer_failure_does_not_prevent_revocation(self):
        self.layer.group_send.side_effect = RuntimeError("broker secret")
        with patch.object(receivers.logger, "warning") as warning:
            with self.captureOnCommitCallbacks(execute=True):
                self._disable_user()
            warning.assert_called_once_with(
                "Could not send access change to Web Shell sessions"
            )
        self.user.refresh_from_db()
        self.assertEqual(self.user.is_active, False)

    def test_receivers_are_registered_once(self):
        receivers.register_authorization_receivers()
        with self.captureOnCommitCallbacks(execute=True):
            self.user.save(update_fields=["is_active"])
        self.layer.group_send.assert_awaited_once()
