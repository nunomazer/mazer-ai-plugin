#!/usr/bin/env python3
import io
import json
import sys
import urllib.error
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import tickets


class TestTicketResolution(unittest.TestCase):
    @patch("tickets.fetch_jira_issue")
    def test_resolve_jira_key(self, mock_jira):
        mock_jira.return_value = {"id": "PROJ-1234", "source": "jira"}
        res = tickets.resolve_and_fetch_ticket("PROJ-1234", None)
        mock_jira.assert_called_once()
        self.assertEqual(res["id"], "PROJ-1234")

    @patch("tickets.fetch_redmine_issue")
    def test_resolve_redmine_number(self, mock_redmine):
        mock_redmine.return_value = {"id": "54321", "source": "redmine"}
        mock_cfg = {"redmine": {"base_url": "https://redmine.corp.org"}}
        with patch("tickets.load_config", return_value=mock_cfg):
            res = tickets.resolve_and_fetch_ticket("54321", None)
        mock_redmine.assert_called_once()
        self.assertEqual(res["id"], "54321")

    @patch("tickets.fetch_redmine_issue")
    def test_resolve_redmine_url(self, mock_redmine):
        mock_redmine.return_value = {"id": "999", "source": "redmine"}
        url = "https://redmine.cliente2.com/issues/999"
        res = tickets.resolve_and_fetch_ticket(url, None)
        mock_redmine.assert_called_once()
        self.assertEqual(res["id"], "999")

    @patch("tickets.fetch_jira_issue")
    def test_multi_host_jira_by_project_prefix(self, mock_jira):
        mock_jira.return_value = {"id": "CLIENTA-42", "source": "jira"}
        mock_cfg = {
            "jira": {
                "hosts": {
                    "jira.clienta.com": {
                        "base_url": "https://jira.clienta.com",
                        "projects": ["CLIENTA", "ALPHA"],
                        "token": "tokA",
                    },
                    "jira.clientb.com": {
                        "base_url": "https://jira.clientb.com",
                        "projects": ["BETA", "CLIENTB"],
                        "token": "tokB",
                    },
                }
            }
        }
        with patch("tickets.load_config", return_value=mock_cfg):
            res = tickets.resolve_and_fetch_ticket("CLIENTA-42", None)

        mock_jira.assert_called_once()
        args, kwargs = mock_jira.call_args
        self.assertEqual(kwargs.get("base_url"), "https://jira.clienta.com")
        self.assertEqual(kwargs.get("token"), "tokA")

    @patch("tickets.fetch_redmine_issue")
    def test_multi_host_redmine_by_url_matching(self, mock_redmine):
        mock_redmine.return_value = {"id": "777", "source": "redmine"}
        mock_cfg = {
            "redmine": {
                "hosts": {
                    "redmine.cliente1.com": {
                        "base_url": "https://redmine.cliente1.com",
                        "api_key": "key1",
                    },
                    "redmine.cliente2.com": {
                        "base_url": "https://redmine.cliente2.com",
                        "api_key": "key2",
                    },
                }
            }
        }
        url = "https://redmine.cliente2.com/issues/777"
        with patch("tickets.load_config", return_value=mock_cfg):
            res = tickets.resolve_and_fetch_ticket(url, None)

        mock_redmine.assert_called_once()
        args, kwargs = mock_redmine.call_args
        self.assertEqual(kwargs.get("base_url"), "https://redmine.cliente2.com")
        self.assertEqual(kwargs.get("api_key"), "key2")

    @patch("tickets.fetch_redmine_issue")
    def test_multi_host_redmine_explicit_host(self, mock_redmine):
        mock_redmine.return_value = {"id": "888", "source": "redmine"}
        mock_cfg = {
            "redmine": {
                "hosts": {
                    "redmine.cliente1.com": {
                        "base_url": "https://redmine.cliente1.com",
                        "api_key": "key1",
                    },
                    "redmine.cliente2.com": {
                        "base_url": "https://redmine.cliente2.com",
                        "api_key": "key2",
                    },
                }
            }
        }
        with patch("tickets.load_config", return_value=mock_cfg):
            res = tickets.resolve_and_fetch_ticket("888", None, explicit_host="redmine.cliente1.com")

        mock_redmine.assert_called_once()
        args, kwargs = mock_redmine.call_args
        self.assertEqual(kwargs.get("base_url"), "https://redmine.cliente1.com")
        self.assertEqual(kwargs.get("api_key"), "key1")


class TestJiraUnmappedProject(unittest.TestCase):
    MAPPED_HOSTS = {
        "jira.clienta.com": {"base_url": "https://jira.clienta.com", "projects": ["CLIENTA"]},
        "jira.clientb.com": {"base_url": "https://jira.clientb.com", "projects": ["CLIENTB"]},
    }

    @patch("tickets.fetch_jira_issue")
    def test_mapped_prefix_goes_to_its_host(self, mock_jira):
        mock_jira.return_value = {"id": "CLIENTB-7", "source": "jira"}
        cfg = {"jira": {"hosts": self.MAPPED_HOSTS, "default": {"base_url": "https://jira.default.com"}}}
        with patch("tickets.load_config", return_value=cfg):
            tickets.resolve_and_fetch_ticket("CLIENTB-7", None)
        _, kwargs = mock_jira.call_args
        self.assertEqual(kwargs.get("base_url"), "https://jira.clientb.com")

    @patch("tickets.fetch_jira_issue")
    def test_unmapped_prefix_with_default_block_is_not_sent_to_default(self, mock_jira):
        cfg = {"jira": {"hosts": self.MAPPED_HOSTS, "default": {"base_url": "https://jira.default.com"}}}
        with patch("tickets.load_config", return_value=cfg):
            with self.assertRaises(ValueError) as ctx:
                tickets.resolve_and_fetch_ticket("OUTRO-99", None)
        mock_jira.assert_not_called()
        self.assertIn("OUTRO-99", str(ctx.exception))
        self.assertIn("--host", str(ctx.exception))

    @patch("tickets.fetch_jira_issue")
    def test_unmapped_prefix_with_single_host_is_not_sent_to_it(self, mock_jira):
        cfg = {"jira": {"hosts": {"jira.clienta.com": {"base_url": "https://jira.clienta.com", "projects": ["CLIENTA"]}}}}
        with patch("tickets.load_config", return_value=cfg):
            with self.assertRaises(ValueError) as ctx:
                tickets.resolve_and_fetch_ticket("OUTRO-99", None)
        mock_jira.assert_not_called()
        self.assertIn("OUTRO-99", str(ctx.exception))

    @patch("tickets.fetch_jira_issue")
    def test_config_without_project_lists_keeps_previous_behavior(self, mock_jira):
        mock_jira.return_value = {"id": "OUTRO-99", "source": "jira"}
        cfg = {"jira": {"hosts": {"jira.unico.com": {"base_url": "https://jira.unico.com"}}}}
        with patch("tickets.load_config", return_value=cfg):
            tickets.resolve_and_fetch_ticket("OUTRO-99", None)
        _, kwargs = mock_jira.call_args
        self.assertEqual(kwargs.get("base_url"), "https://jira.unico.com")

    @patch("tickets.fetch_jira_issue")
    def test_explicit_host_prevails_over_unmapped_prefix(self, mock_jira):
        mock_jira.return_value = {"id": "OUTRO-99", "source": "jira"}
        cfg = {"jira": {"hosts": self.MAPPED_HOSTS}}
        with patch("tickets.load_config", return_value=cfg):
            tickets.resolve_and_fetch_ticket("OUTRO-99", None, explicit_host="jira.clientb.com")
        _, kwargs = mock_jira.call_args
        self.assertEqual(kwargs.get("base_url"), "https://jira.clientb.com")


def _fake_response(payload):
    resp = MagicMock()
    resp.read.return_value = json.dumps(payload).encode("utf-8")
    resp.__enter__.return_value = resp
    return resp


def _requested_url(call):
    return call[0][0].full_url


class TestTicketComments(unittest.TestCase):
    JIRA_ISSUE = {
        "key": "PROJ-1",
        "fields": {"summary": "Titulo", "description": "d", "status": {"name": "Open"}},
    }

    @patch("tickets.urllib.request.urlopen")
    def test_redmine_comments_use_journals_and_skip_empty_notes(self, mock_urlopen):
        mock_urlopen.return_value = _fake_response({
            "issue": {
                "id": 5,
                "subject": "S",
                "journals": [
                    {"user": {"name": "Ana"}, "created_on": "2026-01-01", "notes": "ok"},
                    {"notes": ""},
                ],
            }
        })
        res = tickets.fetch_redmine_issue("5", "https://r.example.com", "k", include_comments=True)
        self.assertEqual(mock_urlopen.call_count, 1)
        self.assertIn("include=journals", _requested_url(mock_urlopen.call_args))
        self.assertEqual(res["comments"], [{"author": "Ana", "created": "2026-01-01", "body": "ok"}])
        self.assertNotIn("comments_truncated", res)

    @patch("tickets.urllib.request.urlopen")
    def test_jira_comments_use_comment_endpoint(self, mock_urlopen):
        mock_urlopen.side_effect = [
            _fake_response(self.JIRA_ISSUE),
            _fake_response({
                "total": 1,
                "comments": [{"author": {"displayName": "Ana"}, "created": "2026-01-01", "body": "feito"}],
            }),
        ]
        res = tickets.fetch_jira_issue("PROJ-1", "https://j.example.com", None, "tok", include_comments=True)
        self.assertEqual(mock_urlopen.call_count, 2)
        self.assertIn("/issue/PROJ-1/comment", _requested_url(mock_urlopen.call_args))
        self.assertEqual(res["comments"][0]["author"], "Ana")
        self.assertEqual(res["comments"][0]["body"], "feito")
        self.assertNotIn("comments_truncated", res)

    @patch("tickets.urllib.request.urlopen")
    def test_jira_marks_truncated_comments(self, mock_urlopen):
        items = [{"author": {"displayName": "Ana"}, "created": "x", "body": "c"}] * 100
        mock_urlopen.side_effect = [
            _fake_response(self.JIRA_ISSUE),
            _fake_response({"total": 150, "comments": items}),
        ]
        res = tickets.fetch_jira_issue("PROJ-1", "https://j.example.com", None, "tok", include_comments=True)
        self.assertEqual(len(res["comments"]), 100)
        self.assertIs(res["comments_truncated"], True)

    @patch("tickets.urllib.request.urlopen")
    def test_comment_failure_keeps_the_ticket(self, mock_urlopen):
        mock_urlopen.side_effect = [
            _fake_response(self.JIRA_ISSUE),
            urllib.error.HTTPError("https://j.example.com", 403, "Forbidden", {}, io.BytesIO(b"")),
        ]
        res = tickets.fetch_jira_issue("PROJ-1", "https://j.example.com", None, "tok", include_comments=True)
        self.assertEqual(res["subject"], "Titulo")
        self.assertEqual(res["comments"], [])
        self.assertIn("403", res["comments_error"])

    @patch("tickets.urllib.request.urlopen")
    def test_without_flag_requests_no_comments(self, mock_urlopen):
        mock_urlopen.return_value = _fake_response(self.JIRA_ISSUE)
        res = tickets.fetch_jira_issue("PROJ-1", "https://j.example.com", None, "tok")
        self.assertEqual(mock_urlopen.call_count, 1)
        self.assertNotIn("comments", res)

    @patch("tickets.urllib.request.urlopen")
    def test_redmine_without_flag_does_not_request_journals(self, mock_urlopen):
        mock_urlopen.return_value = _fake_response({"issue": {"id": 5, "subject": "S"}})
        res = tickets.fetch_redmine_issue("5", "https://r.example.com", "k")
        self.assertNotIn("include=", _requested_url(mock_urlopen.call_args))
        self.assertNotIn("comments", res)


if __name__ == "__main__":
    unittest.main()
