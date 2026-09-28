import pytest

from voice_plane.config import Settings


@pytest.fixture
def settings():
    return Settings(
        _env_file=None,
        demo_access_code="test-code-long-enough",
        internal_secret="test-internal-secret-long-enough-32",
    )
