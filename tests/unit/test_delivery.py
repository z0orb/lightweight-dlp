import asyncio

import pytest

from ldlp.web.delivery import FileDelivery, content_disposition, media_type


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Song.mp3", "attachment; filename=\"Song.mp3\"; filename*=UTF-8''Song.mp3"),
        (
            "Tönë 5s.mp3",
            "attachment; filename=\"Tone 5s.mp3\"; filename*=UTF-8''T%C3%B6n%C3%AB%205s.mp3",
        ),
        (
            "日本語.opus",
            'attachment; filename="download.opus"; '
            "filename*=UTF-8''%E6%97%A5%E6%9C%AC%E8%AA%9E.opus",
        ),
        (
            'a"b\\c%d.m4a',
            "attachment; filename=\"a_b_c_d.m4a\"; filename*=UTF-8''a%22b%5Cc%25d.m4a",
        ),
        ("x\ny.mp3", "attachment; filename=\"x_y.mp3\"; filename*=UTF-8''x%0Ay.mp3"),
        ("😀", "attachment; filename=\"download\"; filename*=UTF-8''%F0%9F%98%80"),
    ],
)
def test_content_disposition(name, expected):
    assert content_disposition(name) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("a.mp3", "audio/mpeg"),
        ("a.M4A", "audio/mp4"),
        ("a.opus", "audio/ogg"),
        ("a.flac", "audio/flac"),
        ("a.wav", "audio/wav"),
        ("a.mp4", "video/mp4"),
        ("a.mkv", "video/x-matroska"),
        ("a.webm", "video/webm"),
        ("a.xyz", "application/octet-stream"),
        ("noext", "application/octet-stream"),
    ],
)
def test_media_type(name, expected):
    assert media_type(name) == expected


class Client:
    """ASGI receive/send pair; optionally disconnects after a number of body chunks."""

    def __init__(self, disconnect_after: int | None = None) -> None:
        self.messages: list[dict] = []
        self.disconnect_after = disconnect_after
        self.gone = asyncio.Event()
        self.done = asyncio.Event()

    async def receive(self) -> dict:
        waiter = asyncio.ensure_future(self.gone.wait())
        finished = asyncio.ensure_future(self.done.wait())
        await asyncio.wait({waiter, finished}, return_when=asyncio.FIRST_COMPLETED)
        waiter.cancel()
        finished.cancel()
        return {"type": "http.disconnect"}

    async def send(self, message: dict) -> None:
        self.messages.append(message)
        bodies = [m for m in self.messages if m["type"] == "http.response.body"]
        if self.disconnect_after is not None and len(bodies) >= self.disconnect_after:
            self.gone.set()
        if message["type"] == "http.response.body" and not message.get("more_body"):
            self.done.set()
        await asyncio.sleep(0)

    @property
    def body(self) -> bytes:
        return b"".join(m.get("body", b"") for m in self.messages[1:])

    @property
    def headers(self) -> dict[str, str]:
        return {k.decode(): v.decode() for k, v in self.messages[0]["headers"]}


def deliver(path, client: Client, method: str = "GET", chunk_size: int = 4) -> list[str]:
    completed: list[str] = []
    response = FileDelivery(path, "Tönë.mp3", lambda: completed.append("done"), chunk_size)
    scope = {"type": "http", "method": method}
    asyncio.run(response(scope, client.receive, client.send))
    return completed


def test_whole_file_is_sent_and_reported(tmp_path):
    path = tmp_path / "f.mp3"
    path.write_bytes(b"0123456789")
    client = Client()
    assert deliver(path, client) == ["done"]
    assert client.body == b"0123456789"
    assert client.messages[0]["status"] == 200
    assert client.headers["content-length"] == "10"
    assert client.headers["content-type"] == "audio/mpeg"
    assert client.headers["accept-ranges"] == "none"
    assert client.headers["content-disposition"].startswith('attachment; filename="Tone.mp3"')


def test_disconnect_mid_transfer_is_not_delivered(tmp_path):
    path = tmp_path / "f.mp3"
    path.write_bytes(b"x" * 400)
    client = Client(disconnect_after=2)
    assert deliver(path, client) == []
    assert len(client.body) < 400  # stopped early instead of reading the rest


def test_head_request_is_not_delivered(tmp_path):
    path = tmp_path / "f.mp3"
    path.write_bytes(b"0123456789")
    client = Client()
    assert deliver(path, client, method="HEAD") == []
    assert client.headers["content-length"] == "10"
    assert client.body == b""
