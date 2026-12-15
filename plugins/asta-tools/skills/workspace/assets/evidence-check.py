#!/usr/bin/env python3
"""Check evidence quotes against local source text (optional `make check` gate).

Usage: evidence-check.py [SOURCE ...] [--report PATH]

Each SOURCE is a directory of <cite>.txt/.md or <corpus_id>.txt/.md files, or
an Asta PaperStore JSON (for example a theory run's theory/paperstore.json).

1. Quote check (can fail). Each entry in the evidence store (`metadata-files`
   in _quarto.yml, else evidence.yml) must have its quote word for word in its
   local source text. A found quote gets a receipt (source SHA-256 and the
   character offset of the match in the normalised text) in the report. An
   entry with no local source text is listed as not checked and never fails.
2. Number warning (never fails). A number in an `.ev` span's text that is not
   in its quote is printed as a warning.

Normalisation, applied to quote and source alike: Unicode NFKC (ligatures),
typographic quotes mapped to plain ones, typographic dashes and the minus sign
mapped to "-", soft hyphens and zero-width characters dropped, and runs of
whitespace collapsed to one space. Each hyphen at a line break between letters
is tried both ways in the source, on its own: joined ("inter-\nnational" ->
"international") or kept ("well-\nknown" -> "well-known"). The receipt names
the form that matched: joined, kept, or mixed when one quote needed both.

Exit 0 when nothing fails (warnings allowed); 1 when a quote is not found or an
input cannot be read. Stdlib only; PyYAML is used when importable.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

QUOTES = (
    str.maketrans({c: "'" for c in "‘’‚‛′"})
    | str.maketrans({c: '"' for c in "“”„‟″"})
    | str.maketrans({c: "-" for c in "‐‑‒–—―−"})
)
INVISIBLE = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060\ufeff"))
LINE_HYPHEN = re.compile(r"(?<=[^\W\d_])[-\u00ad][ \t]*\r?\n\s*(?=[^\W\d_])")
SPAN = re.compile(r"\[([^\[\]]*)\]\{([^{}]*)\}")
ATTR = re.compile(r"""([\w-]+)=(?:"((?:[^"\\]|\\.)*)"|'([^']*)'|(\S+))""")
NUMBER = re.compile(r"(?<![\w.])[-−]?\d+(?:,\d{3})*(?:\.\d+)?%?")
SKIP_DIRS = {"_site", "_extensions", "build", "venv", "node_modules", "paper-previews"}


class InputError(Exception):
    pass


BREAK = "\ue000"  # marks a hyphen at a line break, so each can match either way


def break_pattern(needle):
    """The quote as a regex in which each line-break hyphen may be joined or kept."""
    out = []
    for i, char in enumerate(needle):
        before, after = needle[i - 1 : i], needle[i + 1 : i + 2]
        if char == "-" and before.isalpha() and after.isalpha():
            out.append(f"(?:-|{BREAK})")
            continue
        out.append(re.escape(char))
        if char.isalpha() and after.isalpha():
            out.append(f"{BREAK}?")
    return "".join(out)


def normalise(text, hyphen=""):
    text = unicodedata.normalize("NFKC", text).translate(QUOTES)
    text = LINE_HYPHEN.sub(hyphen, text).translate(INVISIBLE)
    return re.sub(r"\s+", " ", text).strip()


def numbers(text):
    found = set()
    for match in NUMBER.findall(text.replace("−", "-")):
        found.add(match.rstrip("%").replace(",", ""))
    return found


def scalar(text):
    text = text.strip()
    if text.startswith('"'):
        try:
            return json.loads(text)
        except ValueError:
            raise InputError("unsupported string here; install PyYAML") from None
    if text.startswith("'"):
        return text[1:-1].replace("''", "'")
    return {"{}": {}, "[]": [], "": None, "~": None, "null": None}.get(text, text)


def strip_comment(line):
    quote = None
    for i, char in enumerate(line):
        if quote:
            quote = None if char == quote and line[i - 1 : i] != "\\" else quote
        elif char in "\"'" and (i == 0 or line[i - 1] in " :-["):
            quote = char
        elif char == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i].rstrip()
    return line.rstrip()


def closed(value):
    """Whether a value that opens with a quote also closes it."""
    quote, j = value[0], 1
    while j < len(value):
        if quote == '"' and value[j] == "\\":
            j += 2
        elif value[j] == quote and not (quote == "'" and value[j + 1 : j + 2] == "'"):
            return True
        else:
            j += 2 if value[j] == quote else 1
    return False


def read_yaml(path):
    """Parse with PyYAML when present; else the block subset evidence.yml uses."""
    text = path.read_text(encoding="utf-8")
    try:
        import yaml
    except ImportError:
        return parse_block_yaml(text, path)
    try:
        return yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        raise InputError(f"{path}: {exc}") from exc


def parse_block_yaml(text, path):
    root, lines, i = {}, text.splitlines(), 0
    stack = [(-1, root)]
    while i < len(lines):
        line = strip_comment(lines[i])
        i += 1
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        while indent <= stack[-1][0]:
            stack.pop()
        parent, item = stack[-1][1], line.strip()
        key, sep, value = item.partition(":")
        if item.startswith("- ") or not sep or not isinstance(parent, dict):
            raise InputError(f"{path}:{i}: unsupported YAML here; install PyYAML")
        key, value = str(scalar(key)), value.strip()
        if value and value[0] in "\"'":
            start = i
            while not closed(value):  # a quoted string over several lines
                if i >= len(lines):
                    raise InputError(f"{path}:{start}: unterminated string")
                value = strip_comment(value + " " + lines[i].strip())
                i += 1
        if value[:1] in ("{", "[") and value not in ("{}", "[]"):
            raise InputError(f"{path}:{i}: flow-style YAML here; install PyYAML")
        if value in ("|", "|-", ">", ">-"):
            block = []
            while i < len(lines) and (
                not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent
            ):
                block.append(lines[i].strip())
                i += 1
            parent[key] = ("\n" if value[0] == "|" else " ").join(block).strip()
        elif value:
            try:
                parent[key] = scalar(value)
            except InputError as exc:
                raise InputError(f"{path}:{i}: {exc}") from None
        else:
            parent[key] = {}
            stack.append((indent, parent[key]))
    return root


def metadata_files():
    """The `metadata-files` list of _quarto.yml, read without a YAML parser."""
    path = Path("_quarto.yml")
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    m = re.search(
        r"^metadata-files:[ \t]*(\[.*\])?[ \t]*(?:#.*)?\n((?:[ \t]+-.*\n?)*)",
        text,
        re.M,
    )
    if not m:
        return []
    if m.group(1):
        return [scalar(f) for f in m.group(1)[1:-1].split(",") if f.strip()]
    return [scalar(strip_comment(line).strip()[1:]) for line in m.group(2).splitlines()]


def evidence_store():
    files = [Path(f) for f in metadata_files()] or [Path("evidence.yml")]
    entries = {}
    for path in files:
        if not path.is_file():
            continue
        data = read_yaml(path).get("evidence") or {}
        if not isinstance(data, dict):
            raise InputError(f"{path}: evidence must be a mapping")
        text = path.read_text(encoding="utf-8")
        for key, entry in data.items():
            m = re.search(rf"^\s*['\"]?{re.escape(str(key))}['\"]?\s*:", text, re.M)
            line = text.count("\n", 0, m.start()) + 1 if m else 1
            entries[str(key)] = (entry if isinstance(entry, dict) else {}, path, line)
    return entries


STORES = {}


def paperstore(path):
    if path not in STORES:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            STORES[path] = (
                data.get("paperstore") or {},
                data.get("paperstore_lut") or {},
            )
        except (OSError, ValueError, AttributeError) as exc:
            raise InputError(f"cannot read PaperStore {path}: {exc}") from exc
    return STORES[path]


def find_source(entry, sources):
    """Return (text, source id) or (None, reason)."""
    cite = entry.get("cite")
    corpus_id = (entry.get("provenance") or {}).get("corpus_id")
    names = [f"{n}{ext}" for n in (cite, corpus_id) if n for ext in (".txt", ".md")]
    reason = "no local source text"
    for source in sources:
        if source.is_dir():
            for name in names:
                if (source / name).is_file():
                    return (source / name).read_text(encoding="utf-8"), str(
                        source / name
                    )
        elif source.is_file() and corpus_id is not None:
            store, lut = paperstore(source)
            key = f"paper-{corpus_id}"
            record = store.get(lut.get(key, key))
            if record is None:
                continue
            if record.get("status") == "full-text" and record.get("paper_markdown"):
                return record["paper_markdown"], f"{source}#{key}"
            reason = f"{source}#{key} has status {record.get('status')!r}"
    return None, reason


def check_quotes(entries, sources, report):
    failed = 0
    for key, (entry, path, line) in sorted(entries.items()):
        quote = entry.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            report["not_checked"].append({"key": key, "reason": "no quote"})
            continue
        text, where = find_source(entry, sources)
        if text is None:
            report["not_checked"].append({"key": key, "reason": where})
            continue
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        needle = normalise(quote)
        for form, hyphen in (("joined", ""), ("kept", "-")):
            offset = normalise(text, hyphen).find(needle)
            if offset >= 0:
                break
        else:  # one quote may need some breaks joined and others kept
            marked = normalise(text, BREAK)
            match = BREAK in marked and re.search(break_pattern(needle), marked)
            form, offset = "mixed", match.start() if match else -1
        if offset < 0:
            failed += 1
            print(
                f"::error file={path},line={line}::evidence quote {key!r} not found "
                f"word for word in {where} (sha256 {digest})"
            )
            continue
        report["receipts"].append(
            {
                "key": key,
                "source": where,
                "sha256": digest,
                "offset": offset,
                "line_break_hyphens": form,
            }
        )
    return failed


def qmd_files():
    for root, dirs, files in os.walk("."):
        dirs[:] = sorted(
            d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS
        )
        for name in sorted(files):
            if name.endswith(".qmd"):
                yield Path(root, name)


def warn_numbers(entries):
    warnings = 0
    for path in qmd_files():
        text = path.read_text(encoding="utf-8")
        for span in SPAN.finditer(text):
            if not re.search(r"(^|\s)\.ev(\s|$)", span.group(2)):
                continue
            attrs = {}
            for m in ATTR.finditer(span.group(2)):
                value = (
                    m.group(2) if m.group(2) is not None else m.group(3) or m.group(4)
                )
                attrs[m.group(1)] = value.replace('\\"', '"')
            quote = attrs.get("quote")
            if quote is None and attrs.get("key") in entries:
                quote = entries[attrs["key"]][0].get("quote")
            if not isinstance(quote, str):
                continue  # the evidence filter reports spans with no quote
            missing = sorted(
                numbers(normalise(span.group(1))) - numbers(normalise(quote))
            )
            if missing:
                warnings += 1
                line = text.count("\n", 0, span.start()) + 1
                print(
                    f"::warning file={path.as_posix().removeprefix('./')},line={line}::"
                    f".ev span states {', '.join(missing)}, which its quote does not"
                )
    return warnings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sources", nargs="*", type=Path)
    parser.add_argument("--report", type=Path, default=Path("evidence-check.json"))
    args = parser.parse_args(argv)
    report = {"receipts": [], "not_checked": []}
    try:
        for source in args.sources:
            if not source.exists():
                raise InputError(f"source {source} does not exist")
        entries = evidence_store()
        if args.sources:
            failed = check_quotes(entries, args.sources, report)
        else:
            failed = 0
            print("evidence-check: no sources configured; quote check skipped")
        warnings = warn_numbers(entries)
    except (InputError, OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"::error::evidence-check: {exc}")
        return 1
    if args.sources:
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        f"evidence-check: {len(report['receipts'])} quotes found, {failed} not found, "
        f"{len(report['not_checked'])} not checked, {warnings} number warnings"
    )
    for item in report["not_checked"]:
        print(f"  not checked: {item['key']}: {item['reason']}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
