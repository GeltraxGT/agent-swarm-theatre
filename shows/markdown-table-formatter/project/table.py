"""Markdown table formatter (first pass)."""


_SEPARATOR_TOKENS = {
    None: "---",
    "left": ":---",
    "centre": ":---:",
    "center": ":---:",
    "right": "---:",
}


def _render_cell(value):
    text = str(value).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    return text.strip().replace("|", "\\|")


def format_table(headers, rows, align=None):
    if not headers:
        raise ValueError("headers must not be empty")
    if align is not None:
        if len(align) != len(headers):
            raise ValueError("align must have one entry per header")
        for entry in align:
            if entry not in ("left", "centre", "center", "right"):
                raise ValueError("invalid align entry: %r" % (entry,))
    headers = [_render_cell(header) for header in headers]
    rows = [[_render_cell(cell) for cell in row] for row in rows]
    rows = [
        (row + [""] * len(headers))[:len(headers)] for row in rows
    ]
    widths = [max(1, len(header)) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            if index < len(widths):
                widths[index] = max(widths[index], len(cell))

    alignments = list(align) if align is not None else [None] * len(headers)

    def render(cells):
        padded = []
        for index, cell in enumerate(cells):
            if alignments[index] == "right":
                padded.append(cell.rjust(widths[index]))
            elif alignments[index] in ("centre", "center"):
                padded.append(cell.center(widths[index]))
            else:
                padded.append(cell.ljust(widths[index]))
        return "| " + " | ".join(padded) + " |"

    separator = "| " + " | ".join(
        _SEPARATOR_TOKENS[alignments[index]]
        for index in range(len(headers))
    ) + " |"
    lines = [render(headers), separator]
    lines.extend(render(row) for row in rows)
    return "\n".join(lines)
