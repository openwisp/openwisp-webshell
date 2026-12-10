OpenWISP Web Shell
==================

OpenWISP Web Shell provides an interactive SSH terminal in the OpenWISP
admin.

.. warning::

    This build is not ready for production devices. Controller's
    preliminary SSH probe accepts unknown host keys, so a device that
    impersonates a managed device could receive the stored SSH password
    during that probe. Do not enable Web Shell on production devices until
    Controller provides an approved SSH host identity enrollment and probe
    policy.

.. seealso::

    **Source code**: `github.com/openwisp/openwisp-webshell
    <https://github.com/openwisp/openwisp-webshell>`_.

.. toctree::
    :caption: Web Shell User Docs
    :maxdepth: 1

    user/intro

.. toctree::
    :caption: Web Shell Developer Docs
    :maxdepth: 2

    developer/index
