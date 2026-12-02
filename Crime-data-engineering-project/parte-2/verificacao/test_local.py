import csv
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dados"))
import pipeline_local
from pipeline_crime import PHYSICAL_COLUMNS, parse_raw_records

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "parte-1/dados"))
import converter_xlsx_para_csv as converter


class LocalPipelineTest(unittest.TestCase):
    def test_refined_uses_state_scope_and_preserves_missing_month(self):
        frame = pd.DataFrame([
            {"uf": "PE", "evento": "Homicídio doloso", "abrangencia": "Estadual", "total_vitima": 2, "mes": 1},
            {"uf": "PE", "evento": "Homicídio doloso", "abrangencia": "Estadual", "total_vitima": 3, "mes": 2},
            {"uf": "PE", "evento": "Homicídio doloso", "abrangencia": "Estadual", "total_vitima": None, "mes": 3},
            {"uf": "PE", "evento": "Homicídio doloso", "abrangencia": "Municipal", "total_vitima": 100, "mes": 1},
            {"uf": "PE", "evento": "Feminicídio", "abrangencia": "Estadual", "total_vitima": 50, "mes": 1},
        ])
        for index in range(26):
            frame.loc[len(frame)] = [f"U{index:02}", "Homicídio doloso", "Estadual", 0, 1]

        result = pipeline_local.refined(frame, 2024)
        pe = result[result["uf"] == "PE"].iloc[0]
        self.assertEqual(pe["vitimas"], 5)
        self.assertEqual(pe["meses_informados"], 2)

    def test_refined_is_deterministic(self):
        frame = pd.DataFrame([
            {"uf": f"U{index:02}", "evento": "Homicídio doloso", "abrangencia": "Estadual",
             "total_vitima": index, "mes": 1}
            for index in range(27)
        ])
        first = pipeline_local.refined(frame, 2024)
        second = pipeline_local.refined(frame.sample(frac=1, random_state=7), 2024)
        pd.testing.assert_frame_equal(first.reset_index(drop=True), second.reset_index(drop=True))


class RawContractTest(unittest.TestCase):
    def record(self, **changes):
        record = dict(zip(PHYSICAL_COLUMNS, [
            "PE", 'Cidade, "Norte" \\ Sul', "Homicídio doloso", "2024-01-01",
            '"Agente, A"', "~", "~", "0", "1", "~", "1", "~", "1.5", "Estadual", "1",
        ]))
        record.update(changes)
        return record

    def csv_lines(self, records):
        stream = io.StringIO()
        writer = csv.writer(stream, quoting=csv.QUOTE_NONE, escapechar="\\", lineterminator="\n")
        writer.writerow(PHYSICAL_COLUMNS)
        writer.writerows([record[column] for column in PHYSICAL_COLUMNS] for record in records)
        return stream.getvalue().splitlines()

    def test_actual_converter_roundtrip_preserves_text_null_zero_and_duplicates(self):
        records = []
        for index in range(27):
            record = self.record(uf=f"U{index:02}")
            source = {column: record[column] for column in converter.SOURCE_COLUMNS}
            source = {column: None if value == "~" else value for column, value in source.items()}
            records.append(source)
        records.append(records[0].copy())
        source_frame = pd.DataFrame(records, columns=converter.SOURCE_COLUMNS)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "BancoVDE_2024.csv"
            with patch.object(converter.pd, "read_excel", return_value=source_frame.copy()):
                count, _ = converter.convert_year(Path("source.xlsx"), 2024, path, False)
            with path.open(encoding="utf-8", newline="") as stream:
                actual = list(parse_raw_records(stream, "2024"))
            frame = pipeline_local.read_raw(path, 2024)
        self.assertEqual(count, 28)
        self.assertEqual(len(actual), count)
        self.assertEqual(actual[0], actual[-1])
        row = dict(zip(PHYSICAL_COLUMNS, actual[0]))
        self.assertEqual(row["municipio"], records[0]["municipio"])
        self.assertEqual(row["agente"], records[0]["agente"])
        self.assertIsNone(row["arma"])
        self.assertIsNone(row["nao_informado"])
        self.assertEqual(row["feminino"], 0)
        self.assertEqual(row["total_peso"], 1.5)
        self.assertEqual(row["data_referencia"].isoformat(), "2024-01-01")
        result = pipeline_local.refined(frame, 2024)
        self.assertEqual(result["vitimas"].sum(), 28)
        self.assertEqual(result.loc[result["uf"] == "U00", "vitimas"].iloc[0], 2)

    def test_null_counts_stay_missing_in_refined(self):
        records = [self.record(uf=f"U{index:02}", total_vitima="~") for index in range(27)]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "BancoVDE_2024.csv"
            path.write_text("\n".join(self.csv_lines(records)) + "\n", encoding="utf-8")
            frame = pipeline_local.read_raw(path, 2024)
        result = pipeline_local.refined(frame, 2024)
        self.assertTrue(result["vitimas"].isna().all())
        self.assertTrue(result["meses_informados"].eq(0).all())

    def test_glue_parser_rejects_missing_invalid_or_inconsistent_month(self):
        for month in ("~", "", "0", "13", "2", "1.5", "invalido"):
            with self.subTest(month=month), self.assertRaisesRegex(ValueError, "mes"):
                list(parse_raw_records(self.csv_lines([self.record(mes=month)]), 2024))

    def test_glue_parser_rejects_invalid_types_and_dates(self):
        for changes, column in (
            ({"total_vitima": "inválido"}, "total_vitima"),
            ({"feminino": "1.5"}, "feminino"),
            ({"total": str(2**31)}, "total"),
            ({"total_peso": "inválido"}, "total_peso"),
            ({"total_peso": "inf"}, "total_peso"),
            ({"data_referencia": "~"}, "data_referencia"),
            ({"data_referencia": "2024-02-30"}, "data_referencia"),
            ({"data_referencia": "2025-01-01"}, "data_referencia"),
        ):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, column):
                list(parse_raw_records(self.csv_lines([self.record(**changes)]), 2024))

    def test_glue_parser_rejects_extra_fields_instead_of_truncating(self):
        lines = self.csv_lines([self.record()])
        lines[-1] += ",extra"
        with self.assertRaisesRegex(ValueError, "esperado 15 campos, recebido 16"):
            list(parse_raw_records(lines, 2024))


if __name__ == "__main__":
    unittest.main()
