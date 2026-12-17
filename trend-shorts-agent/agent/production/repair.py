"""🔧 이미 만든 영상의 '소리 끊김' 고치기.

예전 버전은 마지막 단계에서 FFmpeg loudnorm 으로 음량을 맞췄는데, FFmpeg 버전에 따라 오디오가 3초씩 통째로
빠진 영상이 나왔다 (PC 플레이어는 남은 소리를 이어서 틀어 티가 안 나지만, YouTube 는 그 자리를 무음으로 둠).
영상 화면은 그대로 두고, 작업 폴더에 남아 있는 믹스 음성(work/mix.wav)으로 소리만 다시 붙인다.
"""
from __future__ import annotations

import logging
import shutil
from pathlib import Path

log = logging.getLogger(__name__)
HOLE_SEC = 0.2


def audio_hole(video: Path) -> float:
    """오디오 구멍 길이(초). 0 에 가까우면 정상."""
    from .composer import probe
    return float(probe(video).get("audio_max_packet") or 0.0)


def reattach_audio(video: Path, mix: Path, loudness: float = -14.0) -> Path:
    """화면은 복사(재인코딩 없음), 소리만 새로 붙임. 원본은 final_소리끊김_원본.mp4 로 남겨 둠."""
    from .composer import SR, normalize_loudness, probe, run_ffmpeg
    dur = probe(video)["duration"]
    norm = video.with_name("fixed_audio.wav")
    tmp = video.with_name("fixed.mp4")
    normalize_loudness(mix, norm, loudness)
    run_ffmpeg(["-i", str(video), "-i", str(norm), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                "-c:a", "aac", "-b:a", "192k", "-ar", str(SR), "-t", f"{dur:.3f}", "-movflags", "+faststart",
                str(tmp)])
    norm.unlink(missing_ok=True)
    if audio_hole(tmp) > HOLE_SEC:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("다시 붙인 소리에도 구멍이 있습니다")
    backup = video.with_name(video.stem + "_소리끊김_원본.mp4")
    if not backup.exists():
        shutil.copy(video, backup)
    tmp.replace(video)
    return video


def fix_all(settings, fix: bool = True) -> list[dict]:
    """만든 영상 전부 검사 → 구멍 있는 것은 (fix 면) 고침. 결과 목록 반환."""
    from ..models import Production, Script, session_scope
    out = []
    with session_scope(settings.db_url) as ses:
        rows = ses.query(Production).filter(Production.status.in_(["produced", "uploaded"])).all()
        for prod in rows:
            vp = Path(prod.video_path or "")
            if not vp.exists():
                continue
            script = ses.get(Script, prod.script_id)
            title = (script.json or {}).get("title", "") if script else ""
            try:
                hole = audio_hole(vp)
            except Exception as e:  # noqa: BLE001
                out.append({"id": prod.id, "title": title, "status": "검사 실패", "detail": str(e)[:200]})
                continue
            item = {"id": prod.id, "title": title, "hole": round(hole, 2), "uploaded": prod.status == "uploaded",
                    "path": str(vp)}
            if hole <= HOLE_SEC:
                out.append({**item, "status": "정상"})
                continue
            mix = vp.parent / "work" / "mix.wav"
            if not fix:
                out.append({**item, "status": "끊김 있음"})
            elif not mix.exists():
                out.append({**item, "status": "끊김 있음 · 작업 파일이 없어 못 고침 (다시 제작 필요)"})
            else:
                loud = float(((script.json or {}).get("edit") or {}).get("loudness", -14.0)) if script else -14.0
                try:
                    reattach_audio(vp, mix, loud)
                    out.append({**item, "status": "고침"})
                except Exception as e:  # noqa: BLE001
                    out.append({**item, "status": "고치기 실패", "detail": str(e)[:200]})
            log.info("#%d %s → %s", prod.id, title, out[-1]["status"])
    return out
