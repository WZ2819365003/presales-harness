"""命令行（旧入口）。已迁到 presales 命令（P1）：uv run presales <命令>。"""
import sys

from presales.cli import main

if __name__ == "__main__":
    sys.exit(main())
