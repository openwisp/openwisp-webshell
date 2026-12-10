openwisp-webshell
=================

.. image:: https://github.com/openwisp/openwisp-webshell/actions/workflows/ci.yml/badge.svg
    :target: https://github.com/openwisp/openwisp-webshell/actions/workflows/ci.yml

.. image:: https://coveralls.io/repos/openwisp/openwisp-webshell/badge.svg
    :target: https://coveralls.io/r/openwisp/openwisp-webshell

.. image:: https://img.shields.io/librariesio/release/github/openwisp/openwisp-webshell
    :target: https://libraries.io/github/openwisp/openwisp-webshell#repository_dependencies
    :alt: Dependency monitoring

.. image:: https://img.shields.io/gitter/room/nwjs/nw.js.svg?style=flat-square
    :target: https://gitter.im/openwisp/general
    :alt: support chat

.. image:: https://badge.fury.io/py/openwisp-webshell.svg
    :target: https://badge.fury.io/py/openwisp-webshell
    :alt: Pypi Version

.. image:: https://pepy.tech/badge/openwisp-webshell
    :target: https://pepy.tech/project/openwisp-webshell
    :alt: Downloads

.. image:: https://img.shields.io/badge/code%20style-black-000000.svg
    :target: https://pypi.org/project/black/
    :alt: code style: black

----

**Need a quick overview?** `Try the OpenWISP Demo
<https://openwisp.org/demo.html>`_.

**Want to help OpenWISP?** `Find out how to help us grow here
<http://openwisp.io/docs/general/help-us.html>`_.

----

OpenWISP Web Shell adds an interactive SSH terminal to the OpenWISP admin.

.. warning::

    **This build is not ready for production devices.** Controller's
    preliminary SSH probe accepts unknown host keys, so a device that
    impersonates a managed device could receive the stored SSH password
    during that probe. The host key check on the later terminal connection
    does not protect credentials already sent. Do not enable Web Shell on
    production devices until Controller provides an approved SSH host
    identity enrollment and probe policy.

Documentation
-------------

- `Usage documentation <https://openwisp.io/docs/stable/webshell/>`_
- `Developer documentation
  <https://openwisp.io/docs/stable/webshell/developer/>`_

Contributing
------------

Please refer to the `OpenWISP contributing guidelines
<https://openwisp.io/docs/developer/contributing.html>`_.

Changelog
---------

See `CHANGES <CHANGES.rst>`_.

License
-------

See LICENSE.

Support
-------

See `OpenWISP Support Channels <http://openwisp.org/support.html>`_.
