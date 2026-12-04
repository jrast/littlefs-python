import pytest

from littlefs import LittleFS, LittleFSError
from littlefs.context import UserContext, UserContextFile


def test_user_context_file_requires_existing(tmp_path):
    missing = tmp_path / "missing.bin"

    with pytest.raises(FileNotFoundError):
        UserContextFile(str(missing))


def test_user_context_file_persists_between_mounts(tmp_path):
    block_size = 128
    block_count = 32
    backing = tmp_path / "littlefs.bin"

    ctx = UserContextFile(str(backing), create=True)
    fs = LittleFS(context=ctx, block_size=block_size, block_count=block_count)

    with fs.open("hello.txt", "w") as fh:
        fh.write("hello world")

    with fs.open("data.bin", "wb") as fh:
        fh.write(bytes.fromhex("de ad be ef"))

    fs.unmount()
    ctx.close()

    ctx2 = UserContextFile(str(backing))
    fs2 = LittleFS(context=ctx2, block_size=block_size, block_count=block_count)

    with fs2.open("hello.txt", "r") as fh:
        assert fh.read() == "hello world"

    with fs2.open("data.bin", "rb") as fh:
        assert fh.read() == bytes.fromhex("de ad be ef")

    fs2.unmount()
    ctx2.close()


class ShortReadContext(UserContext):
    """Returns ``short_by`` fewer bytes than requested once ``armed`` is set."""

    def __init__(self, *args, short_by, **kwargs):
        super().__init__(*args, **kwargs)
        self.short_by = short_by
        self.armed = False

    def read(self, cfg, block, off, size):
        data = super().read(cfg, block, off, size)
        if self.armed:
            data = data[: max(0, size - self.short_by)]
        return data


@pytest.mark.parametrize("short_by", [1, 10**9], ids=["nonempty", "empty"])
def test_short_read_raises_io_error(short_by):
    ctx = ShortReadContext(buffsize=128 * 16, short_by=short_by)
    fs = LittleFS(context=ctx, block_size=128, block_count=16, mount=False)
    fs.format()

    ctx.armed = True
    with pytest.raises(LittleFSError) as exc_info:
        fs.mount()
    assert exc_info.value.code == LittleFSError.Error.LFS_ERR_IO


def test_truncated_image_raises_io_error():
    fs = LittleFS(block_size=512, block_count=16)
    with fs.open("f", "wb") as fh:
        fh.write(b"A" * 3000)
    img = bytes(fs.context.buffer)[:3096]

    fs2 = LittleFS(block_size=512, block_count=0, mount=False)
    fs2.context.buffer = bytearray(img)
    fs2.mount()
    with pytest.raises(LittleFSError) as exc_info:
        with fs2.open("f", "rb") as fh:
            fh.read()
    assert exc_info.value.code == LittleFSError.Error.LFS_ERR_IO
