"""Task 1.5: `python -m crm.seed` creates the development workspaces once."""

from crm import testing
from crm.seed import SeedSettings, seed


def seeds(**values) -> SeedSettings:
    return SeedSettings(_env_file=None, **values)


def test_seed_settings_name_what_is_missing():
    assert seeds().missing() == [
        "CRM_SEED_ADMIN_EMAIL",
        "CRM_SEED_ADMIN_PASSWORD",
        "CRM_SEED_SALESPERSON_EMAIL",
        "CRM_SEED_SALESPERSON_PASSWORD",
    ]
    short = seeds(
        admin_email="a@x.test",
        admin_password="short",
        salesperson_email="s@x.test",
        salesperson_password="long enough password",
    )
    assert short.missing() == ["CRM_SEED_ADMIN_PASSWORD (at least 12 characters)"]


async def test_seed_creates_both_workspaces_once(crm):
    values = seeds(
        admin_email="admin@seed.test",
        admin_password="seed admin password",
        salesperson_email="sales@seed.test",
        salesperson_password="seed sales password",
    )
    settings = testing.settings_for_tests(stream_listen=False)
    assert await seed(settings, values) == [
        "ats-homekraft: created with 2 member(s)",
        "synthetic-isolation: created with 1 member(s)",
    ]
    assert await seed(settings, values) == [
        "ats-homekraft: already there",
        "synthetic-isolation: already there",
    ]
