"""Start the API in a container: `python -m app.serve`.

Private networks may route IPv4, IPv6 or both. `uvicorn --host ::` listens on IPv6 only (asyncio
sets IPV6_V6ONLY), so the socket is opened here, for both families.

There is one worker on purpose: login throttling and the turn-in-progress guard live in memory.
"""

import os
import socket

import uvicorn


def listen(port: int) -> socket.socket:
    if socket.has_dualstack_ipv6():
        return socket.create_server(
            ("::", port), family=socket.AF_INET6, dualstack_ipv6=True, backlog=2048
        )
    return socket.create_server(("0.0.0.0", port), backlog=2048)  # noqa: S104


def main() -> None:
    config = uvicorn.Config(
        "app.main:create_app",
        factory=True,
        # X-Forwarded-For is not trusted: a caller can write anything in it, and the address is
        # what sign-in throttling counts on. CLIENT_IP_HEADER names the header to read instead.
        proxy_headers=False,
        timeout_graceful_shutdown=20,
    )
    uvicorn.Server(config).run(sockets=[listen(int(os.environ.get("PORT", "8000")))])


if __name__ == "__main__":
    main()
