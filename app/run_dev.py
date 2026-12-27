"""Cross-platform Uvicorn launcher that forces SelectorEventLoop on Windows for psycopg async."""

import asyncio
import selectors
import sys

import uvicorn


def main() -> None:
    config = uvicorn.Config("app.main:app", host="127.0.0.1", port=8000, log_level="info")
    server = uvicorn.Server(config)
    if sys.platform == "win32":
        asyncio.run(
            server.serve(),
            loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
        )
    else:
        server.run()


if __name__ == "__main__":
    main()
