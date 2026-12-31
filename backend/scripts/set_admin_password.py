"""Create the admin account, or reset its password and role.

Usage: python -m scripts.set_admin_password

The email comes from ADMIN_SEED_EMAIL (default
admin@vanguardiafinancial.com). The new password comes from
ADMIN_SEED_PASSWORD. If ADMIN_SEED_PASSWORD is not set, a random password is
generated and printed once.

If the account exists, its password is replaced and it is set to
ACTIVE / SUPER_ADMIN / verified. If it does not exist, it is created with two
accounts (demo and real), the same way registration does.
"""
import asyncio
import os
import secrets
from decimal import Decimal

from sqlalchemy import func, select

from app.core.security import hash_password
from app.database.session import AsyncSessionLocal
from app.models.enums import AccountType, UserRole, UserStatus
from app.models.user import User
from app.services.account_service import create_account


def _check_password(password: str) -> None:
    if len(password) < 8:
        raise SystemExit("Password must be at least 8 characters.")
    if not any(c.isupper() for c in password):
        raise SystemExit("Password must contain at least one uppercase letter.")
    if not any(c.isdigit() for c in password):
        raise SystemExit("Password must contain at least one number.")


async def main() -> None:
    email = os.environ.get("ADMIN_SEED_EMAIL", "admin@vanguardiafinancial.com").strip().lower()
    password = os.environ.get("ADMIN_SEED_PASSWORD", "").strip()
    if not password:
        password = secrets.token_urlsafe(18)
        print(f"ADMIN_SEED_PASSWORD is not set. Generated password (shown once): {password}")
    _check_password(password)

    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(func.lower(User.email) == email))).scalar_one_or_none()
        if user is None:
            username = "admin"
            taken = (await db.execute(select(User).where(User.username == username))).scalar_one_or_none()
            if taken is not None:
                username = "admin2"
            user = User(
                email=email,
                username=username,
                password_hash=hash_password(password),
                full_name="Platform Administrator",
                status=UserStatus.ACTIVE,
                role=UserRole.SUPER_ADMIN,
                is_verified=True,
            )
            db.add(user)
            await db.flush()
            await create_account(db, user.id, AccountType.DEMO, initial_balance=Decimal(0))
            await create_account(db, user.id, AccountType.REAL, initial_balance=Decimal(0))
            print(f"Created admin user: {email} (username: {username})")
        else:
            user.password_hash = hash_password(password)
            user.role = UserRole.SUPER_ADMIN
            user.status = UserStatus.ACTIVE
            user.is_verified = True
            print(f"Updated existing account to active super admin: {email} (username: {user.username})")
        await db.commit()
        print(f"Admin ready. Log in with: {email}")


if __name__ == "__main__":
    asyncio.run(main())
