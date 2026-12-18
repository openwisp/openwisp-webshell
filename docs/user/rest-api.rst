REST API Reference
==================

.. contents:: **Table of contents**:
    :depth: 1
    :local:

.. _webshell_live_documentation:

Live Documentation
------------------

The general live API documentation, following the OpenAPI specification,
is available at ``/api/v1/docs/``.

.. _webshell_browsable_web_interface:

Browsable Web Interface
-----------------------

Open an endpoint directly in the browser to use the Django REST Framework
browsable API interface.

Authentication
--------------

See openwisp-users: :ref:`authenticating with the user token
<authenticating_rest_api>`.

When browsing the API via the :ref:`webshell_live_documentation` or the
:ref:`webshell_browsable_web_interface`, you can also use session
authentication by logging in to the Django admin.

.. _webshell_list_endpoints:

List of Endpoints
-----------------

Organization Settings
~~~~~~~~~~~~~~~~~~~~~

.. code-block:: text

    GET /api/v1/webshell/organization/<organization-uuid>/settings/
    PUT /api/v1/webshell/organization/<organization-uuid>/settings/
    PATCH /api/v1/webshell/organization/<organization-uuid>/settings/

To enable Web Shell, send the following JSON payload using ``PUT`` or
``PATCH``:

.. code-block:: json

    {
        "enabled": true
    }
