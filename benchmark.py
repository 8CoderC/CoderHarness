"""Run the requested Sakura, context and multimodal tests on isolated Basalt."""

import argparse
import base64
import json
from pathlib import Path
import subprocess

from artifacts import run_id, save_result
from client import chat_payload, request_json, response
from fixtures import archive_context, followup, media_prompt
from runtime import PROJECT, PROFILE_OPTIONS, TEST_PORT, engine
from stream import Completion, event_lines
from telemetry import MemoryMonitor, memory_sample


SAKURA = PROJECT / "examples" / "sakura.txt"


def user(text):
    return {"role": "user", "content": text}


def measure(directory, name, messages, max_tokens, *, effort="off"):
    with MemoryMonitor() as memory:
        result = Completion()
        try:
            payload = chat_payload(messages, max_tokens=max_tokens, effort=effort)
            with response(TEST_PORT, "/v1/chat/completions", payload) as stream:
                for item in event_lines(stream):
                    result.accept(item)
        except (OSError, RuntimeError, ValueError) as error:
            metrics = {**result.metrics(), **memory.metrics(), "error": str(error)}
            save_result(directory, name, result.text, metrics)
            raise
        metrics = {**result.metrics(), **memory.metrics()}
    metrics["reasoning_effort"] = effort
    if name in ("long-followup", "long-route"):
        metrics["both_markers_correct"] = all(marker in result.text for marker in ("LOTUS-7364", "MAPLE-8291"))
    metrics["complete_html"] = "</html>" in result.text.lower()
    save_result(directory, name, result.text, metrics)
    brief = {key: metrics[key] for key in ("input_tokens", "output_tokens", "cached_tokens", "ttft_ms", "decode_tps", "vram_peak_mib", "ram_min_available_mib", "finish")}
    print(f"  {name}: {json.dumps(brief, ensure_ascii=False)}", flush=True)
    return result.text


def vision(directory):
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (480, 288), "#f5f2dd")
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 64, 188, 212), fill="#d7332b")
    draw.ellipse((290, 64, 438, 212), fill="#2355d9")
    image_path = directory / "shapes.png"
    image.save(image_path)
    answer = measure(directory, "vision-image", media_prompt("image", data_url(image_path, "image/png"),
        "Name the color and shape on the left and then on the right. Reply in one short sentence."), 96)
    print(f"  image answer: {answer}", flush=True)
    ffmpeg = next((PROJECT / "vendor").glob("*/bin/ffmpeg.exe"), None)
    if ffmpeg is None:
        print("  video: shared FFmpeg package not available", flush=True)
        return
    video_path = directory / "color-sequence.mp4"
    subprocess.run([str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "color=c=red:s=320x240:d=2:r=12", "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=2:r=12",
                    "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0", "-pix_fmt", "yuv420p", str(video_path)], check=True)
    answer = measure(directory, "vision-video", media_prompt("video", data_url(video_path, "video/mp4"),
        "Which solid background color appears first in this clip, and which appears at the end? Use a short sentence."), 96)
    print(f"  video answer: {answer}", flush=True)


def data_url(file, mime):
    return f"data:{mime};base64,{base64.b64encode(file.read_bytes()).decode('ascii')}"


def long_context(directory, target):
    archive = archive_context(TEST_PORT, target)
    history = [user("Read the archive. Confirm only that you have read it.\n\n" + archive)]
    acknowledgment = measure(directory, "long-first", history, 24)
    history.append({"role": "assistant", "content": acknowledgment})
    measure(directory, "long-followup", followup(history), 900)


def run_profile(name, directory, args):
    print(f"{name}: starting Basalt", flush=True)
    with engine(name, directory):
        (directory / "initial-memory.json").write_text(json.dumps(memory_sample(), indent=2), encoding="utf-8")
        request_json(TEST_PORT, "/health")
        measure(directory, "warmup", [user("Output a short sentence about tea.")], 24)
        if args.vision and name == "text-100k":
            print("  vision: skipped for the text-only profile", flush=True)
        elif args.vision:
            vision(directory)
        if not args.vision_only:
            prompt = SAKURA.read_text(encoding="utf-8-sig")
            for index in range(1, args.repeats + 1):
                measure(directory, f"sakura-{index}", [user(prompt)], 14000)
            if args.context:
                long_context(directory, args.context)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profiles", nargs="+", choices=PROFILE_OPTIONS)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--context", type=int, choices=[32000, 96000, 100000], default=100000)
    parser.add_argument("--vision", action="store_true")
    parser.add_argument("--vision-only", action="store_true")
    args = parser.parse_args()
    args.vision = args.vision or args.vision_only
    output = PROJECT / "runs" / run_id()
    print(f"Artifacts: {output}", flush=True)
    failures = 0
    for name in args.profiles:
        try:
            run_profile(name, output / name, args)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            failures += 1
            print(f"{name}: {type(error).__name__}: {error}", flush=True)
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
