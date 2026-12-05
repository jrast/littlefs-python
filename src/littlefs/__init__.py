import io
import warnings
from typing import TYPE_CHECKING, List, Tuple, Iterator, IO, Union, Optional

try:
    from importlib_metadata import version, PackageNotFoundError
except ImportError:
    from importlib.metadata import version, PackageNotFoundError


from . import errors, lfs
from .lfs import (
    __LFS_DISK_VERSION__,
    __LFS_VERSION__,
    LFSConfig,
    LFSFilesystem,
    LFSFile,
    LFSDirectory,
    LFSFileFlag,
    LFSStat,
    LFSFSStat,
)
from .errors import LittleFSError

__all__ = [
    "FileHandle",
    "LFSConfig",
    "LFSDirectory",
    "LFSFSStat",
    "LFSFile",
    "LFSFileFlag",
    "LFSFilesystem",
    "LFSStat",
    "LittleFS",
    "LittleFSError",
    "LittleFSPath",
    "UserContext",
    "UserContextFile",
    "UserContextWinDisk",
    "__LFS_DISK_VERSION__",
    "__LFS_VERSION__",
    "errors",
    "lfs",
]


try:
    __version__ = version("littlefs-python")
except PackageNotFoundError:
    # Package not installed
    pass

from .context import UserContext, UserContextFile, UserContextWinDisk

if TYPE_CHECKING:
    from .lfs import LFSStat
    from .path import LittleFSPath


def __getattr__(name: str):
    # ``littlefs.path`` needs the optional ``pathlib-abc`` dependency, so it is
    # imported lazily: ``import littlefs`` must keep working without it.
    if name == "LittleFSPath":
        from .path import LittleFSPath

        return LittleFSPath
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class LittleFS:
    """Littlefs file system"""

    def __init__(
        self,
        context: Optional["UserContext"] = None,
        mount=True,
        filename_encoding: Optional[str] = None,
        **kwargs,
    ) -> None:
        """
        Parameters
        ----------
        filename_encoding : Optional[str]
            Encoding used to encode/decode filenames passed to and returned by
            the filesystem. littlefs stores names as opaque byte strings, so this
            is a free choice. Defaults to :data:`littlefs.lfs.FILENAME_ENCODING`
            (``"utf-8"``). Set this when reading an image whose names were written
            with a different encoding (e.g. ``"latin-1"`` or ``"shift-jis"``).

            Note that littlefs's ``name_max`` limit is measured in *encoded
            bytes*, not characters. With a multi-byte encoding such as UTF-8, a
            single non-ASCII character consumes 2-4 bytes, so a name can exceed
            ``name_max`` (default 255) well before it looks long.
        """
        self.filename_encoding = filename_encoding or lfs.FILENAME_ENCODING
        self.cfg = lfs.LFSConfig(context=context, **kwargs)
        self.fs = lfs.LFSFilesystem()

        if mount:
            try:
                self.mount()
            except errors.LittleFSError as e:
                # An I/O error means the device couldn't be read, so it may
                # still hold a valid filesystem; formatting would erase it.
                if e.code == errors.LittleFSError.Error.LFS_ERR_IO:
                    raise
                self.format()
                self.mount()

    @property
    def block_count(self) -> int:
        return self.fs.block_count

    @property
    def used_block_count(self) -> int:
        return lfs.fs_size(self.fs)

    @property
    def context(self) -> "UserContext":
        """User context of the file system"""
        return self.cfg.user_context

    @property
    def root(self) -> "LittleFSPath":
        """The filesystem root (``/``) as a :class:`littlefs.path.LittleFSPath`.

        This is the entry point to the ``pathlib``-style API; every path derived
        from it stays bound to this filesystem::

            (fs.root / "logs").mkdir()
            (fs.root / "logs" / "boot.txt").write_text("ready\\n")

        Requires Python 3.9 or later; see :mod:`littlefs.path` for the caveats.
        """
        from .path import LittleFSPath

        return LittleFSPath("/", fs=self)

    def format(self) -> int:
        """Format the underlying buffer"""
        if self.cfg.block_count == 0:
            # ``lfs.format`` looks at cfg's block_count.
            # Cannot autodetect size when formatting.
            raise LittleFSError(LittleFSError.Error.LFS_ERR_INVAL)
        return lfs.format(self.fs, self.cfg)

    def mount(self) -> int:
        """Mount the underlying buffer"""
        return lfs.mount(self.fs, self.cfg)

    def unmount(self) -> int:
        """Unmount the underlying buffer"""
        return lfs.unmount(self.fs)

    def fs_mkconsistent(self) -> int:
        """Attempt to make the filesystem consistent and ready for writing"""
        return lfs.fs_mkconsistent(self.fs)

    def fs_grow(self, block_count: int) -> int:
        """WARNING: does not modify underlying ``self.context``.

        Must be done externally.
        """
        if block_count < self.block_count:
            raise ValueError(
                f"Supplied block_count='{block_count}' cannot be smaller than current block_count {self.block_count}"
            )

        return lfs.fs_grow(self.fs, block_count)

    def fs_stat(self) -> "LFSFSStat":
        """Get the status of the filesystem"""
        return lfs.fs_stat(self.fs)

    def fs_gc(self):
        return lfs.fs_gc(self.fs)

    def open(
        self,
        fname: str,
        mode="r",
        buffering: int = -1,
        encoding: Optional[str] = None,
        errors: Optional[str] = None,
        newline: Optional[str] = None,
    ) -> IO:
        """Open a file.

        :attr:`mode` is an optional string that specifies the mode in which
        the file is opened and is analogous to the built-in :func:`io.open`
        function. Files opened in text mode (default) will take and return
        `str` objects. Files opened in binary mode will take and return
        byte-like objects.

        Parameters
        ----------
        fname : str
            The path to the file to open.
        mode : str
            Specifies the mode in which the file is opened.
        buffering : int
            Specifies the buffering policy. Pass `0` to disable buffering in
            binary mode.
        encoding : str
            Text encoding to use. (text mode only)
        errors : str
            Specifies how encoding and decoding errors are to be handled. (text mode only)
        newline : str
            Controls how universal newlines mode works. (text mode only)
        """

        # Parse mode
        creating = False
        reading = False
        writing = False
        appending = False
        updating = False

        binary = False
        text = False

        for ch in mode:
            if ch == "x":
                creating = True
            elif ch == "r":
                reading = True
            elif ch == "w":
                writing = True
            elif ch == "a":
                appending = True
            elif ch == "+":
                updating = True
            elif ch == "b":
                binary = True
            elif ch == "t":
                text = True
            else:
                raise ValueError(f"invalid mode: '{mode}'")

        if text and binary:
            raise ValueError("can't have text and binary mode at once")

        exclusive_modes = (creating, reading, writing, appending)

        if sum(int(m) for m in exclusive_modes) > 1:
            raise ValueError("must have exactly one of create/read/write/append mode")

        if binary:
            if encoding is not None:
                raise ValueError("binary mode doesn't take an encoding argument")

            if errors is not None:
                raise ValueError("binary mode doesn't take an errors argument")

            if newline is not None:
                raise ValueError("binary mode doesn't take a newline argument")

            if buffering == 1:
                msg = (
                    "line buffering (buffering=1) isn't supported in "
                    "binary mode, the default buffer size will be used"
                )
                warnings.warn(msg, RuntimeWarning)
                buffering = -1

        try:
            fh = lfs.file_open(self.fs, fname, mode, self.filename_encoding)
        except LittleFSError as e:
            # Try to map to standard Python exceptions
            if e.code == LittleFSError.Error.LFS_ERR_NOENT:
                raise FileNotFoundError from e
            elif e.code == LittleFSError.Error.LFS_ERR_ISDIR:
                raise IsADirectoryError from e
            elif e.code == LittleFSError.Error.LFS_ERR_EXIST:
                raise FileExistsError from e
            else:
                raise e

        raw = FileHandle(self.fs, fh)

        line_buffering = False

        if buffering == 1:
            buffering = -1
            line_buffering = True

        if buffering < 0:
            buffering = self.cfg.cache_size

        if buffering == 0:
            if not binary:
                raise ValueError("can't have unbuffered text I/O")

            return raw

        if updating:
            buffered = io.BufferedRandom(raw, buffering)
        elif creating or writing or appending:
            buffered = io.BufferedWriter(raw, buffering)
        elif reading:
            buffered = io.BufferedReader(raw, buffering)
        else:
            raise ValueError(f"Unknown mode: '{mode}'")

        if binary:
            return buffered

        wrapped = io.TextIOWrapper(buffered, encoding, errors, newline, line_buffering)

        return wrapped

    def getattr(self, path: str, typ: Union[str, bytes, int]) -> bytes:
        typ = _typ_to_uint8(typ)
        return lfs.getattr(self.fs, path, typ, self.filename_encoding)

    def setattr(self, path: str, typ: Union[str, bytes, int], data: bytes) -> None:
        typ = _typ_to_uint8(typ)
        lfs.setattr(self.fs, path, typ, data, self.filename_encoding)

    def removeattr(self, path: str, typ: Union[str, bytes, int]) -> None:
        typ = _typ_to_uint8(typ)
        lfs.removeattr(self.fs, path, typ, self.filename_encoding)

    def listdir(self, path=".") -> List[str]:
        """List directory content

        List the content of a directory. This function uses :meth:`scandir`
        internally. Using :meth:`scandir` might be better if you are
        searching for a specific file or need access to the :class:`littlefs.lfs.LFSStat`
        of the files.
        """
        return [st.name for st in self.scandir(path)]

    def mkdir(self, path: str) -> int:
        """Create a new directory"""
        try:
            return lfs.mkdir(self.fs, path, self.filename_encoding)
        except errors.LittleFSError as e:
            if e.code == LittleFSError.Error.LFS_ERR_EXIST:
                msg = "[LittleFSError {:d}] Cannot create a file when that file already exists: '{:s}'.".format(
                    e.code, path
                )
                raise FileExistsError(msg) from e
            raise

    def makedirs(self, name: str, exist_ok=False):
        """Recursive directory creation function."""
        parts = [p for p in name.split("/") if p]
        current_name = ""
        for nr, part in enumerate(parts):
            current_name += "/%s" % part
            try:
                self.mkdir(current_name)
            except FileExistsError as e:
                is_last = nr == len(parts) - 1
                if (not is_last) or (is_last and exist_ok):
                    continue
                raise e

    def remove(self, path: str, recursive: bool = False) -> None:
        """Remove a file or directory

        If the path to remove is a directory, the directory must be empty.

        Parameters
        ----------
        path : str
            The path to the file or directory to remove.
        recursive: bool
            If ``true`` and ``path`` is a directory, recursively remove all children files/folders.
        """
        try:
            lfs.remove(self.fs, path, self.filename_encoding)
            return
        except errors.LittleFSError as e:
            if e.code == LittleFSError.Error.LFS_ERR_NOENT:
                msg = "[LittleFSError {:d}] No such file or directory: '{:s}'.".format(e.code, path)
                raise FileNotFoundError(msg) from e
            elif e.code == LittleFSError.Error.LFS_ERR_NOTEMPTY and recursive:
                # We want to recursively delete the ``path`` directory.
                # Handled below to reduce amount of logic in ``except`` handler.
                pass
            else:
                raise e

        # Recursively delete the ``path`` directory
        for elem in self.scandir(path):
            self.remove(path + "/" + elem.name, recursive=True)
        lfs.remove(self.fs, path, self.filename_encoding)

    def removedirs(self, name):
        """Remove directories recursively

        This works like :func:`remove` but if the leaf directory
        is empty after the successful removal of :attr:`name`, the
        function tries to recursively remove all parent directories
        which are also empty.
        """
        parts = name.split("/")
        while parts:
            try:
                name = "/".join(parts)
                if not name:
                    break
                self.remove("/".join(parts))
            except errors.LittleFSError as e:
                if e.code == LittleFSError.Error.LFS_ERR_NOTEMPTY:
                    break
                raise e
            parts.pop()

    def rename(self, src: str, dst: str) -> int:
        """Rename a file or directory"""
        return lfs.rename(self.fs, src, dst, self.filename_encoding)

    def rmdir(self, path: str) -> int:
        """Remove a directory

        This function is an alias for :func:`remove`
        """
        return self.remove(path)

    def scandir(self, path=".") -> Iterator["LFSStat"]:
        """List directory content"""
        dh = lfs.dir_open(self.fs, path, self.filename_encoding)
        try:
            info = lfs.dir_read(self.fs, dh, self.filename_encoding)
            while info:
                if info.name not in [".", ".."]:
                    yield info
                info = lfs.dir_read(self.fs, dh, self.filename_encoding)
        finally:
            lfs.dir_close(self.fs, dh)

    def stat(self, path: str) -> "LFSStat":
        """Get the status of a file or directory"""
        return lfs.stat(self.fs, path, self.filename_encoding)

    def unlink(self, path: str) -> int:
        """Remove a file or directory

        This function is an alias for :func:`remove`.
        """
        return self.remove(path)

    def walk(self, top: str) -> Iterator[Tuple[str, List[str], List[str]]]:
        """Generate the file names in a directory tree

        Generate the file and directory names in a directory tree by
        walking the tree top-down. This functions closely resembels the
        behaviour of :func:`os.walk`.

        Each iteration yields a tuple containing three elements:

        - The root of the currently processed element
        - A list of directories located in the root
        - A list of filenames located in the root
        """
        files, dirs = [], []
        for elem in self.scandir(top):
            if elem.type == 1:
                files.append(elem.name)
            elif elem.type == 2:
                dirs.append(elem.name)

        yield top, dirs, files
        for dirname in dirs:
            newtop = "/".join((top, dirname)).replace("//", "/")
            yield from self.walk(newtop)


class FileHandle(io.RawIOBase):
    def __init__(self, fs, fh):
        super().__init__()

        self.fs = fs
        self.fh = fh

    def close(self):
        # Base implementation is not used to avoid extra call to flush().
        # LittleFS already flushes the file on close.

        if not self.closed:
            try:
                lfs.file_close(self.fs, self.fh)
            finally:
                # littlefs releases the handle even when close fails, so it
                # must never be closed again.
                setattr(self, "__IOBase_closed", True)

    def readable(self):
        return lfs.LFSFileFlag.rdonly in self.fh.flags and not self.closed

    def writable(self):
        return lfs.LFSFileFlag.wronly in self.fh.flags and not self.closed

    def seekable(self):
        self._checkClosed()
        return True

    def seek(self, offset, whence=io.SEEK_SET):
        # Whence constants are reused from the io module. The constants have
        # the same as LFS_SEEK_SET / LFS_SEEK_CUR / LFS_SEEK_END.
        self._checkClosed()
        return lfs.file_seek(self.fs, self.fh, offset, whence)

    def tell(self):
        self._checkClosed()
        return lfs.file_tell(self.fs, self.fh)

    def truncate(self, size=None) -> int:
        self._checkClosed()

        pos = self.tell()
        ret = lfs.file_truncate(self.fs, self.fh, pos)

        return ret

    def write(self, data):
        self._checkClosed()
        self._checkWritable()

        return lfs.file_write(self.fs, self.fh, bytes(data))

    def readinto(self, b):
        self._checkClosed()
        self._checkReadable()

        req_len = len(b)
        result = lfs.file_read(self.fs, self.fh, req_len)
        res_len = len(result)

        b[0:res_len] = result

        return res_len

    def readall(self):
        self._checkClosed()
        self._checkReadable()

        file_size = lfs.file_size(self.fs, self.fh)
        file_pos = self.tell()
        size = file_size - file_pos

        return lfs.file_read(self.fs, self.fh, size)

    def flush(self):
        super().flush()
        lfs.file_sync(self.fs, self.fh)


def _typ_to_uint8(typ):
    try:
        out = ord(typ)
    except TypeError:
        out = int(typ)

    if not (0 <= out <= 255):
        raise ValueError(f"type must be in range [0, 255]")

    return out
