"""기준일 저장본을 서버가 스스로 받아 오기.

Be My Agent 플랫폼 안에서 MCP 서버를 띄우면(Git 빌드) 이미지를 만든 뒤에 커밋한 저장본은 이미지에 없다.
새 서버 릴리즈(보안 검수)를 다시 받지 않도록, 서버가 공개 저장소의 snapshots/<기준일>/ 을 받아 둔다.

- OURHOME_SNAPSHOT_SYNC_URL 이 비어 있으면 아무것도 하지 않는다(기본: 끔).
  값은 저장소 tar.gz 주소. 예: https://codeload.github.com/<owner>/<repo>/tar.gz/main
- 기준일 폴더가 이미 있으면 다시 받지 않는다. 한 번 받은 저장본은 서버가 꺼질 때까지 바뀌지 않는다
  (재실행 일관성: 저장소에 나중에 무엇을 올려도 이미 받은 답은 그대로).
- 기준일 폴더가 저장소에 아직 없으면(12/8 저장 전) 30분마다 다시 확인한다.
- 앱 폴더에 쓸 수 없으면 임시 폴더에 풀고 config.SNAPSHOT_DIR 을 그쪽으로 바꾼다.
"""
from __future__ import annotations

import io
import logging
import os
import shutil
import tarfile
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from . import config

log = logging.getLogger("ourhome.snapsync")
RETRY_SECONDS = 1800
MAX_BYTES = 200 * 1024 * 1024


def sync_url() -> str:
    return os.environ.get("OURHOME_SNAPSHOT_SYNC_URL", "").strip()


def _writable_root() -> Path:
    root = config.SNAPSHOT_DIR
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe = root / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return root
    except OSError:
        alt = Path(tempfile.gettempdir()) / "ourhome-snapshots"
        alt.mkdir(parents=True, exist_ok=True)
        for d in root.iterdir() if root.is_dir() else []:  # 이미지에 든 저장본도 함께 쓴다
            if d.is_dir() and not (alt / d.name).exists():
                shutil.copytree(d, alt / d.name)
        return alt


def extract(tar_bytes: bytes, date: str, dest_root: Path) -> int:
    """tar.gz 안의 '<최상위>/snapshots/<date>/...' 파일만 dest_root/<date>/ 에 푼다. 푼 파일 수를 돌려준다.
    다 푼 뒤 한 번에 이름을 바꿔서, 반쯤 풀린 폴더를 재생하는 일이 없게 한다."""
    tmp = dest_root / f".{date}.partial"
    if tmp.exists():
        shutil.rmtree(tmp)
    count = 0
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tf:
        for m in tf.getmembers():
            parts = Path(m.name).parts
            if len(parts) < 4 or parts[1] != "snapshots" or parts[2] != date or not m.isfile():
                continue
            rel = Path(*parts[3:])
            if ".." in rel.parts or rel.is_absolute():
                continue
            target = tmp / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            src = tf.extractfile(m)
            if src is None:
                continue
            target.write_bytes(src.read())
            count += 1
    if count == 0:
        if tmp.exists():
            shutil.rmtree(tmp)
        return 0
    final = dest_root / date
    if final.exists():  # 다른 쪽이 먼저 받았으면 그대로 둔다
        shutil.rmtree(tmp)
        return 0
    os.replace(tmp, final)
    return count


def _download(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "ourhome-care-agent"})
    with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310  # 고정된 공개 저장소 주소
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("저장소 파일이 너무 큽니다")
    return data


def sync_once(date: str | None = None, url: str | None = None, fetch=_download) -> bool:
    """기준일 저장본이 준비되었으면 True."""
    date = date or config.JUDGING_BASE_DATE
    url = url if url is not None else sync_url()
    if (config.SNAPSHOT_DIR / date).is_dir():
        return True
    if not url:
        return False
    root = _writable_root()
    if root != config.SNAPSHOT_DIR:
        config.SNAPSHOT_DIR = root
        if (root / date).is_dir():
            return True
    n = extract(fetch(url), date, root)
    if n:
        log.info("기준일 저장본 %s 받음: 파일 %d개 → %s", date, n, root)
    return (root / date).is_dir()


def _loop() -> None:
    while True:
        try:
            if sync_once():
                return
            log.info("기준일 저장본이 아직 저장소에 없어요. %d초 뒤 다시 확인", RETRY_SECONDS)
        except Exception as e:  # noqa: BLE001  # 받기 실패는 답에 영향 없음(실시간으로 답함)
            log.warning("기준일 저장본 받기 실패: %s", type(e).__name__)
        time.sleep(RETRY_SECONDS)


def start() -> None:
    if not sync_url():
        return
    threading.Thread(target=_loop, name="snapsync", daemon=True).start()
