"""Regressões dos limites de segurança do aceite, sem rede ou credenciais."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("aceite_av2", Path(__file__).with_name("aceite.py"))
aceite = importlib.util.module_from_spec(spec)
spec.loader.exec_module(aceite)


class ContextTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / ".terraform").mkdir()
        self.config = {
            "region": "us-east-1", "state_bucket": "state-av2", "lock_table": "lock-av2",
            "raw_bucket": "raw", "trusted_bucket": "trusted", "refined_bucket": "refined",
            "workgroup": "admin", "job": "job", "query_target_bytes": 1048576,
            "consumer_workgroups": {"analyst": "analyst", "manager": "manager"},
            "cleanup_inventory": {"job": "job"},
        }
        self.backend = {"type": "s3", "config": {
            "bucket": "state-av2", "region": "us-east-1", "dynamodb_table": "lock-av2",
            "key": "av2/crime/terraform.tfstate", "encrypt": True, "workspace_key_prefix": "env:",
        }}
        self.addCleanup(patch.stopall)
        patch.object(aceite, "TF", self.root).start()
        patch.object(aceite, "config", self.config, create=True).start()
        patch.dict(aceite.os.environ, {}, clear=True).start()
        self.outputs = {k: {"value": v} for k, v in self.config.items()}
        patch.object(aceite, "tf", side_effect=lambda *args: "av2" if args[0] == "workspace" else json.dumps(self.outputs)).start()
        patch.object(aceite, "s3_tags").start()
        patch.object(aceite, "aws", side_effect=lambda *args: {"Table": {"TableArn": "lock"}} if args[1] == "describe-table" else {
            "Tags": [{"Key": k, "Value": v} for k, v in aceite.TAGS.items()]}).start()

    def write_backend(self):
        (self.root / ".terraform/terraform.tfstate").write_text(json.dumps({"backend": self.backend}))

    def test_context_accepts_matching_backend_and_inventory(self):
        self.write_backend()
        aceite.workspace()

    def test_context_rejects_each_wrong_backend_field(self):
        for key in self.backend["config"]:
            with self.subTest(key=key):
                original = self.backend["config"][key]
                self.backend["config"][key] = False if key == "encrypt" else "outro"
                self.write_backend()
                with self.assertRaisesRegex(ValueError, "backend"):
                    aceite.workspace()
                self.backend["config"][key] = original
        self.backend["type"] = "local"
        self.write_backend()
        with self.assertRaisesRegex(ValueError, "backend"):
            aceite.workspace()

    def test_context_rejects_other_state_with_same_query_target(self):
        self.write_backend()
        self.outputs["raw_bucket"]["value"] = "bucket-alheio"
        with self.assertRaisesRegex(ValueError, "raw_bucket"):
            aceite.workspace()


class CleanupTest(unittest.TestCase):
    def setUp(self):
        self.config = {
            "account": "123456789012", "state_bucket": "state", "raw_bucket": "raw",
            "trusted_bucket": "trusted", "refined_bucket": "refined",
            "database_raw": "raw", "database_trusted": "trusted", "database_refined": "refined",
            "lock_table": "lock", "workgroup": "admin", "cleanup_inventory": {
                "job": "job", "role_names": ["job-role", "manager-role"],
                "policy_arns": ["policy"], "lakeformation_resources": ["arn:aws:s3:::raw"],
                "workgroups": ["admin", "analyst", "manager"], "log_groups": ["project-logs"],
            },
        }
        self.leftover = None
        self.addCleanup(patch.stopall)
        patch.object(aceite, "config", self.config, create=True).start()
        self.call = patch.object(aceite, "aws", side_effect=self.aws).start()

    def aws(self, *args, **kwargs):
        service, operation = args[:2]
        if service == self.leftover:
            if operation == "list-work-groups": return {"WorkGroups": [{"Name": "manager"}]}
            if operation == "list-resources": return {"ResourceInfoList": [{"ResourceArn": "arn:aws:s3:::raw"}]}
            if operation == "describe-log-groups": return {"logGroups": [{"logGroupName": "project-logs"}]}
            return {"Resource": "ainda existe"}
        errors = {"s3api": "404", "glue": "EntityNotFoundException", "dynamodb": "ResourceNotFoundException", "iam": "NoSuchEntity"}
        if service in errors:
            raise aceite.AwsError(f"An error occurred ({errors[service]}) when calling {operation}")
        return {"WorkGroups": [], "ResourceInfoList": [], "logGroups": []}

    def test_complete_cleanup_checks_all_resource_classes(self):
        aceite.destroyed()
        services = {call.args[0] for call in self.call.call_args_list}
        self.assertEqual(services, {"s3api", "glue", "dynamodb", "athena", "iam", "lakeformation", "logs"})
        self.assertTrue(any(call.args[:2] == ("glue", "get-job") for call in self.call.call_args_list))
        self.assertTrue(any(call.args[:2] == ("iam", "get-policy") for call in self.call.call_args_list))

    def test_cleanup_fails_for_orphans(self):
        for service in ("glue", "iam", "athena", "lakeformation", "logs"):
            with self.subTest(service=service):
                self.leftover = service
                with self.assertRaises(ValueError):
                    aceite.destroyed()

    def test_cleanup_does_not_hide_expired_credentials(self):
        with patch.object(aceite, "aws", side_effect=aceite.AwsError("An error occurred (ExpiredToken) when calling HeadBucket")):
            with self.assertRaises(aceite.AwsError):
                aceite.destroyed()


class ResultIsolationTest(unittest.TestCase):
    def test_getobject_success_is_security_failure(self):
        with patch.object(aceite, "aws", return_value={}):
            with self.assertRaisesRegex(ValueError, "acessível"):
                aceite.denied_result_object("s3://resultados/analyst/result.csv", {})

    def test_only_access_denied_proves_isolation(self):
        for code in ("AccessDenied", "403", "NoSuchKey", "ExpiredToken"):
            error = aceite.AwsError(f"An error occurred ({code}) when calling GetObject")
            with self.subTest(code=code), patch.object(aceite, "aws", side_effect=error):
                if code in ("AccessDenied", "403"):
                    aceite.denied_result_object("s3://resultados/analyst/result.csv", {})
                else:
                    with self.assertRaises(ValueError):
                        aceite.denied_result_object("s3://resultados/analyst/result.csv", {})


if __name__ == "__main__":
    unittest.main()
