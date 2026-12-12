"""Make the everyday battery round's video clip (owner 2026-12-12): our own drawn frames, 1080p 30 fps H.264 MP4,
10 s, looped by the round. Run once by the developer (Windows: Qt's FFmpeg encodes H.264 through Media Foundation);
the clip is kept in app/assets/everyday/clip.mp4. Every system decodes H.264 (Qt's FFmpeg)."""
import math
import random
import sys
from pathlib import Path

from PySide6.QtCore import QEventLoop, QPointF, QRectF, QSize, QTimer, QUrl, Qt
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter
from PySide6.QtMultimedia import QMediaCaptureSession, QMediaFormat, QMediaRecorder, QVideoFrame, QVideoFrameInput
from PySide6.QtWidgets import QApplication

W, H, FPS, SECONDS = 1920, 1080, 30, 10
OUT = Path(__file__).resolve().parent.parent / "app" / "assets" / "everyday" / "clip.mp4"


def frame(n: int, dots) -> QImage:
    t = n / FPS
    img = QImage(W, H, QImage.Format_RGB32)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    g = QLinearGradient(0, 0, W, H)
    g.setColorAt(0, QColor.fromHsvF((0.55 + 0.05 * math.sin(t)) % 1, 0.6, 0.35))
    g.setColorAt(1, QColor.fromHsvF((0.08 + 0.05 * math.cos(t * 0.7)) % 1, 0.7, 0.55))
    p.fillRect(img.rect(), g)
    for i, (x, y, r, s) in enumerate(dots):                 # moving detail, like a real scene's texture
        p.setBrush(QColor.fromHsvF((i * 0.013 + t * 0.05) % 1, 0.5, 0.9, 0.6))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF((x + s * t * 60) % W, (y + math.sin(t + i) * 40) % H), r, r)
    p.save()
    p.translate(W / 2, H / 2)
    p.rotate(t * 36)
    p.setBrush(QColor(255, 165, 31, 200))
    p.drawRoundedRect(QRectF(-220, -220, 440, 440), 40, 40)
    p.restore()
    p.setPen(QColor(242, 240, 235))
    p.setFont(QFont("Sans", 64, QFont.Bold))
    p.drawText(QRectF(0, H - 220 - (t * 30) % 200, W, 200), Qt.AlignCenter, f"DetailsBench everyday round  {t:05.2f}")
    p.end()
    return img


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    rng = random.Random(7)
    dots = [(rng.uniform(0, W), rng.uniform(0, H), rng.uniform(4, 28), rng.uniform(-3, 3)) for _ in range(900)]
    session = QMediaCaptureSession()
    feed = QVideoFrameInput()
    session.setVideoFrameInput(feed)
    rec = QMediaRecorder()
    session.setRecorder(rec)
    fmt = QMediaFormat(QMediaFormat.MPEG4)
    fmt.setVideoCodec(QMediaFormat.VideoCodec.H264)
    rec.setMediaFormat(fmt)
    rec.setVideoResolution(QSize(W, H))
    rec.setVideoFrameRate(FPS)
    rec.setVideoBitRate(3_000_000)
    rec.setEncodingMode(QMediaRecorder.AverageBitRateEncoding)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    rec.setOutputLocation(QUrl.fromLocalFile(str(OUT)))
    state = {"n": 0}

    def push():
        while state["n"] < FPS * SECONDS:
            vf = QVideoFrame(frame(state["n"], dots))
            vf.setStartTime(int(state["n"] * 1e6 / FPS))
            vf.setEndTime(int((state["n"] + 1) * 1e6 / FPS))
            if not feed.sendVideoFrame(vf):
                return                                      # full: readyToSendVideoFrame calls again
            state["n"] += 1
        rec.stop()
    feed.readyToSendVideoFrame.connect(push)
    done = QEventLoop()
    rec.recorderStateChanged.connect(lambda s: done.quit() if s == QMediaRecorder.StoppedState else None)
    rec.errorOccurred.connect(lambda e, s: (print("error", s), done.quit()))
    rec.record()
    QTimer.singleShot(0, push)
    QTimer.singleShot(600_000, done.quit)
    done.exec()
    print(OUT, OUT.stat().st_size if OUT.exists() else "missing", state["n"], "frames")
    return 0


if __name__ == "__main__":
    sys.exit(main())
