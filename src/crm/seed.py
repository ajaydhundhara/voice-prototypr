"""Seed the development database: `python -m crm.seed` (task 1.5).

Creates the pilot workspace, ATS HomeKraft, with an admin and a salesperson, and a second,
synthetic workspace whose only member is the same admin, so isolation can be tried by hand.
Passwords come from the developer's `.env`; nothing is printed but the result. Running it again
leaves existing workspaces alone.
"""

import asyncio
import sys

from pydantic_settings import BaseSettings, SettingsConfigDict

from .clock import SystemClock
from .db import create_engine, sessionmaker
from .identity.passwords import MIN_LENGTH
from .identity.workspaces import NewMember, create_workspace, tenant_id_by_slug
from .settings import Settings, SettingsError


class SeedSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CRM_SEED_", env_file=".env", extra="ignore")

    admin_email: str = ""
    admin_password: str = ""
    salesperson_email: str = ""
    salesperson_password: str = ""

    def missing(self) -> list[str]:
        missing = [f"CRM_SEED_{k.upper()}" for k, v in self.model_dump().items() if not v]
        for key in ("admin_password", "salesperson_password"):
            value = getattr(self, key)
            if value and len(value) < MIN_LENGTH:
                missing.append(f"CRM_SEED_{key.upper()} (at least {MIN_LENGTH} characters)")
        return missing


WORKSPACES = [
    ("ATS HomeKraft", "ats-homekraft", True),
    ("Synthetic isolation workspace", "synthetic-isolation", False),
]


async def seed(settings: Settings, seeds: SeedSettings) -> list[str]:
    engine = create_engine(settings)
    sessions = sessionmaker(engine)
    clock = SystemClock()
    results = []
    try:
        for name, slug, with_salesperson in WORKSPACES:
            async with sessions() as db, db.begin():
                if await tenant_id_by_slug(db, slug):
                    results.append(f"{slug}: already there")
                    continue
                members = [
                    NewMember(
                        email=seeds.admin_email,
                        name="Admin",
                        roles=["admin", "approver", "content_editor"],
                        password=seeds.admin_password,
                    )
                ]
                if with_salesperson:
                    members.append(
                        NewMember(
                            email=seeds.salesperson_email,
                            name="Salesperson",
                            roles=["salesperson"],
                            password=seeds.salesperson_password,
                        )
                    )
                await create_workspace(
                    db,
                    now=clock.now(),
                    name=name,
                    slug=slug,
                    timezone="Asia/Kolkata",
                    members=members,
                    password_hashing=settings.password_hashing,
                )
                results.append(f"{slug}: created with {len(members)} member(s)")
    finally:
        await engine.dispose()
    return results


def main() -> None:
    try:
        settings = Settings().require()
    except SettingsError as error:
        sys.exit(str(error))
    seeds = SeedSettings()
    if missing := seeds.missing():
        sys.exit("seed settings missing or invalid: " + ", ".join(missing))
    for line in asyncio.run(seed(settings, seeds)):
        print(line)


if __name__ == "__main__":
    main()
