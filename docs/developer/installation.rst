Developer Installation Instructions
===================================

.. include:: ../partials/developer-docs.rst

This guide explains how to set up a local development environment for
OpenWISP Web Shell. The test project in ``tests/openwisp2`` integrates Web
Shell with OpenWISP Controller. This setup is intended for development and
testing only.

.. contents:: **Table of contents**:
    :depth: 2
    :local:

Requirements
------------

- Python >= 3.11
- :doc:`OpenWISP Controller (and its dependencies)
  </controller/developer/installation>` >= 1.3.3
- Redis for the development server and browser tests.
- Node.js and npm to run Prettier for the QA check.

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

Return to the repository root before running the QA checks and tests:

.. code-block:: shell

    cd ..

Run QA checks with:

.. code-block:: shell

    ./run-qa-checks

Run tests with (make sure you have the :ref:`selenium dependencies
<selenium_dependencies>` installed locally first):

.. code-block:: shell

    ./runtests

``./runtests`` runs the standard tests with coverage, the browser tests,
and the sample app tests for extensibility. The browser-to-SSH test
requires an additional opt-in, as described below.

To run only the sample app tests:

.. code-block:: shell

    SAMPLE_APP=1 ./runtests --suite --exclude-tag=selenium_tests --no-input

To run a focused Django test, pass its dotted module, class, or method
path to ``./runtests``:

.. code-block:: shell

    ./runtests openwisp_webshell.tests.test_websockets.TestTerminalProtocol --exclude-tag=selenium_tests

Run sample app tests separately because they use different models:

.. code-block:: shell

    SAMPLE_APP=1 ./runtests openwisp2.sample_webshell.tests.TestEnablement --exclude-tag=selenium_tests

The browser-to-SSH end-to-end test is disabled by default. To run it,
start the disposable, loopback-only SSH container with Docker Compose and
opt in:

.. code-block:: shell

    docker compose up -d --build --wait ssh-test
    WEBSHELL_SSH_E2E=1 SELENIUM_HEADLESS=1 ./runtests openwisp_webshell.tests.test_selenium.TestWebShellEndToEnd

The test target listens on port 2222 by default. To use a different port,
set ``WEBSHELL_SSH_PORT`` to the same value for both commands. Its
credentials are for this disposable container only.

Updating JavaScript Dependencies
--------------------------------

Dependabot handles routine JavaScript dependency updates. To update a
dependency manually, install Yarn Classic 1.22.22:

.. code-block:: shell

    npm install --global yarn@1.22.22

Update the dependency version in ``package.json`` and run:

.. code-block:: shell

    yarn install --ignore-scripts
    yarn prepare-assets
    yarn check-assets

Commit the updated ``package.json``, ``yarn.lock`` and terminal assets
together.

Building Distributions
----------------------

The terminal assets and their licenses are included in both the source
distribution and wheel. Building or installing the Python package does not
require Node.js or Yarn.

To build and check distributions from a checkout:

.. code-block:: shell

    python -m build
    twine check dist/*
    python tests/package/check_package_assets.py

.. important::

    If you want to add ``openwisp-webshell`` to an existing Django
    project, then you can take reference from the `test project in
    openwisp-webshell repository
    <https://github.com/openwisp/openwisp-webshell/tree/master/tests/openwisp2>`_.
