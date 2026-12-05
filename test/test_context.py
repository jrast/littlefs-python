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


class FailingContext(UserContext):
    """Raises ``exc`` from the callback named ``fail_in`` once ``armed`` is set."""

    def __init__(self, *args, fail_in, exc, **kwargs):
        super().__init__(*args, **kwargs)
        self.fail_in = fail_in
        self.exc = exc
        self.armed = False

    def _maybe_fail(self, name):
        if self.armed and name == self.fail_in:
            raise self.exc

    def read(self, cfg, block, off, size):
        self._maybe_fail("read")
        return super().read(cfg, block, off, size)

    def prog(self, cfg, block, off, data):
        self._maybe_fail("prog")
        return super().prog(cfg, block, off, data)

    def erase(self, cfg, block):
        self._maybe_fail("erase")
        return super().erase(cfg, block)

    def sync(self, cfg):
        self._maybe_fail("sync")
        return super().sync(cfg)


def _write_file(fs):
    with fs.open("f", "wb") as fh:
        fh.write(b"A" * 1000)


@pytest.mark.filterwarnings("error::pytest.PytestUnraisableExceptionWarning")
@pytest.mark.parametrize("fail_in", ["read", "prog", "erase", "sync"])
def test_callback_exception_raises_io_error_with_cause(fail_in):
    exc = OSError("disk unplugged")
    ctx = FailingContext(buffsize=128 * 16, fail_in=fail_in, exc=exc)
    fs = LittleFS(context=ctx, block_size=128, block_count=16)

    ctx.armed = True
    with pytest.raises(LittleFSError) as exc_info:
        _write_file(fs)
        fs.remove("f")
    assert exc_info.value.code == LittleFSError.Error.LFS_ERR_IO
    assert exc_info.value.__cause__ is exc

    # The stored exception is cleared, so later operations are unaffected.
    ctx.armed = False
    fs.unmount()
    fs.mount()
    fs.listdir("/")


def test_callback_keyboard_interrupt_propagates():
    ctx = FailingContext(buffsize=128 * 16, fail_in="read", exc=KeyboardInterrupt())
    fs = LittleFS(context=ctx, block_size=128, block_count=16, mount=False)
    fs.format()

    ctx.armed = True
    with pytest.raises(KeyboardInterrupt):
        fs.mount()


@pytest.mark.filterwarnings("error::pytest.PytestUnraisableExceptionWarning")
def test_read_returning_none_raises_io_error():
    class NoneReadContext(UserContext):
        def read(self, cfg, block, off, size):
            return None

    fs = LittleFS(context=NoneReadContext(buffsize=128 * 16), block_size=128, block_count=16, mount=False)
    with pytest.raises(LittleFSError) as exc_info:
        fs.mount()
    assert exc_info.value.code == LittleFSError.Error.LFS_ERR_IO
    assert isinstance(exc_info.value.__cause__, TypeError)


@pytest.mark.filterwarnings("error::pytest.PytestUnraisableExceptionWarning")
def test_callbacks_returning_none_succeed():
    class NoneReturnContext(UserContext):
        def prog(self, cfg, block, off, data):
            super().prog(cfg, block, off, data)

        def erase(self, cfg, block):
            super().erase(cfg, block)

        def sync(self, cfg):
            super().sync(cfg)

    fs = LittleFS(context=NoneReturnContext(buffsize=128 * 16), block_size=128, block_count=16)
    _write_file(fs)
    with fs.open("f", "rb") as fh:
        assert fh.read() == b"A" * 1000


@pytest.mark.parametrize("failure", ["exception", "short_read"])
def test_constructor_does_not_format_on_io_error(failure):
    image = LittleFS(block_size=128, block_count=16)
    _write_file(image)
    image.unmount()
    original = bytes(image.context.buffer)

    if failure == "exception":
        ctx = FailingContext(buffer=bytearray(original), fail_in="read", exc=OSError("disk unplugged"))
    else:
        ctx = ShortReadContext(buffer=bytearray(original), short_by=1)
    # Fail only the first read: later reads succeed, so if the constructor fell
    # back to format() it would erase the image.
    read = ctx.read

    def fail_first_read(*args):
        ctx.armed = True
        try:
            return read(*args)
        finally:
            ctx.read = read
            ctx.armed = False

    ctx.read = fail_first_read

    with pytest.raises(LittleFSError) as exc_info:
        LittleFS(context=ctx, block_size=128, block_count=16)
    assert exc_info.value.code == LittleFSError.Error.LFS_ERR_IO
    assert bytes(ctx.buffer) == original

    # Once the device reads correctly again, the original contents are intact.
    fs = LittleFS(context=ctx, block_size=128, block_count=16)
    with fs.open("f", "rb") as fh:
        assert fh.read() == b"A" * 1000


@pytest.mark.parametrize("buffering", [0, -1], ids=["unbuffered", "buffered"])
def test_file_marked_closed_when_close_fails(buffering):
    exc = OSError("disk unplugged")
    ctx = FailingContext(buffsize=128 * 16, fail_in="sync", exc=exc)
    fs = LittleFS(context=ctx, block_size=128, block_count=16)

    fh = fs.open("f", "wb", buffering=buffering)
    fh.write(b"A" * 1000)
    ctx.armed = True
    with pytest.raises(LittleFSError) as exc_info:
        fh.close()
    assert exc_info.value.__cause__ is exc
    assert fh.closed

    # A second close must not touch the handle littlefs already released.
    ctx.armed = False
    fh.close()
    fs.unmount()
