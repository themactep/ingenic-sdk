#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""
Tests for tools/check_sensor_again.py. Standard library only:

    python3 tools/tests/test_check_sensor_again.py

The small drivers below are written for the tests; the last tests run the
script over the whole SDK and expect no finding outside the known list
(guard for the class of t30 sc1235, max_again 256410 between the entries
256041 and 256435) and a failure for a stale known entry.
"""

import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
TOOL = os.path.join(ROOT, "tools", "check_sensor_again.py")

DRIVER = """
%(struct)s
struct again_lut sensor_again_lut[] = {
%(lut)s
};
struct tx_isp_sensor_attribute sensor_attr = {
	.max_again = %(cap)s,
};
unsigned int sensor_alloc_again(unsigned int isp_gain, unsigned char shift, unsigned int *sensor_again) {
	struct again_lut *lut = sensor_again_lut;
	while (lut->gain <= sensor_attr.max_again) {
		if (isp_gain == 0) {
			*sensor_again = lut[0].value;
			return lut[0].gain;
		} else if (isp_gain < lut->gain) {
			*sensor_again = (lut - 1)->value;
			return (lut - 1)->gain;
		} else {
			if ((lut->gain == sensor_attr.max_again) && (isp_gain >= lut->gain)) {
				*sensor_again = lut->value;
				return lut->gain;
			}
		}
		lut++;
	}
	return isp_gain;
}
static struct tx_isp_sensor_ctrl ctrl = { .alloc_again = sensor_alloc_again, };
static int sensor_probe(void) { sensor_attr.max_again = %(cap2)s; return 0; }
"""

STRUCT2 = "struct again_lut {\n\tunsigned int value;\n\tunsigned int gain;\n};"
# gc2063-style row: index, four register values, gain (gain is not the 2nd field)
STRUCT6 = ("struct again_lut {\n\tint index;\n\tunsigned int regb4;\n\tunsigned int regb3;\n"
           "\tunsigned int dpc;\n\tunsigned int blc;\n\tunsigned int gain;\n};")
LUT6 = ("\t{0x0, 0x0, 0x0, 0x1, 0x0, 0},\n\t{0x1, 0x0, 0x10, 0x1, 0xc, 65536},\n"
        "\t{0x2, 0x1, 0x10, 0x1, 0xc, 242511},\n\t{0x3, 0x1, 0x20, 0x1, 0xc, 262419},")
LUT = "\t{0x10, 0},\n\t{0x20, 65536},\n\t{0xf0, 256041},\n\t{0xf1, 256435},"


# t32/t33 naming: X.again.max / X.again_short.max, cap set per mode
DRIVER32 = """
struct again_lut {
	unsigned int value;
	unsigned int gain;
};
struct again_lut xx_again_lut[] = {
%(lut)s
};
struct tx_isp_sensor_attribute xx_attr;
unsigned int xx_alloc_again%(sfx)s(unsigned int isp_gain, unsigned char shift, unsigned int *sensor_again)
{
	struct again_lut *lut = xx_again_lut;
	while (lut->gain <= xx_attr.%(field)s) {
		if (isp_gain == 0) {
			*sensor_again = lut[0].value;
			return lut[0].gain;
		} else if (isp_gain < lut->gain) {
			*sensor_again = (lut - 1)->value;
			return (lut - 1)->gain;
		} else {
			if ((lut->gain == xx_attr.%(field)s) && (isp_gain >= lut->gain)) {
				*sensor_again = lut->value;
				return lut->gain;
			}
		}
		lut++;
	}
	return isp_gain;
}
%(extra)s
static struct tx_isp_sensor_ctrl ctrl = { .alloc_again = xx_alloc_again, };
static int xx_setting_select(int mode)
{
	switch (mode) {
	case 0:
		xx_attr.%(field)s = %(cap)s;
		break;
	case 1:
		xx_attr.%(field)s = %(cap2)s;
		xx_attr.again_short.max = ;
		break;
	}
	return 0;
}
"""

# mis4001 form: isp_gain 0 before the loop, '<' bound, write after the loop
DRIVERLT = """
struct again_lut {
	unsigned int value;
	unsigned int gain;
};
struct again_lut sensor_again_lut[] = {
%(lut)s
};
struct tx_isp_sensor_attribute sensor_attr = {
	.max_again = %(cap)s,
};
unsigned int sensor_alloc_again(unsigned int isp_gain, unsigned char shift, unsigned int *sensor_again)
{
	struct again_lut *lut = sensor_again_lut;

	if (isp_gain == 0) {
		*sensor_again = lut->value;
		return 0;
	}

	while (lut->gain < sensor_attr.max_again) {
		if (isp_gain < lut->gain) {
			*sensor_again = (lut - 1)->value;
			return (lut - 1)->gain;
		}
		lut++;
	}

	*sensor_again = lut->value;
	return lut->gain;
}
static struct tx_isp_sensor_ctrl ctrl = { .alloc_again = sensor_alloc_again, };
"""


def run(files, *extra):
    p = subprocess.run([sys.executable, "-I", TOOL, "--root", ROOT] + list(extra) + files,
                       capture_output=True, text=True)
    return p.returncode, p.stdout


class T(unittest.TestCase):
    def write(self, text):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        f = os.path.join(d.name, "fx.c")
        with open(f, "w") as fh:
            fh.write(text)
        return f

    def drv32(self, **kw):
        kw.setdefault("lut", LUT)
        kw.setdefault("field", "again.max")
        kw.setdefault("sfx", "")
        kw.setdefault("extra", "")
        kw.setdefault("cap2", kw.get("cap"))
        return self.write(DRIVER32 % kw)

    def drv(self, **kw):
        kw.setdefault("lut", LUT)
        kw.setdefault("struct", STRUCT2)
        kw.setdefault("cap2", kw.get("cap"))
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        f = os.path.join(d.name, "fx.c")
        with open(f, "w") as fh:
            fh.write(DRIVER % kw)
        return f

    def test_entry_is_clean(self):
        rc, out = run([self.drv(cap=256041)])
        self.assertEqual(rc, 0, out)

    def test_cap_between_entries(self):
        rc, out = run([self.drv(cap=256410)])  # the t30 sc1235 value
        self.assertEqual(rc, 1, out)
        self.assertIn("no-write max_again = 256410", out)
        self.assertIn("requests >= 256041", out)

    def test_probe_value_checked(self):
        rc, out = run([self.drv(cap=256041, cap2=262144)])
        self.assertEqual(rc, 1, out)
        self.assertIn("past-end max_again = 262144", out)

    def test_if0_entries_ignored(self):
        lut = "#if 0\n\t{0x7f, 300000},\n#endif\n" + LUT
        rc, out = run([self.drv(cap=300000, lut=lut)])
        self.assertEqual(rc, 1, out)
        self.assertIn("past-end", out)

    def test_six_field_table(self):
        kw = dict(struct=STRUCT6, lut=LUT6)
        rc, out = run([self.drv(cap=242511, **kw)])
        self.assertEqual(rc, 0, out)
        self.assertIn("1 checked, 0 unchecked", out)
        rc, out = run([self.drv(cap=261402, **kw)])  # the t41 gc2063 value
        self.assertEqual(rc, 1, out)
        self.assertIn("no-write max_again = 261402", out)
        self.assertIn("between 242511 and 262419", out)

    def test_hex_cap(self):
        rc, out = run([self.drv(cap="0x3e829")])  # 256041
        self.assertEqual(rc, 0, out)
        rc, out = run([self.drv(cap="0x3e9a6")])  # 256422, between two entries
        self.assertEqual(rc, 1, out)
        self.assertIn("no-write max_again = 256422", out)

    def test_unparsable_table_fails(self):
        lut = "\t{0x10, 0},\n\t{0x20, GAIN_2X},"
        rc, out = run([self.drv(cap=256041, lut=lut)])
        self.assertEqual(rc, 1, out)
        self.assertIn("unchecked max_again", out)
        self.assertIn("0 checked, 1 unchecked", out)

    def test_struct_without_gain_fails(self):
        st = "struct again_lut {\n\tunsigned int value;\n\tunsigned int g;\n};"
        rc, out = run([self.drv(cap=256041, struct=st)])
        self.assertEqual(rc, 1, out)
        self.assertIn("no readable gain column", out)

    def test_expression_cap_fails(self):
        rc, out = run([self.drv(cap=256041, cap2="sensor_max_gain()")])
        self.assertEqual(rc, 1, out)
        self.assertIn("set from an expression", out)

    def test_t32_again_max(self):
        rc, out = run([self.drv32(cap=256041)])
        self.assertEqual(rc, 0, out)
        self.assertIn("1 checked, 0 unchecked", out)
        rc, out = run([self.drv32(cap=256041, cap2=256410)])  # second mode between entries
        self.assertEqual(rc, 1, out)
        self.assertIn("no-write again.max = 256410", out)

    def test_t32_again_short_max(self):
        rc, out = run([self.drv32(field="again_short.max", cap="0x3e829", cap2=300000)])
        self.assertEqual(rc, 1, out)
        self.assertIn("past-end again_short.max = 300000", out)

    def test_unused_function_counted(self):
        # same loop in a function nothing references: counted, not checked
        rc, out = run([self.drv32(cap=256041, sfx="_dag")])
        self.assertEqual(rc, 0, out)
        self.assertIn("1 gain loops: 0 checked, 0 unchecked, 1 in unused functions", out)

    def test_switched_off_branch_counted(self):
        f = self.write("//#define SENSOR_AGAIN_TABLE\n#ifdef SENSOR_AGAIN_TABLE\n"
                       + DRIVER32 % dict(lut=LUT, field="again.max", sfx="", extra="", cap=256410, cap2=256410)
                       + "#endif\n")
        rc, out = run([f])
        self.assertEqual(rc, 0, out)
        self.assertIn("1 in switched-off branches", out)
        f = self.write("#define SENSOR_AGAIN_TABLE\n#ifdef SENSOR_AGAIN_TABLE\n"
                       + DRIVER32 % dict(lut=LUT, field="again.max", sfx="", extra="", cap=256410, cap2=256410)
                       + "#endif\n")
        rc, out = run([f])
        self.assertEqual(rc, 1, out)
        self.assertIn("no-write again.max = 256410", out)

    def test_lt_form(self):
        rc, out = run([self.write(DRIVERLT % dict(lut=LUT, cap=256435))])
        self.assertEqual(rc, 0, out)
        self.assertIn("1 checked, 0 unchecked", out)
        rc, out = run([self.write(DRIVERLT % dict(lut=LUT, cap=262144))])
        self.assertEqual(rc, 1, out)
        self.assertIn("past-end max_again = 262144", out)

    def test_other_loop_form_fails(self):
        # a gain loop of a form the script does not model must not pass silently
        extra = ("unsigned int yy(unsigned int g)\n{\n\tstruct again_lut *lut = xx_again_lut;\n"
                 "\twhile (lut->gain < g && lut->value) lut++;\n\treturn lut->gain;\n}\n"
                 "static void *p = yy;\n")
        rc, out = run([self.drv32(cap=256041, extra=extra)])
        self.assertEqual(rc, 1, out)
        self.assertIn("unchecked -: loop form not modelled", out)

    def test_known_list(self):
        f = self.drv(cap=256410)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        k = os.path.join(d.name, "known")
        with open(k, "w") as fh:
            fh.write("# test\n%s max_again no-write 256410 # reason\n" % os.path.relpath(f, ROOT))
        rc, out = run([f], "--known", k)
        self.assertEqual(rc, 0, out)
        self.assertIn("known no-write max_again = 256410", out)
        self.assertIn("1 known, 0 failing", out)
        rc, out = run([self.drv(cap=256410)], "--known", k)  # other file: not covered
        self.assertEqual(rc, 1, out)

    def test_sdk_tree(self):
        rc, out = run([])
        self.assertEqual(rc, 0, out)

    def test_sdk_tree_stale_known_fails(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        k = os.path.join(d.name, "known")
        with open(os.path.join(ROOT, "tools", "check_sensor_again.known")) as src, open(k, "w") as fh:
            fh.write(src.read() + "common/sensor/t30/sc1235.c max_again no-write 256410 # fixed\n")
        rc, out = run([], "--known", k)
        self.assertEqual(rc, 1, out)
        self.assertIn("stale known entry: common/sensor/t30/sc1235.c", out)


if __name__ == "__main__":
    unittest.main()
