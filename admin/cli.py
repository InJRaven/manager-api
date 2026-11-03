import argparse
import getpass
import sys

from sqlalchemy import create_engine, inspect, select, text

from core.database import SessionLocal, engine, init_db
from core.models import Base, Role, Shop, User
from core.notifications import init_default_notification_settings
from core.rbac import SUPER_ADMIN_ROLE, seed_rbac
from core.security import hash_password


def create_user_command(args):
    init_db()
    db = SessionLocal()
    try:
        seed_rbac(db)
        init_default_notification_settings(db)

        username = args.username or input("Nhập tên đăng nhập (username): ").strip()
        if not username:
            print("Lỗi: username không được để trống!")
            sys.exit(1)

        existing = db.query(User).filter(User.username == username).first()
        if existing:
            print(f"Lỗi: Người dùng '{username}' đã tồn tại!")
            sys.exit(1)

        password = args.password
        if not password:
            password = getpass.getpass("Nhập mật khẩu (password): ").strip()
            confirm = getpass.getpass("Xác nhận lại mật khẩu: ").strip()
            if password != confirm:
                print("Lỗi: Mật khẩu xác nhận không khớp!")
                sys.exit(1)

        if len(password) < 6:
            print("Lỗi: Mật khẩu phải có tối thiểu 6 ký tự!")
            sys.exit(1)

        role = args.role
        roles = [r.code for r in db.query(Role).order_by(Role.id)]
        if role not in roles:
            print(f"Lỗi: Role phải là một trong các giá trị: {', '.join(roles)}")
            sys.exit(1)

        shop_id = None
        if role != SUPER_ADMIN_ROLE:
            shops = {s.code: s for s in db.query(Shop).filter(Shop.is_active.is_(True))}
            shop = shops.get((args.shop or "").upper())
            if not shop:
                print(f"Lỗi: Role '{role}' cần --shop, một trong: {', '.join(shops)}")
                sys.exit(1)
            shop_id = shop.id

        user = User(
            username=username,
            password_hash=hash_password(password),
            role=role,
            shop_id=shop_id,
            is_active=True,
        )
        db.add(user)
        db.commit()
        print(f"✅ Tạo thành công người dùng '{username}' với vai trò '{role}'!")
    finally:
        db.close()


# Tables copied from the old SQLite file, parents first. Sessions and other
# short-lived rows are not copied (everyone simply logs in again).
COPY_TABLES = [
    "users",
    "audit_logs",
    "canva_events",
    "event_cursor",
    "notification_settings",
    "telegram_links",
    "health_state",
]
CLEAR_FIRST = ["sessions", "telegram_link_codes", "login_attempts"]


def copy_from_sqlite_command(args):
    """One-off: copy data from the old SQLite admin.db into DATABASE_URL (PostgreSQL)."""
    if engine.dialect.name == "sqlite":
        print("Lỗi: DATABASE_URL chưa trỏ tới PostgreSQL.")
        sys.exit(1)

    init_db()
    db = SessionLocal()
    try:
        seed_rbac(db)
        if db.query(User.id).first() and not args.force:
            print("Lỗi: Database đích đã có tài khoản. Thêm --force nếu muốn chép đè.")
            sys.exit(1)
    finally:
        db.close()

    source = create_engine(f"sqlite:///{args.source}")
    source_inspector = inspect(source)
    source_tables = set(source_inspector.get_table_names())
    tables = {t.name: t for t in Base.metadata.sorted_tables}

    with source.connect() as src, engine.begin() as dst:
        for name in CLEAR_FIRST + list(reversed(COPY_TABLES)):
            dst.execute(tables[name].delete())
        for name in COPY_TABLES:
            if name not in source_tables:
                continue
            table = tables[name]
            src_cols = {c["name"] for c in source_inspector.get_columns(name)}
            # Selecting through the model table converts SQLite text/ints to
            # proper datetimes/booleans before they reach PostgreSQL.
            cols = [c for c in table.columns if c.name in src_cols]
            rows = [dict(r) for r in src.execute(select(*cols)).mappings()]
            if rows:
                dst.execute(table.insert(), rows)
            pk_cols = list(table.primary_key.columns)
            if len(pk_cols) == 1 and pk_cols[0].type.python_type is int:
                pk = pk_cols[0].name
                # Keep serial ids ahead of the copied rows.
                dst.execute(
                    text(
                        f"SELECT setval(pg_get_serial_sequence('{name}', '{pk}'), "
                        f"COALESCE((SELECT MAX({pk}) FROM {name}), 0) + 1, false)"
                    )
                )
            print(f"  {name}: {len(rows)} dòng")
    print("✅ Đã chép xong. Tài khoản cũ giữ nguyên role; gán shop cho từng tài khoản trong trang Quản lý tài khoản.")


def main():
    parser = argparse.ArgumentParser(description="CLI Quản trị vhps-canva-admin-api")
    subparsers = parser.add_subparsers(dest="command", required=True)

    create_user_parser = subparsers.add_parser("create-user", help="Tạo người dùng mới")
    create_user_parser.add_argument("--username", "-u", type=str, help="Tên đăng nhập")
    create_user_parser.add_argument("--password", "-p", type=str, help="Mật khẩu")
    create_user_parser.add_argument(
        "--role", "-r", type=str, default=SUPER_ADMIN_ROLE,
        help="Vai trò: owner (Admin chính), shop_owner, operator, viewer",
    )
    create_user_parser.add_argument("--shop", "-s", type=str, help="Mã shop (TU, HA...) — bắt buộc trừ role owner")

    copy_parser = subparsers.add_parser("copy-from-sqlite", help="Chép dữ liệu từ admin.db (SQLite) sang PostgreSQL")
    copy_parser.add_argument("source", help="Đường dẫn file SQLite cũ, ví dụ data/admin.db")
    copy_parser.add_argument("--force", action="store_true", help="Chép đè khi database đích đã có dữ liệu")

    args = parser.parse_args()
    if args.command == "create-user":
        create_user_command(args)
    elif args.command == "copy-from-sqlite":
        copy_from_sqlite_command(args)


if __name__ == "__main__":
    main()
