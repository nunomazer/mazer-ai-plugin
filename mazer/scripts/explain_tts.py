#!/usr/bin/env python3
"""
explain_tts.py — Voz do vídeo de um documento (mazer-explain) com o Kokoro.

Roda só com o Python da pasta de ferramentas, como `<python do ambiente> -I explain_tts.py <command>`, numa pasta
neutra. Com -I, a pasta deste arquivo fica fora do sys.path: ele não importa outro módulo do plugin e conversa com o
explain_video.py por arquivos JSON e pela última linha da saída padrão. O numpy é importado aqui; o soundfile e o
kokoro_onnx, só dentro dos comandos, para que tight_trim rode sem eles.

Comandos:
  phonemize --jobs J --out O --model M --voices V     jobs [{id, text, lang}] dá results [{id, phonemes}]
  synthesize --jobs J --out O --model M --voices V    jobs [{id, phonemes, voice, speed, lang, out}] grava cada out
                                                      aparado, em WAV float, e dá results [{id, out, duration_s}]
  rate --voice X --lang L --text-file T --model M --voices V
                                                      imprime {voice, wpm, words, duration_s} na velocidade 1,0
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np

FRAME_S = 0.01
SENTENCE_END_RE = re.compile(r"(?<=[.!?…])\s+")


def tight_trim(audio: np.ndarray, sr: int, below_peak_db: float = 40.0, margin_s: float = 0.04) -> np.ndarray:
    """Corta o silêncio das pontas, deixando margin_s de margem.

    Silêncio é o quadro de 10 ms com RMS mais de below_peak_db abaixo do quadro mais forte. Sem quadro com voz, o
    áudio volta sem corte.
    """
    frame = max(1, int(round(sr * FRAME_S)))
    count = len(audio) // frame
    if count == 0:
        return audio
    frames = np.asarray(audio[: count * frame], dtype=np.float64).reshape(count, frame)
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    peak = float(rms.max())
    if peak <= 0.0:
        return audio
    voiced = np.nonzero(rms > peak * 10 ** (-below_peak_db / 20))[0]
    margin = int(round(margin_s * sr))
    start = max(0, int(voiced[0]) * frame - margin)
    end = min(len(audio), (int(voiced[-1]) + 1) * frame + margin)
    return audio[start:end]


def count_words(text: str) -> int:
    """Palavras com a regra de narration_words do explain_scenes: trechos separados por espaço com ao menos uma letra."""
    return sum(1 for token in text.split() if any(char.isalpha() for char in token))


def _kokoro(model: str, voices: str) -> Any:
    from kokoro_onnx import Kokoro

    return Kokoro(model, voices)


def _jobs(path: str) -> List[Dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        raise ValueError(f"{path} não traz a lista jobs")
    return jobs


def _write_results(path: str, results: List[Dict[str, Any]]) -> None:
    Path(path).write_text(json.dumps({"results": results}, ensure_ascii=False), encoding="utf-8")


def _speak(kokoro: Any, phonemes: str, voice: str, speed: float, lang: str) -> Tuple[np.ndarray, int]:
    audio, sr = kokoro.create(phonemes, voice=voice, speed=speed, lang=lang, is_phonemes=True)
    return tight_trim(audio, sr), sr


def phonemize(args: argparse.Namespace) -> int:
    kokoro = _kokoro(args.model, args.voices)
    results = [{"id": job["id"], "phonemes": kokoro.tokenizer.phonemize(job["text"], job["lang"])} for job in _jobs(args.jobs)]
    _write_results(args.out, results)
    return 0


def synthesize(args: argparse.Namespace) -> int:
    import soundfile

    kokoro = _kokoro(args.model, args.voices)
    results = []
    for job in _jobs(args.jobs):
        audio, sr = _speak(kokoro, job["phonemes"], job["voice"], float(job["speed"]), job["lang"])
        out = Path(job["out"])
        out.parent.mkdir(parents=True, exist_ok=True)
        soundfile.write(str(out), audio, sr, subtype="FLOAT")
        results.append({"id": job["id"], "out": str(out), "duration_s": round(len(audio) / sr, 3)})
    _write_results(args.out, results)
    return 0


def rate(args: argparse.Namespace) -> int:
    """Ritmo da voz na velocidade 1,0: cada frase do texto gerada e aparada sozinha, como as frases do roteiro."""
    kokoro = _kokoro(args.model, args.voices)
    text = " ".join(Path(args.text_file).read_text(encoding="utf-8").split())
    seconds = 0.0
    for sentence in SENTENCE_END_RE.split(text):
        if sentence.strip():
            audio, sr = _speak(kokoro, kokoro.tokenizer.phonemize(sentence, args.lang), args.voice, 1.0, args.lang)
            seconds += len(audio) / sr
    words = count_words(text)
    if not words or seconds <= 0:
        raise ValueError(f"{args.text_file} não gerou fala")
    print(json.dumps({"voice": args.voice, "wpm": round(words / seconds * 60, 1), "words": words, "duration_s": round(seconds, 3)}))
    return 0


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(prog="explain_tts.py", description="Voz do vídeo com o Kokoro, no Python da pasta de ferramentas.")
    commands = parser.add_subparsers(dest="command", metavar="COMANDO", required=True)
    for name, run in (("phonemize", phonemize), ("synthesize", synthesize)):
        command = commands.add_parser(name)
        command.add_argument("--jobs", required=True)
        command.add_argument("--out", required=True)
        command.set_defaults(run=run)
    measure = commands.add_parser("rate")
    measure.add_argument("--voice", required=True)
    measure.add_argument("--lang", required=True)
    measure.add_argument("--text-file", required=True)
    measure.set_defaults(run=rate)
    for command in (commands.choices["phonemize"], commands.choices["synthesize"], measure):
        command.add_argument("--model", required=True)
        command.add_argument("--voices", required=True)
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except Exception as error:
        print(f"Erro no {args.command} da voz: {type(error).__name__}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
