#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""
check_sensor_again.py - check the gain-table cap of every sensor driver.

Run from the root of ingenic-sdk (or pass --root). Read-only.

Most drivers map the ISP gain to a sensor gain code with this loop:

    struct again_lut *lut = sensor_again_lut;
    while (lut->gain <= sensor_attr.max_again) {
        if (isp_gain == 0) { *sensor_again = lut[0].value; return ...; }
        else if (isp_gain < lut->gain) { *sensor_again = (lut - 1)->value; ... }
        else if ((lut->gain == sensor_attr.max_again) && (isp_gain >= lut->gain)) {
            *sensor_again = lut->value; return lut->gain;
        }
        lut++;
    }
    return isp_gain;

The loop only ends cleanly if max_again is a table entry.  If it lies
between two entries, every request from the lower entry up leaves the loop
without writing *sensor_again (the caller then sends its preset, usually
gain code 0, to the sensor) and returns the raw request.  If it lies above
the last entry, the loop walks past the end of the table.

The script finds every 'while (...)' loop whose condition reads '->gain'
and models these forms:

  while (lut->gain <= X.F)  with the 'lut->gain == X.F' exit (above)
  while (lut->gain <  X.F)  isp_gain 0 handled before, '*sensor_again =
                            lut->value; return lut->gain;' after (mis4001)

where F is a max_* field (max_again, max_again_short, max_dgain; <= t31
naming) or again.max / again_short.max (t32/t33 naming).  It takes the
table the loop walks and every value the driver assigns to F, and runs the
loop for the requests that matter (0, each entry and its neighbours, the
cap and above).

The gain column is found by name in the table's struct, so tables with
more fields per row work too.  Cells and caps may be decimal, hex or (in
tables) float.  '#if 0' and '#ifdef'/'#ifndef' of the drivers' local
switches (CONFIG below) are evaluated against the file's own '#define's.
A loop in a function whose name is used nowhere else in the file is
counted as unused and not checked.  The caps are not tied to a mode: a
driver that picks another table per mode through an unused function shows
up as a finding (see the known list).

Findings:
  no-write   a request returns without writing the gain code
  past-end   the loop reads past the last table entry
  unchecked  a gain loop the script cannot model (other loop form, table,
             struct or cap not readable); it counts as a failure, never
             as clean

tools/check_sensor_again.known lists reviewed results (open findings with
their issue, loops checked by hand); they are printed with "known" and do
not fail.  Every other finding or unchecked loop fails, and so does a known
line the full-tree run no longer produces.  The summary counts every gain
loop: checked, unchecked, in unused functions, in switched-off branches.

Exit status: 0 = every loop checked and clean or known, 1 = new findings,
unchecked or stale known entries, 2 = usage error.
"""

import argparse
import os
import re
import sys

TREES = ("common/sensor",)

# bound fields: max_again, max_again_short, max_dgain (<= t31 naming) and
# again.max, again_short.max (t32/t33 naming)
FIELD = r"max_\w+|again(?:_short)?\.max"
LOOP = re.compile(r"while\s*\(\s*lut->gain\s*(<=|<)\s*(\w+)\.(" + FIELD + r")\s*\)")
ANYWHILE = re.compile(r"\bwhile\s*\(")
FUNC = re.compile(r"^[A-Za-z_][\w \t\*]*?\b(\w+)\s*\([^;{}]*\)\s*\{", re.M)
LUTPTR = re.compile(r"struct\s+(\w+)\s*\*\s*lut\s*=\s*&?\s*(\w+)")
CAPHIT = r"lut->gain\s*==\s*{attr}\.{field}\b"
LTTAIL = re.compile(r"\s*\}\s*\*sensor_again\s*=\s*lut->value\s*;\s*return\s+lut->gain\s*;")
STRUCT = re.compile(r"struct\s+(\w+)\s*\{([^{}]*)\}\s*;")
TABLE = re.compile(r"struct\s+(\w+)\s+(\w+)\s*\[\s*\w*\s*\]\s*=\s*\{")
ROW = re.compile(r"\{([^{}]*)\}")
ASSIGN = r"\.{field}\s*=(?!=)\s*([^,;]*)[,;]"


def strip_comments(src, config=True):
    src = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), src, flags=re.S)
    src = re.sub(r"//[^\n]*", "", src)
    return drop_if0(src, config)


# File-local switches of the vendor sensor drivers: each driver turns them on
# with '#define' near its top; no header or Makefile of the SDK defines them.
CONFIG = ("SENSOR_AGAIN_TABLE", "SENSOR_WDR_2_FRAME", "SENSOR_TEST", "SENSOR_HCG",
          "SENSOR_EXPO", "SENSOR_MIR_FLIP", "SENSOR_I2C_REG_8BIT", "SENSOR_I2C_REG_16BIT")


def drop_if0(src, config=True):
    """Blank dead preprocessor branches (line numbers are kept): '#if 0' and
    '#ifdef' / '#ifndef' of a CONFIG switch the file does (not) define."""
    defined = set(re.findall(r"^\s*#\s*define\s+(\w+)", src, re.M))
    out, stack = [], []  # stack entries: True live, False dead, None unknown
    for ln in src.split("\n"):
        s = ln.strip()
        m = re.match(r"#\s*(ifdef|ifndef|if|elif|else|endif)\b\s*(\w*)", s)
        drop = False
        if m:
            kw, arg = m.groups()
            if kw in ("ifdef", "ifndef"):
                st = None
                if config and arg in CONFIG:
                    st = (arg in defined) == (kw == "ifdef")
                stack.append(st)
                drop = st is not None
            elif kw == "if":
                stack.append(False if arg == "0" else None)
                drop = arg == "0"
            elif kw in ("else", "elif") and stack:
                if stack[-1] is not None:
                    stack[-1] = (not stack[-1]) if kw == "else" else (False if stack[-1] else None)
                    drop = True
            elif kw == "endif" and stack:
                drop = stack.pop() is not None
        dead = any(x is False for x in stack)
        out.append("" if dead or drop else ln)
    return "\n".join(out)


def fields(src):
    """struct name -> list of member names (in order)."""
    out = {}
    for m in STRUCT.finditer(src):
        names = []
        for decl in m.group(2).split(";"):
            decl = decl.strip()
            if not decl:
                continue
            for part in decl.split(","):
                w = re.findall(r"(\w+)\s*(?:\[[^]]*\])?\s*$", part.strip())
                names.append(w[0] if w else None)
        out[m.group(1)] = names
    return out


def tables(src):
    """table name -> (struct name, list of gain values or None if unparsable)."""
    fl = fields(src)
    out = {}
    for m in TABLE.finditer(src):
        sname, tname = m.group(1), m.group(2)
        end = src.find("};", m.end())
        names = fl.get(sname)
        gains = None
        if names and "gain" in names:
            gi = names.index("gain")
            gains = []
            for row in ROW.findall(src[m.end():end]):
                cells = [c.strip() for c in row.split(",") if c.strip()]
                try:
                    if len(cells) != len(names):
                        raise ValueError(row)
                    gains.append(cnum(cells[gi]))
                except ValueError:
                    gains = None
                    break
        out[tname] = (sname, gains)
    return out


def cnum(tok):
    """C integer or float literal as the unsigned int member gets it."""
    try:
        return int(tok, 0)
    except ValueError:
        if re.fullmatch(r"\d+\.\d*(?:[eE][-+]?\d+)?[fF]?", tok):
            return int(float(tok.rstrip("fF")))  # C truncates toward zero
        raise


def caps(src, field, seen=()):
    """Values assigned to <attr>.<field>: (sorted ints, list of unreadable right-hand sides).

    A field that is never assigned keeps its static zero (cap 0).  A plain
    copy of another max_again field takes that field's values, a copy of
    itself is a no-op, and 'lut[...].gain' is an entry of the walked table
    by construction.  The vendor placeholder 'xxxx' (it would not compile;
    it only sits in '#ifdef SENSOR_WDR_2_FRAME' branches that no file
    enables) is ignored.
    """
    vals, bad = set(), []
    for rhs in re.findall(ASSIGN.format(field=re.escape(field)), src):
        rhs = rhs.strip()
        if not rhs:
            continue  # vendor placeholder 'x = ;' (would not compile)
        try:
            vals.add(int(rhs, 0))
            continue
        except ValueError:
            pass
        if re.fullmatch(r"x+", rhs) or re.fullmatch(r"lut\[[^]]*\]\.gain", rhs):
            continue
        ref = re.fullmatch(r"\w+\.(" + FIELD + r")", rhs)
        if ref and ref.group(1) == field:
            continue
        if ref and ref.group(1) not in seen:
            v, b = caps(src, ref.group(1), seen + (field,))
            vals.update(v)
            bad += b
        else:
            bad.append(rhs)
    if not vals and not bad:
        vals.add(0)
    return sorted(vals), bad


def run(lut, cap, g):
    """Model of the loop. Returns (written, past_end)."""
    i = 0
    while True:
        if i >= len(lut):
            return False, True
        if not lut[i] <= cap:
            return False, False
        if g == 0:
            return True, False
        if g < lut[i]:
            return True, False
        if lut[i] == cap and g >= lut[i]:
            return True, False
        i += 1


def run_lt(lut, cap, g):
    """Model of the '<' form (mis4001): isp_gain 0 is handled before the
    loop, 'while (lut->gain < cap) { if (g < lut->gain) write lut - 1; lut++; }'
    then 'write lut'.  It always writes; returns (written, past_end)."""
    if g == 0:
        return True, False
    i = 0
    while True:
        if i >= len(lut):
            return False, True
        if not lut[i] < cap:
            return True, False
        if g < lut[i]:
            return True, False
        i += 1


def cond_end(src, i):
    """Index after the ')' that closes the '(' at src[i - 1]."""
    depth = 1
    while i < len(src) and depth:
        depth += {"(": 1, ")": -1}.get(src[i], 0)
        i += 1
    return i


def gain_loops(src):
    """Every 'while (...)' whose condition reads '->gain': (start, condition)."""
    for m in ANYWHILE.finditer(src):
        end = cond_end(src, m.end())
        cond = src[m.end():end - 1]
        if "->gain" in cond:
            yield m.start(), end, cond


def live(src, pos):
    """False if the function around pos is static-free dead code: its name
    is not used anywhere else in the file (no ops table, no call, no
    EXPORT_SYMBOL)."""
    fn = None
    for m in FUNC.finditer(src, 0, pos):
        fn = m.group(1)
    if fn is None:
        return True
    return len(re.findall(r"\b%s\b" % re.escape(fn), src)) > 1


def probes(lut, cap):
    p = {0, cap, cap + 1, cap * 2, 0xffffffff}
    for v in lut:
        p.update((v - 1, v, v + 1))
    return sorted(x for x in p if x >= 0)


def check_file(path, rel):
    """Returns (findings, checked loop count, skipped loops, dead loop count,
    loops in switched-off branches)."""
    raw = open(path, errors="replace").read()
    src = strip_comments(raw)
    off = sum(1 for _ in gain_loops(strip_comments(raw, config=False))) - sum(1 for _ in gain_loops(src))
    tabs = tables(src)
    found, skipped, checked, dead = [], [], 0, 0
    for start, end, cond in gain_loops(src):
        line = src.count("\n", 0, start) + 1
        m = LOOP.match(src, start)

        def skip(field, why):
            skipped.append((rel, line, field, why))

        if not live(src, start):
            dead += 1
            continue
        if not m:
            skip("-", "loop form not modelled: while (%s)" % " ".join(cond.split()))
            continue
        op, attr, field = m.group(1), m.group(2), m.group(3)
        head = src[max(0, start - 400):start]
        body = src[end:end + 800]
        ptrs = LUTPTR.findall(head)
        if not ptrs:
            skip(field, "no 'struct ... *lut = table' before the loop")
            continue
        sname, tname = ptrs[-1]
        if tname not in tabs:
            skip(field, "table %s not found" % tname)
            continue
        if op == "<=":
            model = run
            if not re.search(CAPHIT.format(attr=attr, field=re.escape(field)), body):
                skip(field, "loop body has no 'lut->gain == %s.%s' exit" % (attr, field))
                continue
        else:
            model = run_lt
            close = body.find("\n\t}")
            if (close < 0 or not LTTAIL.match(body, close)
                    or not re.search(r"if\s*\(\s*isp_gain\s*==\s*0\s*\)", head)):
                skip(field, "'<' loop without the isp_gain 0 case before it or the 'lut->value' write after it")
                continue
        lut = tabs[tname][1]
        if not lut:
            skip(field, "table %s (struct %s) has no readable gain column" % (tname, sname))
            continue
        cvals, bad = caps(src, field)
        if bad:
            skip(field, "%s set from an expression: %s" % (field, "; ".join(bad)))
            continue
        checked += 1
        for cap in cvals:
            nowrite = [g for g in probes(lut, cap) if model(lut, cap, g) == (False, False)]
            past = [g for g in probes(lut, cap) if model(lut, cap, g)[1]]
            if past:
                found.append((rel, line, field, cap, "past-end",
                              "cap above the last entry %d" % lut[-1]))
            elif nowrite:
                lo = max(v for v in lut if v <= cap)
                hi = min((v for v in lut if v > cap), default=None)
                found.append((rel, line, field, cap, "no-write",
                              "not an entry (between %d and %s), requests >= %d" % (lo, hi, min(nowrite))))
    return found, checked, skipped, dead, off


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--root", default=".")
    ap.add_argument("--known", default=None,
                    help="list of known results (default: tools/check_sensor_again.known next to the script)")
    ap.add_argument("files", nargs="*", help="driver files (default: every driver in common/sensor)")
    a = ap.parse_args(argv)
    files = a.files
    if not files:
        files = []
        for t in TREES:
            d = os.path.join(a.root, t)
            if not os.path.isdir(d):
                continue
            for dp, _, fn in os.walk(d):
                files += [os.path.join(dp, f) for f in fn if f.endswith(".c")]
    findings, skipped, checked, dead, off = [], [], 0, 0, 0
    for f in sorted(files):
        fd, n, sk, dd, oo = check_file(f, os.path.relpath(f, a.root))
        off += oo
        findings += fd
        checked += n
        skipped += sk
        dead += dd
    known = {}
    kpath = a.known or os.path.join(os.path.dirname(os.path.abspath(__file__)), "check_sensor_again.known")
    if os.path.exists(kpath):
        for ln in open(kpath):
            ln = ln.split("#", 1)[0].split()
            if ln:
                known[tuple(ln[:4])] = False
    bad = 0
    for rel, line, field, cap, kind, why in findings:
        k = (rel, field, kind, str(cap))
        tag = "known " if k in known else ""
        bad += k not in known
        if k in known:
            known[k] = True
        print("%s:%d: %s%s %s = %d: %s" % (rel, line, tag, kind, field, cap, why))
    for rel, line, field, why in skipped:
        k = (rel, field, "unchecked", "-")
        tag = "known " if k in known else ""
        bad += k not in known
        if k in known:
            known[k] = True
        print("%s:%d: %sunchecked %s: %s" % (rel, line, tag, field, why))
    if not a.files:
        for k, seen in known.items():
            if seen is False:
                bad += 1
                print("%s: stale known entry: %s" % (os.path.relpath(kpath, a.root), " ".join(k)))
    nknown = sum(1 for v in known.values() if v)
    print("check_sensor_again: %d files, %d gain loops: %d checked, %d unchecked, "
          "%d in unused functions, %d in switched-off branches; %d findings, %d known, %d failing"
          % (len(files), checked + len(skipped) + dead + off, checked, len(skipped), dead, off,
             len(findings), nknown, bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
