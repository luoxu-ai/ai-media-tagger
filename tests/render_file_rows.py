from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from qt_app import MainWindow, apply_application_theme


def render(output: Path) -> bool:
    app = QApplication.instance() or QApplication([])
    if sys.platform == "win32":
        fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        # Offscreen Windows sessions may not register system fonts automatically.
        for filename in ("msyh.ttc", "msyhbd.ttc", "consola.ttf", "seguisym.ttf", "seguiemj.ttf"):
            font = fonts / filename
            if font.is_file():
                QFontDatabase.addApplicationFont(str(font))
        app.setFont(QFont("Microsoft YaHei UI", 10))
    window = MainWindow()
    paths = [
        Path(r"C:\示例图片\测试素材\演示视频_AI.mp4"),
        Path(r"C:\示例图片\测试素材\DEMO001_01_白底图.jpg"),
        Path(r"C:\示例图片\测试素材\DEMO001_02_卖点图_主要配件，简便还原.jpg"),
        Path(r"C:\示例图片\测试素材\DEMO001_03_卖点图_轻便随飞，活动自如.jpg"),
        Path(
            r"D:\演示目录\图片处理测试\用于测试界面显示的目录结构和长路径"
            r"\测试分组\正式图片\长文件名样本\超长产品资料目录\最终测试版本"
            r"\DEMO001_04_超长文件名_用于验证路径不会覆盖右侧处理状态标签.jpg"
        ),
    ]
    window.files = paths
    window.refresh({str(paths[2]).casefold(), str(paths[3]).casefold()})
    statuses = (
        ("已导出", "success"),
        ("未检测到人物", "skipped"),
        ("处理中", "processing"),
        ("等待处理", "pending"),
        ("未检测到人物", "skipped"),
    )
    for path, status in zip(paths, statuses):
        window._set_file_status(path, *status)
    window.resize(1180, 820)
    apply_application_theme()
    window.show()
    app.processEvents()
    output.parent.mkdir(parents=True, exist_ok=True)
    success = window.grab().save(str(output))
    window.close()
    return success


def main() -> int:
    parser = argparse.ArgumentParser(description="Render the actual UI with fictional media names.")
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parents[1] / "qa" / "ui-file-rows.png")
    options = parser.parse_args()
    # Don't read or overwrite the operator's actual task history or settings.
    with (
        patch("qt_app.persistent_session_path", return_value=None),
        patch("qt_app.MainWindow._load_latest_log"),
        patch("qt_app.selected_theme", return_value="light"),
    ):
        success = render(options.output)
    print(options.output)
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
