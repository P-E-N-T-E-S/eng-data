mock_provider "aws" {
  override_during = plan
  mock_resource "aws_s3_bucket" {
    defaults = { arn = "arn:aws:s3:::mock-av2-layer", id = "mock-av2-layer" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::123456789012:role/mock-av2-role" }
  }
  mock_resource "aws_iam_policy" {
    defaults = { arn = "arn:aws:iam::123456789012:policy/mock-av2-policy" }
  }
  mock_resource "aws_athena_workgroup" {
    defaults = { arn = "arn:aws:athena:us-east-1:123456789012:workgroup/mock-av2-workgroup" }
  }
  mock_data "aws_caller_identity" { defaults = { account_id = "123456789012" } }
  mock_data "aws_region" { defaults = { name = "us-east-1" } }
}

# Inspect the module's planned resources, not copies of its input defaults.
run "contrato_da_av2" {
  # Plan-only is mandatory: the module includes a local-exec provisioner that
  # must never run during offline tests, even when the AWS provider is mocked.
  command = plan
  module { source = "./modules/platform" }

  variables {
    raw_bucket_name     = "eda262-g04-lake-raw"
    trusted_bucket_name = "eda262-g04-lake-trusted"
    refined_bucket_name = "eda262-g04-lake-refined"
    workgroup_name      = "eda262-g04-crime-av2-wg"
    years               = ["2024", "2025", "2026"]
    query_target_bytes  = 1048576
    query_cutoff_bytes  = 10485760
  }

  override_resource {
    override_during = plan
    target          = aws_s3_bucket.layer["refined"]
    values          = { arn = "arn:aws:s3:::eda262-g04-lake-refined", id = "eda262-g04-lake-refined" }
  }
  override_resource {
    override_during = plan
    target          = aws_athena_workgroup.consumer["analyst"]
    values          = { arn = "arn:aws:athena:us-east-1:123456789012:workgroup/eda262-g04-crime-av2-wg-analyst" }
  }
  override_resource {
    override_during = plan
    target          = aws_athena_workgroup.consumer["manager"]
    values          = { arn = "arn:aws:athena:us-east-1:123456789012:workgroup/eda262-g04-crime-av2-wg-manager" }
  }

  assert {
    condition = (
      toset(keys(aws_s3_bucket.layer)) == toset(["raw", "trusted", "refined"])
      && alltrue([for bucket in aws_s3_bucket_public_access_block.layer : bucket.block_public_acls && bucket.block_public_policy && bucket.restrict_public_buckets])
      && alltrue([for bucket in aws_s3_bucket_versioning.layer : bucket.versioning_configuration[0].status == "Enabled"])
    )
    error_message = "As três camadas devem ser privadas e versionadas."
  }

  assert {
    condition = (
      aws_glue_catalog_table.raw.parameters.classification == "csv"
      && aws_glue_catalog_table.trusted.parameters.classification == "parquet"
      && aws_glue_catalog_table.refined.parameters.classification == "parquet"
      && endswith(aws_glue_catalog_table.trusted.storage_descriptor[0].input_format, "MapredParquetInputFormat")
      && endswith(aws_glue_catalog_table.refined.storage_descriptor[0].input_format, "MapredParquetInputFormat")
      && toset(keys(aws_glue_partition.trusted)) == toset(["2024", "2025", "2026"])
      && toset(keys(aws_glue_partition.refined)) == toset(["2024", "2025", "2026"])
    )
    error_message = "Trusted/refined devem usar Parquet e registrar todas as partições anuais."
  }

  assert {
    condition = (
      aws_athena_workgroup.crime.configuration[0].bytes_scanned_cutoff_per_query == 10485760
      && alltrue([for group in aws_athena_workgroup.consumer : group.configuration[0].enforce_workgroup_configuration])
      && aws_athena_workgroup.crime.configuration[0].result_configuration[0].output_location != aws_athena_workgroup.consumer["manager"].configuration[0].result_configuration[0].output_location
      && aws_athena_workgroup.consumer["analyst"].configuration[0].result_configuration[0].output_location != aws_athena_workgroup.consumer["manager"].configuration[0].result_configuration[0].output_location
    )
    error_message = "Workgroups devem impor o teto e separar resultados do administrador, analista e gerente."
  }

  assert {
    condition = alltrue([
      for role in ["analyst", "manager"] : (
        jsondecode(aws_iam_policy.consumer[role].policy).Statement[0].Resource == ["arn:aws:athena:us-east-1:123456789012:workgroup/eda262-g04-crime-av2-wg-${role}"]
        && jsondecode(aws_iam_policy.consumer[role].policy).Statement[3].Resource == ["arn:aws:s3:::eda262-g04-lake-refined/athena-results/${role}/*"]
        && jsondecode(aws_iam_policy.consumer[role].policy).Statement[5].Condition.StringLike["s3:prefix"] == ["athena-results/${role}/", "athena-results/${role}/*"]
      )
    ])
    error_message = "Cada consumidor deve acessar somente seu workgroup e seu prefixo de resultados."
  }

  assert {
    condition = (
      toset(keys(aws_lakeformation_permissions.database)) == toset(["analyst-trusted", "analyst-refined", "manager-refined"])
      && aws_lakeformation_permissions.manager_refined.table[0].database_name == "eda262_g04_crime_refined"
      && aws_lakeformation_permissions.analyst_trusted.table[0].database_name == "eda262_g04_crime_trusted"
      && toset(aws_lakeformation_permissions.manager_refined.permissions) == toset(["SELECT", "DESCRIBE"])
    )
    error_message = "A matriz de concessões LF não deve dar acesso raw ou trusted ao gerente."
  }
}
