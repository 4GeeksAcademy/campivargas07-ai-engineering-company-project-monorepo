"""Seed the access demo in an explicitly configured isolated environment."""

import os

from sqlmodel import Session

from app.database import get_db_engine
from app.domains.access.seed import seed_demo_data


def main() -> None:
    password = os.environ.get("BRASALAND_DEMO_PASSWORD")
    if not password:
        raise RuntimeError("BRASALAND_DEMO_PASSWORD is required")
    with Session(get_db_engine()) as session:
        seed_demo_data(session, password)
        session.commit()


if __name__ == "__main__":
    main()
