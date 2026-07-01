$env:WEREWOLF_API_KEY='sk-aKMMqLVjd2t4z2dYeO6vSJH9gFHqIbIA'
Set-Location D:\Werewolf
python auto_play.py 2>&1 | Out-File -FilePath D:\Werewolf\auto_play_logs\_stdout.txt
'FINISHED' | Out-File -Append -FilePath D:\Werewolf\auto_play_logs\_stdout.txt
