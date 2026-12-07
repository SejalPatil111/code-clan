"""Manual migration runner:  python scripts/db_upgrade.py [status|upgrade|stamp-baseline|downgrade <rev>]

Always take a backup first:  python scripts/db_backup.py backup
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from alembic import command  # noqa: E402

from app.db_migrate import _config, upgrade_database, is_legacy_unversioned_db  # noqa: E402


def main(argv):
    action = argv[1] if len(argv) > 1 else "upgrade"
    if action == "status":
        print("legacy_unversioned:", is_legacy_unversioned_db())
        command.current(_config(), verbose=True)
    elif action == "upgrade":
        upgrade_database()
        command.current(_config())
    elif action == "downgrade":
        if len(argv) < 3:
            print("usage: db_upgrade.py downgrade <revision|-1>")
            return 2
        command.downgrade(_config(), argv[2])
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
