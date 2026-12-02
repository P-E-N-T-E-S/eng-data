"""Offline regressions for the project's scoped Lake Formation configuration."""

import importlib.util
import json
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "terraform/modules/platform/scripts/configure_lakeformation.py"
SPEC = importlib.util.spec_from_file_location("configure_lakeformation", SCRIPT)
configuration = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(configuration)
ACCOUNT = "123456789012"
OTHER_PRINCIPAL = "arn:aws:iam::123456789012:role/existing-owner"


class CatalogApi:
    """Stateful AWS substitute: preserve unrelated resources and principals."""

    def __init__(self):
        self.tables = {
            "eda262_g04_crime_raw": "crime",
            "eda262_g04_crime_trusted": "crime",
            "eda262_g04_crime_refined": "homicidios_uf",
        }
        self.iam_default = {
            "Principal": {"DataLakePrincipalIdentifier": configuration.IAM_ALLOWED},
            "Permissions": ["ALL"],
        }
        self.other_default = {
            "Principal": {"DataLakePrincipalIdentifier": OTHER_PRINCIPAL},
            "Permissions": ["SELECT"],
        }
        self.databases = {
            name: {
                "Name": name,
                "Description": "existing description",
                "Parameters": {"owner": "retained"},
                "LocationUri": "s3://original-location/",
                "CreateTime": "read-only field",
                "CreateTableDefaultPermissions": [deepcopy(self.iam_default), deepcopy(self.other_default)],
            }
            for name in [*self.tables, "unrelated_database"]
        }
        self.grants = {}
        for database, table in [*self.tables.items(), ("unrelated_database", "unrelated_table")]:
            for resource in [
                {"Database": {"CatalogId": ACCOUNT, "Name": database}},
                {"Table": {"CatalogId": ACCOUNT, "DatabaseName": database, "Name": table}},
            ]:
                self.grants[self.resource_key(resource)] = [
                    {**deepcopy(self.iam_default), "PermissionsWithGrantOption": ["ALL"]},
                    deepcopy(self.other_default),
                ]
        self.calls = []

    @staticmethod
    def resource_key(resource):
        return json.dumps(resource, sort_keys=True)

    @property
    def mutations(self):
        return [call for call in self.calls if call[1] in ("update-database", "revoke-permissions")]

    def __call__(self, service, operation, *arguments):
        self.calls.append((service, operation, arguments))

        def argument(name):
            return arguments[arguments.index(name) + 1]

        if (service, operation) == ("sts", "get-caller-identity"):
            return {"Account": ACCOUNT}
        if service == "glue":
            assert argument("--catalog-id") == ACCOUNT
            if operation == "get-database":
                return {"Database": deepcopy(self.databases[argument("--name")])}
            if operation == "update-database":
                body = json.loads(argument("--database-input"))
                assert "CreateTime" not in body
                self.databases[argument("--name")] = body
                return {}
        if service == "lakeformation":
            principal = json.loads(argument("--principal"))["DataLakePrincipalIdentifier"]
            assert principal == configuration.IAM_ALLOWED
            resource_key = self.resource_key(json.loads(argument("--resource")))
            if operation == "list-permissions":
                return {"PrincipalResourcePermissions": deepcopy([
                    item for item in self.grants[resource_key]
                    if item["Principal"]["DataLakePrincipalIdentifier"] == principal
                ])}
            if operation == "revoke-permissions":
                assert argument("--permissions") == "ALL"
                assert argument("--permissions-with-grant-option") == "ALL"
                self.grants[resource_key] = [
                    item for item in self.grants[resource_key]
                    if item["Principal"]["DataLakePrincipalIdentifier"] != principal
                ]
                return {}
        raise AssertionError(f"Unexpected operation: {service} {operation} {arguments}")


class LakeFormationConfigurationTests(unittest.TestCase):
    def test_removes_only_project_iam_bypasses_and_preserves_other_settings(self):
        api = CatalogApi()
        unrelated_before = deepcopy(api.databases["unrelated_database"])
        unrelated_grants = {key: deepcopy(value) for key, value in api.grants.items() if "unrelated" in key}
        with patch.object(configuration, "aws", side_effect=api):
            configuration.configure(ACCOUNT, api.tables)
        for name in api.tables:
            actual = api.databases[name]
            self.assertEqual(actual["CreateTableDefaultPermissions"], [api.other_default])
            self.assertEqual(actual["Description"], "existing description")
            self.assertEqual(actual["Parameters"], {"owner": "retained"})
            self.assertEqual(actual["LocationUri"], "s3://original-location/")
        self.assertEqual(api.databases["unrelated_database"], unrelated_before)
        for resource, grants in api.grants.items():
            if "unrelated" in resource:
                self.assertEqual(grants, unrelated_grants[resource])
            else:
                self.assertEqual(grants, [api.other_default])
        self.assertEqual(len(api.mutations), 9)  # Three databases and six grants.
        self.assertFalse(any(operation == "put-data-lake-settings" for _, operation, _ in api.calls))

    def test_second_execution_is_idempotent(self):
        api = CatalogApi()
        with patch.object(configuration, "aws", side_effect=api):
            configuration.configure(ACCOUNT, api.tables)
            mutation_count = len(api.mutations)
            configuration.configure(ACCOUNT, api.tables)
        self.assertEqual(len(api.mutations), mutation_count)

    def test_missing_default_list_is_explicitly_cleared(self):
        api = CatalogApi()
        name = next(iter(api.tables))
        api.databases[name].pop("CreateTableDefaultPermissions")
        with patch.object(configuration, "aws", side_effect=api):
            configuration.configure(ACCOUNT, {name: api.tables[name]})
        self.assertEqual(api.databases[name]["CreateTableDefaultPermissions"], [])

    def test_access_denied_is_propagated_without_later_mutations(self):
        api = CatalogApi()

        def denied(service, operation, *arguments):
            if (service, operation) == ("lakeformation", "list-permissions"):
                raise RuntimeError("AccessDeniedException: missing Lake Formation permissions")
            return api(service, operation, *arguments)

        with patch.object(configuration, "aws", side_effect=denied):
            with self.assertRaisesRegex(RuntimeError, "AccessDeniedException"):
                configuration.configure(ACCOUNT, api.tables)
        self.assertEqual(len(api.mutations), 1)
        self.assertEqual(len([call for call in api.calls if call[1] == "get-database"]), 1)

    def test_account_mismatch_blocks_all_mutations(self):
        api = CatalogApi()
        with patch.object(configuration, "aws", side_effect=api):
            with self.assertRaisesRegex(RuntimeError, "account differs"):
                configuration.configure("999999999999", api.tables)
        self.assertEqual(api.mutations, [])

    def test_cli_error_is_not_interpreted_as_missing_grants(self):
        from subprocess import CompletedProcess
        denied = CompletedProcess([], 254, stdout="", stderr="AccessDeniedException")
        with patch.dict("os.environ", {"LF_REGION": "us-east-1"}):
            with patch.object(configuration.subprocess, "run", return_value=denied):
                with self.assertRaisesRegex(RuntimeError, "AccessDeniedException"):
                    configuration.aws("lakeformation", "list-permissions")


if __name__ == "__main__":
    unittest.main()
