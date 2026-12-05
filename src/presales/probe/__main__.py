"""从只读运行目录生成看板回放，可将标准输出重定向为 JSON 文件。"""

import argparse
import json
import sys
from pathlib import Path

from presales.probe.archive import read_archive
from presales.service.board_replay import board_replay


def main() -> None:
    """将归档还原为工作台回放帧。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path, help="含 status.json 的运行目录")
    archive = parser.parse_args().run_dir
    job = read_archive(archive)
    try:
        result = board_replay(archive, job["events"])
    except ValueError as error:
        parser.error(str(error))
    json.dump({**result, "events": job["events"]}, sys.stdout, ensure_ascii=False)
    print()


if __name__ == "__main__":
    main()
