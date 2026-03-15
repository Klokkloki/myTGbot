#!/bin/bash

# Скрипт бэкапа базы данных бота
# Использование: запустить через cron каждую ночь, например:
# 0 3 * * * /opt/vpnbot/scripts/backup_db.sh

PROJECT_DIR="/opt/vpnbot"
DB_FILE="$PROJECT_DIR/data/bot.db"
BACKUP_DIR="$PROJECT_DIR/data/backups"

mkdir -p "$BACKUP_DIR"

if [ -f "$DB_FILE" ]; then
    TIMESTAMP=$(date +"%Y-%m-%d")
    cp "$DB_FILE" "$BACKUP_DIR/bot_$TIMESTAMP.db"
    
    # Ротация: удаляем бэкапы старше 7 дней
    find "$BACKUP_DIR" -name "bot_*.db" -type f -mtime +7 -delete
    
    echo "Бэкап успешно создан: bot_$TIMESTAMP.db"
else
    echo "Ошибка: База данных не найдена: $DB_FILE"
fi
