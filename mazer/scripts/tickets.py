#!/usr/bin/env python3
"""
tickets.py — Helper CLI para consulta de tickets no Jira e Redmine (multi-host / multi-cliente).

Uso:
  tickets.py get <ticket_id_or_url> [--host <hostname>] [--config <caminho>] [--comments] [--json]
  tickets.py config show [--config <caminho>]
"""

import argparse
import base64
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

try:
    from ado import find_git_root, load_config, resolve_config_path
except ImportError:
    def find_git_root(start_dir: Optional[Path] = None) -> Optional[Path]:
        current = start_dir or Path.cwd()
        while current != current.parent:
            if (current / ".git").exists():
                return current
            current = current.parent
        return None

    def resolve_config_path(explicit_path: Optional[str] = None) -> Optional[Path]:
        if explicit_path:
            p = Path(explicit_path).expanduser().resolve()
            if p.exists():
                return p
            return None
        for env_var in ("MAZER_DEVOPS_CONFIG", "MAZER_CONFIG_PATH"):
            val = os.environ.get(env_var)
            if val:
                p = Path(val).expanduser().resolve()
                if p.exists():
                    return p
        xdg_config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        fallback = xdg_config / "mazer" / "devops.json"
        if fallback.exists():
            return fallback
        return None

    def load_config(config_path: Optional[Path]) -> Dict[str, Any]:
        if config_path and config_path.exists():
            try:
                return json.loads(config_path.read_text())
            except Exception:
                pass
        return {}


def create_ssl_context(insecure: bool = False) -> ssl.SSLContext:
    if insecure:
        return ssl._create_unverified_context()
    return ssl.create_default_context()


def resolve_service_config(
    service_name: str,
    config_data: Dict[str, Any],
    target_host: Optional[str] = None,
    project_prefix: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Resolve a configuração de um serviço (jira ou redmine) considerando múltiplos hosts:
    1. Host alvo explícito ou extraído de URL (hosts[hostname])
    2. Correspondência de prefixo de projeto (projects: ['SIG', ...])
    3. Bloco 'default'
    4. Host único em 'hosts'
    5. Configuração raiz legada (base_url no nível do serviço)
    """
    svc_cfg = config_data.get(service_name, {})
    hosts = svc_cfg.get("hosts", {})

    # 1. Por hostname
    if target_host:
        clean_target = re.sub(r"^https?://", "", target_host).split("/")[0].split(":")[0].lower()
        for h_key, h_val in hosts.items():
            clean_key = re.sub(r"^https?://", "", h_key).split("/")[0].split(":")[0].lower()
            if clean_key == clean_target:
                return h_val

    # 2. Por mapeamento de prefixo de projeto (ex: SIG)
    if project_prefix and hosts:
        for host_data in hosts.values():
            projects = host_data.get("projects", [])
            if project_prefix.upper() in [p.upper() for p in projects]:
                return host_data

    # 3. Default explícito
    if "default" in svc_cfg:
        return svc_cfg["default"]

    # 4. Host único
    if len(hosts) == 1:
        return next(iter(hosts.values()))

    # 5. Configuração raiz
    if "base_url" in svc_cfg:
        return svc_cfg

    return {}


def fetch_redmine_issue(
    issue_id_or_url: str,
    base_url: Optional[str],
    api_key: Optional[str],
    insecure_ssl: bool = False,
    include_comments: bool = False,
) -> Dict[str, Any]:
    """Consulta issue no Redmine via REST API."""
    m_url = re.search(r"/issues/(\d+)", issue_id_or_url)
    issue_id = m_url.group(1) if m_url else issue_id_or_url.strip()

    if not issue_id.isdigit():
        raise ValueError(f"ID inválido para Redmine: '{issue_id_or_url}'")

    if not base_url:
        m_base = re.match(r"^(https?://[^/]+)", issue_id_or_url)
        if m_base:
            base_url = m_base.group(1)
        else:
            raise ValueError("URL base do Redmine não encontrada na configuração nem na URL fornecida.")

    url = f"{base_url.rstrip('/')}/issues/{issue_id}.json"
    if include_comments:
        url += "?include=journals"
    headers = {"Accept": "application/json"}
    if api_key:
        headers["X-Redmine-API-Key"] = api_key

    req = urllib.request.Request(url, headers=headers, method="GET")
    ctx = create_ssl_context(insecure_ssl)

    try:
        with urllib.request.urlopen(req, context=ctx) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            issue = data.get("issue", {})
            result = {
                "source": "redmine",
                "id": issue.get("id"),
                "subject": issue.get("subject"),
                "description": issue.get("description", ""),
                "status": issue.get("status", {}).get("name"),
                "tracker": issue.get("tracker", {}).get("name"),
                "author": issue.get("author", {}).get("name"),
                "url": f"{base_url.rstrip('/')}/issues/{issue_id}",
            }
            if include_comments:
                result["comments"] = [
                    {
                        "author": (j.get("user") or {}).get("name"),
                        "created": j.get("created_on"),
                        "body": j.get("notes"),
                    }
                    for j in issue.get("journals", [])
                    if (j.get("notes") or "").strip()
                ]
            return result
    except urllib.error.HTTPError as e:
        sys.stderr.write(f"Erro Redmine HTTP {e.code}: {e.reason}\n")
        raise


def fetch_jira_issue(
    issue_key_or_url: str,
    base_url: Optional[str],
    email: Optional[str],
    token: Optional[str],
    insecure_ssl: bool = False,
    include_comments: bool = False,
) -> Dict[str, Any]:
    """Consulta issue no Jira via REST API v2."""
    m_url = re.search(r"/browse/([A-Z0-9]+-\d+)", issue_key_or_url, re.IGNORECASE)
    key = m_url.group(1).upper() if m_url else issue_key_or_url.strip().upper()

    if not re.match(r"^[A-Z0-9]+-\d+$", key):
        raise ValueError(f"Chave de issue inválida para Jira: '{issue_key_or_url}'")

    if not base_url:
        m_base = re.match(r"^(https?://[^/]+)", issue_key_or_url)
        if m_base:
            base_url = m_base.group(1)
        else:
            raise ValueError("URL base do Jira não encontrada na configuração nem na URL fornecida.")

    url = f"{base_url.rstrip('/')}/rest/api/2/issue/{key}"
    headers = {"Accept": "application/json"}
    if email and token:
        auth = base64.b64encode(f"{email}:{token}".encode("utf-8")).decode("utf-8")
        headers["Authorization"] = f"Basic {auth}"
    elif token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers, method="GET")
    ctx = create_ssl_context(insecure_ssl)

    try:
        with urllib.request.urlopen(req, context=ctx) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            fields = data.get("fields", {})
            result = {
                "source": "jira",
                "id": data.get("key"),
                "subject": fields.get("summary"),
                "description": fields.get("description", ""),
                "status": fields.get("status", {}).get("name"),
                "issue_type": fields.get("issuetype", {}).get("name"),
                "reporter": fields.get("reporter", {}).get("displayName"),
                "url": f"{base_url.rstrip('/')}/browse/{key}",
            }
    except urllib.error.HTTPError as e:
        sys.stderr.write(f"Erro Jira HTTP {e.code}: {e.reason}\n")
        raise

    if include_comments:
        comments_url = f"{url}/comment?maxResults=100&orderBy=created"
        comments_req = urllib.request.Request(comments_url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(comments_req, context=ctx) as resp:
                cdata = json.loads(resp.read().decode("utf-8"))
            items = cdata.get("comments", [])
            result["comments"] = [
                {
                    "author": (c.get("author") or {}).get("displayName"),
                    "created": c.get("created"),
                    "body": c.get("body"),
                }
                for c in items
            ]
            if cdata.get("total", len(items)) > len(items):
                result["comments_truncated"] = True
        except Exception as e:
            result["comments"] = []
            result["comments_error"] = str(e)
    return result


def is_unmapped_jira_project(cfg: Dict[str, Any], project_prefix: str) -> bool:
    """Verdadeiro quando algum host Jira declara 'projects' e o prefixo não está em nenhuma lista."""
    hosts = cfg.get("jira", {}).get("hosts", {})
    project_lists = [h.get("projects", []) for h in hosts.values() if "projects" in h]
    if not project_lists:
        return False
    return not any(project_prefix.upper() in [p.upper() for p in projects] for projects in project_lists)


def resolve_and_fetch_ticket(
    identifier: str,
    config_file: Optional[Path],
    explicit_host: Optional[str] = None,
    include_comments: bool = False,
) -> Dict[str, Any]:
    cfg = load_config(config_file)
    ident = identifier.strip()

    is_url = ident.startswith("http://") or ident.startswith("https://")
    is_jira_key = bool(re.match(r"^[A-Z0-9]+-\d+$", ident, re.IGNORECASE))
    is_number = ident.isdigit()

    if is_url:
        m_host = re.match(r"^https?://([^/]+)", ident)
        host_from_url = m_host.group(1) if m_host else explicit_host

        redmine_hosts = [
            re.sub(r"^https?://", "", h).split("/")[0].split(":")[0].lower()
            for h in cfg.get("redmine", {}).get("hosts", {}).keys()
        ]
        is_redmine_host = bool(host_from_url and host_from_url.split(":")[0].lower() in redmine_hosts)

        if "redmine" in ident or "/issues/" in ident or is_redmine_host:
            redmine_cfg = resolve_service_config("redmine", cfg, target_host=host_from_url)
            base_url = redmine_cfg.get("base_url") or (f"https://{host_from_url}" if host_from_url else None)
            return fetch_redmine_issue(
                ident,
                base_url=base_url,
                api_key=redmine_cfg.get("api_key") or os.environ.get("REDMINE_API_KEY"),
                insecure_ssl=redmine_cfg.get("insecure_ssl", False),
                include_comments=include_comments,
            )
        else:
            jira_cfg = resolve_service_config("jira", cfg, target_host=host_from_url)
            base_url = jira_cfg.get("base_url") or (f"https://{host_from_url}" if host_from_url else None)
            return fetch_jira_issue(
                ident,
                base_url=base_url,
                email=jira_cfg.get("email") or os.environ.get("JIRA_EMAIL"),
                token=jira_cfg.get("token") or os.environ.get("JIRA_API_TOKEN"),
                insecure_ssl=jira_cfg.get("insecure_ssl", False),
                include_comments=include_comments,
            )

    if is_jira_key:
        proj_prefix = ident.split("-")[0]
        if not explicit_host and is_unmapped_jira_project(cfg, proj_prefix):
            raise ValueError(
                f"Projeto '{proj_prefix}' da chave {ident} não está mapeado em nenhum host Jira.\n"
                f"Use a URL completa ou especifique o host via flag --host."
            )
        jira_cfg = resolve_service_config(
            "jira",
            cfg,
            target_host=explicit_host,
            project_prefix=proj_prefix,
        )
        base_url = jira_cfg.get("base_url") or os.environ.get("JIRA_BASE_URL")
        return fetch_jira_issue(
            ident,
            base_url=base_url,
            email=jira_cfg.get("email") or os.environ.get("JIRA_EMAIL"),
            token=jira_cfg.get("token") or os.environ.get("JIRA_API_TOKEN"),
            insecure_ssl=jira_cfg.get("insecure_ssl", False),
                include_comments=include_comments,
        )

    if is_number:
        redmine_cfg = resolve_service_config("redmine", cfg, target_host=explicit_host)
        base_url = redmine_cfg.get("base_url") or os.environ.get("REDMINE_BASE_URL")
        if not base_url:
            raise ValueError(
                f"Múltiplos ou nenhum host Redmine encontrado para o ticket numérico #{ident}.\n"
                f"Use a URL completa ou especifique o host via flag --host."
            )
        return fetch_redmine_issue(
            ident,
            base_url=base_url,
            api_key=redmine_cfg.get("api_key") or os.environ.get("REDMINE_API_KEY"),
            insecure_ssl=redmine_cfg.get("insecure_ssl", False),
                include_comments=include_comments,
        )

    raise ValueError(f"Identificador de ticket não reconhecido: '{identifier}'")


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="tickets.py",
        description="Helper CLI para consulta de tickets Jira e Redmine (multi-host).",
    )
    parser.add_argument("--config", help="Caminho explícito para o arquivo devops.json")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    p_get = subparsers.add_parser("get", help="Consulta detalhes do ticket")
    p_get.add_argument("identifier", help="Chave (ex: PROJ-123), número ou URL completa")
    p_get.add_argument("--host", help="Hostname do serviço (ex: redmine.cliente.com ou jira.cliente.com)")
    p_get.add_argument("--comments", action="store_true", help="Inclui os comentários do ticket")
    p_get.add_argument("--json", action="store_true", help="Saída em JSON")

    p_cfg = subparsers.add_parser("config", help="Exibe configuração")
    p_cfg_subs = p_cfg.add_subparsers(dest="config_action", required=True)
    p_cfg_subs.add_parser("show", help="Mostra configuração carregada e hosts mapeados")

    args = parser.parse_args()
    config_file = resolve_config_path(args.config)

    if args.subcommand == "config":
        print(f"Configuração resolvida: {config_file or 'Nenhum arquivo encontrado'}")
        data = load_config(config_file)

        # Jira info
        jira = data.get("jira", {})
        print("\nJira:")
        if "hosts" in jira:
            print(f"  Hosts mapeados: {list(jira['hosts'].keys())}")
            for h, val in jira["hosts"].items():
                print(f"    - {h}: base_url={val.get('base_url')}, projects={val.get('projects', [])}")
        elif "base_url" in jira:
            print(f"  Host padrão único: {jira.get('base_url')}")
        else:
            print("  Não configurado")

        # Redmine info
        redmine = data.get("redmine", {})
        print("\nRedmine:")
        if "hosts" in redmine:
            print(f"  Hosts mapeados: {list(redmine['hosts'].keys())}")
            for h, val in redmine["hosts"].items():
                print(f"    - {h}: base_url={val.get('base_url')}")
        elif "base_url" in redmine:
            print(f"  Host padrão único: {redmine.get('base_url')}")
        else:
            print("  Não configurado")

        return 0

    if args.subcommand == "get":
        try:
            res = resolve_and_fetch_ticket(
                args.identifier,
                config_file,
                explicit_host=args.host,
                include_comments=args.comments,
            )
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
                return 0

            print(f"Ticket [{res.get('source').upper()}] #{res.get('id')}: {res.get('subject')}")
            print("=" * 60)
            print(f"Status: {res.get('status')}")
            print(f"URL:    {res.get('url')}")
            print("-" * 60)
            print("Descrição:")
            desc = (res.get("description") or "").strip()
            print(desc if desc else "(Sem descrição)")
            if args.comments:
                print("-" * 60)
                print("Comentários:")
                if res.get("comments_error"):
                    print(f"(Falha ao obter comentários: {res['comments_error']})")
                elif not res.get("comments"):
                    print("(Sem comentários)")
                for c in res.get("comments", []):
                    print(f"[{c.get('created')}] {c.get('author')}:\n  {(c.get('body') or '').strip()}")
                if res.get("comments_truncated"):
                    print("(Lista truncada: existem mais comentários no ticket)")
            return 0
        except Exception as e:
            sys.stderr.write(f"Erro ao consultar ticket: {e}\n")
            return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
