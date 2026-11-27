"""Read a browser multipart upload from disk, including large video files."""

import mmap
import tempfile
from contextlib import contextmanager
from email.message import Message
from email.parser import BytesHeaderParser
from email.policy import default
from pathlib import Path

MAX_UPLOAD = 1024 * 1024 * 1024
CHUNK = 1024 * 1024


class Upload:
    def __init__(self, data, start, end, filename):
        self.data = data
        self.start = start
        self.size = end - start
        self.filename = filename

    def text(self, limit=8192):
        if self.size > limit:
            raise ValueError("Текстовое поле слишком велико.")
        return self.data[self.start:self.start + self.size].decode("utf-8-sig")

    def save(self, path, limit=MAX_UPLOAD):
        if not 0 < self.size <= limit:
            raise ValueError("Файл пуст или превышает допустимый размер.")
        with Path(path).open("wb") as out:
            out.writelines(self.data[offset:min(offset + CHUNK, self.start + self.size)] for offset in range(self.start, self.start + self.size, CHUNK))


def _fields(data, boundary):
    delimiter = b"--" + boundary
    if data[:len(delimiter)] != delimiter:
        raise ValueError("Неверное начало формы.")
    pos = len(delimiter)
    fields = {}
    while data[pos:pos + 2] != b"--":
        if data[pos:pos + 2] != b"\r\n":
            raise ValueError("Повреждён разделитель формы.")
        header_start = pos + 2
        split = data.find(b"\r\n\r\n", header_start, header_start + 16384)
        if split == -1:
            raise ValueError("Повреждены заголовки формы.")
        headers = BytesHeaderParser(policy=default).parsebytes(data[header_start:split])
        name = headers.get_param("name", header="content-disposition")
        if not name or name in fields or len(fields) >= 10:
            raise ValueError("Некорректный набор полей формы.")
        start = split + 4
        search_from = start
        while True:
            end = data.find(b"\r\n" + delimiter, search_from)
            if end == -1:
                raise ValueError("Форма загружена не полностью.")
            pos = end + 2 + len(delimiter)
            if data[pos:pos + 2] in (b"--", b"\r\n"):
                break
            search_from = pos
        fields[name] = Upload(data, start, end, headers.get_filename())
    return fields


@contextmanager
def multipart(stream, content_type, length):
    header = Message()
    header["Content-Type"] = content_type
    boundary = header.get_boundary()
    if header.get_content_type() != "multipart/form-data" or not boundary or len(boundary) > 70:
        raise ValueError("Ожидалась форма с видеофайлом.")
    if not 0 < length <= MAX_UPLOAD:
        raise ValueError("Допустимый размер загрузки — до 1 ГиБ.")
    with tempfile.TemporaryFile() as spool:
        remaining = length
        while remaining:
            chunk = stream.read(min(CHUNK, remaining))
            if not chunk:
                raise ValueError("Загрузка прервана.")
            spool.write(chunk)
            remaining -= len(chunk)
        spool.flush()
        with mmap.mmap(spool.fileno(), 0, access=mmap.ACCESS_READ) as data:
            yield _fields(data, boundary.encode("ascii"))
