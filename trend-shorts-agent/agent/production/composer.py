"""FFmpeg 합성: 장면 클립(켄번스 + 상단 타이틀) → 이어붙이기 → 자막 번인 + 내레이션/BGM(덕킹) 믹스 → final.mp4."""
from __future__ import annotations

import json
import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

log = logging.getLogger(__name__)
SR = 44100


def run_ffmpeg(args: list[str]) -> None:
    from ..tools import run_text, tool
    proc = run_text([tool("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error", *args])
    if proc.returncode != 0 and "Color spaces" in (proc.stderr or ""):
        # 최신 FFmpeg 는 드문 색 공간(ycgco 등)으로 표시된 영상을 변환하지 못함 → 그 소스만 표준(bt709)으로 바꿔 다시
        fixed = _fix_color_inputs(args)
        if fixed != args:
            log.warning("소스 영상의 색 공간 표시를 표준(bt709)으로 바꿔 다시 시도합니다")
            proc = run_text([tool("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error", *fixed])
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg 실패: {proc.stderr[-1500:]}")


# 최신 FFmpeg 의 크기·형식 변환(swscale)이 받아들이는 색 공간
OK_COLORSPACES = {"", "unknown", "gbr", "bt709", "fcc", "bt470bg", "smpte170m", "smpte240m", "bt2020nc"}


def color_space(path: Path) -> str:
    from ..tools import run_text, tool
    out = run_text([tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=color_space",
                    "-of", "csv=p=0", str(path)]).stdout or ""
    return out.strip().split(",")[0].strip()


def normalize_colors(src: Path) -> Path:
    """색 공간 표시만 bt709 로 바꾼 사본 (한 번 만들면 다시 씀). 원래 소리는 쓰지 않으므로 뺌."""
    from ..tools import run_text, tool
    image = src.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff")
    dst = src.with_name(f"{src.stem}_bt709{'.png' if image else '.mp4'}")
    if dst.exists() and dst.stat().st_size > 0:
        return dst
    enc = [] if image else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", "-an"]
    proc = run_text([tool("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-vf",
                     "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709", *enc, str(dst)])
    if proc.returncode != 0:
        dst.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg 실패 (색 공간 바꾸기): {proc.stderr[-800:]}")
    return dst


def _fix_color_inputs(args: list[str]) -> list[str]:
    out = list(args)
    for i, a in enumerate(args[:-1]):
        if a != "-i":
            continue
        p = Path(args[i + 1])
        if p.is_file() and color_space(p) not in OK_COLORSPACES:
            out[i + 1] = str(normalize_colors(p))
    return out


# ---------------------------------------------------------------- 영상
CARTOON_FILTER = (  # 색 단순화 + 검은 외곽선 → 만화 느낌 (속도 위해 절반 해상도에서 처리 후 확대)
    "scale=iw/2:ih/2,split[ca][cb];[cb]median=radius=2,lutrgb=r='floor(val/40)*40+20':g='floor(val/40)*40+20':"
    "b='floor(val/40)*40+20',eq=saturation=1.5:contrast=1.08,format=gbrp[cp];"
    "[ca]edgedetect=low=0.04:high=0.12,negate,erosion,format=gbrp[ce];"
    "[cp][ce]blend=all_mode=multiply,scale=iw*2:ih*2:flags=bicubic")


def _style_chain(w: int, h: int, style: str, cartoonize: bool) -> str:
    """배경 영상 뒤에 붙는 스타일 효과 (쉼표로 시작)."""
    chain = ""
    if cartoonize:
        chain += "," + CARTOON_FILTER
    if style == "dynamic":  # 장면 시작 0.25초 흔들림 → 빠른 전환 느낌
        sw, sh = int(w * 1.04) // 2 * 2, int(h * 1.04) // 2 * 2
        chain += (f",scale={sw}:{sh},crop={w}:{h}:x='(iw-ow)/2+if(lt(t,0.25),18*sin(t*70),0)'"
                  f":y='(ih-oh)/2+if(lt(t,0.25),12*cos(t*60),0)'")
    return chain


def render_frame_scene(media: Path, background: Path, duration: float, out: Path, idx: int,
                       size: tuple[int, int], fps: int, kind: str, top: Path | None = None,
                       band: tuple[int, int] | None = None, align_end: bool = False, zoom: bool = True) -> None:
    """액자형: 불투명 배경 PNG 위, 가운데 16:9 자리에 영상·사진을 끼워 넣음 (살짝 줌/팬).
    band: (y, 높이) 영상 자리 (🔁 루프 쇼츠는 화면 대부분). align_end: 클립의 **끝** 부분을 씀
    (루프 마지막 장면이 첫 장면 바로 앞에서 끝나게). zoom=False: 줌 없이 (루프 이음매가 튀지 않게)."""
    from .visuals import FRAME_BAND_H, FRAME_BAND_Y
    w, h = size
    sy = h / 1920
    if band:
        by, bh = band[0], band[1] // 2 * 2
    else:
        bh, by = int(FRAME_BAND_H * sy) // 2 * 2, int(FRAME_BAND_Y * sy)
    bw = w
    n = max(int(round(duration * fps)), 1)
    if kind == "video":
        z = (f",scale=w='{bw}*(1+0.05*t/{max(duration, 0.1):.3f})':h=-2:eval=frame,crop={bw}:{bh}" if zoom else "")
        # 루프 쇼츠: 짧은 클립을 처음부터 되풀이하지 않고 마지막 화면을 잠깐 유지
        pad = f",tpad=stop_mode=clone:stop_duration={duration:.3f}" if band else ""
        media_chain = (f"[0:v]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},fps={fps}"
                       f"{pad}{z},setsar=1[m]")
        if align_end:   # 끝에서 duration 초 앞부터 (클립이 더 짧으면 처음부터 + 마지막 화면 유지)
            src_len = probe_duration(media)
            inputs = ["-ss", f"{max(src_len - duration, 0):.3f}", "-i", str(media)]
        else:
            inputs = ["-i", str(media)] if band else ["-stream_loop", "-1", "-i", str(media)]
    else:
        sw, sh = int(bw * 1.5) // 2 * 2, int(bh * 1.5) // 2 * 2
        z = f"1+0.08*on/{n}" if idx % 2 == 0 else f"1.08-0.08*on/{n}"
        if band:   # 🔁 루프: 마지막 장면은 줌아웃해 1.0 에서 끝나고, 첫 장면은 1.0 에서 줌인 시작 → 이음매가 매끄럽게
            z = f"1.08-0.08*on/{n}" if align_end else f"1+0.08*on/{n}"
        media_chain = (f"[0:v]scale={sw}:{sh}:force_original_aspect_ratio=increase,crop={sw}:{sh},"
                       f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={n}:s={bw}x{bh}:fps={fps},setsar=1[m]")
        inputs = ["-loop", "1", "-i", str(media)]
    fc = f"{media_chain};[1:v]format=rgba[bg];[bg][m]overlay=0:{by}"
    extra = []
    if top is not None:  # 영상 위에 올릴 그래픽 (마지막 장면 구독·좋아요 버튼 등)
        fc += "[base];[2:v]format=rgba,fade=in:st=0:d=0.3:alpha=1[top];[base][top]overlay=0:0"
        extra = ["-loop", "1", "-i", str(top)]
    fc += ",format=yuv420p[v]"
    run_ffmpeg([*inputs, "-loop", "1", "-i", str(background), *extra, "-filter_complex", fc, "-map", "[v]", "-an",
                "-frames:v", str(n), "-r", str(fps), "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", str(out)])


def probe_duration(path: Path) -> float:
    from ..tools import run_text, tool
    out = run_text([tool("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
                   check=True).stdout
    try:
        return float(json.loads(out)["format"]["duration"])
    except (KeyError, ValueError, TypeError):
        return 0.0


def render_scene(image: Path, overlay: Path, duration: float, out: Path, idx: int,
                 size: tuple[int, int] = (1080, 1920), fps: int = 30, kind: str = "image",
                 style: str = "classic", cartoonize: bool = False, top: Path | None = None,
                 band: tuple[int, int] | None = None, align_end: bool = False) -> None:
    if style == "frame" or band:
        render_frame_scene(image, overlay, duration, out, idx, size, fps, kind, top, band=band,
                           align_end=align_end, zoom=not band)
        return
    w, h = size
    n = max(int(round(duration * fps)), 1)
    fx = _style_chain(w, h, style, cartoonize)
    # 오버레이(제목·카드)는 장면 시작에 0.25초 페이드 인 → 툭 튀어나오는 느낌
    ov = "[1:v]format=rgba,fade=in:st=0:d=0.25:alpha=1[ov];" if style != "classic" else "[1:v]null[ov];"
    if kind == "video":
        # 실제 촬영 클립: 9:16 로 꽉 차게 크롭, 짧으면 반복, 원본 오디오 제거, 살짝 줌인으로 움직임 보강
        fc = (f"{ov}[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={fps},"
              f"scale=w='{w}*(1+0.06*t/{max(duration, 0.1):.3f})':h=-2:eval=frame,crop={w}:{h}{fx},setsar=1[bg];"
              f"[bg][ov]overlay=0:0,format=yuv420p[v]")
        run_ffmpeg(["-stream_loop", "-1", "-i", str(image), "-loop", "1", "-i", str(overlay), "-filter_complex", fc,
                    "-map", "[v]", "-an", "-frames:v", str(n), "-r", str(fps), "-c:v", "libx264",
                    "-preset", "veryfast", "-crf", "18", str(out)])
        return
    sw, sh = int(w * 1.5) // 2 * 2, int(h * 1.5) // 2 * 2  # 업스케일 후 zoompan → 떨림 감소
    motion = idx % 4
    if motion == 0:  # 중앙 줌인
        z, x, y = f"1+0.12*on/{n}", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    elif motion == 1:  # 줌아웃
        z, x, y = f"1.12-0.12*on/{n}", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    elif motion == 2:  # 좌→우 팬
        z, x, y = "1.12", f"(iw-iw/zoom)*on/{n}", "ih/2-(ih/zoom/2)"
    else:  # 아래→위 팬
        z, x, y = "1.12", "iw/2-(iw/zoom/2)", f"(ih-ih/zoom)*(1-on/{n})"
    fc = (f"{ov}[0:v]scale={sw}:{sh},zoompan=z='{z}':x='{x}':y='{y}':d={n}:s={w}x{h}:fps={fps}{fx},setsar=1[bg];"
          f"[bg][ov]overlay=0:0,format=yuv420p[v]")
    run_ffmpeg(["-loop", "1", "-i", str(image), "-loop", "1", "-i", str(overlay), "-filter_complex", fc,
                "-map", "[v]", "-frames:v", str(n), "-r", str(fps), "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "18", str(out)])


def concat_videos(parts: list[Path], out: Path) -> None:
    lst = out.with_suffix(".txt")
    lst.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in parts), encoding="utf-8")
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out)])


# 장면 사이 전환: 매번 다른 종류 (같은 것이 이어지지 않게), 5종 이상 섞임
SCENE_TRANSITIONS = ["fade", "slideleft", "circleopen", "wiperight", "dissolve", "slideup", "radial", "smoothleft",
                     "hblur", "fadeblack"]


def pick_transitions(n: int, seed: int = 0) -> list[str]:
    """n 개 전환 종류: 이웃끼리 겹치지 않고, 가능한 한 다양하게 (n≥5 면 5종 이상)."""
    import random as _r
    rng = _r.Random(seed)
    pool, out = [], []
    for _ in range(n):
        if not pool:
            pool = SCENE_TRANSITIONS[:]
            rng.shuffle(pool)
        t = pool.pop()
        if out and t == out[-1] and pool:
            pool.insert(0, t)
            t = pool.pop()
        out.append(t)
    return out


def xfade_concat(clips: list[Path], lengths: list[float], transitions: list[str], d: float, out: Path,
                 fps: int = 30) -> list[float]:
    """장면 클립을 전환 효과로 잇는다. clips[1:] 은 d 초 더 길게 만들어 두면 전체 길이·음성 싱크가 그대로 유지된다.
    전환은 다음 장면 음성이 시작하기 d 초 전에 시작해 음성 시작 순간에 끝난다. 전환 시작 시각 목록 반환."""
    inputs, fc = [], []
    for i, c in enumerate(clips):
        inputs += ["-i", str(c)]
        fc.append(f"[{i}:v]fps={fps},settb=AVTB,format=yuv420p[c{i}]")
    last, acc, times = "c0", lengths[0], []
    for i in range(1, len(clips)):
        off = acc - d
        times.append(round(off, 3))
        fc.append(f"[{last}][c{i}]xfade=transition={transitions[i - 1]}:duration={d}:offset={off:.3f}[x{i}]")
        last, acc = f"x{i}", acc + lengths[i] - d
    fc.append(f"[{last}]null[v]")
    run_ffmpeg([*inputs, "-filter_complex", ";".join(fc), "-map", "[v]", "-an", "-r", str(fps), "-c:v", "libx264",
                "-preset", "veryfast", "-crf", "18", str(out)])
    return times


def measure_loudness(path: Path) -> dict:
    """통합 음량(LUFS)·최대 실제 피크(dBTP) — 들은 것이 아니라 잰 값."""
    from ..tools import run_text, tool
    proc = run_text([tool("ffmpeg"), "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0",
                     "-af", "ebur128=peak=true", "-f", "null", "-"])
    err = proc.stderr or ""
    tail = err[err.rfind("Summary:"):] if "Summary:" in err else err
    i = re.search(r"I:\s+(-?[\d.]+) LUFS", tail)
    p = re.search(r"Peak:\s+(-?[\d.]+|-inf) dBFS", tail)
    return {"lufs": float(i.group(1)) if i else None,
            "true_peak_db": float(p.group(1)) if p and p.group(1) != "-inf" else None}


def filter_path(p: Path) -> str:
    """ffmpeg 필터 인자용 경로 (Windows 드라이브 문자 C: 의 콜론·역슬래시 이스케이프)."""
    return Path(p).resolve().as_posix().replace(":", r"\:").replace("'", r"\'")


# ---------------------------------------------------------------- 오디오
@dataclass
class Segment:
    start: float
    end: float


def speech_segments(word_times: list[tuple[float, float]], merge_gap: float = 0.3) -> list[Segment]:
    segs: list[Segment] = []
    for s, e in sorted(word_times):
        if segs and s - segs[-1].end <= merge_gap:
            segs[-1].end = max(segs[-1].end, e)
        else:
            segs.append(Segment(s, e))
    return segs


def duck_envelope(n: int, segments: list[Segment], duck_db: float, ramp: float = 0.12) -> np.ndarray:
    """말하는 구간은 duck_db 만큼 감소, 문장 사이 공백에서는 원래 레벨로 부드럽게 복귀."""
    mask = np.zeros(n, dtype=np.float32)
    for sg in segments:
        mask[max(int(sg.start * SR), 0): min(int(sg.end * SR), n)] = 1
    k = max(int(ramp * SR), 1)
    mask = np.convolve(mask, np.ones(k, dtype=np.float32) / k, mode="same")
    duck = 10 ** (duck_db / 20)
    return 1 - (1 - duck) * np.clip(mask, 0, 1)


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(x ** 2))) if x.size else 0.0


def mix_audio(narration: Path, bgm: Path | None, segments: list[Segment], out: Path, total: float,
              bgm_volume: float, duck_db: float) -> dict:
    """bgm_volume: '말하는 동안' BGM RMS 가 내레이션 RMS 의 몇 배인지 (0.08 ≈ -22dB). 공백에선 |duck_db| 만큼 올라온다."""
    n = int(round(total * SR))
    voice, sr = sf.read(str(narration), dtype="float32", always_2d=True)
    assert sr == SR
    voice = voice.mean(axis=1)
    voice = voice[:n] if len(voice) >= n else np.pad(voice, (0, n - len(voice)))
    active = np.abs(voice) > 1e-3
    v_rms = _rms(voice[active]) or 1e-6
    voice *= 10 ** (-18 / 20) / v_rms  # 내레이션 -18 dBFS RMS 로 정규화
    mix = np.stack([voice, voice], axis=1)
    info = {"bgm": False}
    if bgm is not None:
        music, sr = sf.read(str(bgm), dtype="float32", always_2d=True)
        if music.shape[1] == 1:
            music = np.repeat(music, 2, axis=1)
        music = music[:n] if len(music) >= n else np.pad(music, ((0, n - len(music)), (0, 0)))
        m_rms = _rms(music) or 1e-6
        speaking_level = bgm_volume * 10 ** (-18 / 20)
        gain = speaking_level / (m_rms * 10 ** (duck_db / 20))  # 덕킹된 상태에서 speaking_level 이 되도록
        env = duck_envelope(n, segments, duck_db)
        mix += music * gain * env[:, None]
        info = {"bgm": True, "bgm_gain": round(gain, 4), "duck_db": duck_db}
    peak = float(np.max(np.abs(mix))) or 1e-9
    if peak > 0.95:
        mix *= 0.95 / peak
    sf.write(str(out), mix, SR, subtype="PCM_16")
    return info


def sfx(kind: str) -> np.ndarray:
    """직접 합성한 효과음 (저작권 걱정 없음). whoosh: 휙 / pop: 뽁."""
    rng = np.random.default_rng(7)
    if kind == "pop":
        n = int(0.12 * SR)
        t = np.arange(n) / SR
        f = 700 + 900 * t / t[-1]
        return (0.5 * np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 30)).astype(np.float32)
    n = int(0.35 * SR)
    t = np.arange(n) / SR
    noise = rng.standard_normal(n).astype(np.float32)
    k = np.clip((8 + 40 * t / t[-1]).astype(int), 1, 64)  # 점점 밝아지는 바람 소리
    out = np.empty(n, dtype=np.float32)
    acc = np.cumsum(np.concatenate([[0], noise]))
    for i in range(n):
        j = max(0, i - k[i])
        out[i] = (acc[i + 1] - acc[j]) / (i + 1 - j)
    env = np.sin(np.pi * t / t[-1]) ** 2
    return (out * env * 2.5).astype(np.float32)


def add_sfx(mix_path: Path, times: list[float], kind: str, gain_db: float = -10) -> None:
    """장면 전환 시점에 효과음 얹기."""
    audio, sr = sf.read(str(mix_path), dtype="float32", always_2d=True)
    s = sfx(kind)
    s = s / (np.max(np.abs(s)) or 1) * 10 ** (gain_db / 20)
    for t in times:
        a = max(int((t - (0.15 if kind == "whoosh" else 0)) * sr), 0)
        b = min(a + len(s), len(audio))
        if b > a:
            audio[a:b] += s[: b - a, None]
    peak = float(np.max(np.abs(audio))) or 1
    if peak > 0.98:
        audio *= 0.98 / peak
    sf.write(str(mix_path), audio, sr, subtype="PCM_16")


# ---------------------------------------------------------------- 최종
def normalize_loudness(src: Path, dst: Path, target_lufs: float = -14.0, ceiling_db: float = -1.5) -> dict:
    """음량 맞추기를 FFmpeg loudnorm 대신 직접: 통합 음량을 재서 한 번에 키우고/줄이고, 넘치는 곳만 살짝 누른다.
    (loudnorm 은 3초 단위로 처리해서, FFmpeg 버전에 따라 오디오 중간 3초가 통째로 빠진 영상이 나왔다 —
     PC 플레이어는 이어서 틀어 모르지만 YouTube 에서는 그 자리가 무음으로 끊김)"""
    data, sr = sf.read(str(src), dtype="float32", always_2d=True)
    m = measure_loudness(src)
    gain_db = (target_lufs - m["lufs"]) if m.get("lufs") is not None else 0.0
    gain_db = max(min(gain_db, 20.0), -20.0)
    data = data * np.float32(10 ** (gain_db / 20))
    ceil = np.float32(10 ** (ceiling_db / 20))
    # 넘치는 곳만 부드럽게 누르기 (10ms 덩어리별 감쇠량 → 이웃 덩어리와 최소값 → 샘플마다 이어지게)
    blk = max(int(sr * 0.01), 1)
    n = len(data)
    nb = -(-n // blk)
    peaks = np.abs(np.pad(data, ((0, nb * blk - n), (0, 0)))).max(axis=1).reshape(nb, blk).max(axis=1)
    g = np.minimum(1.0, ceil / np.maximum(peaks, 1e-9))
    g = np.minimum(g, np.minimum(np.r_[g[1:], 1.0], np.r_[1.0, g[:-1]]))
    env = np.interp(np.arange(n), np.arange(nb) * blk + blk / 2, g).astype(np.float32)
    data = np.clip(data * env[:, None], -ceil, ceil)
    sf.write(str(dst), data, sr, subtype="PCM_16")
    return {"measured_lufs": m.get("lufs"), "gain_db": round(gain_db, 2), "limited": bool((g < 1).any())}


def finalize(video: Path, audio: Path, out: Path, total: float, ass: Path | None, fonts_dir: Path | None,
             fps: int = 30, progress_bar: bool = False, size: tuple[int, int] = (1080, 1920),
             bar_color: str = "0xFFD400", bar_h: int = 14, loudness: float = -14.0) -> None:
    vf = "null"
    if ass is not None:
        vf = f"ass='{filter_path(ass)}'" + (f":fontsdir='{filter_path(fonts_dir)}'" if fonts_dir else "")
    video_fc = f"[0:v]{vf},format=yuv420p[v]"
    if progress_bar:  # 화면 맨 아래 노란 진행 막대 (왼쪽에서 오른쪽으로 차오름)
        video_fc = (f"[0:v]{vf}[v0];color=c={bar_color}:s={size[0]}x{bar_h}:r={fps}[bar];"
                    f"[v0][bar]overlay=x='-W+W*t/{max(total, 0.1):.3f}':y=H-{bar_h}:shortest=1,format=yuv420p[v]")
    norm = Path(out).with_name(Path(out).stem + "_audio.wav")
    normalize_loudness(Path(audio), norm, loudness)
    run_ffmpeg(["-i", str(video), "-i", str(norm), "-filter_complex", video_fc,
                "-map", "[v]", "-map", "1:a", "-t", f"{total:.3f}", "-r", str(fps), "-ar", str(SR),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart", str(out)])
    norm.unlink(missing_ok=True)


def probe(path: Path) -> dict:
    from ..tools import run_text, tool
    out = run_text([tool("ffprobe"), "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height",
                    "-of", "json", str(path)], check=True).stdout
    data = json.loads(out)
    v = next((s for s in data["streams"] if s["codec_type"] == "video"), {})
    has_audio = any(s["codec_type"] == "audio" for s in data["streams"])
    vd = run_text([tool("ffmpeg"), "-hide_banner", "-i", str(path), "-af", "volumedetect", "-vn", "-f", "null",
                   "-"]).stderr
    mx = re.search(r"max_volume: (-?[\d.]+) dB", vd)
    mean = re.search(r"mean_volume: (-?[\d.]+) dB", vd)
    gap = 0.0
    if has_audio:   # 오디오 구멍: 패킷 하나가 비정상적으로 김 (보통 0.023초) → YouTube 에서 그만큼 소리가 끊김
        pk = run_text([tool("ffprobe"), "-v", "error", "-select_streams", "a:0", "-show_entries",
                       "packet=duration_time", "-of", "csv=p=0", str(path)]).stdout
        gap = max((float(x) for x in pk.split() if re.fullmatch(r"[\d.]+", x)), default=0.0)
    return {"audio_max_packet": gap,
            "duration": float(data["format"]["duration"]), "width": v.get("width"), "height": v.get("height"),
            "has_audio": has_audio, "max_volume_db": float(mx.group(1)) if mx else None,
            "mean_volume_db": float(mean.group(1)) if mean else None}


SHORTS_MAX_SECONDS = 180   # YouTube Shorts 최대 길이 (2024년 10월부터 3분)


def validate(info: dict, max_seconds: float, size: tuple[int, int]) -> list[str]:
    """max_seconds(목표 길이)를 조금 넘는 건 경고만 — Shorts 는 3분까지 올라가므로 그보다 길 때만 실패."""
    errs = []
    if info["duration"] > SHORTS_MAX_SECONDS + 0.05:
        errs.append(f"길이 초과 {info['duration']:.2f}s > {SHORTS_MAX_SECONDS}s (YouTube Shorts 최대 3분)")
    elif info["duration"] > max_seconds + 0.05:
        log.warning("목표 길이보다 김 %.2fs > %ss — Shorts 는 3분까지 되므로 그대로 둡니다", info["duration"], max_seconds)
    if (info["width"], info["height"]) != tuple(size):
        errs.append(f"해상도 {info['width']}x{info['height']} != {size[0]}x{size[1]}")
    if not info["has_audio"]:
        errs.append("오디오 없음")
    elif info.get("audio_max_packet", 0) > 0.2:
        errs.append(f"오디오 중간에 {info['audio_max_packet']:.1f}초 구멍 (YouTube 에서 소리가 끊김)")
    elif info["max_volume_db"] is None or info["max_volume_db"] > 0.0:
        errs.append(f"오디오 클리핑 의심 (peak {info['max_volume_db']} dB)")
    elif info["mean_volume_db"] is not None and info["mean_volume_db"] < -50:
        errs.append(f"오디오가 거의 무음 (mean {info['mean_volume_db']} dB)")
    return errs


def apply_watermark(video: Path, png: Path) -> None:
    tmp = video.with_name(video.stem + "_wm.mp4")
    run_ffmpeg(["-i", str(video), "-loop", "1", "-i", str(png), "-filter_complex",
                "[0:v][1:v]overlay=0:0:shortest=1,format=yuv420p[v]", "-map", "[v]", "-map", "0:a",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "copy", "-movflags", "+faststart",
                str(tmp)])
    tmp.replace(video)
