"""Check whether the current environment delivers loop wakeups."""

import asyncio
import socket
import sys
import threading


def socket_probe() -> None:
    left, right = socket.socketpair()
    with left, right:
        left.settimeout(1)
        if right.send(b"x") != 1 or left.recv(1) != b"x":
            raise RuntimeError("socketpair did not deliver byte")


async def callback_probe() -> None:
    loop = asyncio.get_running_loop()
    future: asyncio.Future[int] = loop.create_future()
    ready = threading.Event()

    def work() -> None:
        if ready.wait(2):
            _ = loop.call_soon_threadsafe(future.set_result, 42)

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    _ = loop.call_soon(ready.set)
    if await future != 42:
        raise RuntimeError("unexpected callback result")
    worker.join(1)


async def executor_probe() -> None:
    if await asyncio.to_thread(int, "42") != 42:
        raise RuntimeError("unexpected executor result")


def main() -> None:
    match sys.argv[1:]:
        case ["socket"]:
            socket_probe()
        case ["callback"]:
            asyncio.run(callback_probe())
        case ["executor"]:
            asyncio.run(executor_probe())
        case _:
            raise SystemExit("select socket, callback, or executor")


if __name__ == "__main__":
    main()
