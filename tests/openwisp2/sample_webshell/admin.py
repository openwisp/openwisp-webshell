"""Expose the example field in the organization admin inline."""

from openwisp_webshell.admin import WebshellSettingsInline

WebshellSettingsInline.fields = ("enabled", "details")
