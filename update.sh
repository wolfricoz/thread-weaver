#!/bin/bash
# Updates the bot: pull, check .env, back up the database, migrate it, restart. Stops at the first step that fails,
# before the restart, so the version that is running keeps running. The next run then starts over, also without new
# commits.
cd "$(dirname "$0")" || exit 1
source venv/bin/activate || exit 1

PENDING=.update-pending

stop() {
    echo "$1 Not restarting. Fix this and run update.sh again."
    exit 1
}

BEFORE_PULL=$(git rev-parse HEAD)
git pull https://github.com/wolfricoz/thread-weaver --rebase --force --autostash || stop "git pull failed."
AFTER_PULL=$(git rev-parse HEAD)

if [ "$BEFORE_PULL" != "$AFTER_PULL" ] && [ ! -f "$PENDING" ]; then
    # The version to go back to if this one has to be rolled back.
    echo "$BEFORE_PULL" > "$PENDING"
fi

if [ ! -f "$PENDING" ] && [ ! -f .switchover-done ]; then
    # An older update.sh pulled this version. It didn't migrate the database, so that still has to happen.
    echo "$BEFORE_PULL" > "$PENDING"
fi

if [ ! -f "$PENDING" ]; then
    echo "No updates found. Skipping restart."
    exit 0
fi

echo "Updates detected (from $(cat "$PENDING")). Installing dependencies..."
pip install -r requirements.txt || stop "pip install failed."

echo "Checking the settings in .env..."
python -m scripts.check_env || stop "Settings are missing in .env."

echo "Backing up the database..."
python -m scripts.backup || stop "The backup failed."

echo "Updating the database..."
alembic upgrade head || stop "The migration failed."
python -m scripts.switchover --apply || stop "Switching on the modules failed."

echo "Restarting forummanager..."
sudo supervisorctl restart forummanager || stop "The restart failed."
rm "$PENDING"
