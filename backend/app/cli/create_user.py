"""Create an account, whatever the registration mode. The password is asked for, or read from the
NEW_USER_PASSWORD variable, so that it does not end up in the shell history.

python -m app.cli.create_user someone@example.com --admin
"""

import argparse
import getpass
import os

from sqlalchemy.exc import IntegrityError

from app.api.schemas import RegisterIn
from app.cli.common import run_cli
from app.core.security import hash_password
from app.db.repositories import UserRepo
from app.services import Services


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a user account.")
    parser.add_argument("email")
    parser.add_argument("--admin", action="store_true")
    args = parser.parse_args()
    password = os.environ.get("NEW_USER_PASSWORD") or getpass.getpass("Password: ")

    async def run(services: Services) -> int:
        form = RegisterIn(email=args.email, password=password, invite_code=None)
        role = "admin" if args.admin else "user"
        async with services.session_factory() as db:
            try:
                await UserRepo(db).create(form.email, hash_password(form.password), role)
                await db.commit()
            except IntegrityError:
                print("An account with this email already exists.")
                return 1
        print(f"Created {role} {form.email}.")
        return 0

    run_cli(run)


if __name__ == "__main__":
    main()
