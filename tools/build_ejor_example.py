"""Export the EJOR paper's two carefully distinguished example schedules.

Run from any directory:
    python tools/build_ejor_example.py
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.data.ejor_paper_example import read_example, make_schedule, export_example


def main() -> None:
    paths = export_example(ROOT)
    for mode in ('figure6', 'table3'):
        s = make_schedule(read_example(ROOT), mode)
        print(f'{mode:8}: 2 jobs, 4 operations, 2 vehicles; Cmax={s.makespan:g}; '
              f'directed-road co-occupancies={len(s.conflicts)}')
    print(f'Exported {len(paths)} CSV files to results/.source_data/paper/')
    print('This is reference Gantt REPLAY, not an integrated optimizer or collision-free AGV simulation.')


if __name__ == '__main__':
    main()
