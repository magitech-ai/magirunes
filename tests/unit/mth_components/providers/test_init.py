"""Unit test for provider packages exports."""

import mth_components.providers.kilo as kilo_pkg


def test_package_exports() -> None:
    """Verifies that provider packages export expected symbols."""
    assert hasattr(kilo_pkg, "KiloProvider")
    assert hasattr(kilo_pkg, "apply")
