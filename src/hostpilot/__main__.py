"""python -m hostpilot [serve|demo]"""

import argparse

import uvicorn

from . import config, demo
from .db import connect


def main() -> None:
    parser = argparse.ArgumentParser(prog="hostpilot")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="start the dashboard on this computer")
    serve.add_argument("--port", type=int, default=8020)
    commands.add_parser("demo", help="fill an empty database with made-up hosts and bookings")
    args = parser.parse_args()

    if args.command == "demo":
        conn = connect()
        try:
            demo.fill(conn)
        except demo.NotEmptyError as error:
            parser.exit(1, f"{error}\n")
        finally:
            conn.close()
        print(f"Demo data written to {config.db_path()}")
    else:
        # No access log: WhatsApp puts the verify token in the address of its first call.
        uvicorn.run(
            "hostpilot.app:create_app",
            factory=True,
            host="127.0.0.1",
            port=args.port,
            access_log=False,
        )


if __name__ == "__main__":
    main()
