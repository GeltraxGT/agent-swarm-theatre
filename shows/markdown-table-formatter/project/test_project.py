import unittest

from table import format_table


class TestFormatTable(unittest.TestCase):
    def test_basic_table(self):
        result = format_table(["Name", "Age"], [["Alice", "30"], ["Bob", "5"]])
        self.assertEqual(
            result,
            "| Name  | Age |\n"
            "| --- | --- |\n"
            "| Alice | 30  |\n"
            "| Bob   | 5   |",
        )

    def test_no_trailing_newline_and_single_header(self):
        result = format_table(["A"], [["1"]])
        self.assertEqual(result, "| A |\n| --- |\n| 1 |")
        self.assertFalse(result.endswith("\n"))

    def test_ragged_row_padded_with_empty_cells(self):
        result = format_table(["Name", "Age", "City"], [["Alice", "30"], ["Bob"]])
        self.assertEqual(
            result,
            "| Name  | Age | City |\n"
            "| --- | --- | --- |\n"
            "| Alice | 30  |      |\n"
            "| Bob   |     |      |",
        )

    def test_extra_cells_truncated_to_header_width(self):
        result = format_table(["A", "B"], [["1", "2", "3"]])
        self.assertEqual(result, "| A | B |\n| --- | --- |\n| 1 | 2 |")

    def test_pipe_in_cell_and_header_escaped(self):
        result = format_table(["a|b", "Note"], [["x|y", "ok"]])
        self.assertEqual(
            result,
            "| a\\|b | Note |\n"
            "| --- | --- |\n"
            "| x\\|y | ok   |",
        )

    def test_align_separators_and_cell_alignment(self):
        result = format_table(
            ["L", "C", "Right"],
            [["a", "b", "c"], ["longer", "mid", "x"]],
            align=["left", "centre", "right"],
        )
        self.assertEqual(
            result,
            "| L      |  C  | Right |\n"
            "| :--- | :---: | ---: |\n"
            "| a      |  b  |     c |\n"
            "| longer | mid |     x |",
        )

    def test_centre_alias_center(self):
        result = format_table(["C"], [["x"]], align=["center"])
        self.assertEqual(result, "| C |\n| :---: |\n| x |")

    def test_column_width_fits_widest_cell_single_space_padding(self):
        result = format_table(["H"], [["a"], ["longest"]])
        self.assertEqual(
            result,
            "| H       |\n"
            "| --- |\n"
            "| a       |\n"
            "| longest |",
        )

    def test_empty_rows_still_renders_header_and_separator(self):
        self.assertEqual(
            format_table(["Name", "Age"], []),
            "| Name | Age |\n| --- | --- |",
        )

    def test_non_string_cells_and_stripping_and_newlines(self):
        result = format_table(["Name", "Age"], [["  Alice\nSmith  ", 30]])
        self.assertEqual(
            result,
            "| Name        | Age |\n"
            "| --- | --- |\n"
            "| Alice Smith | 30  |",
        )

    def test_invalid_inputs_raise_value_error(self):
        with self.assertRaises(ValueError):
            format_table([], [["1"]])
        with self.assertRaises(ValueError):
            format_table(["A", "B"], [["1", "2"]], align=["left"])
        with self.assertRaises(ValueError):
            format_table(["A"], [["1"]], align=["sideways"])


if __name__ == "__main__":
    unittest.main()
