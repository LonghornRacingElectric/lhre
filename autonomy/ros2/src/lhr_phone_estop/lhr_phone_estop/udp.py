"""One non-blocking UDP socket on localhost, read into the checker."""

import socket

LOCALHOST = '127.0.0.1'
# At most this many packets between two polls, so a flood cannot hold the loop.
MAX_PACKETS = 64
# Larger than any datagram, so a long one is never cut to a correct length.
RECEIVE_BYTES = 65535


def open_socket(port: int) -> socket.socket:
    """Bind port on localhost only. Port 0 picks a free one."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind((LOCALHOST, port))
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    return sock


def receive(sock: socket.socket):
    """Return (data, source), or None if nothing waits."""
    while True:
        try:
            return sock.recvfrom(RECEIVE_BYTES)
        except ConnectionResetError:
            continue  # Windows only: an earlier reply found nobody
        except BlockingIOError:
            return None


def pump(sock: socket.socket, checker, clock_ns) -> int:
    """Give at most MAX_PACKETS waiting packets to checker and send its replies."""
    for count in range(MAX_PACKETS):
        received = receive(sock)
        if received is None:
            return count
        data, source = received
        reply = checker.handle(data, source, clock_ns())
        if reply is not None:
            try:
                sock.sendto(reply, source)
            except OSError:
                pass  # a lost reply is a lost packet: the age limit covers it
    return MAX_PACKETS
