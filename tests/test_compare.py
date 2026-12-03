"""End-to-end tests through the same CLI shown in the README."""

import csv
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.catalog = self.folder / "catalog.csv"
        self.supplier = self.folder / "supplier.csv"
        self.report = self.folder / "result.csv"

    def run_cli(self, output=None):
        return subprocess.run(
            [sys.executable, str(ROOT / "compare.py"), str(self.catalog),
             str(self.supplier), "--output", str(output or self.report)],
            cwd=self.folder, capture_output=True, encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )

    def read_report(self):
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        with self.report.open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream, delimiter=";"))

    def inputs(self, catalog, supplier):
        self.catalog.write_text(catalog, encoding="utf-8-sig")
        self.supplier.write_text(supplier, encoding="utf-8-sig")

    def test_assignment(self):
        self.catalog = ROOT / "examples/catalog.csv"
        self.supplier = ROOT / "examples/supplier.csv"
        rows = self.read_report()
        # Expected values transcribed from the brief, independently of the parser.
        expected = [
            ("PBM-101", "Изменено: цена, остаток", "240.00", "260.00", "6", "9", "да", "1, 10"),
            ("PBM-205", "Изменено: цена, остаток", "220.00", "240.00", "2", "20", "да", "2"),
            ("PBM-310", "На проверку", "1050.00", "", "4", "", "нет", "3, 4"),
            ("PBM-410", "Изменено: остаток", "900.00", "900.00", "3", "0", "нет", "5"),
            ("PBM-520", "На проверку", "1450.00", "", "2", "", "нет", "6"),
            ("PBM-700", "Без изменений", "600.00", "600.00", "8", "8", "да", "7"),
            ("PBM-810", "Новая", "", "1790.00", "", "4", "да", "8"),
            ("PBM-820", "На проверку", "", "", "", "", "нет", "9"),
        ]
        keys = ("Артикул", "Статус", "Цена была, ₽/шт", "Цена стала, ₽/шт",
                "Было, шт", "Стало, шт", "Доступен для публикации", "Строки прайса")
        self.assertEqual([tuple(row[k] for k in keys) for row in rows], expected)
        for index, reason in [(0, "дубль"), (2, "1100.00"), (2, "1180.00"),
                              (4, "пустая цена"), (7, "нулевой размер упаковки")]:
            self.assertIn(reason, rows[index]["Примечание"])

    def test_new_inputs_rounding_quoted_name_and_missing_sku(self):
        self.inputs("x;1,00;6\nold;1;5", ' X ;"Винт; М4";2.01;2;3\nZ;Шайба;3;1;0')
        x, old, z = self.read_report()
        self.assertEqual((x["Статус"], x["Цена стала, ₽/шт"], x["Стало, шт"], x["Название"]),
                         ("Изменено: цена", "1.01", "6", "Винт; М4"))
        self.assertEqual((old["Статус"], old["Стало, шт"]), ("Нет в прайсе", ""))
        self.assertEqual((z["Статус"], z["Доступен для публикации"]), ("Новая", "нет"))

    def test_bad_duplicate_blocks_valid_row_and_other_skus_still_compare(self):
        self.inputs("x;20;1\ny;5;0", "X;Трос;40;2;3\nx;Трос;;2;3\nY;Гайка;5;1;0")
        x, y = self.read_report()
        self.assertEqual((x["Статус"], x["Цена стала, ₽/шт"], x["Строки прайса"]),
                         ("На проверку", "", "1, 2"))
        self.assertEqual((y["Статус"], y["Доступен для публикации"]), ("Без изменений", "нет"))

    def test_equal_unit_results_do_not_hide_different_pack_offers(self):
        self.inputs("", "A;Рычаг;240;1;20\na;Рычаг;2400;10;2")
        row, = self.read_report()
        self.assertEqual((row["Статус"], row["Стало, шт"]), ("На проверку", ""))

    def test_unidentified_rows_and_catalog_conflicts(self):
        self.inputs("X;50;1\nx;70;1\n;42;1", "X;Трос;60;1;1\n;Цепь;75;1;4")
        x, missing_old, missing_new = self.read_report()
        self.assertEqual((x["Статус"], x["Строки каталога"], x["Доступен для публикации"]),
                         ("На проверку", "1, 2", "нет"))
        self.assertEqual((missing_old["Артикул"], missing_old["Строки каталога"]), ("", "3"))
        self.assertEqual((missing_new["Артикул"], missing_new["Строки прайса"]), ("", "2"))

    def test_invalid_file_leaves_previous_report_intact(self):
        self.inputs("", 'A;"unclosed;12;1;1')
        self.report.write_bytes(b"previous result")
        result = self.run_cli()
        self.assertEqual(result.returncode, 2)
        self.assertIn("строка 1", result.stderr)
        self.assertEqual(self.report.read_bytes(), b"previous result")

    def test_output_cannot_overwrite_input(self):
        self.inputs("A;1;1", "A;Гайка;1;1;2")
        before = self.catalog.read_bytes()
        self.assertEqual(self.run_cli(self.catalog).returncode, 2)
        self.assertEqual(self.catalog.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
