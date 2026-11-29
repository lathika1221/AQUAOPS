"""SparkSession construction for three runtimes with one code path.

* ``local``  pyspark on a workstation / CI runner (Parquet tables on the local filesystem);
* ``glue``   AWS Glue 5.x job (Glue Data Catalog as metastore, Iceberg for silver tables);
* ``emr``    EMR Serverless 7.x job (same Glue Data Catalog, same Iceberg catalog).

Only ``local`` is exercised in this repository's tests. The Glue and EMR settings are the
documented ones for those runtimes; they are not validated until a job runs on AWS.
"""
from __future__ import annotations

import os
import sys
from typing import Any

# settings shared by every runtime; the reasons are in docs/p2/SPARK.md
COMMON_CONF = {
    "spark.sql.session.timeZone": "UTC",
    "spark.sql.adaptive.enabled": "true",                     # AQE: runtime re-planning from shuffle statistics
    "spark.sql.adaptive.coalescePartitions.enabled": "true",  # merge tiny post-shuffle partitions (fewer small files)
    "spark.sql.adaptive.skewJoin.enabled": "true",
    "spark.sql.adaptive.advisoryPartitionSizeInBytes": "64m",
    "spark.sql.sources.partitionOverwriteMode": "dynamic",    # overwrite only the partitions a run produced
    "spark.sql.parquet.filterPushdown": "true",
    "spark.sql.parquet.mergeSchema": "false",
    "spark.sql.parquet.outputTimestampType": "TIMESTAMP_MICROS",   # not legacy INT96: Redshift Spectrum/Athena read it natively                 # schema changes are explicit (catalog.py), never inferred
    "spark.sql.files.maxRecordsPerFile": "500000",
    "spark.sql.autoBroadcastJoinThreshold": str(32 * 1024 * 1024),
    "spark.sql.execution.arrow.pyspark.enabled": "true",
    "spark.task.maxFailures": "4",
}


def iceberg_conf(warehouse: str) -> dict[str, str]:
    return {
        "spark.sql.extensions": "org.apache.iceberg.spark.extensions.IcebergSparkSessionExtensions",
        "spark.sql.catalog.lake": "org.apache.iceberg.spark.SparkCatalog",
        "spark.sql.catalog.lake.catalog-impl": "org.apache.iceberg.aws.glue.GlueCatalog",
        "spark.sql.catalog.lake.io-impl": "org.apache.iceberg.aws.s3.S3FileIO",
        "spark.sql.catalog.lake.warehouse": warehouse,
    }


def get_spark(app: str, runtime: str = "local", shuffle_partitions: int = 24, extra: dict[str, Any] | None = None):
    from pyspark.sql import SparkSession
    b = SparkSession.builder.appName(app)
    conf = {**COMMON_CONF, "spark.sql.shuffle.partitions": str(shuffle_partitions)}
    if runtime == "local":
        # Python workers must be the driver's interpreter (a different minor version on PATH fails)
        os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
        os.environ.setdefault("PYSPARK_DRIVER_PYTHON", sys.executable)
        b = b.master(os.environ.get("AQUAOPS_SPARK_MASTER", "local[4]"))
        conf.update({"spark.ui.enabled": "false", "spark.driver.memory": os.environ.get("AQUAOPS_SPARK_DRIVER_MEMORY", "3g"),
                     # Arrow (pandas UDFs) on Java 17+/21 needs these opens; harmless where Spark already adds them
                     "spark.driver.extraJavaOptions": "--add-opens=java.base/java.nio=ALL-UNNAMED "
                                                      "--add-opens=java.base/sun.nio.ch=ALL-UNNAMED -Dio.netty.tryReflectionSetAccessible=true",
                     "spark.sql.warehouse.dir": os.environ.get("AQUAOPS_SPARK_WAREHOUSE", "/tmp/aquaops-spark-warehouse")})
    elif runtime in ("glue", "emr"):
        conf.update({"hive.metastore.client.factory.class":
                     "com.amazonaws.glue.catalog.metastore.AWSGlueDataCatalogHiveClientFactory"})
    else:
        raise ValueError(runtime)
    conf.update(extra or {})
    for k, v in conf.items():
        b = b.config(k, v)
    spark = b.getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    return spark


def resolve_args(argv: list[str] | None, names: list[str]) -> dict[str, str]:
    """Glue passes ``--name value`` pairs (getResolvedOptions); EMR and local use the same form."""
    try:                                                     # pragma: no cover - only inside Glue
        import sys

        from awsglue.utils import getResolvedOptions
        return getResolvedOptions(sys.argv if argv is None else argv, names)
    except ImportError:
        import argparse
        ap = argparse.ArgumentParser()
        for n in names:
            ap.add_argument(f"--{n}", required=False, default=None)
        ns, _ = ap.parse_known_args(argv)
        return {k: v for k, v in vars(ns).items() if v is not None}
