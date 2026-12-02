"""Remove IAM-only bypasses from the project's catalog resources during apply.

No account-wide DataLakeSettings, administrator lists, or other principals are
changed. AWS provider 5.x cannot send an empty CreateTableDefaultPermissions list
when creating a Glue database, so this scoped step uses the existing AWS CLI.
"""

import json
import os
import subprocess


IAM_ALLOWED = "IAM_ALLOWED_PRINCIPALS"
DATABASE_INPUT_FIELDS = {
    "Name", "Description", "LocationUri", "Parameters", "TargetDatabase",
    "FederatedDatabase", "CreateTableDefaultPermissions",
}


def aws(service, operation, *arguments):
    result = subprocess.run(
        ["aws", service, operation, *arguments, "--region", os.environ["LF_REGION"],
         "--output", "json", "--no-cli-pager"],
        text=True, capture_output=True, check=False,
    )
    if result.returncode:
        raise RuntimeError(f"{service} {operation}: {result.stderr.strip()}")
    return json.loads(result.stdout) if result.stdout.strip() else {}


def inherited_permissions(catalog, resource):
    response = aws(
        "lakeformation", "list-permissions", "--catalog-id", catalog,
        "--principal", json.dumps({"DataLakePrincipalIdentifier": IAM_ALLOWED}),
        "--resource", json.dumps(resource),
    )
    return response.get("PrincipalResourcePermissions", [])


def revoke_iam_bypass(catalog, resource):
    for grant in inherited_permissions(catalog, resource):
        permissions = grant.get("Permissions", [])
        if not permissions:
            continue
        command = [
            "--catalog-id", catalog,
            "--principal", json.dumps({"DataLakePrincipalIdentifier": IAM_ALLOWED}),
            "--resource", json.dumps(resource),
            "--permissions", *permissions,
        ]
        if grant.get("PermissionsWithGrantOption"):
            command.extend(["--permissions-with-grant-option", *grant["PermissionsWithGrantOption"]])
        aws("lakeformation", "revoke-permissions", *command)
    if inherited_permissions(catalog, resource):
        raise RuntimeError(f"IAM_ALLOWED_PRINCIPALS still has access to {resource}")


def configure(catalog, tables):
    if aws("sts", "get-caller-identity")["Account"] != catalog:
        raise RuntimeError("AWS CLI account differs from the Terraform catalog account")
    for database, table in sorted(tables.items()):
        current = aws("glue", "get-database", "--catalog-id", catalog,
                      "--name", database)["Database"]
        defaults = current.get("CreateTableDefaultPermissions", [])
        restricted = [
            grant for grant in defaults
            if grant.get("Principal", {}).get("DataLakePrincipalIdentifier") != IAM_ALLOWED
        ]
        # Explicit [] prevents future tables from inheriting the account's IAM
        # default; all other default grants and database attributes are retained.
        if defaults != restricted or "CreateTableDefaultPermissions" not in current:
            database_input = {key: value for key, value in current.items() if key in DATABASE_INPUT_FIELDS}
            database_input["CreateTableDefaultPermissions"] = restricted
            aws("glue", "update-database", "--catalog-id", catalog, "--name", database,
                "--database-input", json.dumps(database_input))
        revoke_iam_bypass(catalog, {"Database": {"CatalogId": catalog, "Name": database}})
        revoke_iam_bypass(catalog, {"Table": {
            "CatalogId": catalog, "DatabaseName": database, "Name": table,
        }})
        print(f"Lake Formation restricted to explicit grants: {database}.{table}")


if __name__ == "__main__":
    configure(os.environ["LF_CATALOG_ID"], json.loads(os.environ["LF_TABLES"]))
