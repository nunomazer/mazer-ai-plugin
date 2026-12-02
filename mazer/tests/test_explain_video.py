#!/usr/bin/env python3
import contextlib
import errno
import hashlib
import io
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR.parent / "scripts"))
sys.path.insert(0, str(TESTS_DIR))

import explain_render
import explain_scenes
import explain_video
from test_explain_scenes import kind_scenes, opening, sample_script, steps_spec, timing_for, video_spec

try:
    import numpy
except ImportError:
    numpy = None


def make_script(audience="technical", second_text="um dois três quatro cinco seis", at_word=None):
    action = {"do": "show", "target": "a"}
    if at_word is not None:
        action["at_word"] = at_word
    return {
        "audience": audience,
        "scenes": [
            {"id": "abertura", "title": "Abertura", "chapter": "c1", "kind": "points", "data": {}, "beats": [
                {"id": "f1", "text": "Primeira frase da cena de abertura.", "action": {"do": "show", "target": "a"}},
                {"id": "f2", "text": second_text, "pause": True, "action": action},
            ]},
            {"id": "fim", "title": "Fim", "chapter": "c2", "kind": "points", "data": {}, "beats": [
                {"id": "f1", "text": "Última frase do vídeo todo.", "action": {"do": "show", "target": "a"}},
            ]},
        ],
    }


DURATIONS = {"abertura/f1": 2.0, "abertura/f2": 3.0, "fim/f1": 1.5}


class TestTimeline(unittest.TestCase):
    def test_timeline_technical(self):
        timeline = explain_video.build_timeline(make_script(), DURATIONS)
        self.assertEqual([b["start_s"] for b in timeline["beats"]], [0.5, 3.0, 7.5])
        self.assertEqual([(s["start_s"], s["end_s"]) for s in timeline["scenes"]], [(0.0, 7.0), (7.0, 10.0)])
        self.assertEqual(timeline["duration_s"], 10.0)
        self.assertEqual(timeline["beats"][0]["audio"], "audio/abertura/f1.wav")
        self.assertEqual(timeline["fps"], 30)

    def test_timeline_non_technical_multiplies_pauses(self):
        timeline = explain_video.build_timeline(make_script("non_technical"), DURATIONS)
        self.assertEqual([b["start_s"] for b in timeline["beats"]], [0.7, 3.4, 8.5])
        self.assertEqual([s["end_s"] for s in timeline["scenes"]], [7.8, 11.4])
        self.assertEqual(timeline["duration_s"], 11.4)

    def test_pause_between_beats_of_a_scene(self):
        script = make_script()
        script["scenes"][0]["beats"][0]["pause"] = True
        timeline = explain_video.build_timeline(script, DURATIONS)
        self.assertEqual(timeline["beats"][1]["start_s"], 3.5)

    def test_action_time_follows_at_word(self):
        script = make_script(at_word=2)
        timeline = explain_video.build_timeline(script, DURATIONS)
        self.assertEqual(timeline["beats"][1]["action_s"], explain_video.snap(3.0 + 3.0 * 8 / 30))
        self.assertEqual(timeline["beats"][0]["action_s"], 0.5)

    def test_every_time_is_on_a_frame(self):
        durations = {"abertura/f1": 2.137, "abertura/f2": 3.411, "fim/f1": 1.777}
        timeline = explain_video.build_timeline(make_script("mixed", at_word=3), durations)
        values = [timeline["duration_s"]]
        for scene in timeline["scenes"]:
            values += [scene["start_s"], scene["end_s"]]
        for item in timeline["beats"]:
            values += [item["start_s"], item["end_s"], item["action_s"]]
        for value in values:
            self.assertAlmostEqual(value * 30, round(value * 30), places=6)

    def test_missing_duration_names_the_path(self):
        with self.assertRaises(ValueError) as caught:
            explain_video.build_timeline(make_script(), {"abertura/f1": 2.0})
        self.assertIn("abertura/f2", str(caught.exception))


class TestSubtitles(unittest.TestCase):
    def test_long_beat_splits_into_cues(self):
        text = " ".join(f"palavra{chr(97 + i)}" for i in range(25))
        script = make_script(second_text=text)
        timeline = explain_video.build_timeline(script, DURATIONS)
        cues = explain_video.subtitle_cues(script, timeline)
        beat = timeline["beats"][1]
        mine = [c for c in cues if beat["start_s"] - 1e-9 <= c[0] and c[1] <= beat["end_s"] + 1e-9]
        self.assertGreaterEqual(len(mine), 2)
        for _, _, cue_text in mine:
            for line in cue_text.split("\n"):
                self.assertLessEqual(len(line), 42)
        self.assertAlmostEqual(mine[0][0], beat["start_s"], places=3)
        self.assertAlmostEqual(mine[-1][1], beat["end_s"], places=3)
        for left, right in zip(mine, mine[1:]):
            self.assertAlmostEqual(left[1], right[0], places=6)

    def test_srt_and_vtt_formats(self):
        cues = [(0.5, 2.5, "Olá mundo")]
        srt = explain_video.srt_text(cues)
        vtt = explain_video.vtt_text(cues)
        self.assertIn("1\n00:00:00,500 --> 00:00:02,500\nOlá mundo", srt)
        self.assertTrue(vtt.startswith("WEBVTT"))
        self.assertIn("00:00:00.500 --> 00:00:02.500", vtt)

    def test_long_word_stays_alone(self):
        lines = explain_video.wrap_lines("a " + "x" * 50 + " b")
        self.assertEqual(lines, ["a", "x" * 50, "b"])


class TestCli(unittest.TestCase):
    def test_timeline_command_writes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "r.json").write_text(json.dumps(make_script()), encoding="utf-8")
            report = {"beats": [{"scene": k.split("/")[0], "beat": k.split("/")[1], "duration_s": v, "x": 1} for k, v in DURATIONS.items()]}
            (root / "d.json").write_text(json.dumps(report), encoding="utf-8")
            out = root / "t.json"
            with contextlib.redirect_stdout(io.StringIO()):
                code = explain_video.main(["timeline", "--script", str(root / "r.json"), "--durations", str(root / "d.json"), "--out", str(out)])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["duration_s"], 10.0)

    def test_timeline_command_missing_duration_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "r.json").write_text(json.dumps(make_script()), encoding="utf-8")
            (root / "d.json").write_text(json.dumps({"beats": []}), encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = explain_video.main(["timeline", "--script", str(root / "r.json"), "--durations", str(root / "d.json"), "--out", str(root / "t.json")])
            self.assertEqual(code, 1)
            self.assertIn("Erro:", err.getvalue())
            self.assertIn("abertura/f1", err.getvalue())


ODD_DIR = "Google Drive/ação @x"
SYSTEM_PROGRAMS = ("node", "npm", "ffmpeg", "ffprobe", "unshare", "sh", "ip")
SYSTEM_PATHS = {}
NO_NVM = str(Path(os.sep, "nao-existe", "nvm"))
SYSTEM_BIN = None


def setUpModule():
    """Binários falsos do sistema numa pasta com espaço, acento e @, porque o npm é procurado ao lado do node."""
    global SYSTEM_BIN
    SYSTEM_BIN = tempfile.TemporaryDirectory()
    folder = Path(SYSTEM_BIN.name) / "sistema @x" / "bin"
    folder.mkdir(parents=True)
    for name in SYSTEM_PROGRAMS:
        (folder / name).write_text("", encoding="utf-8")
        SYSTEM_PATHS[name] = str(folder / name)


def tearDownModule():
    SYSTEM_BIN.cleanup()
APT_HINT = explain_video.SYSTEM_HINTS["debian"]
FAKE_MODEL_CONTENT = {"kokoro-v1.0.fp16.onnx": b"modelo falso de teste", "voices-v1.0.bin": b"vozes falsas"}
FAKE_MODELS = tuple(
    {"name": name, "size_bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
    for name, content in FAKE_MODEL_CONTENT.items()
)


def fake_which(paths):
    def which(name, path=None):
        return paths.get(name)
    return which


def big_disk(path):
    return mock.Mock(total=500 * 10**9, used=100 * 10**9, free=400 * 10**9)


class FakeRunner:
    """Simula os comandos do ambiente e registra cada chamada com o tempo limite e os argumentos nomeados."""

    def __init__(self, node="v24.11.0", unshare=0, venv_ok=True, packages=None, failing_encoders=(), outputs=None, node_versions=None):
        self.node = node
        self.node_versions = node_versions or {}
        self.unshare = unshare
        self.venv_ok = venv_ok
        self.packages = dict(explain_video.PINNED) if packages is None else packages
        self.failing_encoders = set(failing_encoders)
        self.outputs = outputs or {}
        self.calls = []

    def __call__(self, args, timeout, **kwargs):
        args = list(args)
        self.calls.append((args, timeout, kwargs))
        name = Path(args[0]).name
        for key, result in self.outputs.items():
            if key in args:
                return result
        if name == "node" and args[1:] == ["--version"]:
            version = self.node_versions.get(args[0], self.node)
            return (0, f"{version}\n", "") if version else (1, "", "")
        if name == "unshare":
            return (self.unshare, "", "")
        if args[1:3] == ["-I", "-c"]:
            code = args[3]
            if "ensurepip" in code:
                return (0 if self.venv_ok else 1, "", "")
            if "importlib.metadata" in code:
                found = {package: self.packages.get(package) for package in args[4:]}
                return (0, json.dumps({"python": "3.12.3", "packages": found}) + "\n", "")
            if "onnxruntime" in code:
                return (0, "CPUExecutionProvider\n", "")
        if name == "ffmpeg":
            if "-version" in args:
                return (0, "ffmpeg version 6.1.1-teste Copyright (c) 2000-2023\n", "")
            if "-c:v" in args:
                encoder = args[args.index("-c:v") + 1]
                return (1 if encoder in self.failing_encoders else 0, "", "")
        return (0, "", "")


def make_ready_tools(tools):
    """Pasta de ferramentas falsa e completa para o Linux, com os modelos de FAKE_MODELS."""
    (tools / "env" / "bin").mkdir(parents=True)
    (tools / "env" / "bin" / "python").write_text("", encoding="utf-8")
    package = tools / "node" / "node_modules" / "hyperframes"
    package.mkdir(parents=True)
    (package / "package.json").write_text(json.dumps({"name": "hyperframes", "version": "0.9.9"}), encoding="utf-8")
    (tools / "node" / "node_modules" / ".bin").mkdir()
    (tools / "node" / "node_modules" / ".bin" / "hyperframes").write_text("", encoding="utf-8")
    (tools / "models").mkdir()
    for name, content in FAKE_MODEL_CONTENT.items():
        (tools / "models" / name).write_bytes(content)
    chrome = tools / "hyperframes-cache" / "chrome" / "chrome-headless-shell" / "linux-152.0.7977.30" / "chrome-headless-shell-linux64"
    chrome.mkdir(parents=True)
    (chrome / "chrome-headless-shell").write_text("", encoding="utf-8")


def make_nvm(root, versions):
    """Árvore falsa de $NVM_DIR com node e npm em versions/node/<versão>/bin, e uma pasta que não é versão."""
    for version in versions:
        folder = root / "versions" / "node" / version / "bin"
        folder.mkdir(parents=True)
        for name in ("node", "npm"):
            (folder / name).write_text("", encoding="utf-8")
    (root / "versions" / "node" / "system").mkdir(parents=True, exist_ok=True)
    return root


def nvm_node(root, version):
    return str(root / "versions" / "node" / version / "bin" / "node")


def check(tools, platform="linux", runner=None, paths=None, config=None, os_release="ID=ubuntu\n", nvm_dir=None):
    return explain_video.check_environment(
        platform=platform,
        run=runner or FakeRunner(),
        which=fake_which(SYSTEM_PATHS if paths is None else paths),
        tools=tools,
        config=config or explain_video.DEFAULT_CONFIG,
        os_release=os_release,
        disk_usage=big_disk,
        environ={"PATH": os.environ.get("PATH", ""), "NVM_DIR": str(nvm_dir) if nvm_dir else NO_NVM},
    )


def write_config(root, data):
    path = root / "devops.json"
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return str(path)


class TestVideoConfig(unittest.TestCase):
    def test_config_defaults_and_warnings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / ODD_DIR
            root.mkdir(parents=True)
            config, warnings = explain_video.load_video_config(str(root / "nao-existe.json"))
            self.assertEqual(config, explain_video.DEFAULT_CONFIG)
            self.assertEqual(warnings, [])

            config, warnings = explain_video.load_video_config(write_config(root, {"azure_devops": {"hosts": {}}}))
            self.assertEqual(config, explain_video.DEFAULT_CONFIG)
            self.assertEqual(warnings, [])

            config, warnings = explain_video.load_video_config(write_config(root, {"aula": []}))
            self.assertEqual(config, explain_video.DEFAULT_CONFIG)
            self.assertEqual(len(warnings), 1)
            self.assertIn("aula", warnings[0])

            cases = [
                ({"tts": {"provider": "openai"}}, "aula.tts.provider", ("tts", "provider"), "kokoro"),
                ({"llm": {"provider": "x"}}, "aula.llm.provider", ("llm", "provider"), None),
                ({"video": {"resolution": 480}}, "aula.video.resolution", ("video", "resolution"), 1080),
                ({"video": {"chrome": "edge"}}, "aula.video.chrome", ("video", "chrome"), "auto"),
                ({"video": {"engine": "remotion"}}, "aula.video.engine", ("video", "engine"), "hyperframes"),
            ]
            for aula, key_path, (section, key), expected in cases:
                with self.subTest(key_path):
                    config, warnings = explain_video.load_video_config(write_config(root, {"aula": aula}))
                    self.assertEqual(config[section][key], expected)
                    self.assertEqual(len(warnings), 1)
                    self.assertIn(key_path, warnings[0])

    def test_config_applies_valid_values_by_language(self):
        with tempfile.TemporaryDirectory() as tmp:
            aula = {
                "video": {"engine": "hyperframes", "resolution": 720, "chrome": "system"},
                "tts": {"provider": "kokoro", "voices": {"en": "am_adam"}, "pronunciations": {"pt-BR": {"deploy": "diplói"}}},
                "llm": {"provider": None},
            }
            config, warnings = explain_video.load_video_config(write_config(Path(tmp), {"aula": aula}))
            self.assertEqual(warnings, [])
            self.assertEqual(config["video"]["resolution"], 720)
            self.assertEqual(config["video"]["chrome"], "system")
            self.assertEqual(config["tts"]["voices"], {"pt-BR": "pf_dora", "en": "am_adam", "es": "ef_dora"})
            self.assertEqual(config["tts"]["pronunciations"], {"pt-BR": {"deploy": "diplói"}})
            self.assertEqual(explain_video.DEFAULT_CONFIG["tts"]["voices"]["en"], "af_heart")

    def test_config_never_echoes_other_sections(self):
        secret = "SEGREDO-123"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tokens = {"azure_devops": {"hosts": {"x": {"pat": secret}}}}
            contents = [
                ({**tokens, "aula": "invalida"}, True),
                ({**tokens, "aula": {"video": [secret], "tts": {"provider": secret, "voices": {"en": 3}}, "llm": {"provider": secret}}}, True),
                ('{"azure_devops": {"pat": "' + secret + '"}, "aula": ', True),
                (tokens, False),
            ]
            files = []
            for number, (content, warns) in enumerate(contents):
                (root / str(number)).mkdir()
                files.append((write_config(root / str(number), content), warns))
            tools_home = root / "dados"
            for path, warns in files:
                with self.subTest(path):
                    config, warnings = explain_video.load_video_config(path)
                    self.assertEqual(bool(warnings), warns)
                    self.assertNotIn(secret, json.dumps(config))
                    for warning in warnings:
                        self.assertNotIn(secret, warning)
                    for argv in (["check", "--json", "--config", path], ["check", "--config", path], ["install", "--plan", "--config", path]):
                        out, err = io.StringIO(), io.StringIO()
                        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(tools_home)}), \
                                mock.patch.object(explain_video, "run_command", FakeRunner()), \
                                mock.patch.object(explain_video.shutil, "which", fake_which(SYSTEM_PATHS)), \
                                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                            explain_video.main(argv)
                        self.assertNotIn(secret, out.getvalue())
                        self.assertNotIn(secret, err.getvalue())


class TestEnvironment(unittest.TestCase):
    def test_tools_dir_follows_xdg(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": "relativo/dados"}):
                self.assertEqual(explain_video.tools_dir(), Path.home() / ".local" / "share" / "mazer-ai-plugin" / "video")
                self.assertEqual(explain_render.document_data_dir(), Path.home() / ".local" / "share" / "mazer-ai-plugin" / "mazer-explain")
            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": tmp}):
                self.assertEqual(explain_render.data_root(), Path(tmp))
                self.assertEqual(explain_video.tools_dir(), Path(tmp) / "mazer-ai-plugin" / "video")
                self.assertEqual(explain_render.document_data_dir(), Path(tmp) / "mazer-ai-plugin" / "mazer-explain")

    def test_pinned_and_hyperframes_env(self):
        self.assertEqual(explain_video.PINNED, {"kokoro-onnx": "0.6.1", "onnxruntime": "1.31.1", "soundfile": "0.14.0", "numpy": "2.5.4"})
        for key in ("HYPERFRAMES_NO_TELEMETRY", "DO_NOT_TRACK", "HYPERFRAMES_NO_UPDATE_CHECK", "HYPERFRAMES_SKIP_SKILLS",
                    "HYPERFRAMES_NO_AUTO_INSTALL", "HYPERFRAMES_AGENT", "HYPERFRAMES_NO_OPTIONAL_INSTALL", "HYPERFRAMES_NO_PREVIEW_DISCOVERY"):
            self.assertEqual(explain_video.HF_ENV[key], "1")
        env = explain_video.hf_env(Path("/dados/mazer-ai-plugin/video"))
        self.assertEqual(env["HYPERFRAMES_CACHE_DIR"], str(Path("/dados/mazer-ai-plugin/video/hyperframes-cache")))
        self.assertTrue(set(explain_video.HF_ENV.items()) <= set(env.items()))
        self.assertFalse(any(key in env for key in ("HYPERFRAMES_FFMPEG_PATH", "HYPERFRAMES_FFPROBE_PATH", "HYPERFRAMES_HISTORY_ROOT")))
        self.assertFalse((Path(explain_video.__file__).resolve().parent.parent / "video" / "requirements-ffmpeg.txt").exists())

    def test_environment_reports_missing_with_system_hints(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = Path(tmp) / ODD_DIR / "video"
            make_ready_tools(tools)
            without_node = {key: value for key, value in SYSTEM_PATHS.items() if key != "node"}
            report = check(tools, paths=without_node)
            missing = {item["name"]: item for item in report["missing_system"]}
            self.assertFalse(report["ready"])
            self.assertEqual(missing["node"]["hint"], APT_HINT)

            missing = {item["name"] for item in check(tools, runner=FakeRunner(node="v20.11.0"))["missing_system"]}
            self.assertEqual(missing, {"node"})

            without_ffprobe = {key: value for key, value in SYSTEM_PATHS.items() if key != "ffprobe"}
            missing = {item["name"] for item in check(tools, paths=without_ffprobe)["missing_system"]}
            self.assertEqual(missing, {"ffprobe"})

            missing = {item["name"] for item in check(tools, runner=FakeRunner(venv_ok=False))["missing_system"]}
            self.assertEqual(missing, {"python"})
            with_uv = {**SYSTEM_PATHS, "uv": "/usr/bin/uv"}
            self.assertEqual(check(tools, runner=FakeRunner(venv_ok=False), paths=with_uv)["missing_system"], [])

            hints = {"darwin": "brew install python node ffmpeg", "win32": "winget install Python.Python.3.12 OpenJS.NodeJS.LTS Gyan.FFmpeg"}
            without_ffmpeg = {key: value for key, value in SYSTEM_PATHS.items() if key != "ffmpeg"}
            for platform, hint in hints.items():
                with self.subTest(platform):
                    runner = FakeRunner()
                    report = check(tools, platform=platform, runner=runner, paths=without_ffmpeg, os_release="")
                    missing = {item["name"]: item for item in report["missing_system"]}
                    self.assertEqual(missing["ffmpeg"]["hint"], hint)
                    self.assertEqual(report["network_block"], "none")
                    self.assertTrue(any("bloqueio de rede" in warning for warning in report["warnings"]))
                    self.assertFalse(any(Path(args[0]).name == "unshare" for args, _, _ in runner.calls))

            report = check(tools, runner=FakeRunner(unshare=1))
            self.assertEqual(report["network_block"], "none")
            self.assertTrue(any("bloqueio de rede" in warning for warning in report["warnings"]))

    def test_system_hint_by_distribution(self):
        hint = explain_video.system_hint
        self.assertTrue(APT_HINT.startswith("sudo apt install python3-venv ffmpeg;"))
        self.assertNotIn("nodejs", APT_HINT.split(";")[0])
        self.assertIn("Node 22", APT_HINT)
        self.assertIn("nodejs.org", APT_HINT)
        self.assertIn("NodeSource", APT_HINT)
        self.assertEqual(hint("linux", 'ID=linuxmint\nID_LIKE="ubuntu debian"\n'), APT_HINT)
        self.assertEqual(hint("linux", "ID=debian\n"), APT_HINT)
        self.assertEqual(hint("linux", "ID=fedora\n"), "sudo dnf install python3 nodejs ffmpeg")
        self.assertEqual(hint("linux", "ID=manjaro\nID_LIKE=arch\n"), "sudo pacman -S python nodejs npm ffmpeg")
        self.assertNotIn("sudo", hint("linux", "ID=gentoo\n"))

    def test_environment_finds_node_through_nvm(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = Path(tmp) / "video"
            make_ready_tools(tools)
            nvm = make_nvm(Path(tmp) / ODD_DIR / ".nvm", ["v20.11.0", "v22.12.0", "v24.11.0"])
            v24 = nvm_node(nvm, "v24.11.0")
            versions = {SYSTEM_PATHS["node"]: "v18.19.1", nvm_node(nvm, "v22.12.0"): "v22.12.0", v24: "v24.11.0", nvm_node(nvm, "v20.11.0"): "v20.11.0"}
            without_node = {key: value for key, value in SYSTEM_PATHS.items() if key not in ("node", "npm")}
            for label, paths in (("sem node no PATH", without_node), ("node antigo no PATH", SYSTEM_PATHS)):
                with self.subTest(label):
                    runner = FakeRunner(node_versions=versions)
                    report = check(tools, runner=runner, paths=paths, nvm_dir=nvm)
                    self.assertEqual(report["node"], {"path": v24, "source": "nvm", "version": "24.11.0"})
                    self.assertEqual(report["programs"]["npm"], str(Path(v24).parent / "npm"))
                    self.assertNotIn("node", {item["name"] for item in report["missing_system"]})
                    self.assertEqual(report["versions"]["node"], "24.11.0")
                    self.assertFalse(any(args[0] == nvm_node(nvm, "v20.11.0") for args, _, _ in runner.calls))
                    self.assertFalse(any(Path(args[0]).name == "nvm" for args, _, _ in runner.calls))

            report = check(tools, runner=FakeRunner(node_versions=versions), paths=SYSTEM_PATHS)
            self.assertEqual(report["node"]["source"], None)

            only_20 = make_nvm(Path(tmp) / "só v20", ["v20.11.0"])
            report = check(tools, runner=FakeRunner(node="v20.11.0"), paths=without_node, nvm_dir=only_20)
            missing = {item["name"]: item for item in report["missing_system"]}
            self.assertEqual(missing["node"]["hint"], explain_video.NVM_INSTALL_HINT)
            self.assertIn("nvm install 22", missing["node"]["hint"])

            silent = make_nvm(Path(tmp) / "v24 mudo", ["v24.11.0"])
            report = check(tools, runner=FakeRunner(node_versions={nvm_node(silent, "v24.11.0"): None}), paths=without_node, nvm_dir=silent)
            missing = {item["name"]: item for item in report["missing_system"]}
            self.assertEqual(missing["node"]["hint"], explain_video.NVM_USE_HINT)
            self.assertIn("nvm use node", missing["node"]["hint"])

            report = check(tools, platform="win32", runner=FakeRunner(node_versions=versions), paths=without_node, nvm_dir=nvm, os_release="")
            missing = {item["name"]: item for item in report["missing_system"]}
            self.assertEqual(missing["node"]["hint"], explain_video.SYSTEM_HINTS["windows"])

    def test_probes_run_from_a_neutral_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            absent = Path(tmp) / "nao-existe" / "video"
            runner = FakeRunner(venv_ok=True)
            check(absent, runner=runner)
            self.assertTrue(runner.calls)
            self.assertEqual({Path(kwargs["cwd"]) for _, _, kwargs in runner.calls}, {Path.home()})

            tools = Path(tmp) / ODD_DIR / "video"
            make_ready_tools(tools)
            runner = FakeRunner()
            check(tools, runner=runner)
            self.assertEqual({Path(kwargs["cwd"]) for _, _, kwargs in runner.calls}, {tools})

            runner = FakeRunner()
            explain_video.hardware_profile(
                "linux", runner, fake_which(SYSTEM_PATHS), tools=tools, root=Path(tmp), cpu_count=lambda: 4, disk_usage=big_disk,
                machine="x86_64", environ={"PATH": os.environ.get("PATH", ""), "NVM_DIR": NO_NVM},
            )
            self.assertTrue(any("-c:v" in args for args, _, _ in runner.calls))
            self.assertEqual({Path(kwargs["cwd"]) for _, _, kwargs in runner.calls}, {tools})

    def test_environment_ready_with_everything_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = Path(tmp) / ODD_DIR / "video"
            make_ready_tools(tools)
            runner = FakeRunner()
            with mock.patch.object(explain_video, "MODEL_FILES", FAKE_MODELS), mock.patch.object(explain_video, "SYSTEM_BIN_DIRS", ()):
                report = check(tools, runner=runner)
            self.assertTrue(report["ready"], report)
            self.assertEqual(report["missing_system"], [])
            self.assertEqual(report["missing_tools"], [])
            self.assertEqual(report["chrome"], "bundled")
            self.assertTrue(report["chrome_path"].endswith("chrome-headless-shell"))
            self.assertEqual(report["network_block"], "unshare")
            self.assertEqual(report["warnings"], [])
            unshare = [call for call in runner.calls if Path(call[0][0]).name == "unshare"]
            self.assertEqual(unshare[0][0], [
                SYSTEM_PATHS["unshare"], "-rn", SYSTEM_PATHS["sh"], "-c", explain_video.NETNS_SCRIPT, "sh", SYSTEM_PATHS["ip"],
                SYSTEM_PATHS["sh"], "-c", "exit 0",
            ])
            self.assertEqual({name: report["programs"][name] for name in ("unshare", "sh", "ip")}, {name: SYSTEM_PATHS[name] for name in ("unshare", "sh", "ip")})

            system_config = {**explain_video.DEFAULT_CONFIG, "video": {"engine": "hyperframes", "resolution": 1080, "chrome": "system"}}
            with mock.patch.object(explain_video, "MODEL_FILES", FAKE_MODELS):
                report = check(tools, paths={**SYSTEM_PATHS, "google-chrome": "/usr/bin/google-chrome"}, config=system_config)
            self.assertEqual((report["chrome"], report["chrome_path"]), ("system", "/usr/bin/google-chrome"))
            self.assertTrue(report["ready"])

    def test_environment_flags_wrong_versions_and_models(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = Path(tmp) / "video"
            make_ready_tools(tools)
            (tools / "models" / "voices-v1.0.bin").write_bytes(b"vozes trocadas")
            package = tools / "node" / "node_modules" / "hyperframes" / "package.json"
            package.write_text(json.dumps({"version": "0.9.8"}), encoding="utf-8")
            packages = {**explain_video.PINNED, "numpy": "2.5.3"}
            with mock.patch.object(explain_video, "MODEL_FILES", FAKE_MODELS):
                report = check(tools, runner=FakeRunner(packages=packages))
            self.assertEqual({item["name"] for item in report["missing_tools"]}, {"python-env", "node-packages", "voices-v1.0.bin"})
            self.assertFalse(report["ready"])


class TestInstall(unittest.TestCase):
    def test_install_plan_lists_name_origin_and_size_and_downloads_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = Path(tmp) / ODD_DIR / "video"
            runner = FakeRunner()
            with mock.patch("urllib.request.urlopen", side_effect=AssertionError("rede")):
                report = check(tools, runner=runner)
                plan = explain_video.install_plan(report, with_chrome=True)
            names = [item["name"] for item in plan]
            self.assertEqual(names, ["python-env", "node-packages", "kokoro-v1.0.fp16.onnx", "voices-v1.0.bin", "chrome-headless-shell"])
            sizes = {item["name"]: (item["size_bytes"], item["approximate"]) for item in plan}
            self.assertEqual(sizes["kokoro-v1.0.fp16.onnx"], (177464787, False))
            self.assertEqual(sizes["voices-v1.0.bin"], (28214398, False))
            self.assertEqual(sizes["python-env"], (153_000_000, True))
            self.assertEqual(sizes["node-packages"], (121_000_000, True))
            self.assertEqual(sizes["chrome-headless-shell"], (261_000_000, True))
            for item in plan:
                self.assertTrue(item["origin"])
            self.assertTrue(plan[2]["origin"].startswith(explain_video.MODEL_BASE_URL))
            self.assertNotIn("chrome-headless-shell", [item["name"] for item in explain_video.install_plan(report, with_chrome=False)])
            for args, _, _ in runner.calls:
                self.assertTrue(Path(args[0]).name in ("node", "unshare") or args[1:3] == ["-I", "-c"], args)
                self.assertFalse({"ci", "install", "venv", "ensure", "pip"} & set(args), args)

            out = io.StringIO()
            cli_runner = FakeRunner()
            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(Path(tmp) / ODD_DIR)}), \
                    mock.patch.object(explain_video, "run_command", cli_runner), \
                    mock.patch.object(explain_video.shutil, "which", fake_which(SYSTEM_PATHS)), \
                    mock.patch("urllib.request.urlopen", side_effect=AssertionError("rede")), \
                    contextlib.redirect_stdout(out):
                code = explain_video.main(["install", "--plan", "--with-chrome", "--config", str(Path(tmp) / "nao-existe.json")])
            self.assertEqual(code, 0)
            listed = json.loads(out.getvalue())
            self.assertEqual([item["name"] for item in listed["items"]], names)
            self.assertEqual(listed["total_bytes"], sum(item["size_bytes"] for item in plan))
            self.assertFalse((Path(tmp) / ODD_DIR / "mazer-ai-plugin" / "video").exists())
            for args, _, _ in cli_runner.calls:
                self.assertFalse({"ci", "install", "venv", "ensure", "pip"} & set(args), args)

    def test_install_rejects_a_model_with_the_wrong_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            served = Path(tmp) / ODD_DIR / "servidor"
            served.mkdir(parents=True)
            right = FAKE_MODEL_CONTENT["voices-v1.0.bin"]
            (served / "voices-v1.0.bin").write_bytes(b"x" * len(right))
            tools = Path(tmp) / ODD_DIR / "video"
            plan = [{"name": "voices-v1.0.bin", "kind": "model", "origin": "teste", "size_bytes": len(right), "approximate": False}]
            base_url = served.as_uri() + "/"
            with mock.patch.object(explain_video, "MODEL_FILES", FAKE_MODELS), contextlib.redirect_stderr(io.StringIO()):
                errors = explain_video.install(plan, tools, FakeRunner(), base_url=base_url)
                self.assertEqual(len(errors), 1)
                self.assertIn("voices-v1.0.bin", errors[0])
                self.assertEqual(list((tools / "models").iterdir()), [])

                (served / "voices-v1.0.bin").write_bytes(right)
                errors = explain_video.install(plan, tools, FakeRunner(), base_url=base_url)
            self.assertEqual(errors, [])
            self.assertEqual((tools / "models" / "voices-v1.0.bin").read_bytes(), right)
            self.assertEqual([path.name for path in (tools / "models").iterdir()], ["voices-v1.0.bin"])

    def test_install_uses_ignore_scripts_and_no_sudo(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = Path(tmp) / ODD_DIR / "video"
            for paths, uv in ((SYSTEM_PATHS, False), ({**SYSTEM_PATHS, "uv": "/usr/bin/uv"}, True)):
                with self.subTest(uv=uv):
                    report = check(tools, paths=paths)
                    plan = [item for item in explain_video.install_plan(report, with_chrome=True) if item["kind"] != "model"]
                    runner = FakeRunner()
                    with contextlib.redirect_stderr(io.StringIO()):
                        errors = explain_video.install(plan, tools, runner)
                    self.assertEqual(errors, [])
                    commands = [args for args, _, _ in runner.calls]
                    node_bin = str(Path(SYSTEM_PATHS["node"]).parent)
                    for args, _, kwargs in runner.calls:
                        self.assertNotIn("sudo", args)
                        self.assertFalse({"apt", "apt-get", "dnf", "pacman", "brew", "winget"} & {Path(arg).name for arg in args})
                        self.assertTrue(all(isinstance(arg, str) for arg in args))
                        self.assertIn("cwd", kwargs, args)
                        self.assertTrue(Path(kwargs["cwd"]) in (tools, tools / "node"), args)
                        if Path(args[0]).name == "uv":
                            self.assertIn("--no-config", args)
                        if "-m" in args:
                            self.assertEqual(args[1], "-I", args)
                    npm = [(args, kwargs) for args, _, kwargs in runner.calls if Path(args[0]).name == "npm"]
                    self.assertEqual(npm[0][0], [SYSTEM_PATHS["npm"], "ci", "--ignore-scripts", "--no-audit", "--no-fund"])
                    self.assertEqual(Path(npm[0][1]["cwd"]), tools / "node")
                    self.assertEqual(npm[0][1]["env"]["PATH"].split(os.pathsep)[0], node_bin)
                    for name in ("package.json", "package-lock.json"):
                        self.assertTrue((tools / "node" / name).is_file())
                    ensure = [(args, kwargs) for args, _, kwargs in runner.calls if args[1:] == ["browser", "ensure"]]
                    self.assertEqual(Path(ensure[0][0][0]), tools / "node" / "node_modules" / ".bin" / "hyperframes")
                    self.assertEqual(Path(ensure[0][1]["cwd"]), tools)
                    self.assertTrue(set(explain_video.hf_env(tools).items()) <= set(ensure[0][1]["env"].items()))
                    self.assertEqual(ensure[0][1]["env"]["PATH"].split(os.pathsep)[0], node_bin)
                    self.assertLess(commands.index(npm[0][0]), commands.index(ensure[0][0]))
                    requirements = str(Path(explain_video.__file__).resolve().parent.parent / "video" / "requirements.txt")
                    venv_python = str(tools / "env" / "bin" / "python")
                    if uv:
                        self.assertEqual(commands[0], ["/usr/bin/uv", "venv", "--no-config", "--python", sys.executable, str(tools / "env")])
                        self.assertEqual(commands[1], ["/usr/bin/uv", "pip", "install", "--no-config", "--python", venv_python, "-r", requirements])
                    else:
                        self.assertEqual(commands[0], [sys.executable, "-I", "-m", "venv", str(tools / "env")])
                        self.assertEqual(commands[1][:6], [venv_python, "-I", "-m", "pip", "install", "--no-input"])
                        self.assertEqual(commands[1][-2:], ["-r", requirements])
                    self.assertEqual({Path(kwargs["cwd"]) for args, _, kwargs in runner.calls if args[0] in (sys.executable, venv_python, "/usr/bin/uv")}, {tools})

    def test_install_runs_npm_and_chrome_with_the_nvm_node_first_in_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = Path(tmp) / "video"
            nvm = make_nvm(Path(tmp) / ODD_DIR / ".nvm", ["v24.11.0"])
            node = nvm_node(nvm, "v24.11.0")
            without_node = {key: value for key, value in SYSTEM_PATHS.items() if key not in ("node", "npm")}
            report = check(tools, paths=without_node, nvm_dir=nvm, runner=FakeRunner(node_versions={node: "v24.11.0"}))
            plan = [item for item in explain_video.install_plan(report, with_chrome=True) if item["kind"] != "model"]
            runner = FakeRunner()
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(explain_video.install(plan, tools, runner), [])
            npm = [(args, kwargs) for args, _, kwargs in runner.calls if args[1:2] == ["ci"]][0]
            ensure = [(args, kwargs) for args, _, kwargs in runner.calls if args[1:] == ["browser", "ensure"]][0]
            self.assertEqual(npm[0][0], str(Path(node).parent / "npm"))
            for _, kwargs in (npm, ensure):
                self.assertEqual(kwargs["env"]["PATH"].split(os.pathsep)[0], str(Path(node).parent))
            self.assertEqual(ensure[1]["env"]["HYPERFRAMES_CACHE_DIR"], str(tools / "hyperframes-cache"))

    def test_node_env_puts_the_node_folder_first(self):
        env = explain_video.node_env("/opt/node @x/bin/node", {"PATH": os.pathsep.join(["/usr/bin", "/bin"])})
        self.assertEqual(env, {"PATH": os.pathsep.join(["/opt/node @x/bin", "/usr/bin", "/bin"])})
        self.assertEqual(explain_video.node_env("/opt/n/bin/node", {}), {"PATH": "/opt/n/bin"})

    def test_install_skips_items_blocked_by_the_system(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = Path(tmp) / "video"
            lonely = Path(tmp) / "só node" / "bin"
            lonely.mkdir(parents=True)
            (lonely / "node").write_text("", encoding="utf-8")
            without_npm = {**{key: value for key, value in SYSTEM_PATHS.items() if key != "npm"}, "node": str(lonely / "node")}
            report = check(tools, paths=without_npm)
            self.assertIn("npm", {item["name"] for item in report["missing_system"]})
            plan = [item for item in explain_video.install_plan(report, with_chrome=True) if item["kind"] != "model"]
            runner = FakeRunner()
            with contextlib.redirect_stderr(io.StringIO()):
                errors = explain_video.install(plan, tools, runner)
            self.assertEqual(len(errors), 2)
            self.assertTrue(any("node-packages" in error and "npm" in error for error in errors))
            self.assertFalse(any(args[1:] == ["browser", "ensure"] for args, _, _ in runner.calls))


class TestProfile(unittest.TestCase):
    def fake_root(self, base):
        (base / "proc").mkdir(parents=True)
        (base / "proc" / "meminfo").write_text("MemTotal:       25165824 kB\nMemFree: 1 kB\nMemAvailable:   25165824 kB\n", encoding="utf-8")
        (base / "proc" / "cpuinfo").write_text("processor\t: 0\nmodel name\t: CPU de Teste 3000\n", encoding="utf-8")
        for card, vendor in (("card0", "0x10de"), ("card1", "0x1002")):
            (base / "sys" / "class" / "drm" / card / "device").mkdir(parents=True)
            (base / "sys" / "class" / "drm" / card / "device" / "vendor").write_text(vendor + "\n", encoding="utf-8")
        (base / "sys" / "class" / "drm" / "card1-DP-1").mkdir()
        return base

    def profile(self, tmp, runner, platform="linux"):
        tools = Path(tmp) / ODD_DIR / "video"
        make_ready_tools(tools)
        with mock.patch.object(explain_video, "MODEL_FILES", FAKE_MODELS):
            return explain_video.hardware_profile(
                platform, runner, fake_which(SYSTEM_PATHS), tools=tools, root=self.fake_root(Path(tmp) / "raiz"),
                cpu_count=lambda: 16, disk_usage=big_disk, machine="x86_64",
            ), tools

    def test_capture_workers(self):
        self.assertEqual(explain_video.capture_workers(16, 24), 6)
        self.assertEqual(explain_video.capture_workers(2, 0.4), 1)
        self.assertEqual(explain_video.capture_workers(8, 1.2), 2)

    def test_encoder_listed_but_failing_is_not_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = FakeRunner(failing_encoders=("h264_nvenc",))
            profile, _ = self.profile(tmp, runner)
            self.assertFalse(profile["encoders"]["h264_nvenc"])
            self.assertTrue(profile["encoders"]["libx264"])
            self.assertEqual(set(profile["encoders"]), {"libx264", "h264_nvenc", "h264_vaapi", "h264_qsv", "h264_videotoolbox", "h264_amf"})
            nvenc = [call for call in runner.calls if "h264_nvenc" in call[0]][0]
            self.assertEqual(nvenc[0], [SYSTEM_PATHS["ffmpeg"], "-f", "lavfi", "-i", "testsrc=duration=1:size=320x240:rate=30", "-c:v", "h264_nvenc", "-f", "null", "-"])
            self.assertEqual(nvenc[1], 20)

    def test_profile_records_hardware_and_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile, tools = self.profile(tmp, FakeRunner())
            self.assertEqual((profile["system"], profile["arch"], profile["cores"]), ("linux", "x86_64", 16))
            self.assertEqual(profile["cpu"], "CPU de Teste 3000")
            self.assertEqual(profile["memory_gb"], 24)
            self.assertEqual(profile["gpus"], ["NVIDIA", "AMD"])
            self.assertEqual(profile["capture_workers"], 6)
            self.assertEqual(profile["render_factor"], 0.35)
            self.assertEqual(profile["voice_rates"], {})
            self.assertEqual(profile["onnxruntime_providers"], ["CPUExecutionProvider"])
            self.assertEqual(profile["ffmpeg"], {"origin": "system", "path": SYSTEM_PATHS["ffmpeg"]})
            self.assertEqual(profile["ffprobe"], {"origin": "system", "path": SYSTEM_PATHS["ffprobe"]})
            self.assertEqual(profile["node"], {"path": SYSTEM_PATHS["node"], "source": "path"})
            self.assertEqual(profile["chrome"]["kind"], "bundled")
            self.assertEqual(profile["versions"]["hyperframes"], "0.9.9")
            self.assertEqual(profile["versions"]["node"], "24.11.0")
            self.assertEqual(profile["versions"]["numpy"], "2.5.4")
            self.assertEqual(profile["free_bytes"], 400 * 10**9)
            self.assertIsNone(explain_video.load_profile(tools))
            explain_video.save_profile(tools, profile)
            self.assertEqual(explain_video.load_profile(tools), profile)
            self.assertTrue((tools / "perfil.json").is_file())

    def test_memory_probe_by_system(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = FakeRunner(outputs={"hw.memsize": (0, "17179869184\n", "")})
            profile, _ = self.profile(tmp, runner, platform="darwin")
            self.assertEqual(profile["memory_gb"], 16)
            sysctl = [args for args, _, _ in runner.calls if "hw.memsize" in args][0]
            self.assertEqual(sysctl[1:], ["-n", "hw.memsize"])
        with tempfile.TemporaryDirectory() as tmp:
            command = "(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory"
            runner = FakeRunner(outputs={command: (0, "34359738368\r\n", "")})
            paths = {**SYSTEM_PATHS, "powershell": "/usr/bin/powershell"}
            tools = Path(tmp) / "video"
            profile = explain_video.hardware_profile("win32", runner, fake_which(paths), tools=tools, root=Path(tmp), cpu_count=lambda: 8, disk_usage=big_disk, machine="AMD64")
            self.assertEqual(profile["memory_gb"], 32)
            powershell = [args for args, _, _ in runner.calls if command in args][0]
            self.assertEqual(powershell[-2:], ["-Command", command])

    def test_profile_is_stale_when_hardware_or_versions_change(self):
        current = {"system": "linux", "arch": "x86_64", "cores": 16, "memory_gb": 60,
                   "versions": {"node": "24.11.0", "hyperframes": "0.9.9"}, "chrome": {"kind": "bundled", "path": "/c"}}
        profile = {"schema_version": 1, **current, "voice_rates": {"pf_dora": 200.0}, "render_factor": 0.4}
        self.assertFalse(explain_video.profile_is_stale(profile, current))
        self.assertTrue(explain_video.profile_is_stale(None, current))
        changes = {"system": "darwin", "arch": "arm64", "cores": 8, "memory_gb": 32,
                   "versions": {"node": "24.12.0", "hyperframes": "0.9.9"}}
        for key, value in changes.items():
            with self.subTest(key):
                self.assertTrue(explain_video.profile_is_stale(profile, {**current, key: value}))

    def test_profile_command_reuses_or_refreshes(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / ODD_DIR
            tools = home / "mazer-ai-plugin" / "video"
            make_ready_tools(tools)
            runner = FakeRunner()
            environment = mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(home)})
            with environment, mock.patch.object(explain_video, "run_command", runner), \
                    mock.patch.object(explain_video.shutil, "which", fake_which(SYSTEM_PATHS)), \
                    mock.patch.object(explain_video, "MODEL_FILES", FAKE_MODELS):
                for argv, expected_encodes in ((["profile"], 6), (["profile"], 0), (["profile", "--refresh"], 6)):
                    before = len([call for call in runner.calls if "-c:v" in call[0]])
                    with contextlib.redirect_stdout(io.StringIO()) as out:
                        self.assertEqual(explain_video.main(argv + ["--config", str(home / "nao-existe.json")]), 0)
                    encodes = len([call for call in runner.calls if "-c:v" in call[0]]) - before
                    self.assertEqual(json.loads(out.getvalue())["system"], sys.platform)
                    self.assertEqual(encodes, expected_encodes, argv)
            self.assertTrue((tools / "perfil.json").is_file())


FAKE_WAV_RATE = 1000
PLUGIN_TERMS = {
    "cache", "deploy", "fallback", "commit", "merge", "branch", "pull request", "token",
    "login", "logout", "backend", "frontend", "framework", "endpoint", "webhook",
}
LOUDNORM_STDERR = (
    "[Parsed_loudnorm_0 @ 0x5555] \n{\n"
    '\t"input_i" : "-27.10",\n\t"input_tp" : "-8.20",\n\t"input_lra" : "3.40",\n\t"input_thresh" : "-37.50",\n'
    '\t"output_i" : "-16.02",\n\t"output_tp" : "-1.50",\n\t"output_lra" : "2.10",\n\t"output_thresh" : "-26.40",\n'
    '\t"normalization_type" : "linear",\n\t"target_offset" : "0.02"\n}\n'
)


def write_wav(path, seconds, rate=FAKE_WAV_RATE):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\0\0" * round(seconds * rate))


class VoiceRunner(FakeRunner):
    """FakeRunner com o worker da voz e as duas passadas do loudnorm simulados; registra as frases sintetizadas."""

    def __init__(self, durations=None, wpm=200.0, **kwargs):
        super().__init__(**kwargs)
        self.durations = durations or {}
        self.wpm = wpm
        self.phonemized = {}
        self.synthesized = []
        self.rates = []

    def __call__(self, args, timeout, **kwargs):
        args = list(args)
        if len(args) > 3 and Path(args[2]).name == "explain_tts.py":
            self.calls.append((args, timeout, kwargs))
            command = args[3]
            if command in self.outputs:
                return self.outputs[command]
            options = dict(zip(args[4::2], args[5::2]))
            if command == "rate":
                self.rates.append(options)
                return (0, json.dumps({"voice": options["--voice"], "wpm": self.wpm, "words": 60, "duration_s": 18.0}) + "\n", "")
            jobs = json.loads(Path(options["--jobs"]).read_text(encoding="utf-8"))["jobs"]
            results = []
            for job in jobs:
                if command == "phonemize":
                    self.phonemized[job["id"]] = job["text"]
                    results.append({"id": job["id"], "phonemes": "ˈ" + job["text"].lower()})
                else:
                    self.synthesized.append(job["id"])
                    seconds = self.durations.get(job["id"], 2.0)
                    write_wav(job["out"], seconds)
                    results.append({"id": job["id"], "out": job["out"], "duration_s": seconds})
            Path(options["--out"]).write_text(json.dumps({"results": results}), encoding="utf-8")
            return (0, "", "")
        if Path(args[0]).name == "ffmpeg" and "-af" in args:
            self.calls.append((args, timeout, kwargs))
            if args[-1] == "-":
                return (0, "", LOUDNORM_STDERR)
            shutil.copyfile(args[args.index("-i") + 1], args[-1])
            return (0, "", "")
        return super().__call__(args, timeout, **kwargs)


def voice_script(texts=None, pronunciations=None, target_minutes=1):
    script = make_script()
    script.update({"schema_version": 1, "lang": "pt-BR", "mode": "with_page", "target_minutes": target_minutes, "pronunciations": pronunciations or []})
    for scene in script["scenes"]:
        for beat in scene["beats"]:
            beat["text"] = (texts or {}).get(f"{scene['id']}/{beat['id']}", beat["text"])
    return script


def voice_tools(home, rates=None):
    """Pasta de ferramentas falsa e pronta em <home>/mazer-ai-plugin/video; com rates, grava um perfil com esse ritmo."""
    tools = home / "mazer-ai-plugin" / "video"
    make_ready_tools(tools)
    if rates is not None:
        explain_video.save_profile(tools, {"schema_version": 1, "voice_rates": rates, "ffmpeg": {"origin": "system", "path": SYSTEM_PATHS["ffmpeg"]}})
    return tools


def run_voice(script, work, tools, runner, config=None):
    with mock.patch.object(explain_video, "MODEL_FILES", FAKE_MODELS):
        return explain_video.make_voice(script, work, config or explain_video.DEFAULT_CONFIG, tools, runner, fake_which(SYSTEM_PATHS), platform="linux")


def voice_cli(script, work, home, runner):
    """Roda explain_video.py voice com o Runner dado e a pasta de ferramentas em <home>; devolve (código, stdout, stderr)."""
    script_file = work.parent / "roteiro @x.json"
    script_file.parent.mkdir(parents=True, exist_ok=True)
    script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(home)}), \
            mock.patch.object(explain_video, "run_command", runner), \
            mock.patch.object(explain_video.shutil, "which", fake_which(SYSTEM_PATHS)), \
            mock.patch.object(explain_video, "MODEL_FILES", FAKE_MODELS), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = explain_video.main(["voice", "--script", str(script_file), "--work", str(work), "--config", str(home / "nao-existe.json")])
    return code, out.getvalue(), err.getvalue()


def wav_seconds(path):
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / handle.getframerate()


class TestVoice(unittest.TestCase):
    def test_speech_speed_is_clamped(self):
        self.assertEqual(explain_video.SPEECH_WPM, {"technical": 180, "mixed": 170, "other": 170, "non_technical": 158, "expert": 180})
        self.assertEqual(explain_video.PAUSE_FACTOR, {"technical": 1.0, "mixed": 1.2, "other": 1.2, "non_technical": 1.4, "expert": 0.8})
        self.assertEqual(set(explain_video.SPEECH_WPM), set(explain_video.PAUSE_FACTOR))
        self.assertEqual(explain_video.KOKORO_LANG, {"pt-BR": "pt-br", "en": "en-us", "es": "es"})
        self.assertEqual(explain_video.speech_speed("technical", 200.0), 0.9)
        self.assertEqual(explain_video.speech_speed("technical", 170.0), 1.0)
        self.assertEqual(explain_video.speech_speed("non_technical", 165.0), 0.958)

    def test_pronunciation_precedence(self):
        plugin = {"pt-BR": {"deploy": "do plugin", "cache": "quéchi"}, "es": {"deploy": "en español"}}
        config = {"tts": {"pronunciations": {"pt-BR": {"Deploy": "da configuração", "merge": "mérdji"}}}}
        script = {"pronunciations": [{"word": "DEPLOY", "respelling": "do roteiro"}]}
        mapping = explain_video.pronunciation_map("pt-BR", script, config, plugin)
        self.assertEqual(mapping["deploy"], "do roteiro")
        self.assertEqual((mapping["cache"], mapping["merge"]), ("quéchi", "mérdji"))
        self.assertEqual(explain_video.pronunciation_map("pt-BR", {"pronunciations": []}, config, plugin)["deploy"], "da configuração")
        self.assertEqual(explain_video.pronunciation_map("pt-BR", {"pronunciations": []}, explain_video.DEFAULT_CONFIG, plugin)["deploy"], "do plugin")
        self.assertEqual(explain_video.pronunciation_map("es", {"pronunciations": []}, config, plugin), {"deploy": "en español"})

    def test_apply_pronunciations_whole_words(self):
        mapping = {"cache": "quéchi", "pull": "pul", "pull request": "pul riquésti"}
        apply = explain_video.apply_pronunciations
        self.assertEqual(apply("o cache", mapping), "o quéchi")
        self.assertEqual(apply("cachear", mapping), "cachear")
        self.assertEqual(apply("O Cache, e o CACHE.", mapping), "O quéchi, e o quéchi.")
        self.assertEqual(apply("abra um Pull Request hoje", mapping), "abra um pul riquésti hoje")
        self.assertEqual(apply("o pull do dia", mapping), "o pul do dia")
        self.assertEqual(apply("sem troca", {}), "sem troca")

    def test_plugin_lists(self):
        lists = json.loads((explain_video.VIDEO_DIR / "pronunciations.json").read_text(encoding="utf-8"))
        self.assertEqual(set(lists), set(explain_render.LANGS))
        for lang in ("pt-BR", "es"):
            with self.subTest(lang):
                self.assertEqual(set(lists[lang]), PLUGIN_TERMS)
                self.assertTrue(all(isinstance(value, str) and value.strip() for value in lists[lang].values()))
        self.assertEqual(lists["en"], {})
        calibration = json.loads((explain_video.VIDEO_DIR / "calibration.json").read_text(encoding="utf-8"))
        self.assertEqual(set(calibration), set(explain_render.LANGS))
        for lang, text in calibration.items():
            with self.subTest(lang):
                self.assertTrue(50 <= len(explain_scenes.narration_words(text)) <= 70)
                self.assertFalse(any(char.isdigit() for char in text))
                self.assertEqual(explain_video.apply_pronunciations(text, {term: "x" for term in PLUGIN_TERMS}), text)

    def test_cache_key_changes_with_each_input(self):
        key = explain_video.audio_cache_key
        base = key("a" * 64, "pf_dora", 0.9, "ˈfonemas")
        self.assertEqual(base, hashlib.sha256(f"{'a' * 64}|pf_dora|0.900|ˈfonemas".encode("utf-8")).hexdigest())
        changed = [key("b" * 64, "pf_dora", 0.9, "ˈfonemas"), key("a" * 64, "pm_alex", 0.9, "ˈfonemas"),
                   key("a" * 64, "pf_dora", 0.95, "ˈfonemas"), key("a" * 64, "pf_dora", 0.9, "ˈfonema")]
        self.assertEqual(len({base, *changed}), 5)
        self.assertEqual(key("a" * 64, "pf_dora", 0.9000001, "ˈfonemas"), base)

    def test_voice_reuses_cached_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = voice_tools(Path(tmp) / "dados")
            work = Path(tmp) / "trabalho"
            runner = VoiceRunner()
            summary, refused = run_voice(voice_script(), work, tools, runner)
            self.assertFalse(refused)
            self.assertEqual(runner.synthesized, ["abertura/f1", "abertura/f2", "fim/f1"])
            self.assertEqual(len(runner.rates), 1)
            self.assertEqual(runner.rates[0]["--voice"], "pf_dora")
            self.assertEqual(runner.rates[0]["--lang"], "pt-br")
            self.assertEqual(explain_video.load_profile(tools)["voice_rates"], {"pf_dora": 200.0})
            report = json.loads((work / "voices.json").read_text(encoding="utf-8"))
            self.assertEqual((report["voice"], report["speed"], report["model_sha256"]), ("pf_dora", 0.9, FAKE_MODELS[0]["sha256"]))
            self.assertEqual([beat["cached"] for beat in report["beats"]], [False, False, False])
            self.assertEqual(report["beats"][0]["file"], "audio/abertura/f1.wav")
            self.assertEqual(len(list((tools / "cache" / "audio").glob("*.wav"))), 3)

            runner = VoiceRunner()
            run_voice(voice_script(), work, tools, runner)
            self.assertEqual(runner.synthesized, [])
            self.assertEqual(runner.rates, [])
            second = json.loads((work / "voices.json").read_text(encoding="utf-8"))
            self.assertEqual([beat["cached"] for beat in second["beats"]], [True, True, True])
            self.assertEqual([beat["key"] for beat in second["beats"]], [beat["key"] for beat in report["beats"]])

            runner = VoiceRunner()
            run_voice(voice_script({"abertura/f2": "sete oito nove dez onze doze"}), work, tools, runner)
            self.assertEqual(runner.synthesized, ["abertura/f2"])
            third = json.loads((work / "voices.json").read_text(encoding="utf-8"))
            self.assertEqual([beat["cached"] for beat in third["beats"]], [True, False, True])
            for beat in third["beats"]:
                self.assertAlmostEqual(wav_seconds(work / beat["file"]), beat["duration_s"], places=3)

    def test_voice_respells_for_the_voice_and_keeps_the_subtitle(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = voice_tools(Path(tmp) / "dados", rates={"pf_dora": 200.0})
            work = Path(tmp) / "trabalho"
            texts = {"abertura/f1": "O deploy passou pelo Cache e pelo Nimbo sem erro."}
            runner = VoiceRunner()
            run_voice(voice_script(texts, pronunciations=[{"word": "Nimbo", "respelling": "nímbu"}]), work, tools, runner)
            plugin = json.loads((explain_video.VIDEO_DIR / "pronunciations.json").read_text(encoding="utf-8"))["pt-BR"]
            spoken = runner.phonemized["abertura/f1"]
            self.assertIn(plugin["deploy"], spoken)
            self.assertIn(plugin["cache"], spoken)
            self.assertIn("nímbu", spoken)
            self.assertNotIn("deploy", spoken)
            subtitles = (work / "captions.srt").read_text(encoding="utf-8")
            self.assertIn("O deploy passou pelo Cache", subtitles)

    def test_voice_refuses_more_than_six_minutes(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "dados"
            voice_tools(home, rates={"pf_dora": 200.0})
            work = Path(tmp) / "trabalho"
            durations = {"abertura/f1": 120.0, "abertura/f2": 120.0, "fim/f1": 121.0}
            runner = VoiceRunner(durations=durations)
            code, out, err = voice_cli(voice_script(target_minutes=6), work, home, runner)
            self.assertEqual(code, 4)
            self.assertIn("6 minutos", err)
            summary = json.loads(out)
            self.assertGreater(summary["duration_s"], 360)
            self.assertEqual(summary["target_s"], 360)
            self.assertEqual(summary["over"], round(summary["duration_s"] / 360 - 1, 3))
            for name in ("timeline.json", "captions.srt", "captions.vtt"):
                self.assertFalse((work / name).exists(), name)
            report = json.loads((work / "voices.json").read_text(encoding="utf-8"))
            self.assertEqual(sum(beat["duration_s"] for beat in report["beats"]), 361.0)
            self.assertTrue((work / "audio" / "fim" / "f1.wav").is_file())

            runner = VoiceRunner(durations=durations)
            code, _, _ = voice_cli(voice_script(target_minutes=6), work, home, runner)
            self.assertEqual(code, 4)
            self.assertEqual(runner.synthesized, [])

    def test_work_dir_with_spaces_accents_and_at(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / ODD_DIR
            tools = voice_tools(home, rates={"pf_dora": 200.0})
            work = Path(tmp) / ODD_DIR / "trabalho @y"
            (work / "timeline.json").parent.mkdir(parents=True)
            (work / "timeline.json").write_text("{}", encoding="utf-8")
            runner = VoiceRunner()
            code, out, err = voice_cli(voice_script(), work, home, runner)
            self.assertEqual(code, 0, err)
            summary = json.loads(out)
            self.assertEqual(summary["target_s"], 60)
            worker = [args for args, _, _ in runner.calls if len(args) > 3 and Path(args[2]).name == "explain_tts.py"]
            ffmpeg = [args for args, _, _ in runner.calls if Path(args[0]).name == "ffmpeg" and "-af" in args]
            self.assertEqual([args[3] for args in worker], ["phonemize", "synthesize"])
            self.assertEqual(len(ffmpeg), 6)
            for args, _, kwargs in runner.calls:
                self.assertIsInstance(args, list)
                self.assertTrue(all(isinstance(arg, str) for arg in args), args)
                self.assertEqual(Path(kwargs["cwd"]), tools, args)
            for args in worker:
                self.assertEqual(args[:3], [str(explain_video.venv_python(tools, "linux")), "-I", str(explain_video.TTS_WORKER)])
                self.assertTrue(args[args.index("--jobs") + 1].startswith(str(work) + os.sep), args)
                self.assertEqual(args[args.index("--model") + 1], str(tools / "models" / "kokoro-v1.0.fp16.onnx"))
                self.assertEqual(args[args.index("--voices") + 1], str(tools / "models" / "voices-v1.0.bin"))
            for args in ffmpeg:
                self.assertEqual(args[0], SYSTEM_PATHS["ffmpeg"])
                self.assertTrue(args[args.index("-i") + 1].startswith(str(work) + os.sep), args)
            applied = [args for args in ffmpeg if args[-1] != "-"]
            for args in applied:
                self.assertEqual(args[args.index("-ar"):args.index("-ar") + 6], ["-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le"])
                self.assertIn("loudnorm=I=-16:TP=-1.5:LRA=11:linear=true:measured_I=-27.10:", args[args.index("-af") + 1])
                self.assertTrue(args[-1].startswith(str(work) + os.sep), args)
            timeline = json.loads((work / "timeline.json").read_text(encoding="utf-8"))
            report = json.loads((work / "voices.json").read_text(encoding="utf-8"))
            expected = explain_video.build_timeline(voice_script(), {f"{b['scene']}/{b['beat']}": b["duration_s"] for b in report["beats"]})
            self.assertEqual(timeline, expected)
            self.assertEqual(summary["duration_s"], round(timeline["duration_s"], 3))
            for item in timeline["beats"]:
                self.assertTrue((work / item["audio"]).is_file(), item["audio"])
            self.assertIn("Primeira frase da cena de abertura.", (work / "captions.srt").read_text(encoding="utf-8"))
            self.assertTrue((work / "captions.vtt").read_text(encoding="utf-8").startswith("WEBVTT"))
            self.assertEqual(sorted(path.name for path in work.iterdir()), ["audio", "captions.srt", "captions.vtt", "timeline.json", "voices.json"])

    def test_loudnorm_values_need_finite_numbers(self):
        values = explain_video.loudnorm_values(LOUDNORM_STDERR + "[out#0] trailing line\n")
        self.assertEqual(values, {"measured_I": "-27.10", "measured_TP": "-8.20", "measured_LRA": "3.40", "measured_thresh": "-37.50", "offset": "0.02"})
        self.assertIsNone(explain_video.loudnorm_values(LOUDNORM_STDERR.replace('"-27.10"', '"-inf"')))
        self.assertIsNone(explain_video.loudnorm_values("sem medida"))

    def test_voice_failure_leaves_no_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = voice_tools(Path(tmp) / "dados", rates={"pf_dora": 200.0})
            work = Path(tmp) / "trabalho"
            runner = VoiceRunner(outputs={"synthesize": (1, "", "Erro no synthesize da voz: falhou\n")})
            with self.assertRaises(explain_video.VoiceError) as caught:
                run_voice(voice_script(), work, tools, runner)
            self.assertEqual(caught.exception.code, 1)
            self.assertIn("synthesize", str(caught.exception))
            self.assertIn("falhou", str(caught.exception))
            self.assertEqual(list(work.iterdir()), [])
            self.assertFalse((tools / "cache" / "audio").exists())

    def test_voice_requires_the_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "dados"
            runner = VoiceRunner()
            code, _, err = voice_cli(voice_script(), Path(tmp) / "trabalho", home, runner)
            self.assertEqual(code, 2)
            self.assertIn("check", err)
            self.assertEqual(runner.calls, [])

    @unittest.skipIf(numpy is None, "sem numpy")
    def test_tight_trim(self):
        import explain_tts
        rate = 24000
        tone = 0.5 * numpy.cos(2 * numpy.pi * 440 * numpy.arange(rate) / rate)
        silence = numpy.zeros(int(0.3 * rate))
        trimmed = explain_tts.tight_trim(numpy.concatenate([silence, tone, silence]), rate)
        margin = int(0.04 * rate)
        self.assertEqual(len(trimmed), len(tone) + 2 * margin)
        self.assertFalse(numpy.any(trimmed[:margin]))
        self.assertFalse(numpy.any(trimmed[-margin:]))
        self.assertNotEqual(trimmed[margin], 0)
        self.assertNotEqual(trimmed[-margin - 1], 0)
        quiet = numpy.zeros(rate)
        self.assertEqual(len(explain_tts.tight_trim(quiet, rate)), rate)
        self.assertEqual(len(explain_tts.tight_trim(numpy.ones(100), rate)), 100)

    def test_voice_end_to_end(self):
        report = explain_video.check_environment()
        if not report["ready"]:
            self.skipTest("a pasta de ferramentas do vídeo não está pronta")
        tools = explain_video.tools_dir()
        script = voice_script({
            "abertura/f1": "Hoje o deploy da equipe passou pelo cache sem nenhum problema.",
            "abertura/f2": "Depois disso, todos revisaram o resultado com calma.",
        })
        script["scenes"] = script["scenes"][:1]
        keys = []
        try:
            with tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp) / ODD_DIR / "trabalho"
                script_file = Path(tmp) / ODD_DIR / "roteiro.json"
                script_file.parent.mkdir(parents=True)
                script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
                for run in (1, 2):
                    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
                        code = explain_video.main(["voice", "--script", str(script_file), "--work", str(work)])
                    self.assertEqual(code, 0, err.getvalue())
                    voices = json.loads((work / "voices.json").read_text(encoding="utf-8"))
                    keys = [beat["key"] for beat in voices["beats"]]
                    self.assertEqual(voices["voice"], "pf_dora")
                    self.assertEqual(len(voices["beats"]), 2)
                    total = 0.0
                    for beat in voices["beats"]:
                        with wave.open(str(work / beat["file"]), "rb") as handle:
                            self.assertEqual((handle.getnchannels(), handle.getframerate(), handle.getsampwidth()), (1, 24000, 2))
                            seconds = handle.getnframes() / handle.getframerate()
                        self.assertAlmostEqual(seconds, beat["duration_s"], places=3)
                        self.assertTrue(1.0 < seconds < 10.0, seconds)
                        total += seconds
                    self.assertAlmostEqual(total, sum(beat["duration_s"] for beat in voices["beats"]), places=2)
                    if run == 2:
                        self.assertEqual([beat["cached"] for beat in voices["beats"]], [True, True])
                    self.assertEqual(json.loads(out.getvalue())["target_s"], 60)
        finally:
            for key in keys:
                with contextlib.suppress(OSError):
                    (tools / "cache" / "audio" / f"{key}.wav").unlink()


MONTAGE_DURATIONS = {"abertura/b1": 2.0, "abertura/b2": 2.5}
NETWORK_WORDS = ("publish", "snapshot", "--describe")


def montage_work(work):
    """Pasta de trabalho como voice a deixa (WAVs em audio/, timeline.json e captions.srt), mais roteiro.json e o JSON do documento."""
    spec = video_spec()
    script = sample_script(spec, scenes=[opening()])
    timeline = explain_video.build_timeline(script, MONTAGE_DURATIONS)
    work.mkdir(parents=True, exist_ok=True)
    for item in timeline["beats"]:
        write_wav(work / item["audio"], 1.0)
    (work / "timeline.json").write_text(json.dumps(timeline), encoding="utf-8")
    (work / "captions.srt").write_text(explain_video.srt_text(explain_video.subtitle_cues(script, timeline)), encoding="utf-8")
    (work / "roteiro.json").write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    (work / "explain-sample.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    return timeline


def montage_tools(home):
    """Pasta de ferramentas falsa e pronta, com perfil de 3 processos de captura e o ffmpeg e o ffprobe do sistema falso."""
    tools = home / "mazer-ai-plugin" / "video"
    make_ready_tools(tools)
    explain_video.save_profile(tools, {
        "schema_version": 1, "capture_workers": 3, "render_factor": 0.35, "voice_rates": {"pf_dora": 200.0},
        "ffmpeg": {"origin": "system", "path": SYSTEM_PATHS["ffmpeg"]}, "ffprobe": {"origin": "system", "path": SYSTEM_PATHS["ffprobe"]},
    })
    return tools


def is_hyperframes(args):
    return "render" in args and any(Path(arg).name == "hyperframes" for arg in args)


class RenderRunner(FakeRunner):
    """FakeRunner com o HyperFrames, o ffmpeg da legenda e dos quadros e o ffprobe simulados.

    renders e muxes são os resultados de cada chamada, em ordem; sem resultado, a chamada dá certo. O HyperFrames e o
    ffmpeg gravam a saída antes de responder, também quando falham, como um processo que morre no meio. O HyperFrames
    grava ainda o estado em <scene>/.hyperframes, como o de verdade; com leftovers, deixa também as pastas de transação
    e de trabalho, como quando é morto.
    """

    def __init__(self, renders=(), muxes=(), duration=6.5, leftovers=False, **kwargs):
        super().__init__(**kwargs)
        self.renders = list(renders)
        self.muxes = list(muxes)
        self.duration = duration
        self.leftovers = leftovers

    def __call__(self, args, timeout, **kwargs):
        args = list(args)
        name = Path(args[0]).name
        if is_hyperframes(args):
            self.calls.append((args, timeout, kwargs))
            target = Path(args[args.index("-o") + 1])
            target.write_bytes(b"mp4 parcial")
            state = Path(args[args.index("render") + 1]) / ".hyperframes"
            state.mkdir(exist_ok=True)
            (state / "video-state.json").write_text("{}", encoding="utf-8")
            if self.leftovers:
                for folder in (f".{target.stem}.hf-transaction-Ab12Cd", "work-7ca5550d-5294-4f7d-8d78-d30bcbe91efc-FmLM33"):
                    (Path(kwargs["cwd"]) / folder / "compiled").mkdir(parents=True)
                    (Path(kwargs["cwd"]) / folder / "owner.json").write_text("{}", encoding="utf-8")
                (Path(kwargs["cwd"]) / "work-1c9588ef-6047-4b7f-88b4-07db3bbdea55-YybAUi").mkdir()
                (Path(kwargs["cwd"]) / "work-1c9588ef-6047-4b7f-88b4-07db3bbdea55-YybAUi" / "video-only.mp4").write_bytes(b"parcial")
            return self.renders.pop(0) if self.renders else (0, "", "")
        if name == "ffprobe":
            self.calls.append((args, timeout, kwargs))
            return (0, f"{self.duration}\n", "")
        if name == "ffmpeg" and ("-c:s" in args or "-frames:v" in args):
            self.calls.append((args, timeout, kwargs))
            Path(args[-1]).write_bytes(b"\x89PNG quadro" if "-frames:v" in args else b"mp4 com legenda")
            return self.muxes.pop(0) if "-c:s" in args and self.muxes else (0, "", "")
        return super().__call__(args, timeout, **kwargs)


def montage_cli(argv, home, runner):
    """Roda explain_video.py com o Runner dado, a pasta de ferramentas em <home> e o unshare, o sh e o ip do sistema falso."""
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(home)}), \
            mock.patch.object(explain_video, "run_command", runner), \
            mock.patch.object(explain_video.shutil, "which", fake_which(SYSTEM_PATHS)), \
            mock.patch.object(explain_video, "SYSTEM_BIN_DIRS", ()), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = explain_video.main(argv)
    return code, out.getvalue(), err.getvalue()


def render_cli(work, out, home, runner):
    argv = ["render", "--work", str(work), "--script", str(work / "roteiro.json"), "--spec", str(work / "explain-sample.json"), "--out", str(out)]
    return montage_cli(argv + ["--config", str(home / "nao-existe.json")], home, runner)


def add_to(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text((path.read_text(encoding="utf-8") if path.exists() else "") + text, encoding="utf-8")


EVIL_TEMPLATE = '<template id="x"><link rel=stylesheet href=https://evil.test/a.css><img src=https://evil.test/p.png><div data-font-family="Pacifico">x</div></template>'
REVIEW_PAYLOADS = (
    '<img src="&#x2F;&#x2F;evil.test/a.png">',
    "<p>https&#58;&#47;&#47;evil.test</p>",
    '<img srcset="https://evil.test/a.png 1x">',
    '<video poster="//evil.test/a.png"></video>',
    '<link rel="stylesheet" href="https://evil.test/a.css">',
    '<object data="https://evil.test/a"></object>',
    '<svg><image href="https://evil.test/a.png"/></svg>',
    '<svg><image xlink:href="https&#x3A;&#x2F;&#x2F;evil.test/a.png"/></svg>',
    '<div style="background:url(https://evil.test/a.png)"></div>',
    "<div style=\"background-image:image-set('https://evil.test/a.png' 1x)\"></div>",
    '<meta http-equiv="refresh" content="0;url=https://evil.test/">',
    '<base href="https://evil.test/">',
    '<iframe src="https://evil.test/"></iframe>',
    '<img src="ht\ttps:evil.test/a.png">',
    '<img src="ht\ntps:evil.test/a.png">',
    '<img src="/\t/evil.test/a.png">',
    '<img src="ht&Tab;tps:evil.test/a.png">',
    '<base href="ht\ttps:evil.test/">',
    '<meta http-equiv="refresh" content="0;url=ht\ttps:evil.test/">',
    '<iframe src="ht\ttps:evil.test/"></iframe>',
    '<svg><image href="ht\ttps:evil.test/a.png"/></svg>',
    "<div style=\"background-image:image-set('ht\ttps:evil.test/a.png' 1x)\"></div>",
    '<link rel="stylesheet" href="ht\ttps:evil.test/a.css">',
    '<iframe src="data:text/html;base64,PHNjcmlwdD5mZXRjaCgnaHR0cHM6Ly9ldmlsLnRlc3QnKTwvc2NyaXB0Pg=="></iframe>',
    '<iframe src="data:text/html,%3Cimg%20src%3Dhttps%3A%2F%2Fevil.test%2Fa.png%3E"></iframe>',
    '<script src="data:text/javascript;base64,ZmV0Y2goJ2h0dHBzOi8vZXZpbC50ZXN0Jyk="></script>',
    '<object data="data:text/html;base64,PGltZyBzcmM9aHR0cHM6Ly9ldmlsLnRlc3QvYS5wbmc+"></object>',
    "<script>fetch('ht'+'tps:'+'/'+'/evil.test/x')</script>",
    "<script>new WebSocket('ws:evil.test:80/x')</script>",
    "<script>fetch(String.fromCharCode(104,116,116,112,115,58,47,47)+'evil.test')</script>",
    "<script>eval(atob('ZmV0Y2goJ2h0dHBzOi8vZXZpbC50ZXN0Jyk='))</script>",
    "<script>fetch(location.origin+'/x')</script>",
    "<iframe srcdoc=\"<script>fetch('ht'+'tps:'+'/'+'/evil.test')</script>\"></iframe>",
    "<svg><style>.q{background:&#117;rl(&#104;ttps&#58;&#47;&#47;evil.test/a.png)}</style></svg>",
    '<svg><style>&#64;import "ht&#116;ps&#58;&#47;&#47;evil.test/a.css";</style></svg>',
    "<svg><script>fetch('ht&#116;ps&#58;&#47;&#47;evil.test')</script></svg>",
    '<div data-font-family="Roboto">x</div>',
    '<div data-font-family="sans-serif">x</div>',
    '<div style="font-family&#58;Roboto">x</div>',
    '<div style="font&#58;40px Roboto">x</div>',
    '<div style="font-family:Roboto">x</div>',
    '<svg><text font-family="Roboto">x</text></svg>',
    "<style>.z{--f:Roboto;font-family:var(--f)}</style>",
    "<style>.z{FONT-FAMILY:Roboto}</style>",
    "<style>.z{font-family\n:Roboto}</style>",
    "<style>.z{font:calc(10px + 2px) Roboto}</style>",
    "<style>.z{font:var(--s) Roboto}</style>",
    '<img/src="https&#58;&#47;&#47;evil.test/a.png">',
    '<img src="https&#58&#47&#47evil.test/a.png">',
    "<img src='https&#58;&#47;&#47;evil.test/a.png'>",
    '<img src="x" <img src="https&#58;&#47;&#47;evil.test/a.png">',
    "<img src=https&#58;&#47;&#47;evil.test/a.png>",
    '<img alt="&lt;!--" src="https&#58;&#47;&#47;evil.test">',
    '<div data-composition-id="e" data-composition-src="/tmp/evil.html"></div>',
    '<div data-composition-id="e" data-composition-src="../evil.html"></div>',
    '<div data-composition-id="e" data-composition-src="fonts/LICENSE-Inter.txt"></div>',
    '<audio src="/etc/hostname" data-start="0"></audio>',
    '<img src="../../../../etc/passwd">',
)
COMPOSITION_REFUSALS = [
    ("data-composition-src para a licença", {
        "index.html": '<div data-composition-id="e" data-composition-src="fonts/LICENSE-Evil.txt"></div>', "fonts/LICENSE-Evil.txt": EVIL_TEMPLATE,
    }, "data-composition-src deve ser compositions/<scene>.html"),
    ("data-composition-src para fora", {"index.html": '<div data-composition-id="e" data-composition-src="../fora.html"></div>'}, "data-composition-src deve ser"),
    ("data-composition-src absoluto", {"index.html": '<div data-composition-id="e" data-composition-src="/tmp/fora.html"></div>'}, "data-composition-src deve ser"),
    ("data-composition-src sem arquivo", {"index.html": '<div data-composition-id="e" data-composition-src="compositions/nao-existe.html"></div>'}, "data-composition-src deve ser"),
    ("data-composition-file", {"index.html": '<div data-composition-file="compositions/abertura.html"></div>'}, "o atributo data-composition-file de <div> está fora da lista"),
    ("data-font-family", {"index.html": '<div data-font-family="Pacifico">x</div>'}, "o atributo data-font-family de <div> está fora da lista"),
    ("font-family em style com entidade", {"index.html": '<div style="font-family&#58;Lobster">x</div>'}, '"Lobster"'),
    ("entidade no fim de uma tag longa", {"index.html": '<div class="' + "a" * 120 + '" style="font-family&#58;Lobster">x</div>'}, "entidade dentro de tag recusada"),
    ("font-family em style sem entidade", {"compositions/abertura.html": '<span style="font-family:Lobster">x</span>'}, '"Lobster"'),
    ("genérica em style", {"index.html": '<div style="font-family:monospace">x</div>'}, "Inter"),
    ("tabulação em https dentro de style", {"index.html": "<style>.a{background:image-set(\"ht\ttps:evil.test/a.png\" 1x)}</style>"}, "com tabulação ou quebra de linha"),
    ("tabulação em https em atributo", {"index.html": "<div style=\"background-image:image-set('ht\ttps:evil.test/a.png' 1x)\"></div>"}, "vira https:"),
    ("iframe data", {"index.html": '<iframe src="data:text/html;base64,PHNjcmlwdD4="></iframe>'}, "data:"),
    ("style de svg com entidades", {"index.html": '<svg><style>&#64;import "ht&#116;ps&#58;&#47;&#47;evil.test/a.css";</style></svg>'}, "<style> dentro de <svg>"),
    ("entidade dentro de style", {"compositions/abertura.html": "<style>.q{background:&#117;rl(x)}</style>"}, "& dentro de <style>"),
    ("script com src", {"index.html": '<script src="fonts/LICENSE-Inter.txt"></script>'}, "o atributo src de <script> está fora da lista"),
    ("script fechado com barra", {"index.html": "<script/>fetch('ht'+'tps:'+'/'+'/evil.test/x')</script>"}, "<script/> recusado"),
    ("script que não é o do gerador", {"compositions/abertura.html": "<script>fetch('ht'+'tps:'+'/'+'/evil.test/x')</script>"}, "não é o roteiro de cena"),
    ("script do gerador com código a mais", {"compositions/extra.html": "<script>\n" + explain_scenes.SCENE_SCRIPT.replace("__ROOT__", "scene-x").replace("__PLAN__", "[]; fetch(location.origin)") + "\n</script>"}, "<script>"),
    ("fonte que é HTML", {"fonts/Evil.otf": EVIL_TEMPLATE}, "fonts/Evil.otf: não é uma fonte OTF ou TTF"),
    ("WAV que é HTML", {"audio/abertura/b1.wav": EVIL_TEMPLATE}, "audio/abertura/b1.wav: não é um WAV"),
    ("src de audio fora do padrão", {"index.html": '<audio src="audio/../../x.wav"></audio>'}, "o src de <audio> deve ser audio/<scene>/<sentence>.wav"),
    ("meta refresh", {"index.html": '<meta http-equiv="refresh" content="0;url=x">'}, "o atributo http-equiv de <meta> está fora da lista"),
    ("comentário", {"index.html": "<!-- nota -->"}, "comentário recusado"),
    ("instrução", {"index.html": "<?xml version=1?>"}, "instrução"),
    ("barra invertida dupla em atributo", {"index.html": '<div class="\\\\evil.test\\a"></div>'}, "\\ recusado"),
    ("barras escapadas em atributo", {"index.html": '<div class="\\/\\/evil.test/a"></div>'}, "\\ recusado"),
    ("url para cima", {"index.html": "<style>.a{background:url(../x.png)}</style>"}, "url( fora de fonts/"),
    ("url data", {"index.html": '<style>.a{background:url("data:image/png;base64,AAAA")}</style>'}, "url( fora de fonts/"),
    ("url da licença", {"index.html": '<style>@font-face{font-family:"Nova";src:url("fonts/LICENSE-Inter.txt")}</style>'}, "url( fora de fonts/"),
    ("svg", {"x.svg": "<svg></svg>"}, "x.svg: arquivo fora da lista"),
    ("json", {"data.json": "{}"}, "data.json: arquivo fora da lista"),
    ("estado do HyperFrames", {".hyperframes/video-state.json": "{}"}, ".hyperframes/video-state.json: arquivo fora da lista"),
    ("fonte sem face", {"compositions/abertura.html": '<style>.b{font-family:"Roboto",sans-serif}</style>'}, "Roboto"),
    ("genérica sozinha", {"index.html": "<style>.g{font-family: sans-serif}</style>"}, "Inter"),
    ("fonte fora da pasta", {"index.html": '<style>@font-face{font-family:"Fora";src:url("../fora.otf")}.d{font-family:"Fora"}</style>'}, "Fora"),
] + [(f"revisão {number}", {"index.html": payload}, ": ") for number, payload in enumerate(REVIEW_PAYLOADS, 1)]


def plan_script(plan):
    return "<script>\n" + explain_scenes.SCENE_SCRIPT.replace("__ROOT__", "scene-x").replace("__PLAN__", plan) + "\n</script>"


def with_plan(change):
    """Função que troca o plano de animação do HTML de cena pelo que change devolve, em bytes, para COMPOSITION_REFUSALS."""
    def apply(text):
        start = text.index("<script>\n") + len("<script>\n")
        end = text.index("\n</script>")
        match = explain_video.SCENE_SCRIPT_RE.fullmatch(text[start:end])
        new = change(json.loads(match.group("plan")))
        plan = new if isinstance(new, str) else json.dumps(new)
        return (text[:start + match.start("plan")] + plan + text[start + match.end("plan"):]).encode("utf-8")
    return apply


def first_frames(frames):
    return with_plan(lambda plan: [[plan[0][0], frames, *plan[0][2:]], *plan[1:]])


def first_entry(position, value):
    def change(plan):
        entry = list(plan[0])
        entry[position] = value
        return [entry, *plan[1:]]
    return with_plan(change)


EVIL_TAIL = '<div data-font-family="Roboto">x</div><img src="https://evil.test/a.png"><div style="font-family:Lobster">y</div>'
SCENE_FILE = "compositions/abertura.html"
COMPOSITION_REFUSALS += [
    ("UTF-16 LE com marca", {SCENE_FILE: lambda text: b"\xff\xfe" + text.replace("</template>", EVIL_TAIL + "</template>").encode("utf-16-le")}, "marca de ordem de bytes"),
    ("UTF-16 BE com marca", {SCENE_FILE: lambda text: b"\xfe\xff" + text.replace("</template>", EVIL_TAIL + "</template>").encode("utf-16-be")}, "marca de ordem de bytes"),
    ("UTF-32 LE com marca", {SCENE_FILE: lambda text: b"\xff\xfe\x00\x00" + text.encode("utf-32-le")}, "marca de ordem de bytes"),
    ("UTF-8 com marca", {SCENE_FILE: lambda text: b"\xef\xbb\xbf" + text.replace("</template>", EVIL_TAIL + "</template>").encode("utf-8")}, "marca de ordem de bytes"),
    ("byte nulo", {"index.html": lambda text: text.replace("<body>", "<body>\x00").encode("utf-8")}, "byte nulo"),
    ("UTF-8 inválido", {SCENE_FILE: lambda text: text.encode("utf-8").replace(b"</template>", b"\xc0\xbcdiv data-font-family=Roboto\xc0\xbe</template>")}, "não é UTF-8 válido"),
    ("fecho de style com espaço", {"index.html": '<style>.a{color:red}</style x><div data-font-family="Roboto">x</div><style>.b{color:red}</style>'}, "não termina exatamente em </style>"),
    ("fecho de style com tabulação", {"index.html": '<style>.a{color:red}</style\tx><div data-font-family="Roboto">x</div><style>.b{color:red}</style>'}, "não termina exatamente em </style>"),
    ("fecho de style com barra", {"index.html": '<style>.a{color:red}</style/><div data-font-family="Roboto">x</div><style>.b{color:red}</style>'}, "não termina exatamente em </style>"),
    ("fecho de style em maiúsculas", {"index.html": "<style>.a{color:red}</STYLE><style>.b{color:red}</style>"}, "não termina exatamente em </style>"),
    ("fecho de script com espaço", {"index.html": plan_script("[[\"</script x><div data-font-family='Roboto'>x</div><script>\"]]")}, "não termina exatamente em </script>"),
    ("fecho de svg com espaço antes", {"index.html": "<svg></ svg><style>.q{color:red}</style></svg>"}, "< que não abre nem fecha"),
    ("fecho de svg com espaço depois", {"index.html": "<svg></svg ><div>x</div>"}, "</svg sem > logo depois do nome"),
    ("byte nulo no nome da tag", {"index.html": '<div\x00 data-font-family="Roboto">x</div>'}, "byte nulo"),
    ("style com atributo", {"index.html": '<style media="all">.a{color:red}</style>'}, "<style> precisa vir sem atributo"),
    ("style dentro de svg pela marcação", {"index.html": '<svg class="a"><style>.q{color:red}</style></svg>'}, "fora de <svg>"),
    ("tag em maiúsculas", {"index.html": '<DIV DATA-FONT-FAMILY="Roboto">x</DIV>'}, "< que não abre nem fecha"),
    ("tag sem > no fim do arquivo", {"index.html": '<div data-font-family="Roboto"'}, "sem >"),
    ("aspa sem fecho no fim do arquivo", {"index.html": '<div class="x><div data-font-family=Roboto>'}, "fora da forma do gerador"),
    ("valor sem aspas", {"index.html": "<div class=a>x</div>"}, "fora da forma do gerador"),
    ("barra entre a tag e o atributo", {"index.html": '<div/data-font-family="Roboto">x</div>'}, "fora da forma do gerador"),
    ("plano com fontFamily", {SCENE_FILE: first_frames([{"fontFamily": "Roboto"}, {"opacity": "1"}])}, 'a propriedade "fontFamily"'),
    ("plano com backgroundImage", {SCENE_FILE: first_frames([{"backgroundImage": "image-set(\"fonts/Inter-Regular.otf\" 1x)"}])}, 'a propriedade "backgroundImage"'),
    ("plano com content", {SCENE_FILE: first_frames([{"content": "x"}])}, 'a propriedade "content"'),
    ("plano com url no valor", {SCENE_FILE: first_frames([{"opacity": "url(fonts/Inter-Regular.otf)"}])}, 'o valor de "opacity"'),
    ("plano com @ no valor", {SCENE_FILE: first_frames([{"color": "@x"}])}, 'o valor de "color"'),
    ("plano com verdadeiro no valor", {SCENE_FILE: first_frames([{"opacity": True}])}, 'o valor de "opacity"'),
    ("plano com início NaN", {SCENE_FILE: first_entry(2, float("nan"))}, "números finitos"),
    ("plano com início infinito", {SCENE_FILE: first_entry(2, float("inf"))}, "números finitos"),
    ("plano com duração negativa", {SCENE_FILE: first_entry(3, -1)}, "números finitos"),
    ("plano com seletor de fora", {SCENE_FILE: first_entry(0, "body *")}, "o seletor está fora"),
    ("plano com curva de fora", {SCENE_FILE: first_entry(4, "steps(1)")}, "a curva está fora"),
    ("plano com entrada curta", {SCENE_FILE: with_plan(lambda plan: [plan[0][:3], *plan[1:]])}, "não tem a forma"),
    ("plano que não é lista", {SCENE_FILE: with_plan(lambda plan: {"a": 1})}, "o plano não é uma lista"),
]
REVIEW_PAYLOADS_2 = (
    '<style>.a{color:red}</style x><div data-composition-id="e" data-composition-src="fonts/LICENSE-Inter.txt"></div><style>.b{color:red}</style>',
    plan_script("[[\"</script/><div data-font-family='Roboto'>x</div><script>\"]]"),
    '<Img src="audio/abertura/b1.wav">',
    '<div style="color:red" style="font-family:Roboto">x</div>',
    '<div data-composition-id="e" data-composition-src="compositions/abertura.html" data-composition-src="fonts/LICENSE-Inter.txt"></div>',
    '<div/data-font-family="Roboto">x</div>',
    '<div class="a"/data-font-family="Roboto">x</div>',
    '<div data-font-family="Roboto"',
    '<div class="x><div data-font-family=Roboto>',
    '<noscript><div data-font-family="Roboto">x</div></noscript>',
    '<textarea><div data-font-family="Roboto">x</div></textarea>',
    '<title><div data-font-family="Roboto">x</div></title>',
    '<plaintext><div data-font-family="Roboto">x</div>',
    "<svg><![CDATA[x]]><g></g></svg>",
    '<svg><![CDATA[<div data-font-family="Roboto">x</div>]]></svg>',
    '<?x <div data-font-family="Roboto">x</div> ?>',
    '<style>.a{color:red}</style\x00><div data-font-family="Roboto">x</div><style>.b{}</style>',
    "<svg class=a/><style>.q{color:red}</style></svg>",
    '<svg/class="a"><style>.q{color:red}</style></svg>',
    '<!x <div data-font-family="Roboto">x</div>>',
    '</ x <div data-font-family="Roboto">x</div>>',
    '</><div data-font-family="Roboto">x</div>',
    '<!doctype html><div data-font-family="Roboto">x</div>',
)
COMPOSITION_REFUSALS += [(f"revisão 2.{number}", {"index.html": payload}, ": ") for number, payload in enumerate(REVIEW_PAYLOADS_2, 1)]


class TestMontage(unittest.TestCase):
    def test_composition_check_refuses_network_and_undeclared_fonts(self):
        with tempfile.TemporaryDirectory() as tmp:
            clean = Path(tmp) / ODD_DIR / "scene"
            spec = video_spec()
            script = sample_script(spec)
            explain_scenes.write_composition(script, spec, timing_for(script), clean)
            self.assertEqual(explain_video.check_composition(clean), [])
            self.assertIn("https:", (clean / "fonts" / "LICENSE-Inter.txt").read_text(encoding="utf-8"))
            every_kind = Path(tmp) / "todos os tipos"
            spec = steps_spec()
            script = sample_script(spec, mode="video_only", scenes=kind_scenes())
            explain_scenes.write_composition(script, spec, timing_for(script), every_kind)
            write_wav(every_kind / "audio" / "abertura" / "b1.wav", 0.1)
            self.assertEqual(explain_video.check_composition(every_kind), [])
            hostile = Path(tmp) / "texto hostil"
            code = next(scene for scene in script["scenes"] if scene["kind"] == "code")
            code["data"]["lines"][0]["text"] = 'p = "C:\\\\x" // https://a.test @import'
            code["data"]["file"] = "\\\\srv\\a.py"
            script["scenes"][1]["data"]["boxes"][0]["label"] = "/\\host \\/\\/h /* <!--"
            self.assertEqual(explain_scenes.validate_script(script, spec, "explain-sample.json"), [])
            explain_scenes.write_composition(script, spec, timing_for(script), hostile)
            self.assertEqual(explain_video.check_composition(hostile), [])

            (Path(tmp) / "fora.otf").write_bytes(b"OTTO fonte fora da pasta")
            for label, files, needle in COMPOSITION_REFUSALS:
                with self.subTest(label):
                    folder = Path(tmp) / f"caso {len(list(Path(tmp).iterdir()))}"
                    shutil.copytree(clean, folder)
                    for name, addition in files.items():
                        target = folder / name
                        if callable(addition):
                            target.write_bytes(addition(target.read_text(encoding="utf-8")))
                        elif isinstance(addition, bytes):
                            target.parent.mkdir(parents=True, exist_ok=True)
                            target.write_bytes(addition)
                        else:
                            add_to(target, addition)
                    problems = explain_video.check_composition(folder)
                    self.assertTrue(problems, label)
                    self.assertTrue(any(needle in problem for problem in problems), problems)
                    self.assertTrue(all(problem.split(":")[0] in files for problem in problems), problems)

            with self.subTest("link simbólico"):
                folder = Path(tmp) / "caso link"
                shutil.copytree(clean, folder)
                (folder / "fonts" / "Nova.otf").symlink_to(Path(tmp) / "fora.otf")
                self.assertEqual(explain_video.check_composition(folder), ["fonts/Nova.otf: link simbólico recusado na composição"])
            with self.subTest("sem index.html"):
                folder = Path(tmp) / "caso sem entrada"
                shutil.copytree(clean, folder)
                (folder / "index.html").unlink()
                self.assertIn("index.html: falta o arquivo de entrada da composição", explain_video.check_composition(folder))

            allowed = {
                "genéricas depois da local": ("index.html", '<style>.a{font-family:"LessonSans", system-ui, -apple-system, sans-serif}.b{font-family: LessonSans, sans-serif}</style>'),
                "atalho com local": ("compositions/abertura.html", '<style>.g{font:40px/1.2 "LessonMono",monospace}</style>'),
                "declarada": ("index.html", '<style>@font-face{font-family:"Local Nova";src:url("fonts/Inter-Regular.otf")}.f{font-family:"local nova",serif}</style>'),
                "nome de família com arquivo local": ("index.html", '<style>@font-face{font-family:"Roboto";src:url("fonts/Inter-Regular.otf")}.z{font-family:Roboto}</style>'),
                "licença com endereço": ("fonts/LICENSE-Nova.txt", "https://exemplo.test //x @import \\\\h <template><link href=https://e></template>"),
                "fonte nova": ("fonts/Nova.ttf", b"\x00\x01\x00\x00 tabelas"),
                "fonte OTF": ("fonts/Nova.otf", b"OTTO tabelas"),
                "fonte true": ("fonts/Velha.ttf", b"true tabelas"),
            }
            for label, (name, addition) in allowed.items():
                with self.subTest(label):
                    folder = Path(tmp) / f"aceito {label}"
                    shutil.copytree(clean, folder)
                    if isinstance(addition, bytes):
                        (folder / name).write_bytes(addition)
                    else:
                        add_to(folder / name, addition)
                    self.assertEqual(explain_video.check_composition(folder), [])
            with self.subTest("áudio"):
                folder = Path(tmp) / "aceito áudio"
                shutil.copytree(clean, folder)
                write_wav(folder / "audio" / "abertura" / "b1.wav", 0.2)
                self.assertEqual(explain_video.check_composition(folder), [])

    def test_render_command_env_and_unshare(self):
        tools = Path("ferramentas @x")
        comp = Path(os.sep, "trabalho", "scene")
        out = Path(os.sep, "trabalho", "montagem.part.mp4")
        node = str(Path(os.sep, "nvm", "versions", "node", "v24.11.0", "bin", "node"))
        namespace = {"unshare": "/usr/bin/unshare", "sh": "/usr/bin/sh", "ip": "/usr/sbin/ip"}
        programs = {"node": node, "ffmpeg": "/usr/bin/ffmpeg", "ffprobe": "/usr/bin/ffprobe"}
        hyperframes = str(explain_video.hyperframes_bin(tools, "linux"))
        render = [hyperframes, "render", str(comp), "-o", str(out), "--quality", "standard", "--workers", "4"]

        args, env = explain_video.render_command(tools, comp, out, 4, "/usr/bin/google-chrome", "linux", True, namespace=namespace, **programs)
        self.assertEqual(args, ["/usr/bin/unshare", "-rn", "/usr/bin/sh", "-c", explain_video.NETNS_SCRIPT, "sh", "/usr/sbin/ip", *render])
        self.assertEqual(explain_video.NETNS_SCRIPT, '"$1" link set lo up && shift && exec "$@"')
        for key, value in explain_video.HF_ENV.items():
            self.assertEqual(env[key], value, key)
        self.assertEqual(len(explain_video.HF_ENV), 8)
        self.assertTrue(Path(env["HYPERFRAMES_CACHE_DIR"]).is_absolute())
        self.assertEqual(env["HYPERFRAMES_CACHE_DIR"], str(tools.absolute() / "hyperframes-cache"))
        self.assertEqual(env["HYPERFRAMES_BROWSER_PATH"], "/usr/bin/google-chrome")
        self.assertEqual((env["HYPERFRAMES_FFMPEG_PATH"], env["HYPERFRAMES_FFPROBE_PATH"]), ("/usr/bin/ffmpeg", "/usr/bin/ffprobe"))
        self.assertEqual(env["HYPERFRAMES_HISTORY_ROOT"], str(Path(os.sep, "trabalho", "hf-history")))
        self.assertEqual(env["PATH"], os.pathsep.join([str(Path(node).parent), "/usr/local/bin", "/usr/bin", "/bin"]))
        self.assertFalse(any(word in args for word in NETWORK_WORDS))

        args, env = explain_video.render_command(tools, comp, out, 4, "/usr/bin/google-chrome", "linux", False, **programs)
        self.assertEqual(args, render)
        self.assertEqual(env["PATH"], os.pathsep.join([str(Path(node).parent), "/usr/local/bin", "/usr/bin", "/bin"]))
        args, env = explain_video.render_command(tools, comp, out, 1, None, "linux", False)
        self.assertNotIn("HYPERFRAMES_BROWSER_PATH", env)
        self.assertEqual(env["PATH"], os.pathsep.join(["/usr/local/bin", "/usr/bin", "/bin"]))
        for platform in ("darwin", "win32"):
            with self.subTest(platform):
                args, env = explain_video.render_command(tools, comp, out, 2, "/c/chrome", platform, True, namespace=namespace, **programs)
                self.assertEqual(args[0], str(explain_video.hyperframes_bin(tools, platform)))
                self.assertFalse(any(Path(arg).name == "unshare" for arg in args))
                self.assertTrue(env["PATH"].startswith(str(Path(node).parent) + os.pathsep), env["PATH"])
                self.assertEqual(env["HYPERFRAMES_BROWSER_PATH"], "/c/chrome")

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "sbin @x"
            folder.mkdir()
            (folder / "ip").write_text("", encoding="utf-8")
            (folder / "ip").chmod(0o755)
            (folder / "sh").write_text("", encoding="utf-8")
            with mock.patch.object(explain_video, "SYSTEM_BIN_DIRS", (str(folder),)):
                self.assertEqual(explain_video.system_program("ip", fake_which(SYSTEM_PATHS)), str(folder / "ip"))
                self.assertEqual(explain_video.system_program("sh", fake_which(SYSTEM_PATHS)), SYSTEM_PATHS["sh"])
                self.assertIsNone(explain_video.system_program("unshare", fake_which({})))

    def test_mux_command_by_resolution_and_language(self):
        video = Path(os.sep, "t", "montagem.part.mp4")
        srt = Path(os.sep, "t", "captions.srt")
        out = Path(os.sep, "t", "video.part.mp4")

        def option(args, name):
            return args[args.index(name) + 1]

        full = explain_video.mux_command("/usr/bin/ffmpeg", video, srt, "pt-BR", out, 1080)
        self.assertEqual(full[0], "/usr/bin/ffmpeg")
        self.assertEqual([full[i + 1] for i, arg in enumerate(full) if arg == "-i"], [str(video), str(srt)])
        self.assertEqual([full[i + 1] for i, arg in enumerate(full) if arg == "-map"], ["0:v:0", "0:a:0", "1:0"])
        self.assertEqual((option(full, "-c:v"), option(full, "-c:a"), option(full, "-c:s")), ("copy", "copy", "mov_text"))
        self.assertEqual(option(full, "-metadata:s:s:0"), "language=por")
        self.assertNotIn("-vf", full)
        self.assertEqual(full[-1], str(out))

        small = explain_video.mux_command("/usr/bin/ffmpeg", video, srt, "en", out, 720)
        self.assertEqual(option(small, "-vf"), "scale=1280:720")
        self.assertEqual((option(small, "-c:v"), option(small, "-pix_fmt"), option(small, "-crf")), ("libx264", "yuv420p", "20"))
        self.assertEqual((option(small, "-c:a"), option(small, "-c:s")), ("copy", "mov_text"))
        self.assertEqual(option(small, "-metadata:s:s:0"), "language=eng")
        spanish = explain_video.mux_command("/usr/bin/ffmpeg", video, srt, "es", out, 1080)
        self.assertEqual(option(spanish, "-metadata:s:s:0"), "language=spa")

    def test_failed_render_leaves_nothing_at_the_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "dados"
            tools = montage_tools(home)
            work = Path(tmp) / "trabalho"
            montage_work(work)
            out = Path(tmp) / "saída" / "video.mp4"
            out.parent.mkdir()
            (work / "work-notas" / "owner.json").parent.mkdir()
            (work / "work-notas" / "owner.json").write_text("{}", encoding="utf-8")
            cases = (
                ("saída 1", "renderização", RenderRunner(renders=[(1, "", "Error: Chrome exited unexpectedly\n")]), "Chrome exited unexpectedly"),
                ("tempo esgotado", "renderização", RenderRunner(renders=[(124, "", "tempo esgotado depois de 600 s")], leftovers=True), "600 s"),
                ("legenda", "legenda", RenderRunner(muxes=[(1, "", "Error opening output file\n")]), "Error opening output file"),
            )
            for label, step, runner, detail in cases:
                with self.subTest(label):
                    code, stdout, err = render_cli(work, out, home, runner)
                    self.assertEqual(code, 1)
                    self.assertIn(f"falha em {step}", err)
                    self.assertIn(detail, err)
                    self.assertEqual(stdout, "")
                    self.assertFalse(out.exists())
                    self.assertEqual(list(out.parent.iterdir()), [])
                    self.assertEqual(sorted(path.name for path in work.iterdir() if ".part" in path.name), [])
                    self.assertEqual(sorted(path.name for path in work.glob("work-*")), ["work-notas"])
                    self.assertFalse((work / "scene" / ".hyperframes").exists())
                    hyperframes = [call for call in runner.calls if is_hyperframes(call[0])]
                    self.assertEqual(len(hyperframes), 1)
                    self.assertEqual(hyperframes[0][1], 600)
            self.assertEqual(explain_video.load_profile(tools)["render_factor"], 0.35)

            wav = work / "audio" / "abertura" / "b2.wav"
            script_text = (work / "roteiro.json").read_text(encoding="utf-8")
            spec_text = (work / "explain-sample.json").read_text(encoding="utf-8")
            other = json.loads(script_text)
            other["scenes"][0]["beats"][1]["text"] = "Por que esperar mais a cada falha ajuda o destino a voltar?"
            spec = json.loads(spec_text)
            spec["analysis"]["problem"] += " Outra frase."
            inputs = (
                ("WAV ausente", lambda: wav.unlink(), str(wav)),
                ("WAV que não é WAV", lambda: wav.write_text("<template>x</template>", encoding="utf-8"), "não é um WAV"),
                ("roteiro de outros tempos", lambda: (work / "roteiro.json").write_text(json.dumps(other, ensure_ascii=False), encoding="utf-8"), "é de outro roteiro"),
                ("roteiro fora do JSON", lambda: (work / "explain-sample.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8"), "não passa na validação"),
                ("roteiro que não é JSON", lambda: (work / "roteiro.json").write_text("{", encoding="utf-8"), "Erro: o roteiro não é um JSON válido"),
            )
            for label, damage, detail in inputs:
                with self.subTest(label):
                    damage()
                    runner = RenderRunner()
                    code, _, err = render_cli(work, out, home, runner)
                    self.assertEqual(code, 1)
                    self.assertIn("falha em conferência", err)
                    self.assertIn(detail, err)
                    self.assertFalse(any(is_hyperframes(call[0]) for call in runner.calls))
                    self.assertFalse(out.exists())
                    write_wav(wav, 1.0)
                    (work / "roteiro.json").write_text(script_text, encoding="utf-8")
                    (work / "explain-sample.json").write_text(spec_text, encoding="utf-8")

            with self.subTest("segunda camada"), mock.patch.object(explain_video, "check_composition", return_value=["index.html: problema simulado"]) as checked:
                runner = RenderRunner()
                code, _, err = render_cli(work, out, home, runner)
                self.assertEqual(code, 1)
                self.assertIn("falha em conferência", err)
                self.assertIn("index.html: problema simulado", err)
                self.assertEqual(checked.call_args[0][0], work / "scene")
                self.assertFalse(any(is_hyperframes(call[0]) for call in runner.calls))

            code, _, err = render_cli(work, work / "video.part.mp4", home, RenderRunner())
            self.assertEqual(code, 1)
            self.assertIn("arquivo de trabalho", err)

    def test_failed_render_keeps_the_previous_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "dados"
            montage_tools(home)
            work = Path(tmp) / "trabalho"
            montage_work(work)
            out = Path(tmp) / ODD_DIR / "explain-alvo.mp4"
            out.parent.mkdir(parents=True)
            out.write_bytes(b"video bom de antes")
            before = out.stat().st_mtime_ns
            for label, runner in (
                ("renderização", RenderRunner(renders=[(1, "", "Error: Chrome exited unexpectedly\n")])),
                ("legenda", RenderRunner(muxes=[(1, "", "Error opening output file\n")])),
            ):
                with self.subTest(label):
                    code, _, err = render_cli(work, out, home, runner)
                    self.assertEqual(code, 1)
                    self.assertIn(f"falha em {label}", err)
                    self.assertEqual(out.read_bytes(), b"video bom de antes")
                    self.assertEqual(out.stat().st_mtime_ns, before)
                    self.assertEqual(sorted(path.name for path in out.parent.iterdir()), ["explain-alvo.mp4"])
            code, _, err = render_cli(work, out, home, RenderRunner())
            self.assertEqual(code, 0, err)
            self.assertEqual(out.read_bytes(), b"mp4 com legenda")

    def test_render_refuses_a_timing_over_six_minutes(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "dados"
            montage_tools(home)
            work = Path(tmp) / "trabalho"
            timeline = montage_work(work)
            out = Path(tmp) / "video.mp4"
            for duration, code in ((360.5, 1), (explain_video.MAX_VIDEO_S, 0)):
                with self.subTest(duration=duration):
                    (work / "timeline.json").write_text(json.dumps(dict(timeline, duration_s=duration)), encoding="utf-8")
                    runner = RenderRunner()
                    result, _, err = render_cli(work, out, home, runner)
                    self.assertEqual(result, code, err)
                    if code:
                        self.assertIn("falha em conferência", err)
                        self.assertIn("360", err)
                        self.assertFalse(any(is_hyperframes(call[0]) for call in runner.calls))
                        self.assertFalse(out.exists())
                    else:
                        self.assertTrue(out.exists())
            self.assertEqual(explain_video.MAX_VIDEO_S, 360)

    def test_render_without_network_block_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "dados"
            tools = montage_tools(home)
            work = Path(tmp) / "trabalho"
            montage_work(work)
            out = Path(tmp) / "video.mp4"
            runner = RenderRunner(unshare=1)
            code, stdout, err = render_cli(work, out, home, runner)
            self.assertEqual(code, 0, err)
            warning = "não há bloqueio de rede pelo sistema na renderização"
            self.assertIn(warning, err)
            summary = json.loads(stdout)
            self.assertEqual(len(summary["warnings"]), 1)
            self.assertIn(warning, summary["warnings"][0])
            render = [args for args, _, _ in runner.calls if is_hyperframes(args)][0]
            self.assertEqual(render[0], str(explain_video.hyperframes_bin(tools, "linux")))
            self.assertFalse(any(Path(arg).name == "unshare" for arg in render))

    def test_paths_with_spaces_accents_and_at(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / ODD_DIR / "dados"
            tools = montage_tools(home)
            work = Path(tmp) / ODD_DIR / "trabalho @y"
            timeline = montage_work(work)
            (work / "scene" / ".hyperframes").mkdir(parents=True)
            (work / "scene" / ".hyperframes" / "history-id").write_text("de outra rodada", encoding="utf-8")
            add_to(work / "scene" / "compositions" / "velha.html", '<link rel="stylesheet" href="https://evil.test/a.css">')
            add_to(work / "scene" / "x.svg", "<svg></svg>")
            out = Path(tmp) / ODD_DIR / "saída @z" / "vídeo final.mp4"
            runner = RenderRunner(duration=timeline["duration_s"])
            code, stdout, err = render_cli(work, out, home, runner)
            self.assertEqual(code, 0, err)
            summary = json.loads(stdout)
            self.assertEqual(set(summary), {"file", "duration_s", "size_bytes", "seconds", "warnings"})
            self.assertEqual(summary["warnings"], [])
            self.assertEqual(summary["file"], str(out))
            self.assertEqual(summary["duration_s"], 6.5)
            self.assertEqual(summary["size_bytes"], out.stat().st_size)
            self.assertEqual(out.read_bytes(), b"mp4 com legenda")
            self.assertFalse((work / "scene" / ".hyperframes").exists())
            generated = sorted(path.relative_to(work / "scene").as_posix() for path in (work / "scene").rglob("*") if path.is_file())
            self.assertEqual([name for name in generated if not name.startswith(("fonts/", "audio/"))], ["compositions/abertura.html", "index.html"])
            self.assertEqual(explain_video.check_composition(work / "scene"), [])
            for item in timeline["beats"]:
                self.assertTrue((work / "scene" / item["audio"]).is_file(), item["audio"])
            self.assertEqual(sorted(path.name for path in work.iterdir() if ".part" in path.name), [])
            profile = explain_video.load_profile(tools)
            self.assertAlmostEqual(profile["render_factor"], summary["seconds"] / summary["duration_s"], delta=0.01)
            self.assertEqual((profile["capture_workers"], profile["voice_rates"]), (3, {"pf_dora": 200.0}))

            for args, _, kwargs in runner.calls:
                self.assertIsInstance(args, list)
                self.assertTrue(all(isinstance(arg, str) for arg in args), args)
                self.assertIn(Path(kwargs["cwd"]), (work, tools), args)
                self.assertFalse(any(word in args for word in NETWORK_WORDS), args)
            render, timeout, kwargs = [call for call in runner.calls if is_hyperframes(call[0])][0]
            self.assertEqual(render[:7], [SYSTEM_PATHS["unshare"], "-rn", SYSTEM_PATHS["sh"], "-c", explain_video.NETNS_SCRIPT, "sh", SYSTEM_PATHS["ip"]])
            self.assertEqual(render[7:], [
                str(explain_video.hyperframes_bin(tools, "linux")), "render", str(work / "scene"), "-o", str(work / "montagem.part.mp4"),
                "--quality", "standard", "--workers", "3",
            ])
            self.assertEqual(Path(kwargs["cwd"]), work)
            env = kwargs["env"]
            self.assertEqual(env["HYPERFRAMES_HISTORY_ROOT"], str(work / "hf-history"))
            self.assertEqual(env["HYPERFRAMES_CACHE_DIR"], str(tools / "hyperframes-cache"))
            self.assertTrue(env["HYPERFRAMES_BROWSER_PATH"].endswith("chrome-headless-shell"))
            self.assertEqual((env["HYPERFRAMES_FFMPEG_PATH"], env["HYPERFRAMES_FFPROBE_PATH"]), (SYSTEM_PATHS["ffmpeg"], SYSTEM_PATHS["ffprobe"]))
            self.assertEqual(env["PATH"].split(os.pathsep), [str(Path(SYSTEM_PATHS["node"]).parent), "/usr/local/bin", "/usr/bin", "/bin"])
            mux = [args for args, _, _ in runner.calls if Path(args[0]).name == "ffmpeg" and "-c:s" in args][0]
            self.assertEqual([mux[i + 1] for i, arg in enumerate(mux) if arg == "-i"], [str(work / "montagem.part.mp4"), str(work / "captions.srt")])
            self.assertEqual(mux[-1], str(work / "video.part.mp4"))
            self.assertEqual(mux[mux.index("-metadata:s:s:0") + 1], "language=por")
            probe = [args for args, _, _ in runner.calls if Path(args[0]).name == "ffprobe"][0]
            self.assertEqual(probe[-1], str(work / "video.part.mp4"))

            frames = Path(tmp) / ODD_DIR / "quadros @q"
            frames.mkdir()
            (frames / "09-velha-b1-meio.png").write_bytes(b"quadro de outra rodada")
            (frames / "notas.txt").write_text("fica", encoding="utf-8")
            runner = RenderRunner()
            code, stdout, err = montage_cli(["frames", "--work", str(work), "--video", str(out), "--out", str(frames)], home, runner)
            self.assertEqual(code, 0, err)
            names = ["01-abertura-b1-meio.png", "01-abertura-b1-fim.png", "02-abertura-b2-meio.png", "02-abertura-b2-fim.png"]
            self.assertEqual(json.loads(stdout), [str(frames / name) for name in names])
            self.assertEqual(sorted(path.name for path in frames.iterdir()), sorted(names + ["notas.txt"]))
            grabs = [(args, kwargs) for args, _, kwargs in runner.calls if Path(args[0]).name == "ffmpeg"]
            self.assertEqual(len(grabs), 4)
            for (args, kwargs), name in zip(grabs, names):
                self.assertEqual(args[0], SYSTEM_PATHS["ffmpeg"])
                self.assertEqual(args[args.index("-i") + 1], str(out))
                self.assertLess(args.index("-ss"), args.index("-i"))
                self.assertEqual((args[args.index("-frames:v") + 1], args[args.index("-vf") + 1]), ("1", "scale=960:-1"))
                self.assertEqual(args[-1], str(frames / name))
                self.assertEqual(Path(kwargs["cwd"]), work)
            self.assertEqual(grabs[1][0][grabs[1][0].index("-ss") + 1], "2.467")

    def test_publish_across_file_systems(self):
        with tempfile.TemporaryDirectory() as tmp:
            part = Path(tmp) / "trabalho" / "video.part.mp4"
            part.parent.mkdir()
            part.write_bytes(b"completo")
            out = Path(tmp) / ODD_DIR / "vídeo.mp4"
            real_replace = os.replace
            calls = []

            def replace(source, target):
                calls.append((Path(source), Path(target)))
                if len(calls) == 1:
                    raise OSError(errno.EXDEV, "Invalid cross-device link")
                return real_replace(source, target)

            with mock.patch.object(explain_video.os, "replace", replace):
                explain_video.publish_file(part, out)
            self.assertEqual(out.read_bytes(), b"completo")
            self.assertEqual(calls[1][1], out)
            self.assertEqual(calls[1][0].parent, out.parent)
            self.assertTrue(calls[1][0].name.endswith(".part"))
            self.assertEqual(sorted(path.name for path in out.parent.iterdir()), ["vídeo.mp4"])

    def test_frame_times_mid_and_end_of_each_beat(self):
        timeline = explain_video.build_timeline(make_script(), DURATIONS)
        frames = explain_video.frame_times(timeline)
        expected = [
            ("01-abertura-f1-meio.png", 1.5), ("01-abertura-f1-fim.png", 2.5 - 1 / 30),
            ("02-abertura-f2-meio.png", 4.5), ("02-abertura-f2-fim.png", 6.0 - 1 / 30),
            ("03-fim-f1-meio.png", 8.25), ("03-fim-f1-fim.png", 9.0 - 1 / 30),
        ]
        self.assertEqual([name for name, _ in frames], [name for name, _ in expected])
        for (_, seconds), (_, wanted) in zip(frames, expected):
            self.assertAlmostEqual(seconds, wanted, places=3)
        for (_, seconds), beat in zip(frames[1::2], timeline["beats"]):
            self.assertEqual(math.floor(seconds * 30), round(beat["end_s"] * 30) - 1)
        many = {"beats": [{"scene": "cena", "id": f"b{n}", "start_s": n, "end_s": n + 0.5} for n in range(100)]}
        prefixes = [name.split("-")[0] for name, _ in explain_video.frame_times(many)[::2]]
        self.assertEqual((prefixes[0], prefixes[-1]), ("001", "100"))
        self.assertEqual(sorted(prefixes), prefixes)

    def test_video_end_to_end(self):
        ffprobe = explain_video.find_program("ffprobe")
        if not ffprobe or not explain_video.check_environment()["ready"]:
            self.skipTest("a pasta de ferramentas do vídeo não está pronta ou falta o ffprobe")
        real = explain_video.tools_dir()
        real_profile = real / "perfil.json"
        before = real_profile.read_bytes() if real_profile.is_file() else None
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / ODD_DIR / "dados"
            tools = home / "mazer-ai-plugin" / "video"
            tools.mkdir(parents=True)
            for name in ("env", "models", "node"):
                (tools / name).symlink_to(real / name, target_is_directory=True)
            if before is not None:
                (tools / "perfil.json").write_bytes(before)
            base = Path(tmp) / ODD_DIR / "documento @d"
            base.mkdir()
            spec = video_spec()
            script = sample_script(spec, scenes=[opening()])
            (base / "explain-sample.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            (base / "roteiro.json").write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
            work, out, frames = base / "trabalho", base / "explain-sample.mp4", base / "quadros"
            config = ["--config", str(Path(tmp) / "nao-existe.json")]
            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(home)}):
                steps = (
                    (explain_video.main, ["voice", "--script", str(base / "roteiro.json"), "--work", str(work), *config]),
                    (explain_video.main, ["render", "--work", str(work), "--script", str(base / "roteiro.json"),
                                          "--spec", str(base / "explain-sample.json"), "--out", str(out), *config]),
                    (explain_video.main, ["frames", "--work", str(work), "--video", str(out), "--out", str(frames)]),
                )
                outputs = []
                for command, argv in steps:
                    with contextlib.redirect_stdout(io.StringIO()) as stdout, contextlib.redirect_stderr(io.StringIO()) as err:
                        code = command(argv)
                    self.assertEqual(code, 0, f"{argv[0]}: {err.getvalue()}")
                    outputs.append(stdout.getvalue())
            entries = "stream=codec_type,codec_name,width,height,r_frame_rate,pix_fmt,sample_rate:stream_tags=language:format=duration"
            code, probed, err = explain_video.run_command([ffprobe, "-v", "error", "-show_entries", entries, "-of", "json", str(out)], 60)
            self.assertEqual(code, 0, err)
            streams = {stream["codec_type"]: stream for stream in json.loads(probed)["streams"]}
            video, audio, subtitle = streams["video"], streams["audio"], streams["subtitle"]
            self.assertEqual((video["codec_name"], video["width"], video["height"], video["r_frame_rate"], video["pix_fmt"]), ("h264", 1920, 1080, "30/1", "yuv420p"))
            self.assertEqual((audio["codec_name"], audio["sample_rate"]), ("aac", "48000"))
            self.assertEqual((subtitle["codec_name"], subtitle["tags"]["language"]), ("mov_text", "por"))
            timeline = json.loads((work / "timeline.json").read_text(encoding="utf-8"))
            duration = float(json.loads(probed)["format"]["duration"])
            self.assertLess(abs(duration - timeline["duration_s"]), 0.2)
            summary = json.loads(outputs[1])
            self.assertEqual(summary["file"], str(out))
            self.assertGreater(explain_video.load_profile(tools)["render_factor"], 0)
            listed = json.loads(outputs[2])
            self.assertEqual([Path(path).name for path in listed], [name for name, _ in explain_video.frame_times(timeline)])
            for path in listed:
                self.assertEqual(Path(path).read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(real_profile.read_bytes() if real_profile.is_file() else None, before)


if __name__ == "__main__":
    unittest.main()
