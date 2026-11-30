#!/usr/bin/env python3
"""Small YAML subset for runner scenarios, without third-party dependencies.

Supported: block mappings and lists, ``- key: value`` list items, flow lists
``[a, b]``, single and double quoted strings, ``|`` and ``>`` block scalars,
comments, integers, booleans and null. Anchors, tags, multi-document streams
and flow mappings are rejected so a scenario file always means one thing.
"""
import json
import re

KEY = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_-]*)\s*:(?:\s+(.*))?$")


class YAMLError(ValueError):
    pass


def _strip_comment(text):
    quote = None
    for index, char in enumerate(text):
        if quote:
            if char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif char == "#" and (index == 0 or text[index - 1] in " \t"):
            return text[:index].rstrip()
    return text.rstrip()


def _split_flow(body, number):
    items, current, quote = [], "", None
    for char in body:
        if quote:
            current += char
            if char == quote:
                quote = None
        elif char in "'\"":
            quote = char
            current += char
        elif char == ",":
            items.append(current.strip())
            current = ""
        elif char in "[]{}":
            raise YAMLError(f"line {number}: nested flow collections are not supported")
        else:
            current += char
    if quote:
        raise YAMLError(f"line {number}: unterminated quote")
    if current.strip():
        items.append(current.strip())
    elif items:
        raise YAMLError(f"line {number}: empty flow item")
    return items


def scalar(text, number=0):
    text = text.strip()
    if not text or text in ("~", "null", "Null", "NULL"):
        return None
    if text[0] in "&*!{" or text.startswith(("---", "...")):
        raise YAMLError(f"line {number}: unsupported YAML syntax")
    if text[0] == "[":
        if not text.endswith("]"):
            raise YAMLError(f"line {number}: unterminated flow list")
        return [scalar(item, number) for item in _split_flow(text[1:-1], number)]
    if text[0] == '"':
        if len(text) < 2 or not text.endswith('"'):
            raise YAMLError(f"line {number}: unterminated string")
        try:
            return json.loads(text)
        except ValueError as error:
            raise YAMLError(f"line {number}: {error}") from None
    if text[0] == "'":
        if len(text) < 2 or not text.endswith("'"):
            raise YAMLError(f"line {number}: unterminated string")
        inner = text[1:-1]
        if re.search(r"(?<!')'(?!')", inner):
            raise YAMLError(f"line {number}: stray quote")
        return inner.replace("''", "'")
    if text in ("true", "True", "TRUE"):
        return True
    if text in ("false", "False", "FALSE"):
        return False
    if re.fullmatch(r"[-+]?\d+", text):
        return int(text)
    if ": " in text or text.endswith(":"):
        raise YAMLError(f"line {number}: ambiguous plain scalar {text!r}; quote it")
    return text


class _Parser:
    def __init__(self, text):
        self.lines = []
        raw = text.replace("\r\n", "\n").split("\n")
        self.raw = raw
        for number, line in enumerate(raw, 1):
            if "\t" in line[: len(line) - len(line.lstrip())]:
                raise YAMLError(f"line {number}: tabs are not allowed for indentation")
            content = _strip_comment(line)
            if content.strip() in ("---",) and number == 1:
                continue
            if content.strip():
                self.lines.append((number, len(content) - len(content.lstrip(" ")), content.strip()))
        self.pos = 0

    def peek(self):
        return self.lines[self.pos] if self.pos < len(self.lines) else None

    def parse(self):
        if not self.lines:
            return None
        value = self.block(self.lines[0][1])
        if self.peek():
            number = self.peek()[0]
            raise YAMLError(f"line {number}: unexpected indentation")
        return value

    def block(self, indent):
        number, current, text = self.peek()
        if current != indent:
            raise YAMLError(f"line {number}: unexpected indentation")
        if text == "-" or text.startswith("- "):
            return self.sequence(indent)
        return self.mapping(indent)

    def block_scalar(self, style, number, parent):
        # Read raw lines (comments are content here) until dedent to parent level.
        start = number  # line number of the key, 1-based; content starts after it
        collected = []
        index = start
        block_indent = None
        while index < len(self.raw):
            line = self.raw[index]
            if line.strip():
                width = len(line) - len(line.lstrip(" "))
                if width <= parent:
                    break
                if block_indent is None:
                    block_indent = width
                if width < block_indent:
                    raise YAMLError(f"line {index + 1}: bad block scalar indentation")
                collected.append(line[block_indent:])
            else:
                collected.append("")
            index += 1
        while self.peek() and self.peek()[0] <= index:
            self.pos += 1
        while collected and not collected[-1]:
            collected.pop()
        if style.startswith(">"):
            text = re.sub(r"(?<!\n)\n(?!\n)", " ", "\n".join(collected))
        else:
            text = "\n".join(collected)
        return text if style.endswith("-") else text + "\n"

    def value_after(self, rest, number, indent):
        if rest is None or rest == "":
            following = self.peek()
            if following and following[1] > indent:
                return self.block(following[1])
            if following and following[1] == indent and (following[2] == "-" or following[2].startswith("- ")):
                return self.sequence(indent)
            return None
        if rest in ("|", "|-", ">", ">-"):
            return self.block_scalar(rest, number, indent)
        return scalar(rest, number)

    def mapping(self, indent):
        result = {}
        while True:
            line = self.peek()
            if not line or line[1] < indent:
                return result
            number, current, text = line
            if current > indent:
                raise YAMLError(f"line {number}: unexpected indentation")
            if text == "-" or text.startswith("- "):
                return result
            match = KEY.match(text)
            if not match:
                raise YAMLError(f"line {number}: expected 'key: value'")
            key, rest = match.groups()
            if key in result:
                raise YAMLError(f"line {number}: duplicate key {key!r}")
            self.pos += 1
            result[key] = self.value_after(rest, number, indent)

    def sequence(self, indent):
        result = []
        while True:
            line = self.peek()
            if not line or line[1] != indent or not (line[2] == "-" or line[2].startswith("- ")):
                if line and line[1] > indent:
                    raise YAMLError(f"line {line[0]}: unexpected indentation")
                return result
            number, _, text = line
            body = text[1:].lstrip()
            if not body:
                self.pos += 1
                following = self.peek()
                result.append(self.block(following[1]) if following and following[1] > indent else None)
                continue
            inner = indent + (len(text) - len(body))
            if KEY.match(body):
                # "- key: value" starts an inline mapping at the item's column.
                self.lines[self.pos] = (number, inner, body)
                result.append(self.mapping(inner))
            else:
                self.pos += 1
                result.append(scalar(body, number))


def loads(text):
    return _Parser(text).parse()


def _dump_scalar(value):
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    text = str(value)
    plain = re.fullmatch(r"[A-Za-z0-9_./@()+ -]*[A-Za-z0-9_./@()+-]", text) and not re.fullmatch(
        r"[-+]?\d+|true|false|null|True|False|TRUE|FALSE|Null|NULL|~", text) and not text.startswith(("- ", "-"))
    if plain and text == text.strip():
        return text
    return json.dumps(text, ensure_ascii=False)


def dumps(value, indent=0):
    pad = " " * indent
    lines = []
    if isinstance(value, dict):
        for key, item in value.items():
            if not KEY.match(f"{key}:"):
                raise YAMLError(f"unsupported key {key!r}")
            if isinstance(item, (dict, list)) and item:
                if isinstance(item, list) and all(not isinstance(x, (dict, list)) for x in item):
                    lines.append(f"{pad}{key}: [{', '.join(_dump_scalar(x) for x in item)}]")
                else:
                    lines.append(f"{pad}{key}:")
                    lines.append(dumps(item, indent + 2).rstrip("\n"))
            elif isinstance(item, (dict, list)):
                lines.append(f"{pad}{key}: {'[]' if isinstance(item, list) else 'null'}")
            elif isinstance(item, str) and "\n" in item.rstrip("\n"):
                lines.append(f"{pad}{key}: |" + ("" if item.endswith("\n") else "-"))
                lines.extend(f"{pad}  {part}" if part else "" for part in item.rstrip("\n").split("\n"))
            else:
                lines.append(f"{pad}{key}: {_dump_scalar(item)}")
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict) and item:
                nested = dumps(item, indent + 2).rstrip("\n").split("\n")
                lines.append(f"{pad}- {nested[0].lstrip()}")
                lines.extend(nested[1:])
            elif isinstance(item, list):
                raise YAMLError("nested lists are not supported")
            else:
                lines.append(f"{pad}- {_dump_scalar(item)}")
    else:
        lines.append(pad + _dump_scalar(value))
    return "\n".join(lines) + "\n"
