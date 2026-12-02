"""Small incremental reader for a top-level JSON object.

This keeps large arrays from being decoded into one giant intermediate list.
It is intentionally narrow: callers receive ordinary Python values and may
consume an array one item at a time.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterator, TextIO


_STRUCTURAL = re.compile(r'[{}\[\]"\\]')
_STRING_END = re.compile(r'["\\]')


class JsonStreamReader:
    def __init__(self, stream: TextIO, *, chunk_size: int = 1024 * 1024) -> None:
        self.stream = stream
        self.chunk_size = chunk_size
        self.decoder = json.JSONDecoder()
        self.buffer = ""
        self.position = 0
        self.eof = False

    def _fill(self) -> bool:
        if self.eof:
            return False
        chunk = self.stream.read(self.chunk_size)
        if not chunk:
            self.eof = True
            return False
        self.buffer += chunk
        return True

    def _compact(self) -> None:
        if self.position:
            self.buffer = self.buffer[self.position:]
            self.position = 0

    def _skip_space(self) -> None:
        while True:
            while self.position < len(self.buffer) and self.buffer[self.position].isspace():
                self.position += 1
            if self.position < len(self.buffer) or not self._fill():
                return

    def _peek(self) -> str:
        self._skip_space()
        if self.position >= len(self.buffer):
            raise ValueError("JSON 在预期位置意外结束")
        return self.buffer[self.position]

    def _expect(self, value: str) -> None:
        actual = self._peek()
        if actual != value:
            raise ValueError(f"JSON 格式无效: 预期 {value!r}，得到 {actual!r}")
        self.position += 1

    def _decode(self) -> Any:
        self._skip_space()
        start = self.position
        if start >= len(self.buffer):
            raise ValueError("JSON 在预期位置意外结束")

        first = self.buffer[start]
        if first in "{[":
            depth = 0
            in_string = False
            skip_until = 0
            scan = start
            end = None
            while end is None:
                for match in _STRUCTURAL.finditer(self.buffer, scan):
                    char = match.group()
                    scan = match.end()
                    if in_string:
                        if match.start() < skip_until:
                            continue
                        if char == "\\":
                            skip_until = scan + 1
                        elif char == '"':
                            in_string = False
                    elif char == '"':
                        in_string = True
                    elif char in "{[":
                        depth += 1
                    elif char in "}]":
                        depth -= 1
                        if depth == 0:
                            end = scan
                            break
                if end is None:
                    scan = len(self.buffer)
                    if not self._fill():
                        raise json.JSONDecodeError("Unterminated JSON value", self.buffer, start)
            scan = end
        elif first == '"':
            scan = start + 1
            skip_until = 0
            end = None
            while end is None:
                for match in _STRING_END.finditer(self.buffer, scan):
                    char = match.group()
                    scan = match.end()
                    if match.start() < skip_until:
                        continue
                    if char == "\\":
                        skip_until = scan + 1
                    elif char == '"':
                        end = scan
                        break
                if end is None:
                    scan = len(self.buffer)
                    if not self._fill():
                        raise json.JSONDecodeError("Unterminated JSON string", self.buffer, start)
            scan = end
        else:
            scan = start
            while scan < len(self.buffer) and self.buffer[scan] not in ",}]\t\r\n ":
                scan += 1
            while scan == len(self.buffer) and self._fill():
                while scan < len(self.buffer) and self.buffer[scan] not in ",}]\t\r\n ":
                    scan += 1
        raw = self.buffer[start:scan]
        value = json.loads(raw)
        self.position = scan
        return value

    def object_items(self) -> Iterator[tuple[str, Any]]:
        self._expect("{")
        if self._peek() == "}":
            self.position += 1
            return
        while True:
            key = self._decode()
            if not isinstance(key, str):
                raise ValueError("JSON 对象的 key 必须是字符串")
            self._expect(":")
            yield key, self._decode()
            separator = self._peek()
            self.position += 1
            if separator == "}":
                return
            if separator != ",":
                raise ValueError("JSON 对象分隔符无效")

    def array_items(self) -> Iterator[Any]:
        self._expect("[")
        self._compact()
        if self._peek() == "]":
            self.position += 1
            return
        while True:
            item = self._decode()
            yield item
            separator = self._peek()
            self.position += 1
            if separator == "]":
                return
            if separator != ",":
                raise ValueError("JSON 数组分隔符无效")
            self._compact()


def iter_top_level_object(path: str | Path) -> Iterator[tuple[str, Any]]:
    """Yield top-level object properties; array values are yielded as iterators."""
    with Path(path).open("r", encoding="utf-8") as stream:
        reader = JsonStreamReader(stream)
        reader._expect("{")
        if reader._peek() == "}":
            reader.position += 1
            return
        while True:
            key = reader._decode()
            if not isinstance(key, str):
                raise ValueError("JSON 对象的 key 必须是字符串")
            reader._expect(":")
            if reader._peek() == "[":
                value: Any = reader.array_items()
            else:
                value = reader._decode()
            yield key, value
            separator = reader._peek()
            reader.position += 1
            if separator == "}":
                reader._skip_space()
                if reader.position != len(reader.buffer) or reader._fill():
                    reader._skip_space()
                    if reader.position < len(reader.buffer):
                        raise ValueError("JSON 对象后存在多余内容")
                return
            if separator != ",":
                raise ValueError("JSON 对象分隔符无效")


__all__ = ["JsonStreamReader", "iter_top_level_object"]
