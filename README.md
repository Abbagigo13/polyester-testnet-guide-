MUSE Setup Guide for Polyester Testnet

From zero to automation: daily reward claiming, converting assets to USDT, and running a market-making bot across four sessions every day — without having to monitor your screen all day.

«This guide is based on a working Polyester Testnet setup from December 6–9, 2026: automated claiming at 07:05 WIB, converting claimed assets to USDT, and running a market-making bot to pursue daily trading-volume targets and gradually increase VIP tiers.

You do not need to know how to code from scratch. MUSE will write and run the scripts. Your responsibilities are to prepare your account, approve every risky operation, and ensure your private keys never leave their secure storage.»

PDF version: ""Panduan-MUSE-di-Polyester.pdf"" (Panduan-MUSE-di-Polyester.pdf)

---

Read This First — Important Disclaimers

- This is a testnet. Balances, trading volume, and rewards described in this guide are testnet/paper assets, except for campaign prizes officially announced by Polyester. Do not mistake token amounts for withdrawable money.
- This is a volume bot, not a profit bot. Its strategy deliberately aims to generate as much settled trading volume as possible using tight spreads. Every fill incurs a simulated cost (maker fees according to the VIP tier). Do not use this strategy for real-money trading.
- Polyester had not announced a token or airdrop as of December 9, 2026. Official activities included Checkpoint Cards and campaign giveaway prizes. Do not trust anyone selling or claiming to distribute a Polyester token at this time.
- VIP 10 is not realistic within a single Deployment (see "VIP — Realistic Targets" (#vip--realistic-targets)). A reasonable target is VIP 4–5.
- Never send your private key through chat, to another person, or in a shared file. This guide uses BYOK (see "BYOK Key Security" (#byok-key-security)) to ensure private keys never leave your machine.

---

System Overview

The system consists of three sequential tasks every morning, followed by four bot sessions throughout the day:

Time (WIB)| Task
07:05| Claim daily rewards → convert idle assets to USDT → generate a complete daily report
07:10| Bot session 1 (25x equity target)
10:40| Bot session 2 (25x equity target)
14:10| Bot session 3 (25x equity target)
17:40| Bot session 4 (25x equity target) + daily total versus the 100x target

The three main components:

1. Daily claiming — Rewards can be claimed once per day per Main Account and credited to the bot's Subaccount to increase its equity.
2. Conversion — Claimed assets that the bot cannot use are converted into USDT so they can be used for orders.
3. Market Maker Bot v2 — Places two-sided limit orders across five trading pairs, requotes every two seconds, and targets 25x initial equity per session (100x per day).

---

Prerequisites

- A Polyester Testnet account (register through the official Polyester Testnet website).
- Paper balance from the Polyester faucet (testnet balance, not real money).
- One Subaccount with any name, for example "Market Maker Bot". The bot MUST run on a Subaccount, not the Main Account.
- Python 3.11+ and terminal access.
- MUSE (AI assistant) to write and execute scripts and schedule daily tasks.

---

BYOK Key Security

Polyester uses API keys based on Ed25519 keypairs. Polyester stores only the public key. The private key (64 hexadecimal characters) is displayed only once when generated, and only the private key can sign requests. The public key alone cannot be used to authenticate requests.

The security rules used in this setup:

1. Two separate keypairs — One claiming key (Main Account scope) and one bot key (Subaccount scope). Never reuse the same key for both purposes.
2. Private keys must never pass through chat. Generate keypairs using scripts on your own machine. Only the public key is copied into Polyester.
3. Store private keys in files with permission mode 600 (readable only by the owner), such as ".claim-private-key" and ".bot-private-key". Never commit these files. This repository already includes a ".gitignore" for them.
4. A policy must be attached. New API keys have no permissions until an API-key policy is attached. Without a policy, the key cannot be used even if it has been registered.
5. Effective permissions are the intersection of the API-key policy and the Subaccount policy. The bot needs "TRADE_SPOT", "READ_BALANCES", and "READ_SPOT" — nothing else. It does not need Swap, internal transfers, or withdrawal permissions.

«If anyone asks for your private key — through chat, a form, or a website — it is a scam. Polyester will never ask you for it.»

---

Stage 1 — Project Structure and SDK Installation

Keep the claiming and bot components in separate folders to prevent key confusion:

polyester/
├── claim/
│   ├── claim_daily.py
│   └── generate_claim_key.py
├── bot/
│   ├── bot_v2.py
│   ├── config_v2.py
│   ├── convert_claim.py
│   ├── requirements.txt
│   └── README_V2.md
└── venv/

Create a virtual environment and install the official Polyester SDK:

python3 -m venv venv
source venv/bin/activate
pip install polyester-sdk==0.34.0

Version Notes

- Bot: Runs with "polyester-sdk==0.34.0" (see "bot/requirements.txt").
- Claiming: Requires the "daily_claims" wrapper, which is not available in version 0.34.0. Therefore, the claiming environment uses the development build "polyester-sdk==0.35.0.dev20261205092251".

Two Common Initial Problems

- The SDK client must use the testnet environment. If the environment is incorrect, all requests will fail with "API key signature is invalid", even when the key itself is correct.
- An IPv6 address inside square brackets in the "NO_PROXY" variable can break httpx parsing. The scripts in this repository clean "NO_PROXY"/"no_proxy" in memory before establishing connections.

---

Stage 2 — Claiming API Key

Daily rewards can only be claimed using a Main Account-scoped key with Daily Reward permissions. A Subaccount-scoped key will be rejected.

Generate a new keypair using the provided script:

python3 claim/generate_claim_key.py

This script:

- Generates a new Ed25519 keypair.
- Writes the private key only to ".claim-private-key" with permission mode 600.
- Displays/prints only the public key.
- Refuses to run if ".claim-private-key" already exists, preventing accidental overwriting of an existing key.

Register the public key in the Polyester interface:

API Keys → Add API Key → Paste Public Key

Choose Main Account scope and attach a policy granting these permissions:

- Daily Reward Status Read
- Claim Daily Reward Write
- VIP Status Read (for reporting)
- Checkpoints Read (for reporting)
- Reward Awards Read (to monitor campaign prizes)

Save the Key ID returned by Polyester (format: "ak_..."). The Key ID is not secret, but avoid sharing it unnecessarily.

---

Stage 3 — Daily Claiming Script

"claim/claim_daily.py" follows this process: check the status first, claim once, and then poll until the claim is confirmed.

# Check status only, without claiming
python3 claim/claim_daily.py --status-only

# Claim and credit the reward to the bot Subaccount
python3 claim/claim_daily.py --credit-to-subaccount YOUR_SUBACCOUNT_ID

Important Claiming Rules

- Once per Main Account per UTC day. The reset occurs at 00:00 UTC = 07:00 WIB. A second claim on the same UTC day returns the same claim and does not pay anything extra.
- The credit destination (Main Account or one Subaccount) is determined when that day's claim is created. Select the bot Subaccount to increase the bot's equity.
- If the claim result is unclear (an error or lost connection), check the status before retrying. Never blindly submit repeated claims.

---

Stage 4 — Subaccount and Bot API Key

The bot must run on its own Subaccount (for example, "Market Maker Bot"), not on the Main Account.

Reasons:

- Bot funds remain separated.
- Bot permissions can be restricted.
- Trading volume is still aggregated into the Main Account for VIP and Checkpoint calculations.

Generate a new Ed25519 keypair specifically for the bot. Do not reuse the claiming key.

Follow the same approach as "claim/generate_claim_key.py": store the private key in a file with permission mode 600 (for example, ".bot-private-key") and register only the public key.

Register the bot public key in the Polyester interface with the scope Subaccount Market Maker Bot and attach a policy granting:

- "TRADE_SPOT" (Spot Trading Write)
- "READ_BALANCES" (Balances Read)
- "READ_SPOT"

Leave all other permissions (Swap, internal transfers, withdrawals, address book) set to "None".

The bot in this repository never withdraws, transfers, swaps, or places market orders, so these permissions are unnecessary.

Fund the Subaccount from the Main Account through an internal transfer in the interface (paper balance).

Reference setup example: the Subaccount was initially funded with $3,000 and received approximately another $1,100 on the first day.

---

Stage 5 — Market Maker Bot v2

Files:

- "bot/bot_v2.py"
- "bot/config_v2.py"

This is a two-sided limit-order market-making bot.

Asset Allocation

Trading Pair| Share of Equity
BTC-USDT| 50%
SOL-USDT| 12.5%
ETH-USDT| 12.5%
XRP-USDT| 12.5%
BONK-USDT| 12.5%

Bot Parameters

Parameter| Value
Half-spread| 5 bps per side
Requote| Every 2 seconds, 1 bp threshold
Order type| Post-only limit
Client order prefix| "mm-v2-"
Dead-man switch| 60 seconds, refreshed every cycle
Target| 25x equity per session (100x per day)

Running the Bot

The bot runs in dry-run mode by default.

Live mode requires the following environment variables:

POLYESTER_LIVE=1 POLYESTER_V2_TARGET_MULTIPLE=25 python3 bot/bot_v2.py

Optional Session Stop Variables

- "POLYESTER_V2_MAX_FILLS" — Stop after a specified number of fills.
- "POLYESTER_V2_MAX_VOLUME_USD" — Stop after reaching a specified USD volume.
- "POLYESTER_V2_TARGET_MULTIPLE" — Stop after volume reaches a specified multiple of the session's initial equity. Daily sessions use "25".

Important Bot Behaviour

- One shared USDT budget of 98% per cycle. All buy orders in a cycle share one budget equal to 98% of available USDT. The budget is reduced after each successful buy. Before requoting, all existing orders for the pairs being requoted are cancelled, then the balance is fetched again once. This fixes an older bug where most BTC buy orders failed with "Insufficient funds" because each pair calculated its orders using the same outdated balance snapshot.
- Balances are refreshed every cycle. Completed fills immediately fund subsequent quotes.
- One-sided quoting is allowed. The bot continues running even when there is insufficient balance for one side (fixing the cold-start problem).
- Volume is calculated from actual settled fills, deduplicated by match ID. Open orders, cancelled orders, and fills that fail settlement are not counted.
- Shutdown only cancels the bot's own orders.
- The bot never withdraws, transfers, swaps, or places market orders.

Actual Results (December 6–9, 2026 — Reference Setup)

Date| Settled Volume| Fills| Versus 100x Target
Dec 6| $295,594.56| —| 111% (session affected by auto-stop bug, runtime restart, and sizing bug)
Dec 7| $330,766.53| 796| 80.9% (sessions 2 and 4 interrupted by server errors)
Dec 8| $410,093.45| 1,025| 99.5% — first perfect day
Dec 9| $517,918.08| 1,177| 101.5% — second consecutive perfect day

VIP progression:

- VIP 2 verified on December 6 ($508,868.91 in 30-day volume).
- VIP 3 became effective on December 7 at 01:00 UTC.

---

Stage 6 — Convert Assets to USDT

File: "bot/convert_claim.py"

This script converts idle claimed assets into USDT.

Why Conversion Is Necessary

The bot's "equity_usd()" function only values USDT plus BTC, SOL, ETH, XRP, and BONK.

Claimed assets outside those pairs — for example, AVAX, SHIB, ETC, WLD, BNB, ARB, DOGE, TRX, and USDC — are valued at $0 by the bot and are not included when calculating order sizes.

Conversion does not increase total portfolio value. It simply turns assets the bot cannot use into USDT, which the bot can use for orders.

Running the Conversion Script

# Dry-run (default): displays the conversion plan without selling anything
python3 bot/convert_claim.py

# Live conversion
POLYESTER_LIVE=1 python3 bot/convert_claim.py --live

Important Conversion Behaviour

- Only sells idle assets outside the bot's five trading pairs and USDT.
- Never touches BTC, SOL, ETH, XRP, BONK, or USDT.
- Never withdraws, transfers, swaps, or places market orders.
- Selling strategy: first perform a post-only probe at 2x the best ask price, then place a limit sell at the best bid.
- Dust below the minimum order quantity is left untouched (example: remaining WLD 0.085 ≈ $0.02).

Actual Conversion Results

- December 9 (morning): USDT increased from $1,023.24 to $1,644.70 (+$621.45 in USDT available to the bot). Assets sold: AVAX, BNB, ETC, SHIB, USDC, and WLD. All pairs were permitted by the bot API-key policy.
- December 9 (after that day's claim): The claim included WLD 505.485, USDT 100, ETH 0.0709, TRX 386.19, and BTC 0.00223. Conversion sold idle TRX and WLD, increasing USDT from $1,744.70 to $1,952.33 (+$207.64).

---

Stage 7 — Automated Scheduling with MUSE

Five daily schedules (Asia/Jakarta) allow the system to operate without manual triggering.

Each schedule contains a prompt that can be copied directly into MUSE.

Schedule| Task
07:05| Daily claim → conversion → complete daily report
07:10| Bot session 1
10:40| Bot session 2
14:10| Bot session 3
17:40| Bot session 4 + daily total versus 100x target

Scheduling Rules

- Keep at least 1.5 hours between sessions. Do not run the 100x volume strategy continuously.
- Before starting, verify that no other "bot_v2" process is already running. Never run duplicate instances.
- If a session stops because of a runtime restart or server error, report it accurately. Already-settled volume still counts. Do not restart a session outside its scheduled time.

Ready-to-copy prompts for each schedule are included in the PDF guide:

""Panduan-MUSE-di-Polyester.pdf"" (Panduan-MUSE-di-Polyester.pdf)

---

Stage 8 — Daily Reports and Monitoring

A good daily report should always include:

1. Claim — Assets received that day and the credit destination (Main Account/Subaccount).
2. Conversion — Assets sold and the increase in USDT.
3. Equity — Main Account versus Subaccount balances.
4. VIP — Current tier, 30-day volume, and remaining volume required for the next tier.
5. Bot — Volume and fills per session, plus the daily total versus the 100x target.
6. Checkpoint — Announcement status of the next Checkpoint.
7. Reward Awards — Campaign prize status and payout transaction ID, if available.
8. Campaigns — Active campaigns, participation requirements, and prize amounts.

Understanding Campaign Reward Status

- "READY_FOR_PAYOUT" means a reward has been approved and is queued for payment. It does not necessarily mean the reward has arrived in your wallet.
- Actual receipt of funds can only be confirmed by checking the destination wallet (increased token balance) and verifying the payout transaction ID.
- Daily rewards (paper assets) and Reward Awards (campaign prizes that may be real assets sent to an external address) are two different things. Do not confuse them.

---

VIP — Realistic Targets

VIP tiers belong to the Main Account and are inherited by its Subaccounts.

VIP evaluation uses whichever is higher:

- Rolling 30-day settled spot trading volume (Main Account + all Subaccounts), or
- Average portfolio value over the same period.

Only settled spot fills count. Both maker and taker fills are included.

Tier| 30-Day Volume| Average Portfolio| Maker Fee| Taker Fee
VIP 0| < $100K| < $50K| 0.10%| 0.15%
VIP 1| $100K| $50K| 0.08%| 0.135%
VIP 2| $500K| $100K| 0.065%| 0.12%
VIP 3| $1M| $250K| 0.05%| 0.105%
VIP 4| $5M| $500K| 0.04%| 0.09%
VIP 5| $10M| $1M| 0.03%| 0.08%
VIP 6| $25M| $2.5M| 0.02%| 0.07%
VIP 7| $50M| $5M| 0.015%| 0.06%
VIP 8| $100M| $10M| 0.0125%| 0.055%
VIP 9| $250M| $25M| 0.01%| 0.05%
VIP 10| $500M| $100M| 0.005%| 0.045%

Honest Estimates Based on the Reference Setup

Reference trading pace: approximately $410,000–$518,000 per day.

- VIP 4 (requires $5M): approximately 8 more days from $1.65M.
- VIP 5 (requires $10M): approximately 20 more days.
- VIP 10 (requires $500M in 30-day volume or a $100M average portfolio): not achievable within one Deployment using faucet/claim funding.

Paper balances, trading volume, and VIP tiers reset with each Deployment.

A realistic target within one Deployment is VIP 4–5.

---

Checkpoints

- Checkpoints combine the Main Account and all Subaccounts.
- Checkpoint 1: November 5, 2026.
- Checkpoint 2: November 27, 2026, at 13:00 UTC.
- Deployment 3 started after Checkpoint 2.
- Paper balances, trading volume, and VIP tiers reset with each Deployment. Checkpoint Cards are retained and were stated to carry over to mainnet.
- Checkpoint 3 had not been announced as of December 9, 2026. A rough estimate was around December 19 based on previous Deployment patterns. This is speculation, not an official date. Check official Polyester announcements in your daily reports.

---

Campaigns

- $10,000 BONK Giveaway (announced November 29, 2026): Like and repost the official X post, trade any pair on the testnet, and reply with your Polyester username.
- 25 Days of Polyester (December 1–25, 2026): One feature is released or tested every day.
- Previous giveaways ($10,000 POL, LTC, HYPE, and ZEC) have ended, and their prizes have been distributed.
- Having multiple Subaccounts does not multiply your daily claim allowance or allocation. Claims remain limited to once per Main Account per day.

---

Troubleshooting

Problem| Most Likely Cause| Solution
"API key signature is invalid"| SDK environment is not set to testnet, or the wrong private key is being used| Check the testnet environment and ensure the private key matches the registered public key
Key rejected / completely unusable| No policy attached| Attach an API-key policy in the Polyester interface
Claim rejected| Subaccount-scoped key or missing Daily Reward permissions| Claiming requires a Main Account-scoped key with "READ_DAILY_CLAIMS" + "CLAIM_DAILY_REWARD"
Second claim on the same day does not pay| Only one claim is allowed per UTC day| Wait for the 00:00 UTC reset (07:00 WIB)
"VIP status" request rejected| Subaccount-scoped key| VIP status can only be read using a Main Account-scoped key
Most BTC buy orders fail with "Insufficient funds"| Each pair uses the same outdated balance snapshot| Use the shared 98% budget logic already implemented in this version of "bot_v2.py": cancel orders first, refresh balances, and then place new orders
"PolyesterServerError" during a session| Polyester server interruption| Do not restart outside the schedule. Report the error; settled volume still counts
Session stops unexpectedly| Runtime/VM restart| Follow the same procedure above; the next scheduled session can run normally
Strange "httpx" proxy error| "NO_PROXY" contains an IPv6 address inside square brackets| The scripts already clean this variable. Do not manually set "NO_PROXY" using that format
Bot cannot place orders despite having a balance| Balance consists of assets outside the bot's five trading pairs| Run the conversion script first to convert eligible assets into USDT

---

Setup Completion Checklist

- [ ] Polyester Testnet account created and faucet claimed.
- [ ] Bot Subaccount created and funded.
- [ ] Claiming keypair generated (private key stored in a mode 600 file; only the public key registered).
- [ ] Claiming policy attached (Daily Reward Read + Write, VIP Read, Checkpoints Read, Reward Awards Read).
- [ ] First claim successfully completed and credited to the bot Subaccount.
- [ ] Separate bot keypair generated (private key stored in a mode 600 file).
- [ ] Bot policy attached ("TRADE_SPOT", "READ_BALANCES", "READ_SPOT").
- [ ] Bot dry-run completed without errors, followed by a successful first live session.
- [ ] First conversion successfully increased the available USDT balance.
- [ ] All five daily schedules activated in MUSE.

---

FAQ

Is using a trading bot allowed on Polyester?

Yes. Polyester announced API keys for Main Accounts and Subaccounts on October 23, 2026, including granular permissions, trading limits, and activity tracking. There is also an official market-making bot tutorial and an official Python SDK ("polyester-sdk").

Do I need to know how to code?

Not from scratch. MUSE writes and runs the scripts. You prepare the account, approve risky operations, and protect your private keys.

Does this generate money?

There are no guarantees. This is a testnet: balances and trading volume are paper assets. The only potentially real value comes from official campaign prizes (such as giveaways), and even those must be verified until they actually arrive in your wallet. Never treat displayed token amounts as withdrawable money.

Will Polyester launch a token or airdrop?

There was no official announcement as of December 9, 2026. Do not trust claims about a Polyester token until Polyester itself makes an official announcement.

Why use two separate API keys?

To isolate risk. If one key is compromised or has a problem, the other remains separate. The claiming key (Main Account) cannot trade, while the bot key (Subaccount) cannot claim rewards or withdraw funds.

Why credit claims to the Subaccount instead of the Main Account?

To increase the bot's equity and therefore its order sizes. Claims remain limited to once per Main Account per day — only the destination changes.

Can I create more Subaccounts to claim rewards multiple times?

No. Claims are calculated per Main Account, and Checkpoints combine all Subaccounts. Creating multiple Subaccounts does not increase your claim allowance or allocation.

---

Glossary

Term| Meaning
Main Account| The primary Polyester account; owns the VIP tier and daily claim allowance
Subaccount| An account under the Main Account; used by the bot to separate funds and permissions
BYOK| Bring Your Own Key — you generate your own keypair, while Polyester stores only the public key
Ed25519| Digital signature algorithm used by Polyester API keys
Settled Fill| A fill that has completed settlement; only these count toward VIP trading volume
Half-spread| Half the bid–ask distance from the mid-price; 5 bps means orders are placed 0.05% away from the mid-price on each side
bps| Basis points; 1 bp = 0.01%
Post-only| A limit order that can only act as a maker; it is cancelled if it would immediately match as a taker
Dead-man switch| A safety mechanism that cancels all orders if the bot stops sending heartbeat signals
Deployment| A testnet period between two Checkpoints; paper balances, trading volume, and VIP tiers reset with each Deployment
Checkpoint| A snapshot event combining the Main Account and all Subaccounts; Checkpoint Cards are retained for mainnet
Reward Awards| Official Polyester campaign prizes, paid to a selected external address
Convert| Selling idle claimed assets into USDT so the bot can use them

---

Disclaimer

This guide is based on a real setup experience on Polyester Testnet from December 6–9, 2026, and is shared as-is for the community.

It is not financial advice.

Polyester may change its rules, fees, and Checkpoint schedules at any time. Always check official Polyester announcements.

Never share your private key, recovery code, or any credentials with anyone, including an AI assistant.