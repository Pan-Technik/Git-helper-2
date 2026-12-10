import datetime as dt
import html
import os
import sys

if os.name == "nt":
    os.system("")  # włącza kolory w konsoli Windows

MONTHS = ["stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca", "sierpnia",
          "września", "października", "listopada", "grudnia"]


# --- konsola

def color(text, code):
    return f"\033[{code}m{text}\033[0m" if sys.stdout.isatty() else text


def die(msg):
    print(color(msg, "31"), file=sys.stderr)
    sys.exit(1)


def step(msg):
    print(color(msg, "90"), file=sys.stderr, flush=True)


def print_table(cols, rows, right=(), total=None, row_colors=None):
    widths = [max(len(c), *(len(r[i]) for r in rows + ([total] if total else []))) for i, c in enumerate(cols)]

    def line(values):
        return "  ".join(v.rjust(widths[i]) if i in right else v.ljust(widths[i]) for i, v in enumerate(values))

    separator = "  ".join("-" * w for w in widths)
    print(color(line(cols), "1"))
    print(separator)
    for i, row in enumerate(rows):
        code = row_colors[i] if row_colors else None
        print(color(line(row), code) if code else line(row))
    if total:
        print(separator)
        print(color(line(total), "1"))


# --- liczby i tekst

def num(v):
    return float(v) if v is not None else 0.0


def to_number(text):
    return float(str(text).strip().replace(",", "."))


def fmt_h(v):
    return f"{v:g}"


def plural(n, one, few, many):
    if n == 1:
        return f"{n} {one}"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} {few}"
    return f"{n} {many}"


def shorten(text, n):
    return text if len(text) <= n else text[:n - 3] + "..."


def text_to_html(text):
    text = (text or "").strip()
    if not text or text.startswith("<"):
        return text
    return "<br>".join(html.escape(line, quote=False) for line in text.splitlines())


def html_list(lines):
    return "<ul>" + "".join(f"<li>{html.escape(x, quote=False)}</li>" for x in lines) + "</ul>"


# --- daty

def to_date(text):
    return dt.date.fromisoformat(text[:10])


def date_range(start, end):
    day = start
    while day <= end:
        yield day
        day += dt.timedelta(days=1)


def pl_date(day):
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def pl_range(a, b):
    if (a.year, a.month) == (b.year, b.month):
        return f"{a.day}-{b.day} {MONTHS[b.month - 1]} {b.year}"
    if a.year == b.year:
        return f"{a.day} {MONTHS[a.month - 1]} - {b.day} {MONTHS[b.month - 1]} {b.year}"
    return f"{pl_date(a)} - {pl_date(b)}"
