# Pet Alert

Watches a Roblox game for pet spawn banners and posts them to Discord (and, if set up,
Facebook Messenger), so you can stay AFK and still get pinged for the pets you want.

## Start

1. Install Python from https://www.python.org/downloads/ (tick **Add python.exe to PATH**).
2. Double-click **Pet Alert.bat**. The first time it installs what it needs, then the
   Pet Alert window opens.
3. Set up Discord (see `HOW TO SET UP DISCORD.txt`), open Roblox, and press **Start**.

## What's not in here

Your own settings stay on your PC: `pet_alert_settings.txt` (Discord link, tokens, private
server link) and the files Pet Alert writes while it runs are never uploaded.

## Two PCs, one channel

The PC with the Discord bot token is the main one. While it watches, any other Pet Alert
posting to the same channel stands by, and takes over when the main PC stops watching.
