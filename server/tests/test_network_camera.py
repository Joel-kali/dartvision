"""NetworkCamera against a TCP server that speaks exactly the firmware's MJPEG framing."""

import asyncio

import cv2
import httpx
import numpy as np
import pytest

from app.cameras import CameraConfig, NetworkCamera

BOUNDARY = b"dartcamframe"


def jpeg(value: int) -> bytes:
    img = np.full((120, 160, 3), value, np.uint8)
    return cv2.imencode(".jpg", img)[1].tobytes()


async def serve_stream(reader, writer, frames: int, drop_after: int | None):
    await reader.readuntil(b"\r\n\r\n")
    writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: multipart/x-mixed-replace;boundary=dartcamframe\r\n"
                 b"Transfer-Encoding: chunked\r\n\r\n")
    for i in range(frames):
        jpg = jpeg(40 + i * 10)
        part = (b"\r\n--" + BOUNDARY + b"\r\n" +
                f"Content-Type: image/jpeg\r\nContent-Length: {len(jpg)}\r\nX-Timestamp: {i}\r\n\r\n".encode() + jpg)
        # send in awkward chunk sizes to exercise the parser
        for k in range(0, len(part), 700):
            chunk = part[k:k + 700]
            writer.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
            await writer.drain()
        await asyncio.sleep(0.03)
        if drop_after is not None and i + 1 >= drop_after:
            writer.close()
            return
    writer.write(b"0\r\n\r\n")
    await writer.drain()
    writer.close()


@pytest.mark.asyncio
async def test_reads_frames_and_reconnects():
    connections = []

    async def handler(reader, writer):
        connections.append(1)
        await serve_stream(reader, writer, frames=5, drop_after=3 if len(connections) == 1 else None)

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with httpx.AsyncClient() as client:
        cam = NetworkCamera(CameraConfig(id="a", name="A", url="http://127.0.0.1",
                                         stream_url=f"http://127.0.0.1:{port}/stream"), client)
        cam.start()
        try:
            frames = await cam.next_frames(3, 0, timeout=5)
            assert len(frames) == 3
            assert frames[0].image.shape == (120, 160, 3)
            assert abs(int(frames[0].image.mean()) - 40) <= 2
            # first connection is dropped after 3 frames -> camera reconnects by itself
            more = await cam.next_frames(2, frames[-1].seq, timeout=6)
            assert len(more) == 2
            assert len(connections) >= 2
            assert cam.reconnects >= 1
        finally:
            await cam.stop()
            server.close()
            await server.wait_closed()


def test_default_stream_url():
    assert CameraConfig(id="a", name="A", url="192.168.178.50").effective_stream_url == "http://192.168.178.50:81/stream"
    assert CameraConfig(id="a", name="A", url="http://10.0.0.5/").control_url == "http://10.0.0.5"
