import asyncio
import sys
from pathlib import Path

from sqlalchemy import text

from app.db.session import engine

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


async def run_migrations() -> None:
    sql_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    async with engine.begin() as conn:
        for sql_file in sql_files:
            sql_text = sql_file.read_text(encoding="utf-8")
            await conn.execute(text(sql_text))


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run_migrations())
    print("Migrations applied successfully.")
