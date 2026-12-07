"""OpenWISP Web Shell package metadata."""

# The OpenWISP releaser detects and updates this tuple.
VERSION = (0, 1, 0, "alpha")


def get_version():
    """Expose a PEP 440 version without importing Django during builds."""
    version = ".".join(str(part) for part in VERSION[:3])
    if VERSION[3] != "final":
        revision = 0
        if len(VERSION) > 4:
            revision = VERSION[4]
        version = f"{version}{VERSION[3][0]}{revision}"
    return version


__version__ = get_version()
