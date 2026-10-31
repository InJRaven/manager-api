import argparse
import getpass
import sys

from core.database import SessionLocal, init_db
from core.models import User
from core.notifications import init_default_notification_settings
from core.security import hash_password


def create_user_command(args):
    init_db()
    db = SessionLocal()
    try:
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
        if role not in ("owner", "operator", "viewer"):
            print("Lỗi: Role phải là một trong các giá trị: owner, operator, viewer")
            sys.exit(1)

        user = User(
            username=username,
            password_hash=hash_password(password),
            role=role,
            is_active=True,
        )
        db.add(user)
        db.commit()
        print(f"✅ Tạo thành công người dùng '{username}' với vai trò '{role}'!")
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description="CLI Quản trị vhps-canva-admin-api")
    subparsers = parser.add_subparsers(dest="command", required=True)

    create_user_parser = subparsers.add_parser("create-user", help="Tạo người dùng mới")
    create_user_parser.add_argument("--username", "-u", type=str, help="Tên đăng nhập")
    create_user_parser.add_argument("--password", "-p", type=str, help="Mật khẩu")
    create_user_parser.add_argument(
        "--role", "-r", type=str, default="owner", choices=["owner", "operator", "viewer"], help="Vai trò người dùng"
    )

    args = parser.parse_args()
    if args.command == "create-user":
        create_user_command(args)


if __name__ == "__main__":
    main()
