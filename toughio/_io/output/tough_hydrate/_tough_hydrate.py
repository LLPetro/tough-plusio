"""
TOUGH+HYDRATE v1.5 output formats.

Readers registered into toughio's output registry (a self-contained package and
one registration import):

* ``tough+hydrate-element`` — the ``Plot_Data_Elem`` file (written when PARAM
  MOP(19)=8). It is Tecplot POINT format and this reader REUSES toughio's own
  tecplot zone machinery; the only T+H quirk is blank separator lines between
  zones, on which the tecplot reader's buffer loop would stop after the first
  zone. Returns one :class:`ElementOutput` per print-out time.

* ``tough+hydrate-out`` — the T+H standard ``.out`` file. Parses every element
  table (``file_type="element"``) or connection table (``file_type="connection"``)
  in each print-out without hardcoding variable names or units: column names and
  units are aligned directly to the numeric columns of each table.

* ``tough+hydrate-save`` — the T+H ``SAVE`` file. Same role as the TOUGH2 SAVE
  the ``save`` format reads, but the record layout differs (the T+H record
  carries the phase-state name, e.g. ``AGH``, a descriptive label for the
  primary variables, and reference permeability/porosity), which breaks the
  TOUGH2 parser. Returns ONE :class:`ElementOutput` (time from the header)
  with per-element porosity, state, primary variables X1..Xn and, when
  present, the reference permeability/porosity.
"""

from __future__ import annotations

import io
import re
from collections import deque

import numpy as np

from .._common import to_output
from ...._common import open_file
from ....core.record_formatter import to_float as _ffloat


_NUMERIC_TOKEN_RE = re.compile(
    r"(?:"
    r"[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[EeDd][+-]?\d+|[+-]\d{2,3}(?![.\dEeDd]))"
    r"|[+-]?(?:\d+\.\d*|\.\d+|\d+)"
    r"|[+-]?(?:nan|inf(?:inity)?)"
    r"|\*{3,25}"
    r")",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"\S+")
_UNIT_TOKEN_RE = re.compile(r"\([^)]*\)|\S+")
_DIFF_PAIR_RE = re.compile(r"-(\d+)-\s+-(\d+)-")
_DIVIDER_CHARS = frozenset("_-=*@~")
_SPAN_SAMPLE_LIMIT = 24


def _select_outputs(outputs, time_steps):
    """Select snapshots with upstream scalar/list and negative-index semantics."""
    if time_steps is None:
        return outputs
    if isinstance(time_steps, (int, np.integer)):
        return outputs[int(time_steps)]
    return [outputs[int(index)] for index in time_steps]


def _validate_label_length(label_length):
    """Validate optional label length (5, 8, or None for auto-detection)."""
    if label_length not in (None, 5, 8):
        raise ValueError(f"label_length must be 5, 8, or None, got {label_length!r}")


def read_element(filename, file_type="element", labels_order=None, time_steps=None):
    """Read a Plot_Data_Elem file -> list of ElementOutput (one per ZONE)."""
    from ..tecplot._tecplot import read_buffer

    if file_type != "element":
        raise ValueError("TOUGH+HYDRATE reader supports element output only")

    with open_file(filename, "r") as f:
        text = f.read()
    # T+H separates zones with blank lines; the tecplot buffer loop treats a
    # blank line as end-of-file. Filtering them out is the whole adaptation.
    body = "\n".join(ln for ln in text.splitlines() if ln.strip())
    headers, zones = read_buffer(io.StringIO(body), None)

    times, labels, data = [], [], []
    for zone in zones:
        times.append(float(zone["title"].split()[0]) if "title" in zone else None)
        # Plot_Data_Elem has no labels; the caller supplies its row labels.
        labels.append(labels_order)
        data.append(np.asarray(zone["data"]).reshape(-1, len(headers)))
    outputs = to_output(file_type, None, headers, times, labels, data, return_list=True)
    return _select_outputs(outputs, time_steps)


def _is_elem_header(line):
    """
    True for an ELEMENT data-table header (``ELEM  INDEX  <vars...>``).

    Filters out connection (``ELEM1 ELEM2 INDEX``) and source
    (``ELEMENT SOURCE INDEX``) tables.
    """
    t = line.split()
    return len(t) >= 3 and t[0] == "ELEM" and t[1] == "INDEX"


def _is_conn_header(line):
    """True for a CONNECTION data-table header (``ELEM1 ELEM2 INDEX <vars...>``)."""
    t = line.split()
    return len(t) >= 4 and t[:3] == ["ELEM1", "ELEM2", "INDEX"]


def _is_diff_header(line):
    """True for a diffusive connection table header (``ELEM1 ELEM2 PHASE COM ...``)."""
    t = line.split()
    return len(t) >= 4 and t[:2] == ["ELEM1", "ELEM2"] and t[2] == "PHASE"


def _is_source_header(line):
    """True for a SOURCE/SINK data-table header (``ELEMENT SOURCE INDEX ...``)."""
    t = line.split()
    return len(t) >= 4 and t[:3] == ["ELEMENT", "SOURCE", "INDEX"]


def _is_any_table_header(line):
    """True for any known print-out table header."""
    return (
        _is_elem_header(line)
        or _is_conn_header(line)
        or _is_diff_header(line)
        or _is_source_header(line)
    )


def _is_divider(line):
    """True for horizontal rule / separator lines."""
    stripped = line.strip()
    return bool(stripped) and set(stripped) <= _DIVIDER_CHARS


def _out_time_seconds(chunk):
    """Time (SECONDS) of a print-out = first value under the TOTAL TIME (s) row."""
    for i, line in enumerate(chunk):
        if "TOTAL TIME (s)" in line:
            for line2 in chunk[i + 1 : i + 6]:
                toks = line2.split()
                if toks:
                    try:
                        return _ffloat(toks[0])
                    except ValueError:
                        continue
    return None


def _parse_numeric_token(token):
    """Convert a matched Fortran numeric/overflow token to float."""
    if token.startswith("*"):
        return np.nan
    return _ffloat(token)


def _scan_numeric_tokens(text, base_offset=0, parse_values=True):
    """
    Tokenize a Fortran numeric tail, returning ``(values, spans)`` or ``None``.

    Handles standard E/D exponents, Fortran exponents without E (``5.8473-100``),
    adjacent negative numbers without separating whitespace
    (``1.23E+02-4.56E-03``), NaN/Inf, and asterisk field overflows (``****``).
    Returns ``None`` if the string is empty or contains non-numeric text.
    """
    if not text or not text.strip():
        return None
    pos = 0
    vals = [] if parse_values else None
    spans = []
    for match in _NUMERIC_TOKEN_RE.finditer(text):
        if text[pos : match.start()].strip():
            return None
        pos = match.end()
        spans.append((base_offset + match.start(), base_offset + match.end()))
        if parse_values:
            try:
                vals.append(_parse_numeric_token(match.group(0)))
            except ValueError:
                return None
    if not spans or text[pos:].strip():
        return None
    return vals, spans


def _split_index_row(line, idx_col):
    """
    Split a data row around its integer INDEX column.

    Returns ``(prefix, rest, rest_offset)`` or ``None`` if no valid integer
    index sits at ``idx_col``. Handles indices that grow left of ``idx_col``
    on large meshes (100k+ elements/connections) as well as indices shifted a
    few columns right in synthetic tables.
    """
    n = len(line)
    if n <= idx_col:
        return None
    pos = idx_col
    if line[pos].isdigit():
        while pos > 0 and line[pos - 1].isdigit():
            pos -= 1
        if pos == 0 or line[pos - 1] not in (" ", "\t", "*"):
            return None
    else:
        while pos < n and line[pos] in (" ", "\t"):
            pos += 1
    end = pos
    while end < n and line[end].isdigit():
        end += 1
    if end == pos or end >= n or line[end] not in (" ", "\t"):
        return None
    prefix = line[:pos]
    if not prefix.strip():
        return None
    return prefix, line[end:], end


def _strip_inactive(field):
    """Drop trailing blanks and a single trailing inactive '*' marker."""
    cleaned = field.rstrip()
    if cleaned.endswith("*"):
        cleaned = cleaned[:-1].rstrip()
    return cleaned


def _deduplicate_names(names):
    """Ensure column names within a single table are unique without losing columns."""
    seen = {}
    unique = []
    for name in names:
        count = seen.get(name, 0) + 1
        seen[name] = count
        unique.append(name if count == 1 else f"{name}_{count}")
    return unique


def _column_bins(col_spans, left_bound, right_bound):
    """Compute half-open midpoint intervals separating adjacent numeric columns."""
    n = len(col_spans)
    bins = []
    for k, (cs, ce) in enumerate(col_spans):
        left = min(left_bound, cs) if k == 0 else (col_spans[k - 1][1] + cs) / 2.0
        right = max(right_bound, ce) if k == n - 1 else (ce + col_spans[k + 1][0]) / 2.0
        bins.append((left, right))
    return bins


def _align_header_words_dp(words, col_spans):
    """
    Partition ordered header words into ``len(col_spans)`` non-empty column names.

    Uses monotonic dynamic programming minimizing center offset, bin overflow,
    and wide internal whitespace gaps so arbitrary multi-word names and
    single-space adjacent headers (e.g. ``CH4inGs-Flo CH4inAq-Flo``) split
    strictly according to the data columns below them.
    """
    n_words = len(words)
    n_cols = len(col_spans)
    bins = _column_bins(col_spans, words[0][1], words[-1][2])
    centers = [(s + e) / 2.0 for s, e in col_spans]

    inf = float("inf")
    dp = [[inf] * (n_words + 1) for _ in range(n_cols + 1)]
    parent = [[-1] * (n_words + 1) for _ in range(n_cols + 1)]
    dp[0][0] = 0.0

    for k in range(n_cols):
        bl, br = bins[k]
        center = centers[k]
        # Each column receives >= 1 word, leaving >= (n_cols - 1 - k) words after.
        min_start = k
        max_end = n_words - (n_cols - 1 - k)
        for a in range(min_start, max_end):
            prev_cost = dp[k][a]
            if prev_cost == inf:
                continue
            gap_cost = 0.0
            gs = words[a][1]
            for b in range(a + 1, max_end + 1):
                if b > a + 1:
                    gap = words[b - 1][1] - words[b - 2][2]
                    if gap > 1:
                        gap_cost += 2.5 * (gap - 1)
                ge = words[b - 1][2]
                g_center = (gs + ge) / 2.0
                spill = max(0.0, bl - gs) + max(0.0, ge - br)
                cost = prev_cost + abs(g_center - center) + 4.0 * spill + gap_cost
                if cost < dp[k + 1][b]:
                    dp[k + 1][b] = cost
                    parent[k + 1][b] = a

    names = [""] * n_cols
    end = n_words
    for k in range(n_cols - 1, -1, -1):
        start = parent[k + 1][end]
        names[k] = " ".join(w[0] for w in words[start:end])
        end = start
    return names


def _parse_table_headers(header_line, idx_end, col_spans):
    """
    Infer column names dynamically from a header line and observed data spans.

    Never hardcodes variable names: handles 1-to-1 single-word headers,
    multi-word headers with single-space gaps between neighboring columns,
    unaligned synthetic headers separated by 2+ spaces, and zero-space merged
    headers via column-bin slicing.
    """
    n_cols = len(col_spans)
    tail = header_line[idx_end:]
    words = [
        (m.group(0), idx_end + m.start(), idx_end + m.end())
        for m in _WORD_RE.finditer(tail)
    ]

    if len(words) == n_cols:
        return _deduplicate_names([w[0] for w in words])

    if len(words) > n_cols:
        wide_groups = re.split(r"\s{2,}", tail.strip())
        # If the header is clearly not column-aligned with the numeric data
        # (last header word lies completely outside the last data column) and
        # splitting on 2+ spaces already matches column count, use it.
        last_cs, last_ce = col_spans[-1]
        not_aligned = words[-1][1] >= last_ce or words[-1][2] <= last_cs
        if len(wide_groups) == n_cols and not_aligned:
            return _deduplicate_names(wide_groups)
        return _deduplicate_names(_align_header_words_dp(words, col_spans))

    # Fewer whitespace words than data columns (e.g. touching headers or missing
    # names): partition header_line directly at column-bin midpoints.
    bins = _column_bins(col_spans, idx_end, max(len(header_line), col_spans[-1][1]))
    cuts = [idx_end]
    for k in range(1, n_cols):
        pos = int(round(bins[k][0]))
        best = pos
        for delta in (0, -1, 1, -2, 2):
            cand = pos + delta
            if cuts[-1] < cand < len(header_line) and header_line[cand].isspace():
                best = cand
                break
        cuts.append(max(cuts[-1], min(best, len(header_line))))
    cuts.append(len(header_line))

    names = []
    for k in range(n_cols):
        piece = " ".join(header_line[cuts[k] : cuts[k + 1]].split())
        names.append(piece or f"col_{k + 1}")
    return _deduplicate_names(names)


def _strip_outer_parens(unit):
    """Strip one balanced outer pair of parentheses from a unit label."""
    unit = unit.strip()
    if len(unit) >= 2 and unit[0] == "(" and unit[-1] == ")":
        depth = 0
        for i, ch in enumerate(unit):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and i < len(unit) - 1:
                    return unit
        if depth == 0:
            return unit[1:-1].strip()
    return unit


def _parse_table_units(unit_lines, col_spans, names, idx_end):
    """Extract per-column unit strings aligned beneath a table header."""
    if not unit_lines or not col_spans:
        return {}
    bins = _column_bins(
        col_spans,
        idx_end,
        max(col_spans[-1][1], *(len(ln) for ln in unit_lines)),
    )
    per_col = [[] for _ in col_spans]
    for line in unit_lines:
        if len(line) <= idx_end:
            continue
        for match in _UNIT_TOKEN_RE.finditer(line[idx_end:]):
            ts = idx_end + match.start()
            te = idx_end + match.end()
            center = (ts + te) / 2.0
            for k, (bl, br) in enumerate(bins):
                if bl <= center <= br or (k == len(bins) - 1 and center >= bl):
                    cs, ce = col_spans[k]
                    if te >= cs - 4 and ts <= ce + 4:
                        per_col[k].append(match.group(0))
                    break
    units = {}
    for name, tokens in zip(names, per_col):
        if tokens:
            unit = _strip_outer_parens(" ".join(tokens))
            if unit:
                units[name] = unit
    return units


def _normalize_element_labels(raw_fields, label_length):
    """
    Normalize element label indentation while preserving 8-char leading blanks.

    In T+H output, 5-character names are printed right-aligned in columns 4-8
    (3 leading blanks), while 8-character names occupy columns 1-8 as written in
    the deck (e.g. ``'C0001X01'`` alongside ``'   BND01'``).
    """
    if label_length == 8:
        return raw_fields
    indent = min(
        (len(s) - len(s.lstrip()) for s in raw_fields if s.strip()),
        default=0,
    )
    if indent == 0:
        return raw_fields
    return [s[indent:] for s in raw_fields]


def _extract_connection_labels(prefixes, header_line, label_length):
    """
    Split ``ELEM1`` and ``ELEM2`` prefixes for both 5- and 8-character names.

    In T+H connection tables, ``ELEM1`` occupies columns 0..7, column 8 is the
    separator (matching the right edge of ``ELEM1`` in the header), and ``ELEM2``
    occupies columns 9..16. Non-standard synthetic header layouts are also
    handled by locating a blank separator column across all rows.
    """
    e1_start = header_line.index("ELEM1")
    e1_end = e1_start + 5
    e2_start = header_line.index("ELEM2")
    e2_end = e2_start + 5

    def _is_sep(col):
        return all(
            col < len(p)
            and p[col] in (" ", "\t", "*")
            and p[:col].strip()
            and p[col + 1 :].strip()
            for p in prefixes
        )

    sep = next((c for c in range(e1_end, e2_start + 1) if _is_sep(c)), None)
    if sep is None:
        min_len = min((len(p) for p in prefixes), default=0)
        mid = (e1_end + e2_start) / 2.0
        candidates = [c for c in range(1, max(1, min_len - 1)) if _is_sep(c)]
        if candidates:
            sep = min(candidates, key=lambda c: abs(c - mid))

    if sep is None:
        labels = []
        for p in prefixes:
            parts = re.split(r"\s{2,}", p.strip())
            if len(parts) != 2:
                parts = p.split()
            if len(parts) == 2:
                labels.append([_strip_inactive(parts[0]), _strip_inactive(parts[1])])
            else:
                labels.append(
                    [
                        _strip_inactive(p[:e2_start]).lstrip(),
                        _strip_inactive(p[e2_start:]).lstrip(),
                    ]
                )
        return labels

    raw_e1 = [_strip_inactive(p[:sep]) for p in prefixes]
    raw_e2 = [_strip_inactive(p[sep + 1 :]) for p in prefixes]

    standard_8_layout = e1_end == 8 and e2_end == 17 and sep == 8
    if standard_8_layout:
        if label_length == 8:
            return [[a, b] for a, b in zip(raw_e1, raw_e2)]
        indent = min(
            (len(s) - len(s.lstrip()) for s in (*raw_e1, *raw_e2) if s.strip()),
            default=0,
        )
        if indent == 0:
            return [[a, b] for a, b in zip(raw_e1, raw_e2)]
        return [[a[indent:], b[indent:]] for a, b in zip(raw_e1, raw_e2)]

    # Non-standard synthetic header spacing: strip each column's common indent.
    e1 = _normalize_element_labels(raw_e1, label_length)
    e2 = _normalize_element_labels(raw_e2, label_length)
    return [[a, b] for a, b in zip(e1, e2)]


def _parse_indexed_table(chunk, header_idx, kind, label_length=None, parse_values=True):
    """
    Parse one indexed element or connection table starting at ``header_idx``.

    Returns ``(next_idx, names, units, labels, rows)`` where ``rows`` is ``None``
    when ``parse_values=False`` (used by :func:`inspect_out` to count rows and
    detect headers/units without allocating float arrays).
    """
    header_line = chunk[header_idx]
    idx_col = header_line.index("INDEX")
    idx_end = idx_col + 5

    unit_lines = []
    prefixes = []
    rows = [] if parse_values else None
    row_count = 0
    col_spans = None
    n_cols = None
    j = header_idx + 1

    while j < len(chunk):
        line = chunk[j]
        split = _split_index_row(line, idx_col)
        if split is not None:
            prefix, rest, rest_offset = split
            vals = None
            spans = None
            matched = False
            need_spans = row_count < _SPAN_SAMPLE_LIMIT
            if not need_spans and parse_values:
                toks = rest.split()
                if len(toks) == n_cols:
                    try:
                        vals = [float(x) for x in toks]
                        matched = True
                    except ValueError:
                        vals = None
            elif not need_spans and not parse_values:
                if len(rest.split()) == n_cols:
                    matched = True
            if not matched:
                scanned = _scan_numeric_tokens(
                    rest, base_offset=rest_offset, parse_values=parse_values
                )
                if scanned is not None:
                    vals, spans = scanned
                    matched = True
            if matched:
                cur_len = len(spans) if spans is not None else n_cols
                if n_cols is None:
                    n_cols = cur_len
                    col_spans = [list(sp) for sp in spans]
                elif cur_len != n_cols:
                    break
                elif spans is not None:
                    for k, (s, e) in enumerate(spans):
                        if s < col_spans[k][0]:
                            col_spans[k][0] = s
                        if e > col_spans[k][1]:
                            col_spans[k][1] = e
                row_count += 1
                if parse_values:
                    prefixes.append(prefix)
                    rows.append(vals)
                j += 1
                continue

        if (
            row_count > 0
            or _is_any_table_header(line)
            or line.lstrip()[:1] in ("@", "=")
        ):
            break
        if line.strip() and not _is_divider(line):
            unit_lines.append(line)
        j += 1

    if row_count == 0 or col_spans is None:
        return j, [], {}, [], rows if parse_values else 0

    span_tuples = [(s, e) for s, e in col_spans]
    names = _parse_table_headers(header_line, idx_end, span_tuples)
    units = _parse_table_units(unit_lines, span_tuples, names, idx_end)

    if not parse_values:
        return j, names, units, [], row_count

    if kind == "element":
        raw_fields = [_strip_inactive(p) for p in prefixes]
        labels = _normalize_element_labels(raw_fields, label_length)
    else:
        labels = _extract_connection_labels(prefixes, header_line, label_length)
    return j, names, units, labels, rows


def _parse_diffusive_table(chunk, header_idx, parse_values=True):
    """
    Parse a diffusive connection table (``ELEM1 ELEM2 PHASE COM ...``).

    Returns ``(next_idx, names, units, labels, rows_or_count)``.
    """
    header_line = chunk[header_idx]
    if header_idx + 1 >= len(chunk):
        return header_idx + 1, [], {}, [], [] if parse_values else 0

    pair_line = chunk[header_idx + 1]
    pairs = _DIFF_PAIR_RE.findall(pair_line)
    if not pairs:
        return header_idx + 1, [], {}, [], [] if parse_values else 0

    # Extract unit from the preceding title line (e.g. "MASS FLOW RATES (kg/s)...").
    table_unit = ""
    for back in range(header_idx - 1, max(-1, header_idx - 5), -1):
        prev = chunk[back].strip()
        if not prev:
            continue
        match = re.search(r"\(([^()]+)\)", prev)
        if match:
            table_unit = match.group(1).strip()
        break

    e1_start = header_line.index("ELEM1")
    e1_end = e1_start + 5
    e2_start = header_line.index("ELEM2")
    e2_end = e2_start + 5

    labels = []
    rows = [] if parse_values else None
    row_count = 0
    n_cols = None
    j = header_idx + 2

    while j < len(chunk):
        line = chunk[j]
        if len(line) > e2_end and not _is_divider(line):
            rest = line[e2_end:]
            scanned = _scan_numeric_tokens(
                rest, base_offset=e2_end, parse_values=parse_values
            )
            if scanned is not None:
                vals, spans = scanned
                cur_len = len(spans)
                if n_cols is None:
                    n_cols = cur_len
                elif cur_len != n_cols:
                    break
                row_count += 1
                if parse_values:
                    e1 = _strip_inactive(line[:e1_end]).lstrip()
                    e2 = _strip_inactive(line[e1_end:e2_end]).lstrip()
                    labels.append([e1, e2])
                    rows.append(vals)
                j += 1
                continue
        if (
            row_count > 0
            or _is_any_table_header(line)
            or line.lstrip()[:1] in ("@", "=")
        ):
            break
        j += 1

    if row_count == 0 or n_cols is None:
        return j, [], {}, [], rows if parse_values else 0

    names = [
        f"Diff_P{pairs[k][0]}_C{pairs[k][1]}" if k < len(pairs) else f"Diff_{k + 1}"
        for k in range(n_cols)
    ]
    names = _deduplicate_names(names)
    units = {name: table_unit for name in names} if table_unit else {}
    return j, names, units, labels, rows if parse_values else row_count


def _merge_table_columns(data, units, labels, t_names, t_units, t_labels, t_rows):
    """Merge a parsed table into ``(data, units, labels)`` safely by row identity."""
    arr = np.asarray(t_rows, dtype=float)
    if labels is None:
        labels = t_labels
        for k, var in enumerate(t_names):
            data.setdefault(var, arr[:, k])
            if var in t_units:
                units.setdefault(var, t_units[var])
        return labels

    if len(t_labels) != len(labels):
        return labels

    if t_labels == labels:
        order = None
    else:
        # Align rows when a subsequent table lists the same labels in another order,
        # or when a diffusive table prints 5-char truncated prefixes of 8-char names.
        def _key(lbl):
            return tuple(lbl) if isinstance(lbl, list) else lbl

        t_keys = [_key(x) for x in t_labels]
        base_keys = [_key(x) for x in labels]
        if len(set(t_keys)) == len(t_keys) and set(t_keys) == set(base_keys):
            pos = {k: idx for idx, k in enumerate(t_keys)}
            order = [pos[k] for k in base_keys]
        elif (
            labels
            and isinstance(labels[0], list)
            and all(
                t_a == a[:5].strip() and t_b == b[:5].strip()
                for (t_a, t_b), (a, b) in zip(t_labels, labels)
            )
        ):
            order = None
        else:
            return labels

    for k, var in enumerate(t_names):
        col = arr[:, k] if order is None else arr[order, k]
        data.setdefault(var, col)
        if var in t_units:
            units.setdefault(var, t_units[var])
    return labels


def _out_element_tables(chunk, label_length=None, include_units=False):
    """
    Merge every ELEMENT table in a print-out into ``{variable: array}``.

    Element names may carry embedded spaces (e.g. ``A00 0``) or leading spaces
    in 8-character decks (e.g. ``   BND01``), so names are sliced by the
    right-aligned INDEX column rather than whitespace-split.
    """
    data, units, labels = {}, {}, None
    i = 0
    while i < len(chunk):
        if not _is_elem_header(chunk[i]):
            i += 1
            continue
        next_i, t_names, t_units, t_labels, t_rows = _parse_indexed_table(
            chunk, i, kind="element", label_length=label_length, parse_values=True
        )
        if t_rows:
            labels = _merge_table_columns(
                data, units, labels, t_names, t_units, t_labels, t_rows
            )
        i = max(next_i, i + 1)
    if include_units:
        return data, labels, units
    return data, labels


def _out_connection_tables(chunk, label_length=None, include_units=False):
    """Merge every CONNECTION table (and diffusive flow table) of a print-out."""
    data, units, labels = {}, {}, None
    i = 0
    while i < len(chunk):
        line = chunk[i]
        if _is_conn_header(line):
            next_i, t_names, t_units, t_labels, t_rows = _parse_indexed_table(
                chunk,
                i,
                kind="connection",
                label_length=label_length,
                parse_values=True,
            )
            if t_rows:
                labels = _merge_table_columns(
                    data, units, labels, t_names, t_units, t_labels, t_rows
                )
            i = max(next_i, i + 1)
        elif _is_diff_header(line):
            next_i, t_names, t_units, t_labels, t_rows = _parse_diffusive_table(
                chunk, i, parse_values=True
            )
            if t_rows:
                labels = _merge_table_columns(
                    data, units, labels, t_names, t_units, t_labels, t_rows
                )
            i = max(next_i, i + 1)
        else:
            i += 1
    if include_units:
        return data, labels, units
    return data, labels


def _read_out_lines(filename):
    """Read a T+H main output (latin-1 safe) into a list of lines."""
    # Main solver output is latin-1 and may carry bytes invalid in UTF-8
    # (e.g. 0xd5), so decode latin-1 rather than open_file's utf-8 default.
    if hasattr(filename, "read"):
        text = filename.read()
        if isinstance(text, bytes):
            text = text.decode("latin-1", "replace")
    else:
        with open(filename, "r", encoding="latin-1", errors="replace") as f:
            text = f.read()
    return text.splitlines()


def _chunk_has_data(chunk, file_type):
    """Fast check whether a print-out chunk contains at least one data row."""
    for i, line in enumerate(chunk):
        if file_type == "element" and _is_elem_header(line):
            idx_col = line.index("INDEX")
            for d in chunk[i + 1 :]:
                split = _split_index_row(d, idx_col)
                if split is not None and _scan_numeric_tokens(
                    split[1], parse_values=False
                ):
                    return True
                if _is_any_table_header(d) or d.lstrip()[:1] in ("@", "="):
                    break
        elif file_type == "connection":
            if _is_conn_header(line):
                idx_col = line.index("INDEX")
                for d in chunk[i + 1 :]:
                    split = _split_index_row(d, idx_col)
                    if split is not None and _scan_numeric_tokens(
                        split[1], parse_values=False
                    ):
                        return True
                    if _is_any_table_header(d) or d.lstrip()[:1] in ("@", "="):
                        break
            elif _is_diff_header(line) and i + 1 < len(chunk):
                if _DIFF_PAIR_RE.findall(chunk[i + 1]):
                    e2_end = line.index("ELEM2") + 5
                    for d in chunk[i + 2 :]:
                        if (
                            len(d) > e2_end
                            and not _is_divider(d)
                            and _scan_numeric_tokens(d[e2_end:], parse_values=False)
                        ):
                            return True
                        if _is_any_table_header(d) or d.lstrip()[:1] in ("@", "="):
                            break
    return False


def _reorder_output(out, labels_order, file_type):
    """Reorder an output in O(N) for string/pair label sequences."""
    if labels_order is None:
        return out
    arr = np.asarray(labels_order)
    if file_type == "element" and arr.ndim == 1 and arr.dtype.kind in ("U", "S", "O"):
        if all(isinstance(x, str) for x in labels_order):
            lookup = {str(lbl): idx for idx, lbl in enumerate(out.labels)}
            if all(lbl in lookup for lbl in labels_order):
                return out[[lookup[lbl] for lbl in labels_order]]
    elif (
        file_type == "connection"
        and arr.ndim == 2
        and arr.shape[1] == 2
        and arr.dtype.kind in ("U", "S", "O")
    ):
        lookup = {(str(a), str(b)): idx for idx, (a, b) in enumerate(out.labels)}
        pairs = [(str(a), str(b)) for a, b in labels_order]
        if all(pair in lookup for pair in pairs):
            return out[[lookup[pair] for pair in pairs]]
    return out[labels_order]


def read_out(
    filename,
    file_type="element",
    labels_order=None,
    time_steps=None,
    *,
    label_length=None,
):
    """
    Read a T+H main ``.out`` file into element or connection outputs.

    With ``file_type="element"`` (default), merges every element table printed
    at each time step into :class:`ElementOutput`. With
    ``file_type="connection"`` (via
    ``toughio.read_output(..., file_format="tough+hydrate-out", connection=True)``),
    merges every connection table (and diffusive flow table when present) into
    :class:`ConnectionOutput`. Column names are inferred dynamically from each
    table's header and numeric columns without hardcoding variable names. Time
    is in seconds.
    """
    from ....core import ConnectionOutput, ElementOutput

    _validate_label_length(label_length)
    if file_type not in {"element", "connection"}:
        raise ValueError(f"unsupported file type: {file_type}")
    tables, out_cls = (
        (_out_element_tables, ElementOutput)
        if file_type == "element"
        else (_out_connection_tables, ConnectionOutput)
    )

    lines = _read_out_lines(filename)
    starts = [
        i for i, ln in enumerate(lines) if ln.lstrip().startswith("Output data after")
    ]
    if not starts:
        return [] if time_steps is None else _select_outputs([], time_steps)
    bounds = list(zip(starts, starts[1:] + [len(lines)]))

    if time_steps is not None:
        valid_bounds = [
            (s, e) for s, e in bounds if _chunk_has_data(lines[s:e], file_type)
        ]
        selected = _select_outputs(valid_bounds, time_steps)
        scalar = isinstance(time_steps, (int, np.integer))
        targets = [selected] if scalar else selected
        cache = {}
        outs = []
        for span in targets:
            if span not in cache:
                chunk = lines[span[0] : span[1]]
                data, labels = tables(chunk, label_length=label_length)
                out = out_cls(time=_out_time_seconds(chunk), data=data, labels=labels)
                cache[span] = _reorder_output(out, labels_order, file_type)
            outs.append(cache[span])
        return outs[0] if scalar else outs

    outs = []
    for s, e in bounds:
        chunk = lines[s:e]
        data, labels = tables(chunk, label_length=label_length)
        if not data:
            continue
        out = out_cls(time=_out_time_seconds(chunk), data=data, labels=labels)
        outs.append(_reorder_output(out, labels_order, file_type))
    return outs


def read_out_all(
    filename,
    *,
    labels_order=None,
    connection_labels_order=None,
    time_steps=None,
    label_length=None,
):
    """
    Read element and connection tables plus dynamically extracted units in one pass.

    Returns a dictionary with keys ``elements``, ``connections``,
    ``element_units``, and ``connection_units``. When ``time_steps`` is an
    integer, ``elements`` and ``connections`` hold a single output object (or
    ``None`` if that table kind is absent in the selected print-out).
    """
    from ....core import ConnectionOutput, ElementOutput

    _validate_label_length(label_length)
    lines = _read_out_lines(filename)
    starts = [
        i for i, ln in enumerate(lines) if ln.lstrip().startswith("Output data after")
    ]
    bounds = list(zip(starts, starts[1:] + [len(lines)]))

    scalar = isinstance(time_steps, (int, np.integer))
    if time_steps is not None:
        selected = _select_outputs(bounds, time_steps)
        targets = [selected] if scalar else selected
    else:
        targets = bounds

    elements = []
    connections = []
    element_units = {}
    connection_units = {}

    for s, e in targets:
        chunk = lines[s:e]
        t_sec = _out_time_seconds(chunk)
        e_data, e_labels, e_units = _out_element_tables(
            chunk, label_length=label_length, include_units=True
        )
        if e_data:
            e_out = ElementOutput(time=t_sec, data=e_data, labels=e_labels)
            elements.append(_reorder_output(e_out, labels_order, "element"))
            for k, v in e_units.items():
                element_units.setdefault(k, v)
        elif scalar:
            elements.append(None)

        c_data, c_labels, c_units = _out_connection_tables(
            chunk, label_length=label_length, include_units=True
        )
        if c_data:
            c_out = ConnectionOutput(time=t_sec, data=c_data, labels=c_labels)
            connections.append(
                _reorder_output(c_out, connection_labels_order, "connection")
            )
            for k, v in c_units.items():
                connection_units.setdefault(k, v)
        elif scalar:
            connections.append(None)

    return {
        "elements": elements[0] if scalar else elements,
        "connections": connections[0] if scalar else connections,
        "element_units": element_units,
        "connection_units": connection_units,
    }


def _inspect_chunk_tables(chunk, kind):
    """Extract variable names, units, and row count from one chunk without float arrays."""
    variables = []
    units = {}
    n_rows = 0
    seen = set()
    i = 0
    while i < len(chunk):
        line = chunk[i]
        if kind == "element" and _is_elem_header(line):
            next_i, t_names, t_units, _, count = _parse_indexed_table(
                chunk, i, kind="element", parse_values=False
            )
        elif kind == "connection" and _is_conn_header(line):
            next_i, t_names, t_units, _, count = _parse_indexed_table(
                chunk, i, kind="connection", parse_values=False
            )
        elif kind == "connection" and _is_diff_header(line):
            next_i, t_names, t_units, _, count = _parse_diffusive_table(
                chunk, i, parse_values=False
            )
        else:
            i += 1
            continue

        if count:
            if n_rows == 0:
                n_rows = count
            if count == n_rows:
                for var in t_names:
                    if var not in seen:
                        seen.add(var)
                        variables.append(var)
                        if var in t_units:
                            units[var] = t_units[var]
        i = max(next_i, i + 1)
    return variables, units, n_rows


def inspect_out(filename):
    """
    Inspect a T+H main ``.out`` file without loading full numeric arrays.

    Streams the file chunk by chunk, returning print-out times, whether element
    and connection tables are present, their dynamically detected variable names
    and units, and row counts.
    """
    times = []
    element_vars, element_units, n_elements = [], {}, 0
    conn_vars, conn_units, n_connections = [], {}, 0

    def _finish_chunk(chunk):
        nonlocal element_vars, element_units, n_elements
        nonlocal conn_vars, conn_units, n_connections
        times.append(_out_time_seconds(chunk))
        if not element_vars:
            element_vars, element_units, n_elements = _inspect_chunk_tables(
                chunk, "element"
            )
        if not conn_vars:
            conn_vars, conn_units, n_connections = _inspect_chunk_tables(
                chunk, "connection"
            )

    def _scan_stream(stream):
        # Stream chunk by chunk in O(1) memory once table schemas are known.
        # When element schema is found but connection tables have not appeared
        # yet, later chunks only retain time lines and any ELEM1 table section.
        chunk = None
        collecting_all = True
        in_conn_section = False
        time_lines_left = 0
        recent = deque(maxlen=4)

        for raw in stream:
            if isinstance(raw, bytes):
                raw = raw.decode("latin-1", "replace")
            line = raw.rstrip("\r\n")
            if line.lstrip().startswith("Output data after"):
                if chunk is not None:
                    _finish_chunk(chunk)
                collecting_all = not element_vars
                in_conn_section = False
                chunk = [line]
                time_lines_left = 0
                recent.clear()
                continue
            if chunk is None:
                continue
            if collecting_all or in_conn_section:
                chunk.append(line)
                continue
            if "TOTAL TIME (s)" in line:
                chunk.append(line)
                time_lines_left = 6
                recent.clear()
                continue
            if (
                not conn_vars
                and "ELEM1" in line
                and (_is_conn_header(line) or _is_diff_header(line))
            ):
                chunk.extend(recent)
                chunk.append(line)
                in_conn_section = True
                recent.clear()
                continue
            if time_lines_left > 0:
                chunk.append(line)
                time_lines_left -= 1
                recent.clear()
            else:
                recent.append(line)

        if chunk is not None:
            _finish_chunk(chunk)

    if hasattr(filename, "read"):
        _scan_stream(filename)
    else:
        with open(filename, "r", encoding="latin-1", errors="replace") as f:
            _scan_stream(f)

    return {
        "n_steps": len(times),
        "times": times,
        "has_elements": bool(element_vars),
        "has_connections": bool(conn_vars),
        "element_variables": element_vars,
        "element_units": element_units,
        "connection_variables": conn_vars,
        "connection_units": conn_units,
        "n_elements": n_elements,
        "n_connections": n_connections,
    }


def read_save(filename, file_type="element", labels_order=None, time_steps=None):
    """
    Read a T+H SAVE file -> ElementOutput at the saved time.

    SAVE files are INCON data blocks: records are parsed by the tough+hydrate input
    reader (fixed columns, Fortran numbers), then converted to element data.
    """
    from ...input.tough_hydrate import read_buffer
    from ...input.tough_hydrate._helpers import fortran_real
    from ....core import ElementOutput

    if file_type != "element":
        raise ValueError("TOUGH+HYDRATE reader supports element output only")

    if hasattr(filename, "read"):
        text = filename.read()
    else:
        with open(filename, encoding="latin-1") as f:
            text = f.read()

    lines = text.splitlines()
    header = lines[0] if lines else ""
    time = float(header.split()[-1]) if "time" in header.lower() else None
    label_length = 8 if len(lines) > 1 and lines[1][5:8].strip() else 5
    incon = read_buffer(text, label_length=label_length).get("initial_conditions", {})

    names = list(incon)
    values = [v.get("values", []) for v in incon.values()]
    data = {
        "porosity": np.array([v.get("porosity", np.nan) for v in incon.values()]),
        "state": np.array([v.get("phase_state", "") for v in incon.values()]),
    }
    for k in range(max((len(v) for v in values), default=0)):
        data[f"X{k + 1}"] = np.array([v[k] if k < len(v) else np.nan for v in values])

    permeability = [v.get("permeability") or [] for v in incon.values()]
    if names and all(len(k) == 3 for k in permeability):
        data["perm_x"], data["perm_y"], data["perm_z"] = np.transpose(permeability)

    # SAVE records carry the reference porosity after the 3 permeabilities (cols 117-131)
    records = []
    for line in lines[1::2]:
        if line.startswith((":::", "<<<")) or not line[:label_length].strip():
            break
        records.append(fortran_real(line[116:131], 8))
    if names and len(records) == len(names) and all(x is not None for x in records):
        data["porosity_ref"] = np.array(records)

    output = ElementOutput(time=time, data=data, labels=names)
    if labels_order is not None:
        output = output[labels_order]
    if time_steps is not None:
        return _select_outputs([output], time_steps)
    return output
