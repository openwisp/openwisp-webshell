Extending OpenWISP Web Shell
============================

.. include:: ../partials/developer-docs.rst

One of the core values of the OpenWISP project is :ref:`Software
Reusability <values_software_reusability>`, for this reason *OpenWISP Web
Shell* provides a set of base classes which can be imported, extended and
reused to create derivative apps.

In order to implement your custom version of *OpenWISP Web Shell*, you
need to perform the steps described in this section.

When in doubt, the code in the `test project
<https://github.com/openwisp/openwisp-webshell/tree/master/tests/openwisp2/>`_
and the `sample app
<https://github.com/openwisp/openwisp-webshell/tree/master/tests/openwisp2/sample_webshell/>`_
will serve you as source of truth: just replicate and adapt that code to
get a basic derivative of *OpenWISP Web Shell* working.

.. important::

    If you plan on using a customized version of this module, we suggest
    to start with it since the beginning, because migrating your data from
    the default module to your extended version may be time consuming.

.. contents:: **Table of Contents**:
    :depth: 2
    :local:

1. Initialize your Custom Module
--------------------------------

The first thing you need to do is to create a new django app which will
contain your custom version of *OpenWISP Web Shell*.

A django app is nothing more than a `python package
<https://docs.python.org/3/tutorial/modules.html#packages>`_ (a directory
of python scripts), in the following examples we'll call this django app
``mywebshell``, but you can name it how you want:

.. code-block::

    django-admin startapp mywebshell

Keep in mind that the command mentioned above must be called from a
directory which is available in your `PYTHON_PATH
<https://docs.python.org/3/using/cmdline.html#envvar-PYTHONPATH>`_ so that
you can then import the result into your project.

Now you need to add ``mywebshell`` to ``INSTALLED_APPS`` in your
``settings.py``, ensuring also that ``openwisp_webshell`` has been
removed:

.. code-block:: python

    INSTALLED_APPS = [
        # ... other apps ...
        # 'openwisp_webshell'  <-- comment out or delete this line
        "mywebshell"
    ]

Keep ``mywebshell`` after Django admin and the device admin extensions it
needs to preserve.

For more information about how to work with django projects and django
apps, please refer to the `django documentation
<https://docs.djangoproject.com/en/5.2/intro/tutorial01/>`_.

2. Install ``openwisp-webshell``
--------------------------------

Install (and add to the requirement of your project)
``openwisp-webshell``:

.. code-block::

    pip install openwisp-webshell

3. Add ``EXTENDED_APPS``
------------------------

Add the following to your ``settings.py``:

.. code-block:: python

    EXTENDED_APPS = ["openwisp_webshell"]

If ``EXTENDED_APPS`` already exists, add ``openwisp_webshell`` to the
existing list instead of replacing it.

4. Add ``openwisp_utils.staticfiles.DependencyFinder``
------------------------------------------------------

Add ``openwisp_utils.staticfiles.DependencyFinder`` to
``STATICFILES_FINDERS`` in your ``settings.py``:

.. code-block:: python

    STATICFILES_FINDERS = [
        "django.contrib.staticfiles.finders.FileSystemFinder",
        "django.contrib.staticfiles.finders.AppDirectoriesFinder",
        "openwisp_utils.staticfiles.DependencyFinder",
    ]

5. Add ``openwisp_utils.loaders.DependencyLoader``
--------------------------------------------------

Add ``openwisp_utils.loaders.DependencyLoader`` to ``TEMPLATES`` in your
``settings.py``:

.. code-block:: python

    TEMPLATES = [
        {
            "BACKEND": "django.template.backends.django.DjangoTemplates",
            "OPTIONS": {
                "loaders": [
                    "django.template.loaders.filesystem.Loader",
                    "django.template.loaders.app_directories.Loader",
                    "openwisp_utils.loaders.DependencyLoader",
                ],
                "context_processors": [
                    "django.template.context_processors.debug",
                    "django.template.context_processors.request",
                    "django.contrib.auth.context_processors.auth",
                    "django.contrib.messages.context_processors.messages",
                ],
            },
        }
    ]

6. Inherit the AppConfig Class
------------------------------

Please refer to the following files in the sample app of the test project:

- `sample_webshell/__init__.py
  <https://github.com/openwisp/openwisp-webshell/tree/master/tests/openwisp2/sample_webshell/__init__.py>`_.
- `sample_webshell/apps.py
  <https://github.com/openwisp/openwisp-webshell/tree/master/tests/openwisp2/sample_webshell/apps.py>`_.

You have to replicate and adapt that code in your project.

For more information regarding the concept of ``AppConfig`` please refer
to the `"Applications" section in the django documentation
<https://docs.djangoproject.com/en/5.2/ref/applications/>`_.

7. Create your Custom Models
----------------------------

For the purpose of showing an example, we added a simple "details" field
to the `models of the sample app in the test project
<https://github.com/openwisp/openwisp-webshell/tree/master/tests/openwisp2/sample_webshell/models.py>`_.

You can add fields in a similar way in your ``models.py`` file.

.. note::

    If you have questions about using, extending, or developing models,
    refer to the `"Models" section of the Django documentation
    <https://docs.djangoproject.com/en/5.2/topics/db/models/>`_.

8. Add Swapper Configurations
-----------------------------

Once you have created the models, add the following to your
``settings.py``:

.. code-block:: python

    # Setting models for swapper module
    WEBSHELL_ORGANIZATIONWEBSHELLSETTINGS_MODEL = "mywebshell.OrganizationWebshellSettings"

Substitute ``mywebshell`` with the name you chose in step 1.

9. Create Database Migrations
-----------------------------

Create database migrations:

.. code-block:: shell

    ./manage.py makemigrations

The derivative app also needs an initial data migration to assign default
group permissions and create settings for existing organizations. Adapt
the `sample migration
<https://github.com/openwisp/openwisp-webshell/blob/master/tests/openwisp2/sample_webshell/migrations/0002_initial_data.py>`_
to depend on your app's initial migration. Then apply the migrations:

.. code-block:: shell

    ./manage.py migrate

For more information, refer to the `"Migrations" section in the django
documentation
<https://docs.djangoproject.com/en/5.2/topics/migrations/>`_.

10. Create the Admin
--------------------

Refer to the `admin.py file of the sample app
<https://github.com/openwisp/openwisp-webshell/tree/master/tests/openwisp2/sample_webshell/admin.py>`_.

To introduce changes to the admin, you can do it in two main ways which
are described below.

For more information regarding how the django admin works, or how it can
be customized, please refer to `"The django admin site" section in the
django documentation
<https://docs.djangoproject.com/en/5.2/ref/contrib/admin/>`_.

1. Monkey Patching
~~~~~~~~~~~~~~~~~~

If the changes you need to add are relatively small, you can resort to
monkey patching.

For example:

.. code-block:: python

    from openwisp_webshell.admin import WebshellSettingsInline

    WebshellSettingsInline.fields = ("enabled", "details")

2. Inheriting Admin Classes
~~~~~~~~~~~~~~~~~~~~~~~~~~~

If you need to introduce significant changes and/or you don't want to
resort to monkey patching, subclass ``WebshellSettingsInline`` and replace
the inline in your customized organization admin. Preserve the other
inlines and device admin extensions.

For example, define the custom inline in ``mywebshell/admin.py``:

.. code-block:: python

    from openwisp_webshell.admin import WebshellSettingsInline


    class CustomWebshellSettingsInline(WebshellSettingsInline):
        fields = ("enabled", "details")

Then update the app configuration from step 6 to replace the inline after
the base configuration registers it. Replacing it during admin
autodiscovery is too early: ``WebshellConfig.ready()`` would then add the
base inline alongside your custom inline.

.. code-block:: python

    # mywebshell/apps.py
    import openwisp_webshell.apps


    class MyWebshellConfig(openwisp_webshell.apps.WebshellConfig):
        name = "mywebshell"
        label = "mywebshell"

        def ready(self):
            super().ready()
            from django.contrib import admin
            from swapper import load_model

            from openwisp_webshell.admin import WebshellSettingsInline

            from .admin import CustomWebshellSettingsInline

            organization = load_model("openwisp_users", "Organization")
            if not admin.site.is_registered(organization):
                return
            organization_admin = admin.site._registry[organization]
            inlines = list(organization_admin.inlines)
            if WebshellSettingsInline in inlines:
                index = inlines.index(WebshellSettingsInline)
                inlines[index] = CustomWebshellSettingsInline
                organization_admin.inlines = inlines

The inline is absent when Web Shell is not configured. In that case the
example leaves the organization admin unchanged.

11. Create Root URL Configuration
---------------------------------

Please refer to the `urls.py
<https://github.com/openwisp/openwisp-webshell/tree/master/tests/openwisp2/urls.py>`_
file in the test project.

Configure WebSocket routing as shown in the test project's `routing.py
<https://github.com/openwisp/openwisp-webshell/blob/master/tests/openwisp2/routing.py>`_.
Keep origin validation and the authorization checks when customizing it.

For more information about URL configuration in django, please refer to
the `"URL dispatcher" section in the django documentation
<https://docs.djangoproject.com/en/5.2/topics/http/urls/>`_.

12. Create ``celery.py``
------------------------

Please refer to the `celery.py
<https://github.com/openwisp/openwisp-webshell/tree/master/tests/openwisp2/celery.py>`_
file in the test project.

For more information about the usage of celery in django, please refer to
the `"First steps with Django" section in the celery documentation
<https://docs.celeryproject.org/en/master/django/first-steps-with-django.html>`_.

13. Import the Automated Tests
------------------------------

When developing a custom application based on this module, it's a good
idea to import and run the base tests too, so that you can be sure the
changes you're introducing are not breaking some of the existing features
of *OpenWISP Web Shell*.

In case you need to add breaking changes, you can overwrite the tests
defined in the base classes to test your own behavior.

See the `tests of the sample app
<https://github.com/openwisp/openwisp-webshell/blob/master/tests/openwisp2/sample_webshell/tests.py>`_
to find out how to do this.

You can then run tests with:

.. code-block::

    # the --parallel flag is optional
    ./manage.py test --parallel mywebshell

Substitute ``mywebshell`` with the name you chose in step 1.

For more information about automated tests in django, please refer to
`"Testing in Django"
<https://docs.djangoproject.com/en/5.2/topics/testing/>`_.

Other Base Classes That Can be Inherited and Extended
-----------------------------------------------------

The following steps are not required and are intended for more advanced
customization.

API Views
---------

If you need to customize the behavior of the API views, you may also want
to create your own `serializers
<https://www.django-rest-framework.org/api-guide/serializers/>`_ if
needed.

The API code is stored in `openwisp_webshell.api
<https://github.com/openwisp/openwisp-webshell/blob/master/openwisp_webshell/api/>`_
and is built using `django-rest-framework
<http://openwisp.io/docs/developer/hacking-openwisp-python-django.html#why-django-rest-framework>`_

The API URL helpers accept a custom views module: ``get_api_urls``
(imported from ``openwisp_webshell.api.urls``) and ``get_urls`` (imported
from ``openwisp_webshell.urls``).

The custom views module only needs to define the views you want to
customize: whenever a view is missing, the helper falls back to the
standard view, so there is no need to duplicate the full set of views.
Projects mount the default URLs with the include ``path("",
include("openwisp_webshell.urls"))``. When customizing the API views,
replace that include with the following one (do not add both), so the
custom URLs take precedence:

.. code-block:: python

    from django.urls import include, path

    from openwisp_webshell.urls import get_urls
    from mywebshell.api import views as api_views

    urlpatterns = [
        # ... other urls in your project ...
        path("", include(get_urls(api_views))),
    ]

The views module may define only a subset of the views, for example:

.. code-block:: python

    # in mywebshell/api/views.py
    from openwisp_webshell.api.views import (
        OrganizationWebshellSettingsView as BaseOrganizationWebshellSettingsView,
    )


    class OrganizationWebshellSettingsView(BaseOrganizationWebshellSettingsView):
        pass


    organization_settings = OrganizationWebshellSettingsView.as_view()

The custom views module must use the same attribute names used in
``openwisp_webshell.api.views``.

You can also mount the API URLs using ``get_api_urls``:

.. code-block:: python

    from django.urls import include, path

    from openwisp_webshell.api.urls import get_api_urls
    from mywebshell.api import views as api_views

    urlpatterns = [
        path(
            "api/v1/",
            include(
                (get_api_urls(api_views), "webshell"),
                namespace="webshell",
            ),
        ),
    ]

``get_api_urls`` preserves the URL paths and names, while the ``webshell``
namespace is declared by the caller's ``include``, as shown above.

For more information regarding Django REST Framework API views, please
refer to the `"Generic views" section in the Django REST Framework
documentation
<https://www.django-rest-framework.org/api-guide/generic-views/>`_.
