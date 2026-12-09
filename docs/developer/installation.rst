Developer Installation Instructions
===================================

.. include:: ../partials/developer-docs.rst

This guide sets up the local development project in ``tests/openwisp2``.
That project integrates Web Shell with OpenWISP Controller for development
and testing. It is not production configuration.

.. warning::

    Do not use this build with production devices. Controller's
    preliminary SSH probe currently accepts unknown host keys. The
    optional ``OPENWISP_WEBSHELL_KNOWN_HOSTS_FILE`` setting checks only
    the later AsyncSSH connection and cannot protect credentials sent
    during the preliminary probe. Production use requires an approved
    Controller host-identity enrollment and probe policy.

.. contents:: **Table of contents**:
    :depth: 2
    :local:

Requirements
------------

- Python >= 3.11
- :doc:`OpenWISP Controller (and its dependencies)
  </controller/developer/installation>` >= 1.3.3
- Redis for the development server and browser tests.
- Node.js, npm, and Yarn Classic 1.22.22 to prepare terminal assets.
  Prettier is required by the QA check.

Install Dependencies
--------------------

Install spatialite and sqlite:

.. code-block:: shell

    sudo apt-get install sqlite3 libsqlite3-dev openssl libssl-dev
    sudo apt-get install gdal-bin libproj-dev libgeos-dev libspatialite-dev libsqlite3-mod-spatialite

    # For running E2E Selenium tests
    sudo apt install chromium

Installing for Development
--------------------------

Fork the `openwisp-webshell repository
<https://github.com/openwisp/openwisp-webshell>`_ on GitHub, then clone
your fork. Replace ``YOUR_GITHUB_USERNAME`` with your GitHub username:

.. code-block:: shell

    git clone git@github.com:YOUR_GITHUB_USERNAME/openwisp-webshell.git

Navigate into the cloned repository:

.. code-block:: shell

    cd openwisp-webshell/

Launch Redis:

.. code-block:: shell

    docker compose up -d redis

Setup and activate a virtual-environment:

.. code-block:: shell

    python -m venv env
    source env/bin/activate

Make sure that your base python packages are up to date before moving to
the next step:

.. code-block:: shell

    pip install -U pip wheel setuptools

Install development dependencies:

.. code-block:: shell

    pip install -e .
    pip install -r requirements-test.txt
    sudo npm install -g prettier
    npm install --global yarn@1.22.22
    yarn install --frozen-lockfile

Install WebDriver for Chromium for your browser version from
https://chromedriver.chromium.org/home and Extract ``chromedriver`` to one
of directories from your ``$PATH`` (example: ``~/.local/bin/``).

Create database:

.. code-block:: shell

    cd tests/
    ./manage.py migrate
    ./manage.py createsuperuser

Launch development server:

.. code-block:: shell

    ./manage.py runserver 0.0.0.0:8000

You can access the admin interface at ``http://127.0.0.1:8000/admin/``.

Run celery and celery-beat with the following commands (separate terminal
windows are needed):

.. code-block:: shell

    # (cd tests)
    celery -A openwisp2 worker -l info
    celery -A openwisp2 beat -l info

Run QA checks with:

.. code-block:: shell

    ./run-qa-checks

Run tests with (make sure you have the :ref:`selenium dependencies
<selenium_dependencies>` installed locally first):

.. code-block:: shell

    ./runtests

This runs the standard tests with coverage, then the browser tests. The
browser-to-SSH test requires an additional opt-in, as described below.

To run a focused Django test, pass its dotted module, class, or method
path to ``./runtests``:

.. code-block:: shell

    ./runtests openwisp_webshell.tests.test_terminal.TestTerminalProtocol --exclude-tag=selenium_tests

The browser-to-SSH end-to-end test is disabled by default. To run it,
start the disposable, loopback-only SSH container with Docker Compose and
opt in:

.. code-block:: shell

    docker compose up -d --build --wait ssh-test
    WEBSHELL_SSH_E2E=1 SELENIUM_HEADLESS=1 ./runtests openwisp_webshell.tests.test_selenium.TestWebShellEndToEnd

The test target listens on port 2222 by default. To use a different port,
set ``WEBSHELL_SSH_PORT`` to the same value for both commands. Its
credentials are for this disposable container only.

Build distributions
-------------------

Yarn's ``package.json`` and ``yarn.lock`` control the terminal
dependencies. Dependabot checks them through its ``npm`` ecosystem
configuration. Keep version updates there instead of committing library
files. The ``staticAssets`` mapping in ``package.json`` lists the browser
files and licenses that releases must contain.

Before building from a checkout, prepare the release assets:

.. code-block:: shell

    yarn install --frozen-lockfile
    yarn prepare-assets
    python -m build
    twine check dist/*
    python tests/package/check_package_assets.py

Asset preparation copies only the listed files into
``openwisp_webshell/static/webshell/vendor/``. This generated directory is
ignored by Git. Builds fail if a required asset is missing or differs from
the installed Yarn dependency. After dependency updates, run preparation
again before building.

Both the source distribution and wheel include the libraries and licenses.
A wheel built from the source distribution does not require Node.js, Yarn,
or network access when its Python build requirements are already
installed. Users installing the published Python package do not need Yarn
and can use Django's normal ``collectstatic`` command.

.. important::

    If you want to add ``openwisp-webshell`` to an existing Django
    project, then you can take reference from the `test project in
    openwisp-webshell repository
    <https://github.com/openwisp/openwisp-webshell/tree/master/tests/openwisp2>`_.
