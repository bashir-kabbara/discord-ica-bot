# ProfitBuddy access bot

Always-on Discord bot for one channel. A current SideShift creator reports **their own** ProfitBuddy problem (no access, the invite never arrived, or the account is broken). The bot fixes **that email** through the ProfitBuddy creators webhook API. Nobody has to be in the loop.

The same repo also runs a second bot, ICA Affiliate Link Helper, when `BOT_MODE=affiliate`. That process is separate: its own Discord application, token, name, and avatar. The default `BOT_MODE=profitbuddy` does not load the affiliate feature.

A third process, ICA Broadcast Bot, runs when `BOT_MODE=broadcast`. It is another Discord application. It does not load ProfitBuddy access or affiliate links.

Another process, **ICA SideChat Link Helper** (`BOT_MODE=sidechat`), lets current creators request their private SideChat Instagram connection link. See [ICA SideChat Link Helper](#ica-sidechat-link-helper).

They can say it in plain words, tap a button, or use a slash command. Plain words go to Claude when `ANTHROPIC_API_KEY` is set. The buttons and slash commands always work, including when that key is missing or the assistant is down.

It is not an invite tool. It will not add a friend, onboard a new person, or send access to an email that is not already on the current-creator list.

The only time it calls `POST /invite` is:

1. The person said they themselves don't have access, `POST /resend` came back `not_found`, and the email they typed is a current creator. That invite is a repair of the same email.
2. The second step of recreate, after `POST /remove` of that same email succeeded.


This repo also runs a third bot, **Base Access Helper** (`BOT_MODE=base`), which gets current creators into the free Base course with the Base44 step skipped. See [Base Access Helper](#base-access-helper-second-bot). All four bots have a **Report a problem** button. See [Report a problem](#report-a-problem-all-four-bots).

## Chat, buttons, and slash commands

The bot only reads `DISCORD_CHANNEL_ID` (the `#profitbuddy-access-issues` channel), plus threads it opens under that channel. The channel is found by that id, not by its name. Other channels and DMs are ignored, even if they mention the bot. Bot messages are ignored. It does not guess an email from a Discord username.

On startup it posts a welcome message, or updates the existing one (the message with the `pb:fix` button, or the welcome marker). It does not post a second copy. It pins that message when it has permission. The welcome is from ProfitBuddy Access Helper and says to type an issue or tap a button. The buttons are **Fix my access**, **Recreate account**, and **Remove account**. Each opens a modal that asks for the SideShift email, then runs the same checks as the slash commands. The button ids are fixed, so they keep working after a restart.

When `ANTHROPIC_API_KEY` is set, a normal message, a mention, or a reply in the channel is answered by Claude (`ANTHROPIC_MODEL`, default `claude-haiku-4-5`, about 400 tokens). The assistant only helps with ProfitBuddy access. It can call three tools. Each tool goes through the same code as the slash commands: the allowlist is reread, the email has to be a current creator, requests to act for someone else are refused, the per-user rate limit applies, and the audit log is written. There is no invite tool, so the model cannot invite an arbitrary person.

- `check_and_fix_access` resends, and invites only in the repair case below.
- `recreate_account` and `remove_account` do not change anything until that same person presses **Confirm**.

The bot keeps the last 10 turns per person in memory and drops them after 30 minutes, or when the process restarts. Replies go in a thread on the person's message. If a thread cannot be created, the bot replies in the channel instead.

If Claude is rate limited, overloaded, out of credit, unauthorized, timing out, or unreachable, creators do not see that error. They see a short note that the assistant is taking a nap, plus the same three buttons. After a credit or billing failure the bot skips Claude for about 10 minutes and shows that note immediately. The real error is written to the process log and, when `DISCORD_LOG_CHANNEL_ID` is set to a different channel, posted there.

Without the API key, the buttons and slash commands still work, and the plain-sentence rules below still apply.

Slash commands in the same channel do the same jobs without guessing: `/access`, `/recreate`, `/remove`. Each takes the SideShift email. There is no `/invite` command.

## ICA Affiliate Link Helper

This is a second process from the same repo, not a second channel on the ProfitBuddy bot. Create another Discord application named `ICA Affiliate Link Helper`, with its own token and avatar. Deploy it as its own service with `BOT_MODE=affiliate`. Leave `BOT_MODE` unset on the existing ProfitBuddy service.

It only listens in `#get-personal-affiliate-link`. Every other channel, including `#profitbuddy-access-issues`, is ignored. It does not run ProfitBuddy access, threads, or Claude. It starts without `PROFITBUDDY_API_KEY` or `ANTHROPIC_API_KEY`, because it does not read them.

On startup it posts one panel, or edits the panel it already posted (the message with the `aff:get` button). It pins that panel when it has Manage Messages. The button **Get my affiliate link** opens a modal for the SideShift email. The reply is ephemeral, so only that person can see the link. `/affiliate-link` does the same thing: with no email it opens the modal, and with an email option it replies ephemerally.

A normal message in that channel does not look anything up. The bot points at the button and deletes its hint after 30 seconds. If it has Manage Messages it also deletes the person's message, so an email typed in public does not stay there. Missing that permission is ignored.

Only an email on the current-creator allowlist gets a link. The allowlist is the same file ProfitBuddy uses (`CURRENT_CREATORS_PATH`), read again on every lookup, aliases included. Anyone else sees: "I couldn't find an active creator with that email; double-check the email you use on SideShift or ask the team." The bot looks up the one email they typed. It does not invite anyone, and it does not look up a second person.

The lookup is a Google Apps Script web app. `AFFILIATE_LOOKUP_URL` is the full URL, including `?key=`. That value is a secret and is never logged. The bot POSTs `{"email": "<canonical email>"}` and follows the 302 to `script.googleusercontent.com`. The JSON field `affiliate_link` is shown only when `found` is true. A `found: false` response includes a generic fallback link, and that fallback is thrown away. HTTP errors and timeouts become "try again in a few minutes", never a raw error. If `AFFILIATE_LOOKUP_URL` is unset, the bot logs a warning, stays up, and says affiliate links are temporarily unavailable.

Each Discord user gets 5 lookups per 10 minutes. That includes emails that are not on the list, so the channel cannot be used to enumerate creators.

The channel id defaults to `1582419838486188032` in the ICA Creators server (`1577755767942029432`). Set `AFFILIATE_CHANNEL_ID` to point somewhere else. If that id cannot be fetched, the bot looks up a text channel named `get-personal-affiliate-link`, preferring `DISCORD_GUILD_ID` and then the ICA Creators server.

Invite this application with scopes `bot` and `applications.commands`, and permission integer `93184`:

```
https://discord.com/oauth2/authorize?client_id=YOUR_APP_ID&scope=bot%20applications.commands&permissions=93184
```

That integer is View Channel, Send Messages, Embed Links, Read Message History, and Manage Messages. Manage Messages pins the panel and deletes plain messages. Without it, the panel is still posted and the hint still appears. Do not grant Administrator. No thread permissions are required.

Privileged gateway intents: turn **Message Content Intent** on. Server Members Intent and Presence Intent stay off. The process requests only the Guilds, Guild Messages, and Message Content intents.

Slash commands sync on startup the same way as the ProfitBuddy bot. Set `DISCORD_GUILD_ID` to `1577755767942029432` so `/affiliate-link` shows up immediately. The `applications.commands` scope has to be on this new application. The ProfitBuddy bot's invite does not cover it.

Env vars for this service:

| Variable | Required | Meaning |
| --- | --- | --- |
| `BOT_MODE` | yes | `affiliate` |
| `DISCORD_BOT_TOKEN` | yes | Token from the ICA Affiliate Link Helper application |
| `CURRENT_CREATORS_PATH` | yes | Same allowlist JSON the ProfitBuddy bot reads |
| `AFFILIATE_LOOKUP_URL` | no | Full Apps Script URL, including `?key=`. Secret. If empty, replies say the feature is temporarily unavailable |
| `AFFILIATE_CHANNEL_ID` | no | Default `1582419838486188032` |
| `DISCORD_GUILD_ID` | no | Set to `1577755767942029432` so the slash command syncs immediately |

`PROFITBUDDY_API_KEY`, `DISCORD_CHANNEL_ID`, and `ANTHROPIC_API_KEY` are not read in this mode.

## ICA Broadcast Bot
This is a third process from the same repo. Create another Discord application named `ICA Broadcast Bot`, with its own token. Deploy it as its own service with `BOT_MODE=broadcast`. Leave `BOT_MODE` unset on the ProfitBuddy service, and leave the affiliate service on `affiliate`.

It only listens in `#content-breakdowns` (`1583525192737751242`) on the ICA Creators server (`1577755767942029432`). Every other channel, including the ProfitBuddy and affiliate channels, is ignored. Bot messages are ignored. It does not run ProfitBuddy access, affiliate lookup, threads, or Claude. It starts without `PROFITBUDDY_API_KEY`, `ANTHROPIC_API_KEY`, or `CURRENT_CREATORS_PATH`.

An allowed poster writes a normal message in that channel. The bot shows that poster a preview with **Send**, **Cancel**, and **Show recipients**. Nothing is DMed until Send. Cancel discards the preview. Only the poster who wrote the message can press the buttons. A second Send does not send again. The same source message is never broadcast twice.

Discord cannot make a normal channel reply private. The preview is sent as a DM. If that DM cannot be delivered, the channel gets a short note that does not include the breakdown, and nothing is broadcast.

`BROADCAST_TEST_MODE` defaults to `true`. In test mode the only recipients are the ids in `BROADCAST_TEST_RECIPIENT_IDS` (default `1481074752406814810`, Bachir / scalingpartner_86538). The preview says **TEST MODE** and how many people will receive it, for example "Will be sent to 1 creator." **Show recipients** expands the names (display name and @username, no numeric ids) and switches to **Hide recipients**. The bot does not read the member list in test mode, and it does not DM anyone outside that list.

Set `BROADCAST_TEST_MODE=false` for a live send. A live send DMs only members who pressed **Opt in to DM Alerts** and are still in the server. It never cold-DMs the rest of the guild. Bots are skipped. The poster is skipped. Members with a bot-managed role are skipped. Members with a managing role are skipped. The default managing roles are Creator Manager (`1579886919616041061`) and Content Manager-admin (`1582439061954498640`), via `BROADCAST_EXCLUDED_ROLE_IDS`. People who have not opted in still see the post in `#content-breakdowns`. The bot does not send a second `@everyone` ping. If nobody is opted in, the preview says so and Send does not start an empty broadcast. If the member list cannot be read, nothing is sent and the poster is told to enable the Server Members intent.

The opt-in panel is a gold embed with **Opt in to DM Alerts** and **Opt out**. Those buttons keep working after a restart. Opt in saves the member, sends a short confirmation DM, and replies privately. If that DM fails because DMs are closed (error 50007), the member is not opted in and is told to enable server DMs, then press the button again. Opt out removes them. The list is `broadcast_optins.json` on the same volume as the broadcast log, so a Railway redeploy keeps it. `/broadcast-panel` posts or refreshes the panel. `/broadcast-optins` shows the count and a short list. Both commands are limited to `BROADCAST_POSTER_IDS` or Manage Server. Set `BROADCAST_OPTIN_CHANNEL_ID` to have the bot reuse and pin that panel on startup.

The preview uses the same gold Inner Circle Academy styling as the affiliate bot: author "ICA Broadcast Bot", the bot avatar, and `assets/broadcast_banner.jpg` across the top. The preview DM and the recipient DM re-upload the original attachments. Images are shown inside the embed with `attachment://` so the picture is visible inline. A post that already has an image keeps that image; the banner is used on the breakdown only when the post has none. Videos and other files are attached to the message. A filename is mentioned only when that file could not be copied or was too large. Discord's limit is 10 files on one message; anything past that goes on a follow-up message. The recipient DM is a gold Inner Circle Academy embed. It includes the original text (Loom links stay in the text), a link back to the channel post, and a footer saying they can opt out anytime with the DM Alerts button in the server. DMs go out one at a time, in a shuffled order, each opened with a short greeting so the payloads are not identical. `BROADCAST_DM_DELAY_SECONDS` defaults to `15`, plus up to `BROADCAST_DM_JITTER_SECONDS` (default `10`). After every `BROADCAST_BATCH_SIZE` DMs (default `10`) the bot waits `BROADCAST_BATCH_PAUSE_SECONDS` (default `75`) plus up to 30 seconds. A 429 waits for Discord's retry time and tries again. Discord anti-spam errors 20026 and 340002 stop the rest of the send. The poster gets an estimate right away, and the finished report is a new DM because the button interaction expires after 15 minutes. Afterward the poster gets a DM report: how many received it, and the name and username of anyone who did not, with the reason (DMs closed, error 50007, and similar).

Every broadcast is one JSON line: poster, message id, time, mode (`test` or `live`), recipient count, delivered count, failures with reasons, and whether it was cancelled. The path is `BROADCAST_LOG_PATH`. When that is unset, the file is `/data/broadcast_log.jsonl` if `/data` exists, otherwise `broadcast_log.jsonl`. The process user has to be able to write it. In the Docker image that user is uid `10001`, the same as the ProfitBuddy container. `BROADCAST_LOG_CHANNEL_ID` posts the same summary to a private channel. It is not posted back into `#content-breakdowns`.

Pending previews are stored next to that log (`broadcast_pending.json`, or `BROADCAST_PENDING_PATH`). Opt-in records sit beside them (`broadcast_optins.json`, or `BROADCAST_OPTINS_PATH`). Send is claimed in that file before the first DM, so a second click and a restart cannot both deliver. A preview whose buttons were delivered still works after a restart. A send that was already in flight is marked interrupted and is not resumed. A preview that never reached the poster is cancelled.

Who may post is `BROADCAST_POSTER_IDS`, comma-separated Discord user ids. The default is Bachir (`1481074752406814810`). Adding Luke (`1579574759614845080`), Daryl, and Ammy is that variable only. Messages from anyone else never start a broadcast.

Scheduled sends, sending to one group, and reminding people who did not react are not part of this bot.

Invite this application with the `bot` and `applications.commands` scopes and permission integer `125952`:

```
https://discord.com/oauth2/authorize?client_id=YOUR_APP_ID&scope=bot%20applications.commands&permissions=125952
```

That integer is View Channel, Send Messages, Manage Messages, Embed Links, Attach Files, and Read Message History. Attach Files is what re-uploads images, videos, and other files. Manage Messages is what pins the opt-in panel. Do not grant Administrator. The bot does not need Mention Everyone.

Privileged gateway intents: turn **Message Content Intent** and **Server Members Intent** on. Presence Intent stays off. The process requests Guilds, Guild Messages, Message Content, and Server Members. Server Members Intent has to be saved on the Bot page of this application or a live send refuses to go out. Test mode still previews without it.

If `#content-breakdowns` is private, add the bot's role to that channel.

Env vars for this service:

| Variable | Required | Meaning |
| --- | --- | --- |
| `BOT_MODE` | yes | `broadcast` |
| `DISCORD_BOT_TOKEN` | yes | Token from the ICA Broadcast Bot application |
| `BROADCAST_CHANNEL_ID` | no | Default `1583525192737751242` (`#content-breakdowns`). `DISCORD_CHANNEL_ID` is not read |
| `BROADCAST_GUILD_ID` | no | Default `1577755767942029432`. `DISCORD_GUILD_ID` is used when this is unset |
| `BROADCAST_POSTER_IDS` | no | Comma-separated user ids. Default `1481074752406814810`. Add Luke `1579574759614845080`, Daryl, and Ammy here |
| `BROADCAST_TEST_MODE` | no | Default `true`. `false` sends to opted-in guild members |
| `BROADCAST_TEST_RECIPIENT_IDS` | no | The only recipients while test mode is on. Default `1481074752406814810` |
| `BROADCAST_EXCLUDED_ROLE_IDS` | no | Managing roles skipped on a live send. Default Creator Manager `1579886919616041061` and Content Manager-admin `1582439061954498640` |
| `BROADCAST_OPTIN_CHANNEL_ID` | no | If set, reuse and pin the DM alerts panel in this channel on startup |
| `BROADCAST_OPTINS_PATH` | no | Opt-in store. Default is `broadcast_optins.json` beside the log |
| `BROADCAST_DM_DELAY_SECONDS` | no | Base pause between DMs. Default `15` |
| `BROADCAST_DM_JITTER_SECONDS` | no | Random extra delay up to this many seconds. Default `10` |
| `BROADCAST_BATCH_SIZE` | no | Extra cooldown after every N DMs. Default `10`. `0` disables it |
| `BROADCAST_BATCH_PAUSE_SECONDS` | no | Length of that cooldown. Default `75` |
| `BROADCAST_BATCH_JITTER_SECONDS` | no | Random extra seconds on the cooldown. Default `30` |
| `BROADCAST_LOG_PATH` | no | JSONL path. Default `/data/broadcast_log.jsonl` when `/data` exists, else `broadcast_log.jsonl` |
| `BROADCAST_LOG_CHANNEL_ID` | no | Optional private channel for the same summary |
| `BROADCAST_PENDING_PATH` | no | Preview store. Default is `broadcast_pending.json` beside the log |

Slash commands: `/broadcast-panel` posts or refreshes the opt-in panel, and `/broadcast-optins` shows who is opted in.

`PROFITBUDDY_API_KEY`, `ANTHROPIC_API_KEY`, `CURRENT_CREATORS_PATH`, `AFFILIATE_LOOKUP_URL`, and `DISCORD_CHANNEL_ID` are not read in this mode.

## ICA SideChat Link Helper

This is a separate process from the same repo. Create another Discord application named `ICA SideChat Link Helper`, with its own token and the `assets/sidechat_avatar.png` avatar. Deploy it as its own service with `BOT_MODE=sidechat`.

It only listens in the channel whose id is `SIDECHAT_CHANNEL_ID`. Every other channel and DMs are ignored. It does not run ProfitBuddy access, affiliate lookups, threads, or Claude.

On startup it posts one panel, or edits the panel it already posted (the message with the `sidechat:get` button). It pins that panel when it has Manage Messages. Missing pin permission is logged and ignored. The panel uses ICA gold-and-black branding and attaches `assets/sidechat_banner.jpg`.

The green button **Get my SideChat link** opens a modal for the SideShift email and Instagram handle. The reply is ephemeral. `/sidechat-link` does the same thing: with missing options it opens the modal, and with both options it replies ephemerally.

A normal message in that channel does not look anything up. The bot points at the button and deletes its hint after 30 seconds. If it has Manage Messages it also deletes the person's message.

Only an email on the current-creator allowlist gets a link, unless `SIDECHAT_SKIP_ALLOWLIST=true`. The allowlist is the same file the other bots use (`CURRENT_CREATORS_PATH`), read again on every lookup, aliases included. When the file is missing, `CURRENT_CREATORS_JSON` is used. A missing or broken list fails closed. The bot then calls SideShift `GET /creators?search=` and matches the roster creator by email. When the allowlist is skipped, the match also has to be a live creator with an active contract. It never adds a handle to a contract.

The SideChat link is minted with `POST /creators/{id}/connection-links` using `platform=instagram`, `purpose=sidechat`, and `sendDm=false`. The private reply shows the handle, the 30-day expiry, a clickable link, and the copyable URL. Creators should open it while logged into that Instagram account.

Each Discord user gets 5 lookups per 10 minutes.

Invite this application with scopes `bot` and `applications.commands`, and permission integer `93184`. Turn **Message Content Intent** on.

Env vars for this service:

| Variable | Required | Meaning |
| --- | --- | --- |
| `BOT_MODE` | yes | `sidechat` |
| `DISCORD_BOT_TOKEN` | yes | Token from the ICA SideChat Link Helper application |
| `SIDECHAT_CHANNEL_ID` | yes | Channel where the panel is posted |
| `SIDESHIFT_API_KEY` | yes | Platform API key (`sspk_live_...`). Needs `creators:read` and `creators:write`. Secret |
| `SIDESHIFT_API_BASE_URL` | no | Default `https://app.sideshift.app/api/oauth/v1` |
| `CURRENT_CREATORS_PATH` | yes, unless skip | Same allowlist JSON the other bots read |
| `CURRENT_CREATORS_JSON` | no | Used when the allowlist file is missing |
| `SIDECHAT_SKIP_ALLOWLIST` | no | Default `false`. When `true`, SideShift roster membership is the only email check, and only a live active contract gets a link |
| `DISCORD_GUILD_ID` | no | Set so `/sidechat-link` syncs immediately. Required for a non-ICA deployment |
| `SIDECHAT_BOT_NAME` | no | Default `ICA SideChat Link Helper` |
| `SIDECHAT_AUTHOR` | no | Default `Inner Circle Academy` |
| `SIDECHAT_FOOTER` | no | Default `ICA SideChat Link Helper • Inner Circle Academy` |
| `SIDECHAT_COMMUNITY_NAME` | no | Default `Inner Circle Academy` |
| `SIDECHAT_EMBED_COLOR` | no | Hex color. Default `F2B632` |
| `SIDECHAT_BANNER` | no | Unset keeps `assets/sidechat_banner.jpg`. Required for a non-ICA deployment |
| `SIDECHAT_CONTACT_CHANNEL_ID` | no | Channel mentioned when Report a problem is hidden |
| `REPORT_BUTTON` | no | Default `true`. `false` hides the button |
| `CLICKUP_REPORTS` | no | Default `true` on ICA. A non-ICA bot defaults to `false` and never uses the ICA ClickUp list |
| `CLICKUP_API_TOKEN` | recommended | Reports land in ClickUp |
| `CLICKUP_REPORT_LIST_ID` | no | Defaults to Inner Circle Academy Tech Request on ICA only |
| `REPORT_CHANNEL_ID` / `DISCORD_LOG_CHANNEL_ID` | no | Staff channel for reports |

`PROFITBUDDY_API_KEY`, `AFFILIATE_LOOKUP_URL`, `DISCORD_CHANNEL_ID`, and `ANTHROPIC_API_KEY` are not read in this mode.

## RBC SideChat Link Helper

The same `BOT_MODE=sidechat` process can run as a second, isolated bot for Robby Blanchard Creators (RBC). ICA keeps the defaults above when the new variables are unset. RBC uses its own Discord application, token, SideShift API key, guild, and channel. It never reads the ICA allowlist and never falls back to ICA guild, channel, banner, or ClickUp ids.

Create a Discord application named `RBC SideChat Link Helper` and set its avatar from `assets/rbc_sidechat_avatar.png`. The panel uses `assets/rbc_sidechat_banner.jpg`.

RBC has no ICA allowlist. Set `SIDECHAT_SKIP_ALLOWLIST=true`. Eligibility is then decided by the SideShift company behind `SIDESHIFT_API_KEY`:

- `GET /creators?search=` must return an exact email match on that company's roster.
- The creator is accepted only when `rosterStatus` is `active` and at least one campaign has `contractStatus` `active`. SideShift defines `active` as having at least one active contract.
- `rosterStatus` `ended` or `invited`, and contract statuses `pending`, `cancelled`, `declined`, or `expired`, are refused with a friendly message. Search can return an ended creator when no open contract matches, so the bot reads those status fields before minting a link.
- If the search row has no status fields, the bot loads `GET /creators/{id}` and applies the same check. A missing status fails closed.

Report a problem is hidden (`REPORT_BUTTON=false`, `CLICKUP_REPORTS=false`). Copy that used to mention the button instead tells the creator to message their manager in `SIDECHAT_CONTACT_CHANNEL_ID` (`#contact-your-managers`, `1585334636119199875`).

Env vars for the RBC SideChat service:

| Variable | Required | Value / meaning |
| --- | --- | --- |
| `BOT_MODE` | yes | `sidechat` |
| `DISCORD_BOT_TOKEN` | yes | Token from the RBC SideChat Link Helper application. Secret |
| `DISCORD_GUILD_ID` | yes | `1585055835351031840` |
| `SIDECHAT_CHANNEL_ID` | yes | RBC channel where the panel is posted |
| `SIDESHIFT_API_KEY` | yes | RBC Platform API key. Secret. Needs `creators:read` and `creators:write` |
| `SIDESHIFT_API_BASE_URL` | no | Default `https://app.sideshift.app/api/oauth/v1` |
| `SIDECHAT_SKIP_ALLOWLIST` | yes | `true` |
| `SIDECHAT_BOT_NAME` | yes | `RBC SideChat Link Helper` |
| `SIDECHAT_AUTHOR` | yes | `Commission Hero` |
| `SIDECHAT_FOOTER` | yes | `RBC SideChat Link Helper • Commission Hero` |
| `SIDECHAT_COMMUNITY_NAME` | yes | `Commission Hero` |
| `SIDECHAT_EMBED_COLOR` | yes | `188BF6` |
| `SIDECHAT_BANNER` | yes | `assets/rbc_sidechat_banner.jpg` |
| `SIDECHAT_CONTACT_CHANNEL_ID` | yes | `1585334636119199875` |
| `REPORT_BUTTON` | yes | `false` |
| `CLICKUP_REPORTS` | yes | `false` |
| `CURRENT_CREATORS_PATH` | no | Leave unset. The ICA allowlist is not read |
| `CLICKUP_API_TOKEN` | no | Leave unset |
| `CLICKUP_REPORT_LIST_ID` | no | Leave unset. A non-ICA bot never defaults to the ICA list |

A non-ICA deployment (`DISCORD_GUILD_ID` set to another server, or `SIDECHAT_SKIP_ALLOWLIST=true`) must set `DISCORD_GUILD_ID`, `SIDECHAT_CHANNEL_ID`, and `SIDECHAT_BANNER`. Missing ids fail at startup.

## What a plain sentence does

On the ProfitBuddy bot, these rows are what a sentence does when the assistant is off. Slash commands, buttons, and a confirmed tool end at the same outcome.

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
5. Create a channel that is only for these reports, for example `#profitbuddy-access-issues`. If the channel is private, add the bot's role to that channel or it cannot see messages.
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
| `BOT_MODE` | no | `profitbuddy` (default), `affiliate`, `broadcast`, `sidechat`, or `base`. The existing service leaves this unset |
| `DISCORD_CHANNEL_ID` | profitbuddy | ProfitBuddy channel id (`#profitbuddy-access-issues`). Matched by id, not by name. Not read when `BOT_MODE=affiliate` |
| `PROFITBUDDY_API_KEY` | profitbuddy | ProfitBuddy webhook key itself. Not a file path. Not read when `BOT_MODE=affiliate` |
| `CURRENT_CREATORS_PATH` | yes | Path to the allowlist JSON |
| `DISCORD_LOG_CHANNEL_ID` | no | Staff channel for audit lines |
| `DISCORD_GUILD_ID` | no | Server ID, so slash commands register immediately |
| `AUDIT_LOG_PATH` | no | JSONL path. Default `./audit.jsonl` |
| `PROFITBUDDY_USER_AGENT` | no | Default `ica-discord-profitbuddy-bot/1.0`. Do not set Python's urllib agent; Cloudflare blocks it |
| `RATE_LIMIT_MAX` | no | Default `3` actions per user |
| `RATE_LIMIT_WINDOW_SECONDS` | no | Default `600` |
| `ANTHROPIC_API_KEY` | no | ProfitBuddy mode only. Enables plain-language chat. If empty, buttons and slash commands still work |
| `ANTHROPIC_MODEL` | no | Default `claude-haiku-4-5`. ProfitBuddy mode only |
| `AFFILIATE_CHANNEL_ID` | no | Affiliate mode only. Default `1582419838486188032` (`#get-personal-affiliate-link`). Ignored when `BOT_MODE` is `profitbuddy` |
| `AFFILIATE_LOOKUP_URL` | no | Affiliate mode only. Full Apps Script URL, including `?key=`. Secret. Ignored when `BOT_MODE` is `profitbuddy` |

Slash commands are registered in `setup_hook` on every start. When `DISCORD_GUILD_ID` is set they sync to that server immediately; otherwise Discord can take up to an hour to show a new global command. The ProfitBuddy invite URL already includes the `applications.commands` scope. Re-invite that bot with that scope only if it was originally added without it (in that case `/access` would be missing too). The affiliate bot is a different application and needs its own invite, documented above.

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

Outward network for the ProfitBuddy process: Discord (`discord.com`, `gateway.discord.gg`), `api.profitbuddy.ai`, and `api.anthropic.com` when the assistant is enabled. The affiliate process needs Discord plus `script.google.com` and `script.googleusercontent.com`. It does not call ProfitBuddy or Anthropic. The broadcast process needs Discord only, including the CDN when it re-uploads attachments. It does not call ProfitBuddy, Anthropic, or Google. The SideChat process needs Discord plus `app.sideshift.app`.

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
bot/                discord.py app, allowlist, ProfitBuddy client, affiliate bot, broadcast bot, sidechat bot, handler, assistant, buttons
bot/report.py       "Report a problem" button, modal and ClickUp/staff filing (all four bots)
bot/clickup.py      tiny ClickUp create-task client
base_bot/           Base Access Helper (BOT_MODE=base): handler, enroll providers, claims, assistant, buttons
bot/dry_run.py      fake ProfitBuddy, no tokens
tests/              pytest, HTTP and Claude are mocked
current_creators.example.json
Dockerfile
.env.example
```

`python -m bot` is the process. `python -m bot.dry_run` is the mock.

## Report a problem (all four bots)

The ProfitBuddy, Affiliate, SideChat and Base panels each have a **🛠️ Report a problem** button, and each bot has `/report`. It opens a short form: what isn't working, plus an optional SideShift email. The ProfitBuddy panel also shows the button under the nap note, and the assistant points people to it when its tools can't help.

A report goes to:

- ClickUp, as a task titled `[Discord report] <bot name>: ...` in **Inner Circle Academy Tech Request** (list `901414426097`, change with `CLICKUP_REPORT_LIST_ID`), when `CLICKUP_API_TOKEN` is set. The task has the bot name, the reporter's Discord name and id, the email they gave, a link to the channel, and what they wrote.
- The staff channel `REPORT_CHANNEL_ID` (default `DISCORD_LOG_CHANNEL_ID`), as an embed with the ClickUp link.

The creator sees "Thanks, your report is with the tech team". They never see the ClickUp link. If neither destination works, they are told to message their Creator Manager in #contact-your-manager. Each person can send 3 reports an hour. Each report writes an audit line with `action=report`.

## Base Access Helper (BOT_MODE=base)

**What it's for.** Base is the free entry-level course that normally comes after someone signs up for Base44, and the course pushes people into Base44 first. ICA wants every current UGC creator to get Base **without** being pushed into Base44, the same way Eric's developer already skips that step by hand for sales reps.

**What a creator does.** In the Base channel they tap **Get my Base access** and type their SideShift email, use `/base email:...`, or just chat ("how do I get the Base course? me@x.com"). With `ANTHROPIC_API_KEY` set, Claude answers questions (Base vs Base44, cost) and calls one tool, `get_base_access`. Without the key, the bot only answers messages that contain an email or mention base/course/access/login.

**Checks before anything happens** (`base_bot/handler.py`):

| Situation | Result |
| --- | --- |
| Asking for a friend / someone else | Refused |
| No email | Asks for their SideShift email |
| Allowlist missing or broken | Refused, "setup is incomplete" (fails closed) |
| Email not on the current-creator list (aliases applied) | Refused |
| Several creators' emails | Asks for just their own |
| Email already used from a **different** Discord account | Refused, pointed to Report a problem |
| Request already queued (manual) | "Already in, the team is on it", no second ticket |
| Already enrolled (manual) | "You already have access" |
| Over 3 requests per 10 minutes | Asked to wait |

It uses the same `CURRENT_CREATORS_PATH` allowlist as the ProfitBuddy bot. The email-to-Discord link is kept in `BASE_CLAIMS_PATH` (JSON). To let someone use a new Discord account, delete their row from that file.

**How enrollment happens: `BASE_PROVIDER`.**

- `ica_hub` (default when `ICA_HUB_API_KEY` is set; this is the real one). Eric's developer built an endpoint for UGC registration:

  ```
  POST https://backend.innercircleacd.com/api/v1/webhooks/signup-links
  Authorization: Bearer $ICA_HUB_API_KEY
  {"email": "creator@x.com"}
  ```

  A 201 response returns a personal invite link to the Base program (the Base44 step is skipped), when it expires, and whether ICA Hub emailed it. The bot replies "I've emailed your Base sign-up link" with the expiry date. The link itself appears only in replies that only the creator can see (the button and `/base`). It is never posted in a public thread, never sent to Claude, and never written to the audit log. In public chat the bot tells them to tap **Get my Base access** to see it. 409 (already a student) gets "log in at student.innercircleacd.com". 400 is invalid email. 401 means the key is wrong: creators get the friendly error, and the log says to check `ICA_HUB_API_KEY`. 5xx and 429 are retried.
- `manual` (default when there's no ICA Hub key). Each request becomes a ClickUp task, "Enroll in Base, skip B44: email", in `BASE_MANUAL_LIST_ID` (default: the Tech Request list). The task tells the team to register the email in Base and skip the Base44 step the way it's done for sales reps. The creator is told the request is in and that they'll get a login email.
- `webhook` (switch on once Eric's developer confirms how Base enrollment works). The bot POSTs to `BASE_ENROLL_WEBHOOK_URL`:

  ```json
  {"email": "creator@x.com", "name": "Jane Doe", "first_name": "Jane", "last_name": "Doe",
   "skip_base44": true, "tags": ["ica-ugc-creator", "skip-b44"],
   "source": "ica-ugc-discord", "discord_user_id": "123"}
  ```

  with `Authorization: Bearer $BASE_ENROLL_WEBHOOK_TOKEN` if set. Any 2xx means enrolled. HTTP 409, or a JSON `result`/`status` of `already_enrolled`, means they already had it. 5xx and 429 are retried. The receiver can be a GoHighLevel inbound-webhook workflow (create contact → add the skip-B44 tag → grant the Base offer), Zapier/Make, or an endpoint from Eric's developer. Nothing in the bot changes when you switch. Only the env changes.

`BASE_COURSE_URL` (optional) is shown to creators as the login link after enrollment. Without it, they're told to watch their inbox.

### Set it up (one more Railway service)

Same pattern as the affiliate bot: one more service from this repo, with its own Discord application.

1. In the Discord developer portal, create a **new** application named "Base Access Helper". Turn on **Message Content Intent**. Leave Public Bot off. Invite it to ICA Creators with scopes `bot` and `applications.commands` and the same permissions as the ProfitBuddy bot (it replies in threads and pins its panel).
2. In ICA Creators, create `#base-course-access` under SUPPORT & ASSISTANCE and copy its channel ID.
3. In Railway, add a service from this repo with these variables:

| Variable | Required | Meaning |
| --- | --- | --- |
| `BOT_MODE` | yes | `base` |
| `DISCORD_BOT_TOKEN` | yes | Token from the Base Access Helper application (`BASE_DISCORD_BOT_TOKEN` also works) |
| `BASE_DISCORD_CHANNEL_ID` | yes | The `#base-course-access` channel id |
| `CURRENT_CREATORS_PATH` | yes | Same path the ProfitBuddy bot uses (`/tmp/current_creators.json`) |
| `CURRENT_CREATORS_JSON` | yes | Set it to `${{discord-ica-bot.CURRENT_CREATORS_JSON}}`. The daily sync writes the list file only into the ProfitBuddy service, so when the file is missing the Base bot reads the list from this variable. A file that exists but is broken is still refused |
| `ICA_HUB_API_KEY` | yes, for automatic | Key from Eric's developer. Secret. Without it the bot falls back to `manual` |
| `CLICKUP_API_TOKEN` | recommended | Reports land in ClickUp. Required for `manual` |
| `DISCORD_GUILD_ID` | no | `1577755767942029432` so `/base` and `/report` show up immediately |
| `DISCORD_LOG_CHANNEL_ID` / `REPORT_CHANNEL_ID` | no | Staff channel for audit lines and reports |
| `ANTHROPIC_API_KEY` | no | Turns on plain-language chat. Without it, the button and `/base` still work |
| `BASE_AUDIT_LOG_PATH`, `BASE_CLAIMS_PATH` | no | Put them on a persistent volume, e.g. `/data/base_audit.jsonl`, `/data/base_claims.json` |

4. Add `CLICKUP_API_TOKEN` (and optionally `REPORT_CHANNEL_ID`) to the existing ProfitBuddy and Affiliate services too, so their report buttons reach ClickUp. Without it, reports only go to the staff channel.

On startup it posts and pins its own welcome panel (Get my Base access + Report a problem), or updates the one already there. Audit lines go to `BASE_AUDIT_LOG_PATH` with `action=base_enroll` or `refused`, and to the staff channel prefixed `[base]`. Locally, `BOT_MODE=base python -m bot` and `python -m base_bot` do the same thing.
