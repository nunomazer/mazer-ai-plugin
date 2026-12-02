#!/usr/bin/env python3
"""
explain_video.py — Gera o vídeo de um documento (mazer-explain) a partir do roteiro validado.

Calcula a linha do tempo (timeline.json) a partir das durações medidas de cada frase e grava as legendas
SRT e WebVTT. Lê a seção aula do devops.json, verifica o ambiente, instala as ferramentas na pasta
própria só com a permissão do usuário e registra o perfil da máquina. Gera a narração, frase a frase,
com o cache de áudio da pasta de ferramentas. Monta o MP4 com o HyperFrames, sem rede, depois de conferir
a composição, acrescenta a legenda como faixa e captura os quadros da conferência visual. Só biblioteca
padrão; o que precisa de numpy, onnxruntime e Kokoro roda no explain_tts.py, com o Python da pasta de
ferramentas.
"""

import argparse
import contextlib
import copy
import datetime
import errno
import hashlib
import html.parser
import http.client
import json
import math
import os
import platform as platform_module
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import wave
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Set, Tuple

from ado import resolve_config_path
from explain_render import LANGS, _is_outside_cwd, data_root, find_chrome
from explain_scenes import MAX_MINUTES, MIN_MINUTES, SCENE_SCRIPT, SCRIPT_ID_RE, canonical_sha256, validate_script, write_composition

FPS = 30
GAP_S = 0.5
PAUSE_S = 1.0
HOLD_S = 1.0
PAUSE_FACTOR = {"technical": 1.0, "mixed": 1.2, "other": 1.2, "non_technical": 1.4, "expert": 0.8}
SUBTITLE_LINE_LENGTH = 42
SUBTITLE_LINES_PER_CUE = 2

Cue = Tuple[float, float, str]


def beat_audio(scene: str, beat: str) -> str:
    """Caminho do áudio da frase, relativo à pasta de trabalho."""
    return f"audio/{scene}/{beat}.wav"


def snap(seconds: float) -> float:
    """Arredonda o tempo para o quadro mais próximo."""
    return round(seconds * FPS) / FPS


def _word_start(text: str, index: int) -> int:
    """Posição do primeiro caractere da palavra de índice dado, entre os trechos separados por espaço que têm letra."""
    position = 0
    count = 0
    for token in text.split():
        position = text.index(token, position)
        if any(char.isalpha() for char in token):
            if count == index:
                return position
            count += 1
        position += len(token)
    return len(text)


def build_timeline(script: Dict[str, Any], durations: Dict[str, float]) -> Dict[str, Any]:
    """Linha do tempo do vídeo; durations tem a chave "<scene>/<sentence>" com a duração do áudio em segundos."""
    factor = PAUSE_FACTOR[script.get("audience", "technical")]
    missing = [f"{scene['id']}/{beat['id']}" for scene in script["scenes"] for beat in scene["beats"] if f"{scene['id']}/{beat['id']}" not in durations]
    if missing:
        raise ValueError("falta a duração de: " + ", ".join(missing))
    scenes: List[Dict[str, Any]] = []
    beats: List[Dict[str, Any]] = []
    cursor = 0.0
    for scene in script["scenes"]:
        scene_start = cursor
        start = snap(cursor + GAP_S * factor)
        raw_end = start
        for position, beat in enumerate(scene["beats"]):
            duration = float(durations[f"{scene['id']}/{beat['id']}"])
            raw_end = start + duration
            action = beat["action"]
            action_s = start
            if "at_word" in action:
                action_s = snap(start + duration * _word_start(beat["text"], action["at_word"]) / len(beat["text"]))
            beats.append({
                "scene": scene["id"], "id": beat["id"], "start_s": snap(start), "end_s": snap(raw_end),
                "action_s": snap(action_s), "audio": beat_audio(scene["id"], beat["id"]),
            })
            if position + 1 < len(scene["beats"]):
                start = snap(raw_end + (PAUSE_S if beat.get("pause") else GAP_S) * factor)
        cursor = snap(raw_end + HOLD_S * factor)
        scenes.append({"id": scene["id"], "title": scene["title"], "chapter": scene["chapter"], "start_s": snap(scene_start), "end_s": cursor})
    return {"schema_version": 1, "script_sha256": canonical_sha256(script), "fps": FPS, "duration_s": cursor, "scenes": scenes, "beats": beats}


def wrap_lines(text: str) -> List[str]:
    """Quebra o texto em linhas de até 42 caracteres, em espaço; uma palavra maior fica sozinha."""
    lines: List[str] = []
    current = ""
    for word in text.split():
        if current and len(current) + 1 + len(word) <= SUBTITLE_LINE_LENGTH:
            current = f"{current} {word}"
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def subtitle_cues(script: Dict[str, Any], timeline: Dict[str, Any]) -> List[Cue]:
    """Deixas (início, fim, texto) de todas as frases, com o tempo da frase dividido pela proporção de caracteres."""
    texts = {(scene["id"], beat["id"]): beat["text"] for scene in script["scenes"] for beat in scene["beats"]}
    cues: List[Cue] = []
    for item in timeline["beats"]:
        lines = wrap_lines(texts[(item["scene"], item["id"])])
        groups = ["\n".join(lines[i:i + SUBTITLE_LINES_PER_CUE]) for i in range(0, len(lines), SUBTITLE_LINES_PER_CUE)]
        total = sum(len(group) for group in groups)
        span = item["end_s"] - item["start_s"]
        done = 0
        start = item["start_s"]
        for group in groups:
            done += len(group)
            end = item["end_s"] if done == total else item["start_s"] + span * done / total
            cues.append((round(start, 3), round(end, 3), group))
            start = end
    return cues


def _timestamp(seconds: float, separator: str) -> str:
    millis = round(seconds * 1000)
    hours, millis = divmod(millis, 3600000)
    minutes, millis = divmod(millis, 60000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{millis:03d}"


def srt_text(cues: List[Cue]) -> str:
    blocks = [f"{number}\n{_timestamp(start, ',')} --> {_timestamp(end, ',')}\n{text}\n" for number, (start, end, text) in enumerate(cues, 1)]
    return "\n".join(blocks)


def vtt_text(cues: List[Cue]) -> str:
    blocks = [f"{_timestamp(start, '.')} --> {_timestamp(end, '.')}\n{text}\n" for start, end, text in cues]
    return "WEBVTT\n\n" + "\n".join(blocks)


PLUGIN_ROOT = Path(__file__).resolve().parent.parent
VIDEO_DIR = PLUGIN_ROOT / "video"
REQUIREMENTS_FILE = VIDEO_DIR / "requirements.txt"
NODE_PACKAGE_FILES = ("package.json", "package-lock.json")

TOOLS_PARTS = ("mazer-ai-plugin", "video")
ENV_DIRNAME = "env"
NODE_DIRNAME = "node"
MODELS_DIRNAME = "models"
HF_CACHE_DIRNAME = "hyperframes-cache"
PROFILE_FILE = "perfil.json"

PINNED_PACKAGES = ("kokoro-onnx", "onnxruntime", "soundfile", "numpy")
HYPERFRAMES_VERSION = "0.9.9"
NODE_MIN = 22
CHROME_HEADLESS_VERSIONS = ("152.0.7977.30", "150.0.7871.124")
CHROME_HEADLESS_NAMES = ("chrome-headless-shell", "chrome-headless-shell.exe")
MODEL_BASE_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODEL_FILES = (
    {"name": "kokoro-v1.0.fp16.onnx", "size_bytes": 177464787, "sha256": "c1610a859f3bdea01107e73e50100685af38fff88f5cd8e5c56df109ec880204"},
    {"name": "voices-v1.0.bin", "size_bytes": 28214398, "sha256": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"},
)
HF_ENV: Dict[str, str] = {
    "HYPERFRAMES_NO_TELEMETRY": "1",
    "DO_NOT_TRACK": "1",
    "HYPERFRAMES_NO_UPDATE_CHECK": "1",
    "HYPERFRAMES_SKIP_SKILLS": "1",
    "HYPERFRAMES_NO_AUTO_INSTALL": "1",
    "HYPERFRAMES_AGENT": "1",
    "HYPERFRAMES_NO_OPTIONAL_INSTALL": "1",
    "HYPERFRAMES_NO_PREVIEW_DISCOVERY": "1",
}

PYTHON_ENV_BYTES = 153_000_000
NODE_PACKAGES_BYTES = 121_000_000
CHROME_BYTES = 261_000_000
FREE_MIN_BYTES = 1_000_000_000
PYPI_ORIGIN = "https://pypi.org"
NPM_ORIGIN = "https://registry.npmjs.org"
CHROME_ORIGIN = "https://storage.googleapis.com/chrome-for-testing-public"
KIND_ORDER = {"python": 0, "node": 1, "model": 2, "chrome": 3}

SYSTEM_BIN_DIRS: Tuple[str, ...] = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
SYSTEM_PATH_DIRS = ("/usr/local/bin", "/usr/bin", "/bin")
NAMESPACE_PROGRAMS = ("unshare", "sh", "ip")
NETNS_SCRIPT = '"$1" link set lo up && shift && exec "$@"'
NETNS_PROBE = ("-c", "exit 0")

PROBE_TIMEOUT_S = 30
INSTALL_TIMEOUT_S = 1800
DOWNLOAD_TIMEOUT_S = 60
ENCODER_TIMEOUT_S = 20
CHUNK_BYTES = 1 << 20

WINDOWS_PLATFORMS = ("win32", "cygwin", "msys")
OS_RELEASE_FILES = (Path("etc") / "os-release", Path("usr") / "lib" / "os-release")
SYSTEM_HINTS = {
    "debian": "sudo apt install python3-venv ffmpeg; o Node 22 ou mais novo vem de nodejs.org ou do repositório NodeSource, porque o nodejs do apt é mais antigo",
    "fedora": "sudo dnf install python3 nodejs ffmpeg",
    "arch": "sudo pacman -S python nodejs npm ffmpeg",
    "darwin": "brew install python node ffmpeg",
    "windows": "winget install Python.Python.3.12 OpenJS.NodeJS.LTS Gyan.FFmpeg",
}
LINUX_FAMILIES = (("debian", ("debian", "ubuntu")), ("fedora", ("fedora",)), ("arch", ("arch",)))
GENERIC_HINT = "instale o Python 3 com venv, o Node 22 ou mais novo e o ffmpeg com o ffprobe pelo gerenciador de pacotes do sistema"
NVM_INSTALL_HINT = "nvm install 22, num terminal: o nvm já está instalado e baixa o Node 22"
NVM_USE_HINT = "nvm use node, num terminal: há um Node 22 ou mais novo no nvm, mas ele não respondeu"
NVM_PLATFORMS = ("linux", "darwin")
NVM_VERSION_RE = re.compile(r"v(\d+)\.(\d+)\.(\d+)")

DEFAULT_CONFIG: Dict[str, Any] = {
    "video": {"engine": "hyperframes", "resolution": 1080, "chrome": "auto"},
    "tts": {"provider": "kokoro", "voices": {"pt-BR": "pf_dora", "en": "af_heart", "es": "ef_dora"}, "pronunciations": {}},
    "llm": {"provider": None},
}
RESOLUTIONS = (1080, 720)
CHROME_MODES = ("auto", "bundled", "system")
VOICE_RE = re.compile(r"[a-z]{2}_[a-z0-9]+")

ENCODERS = ("libx264", "h264_nvenc", "h264_vaapi", "h264_qsv", "h264_videotoolbox", "h264_amf")
ENCODER_TEST_INPUT = "testsrc=duration=1:size=320x240:rate=30"
GPU_VENDORS = {"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}
GIB = 1024 ** 3
PROFILE_SCHEMA = 1
RENDER_FACTOR_DEFAULT = 0.35
FINGERPRINT_KEYS = ("system", "arch", "cores", "memory_gb", "versions", "chrome")

VENV_PROBE = "import ensurepip, venv"
ENV_PROBE = (
    "import importlib.metadata as m, json, sys\n"
    "found = {}\n"
    "for name in sys.argv[1:]:\n"
    "    try:\n"
    "        found[name] = m.version(name)\n"
    "    except m.PackageNotFoundError:\n"
    "        found[name] = None\n"
    "print(json.dumps({'python': sys.version.split()[0], 'packages': found}))\n"
)
PROVIDERS_PROBE = "import onnxruntime\nprint('\\n'.join(onnxruntime.get_available_providers()))\n"

Runner = Callable[..., Tuple[int, str, str]]
"""Chamado como run(args, timeout) ou run(args, timeout, env=..., cwd=...); devolve (código, stdout, stderr)."""


def _package_key(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def read_pinned(path: Path, names: Iterable[str] = PINNED_PACKAGES) -> Dict[str, str]:
    """Versões exatas dos pacotes pedidos, lidas das linhas nome==versão do arquivo."""
    versions: Dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        requirement = line.split("#", 1)[0].strip()
        if "==" in requirement:
            name, version = requirement.split("==", 1)
            versions[_package_key(name)] = version.strip()
    return {name: versions[_package_key(name)] for name in names if _package_key(name) in versions}


PINNED = read_pinned(REQUIREMENTS_FILE)


def _is_windows(platform: str) -> bool:
    return platform in WINDOWS_PLATFORMS


def tools_dir() -> Path:
    """Pasta de ferramentas do vídeo: data_root() mais mazer-ai-plugin/video."""
    return data_root().joinpath(*TOOLS_PARTS)


def venv_python(tools: Path, platform: str = sys.platform) -> Path:
    env = Path(tools) / ENV_DIRNAME
    return env / "Scripts" / "python.exe" if _is_windows(platform) else env / "bin" / "python"


def hyperframes_bin(tools: Path, platform: str = sys.platform) -> Path:
    name = "hyperframes.cmd" if _is_windows(platform) else "hyperframes"
    return Path(tools) / NODE_DIRNAME / "node_modules" / ".bin" / name


def model_path(tools: Path, name: str) -> Path:
    return Path(tools) / MODELS_DIRNAME / name


def hf_env(tools: Path) -> Dict[str, str]:
    """HF_ENV mais HYPERFRAMES_CACHE_DIR absoluto na pasta de ferramentas."""
    return {**HF_ENV, "HYPERFRAMES_CACHE_DIR": str(Path(tools).absolute() / HF_CACHE_DIRNAME)}


def _make_tools_dir(tools: Path) -> None:
    Path(tools).mkdir(mode=0o700, parents=True, exist_ok=True)


def _lang_list() -> str:
    return ", ".join(LANGS[:-1]) + " e " + LANGS[-1]


def _config_section(parent: Dict[str, Any], key: str, path: str, warnings: List[str]) -> Optional[Dict[str, Any]]:
    """Subseção da configuração: ausente dá None; fora da forma de objeto dá None e um aviso."""
    if key not in parent:
        return None
    if isinstance(parent[key], dict):
        return parent[key]
    warnings.append(f"Aviso: {path} não é um objeto; vale o padrão.")
    return None


def _merge_video(config: Dict[str, Any], video: Dict[str, Any], warnings: List[str]) -> None:
    if "engine" in video and video["engine"] != "hyperframes":
        warnings.append("Aviso: aula.video.engine está fora desta versão, que usa só hyperframes; vale hyperframes.")
    if "resolution" in video:
        value = video["resolution"]
        if type(value) is int and value in RESOLUTIONS:
            config["video"]["resolution"] = value
        else:
            warnings.append("Aviso: aula.video.resolution aceita 1080 ou 720; vale 1080.")
    if "chrome" in video:
        value = video["chrome"]
        if isinstance(value, str) and value in CHROME_MODES:
            config["video"]["chrome"] = value
        else:
            warnings.append("Aviso: aula.video.chrome aceita auto, bundled ou system; vale auto.")


def _merge_tts(config: Dict[str, Any], tts: Dict[str, Any], warnings: List[str]) -> None:
    if "provider" in tts and tts["provider"] != "kokoro":
        warnings.append("Aviso: aula.tts.provider está fora desta versão, que usa só kokoro; vale kokoro.")
    voices = _config_section(tts, "voices", "aula.tts.voices", warnings)
    if voices is not None:
        if any(key not in LANGS for key in voices):
            warnings.append(f"Aviso: aula.tts.voices aceita só {_lang_list()}; os outros idiomas foram ignorados.")
        for lang in LANGS:
            if lang not in voices:
                continue
            value = voices[lang]
            if isinstance(value, str) and VOICE_RE.fullmatch(value):
                config["tts"]["voices"][lang] = value
            else:
                default = DEFAULT_CONFIG["tts"]["voices"][lang]
                warnings.append(f"Aviso: aula.tts.voices.{lang} não é um nome de voz do Kokoro; vale {default}.")
    pronunciations = _config_section(tts, "pronunciations", "aula.tts.pronunciations", warnings)
    if pronunciations is not None:
        if any(key not in LANGS for key in pronunciations):
            warnings.append(f"Aviso: aula.tts.pronunciations aceita só {_lang_list()}; os outros idiomas foram ignorados.")
        for lang in LANGS:
            if lang not in pronunciations:
                continue
            entries = pronunciations[lang]
            if not isinstance(entries, dict):
                warnings.append(f"Aviso: aula.tts.pronunciations.{lang} não é um objeto; foi ignorado.")
                continue
            valid = {word: spelling for word, spelling in entries.items() if word.strip() and isinstance(spelling, str) and spelling.strip()}
            if len(valid) != len(entries):
                warnings.append(f"Aviso: aula.tts.pronunciations.{lang} tem palavra ou grafia vazia, ou grafia que não é texto; a entrada foi ignorada.")
            if valid:
                config["tts"]["pronunciations"][lang] = valid


def _merge_aula(config: Dict[str, Any], aula: Any, warnings: List[str]) -> None:
    if not isinstance(aula, dict):
        warnings.append("Aviso: aula não é um objeto; vale a configuração padrão do vídeo.")
        return
    video = _config_section(aula, "video", "aula.video", warnings)
    if video is not None:
        _merge_video(config, video, warnings)
    tts = _config_section(aula, "tts", "aula.tts", warnings)
    if tts is not None:
        _merge_tts(config, tts, warnings)
    llm = _config_section(aula, "llm", "aula.llm", warnings)
    if llm is not None and llm.get("provider") not in (None, ""):
        warnings.append("Aviso: aula.llm.provider está fora desta versão, que não usa LLM por API; vale null.")


def load_video_config(path: Optional[str]) -> Tuple[Dict[str, Any], List[str]]:
    """Configuração do vídeo (a seção aula do devops.json sobre DEFAULT_CONFIG) e os avisos.

    Lê só a chave aula. Os avisos citam o caminho do arquivo e o caminho da chave dentro de aula, nunca um valor
    do arquivo, porque as outras seções guardam tokens. Arquivo ausente ou sem aula dá o padrão, sem aviso; só
    aula malformada, ou o arquivo que não é um objeto JSON, dá aviso.
    """
    config = copy.deepcopy(DEFAULT_CONFIG)
    try:
        resolved = resolve_config_path(path)
    except FileNotFoundError:
        return config, []
    if resolved is None:
        return config, []
    try:
        data = json.loads(resolved.read_text(encoding="utf-8"))
    except OSError:
        return config, [f"Aviso: não foi possível ler {resolved}; vale a configuração padrão do vídeo."]
    except ValueError:
        return config, [f"Aviso: {resolved} não é um JSON válido; vale a configuração padrão do vídeo."]
    if not isinstance(data, dict):
        return config, [f"Aviso: {resolved} não é um objeto JSON; vale a configuração padrão do vídeo."]
    if "aula" not in data:
        return config, []
    warnings: List[str] = []
    _merge_aula(config, data["aula"], warnings)
    return config, warnings


def run_command(args: List[str], timeout: float, env: Optional[Mapping[str, str]] = None, cwd: Optional[Path] = None) -> Tuple[int, str, str]:
    """Roda a lista de argumentos sem shell e devolve (código, stdout, stderr); env acrescenta variáveis ao ambiente.

    O tempo esgotado devolve 124, e o programa que não abre devolve 127.
    """
    try:
        result = subprocess.run(
            [str(arg) for arg in args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env={**os.environ, **env} if env else None,
            cwd=str(cwd) if cwd else None,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, "", f"tempo esgotado depois de {timeout:g} s"
    except OSError as error:
        return 127, "", str(error)
    return result.returncode, result.stdout or "", result.stderr or ""


def find_program(
    name: str,
    which: Callable[..., Optional[str]] = shutil.which,
    environ: Mapping[str, str] = os.environ,
    cwd: Callable[[], str] = os.getcwd,
) -> Optional[str]:
    """Caminho do programa no PATH, com a regra da busca do Chrome: sem entradas vazias nem ".", e fora da pasta atual."""
    entries = [
        entry.strip()
        for entry in (environ.get("PATH") or environ.get("Path") or "").split(os.pathsep)
        if entry.strip() not in ("", ".")
    ]
    if not entries:
        return None
    found = which(name, path=os.pathsep.join(entries))
    if found and _is_outside_cwd(found, cwd()):
        return found
    return None


def _version_text(output: str) -> Optional[str]:
    match = re.search(r"\d+\.\d+(?:\.\d+)?", output)
    return match.group(0) if match else None


def neutral_dir(tools: Path) -> Path:
    """Pasta de trabalho dos comandos: a de ferramentas, se existe, senão a pasta pessoal; nunca a pasta do projeto."""
    return Path(tools) if Path(tools).is_dir() else Path.home()


def _in_folder(run: Runner, folder: Path) -> Runner:
    """O mesmo Runner, com cwd=folder quando a chamada não traz outro, para nada ler config ou código da pasta atual."""
    def wrapped(args: List[str], timeout: float, **options: Any) -> Tuple[int, str, str]:
        options.setdefault("cwd", folder)
        return run(args, timeout, **options)
    return wrapped


def _node_version(node: str, run: Runner) -> Optional[str]:
    code, out, _ = run([node, "--version"], PROBE_TIMEOUT_S)
    return _version_text(out) if code == 0 else None


def _node_fits(version: Optional[str]) -> bool:
    return version is not None and int(version.split(".")[0]) >= NODE_MIN


def _nvm_dir(environ: Mapping[str, str]) -> Path:
    """$NVM_DIR quando absoluto, senão ~/.nvm; um caminho relativo apontaria para a pasta do projeto."""
    configured = environ.get("NVM_DIR", "").strip()
    path = Path(configured).expanduser() if configured else None
    return path if path is not None and path.is_absolute() else Path.home() / ".nvm"


def _nvm_nodes(nvm_dir: Path) -> List[Path]:
    """Os node de <nvm>/versions/node/vX.Y.Z/bin com X >= NODE_MIN, do mais novo ao mais antigo, pelo nome da pasta."""
    found = []
    for folder in (nvm_dir / "versions" / "node").glob("v*"):
        match = NVM_VERSION_RE.fullmatch(folder.name)
        node = folder / "bin" / "node"
        if match and int(match.group(1)) >= NODE_MIN and node.is_file():
            found.append((tuple(int(part) for part in match.groups()), node))
    return [node for _, node in sorted(found, reverse=True)]


def find_node(
    platform: str,
    run: Runner,
    which: Callable[..., Optional[str]] = shutil.which,
    environ: Mapping[str, str] = os.environ,
) -> Dict[str, Any]:
    """Node 22 ou mais novo: o do PATH; senão, no Linux e no macOS, o mais novo do nvm em $NVM_DIR ou ~/.nvm.

    O nvm nunca é chamado, porque é função de shell; a versão de cada candidato é confirmada com node --version.
    Devolve path, source (path ou nvm), version, path_version (a do PATH, mesmo antiga), nvm_dir e nvm_newer
    (há pasta do nvm com Node 22 ou mais novo).
    """
    result: Dict[str, Any] = {"path": None, "source": None, "version": None, "path_version": None, "nvm_dir": None, "nvm_newer": False}
    on_path = find_program("node", which, environ)
    if on_path:
        result["path_version"] = _node_version(on_path, run)
        if _node_fits(result["path_version"]):
            result.update(path=on_path, source="path", version=result["path_version"])
            return result
    if platform in NVM_PLATFORMS:
        nvm_dir = _nvm_dir(environ)
        if nvm_dir.is_dir():
            result["nvm_dir"] = str(nvm_dir)
            for node in _nvm_nodes(nvm_dir):
                result["nvm_newer"] = True
                version = _node_version(str(node), run)
                if _node_fits(version):
                    result.update(path=str(node), source="nvm", version=version)
                    return result
    return result


def node_env(node_path: str, base_env: Mapping[str, str] = os.environ) -> Dict[str, str]:
    """PATH com a pasta do node escolhido na frente, porque os lançadores do npm e do hyperframes usam /usr/bin/env node."""
    current = base_env.get("PATH") or base_env.get("Path") or ""
    folder = str(Path(node_path).parent)
    return {"PATH": folder + os.pathsep + current if current else folder}


def npm_beside(node_path: Optional[str], platform: str = sys.platform) -> Optional[str]:
    """O npm da mesma pasta do node escolhido."""
    if not node_path:
        return None
    names = ("npm.cmd", "npm.exe", "npm") if _is_windows(platform) else ("npm",)
    for name in names:
        candidate = Path(node_path).parent / name
        if candidate.is_file():
            return str(candidate)
    return None


def _read_os_release(root: Path = Path("/")) -> str:
    for relative in OS_RELEASE_FILES:
        try:
            return (root / relative).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
    return ""


def _os_release_values(text: str) -> Dict[str, str]:
    values: Dict[str, str] = {}
    for line in text.splitlines():
        key, separator, value = line.partition("=")
        if separator:
            values[key.strip()] = value.strip().strip("\"'")
    return values


def system_hint(platform: str, os_release: str = "") -> str:
    """Comando de instalação de Python com venv, Node e ffmpeg para o sistema; no Linux, pela família em os-release."""
    if platform == "darwin":
        return SYSTEM_HINTS["darwin"]
    if _is_windows(platform):
        return SYSTEM_HINTS["windows"]
    values = _os_release_values(os_release)
    ids = set(values.get("ID", "").lower().split()) | set(values.get("ID_LIKE", "").lower().split())
    for family, members in LINUX_FAMILIES:
        if ids & set(members):
            return SYSTEM_HINTS[family]
    return GENERIC_HINT


def env_versions(tools: Path, run: Runner, platform: str = sys.platform) -> Optional[Dict[str, Any]]:
    """Versão do Python e dos pacotes de PINNED no ambiente da pasta de ferramentas; None sem ambiente que responda."""
    python = venv_python(tools, platform)
    if not python.is_file():
        return None
    code, out, _ = run([str(python), "-I", "-c", ENV_PROBE, *PINNED], PROBE_TIMEOUT_S)
    if code != 0 or not out.strip():
        return None
    try:
        data = json.loads(out.strip().splitlines()[-1])
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("packages"), dict):
        return None
    return data


def installed_hyperframes(tools: Path, platform: str = sys.platform) -> Optional[str]:
    """Versão do HyperFrames instalado em <ferramentas>/node, ou None sem o pacote ou sem o executável."""
    if not hyperframes_bin(tools, platform).exists():
        return None
    try:
        data = json.loads((Path(tools) / NODE_DIRNAME / "node_modules" / "hyperframes" / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    version = data.get("version") if isinstance(data, dict) else None
    return version if isinstance(version, str) else None


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def model_is_valid(tools: Path, model: Dict[str, Any]) -> bool:
    path = model_path(tools, model["name"])
    try:
        return path.is_file() and path.stat().st_size == model["size_bytes"] and file_sha256(path) == model["sha256"]
    except OSError:
        return False


def bundled_chrome(tools: Path) -> Optional[Tuple[str, str]]:
    """(caminho, versão) do Chrome sem janela que o HyperFrames baixou no cache da pasta de ferramentas."""
    base = Path(tools) / HF_CACHE_DIRNAME / "chrome" / "chrome-headless-shell"
    for version in CHROME_HEADLESS_VERSIONS:
        for candidate in sorted(base.glob(f"*-{version}/chrome-headless-shell-*/chrome-headless-shell*")):
            if candidate.name in CHROME_HEADLESS_NAMES and candidate.is_file():
                return str(candidate), version
    return None


def _chrome_mode(config: Dict[str, Any]) -> str:
    video = config.get("video") if isinstance(config, dict) else None
    mode = video.get("chrome", "auto") if isinstance(video, dict) else "auto"
    return mode if mode in CHROME_MODES else "auto"


def choose_chrome(mode: str, tools: Path, platform: str, which: Callable[..., Optional[str]]) -> Tuple[Optional[str], Optional[str]]:
    """(tipo, caminho) do Chrome: auto prefere o baixado e depois o do sistema; bundled e system aceitam só o próprio."""
    if mode in ("auto", "bundled"):
        found = bundled_chrome(tools)
        if found:
            return "bundled", found[0]
        if mode == "bundled":
            return None, None
    system = find_chrome(platform, which=which)
    return ("system", system) if system else (None, None)


def _existing_parent(path: Path) -> Path:
    current = Path(path)
    while not current.exists() and current != current.parent:
        current = current.parent
    return current


def free_space(tools: Path, disk_usage: Callable[[Any], Any] = shutil.disk_usage) -> Tuple[Optional[int], Path]:
    """(bytes livres, pasta medida): a pasta de ferramentas ou o ancestral mais próximo que existe."""
    target = _existing_parent(tools)
    try:
        return int(disk_usage(target).free), target
    except OSError:
        return None, target


def system_program(name: str, which: Callable[..., Optional[str]] = shutil.which, environ: Mapping[str, str] = os.environ) -> Optional[str]:
    """Caminho absoluto de um programa do sistema: o executável de SYSTEM_BIN_DIRS, senão o do PATH pela regra de find_program."""
    for folder in SYSTEM_BIN_DIRS:
        candidate = os.path.join(folder, name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return find_program(name, which, environ)


def namespaced(command: List[str], namespace: Mapping[str, str]) -> List[str]:
    """O comando dentro de unshare -rn, sem rede e com a interface lo ligada; unshare, sh e ip vão por caminho absoluto.

    O ip entra como primeiro argumento do sh, para nenhum caminho ser montado dentro do texto do shell.
    """
    return [namespace["unshare"], "-rn", namespace["sh"], "-c", NETNS_SCRIPT, "sh", namespace["ip"], *command]


def _item(name: str, kind: str, origin: str, size_bytes: int, approximate: bool, detail: str) -> Dict[str, Any]:
    return {"name": name, "kind": kind, "origin": origin, "size_bytes": size_bytes, "approximate": approximate, "detail": detail}


def _python_item(reason: str) -> Dict[str, Any]:
    packages = ", ".join(f"{name} {version}" for name, version in PINNED.items())
    detail = f"{reason}; instala os pacotes exatos de video/requirements.txt ({packages} e dependências)"
    return _item("python-env", "python", PYPI_ORIGIN, PYTHON_ENV_BYTES, True, detail)


def _node_item(reason: str) -> Dict[str, Any]:
    detail = f"{reason}; instala hyperframes {HYPERFRAMES_VERSION} e as dependências de video/package-lock.json, sem scripts de instalação"
    return _item("node-packages", "node", NPM_ORIGIN, NODE_PACKAGES_BYTES, True, detail)


def _model_item(model: Dict[str, Any], reason: str) -> Dict[str, Any]:
    detail = f"{reason}; baixa o arquivo e confere tamanho e sha256"
    return _item(model["name"], "model", MODEL_BASE_URL + model["name"], model["size_bytes"], False, detail)


def _chrome_item() -> Dict[str, Any]:
    detail = f"Chrome sem janela {CHROME_HEADLESS_VERSIONS[0]} no cache do HyperFrames, baixado por hyperframes browser ensure"
    return _item("chrome-headless-shell", "chrome", CHROME_ORIGIN, CHROME_BYTES, True, detail)


def check_environment(
    platform: str = sys.platform,
    run: Runner = run_command,
    which: Callable[..., Optional[str]] = shutil.which,
    tools: Optional[Path] = None,
    config: Dict[str, Any] = DEFAULT_CONFIG,
    *,
    os_release: Optional[str] = None,
    disk_usage: Callable[[Any], Any] = shutil.disk_usage,
    python: str = sys.executable,
    machine: Optional[str] = None,
    environ: Mapping[str, str] = os.environ,
) -> Dict[str, Any]:
    """Relatório do ambiente do vídeo; só lê e nunca instala.

    missing_system traz o que é do usuário, com o comando de instalação do sistema em hint; missing_tools traz o
    que a instalação da pasta de ferramentas resolve, com origem e tamanho. Os comandos rodam em neutral_dir(tools).
    """
    tools = tools_dir() if tools is None else Path(tools)
    run = _in_folder(run, neutral_dir(tools))
    if os_release is None:
        os_release = _read_os_release() if platform == "linux" else ""
    hint = system_hint(platform, os_release)
    missing_system: List[Dict[str, str]] = []
    missing_tools: List[Dict[str, Any]] = []
    warnings: List[str] = []

    def need(name: str, detail: str, item_hint: str = hint) -> None:
        missing_system.append({"name": name, "hint": item_hint, "detail": detail})

    programs: Dict[str, Optional[str]] = {"python": python}
    for name in ("uv", "ffmpeg", "ffprobe"):
        programs[name] = find_program(name, which, environ)
    node = find_node(platform, run, which, environ)
    programs["node"] = node["path"]
    programs["npm"] = npm_beside(node["path"], platform)
    versions: Dict[str, Optional[str]] = {"node": node["version"]}
    if programs["uv"] is None and run([python, "-I", "-c", VENV_PROBE], PROBE_TIMEOUT_S)[0] != 0:
        need("python", "o Python não tem o módulo venv, e o uv não foi encontrado.")
    if node["path"] is None:
        found = f"o Node {node['path_version']} do PATH é antigo" if node["path_version"] else "o Node não foi encontrado"
        if node["nvm_dir"]:
            found += f", e o nvm em {node['nvm_dir']} não tem um Node {NODE_MIN} ou mais novo que responda"
        node_hint = (NVM_USE_HINT if node["nvm_newer"] else NVM_INSTALL_HINT) if node["nvm_dir"] else hint
        need("node", f"{found}; o HyperFrames {HYPERFRAMES_VERSION} exige o Node {NODE_MIN} ou mais novo.", node_hint)
    elif programs["npm"] is None:
        need("npm", f"o npm não está na pasta do Node escolhido ({Path(node['path']).parent}).")
    for name in ("ffmpeg", "ffprobe"):
        if programs[name] is None:
            need(name, f"o {name} não foi encontrado; o pacote ffmpeg do sistema traz o ffmpeg e o ffprobe.")

    network_block = "none"
    if platform == "linux":
        for name in NAMESPACE_PROGRAMS:
            programs[name] = system_program(name, which, environ)
        namespace = {name: programs[name] or "" for name in NAMESPACE_PROGRAMS}
        if all(namespace.values()) and run(namespaced([namespace["sh"], *NETNS_PROBE], namespace), PROBE_TIMEOUT_S)[0] == 0:
            network_block = "unshare"
        else:
            warnings.append("Aviso: o unshare -rn não funciona neste sistema; não há bloqueio de rede pelo sistema na renderização, e a conferência da composição continua valendo.")
    else:
        warnings.append("Aviso: no macOS e no Windows não há bloqueio de rede pelo sistema nesta versão; a conferência da composição continua valendo.")

    installed = env_versions(tools, run, platform)
    if installed is None:
        missing_tools.append(_python_item("ambiente Python ausente"))
    else:
        wrong = [
            f"{name} {installed['packages'].get(name) or 'ausente'} em vez de {version}"
            for name, version in PINNED.items()
            if installed["packages"].get(name) != version
        ]
        if wrong:
            missing_tools.append(_python_item("; ".join(wrong)))
    hyperframes = installed_hyperframes(tools, platform)
    if hyperframes != HYPERFRAMES_VERSION:
        missing_tools.append(_node_item("pacotes Node ausentes" if hyperframes is None else f"hyperframes {hyperframes} em vez de {HYPERFRAMES_VERSION}"))
    for model in MODEL_FILES:
        if not model_is_valid(tools, model):
            present = model_path(tools, model["name"]).exists()
            missing_tools.append(_model_item(model, "arquivo com tamanho ou sha256 diferente do esperado" if present else "arquivo ausente"))

    mode = _chrome_mode(config)
    chrome, chrome_path = choose_chrome(mode, tools, platform, which)
    arch = (machine or platform_module.machine()).lower()
    can_download_chrome = not (platform == "linux" and arch in ("aarch64", "arm64"))
    if chrome is None:
        if mode == "system":
            need("chrome", "aula.video.chrome pede o Chrome do sistema, e ele não foi encontrado.", "instale o Google Chrome ou o Chromium, ou use aula.video.chrome auto")
        elif not can_download_chrome:
            need("chrome", "no Linux ARM64 o HyperFrames não baixa o Chrome.", "instale o Chromium pelo gerenciador de pacotes do sistema")
        else:
            missing_tools.append(_chrome_item())

    free, measured = free_space(tools, disk_usage)
    if free is not None and free < FREE_MIN_BYTES:
        need("disk", f"há {free / 10**9:.1f} GB livres em {measured}; a pasta de ferramentas precisa de 1 GB livre.", f"libere ao menos 1 GB em {measured}")

    return {
        "ready": not missing_system and not missing_tools,
        "tools": str(tools),
        "missing_system": missing_system,
        "missing_tools": missing_tools,
        "chrome": chrome,
        "chrome_path": chrome_path,
        "network_block": network_block,
        "warnings": warnings,
        "programs": programs,
        "node": {"path": node["path"], "source": node["source"], "version": node["version"]},
        "versions": versions,
        "free_bytes": free,
        "can_download_chrome": can_download_chrome,
    }


def install_plan(report: Dict[str, Any], with_chrome: bool) -> List[Dict[str, Any]]:
    """O que a instalação baixaria, com nome, origem e tamanho; o Chrome sem janela entra só com with_chrome.

    Cada item traz em blocked_by o que falta no sistema para instalá-lo. Nada é baixado aqui.
    """
    plan = [dict(item) for item in report["missing_tools"] if item["kind"] != "chrome"]
    if with_chrome and report.get("chrome") != "bundled" and report.get("can_download_chrome", True):
        plan.append(_chrome_item())
    missing = {item["name"] for item in report["missing_system"]}
    programs = report.get("programs", {})
    for item in plan:
        needs: List[str] = []
        if item["kind"] == "python":
            item["installer"] = "uv" if programs.get("uv") else "venv"
            item["program"] = programs.get("uv") or programs.get("python")
            item["python"] = programs.get("python")
            needs = ["python"]
        elif item["kind"] == "node":
            item["program"] = programs.get("npm")
            item["node"] = programs.get("node")
            needs = ["node", "npm"]
        elif item["kind"] == "chrome":
            item["node"] = programs.get("node")
            needs = ["node"]
        item["blocked_by"] = [name for name in [*needs, "disk"] if name in missing]
    plan.sort(key=lambda item: KIND_ORDER.get(item["kind"], len(KIND_ORDER)))
    return plan


def _run_step(name: str, command: List[str], run: Runner, **options: Any) -> Optional[str]:
    code, _, err = run(command, INSTALL_TIMEOUT_S, **options)
    if code == 0:
        return None
    tail = " ".join(err.strip().splitlines()[-3:])
    message = f"Erro ao instalar {name}: {Path(command[0]).name} {command[1]} saiu com {code}."
    return f"{message} {tail}" if tail else message


def _install_python_env(item: Dict[str, Any], tools: Path, run: Runner, platform: str) -> List[str]:
    env_dir = tools / ENV_DIRNAME
    python_bin = venv_python(tools, platform)
    requirements = str(REQUIREMENTS_FILE)
    fresh = not python_bin.is_file()
    if fresh and env_dir.exists():
        try:
            shutil.rmtree(env_dir)
        except OSError as error:
            return [f"Erro ao limpar o ambiente Python incompleto em {env_dir}: {error}"]
    commands: List[List[str]] = []
    if item.get("installer") == "uv":
        if fresh:
            commands.append([item["program"], "venv", "--no-config", "--python", item["python"], str(env_dir)])
        commands.append([item["program"], "pip", "install", "--no-config", "--python", str(python_bin), "-r", requirements])
    else:
        if fresh:
            commands.append([item["python"], "-I", "-m", "venv", str(env_dir)])
        commands.append([str(python_bin), "-I", "-m", "pip", "install", "--no-input", "--disable-pip-version-check", "-r", requirements])
    for command in commands:
        problem = _run_step(item["name"], command, run, cwd=tools)
        if problem:
            return [problem]
    return []


def _install_node_packages(item: Dict[str, Any], tools: Path, run: Runner) -> List[str]:
    node_dir = tools / NODE_DIRNAME
    try:
        node_dir.mkdir(parents=True, exist_ok=True)
        for name in NODE_PACKAGE_FILES:
            shutil.copyfile(VIDEO_DIR / name, node_dir / name)
    except OSError as error:
        return [f"Erro ao preparar {node_dir}: {error}"]
    command = [item["program"], "ci", "--ignore-scripts", "--no-audit", "--no-fund"]
    problem = _run_step(item["name"], command, run, cwd=node_dir, env=node_env(item["node"]) if item.get("node") else None)
    return [problem] if problem else []


def _install_chrome(item: Dict[str, Any], tools: Path, run: Runner, platform: str) -> List[str]:
    env = {**(node_env(item["node"]) if item.get("node") else {}), **hf_env(tools)}
    problem = _run_step(item["name"], [str(hyperframes_bin(tools, platform)), "browser", "ensure"], run, cwd=tools, env=env)
    return [problem] if problem else []


def download_model(name: str, tools: Path, base_url: str = MODEL_BASE_URL) -> List[str]:
    """Baixa um arquivo de MODEL_FILES com urllib; o arquivo com tamanho ou sha256 diferente é apagado, com erro."""
    expected = next((model for model in MODEL_FILES if model["name"] == name), None)
    if expected is None:
        return [f"Erro: {name} não é um arquivo de modelo conhecido."]
    target = model_path(tools, name)
    partial = target.with_name(name + ".part")
    digest = hashlib.sha256()
    size = 0
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(base_url + urllib.parse.quote(name), timeout=DOWNLOAD_TIMEOUT_S) as response, partial.open("wb") as handle:
            while size <= expected["size_bytes"]:
                chunk = response.read(CHUNK_BYTES)
                if not chunk:
                    break
                size += len(chunk)
                digest.update(chunk)
                handle.write(chunk)
    except (OSError, ValueError, http.client.HTTPException) as error:
        with contextlib.suppress(OSError):
            partial.unlink()
        return [f"Erro ao baixar {name}: {error}"]
    if size != expected["size_bytes"] or digest.hexdigest() != expected["sha256"]:
        with contextlib.suppress(OSError):
            partial.unlink()
        return [f"Erro: {name} veio com tamanho ou sha256 diferente do esperado e foi apagado."]
    try:
        os.replace(partial, target)
    except OSError as error:
        return [f"Erro ao gravar {target}: {error}"]
    return []


def install(plan: List[Dict[str, Any]], tools: Path, run: Runner, base_url: str = MODEL_BASE_URL, platform: str = sys.platform) -> List[str]:
    """Instala os itens do plano na pasta de ferramentas e devolve os erros; nunca usa sudo nem o gerenciador do sistema.

    Roda só depois da permissão do usuário naquela execução. O Chrome vem depois dos pacotes Node, que o baixam.
    Cada passo roda na pasta de ferramentas (o npm, em <ferramentas>/node), com o Python em -I e o uv em
    --no-config, para que a pasta do projeto não traga código nem troque a origem dos pacotes.
    """
    tools = Path(tools)
    errors: List[str] = []
    try:
        _make_tools_dir(tools)
    except OSError as error:
        return [f"Erro ao criar a pasta de ferramentas {tools}: {error}"]
    node_ready = True
    for item in sorted(plan, key=lambda entry: KIND_ORDER.get(entry.get("kind"), len(KIND_ORDER))):
        name, kind = item.get("name"), item.get("kind")
        blocked = item.get("blocked_by") or []
        if blocked:
            errors.append(f"Erro: {name} não foi instalado porque falta no sistema: {', '.join(blocked)}.")
            node_ready = node_ready and kind != "node"
            continue
        print(f"Instalando {name}...", file=sys.stderr)
        if kind == "python":
            problems = _install_python_env(item, tools, run, platform)
        elif kind == "node":
            problems = _install_node_packages(item, tools, run)
            node_ready = not problems
        elif kind == "model":
            problems = download_model(str(name), tools, base_url)
        elif kind == "chrome":
            problems = _install_chrome(item, tools, run, platform) if node_ready else [f"Erro: {name} não foi instalado porque os pacotes Node não foram instalados."]
        else:
            problems = [f"Erro: {name} não é um item de instalação conhecido."]
        errors.extend(problems)
    return errors


def capture_workers(cores: int, available_gb: float) -> int:
    """Processos de captura do HyperFrames: metade dos núcleos, 0,5 GB de memória por processo, de 1 a 6."""
    return max(1, min(cores // 2, int(available_gb / 0.5), 6))


def _mac_program(name: str, which: Callable[..., Optional[str]]) -> str:
    return find_program(name, which) or f"/usr/sbin/{name}"


def _powershell_lines(command: str, run: Runner, which: Callable[..., Optional[str]]) -> List[str]:
    program = find_program("powershell", which) or find_program("pwsh", which)
    if not program:
        return []
    code, out, _ = run([program, "-NoProfile", "-NonInteractive", "-Command", command], PROBE_TIMEOUT_S)
    return [line.strip() for line in out.splitlines() if line.strip()] if code == 0 else []


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def memory_bytes(platform: str, run: Runner, which: Callable[..., Optional[str]], root: Path = Path("/")) -> Tuple[Optional[int], Optional[int]]:
    """(total, disponível) em bytes: /proc/meminfo no Linux, sysctl no macOS e PowerShell no Windows.

    Fora do Linux, o disponível é o total.
    """
    total: Optional[int] = None
    if platform == "linux":
        values: Dict[str, int] = {}
        for line in _read_text(root / "proc" / "meminfo").splitlines():
            key, _, rest = line.partition(":")
            parts = rest.split()
            if parts and parts[0].isdigit():
                values[key.strip()] = int(parts[0]) * 1024
        total = values.get("MemTotal")
        return total, values.get("MemAvailable", total)
    if platform == "darwin":
        code, out, _ = run([_mac_program("sysctl", which), "-n", "hw.memsize"], PROBE_TIMEOUT_S)
        total = int(out.strip()) if code == 0 and out.strip().isdigit() else None
    elif _is_windows(platform):
        lines = _powershell_lines("(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory", run, which)
        total = int(lines[0]) if lines and lines[0].isdigit() else None
    return total, total


def cpu_name(platform: str, run: Runner, which: Callable[..., Optional[str]], root: Path = Path("/")) -> str:
    if platform == "linux":
        for line in _read_text(root / "proc" / "cpuinfo").splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "model name" and value.strip():
                return value.strip()
    elif platform == "darwin":
        code, out, _ = run([_mac_program("sysctl", which), "-n", "machdep.cpu.brand_string"], PROBE_TIMEOUT_S)
        if code == 0 and out.strip():
            return out.strip()
    elif _is_windows(platform):
        lines = _powershell_lines("(Get-CimInstance Win32_Processor).Name", run, which)
        if lines:
            return lines[0]
    return platform_module.processor() or platform_module.machine()


def gpu_names(platform: str, run: Runner, which: Callable[..., Optional[str]], root: Path = Path("/")) -> List[str]:
    """GPUs: o fabricante de /sys/class/drm/card*/device/vendor no Linux e o nome dado pelo sistema no macOS e no Windows."""
    if platform == "linux":
        names = []
        for vendor_file in sorted((root / "sys" / "class" / "drm").glob("card*/device/vendor")):
            if re.fullmatch(r"card\d+", vendor_file.parent.parent.name):
                vendor = _read_text(vendor_file).strip().lower()
                if vendor:
                    names.append(GPU_VENDORS.get(vendor, vendor))
        return names
    if platform == "darwin":
        code, out, _ = run([_mac_program("system_profiler", which), "SPDisplaysDataType"], PROBE_TIMEOUT_S)
        if code != 0:
            return []
        return [line.split(":", 1)[1].strip() for line in out.splitlines() if line.strip().startswith("Chipset Model:")]
    if _is_windows(platform):
        return _powershell_lines("Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }", run, which)
    return []


def system_version(platform: str, root: Path = Path("/")) -> str:
    if platform == "linux":
        pretty = _os_release_values(_read_os_release(root)).get("PRETTY_NAME", "")
        return f"{pretty} (kernel {platform_module.release()})" if pretty else platform_module.release()
    if platform == "darwin":
        return platform_module.mac_ver()[0] or platform_module.release()
    if _is_windows(platform):
        return platform_module.version()
    return platform_module.release()


def encoder_support(ffmpeg: Optional[str], run: Runner) -> Dict[str, bool]:
    """Cada codificador de ENCODERS testado com 1 s de codificação real, porque o ffmpeg lista codificador sem a placa."""
    if not ffmpeg:
        return {encoder: False for encoder in ENCODERS}
    return {
        encoder: run([ffmpeg, "-f", "lavfi", "-i", ENCODER_TEST_INPUT, "-c:v", encoder, "-f", "null", "-"], ENCODER_TIMEOUT_S)[0] == 0
        for encoder in ENCODERS
    }


def onnxruntime_providers(tools: Path, run: Runner, platform: str = sys.platform) -> List[str]:
    python = venv_python(tools, platform)
    if not python.is_file():
        return []
    code, out, _ = run([str(python), "-I", "-c", PROVIDERS_PROBE], PROBE_TIMEOUT_S)
    return [line.strip() for line in out.splitlines() if line.strip()] if code == 0 else []


def tool_versions(
    platform: str,
    run: Runner,
    which: Callable[..., Optional[str]],
    tools: Path,
    environ: Mapping[str, str] = os.environ,
) -> Dict[str, Optional[str]]:
    """Versões que tornam o perfil velho quando mudam: Node, ffmpeg, HyperFrames, Chrome baixado e o ambiente Python."""
    versions: Dict[str, Optional[str]] = {"node": find_node(platform, run, which, environ)["version"], "ffmpeg": None}
    ffmpeg = find_program("ffmpeg", which, environ)
    if ffmpeg:
        code, out, _ = run([ffmpeg, "-version"], PROBE_TIMEOUT_S)
        match = re.search(r"ffmpeg version (\S+)", out)
        versions["ffmpeg"] = match.group(1) if code == 0 and match else None
    versions["hyperframes"] = installed_hyperframes(tools, platform)
    bundled = bundled_chrome(tools)
    versions["chrome-headless-shell"] = bundled[1] if bundled else None
    env = env_versions(tools, run, platform) or {}
    versions["python"] = env.get("python")
    packages = env.get("packages") or {}
    for name in PINNED:
        versions[name] = packages.get(name)
    return versions


def profile_fingerprint(
    platform: str = sys.platform,
    run: Runner = run_command,
    which: Callable[..., Optional[str]] = shutil.which,
    *,
    tools: Optional[Path] = None,
    config: Dict[str, Any] = DEFAULT_CONFIG,
    root: Path = Path("/"),
    cpu_count: Callable[[], Optional[int]] = os.cpu_count,
    machine: Optional[str] = None,
    environ: Mapping[str, str] = os.environ,
) -> Dict[str, Any]:
    """Os campos de FINGERPRINT_KEYS, medidos sem os testes demorados do perfil; os comandos rodam em neutral_dir."""
    tools = tools_dir() if tools is None else Path(tools)
    run = _in_folder(run, neutral_dir(tools))
    total, _ = memory_bytes(platform, run, which, root)
    kind, path = choose_chrome(_chrome_mode(config), tools, platform, which)
    return {
        "system": platform,
        "arch": machine or platform_module.machine(),
        "cores": cpu_count() or 1,
        "memory_gb": round(total / GIB) if total else None,
        "versions": tool_versions(platform, run, which, tools, environ),
        "chrome": {"kind": kind, "path": path},
    }


def hardware_profile(
    platform: str = sys.platform,
    run: Runner = run_command,
    which: Callable[..., Optional[str]] = shutil.which,
    *,
    tools: Optional[Path] = None,
    config: Dict[str, Any] = DEFAULT_CONFIG,
    root: Path = Path("/"),
    cpu_count: Callable[[], Optional[int]] = os.cpu_count,
    disk_usage: Callable[[Any], Any] = shutil.disk_usage,
    machine: Optional[str] = None,
    environ: Mapping[str, str] = os.environ,
) -> Dict[str, Any]:
    """Perfil da máquina: hardware, codificadores testados, provedores do onnxruntime, Node, Chrome, ffmpeg e versões.

    voice_rates começa vazio e render_factor em 0,35, até as primeiras medidas da voz e da renderização. Os comandos
    rodam em neutral_dir(tools).
    """
    tools = tools_dir() if tools is None else Path(tools)
    run = _in_folder(run, neutral_dir(tools))
    fingerprint = profile_fingerprint(
        platform, run, which, tools=tools, config=config, root=root, cpu_count=cpu_count, machine=machine, environ=environ,
    )
    total, available = memory_bytes(platform, run, which, root)
    available_gb = (available or 0) / GIB
    node = find_node(platform, run, which, environ)
    ffmpeg = find_program("ffmpeg", which, environ)
    ffprobe = find_program("ffprobe", which, environ)
    free, _ = free_space(tools, disk_usage)
    return {
        "schema_version": PROFILE_SCHEMA,
        "created_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        **fingerprint,
        "system_version": system_version(platform, root),
        "cpu": cpu_name(platform, run, which, root),
        "memory_bytes": total,
        "available_memory_gb": round(available_gb, 1),
        "gpus": gpu_names(platform, run, which, root),
        "free_bytes": free,
        "encoders": encoder_support(ffmpeg, run),
        "onnxruntime_providers": onnxruntime_providers(tools, run, platform),
        "node": {"path": node["path"], "source": node["source"]},
        "ffmpeg": {"origin": "system" if ffmpeg else None, "path": ffmpeg},
        "ffprobe": {"origin": "system" if ffprobe else None, "path": ffprobe},
        "voice_rates": {},
        "render_factor": RENDER_FACTOR_DEFAULT,
        "capture_workers": capture_workers(fingerprint["cores"], available_gb),
    }


def load_profile(tools: Path) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads((Path(tools) / PROFILE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def save_profile(tools: Path, profile: Dict[str, Any]) -> None:
    """Grava perfil.json na pasta de ferramentas, por arquivo temporário e troca."""
    tools = Path(tools)
    _make_tools_dir(tools)
    target = tools / PROFILE_FILE
    partial = target.with_name(PROFILE_FILE + ".part")
    partial.write_text(json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(partial, target)


def profile_is_stale(profile: Optional[Dict[str, Any]], current: Dict[str, Any]) -> bool:
    """Verdadeiro sem perfil, com outro schema_version ou quando um campo de FINGERPRINT_KEYS não bate."""
    if not isinstance(profile, dict) or profile.get("schema_version") != PROFILE_SCHEMA:
        return True
    return any(profile.get(key) != current.get(key) for key in FINGERPRINT_KEYS)


def ensure_profile(
    tools: Path,
    run: Runner = run_command,
    which: Callable[..., Optional[str]] = shutil.which,
    refresh: bool = False,
    platform: str = sys.platform,
    config: Dict[str, Any] = DEFAULT_CONFIG,
) -> Tuple[Dict[str, Any], bool]:
    """(perfil, refeito): reaproveita perfil.json quando ainda vale; senão mede de novo e grava."""
    saved = None if refresh else load_profile(tools)
    if saved is not None and not profile_is_stale(saved, profile_fingerprint(platform, run, which, tools=tools, config=config)):
        return saved, False
    profile = hardware_profile(platform, run, which, tools=tools, config=config)
    save_profile(tools, profile)
    return profile, True


SPEECH_WPM = {"technical": 180, "mixed": 170, "other": 170, "non_technical": 158, "expert": 180}
KOKORO_LANG = {"pt-BR": "pt-br", "en": "en-us", "es": "es"}
SPEED_MIN = 0.9
SPEED_MAX = 1.0
MAX_VIDEO_S = 360
TTS_WORKER = Path(__file__).resolve().parent / "explain_tts.py"
PRONUNCIATIONS_FILE = VIDEO_DIR / "pronunciations.json"
CALIBRATION_FILE = VIDEO_DIR / "calibration.json"
AUDIO_CACHE_PARTS = ("cache", "audio")
VOICE_REPORT_FILE = "voices.json"
TIMELINE_FILE = "timeline.json"
SRT_FILE = "captions.srt"
VTT_FILE = "captions.vtt"
TTS_TIMEOUT_S = 1800
FFMPEG_TIMEOUT_S = 120
VOICE_SAMPLE_RATE = 24000
LOUDNORM = "loudnorm=I=-16:TP=-1.5:LRA=11"
LOUDNORM_MEASURES = (
    ("measured_I", "input_i"), ("measured_TP", "input_tp"), ("measured_LRA", "input_lra"),
    ("measured_thresh", "input_thresh"), ("offset", "target_offset"),
)


class VoiceError(Exception):
    """Falha da voz, com a mensagem para o usuário e o código de saída da linha de comando."""

    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def speech_speed(audience: str, voice_wpm: float) -> float:
    """Velocidade do Kokoro: a fala-alvo do público dividida pelo ritmo da voz na velocidade 1,0, entre 0,9 e 1,0."""
    return round(min(SPEED_MAX, max(SPEED_MIN, SPEECH_WPM[audience] / voice_wpm)), 3)


def _pronunciation_key(word: str) -> str:
    return " ".join(word.split()).lower()


def pronunciation_map(lang: str, script: Dict[str, Any], config: Dict[str, Any], plugin_lists: Dict[str, Dict[str, str]]) -> Dict[str, str]:
    """Palavra, em minúsculas, e grafia de pronúncia; o roteiro vence a configuração, que vence a lista do plugin."""
    items = script.get("pronunciations")
    configured = (config.get("tts") or {}).get("pronunciations") or {}
    layers = [
        plugin_lists.get(lang) or {},
        configured.get(lang) or {},
        {item.get("word"): item.get("respelling") for item in items if isinstance(item, dict)} if isinstance(items, list) else {},
    ]
    mapping: Dict[str, str] = {}
    for layer in layers:
        for word, spelling in layer.items():
            if isinstance(word, str) and word.strip() and isinstance(spelling, str) and spelling.strip():
                mapping[_pronunciation_key(word)] = spelling.strip()
    return mapping


def apply_pronunciations(text: str, mapping: Dict[str, str]) -> str:
    """Troca cada palavra inteira do mapa pela grafia, sem diferença de maiúsculas, com as chaves mais longas primeiro."""
    if not mapping:
        return text
    keys = sorted((_pronunciation_key(word) for word in mapping), key=len, reverse=True)
    lookup = {_pronunciation_key(word): spelling for word, spelling in mapping.items()}
    alternatives = "|".join(r"\s+".join(re.escape(part) for part in key.split()) for key in keys)
    pattern = re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.IGNORECASE)
    return pattern.sub(lambda match: lookup[_pronunciation_key(match.group(0))], text)


def audio_cache_key(model_sha256: str, voice: str, speed: float, phonemes: str) -> str:
    return hashlib.sha256(f"{model_sha256}|{voice}|{speed:.3f}|{phonemes}".encode("utf-8")).hexdigest()


def wav_duration(path: Path) -> float:
    """Duração em segundos de um WAV PCM, lida do cabeçalho."""
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / handle.getframerate()


def loudnorm_measure_command(ffmpeg: str, source: Path) -> List[str]:
    return [ffmpeg, "-hide_banner", "-nostats", "-i", str(source), "-af", f"{LOUDNORM}:print_format=json", "-f", "null", "-"]


def loudnorm_apply_command(ffmpeg: str, source: Path, target: Path, measured: Dict[str, str]) -> List[str]:
    """Segunda passada do loudnorm, linear, com os valores medidos; sai em WAV mono de 24 kHz e 16 bits."""
    options = ":".join(f"{name}={value}" for name, value in measured.items())
    return [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source), "-af", f"{LOUDNORM}:linear=true:{options}",
        "-ar", str(VOICE_SAMPLE_RATE), "-ac", "1", "-c:a", "pcm_s16le", str(target),
    ]


def loudnorm_values(stderr: str) -> Optional[Dict[str, str]]:
    """Os valores medidos do JSON que o loudnorm imprime no fim do stderr, com 2 casas; None sem eles ou fora de número finito."""
    try:
        data, _ = json.JSONDecoder().raw_decode(stderr, stderr.rindex("{"))
    except ValueError:
        return None
    values: Dict[str, str] = {}
    for option, field in LOUDNORM_MEASURES:
        try:
            number = float(data[field])
        except (KeyError, TypeError, ValueError):
            return None
        if not math.isfinite(number):
            return None
        values[option] = f"{number:.2f}"
    return values


def _tail(stderr: str) -> str:
    return " ".join(stderr.strip().splitlines()[-3:])


def _step_failure(step: str, code: int, stderr: str) -> VoiceError:
    message = f"Erro na voz: {step} saiu com {code}."
    tail = _tail(stderr)
    return VoiceError(f"{message} {tail}" if tail else message)


def _voice_beats(script: Any) -> List[Tuple[str, str, str]]:
    """(cena, frase, texto) de cada frase, na ordem; recusa, antes de qualquer síntese, o roteiro sem a forma que a voz usa."""
    if not isinstance(script, dict):
        raise VoiceError("Erro: o roteiro não é um objeto JSON.")
    problems: List[str] = []
    if script.get("lang") not in KOKORO_LANG:
        problems.append(f"lang deve ser {_lang_list()}")
    if script.get("audience") not in SPEECH_WPM:
        problems.append("audience deve ser " + ", ".join(SPEECH_WPM))
    minutes = script.get("target_minutes")
    if type(minutes) is not int or not MIN_MINUTES <= minutes <= MAX_MINUTES:
        problems.append(f"target_minutes deve ser um inteiro de {MIN_MINUTES} a {MAX_MINUTES}")
    scenes = script.get("scenes")
    beats: List[Tuple[str, str, str]] = []
    if not isinstance(scenes, list) or not scenes:
        problems.append("scenes deve ser uma lista com cenas")
        scenes = []
    seen = set()
    for scene_index, scene in enumerate(scenes):
        path = f"scenes[{scene_index}]"
        if not isinstance(scene, dict) or not isinstance(scene.get("id"), str) or not SCRIPT_ID_RE.fullmatch(scene["id"]):
            problems.append(f"{path}.id deve ser um id de cena")
            continue
        if not isinstance(scene.get("beats"), list) or not scene["beats"]:
            problems.append(f"{path}.beats deve ser uma lista com frases")
            continue
        for beat_index, beat in enumerate(scene["beats"]):
            beat_path = f"{path}.beats[{beat_index}]"
            if not isinstance(beat, dict) or not isinstance(beat.get("id"), str) or not SCRIPT_ID_RE.fullmatch(beat["id"]):
                problems.append(f"{beat_path}.id deve ser um id de frase")
            elif not isinstance(beat.get("text"), str) or not beat["text"].strip():
                problems.append(f"{beat_path}.text deve ser texto")
            elif f"{scene['id']}/{beat['id']}" in seen:
                problems.append(f"{beat_path}.id repete {scene['id']}/{beat['id']}")
            else:
                seen.add(f"{scene['id']}/{beat['id']}")
                beats.append((scene["id"], beat["id"], beat["text"]))
    if not problems:
        try:
            build_timeline(script, {f"{scene}/{beat}": 1.0 for scene, beat, _ in beats})
        except (KeyError, TypeError, AttributeError, IndexError, ValueError) as error:
            problems.append(f"falta campo para a linha do tempo ({error!r})")
    if problems:
        raise VoiceError("Erro: o roteiro não tem a forma que a voz usa: " + "; ".join(problems) + ".")
    return beats


def _voice_tools(tools: Path, platform: str) -> Tuple[Path, Path, Path]:
    """(Python do ambiente, modelo, vozes) da pasta de ferramentas; a falta de qualquer um dá VoiceError com código 2."""
    python = venv_python(tools, platform)
    missing = [] if python.is_file() else ["o ambiente Python"]
    for model in MODEL_FILES:
        try:
            present = model_path(tools, model["name"]).stat().st_size == model["size_bytes"]
        except OSError:
            present = False
        if not present:
            missing.append(model["name"])
    if missing:
        raise VoiceError(
            f"Erro: falta na pasta de ferramentas {tools}: {', '.join(missing)}. Rode explain_video.py check e, com a permissão do usuário, install.",
            code=2,
        )
    return python, model_path(tools, MODEL_FILES[0]["name"]), model_path(tools, MODEL_FILES[1]["name"])


def _profile_program(profile: Dict[str, Any], name: str, which: Callable[..., Optional[str]]) -> Optional[str]:
    """O ffmpeg ou o ffprobe do perfil, quando o arquivo ainda existe fora da pasta atual; senão o do PATH, pela regra de find_program."""
    recorded = profile.get(name)
    path = recorded.get("path") if isinstance(recorded, dict) else None
    if isinstance(path, str) and _is_outside_cwd(path, os.getcwd()) and Path(path).is_file():
        return path
    return find_program(name, which)


def _profile_ffmpeg(profile: Dict[str, Any], which: Callable[..., Optional[str]]) -> str:
    found = _profile_program(profile, "ffmpeg", which)
    if not found:
        raise VoiceError("Erro: o ffmpeg não foi encontrado; rode explain_video.py check para ver como instalar.", code=2)
    return found


def _plugin_json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise VoiceError(f"Erro ao ler {path}: {error}")
    if not isinstance(data, dict):
        raise VoiceError(f"Erro: {path} não é um objeto JSON.")
    return data


def _worker_command(python: Path, command: str, options: List[str], models: Tuple[Path, Path]) -> List[str]:
    return [str(python), "-I", str(TTS_WORKER), command, *options, "--model", str(models[0]), "--voices", str(models[1])]


def _run_worker(
    run: Runner, python: Path, command: str, jobs: List[Dict[str, Any]], scratch: Path, models: Tuple[Path, Path],
) -> Dict[str, Dict[str, Any]]:
    """Roda phonemize ou synthesize do explain_tts.py e devolve os resultados por id."""
    jobs_file = scratch / f"{command}-pedido.json"
    out_file = scratch / f"{command}-resultado.json"
    jobs_file.write_text(json.dumps({"jobs": jobs}, ensure_ascii=False), encoding="utf-8")
    code, _, err = run(_worker_command(python, command, ["--jobs", str(jobs_file), "--out", str(out_file)], models), TTS_TIMEOUT_S)
    if code != 0:
        raise _step_failure(f"o {command} do explain_tts.py", code, err)
    try:
        results = {item["id"]: item for item in json.loads(out_file.read_text(encoding="utf-8"))["results"]}
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise VoiceError(f"Erro na voz: o resultado do {command} não tem a forma esperada ({error!r}).")
    missing = [job["id"] for job in jobs if job["id"] not in results]
    if missing:
        raise VoiceError(f"Erro na voz: o {command} não devolveu {', '.join(missing)}.")
    return results


def _measure_voice_rate(run: Runner, python: Path, models: Tuple[Path, Path], voice: str, lang: str, scratch: Path) -> float:
    """Palavras por minuto da voz na velocidade 1,0, sobre o texto de calibration.json do idioma."""
    text = _plugin_json(CALIBRATION_FILE).get(lang)
    if not isinstance(text, str) or not text.strip():
        raise VoiceError(f"Erro: {CALIBRATION_FILE} não tem o texto de {lang}.")
    text_file = scratch / "calibracao.txt"
    text_file.write_text(text, encoding="utf-8")
    options = ["--voice", voice, "--lang", KOKORO_LANG[lang], "--text-file", str(text_file)]
    code, out, err = run(_worker_command(python, "rate", options, models), TTS_TIMEOUT_S)
    if code != 0:
        raise _step_failure("o rate do explain_tts.py", code, err)
    try:
        wpm = float(json.loads(out.strip().splitlines()[-1])["wpm"])
    except (IndexError, ValueError, KeyError, TypeError):
        raise VoiceError("Erro na voz: a medida do ritmo da voz não veio na forma esperada.")
    if not math.isfinite(wpm) or wpm <= 0:
        raise VoiceError(f"Erro na voz: o ritmo medido da voz {voice} não é válido.")
    return wpm


def _recorded_rate(profile: Dict[str, Any], voice: str) -> Optional[float]:
    rates = profile.get("voice_rates")
    value = rates.get(voice) if isinstance(rates, dict) else None
    if type(value) in (int, float) and math.isfinite(value) and value > 0:
        return float(value)
    return None


def _cached_audio(path: Path) -> bool:
    """Diz se o cache tem o áudio; o arquivo que não abre como WAV é apagado e conta como ausente."""
    if not path.is_file():
        return False
    try:
        wav_duration(path)
    except (wave.Error, EOFError, OSError):
        with contextlib.suppress(OSError):
            path.unlink()
        return False
    return True


def _loudnorm(run: Runner, ffmpeg: str, source: Path, target: Path, label: str) -> None:
    code, _, err = run(loudnorm_measure_command(ffmpeg, source), FFMPEG_TIMEOUT_S)
    if code != 0:
        raise _step_failure(f"a medida do volume de {label}", code, err)
    measured = loudnorm_values(err)
    if measured is None:
        raise VoiceError(f"Erro na voz: o ffmpeg não devolveu a medida do volume de {label}.")
    code, _, err = run(loudnorm_apply_command(ffmpeg, source, target, measured), FFMPEG_TIMEOUT_S)
    if code != 0:
        raise _step_failure(f"a normalização do volume de {label}", code, err)


def _store(source: Path, target: Path) -> None:
    """Copia por arquivo temporário e troca, para o cache nunca guardar um WAV pela metade."""
    partial = target.with_name(target.name + ".part")
    shutil.copyfile(source, partial)
    os.replace(partial, target)


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def make_voice(
    script: Dict[str, Any],
    work: Path,
    config: Dict[str, Any],
    tools: Path,
    run: Runner = run_command,
    which: Callable[..., Optional[str]] = shutil.which,
    platform: str = sys.platform,
) -> Tuple[Dict[str, Any], bool]:
    """Narração do roteiro e (resumo com duration_s, target_s e over; recusado por passar de 6 minutos).

    Grava um WAV por frase em <work>/audio/<scene>/<sentence>.wav e voices.json; até 6 minutos, também timeline.json,
    captions.srt e captions.vtt. Cada frase recebe as pronúncias e vira fonemas; sem o áudio da chave em
    <ferramentas>/cache/audio, é sintetizada, aparada, normalizada em duas passadas do loudnorm e guardada no
    cache. O ritmo da voz é medido uma vez e fica no perfil. Todo comando roda em neutral_dir(tools), em lista.
    """
    beats = _voice_beats(script)
    tools, work = Path(tools), Path(work).absolute()
    python, model, voices = _voice_tools(tools, platform)
    models = (model, voices)
    run = _in_folder(run, neutral_dir(tools))
    lang = script["lang"]
    kokoro_lang = KOKORO_LANG[lang]
    voice = config["tts"]["voices"][lang]
    model_sha256 = MODEL_FILES[0]["sha256"]
    cache = tools.joinpath(*AUDIO_CACHE_PARTS)
    try:
        profile = load_profile(tools) or ensure_profile(tools, run, which, platform=platform, config=config)[0]
        ffmpeg = _profile_ffmpeg(profile, which)
        work.mkdir(parents=True, exist_ok=True)
        for name in (VOICE_REPORT_FILE, TIMELINE_FILE, SRT_FILE, VTT_FILE):
            (work / name).unlink(missing_ok=True)
        with tempfile.TemporaryDirectory(prefix=".voz-", dir=work) as temporary:
            scratch = Path(temporary)
            voice_wpm = _recorded_rate(profile, voice)
            if voice_wpm is None:
                print(f"Medindo o ritmo da voz {voice}, uma vez só...", file=sys.stderr)
                voice_wpm = _measure_voice_rate(run, python, models, voice, lang, scratch)
                rates = profile.get("voice_rates") if isinstance(profile.get("voice_rates"), dict) else {}
                profile["voice_rates"] = {**rates, voice: voice_wpm}
                save_profile(tools, profile)
            speed = speech_speed(script["audience"], voice_wpm)
            mapping = pronunciation_map(lang, script, config, _plugin_json(PRONUNCIATIONS_FILE))
            jobs = [{"id": f"{scene}/{beat}", "text": apply_pronunciations(text, mapping), "lang": kokoro_lang} for scene, beat, text in beats]
            phonemes = _run_worker(run, python, "phonemize", jobs, scratch, models)
            keys = {f"{scene}/{beat}": audio_cache_key(model_sha256, voice, speed, phonemes[f"{scene}/{beat}"]["phonemes"]) for scene, beat, _ in beats}
            cached = {beat_id: _cached_audio(cache / f"{key}.wav") for beat_id, key in keys.items()}
            missing = [(scene, beat) for scene, beat, _ in beats if not cached[f"{scene}/{beat}"]]
            print(f"Voz {voice} na velocidade {speed}: {len(missing)} de {len(beats)} frases para gerar; as outras vêm do cache.", file=sys.stderr)
            if missing:
                raw = {f"{scene}/{beat}": scratch / "bruto" / scene / f"{beat}.wav" for scene, beat in missing}
                synth_jobs = [
                    {"id": beat_id, "phonemes": phonemes[beat_id]["phonemes"], "voice": voice, "speed": speed, "lang": kokoro_lang, "out": str(path)}
                    for beat_id, path in raw.items()
                ]
                _run_worker(run, python, "synthesize", synth_jobs, scratch, models)
                cache.mkdir(parents=True, exist_ok=True)
                for scene, beat in missing:
                    beat_id = f"{scene}/{beat}"
                    normalized = scratch / "normalizado" / scene / f"{beat}.wav"
                    normalized.parent.mkdir(parents=True, exist_ok=True)
                    _loudnorm(run, ffmpeg, raw[beat_id], normalized, beat_id)
                    _store(normalized, cache / f"{keys[beat_id]}.wav")
        rows = []
        for scene, beat, _ in beats:
            beat_id = f"{scene}/{beat}"
            target = work / beat_audio(scene, beat)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(cache / f"{keys[beat_id]}.wav", target)
            try:
                seconds = round(wav_duration(target), 3)
            except (wave.Error, EOFError) as error:
                raise VoiceError(f"Erro na voz: o áudio de {beat_id} não é um WAV PCM ({error}).")
            rows.append({"scene": scene, "beat": beat, "file": beat_audio(scene, beat), "duration_s": seconds, "key": keys[beat_id], "cached": cached[beat_id]})
        _write_json(work / VOICE_REPORT_FILE, {
            "schema_version": 1, "voice": voice, "speed": speed, "voice_wpm": voice_wpm, "model_sha256": model_sha256, "beats": rows,
        })
        timeline = build_timeline(script, {f"{row['scene']}/{row['beat']}": row["duration_s"] for row in rows})
        target_s = script["target_minutes"] * 60
        duration = round(timeline["duration_s"], 3)
        summary = {"duration_s": duration, "target_s": target_s, "over": round(max(0.0, duration / target_s - 1), 3)}
        if duration > MAX_VIDEO_S:
            return summary, True
        cues = subtitle_cues(script, timeline)
        _write_json(work / TIMELINE_FILE, timeline)
        (work / SRT_FILE).write_text(srt_text(cues), encoding="utf-8")
        (work / VTT_FILE).write_text(vtt_text(cues), encoding="utf-8")
    except OSError as error:
        raise VoiceError(f"Erro ao gravar a voz: {error}")
    return summary, False


SUBTITLE_LANGS = {"pt-BR": "por", "en": "eng", "es": "spa"}
COMPOSITION_DIRNAME = "scene"
HISTORY_DIRNAME = "hf-history"
RENDER_PART = "montagem.part.mp4"
VIDEO_PART = "video.part.mp4"
RENDER_QUALITY = "standard"
RENDER_TIMEOUT_MIN_S = 600
RENDER_TIMEOUT_PER_VIDEO_S = 20
SMALL_RESOLUTION = 720
FRAME_WIDTH = 960
FRAME_NAME_RE = re.compile(r"\d{2,}-[a-z0-9-]+-(?:meio|fim)\.png")
HF_WORK_RE = re.compile(r"work-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}-\w+")
HF_OWNER_FILE = "owner.json"

SCANNED_FILE_RE = re.compile(r"index\.html|compositions/[^/]+\.html")
KEPT_FILE_RE = re.compile(r"fonts/[^/]+\.(?:otf|ttf)|fonts/LICENSE-[^/]+\.txt|audio/(?:[^/]+/)*[^/]+\.wav")
HF_STATE_DIRNAME = ".hyperframes"
REFUSED_RE = re.compile(r"https?:|data:|@import|/{2,}|\\+|/\*|<!--", re.IGNORECASE)
LINE_BREAKS_RE = re.compile(r"[\t\r\n]")
URL_CALL_RE = re.compile(r"url\(", re.IGNORECASE)
URL_RE = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)\s'"]*))\s*\)""", re.IGNORECASE)
FONT_URL_RE = re.compile(r"fonts/[A-Za-z0-9][A-Za-z0-9._-]*\.(?:otf|ttf)")
URL_SCHEME_RE = re.compile(r"[a-z][a-z0-9+.-]*:", re.IGNORECASE)
FONT_FACE_RE = re.compile(r"@font-face\s*\{[^}]*\}", re.IGNORECASE)
FACE_FAMILY_RE = re.compile(r"font-family\s*:\s*([^;}]*)", re.IGNORECASE)
FONT_FAMILY_RE = re.compile(r"(?<![\w-])font-family\s*:\s*([^;{}<>]*)", re.IGNORECASE)
FONT_SHORTHAND_RE = re.compile(r"(?<![\w-])font\s*:\s*([^;{}<>]*)", re.IGNORECASE)
FONT_SIZE_RE = re.compile(
    r"(?:^|\s)(?:[\d.]+(?:px|em|rem|pt|pc|ex|ch|vw|vh|vmin|vmax|cm|mm|in|q|%)|(?:x{1,3}-)?(?:small|large)|medium|smaller|larger)"
    r"(?:\s*/\s*\S+)?\s+(.+)$",
    re.IGNORECASE,
)
GENERIC_FONT_FAMILIES = frozenset({
    "serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "ui-serif", "ui-sans-serif", "ui-monospace",
    "ui-rounded", "emoji", "math", "fangsong", "-apple-system", "blinkmacsystemfont",
})
CSS_WIDE_KEYWORDS = frozenset({"inherit", "initial", "unset", "revert", "revert-layer"})
EXCERPT_CHARS = 40
ALLOWED_ATTRIBUTES: Dict[str, FrozenSet[str]] = {
    "html": frozenset({"lang"}),
    "head": frozenset(),
    "meta": frozenset({"charset", "name", "content"}),
    "body": frozenset(),
    "style": frozenset(),
    "script": frozenset(),
    "template": frozenset({"id"}),
    "div": frozenset({
        "class", "id", "style", "data-composition-id", "data-composition-src", "data-dot", "data-duration", "data-el",
        "data-fl", "data-fps", "data-height", "data-no-timeline", "data-panel", "data-start", "data-track-index", "data-width",
    }),
    "span": frozenset({"class", "style", "data-lb", "data-mk", "data-panel"}),
    "i": frozenset({"class"}),
    "audio": frozenset({"id", "src", "data-start", "data-track-index"}),
    "svg": frozenset({"class", "width", "height", "viewbox"}),
    "g": frozenset({"class", "style", "data-el", "data-fl"}),
    "path": frozenset({"d"}),
    "polygon": frozenset({"points"}),
}
META_VALUES = {"charset": re.compile(r"utf-8", re.IGNORECASE), "name": re.compile(r"viewport"), "content": re.compile(r"width=\d+, height=\d+")}
AUDIO_SRC_RE = re.compile(r"audio/[a-z0-9-]+/[a-z0-9-]+\.wav")
COMPOSITION_SRC_RE = re.compile(r"compositions/[a-z0-9-]+\.html")
RAW_TEXT_TAGS = ("style", "script")
FONT_MAGIC = (b"OTTO", b"\x00\x01\x00\x00", b"true")
_SCRIPT_HEAD, _, _SCRIPT_REST = SCENE_SCRIPT.partition("__ROOT__")
_SCRIPT_MIDDLE, _, _SCRIPT_TAIL = _SCRIPT_REST.partition("__PLAN__")
SCENE_SCRIPT_RE = re.compile(
    re.escape(_SCRIPT_HEAD) + r"scene-[a-z0-9-]+" + re.escape(_SCRIPT_MIDDLE) + r"(?P<plan>.*)" + re.escape(_SCRIPT_TAIL), re.DOTALL,
)
PLAN_SELECTOR_RE = re.compile(r"\.stage|\.inference|\[data-(?:el|fl|lb|mk|dot|panel)=[a-z0-9-]+\](?:,\[data-(?:el|fl|lb|mk|dot|panel)=[a-z0-9-]+\])*")
PLAN_EASINGS = frozenset({"ease-in", "ease-out", "ease-in-out"})
PLAN_PROPERTIES = frozenset({"opacity", "translate", "scale", "offset", "color", "backgroundColor", "borderColor", "outlineColor"})
PLAN_VALUE_RE = re.compile(r"[A-Za-z0-9#.% -]+")
BYTE_ORDER_MARKS = (b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00", b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")
DOCTYPE = "<!doctype html>"
MARKUP_TAG_RE = re.compile(r"<(/?)([a-z]+)")
TAG_REST_RE = re.compile(r'(?: [A-Za-z][A-Za-z0-9-]*(?:="[^"<>&]*")?)*(/?)>')
RAW_CLOSER_RE = {tag: re.compile(r"</\s*" + tag, re.IGNORECASE) for tag in RAW_TEXT_TAGS}


class MontageError(Exception):
    """Falha da montagem ou dos quadros, com a etapa (conferência, renderização ou legenda; None fora delas) e o código de saída."""

    def __init__(self, message: str, step: Optional[str] = None, code: int = 1) -> None:
        super().__init__(message)
        self.step = step
        self.code = code


def _excerpt(text: str, start: int, end: int) -> str:
    return " ".join(text[max(0, start - EXCERPT_CHARS):end + EXCERPT_CHARS].split())


def _font_names(value: str) -> List[str]:
    """Famílias de uma lista de fontes, separadas por vírgula fora de aspas, sem as aspas e sem !important."""
    value = re.sub(r"!\s*important\s*$", "", value.strip(), flags=re.IGNORECASE)
    names: List[str] = []
    current, quote = "", ""
    for char in value:
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char == ",":
            names.append(current)
            current = ""
            continue
        current += char
    names.append(current)
    cleaned = (name.strip().strip("\"'").strip() for name in names)
    return [name for name in cleaned if name]


def _font_key(name: str) -> str:
    return " ".join(name.split()).casefold()


def _local_file(url: str, base: Path, root: Path) -> bool:
    """Diz se o url aponta para um arquivo que existe dentro de root, relativo à pasta do arquivo que o cita ou a root."""
    url = url.strip()
    if not url or url.startswith(("/", "\\")) or URL_SCHEME_RE.match(url):
        return False
    relative = urllib.parse.unquote(re.split(r"[?#]", url, maxsplit=1)[0])
    real_root = root.resolve()
    for folder in (base, root):
        candidate = (folder / relative).resolve()
        if candidate.is_file() and real_root in candidate.parents:
            return True
    return False


def _declared_fonts(text: str, path: Path, root: Path) -> Set[str]:
    """Famílias dos @font-face do texto cujo url, em todo src, aponta para arquivo dentro de root."""
    families: Set[str] = set()
    for face in FONT_FACE_RE.finditer(text):
        family = FACE_FAMILY_RE.search(face.group(0))
        names = _font_names(family.group(1)) if family else []
        urls = ["".join(parts) for parts in URL_RE.findall(face.group(0))]
        if names and urls and all(_local_file(url, path.parent, root) for url in urls):
            families.add(_font_key(names[0]))
    return families


def _font_lists(text: str) -> Iterable[Tuple[int, int, List[str]]]:
    """(início, fim, famílias) de cada font-family e de cada atalho font, que o HyperFrames também lê, fora dos @font-face."""
    blanked = FONT_FACE_RE.sub(lambda match: " " * len(match.group(0)), text)
    for match in FONT_FAMILY_RE.finditer(blanked):
        yield match.start(), match.end(), _font_names(match.group(1))
    for match in FONT_SHORTHAND_RE.finditer(blanked):
        families = FONT_SIZE_RE.search(match.group(1).strip())
        yield match.start(), match.end(), _font_names(families.group(1)) if families else []


def _font_problem(names: List[str], declared: Set[str]) -> Optional[str]:
    """Por que a lista de fontes iria à rede, ou None quando não iria.

    A lista começa por uma família com @font-face local, e as outras têm face local ou são palavras genéricas, porque
    o HyperFrames troca a palavra genérica no início por Inter e busca no Google Fonts a família sem face.
    """
    if not names:
        return "declaração de fonte sem família reconhecível"
    first = _font_key(names[0])
    if first in GENERIC_FONT_FAMILIES:
        return (f'a lista de fontes começa por "{names[0]}"; o HyperFrames troca a palavra genérica no início por Inter e a '
                "busca no Google Fonts, então a lista deve começar por uma família com @font-face local")
    if first not in declared:
        return f'a lista de fontes começa por "{names[0]}", que não tem @font-face com url de arquivo dentro da pasta'
    fallbacks = GENERIC_FONT_FAMILIES | CSS_WIDE_KEYWORDS
    missing = [name for name in names[1:] if _font_key(name) not in declared and _font_key(name) not in fallbacks]
    return f'a fonte "{missing[0]}" não tem @font-face com url de arquivo dentro da pasta' if missing else None


def _bad_urls(text: str) -> Iterable[Tuple[int, int]]:
    """(início, fim) de cada url( cujo alvo não é um arquivo de fonts/, por caminho relativo, ou que não fecha."""
    for call in URL_CALL_RE.finditer(text):
        match = URL_RE.match(text, call.start())
        if not match or not FONT_URL_RE.fullmatch("".join(match.groups("")).strip()):
            yield call.start(), match.end() if match else call.end()


def _refused(text: str) -> Iterable[Tuple[int, int, str]]:
    """(início, fim, nome) de cada trecho recusado: http:, https:, @import, //, barra invertida, comentário e url( fora de fonts/."""
    for match in REFUSED_RE.finditer(text):
        found = match.group(0).lower()
        if found.startswith("//") and text[max(0, match.start() - 6):match.start()].lower().endswith(("http:", "https:")):
            continue
        yield match.start(), match.end(), "\\" if found.startswith("\\") else found
    for start, end in _bad_urls(text):
        yield start, end, "url( fora de fonts/"


def _plan_problem(plan: Any) -> Optional[str]:
    """Por que o plano de animação sai do que o gerador grava, ou None quando não sai.

    Cada entrada é [seletor, quadros, início, duração, curva]: o seletor numa das formas do gerador, os quadros uma
    lista de objetos com as propriedades de PLAN_PROPERTIES, os tempos números finitos não negativos e a curva uma de
    PLAN_EASINGS. Cada valor é um número finito ou um texto só com letras, dígitos, #, ponto, %, espaço e hífen, o
    que deixa de fora url(, //, @, a barra invertida e toda fonte.
    """
    if not isinstance(plan, list):
        return "o plano não é uma lista"
    for index, entry in enumerate(plan):
        where = f"plano[{index}]"
        if not isinstance(entry, list) or len(entry) != 5:
            return f"{where} não tem a forma [seletor, quadros, início, duração, curva]"
        selector, frames, delay, duration, easing = entry
        if not isinstance(selector, str) or not PLAN_SELECTOR_RE.fullmatch(selector):
            return f"{where}: o seletor está fora das formas do gerador"
        if not (_finite(delay) and delay >= 0 and _finite(duration) and duration >= 0):
            return f"{where}: início e duração devem ser números finitos e não negativos"
        if not isinstance(easing, str) or easing not in PLAN_EASINGS:
            return f"{where}: a curva está fora da lista do gerador"
        if not isinstance(frames, list) or not frames or not all(isinstance(frame, dict) for frame in frames):
            return f"{where}: os quadros devem ser uma lista de objetos"
        for frame in frames:
            for key, value in frame.items():
                if key not in PLAN_PROPERTIES:
                    return f'{where}: a propriedade "{key}" está fora da lista do gerador'
                if not (_finite(value) or (isinstance(value, str) and PLAN_VALUE_RE.fullmatch(value))):
                    return f'{where}: o valor de "{key}" está fora do que o gerador grava'
    return None


def _scene_script_problem(text: str) -> Optional[str]:
    """Por que o texto de um <script> não é SCENE_SCRIPT do gerador com a raiz da cena e um plano válido, ou None."""
    match = SCENE_SCRIPT_RE.fullmatch(text.strip())
    if not match:
        return "o <script> não é o roteiro de cena do gerador com um plano JSON"
    try:
        plan = json.loads(match.group("plan"))
    except ValueError:
        return "o plano do <script> não é JSON"
    return _plan_problem(plan)


def _decoded(data: bytes) -> Tuple[Optional[str], Optional[str]]:
    """(texto, problema) de um HTML lido em bytes: sem marca de ordem de bytes, sem byte nulo e em UTF-8 estrito.

    O HyperFrames decodifica como UTF-16 o arquivo que começa pela marca, e o Python leria outra coisa; por isso
    a marca, o byte nulo e o UTF-8 inválido recusam o arquivo inteiro.
    """
    if data.startswith(BYTE_ORDER_MARKS):
        return None, "começa por uma marca de ordem de bytes (BOM), e o arquivo é recusado inteiro"
    if b"\x00" in data:
        return None, "tem byte nulo, e o arquivo é recusado inteiro"
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError as error:
        return None, f"não é UTF-8 válido (byte {error.start}), e o arquivo é recusado inteiro"


def _markup_problems(text: str) -> List[str]:
    """Conferência da marcação sem analisador, que não depende da versão do html.parser.

    Cada < abre uma tag da lista, fecha uma ou é <!doctype html>. O nome vem logo depois de < ou </, em minúsculas;
    </nome termina em >, e a tag aberta tem só atributos na forma do gerador (um espaço, o nome e, se houver,
    ="valor" sem aspas, <, > nem &) até > ou />, o que recusa também a tag ou a aspa que não fecha até o fim do
    arquivo. <style> e <script> vêm sem atributo e fora de <svg>, e o texto deles vai até o primeiro </ seguido do
    nome, em qualquer caixa e espaçamento, que precisa ser exatamente </style> ou </script>. O texto de <style> não tem
    < nem &, e o de <script> é SCENE_SCRIPT com um plano válido.
    """
    problems: List[str] = []
    position, svg_depth = 0, 0
    while True:
        start = text.find("<", position)
        if start < 0:
            return problems
        here = _excerpt(text, start, start + 1)
        if text.startswith(DOCTYPE, start):
            position = start + len(DOCTYPE)
            continue
        match = MARKUP_TAG_RE.match(text, start)
        if not match or match.group(2) not in ALLOWED_ATTRIBUTES:
            problems.append(f'< que não abre nem fecha uma tag da lista, em "{here}"')
            position = start + 1
            continue
        closing, name = match.groups()
        if closing:
            position = match.end() + 1
            if not text.startswith(">", match.end()):
                problems.append(f'</{name} sem > logo depois do nome, em "{here}"')
            elif name == "svg" and svg_depth:
                svg_depth -= 1
            continue
        rest = TAG_REST_RE.match(text, match.end())
        if not rest:
            problems.append(f'<{name}> com atributo fora da forma do gerador ou sem >, em "{here}"')
            position = match.end()
            continue
        position = rest.end()
        if name == "svg" and not rest.group(1):
            svg_depth += 1
        if name not in RAW_TEXT_TAGS:
            continue
        if rest.end() != match.end() + 1 or svg_depth:
            problems.append(f'<{name}> precisa vir sem atributo e fora de <svg>, em "{here}"')
        closer = RAW_CLOSER_RE[name].search(text, position)
        if not closer or not text.startswith(f"</{name}>", closer.start()):
            problems.append(f'o texto de <{name}> não termina exatamente em </{name}>, em "{_excerpt(text, closer.start(), closer.end()) if closer else here}"')
            return problems
        content = text[position:closer.start()]
        position = closer.start() + len(f"</{name}>")
        if "&" in content or (name == "style" and "<" in content):
            problems.append(f'<{name}> com & ou < no texto, em "{here}"')
        problem = _scene_script_problem(content) if name == "script" else None
        if problem:
            problems.append(problem)


class _CompositionParser(html.parser.HTMLParser):
    """Confere um HTML da composição pela lista fechada do gerador: tags, atributos, valores e o texto de <style> e <script>.

    Os valores de atributo chegam sem as entidades; o texto de <style> e <script> chega como está no arquivo.
    """

    def __init__(self, name: str, compositions: Set[str]) -> None:
        super().__init__(convert_charrefs=True)
        self.name = name
        self.compositions = compositions
        self.problems: List[str] = []
        self.styles: List[Tuple[str, str]] = []
        self.blocks: List[Tuple[str, str]] = []
        self.raw_tag: Optional[str] = None
        self.raw_parts: List[str] = []
        self.svg_depth = 0

    def refuse(self, problem: str) -> None:
        self.problems.append(f"{self.name}: {problem}")

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        whole = self.get_starttag_text() or ""
        raw = " ".join(whole.split())[:2 * EXCERPT_CHARS]
        allowed = ALLOWED_ATTRIBUTES.get(tag)
        if allowed is None:
            self.refuse(f'a tag <{tag}> está fora da lista da composição, em "{raw}"')
            return
        if "&" in whole:
            self.refuse(f'entidade dentro de tag recusada, em "{raw}"')
        if tag in RAW_TEXT_TAGS and self.svg_depth:
            self.refuse(f'<{tag}> dentro de <svg> recusado, em "{raw}"')
        seen = {found for _, _, found in _refused(whole)}
        for attr, value in attrs:
            self.attribute(tag, attr, value or "", raw, allowed, seen)
        if tag == "svg":
            self.svg_depth += 1
        if tag in RAW_TEXT_TAGS:
            self.raw_tag, self.raw_parts = tag, []

    def attribute(self, tag: str, attr: str, value: str, raw: str, allowed: FrozenSet[str], seen: Set[str]) -> None:
        if attr not in allowed:
            self.refuse(f'o atributo {attr} de <{tag}> está fora da lista da composição, em "{raw}"')
            return
        found = {item for text in (value, LINE_BREAKS_RE.sub("", value)) for _, _, item in _refused(text)} - seen
        for item in sorted(found):
            self.refuse(f'o atributo {attr} de <{tag}> vira {item}, em "{raw}"')
        if attr == "src" and not AUDIO_SRC_RE.fullmatch(value):
            self.refuse(f'o src de <audio> deve ser audio/<scene>/<sentence>.wav, em "{raw}"')
        elif attr == "data-composition-src" and not (COMPOSITION_SRC_RE.fullmatch(value) and value in self.compositions):
            self.refuse(f'data-composition-src deve ser compositions/<scene>.html, de um arquivo da pasta, em "{raw}"')
        elif tag == "meta" and not META_VALUES[attr].fullmatch(value):
            self.refuse(f'o atributo {attr} de <meta> tem um valor que o gerador não grava, em "{raw}"')
        elif attr == "style":
            self.styles.append((raw, value))

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if tag in RAW_TEXT_TAGS:
            self.refuse(f"<{tag}/> recusado, porque o navegador lê o que vem depois como conteúdo de <{tag}>")
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        if self.raw_tag:
            self.raw_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag not in ALLOWED_ATTRIBUTES:
            self.refuse(f"a tag </{tag}> está fora da lista da composição")
        if tag == "svg" and self.svg_depth:
            self.svg_depth -= 1
        if tag == self.raw_tag:
            self.raw_block()

    def raw_block(self) -> None:
        tag, content = self.raw_tag or "", "".join(self.raw_parts)
        self.raw_tag, self.raw_parts = None, []
        self.blocks.append((tag, content))
        if "&" in content:
            self.refuse(f"& dentro de <{tag}> recusado")
        problem = _scene_script_problem(content) if tag == "script" else None
        if problem:
            self.refuse(problem)

    def handle_comment(self, data: str) -> None:
        self.refuse("comentário recusado")

    def handle_pi(self, data: str) -> None:
        self.refuse(f'instrução "<?{data[:EXCERPT_CHARS]}" recusada')

    def handle_decl(self, decl: str) -> None:
        if decl.strip().lower() != "doctype html":
            self.refuse(f'declaração "<!{decl[:EXCERPT_CHARS]}>" recusada')

    def unknown_decl(self, data: str) -> None:
        self.refuse(f'declaração "<![{data[:EXCERPT_CHARS]}" recusada')

    def close(self) -> None:
        super().close()
        if self.raw_tag:
            self.refuse(f"<{self.raw_tag}> sem fechamento")
            self.raw_block()


def _magic_problem(path: Path, relative: str) -> Optional[str]:
    """Por que um arquivo aceito sem leitura não é o que o nome diz: fonte OTF ou TTF, ou WAV; None quando é."""
    try:
        with path.open("rb") as handle:
            head = handle.read(12)
    except OSError as error:
        return f"{relative}: não foi possível ler ({error})"
    if relative.endswith(".wav"):
        return None if head[:4] == b"RIFF" and head[8:12] == b"WAVE" else f"{relative}: não é um WAV (RIFF…WAVE)"
    if relative.endswith((".otf", ".ttf")):
        return None if head[:4] in FONT_MAGIC else f"{relative}: não é uma fonte OTF ou TTF"
    return None


def _composition_files(root: Path) -> Tuple[List[Path], List[str]]:
    """(arquivos a ler, problemas) da lista fechada de arquivos da composição.

    index.html e compositions/*.html são lidos; fonts/*.otf, fonts/*.ttf, fonts/LICENSE-*.txt e audio/**/*.wav são
    aceitos sem leitura do conteúdo, com a fonte e o WAV conferidos pelos primeiros bytes. Qualquer outro arquivo, e
    todo link simbólico, é recusado com o caminho relativo.
    """
    scanned: List[Path] = []
    problems: List[str] = []
    for folder, dirs, files in os.walk(root):
        dirs.sort()
        for name in [*dirs, *sorted(files)]:
            path = Path(folder) / name
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                problems.append(f"{relative}: link simbólico recusado na composição")
            elif name in files and not path.is_file():
                problems.append(f"{relative}: não é um arquivo comum")
            elif name in files and SCANNED_FILE_RE.fullmatch(relative):
                scanned.append(path)
            elif name in files and not KEPT_FILE_RE.fullmatch(relative):
                problems.append(f"{relative}: arquivo fora da lista da composição")
            elif name in files:
                problem = _magic_problem(path, relative)
                if problem:
                    problems.append(problem)
    if not (root / "index.html").is_file():
        problems.append("index.html: falta o arquivo de entrada da composição")
    return scanned, problems


def check_composition(directory: Path) -> List[str]:
    """Problemas da composição que levariam a renderização à rede; lista vazia quando ela pode ser renderizada.

    A pasta só aceita a lista fechada de _composition_files. Cada HTML lido é lido em bytes e recusado inteiro com
    marca de ordem de bytes, byte nulo ou UTF-8 inválido (_decoded); depois passa por _markup_problems, que não
    depende do analisador, por _CompositionParser, com a lista fechada de tags e atributos do gerador, e por estas
    regras:
    - no texto como está, sem tirar comentário, e numa cópia sem tabulação nem quebra de linha, são recusados
      http:, https:, data:, @import, //, toda barra invertida (o que cobre a dupla, a que vem antes ou depois da
      barra e os escapes de CSS e JS), o começo de comentário e o url( cujo alvo não é uma fonte de fonts/;
    - os valores de atributo, já sem as entidades, passam pelas mesmas regras;
    - toda lista de fontes, no texto e nos style já sem as entidades, começa por uma família com @font-face local, e
      as palavras genéricas só valem depois dela.
    Cada problema cita o arquivo, relativo à pasta, e o trecho.
    """
    root = Path(directory)
    scanned, problems = _composition_files(root)
    scanned_names = {path.relative_to(root).as_posix() for path in scanned}
    texts: List[Tuple[str, Path, str, List[Tuple[str, str]]]] = []
    declared: Set[str] = set()
    for path in scanned:
        name = path.relative_to(root).as_posix()
        try:
            decoded, problem = _decoded(path.read_bytes())
        except OSError as error:
            decoded, problem = None, f"não foi possível ler ({error})"
        if decoded is None:
            problems.append(f"{name}: {problem}")
            continue
        text = decoded
        problems += [f"{name}: {problem}" for problem in _markup_problems(text)]
        seen: Set[str] = set()
        for start, end, found in _refused(text):
            seen.add(found)
            problems.append(f'{name}: {found} recusado, em "{_excerpt(text, start, end)}"')
        joined = LINE_BREAKS_RE.sub("", text)
        for start, end, found in _refused(joined):
            if found not in seen:
                seen.add(found)
                problems.append(f'{name}: {found} recusado, com tabulação ou quebra de linha no meio, em "{_excerpt(joined, start, end)}"')
        parser = _CompositionParser(name, scanned_names)
        parser.feed(text)
        parser.close()
        problems += parser.problems
        declared |= _declared_fonts(text, path, root)
        texts.append((name, path, text, parser.styles))
    for name, _, text, styles in texts:
        reported: Set[str] = set()
        places = [(text, start, end, families) for start, end, families in _font_lists(text)]
        places += [(value, start, end, families) for _, value in styles for start, end, families in _font_lists(value)]
        for where, start, end, families in places:
            problem = _font_problem(families, declared)
            if problem and problem not in reported:
                reported.add(problem)
                problems.append(f'{name}: {problem}, em "{_excerpt(where, start, end)}"')
    return problems


def _discard_hyperframes_state(scene_dir: Path) -> None:
    """Apaga <scene>/.hyperframes, o estado que o HyperFrames grava na composição a cada renderização e que não é dela."""
    state = scene_dir / HF_STATE_DIRNAME
    if state.is_symlink() or state.is_file():
        state.unlink()
    elif state.is_dir():
        shutil.rmtree(state)


def render_command(
    tools: Path,
    comp_dir: Path,
    out_file: Path,
    workers: int,
    chrome_path: Optional[str],
    platform: str,
    can_unshare: bool,
    *,
    node: Optional[str] = None,
    ffmpeg: Optional[str] = None,
    ffprobe: Optional[str] = None,
    namespace: Optional[Mapping[str, str]] = None,
) -> Tuple[List[str], Dict[str, str]]:
    """(argumentos, variáveis) de hyperframes render; no Linux com can_unshare, dentro de unshare -rn, sem rede.

    As variáveis são as de hf_env, o Chrome em HYPERFRAMES_BROWSER_PATH, o ffmpeg e o ffprobe em
    HYPERFRAMES_FFMPEG_PATH e HYPERFRAMES_FFPROBE_PATH, e HYPERFRAMES_HISTORY_ROOT em <pasta de out_file>/hf-history,
    porque o histórico guarda cópias da composição, com o texto do documento. No Linux, o PATH é só a pasta do node e
    as do sistema; nos outros sistemas, a pasta do node vem na frente do PATH. namespace traz unshare, sh e ip.
    """
    command = [
        str(hyperframes_bin(tools, platform)), "render", str(comp_dir), "-o", str(out_file),
        "--quality", RENDER_QUALITY, "--workers", str(workers),
    ]
    env = hf_env(tools)
    env["HYPERFRAMES_HISTORY_ROOT"] = str(Path(out_file).absolute().parent / HISTORY_DIRNAME)
    for name, value in (("HYPERFRAMES_BROWSER_PATH", chrome_path), ("HYPERFRAMES_FFMPEG_PATH", ffmpeg), ("HYPERFRAMES_FFPROBE_PATH", ffprobe)):
        if value:
            env[name] = value
    if platform == "linux":
        env["PATH"] = os.pathsep.join(([str(Path(node).parent)] if node else []) + list(SYSTEM_PATH_DIRS))
    elif node:
        env.update(node_env(node))
    if platform == "linux" and can_unshare:
        if not namespace or not all(namespace.get(name) for name in NAMESPACE_PROGRAMS):
            raise ValueError("faltam unshare, sh ou ip para renderizar sem rede")
        command = namespaced(command, namespace)
    return command, env


def mux_command(ffmpeg: str, video: Path, srt: Path, lang: str, out: Path, resolution: int) -> List[str]:
    """ffmpeg que junta o vídeo do HyperFrames e a legenda SRT, como faixa mov_text com o idioma do documento.

    Em 1080p copia o vídeo e o áudio; em 720p, reduz o vídeo com libx264 e copia o áudio.
    """
    if resolution == SMALL_RESOLUTION:
        video_codec = ["-vf", "scale=1280:720", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20"]
    else:
        video_codec = ["-c:v", "copy"]
    return [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(video), "-i", str(srt),
        "-map", "0:v:0", "-map", "0:a:0", "-map", "1:0", *video_codec, "-c:a", "copy", "-c:s", "mov_text",
        "-metadata:s:s:0", f"language={SUBTITLE_LANGS[lang]}", "-movflags", "+faststart", "-f", "mp4", str(out),
    ]


def frame_times(timeline: Dict[str, Any]) -> List[Tuple[str, float]]:
    """(nome do PNG, segundo) de um quadro no meio e outro no fim de cada frase; o do fim é o último quadro dela.

    O nome é NN-<scene>-<sentence>-meio.png ou -fim.png, com NN a ordem da frase em dois dígitos, ou mais quando há mais
    de 99 frases, para a ordem dos nomes seguir a do vídeo.
    """
    beats = timeline["beats"]
    width = max(2, len(str(len(beats))))
    times: List[Tuple[str, float]] = []
    for number, beat in enumerate(beats, 1):
        start, end = float(beat["start_s"]), float(beat["end_s"])
        prefix = f"{number:0{width}d}-{beat['scene']}-{beat['id']}"
        times.append((f"{prefix}-meio.png", round((start + end) / 2, 3)))
        times.append((f"{prefix}-fim.png", round(max(start, end - 1 / FPS), 3)))
    return times


def frame_command(ffmpeg: str, video: Path, seconds: float, out: Path) -> List[str]:
    return [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{seconds:.3f}", "-i", str(video),
        "-frames:v", "1", "-vf", f"scale={FRAME_WIDTH}:-1", str(out),
    ]


def publish_file(source: Path, target: Path) -> None:
    """Move o arquivo completo para target; entre sistemas de arquivos, copia para um .part oculto ao lado de target e troca."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(source, target)
        return
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
    staged = target.with_name(f".{target.name}.part")
    try:
        shutil.copyfile(source, staged)
        os.replace(staged, target)
    except OSError:
        with contextlib.suppress(OSError):
            staged.unlink()
        raise
    with contextlib.suppress(OSError):
        Path(source).unlink()


def _finite(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _montage_timeline(work: Path) -> Dict[str, Any]:
    """timeline.json da pasta de trabalho, com duração positiva de até MAX_VIDEO_S e frases com ids, áudio
    audio/<scene>/<sentence>.wav e tempos."""
    path = work / TIMELINE_FILE
    try:
        timeline = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ValueError(f"não foi possível ler {path} ({error}); rode explain_video.py voice antes")
    except ValueError as error:
        raise ValueError(f"{path} não é um JSON válido ({error})")
    beats = timeline.get("beats") if isinstance(timeline, dict) else None
    if not isinstance(beats, list) or not beats or not _finite(timeline.get("duration_s")) or timeline["duration_s"] <= 0:
        raise ValueError(f"{path} não tem duration_s positivo e a lista beats")
    if timeline["duration_s"] > MAX_VIDEO_S:
        raise ValueError(f"{path} tem duration_s de {timeline['duration_s']:g} s, acima de {MAX_VIDEO_S} s, os 6 minutos do vídeo; o vídeo não é renderizado")
    for index, beat in enumerate(beats):
        ids = isinstance(beat, dict) and all(isinstance(beat.get(key), str) and SCRIPT_ID_RE.fullmatch(beat[key]) for key in ("scene", "id"))
        times = ids and _finite(beat.get("start_s")) and _finite(beat.get("end_s")) and 0 <= beat["start_s"] <= beat["end_s"]
        if not times or beat.get("audio") != beat_audio(beat["scene"], beat["id"]):
            raise ValueError(f"{path}: beats[{index}] não tem a forma esperada")
    return timeline


def _montage_inputs(work: Path, script_file: Path, spec_file: Path) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """(roteiro, JSON do documento, tempos) conferidos um contra o outro; qualquer falha dá MontageError na conferência.

    O roteiro passa em validate_script contra o JSON, e timeline.json é desse roteiro, pelo script_sha256.
    """
    loaded = []
    for path, label in ((script_file, "o roteiro"), (spec_file, "o JSON do documento")):
        data, error = _load_json(str(path), label)
        if error:
            raise MontageError(error, "conferência")
        loaded.append(data)
    script, spec = loaded
    errors = validate_script(script, spec, Path(spec_file).name)
    if errors:
        raise MontageError("Erro: o roteiro não passa na validação contra o JSON do documento:\n" + "\n".join(f"  - {item}" for item in errors), "conferência")
    try:
        timeline = _montage_timeline(work)
    except ValueError as error:
        raise MontageError(f"Erro: {error}.", "conferência")
    if timeline.get("script_sha256") != canonical_sha256(script):
        raise MontageError(f"Erro: {work / TIMELINE_FILE} é de outro roteiro; o script_sha256 não é o hash deste roteiro. Rode explain_video.py voice de novo.", "conferência")
    return script, spec, timeline


def _fresh_composition(script: Dict[str, Any], spec: Dict[str, Any], timeline: Dict[str, Any], scene_dir: Path) -> None:
    """Apaga <scene> e grava nela a composição gerada do roteiro, para a montagem nunca renderizar uma composição de fora."""
    try:
        if scene_dir.is_symlink() or scene_dir.is_file():
            scene_dir.unlink()
        elif scene_dir.is_dir():
            shutil.rmtree(scene_dir)
        write_composition(script, spec, timeline, scene_dir)
    except (KeyError, TypeError, ValueError) as error:
        raise MontageError(f"Erro: os tempos não têm a forma que a composição usa ({error}).", "conferência")
    except OSError as error:
        raise MontageError(f"Erro ao gravar a composição em {scene_dir}: {error}", "renderização")


def _copy_audio(timeline: Dict[str, Any], work: Path, scene_dir: Path) -> None:
    """Copia os WAV de timeline.json para <scene>/audio/, onde a composição os procura; a falta de um WAV é recusada."""
    missing = [str(work / beat["audio"]) for beat in timeline["beats"] if not (work / beat["audio"]).is_file()]
    if missing:
        raise MontageError(f"Erro: falta o áudio de frase: {', '.join(missing)}. Rode explain_video.py voice de novo.", "conferência")
    broken = [problem for beat in timeline["beats"] for problem in [_magic_problem(work / beat["audio"], str(work / beat["audio"]))] if problem]
    if broken:
        raise MontageError(f"Erro: {'; '.join(broken)}. Rode explain_video.py voice de novo.", "conferência")
    try:
        for beat in timeline["beats"]:
            target = scene_dir / beat["audio"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(work / beat["audio"], target)
    except OSError as error:
        raise MontageError(f"Erro ao copiar o áudio para a composição: {error}", "renderização")


def _discard_render_leftovers(work: Path, rendered: Path) -> None:
    """Apaga as pastas que o HyperFrames deixa na pasta de trabalho quando morre no meio, como no tempo esgotado.

    São a de transação da saída, com o owner.json do HyperFrames, e a de trabalho, work-<uuid>-*, com a composição
    compilada e o vídeo parcial. A de trabalho vale pelo nome, porque o ffmpeg do HyperFrames, que sobrevive um
    instante à morte do node, pode gravar nela depois que o owner.json foi apagado.
    """
    folders = [folder for folder in work.glob(f".{rendered.stem}.hf-transaction-*") if (folder / HF_OWNER_FILE).is_file()]
    folders += [folder for folder in work.glob("work-*") if HF_WORK_RE.fullmatch(folder.name)]
    for folder in folders:
        if folder.is_dir() and not folder.is_symlink():
            shutil.rmtree(folder, ignore_errors=True)


def _capture_workers(profile: Dict[str, Any]) -> int:
    value = profile.get("capture_workers")
    return value if type(value) is int and value >= 1 else 1


def _has_content(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _command_failure(what: str, code: int, stdout: str, stderr: str, timeout: float) -> str:
    if code == 124:
        return f"Erro: {what} não terminou em {timeout:g} s."
    tail = _tail(stderr) or _tail(stdout)
    message = f"Erro: {what} saiu com {code}."
    return f"{message} {tail}" if tail else message


def _probe_duration(run: Runner, ffprobe: str, video: Path, work: Path) -> Optional[float]:
    args = [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(video)]
    code, out, _ = run(args, PROBE_TIMEOUT_S, cwd=work)
    try:
        value = float(out.split()[0]) if code == 0 else None
    except (IndexError, ValueError):
        return None
    return value if value is not None and math.isfinite(value) and value > 0 else None


def _montage_tools(
    tools: Path, config: Dict[str, Any], run: Runner, which: Callable[..., Optional[str]], platform: str,
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Optional[str]]]:
    """(relatório do ambiente, perfil, ffmpeg e ffprobe do perfil); a falta do que a montagem usa dá MontageError com código 2."""
    report = check_environment(platform, run, which, tools, config)
    try:
        profile = load_profile(tools) or ensure_profile(tools, run, which, platform=platform, config=config)[0]
    except OSError as error:
        raise MontageError(f"Erro ao gravar o perfil: {error}", code=2)
    programs = {name: _profile_program(profile, name, which) for name in ("ffmpeg", "ffprobe")}
    missing = [] if installed_hyperframes(tools, platform) == HYPERFRAMES_VERSION else [f"hyperframes {HYPERFRAMES_VERSION}"]
    if not report["node"]["path"]:
        missing.append(f"Node {NODE_MIN} ou mais novo")
    if not report["chrome_path"]:
        missing.append("Chrome")
    missing += [name for name, path in programs.items() if not path]
    if missing:
        raise MontageError(
            f"Erro: falta para montar o vídeo: {', '.join(missing)}. Rode explain_video.py check e, com a permissão do usuário, install.",
            code=2,
        )
    return report, profile, programs


def make_video(
    work: Path,
    script_file: Path,
    spec_file: Path,
    out: Path,
    config: Dict[str, Any],
    tools: Path,
    run: Runner = run_command,
    which: Callable[..., Optional[str]] = shutil.which,
    platform: str = sys.platform,
    clock: Callable[[], float] = time.monotonic,
) -> Dict[str, Any]:
    """Monta o MP4 do roteiro, sem rede, com a legenda como faixa; devolve file, duration_s, size_bytes, seconds e warnings.

    Etapas: conferência (o roteiro contra o JSON do documento, timeline.json do mesmo roteiro, captions.srt, a
    composição gerada de novo em <work>/scene por write_composition, os WAV copiados para <scene>/audio pelos primeiros
    bytes e check_composition sobre o resultado), renderização (hyperframes render, em unshare -rn no Linux quando o
    sistema permite) e legenda (mux_command e a duração lida pelo ffprobe). A montagem nunca usa uma composição de
    fora: <scene> é apagada e gerada de novo a cada vez. A renderização e a legenda gravam .part.mp4 na pasta de
    trabalho, e só o arquivo completo troca out, com os.replace no fim; em falha, out fica como estava, e o vídeo bom
    de uma rodada anterior continua lá. O estado que o HyperFrames grava em <scene>/.hyperframes é apagado depois da
    renderização. Ao fim, o perfil grava render_factor, o tempo de parede da renderização e da legenda
    dividido pela duração. Os avisos do ambiente, como a falta de bloqueio de rede pelo sistema, vão para o stderr e
    para warnings. Falha dá MontageError com a etapa e código 1; falta de ferramenta dá MontageError sem etapa e com
    código 2.
    """
    work, out = Path(work).absolute(), Path(out).absolute()
    scene_dir = work / COMPOSITION_DIRNAME
    rendered, final = work / RENDER_PART, work / VIDEO_PART
    if out in (rendered, final):
        raise MontageError(f"Erro: --out não pode ser {out}, que é um arquivo de trabalho da montagem.", "conferência")
    script, spec, timeline = _montage_inputs(work, Path(script_file), Path(spec_file))
    lang = script["lang"]
    srt = work / SRT_FILE
    if not srt.is_file():
        raise MontageError(f"Erro: falta {srt}; rode explain_video.py voice antes.", "conferência")
    _fresh_composition(script, spec, timeline, scene_dir)
    _copy_audio(timeline, work, scene_dir)
    problems = check_composition(scene_dir)
    if problems:
        raise MontageError("Erro: a composição gerada não passa na conferência:\n" + "\n".join(f"  - {item}" for item in problems), "conferência")
    report, profile, programs = _montage_tools(Path(tools), config, run, which, platform)
    warnings = list(report["warnings"])
    for warning in warnings:
        print(warning, file=sys.stderr)

    duration = float(timeline["duration_s"])
    timeout = max(RENDER_TIMEOUT_MIN_S, RENDER_TIMEOUT_PER_VIDEO_S * duration)
    can_unshare = platform == "linux" and report["network_block"] == "unshare"
    namespace = {name: report["programs"][name] for name in NAMESPACE_PROGRAMS} if can_unshare else None
    args, env = render_command(
        Path(tools), scene_dir, rendered, _capture_workers(profile), report["chrome_path"], platform, can_unshare,
        node=report["node"]["path"], ffmpeg=programs["ffmpeg"], ffprobe=programs["ffprobe"], namespace=namespace,
    )
    try:
        for part in (rendered, final):
            part.unlink(missing_ok=True)
        started = clock()
        code, stdout, stderr = run(args, timeout, env=env, cwd=work)
        if code != 0:
            raise MontageError(_command_failure("o HyperFrames", code, stdout, stderr, timeout), "renderização")
        if not _has_content(rendered):
            raise MontageError(f"Erro: o HyperFrames terminou sem gravar {rendered}.", "renderização")
        mux = mux_command(str(programs["ffmpeg"]), rendered, srt, lang, final, config["video"]["resolution"])
        code, stdout, stderr = run(mux, timeout, cwd=work)
        if code != 0 or not _has_content(final):
            raise MontageError(_command_failure("o ffmpeg da legenda", code, stdout, stderr, timeout), "legenda")
        seconds = clock() - started
        measured = _probe_duration(run, str(programs["ffprobe"]), final, work)
        if measured is None:
            raise MontageError(f"Erro: o ffprobe não leu a duração de {final}.", "legenda")
        try:
            publish_file(final, out)
        except OSError as error:
            raise MontageError(f"Erro ao gravar {out}: {error}", "legenda")
    except OSError as error:
        raise MontageError(f"Erro na pasta de trabalho {work}: {error}", "renderização")
    finally:
        for part in (rendered, final):
            with contextlib.suppress(OSError):
                part.unlink(missing_ok=True)
        _discard_render_leftovers(work, rendered)
        with contextlib.suppress(OSError):
            _discard_hyperframes_state(scene_dir)
    profile["render_factor"] = round(seconds / measured, 3)
    try:
        save_profile(Path(tools), profile)
    except OSError as error:
        print(f"Aviso: o perfil não foi gravado ({error}); a estimativa de renderização continua a de antes.", file=sys.stderr)
    return {
        "file": str(out), "duration_s": round(measured, 3), "size_bytes": out.stat().st_size, "seconds": round(seconds, 2), "warnings": warnings,
    }


def make_frames(
    work: Path, video: Path, out_dir: Path, tools: Path, run: Runner = run_command, which: Callable[..., Optional[str]] = shutil.which,
) -> List[str]:
    """Quadros da conferência visual, em PNG de 960 px de largura, nos instantes de frame_times; devolve os caminhos.

    Apaga antes, de out_dir, os PNG com nome de quadro de uma rodada anterior; os outros arquivos ficam. O ffmpeg é o
    do perfil e roda na pasta de trabalho.
    """
    work, video, out_dir = Path(work).absolute(), Path(video).absolute(), Path(out_dir).absolute()
    try:
        timeline = _montage_timeline(work)
    except ValueError as error:
        raise MontageError(f"Erro: {error}.")
    if not video.is_file():
        raise MontageError(f"Erro: o vídeo {video} não existe; rode explain_video.py render antes.")
    ffmpeg = _profile_program(load_profile(tools) or {}, "ffmpeg", which)
    if not ffmpeg:
        raise MontageError("Erro: o ffmpeg não foi encontrado; rode explain_video.py check para ver como instalar.", code=2)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        for old in out_dir.glob("*.png"):
            if FRAME_NAME_RE.fullmatch(old.name):
                old.unlink()
    except OSError as error:
        raise MontageError(f"Erro ao preparar a pasta dos quadros {out_dir}: {error}")
    written: List[str] = []
    for name, seconds in frame_times(timeline):
        target = out_dir / name
        code, stdout, stderr = run(frame_command(ffmpeg, video, seconds, target), FFMPEG_TIMEOUT_S, cwd=work)
        if code != 0 or not _has_content(target):
            raise MontageError(_command_failure(f"o ffmpeg do quadro {name}", code, stdout, stderr, FFMPEG_TIMEOUT_S))
        written.append(str(target))
    return written


def _fail(*messages: str) -> int:
    for message in messages:
        print(message, file=sys.stderr)
    return 1


def _load_json(path: str, label: str) -> Tuple[Any, Optional[str]]:
    try:
        return json.loads(Path(path).expanduser().read_text(encoding="utf-8")), None
    except OSError as error:
        return None, f"Erro ao ler {label}: {error}"
    except ValueError as error:
        return None, f"Erro: {label} não é um JSON válido ({error})."


def _read_durations(report: Any) -> Dict[str, float]:
    return {f"{item['scene']}/{item['beat']}": float(item["duration_s"]) for item in report["beats"]}


def _run_timeline(args: argparse.Namespace) -> int:
    if not args.script or not args.durations or not args.out:
        return _fail("Erro: timeline exige --script com o roteiro, --durations com o relatório da voz e --out com o caminho dos tempos.")
    script, error = _load_json(args.script, "o roteiro")
    if error:
        return _fail(error)
    report, error = _load_json(args.durations, "o relatório da voz")
    if error:
        return _fail(error)
    try:
        durations = _read_durations(report)
    except (KeyError, TypeError, ValueError) as error:
        return _fail(f"Erro: o relatório da voz não tem a forma esperada ({error!r}).")
    try:
        timeline = build_timeline(script, durations)
    except ValueError as error:
        return _fail(f"Erro: {error}.")
    except (KeyError, TypeError, AttributeError, IndexError) as error:
        return _fail(f"Erro: o roteiro não tem a forma esperada ({error!r}).")
    out_file = Path(args.out).expanduser()
    try:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as error:
        return _fail(f"Erro ao gravar os tempos: {error}")
    print(out_file)
    return 0


def _size_text(size_bytes: int, approximate: bool) -> str:
    return f"{'cerca de ' if approximate else ''}{size_bytes / 10**6:.0f} MB"


def _check_text(report: Dict[str, Any]) -> str:
    lines = [
        f"Ambiente do vídeo: {'pronto' if report['ready'] else 'falta algo'}.",
        f"Pasta de ferramentas: {report['tools']}",
        f"Chrome: {report['chrome']} ({report['chrome_path']})" if report["chrome"] else "Chrome: nenhum",
        f"Bloqueio de rede pelo sistema: {report['network_block']}",
    ]
    if report["missing_system"]:
        lines.append("Falta no sistema, para você instalar:")
        lines += [f"  - {item['name']}: {item['detail']} Sugestão: {item['hint']}" for item in report["missing_system"]]
    if report["missing_tools"]:
        lines.append("Falta na pasta de ferramentas, instalável com a sua permissão (install --plan mostra a lista):")
        lines += [
            f"  - {item['name']}: {item['detail']}; {_size_text(item['size_bytes'], item['approximate'])}, de {item['origin']}"
            for item in report["missing_tools"]
        ]
    return "\n".join(lines + report["warnings"])


def _environment(config: Dict[str, Any]) -> Tuple[Path, Dict[str, Any]]:
    tools = tools_dir()
    return tools, check_environment(sys.platform, run_command, shutil.which, tools, config)


def _run_check(args: argparse.Namespace) -> int:
    config, config_warnings = load_video_config(args.config)
    _, report = _environment(config)
    report["warnings"] = config_warnings + report["warnings"]
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else _check_text(report))
    return 0 if report["ready"] else 2


def _installed_names(plan: List[Dict[str, Any]], after: Dict[str, Any], tools: Path) -> List[str]:
    remaining = {item["name"] for item in after["missing_tools"]}
    names = []
    for item in plan:
        done = bundled_chrome(tools) is not None if item["kind"] == "chrome" else item["name"] not in remaining
        if done:
            names.append(item["name"])
    return names


def _run_install(args: argparse.Namespace) -> int:
    if not args.plan and not args.yes:
        return _fail("Erro: install exige --plan, para ver a lista sem baixar nada, ou --yes, para instalar com a sua permissão.")
    config, config_warnings = load_video_config(args.config)
    tools, report = _environment(config)
    plan = install_plan(report, args.with_chrome)
    if args.plan:
        total = sum(item["size_bytes"] for item in plan)
        listing = {
            "tools": str(tools),
            "items": plan,
            "total_bytes": total,
            "total": _size_text(total, any(item["approximate"] for item in plan)),
            "missing_system": report["missing_system"],
            "warnings": config_warnings + report["warnings"],
        }
        print(json.dumps(listing, ensure_ascii=False, indent=2))
        return 0
    errors = install(plan, tools, run_command, platform=sys.platform) if plan else []
    _, after = _environment(config)
    result = {
        "tools": str(tools),
        "installed": _installed_names(plan, after, tools),
        "errors": errors,
        "ready": after["ready"],
        "missing_system": after["missing_system"],
        "missing_tools": after["missing_tools"],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    for error in errors:
        print(error, file=sys.stderr)
    return 1 if errors else 0


def _run_profile(args: argparse.Namespace) -> int:
    config, config_warnings = load_video_config(args.config)
    for warning in config_warnings:
        print(warning, file=sys.stderr)
    try:
        profile, _ = ensure_profile(tools_dir(), run_command, shutil.which, refresh=args.refresh, config=config)
    except OSError as error:
        return _fail(f"Erro ao gravar o perfil: {error}")
    print(json.dumps(profile, ensure_ascii=False, indent=2))
    return 0


def _run_voice(args: argparse.Namespace) -> int:
    if not args.script or not args.work:
        return _fail("Erro: voice exige --script com o roteiro e --work com a pasta de trabalho.")
    script, error = _load_json(args.script, "o roteiro")
    if error:
        return _fail(error)
    config, config_warnings = load_video_config(args.config)
    for warning in config_warnings:
        print(warning, file=sys.stderr)
    try:
        summary, refused = make_voice(script, Path(args.work).expanduser(), config, tools_dir(), run_command, shutil.which)
    except VoiceError as failure:
        print(failure, file=sys.stderr)
        return failure.code
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if refused:
        print(
            f"Erro: a narração medida dá {summary['duration_s']:.1f} s de vídeo, acima do limite de 6 minutos; o vídeo não é montado. "
            "Corte o roteiro: os áudios ficaram no cache, e só as frases alteradas serão geradas de novo.",
            file=sys.stderr,
        )
        return 4
    return 0


def _run_render(args: argparse.Namespace) -> int:
    if not args.work or not args.script or not args.spec or not args.out:
        return _fail("Erro: render exige --work com a pasta de trabalho, --script com o roteiro, --spec com o JSON do documento e --out com o arquivo MP4.")
    config, config_warnings = load_video_config(args.config)
    for warning in config_warnings:
        print(warning, file=sys.stderr)
    out = Path(args.out).expanduser()
    try:
        summary = make_video(
            Path(args.work).expanduser(), Path(args.script).expanduser(), Path(args.spec).expanduser(), out, config, tools_dir(), run_command, shutil.which,
        )
    except MontageError as failure:
        print(failure, file=sys.stderr)
        if failure.step:
            print(f"Erro: falha em {failure.step}; nada foi gravado em {out.absolute()}, e o vídeo que já estivesse lá continua o mesmo.", file=sys.stderr)
        return failure.code
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _run_frames(args: argparse.Namespace) -> int:
    if not args.work or not args.video or not args.out:
        return _fail("Erro: frames exige --work com a pasta de trabalho, --video com o MP4 e --out com a pasta dos quadros.")
    try:
        frames = make_frames(Path(args.work).expanduser(), Path(args.video).expanduser(), Path(args.out).expanduser(), tools_dir(), run_command, shutil.which)
    except MontageError as failure:
        print(failure, file=sys.stderr)
        return failure.code
    print(json.dumps(frames, ensure_ascii=False, indent=2))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="explain_video.py", description="Gera o vídeo de um documento a partir do roteiro validado.")
    commands = parser.add_subparsers(dest="command", metavar="COMANDO")
    timeline = commands.add_parser("timeline", help="Calcula os tempos do vídeo a partir das durações das frases")
    timeline.add_argument("--script", help="Arquivo do roteiro")
    timeline.add_argument("--durations", help="Relatório da voz, com beats[].duration_s")
    timeline.add_argument("--out", help="Arquivo dos tempos (timeline.json)")
    timeline.set_defaults(run=_run_timeline)
    check = commands.add_parser("check", help="Verifica o ambiente do vídeo; sai com 0 pronto e 2 com algo faltando")
    check.add_argument("--json", action="store_true", help="Imprime o relatório em JSON")
    check.add_argument("--config", help="devops.json; só a seção aula é lida")
    check.set_defaults(run=_run_check)
    setup = commands.add_parser("install", help="Lista ou instala as ferramentas do vídeo na pasta própria")
    mode = setup.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true", help="Imprime em JSON o que seria baixado, sem baixar nada")
    mode.add_argument("--yes", action="store_true", help="Instala, com a permissão dada pelo usuário nesta execução")
    setup.add_argument("--with-chrome", action="store_true", help="Inclui o Chrome sem janela do HyperFrames")
    setup.add_argument("--config", help="devops.json; só a seção aula é lida")
    setup.set_defaults(run=_run_install)
    profile = commands.add_parser("profile", help="Mostra o perfil da máquina, medido de novo quando não vale mais")
    profile.add_argument("--refresh", action="store_true", help="Mede o perfil de novo")
    profile.add_argument("--config", help="devops.json; só a seção aula é lida")
    profile.set_defaults(run=_run_profile)
    voice = commands.add_parser("voice", help="Gera a narração, os tempos e as legendas; sai com 4 acima de 6 minutos")
    voice.add_argument("--script", help="Arquivo do roteiro validado")
    voice.add_argument("--work", help="Pasta de trabalho, onde ficam audio/, voices.json, timeline.json e as legendas")
    voice.add_argument("--config", help="devops.json; só a seção aula é lida")
    voice.set_defaults(run=_run_voice)
    render = commands.add_parser("render", help="Gera a composição do roteiro e monta o MP4 sem rede, com a legenda como faixa; sai com 1 em falha e 2 sem as ferramentas")
    render.add_argument("--work", help="Pasta de trabalho, com timeline.json, captions.srt e audio/; a composição é gerada de novo em scene/")
    render.add_argument("--script", help="Roteiro validado, do qual saíram timeline.json e as legendas")
    render.add_argument("--spec", help="JSON do documento do roteiro")
    render.add_argument("--out", help="Arquivo MP4 de saída, gravado só quando completo")
    render.add_argument("--config", help="devops.json; só a seção aula é lida")
    render.set_defaults(run=_run_render)
    frames = commands.add_parser("frames", help="Captura um quadro no meio e outro no fim de cada frase e imprime a lista de PNG")
    frames.add_argument("--work", help="Pasta de trabalho, com timeline.json")
    frames.add_argument("--video", help="MP4 gravado por render")
    frames.add_argument("--out", help="Pasta dos quadros")
    frames.set_defaults(run=_run_frames)
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_usage(sys.stderr)
        return _fail("Erro: informe o comando: timeline, check, install, profile, voice, render ou frames.")
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
