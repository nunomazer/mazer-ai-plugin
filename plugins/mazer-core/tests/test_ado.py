#!/usr/bin/env python3
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# Adiciona o diretório scripts ao sys.path
SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import ado


class TestParseGitRemote(unittest.TestCase):
    def test_parse_standard_https(self):
        url = "https://devops.empresa.com/DefaultCollection/PROJ/_git/meu-repositorio"
        res = ado.parse_git_remote(url)
        self.assertEqual(res["host"], "https://devops.empresa.com")
        self.assertEqual(res["collection"], "DefaultCollection")
        self.assertEqual(res["project"], "PROJ")
        self.assertEqual(res["repo"], "meu-repositorio")

    def test_parse_tfs_subpath(self):
        url = "https://tfs.corp.local/tfs/DefaultCollection/ProjectName/_git/RepoName.git"
        res = ado.parse_git_remote(url)
        self.assertEqual(res["host"], "https://tfs.corp.local/tfs")
        self.assertEqual(res["collection"], "DefaultCollection")
        self.assertEqual(res["project"], "ProjectName")
        self.assertEqual(res["repo"], "RepoName")

    def test_parse_ssh(self):
        url = "ssh://git@devops.empresa.com:22/DefaultCollection/PROJ/_git/meu-repositorio"
        res = ado.parse_git_remote(url)
        self.assertEqual(res["host"], "https://devops.empresa.com")
        self.assertEqual(res["collection"], "DefaultCollection")
        self.assertEqual(res["project"], "PROJ")
        self.assertEqual(res["repo"], "meu-repositorio")


class TestConfigResolution(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.base_path = Path(self.temp_dir.name)

    def test_resolve_explicit_path(self):
        custom_cfg = self.base_path / "custom.json"
        custom_cfg.write_text(json.dumps({"azure_devops": {"pat": "secret123"}}))
        resolved = ado.resolve_config_path(str(custom_cfg))
        self.assertEqual(resolved, custom_cfg)

    def test_resolve_env_var(self):
        custom_cfg = self.base_path / "env_cfg.json"
        custom_cfg.write_text(json.dumps({"azure_devops": {"pat": "from_env"}}))
        with patch.dict(os.environ, {"MAZER_DEVOPS_CONFIG": str(custom_cfg)}):
            resolved = ado.resolve_config_path()
            self.assertEqual(resolved, custom_cfg)

    def test_resolve_pointer_file(self):
        gdrive_cfg = self.base_path / "gdrive_devops.json"
        gdrive_cfg.write_text(json.dumps({"azure_devops": {"pat": "from_gdrive"}}))

        pointer_file = self.base_path / ".mazer.json"
        pointer_file.write_text(json.dumps({"config_path": str(gdrive_cfg)}))

        with patch.dict(
            os.environ,
            {"MAZER_DEVOPS_CONFIG": "", "MAZER_CONFIG_PATH": "", "AZURE_DEVOPS_CONFIG": ""},
        ), patch("ado.find_git_root", return_value=self.base_path), patch.object(
            Path, "cwd", return_value=self.base_path
        ):
            resolved = ado.resolve_config_path()
            self.assertEqual(resolved, gdrive_cfg)


class TestClientPayloads(unittest.TestCase):
    def setUp(self):
        self.client = ado.AzureDevOpsClient(
            host="https://devops.empresa.com",
            collection="DefaultCollection",
            project="PROJ",
            repo="meu-repositorio",
            pat="test_pat_123",
            api_version="5.0",
        )

    @patch.object(ado.AzureDevOpsClient, "request")
    def test_create_general_thread(self, mock_request):
        mock_request.return_value = {"id": 101}
        self.client.create_thread(pr_id=42, content="Revisão geral do PR")

        mock_request.assert_called_once()
        args, kwargs = mock_request.call_args
        method, url = args[0], args[1]
        data = kwargs.get("data")

        self.assertEqual(method, "POST")
        self.assertIn("/pullRequests/42/threads", url)
        self.assertEqual(data["comments"][0]["content"], "Revisão geral do PR")
        self.assertNotIn("threadContext", data)

    @patch.object(ado.AzureDevOpsClient, "request")
    def test_create_inline_thread(self, mock_request):
        mock_request.return_value = {"id": 102}
        self.client.create_thread(
            pr_id=42,
            content="Verificar tipagem deste retorno",
            file_path="src/Services/ContratoService.php",
            line=55,
        )

        args, kwargs = mock_request.call_args
        data = kwargs.get("data")

        self.assertIn("threadContext", data)
        self.assertEqual(data["threadContext"]["filePath"], "/src/Services/ContratoService.php")
        self.assertEqual(data["threadContext"]["rightFileStart"]["line"], 55)
        self.assertEqual(data["threadContext"]["rightFileEnd"]["line"], 55)

    @patch.object(ado.AzureDevOpsClient, "get_current_user_id", return_value="user-guid-xyz")
    @patch.object(ado.AzureDevOpsClient, "request")
    def test_vote_endpoint(self, mock_request, mock_user_id):
        mock_request.return_value = {"vote": 10}
        self.client.vote(pr_id=42, vote_value=10)

        mock_request.assert_called_once()
        args, kwargs = mock_request.call_args
        method, url = args[0], args[1]
        data = kwargs.get("data")

        self.assertEqual(method, "PUT")
        self.assertIn("/pullRequests/42/reviewers/user-guid-xyz", url)
        self.assertEqual(data["vote"], 10)

    @patch.object(ado.AzureDevOpsClient, "request")
    def test_connection_data_uses_preview_api_version(self, mock_request):
        mock_request.return_value = {"authenticatedUser": {"id": "guid-1"}}
        self.client.get_connection_data()

        mock_request.assert_called_once()
        method, url = mock_request.call_args[0]
        self.assertEqual(method, "GET")
        self.assertTrue(url.endswith("/_apis/connectionData?api-version=5.0-preview"))

    @patch.object(ado.AzureDevOpsClient, "request")
    def test_get_work_item_endpoint(self, mock_request):
        mock_request.return_value = {
            "id": 1234,
            "fields": {
                "System.Title": "Exemplo de work item",
                "System.WorkItemType": "Product Backlog Item",
                "System.State": "Committed",
            },
        }
        res = self.client.get_work_item(1234)
        self.assertEqual(res["id"], 1234)
        method, url = mock_request.call_args[0]
        self.assertEqual(method, "GET")
        self.assertTrue(url.endswith("/_apis/wit/workitems/1234"))

    @patch("ado.resolve_client")
    def test_cli_workitem_and_wit_alias(self, mock_resolve_client):
        mock_Resolve = MagicMock()
        mock_Resolve.get_work_item.return_value = {
            "id": 1234,
            "fields": {"System.Title": "Teste WI", "System.State": "Active"},
        }
        mock_resolve_client.return_value = mock_Resolve

        parser = ado.build_parser()
        args1 = parser.parse_args(["workitem", "1234"])
        self.assertEqual(ado.cmd_workitem(args1), 0)
        mock_Resolve.get_work_item.assert_called_with(1234)

        args2 = parser.parse_args(["wit", "view", "#1234"])
        self.assertEqual(ado.cmd_workitem(args2), 0)
        mock_Resolve.get_work_item.assert_called_with(1234)

    @patch.object(ado.AzureDevOpsClient, "request")
    def test_get_work_item_comments_endpoint(self, mock_request):
        mock_request.return_value = {"comments": []}
        self.client.get_work_item_comments(1234)
        method, url = mock_request.call_args[0]
        self.assertEqual(method, "GET")
        self.assertTrue(url.endswith("/_apis/wit/workItems/1234/comments?api-version=5.0-preview"))

    @patch("ado.resolve_client")
    def test_cli_workitem_comments_normalizes_contract(self, mock_resolve_client):
        client = MagicMock()
        client.get_work_item.return_value = {"id": 1, "fields": {}}
        client.get_work_item_comments.return_value = {
            "comments": [
                {"createdBy": {"displayName": "Ana"}, "createdDate": "2026-01-01", "text": "ok"}
            ]
        }
        mock_resolve_client.return_value = client
        args = ado.build_parser().parse_args(["workitem", "1", "--comments", "--json"])
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            self.assertEqual(ado.cmd_workitem(args), 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["comments"], [{"author": "Ana", "created": "2026-01-01", "body": "ok"}])
        self.assertNotIn("comments_error", out)

    @patch.object(ado.AzureDevOpsClient, "request")
    def test_get_work_item_comments_uses_project_scope(self, mock_request):
        mock_request.return_value = {"comments": []}
        self.client.get_work_item_comments(1234)
        url = mock_request.call_args[0][1]
        self.assertIn(f"/{self.client.project}/_apis/wit/workItems/1234/comments", url)

    @patch("ado.resolve_client")
    def test_cli_workitem_comments_accepts_api_50_shape(self, mock_resolve_client):
        client = MagicMock()
        client.get_work_item.return_value = {"id": 1, "fields": {}}
        client.get_work_item_comments.return_value = {
            "totalCount": 3,
            "value": [
                {"revisedBy": {"displayName": "Bia"}, "revisedDate": "2026-02-02", "text": "oi"}
            ],
        }
        mock_resolve_client.return_value = client
        args = ado.build_parser().parse_args(["workitem", "1", "--comments", "--json"])
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            self.assertEqual(ado.cmd_workitem(args), 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["comments"], [{"author": "Bia", "created": "2026-02-02", "body": "oi"}])
        self.assertTrue(out["comments_truncated"])
        self.assertNotIn("comments_error", out)

    @patch("ado.resolve_client")
    def test_cli_workitem_comments_failure_keeps_the_item(self, mock_resolve_client):
        client = MagicMock()
        client.get_work_item.return_value = {"id": 1, "fields": {"System.Title": "T"}}
        client.get_work_item_comments.side_effect = RuntimeError("HTTP 404")
        mock_resolve_client.return_value = client
        args = ado.build_parser().parse_args(["workitem", "1", "--comments", "--json"])
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            self.assertEqual(ado.cmd_workitem(args), 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["comments"], [])
        self.assertIn("404", out["comments_error"])

    @patch("ado.resolve_client")
    def test_cli_workitem_without_flag_skips_comments(self, mock_resolve_client):
        client = MagicMock()
        client.get_work_item.return_value = {"id": 1, "fields": {}}
        mock_resolve_client.return_value = client
        args = ado.build_parser().parse_args(["workitem", "1", "--json"])
        with patch("sys.stdout", io.StringIO()) as buf:
            ado.cmd_workitem(args)
        client.get_work_item_comments.assert_not_called()
        self.assertNotIn("comments", json.loads(buf.getvalue()))


if __name__ == "__main__":
    unittest.main()
