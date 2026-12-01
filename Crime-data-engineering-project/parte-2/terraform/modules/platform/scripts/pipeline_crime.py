"""Transforma as partições anuais do BancoVDE em trusted e refined Parquet."""

import csv
import json
import math
import re
import sys
from datetime import date, datetime, timezone


PHYSICAL_COLUMNS = [
    "uf", "municipio", "evento", "data_referencia", "agente", "arma",
    "faixa_etaria", "feminino", "masculino", "nao_informado",
    "total_vitima", "total", "total_peso", "abrangencia", "mes",
]
COUNT_COLUMNS = ("feminino", "masculino", "nao_informado", "total_vitima", "total")
NULL_TOKEN = "~"


def parse_raw_records(lines, year):
    """Lê o CSV LazySimpleSerDe da AV1 e produz registros tipados para o Glue.

    QUOTE_NONE é parte do contrato do conversor: a barra escapa delimitadores
    e barras literais; aspas são texto. O leitor CSV padrão do Spark não usa
    esse contrato. Esta função é executada nos workers via mapPartitions e é
    também usada pela referência local.
    """
    for line_number, line in enumerate(lines, 1):
        try:
            fields = next(csv.reader([line], quoting=csv.QUOTE_NONE, escapechar="\\", strict=True))
        except csv.Error as error:
            raise ValueError(f"CSV inválido na linha {line_number} da partição {year}") from error
        if fields == PHYSICAL_COLUMNS:
            continue
        if len(fields) != len(PHYSICAL_COLUMNS):
            raise ValueError(f"linha {line_number} da partição {year}: esperado 15 campos, recebido {len(fields)}")
        record = dict(zip(PHYSICAL_COLUMNS, (None if value == NULL_TOKEN else value for value in fields)))
        value = record["data_referencia"]
        if value is None or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is None:
            raise ValueError(f"data_referencia inválida na partição {year}")
        try:
            record["data_referencia"] = date.fromisoformat(value)
        except ValueError as error:
            raise ValueError(f"data_referencia inválida na partição {year}") from error
        if record["data_referencia"].year != int(year):
            raise ValueError(f"data_referencia fora do ano da partição {year}")
        for column in (*COUNT_COLUMNS, "mes"):
            value = record[column]
            if value is None:
                if column == "mes":
                    raise ValueError(f"mes obrigatório na partição {year}")
                continue
            if re.fullmatch(r"[+-]?[0-9]+", value) is None:
                raise ValueError(f"{column} deve ser inteiro na partição {year}")
            number = int(value)
            if not -(2**31) <= number < 2**31:
                raise ValueError(f"{column} fora do intervalo INT na partição {year}")
            record[column] = number
        if not 1 <= record["mes"] <= 12 or record["mes"] != record["data_referencia"].month:
            raise ValueError(f"mes inválido ou diferente da data_referencia na partição {year}")
        if record["total_peso"] is not None:
            try:
                record["total_peso"] = float(record["total_peso"])
            except ValueError as error:
                raise ValueError(f"total_peso deve ser numérico na partição {year}") from error
            if not math.isfinite(record["total_peso"]):
                raise ValueError(f"total_peso deve ser finito na partição {year}")
        yield tuple(record[column] for column in PHYSICAL_COLUMNS)


def trusted_schema():
    from pyspark.sql import types as T

    types = {
        "data_referencia": T.DateType(),
        "total_peso": T.DoubleType(),
        **{column: T.IntegerType() for column in (*COUNT_COLUMNS, "mes")},
    }
    return T.StructType([
        T.StructField(column, types.get(column, T.StringType()))
        for column in PHYSICAL_COLUMNS
    ])


def read_partition(spark, source, year):
    # textFile preserva a linha física; csv.reader aplica exatamente o mesmo
    # escaping de delimitadores do conversor, antes de construir o DataFrame.
    records = spark.sparkContext.textFile(source).mapPartitions(
        lambda lines: parse_raw_records(lines, year)
    )
    return spark.createDataFrame(records, trusted_schema()).cache()


def main():
    import boto3
    from awsglue.context import GlueContext
    from awsglue.utils import getResolvedOptions
    from pyspark.context import SparkContext
    from pyspark.sql import functions as F

    args = getResolvedOptions(
        sys.argv,
        ["RAW_BUCKET", "TRUSTED_BUCKET", "REFINED_BUCKET", "YEARS"],
    )
    raw_bucket = args["RAW_BUCKET"]
    trusted_bucket = args["TRUSTED_BUCKET"]
    refined_bucket = args["REFINED_BUCKET"]
    years = [year.strip() for year in args["YEARS"].split(",") if year.strip()]
    if not years or any(len(year) != 4 or not year.isdigit() for year in years):
        raise ValueError("YEARS deve conter ao menos um ano no formato AAAA")
    spark = GlueContext(SparkContext.getOrCreate()).spark_session
    spark.conf.set("spark.sql.session.timeZone", "UTC")

    reports = []
    for year in years:
        trusted = read_partition(spark, f"s3://{raw_bucket}/crime/ano={year}/", year)
        trusted_count = trusted.count()
        if trusted_count == 0:
            raise ValueError(f"partição {year} está vazia")

        refined = (
            trusted.filter(
                (F.col("evento") == "Homicídio doloso")
                & (F.col("abrangencia") == "Estadual")
            )
            .groupBy("uf")
            .agg(
                F.sum("total_vitima").cast("long").alias("vitimas"),
                F.countDistinct(
                    F.when(F.col("total_vitima").isNotNull(), F.col("mes"))
                ).cast("long").alias("meses_informados"),
            )
            .orderBy("uf")
            .cache()
        )
        refined_count = refined.count()
        if refined_count != 27:
            raise ValueError(f"partição {year} deveria conter 27 UFs, contém {refined_count}")

        # Cada execução substitui somente as partições solicitadas. Uma nova execução
        # recupera uma tentativa interrompida e não acrescenta linhas aos anos existentes.
        trusted.coalesce(1).write.mode("overwrite").option("compression", "snappy").parquet(
            f"s3://{trusted_bucket}/crime_parquet/ano={year}/"
        )
        refined.coalesce(1).write.mode("overwrite").option("compression", "snappy").parquet(
            f"s3://{refined_bucket}/homicidios_uf/ano={year}/"
        )

        reports.append({
            "ano": int(year),
            "linhas_trusted": trusted_count,
            "linhas_refined": refined_count,
            "vitimas": refined.agg(F.sum("vitimas")).first()[0],
        })
        trusted.unpersist()
        refined.unpersist()

    report = {
        "executado_em": datetime.now(timezone.utc).isoformat(),
        "anos": years,
        "particoes": reports,
        "modo": "overwrite da partição anual",
    }
    boto3.client("s3").put_object(
        Bucket=raw_bucket,
        Key="relatorios/pipeline-ultimo.json",
        Body=(json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        ContentType="application/json",
    )


if __name__ == "__main__":
    main()
