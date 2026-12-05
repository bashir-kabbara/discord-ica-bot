# ProfitBuddy access bot

Always-on Discord bot for one channel. A current SideShift creator reports **their own** ProfitBuddy problem (no access, the invite never arrived, or the account is broken). The bot fixes **that email** through the ProfitBuddy creators webhook API. Nobody has to be in the loop.

They can say it in plain words, tap a button, or use a slash command. Plain words go to Claude when `ANTHROPIC_API_KEY` is set. The buttons and slash commands always work, including when that key is missing or the assistant is down.

It is not an invite tool. It will not add a friend, onboard a new person, or send access to an email that is not already on the current-creator list.

The only time it calls `POST /invite` is:

1. The person said they themselves don't have access, `POST /resend` came back `not_found`, and the email they typed is a current creator. That invite is a repair of the same email.
2. The second step of recreate, after `POST /remove` of that same email succeeded.

## Chat, buttons, and slash commands

The bot only reads `DISCORD_CHANNEL_ID`, plus threads it opens under that channel. Other channels and DMs are ignored, even if they mention the bot. Bot messages are ignored. It does not guess an email from a Discord username.

On startup it posts a welcome message, or updates the existing one (the message with the `pb:fix` button, or the welcome marker). It does not post a second copy. It pins that message when it has permission. The welcome is from ProfitBuddy Access Helper and says to type an issue or tap a button. The buttons are **Fix my access**, **Recreate account**, and **Remove account**. Each opens a modal that asks for the SideShift email, then runs the same checks as the slash commands. The button ids are fixed, so they keep working after a restart.

When `ANTHROPIC_API_KEY` is set, a normal message, a mention, or a reply in the channel is answered by Claude (`ANTHROPIC_MODEL`, default `claude-haiku-4-5`, about 400 tokens). The assistant only helps with ProfitBuddy access. It can call three tools. Each tool goes through the same code as the slash commands: the allowlist is reread, the email has to be a current creator, requests to act for someone else are refused, the per-user rate limit applies, and the audit log is written. There is no invite tool, so the model cannot invite an arbitrary person.

- `check_and_fix_access` resends, and invites only in the repair case below.
- `recreate_account` and `remove_account` do not change anything until that same person presses **Confirm**.

The bot keeps the last 10 turns per person in memory and drops them after 30 minutes, or when the process restarts. Replies go in a thread on the person's message. If a thread cannot be created, the bot replies in the channel instead.

If Claude is rate limited, overloaded, out of credit, unauthorized, timing out, or unreachable, creators do not see that error. They see a short note that the assistant is taking a nap, plus the same three buttons. After a credit or billing failure the bot skips Claude for about 10 minutes and shows that note immediately. The real error is written to the process log and, when `DISCORD_LOG_CHANNEL_ID` is set to a different channel, posted there.

Without the API key, the buttons and slash commands still work, and the plain-sentence rules below still apply.

Slash commands in the same channel do the same jobs without guessing: `/access`, `/recreate`, `/remove`. Each takes the SideShift email. There is no `/invite` command.

## What a plain sentence does

These rows are what a sentence does when the assistant is off. Slash commands, buttons, and a confirmed tool end at the same outcome.

| They say | What happens |
| --- | --- |
| No access problem and no email ("hello", "the call is at 5") | Silence |
| "I can't log in" / "need an invite" / "resend" / "didn't get the email", but no email | Ask them to include the SideShift email |
| Those phrases plus their SideShift email | `POST /resend`. If ProfitBuddy says `not_found`, `POST /invite` for that same email |
| "recreate" / "reset my account" / "make a new one" / "account is broken" | `POST /remove`, then `POST /invite` only if the remove succeeded |
| "delete" / "remove my account" / "deactivate" | `POST /remove` only. The reply warns that the daily sync may invite them again the next morning if they are still a current creator |
| "invite my friend" / "add someone" / "onboard X" / "invite someemail@" | Refused. No API call |
| Email is not on the current-creator list | Refused. No API call |
| Several emails, and it isn't exactly one current creator | Ask them to send just their own SideShift email |
| `daryl@scalingpartner.io` on a remove or recreate | Refused. That test account is never removed |

Emails are trimmed and lowercased. Aliases in the allowlist are applied first. ProfitBuddy is called with the **canonical** email and the **name from the allowlist**.

Replies are short embeds. They land in a thread when the bot can open one, and in the channel otherwise. They do not include API JSON, and they do not invent a ProfitBuddy login URL. If ProfitBuddy says the email already has a paid plan, the bot says so and does not keep trying to add creator access. If ProfitBuddy fails, the reply is that something hiccuped and a teammate will help if it keeps happening.

Each Discord user gets 3 actions per 10 minutes (change with `RATE_LIMIT_MAX` and `RATE_LIMIT_WINDOW_SECONDS`). Refusals do not count. One recreate counts as one action even though it is two API calls.

Every real action is appended to a JSONL file (`discord_user_id`, `canonical_email`, `action`, `result`, `http_status`, `timestamp`). If `DISCORD_LOG_CHANNEL_ID` is set, the same line is posted there. Tokens and the API key are never written.

## Try it with no tokens

From this directory, with Python 3.11+:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m bot.dry_run
```

That runs canned sentences against `current_creators.example.json` and a fake ProfitBuddy. It does not connect to Discord or call `api.profitbuddy.ai`.

Try one sentence:

```bash
python -m bot.dry_run --message "I can't log in. creator.one@example.com"
python -m bot.dry_run --message "didn't get the email old.one@example.com" --resend-code not_found
python -m bot.dry_run --message "invite my friend creator.two@example.com"
python -m bot.dry_run --message "delete daryl@scalingpartner.io"
```

`old.one@example.com` is an alias of `creator.one@example.com` in the example file. The repair invite uses the canonical email and the name "Creator One".

Run the tests (mocked HTTP only):

```bash
pip install -r requirements-dev.txt
pytest
```

## Create the Discord app

Do this while logged into the Discord account that owns the server (`info@scalingpartner.io`).

1. Open <https://discord.com/developers/applications> and click **New Application**. Name it something like `ProfitBuddy Access`. Accept the terms. Copy the **Application ID** from General Information. You need it for the invite link.
2. Open **Bot**.
   - Click **Reset Token**, confirm, and copy the token once. This is `DISCORD_BOT_TOKEN`. Store it in the server's `.env` or secret store. If it leaks, reset it again. Do not commit it.
   - Turn **Public Bot** off so strangers cannot add the bot to other servers.
   - Leave **Require OAuth2 Code Grant** off.
   - Under **Privileged Gateway Intents**, turn **Message Content Intent** on and save. The bot reads normal sentences, so this intent is required. Server Members Intent and Presence Intent stay off.
3. Invite it to the Inner Circle / Scaling Partner server. In a browser, open this URL after replacing `YOUR_APP_ID` (or use OAuth2 → URL Generator with scopes `bot` and `applications.commands`, and the permissions below):

   ```
   https://discord.com/oauth2/authorize?client_id=YOUR_APP_ID&scope=bot%20applications.commands&permissions=309237738496
   ```

   Permissions in that number:

   - View Channel, Send Messages, Embed Links, Read Message History
   - Manage Messages, so the welcome message can be pinned. Without it, the welcome message is still posted.
   - Create Public Threads and Send Messages in Threads, so a reply can sit in a thread. Without them, the bot replies in the channel instead.

   Choose the server and authorize. Do not grant Administrator.
4. In Discord, turn on Developer Mode: User Settings → Advanced → Developer Mode.
5. Create a channel that is only for these reports, for example `#profitbuddy-access`. If the channel is private, add the bot's role to that channel or it cannot see messages.
6. Right-click the channel → **Copy Channel ID**. That is `DISCORD_CHANNEL_ID`.
7. Right-click the server icon → **Copy Server ID**. That is `DISCORD_GUILD_ID`. Set it so slash commands show up on restart instead of waiting up to an hour for a global sync. Set it before the first start and leave it set.
8. Optional: create a private staff channel, add the bot, and copy its ID into `DISCORD_LOG_CHANNEL_ID`.

If the bot logs `Privileged Intents` and disconnects, Message Content Intent was not saved on the Bot page. Enable it, save, and start the process again.

## Configure

```bash
cp .env.example .env
```

Edit `.env`. Never commit that file.

| Variable | Required | Meaning |
| --- | --- | --- |
| `DISCORD_BOT_TOKEN` | yes | Bot token from the Developer Portal |
| `DISCORD_CHANNEL_ID` | yes | The one channel the bot listens to |
| `PROFITBUDDY_API_KEY` | yes | ProfitBuddy webhook key itself. Not a file path |
| `CURRENT_CREATORS_PATH` | yes | Path to the allowlist JSON |
| `DISCORD_LOG_CHANNEL_ID` | no | Staff channel for audit lines |
| `DISCORD_GUILD_ID` | no | Server ID, so slash commands register immediately |
| `AUDIT_LOG_PATH` | no | JSONL path. Default `./audit.jsonl` |
| `PROFITBUDDY_USER_AGENT` | no | Default `ica-discord-profitbuddy-bot/1.0`. Do not set Python's urllib agent; Cloudflare blocks it |
| `RATE_LIMIT_MAX` | no | Default `3` actions per user |
| `RATE_LIMIT_WINDOW_SECONDS` | no | Default `600` |
| `ANTHROPIC_API_KEY` | no | Enables plain-language chat. If empty, buttons and slash commands still work |
| `ANTHROPIC_MODEL` | no | Default `claude-haiku-4-5` |

The API key is read from the environment only. The bot refuses to start if `PROFITBUDDY_API_KEY` looks like a file path.

ProfitBuddy base URL: `https://api.profitbuddy.ai/api/v1/webhooks/creators`

Calls are `POST /resend`, `POST /invite`, and `POST /remove` with `Authorization: Bearer <key>`, `Content-Type` and `Accept` of `application/json`, and the custom User-Agent. `5xx` and `429` are retried a few times with backoff. The GET list endpoint is not used. It currently returns 500 `Failed to load creators.`

## The allowlist

`CURRENT_CREATORS_PATH` is a JSON file the daily SideShift sync overwrites. Shape (see `current_creators.example.json`):

```json
{
  "updated": "2026-12-04",
  "creators": [
    {"email": "creator.one@example.com", "name": "Creator One"}
  ],
  "aliases": {
    "old.one@example.com": "creator.one@example.com"
  }
}
```

- `creators` is who may be changed. Anyone else is refused.
- `aliases` maps an old address to the canonical SideShift email before the lookup. The API is called with the canonical email. `/invite` uses that row's `name`.
- The bot reads the file on every decision, so a replace is picked up without a restart.
- Missing file, unreadable file, or invalid JSON: the bot refuses and says setup is incomplete. It does not fall open.
- An empty `creators` array is a real empty roster: nobody can be changed.
- A non-empty `creators` array with no usable `email` fields is treated as a bad export and also refused.

Have the sync write the file atomically so the bot never reads a half-written file:

```python
import json, os
path = os.environ["CURRENT_CREATORS_PATH"]
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as handle:
    json.dump({"updated": "2026-12-04", "creators": creators, "aliases": aliases}, handle)
    handle.write("\n")
os.replace(tmp, path)
```

The file must be readable by the bot's user (mode `644` is enough). While a person is still in this file, the morning sync may send them a new ProfitBuddy invite even if they asked the bot to remove the account. The delete reply says that on purpose.

Do not commit the real file. `current_creators.json` is gitignored. The example file only has `@example.com` addresses.

## Run locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# fill in .env, and point CURRENT_CREATORS_PATH at a real allowlist
python -m bot
```

The process has to stay up. Discord is a websocket, not a request the bot can answer from cron. Leave the terminal running, or use the Docker or systemd setup below. When it is connected, the bot shows online and logs `logged in as ...`.

Outward network it needs: Discord (`discord.com`, `gateway.discord.gg`), `api.profitbuddy.ai`, and `api.anthropic.com` when the assistant is enabled.

## Run in Docker

The image runs as uid `10001` and does not contain the token or the real allowlist.

```bash
docker build -t profitbuddy-discord-bot .
sudo mkdir -p /opt/profitbuddy-bot/data
sudo chown 10001:10001 /opt/profitbuddy-bot/data
```

Put the allowlist at `/opt/profitbuddy-bot/data/current_creators.json` (world-readable, or owned by uid `10001`). In `.env`:

```
CURRENT_CREATORS_PATH=/data/current_creators.json
AUDIT_LOG_PATH=/data/audit.jsonl
```

```bash
docker run -d --name profitbuddy-discord-bot --restart unless-stopped \
  --env-file .env \
  -v /opt/profitbuddy-bot/data:/data \
  profitbuddy-discord-bot
```

`--restart unless-stopped` is what keeps it always on after a reboot or a crash. Logs: `docker logs -f profitbuddy-discord-bot`.

If the daily sync runs as root, `os.replace` onto that path still works. Make sure the file it writes is mode `644` (or owned by `10001`), or the bot cannot read it and will fail closed.

## systemd

```ini
[Unit]
Description=ProfitBuddy Discord self-service bot
After=network-online.target

[Service]
WorkingDirectory=/opt/profitbuddy-discord-bot
EnvironmentFile=/opt/profitbuddy-discord-bot/.env
ExecStart=/opt/profitbuddy-discord-bot/.venv/bin/python -m bot
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

## Audit line

```json
{"timestamp":"2026-12-04T22:00:00Z","discord_user_id":"123","canonical_email":"creator.one@example.com","action":"resend","result":"resent","http_status":200}
```

`action` is `resend`, `invite`, or `remove` for API calls, and `refused` / the attempted action for a refusal (`other_person`, `not_creator`, `skipped_protected`, `allowlist_unavailable`, `rate_limited`, `ambiguous_email`). A refused non-creator logs the email they typed, because there is no canonical row.

## Layout

```
bot/                discord.py app, allowlist, ProfitBuddy client, handler, assistant, buttons
bot/dry_run.py      fake ProfitBuddy, no tokens
tests/              pytest, HTTP and Claude are mocked
current_creators.example.json
Dockerfile
.env.example
```

`python -m bot` is the process. `python -m bot.dry_run` is the mock.
