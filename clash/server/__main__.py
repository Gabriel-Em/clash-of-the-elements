import argparse
import asyncio
import contextlib
import logging
import ssl
from pathlib import Path

from clash.protocol import DEFAULT_PORT
from clash.server.app import load_server_certificate, run_server
from clash.server.database import DEFAULT_DATABASE, DatabaseTooNew


async def run(host: str, port: int, database: Path, tls: ssl.SSLContext | None) -> None:
    async with run_server(host, port, database, tls=tls) as server:
        print(f"Listening on {'wss' if tls else 'ws'}://{host}:{port}. Press Ctrl+C to stop.", flush=True)
        await server.serve_forever()


def main():
    parser = argparse.ArgumentParser(prog="python -m clash.server", description="Runs the game server.")
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on (default: %(default)s, this computer)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="default: %(default)s")
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE, help="default: %(default)s")
    parser.add_argument("--certificate", type=Path, help="encrypts the connections, together with --key")
    parser.add_argument("--key", type=Path, help="the private key of the certificate")
    arguments = parser.parse_args()
    if bool(arguments.certificate) != bool(arguments.key):
        parser.error("--certificate and --key are needed together")
    tls = None
    if arguments.certificate:
        try:
            tls = load_server_certificate(arguments.certificate, arguments.key)
        except OSError as error:
            parser.error(f"can't use {arguments.certificate} with {arguments.key}: {error}")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not tls and arguments.host not in ("127.0.0.1", "::1", "localhost"):
        logging.warning("Without --certificate and --key, passwords cross the network unencrypted.")
    try:
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(run(arguments.host, arguments.port, arguments.database, tls))
    except DatabaseTooNew as error:
        parser.error(f"can't use {arguments.database}: {error}")


if __name__ == "__main__":
    main()
