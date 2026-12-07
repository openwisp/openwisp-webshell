#!/usr/bin/env python
"""Run module tests in-process while forwarding Django test runner options."""

import os
import sys
from pathlib import Path

from django.core.management import execute_from_command_line

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent / "tests"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "openwisp2.settings")
    os.environ["TESTING"] = "1"
    execute_from_command_line([sys.argv[0], "test", "openwisp_webshell", *sys.argv[1:]])
