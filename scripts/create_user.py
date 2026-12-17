"""Create an SEO Connect account from the command line (use it for the first admin).

    python scripts/create_user.py --admin
    python scripts/create_user.py --email priya@example.com --name "Priya S."

The password is asked for twice and never echoed. A running server picks the account up straight away.
After that, admins add accounts from the Users page.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from seo_connect.accounts import AccountError, UserStore  # noqa: E402
from seo_connect.config import Settings  # noqa: E402
from seo_connect.db import connect  # noqa: E402

USERS_FILE = ROOT / "data" / "users.json"


def main() -> int:
    parser = argparse.ArgumentParser(description="Create an SEO Connect account.")
    parser.add_argument("--email")
    parser.add_argument("--name")
    parser.add_argument("--admin", action="store_true", help="give the account admin rights (can manage users)")
    args = parser.parse_args()

    email = args.email or input("Email: ").strip()
    name = args.name or input("Full name: ").strip()
    password = getpass.getpass("Password (8+ characters, a letter and a number): ")
    if password != getpass.getpass("Repeat password: "):
        print("Passwords don't match.", file=sys.stderr)
        return 1
    try:
        db = connect(Settings.from_env(ROOT / ".env"))  # PostgreSQL when DB_HOST is set, else data/users.json
        user = UserStore(USERS_FILE, table=db.table("users") if db else None).create(email=email, name=name, password=password,
                                            role="admin" if args.admin else "member", created_by="command line")
    except AccountError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Created account for {user['email']} with role(s): {', '.join(user['roles'])}. Sign in at http://127.0.0.1:8000")
    return 0


if __name__ == "__main__":
    sys.exit(main())
