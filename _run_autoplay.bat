@echo off
set WEREWOLF_API_KEY=sk-aKMMqLVjd2t4z2dYeO6vSJH9gFHqIbIA
cd /d D:\Werewolf
python auto_play.py > D:\Werewolf\auto_play_logs\_summary.txt 2>&1
echo FINISHED >> D:\Werewolf\auto_play_logs\_summary.txt
