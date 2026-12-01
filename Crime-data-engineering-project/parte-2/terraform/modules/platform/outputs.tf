output "raw_bucket" { value = try(aws_s3_bucket.layer["raw"].id, var.raw_bucket_name) }
output "trusted_bucket" { value = aws_s3_bucket.layer["trusted"].id }
output "refined_bucket" { value = try(aws_s3_bucket.layer["refined"].id, var.refined_bucket_name) }
output "database_raw" { value = aws_glue_catalog_database.layer["raw"].name }
output "database_trusted" { value = aws_glue_catalog_database.layer["trusted"].name }
output "database_refined" { value = aws_glue_catalog_database.layer["refined"].name }
output "table_raw" { value = aws_glue_catalog_table.raw.name }
output "table_trusted" { value = aws_glue_catalog_table.trusted.name }
output "table_refined" { value = aws_glue_catalog_table.refined.name }
output "workgroup" { value = aws_athena_workgroup.crime.name }
output "job" { value = aws_glue_job.pipeline.name }
output "role_analyst" { value = aws_iam_role.consumer["analyst"].arn }
output "role_manager" { value = aws_iam_role.consumer["manager"].arn }

output "consumer_workgroups" {
  value = { for role, group in aws_athena_workgroup.consumer : role => group.name }
}
output "consumer_result_prefixes" {
  value = { for role in ["analyst", "manager"] : role => "athena-results/${role}/" }
}
output "admin_result_prefix" { value = "athena-results/admin/" }
output "consumer_policy_documents" {
  value = { for role, policy in aws_iam_policy.consumer : role => policy.policy }
}
output "cleanup_inventory" {
  value = {
    workgroups              = concat([aws_athena_workgroup.crime.name], [for group in aws_athena_workgroup.consumer : group.name])
    role_names              = concat([aws_iam_role.job.name, aws_iam_role.lakeformation.name], [for role in aws_iam_role.consumer : role.name])
    policy_arns             = [for policy in aws_iam_policy.consumer : policy.arn]
    lakeformation_resources = [for bucket in aws_s3_bucket.layer : bucket.arn]
    job                     = aws_glue_job.pipeline.name
  }
}
