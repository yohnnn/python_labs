"""Создаёт локальные тестовые секреты, не перезаписывая существующий файл."""

import os
import secrets


def main() -> None:
    names = ("STUDENT_TOKEN", "OTHER_STUDENT_TOKEN", "TEACHER_TOKEN", "OTHER_TEACHER_TOKEN")
    fd = os.open(".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        print(f"POSTGRES_PASSWORD={secrets.token_hex(24)}", file=file)
        for name in names:
            print(f"{name}={secrets.token_hex(24)}", file=file)
    print("Тестовые секреты записаны в .env. Не публикуйте файл.")


if __name__ == "__main__":
    main()
