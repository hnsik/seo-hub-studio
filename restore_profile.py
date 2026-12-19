"""Restore a staged Studio snapshot into a new profile directory."""
from argparse import ArgumentParser
from pathlib import Path

from profile_backup import profile_backup


def main():
    parser = ArgumentParser(description='Восстановление сохранённой копии в новый профиль Studio.')
    parser.add_argument('--from', dest='source', type=Path, required=True)
    parser.add_argument('--to', dest='destination', type=Path, required=True)
    options = parser.parse_args()
    try:
        profile_backup(options.source, options.destination)
    except (OSError, ValueError) as exc:
        parser.exit(1, f'Не удалось восстановить профиль. {exc}\n')
    print(options.destination.resolve())


if __name__ == '__main__':
    main()
