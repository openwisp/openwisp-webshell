"""Configure the example Web Shell derivative."""

from openwisp_webshell.apps import WebshellConfig


class SampleWebshellConfig(WebshellConfig):
    name = "openwisp2.sample_webshell"
    label = "sample_webshell"
    verbose_name = "Web Shell (custom)"


del WebshellConfig
