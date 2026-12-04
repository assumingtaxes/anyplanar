import pytest

from anyplanar.geometry.clearance import ClearanceProfile

# Placeholder-shaped profile for unit tests (NOT the measured P1S numbers; those live in data/).
@pytest.fixture
def toy_profile():
    return ClearanceProfile(((0, 0), (0.5, 0), (2.0, 1.5), (2.01, 2.5), (8, 2.5), (8.01, 4.0), (20, 4.0)))
