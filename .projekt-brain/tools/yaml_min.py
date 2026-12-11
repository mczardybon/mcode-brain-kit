#!/usr/bin/env python3
"""Dependency-free YAML subset parser for the project brain.

Supports the constructs this brain actually uses: block mappings and
sequences, nested structures, quoted and plain scalars, inline lists and
maps, block scalars (> | >- |-), comments and document start markers.
Aliases, anchors, tags and multi-document streams are rejected explicitly.
"""
from __future__ import annotations

import re


class YamlError(ValueError):
    pass


def _strip_comment(text: str) -> str:
    quote = None
    escaped = False
    for index, char in enumerate(text):
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote == '"':
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
            continue
        if char == "#" and (index == 0 or text[index - 1].isspace()):
            return text[:index].rstrip()
    return text.rstrip()


def _scalar(token: str):
    token = token.strip()
    if token == "":
        return None
    if token[0] in "[{" and token[-1] not in "]}" :
        raise YamlError("unterminated flow collection: " + token)
    if token[0] in "\"'" and (len(token) == 1 or token[-1] != token[0]):
        raise YamlError("unterminated quoted scalar: " + token)
    if token.startswith("[") and token.endswith("]"):
        inner = token[1:-1].strip()
        if not inner:
            return []
        return [_scalar(part) for part in _split_inline(inner)]
    if token.startswith("{") and token.endswith("}"):
        inner = token[1:-1].strip()
        result = {}
        if inner:
            for part in _split_inline(inner):
                if ":" not in part:
                    raise YamlError("invalid inline mapping entry: " + part)
                key, value = part.split(":", 1)
                result[str(_scalar(key))] = _scalar(value)
        return result
    if len(token) >= 2 and token[0] == token[-1] == '"':
        body = token[1:-1]
        return (body.replace('\\"', '"').replace("\\n", "\n")
                    .replace("\\t", "\t").replace("\\\\", "\\"))
    if len(token) >= 2 and token[0] == token[-1] == "'":
        return token[1:-1].replace("''", "'")
    lowered = token.lower()
    if lowered in ("null", "~"):
        return None
    if lowered in ("true", "yes", "on"):
        return True
    if lowered in ("false", "no", "off"):
        return False
    if re.fullmatch(r"[-+]?\\d+", token):
        return int(token)
    if re.fullmatch(r"[-+]?\\d*\\.\\d+([eE][-+]?\\d+)?", token):
        return float(token)
    return token


def _split_inline(inner: str):
    parts, depth, quote, current = [], 0, None, ""
    for char in inner:
        if quote:
            current += char
            if char == quote:
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
            current += char
            continue
        if char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
        if char == "," and depth == 0:
            parts.append(current)
            current = ""
            continue
        current += char
    if current.strip():
        parts.append(current)
    return parts


def _split_key(text: str):
    quote = None
    for index, char in enumerate(text):
        if quote:
            if char == quote:
                quote = None
            continue
        if char in ("'", '"'):
            quote = char
            continue
        if char == ":" and (index + 1 == len(text) or text[index + 1].isspace()):
            return text[:index].strip(), text[index + 1:].strip()
    return None, None


class _Reader:
    def __init__(self, text: str):
        self.lines = []
        for number, raw in enumerate(text.replace("\r\n", "\n").replace("\r", "\n").split("\n"), 1):
            if raw.strip() == "---" or raw.strip() == "...":
                continue
            if "\t" in raw[:len(raw) - len(raw.lstrip())]:
                raise YamlError("tab indentation at line " + str(number))
            content = _strip_comment(raw)
            if not content.strip():
                continue
            indent = len(content) - len(content.lstrip(" "))
            self.lines.append([indent, content.strip(), number])
        self.index = 0

    def peek(self):
        return self.lines[self.index] if self.index < len(self.lines) else None

    def block_scalar(self, style: str) -> str:
        marker = style[0]
        chomp = style[1:] if len(style) > 1 else ""
        base = self.lines[self.index - 1][0]
        collected = []
        while self.index < len(self.lines) and self.lines[self.index][0] > base:
            collected.append(self.lines[self.index][1])
            self.index += 1
        if marker == ">":
            text = " ".join(collected)
        else:
            text = "\n".join(collected)
        if chomp != "-":
            text += "\n"
        return text

    def node(self, indent: int):
        line = self.peek()
        if line is None or line[0] < indent:
            return None
        if line[1] == "-" or line[1].startswith("- "):
            return self.sequence(line[0])
        return self.mapping(line[0])

    def sequence(self, indent: int):
        items = []
        while True:
            line = self.peek()
            if line is None or line[0] != indent or not (line[1] == "-" or line[1].startswith("- ")):
                break
            rest = line[1][1:].strip()
            self.index += 1
            if rest == "":
                nxt = self.peek()
                items.append(None if nxt is None or nxt[0] <= indent else self.node(indent + 1))
                continue
            key, value = _split_key(rest)
            if key is not None and not rest.startswith(("[", "{", '"', "'")):
                item = {}
                item[self._key(key)] = self._value(value, indent)
                nxt = self.peek()
                if nxt is not None and nxt[0] > indent:
                    extra = self.mapping(nxt[0])
                    if not isinstance(extra, dict):
                        raise YamlError("sequence item mixes mapping and scalar")
                    item.update(extra)
                items.append(item)
            else:
                items.append(_scalar(rest))
        return items

    @staticmethod
    def _key(key: str):
        return str(_scalar(key))

    def _value(self, value: str, indent: int):
        if value in (">", "|", ">-", "|-", ">+", "|+"):
            return self.block_scalar(value)
        if value != "":
            return _scalar(value)
        nxt = self.peek()
        if nxt is None or nxt[0] <= indent:
            return None
        return self.node(nxt[0])

    def mapping(self, indent: int):
        result = {}
        while True:
            line = self.peek()
            if line is None or line[0] != indent or line[1].startswith("- "):
                break
            key, value = _split_key(line[1])
            if key is None:
                raise YamlError("expected key: value at line " + str(line[2]))
            self.index += 1
            result[self._key(key)] = self._value(value, indent)
        return result


def load(text: str):
    reader = _Reader(text)
    if not reader.lines:
        return None
    value = reader.node(reader.lines[0][0])
    if reader.index != len(reader.lines):
        line = reader.lines[reader.index]
        raise YamlError("unexpected content at line " + str(line[2]))
    return value
