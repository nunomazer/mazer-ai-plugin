#!/usr/bin/env python3
"""
ado.py — CLI helper para integração com Azure DevOps Server (on-premise legado e moderno).

Uso:
  ado.py config show
  ado.py config test
  ado.py workitem <id> [--comments] [--json]
  ado.py pr view <id> [--json]
  ado.py pr workitems <id> [--details] [--json]
  ado.py pr threads <id> [--json]
  ado.py pr comment <id> --body "Comentário" [--file "caminho/arquivo.php" --line 42]
  ado.py pr vote <id> --vote [approve|approve-suggestions|wait|reject|reset]
"""

import argparse
import base64
import json
import os
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_API_VERSION = "5.0"


def find_git_root(start_dir: Optional[Path] = None) -> Optional[Path]:
    """Localiza a raiz do repositório git a partir do diretório atual."""
    current = start_dir or Path.cwd()
    while current != current.parent:
        if (current / ".git").exists():
            return current
        current = current.parent
    return None


def resolve_config_path(explicit_path: Optional[str] = None) -> Optional[Path]:
    """
    Resolve o caminho do arquivo de configuração devops.json seguindo a hierarquia:
    1. Argumento explícito (--config)
    2. Variáveis de ambiente: MAZER_DEVOPS_CONFIG, MAZER_CONFIG_PATH, AZURE_DEVOPS_CONFIG
    3. Ponteiro ou arquivo local (.mazer.json ou .mazer/devops.json) na árvore do projeto
    4. Padrão XDG: ~/.config/mazer/devops.json
    """
    if explicit_path:
        p = Path(explicit_path).expanduser().resolve()
        if p.exists():
            return p
        raise FileNotFoundError(f"Arquivo de configuração explícito não encontrado: {explicit_path}")

    # 2. Variáveis de ambiente
    for env_var in ("MAZER_DEVOPS_CONFIG", "MAZER_CONFIG_PATH", "AZURE_DEVOPS_CONFIG"):
        val = os.environ.get(env_var)
        if val:
            p = Path(val).expanduser().resolve()
            if p.exists():
                return p

    # 3. Local project search (raiz do git ou cwd)
    git_root = find_git_root()
    search_dirs = [Path.cwd()]
    if git_root and git_root != Path.cwd():
        search_dirs.append(git_root)

    for base in search_dirs:
        # Verifica se há ponteiro .mazer.json
        local_pointer = base / ".mazer.json"
        if local_pointer.exists():
            try:
                data = json.loads(local_pointer.read_text())
                if "config_path" in data:
                    pointed_path = Path(data["config_path"]).expanduser().resolve()
                    if pointed_path.exists():
                        return pointed_path
                if "azure_devops" in data:
                    return local_pointer
            except Exception:
                pass

        # Verifica .mazer/devops.json
        local_mazer_devops = base / ".mazer" / "devops.json"
        if local_mazer_devops.exists():
            return local_mazer_devops

    # 4. Fallback ~/.config/mazer/devops.json
    xdg_config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    fallback = xdg_config / "mazer" / "devops.json"
    if fallback.exists():
        return fallback

    return None


def load_config(config_path: Optional[Path]) -> Dict[str, Any]:
    """Carrega o JSON de configuração ou retorna dicionário vazio se não existir."""
    if config_path and config_path.exists():
        try:
            return json.loads(config_path.read_text())
        except Exception as e:
            sys.stderr.write(f"Erro ao ler configuração em {config_path}: {e}\n")
    return {}


def parse_git_remote(remote_url: str) -> Dict[str, str]:
    """
    Extrai host, collection, project e repo a partir da URL do git remote.
    Exemplos suportados:
      https://devops.empresa.com/DefaultCollection/ProjectName/_git/RepoName
      https://tfs.corp.com/tfs/DefaultCollection/ProjectName/_git/RepoName
      ssh://user@devops.empresa.com:22/DefaultCollection/ProjectName/_git/RepoName
    """
    url = remote_url.strip()

    # Normalizar SSH para formato similar a HTTP
    # ssh://user@host:port/col/proj/_git/repo
    m_ssh = re.match(r"^ssh://(?:[^@]+@)?([^:/]+)(?::\d+)?/(.+)$", url)
    if m_ssh:
        host = f"https://{m_ssh.group(1)}"
        path = m_ssh.group(2)
        url = f"{host}/{path}"

    # Regex para Azure DevOps / TFS com _git/
    # Grupos: host, path_before_git, repo
    pattern = r"^(https?://[^/]+(?:/tfs)?)/([^/]+)/([^/]+)/_git/([^/]+?)(?:\.git)?$"
    m = re.match(pattern, url)
    if m:
        return {
            "host": m.group(1),
            "collection": m.group(2),
            "project": m.group(3),
            "repo": m.group(4),
            "raw_url": remote_url,
        }

    # Fallback para repos sem _git explícito ou estrutura de coleção única
    pattern_alt = r"^(https?://[^/]+(?:/tfs)?)/([^/]+)/([^/]+?)(?:\.git)?$"
    m_alt = re.match(pattern_alt, url)
    if m_alt:
        return {
            "host": m_alt.group(1),
            "collection": "DefaultCollection",
            "project": m_alt.group(2),
            "repo": m_alt.group(3),
            "raw_url": remote_url,
        }

    raise ValueError(f"Não foi possível identificar coleção/projeto/repositório a partir da URL git: {remote_url}")


def get_git_remote_url() -> Optional[str]:
    """Obtém a URL do remote origin via git local."""
    try:
        res = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        return res.stdout.strip()
    except Exception:
        return None


class AzureDevOpsClient:
    def __init__(
        self,
        host: str,
        collection: str,
        project: str,
        repo: str,
        pat: str,
        api_version: str = DEFAULT_API_VERSION,
        insecure_ssl: bool = False,
    ):
        self.host = host.rstrip("/")
        self.collection = collection
        self.project = project
        self.repo = repo
        self.pat = pat
        self.api_version = api_version
        self.insecure_ssl = insecure_ssl

        # Base 64 auth header
        auth_bytes = f":{self.pat}".encode("utf-8")
        self.auth_header = f"Basic {base64.b64encode(auth_bytes).decode('utf-8')}"

        if self.insecure_ssl:
            self.ssl_context = ssl._create_unverified_context()
        else:
            self.ssl_context = ssl.create_default_context()

    @property
    def repo_api_base(self) -> str:
        return f"{self.host}/{self.collection}/{self.project}/_apis/git/repositories/{self.repo}"

    @property
    def collection_api_base(self) -> str:
        return f"{self.host}/{self.collection}/_apis"

    def request(self, method: str, url: str, data: Optional[Dict[str, Any]] = None) -> Any:
        # Garante parâmetro api-version
        separator = "&" if "?" in url else "?"
        if "api-version=" not in url:
            url = f"{url}{separator}api-version={self.api_version}"

        payload = None
        headers = {
            "Authorization": self.auth_header,
            "Accept": "application/json",
        }
        if data is not None:
            payload = json.dumps(data).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=payload, headers=headers, method=method)

        try:
            with urllib.request.urlopen(req, context=self.ssl_context) as resp:
                raw = resp.read().decode("utf-8")
                if not raw:
                    return None
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            sys.stderr.write(f"HTTP Error {e.code} ({e.reason}) em {url}\n{err_body}\n")
            raise
        except urllib.error.URLError as e:
            if "certificate verify failed" in str(e):
                sys.stderr.write(
                    "Erro de validação SSL. O servidor utiliza certificado autoassinado/interno.\n"
                    "Configure 'insecure_ssl': true no seu devops.json ou use a flag --insecure.\n"
                )
            raise

    def get_connection_data(self) -> Dict[str, Any]:
        """Testa conexão e obtém dados do usuário autenticado."""
        preview_version = (
            self.api_version
            if self.api_version.endswith("-preview")
            else f"{self.api_version}-preview"
        )
        url = f"{self.collection_api_base}/connectionData?api-version={preview_version}"
        return self.request("GET", url)

    def get_current_user_id(self) -> str:
        data = self.get_connection_data()
        user_info = data.get("authenticatedUser", {})
        user_id = user_info.get("id")
        if not user_id:
            raise RuntimeError("Não foi possível determinar o ID do usuário autenticado via connectionData.")
        return user_id

    def get_pull_request(self, pr_id: int) -> Dict[str, Any]:
        url = f"{self.repo_api_base}/pullRequests/{pr_id}"
        return self.request("GET", url)

    def get_work_items(self, pr_id: int) -> Dict[str, Any]:
        url = f"{self.repo_api_base}/pullRequests/{pr_id}/workitems"
        return self.request("GET", url)

    def get_work_item(self, wi_id: int) -> Dict[str, Any]:
        url = f"{self.collection_api_base}/wit/workitems/{wi_id}"
        return self.request("GET", url)

    def get_work_item_comments(self, wi_id: int) -> Dict[str, Any]:
        """Comentários do work item; nas APIs 5.x o recurso só existe como preview."""
        preview_version = (
            self.api_version
            if self.api_version.endswith("-preview")
            else f"{self.api_version}-preview"
        )
        base = (
            f"{self.host}/{self.collection}/{self.project}/_apis"
            if self.project
            else self.collection_api_base
        )
        url = f"{base}/wit/workItems/{wi_id}/comments?api-version={preview_version}"
        return self.request("GET", url)

    def get_threads(self, pr_id: int) -> Dict[str, Any]:
        url = f"{self.repo_api_base}/pullRequests/{pr_id}/threads"
        return self.request("GET", url)

    def create_thread(
        self,
        pr_id: int,
        content: str,
        file_path: Optional[str] = None,
        line: Optional[int] = None,
    ) -> Dict[str, Any]:
        url = f"{self.repo_api_base}/pullRequests/{pr_id}/threads"
        payload: Dict[str, Any] = {
            "comments": [
                {
                    "parentCommentId": 0,
                    "content": content,
                    "commentType": 1,  # 1 = text
                }
            ],
            "status": 1,  # 1 = Active
        }

        if file_path:
            norm_path = file_path if file_path.startswith("/") else f"/{file_path}"
            target_line = line if line and line > 0 else 1
            payload["threadContext"] = {
                "filePath": norm_path,
                "rightFileStart": {"line": target_line, "offset": 1},
                "rightFileEnd": {"line": target_line, "offset": 1},
            }

        return self.request("POST", url, data=payload)

    def vote(self, pr_id: int, vote_value: int) -> Dict[str, Any]:
        reviewer_id = self.get_current_user_id()
        url = f"{self.repo_api_base}/pullRequests/{pr_id}/reviewers/{reviewer_id}"
        payload = {"vote": vote_value}
        return self.request("PUT", url, data=payload)


def resolve_client(args: argparse.Namespace) -> AzureDevOpsClient:
    """Instancia o cliente AzureDevOps combinando args, git remote e devops.json."""
    config_file = resolve_config_path(getattr(args, "config", None))
    config_data = load_config(config_file)

    # Informações do Remote
    remote_info: Dict[str, str] = {}
    remote_url = getattr(args, "remote", None) or get_git_remote_url()
    if remote_url:
        try:
            remote_info = parse_git_remote(remote_url)
        except Exception as e:
            if not getattr(args, "host", None):
                sys.stderr.write(f"Aviso ao analisar remote: {e}\n")

    host = getattr(args, "host", None) or remote_info.get("host")
    collection = getattr(args, "collection", None) or remote_info.get("collection")
    project = getattr(args, "project", None) or remote_info.get("project")
    repo = getattr(args, "repo", None) or remote_info.get("repo")

    # Resolução de Credenciais do Azure DevOps no config_data
    # Suporta:
    # 1. azure_devops.hosts[hostname]
    # 2. azure_devops.default
    # 3. azure_devops (raiz)
    # 4. variáveis de ambiente (AZURE_DEVOPS_PAT, etc.)
    ado_cfg = config_data.get("azure_devops", {})
    host_key = None
    if host:
        clean_host = re.sub(r"^https?://", "", host).split("/")[0].split(":")[0]
        hosts_map = ado_cfg.get("hosts", {})
        if clean_host in hosts_map:
            host_key = hosts_map[clean_host]

    resolved_cfg = host_key or ado_cfg.get("default") or ado_cfg

    pat = getattr(args, "pat", None) or os.environ.get("AZURE_DEVOPS_PAT") or resolved_cfg.get("pat")
    insecure = (
        getattr(args, "insecure", False)
        or os.environ.get("AZURE_DEVOPS_INSECURE_SSL", "").lower() in ("1", "true", "yes")
        or resolved_cfg.get("insecure_ssl", False)
    )
    api_version = (
        getattr(args, "api_version", None)
        or resolved_cfg.get("api_version")
        or DEFAULT_API_VERSION
    )

    if not host:
        host = resolved_cfg.get("base_url") or os.environ.get("AZURE_DEVOPS_BASE_URL")

    # Validação de campos obrigatórios
    missing = []
    if not host:
        missing.append("host (ou git remote origin)")
    if not collection:
        missing.append("collection")
    if not project:
        missing.append("project")
    if not repo:
        missing.append("repo")
    if not pat:
        missing.append("PAT (configure no devops.json ou variável AZURE_DEVOPS_PAT)")

    if missing:
        msg = (
            f"Configuração incompleta para Azure DevOps. Faltando: {', '.join(missing)}.\n"
            f"Arquivo de config resolvido: {config_file or 'Nenhum encontrado'}\n"
        )
        raise ValueError(msg)

    return AzureDevOpsClient(
        host=host,
        collection=collection,
        project=project,
        repo=repo,
        pat=pat,
        api_version=api_version,
        insecure_ssl=insecure,
    )


# --- Comandos CLI ---

def cmd_config_show(args: argparse.Namespace) -> int:
    config_file = resolve_config_path(getattr(args, "config", None))
    print(f"Arquivo de configuração resolvido: {config_file or 'Nenhum encontrado'}")

    remote_url = get_git_remote_url()
    print(f"Git remote origin: {remote_url or 'Nenhum remote encontrado'}")
    if remote_url:
        try:
            parsed = parse_git_remote(remote_url)
            print("  Host:       ", parsed.get("host"))
            print("  Collection: ", parsed.get("collection"))
            print("  Project:    ", parsed.get("project"))
            print("  Repo:       ", parsed.get("repo"))
        except Exception as e:
            print(f"  Erro no parsing: {e}")

    if config_file:
        data = load_config(config_file)
        ado = data.get("azure_devops", {})
        print("\nConfigurações encontradas em devops.json:")
        if "hosts" in ado:
            print(f"  Hosts mapeados: {list(ado['hosts'].keys())}")
        if "default" in ado:
            pat = ado["default"].get("pat", "")
            masked = f"{pat[:4]}***{pat[-4:]}" if len(pat) > 8 else "***"
            print(f"  Padrão: host={ado['default'].get('base_url')}, pat={masked}")
    return 0


def cmd_config_test(args: argparse.Namespace) -> int:
    client = resolve_client(args)
    print(f"Conectando a {client.host}/{client.collection} (repo: {client.repo})...")
    data = client.get_connection_data()
    user = data.get("authenticatedUser", {})
    print("Conexão estabelecida com sucesso!")
    print(f"  Usuário: {user.get('displayName')} ({user.get('providerDisplayName')})")
    print(f"  ID/GUID: {user.get('id')}")
    return 0


def cmd_pr_view(args: argparse.Namespace) -> int:
    client = resolve_client(args)
    pr = client.get_pull_request(args.id)

    if args.json:
        print(json.dumps(pr, indent=2, ensure_ascii=False))
        return 0

    print(f"PR #{pr.get('pullRequestId')}: {pr.get('title')}")
    print("=" * 60)
    print(f"Status:       {pr.get('status')} (Merge: {pr.get('mergeStatus')})")
    print(f"Autor:        {pr.get('createdBy', {}).get('displayName')}")
    print(f"Origem:       {pr.get('sourceRefName', '').replace('refs/heads/', '')}")
    print(f"Destino:      {pr.get('targetRefName', '').replace('refs/heads/', '')}")
    print(f"Data Criação: {pr.get('creationDate')}")
    print("-" * 60)
    print("Descrição:")
    desc = pr.get("description", "").strip()
    print(desc if desc else "(Sem descrição)")
    return 0


def print_work_item_details(wi: Dict[str, Any], indent: str = "") -> None:
    fields = wi.get("fields", {})
    wi_id = wi.get("id") or fields.get("System.Id")
    wi_type = fields.get("System.WorkItemType", "WorkItem")
    title = fields.get("System.Title", "(Sem título)")
    state = fields.get("System.State", "-")
    assigned = fields.get("System.AssignedTo")
    if isinstance(assigned, dict):
        assigned = assigned.get("displayName") or assigned.get("uniqueName")
    desc = (fields.get("System.Description") or "").strip()
    criteria = (fields.get("Microsoft.VSTS.Common.AcceptanceCriteria") or "").strip()

    print(f"{indent}Work Item #{wi_id} [{wi_type}] — {title}")
    print(f"{indent}Status:      {state}")
    if assigned:
        print(f"{indent}Responsável: {assigned}")
    if desc:
        print(f"{indent}Descrição:\n{indent}  {desc}")
    if criteria:
        print(f"{indent}Critérios de Aceite:\n{indent}  {criteria}")


def print_comments(comments: List[Dict[str, Any]], error: Optional[str] = None) -> None:
    print("\nComentários:")
    if error:
        print(f"  (Falha ao obter comentários: {error})")
    elif not comments:
        print("  (Sem comentários)")
    for c in comments:
        print(f"  [{c.get('created')}] {c.get('author')}:\n    {(c.get('body') or '').strip()}")


def cmd_workitem(args: argparse.Namespace) -> int:
    raw_targets = args.target
    if len(raw_targets) > 1 and raw_targets[0].lower() not in ("view", "get", "show"):
        raise ValueError(f"Ação inválida para workitem: '{raw_targets[0]}'. Use 'ado.py workitem <id>' ou 'ado.py workitem view <id>'.")
    wi_id = int(str(raw_targets[-1]).lstrip("#"))

    client = resolve_client(args)
    wi = client.get_work_item(wi_id)

    comments = None
    comments_error = None
    comments_truncated = False
    if args.comments:
        try:
            raw = client.get_work_item_comments(wi_id) or {}
            items = raw.get("comments")
            if items is None:
                items = raw.get("value") or []
            comments = [
                {
                    "author": (c.get("createdBy") or c.get("revisedBy") or {}).get("displayName"),
                    "created": c.get("createdDate") or c.get("revisedDate"),
                    "body": c.get("text"),
                }
                for c in items
            ]
            total = raw.get("totalCount")
            comments_truncated = bool(raw.get("continuationToken")) or (
                isinstance(total, int) and total > len(comments)
            )
        except Exception as e:
            comments = []
            comments_error = str(e)
        wi["comments"] = comments
        if comments_error:
            wi["comments_error"] = comments_error
        if comments_truncated:
            wi["comments_truncated"] = True

    if args.json:
        print(json.dumps(wi, indent=2, ensure_ascii=False))
        return 0

    print_work_item_details(wi)
    if comments is not None:
        print_comments(comments, comments_error)
    return 0


def cmd_pr_workitems(args: argparse.Namespace) -> int:
    client = resolve_client(args)
    items = client.get_work_items(args.id)
    values = items.get("value", [])

    detailed_items = []
    if getattr(args, "details", False) or not args.json:
        for wi_ref in values:
            wi_id = wi_ref.get("id")
            if wi_id is not None:
                try:
                    detailed_items.append(client.get_work_item(int(wi_id)))
                except Exception:
                    detailed_items.append(wi_ref)

    if args.json:
        if getattr(args, "details", False):
            print(json.dumps({"count": len(detailed_items), "value": detailed_items}, indent=2, ensure_ascii=False))
        else:
            print(json.dumps(items, indent=2, ensure_ascii=False))
        return 0

    print(f"Work Items vinculados ao PR #{args.id} ({len(values)}):")
    for idx, wi in enumerate(detailed_items):
        if "fields" in wi:
            if idx > 0:
                print("-" * 40)
            print_work_item_details(wi, indent="  ")
        else:
            print(f"  - #{wi.get('id')}: {wi.get('url')}")
    return 0


def cmd_pr_threads(args: argparse.Namespace) -> int:
    client = resolve_client(args)
    threads = client.get_threads(args.id)

    if args.json:
        print(json.dumps(threads, indent=2, ensure_ascii=False))
        return 0

    values = threads.get("value", [])
    print(f"Threads de discussão do PR #{args.id} ({len(values)}):")
    for t in values:
        t_id = t.get("id")
        ctx = t.get("threadContext")
        location = ""
        if ctx:
            path = ctx.get("filePath")
            line = ctx.get("rightFileStart", {}).get("line")
            location = f" [{path}:{line}]"

        comments = t.get("comments", [])
        print(f"\nThread #{t_id} (Status: {t.get('status')}){location}:")
        for c in comments:
            author = c.get("author", {}).get("displayName", "Desconhecido")
            content = c.get("content", "").strip()
            print(f"  - {author}: {content}")
    return 0


def cmd_pr_comment(args: argparse.Namespace) -> int:
    client = resolve_client(args)
    res = client.create_thread(
        pr_id=args.id,
        content=args.body,
        file_path=args.file,
        line=args.line,
    )
    t_id = res.get("id")
    if args.file:
        print(f"Comentário inline publicado com sucesso na Thread #{t_id} ({args.file}:{args.line or 1}).")
    else:
        print(f"Comentário geral publicado com sucesso na Thread #{t_id}.")
    return 0


def cmd_pr_vote(args: argparse.Namespace) -> int:
    client = resolve_client(args)
    vote_map = {
        "approve": 10,
        "approve-suggestions": 5,
        "reset": 0,
        "wait": -5,
        "reject": -10,
    }
    vote_val = vote_map[args.vote]
    res = client.vote(args.id, vote_val)
    print(f"Voto '{args.vote}' ({vote_val}) registrado com sucesso para o PR #{args.id}.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ado.py",
        description="Helper CLI para automação de Pull Requests no Azure DevOps Server.",
    )
    # Argumentos globais de conexão/config
    parser.add_argument("--config", help="Caminho explícito para o arquivo devops.json")
    parser.add_argument("--remote", help="URL do git remote para extrair host/projeto/repo")
    parser.add_argument("--host", help="Sobrescreve a URL base do servidor")
    parser.add_argument("--collection", help="Sobrescreve o nome da coleção")
    parser.add_argument("--project", help="Sobrescreve o nome do projeto")
    parser.add_argument("--repo", help="Sobrescreve o nome do repositório")
    parser.add_argument("--pat", help="Sobrescreve o Personal Access Token")
    parser.add_argument("--insecure", action="store_true", help="Ignora verificação SSL")
    parser.add_argument("--api-version", default=DEFAULT_API_VERSION, help="Versão da API REST")

    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # config
    p_cfg = subparsers.add_parser("config", help="Diagnóstico e teste de configuração")
    cfg_subs = p_cfg.add_subparsers(dest="config_action", required=True)
    cfg_subs.add_parser("show", help="Exibe caminhos e resolução de configuração")
    cfg_subs.add_parser("test", help="Testa conectividade e credenciais com o servidor")

    # workitem / wit
    p_wit = subparsers.add_parser(
        "workitem",
        aliases=["wit"],
        help="Consulta detalhes de um Work Item no Azure Boards",
    )
    p_wit.add_argument(
        "target",
        nargs="+",
        help="ID do Work Item (ex: '1234' ou 'view 1234')",
    )
    p_wit.add_argument("--comments", action="store_true", help="Inclui os comentários do Work Item")
    p_wit.add_argument("--json", action="store_true", help="Saída em JSON")

    # pr
    p_pr = subparsers.add_parser("pr", help="Operações em Pull Requests")
    pr_subs = p_pr.add_subparsers(dest="pr_action", required=True)

    # pr view
    p_view = pr_subs.add_parser("view", help="Exibe detalhes do PR")
    p_view.add_argument("id", type=int, help="ID do Pull Request")
    p_view.add_argument("--json", action="store_true", help="Saída em JSON")

    # pr workitems
    p_wi = pr_subs.add_parser("workitems", help="Lista work items associados ao PR")
    p_wi.add_argument("id", type=int, help="ID do Pull Request")
    p_wi.add_argument("--details", action="store_true", help="Inclui os campos detalhados de cada Work Item no JSON")
    p_wi.add_argument("--json", action="store_true", help="Saída em JSON")

    # pr threads
    p_th = pr_subs.add_parser("threads", help="Lista discussões do PR")
    p_th.add_argument("id", type=int, help="ID do Pull Request")
    p_th.add_argument("--json", action="store_true", help="Saída em JSON")

    # pr comment
    p_cmt = pr_subs.add_parser("comment", help="Publica comentário geral ou inline")
    p_cmt.add_argument("id", type=int, help="ID do Pull Request")
    p_cmt.add_argument("--body", required=True, help="Texto do comentário")
    p_cmt.add_argument("--file", help="Caminho do arquivo para comentário inline")
    p_cmt.add_argument("--line", type=int, help="Linha do arquivo para comentário inline")

    # pr vote
    p_vote = pr_subs.add_parser("vote", help="Aplica voto no PR")
    p_vote.add_argument("id", type=int, help="ID do Pull Request")
    p_vote.add_argument(
        "--vote",
        required=True,
        choices=["approve", "approve-suggestions", "wait", "reject", "reset"],
        help="Voto a ser aplicado",
    )

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    try:
        if args.subcommand == "config":
            if args.config_action == "show":
                return cmd_config_show(args)
            elif args.config_action == "test":
                return cmd_config_test(args)

        elif args.subcommand in ("workitem", "wit"):
            return cmd_workitem(args)

        elif args.subcommand == "pr":
            if args.pr_action == "view":
                return cmd_pr_view(args)
            elif args.pr_action == "workitems":
                return cmd_pr_workitems(args)
            elif args.pr_action == "threads":
                return cmd_pr_threads(args)
            elif args.pr_action == "comment":
                return cmd_pr_comment(args)
            elif args.pr_action == "vote":
                return cmd_pr_vote(args)

    except Exception as e:
        sys.stderr.write(f"Erro: {e}\n")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
